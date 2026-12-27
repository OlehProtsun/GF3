"""LAB-only external trust boundary; it is NOT GH/Sigstore and does not provide production evidence.

Purpose-separated synthetic provider and consent signatures are real local ssh-keygen verifications,
never declared as public attestations. Installed per-host/data/review/locks, backup, complete core
image rollback and later corrected-commit admission are not replaced.
"""
import json, os, re, time
from pathlib import Path
import native as n

EXTERNAL="gf3-ssh-only-native-lab-release-v1"
WHO="gf3-isolated-test-provider"
HOME=n.R/"ssh-managed"
PROVIDER=n.R/"ssh-fixture-provider"
POLICY=n.R/"ssh-trust-fixture.json"
ROOT=HOME/"trusted-root.jsonl"
MARKER=b"LAB-only issuer kernel; no GitHub release or Sigstore identity\n"
SCOPE=["rollback-retained-same-schema"]

def setup():
    import ssh_native as test
    n.runtime_source();n.need(n.phase()=="v2" and not HOME.exists() and not PROVIDER.exists(),"not a fresh synthetic v1 enrollment")
    n.mkdir(HOME);n.mkdir(PROVIDER)
    authority=(WHO+' namespaces="'+EXTERNAL+'" ').encode()+n.labkey("isolated-provider")+b"\n"
    n.write(ROOT,authority)
    n.write(POLICY,{"schema":1,"repository_id":1086715477,"image_name":"ghcr.io/olehprotsun/not-a-published-lab-image",
                    "publisher_sha":n.data(n.META)["tool"]})
    slot=n.data(n.META)["kit_pyz_sha256"]
    gen="gen-"+slot;loc=n.BIN/"runtime"/gen
    n.mkdir(loc);n.write(loc/"state.json",{"slot":slot});(n.BIN/"runtime/current").symlink_to(gen)
    now=int(time.time())
    grant=dict(kind="gfctl-same-host-daily-management/1",scope=SCOPE,machine=n.machine_sha(),review=n.CTX["ctrl"].load()["review"],
        site_anchor_sha256=n.digest((n.R/"inbox/startup-identity/initial.json").read_bytes()),
        policy_sha256=n.digest(n.canon(n.data(POLICY))),issuer_kernel_sha256=n.digest(MARKER),
        sigstore_root_sha256=n.digest(authority),tool_slot_sha256=slot,issued=now,expires=now+7200)
    n.write(HOME/"management.json",grant)
    for role in ("site","publisher"):
        ns="gfctl-ssh-management-"+role+"-v1"
        n.cmd("ssh-keygen","-q","-Y","sign","-n",ns,"-f",n.R/"keys"/role,HOME/"management.json")
        (HOME/"management.json.sig").rename(HOME/("management."+role+".sig"))
    for slot in ("v2","next","next2"):
        n.signed(PROVIDER/(slot+".json"),test.local_evidence(slot),"isolated-provider",EXTERNAL)
    guard=Path("/usr/local/libexec/gf3/gf3_guard.py")
    n.need(not os.path.lexists(guard) and not guard.parent.is_symlink() and (not guard.parent.exists() or not list(guard.parent.iterdir())),
           "foreign canonical Guard executable or folder on disposable runner")
    guard.parent.mkdir(mode=0o755,parents=True,exist_ok=True)
    with guard.open("xb") as f:f.write((n.BIN/guard.name).read_bytes())
    guard.chmod(0o555)
    n.append("disposable-management-grants",role_count=2,scope=SCOPE,fixture_authority="separate ephemeral LAB-only key",public_issuer_verified=False)

def _source(slot):
    return PROVIDER/(slot+".json")

def _verify(doc,sig,*,kernel_sha256,root_sha256):
    n.need(kernel_sha256==n.digest(MARKER) and root_sha256==n.digest(ROOT.read_bytes()),"foreign LAB issuer or root")
    red=n.CTX["c"];red._verify_purpose_signature(doc,sig,ROOT.read_bytes(),WHO,EXTERNAL)
    v=json.loads(doc)
    n.need(doc==n.canon(v)+b"\n" and v.get("target_sha") in {n.subject(s)["revision"] for s in ("v2","next","next2")},"nonfixture release")
    return v

class ArchiveFixture:
    @staticmethod
    def capture_retained_release(e,dest,*,kernel_sha256,root_sha256):
        n.need(dest.name=="issuer" and dest.parent.name=="management" and dest.parent.parent.parent==n.STATE and not dest.exists(),"outside isolated capture")
        path=_source(n.phase());raw=path.read_bytes();sig=path.with_name(path.name+".sig").read_bytes()
        n.need(_verify(raw,sig,kernel_sha256=kernel_sha256,root_sha256=root_sha256)==e,"different signed fixture")
        n.mkdir(dest);n.write(dest/"lab.json",raw);n.write(dest/"lab.json.sig",sig)
        return e
    @staticmethod
    def verify_retained_release(dest,*,kernel_sha256,root_sha256):
        n.need(dest.name=="issuer" and dest.parent.name=="management" and dest.parent.parent.parent==n.STATE and {f.name for f in dest.iterdir()}=={"lab.json","lab.json.sig"},"outside isolated archive")
        return _verify((dest/"lab.json").read_bytes(),(dest/"lab.json.sig").read_bytes(),kernel_sha256=kernel_sha256,root_sha256=root_sha256)

def bind():
    from gfctl.adapters import ssh_managed_site as s,single_host_rollback as rb,single_host_lifecycle_admission as a,single_host_backup as backup
    import ssh_native as test
    s.HOME,s.ROOT,s.TRUST,s.HOOKS=HOME,ROOT,POLICY,n.R
    s._provenance=lambda:ArchiveFixture
    rb.STARTUP_ROOT=a.STARTUP=n.REG
    backup.open_controller=lambda:n.CTX["ctrl"]
    # Fix ONLY the absolute location of the isolated checkout. Every normal stock observation,
    # ledger, OCI, clone, reserve, signed drill, admission, file or effect method stays installed.
    def local_controller(self,ctrl):
        n.runtime_source();n.trusted_mirror()
        self.ctrl=ctrl;self.prep=ctrl.stock_preparer();self.r=self.prep.release
        n.need(self.r.ROOT==n.SRC and self.r.STATE==ctrl.state.parent==n.STATE and n.REG.parent==n.R and
               n.data(n.R/"LAB-ONLY.json")["run"]==os.environ["GITHUB_RUN_ID"],"outside sealed LAB directories")
    rb.Installed.__init__=local_controller
    # Keep reason surfaced only as reviewed line numbers, no exception contents or secret-bearing terminal.
    rb.plan=test.diag("rollback-plan",rb.plan);rb.apply=test.diag("rollback-apply",rb.apply)
