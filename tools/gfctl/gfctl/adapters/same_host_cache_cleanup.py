"""An internal same-host cache transaction for a separately commissioned broker.

No command, installer, authority issuer, production probe or cache producer is
registered here. Only the trusted broker supplies the typed callbacks below;
their return values are not accepted from a client, JSON file, or LAB grant.
The installed path still needs its own commissioned producer, exact local
readbacks and protective locks. Fixtures are explicitly unprivileged and disjoint.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import os
import re
import sqlite3
import subprocess
from pathlib import Path
import sys
import time

from gfctl.adapters.app_backup_metadata import NAME as STOCK_BACKUP
from gfctl.adapters.storage_cleanup import Receipt, position
from gfctl.contracts import digest
from gfctl.core.lab import Blocked, Recovery, atomic_json, private_path, read_private
from gfctl.core.locks import ORDER, acquire
from gfctl.core.storage_objects import Catalog, EvidenceUnavailable, OID, SID, fdlockdir, mount_id, need
from gfctl.core.storage_scan import filesystem


ROOT = Path("/var/lib/gfctl-v2-storage-cache")
UUID = re.compile(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}")
PURPOSE = "gfctl-v2-same-host-cache-cleanup/1"
CATEGORY = "gfctl-temp"
AGE = 120
WITNESS_NS = 20 * 10**9
ACCEPTED = {"complete", "refused-no-effect"}
HEAD = "last-cleanup.json"
FAIL = (Blocked, OSError, TypeError, ValueError, KeyError, AttributeError)


def token(rx, value):
    return type(value) is str and rx.fullmatch(value) is not None


def hexid(value, size):
    return type(value) is str and len(value)==size and all(c in "0123456789abcdef" for c in value)


def image(value):
    return type(value) is str and value.startswith("sha256:") and hexid(value[7:],64)


def anchor(path):
    fd=fdlockdir(private_path(path,directory=True))
    try:
        s=os.fstat(fd)
        current=path.lstat()
        need(os.path.samestat(s,current) and s.st_uid==os.geteuid() and not s.st_mode&0o077,
             "private Storage directory changed")
        return (s.st_dev,s.st_ino,mount_id(fd))
    finally:
        os.close(fd)


@dataclass(frozen=True)
class RegisteredCache:
    """Identity of the *preprovisioned* broker root and current granted owner."""
    root: Path
    root_identity: tuple[int,int,int]
    machine: str
    boot: str
    instance: str
    owner: int
    generation: int
    admission_sha256: str
    realm: str

    def persistent(self):
        return {"machine":self.machine,"instance":self.instance,"owner":self.owner,
                "device_inode":list(self.root_identity[:2]),"realm":self.realm}

    def current(self):
        return {**self.persistent(),"boot":self.boot,"mount_id":self.root_identity[2],
                "generation":self.generation,"admission":self.admission_sha256}


@dataclass(frozen=True)
class ProtectedState:
    """Fresh, verified local facts from the separately trusted broker.

    A source must check the actual GF3 + Nginx/HTTPS + DB connection under
    the stock locks, review the newest complete retained stock backup
    (not dashboard metadata), and check both signed ordered release identities
    against present local images. Fresh times are sampled independently of
    the operator and excluded from the stable protection digest.
    """
    binding_sha256: str
    observed_ns: int
    healthy_workload_sha256: str
    backup_id: str
    backup_manifest_sha256: str
    backup_exact_members_sha256: str
    ordered_image_set_sha256: str
    current_release: str
    current_image: str
    prior_release: str
    prior_image: str
    current_platform: str
    prior_platform: str

    def stable(self, binding, now):
        need(self.binding_sha256==digest(binding.current()) and type(self.observed_ns) is int
             and 0<=now-self.observed_ns<=WITNESS_NS
             and all(hexid(v,64) for v in (self.healthy_workload_sha256,self.backup_manifest_sha256,
                                          self.backup_exact_members_sha256,self.ordered_image_set_sha256))
             and token(STOCK_BACKUP,self.backup_id)
             and hexid(self.current_release,40) and hexid(self.prior_release,40)
             and self.prior_release!=self.current_release
             and all(image(v) for v in (self.current_image,self.prior_image,self.current_platform,self.prior_platform))
             and self.current_image!=self.prior_image and self.current_platform!=self.prior_platform,
             "no fresh exact health, complete local backup and signed retained release evidence")
        return digest({"binding":self.binding_sha256,"workload":self.healthy_workload_sha256,
                       "backup":[self.backup_id,self.backup_manifest_sha256,self.backup_exact_members_sha256],
                       "releases":[self.ordered_image_set_sha256,self.current_release,self.current_image,
                                   self.current_platform,self.prior_release,self.prior_image,self.prior_platform]})


@dataclass(frozen=True)
class VerifiedLocalImages:
    """Only the fixed signed ordered-release + local image reader supplies this."""
    binding_sha256: str
    workload_sha256: str
    observed_ns: int
    signed_set_sha256: str
    current_release: str
    current_image: str
    prior_release: str
    prior_image: str
    current_platform: str
    prior_platform: str


@dataclass(frozen=True)
class ExactCacheLease:
    """A specific active Storage record under both existing stock lock descriptions."""
    request: str
    native_sha: str
    approval: str
    ingress: str
    fds: tuple

    def owns(self, ctrl, binding, state):
        ctrl._app_locks_held(self.fds)
        row=state["requests"].get(self.request)
        return (state["owner"]=="v2" and state["active"]==self.request and type(row) is dict and
                row["action"]=="storage-clean-one" and row["target"]==self.native_sha and
                row["approval"]==self.approval and row["status"]=="live-intent" and
                row["boot"]==binding.boot==ctrl.boot_id() and
                row["generation"]==binding.generation==state["generation"] and
                row.get("ingress_sha256")==ctrl.current_v2_ingress()==self.ingress)


@contextmanager
def _evidence(reason):
    # Fixed identifier to the operator; never expose arbitrary subprocess, path or SQL errors.
    try:
        yield
    except (Recovery, EvidenceUnavailable):
        raise
    except (*FAIL, sqlite3.Error, subprocess.SubprocessError) as fault:
        raise EvidenceUnavailable(reason) from fault


@dataclass(frozen=True)
class StockProtection:
    """Compose the real stock and sealing readers, under the broker's locks.

    The third reader must verify its independently pinned purpose, the ordered
    current/prior release claims and both immutable local image IDs. It must
    not return standard Docker output, a remembered receipt or a LAB permit.
    On a host lacking that reader the backend must remain uncommissioned.
    """
    control: object
    backup: object
    signed_local_images: object
    lease: ExactCacheLease | None = None

    def __call__(self,b):
        from gfctl.adapters.existing_backup import ExistingBackup, _stamps
        from gfctl.monitor_signals import epoch
        start=time.monotonic_ns()
        before=self.control.load()
        need(before["owner"]=="v2" and (before["active"] is None or
             (type(self.lease) is ExactCacheLease and self.lease.owns(self.control,b,before))) and before["generation"]==b.generation
             and b.boot==self.control.boot_id(),"stock release control is not idle/current")
        self.control.maintenance_idle()
        with _evidence("fresh-workload-health"):
            workload=self.control.workload()
            need(hexid(workload,64),"no healthy incumbent GF3 and proxy workload")
        with _evidence("sealed-backup-members"):
            need(type(self.backup) is ExistingBackup,"no separately enrolled existing backup reader")
            source=self.backup._bound()
            need(source.machine_sha256==b.machine
                 and source.realm==("installed-single-host" if b.realm=="managed-single-host" else "synthetic-lab"),
                 "different backup enrollment or authority")
            inventory=self.backup.candidates()
            need(inventory["state"]=="present" and inventory["snapshots"],"no latest committed complete local backup")
            latest=inventory["snapshots"][0]
            captured=epoch(latest["created_at"])
            need(captured is not None and 0<=time.time()-captured<=3*3600,"latest complete backup is overdue or unknown")
            # Freeze the actual sealed member inodes around the existing full
            # review; equal replacement bytes are not the same protected set.
            path=self.backup._root(latest["snapshot_id"])
            def observed_members():
                return _stamps(path,source.volume_inode[0],source.volume_owner)
            members=observed_members()
            plan=self.backup.review(latest["snapshot_id"],latest["manifest_sha256"])["plan"]
            need(observed_members()==members,"sealed backup members changed while checking protection")
            sealed=digest({"bytes":plan["data"]["members"],"inodes":members})
        with _evidence("signed-local-images"):
            need(type(self.signed_local_images) is VerifiedImageReader,"no separately verified retained release reader")
            images=self.signed_local_images.read(b,workload)
        self.control.maintenance_idle()
        end=time.monotonic_ns()
        binding=digest(b.current())
        need(type(images) is VerifiedLocalImages and type(images.observed_ns) is int
             and 0<=end-images.observed_ns<=WITNESS_NS and images.binding_sha256==binding
             and images.workload_sha256==workload and self.control.load()==before and self.control.boot_id()==b.boot,
             "healthy incumbent or signed retained image readback changed")
        return ProtectedState(binding,start,workload,latest["snapshot_id"],latest["manifest_sha256"],
                              sealed,images.signed_set_sha256,images.current_release,
                              images.current_image,images.prior_release,images.prior_image,
                              images.current_platform,images.prior_platform)


@dataclass(frozen=True)
class VerifiedImageReader:
    """Private capability held only by the separately commissioned image broker."""
    read: object


class CacheCleanup:
    """Review, apply exactly one expired cache, and reconcile without replay.

    Takes only private in-process broker dependencies, never an operator's
    paths. The trusted locks callback must actually hold both stock locks
    (prepare then deploy); the shared v2 locking namespace is the registered
    root. The disposable LAB worker never dispatches into this interface.
    """
    def __init__(self, *, registered, host_locks, observe, synthetic=False):
        need(type(synthetic) is bool and all(callable(f) for f in (registered,host_locks,observe)),
             "no separately commissioned same-host cache broker")
        need(synthetic or type(observe) is StockProtection,
             "managed cleanup requires the original stock workload and sealed backup readers")
        self._registered,self._host_locks,self._observe=registered,host_locks,observe
        self._synthetic=synthetic

    def _binding(self):
        b=self._registered()
        need(sys.platform=="linux" and type(b) is RegisteredCache and isinstance(b.root,Path)
             and b.root.is_absolute() and b.root.resolve()==b.root and token(UUID,b.boot)
             and hexid(b.machine,64) and hexid(b.instance,32) and hexid(b.admission_sha256,64)
             and type(b.owner) is int and b.owner==os.geteuid()==os.getuid()
             and type(b.generation) is int and 1<=b.generation<=4096
             and type(b.root_identity) is tuple and len(b.root_identity)==3
             and all(type(v) is int and v>0 for v in b.root_identity),
             "invalid same-host Storage registration/owner")
        if self._synthetic:
            need(b.realm=="synthetic-only" and b.owner>0 and b.root.name.startswith("gfctl-cache-fixture-")
                 and not b.root.is_relative_to(ROOT),"invalid isolated cache fixture")
        else:
            from gfctl.adapters.installed_identity import boot_id, trusted_file
            from gfctl.contracts.production_observation import machine_binding
            from gfctl.adapters.production_observer import _not_lab
            need(b.realm=="managed-single-host" and b.root==ROOT and b.owner==0,
                 "uncommissioned fixed same-host cache root")
            _not_lab()
            need(not os.path.lexists("/etc/gfctl-r4/disposable-v1.json"),
                 "disposable credentials cannot admit managed cache cleanup")
            need(b.boot==boot_id() and b.machine==machine_binding(trusted_file(Path("/etc/machine-id"),64)),
                 "same-host Storage receipt does not match the live boot or machine")
        need(anchor(b.root)==b.root_identity,"registered private cache inode or mount changed")
        return b

    @contextmanager
    def _locked(self):
        b=self._binding()
        cat=Catalog(b.root)
        root_mount=b.root_identity[2]
        with self._host_locks():
            need(self._binding()==b,"cache owner or mount changed before locking")
            # Never implicitly provision a path, group, lockfile, or directory.
            for path in (cat.home,cat.objects,cat.hold,cat.receipts,b.root/"locks"):
                need(anchor(path)[2]==root_mount,"cache and journal must stay on the registered mount")
            locks=(cat.home/"catalog.lock",*(b.root/"locks"/(name+".lock") for name in ORDER))
            def lock_ids():
                info=(private_path(path).lstat() for path in locks)
                return tuple((s.st_dev,s.st_ino) for s in info)
            locked_inodes=lock_ids()
            with acquire(b.root,"cleanup"),cat.lock(),cat.dirs() as (src,hold):
                anchors=tuple(anchor(path) for path in (cat.home,cat.objects,cat.hold,cat.receipts,b.root/"locks"))
                def same():
                    need(self._binding()==b and root_mount==mount_id(src)==mount_id(hold)
                         and lock_ids()==locked_inodes
                         and anchors==tuple(anchor(path) for path in (cat.home,cat.objects,cat.hold,cat.receipts,b.root/"locks")),
                         "registered cache namespace or granted owner changed")
                same()
                yield b,cat,src,hold,same

    @staticmethod
    def _read_receipt(cat, b, request, approval):
        try:
            r=Receipt(cat.receipts,request).read()
            need(type(r) is dict and r.get("kind")==PURPOSE+"-receipt" and r["binding"]==b.persistent()
                 and r["request"]==request and r["approval"]==approval and token(OID,r["object"]["id"])
                 and r["state"] in (ACCEPTED|{"prepared","recovery-required"})
                 and type(r["completed"]) is bool and r["completed"]==(r["state"] in ACCEPTED)
                 and (r["state"]!="complete" or r["object"]["state"]=="removed")
                 and (r["state"]!="refused-no-effect" or r["object"]["state"]=="not-removed"),
                 "cleanup receipt does not belong to this exact operation and owner")
            return r
        except FileNotFoundError:
            raise Blocked("no durable result for this cache operation") from None

    @classmethod
    def _idle(cls, cat, b, src, hold):
        need(not os.listdir(hold),"unresolved private hold; no additional cleanup")
        p=cat.receipts/HEAD
        if not os.path.lexists(p):
            return
        try:
            head=read_private(p,limit=1024)
            need(type(head) is dict and set(head)=={"request","approval"}
                 and token(SID,head["request"]) and hexid(head["approval"],64),"unrecognized cleanup operation")
            r=cls._read_receipt(cat,b,head["request"],head["approval"])
            need(r["completed"] is True and r["state"] in ACCEPTED,"outstanding or unverified cleanup")
            if r["state"]=="complete":
                o=r["object"]
                need(o["id"] not in cat.read()["items"] and position(src,hold,r["request"],o)=="absent-removal-not-attributed",
                     "old completed cleanup no longer reconciles")
        except FAIL as exc:
            raise Recovery("previous cleanup requires separate reconciliation; no replay") from exc

    def _protected(self, b):
        try:
            p=self._observe(b)
            need(type(p) is ProtectedState,"protected-state provider is not admitted or unavailable")
            return p.stable(b,time.monotonic_ns())
        except (Recovery, EvidenceUnavailable):
            raise
        except (*FAIL,sqlite3.Error,subprocess.SubprocessError) as exc:
            raise Blocked("no verified fresh healthy incumbent, complete local backup or signed retained images") from exc

    @staticmethod
    def _space(cat, b):
        before=filesystem(cat.objects)
        audit=filesystem(cat.receipts)
        need(before and audit and before["id"]==audit["id"] and anchor(cat.receipts)[2]==b.root_identity[2]
             and audit["available_bytes"]>=2<<20 and audit["free_inodes"]>=32,
             "cannot reserve durable cleanup receipt and inode headroom")
        return before

    def _review(self, b, cat, src, scan, key, request, issued, mono):
        need(type(issued) is int and type(mono) is int and 0<=issued<2**53 and 0<=mono<2**63,
             "invalid cache review clock")
        now=int(time.time())
        elapsed=(time.monotonic_ns()-mono)/10**9
        need(issued<=now<issued+AGE and 0<=elapsed<AGE
             and abs(now-issued-elapsed)<=2,"cache review expired or clock changed")
        d=cat.read()
        cur=d["current"]
        need(type(d["generation"]) is int and d["generation"]>0 and token(OID,cur) and cur!=key,
             "no completed current cache analysis")
        current=cat.exact(d,cur,src,rehash=False)
        need(current["producer"]==scan and type(current["created"]) is int and 0<=now-current["created"]<=900,
             "review requires the current freshly completed Storage analysis")
        row,=cat.resolve(d,[key],src)
        pre=self._space(cat,b)
        plan={"kind":PURPOSE+"-plan","category":CATEGORY,"request":request,"scan":scan,
              "binding":b.current(),"issued":issued,"expires":issued+AGE,"monotonic_ns":mono,
              "object":key,"amount_allocated_bytes":row["identity"][5]*512,
              "filesystem":pre["id"],"catalog_generation":d["generation"],"current":cur,
              "object_proof":digest(row),"protected_sha256":self._protected(b)}
        return plan,d,row,pre

    @staticmethod
    def _selection(scan, key, request):
        need(token(SID,scan) and token(OID,key) and token(SID,request),"select one exact current-scan cache token")

    def plan(self, scan, key, request):
        self._selection(scan,key,request)
        issued,mono=int(time.time()),time.monotonic_ns()
        with self._locked() as (b,cat,src,hold,same):
            self._idle(cat,b,src,hold)
            need(not os.path.lexists(Receipt(cat.receipts,request).p),"cleanup request already claimed")
            plan,_,_,_=self._review(b,cat,src,scan,key,request,issued,mono)
            same()
            return {"plan":plan,"approval":digest(plan)}

    def recheck(self, plan, approval):
        """Read-only pre-admission revalidation, without changing the prior operator's timestamp or clocks."""
        need(type(plan) is dict and digest(plan)==approval and plan.get("kind")==PURPOSE+"-plan",
             "invalid exact cleanup approval")
        scan,key,request=(plan.get(k) for k in ("scan","object","request"))
        self._selection(scan,key,request)
        with self._locked() as (b,cat,src,hold,same):
            self._idle(cat,b,src,hold)
            need(not os.path.lexists(Receipt(cat.receipts,request).p),"cleanup request already claimed")
            checked,_,_,_=self._review(b,cat,src,scan,key,request,plan.get("issued"),plan.get("monotonic_ns"))
            need(plan==checked,"current approval or protection differs")
            same()

    def apply(self, plan, approval):
        need(type(plan) is dict and plan.get("kind")==PURPOSE+"-plan" and plan.get("category")==CATEGORY
             and hexid(approval,64) and digest(plan)==approval,"exact separate cleanup approval required")
        scan,key,request=(plan.get(k) for k in ("scan","object","request"))
        self._selection(scan,key,request)
        with self._locked() as (b,cat,src,hold,same):
            journal=Receipt(cat.receipts,request)
            if os.path.lexists(journal.p):
                raise Recovery("cleanup request already recorded; read its result, never replay")
            self._idle(cat,b,src,hold)
            checked,d,row,pre=self._review(b,cat,src,scan,key,request,plan.get("issued"),plan.get("monotonic_ns"))
            need(plan==checked,"current approval, workload, backup, signed images or catalog differs")
            same()
            row_proof={k:row[k] for k in ("identity","mount_id","sha256")}
            r={"kind":PURPOSE+"-receipt","binding":b.persistent(),"request":request,"approval":approval,
               "state":"prepared","completed":False,"object":{"id":key,"state":"pending","private_before":row_proof},
               "estimated_bytes":checked["amount_allocated_bytes"],"available_bytes_before":pre["available_bytes"],
               "free_bytes_delta":None,"free_inodes_delta":None,"replay_allowed":False}
            journal.begin(r)
            atomic_json(cat.receipts/HEAD,{"request":request,"approval":approval})
            def effect_ready():
                self._effect_ready(b,same,plan)
            try:
                effect_ready()
            except FAIL:
                r.update(state="refused-no-effect",completed=True)
                r["object"]["state"]="not-removed"
                journal.put(r)
                raise Blocked("protection or plan changed before unlink intent; no cache removed") from None
            try:
                r["object"]["state"]="intent"
                journal.put(r)
                cat.remove_one(src,hold,request,row,before_unlink=effect_ready)
                del d["items"][key]
                d["generation"]+=1
                cat.save(d)
                r["object"]["state"]="removed"
                after=filesystem(cat.objects)
                need(after and after["id"]==pre["id"],"unknown post-cleanup filesystem")
                r["free_bytes_delta"]=after["available_bytes"]-pre["available_bytes"]
                r["free_inodes_delta"]=after["free_inodes"]-pre["free_inodes"]
                journal.put(r)
                same()
                need(self._protected(b)==plan["protected_sha256"],"protected state differs after unlink")
            except FAIL as exc:
                r.update(state="recovery-required")
                journal.put(r)
                raise Recovery("inspect the durable cleanup result; no replay") from exc
            r.update(state="complete",completed=True)
            journal.put(r)
            return self._public(r,cat,src,hold)

    def _effect_ready(self, b, same, plan):
        same()
        proof=self._protected(b)
        same()
        elapsed=(time.monotonic_ns()-plan["monotonic_ns"])/10**9
        now=int(time.time())
        need(proof==plan["protected_sha256"] and plan["issued"]<=now<plan["expires"]
             and 0<=elapsed<AGE and abs(now-plan["issued"]-elapsed)<=2,
             "current backup, health, signed images or exact consent changed before unlink")

    @staticmethod
    def _public(r, cat, src, hold):
        result={**r,"object":{k:v for k,v in r["object"].items() if k!="private_before"}}
        if r["state"]=="complete":
            if r["object"]["id"] in cat.read()["items"] or position(src,hold,r["request"],r["object"])!="absent-removal-not-attributed":
                result.update(state="recovery-required",completed=False)
        elif not r["completed"]:
            result.update(state="recovery-required")
            result["object"]["readback"]=position(src,hold,r["request"],r["object"])
        return result

    def result(self, request, approval):
        need(token(SID,request) and hexid(approval,64),"an exact owned cleanup request and digest are required")
        with self._locked() as (b,cat,src,hold,same):
            result=self._public(self._read_receipt(cat,b,request,approval),cat,src,hold)
            same()
            return result
