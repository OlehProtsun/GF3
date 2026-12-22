"""Install the operator software beside v1 on enrolled disposable GF3 analogue only.

Default: read-only plan. This program never installs or starts services, opens SQLite,
runs a deployment, activates a writer or changes the existing v1 command.
"""
import argparse
from pathlib import Path
import sys
import time

from payload import compact,need,Refused,sha,unpack


def emit(doc):
    print(compact(doc).decode(),flush=True)


def plan_for(profile,slots,body,action,expires=None):
    admission=profile.inspect_v1(sha(body))
    now=int(time.time())
    if expires is None:
        expires=min(now+100,admission["witness"]["expires"],admission["vm"]["not_after"])
    doc=slots.plan(profile.HOME,body,admission,action,expires,now,profile.release)
    return {"result":"NO_CHANGE" if doc["unchanged"] else "PLAN_ONLY","plan":doc,
            "approval":sha(compact(doc)),"expires":expires,"only_destination":str(profile.HOME),
            "v1":"/usr/local/bin/gfctl","new_tool":str(profile.HOME/"current/gfctl"),
            "retention":"signed software and audit generations retained; v1 always untouched",
            "downtime":"no application restart requested; not a measured runtime result",
            "production":False}


def observe_install(package,body,profile,slots,small):
    need(sys.stdin.isatty() and sys.stdout.isatty(),"observation installation needs an interactive terminal")
    plan=plan_for(profile,slots,body,"place")
    emit(plan)
    if plan["result"]=="NO_CHANGE":
        return
    print("Review the plan and independent restore evidence, then enter its full approval digest. "
          "Press Enter to cancel.",file=sys.stderr,flush=True)
    typed=sys.stdin.readline(66)
    need(typed==plan["approval"]+"\n","exact interactive plan approval required")
    sig=small(Path(str(package)+".sig"),4096)
    emit(slots.apply(profile.HOME,body,sig,"place",plan["expires"],plan["approval"],
                     time.time,profile.inspect_v1,profile.release))


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    p.add_argument("command",nargs="?",choices=("identity","facts","plan","apply","observe-install"),default="plan")
    p.add_argument("action",nargs="?",choices=("place","tool-rollback","uninstall"),default="place")
    p.add_argument("--expires",type=int)
    p.add_argument("--confirm")
    a=p.parse_args(argv)
    try:
        need(sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode,"use python3 -I -S -B")
        # identity is portable and purely informational. It is not host or signature qualification.
        package=Path(sys.argv[0]).resolve(strict=True)
        if a.command=="identity":
            need(a.confirm is None and a.expires is None and a.action=="place","unexpected identity options")
            m,files=unpack(package.read_bytes())
            emit({"kind":m["kind"],"source":m["source"],"sha256":sha(package.read_bytes()),
                  "core_wheel":m["core_wheel"],"wheels":sum(n.startswith("wheels/") for n in files),
                  "installed_files":len(files),"signature_checked":False,"production":False})
            return 0
        need(sys.platform=="linux" and sys.version_info>=(3,11),"Ubuntu 26.04 disposable guest required")
        import profile
        import slots
        from observer import small
        body=profile.release(package)
        if a.command=="observe-install":
            need(a.confirm is None and a.expires is None and a.action=="place","unexpected observation install options")
            observe_install(package,body,profile,slots,small)
            return 0
        if a.command=="facts":
            need(a.confirm is None and a.expires is None and a.action=="place","unexpected facts options")
            profile.enrollment(sha(body))
            import observer, compatibility
            facts=observer.inventory()
            emit({"result":"OBSERVATION_ONLY","source":unpack(body)[0]["source"],
                  "v1_binding":sha(compact(facts)),"blockers":compatibility.blockers(facts),
                  "machine":facts["host"],"app":facts["app"],"active":facts["active"],"production":False,
                  "note":"Not an attestation of EF, restore, independent fencing or writer authority."})
            return 0
        if a.command=="plan":
            need(a.confirm is None,"plan cannot take consent")
            emit(plan_for(profile,slots,body,a.action,a.expires))
        else:
            need(a.confirm is not None and a.expires is not None,"supply the separate exact plan approval and expiry")
            sig=small(Path(str(package)+".sig"),4096)
            emit(slots.apply(profile.HOME,body,sig,a.action,a.expires,a.confirm,time.time,
                             profile.inspect_v1,profile.release))
        return 0
    except Exception as exc:
        # Never disclose filesystem paths, legacy config or subprocess output.
        emit({"result":"BLOCKED","production":False,"reason":str(exc) if isinstance(exc,Refused) or
              (type(exc).__name__=="Blocked" and type(exc).__module__=="observer") else
              "missing, invalid or unavailable local input ("+type(exc).__name__+")"})
        return 3


if __name__=="__main__": raise SystemExit(main())
