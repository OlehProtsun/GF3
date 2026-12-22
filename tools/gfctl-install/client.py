"""Entrypoint in an immutable tool generation. The original v1 stays the default.
No service socket or managed operation without the separate LAB admission.
The exact local production observation uses its own independently signed read grant.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time

HOME=Path("/opt/gfctl-v2-tool")
TRUST=Path("/etc/gfctl-r4/trust")
MANAGED=Path("/etc/gfctl-r4/managed-client.json")


def need(q,msg):
    if not q:raise ValueError(msg)


def safe(path,directory=False):
    for p in (path,*path.parents):
        st=p.lstat()
        need(st.st_uid==0 and not st.st_mode&0o022 and (stat.S_ISDIR(st.st_mode) if directory or p!=path
             else stat.S_ISREG(st.st_mode) and st.st_nlink==1),"untrusted installed operator files")
    return path


def read(path,maximum):
    safe(path)
    with path.open("rb") as f:b=f.read(maximum+1)
    need(0<len(b)<=maximum,"unexpected operator file size")
    return b


def authorize(doc,info):
    p=MANAGED
    # This distinct LAB authority is pre-enrolled outside distribution. No local
    # command in this installer signs, creates or refreshes management admission.
    key=TRUST/"lab-authority.pem";sig=Path(str(p)+".sig")
    read(key,8192);read(sig,4096);body=read(p,8192)
    result=subprocess.run(["/usr/bin/openssl","pkeyutl","-verify","-rawin","-pubin","-inkey",str(key),
                         "-in",str(p),"-sigfile",str(sig)],stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=5,
                         cwd="/",env={"PATH":"/usr/bin:/bin","LANG":"C","OPENSSL_CONF":"/dev/null"})
    need(result.returncode==0 and body==read(p,8192),"separate managed activation is absent or invalid")
    d=json.loads(body)
    mid=hashlib.sha256(read(Path("/etc/machine-id"),128).strip()).hexdigest()
    boot=Path("/proc/sys/kernel/random/boot_id").read_text(encoding="ascii").strip()
    keys={"kind","machine","boot","package_sha256","source","core_wheel_sha256","issued","expires",
          "independently_fenced_v1","qualified_service","production"}
    now=int(time.time())
    need(set(d)==keys and d["kind"]=="gfctl-r4-qualified-lab-service-client" and d["machine"]==mid==doc["machine"]
         and d["boot"]==boot and d["package_sha256"]==doc["slot"] and d["source"]==info["source"]
         and re.fullmatch(r"[a-f0-9]{64}",d["core_wheel_sha256"]) and d["production"] is False
         and d["independently_fenced_v1"] is True and d["qualified_service"] is True
         and type(d["issued"]) is int and type(d["expires"]) is int and
         d["issued"]<=now<d["expires"]<=d["issued"]+86400,"invalid, expired or wrong managed-service admission")
    return d


def observation(args,info,doc,reason):
    last=doc["v1_snapshot"];now=int(time.time())
    view={"mode":"side-by-side software only; current writer not observed","source":info["source"],
          "live":False,"writer_connected":False,"unknown_live":["CPU","RAM","disk","health","EF","backups"],
          "last_witness":last,"age_seconds":max(0,now-last["at"]),"managed_admission":reason}
    if "--json" in args or (not sys.stdin.isatty() or not sys.stdout.isatty()):
        print(json.dumps(view,sort_keys=True));return 0
    if "dashboard" not in args and "status" in args:
        print("GF / v1 | software placed beside v1; no writer or live collector")
        print("Last verified (epoch %s), %s s ago: app=%s, release=%s; live metrics unknown."
              % (last["at"],view["age_seconds"],last["app_health"],last["release"]))
        return 0
    from gfctl.tui import _require_plain_terminal
    _require_plain_terminal()
    from textual.app import App, ComposeResult
    from textual.widgets import Header,Footer,Static
    class ReadOnlyView(App):
        TITLE="GF | Installed tool beside v1"
        BINDINGS=[("q","quit","Close")]
        def compose(self) -> ComposeResult:
            yield Header()
            yield Static("READ ONLY: the last witness reported v1 as the only writer.\n\nLast independent observation: "
                         +str(view["age_seconds"])+" seconds ago.\nGF3: "+last["release"]+
                         "\nRecorded health: "+last["app_health"]+" (not live)\n\n"
                         "CPU, RAM, disk, live health, current EF and backups: unknown. "
                         "Managed mode needs separate independent approval.",markup=False)
            yield Footer()
    ReadOnlyView().run();return 0


def main():
    need(sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode,"use the fixed operator launcher")
    ptr=HOME/"current";safe(HOME,True);st=ptr.lstat()
    need(stat.S_ISLNK(st.st_mode) and st.st_uid==0,"invalid tool selection")
    g=os.readlink(ptr);need(re.fullmatch(r"gen-[a-f0-9]{64}",g),"invalid selected generation")
    home=HOME/g
    need(Path(__file__).resolve()==home/"client.py","stale tool generation; use current/gfctl")
    doc=json.loads(read(home/"state.json",4096))
    ident=doc.get("slot")
    need(ident and re.fullmatch(r"[a-f0-9]{64}",ident),"v2 withdrawn; use the unchanged v1 menu")
    slot=HOME/("slot-"+ident);lib=safe(slot/"lib",True);info=json.loads(read(slot/"package.json",4096))
    need(info["sha256"]==ident and info["source"]==doc["source"] and info["production"] is False,
         "wrong installed tool generation")
    args=sys.argv[1:]
    words=[x for x in args if x!="--json"]
    sys.path.insert(0,str(lib))
    if words[:1]==["production"]:
        # This is not a service operation. Only the exact read command reaches
        # the independent production observer; its refusal cannot use either
        # the managed LAB path or the legacy snapshot fallback.
        need(args==["production","status","--json"],"use exactly production status --json for observation")
        from gfctl.cli import main as operator
        return operator(["production","status","--json"])
    passive=words in (["self","check"],["help"],["version"],["--version"],["--help"],["-h"])
    if not passive:
        try:permit=authorize(doc,info)
        except (ValueError,OSError,KeyError,TypeError,subprocess.SubprocessError):
            if words in ([],["status"],["dashboard"]):
                return observation(args,info,doc,"missing or not current")
            raise
        wheel=list((slot/"wheels").glob("gfctl-*-py3-none-any.whl"))
        need(len(wheel)==1 and hashlib.sha256(read(wheel[0],8*1024**2)).hexdigest()==permit["core_wheel_sha256"],
             "qualified service wheel and local client differ")
    # Do not let a caller reroute a privileged invocation into a portable fixture,
    # an independent host controller, or a staged/unselected generation.
    need(not any(x.split("=")[0] in {"--lab","--parent","--service","--host","--controller-dir"} or
                 x in {"bootstrap","migrate","demo","lab"} for x in args),"use only the admitted local operator channel")
    from gfctl.cli import main as operator
    return operator(["--service",*args])


if __name__=="__main__":
    try:raise SystemExit(main())
    except (ValueError,OSError,KeyError,TypeError,subprocess.SubprocessError) as exc:
        # The installed program has no fallback to v1 or to synthetic DEMO.
        print(json.dumps({"result":"BLOCKED","scope":"tool-only",
                          "reason":str(exc) if type(exc) is ValueError and not isinstance(exc,json.JSONDecodeError)
                          else "managed client not admitted or local input unavailable"}))
        raise SystemExit(3)
