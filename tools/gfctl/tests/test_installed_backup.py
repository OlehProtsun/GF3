"""Independent boundary/regression cases; run on owned tempdirs, never a business database."""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import os
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch
import uuid

from gfctl.adapters.independent_restic import enrolled_identity, IndependentRepository
from gfctl.adapters import installed_identity
from gfctl.adapters.installed_backup import installed_backend
from gfctl.adapters.installed_volume import Volume, binding
from gfctl.adapters.offsite_lab import OffsiteLab
from gfctl.adapters.restic_pins import platform_pin
from gfctl.contracts import digest
from gfctl.core import backup
from gfctl.core.backup_fs import BackupError, mkdir
from gfctl.core.engine import Engine
from gfctl.core.lab import Blocked, create_lab, atomic_json, open_lab
from gfctl.core.dr_lab import fixture, KEY


class Pins(unittest.TestCase):
    def test_linux_arch_aliases_byte_identity_not_archive_or_self_pin(self):
        for arch in ("AMD64", "x86_64"):
            with self.subTest(arch=arch), patch("platform.system", return_value="Linux"), patch("platform.machine", return_value=arch):
                archive, binary, filename = platform_pin()
                self.assertEqual(archive, "680838f19d67151adba227e1570cdd8af12c19cf1735783ed1ba928bc41f363d")
                self.assertEqual(binary, "01143daba61a1dc8afb0cb3d03ba83e6b118f55b6b146b27473a09efc3df13d6")
                self.assertEqual(filename, "restic-test")

    def test_unsupported_precedes_touching_package_files(self):
        with patch("platform.system", return_value="Linux"), patch("platform.machine", return_value="arm64"),              patch.object(Path, "is_file", side_effect=AssertionError("must fail before filesystem access")), self.assertRaisesRegex(Blocked, "platform"):
            OffsiteLab(Path("never-read")).profile()


class Boundary(unittest.TestCase):
    def setUp(self):
        self.base = self.enterContext(tempfile.TemporaryDirectory(prefix="gfctl-synthetic-installed-"))
        self.root = create_lab(Path(self.base))
        self.marker = open_lab(self.root)
        self.run = uuid.uuid4().hex; self.boot = str(uuid.uuid4()); self.m = uuid.uuid4().hex
        self.vm = str(uuid.uuid4()); self.now = 700000000000
        self.index = {"root": str(self.root), "host_id": "lab-a", "instance": self.marker["instance"], "run_id": self.run,
                      "vm_uuid": self.vm, "machine_id": self.m, "isolated": True, "operator_console": True, "v1_disabled": True}
        self.portable_marker = self.marker
        self.marker = installed_identity.expected_marker(self.index)
        atomic_json(self.root/".gfctl-lab.json", self.marker)
        # Emulate only the outer enrolled guest/console in this component test. Actual
        # installed marker, journal, adapter, SQLite WAL capture and restoration are used.
        self.enterContext(patch.object(installed_identity, "guest", return_value=self.index))
        self.console = {"host": "lab-a", "kind": "gfctl-disposable-vm", "uuid": self.vm, "run": self.run,
                        "independent_console": True, "block_external_egress": True, "delivery_sinks": "loopback-only", "image_digest":"sha256:"+"b"*64}
        self.receipt = {"format": 2, "host_id":"lab-a", "instance":self.marker["instance"], "run_id": self.run,
                        "machine_id": self.m, "boot_id": self.boot, "observed_monotonic_ns": self.now,
                        "volume": "primary", "db": "SQLite.db", "path": str(Path("/var/lib/gfctl-lab-data") / self.run / "primary"),
                        "container_id": "c"*64, "runtime_image_id": "sha256:"+"e"*64, "config_digest":"sha256:"+"e"*64,
                        "platform_digest":"sha256:"+"b"*64,"id_semantics":"config-id-match","rootfs_chain_sha256":"sha256:"+"8"*64,"image_digest": "sha256:"+"b"*64,
                        "release": "d"*40, "pid": 332, "pid_start_ticks": 19250,
                        "mount_device": 5, "mount_inode": 3, "db_device": 5, "db_inode": 127}

    def bind(self, r):
        return binding(r, self.marker, self.index, self.console, self.root, self.m, self.boot, self.now)

    def test_installed_service_marker_and_portable_marker_are_mutually_exclusive(self):
        real = installed_backend(self.root, "backup-list")
        self.assertEqual(real.list_copies()["copies"], [])
        with self.assertRaises(Blocked):
            open_lab(self.root)
        for altered in (self.portable_marker, dict(self.marker, run_id="a"*32),
                        dict(self.marker, network="none"), dict(self.marker, adapter="fixture"),
                        dict(self.marker, machine_id="b"*32), dict(self.marker, vm_uuid=str(uuid.uuid4()))):
            atomic_json(self.root/".gfctl-lab.json", altered)
            with self.subTest(field=altered), self.assertRaises(Blocked):
                real.list_copies()
        self.assertFalse((self.root/"work"/"installed-backups.json").exists())

    def test_stable_binding_renewal_but_never_stale_reused_or_wrong_scope(self):
        first = self.bind(self.receipt)
        self.assertEqual(first,self.bind(dict(self.receipt, observed_monotonic_ns=self.now-1)))
        for key, bad in {"instance": "f"*32, "host_id":"customer", "boot_id":str(uuid.uuid4()), "machine_id": "0"*32,
                         "run_id": "x", "db":"old.db", "path": "/opt/other", "volume":"unverified", "image_digest":"latest","format":1,"runtime_image_id":"sha256:"+"b"*64,"platform_digest":"sha256:"+"1"*64,
                         "pid":1,"pid_start_ticks":False, "db_inode":0, "observed_monotonic_ns":self.now-15_000_000_001}.items():
            with self.subTest(key=key), self.assertRaises(Blocked):
                self.bind(dict(self.receipt, **{key:bad}))
        with self.assertRaises(Blocked): self.bind(dict(self.receipt, unexpected=True))
        self.console["block_external_egress"] = False
        with self.assertRaises(Blocked): self.bind(self.receipt)

    def test_foreign_storage_or_same_disk_no_enrollment_before_network(self):
        ident = {"run_id":self.run,"host_id":"lab-a","vm_uuid":self.vm,"source_disk_uuid":str(uuid.uuid4()),
                 "storage_vm_uuid":str(uuid.uuid4()),"storage_disk_uuid":str(uuid.uuid4()),
                 "repository_id":"1"*64,"ca_sha256":"3"*64,"network_id":"gfctl-final-"+self.run[:8],"append_only":True}
        self.assertEqual(ident, enrolled_identity(self.root,self.marker,dict(self.console,offsite=ident),self.index,ident))
        for bad in (dict(ident,storage_disk_uuid=ident["source_disk_uuid"]),dict(ident,storage_vm_uuid=self.vm),
                    dict(ident,network_id="br0"),dict(ident,append_only=False),dict(ident,ca_sha256="any"),
                    dict(ident,endpoint="rest:https://some-other-host")):
            with self.subTest(case=bad), self.assertRaises(Blocked):
                enrolled_identity(self.root,self.marker,dict(self.console,offsite=bad),self.index,bad)
        with self.assertRaises(Blocked):
            enrolled_identity(self.root,self.marker,dict(self.console,offsite=ident),self.index,dict(ident,ca_sha256="a"*64))
        with self.assertRaisesRegex(Blocked,"append-only"):
            IndependentRepository.pruner(object())

    def test_unknown_inventory_or_misbound_drill_stops_deletion(self):
        from gfctl.adapters.restic_local import LocalRepository
        from gfctl.core.backup_fs import write_json
        repo=object.__new__(LocalRepository)
        repo.evidence=mkdir(Path(self.base),"receipts")
        ids=[c*64 for c in "abcd"]
        when="2026-01-03T08:0{}:00+00:00"
        docs=[{"stage":"UPLOADED","snapshot":k,"backup_id":"gf-"+str(i)*32,"manifest":"0"*64,
               "captured_at":when.format(i),"backup_type":"regular-dr","complete":True} for i,k in enumerate(ids)]
        for doc in docs:
            write_json(repo.evidence/(doc["snapshot"]+"-uploaded.json"),doc)
        for doc in (docs[0],docs[2]):
            write_json(repo.evidence/(doc["snapshot"]+"-verified.json"),dict(doc,stage="VERIFIED"))
        write_json(repo.evidence/(ids[0]+"-restore_tested.json"),dict(docs[0],stage="RESTORE_TESTED",restored_at=when.format(8)))
        with patch.object(repo,"snapshot_ids",return_value=set(ids)), patch.object(repo,"_identity",return_value="1"*64):
            plan=repo.pruner().plan(active_rollback=set(),incidents=set())
            self.assertEqual(plan["candidates"],[ids[1]])
            self.assertTrue({ids[0],ids[2]} <= set(plan["protected"]))  # most recent VERIFIED and independently restored
            path=repo.evidence/(ids[2]+"-restore_tested.json")
            wrong=dict(docs[2],stage="RESTORE_TESTED",backup_id=docs[0]["backup_id"])
            write_json(path,wrong)
            with self.assertRaisesRegex(BackupError,"binding"):
                repo.pruner().plan(active_rollback=set(),incidents=set())

    def test_duplicate_snapshot_inventory_is_never_complete(self):
        from gfctl.adapters.restic_local import LocalRepository
        repo=object.__new__(LocalRepository)
        with patch.object(repo,"_exec",return_value=json.dumps([{"id":"a"*64},{"id":"a"*64}])), \
             self.assertRaisesRegex(BackupError,"duplicate"):
            repo.snapshot_ids()

    def test_independent_credentials_holder_never_gets_remote_delete_or_init(self):
        r=object.__new__(IndependentRepository)
        r.root=self.root; r.witness=object(); r.pin="a"*64; r.binary=self.root/"not-executed"
        with patch("gfctl.adapters.independent_restic.enrollment",return_value=r.witness), \
             patch("gfctl.adapters.independent_restic.digest_file",return_value=(0,r.pin)), \
             patch("subprocess.run", side_effect=AssertionError("no process must execute")):
            for forbidden in ("prune","forget","init","unlock","repair","key","self-update"):
                with self.subTest(operation=forbidden),self.assertRaisesRegex(Blocked,"administrative"):
                    r._exec([forbidden])

    def test_independent_offsite_never_falls_back_to_local_repository(self):
        source,conn,marker,content,v=self.create_data()
        with patch("gfctl.adapters.installed_backup.resolve_volume",return_value=v):
            key=self.apply("backup")["backup"]
        a=installed_backend(self.root,"offsite-upload",backup_id=key)
        with patch.object(a,"profile",return_value=(self.root/"never-executed","a"*64)), \
             patch("gfctl.adapters.independent_restic.enrollment",side_effect=Blocked("storage not enrolled")), \
             patch("subprocess.run", side_effect=AssertionError("must fail without contact")):
            with self.assertRaisesRegex(Blocked,"not enrolled"): a.available("offsite-upload")
            with self.assertRaisesRegex(Blocked,"not enrolled"): Engine(self.root,identity=installed_identity.identity,adapter=a).make_plan("offsite-upload")
        self.assertFalse(a.home.exists());self.assertFalse(a.receipt.exists())
        self.assertEqual(a.status()["stage"],"unknown")

    def test_storage_ticket_bound_to_recovery_host_and_source(self):
        from datetime import datetime, timezone
        from gfctl.adapters.independent_restic import ticket
        peer=dict(run_id=self.run,repo="not-authority",host_id="lab-b",vm_uuid=str(uuid.uuid4()),
                  storage_vm_uuid=str(uuid.uuid4()),storage_disk_uuid=str(uuid.uuid4()),repository_id="1"*64)
        d={"format":1,"run_id":self.run,"recovery_host":"lab-b","recovery_vm_uuid":peer["vm_uuid"],
           **{k:peer[k] for k in ("repository_id","storage_vm_uuid","storage_disk_uuid")},
           "source_host":"lab-a","source_vm_uuid":self.vm,"source_disk_uuid":str(uuid.uuid4()),"source_instance":"d"*32,
           "backup_id":"gf-"+"a"*32,"snapshot":"4"*64,"manifest":"5"*64,"release":"a"*40,"image_digest":"sha256:"+"f"*64,
           "captured_at":datetime.now(timezone.utc).isoformat(),"backup_type":"regular-dr"}
        c=dict(self.console,restore_selection=d)
        self.assertEqual(ticket(d,c,peer),d)
        for k,bad in (("snapshot","latest"),("manifest","0"*64),("source_host","lab-b"),
                      ("source_disk_uuid",d["storage_disk_uuid"]),("recovery_vm_uuid",self.vm)):
            with self.subTest(field=k),self.assertRaises(Blocked):
                ticket(dict(d,**{k:bad}),c,peer)
        for k,bad in (("snapshot","latest"),("source_disk_uuid",d["storage_disk_uuid"]),("recovery_vm_uuid",self.vm)):
            b=dict(d,**{k:bad})
            with self.subTest(authenticated_but_invalid=k),self.assertRaises(Blocked):
                ticket(b,dict(self.console,restore_selection=b),peer)

    def test_offsite_member_inventory_checked_before_extract(self):
        from gfctl.adapters.independent_restic import remote_inventory
        key,sid="gf-"+"2"*32,"1"*64
        doc={"backup_id":key,"files":[{"name":"SQLite.db","size":20,"mode":"0600","sha256":"0"*64}]}
        rows=[{"id":sid,"tags":[key],"struct_type":"snapshot"},
              {"path":"/manifest.json","name":"manifest.json","struct_type":"node","type":"file","size":282,"permissions":"-rw-------"},
              {"path":"/SQLite.db","name":"SQLite.db","struct_type":"node","type":"file","size":20,"permissions":"-rw-------"},
              {"path":"/communication-gifs","name":"communication-gifs","struct_type":"node","type":"dir","permissions":"drwx------"}]
        pack=lambda xs:"\n".join(json.dumps(x) for x in xs)
        remote_inventory(pack(rows),doc,282,sid)
        for changed in (rows+[rows[-1]],rows[:-1],[dict(rows[0],id="b"*64),*rows[1:]], rows[:2]+[dict(rows[2],type="dir")]+rows[3:],
                        rows[:2]+[dict(rows[2],permissions="-rw-rw-rw-")]+rows[3:],rows[:2]+[dict(rows[2],size=19)]+rows[3:]):
            with self.subTest(changed=changed),self.assertRaises(Blocked):
                remote_inventory(pack(changed),doc,282,sid)

    def test_clean_b_never_needs_source_host_or_vault(self):
        import shutil
        from unittest.mock import Mock
        source,conn,marker,content,v=self.create_data()
        self.assertFalse((self.root/"work"/"installed-backups.json").exists())
        remote=mkdir(Path(self.base),"independent-peer-storage")
        bundle=backup.capture(remote,source/backup.DB,release=v.identity["release"],image_digest=v.identity["image_digest"])
        sig=backup.manifest_digest(bundle); d=backup.verify(bundle,sig)
        selection=dict(backup_id=bundle.name,snapshot="b"*64,manifest=sig,repository_id="c"*64,
                       storage_vm_uuid=str(uuid.uuid4()),storage_disk_uuid=str(uuid.uuid4()),run_id=self.run,
                       captured_at=d["captured_at"])
        a=installed_backend(self.root,"offsite-restore",backup_id=bundle.name)
        repo=Mock(spec=IndependentRepository)
        repo.lab=mkdir(self.root/"work","installed-restic");mkdir(repo.lab,"restores")
        repo.check_selected.return_value=d
        def isolated_extract(argv):
            self.assertEqual(argv[:3],["restore",selection["snapshot"],"--target"])
            self.assertEqual(argv[-1],"--verify")
            out=Path(argv[3])
            shutil.copytree(bundle,out,dirs_exist_ok=True)
            return ""
        repo._exec.side_effect=isolated_extract
        with patch("gfctl.adapters.independent_restic.read_ticket",return_value=selection), \
             patch.object(a,"profile",return_value=(self.root/"unused","a"*64)),patch.object(a,"_repo",return_value=repo), \
             patch("gfctl.adapters.installed_backup.resolve_volume",side_effect=AssertionError("source A must be unnecessary")):
            eng=Engine(self.root,identity=installed_identity.identity,adapter=a); plan=eng.make_plan("offsite-restore")
            event=eng.apply(plan,request_id="independent-b",consent_digest=digest(plan))["result"]
        self.assertEqual(event["stage"],"VERIFIED");self.assertFalse(event["restore_tested"]);self.assertFalse(event["application_started"])
        self.assertFalse((self.root/"work"/"installed-backups.json").exists())
        restored=self.root/"work"/"installed-restores"/event["private_volume"]
        with closing(sqlite3.connect((restored/backup.DB).as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            self.assertEqual(db.execute("SELECT value FROM marker WHERE id=2").fetchone(),(marker,))
        self.assertEqual((restored/backup.MEDIA/(KEY+".gif")).read_bytes(),content)

    def test_fake_or_missing_restic_does_not_create_new_repository(self):
        import gfctl.adapters.restic_pins as rp
        archive,pin,leaf = rp.BINS[("Linux","amd64")]
        exe=self.root/"packages"/leaf; exe.write_bytes(b"not Restic")
        if os.name=="posix": exe.chmod(0o500)
        with patch("platform.system",return_value="Linux"), patch("platform.machine",return_value="x86_64"):
            for bad in (archive,"f"*64,pin):
                atomic_json(self.root/"packages"/"reviewed-restic.json",{"origin":"reviewed-restic-lab","sha256":bad,"review_id":"independent"})
                with self.subTest(bad=bad), self.assertRaises(Blocked):
                    OffsiteLab(self.root).profile()
            self.assertFalse((self.root/"work"/"independent-offsite").exists())

    def test_missing_source_does_not_create_backups_or_use_fixture(self):
        a = installed_backend(self.root, "backup")
        with patch("gfctl.adapters.installed_backup.resolve_volume", side_effect=Blocked("not enrolled")),              patch("gfctl.core.dr_lab.fixture", side_effect=AssertionError("no synthetic fallback")), self.assertRaises(Blocked):
            Engine(self.root, identity=installed_identity.identity, adapter=a).make_plan("backup")
        self.assertEqual(list((self.root/"work").iterdir()), [])

    def create_data(self):
        source=mkdir(Path(self.base),"unrelated-native-volume")
        conn=self.enterContext(fixture(source))  # independent source setup, not an adapter action
        marker=uuid.uuid4().hex
        content=(b"GIF89a"+os.urandom(63))
        path=source/backup.MEDIA/(KEY+".gif"); path.write_bytes(content)
        attach={"key":KEY,"size":len(content)}
        conn.execute("UPDATE communication_message SET gif_attachment_json=?,photo_attachment_json=NULL,content_blocks_json=NULL",(json.dumps(attach),))
        conn.execute("INSERT INTO marker(id,value) VALUES(2,?)",(marker,));conn.commit()
        identity=self.bind(self.receipt).identity
        return source,conn,marker,content,Volume(source,identity)

    def apply(self,action,*,key=None):
        e=Engine(self.root,identity=installed_identity.identity,adapter=installed_backend(self.root,action,backup_id=key))
        plan=e.make_plan(action)
        return e.apply(plan,request_id=uuid.uuid4().hex,consent_digest=digest(plan))["result"]

    def inventory_clients(self):
        from concurrent.futures import ThreadPoolExecutor
        from contextlib import redirect_stderr, redirect_stdout
        from io import StringIO
        from gfctl import PROTOCOL
        import socket
        from gfctl.adapters.channel import read_frame, send_frame
        from gfctl.adapters.linux_lab import handle
        from gfctl.cli import main, service_call
        from gfctl.core.service_jobs import DurableService
        from gfctl.tui.installed import InstalledConsoleAdapter

        def factory(action, selection):
            if action != "restore":
                raise Blocked("no other installed capability in this test")
            return installed_backend(self.root, action, backup_id=selection)

        service = DurableService(self.root, factory=factory, identity=installed_identity.identity,
                                 boot_id=self.boot, snapshot=Engine(self.root,identity=installed_identity.identity).snapshot,
                                 authorize=lambda uid, role: uid == 42 and role in {"view", "restore"})
        self.addCleanup(service.close)

        # Test-only endpoints and identity; actual framed handler, permission checks,
        # service_call, parser/JSON, installed backend and console run unchanged.
        pool = self.enterContext(ThreadPoolExecutor(max_workers=1))
        self.enterContext(patch("gfctl.adapters.linux_lab.peer_uid", return_value=42))

        def exchange(verb, payload=None):
            client, peer = socket.socketpair()
            with client, peer:
                client.settimeout(8)
                handling = pool.submit(handle, peer, service, {42})
                send_frame(client, {"protocol": PROTOCOL, "verb": verb, "payload": payload or {}})
                reply = read_frame(client)
                handling.result(timeout=8)
                return reply

        self.enterContext(patch("gfctl.adapters.channel.request", side_effect=exchange))

        def cli(*command):
            out, err = StringIO(), StringIO()
            with redirect_stdout(out), redirect_stderr(err):
                code = main(["--service", "backup", *command, "--json"])
            return code, json.loads(out.getvalue())

        console = InstalledConsoleAdapter(service_call)
        console.select("backups")
        return cli, console

    def test_installed_public_backup_page_reaches_service_and_bounds_numbers(self):
        cli,_=self.inventory_clients()
        code,result=cli("page","0")
        self.assertEqual((code,result.get("copies")),(0,[]))
        for value in ("01","1025","not-a-number"):
            with self.subTest(value=value):self.assertEqual(cli("page",value)[0],2)

    def test_backup_list_empty_is_successful_and_not_a_restore(self):
        cli, console = self.inventory_clients()
        code, result = cli("list")
        self.assertEqual(code, 0)
        self.assertEqual(result["copies"], [])
        self.assertEqual(result["source"], installed_backend(self.root, "backup-list").list_copies()["source"])
        console.refresh()
        self.assertEqual(console.copy_ids, [])
        self.assertFalse(console.can_plan("restore:gf-" + "0" * 32))
        self.assertFalse((self.root / "work" / "installed-backups.json").exists())

    def test_backup_list_preserves_ids_for_service_cli_and_console(self):
        cli, console = self.inventory_clients()
        _, _, _, _, volume = self.create_data()
        expected = []
        with patch("gfctl.adapters.installed_backup.resolve_volume", return_value=volume):
            for _ in range(2):
                expected.append(self.apply("backup")["backup"])
                code, result = cli("list")
                self.assertEqual(code, 0)
                self.assertEqual(result["copies"], sorted(expected))
                self.assertEqual(result["source"], installed_backend(self.root, "backup-list").list_copies()["source"])
                console.refresh()
                self.assertEqual(console.copy_ids, sorted(expected))
                for key in expected:
                    self.assertTrue(console.can_plan("restore:" + key))
                    plan = console.request_plan("restore:" + key)
                    self.assertIsNotNone(plan, console.error)
                    self.assertEqual(plan.document["target"]["backup_id"], key)
                    self.assertEqual(plan.document["action"], "restore")
                    self.assertFalse(console.can_plan("offsite-upload:" + key))
        self.assertEqual(len(set(expected)), 2)
        missing = "gf-" + "0" * 32
        self.assertFalse(console.can_plan("restore:" + missing))
        self.assertIsNone(console.request_plan("restore:" + missing))
        self.assertFalse((self.root / "work" / "installed-restores").exists())
        self.assertEqual(cli("verify")[0], 2)
        self.assertEqual(cli("verify", missing)[0], 3)
        code, verified = cli("verify", expected[0])
        self.assertEqual(code, 0)
        self.assertEqual(verified["backup"], expected[0])
        self.assertFalse(verified["restore_tested"])

    def test_backup_list_backend_failure_is_not_an_empty_success(self):
        cli, console = self.inventory_clients()
        _, _, _, _, volume = self.create_data()
        with patch("gfctl.adapters.installed_backup.resolve_volume", return_value=volume):
            key = self.apply("backup")["backup"]
        console.refresh()
        self.assertEqual(console.copy_ids, [key])
        with patch("gfctl.adapters.installed_backup.InstalledBackup.list_copies",
                   side_effect=OSError("test ledger unavailable")):
            code, result = cli("list")
            self.assertEqual(code, 5)
            self.assertEqual(result["code"], 5)
            self.assertNotIn("copies", result)
            console.refresh()
        self.assertEqual(console.state, "Disconnected")
        self.assertEqual(console.copy_ids, [])
        self.assertFalse(console.can_plan("restore:" + key))
        console.refresh()
        self.assertEqual(console.copy_ids, [key])

    def test_actual_supplied_wal_marker_media_hash_restore_and_fixture_separation(self):
        source,conn,marker,content,v=self.create_data()
        self.assertGreater((source/(backup.DB+"-wal")).stat().st_size,0)
        with patch("gfctl.adapters.installed_backup.resolve_volume",return_value=v),              patch("gfctl.core.dr_lab.fixture",side_effect=AssertionError("must never generate a substitute")):
            a=self.apply("backup"); key=a["backup"]
            self.assertEqual(a["stage"],"CREATED")
            self.assertFalse(a["restore_tested"])
        ledger=installed_backend(self.root,"backup-list")
        self.assertEqual(ledger.list_copies()["copies"],[key])
        pointer={'id':key,'manifest_sha256':a['manifest_digest'],'captured_at':a['captured_at']}
        self.assertEqual(ledger._index()['latest_capture'],pointer)
        self.assertEqual(ledger.verify_copy(key)["files"],3)  # database, referenced GIF, and independently retained orphan
        self.assertTrue(a['full_media']); self.assertEqual(backup.verify(ledger.vault/key)['backup_type'],'full-dr')
        with self.assertRaises(Blocked):ledger.verify_copy("gf-"+"f"*32)
        with patch("gfctl.adapters.installed_backup.resolve_volume",side_effect=AssertionError("don't touch original when recovering")):
            r=self.apply("restore",key=key)
        self.assertEqual(ledger._index()['latest_capture'],pointer)
        private=self.root/"work"/"installed-restores"/r["private_volume"]
        with closing(sqlite3.connect((private/backup.DB).as_uri()+"?mode=ro&immutable=1",uri=True)) as db:
            self.assertEqual(db.execute("SELECT value FROM marker WHERE id=2").fetchone(),(marker,))
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchall(),[("ok",)])
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(),[])
        self.assertEqual(hashlib.sha256((private/backup.MEDIA/(KEY+".gif")).read_bytes()).digest(),hashlib.sha256(content).digest())
        self.assertFalse(r["restore_tested"])
        self.assertNotEqual(source,private)
        self.assertFalse((self.root/"work"/"vault").exists())
        self.assertFalse((self.root/"work"/"operation-evidence.json").exists())

    def test_wal_writer_mid_snapshot_no_uncommitted_row_in_published_unit(self):
        source,conn,marker,content,v=self.create_data()
        started,release=threading.Event(),threading.Event()
        errors=[]
        def writer():
            try:
                with closing(sqlite3.connect(source/backup.DB)) as w:
                    w.execute("INSERT INTO marker(id,value) VALUES(9,'in-flight')")
                    started.set()
                    if not release.wait(25):raise RuntimeError("snapshot stalled")
                    w.commit()
            except Exception as e: errors.append(e); started.set()
        t=threading.Thread(target=writer);t.start()
        try:
            self.assertTrue(started.wait(5))
            with patch("gfctl.adapters.installed_backup.resolve_volume",return_value=v): result=self.apply("backup")
        finally: release.set();t.join(10)
        self.assertFalse(t.is_alive());self.assertEqual(errors,[])
        target=self.root/"work"/"installed-vault"/result["backup"]/backup.DB
        with closing(sqlite3.connect(target.as_uri()+"?mode=ro&immutable=1",uri=True)) as copy:
            self.assertEqual(copy.execute("SELECT id FROM marker ORDER BY id").fetchall(),[(1,),(2,)])
        self.assertEqual(conn.execute("SELECT value FROM marker WHERE id=9").fetchone(),("in-flight",))

    def test_identity_change_or_same_size_replacement_never_publishes(self):
        source,conn,marker,content,v=self.create_data()
        vault=mkdir(Path(self.base),"vault")
        with self.assertRaisesRegex(BackupError,"identity changed"):
            backup.capture(vault,source/backup.DB,release=v.identity["release"],image_digest=v.identity["image_digest"],
                           source_guard=iter([True,False]).__next__)
        self.assertTrue(all(x.name.startswith("incomplete-") for x in vault.iterdir()), "only private, unpublished quarantine is allowed")
        original=backup._inspect
        def switch(snapshot):
            hist,refs=original(snapshot)
            replacement=source/backup.MEDIA/"new"
            replacement.write_bytes(b"X"*len(content))
            os.replace(replacement,source/backup.MEDIA/(KEY+".gif"))
            return hist,refs
        with patch.object(backup,"_inspect",side_effect=switch),self.assertRaisesRegex(BackupError,"changed during database snapshot"):
            backup.capture(vault,source/backup.DB,release=v.identity["release"],image_digest=v.identity["image_digest"])
        self.assertTrue(all(x.name.startswith("incomplete-") for x in vault.iterdir()), "only private, unpublished quarantine is allowed")


if __name__=="__main__":
    unittest.main()
