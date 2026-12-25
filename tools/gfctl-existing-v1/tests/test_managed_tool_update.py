"""Private root/mount/network ns; real tool, OpenSSH, slots/claims/locks. Synthetic stock-host ingress and scheduler."""
from contextlib import contextmanager, closing
import errno
import fcntl
import json
import runpy
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import sys
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parent))
import test_tool_update as base
from test_tool_update import f,k,tx,RID0,RID1,RID2,SCOPE
REAL_WALL=time.time

@unittest.skipUnless(os.geteuid()==0 and f.MATERIAL and base.NEXT,"requires disposable mapped root, founding kit + title successor")
class ManagedView(unittest.TestCase):
    protected_state=base.SignedPassiveUpgrade.protected_state
    def phase(self,action,rid=RID0,confirm=None,checkpoint=lambda _:None):
        return tx.tool_phase(k,SimpleNamespace(action=action,request=rid,confirm=confirm),
            k.captured_kit(self.previous),k.captured_kit(),clock=lambda:REAL_WALL()+self.realtime_offset if self.physical_clocks else self.wall,checkpoint=checkpoint)

    installed_identity=base.SignedPassiveUpgrade.installed_identity
    def setUp(self):
        self.wall=f.NOW;self.mono=0.;self.after_offer=lambda row:None;self.on_sleep=lambda:None
        self.last_offer=None;self.physical_clocks=False
        base.SignedPassiveUpgrade.setUp(self)
        x=self.fx;new=x.index,x.parts;x.index,_,x.parts=self.old
        x.seed_control("v2");x.index,x.parts=new
        self.lock=x.owner/"gfctl-operator-entry.lock";self.lock.touch(mode=0o600)
        pair=[("gfctl_inspected_operator",self.old[2]["operator-entry"]),("gfctl_inspected_entry_install",self.old[2]["operator-installer"])]
        with self.capture(pair) as (op,inst):
            self.cap=inst.INBOX/"admission.json";self.cap.parent.mkdir()
            d=inst.proposal(self.old[2]["operator-entry"],vars(op));self.save_cap(d)
            self.assertEqual(inst.place(self.old[2]["operator-entry"],vars(op),expected=d,confirm=k.sha(k.canonical(d))),"OPERATOR_ENTRY_PLACED_NO_HANDOVER")
        self.before=self.protected_state();self.ledger=(x.owner/"state").read_bytes()
        self.logs=(x.operator/"admission.json").read_bytes(),(x.owner/"review").read_bytes()
    @contextmanager
    def capture(self,items):
        with base.SignedPassiveUpgrade.capture(self,items) as modules:
            for (name,_),m in zip(items,modules):
                if name=="gfctl_inspected_operator":m.OP_KEY=self.fx.live/"trust/operation"
                if name=="gfctl_inspected_entry_install":
                    real_start=REAL_WALL();epoch=self.wall
                    def nap(t):
                        if self.physical_clocks:time.sleep(t);self.wall=epoch+REAL_WALL()-real_start
                        else:self.wall+=t;self.mono+=t
                        self.on_sleep()
                    m._monotonic=(time.monotonic if self.physical_clocks else lambda:self.mono);m._sleep=nap
                    def receive(row):
                        if row["result"]=="SIGN_NEW_MANAGED_TITLE_PROPOSALS":
                            self.last_offer=row;self.after_offer(row)
                    m._offer=receive
            yield modules
    def save_cap(self,doc,role="hooks-site"):
        self.cap.write_bytes(k.canonical(doc));self.cap.chmod(0o600)
        self.fx.sign(self.cap,role,"gf3-same-host-operator-entry-v2");self.cap.with_suffix(".json.sig").chmod(0o600)
    def signed(self,verb="managed-self-update",rid=RID0,role="live-operation",wrong=None,site="hooks-site"):
        preview=self.phase(verb+"-plan",rid);h=preview["preparation_sha256"]
        self.assertEqual(h,k.sha(k.canonical(preview["preview"])));self.assertNotIn("operator_proposal",preview)
        def accept(row):
            a=self.fx.live/"approval.json";raw=row["operation_proposal"].copy()
            if wrong:raw.update(wrong)
            a.write_bytes(k.canonical(raw));self.fx.sign(a,role,SCOPE.format("operation"))
            self.save_cap(row["operator_proposal"],site)
        self.after_offer=accept;return h
    def version(self,menu_title=None):
        # Actual installed fixed entry, private /etc,/opt,/usr/local, unmodified SYS/PTY/SSHSIG code.
        (self.fx.home/"private-root").mkdir(exist_ok=True)
        shell="""mount --make-rprivate /
root="$1/private-root";mount -t tmpfs -o mode=755,nodev,nosuid tmpfs "$root"
cd "$root"
mkdir -p etc/gfctl etc/gfctl-v2-live-placement/trust etc/gfctl-v2-managed-hooks/trust opt/gfctl-v2-live-tool opt/gfctl-v2-operator usr/local/bin usr/local/libexec/gf3 proc dev
for d in bin sbin lib lib64 share; do mkdir -p "usr/$d";mount --bind "/usr/$d" "usr/$d";mount -o remount,bind,ro "usr/$d"; done
for d in bin sbin lib lib64; do ln -s "usr/$d" "$d"; done
mount --rbind /dev dev; mount -t proc -o ro,nosuid,nodev,noexec proc proc
mount --bind "$1/selected" opt/gfctl-v2-live-tool
mount --bind "$1/operator" opt/gfctl-v2-operator
ln -s /opt/gfctl-v2-operator/bin/gfctl usr/local/bin/gfctl-v2
cp "$1/machine" etc/machine-id; cp -p "$1/owner/review" etc/gfctl/same-host-release-review.json
cp "$1/hooks/trust/site" etc/gfctl-v2-managed-hooks/trust/site
cp "$1/live/trust/operation" etc/gfctl-v2-live-placement/trust/operation
cp "$1/legacy/control" usr/local/libexec/gf3/gf3_same_host_control.py; cp "$1/legacy/prepare" usr/local/libexec/gf3/gf3_prepare_release.py
printf 'root:x:0:0:fixture:/root:/bin/sh\\n' >etc/passwd; printf 'root:x:0:\\n' >etc/group
mkdir -p opt/gf/ops var/lib/gf3-deploy run/lock
cp "$1/legacy/menu" opt/gf/ops/gfctl; cp "$1/legacy/engine" usr/local/libexec/gf3/gf3_release.py; cp "$1/legacy/maintenance" usr/local/libexec/gf3/gf3_maintenance.py
cp -p "$1/owner/state" var/lib/gf3-deploy/gfctl-same-host-control.json
if [ "$2" != VERSION ]; then exec /usr/bin/python3 -B "$1/physical-menu.py" "$root" "$2" "$3"; fi
exec /usr/bin/script -qefc "TERM=xterm-256color /usr/sbin/chroot '$root' /usr/local/bin/gfctl-v2 --tool-version" /dev/null"""
        probe=self.fx.home/"physical-menu.py";probe.write_text("""import json,sys,runpy
from pathlib import Path
h=runpy.run_path(sys.argv[3])
root=Path(sys.argv[1]);title=sys.argv[2];slot=[ "/usr/local/bin/gfctl-v2" ]
rc,buf=h["pty_command"](root,slot,[(title.encode(),b"11"),("Деплой не розпочато".encode(),b"b"),
                                  ("Операцію не підтверджено".encode(),b"\\r"),("Сеанс Backup закрито".encode(),b"q")],progress=True)
assert rc==0
print(json.dumps({"title":title,"dash":True,"deploy":"refused-no-canonical-release","backup":"refused-no-live-data"}))
""")
        witness=Path(__file__).resolve().parents[2]/"gfctl-operator/tests/operator_witness.py"
        r=subprocess.run(["/usr/bin/unshare","--mount","--net","--pid","--fork","/bin/sh","-eu","-c",shell,"fixture",str(self.fx.home),menu_title or "VERSION",str(witness)],
                         capture_output=True,timeout=60)
        self.assertEqual(r.returncode,0,(r.stdout+r.stderr).decode()[-650:]);return json.loads(r.stdout)
    def intact(self):
        x=self.fx
        self.assertEqual(self.protected_state(),self.before)
        self.assertEqual((x.owner/"state").read_bytes(),self.ledger)
        self.assertEqual(((x.operator/"admission.json").read_bytes(),(x.owner/"review").read_bytes()),self.logs)
        with closing(sqlite3.connect(self.db.as_uri()+"?mode=ro",uri=True)) as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone(),("ok",))
            self.assertEqual(db.execute("SELECT message FROM messages").fetchone(),("independent previous state",))
    def test_signed_installed_update_rollback_repeat(self):
        first=self.version()
        self.assertEqual((first["source"],first["title"]),(self.old[0]["source"],"GF3 Control"))
        generations=[first["generation_sha256"]]
        for verb,rid,src,title in (("managed-self-update",RID0,self.new,"GF3 Control · Сервер"),
                             ("managed-self-rollback",RID1,self.old,"GF3 Control"),("managed-self-update",RID2,self.new,"GF3 Control · Сервер")):
            confirm=self.signed(verb,rid);r=self.phase(verb,rid,confirm);h=self.last_offer["plan_sha256"]
            self.assertTrue(r["managed_console_updated"]);self.assertFalse(r["writer_authorized"])
            v=self.version();self.assertEqual((v["source"],v["title"],v["generation_sha256"]),(src[0]["source"],title,h))
            self.assertNotIn(h,generations);generations.append(h)
            p=self.installed_identity();self.assertEqual(p["source_sha"],v["source"]);self.assertFalse(p["writer_authorized"])
            self.assertEqual(self.phase("managed-self-status",rid)["request_state"],"terminal")
            self.intact()
            with self.assertRaisesRegex(k.Stop,"predecessor"):self.phase(verb,rid,h)
    def test_separate_roles_protected_scope_queued_lease_and_storage(self):
        v="managed-self-update";h=self.signed(v,site="hooks-approval");before=os.readlink(self.fx.slots/"current")
        with self.assertRaises(ValueError):self.phase(v,confirm=h)
        self.signed(v,role="live-site")
        with self.assertRaisesRegex(ValueError,"signature-refused"):self.phase(v,confirm=h)
        self.signed(v,wrong={"kind":"gfctl-live-placement-approval/1"})
        with self.assertRaisesRegex(ValueError,"signing-window-expired"):self.phase(v,confirm=h)
        self.signed(v)
        with self.assertRaisesRegex(k.Stop,"confirmation-not-exact"):self.phase(v,confirm="0"*64)
        self.jobs="queued"
        with self.assertRaisesRegex(k.Stop,"system-queue"):self.phase(v+"-plan")
        self.jobs="idle";fd=os.open(self.fx.slots,os.O_DIRECTORY)
        try:
            fcntl.flock(fd,fcntl.LOCK_SH|fcntl.LOCK_NB)
            with self.assertRaisesRegex(ValueError,"concurrent"):self.phase(v,confirm=h)
        finally:os.close(fd)
        with patch.object(os,"statvfs",return_value=SimpleNamespace(f_bavail=2,f_frsize=4096,f_favail=4096)):
            with self.assertRaisesRegex(k.Stop,"space-or-inodes"):self.phase(v,confirm=h)
        self.assertEqual(before,os.readlink(self.fx.slots/"current"));self.intact()
        state=self.fx.owner/"state";raw=state.read_bytes()
        try:
            self.fx.seed_control("v2",active=True)
            with self.assertRaises((ValueError,k.Stop)):self.phase(v+"-plan")
        finally:state.write_bytes(raw)
    def test_offline_role_adapter_signatures_interoperate_and_refuse_changed_subjects(self):
        signer=runpy.run_path(str(Path(__file__).resolve().parents[1]/"tool-view-owner.py"))
        get=signer["material"];sign=signer["sign_verified"];preview=self.phase("managed-self-update-plan");x=self.fx
        def supply(row):
            old=(self.previous/"kit.json").read_bytes();new=(x.inbox/"kit.json").read_bytes()
            for role,base,dest in (("operation",x.live,self.fx.live/"approval.json"),("site",x.hook,self.cap)):
                authority=(base/"trust"/role).read_bytes();key=x.keys/(base.name+"-"+role)
                args=preview,row,f.HOST,old,new,role,authority
                mat=get(*args,self.wall)
                with self.assertRaises(ValueError):get(*args,row["plan"]["expires"])
                with self.assertRaises(ValueError):get(preview,row,"other-server",old,new,role,authority,self.wall)
                with self.assertRaises(ValueError):get(preview,row,f.HOST,new,old,role,authority,self.wall)
                with self.assertRaises(ValueError):get(preview,{**row,"operator_proposal":{**row["operator_proposal"],"slot_sha256":"a"*64}},f.HOST,old,new,role,authority,self.wall)
                result=sign(*mat,key)
                for name,raw in result.items():target=dest.parent/name;target.write_bytes(raw);target.chmod(0o600)
        self.after_offer=supply
        self.phase("managed-self-update",confirm=preview["preparation_sha256"]);self.assertEqual(self.version()["title"],"GF3 Control · Сервер")
        self.intact()

    def test_enospc_before_atomic_publish_refuses_without_replay(self):
        d=self.signed();before=os.readlink(self.fx.slots/"current")
        def lost(phase):
            if phase=="before-pointer-publish":raise OSError(errno.ENOSPC,"controlled no space")
        with self.assertRaises(OSError):self.phase("managed-self-update",confirm=d,checkpoint=lost)
        self.assertEqual(os.readlink(self.fx.slots/"current"),before)
        self.assertEqual(self.version()["title"],"GF3 Control")
        with self.capture([("gfctl_inspected_operator",self.old[2]["operator-entry"])]) as (op,):
            with self.assertRaises(ValueError):op.active_binding(self.old[2]["operator-entry"])
        self.assertEqual(self.phase("managed-self-status")["result"],"PENDING_DO_NOT_REPEAT")
        with self.assertRaisesRegex(k.Stop,"unresolved"):self.phase("managed-self-update-plan",RID1)
        self.intact()
    def test_lost_ssh_after_publish_reads_exact_receipt_without_replay(self):
        d=self.signed()
        def lost(phase):
            if phase=="after-pointer-publish":raise ConnectionError("controlled ack loss")
        with self.assertRaises(ConnectionError):self.phase("managed-self-update",confirm=d,checkpoint=lost)
        self.assertEqual(self.phase("managed-self-status")["request_state"],"terminal");self.assertEqual(self.version()["generation_sha256"],self.last_offer["plan_sha256"])
        self.intact()

    def test_reopened_stock_menu_after_update_and_rollback_refuses_unqualified_effects(self):
        for verb,rid,title in (("managed-self-update",RID0,"GF3 Control · Сервер"),("managed-self-rollback",RID1,"GF3 Control")):
            h=self.signed(verb,rid);self.phase(verb,rid,h)
            screen=self.version(title)
            self.assertEqual(screen,{"title":title,"dash":True,"deploy":"refused-no-canonical-release","backup":"refused-no-live-data"})
            self.intact()

    def test_old_native_stock_review_is_refused_after_tool_switch_without_receipt(self):
        x=self.fx;rid="8"*32;target="d"*40
        with self.capture([("gfctl_inspected_control",self.old[2]["hooks-control"])]) as (c,):
            ctrl=c.Control();ctrl.now=lambda:self.wall;ctrl.candidate=lambda t:(target,17,1)
            with ctrl.both_locks():
                plan=ctrl.plan(ctrl.load(),"deploy",rid,target);approval=c.digest(plan)
            self.assertEqual((plan["issued"],plan["expires"]),(f.NOW,f.NOW+300))
        h=self.signed();self.phase("managed-self-update",confirm=h)
        with self.capture([("gfctl_inspected_control",self.old[2]["hooks-control"])]) as (c,):
            ctrl=c.Control();ctrl.now=lambda:self.wall;ctrl.candidate=lambda t:(target,17,1)
            with c.locked(ctrl.prepare,ctrl.uid) as prep,c.locked(ctrl.deploy,ctrl.uid) as deploy:
                with self.assertRaisesRegex(c.Refused,"expired or future same-host plan"):
                    ctrl.apply("deploy",rid,plan["issued"],approval,target=target,prepare_fd=prep,deploy_fd=deploy)
            self.assertNotIn(rid,ctrl.load()["requests"]);self.intact()

    def test_native_fence_continuous_real_locks_stale_and_time_discontinuity(self):
        old=os.readlink(self.fx.slots/"current");v="managed-self-update";h=self.signed(v)
        seen=set();original=self.after_offer
        def locks():
            if "sample" not in seen or int(self.mono) in {151,302}:
                for p in (self.lock,*self.fx.locks,self.fx.slots):
                    fd=os.open(p,os.O_RDONLY)
                    try:
                        with self.assertRaises(BlockingIOError):fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
                    finally:os.close(fd)
                seen.add("sample")
        def verify(row):
            self.assertGreaterEqual(self.mono,302);self.assertGreaterEqual(row["operation_proposal"]["issued"],f.NOW+302)
            self.assertEqual(row["plan"]["native_fence"]["stock_plan_ttl_seconds"],300)
            seen.add("signed");original(row)
        self.after_offer=verify;self.on_sleep=locks
        self.phase(v,confirm=h);self.assertEqual(seen,{"sample","signed"})
        self.intact();h=self.signed("managed-self-rollback",RID1);booted=os.readlink(self.fx.slots/"current")
        calls=[]
        def drift():
            if not calls:self.wall+=31;calls.append(1)
        self.on_sleep=drift
        with self.assertRaisesRegex(k.Stop,"clock-discontinuous"):self.phase("managed-self-rollback",RID1,h)
        self.assertNotEqual(old,booted);self.assertEqual(os.readlink(self.fx.slots/"current"),booted)
        self.on_sleep=lambda:(_ for _ in ()).throw(ConnectionError("fixture SSH closed before grant"))
        with self.assertRaises(ConnectionError):self.phase("managed-self-rollback",RID1,h)
        self.assertFalse((self.fx.slots/("claim-"+RID1+".json")).exists());self.intact()

    @unittest.skipUnless(os.environ.get("GFCTL_REAL_302_SECOND_FENCE")=="1","only optional real five-minute qualification")
    def test_real_elapsed_fence_during_held_locks(self):
        t=time.monotonic();self.physical_clocks=True;self.realtime_offset=f.NOW-REAL_WALL();h=self.signed()
        self.phase("managed-self-update",confirm=h)
        real=time.monotonic()-t;self.assertGreaterEqual(real,302)
        self.assertEqual(self.version()["title"],"GF3 Control · Сервер");self.intact()
        print("verified real elapsed managed update seconds:",round(real,3))

if __name__=="__main__":unittest.main()
