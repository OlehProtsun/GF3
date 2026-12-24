"""Independent disposable SSH dashboard proof, not a placement or production admission."""
import base64
import errno
import fcntl
import json
import os
import pty
import select
import shutil
import struct
import subprocess
import termios
import time
from pathlib import Path

import qualification as q
import hosted_dashboard_boundary as reader_boundary
from hosted_dashboard_guest import KIND, MASK, ROLE, SCOPE, UID, MANAGED_CONTROL_SHA

SRC=Path(__file__).resolve().parent
REMOTE=str(q.MEDIA/"qualification/hosted_dashboard_guest.py")


def media(tree,keys,checked,save,stock_control):
    out=tree/"qualification"
    q.need(q.sha(stock_control)==MANAGED_CONTROL_SHA,"exact-stock-managed-control-required")
    save(out/"inputs/gf3_same_host_control.py",stock_control)
    shutil.copyfile(SRC/"hosted_dashboard_guest.py",out/"hosted_dashboard_guest.py")
    shutil.copyfile(SRC/"hosted_dashboard_boundary.py",out/"hosted_dashboard_boundary.py")
    # Shared exact boundary dependency is present for dashboard-only lane too.
    # Full owner media verifies these bytes rather than overwriting them.
    save(out/"hosted_pty_boundary.py",(SRC/"hosted_pty_boundary.py").read_bytes())
    checked("/usr/bin/openssl","genpkey","-algorithm","Ed25519","-out",keys/"dashboard")
    save(out/"keys/dashboard.pem",checked("/usr/bin/openssl","pkey","-in",keys/"dashboard","-pubout"))
    checked("/usr/bin/ssh-keygen","-q","-t","ed25519","-N","","-f",keys/"dashboard-reader")
    fields=(keys/"dashboard-reader.pub").read_text().split();q.need(fields[0]=="ssh-ed25519","invalid-native-viewer-ssh-key")
    save(out/"keys/dashboard-reader.pub",(" ".join(fields[:2])+"\n").encode("ascii"))


def ssh_base(pf,d,keys,*,tty):
    q.need(pf["port"]==54911 and pf["guest_address"]=="192.0.2.15" and pf["egress_denied"] is True and pf["shared_mounts"]==0,
        "foreign-telemetry-ssh-target")
    return ["/usr/bin/ssh","-tt" if tty else "-T","-F","/dev/null","-p",str(pf["port"]),"-i",str(keys/"dashboard-reader"),
        "-oBatchMode=yes","-oStrictHostKeyChecking=yes","-oIdentitiesOnly=yes","-oIdentityAgent=none","-oHostKeyAlgorithms=ssh-ed25519",
        "-oGlobalKnownHostsFile=/dev/null","-oUserKnownHostsFile="+str(d/"known_hosts"),"-oClearAllForwardings=yes",
        "-oControlMaster=no","-oControlPath=none","-oEscapeChar=none","-oProxyJump=none","-oProxyCommand=none","-oConnectTimeout=5",ROLE+"@127.0.0.1"]


# Retain the original qualification size in addition to the two everyday SSH sizes.
# The terminal sees independently published observations at each size: resizing a captured
# screen or reusing one capture across three PTYs is not a native compact-terminal proof.
GEOMETRIES=((80,24),(120,36),(142,44))


class ReaderSessions:
    """Host-only registry; a marker is not a permission or a completed closure."""
    def __init__(self,boot):
        q.need(q.match(q.UUID,boot),"unverified-dashboard-reader-boot")
        self.boot=boot
        self.targets=set()
    def record(self,raw):
        h=reader_boundary.parse_marker(raw)
        q.need(q.match(q.H64,h) and h not in self.targets and len(self.targets)<12,"duplicate-or-excess-dashboard-reader-session")
        self.targets.add(h)
    def request(self):
        q.need(len(self.targets)==12,"incomplete-actual-dashboard-reader-session-set")
        return q.canon({"kind":"LAB_DASHBOARD_CLOSURE_REQUEST/1","boot_sha256":q.local_binding("boot",self.boot),"sessions":sorted(self.targets)})
    def verify(self,receipt):
        q.need(len(self.targets)==12,"incomplete-actual-dashboard-reader-session-set")
        reader_boundary.verify_closure(receipt,self.boot,sorted(self.targets))
        return receipt


def foreground(env,base,capture,fresh,first,geometry,*,reader_sessions=None):
    # Run only on the already-approved hosted test controller (official pinned runner package).
    q.need(type(geometry) is tuple and geometry in GEOMETRIES,"unreviewed-ssh-terminal-geometry")
    cols,rows=geometry
    import pyte
    screen=pyte.Screen(cols,rows);stream=pyte.ByteStream(screen)
    master,slave=pty.openpty();proc=None;count=0;milestones=[]
    raw_marker_stream=bytearray() if reader_sessions is not None else None
    try:
        fcntl.ioctl(slave,termios.TIOCSWINSZ,struct.pack("HHHH",rows,cols,0,0))
        proc=subprocess.Popen([*base,"dashboard"],stdin=slave,stdout=slave,stderr=slave,env={**env,"TERM":"xterm-256color"},close_fds=True)
        os.close(slave);slave=None
        def wait(stage,*pieces):
            nonlocal count
            end=time.monotonic()+14
            while time.monotonic()<end:
                shown="\n".join(screen.display)
                if all(piece in shown for piece in pieces):
                    milestones.append(stage)
                    return
                q.need(proc.poll() is None,"ssh-textual-exited-before-render")
                if not select.select([master],[],[],.3)[0]:continue
                raw=os.read(master,65536);count+=len(raw);q.need(raw and count<2<<20,"bounded-lab-terminal-output-required")
                if raw_marker_stream is not None:raw_marker_stream.extend(raw)
                stream.feed(raw)
            raise ValueError(f"lab-foreground-{cols}x{rows}-{stage}-not-observed")
        geometry_marker=f"TTY {cols}×{rows}"
        wait("host","LAB синтетичний",geometry_marker,"Вільний диск","RAM доступно",first["sampled_at"])
        for stage,key,pieces in (("app",b"2",("Docker health","healthy","З’єднання з БД")),
                                 ("guard",b"3",("systemd","Стан Guard")),
                                 ("backup",b"4",("Локальні копії","Метадані")),
                                 ("postboot",b"5",("Діагностика після reboot","Активне ядро")),
                                 ("logs",b"6",("Журнали","Guard: це завантаження"))):
            os.write(master,key);wait(stage,geometry_marker,*pieces)
        os.write(master,b"2");wait("app-again",geometry_marker,"Docker health","healthy")
        time.sleep(1.05);second=capture();fresh("status",second["sampled_at"])
        q.need(first["sampled_at"]!=second["sampled_at"],"same-observation-relabelled-as-live")
        os.write(master,b"r");wait("second-sample",geometry_marker,"Docker health","healthy",second["sampled_at"])
        os.write(master,b"q");q.need(proc.wait(timeout=10)==0,"foreground-ssh-quit-not-clean")
        if raw_marker_stream is not None:
            # Expected terminal exit happened; only then collect its final bounded marker bytes.
            # The exact marker is verified once over the full PTY stream, never the displayed screen.
            while select.select([master],[],[],0)[0]:
                try:raw=os.read(master,65536)
                except OSError as fault:
                    if fault.errno==errno.EIO:break
                    raise
                if not raw:break
                count+=len(raw);q.need(count<2<<20,"bounded-lab-terminal-output-required")
                raw_marker_stream.extend(raw)
            reader_sessions.record(bytes(raw_marker_stream))
        return {"cols":cols,"rows":rows,"received_bytes":count,"milestones":milestones,"samples":[first["sampled_at"],second["sampled_at"]]}
    finally:
        if slave is not None:os.close(slave)
        os.close(master)
        if proc is not None and proc.poll() is None:proc.kill();proc.wait(timeout=5)


def verify_viewports(capture,fresh,session,*,wait_between=time.sleep):
    reports=[]
    for geometry in GEOMETRIES:
        if reports:wait_between(1.05) # observations use whole UTC seconds
        first=capture();fresh("status",first["sampled_at"])
        report=session(first,geometry)
        q.need(type(report) is dict and report.keys()=={"cols","rows","received_bytes","milestones","samples"} and
               type(report["cols"]) is type(report["rows"]) is int and (report["cols"],report["rows"])==geometry and
               type(report["received_bytes"]) is int and 0<report["received_bytes"]<2<<20 and
               report["milestones"]==["host","app","guard","backup","postboot","logs","app-again","second-sample"] and
               type(report["samples"]) is list and len(report["samples"])==2 and report["samples"][0]==first["sampled_at"] and
               all(type(stamp) is str and q.match(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z",stamp) for stamp in report["samples"]) and
               report["samples"][0]<report["samples"][1] and
               (not reports or reports[-1]["samples"][-1]<report["samples"][0]),"incomplete-ssh-viewport-evidence")
        reports.append(report)
    return reports


def exercise(a,keys,d,pf,iden,generation,ssh,sign,*,reader_sessions=None):
    from hosted import witness_clock_ready
    now=int(time.time())
    witness_clock_ready(ssh,now,now+145)
    grant=q.canon({"kind":KIND,"scope":SCOPE,"production_authorized":False,"mutation_authorized":False,"reader_uid":UID,"issued":now,"expires":now+145,
        "machine":q.sha(b"gfctl-production-observer-machine-v1:"+pf["machine_id"].encode("ascii")),**iden,
        "bundle_sha256":q.BUNDLE,"generation":generation,
        "reader_key_sha256":q.sha((a.tree/"qualification/keys/dashboard-reader.pub").read_bytes())})
    def admin(action):
        body=q.canon({"action":action,"identity":iden,"grant":base64.b64encode(grant).decode("ascii") if action=="enroll" else None,
            "signature":base64.b64encode(sign(keys,"dashboard",grant)).decode("ascii") if action=="enroll" else None})
        result=ssh("sudo -n /usr/bin/python3 -I -S -B "+REMOTE+" admin",stdin=body,limit=35,check=False)
        if result.returncode and 0<len(result.stdout)<=512:
            try:failure=json.loads(result.stdout)
            except ValueError:failure={}
            reason=failure.get("reason") if type(failure) is dict else None
            if q.match(r"[a-z0-9-]{1,72}",reason):raise ValueError("lab-view-"+action+"-"+reason)
        q.need(result.returncode==0 and 0<len(result.stdout)<=4096,"lab-view-admin-"+action+"-blocked")
        return json.loads(result.stdout)
    q.need(admin("enroll")["kind"]=="LAB_DASHBOARD_READER_ENROLLED","signed-lab-view-role-not-enrolled")
    denial=admin("manage-refusal")
    q.need(denial=={"kind":"LAB_STOCK_MANAGED_STATUS_DENIED","source":q.SOURCE,"control_sha256":MANAGED_CONTROL_SHA,
                     "reason":"disposable-identity","ownership_transferred":False,"mutation_authorized":False},"unproven-stock-managed-denial")
    text=ssh_base(pf,d,keys,tty=False);tty=ssh_base(pf,d,keys,tty=True)
    def ask(action,success=True):
        q.need(action in ("stock-refusal","status","dashboard","deploy"),"foreign-lab-view-test-verb")
        r=subprocess.run([*text,action],stdin=subprocess.DEVNULL,capture_output=True,env=q.ENV,timeout=15)
        q.need(r.returncode==(0 if success else 3) and len(r.stdout)<=16384,"lab-viewer-unexpected-command-outcome")
        result=json.loads(r.stdout)
        if reader_sessions is not None:
            q.need(len(r.stderr)<=16384,"bounded-lab-reader-marker-required")
            reader_sessions.record(r.stderr)
        return result
    q.need(ask("stock-refusal").get("kind")=="STOCK_PRODUCTION_VIEW_DENIED" and
        all(ask(x,False).get("kind")=="LAB_DASHBOARD_BLOCKED" for x in ("deploy","dashboard")),"expected-stock-or-forced-tty-refusal-missing")
    def good(action,stamp):
        d=ask(action);data=d["signals"]
        q.need(d["kind"]=="LAB_DASHBOARD_STATUS" and d["scope"]==SCOPE and d["production_authorized"] is d["mutation_authorized"] is False and
            all(data.get(k,{}).get("value")==v and data[k]["quality"]=="fresh" and data[k]["observed_at"]==stamp for k,v in MASK.items()) and
            all(data.get(k,{}).get("quality")=="fresh" for k in ("cpu_percent","ram_available_bytes","disk_available_bytes","docker_state")),"actual-lab-dashboard-observation-incomplete")
    def capture():
        s=admin("sample");q.need(s["kind"]=="LAB_LIVE_DASHBOARD_SAMPLE","unknown-lab-publisher-sample");return s
    profiles=verify_viewports(capture,good,lambda first,geometry:foreground(q.ENV,tty,capture,good,first,geometry,reader_sessions=reader_sessions))
    return {"kind":"LAB_NATIVE_SSH_DASHBOARD/2","scope":SCOPE,"source":q.SOURCE,"bundle_sha256":q.BUNDLE,
            "viewports":profiles,"installed_management_qualified":False,"stock_managed_status":denial,
            "ssh_foreground_textual":True,"two_real_live_workload_samples":True,"strict_verified_local_https":True,
            "gf3_nginx_db_cpu_ram_disk_observed":True,"stock_production_view_denied":True,"no_tty_denied":True,"mutation_verb_denied":True,
            "production_authorized":False,"mutation_authorized":False,"worker_activated":False,"offline_backup_restore_qualified":False}
