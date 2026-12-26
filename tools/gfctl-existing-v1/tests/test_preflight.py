"""Use the exact built directory and actual OpenSSH/local slots in a private mapped-root fixture."""
from contextlib import contextmanager, ExitStack
import gzip
import io
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

HERE=Path(__file__).resolve().parents[1]
REPO=HERE.parents[1]
sys.path.insert(0,str(HERE))
import preflight as kit

MATERIAL=os.environ.get("GFCTL_TEST_KIT_DIRECTORY")
STOCK=os.environ.get("GFCTL_TEST_STOCK_REPO",str(REPO))
REV="8d0bb090a0275b424115034d98c6fbdf98572b46"
H={"machine_sha256":"a"*64,"firmware_sha256":"b"*64,"boot_sha256":"c"*64}
HOST="existing-single-fixture"
NOW=2_000_000_000
REQUEST="1"*32


@unittest.skipUnless(sys.platform=="linux" and os.geteuid()==0 and MATERIAL,"needs mapped-root Linux and exact built kit directory")
class KitPreflightTest(unittest.TestCase):
    def setUp(self):
        self.inside=self.enterContext(tempfile.TemporaryDirectory(dir=HERE/"tests"))
        self.home=Path(self.inside);p=self.home
        self.inbox=p/"inbox";shutil.copytree(MATERIAL,self.inbox)
        self.setup=p/"gfctl-v2-setup";shutil.copyfile(self.inbox/"gfctl-v2-setup",self.setup)
        self.live=p/"live";self.slots=p/"selected";self.hook=p/"hooks";self.legacy=p/"legacy"
        self.owner=p/"owner";self.keys=p/"keys";self.staged=p/"staged";self.owner.mkdir()
        self.startup=p/"startup";self.startup.mkdir()
        self.hooks_inbox=p/"native-stage-inbox";self.hooks_inbox.mkdir()
        self.locks=(self.owner/"prepare.lock",self.owner/"deploy.lock")
        for f in self.locks:f.touch(mode=0o600)
        for d in (self.live/"trust",self.hook/"trust",self.keys,self.legacy,self.staged):d.mkdir(parents=True)
        self.operator=p/"operator";self.opkit=p/"operator-kit";self.opalias=p/"gfctl-v2";self.cold_fixture=False
        self.etc=p/"etc";self.etc.mkdir()
        self.machine=p/"machine";self.machine.write_text("b"*32+"\n")
        self.boot=p/"boot";self.boot.write_text("11111111-2222-3333-4444-555555555555\n")
        self.marker=(self.etc/"signed-disposable-marker",)
        self.files={r:self.legacy/r for r in ("menu","prepare","engine","control","maintenance","guard","guard_service","guard_timer")}
        self.files["menu"].write_bytes(gzip.decompress((REPO/"deploy/security/tests/fixtures/gfctl-v1-menu-582200f6.gz").read_bytes()))
        self.alias=p/"gfctl";self.alias.symlink_to(self.files["menu"])
        self.index=kit.document((self.inbox/"kit.json").read_bytes())
        self.material=kit.document((self.inbox/"hooks-manifest.json").read_bytes())
        for role,n in {"prepare":"gf3_prepare_release.py","engine":"gf3_release.py","maintenance":"gf3_maintenance.py",
                       "guard":"gf3_guard.py","guard_service":"gf3-guard.service","guard_timer":"gf3-guard.timer"}.items():
            b=subprocess.check_output(("/usr/bin/git","-C",STOCK,"show",REV+":deploy/security/"+n),stderr=subprocess.DEVNULL)
            self.files[role].write_bytes(b)
        for group,variants in ((self.live,("release","site","observation","operation")),
                               (self.hook,("publisher","site","approval"))):
            for role in variants:
                id=("gfctl-live-" if group==self.live else "gf3-hook-")+role
                ns=("gfctl-live-placement-"+role+"-v1" if group==self.live else
                    "gf3-same-host-managed-hooks-"+{"publisher":"publisher","site":"site","approval":"stage-approval"}[role]+"-v1")
                self.key(group,role,id,ns)
        self.sign(self.inbox/"kit.json","live-release",kit.KIT_NS)
        self.sign(self.inbox/"gfctl-live-r4.pyz","live-release",kit.RELEASE_NS)
        self.sign(self.inbox/"hooks-manifest.json","hooks-publisher","gf3-same-host-managed-hooks-publisher-v1")
        self.parts={r:(self.inbox/name).read_bytes() for r,(name,_,_) in kit.PARTS.items()}
        for k,v in {"INBOX":self.inbox,"RELEASE":self.live/"trust/release","HOOK_TRUST":self.hook/"trust",
                    "SETUP":self.setup,"LEGACY_ALIAS":self.alias,"MARKERS":self.marker,
                    "OP_DEST":self.operator,"OP_KIT":self.opkit,"STARTUP":self.startup,
                    "STARTUP_VOLUME":self.owner/"fixture-volume-marker"}.items():
            self.enterContext(patch.object(kit,k,v))
        self.native=kit.captured_modules
        self.enterContext(patch.object(kit,"captured_modules",side_effect=self.captured))
        self.enroll()

    def key(self,group,role,whom,ns):
        p=self.keys/(group.name+"-"+role)
        subprocess.run(("/usr/bin/ssh-keygen","-q","-t","ed25519","-N","","-f",str(p)),check=True,capture_output=True,timeout=10)
        pair=p.with_suffix(".pub").read_bytes().split()[:2]
        (group/"trust"/role).write_bytes((whom+' namespaces="'+ns+'" ').encode()+b" ".join(pair)+b"\n")

    def sign(self,p,role,ns):
        r=subprocess.check_output(("/usr/bin/ssh-keygen","-Y","sign","-n",ns,"-f",str(self.keys/role),"-"),
                                  input=p.read_bytes(),stderr=subprocess.DEVNULL,timeout=10)
        Path(str(p)+".sig").write_bytes(r)

    def enroll(self):
        self.site={"kind":"gfctl-live-placement-enrollment/1","scope":"existing-v1-tool-placement-only",
                   "host_id":HOST,"machine_sha256":H["machine_sha256"],"firmware_sha256":H["firmware_sha256"],
                   "bundle_sha256":kit.sha(self.parts["passive-package"]),"source_sha":self.index["source"],
                   "v1_profile":kit.PROFILE,"issued":NOW-10,"expires":NOW+600}
        e=self.live/"enrollment.json";e.write_bytes(kit.canonical(self.site));self.sign(e,"live-site","gfctl-live-placement-site-v1")

    @contextmanager
    def captured(self,items):
        with self.native(items) as modules:
            for n,m in zip((x[0] for x in items),modules):
                if n=="live_wire":m.TRUST=self.live/"trust"
                if n=="live_policy":
                    # Local fixture supplies host facts only, never production labels/facts.
                    m.host_facts=lambda:H.copy()
                    m.ENROLLMENT=self.live/"enrollment.json"
                if n=="live_slots":m.HOME=self.slots
                if n=="stage":
                    m.TRUST=self.hook/"trust";m.LEGACY=self.files;m.STAGING=self.staged
                    m.INBOX=self.hooks_inbox;m.LOCKS=self.locks
                    m.site_facts=lambda:{"machine_sha256":kit.sha(("gf3-same-host-release-v1:"+"b"*32).encode()),
                               "firmware_sha256":"a"*64,"boot_sha256":kit.sha(("gf3-managed-hook-commissioning-boot-v1:"+
                                                                      self.boot.read_text().strip()).encode())}
                    m.STOCK_GATE=(self.files["control"],self.owner/"review",self.owner/"state",self.owner/"maintenance-active.json")
                if n=="gfctl_inspected_control" or (n=="gfctl_startup_enrollment_control" and hasattr(self,"daily_data")):
                    self.map_control(m)
                if n=="gfctl_inspected_commission" and self.cold_fixture:
                    m.ALIAS=self.alias
                    m.rescue=lambda: kit.need(self.fixture_rescue,"not-in-private-rescue-fixture")
                    orig=m.load_reviewed_control
                    def load(raw,origin):
                        c=orig(raw,origin);self.map_control(c);return c
                    m.load_reviewed_control=load
                    if hasattr(self,"before_native_daily_apply"):
                        original_apply=m.apply
                        def observed_apply(req,confirm,**kw):
                            self.before_native_daily_apply()
                            return original_apply(req,confirm,checkpoint=getattr(self,"daily_checkpoint",lambda phase:None),**kw)
                        m.apply=observed_apply
                if n=="gfctl_onehost_startup_identity" and hasattr(self,"daily_data"):
                    m.START=self.startup;m.DATA=self.daily_data
                    m.docker_binding=lambda:{"container":"a"*64,"image":"sha256:"+"b"*64,"started":"synthetic-fixture","socket_inode":[99,33]}
                if n=="gfctl_fixed_mirror" and hasattr(self,"mirror_system"):
                    base=self.home/"mirror-lab";m.MACHINE=self.machine;m.VOLUMES=base/"volumes"
                    m.ENROLLED=self.startup/"enrolled-volume";m.ROOT=base/"private";m.TARGET=m.ROOT/"data";m.RECEIPT=m.ROOT/"boot.json"
                    m.SYSTEM=self.mirror_system;m.UNITFILE=m.SYSTEM/m.SERVICE;m.LINK=m.SYSTEM/"multi-user.target.wants"/m.SERVICE
                    m.HELPER=base/"helpers"/"mirror";m.CONFIG=self.hook/"workload-mirror"
                    m.systemctl=lambda *args: (_ for _ in ()).throw(AssertionError("rescue must never reload/start/stop"))
                    m._attach=lambda *args: (_ for _ in ()).throw(AssertionError("no mount during rescue"))
                if n=="gfctl_inspected_entry_install":
                    m.TARGET=self.operator;m.INBOX=self.hooks_inbox/"operator-console-v1"
                if n=="gfctl_inspected_operator":
                    m.BASE=self.operator;m.ENTRY=self.operator/"bin/gfctl";m.ALIAS=self.opalias
                    m.LIVE=self.slots;m.SITE=self.hook/"trust/site";m.REVIEW=self.owner/"review";m.MACHINE=self.machine
                    m.stock_binding=lambda:{
                        "machine_sha256":kit.sha(("gf3-same-host-release-v1:"+"b"*32).encode()),
                        "stock_review_sha256":kit.sha(kit.read(self.owner/"review",8192))}
            yield modules

    def map_control(self,m):
        original=m.Control
        m.LEGACY_ALIAS=self.alias
        m.COLD_KEY=self.hook/"trust/operator-cold"
        stock_scheduler=m.scheduler_inventory
        m.scheduler_inventory=lambda **kw:"e"*64  # explicit scheduler fixture; only boot/role/receipt use actual core
        if hasattr(self,"mirror_system"):
            # Physical scheduler tree, real stock DFS/bytes, only the empty systemd jobs response is projected.
            scanner=m._scheduler_inventory_rows
            m._scheduler_inventory_rows=lambda **kw:scanner(**{**kw,"roots":(self.mirror_system,),"at_spools":(self.home/"at-spool",),
                                                              "jobs":("/usr/bin/true",)})
            m.scheduler_inventory=stock_scheduler  # use the unmodified stock digest wrapper over the fixture scanner
        m.Control=lambda:original(policy=self.owner/"review",state=self.owner/"state", prepare=self.locks[0],deploy=self.locks[1],
              files={r:self.files[r] for r in ("menu","control","prepare","engine","maintenance")},
              labs=self.marker,machine=self.machine,boot=self.boot,workload=lambda:"d"*64,
              ingress=None if self.cold_fixture else self.ingress)

    @staticmethod
    def ingress():
        return "e"*64

    def inspect(self,request=None):
        return kit.inspect(request,now=lambda:NOW)

    def seed_slot(self,*,before_apply=lambda:None,before_publish=lambda _:None):
        with zipfile.ZipFile(io.BytesIO(self.parts["passive-package"])) as archive:
            inputs=[(n,archive.read(n+".py")) for n in ("live_wire","live_bundle","live_policy","live_slots")]
        with self.captured(inputs) as (wire,bundle,policy,slots):
            keys,pins=wire.authorities();body=self.parts["passive-package"];m,_=bundle.unpack(body)
            sig=(self.inbox/"gfctl-live-r4.pyz.sig").read_bytes()
            ctx={"host":H.copy(),"site":self.site,"site_sha256":kit.sha(kit.canonical(self.site)),
                 "keys":keys,"key_pins":pins,"observation":{"expires":NOW+100},"bundle_sha256":kit.sha(body),
                 "bundle":m,"package":body,"package_signature":sig}
            plan=slots.plan(ctx,"place",REQUEST,NOW+60,NOW)
            proof={"kind":"gfctl-live-placement-approval/1","scope":wire.SCOPE,"host_id":HOST,
                   "machine_sha256":H["machine_sha256"],"boot_sha256":H["boot_sha256"],"request_id":REQUEST,
                   "action":"place","plan_sha256":kit.sha(wire.canonical(plan)),"bundle_sha256":kit.sha(body),
                   "before":None,"target":kit.sha(body),"expires":NOW+60,"issued":NOW-1,
                   "writer_authorized":False,"activation_authorized":False}
            a=self.live/"fixture-action.json";a.write_bytes(wire.canonical(proof));self.sign(a,"live-operation","gfctl-live-placement-operation-v1")
            raw=a.read_bytes();s=Path(str(a)+".sig").read_bytes()
            before_apply()
            r=slots.apply((plan,ctx),raw,s,proof["plan_sha256"],lambda:(plan,ctx,raw,s),lambda:NOW,checkpoint=before_publish)
            self.assertEqual(slots.inspect_current()[0],"gen-"+proof["plan_sha256"])
            return self.slots/("slot-"+kit.sha(body))

    def seed_stage(self,*,apply=True):
        with self.captured((("manifest",self.parts["hooks-builder"]),("stage",self.parts["hooks-stage"]))) as (m,s):
            base=s.stock()
            site={"schema":1,"engine":"gf3-stock-same-host-release-v1","machine_sha256":s.site_facts()["machine_sha256"],
                  "source":self.index["source"],"sha256":{"menu":base["menu"],"maintenance":base["maintenance"],
                     **{r:kit.sha(self.parts["hooks-"+r]) for r in m.PAYLOAD}}}
            for r,(name,_) in m.PAYLOAD.items():(self.hooks_inbox/name).write_bytes(self.parts["hooks-"+r])
            mpath=self.hooks_inbox/"manifest.json";mpath.write_bytes(self.parts["hooks-material"])
            q=self.hooks_inbox/"review.json";q.write_bytes(s.canonical(site))
            ap={"kind":"gf3-same-host-hook-stage-approval/1","scope":s.SCOPE,**s.site_facts(),"source":self.index["source"],
               "package_sha256":kit.sha(mpath.read_bytes()),"review_sha256":kit.sha(q.read_bytes()),
               "legacy_sha256":kit.sha(s.canonical(base)),"writer_authorized":False,"install_authorized":False,
               "service_start":False,"request":REQUEST,"issued":NOW-1,"expires":NOW+60}
            a=self.hooks_inbox/"approval.json";a.write_bytes(s.canonical(ap))
            for p,r in ((mpath,"publisher"),(q,"site"),(a,"approval")):self.sign(p,"hooks-"+r,s.ROLES[r])
            confirmation=kit.sha(a.read_bytes())
            if apply:s.stage(confirmation,clock=lambda:NOW)
            return confirmation

    def seed_control(self,owner="v1",active=False):
        with self.native((("gfctl_fixture_exact_control",self.parts["hooks-control"]),)) as (c,):
            for r in ("prepare","engine","control"):self.files[r].write_bytes(self.parts["hooks-"+r])
            self.files["menu"].write_bytes(c.MENU_WRAPPER)
            review={"engine":c.ENGINE,"machine_sha256":kit.sha(("gf3-same-host-release-v1:"+"b"*32).encode()),
                    "schema":1,"source":self.index["source"],"sha256":{r:kit.sha(self.files[r].read_bytes()) for r in c.FILES}}
            c.write_state(self.owner/"review",review)
            ledger={"kind":c.SCHEMA,"review":c.digest(review),"owner":owner,"generation":int(owner=="v2"),"active":None,"requests":{}}
            if owner=="v2":
                ledger["requests"]["a"*32]={"action":"activate-v2","target":None,"generation":0,
                    "boot":self.boot.read_text().strip(),"issued":NOW-1,"approval":"b"*64,"status":"applied"}
            if active:
                ledger["active"]="c"*32
                ledger["requests"]["c"*32]={"action":"deploy","target":"e"*40,"generation":int(owner=="v2"),
                    "boot":self.boot.read_text().strip(),"issued":NOW-1,"approval":"b"*64,"status":"live-intent"}
            c.write_state(self.owner/"state",ledger)

    def snapshot(self):
        return {p.relative_to(self.home).as_posix():(p.lstat().st_ino,p.lstat().st_mtime_ns,
                  kit.sha(p.read_bytes()) if p.is_file() and not p.is_symlink() else None)
                for p in self.home.rglob("*") if not self.keys in p.parents}

    def phase(self,action,**kw):
        raw=self.parts["transactions"]
        with self.native((("gfctl_setup_transactions",raw),)) as (tx,):
            return tx.perform(kit,SimpleNamespace(action=action,**kw),kit.sha((self.inbox/"kit.json").read_bytes()),
                              clock=lambda:NOW)

    def test_precold_mirror_exact_scheduler_delta_and_no_postcommission_reseal(self):
        import fcntl
        self.seed_slot();self.cold_fixture=True;self.fixture_rescue=True
        base=self.home/"mirror-lab";self.mirror_system=base/"system";wants=self.mirror_system/"multi-user.target.wants"
        wants.mkdir(parents=True);(base/"helpers").mkdir();root=base/"volumes/gf3-data/_data";root.mkdir(parents=True)
        for f in (self.startup/"enrolled-volume",root/".gfctl-volume-id"):f.write_bytes(b"a"*32+b"\n")
        db=root/"SQLite.db";db.write_bytes(b"synthetic untouched SQLite canary");saved=(db.stat().st_ino,db.stat().st_ctime_ns,db.read_bytes())
        tracker=self.mirror_system/"zz-foreign.service";tracker.write_bytes(b"original");tracker.chmod(0o644)
        # Its sort position tests real insertion before the z unit and beneath the earlier wants directory.
        proposal=self.phase("mirror-plan",request=REQUEST);self.assertNotEqual(proposal["scheduler_before"],proposal["scheduler_after"])
        with self.native((("ctrl_baseline",self.parts["hooks-control"]),)) as (c,):
            before_rows=[[str(self.mirror_system),"directory",0o755],[str(wants),"directory",0o755],
                         [str(tracker),"file",0o644,kit.sha(b"original")]]
            # Use explicit modes to make invariant independent of the test process umask.
            before_rows[0][2]=self.mirror_system.stat().st_mode&0o777;before_rows[1][2]=wants.stat().st_mode&0o777
            self.assertEqual(proposal["kind"],"gfctl-existing-v1-precold-mirror-change/3")
            self.assertEqual(proposal["scheduler_before"],c.scheduler_profile_digest(before_rows))
            self.assertEqual(c.scheduler_inventory(roots=(self.mirror_system,),at_spools=(),jobs=("/usr/bin/true",)),
                             proposal["scheduler_before"])
            old_before=c.digest(before_rows);self.assertNotEqual(proposal["scheduler_before"],old_before)
            old_v2_before=c.digest(["gf3-same-host-scheduler/2",before_rows])
        with self.native((("projection",self.parts["transactions"]),("mirror",self.parts["mirror-worker"]))) as (tx,m):
            after_rows=tx.mirror_scheduler_after(before_rows,self.mirror_system/m.SERVICE,wants/m.SERVICE,m.UNIT,"place")
        self.assertEqual(proposal["scheduler_after"],c.scheduler_profile_digest(after_rows))
        old_after=c.digest(after_rows);self.assertNotEqual(proposal["scheduler_after"],old_after)
        old_v2_after=c.digest(["gf3-same-host-scheduler/2",after_rows])
        inbox=self.hook/"inbox/workload-mirror";inbox.mkdir(parents=True);action=inbox/"action.json"
        def sign(plan,namespace="gfctl-v2-existing-v1-precommission-mirror-v1"):
            payload=kit.canonical(plan);action.write_bytes(payload);self.sign(action,"hooks-site",namespace);return kit.sha(payload)
        def apply(phase,payload):
            return self.phase(phase,request=REQUEST,confirm=payload)
        for discarded in ({**proposal,"kind":"gfctl-existing-v1-precold-mirror-change/2"},
                          {**proposal,"scheduler_before":old_before,"scheduler_after":old_after},
                          {**proposal,"scheduler_before":old_v2_before,"scheduler_after":old_v2_after}):
            with self.subTest(discarded=discarded["kind"]), self.assertRaisesRegex(ValueError,"foreign-precold-mirror-grant"):
                apply("mirror-place",sign(discarded))
            self.assertFalse(any(os.path.lexists(p) for p in (base/"helpers/mirror",self.mirror_system/m.SERVICE,
                                                              wants/m.SERVICE,base/"private")))
            self.assertEqual(saved,(db.stat().st_ino,db.stat().st_ctime_ns,db.read_bytes()))
        h=sign(proposal,"gfctl-v2-existing-v1-mirror-change-v1")
        with self.assertRaises(ValueError):apply("mirror-place",h)
        h=sign(proposal);self.assertFalse((base/"helpers/mirror").exists())
        self.fixture_rescue=False
        with self.assertRaises(ValueError):apply("mirror-place",h)
        self.fixture_rescue=True;tracker.write_bytes(b"changed")
        with self.assertRaises(ValueError):apply("mirror-place",h)
        tracker.write_bytes(b"original")
        with self.locks[0].open("rb") as f:
            fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
            with self.assertRaises(ValueError):apply("mirror-place",h)
        queue=self.home/"at-spool";queue.mkdir();(queue/"queued-job").write_text("pending")
        with self.assertRaises(ValueError):apply("mirror-place",h)
        (queue/"queued-job").unlink();queue.rmdir()
        # Missing /run lock is permissible only in the signed closed rescue execution, never in the proposal.
        self.locks[1].unlink();self.assertEqual(self.phase("mirror-plan",request=REQUEST),proposal);self.assertFalse(self.locks[1].exists())
        rc=apply("mirror-place",h);self.assertTrue(self.locks[1].exists())
        self.assertEqual(rc["result"],"FIXED_READONLY_MIRROR_FILES_PLACED");self.assertFalse(rc["service_started"])
        self.assertFalse(rc["normal_boot_mount_verified"]);self.assertEqual(rc["scheduler_sha256"],proposal["scheduler_after"])
        wd=self.phase("mirror-withdraw-plan",request=REQUEST)
        self.assertEqual((wd["scheduler_before"],wd["scheduler_after"]),(proposal["scheduler_after"],proposal["scheduler_before"]))
        with self.assertRaises(ValueError):apply("mirror-withdraw",h)
        self.assertEqual(apply("mirror-withdraw",sign(wd))["scheduler_sha256"],proposal["scheduler_before"])
        self.assertEqual(apply("mirror-place",sign(proposal))["scheduler_sha256"],proposal["scheduler_after"])
        # Retained valid unit/link/volume do not grant any filesystem action after real Control is present, even owner=v1.
        self.seed_control(owner="v1")
        h=sign(wd)
        with self.assertRaisesRegex(ValueError,"only-before-first-cold"):self.phase("mirror-withdraw",request=REQUEST,confirm=h)
        self.assertTrue((base/"helpers/mirror").exists());self.assertEqual(saved,(db.stat().st_ino,db.stat().st_ctime_ns,db.read_bytes()))

    def test_signed_phase_chain_without_duplicate_payloads_or_owner_change(self):
        # The native passive slot and original operation receipt are placed by real live_slots.apply under test keys.
        self.seed_slot();self.cold_fixture=True;self.fixture_rescue=False
        cold=self.hook/"trust/operator-cold"
        key=(self.hook/"trust/site").read_bytes().split()[-1]
        cold.write_bytes(b'gf3-operator-cold namespaces="gf3-same-host-operator-commission-v1" ssh-ed25519 '+key+b'\n')
        confirm=self.seed_stage(apply=False)
        # Native inbox needs only the independent site review/approval now.
        for n in ("manifest.json","manifest.json.sig","gf3_prepare_release.py","gf3_release.py","gf3_same_host_control.py"):
            (self.hooks_inbox/n).unlink()
        with self.assertRaisesRegex(ValueError,"stage-request-mismatch"):
            self.phase("stage",request="7"*32,confirm=confirm)
        self.assertFalse(any(self.staged.iterdir()))
        self.assertFalse(self.phase("stage",request=REQUEST,confirm=confirm)["readback_only"])
        self.assertTrue(self.phase("stage",request=REQUEST,confirm=confirm)["readback_only"])
        with self.assertRaisesRegex(ValueError,"not-in-private-rescue"):
            self.phase("cold-challenge",request=REQUEST)
        self.fixture_rescue=True
        self.assertEqual(self.phase("cold-status",request=REQUEST)["result"],"COLD_STOCK_V1_UNTOUCHED")
        with self.assertRaisesRegex(ValueError,"verify-signed-startup-enrollment"):self.phase("cold-challenge",request=REQUEST)
        self.assertEqual(self.inspect(REQUEST)["sequence"]["next"],"verify-signed-startup-enrollment-before-first-cold")
        import sqlite3
        base=self.home/"mirror-lab";self.mirror_system=base/"system";(self.mirror_system/"multi-user.target.wants").mkdir(parents=True)
        (base/"helpers").mkdir();self.daily_data=base/"volumes/gf3-data/_data";self.daily_data.mkdir(parents=True)
        db=self.daily_data/"SQLite.db"
        with sqlite3.connect(db) as cn:cn.execute("CREATE TABLE protected_state(v TEXT)")
        self.fixture_rescue=False  # existing, observed normal-boot operator; no cold role or mirror yet
        ebox=self.hook/"inbox/startup-identity";ebox.mkdir(parents=True)
        scan=self.phase("startup-enroll-plan",request=REQUEST);ep=ebox/"initial.json";ep.write_bytes(kit.canonical(scan))
        self.sign(ep,"hooks-site","gf3-existing-v1-startup-volume-identity-v1")
        self.phase("startup-enroll",request=REQUEST,confirm=kit.sha(ep.read_bytes()))
        self.fixture_rescue=True;self.boot.write_text("55555555-4444-3333-2222-111111111111\n")
        with self.assertRaisesRegex(ValueError,"place-exact-private-mirror"):self.phase("cold-challenge",request=REQUEST)
        mbox=self.hook/"inbox/workload-mirror";mbox.mkdir();mp=mbox/"action.json"
        mplan=self.phase("mirror-plan",request=REQUEST);mp.write_bytes(kit.canonical(mplan))
        self.sign(mp,"hooks-site","gfctl-v2-existing-v1-precommission-mirror-v1")
        self.phase("mirror-place",request=REQUEST,confirm=kit.sha(mp.read_bytes()))
        self.assertFalse((base/"private").exists())  # normal boot has not happened
        # A same-byte DB replacement and a genuine signature for another purpose must both refuse even before a proposal.
        saved=self.home/"saved.db";db.rename(saved);db.write_bytes(saved.read_bytes())
        with self.assertRaisesRegex(ValueError,"verify-signed-startup-enrollment"):self.phase("cold-challenge",request=REQUEST)
        db.unlink();saved.rename(db)
        self.sign(ep,"hooks-site","gf3-same-host-managed-hooks-site-v1")
        with self.assertRaisesRegex(ValueError,"verify-signed-startup-enrollment"):self.phase("cold-challenge",request=REQUEST)
        self.sign(ep,"hooks-site","gf3-existing-v1-startup-volume-identity-v1")
        real_open=os.open
        def no_db_open(path,*args,**kw):
            if os.fsdecode(path) in ("SQLite.db",str(db)):raise AssertionError("cold guard must never open the database")
            return real_open(path,*args,**kw)
        with patch.object(os,"open",side_effect=no_db_open):
            self.assertEqual(self.inspect(REQUEST)["daily_management"]["first_cold_inputs"]["state"],"exact-precold-inputs-verified")
            challenge=self.phase("cold-challenge",request=REQUEST)
        self.assertEqual(challenge["kind"],"gf3-same-host-cold-commission/3")
        self.assertEqual(challenge["scheduler_sha256"],mplan["scheduler_after"])
        cp=self.hooks_inbox/"operator-cold.json";cp.write_bytes(kit.canonical(challenge))
        self.sign(cp,"hooks-site","gf3-same-host-operator-commission-v1")
        parked=self.home/"saved-generation";gen=self.startup/"enrolled-generation";auth=kit.sha(cp.read_bytes())
        self.before_native_daily_apply=lambda:gen.rename(parked)  # after outer gate, before native takes both locks
        with self.assertRaisesRegex(ValueError,"verify-signed-startup-enrollment"):self.phase("cold-publish",request=REQUEST,confirm=auth)
        self.assertFalse((self.owner/"gfctl-operator-commissioning.incomplete").exists());parked.rename(gen)
        self.before_native_daily_apply=lambda:None
        def power_loss(phase):
            if phase=="hold":raise RuntimeError("interrupted-after-authenticated-native-hold")
        self.daily_checkpoint=power_loss
        with self.assertRaisesRegex(RuntimeError,"interrupted-after-authenticated"):self.phase("cold-publish",request=REQUEST,confirm=auth)
        # The saved original signed grant must still be recoverable without the new daily first-publication rule.
        gen.rename(parked);self.daily_checkpoint=lambda phase:None
        self.assertEqual(self.phase("cold-publish",request=REQUEST,confirm=auth)["owner"],"v1");parked.rename(gen)
        self.assertEqual(self.phase("cold-status",request=REQUEST)["result"],"COLD_PUBLICATION_COMPLETE_V1_ONLY")
        with self.assertRaisesRegex(ValueError,"post-reboot-idle"):self.phase("operator-plan")
        self.fixture_rescue=False;self.boot.write_text("99999999-2222-3333-4444-555555555555\n")
        proposal=self.phase("operator-plan")
        self.assertEqual(proposal["source_sha"],self.index["source"]);self.assertFalse(proposal["grants_writer"])
        directory=self.hooks_inbox/"operator-console-v1";directory.mkdir()
        path=directory/"admission.json";path.write_bytes(kit.canonical(proposal));path.chmod(0o600)
        self.sign(path,"hooks-site","gf3-same-host-operator-entry-v2");path.with_suffix(".json.sig").chmod(0o600)
        with self.assertRaises(ValueError):self.phase("operator-place",confirm="0"*64)
        self.assertFalse(self.operator.exists());self.assertFalse(os.path.lexists(self.opalias))
        h=kit.sha(path.read_bytes());result=self.phase("operator-place",confirm=h)
        self.assertEqual(result["result"],"OPERATOR_ENTRY_PLACED_NO_HANDOVER")
        self.assertEqual(self.opalias.readlink(),self.operator/"bin/gfctl")
        self.assertEqual(self.phase("operator-place",confirm=h)["result"],"OPERATOR_ENTRY_ALREADY_PLACED_NO_HANDOVER")
        after=self.inspect()
        self.assertEqual(after["hooks"]["installed"]["owner"],"v1")
        self.assertEqual(after["operator"]["state"],"exact-operator-entry-verified")

    @staticmethod
    def add_default_acl(path):
        # Linux ACL xattr v2: named user 0 in a single-UID mapped namespace, read mask.
        # This is set only by the fixture on its own newly created directory.
        acl=struct.pack("<I",2)+b"".join(struct.pack("<HHI",tag,perm,uid) for tag,perm,uid in
                ((1,7,0xffffffff),(2,4,0),(4,5,0xffffffff),(16,5,0xffffffff),(32,5,0xffffffff)))
        os.setxattr(path,"system.posix_acl_default",acl,follow_symlinks=False)
        return os.getxattr(path,"system.posix_acl_default",follow_symlinks=False)

    def test_acl_parent_refuses_signed_inspect_plan_and_apply_before_namespace_or_claim(self):
        opt=self.home/"private-opt";opt.mkdir(mode=0o755);self.slots=opt/"selected"
        acl=self.add_default_acl(opt)
        self.assertEqual(self.inspect()["passive"]["runtime"],{"state":"blocked","reason":"unexpected-placement-acl"})
        self.assertFalse(any(opt.iterdir()))
        with self.assertRaisesRegex(ValueError,"unexpected-placement-acl"):self.seed_slot()
        self.assertFalse(any(opt.iterdir()));self.assertEqual(os.getxattr(opt,"system.posix_acl_default"),acl)
        os.removexattr(opt,"system.posix_acl_default")  # fixture-only; product never touches existing ACL
        with self.assertRaisesRegex(ValueError,"unexpected-placement-acl"):
            self.seed_slot(before_apply=lambda:self.add_default_acl(opt))
        self.assertFalse(any(opt.iterdir()));self.assertEqual(os.getxattr(opt,"system.posix_acl_default"),acl)

    def test_acl_before_live_slot_rename_refuses_unpublished_stage_and_keeps_durable_claim(self):
        opt=self.home/"private-opt";opt.mkdir(mode=0o755);self.slots=opt/"selected"
        def inherited(phase):
            if phase=="before-directory-publish":
                stage,=self.slots.glob(".stage-*")
                self.add_default_acl(stage/"lib")
        with self.assertRaisesRegex(ValueError,"unexpected-placement-acl"):self.seed_slot(before_publish=inherited)
        self.assertFalse(os.path.lexists(self.slots/"current"))
        self.assertEqual({p.name for p in self.slots.iterdir()},{"claim-"+REQUEST+".json"})

    def test_exact_signed_operator_acl_refusals_before_and_after_atomic_placement(self):
        opt=self.home/"private-opt";opt.mkdir(mode=0o755);self.slots=opt/"selected";self.operator=opt/"operator"
        self.seed_slot();self.seed_control()
        directory=self.hooks_inbox/"operator-console-v1";directory.mkdir()
        path=directory/"admission.json"
        mods=(("gfctl_inspected_operator",self.parts["operator-entry"]),("gfctl_inspected_entry_install",self.parts["operator-installer"]))
        with self.captured(mods) as (op,inst):
            payload=self.parts["operator-entry"];doc=inst.proposal(payload,vars(op))
            path.write_bytes(kit.canonical(doc));path.chmod(0o600)
            self.sign(path,"hooks-site","gf3-same-host-operator-entry-v2");path.with_suffix(".json.sig").chmod(0o600)
            confirmation=kit.sha(path.read_bytes())
            saved_acl=self.add_default_acl(opt)
            with self.assertRaisesRegex(ValueError,"unexpected-operator-placement-parent-acl"):inst.proposal(payload,vars(op))
            with self.assertRaisesRegex(ValueError,"unexpected-operator-placement-parent-acl"):
                inst.place(payload,vars(op),expected=doc,confirm=confirmation)
            self.assertEqual({p.name for p in opt.iterdir()},{"selected"})
            self.assertFalse(os.path.lexists(self.opalias));self.assertEqual(os.getxattr(opt,"system.posix_acl_default"),saved_acl)
            os.removexattr(opt,"system.posix_acl_default")  # exact private test parent only
            original=inst.flush_dir
            def inject_unpublished(p):
                original(p)
                if p.parent==opt and p.name.startswith(".gfctl-operator-stage-"):self.add_default_acl(p/"bin")
            with patch.object(inst,"flush_dir",side_effect=inject_unpublished):
                with self.assertRaisesRegex(ValueError,"unexpected-operator-placement-directory-acl"):
                    inst.place(payload,vars(op),expected=doc,confirm=confirmation)
            self.assertEqual({p.name for p in opt.iterdir()},{"selected"})
            self.assertFalse(os.path.lexists(self.opalias))
            def inject_published(p):
                original(p)
                if p==opt and self.operator.exists():self.add_default_acl(self.operator/"bin")
            with patch.object(inst,"flush_dir",side_effect=inject_published):
                with self.assertRaisesRegex(ValueError,"unexpected-operator-placement-directory-acl"):
                    inst.place(payload,vars(op),expected=doc,confirm=confirmation)
            self.assertFalse(os.path.lexists(self.opalias))
            self.assertEqual(os.getxattr(self.operator/"bin","system.posix_acl_default"),saved_acl)
            with self.assertRaisesRegex(ValueError,"unexpected-operator-placement-directory-acl"):
                inst.place(payload,vars(op),expected=doc,confirm=confirmation)
            self.assertEqual(os.getxattr(self.operator/"bin","system.posix_acl_default"),saved_acl)
            self.assertFalse(os.path.lexists(self.opalias))
            os.removexattr(self.operator/"bin","system.posix_acl_default")  # simulate clean LAB repair, never prod
            self.assertEqual(inst.place(payload,vars(op),expected=doc,confirm=confirmation),"OPERATOR_ENTRY_ALREADY_PLACED_NO_HANDOVER")
            self.assertTrue(op.checked_command());self.assertEqual(op.read(op.ENTRY,32768,0o700),payload)

    def test_exact_signed_material_untouched_legacy_and_no_writes(self):
        a=self.snapshot();r=self.inspect();self.assertEqual(a,self.snapshot())
        self.assertEqual(r["source"],self.index["source"])
        self.assertEqual(r["hooks"]["installed"]["state"],"known-untouched-v1")
        self.assertEqual(r["hooks"]["publisher_signature"],"verified")
        self.assertEqual(r["passive"]["enrollment"],"verified")
        self.assertEqual(r["passive"]["runtime"]["state"],"absent")
        self.assertEqual(r["sequence"]["next"],"passive-placement-plan-separate-v1-observation-and-approval")
        self.assertFalse(any(r[k] for k in kit.READ_ONLY))

    def test_missing_native_passive_or_wrong_outer_scope_is_not_swallowed(self):
        (self.inbox/"gfctl-live-r4.pyz.sig").unlink()
        with self.assertRaises(FileNotFoundError):self.inspect()
        self.sign(self.inbox/"gfctl-live-r4.pyz","live-release",kit.RELEASE_NS)
        self.sign(self.inbox/"kit.json","live-release",kit.RELEASE_NS)
        with self.assertRaisesRegex(kit.Stop,"signature-refused"):self.inspect()

    def test_matching_outer_signature_still_refuses_wrong_source_lineage(self):
        i={**self.index,"source":"f"*40}
        (self.inbox/"kit.json").write_bytes(kit.canonical(i));self.sign(self.inbox/"kit.json","live-release",kit.KIT_NS)
        with self.assertRaisesRegex(kit.Stop,"mixed-passive-source"):self.inspect()

    def test_detached_hook_authority_and_unknown_menu_are_separate_blockers(self):
        (self.inbox/"hooks-manifest.json.sig").unlink()
        r=self.inspect()
        self.assertEqual(r["hooks"]["stage"],"managed-publisher-proof-required")
        self.assertEqual(r["hooks"]["installed"]["reason"],"managed-publisher-proof-required")
        self.sign(self.inbox/"hooks-manifest.json","hooks-publisher","gf3-same-host-managed-hooks-publisher-v1")
        self.files["menu"].write_text("#!/bin/sh\nexit 0\n")
        r=self.inspect();self.assertEqual(r["hooks"]["installed"]["reason"],"unrecognized-existing-v1-tooling")

    def test_changing_one_runtime_byte_refuses_operator_or_withdrawal_plan(self):
        slot=self.seed_slot()
        t=self.inspect()
        self.assertEqual(t["passive"]["runtime"]["state"],"exact-runtime-verified")
        self.assertEqual(t["sequence"]["next"],"separate-managed-hooks-stage-plan")
        f=slot/"lib/gfctl/__init__.py"
        f.chmod(0o644);f.write_bytes(f.read_bytes()+b"# unexpected bytes")
        t=self.inspect();self.assertEqual(t["passive"]["runtime"]["state"],"blocked")
        self.assertEqual(t["sequence"]["next"],"inspect-foreign-or-unverified-passive-slot")

    def test_existing_owner_and_unresolved_request_never_authorize_activation_withdrawal_or_rebind(self):
        self.seed_slot();self.seed_control("v2")
        a=self.snapshot();r=self.inspect(REQUEST);self.assertEqual(a,self.snapshot())
        self.assertEqual(r["hooks"]["installed"]["owner"],"v2")
        self.assertEqual(r["operator"]["state"],"separate-operator-placement-signature-required")
        self.assertEqual(r["sequence"]["next"],"separate-return-v1-plan-first")
        self.assertEqual(r["sequence"]["withdrawal"],"not-proposed-for-managed-layout")
        self.operator.mkdir()
        r=self.inspect();self.assertEqual(r["operator"]["state"],"operator-existing-foreign-or-rebind-not-available")
        self.seed_control("v2",active=True)
        r=self.inspect();self.assertEqual(r["sequence"]["next"],"read-exact-existing-receipt-no-replay")
        self.assertEqual(r["sequence"]["withdrawal"],"blocked")

    def test_exact_native_staged_receipt_then_reports_real_closed_rescue_not_proven(self):
        self.seed_slot();self.seed_stage()
        a=self.snapshot();r=self.inspect(REQUEST);self.assertEqual(a,self.snapshot())
        self.assertEqual(r["hooks"]["stage"],"exact-signed-stage-found")
        self.assertEqual(r["hooks"]["cold"]["state"],"blocked")
        self.assertEqual(r["sequence"]["next"],"verify-signed-startup-enrollment-before-first-cold")
        self.assertFalse(r["activation_authorized"])
        wrong=self.inspect("2"*32)
        self.assertEqual(wrong["hooks"]["stage"],"matching-signed-stage-not-found")

    def test_startup_artifact_presence_is_not_a_qualification(self):
        before=self.inspect()["daily_management"]["startup"]
        self.assertEqual(before["state"],"requires-independent-startup-enrollment")
        for p in (self.startup,):
            for name in kit.STARTUP_NAMES:(p/name).write_text("no trust\n")
        kit.STARTUP_VOLUME.symlink_to(self.owner/"does-not-exist")
        result=self.inspect()["daily_management"]["startup"]
        self.assertEqual(result["state"],"present-unverified-until-exact-native-deploy")
        self.assertFalse(result["qualification_verified"])

    def test_no_private_keys_database_media_or_host_scope_in_built_kit(self):
        names={p.name for p in self.inbox.iterdir()}
        self.assertEqual(names, {row[0] for row in kit.PARTS.values()}|{"kit.json","kit.json.sig",
            "gfctl-live-r4.pyz.sig","hooks-manifest.json.sig"})
        allowed_policy=("kit.json","hooks-manifest.json")
        for name in allowed_policy:
            self.assertFalse(any(k in (self.inbox/name).read_bytes() for k in (b'"approval":',b'"enrollment":',
                        b'"machine_sha256":',b'"payload_signature":',b'"private_key":')))
        for p in self.inbox.iterdir():
            if p.is_file():self.assertFalse(p.read_bytes().startswith(b"-----BEGIN OPENSSH PRIVATE KEY-----"))
        with zipfile.ZipFile(io.BytesIO(self.parts["passive-package"])) as body:
            for n in body.namelist():
                if n.endswith(".whl"):
                    with zipfile.ZipFile(io.BytesIO(body.read(n))) as bundle:
                        self.assertFalse(any(x.lower().endswith((".sqlite",".sqlite3",".db",".gif",".pem",".pfx",".key",".env"))
                                             for x in bundle.namelist()))
        (self.inbox/"unexpected.env").write_text("fixture, never loaded")
        with self.assertRaisesRegex(kit.Stop,"foreign-kit-inbox-member"):self.inspect()

    def test_kit_tampering_symlink_and_lingering_lab_marker_fail_closed(self):
        p=self.inbox/"gfctl";p.write_bytes((p.read_bytes()+b"# drift"))
        with self.assertRaisesRegex(kit.Stop,"kit-member-byte-mismatch"):self.inspect()
        p.unlink();p.symlink_to(self.setup)
        with self.assertRaises(OSError):self.inspect()
        self.marker[0].symlink_to(self.etc/"disabled-path")
        with self.assertRaisesRegex(kit.Stop,"disposable-identity-refused"):self.inspect()


@unittest.skipUnless(sys.platform=="linux" and os.geteuid()==0,"needs isolated mapped-root Linux")
class FixedEntryTest(unittest.TestCase):
    def test_real_fixed_cli_disposable_refusal_and_no_apply_verb(self):
        # Actual installed path in new private mounts; never mask the live /etc or /usr/local.
        script=r'''
mount --make-rprivate /
for p in /etc /var /usr/local; do mount -t tmpfs -o nosuid,nodev,mode=755 tmpfs "$p"; done
grep -q ' /etc .* - tmpfs ' /proc/self/mountinfo
grep -q ' /usr/local .* - tmpfs ' /proc/self/mountinfo
mkdir -p /usr/local/libexec /etc/gfctl-r4
cp "$1" /usr/local/libexec/gfctl-v2-setup; chmod 755 /usr/local/libexec/gfctl-v2-setup
printf '%s\n' fixture >/etc/gfctl-r4/disposable-v1.json
id=11111111111111111111111111111111
digest=$id$id
set +e
for step in "passive-plan --request $id" "passive-place --request $id --expires 90 --confirm $digest" "stage --request $id --confirm $digest" "cold-challenge --request $id" "cold-publish --request $id --confirm $digest" "cold-status --request $id" "operator-plan" "operator-place --confirm $digest" "startup-enroll-plan --request $id" "startup-enroll --request $id --confirm $digest" "mirror-plan --request $id" "mirror-place --request $id --confirm $digest" "mirror-withdraw-plan --request $id" "mirror-withdraw --request $id --confirm $digest"; do
  /usr/local/libexec/gfctl-v2-setup $step
  [ "$?" = 3 ] || exit 4
done
/usr/local/libexec/gfctl-v2-setup inspect
rc=$?
/usr/local/libexec/gfctl-v2-setup apply >/dev/null 2>/dev/null
invalid=$?
set -e
[ "$rc" = 3 ] && [ "$invalid" = 2 ] && [ ! -e /var/lib/gfctl-v2-existing-v1-kit ]
'''
        q=subprocess.run(("/usr/bin/unshare","--mount","--net","/bin/sh","-eu","-c",script,"fixed-path",
                          str(HERE/"preflight.py")),capture_output=True,timeout=10)
        self.assertEqual(q.returncode,0,q.stderr.decode(errors="replace")[-1400:])
        rows=list(map(json.loads,q.stdout.splitlines()))
        self.assertEqual(len(rows),15)
        self.assertEqual({x["phase"] for x in rows[:-1]},{"passive-plan","passive-place","stage","cold-challenge",
                                                          "cold-publish","cold-status","operator-plan","operator-place","startup-enroll-plan",
                    "startup-enroll","mirror-plan","mirror-place","mirror-withdraw-plan","mirror-withdraw"})
        for r in rows:
            self.assertEqual(r["reason"],"disposable-identity-refused");self.assertFalse(r["activation_authorized"])
        self.assertFalse(rows[-1]["writes"])


if __name__=="__main__":
    unittest.main()
