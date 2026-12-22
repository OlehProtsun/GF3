"""Once per hosted run, retain only a typed private-stage receipt (pipe, never upload/cache/raw log)."""
from __future__ import annotations

import json
import os
from pathlib import Path
import stat
import subprocess
import sys

H=Path(__file__).resolve().parent
# -I omits the script directory; admit only siblings from this fixed checkout.
sys.path.insert(0,str(H))
import wire as w

LAB=H.parent
REPO=H.parents[3]
MAX_LINE=8192
PHASE_TAG=b"GFCTL_D05_NATIVE_PHASE "
RESULT_TAG=b"GFCTL_D05_NATIVE_PRIVATE_STAGE "
BLOCKED_TAG=b"GFCTL_D05_NATIVE_BLOCKED "
DETAIL_TAG=b"GFCTL_D05_NATIVE_DETAIL "
TAGS=(PHASE_TAG,RESULT_TAG,BLOCKED_TAG,DETAIL_TAG)
PHASES=("warm-H-separated-receiver","physical-source-fence-then-distinct-cold-F","independent-storage-signs-exact-F",
        "real-ssh-receiver-rejects-stage-until-two-separate-purposes","installed-worker-restores-F-without-a-writer",
        "reconnected-readback-no-writer-or-delivery")
EXPECTED={"status":"PASS","candidate":w.CANDIDATE,"wheel_sha256":w.WHEEL,
          "two_signing_custodians":True,"stock_offsite_relay":True,"restored_private_files":2,"physical_host_count":1,
          "immutable_H":True,"business_primary_unchanged":True,"source_physically_fenced":True,"delivery_count":0,
          "installed_B_restore_role":True,"reconnect_after_worker_restart":True,"application_activated":False,
          "writer_lease":False,"PROD2":False,"complete_D05":False,"full_installed_mover":False}
READBACK={"signed_physical_stages","receipt_sha256"}
SOURCE_ENV={"HOME","PATH","LANG","LC_ALL","TMPDIR","GITHUB_ACTIONS","GITHUB_REPOSITORY","GITHUB_REF","GITHUB_SHA",
            "GITHUB_WORKSPACE","GITHUB_EVENT_NAME","GITHUB_RUN_ID","GITHUB_RUN_ATTEMPT","RUNNER_ENVIRONMENT","RUNNER_TEMP",
            "RUNNER_OS","RUNNER_ARCH","GF3_PLANNED_MOVE","CANDIDATE_SHA","CANDIDATE_WHEEL_SHA256","GF3_D05_INACTIVE_READINESS"}


def emit(label,details):
    print(label+" "+json.dumps(details,sort_keys=True,separators=(",",":")),flush=True)


def validate(raw):
    def pairs(xs):
        result=dict(xs)
        if len(result)!=len(xs):raise ValueError("duplicate public receipt field")
        return result
    value=json.loads(raw,object_pairs_hook=pairs)
    w.need(type(value) is dict and set(value)==EXPECTED.keys()|READBACK
           and all(type(value[k]) is type(v) and value[k]==v for k,v in EXPECTED.items()))
    chain=value["signed_physical_stages"]
    w.need(type(chain) is list and len(chain)==3 and all(w.matches(w.HEX,x) for x in chain)
           and len(set(chain))==3 and w.matches(w.HEX,value["receipt_sha256"]))
    return EXPECTED|{"signed_physical_stages":chain,"receipt_sha256":value["receipt_sha256"]}


class PublicTranscript:
    """Bound and discard all child output that is not an exact known phase/typed success receipt."""
    tags=TAGS
    def __init__(self,report_phase=None,report_detail=None):
        self.n=0
        self.detail_n=0
        self.partial=bytearray()
        self.discard=False
        self.bad=False
        self.blocked=False
        self.result=None
        self.report_phase=report_phase or (lambda phase:None)
        self.report_detail=report_detail or (lambda step,outcome:None)

    @property
    def phase(self):
        return PHASES[self.n-1] if self.n else "before-native-phases"

    def line(self,data):
        if data.startswith(PHASE_TAG):
            if (self.n>=len(PHASES) or data[len(PHASE_TAG):]!=PHASES[self.n].encode("ascii") or self.result is not None
                    or self.bad or self.blocked or self.n==5 and self.detail_n!=len(w.DETAILS)):
                self.bad=True;return
            self.n+=1;self.report_phase(self.phase)
        elif data.startswith(DETAIL_TAG):
            i=self.detail_n
            fields=data[len(DETAIL_TAG):].split(b" ")
            if (self.n!=5 or i>=len(w.DETAILS) or self.bad or self.blocked or len(fields)!=2
                    or fields[0]!=w.DETAILS[i].encode("ascii")):
                self.bad=True;return
            allowed={v.encode("ascii"):v for v in (w.DETAIL_REFUSALS[i]|{w.DETAIL_OK[i]})}
            code=allowed.get(fields[1])
            if code is None:
                self.bad=True;return
            self.report_detail(w.DETAILS[i],code)
            if code==w.DETAIL_OK[i]:self.detail_n+=1
            else:self.blocked=True
        elif data.startswith(BLOCKED_TAG):
            # Do not forward the exception, guest response or any extra suffix.
            self.blocked=True
        elif data.startswith(RESULT_TAG):
            if self.result is not None or self.n!=len(PHASES):
                self.bad=True;return
            try:self.result=validate(data[len(RESULT_TAG):])
            except (ValueError,TypeError,KeyError,UnicodeError,RecursionError):self.bad=True

    def feed(self,data):
        parts=data.split(b"\n")
        for i,piece in enumerate(parts):
            end=i<len(parts)-1
            if not self.discard:
                if len(self.partial)+len(piece)>MAX_LINE:
                    start=bytes(self.partial)+piece[:max(len(x) for x in self.tags)]
                    if start.startswith(self.tags):self.bad=True
                    self.partial.clear();self.discard=True
                else:self.partial.extend(piece)
            if end:
                if not self.discard:self.line(bytes(self.partial))
                self.partial.clear();self.discard=False

    def done(self,rc):
        if self.partial.startswith(self.tags):self.bad=True
        if rc!=0 or self.bad or self.blocked or self.n!=len(PHASES) or self.detail_n!=len(w.DETAILS):
            return None
        return self.result


def locked_run(*,inactive=False):
    env=os.environ
    w.need(w.admissible(env,inactive=inactive) and sys.platform=="linux" and os.geteuid()>0
           and not Path("/opt/gf").exists() and Path(env["GITHUB_WORKSPACE"])==REPO
           and stat.S_ISCHR(Path("/dev/kvm").stat().st_mode))
    run=env["GITHUB_RUN_ID"]
    actual=subprocess.check_output(["git","-C",str(REPO),"rev-parse","HEAD"],text=True,stderr=subprocess.DEVNULL).strip()
    w.need(actual==env["GITHUB_SHA"])
    if inactive:
        changed=subprocess.check_output(["git","-C",str(REPO),"status","--porcelain","--untracked-files=all","--",
                    "tools/gfctl/lab/kvm_readiness","tools/gfctl/lab/kvm_staging"],stderr=subprocess.DEVNULL)
        w.need(not changed)
    return run,Path(w.RUNNER)/(("gfctl-d05-inactive-once-" if inactive else "gfctl-d05-private-once-")+run+"-1")


def once(path):
    with path.open("xb") as f:
        f.write(b"one disposable invocation\n");f.flush();os.fsync(f.fileno())


def child_env(for_inputs=False):
    env={k:os.environ[k] for k in SOURCE_ENV if k in os.environ}
    if for_inputs:
        env["GH_TOKEN"]=os.environ["GH_TOKEN"]  # GitHub read-only artifact inputs; never passed to VMs/stage.
    return env


def run(cmd,env,transcript=None):
    with subprocess.Popen(cmd,cwd=REPO,env=env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.STDOUT) as p:
        for chunk in iter(lambda:p.stdout.read1(8192),b""):
            if transcript is not None:transcript.feed(chunk)
        return p.wait()


def main(mode,*,inactive=False):
    os.umask(0o077)
    run_id,latch=locked_run(inactive=inactive)
    args=["--inactive-readiness"] if inactive else []
    if mode=="input-child":
        # Nested process only, stdout/stderr consumed and discarded by inputs.
        w.need((latch/"inputs-started").is_file() and not (latch/"inputs-verified").exists())
        for name,expected in w.SOURCE_FILES.items():
            f=LAB/name;w.need(not f.is_symlink() and w.pin(f.read_bytes())==expected)
        source=LAB/"kvm_disk_loss"/"stock_inputs.py"
        code=compile(w.collector(source.read_bytes(),inactive=inactive),str(source),"exec")
        exec(code,{"__name__":"__main__","__file__":str(source)})
        return 0
    if mode=="inputs":
        latch.mkdir(mode=0o700)  # No second collector invocation and no persistent credentials.
        once(latch/"inputs-started")
        rc=run([sys.executable,"-IBu",str(Path(__file__)),"input-child",*args],child_env(for_inputs=True))
        if rc!=0:
            emit("GFCTL_D05_LAB_BLOCKED",{"phase":"authenticated-fixture-inputs","child_rc":rc})
            return 3
        once(latch/"inputs-verified")
        emit("GFCTL_D05_LAB_INPUTS",{"status":"VERIFIED","run_id":run_id})
        return 0
    w.need(mode=="stage" and (latch/"inputs-verified").is_file())
    once(latch/"stage-started")
    phase=lambda phase:emit("GFCTL_D05_LAB_PROGRESS",{"phase":phase,"run_id":run_id})
    detail=lambda step,outcome:emit("GFCTL_D05_LAB_DETAIL",{"step":step,"outcome":outcome,"run_id":run_id})
    if inactive:
        sys.path.insert(0,str(LAB/"kvm_readiness"))
        from qualification_readiness import follow_transcript
        t=follow_transcript(PublicTranscript)(phase,detail,lambda step:emit("GFCTL_D05_LAB_INACTIVE_PROGRESS",
                                   {"step":step,"run_id":run_id}))
    else:
        t=PublicTranscript(phase,detail)
    rc=run([sys.executable,"-IBu",str(H/"prepare_stage.py"),*args],child_env(),t)
    result=t.done(rc)
    if result is None:
        emit("GFCTL_D05_LAB_BLOCKED",{"phase":t.phase,"child_rc":rc,"reason":"no single verified private-stage receipt"})
        return 3
    emit("GFCTL_D05_LAB_INACTIVE_RECEIPT" if inactive else "GFCTL_D05_LAB_RECEIPT",result|{"run_id":run_id,"attempt":1})
    return 0


if __name__=="__main__":
    try:
        w.need(len(sys.argv)>=2 and sys.argv[1] in {"inputs","input-child","stage"})
        rc=main(sys.argv[1],inactive=w.inactive_flag(sys.argv[2:]))
    except Exception:
        if len(sys.argv)>1 and sys.argv[1]!="input-child":
            emit("GFCTL_D05_LAB_BLOCKED",{"phase":"fixed-admission-or-local-preflight"})
        rc=3
    raise SystemExit(rc)
