"""Private true-filesystem observations. No Docker, SSH, credentials, repository, or host enrollments."""
from contextlib import contextmanager, redirect_stdout
import hashlib
import io
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

if sys.platform == "linux":
    from gfctl.adapters import single_host_storage_usage as usage
    from gfctl.core.storage_objects import Catalog
    from gfctl.tui import single_host_ops as dialog


@unittest.skipUnless(sys.platform == "linux", "requires Linux metadata descriptors")
class Usage(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.data = self.home/"mounted-volume"; self.data.mkdir()
        self.state = self.home/"state"; self.state.mkdir()
        self.logs = self.home/"logs"; self.logs.mkdir()
        v=self.data.stat()
        self.roots = {"system":(self.home,None), "data":(self.data,(v.st_dev,v.st_ino)),
                      "state":(self.state,None),"logs":(self.logs,None)}
        self.db = self.data/"SQLite.db"; self.db.write_bytes(b"fixture DB only"*983)
        self.media = self.data/"communication-gifs"; self.media.mkdir()
        self.gif = self.media/"private-name.gif"; self.gif.write_bytes(b"gif fixture only"*935)
        self.sealed = self.data/"backups"/"hourly-ref"/"SQLite.db"
        self.sealed.parent.mkdir(parents=True); self.sealed.write_bytes(b"backup fixture"*967)
        self.local = self.state/"managed-local-backups"/"local-point"
        self.local.mkdir(parents=True); (self.local/"backup-manifest.json").write_bytes(b"{}")
        self.protected = [self.db,self.gif,self.sealed,self.local/"backup-manifest.json"]
        self.fingerprint = lambda:[(p.lstat().st_ino,p.lstat().st_mtime_ns,hashlib.sha256(p.read_bytes()).hexdigest())
                                   for p in self.protected]
        self.before=self.fingerprint()

    def test_scoped_report_counts_unique_allocations_without_reading_payloads(self):
        os.link(self.gif,self.media/"alternate-hardlink.gif")
        with patch("os.pread",side_effect=AssertionError("not a file reader")):
            r=usage._collect(self.roots)
        self.assertEqual(len(r["filesystems"]),1)
        self.assertEqual(r["unavailable_roles"],[])
        rows=r["categories"]
        for key,p in (("sqlite",self.db),("media",self.gif),("v1-auto",self.sealed),("v2-backups",self.local/"backup-manifest.json")):
            self.assertEqual(rows[key],dict(coverage="complete",allocated_bytes=p.stat().st_blocks*512,
                                            logical_bytes=p.stat().st_size,files=1))
        self.assertEqual(rows["sidecars"]["allocated_bytes"],0)
        self.assertEqual(rows["sidecars"]["coverage"],"complete")
        self.assertNotIn("private-name",str(r))
        self.assertNotIn(str(self.home),str(r))
        self.assertEqual(self.fingerprint(),self.before)

    def test_restore_shelf_is_measured_separately_and_never_admitted_to_cleanup(self):
        from gfctl.adapters import single_host_restore as restore
        root=self.state/restore.ROOT
        key="v2-restore-checks"
        cache=self.home/"registered-cache"; cache.mkdir(0o700)
        catalog=Catalog(cache); eligible=catalog.publish("1"*32,[b"superseded cache"],ttl=0)
        catalog.publish("2"*32,[b"current cache"],ttl=0)
        def row(roots):return usage._collect(roots)["categories"][key]
        self.assertEqual(row(self.roots),dict(coverage="complete",allocated_bytes=0,logical_bytes=0,files=0))
        point=root/("local-"+"a"*32); media=point/"communication-gifs"; media.mkdir(parents=True)
        members=[point/"SQLite.db",media/"one.gif",point/"backup-manifest.json",root/("intent-"+"a"*32+".json")]
        for n,p in enumerate(members,1):p.write_bytes(bytes([n])*4100*n)
        expected=dict(coverage="complete",allocated_bytes=sum(p.stat().st_blocks*512 for p in members),
                      logical_bytes=sum(p.stat().st_size for p in members),files=len(members))
        report=usage._collect(self.roots)
        self.assertEqual(report["categories"][key],expected)
        output=io.StringIO()
        with redirect_stdout(output):dialog._storage_usage(report)
        self.assertIn(f"Пробні відновлення v2 (захищені): {expected['allocated_bytes']} Б",output.getvalue())
        # A foreign link is neither traversed nor counted, but verified local bytes remain visible.
        (root/"external").symlink_to(self.data,target_is_directory=True)
        self.assertEqual(row(self.roots),{**expected,"coverage":"partial"})
        self.assertEqual(row({**self.roots,"state":(self.home/"missing",None)}),
                         dict(coverage="unknown",allocated_bytes=None,logical_bytes=None,files=None))
        self.assertEqual([o["id"] for o in catalog.inspect() if o["selectable"]],[eligible])
        self.assertEqual([p.read_bytes() for p in members],[bytes([n])*4100*n for n in range(1,5)])
        self.assertEqual(self.fingerprint(),self.before)

    def test_does_not_follow_links_special_nodes_or_enter_a_nested_mount(self):
        extra=self.home/"other"; extra.mkdir(); (extra/"outside").write_bytes(b"x"*32768)
        (self.media/"link").symlink_to(extra,target_is_directory=True)
        os.mkfifo(self.media/"never-open-for-reading")
        nested=self.media/"nested";nested.mkdir();(nested/"mount-member").write_bytes(b"x"*16384)
        real=usage.mount_id
        def bound(fd):return 99999999 if os.path.samestat(os.fstat(fd),nested.stat()) else real(fd)
        with patch.object(usage,"mount_id",side_effect=bound):
            r=usage._collect(self.roots)
        row=r["categories"]["media"]
        self.assertEqual(row["coverage"],"partial")
        self.assertEqual((row["files"],row["logical_bytes"]),(1,self.gif.stat().st_size))
        roots=dict(self.roots);roots["data"]=(self.home/"link-data",None)
        roots["data"][0].symlink_to(self.data,target_is_directory=True)
        r=usage._collect(roots)
        self.assertEqual(r["categories"]["sqlite"]["allocated_bytes"],None)
        self.assertIn("data",r["unavailable_roles"])
        self.assertEqual(self.fingerprint(),self.before)

    def test_budget_uncertain_source_and_nonlocal_mount_are_not_measured_zero(self):
        rows=usage._collect(self.roots,entries=1)["categories"]
        self.assertEqual(rows["sqlite"]["coverage"],"complete")
        self.assertIsNone(rows["sidecars"]["allocated_bytes"])
        roots=dict(self.roots);roots["data"]=(self.data,(self.db.stat().st_dev,self.db.stat().st_ino))
        self.assertIsNone(usage._collect(roots)["categories"]["sqlite"]["logical_bytes"])
        with patch.object(usage,"_mounts",return_value=set()):
            self.assertEqual(usage._collect(self.roots)["filesystems"],[])
        self.assertEqual(self.fingerprint(),self.before)

    def test_rendered_usage_is_useful_even_if_cleanup_role_is_missing(self):
        from types import SimpleNamespace
        def denied(_ctrl):raise ValueError("unavailable")
        ctrl=SimpleNamespace(load=lambda:{"active":None,"owner":"v2"})
        api=SimpleNamespace(usage=lambda c:usage._collect(self.roots),view=denied)
        text=io.StringIO()
        with patch("builtins.input",return_value="V"),redirect_stdout(text):
            self.assertEqual(dialog._storage_dialog(ctrl,api),0)
        out=text.getvalue()
        self.assertIn("SQLite: "+str(self.db.stat().st_blocks*512)+" Б",out)
        self.assertIn("кандидатів невідомий",out)
        self.assertNotIn("Кандидатів: 0",out)
        self.assertEqual(self.fingerprint(),self.before)

    def test_registered_catalog_over_128_entries_is_counted_under_one_existing_lock(self):
        root=self.home/"private";root.mkdir(0o700);cat=Catalog(root)
        for i in range(130):cat.publish(f"{i:032x}",[b"private cache"],ttl=0)
        with cat.lock(),cat.dirs() as (src,hold):
            d=cat.read()
            with patch.object(cat,"prepare",side_effect=AssertionError("already locked")):
                all_rows=cat.inspect_locked(d,src,registered_limit=256)
            self.assertEqual(len(all_rows),130)
            selected=[x for x in all_rows if x["selectable"]]
            self.assertEqual(len(selected),129)
            self.assertEqual(sum(r["allocated_bytes"] for r in selected),
                             sum((cat.objects/r["id"]).stat().st_blocks*512 for r in selected))
            changed=selected[-1]["id"]
            (cat.objects/changed).write_bytes(b"changed cache length")
            xx=next(r for r in cat.inspect_locked(d,src,registered_limit=256) if r["id"]==changed)
            self.assertIsNone(xx["allocated_bytes"])
            self.assertFalse(xx["selectable"])
