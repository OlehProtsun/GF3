"""Fixed internal entry for the disposable GitHub runner. Not a deployment or production CLI."""
import json, os, re, sys, traceback
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import native as n

def main():
    os.umask(0o077)
    n.runtime_source()
    mode=sys.argv[1]
    if mode=="init":
        n.need(len(sys.argv)==6,"init exact paths required");n.init(*(Path(v).resolve() for v in sys.argv[2:]));return 0
    if mode=="early-clean-daemon":
        n.need(len(sys.argv)==3,"one early clean discriminator receipt path required")
        from daily_native import early_clean_daemon
        early_clean_daemon(Path(sys.argv[2]).absolute());return 0
    n.need(n.data(n.R/"LAB-ONLY.json")["run"]==os.environ["GITHUB_RUN_ID"],"unowned LAB")
    if mode=="stock-negative":
        r,pp,c=n.modules();target=n.subject("v2")["revision"];calls=[]
        def empty(path,**f):
            n.need(f==dict(branch="PROD2",event="push",head_sha=target,per_page=100),"stock matcher queries wrong authority")
            calls.append(path);return {"total_count":0,"workflow_runs":[]}
        pp.github=empty
        try:pp.verify_ci(target)
        except r.ReleaseError as e:n.need("No PROD2 push CI run" in str(e) and len(calls)==1,"wrong authority refusal")
        else:raise ValueError("stock release authority incorrectly accepted no canonical CI result")
        n.append("stock-authority-negative",no_canonical_result="refused",source="isolated empty API fixture",production_admitted=False);return 0
    if mode=="daily-receive":
        n.need(len(sys.argv)==4,"exact target/manifest required")
        from daily_native import receive_process
        receive_process(*sys.argv[2:]);return 0
    n.wire();r,pp,c=n.modules();ctrl=n.CTX["ctrl"]
    if mode=="prepare":
        sys.argv=[pp.__file__,*sys.argv[2:]];return pp.main()
    if mode=="engine":
        sys.argv=[r.__file__,*sys.argv[2:]];return r.main()
    if mode=="menu":
        from gfctl.tui.single_host_deploy import ManagedConsole
        n.CTX["sd"].verify_tools()
        ManagedConsole(n.CTX["sd"].status(),ctrl.current_v2_ingress).run();return 0
    if mode=="check-v2":n.appcheck("v2");return 0
    if mode in ("next","next2","daily-mismatch"):
        import daily_native as daily
        if mode=="next":
            n.seal_startup=daily.seal_daily
            n.prepare_next()
        elif mode=="next2":daily.prepare_following()
        else:daily.retained_mismatch_negative(daily.observed_site)
        return 0
    if mode in ("check-next","check-next2"):
        n.appcheck(mode[6:]);return 0
    if mode=="rollback":n.rollback();return 0
    raise ValueError("unknown LAB routine")

if __name__=="__main__":
    try:raise SystemExit(main())
    except Exception as e:
        trace=[Path(x.filename).name+":"+str(x.lineno) for x in traceback.extract_tb(e.__traceback__)[-5:]]
        reason=str(e) if type(e) is ValueError and re.fullmatch(r"[a-zA-Z0-9 \[\];:,./()-]{1,140}",str(e)) else str(type(e).__name__)
        print("Scoped rehearsal refused:",reason," at ","/".join(trace),file=sys.stderr,flush=True)
        if n.R.is_dir() and (n.R/"LAB-ONLY.json").is_file():n.append("refused",mode=sys.argv[1],reason=reason,trace=trace)
        raise SystemExit(1)
