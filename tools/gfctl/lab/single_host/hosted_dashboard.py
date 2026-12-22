"""Independent disposable SSH dashboard proof, not a placement or production admission."""
import base64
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
from hosted_dashboard_guest import KIND, MASK, ROLE, SCOPE, UID

SRC=Path(__file__).resolve().parent
REMOTE=str(q.MEDIA/"qualification/hosted_dashboard_guest.py")


def media(tree,keys,checked,save):
    out=tree/"qualification"
    shutil.copyfile(SRC/"hosted_dashboard_guest.py",out/"hosted_dashboard_guest.py")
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
        "-oProxyJump=none","-oProxyCommand=none","-oConnectTimeout=5",ROLE+"@127.0.0.1"]


def foreground(env,base,capture,fresh,first):
    # Run only on the already-approved hosted test controller (official pinned runner package).
    import pyte
    screen=pyte.Screen(142,44);stream=pyte.ByteStream(screen)
    master,slave=pty.openpty();proc=None;count=0
    try:
        fcntl.ioctl(slave,termios.TIOCSWINSZ,struct.pack("HHHH",44,142,0,0))
        proc=subprocess.Popen([*base,"dashboard"],stdin=slave,stdout=slave,stderr=slave,env={**env,"TERM":"xterm-256color"},close_fds=True)
        os.close(slave);slave=None
        def wait(*pieces):
            nonlocal count
            end=time.monotonic()+14
            while time.monotonic()<end:
                if all(piece in "\n".join(screen.display) for piece in pieces):return
                q.need(proc.poll() is None,"ssh-textual-exited-before-render")
                if not select.select([master],[],[],.3)[0]:continue
                raw=os.read(master,65536);count+=len(raw);q.need(raw and count<2<<20,"bounded-lab-terminal-output-required")
                stream.feed(raw)
            raise ValueError("lab-foreground-screen-not-observed")
        wait("LAB синтетичний","Вільний диск","RAM доступно",first["sampled_at"])
        for key,pieces in ((b"2",("Docker health","healthy","З’єднання з БД")),(b"3",("systemd","Стан Guard")),
                           (b"4",("Локальні копії","Метадані"))):
            os.write(master,key);wait("LAB синтетичний",*pieces)
        os.write(master,b"2");wait("Docker health","healthy")
        time.sleep(1.05);second=capture();fresh("status",second["sampled_at"])
        os.write(master,b"r");wait("Docker health","healthy",second["sampled_at"])
        os.write(master,b"q");q.need(proc.wait(timeout=10)==0,"foreground-ssh-quit-not-clean")
        return second
    finally:
        if slave is not None:os.close(slave)
        os.close(master)
        if proc is not None and proc.poll() is None:proc.kill();proc.wait(timeout=5)


def exercise(a,keys,d,pf,iden,generation,ssh,sign):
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
    text=ssh_base(pf,d,keys,tty=False);tty=ssh_base(pf,d,keys,tty=True)
    def ask(action,success=True):
        q.need(action in ("stock-refusal","status","dashboard","deploy"),"foreign-lab-view-test-verb")
        r=subprocess.run([*text,action],stdin=subprocess.DEVNULL,capture_output=True,env=q.ENV,timeout=15)
        q.need((r.returncode==0)==success and len(r.stdout)<=16384,"lab-viewer-unexpected-command-outcome")
        return json.loads(r.stdout)
    q.need(ask("stock-refusal").get("kind")=="STOCK_PRODUCTION_VIEW_DENIED" and
        all(ask(x,False).get("kind")=="LAB_DASHBOARD_BLOCKED" for x in ("deploy","dashboard")),"expected-stock-or-forced-tty-refusal-missing")
    def good(action,stamp):
        d=ask(action);data=d["signals"]
        q.need(d["kind"]=="LAB_DASHBOARD_STATUS" and d["scope"]==SCOPE and d["production_authorized"] is d["mutation_authorized"] is False and
            all(data.get(k,{}).get("value")==v and data[k]["quality"]=="fresh" and data[k]["observed_at"]==stamp for k,v in MASK.items()) and
            all(data.get(k,{}).get("quality")=="fresh" for k in ("cpu_percent","ram_available_bytes","disk_available_bytes","docker_state")),"actual-lab-dashboard-observation-incomplete")
    def capture():
        s=admin("sample");q.need(s["kind"]=="LAB_LIVE_DASHBOARD_SAMPLE","unknown-lab-publisher-sample");return s
    first=capture();good("status",first["sampled_at"])
    second=foreground(q.ENV,tty,capture,good,first)
    q.need(first["sampled_at"]!=second["sampled_at"],"same-observation-relabelled-as-live")
    return {"kind":"LAB_NATIVE_SSH_DASHBOARD/1","scope":SCOPE,"source":q.SOURCE,"bundle_sha256":q.BUNDLE,
            "ssh_foreground_textual":True,"two_real_live_workload_samples":True,"strict_verified_local_https":True,
            "gf3_nginx_db_cpu_ram_disk_observed":True,"stock_production_view_denied":True,"no_tty_denied":True,"mutation_verb_denied":True,
            "production_authorized":False,"mutation_authorized":False,"worker_activated":False,"offline_backup_restore_qualified":False}
