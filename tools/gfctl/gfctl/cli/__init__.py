"""Safe, one-shot CLI. Return statuses: 0 OK, 2 args, 3 policy, 4 dependency, 5 error, 6 recovery, 7 partial."""
import argparse
import importlib.util
import json
import os
import sqlite3
import sys
import uuid
from pathlib import Path

from gfctl import PROTOCOL, READABLE_SCHEMAS, SCHEMA, __version__
from gfctl.contracts import Invalid, digest, utcnow
from gfctl.core.engine import Engine, unknown_snapshot
from gfctl.core.host_schema import PROFILES, SCENARIOS
from gfctl.core.lab import Blocked, Dependency, Recovery, create_lab, open_lab
from gfctl.rescue import rescue

GROUPS={
 "lab":"init","server":"status reboot shutdown power-on","app":"status start stop restart","nginx":"status restart",
 "container":"list show restart","db":"status migrations","deploy":"plan rehearse apply status history",
 "ops":"list show attach recheck observe-health","backup":"create list page verify restore-plan restore rehearse","offsite":"status observations upload verify restore-plan restore claim-private-move stage-private-move private-move-status",
 "rollback":"qualify plan apply","cleanup":"plan apply","maintenance":"status on off","cert":"status","config":"validate",
 "self":"check update rollback","legacy":"inventory compare",
 "storage":"summary scan show cancel history result offsite",
 "production":"status dashboard deploy",
}
SINGLES={"status","dashboard","demo","doctor","drift","rescue","version","help","logs","monitor","history","bootstrap","migrate","postboot","guard"}
ACTIONS={"ops observe-health":"observe-health","app start":"app-start","app stop":"app-stop","app restart":"app-restart","server reboot":"reboot",
         "server shutdown":"shutdown","server power-on":"power-on","container restart":"container-restart","nginx restart":"nginx-restart",
         "deploy plan":"deploy","deploy apply":"deploy","rollback plan":"rollback","rollback apply":"rollback",
         "backup create":"backup","backup restore-plan":"restore","backup restore":"restore",
         "cleanup plan":"cleanup","cleanup apply":"cleanup","maintenance on":"maintenance-on","maintenance off":"maintenance-off",
         "offsite upload":"offsite-upload","offsite verify":"offsite-verify","offsite restore-plan":"offsite-restore","offsite restore":"offsite-restore","self update":"self-update","self rollback":"self-rollback"}
READS={"server status":"server","app status":"app","container list":"containers","container show":"containers",
       "nginx status":"nginx","db status":"db","db migrations":"db","deploy status":"deploy","offsite status":"offsite",
       "maintenance status":"maintenance","logs":"logs"}


def emit(obj,j=False):
    if j and isinstance(obj, dict) and "schema_version" not in obj:
        obj={"schema_version":SCHEMA, "timestamp":utcnow(), **obj}
    print(json.dumps(obj,ensure_ascii=True,allow_nan=False,sort_keys=True,indent=None if j else 2))


def error(code,message,j):
    print(message,file=sys.stderr)
    if j:
        emit({"schema_version":SCHEMA,"timestamp":utcnow(),"error":message,"code":code},True)
    return code


def parser():
    p=argparse.ArgumentParser(prog="gfctl",allow_abbrev=False,description="GF isolated lab operations and separately enrolled read-only production observation.",
        epilog="See 'gfctl help --json' for command groups. Mutations first return a plan; --confirm requires its exact digest.")
    p.add_argument("group",nargs="?",default=None)
    p.add_argument("command",nargs="?")
    p.add_argument("identifier",nargs="?")
    p.add_argument("--version",action="store_true")
    p.add_argument("--json",action="store_true")
    from gfctl.cli.host_flow import UniqueOption
    p.add_argument("--host", choices=tuple(PROFILES), action=UniqueOption)
    p.add_argument("--lab",help="exact existing private synthetic lab directory (never a production path)")
    p.add_argument("--parent",help="existing parent for lab init only")
    p.add_argument("--service",action="store_true",help="explicit fixed Linux lab socket; no host discovery")
    p.add_argument("--confirm",metavar="PLAN_SHA256",help="supply the reviewed plan on stdin; no implicit approval")
    p.add_argument("--request-id",help="stable operator-chosen request ID for apply, attach or retry")
    p.add_argument("--after",type=int,default=0,help="resume ops attach after the last delivered event sequence")
    p.add_argument("--limit",type=int,default=20,help="events per ops attach page (1..20)")
    p.add_argument("--follow",action="store_true",help="follow with bounded reconnect; JSON writes one page per line")
    p.add_argument("--wait-seconds",type=int,default=180,help="total attach-watch timeout (1..3600 seconds)")
    p.add_argument("--backup-id")
    p.add_argument("--scan-id",help="exact installed Storage scan ID for cleanup plan")
    p.add_argument("--object-id",action="append",default=[],help="reviewed Storage object ID; repeat up to 16 times")
    p.add_argument("--release-fixture",choices=("same-schema",),help="lab init ONLY: enroll two same-schema synthetic binaries; no effect on existing installs")
    p.add_argument("--from", dest="from_host", choices=tuple(PROFILES), action=UniqueOption)
    p.add_argument("--target-host", choices=tuple(PROFILES), action=UniqueOption)
    p.add_argument("--to", dest="to_host", choices=tuple(PROFILES), action=UniqueOption)
    p.add_argument("--scenario", choices=SCENARIOS, action=UniqueOption)
    p.add_argument("--controller-dir", metavar="PRIVATE_DIR", action=UniqueOption,
                   help="fixed-name disposable console receipts; never a host or executable")
    p.add_argument("--apply", action="store_true", help="host operations only: separate approval of an exact plan")
    return p


def small_stdin():
    data=sys.stdin.buffer.read(32769) if hasattr(sys.stdin,"buffer") else sys.stdin.read(32769)
    if len(data)>32768:
        raise Blocked("plan or inventory is too large")
    return json.loads(data)


def service_call(verb,data=None):
    from gfctl.adapters.channel import request
    r=request(verb,data)
    code=r.get("code",5)
    if code==0:
        return r["value"]
    if code==3 and verb=="storage-plan":
        from gfctl.cli.storage import MISSING_WITNESSES, StorageEvidenceBlocked
        kind=r.get("reason_code")
        if isinstance(kind,str) and kind in MISSING_WITNESSES:
            raise StorageEvidenceBlocked(kind)
    exc={3:Blocked,4:Dependency,6:Recovery}.get(code,RuntimeError)
    raise exc(r.get("error","invalid service reply"))


def execute(a):
    if a.version:
        a.group="version"
    g,c=a.group,a.command
    if g in SINGLES and (c or a.identifier):
        raise Invalid("unexpected positional argument")
    if g is not None and g not in GROUPS and g not in SINGLES:
        raise Invalid("unknown command")
    if g in GROUPS and not (g=="storage" and c is None) and c not in GROUPS[g].split():
        raise Invalid("expected: " + g+" "+GROUPS[g])
    if g=="demo" and (a.lab or a.service or a.host):
        raise Invalid("demo never connects to a host or reads a laboratory")
    if a.service and a.lab:
        raise Invalid("select either a local fixture or the fixed Linux lab socket")
    if a.identifier and not (g=="ops" and c in ("attach","show","recheck") or g=="backup" and c in ("page","verify","restore-plan","restore") or (g,c)==("container","show") or g=="storage" and c in {"show","cancel","result"}):
        raise Invalid("unexpected identifier")
    k=(g or "")+(" "+c if c else "")
    if k=="production status":
        expected = vars(parser().parse_args(["production", "status"]))
        if vars(a) != {**expected, "json": a.json}:
            raise Invalid("production status accepts only --json")
        from gfctl.adapters.production_observer import observe
        return observe(), 7  # Even a successful host observation is not complete GF3 health.
    if k=="production dashboard":
        expected=vars(parser().parse_args(["production","dashboard"]))
        if vars(a)!=expected or not (sys.stdin.isatty() and sys.stdout.isatty()):
            raise Invalid("production dashboard requires an interactive TTY and accepts no options")
        if importlib.util.find_spec("textual") is None:
            raise Dependency("Optional Textual UI not installed. Use gfctl production status --json.")
        from gfctl.tui.single_host import run
        return None,run()
    if k=="production deploy":
        expected=vars(parser().parse_args(["production","deploy"]))
        if vars(a)!=expected or not (sys.stdin.isatty() and sys.stdout.isatty()):
            raise Invalid("production deploy requires a dedicated interactive TTY and accepts no options")
        if sys.platform!="linux" or os.geteuid()!=0 or os.getuid()!=0:
            raise Blocked("production deploy requires the separate commissioned root operator console")
        if importlib.util.find_spec("textual") is None:
            raise Dependency("Optional Textual UI not installed. Use the reviewed stock operator instead.")
        from gfctl.tui.single_host_deploy import run
        return None,run()
    if (a.scan_id is not None or a.object_id) and k!="cleanup plan":
        raise Invalid("Storage selection is only accepted by cleanup plan")
    if k=="cleanup plan" and a.service and a.confirm is not None:
        raise Invalid("cleanup plan is read-only; use apply with the reviewed plan")
    if a.release_fixture is not None and k!="lab init":
        raise Invalid("--release-fixture is only for a newly created disposable lab")
    if k!="ops attach" and (a.after or a.limit!=20 or a.follow or a.wait_seconds!=180):
        raise Invalid("cursor and watch options are for ops attach only")
    if not (0<=a.after<2**63 and 1<=a.limit<=20 and 1<=a.wait_seconds<=3600):
        raise Invalid("invalid event cursor, page size or watch duration")
    if a.parent and k!="lab init":
        raise Invalid("--parent is only for lab init")
    from gfctl.cli.host_flow import host_cli, check_host_options
    check_host_options(a, g)
    if g in ("bootstrap", "migrate"):
        return host_cli(a)
    if a.service and k in {"deploy plan","rollback plan"} and a.confirm is not None:
        raise Invalid("plan is read-only; use apply with the reviewed plan")
    if a.confirm is not None and k not in ACTIONS and not (a.service and k in {"deploy rehearse","offsite claim-private-move","offsite stage-private-move"}):
        raise Invalid("confirmation is not accepted for this command")
    if g=="help":
        return {"commands":sorted(SINGLES),"groups":GROUPS,"exit_codes":{"0":"ok","2":"arguments","3":"blocked","4":"dependency","5":"failure","6":"recovery","7":"partial"},
                "mode":"lab operations; signed local production observation only"},0
    if g=="version" or k=="self check":
        if k=="self check":
            from gfctl.core import journal, locks, slots
            from gfctl.adapters import channel
            from gfctl.contracts import validate
            validate(unknown_snapshot())
        return {"schema_version":SCHEMA,"timestamp":utcnow(),"package_version":__version__,"protocol":PROTOCOL,
                "readable_schemas":list(READABLE_SCHEMAS),"app_version":None,"core":"stdlib","mode":"lab only","production_observation":"separate enrollment required"},0
    if k=="legacy inventory" or k=="legacy compare":
        from gfctl.core.inventory import LEGACY,TOOLS,compare_inventory
        if c=="inventory":
            return {"menu":LEGACY,"tools":TOOLS,"parity":"audited menu mappings; host files not fetched"},0
        data=small_stdin()
        return compare_inventory(data["expected"],data["actual"]),0
    if a.host in ("staging","production-example") and g not in ("bootstrap","migrate"):
        raise Blocked("inert profile; no live access or status probes")
    if k in {"offsite claim-private-move","offsite stage-private-move","offsite private-move-status"}:
        from gfctl.adapters.cold_selection_claim import HEX,RID,matches
        if not a.service or a.host not in (None,"lab-b"):
            raise Blocked("the fixed installed B recovery service is required")
        if a.backup_id is not None or not matches(RID,a.request_id):
            raise Invalid("provide the enrolled move request ID; no backup selector is accepted")
        options={"request_id":a.request_id}
        if c!="private-move-status":
            if not matches(HEX,a.confirm):
                raise Invalid("provide the exact approved move digest with --confirm")
            options["plan_sha256"]=a.confirm
        verb={"claim-private-move":"private-move-claim","stage-private-move":"private-move-stage",
              "private-move-status":"private-move-status"}[c]
        view=service_call(verb,options)
        return view,{"RECOVERY_REQUIRED":6,"FAILED_NO_EFFECT":3,"NOT_RECORDED":7}.get(view.get("state"),0)
    root=Path(a.lab) if a.lab else None
    if k=="lab init":
        if root or a.service or not a.parent:
            raise Invalid("lab init requires --parent (existing local directory) only")
        path=create_lab(Path(a.parent).absolute(),host=a.host or "lab-a")
        if a.release_fixture:
            from gfctl.core.lab import atomic_json
            atomic_json(path/"release-fixture-profile.json",{"instance":open_lab(path)["instance"],"new_fixture":a.release_fixture})
        return {"lab":str(path),"origin":"fresh synthetic fixture","production":False},0
    if g=="rescue":
        doc=rescue(root)
        return doc,{"observed":0,"unknown":7,"recovery-required":6}[doc["state"]]
    if k in {"postboot","guard"}:
        from gfctl.postboot import guard_report,postboot_report
        evidence=service_call("snapshot") if a.service else None
        if a.service and a.host and evidence.get("host_id")!=a.host:
            raise Blocked("local channel host mismatch")
        report=(guard_report if k=="guard" else postboot_report)(evidence)
        return report,{"ok":0,"pending":0,"failed":5}.get(report["state"],7)
    if (g=="storage" and (a.service or c is not None)) or (k=="cleanup plan" and a.service):
        from gfctl.cli.storage import installed_storage
        return installed_storage(a, k, service_call)
    if a.scan_id is not None or a.object_id:
        raise Invalid("Storage object IDs require the fixed installed service")
    base=Engine(root) if root is not None else None
    if base and a.host and base.marker["host_id"]!=a.host:
        raise Blocked("selected host does not match the lab")
    if a.service and a.host:
        # Socket identity must also match a requested host rather than silently selecting it.
        if service_call("snapshot").get("host_id")!=a.host:
            raise Blocked("local channel host mismatch")
    snap=lambda: base.snapshot() if base else service_call("snapshot") if a.service else unknown_snapshot()
    if g is None or g in ("dashboard","demo","status"):
        show=(g in {"dashboard","demo"} or (g is None and not a.json and sys.stdin.isatty() and sys.stdout.isatty()))
        if show and importlib.util.find_spec("textual") is None:
            if g in {"dashboard","demo"}:
                raise Dependency("Optional Textual UI not installed. Use gfctl status --json or install gfctl[tui].")
            show=False
        if show:
            if not (sys.stdin.isatty() and sys.stdout.isatty()) or a.json:
                raise Invalid("a TTY is required for an explicit interactive UI; use status --json")
            from gfctl.tui import run_dashboard,run_demo
            return None,(run_demo() if g=="demo" else run_dashboard(snap,operations=base,service=service_call if a.service else None))
        d=snap()
        return d,0 if d["signals"] and all(v["quality"] in {"good","fresh","ok"} for v in d["signals"].values()) else 7
    if k in {"monitor","doctor","drift","cert status","storage"}:
        from gfctl.monitoring import cli_view
        d=cli_view(k,snap(),lab_root=root)
        return d,7 if d.get("state") in {"unknown","partial","unavailable","stale"} else 0
    if k=="config validate":
        if not base:
            raise Blocked("an explicit local lab is required")
        return {"profile":base.marker["host_id"],"schema_version":SCHEMA,"state":"valid synthetic profile"},0
    if k=="rollback qualify":
        if not base: raise Blocked("Explicit portable lab required; installed Docker rollback needs a qualified site adapter.")
        from gfctl.adapters.rollback_lab import qualify
        return qualify(root),0
    if not a.service and (k=="rollback plan" or (k=="rollback apply" and (not base or a.confirm is None))):
        # Keep a diagnostic RecoveryPlan for blocked states; never offer DB restore or Down.
        from datetime import datetime, timedelta, timezone
        from gfctl.contracts import record
        from gfctl.adapters.release_cli import ReleaseAdapter, unobserved_release
        from gfctl.adapters.rollback_lab import RollbackAdapter
        evidence=ReleaseAdapter(root).inspect_release() if base else unobserved_release("no-release-adapter")
        try:
            if not base: raise Blocked("No verified installed image-only rollback adapter.")
            plan=Engine(root,adapter=RollbackAdapter(root)).make_plan("rollback")
        except (Blocked,ValueError,OSError,KeyError,sqlite3.Error) as exc:
            boundary=("may_resume" if evidence["durable_write_boundary"] is True else
                      "not_crossed" if evidence["historical_writes_possible"] is False else "unknown")
            reasons=[str(exc) or "No verified prior-image compatibility evidence."]
            if evidence["historical_writes_possible"] is not False:
                reasons.append("Writes were possible or remain uncertain; preserve the current database.")
            recovery=record("RecoveryPlan",observed_state={"source":evidence["source"],"operation":evidence["release_operation"],
                             "active_schema":evidence["active_schema"],"final_copy":evidence["final_copy"]},
                         write_boundary=boundary,allowed=["inspect journal","qualify forward fix on a new copy"],
                         blocked=["rollback current database","apply unqualified earlier image"],reasons=reasons,
                         release_evidence=evidence,expires_at=(datetime.now(timezone.utc)+timedelta(minutes=5)).isoformat())
            if k=="rollback apply":raise Blocked(reasons[0]+" No mutation or rollback was performed.")
            return recovery,3
        if k=="rollback plan":return {"plan":plan,"digest":digest(plan),"mode":"plan-only","release_evidence":evidence},0
    if k=='backup page':
        import re
        if not a.service or not isinstance(a.identifier,str) or not re.fullmatch(r'0|[1-9][0-9]{0,3}',a.identifier) or int(a.identifier)>1024:raise Invalid('backup page requires an installed service and an exact page number 0..1024')
        return service_call('backup-page',{'number':int(a.identifier)}),0
    if k=="offsite observations":
        if not a.service:raise Blocked("observations require the installed read-only service")
        doc=service_call("offsite-observations");return doc,0 if doc.get('state')=='observed' else 7
    if a.service and k in {"backup list","backup verify","offsite status"}:
        if k=="backup verify":
            selection=a.identifier or a.backup_id
            if not selection:raise Invalid("an explicit backup ID is required")
            return service_call("backup-verify",{"backup_id":selection}),0
        if k=="backup list":return service_call("backup-list"),0
        value=service_call("offsite-status")
        return value,7 if value.get("stage") in (None,"unknown") else 0
    if k=="offsite status" and base:
        from gfctl.adapters.offsite_lab import OffsiteLab
        v=OffsiteLab(root).status()
        return v,7 if v["stage"]=="unknown" else 0
    if k=="deploy status" and base:
        from gfctl.adapters.release_cli import ReleaseAdapter
        evidence=ReleaseAdapter(root).inspect_release()
        try:
            observations=base.history()
            operation_journal="available"
        except (OSError,sqlite3.Error,ValueError,Blocked):
            observations=[]
            operation_journal="unavailable"
        last=next((x for x in reversed(observations) if (x.get("result") or {}).get("action") in ("release-rehearse","deploy")),None)
        return {"source":"isolated laboratory journal and read-only fixture observation",
                "operation":last,"operation_journal":operation_journal,"release_evidence":evidence},(
                 0 if last and evidence["journal_verified"] else 7)
    if k in READS:
        v={key:s for key,s in snap()["signals"].items() if key==READS[k] or key.startswith(READS[k]+"_") or key.startswith(READS[k]+".")}
        if not v and base:
            from gfctl.adapters.control_lab import ControlLab
            if k=="container show" and a.identifier!="fixture-app":
                raise Blocked("unknown synthetic container ID")
            ctl=ControlLab(root).view(k)
            if k=="app status":
                ctl=base.adapter.observe()
            if ctl is not None:
                return {"schema_version":SCHEMA,"timestamp":utcnow(),"view":k,"source":"isolated fixture model, not an actual host observation","value":ctl},0
        full=bool(v) and all(s["quality"] in {"fresh","good","ok"} for s in v.values())
        return {"schema_version":SCHEMA,"timestamp":utcnow(),"view":k,"signals":v,"state":"observed" if full else "partial" if v else "unknown"},0 if full else 7
    if k=="server power-on" and not base:
        raise Dependency("No independently confirmed controller is installed; an offline VM cannot start itself.")
    if not base and not a.service:
        raise Blocked("a confirmed --lab directory or explicit --service is required; no target guessed")
    if (g=="ops" and c!="observe-health" or k in {"history","deploy history"}):
        from gfctl.core import op_pages
        if k=="ops recheck":
            if not a.service or bool(a.identifier)==bool(a.request_id):raise Invalid("provide one installed release operation or request ID")
            view=service_call("recheck-release",{"id":a.identifier or a.request_id})
            return view,{"RECONCILED":0,"SUCCEEDED":0,"FAILED_NO_EFFECT":3,"RECOVERY_REQUIRED":6}.get(view.get("state"),7)
        if k in {"ops attach","ops show"}:
            identity=a.identifier or a.request_id
            if not identity: raise Invalid("operation or request ID required")
            def fetch(key,after,limit):
                return (op_pages.local(root,op_pages.page,key,after,limit) if base else
                        service_call("page",{"id":key,"cursor":after,"limit":limit}))
            if k=="ops show":
                view=op_pages.local(root,op_pages.show,identity) if base else service_call("show",{"id":identity})
                return view,(6 if view.get("state")=="RECOVERY_REQUIRED" else 0 if view.get("operation_id") else 7)
            if a.follow or (a.service and not a.json and sys.stdout.isatty()):
                from gfctl.core.watch import pages
                last={}
                for last in pages(fetch,identity,after=a.after,limit=a.limit,seconds=a.wait_seconds):
                    # NDJSON for JSON clients, one page at a time; no unbounded aggregate in memory.
                    emit(last,a.json); sys.stdout.flush()
                return None,(6 if last.get("state")=="RECOVERY_REQUIRED" else 0 if
                      last.get("terminal") and not last.get("has_more") and not last.get("gap") else 7)
            view=fetch(identity,a.after,a.limit)
            if base and view.get("operation_id"):
                first=op_pages.local(root,op_pages.page,identity,0,1)["events"][0]
                if (first.get("result") or {}).get("action")=="deploy":
                    from gfctl.adapters.release_cli import ReleaseAdapter
                    view["release_evidence"]=ReleaseAdapter(root).inspect_release(
                        operation_id=view["operation_id"],operation_target=first["result"].get("target"))
            return view,(7 if view.get("gap") or not view.get("operation_id") else 6 if view.get("state")=="RECOVERY_REQUIRED" else 0)
        return {"operations":op_pages.local(root,op_pages.recent) if base else service_call("ops")},0
    from gfctl.adapters.operations_lab import LabDataAdapter
    from gfctl.core.slots import SlotAdapter
    data=LabDataAdapter(root,backup_id=a.backup_id or (a.identifier if g=="backup" else None)) if base else None
    if k in {"offsite verify","offsite restore-plan","offsite restore"} and not a.service:
        raise Blocked("this action requires independently enrolled installed storage")
    if k in {"offsite verify","offsite restore-plan","offsite restore"} and not a.confirm and not a.backup_id:
        raise Invalid("an explicit independently enrolled --backup-id is required")
    if g=="backup" and c in {"list","verify"}:
        if not base: raise Dependency("no backup inspection adapter on this channel")
        return ({"copies":data.observe()["copies"]} if c=="list" else data.verify_copy(a.backup_id or a.identifier)),0
    if k in {"deploy rehearse","backup rehearse"} and not (a.service and k=="deploy rehearse"):
        if not base: raise Blocked("rehearsal requires a fresh local synthetic lab")
        # This command explicitly opts into disposable fixture creation; never into apply against any app host.
        executor=Engine(root,adapter=data)
        plan=executor.make_plan("release-rehearse" if g=="deploy" else "dr-rehearse")
        return executor.apply(plan,request_id=a.request_id or uuid.uuid4().hex,consent_digest=digest(plan)),0
    action="release-rehearse" if a.service and k=="deploy rehearse" else ACTIONS.get(k)
    if not action:
        raise Blocked("no verified local adapter for "+k)
    if a.confirm is None and k in {"deploy apply","rollback apply","cleanup apply","backup restore","offsite restore"}:
        raise Invalid("apply requires an existing approved plan on stdin, --confirm and --request-id")
    original=None
    if a.confirm is not None:
        if not a.request_id:
            raise Invalid("apply requires a stable --request-id")
        original=small_stdin()
        if isinstance(original,dict) and "plan" in original: original=original["plan"]
        if not isinstance(original,dict) or original.get("action")!=action:
            raise Blocked("command does not match approved action")
        if a.backup_id and original.get("target",{}).get("backup_id")!=a.backup_id:
            raise Blocked("requested copy differs from the approved immutable target")
    if base:
        from gfctl.adapters.control_lab import ControlLab
        if action=="deploy":
            from gfctl.adapters.release_cli import ReleaseAdapter
            executor=Engine(root,adapter=ReleaseAdapter(root))
        elif action=="rollback":
            from gfctl.adapters.rollback_lab import RollbackAdapter
            executor=Engine(root,adapter=RollbackAdapter(root))
        elif action=="offsite-upload":
            from gfctl.adapters.offsite_lab import OffsiteLab
            executor=Engine(root,adapter=OffsiteLab(root,backup_id=original["target"].get("backup_id") if original else a.backup_id))
        elif action in ControlLab.supported:
            executor=Engine(root,adapter=ControlLab(root))
        elif action in {"backup","restore"}:
            data=LabDataAdapter(root,backup_id=(original["target"].get("backup_id") if original else a.backup_id or a.identifier))
            executor=Engine(root,adapter=data)
        elif action in {"self-update","self-rollback"}:
            executor=Engine(root,adapter=SlotAdapter(root))
        else:
            executor=base
    if original is not None:
        doc=(executor.apply(original,request_id=a.request_id,consent_digest=a.confirm) if base else
             service_call("apply",{"plan":original,"request_id":a.request_id,"confirm":a.confirm}))
        return doc,0
    selection=a.backup_id or (a.identifier if g=="backup" else None)
    p=executor.make_plan(action) if base else service_call("plan",{"action":action,**({"backup_id":selection} if selection else {})})
    return {"plan":p,"digest":digest(p),"mode":"plan-only","apply":"supply this exact plan on stdin with --request-id and --confirm <digest>"},0


def main(args=None):
    argv=list(sys.argv[1:] if args is None else args)
    try:
        a=parser().parse_args(argv)
    except SystemExit as exc:
        if exc.code and "--json" in argv:
            emit({"schema_version":SCHEMA,"timestamp":utcnow(),"error":"invalid arguments","code":2},True)
        return int(exc.code or 0)
    try:
        if a.group=="production":
            status=["production","status",*(["--json"] if a.json else [])]
            if sorted(argv)!=sorted(status) and argv not in (["production","dashboard"],["production","deploy"]):
                raise Invalid("production accepts exact status [--json], interactive dashboard or the separate root deploy")
        doc,code=execute(a)
        if doc is not None: emit(doc,a.json)
        return code
    except Recovery as exc: return error(6,str(exc),a.json)
    except Dependency as exc: return error(4,str(exc),a.json)
    except Blocked as exc: return error(3,str(exc),a.json)
    except (Invalid,KeyError,TypeError,json.JSONDecodeError) as exc: return error(2,str(exc),a.json)
    except (OSError,ValueError,RuntimeError) as exc: return error(5,str(exc),a.json)
