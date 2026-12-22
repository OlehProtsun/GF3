"""Pure bounded wire for the disposable native KVM stimulus; no host details or shell selectors."""
import base64
import hashlib
import re

CANDIDATE="8d0bb090a0275b424115034d98c6fbdf98572b46"
WHEEL="f8b6baf131346d78adca8694947274c5bbaaedc495e27f67b583ff3d2039b3da"
BRANCH="refs/heads/codex/gf3-r4-d05-native-stage-1222"
INACTIVE_BRANCH="refs/heads/codex/gf3-r4-d05-inactive-readiness-1222"
BORROWED_BRANCH=b"refs/heads/codex/gf3-r4-lab-1221-a7"
BORROWED_MEDIA_GUARD=b"refs/heads/codex/gf3-r4-host-kvm-qualification|"+BORROWED_BRANCH
REPO="OlehProtsun/GF3"
RUNNER="/home/runner/work/_temp"
PLAN="private-stage-component-no-writer/1"
SOURCE_FILES={
    "kvm_disk_loss/prepare.sh":"6df168635fcba579cdd58ebb8e192eeb49d47bcb020cb9cddcdaee65ff1fca45",
    "kvm_disk_loss/controller.py":"063338c0dc5beb3ea15dc95770c8e007b0eecd4c80c9eb223e9bf90e2b8fba7c",
    "kvm_disk_loss/guest.py":"b5f9133988b038bf4cd039a522b221198580ead2545018f8b7352a9ed4793f34",
    "kvm_disk_loss/target.py":"cd4442a0d1903e4ed127b7060a1f9a64cea907908d417e821204f89d62baa3fe",
    "kvm_disk_loss/stock_inputs.py":"fd9747d37ea5bcedd5a61c87aab5121d09427a0f990ba9513599132d5b64cf83",
    "kvm_withheld/prepare_verified.py":"de580f85ce02e9610a6743a2809f64544083ff45568cab458f2f6c25c1c82872",
    "kvm_withheld/withheld.py":"5e3346dd0abf770a047c6d30a0bababbb3cc5bd709067a98cfba4a8c93e1f91d",
    "kvm_withheld/checks.py":"45a482ef82cd31a1bb1077bbcfb3f12295cbb0ee839c4d3f6ab59218c98c551e",
    "kvm_withheld/held_guest.py":"8c4da9d82286f108b1896fbd815e77e531b8d44d46f85e6b7fc221c03754c4f7",
    "kvm_disk_loss/stock_smoke.py":"1a5b59b7f6de972426ffe235a5809b9d2418f3b7c587109c8c7abe4c5ca3a2be",
    "hosted_clean_r3/public-receipts.json":"91e470efd7a84bc7e5e527a3f4e4ddac3e13670b4ca2b22730fedce0160cad98",
    "hosted_clean_r3/distribution.py":"6eb680e74ab933bf0842ab698b143f9aff80c27c2d6d5f830b3cbac66c47b972",
    "hosted_guest_pilot/verified-packages.json":"f8c01c93b4088031e1157cab6490fef71fadc5166d4ff787a42f270ba47bcb24",
    "hosted_guest_pilot/guest_install_debs.py":"a48cd2b61787b12507df4f4ece56363ea99a2afe495aeecb91e2530a208c163f",
    "hosted_guest_pilot/guest_stage_oci.py":"12250b08ebb5391b4b43d53baab7bd8b51b758b185c68b0ff02d7f33634e009d",
}
TAIL=b'python3 -IBu "$H/controller.py"\n'
ISO=b'genisoimage -quiet -R -J -uid 0 -gid 0 -file-mode 0555 -dir-mode 0555 -V GF3_DR_MEDIA -o "$T/tools.iso" "$T/media"\n'
ADD=b'cp "$GITHUB_WORKSPACE/tools/gfctl/lab/kvm_staging/native_guest.py" "$GITHUB_WORKSPACE/tools/gfctl/lab/kvm_withheld/held_guest.py" "$T/media/"\n'
ADD_INACTIVE=b'cp "$GITHUB_WORKSPACE/tools/gfctl/lab/kvm_readiness/readiness.py" "$GITHUB_WORKSPACE/tools/gfctl/lab/kvm_readiness/guest_readiness.py" "$T/media/"\n'
HEX=r"[a-f0-9]{64}"
SHORT=r"[a-f0-9]{32}"
UUID=r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}"
RID=r"native-stage-[a-f0-9]{32}"
GUESTS={"storage-key":"storage","storage-review":"storage","cold-gate":"a","reserve":"b",
        "publish-review":"b","publish-grant":"b","stage-data":"b"}
GUEST_INACTIVE={"inactive-key":"storage","inactive-authorize":"storage","inactive-view":"b","inactive-enroll":"b",
                "inactive-probe":"b","inactive-history":"b"}
OPS={"claim":"claim-private-move","stage":"stage-private-move","status":"private-move-status"}
SSH_CODES={3:"policy-refused",4:"dependency-unavailable",5:"service-unavailable",
           6:"recovery-required",7:"invalid-response",255:"ssh-disconnected"}
GUEST_CODES={21:"bundle-readback-refused",22:"private-files-readback-refused",23:"sqlite-readback-refused"}
JOURNAL_CODES={"Blocked":"worker-policy-refused","Dependency":"worker-dependency-unavailable",
               "Recovery":"worker-recovery-required","BackupError":"worker-backup-verification-refused",
               "TimeoutExpired":"worker-deadline","PermissionError":"worker-permission-refused"}
DETAILS=("stage-submit","stage-status","private-readback")
DETAIL_OK=("accepted","staged","verified")
COMMON_REFUSALS=frozenset({"unexpected","ssh-timeout",*SSH_CODES.values()})
DETAIL_REFUSALS=(COMMON_REFUSALS,COMMON_REFUSALS|{"status-deadline","failed-no-effect",
                 "independent-receipt-refused",*JOURNAL_CODES.values()},
                 COMMON_REFUSALS|{"guest-readback-refused","receipt-readback-refused","verifier-unavailable",
                                 *GUEST_CODES.values()})


def need(ok):
    if not ok: raise ValueError("unapproved fixed native stage input")


def matches(pattern,v):
    return type(v) is str and re.fullmatch(pattern,v) is not None


def pin(data):
    return hashlib.sha256(data).hexdigest()


def encode(b):
    return base64.b64encode(b).decode("ascii")


def decoded(s,n):
    need(type(s) is str and 0<len(s)<=4*((n+2)//3))
    raw=base64.b64decode(s,validate=True)
    need(0<len(raw)<=n)
    return raw


def guest(role,verb,run,vm,disk,*,inactive=False):
    verbs=GUEST_INACTIVE if inactive is True else GUESTS
    need(verb in verbs and verbs[verb]==role and matches(SHORT,run) and matches(UUID,vm) and matches(UUID,disk))
    return " ".join(("sudo","-n","python3","-IB","/mnt/gfctl-dr-input/native_guest.py",verb,run,vm,disk))


def operator(verb,rid,approval=None):
    need(verb in OPS and matches(RID,rid) and (approval is None if verb=="status" else matches(HEX,approval)))
    args=["/usr/local/bin/gfctl-v2","offsite",OPS[verb],"--request-id",rid,"--json"]
    if approval is not None:args.extend(("--confirm",approval))
    return " ".join(args)


def stage_event(op):
    need(matches(SHORT,op))
    return "/usr/local/bin/gfctl-v2 ops show "+op+" --json"


def inactive_flag(args):
    need(args in ([],["--inactive-readiness"]))
    return bool(args)


def branch(inactive):
    return INACTIVE_BRANCH if inactive is True else BRANCH


def prelude(raw,*,inactive=False):
    need(pin(raw)==SOURCE_FILES["kvm_disk_loss/prepare.sh"] and raw.endswith(TAIL)
         and raw.count(TAIL)==1 and raw.count(ISO)==1)
    need(raw.count(BORROWED_MEDIA_GUARD)==1 and raw.count(BORROWED_BRANCH)==3)
    selected=branch(inactive).encode("ascii")
    # Narrow the copied shell's two admissions to this one private branch. Leave
    # the stock fixture bytes and the real GITHUB_REF unchanged.
    return (raw[:-len(TAIL)].replace(BORROWED_MEDIA_GUARD,selected)
            .replace(BORROWED_BRANCH,selected).replace(ISO,ADD+(ADD_INACTIVE if inactive is True else b"")+ISO))


def collector(raw,*,inactive=False):
    need(pin(raw)==SOURCE_FILES["kvm_disk_loss/stock_inputs.py"] and raw.count(BORROWED_BRANCH)==1)
    return raw.replace(BORROWED_BRANCH,branch(inactive).encode("ascii"))


def admissible(env,*,inactive=False):
    return (env.get("GF3_D05_INACTIVE_READINESS","")==("1" if inactive is True else "")
            and matches(r"[1-9][0-9]{5,19}",env.get("GITHUB_RUN_ID"))
            and matches(r"[a-f0-9]{40}",env.get("GITHUB_SHA"))
            and all(env.get(k)==v for k,v in {
                "GITHUB_ACTIONS":"true","GITHUB_REPOSITORY":REPO,"GITHUB_REF":branch(inactive),
                "GITHUB_EVENT_NAME":"push","GITHUB_RUN_ATTEMPT":"1",
                "RUNNER_ENVIRONMENT":"github-hosted","RUNNER_TEMP":RUNNER,"GF3_PLANNED_MOVE":"1",
                "CANDIDATE_SHA":CANDIDATE,"CANDIDATE_WHEEL_SHA256":WHEEL}.items()))
