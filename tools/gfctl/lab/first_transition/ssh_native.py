"""Disposable hosted LAB bindings for the *installed* single-host [11]; never installed in TOOL/APP.

The HTTPS/SQLite/OCI image, recovery points, two retained native fds, native review/expiry/
one-shot workload, traffic fence and cutover stay real. Only external GH/GHCR release authority,
physical host enrollment and test feeds are local LAB authorities. No production service or repository.
"""
import contextlib, fcntl, hashlib, json, os, re, sys, traceback
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import native as n

def seed_initial():
    n.runtime_source()
    ns="gf3-existing-v1-startup-volume-identity-v1"; folder=n.REG.parent/"inbox/startup-identity"
    n.mkdir(folder); vol=n.volume();db=vol/"SQLite.db"
    fw=Path("/sys/devices/virtual/dmi/id/product_uuid").read_bytes().strip().lower()
    n.need(re.fullmatch(rb"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}",fw),"no actual VM firmware identity")
    def owner(x):return [x.stat().st_uid,x.stat().st_gid]
    who=dict(machine=n.machine_sha(),firmware=n.digest(b"gf3-managed-hook-commissioning-firmware-v1:"+fw),
        volume="gf3-data",database="SQLite.db",trusted_parent_inode=n.describe(n.REG.parent),
        local=dict(volume_inode=n.describe(vol),database_inode=n.describe(db),volume_owner=owner(vol),database_owner=owner(db)))
    stamp=(n.REG/"enrolled-volume").read_text("ascii").strip()
    n.signed(folder/"initial.json",dict(kind="gf3-existing-v1-startup-identity/1",scope="record-existing-gf3-data-only;no-deploy-no-migration-no-control",
        initial_sha256=None,already_present=[None,None,None],base=who,token=stamp),"site",ns)
    n.append("signed-disposable-enrollment",real_machine=True,actual_volume_inode=True,distinct_disposable_site_key=True,independent_production_signature=False)

def local_evidence(slot=None):
    n.trusted_mirror(); s=n.subject(slot)
    if slot is None:n.need(n.git(n.MIRROR,"rev-parse","refs/heads/PROD2")==s["revision"],"wrong private fixture tip")
    cat=n.data(n.R/("catalog-"+(slot or n.phase())+".json"))
    ids=[row["id"] for row in cat["migrations"]]; enc=json.dumps(cat,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False).encode("utf-8")
    hist=hashlib.sha256(b'gfctl-sqlite-history-v1\0')
    for mid in ids:
        b=mid.encode("utf-8");hist.update(len(b).to_bytes(4,"big")+b)
    return dict(gate_id="gf3-single-host-release",gate_version=1,target_sha=s["revision"],tree=s["tree"],
        ci_run_id=n.m_ci()[0],ci_attempt=n.m_ci()[1],ci_path=".github/workflows/ci.yml",
        ci_blob_sha=n.localgit("rev-parse","--verify",s["revision"]+":.github/workflows/ci.yml"),
        image_ref=s["image"],platform_digest=s["platform"],config_digest=s["config"],rootfs_sha256=s["layers"],
        ef_migration_count=len(ids),ef_history_sha256=hist.hexdigest(),ef_catalog_sha256=n.digest(enc))

class FixtureAuthority:
    """No network, no signatures fabricated on behalf of GitHub. All declared facts are measured on LAB objects."""
    @staticmethod
    def inspect_verified_release():return local_evidence()
    @staticmethod
    def stage_verified_image(e):
        v=local_evidence();n.need(e==v,"immutable staged local fixture changed")
        row,=json.loads(n.dk("image","inspect",e["image_ref"]))
        n.need(row["Id"]==e["image_ref"] and row["Config"]["Labels"]["org.opencontainers.image.revision"]==e["target_sha"]
               and n.digest(json.dumps(row["RootFS"]["Layers"],separators=(",",":")).encode())==e["rootfs_sha256"],
               "physical Docker subject mismatch")
        return v

def diag(operation,func):
    def call(*args,**kwargs):
        try:return func(*args,**kwargs)
        except Exception as e:
            stack=[];err=e
            for _ in range(5):
                if err is None:break
                source=traceback.extract_tb(err.__traceback__)[-1:]
                stack.extend([type(err).__name__+":"+Path(x.filename).name+":"+str(x.lineno) for x in source])
                err=err.__cause__
            reason=getattr(e,"step","")
            n.append("ssh-hold",slot=n.phase(),operation=operation,category=reason if re.fullmatch(r"[a-z-]{1,24}",reason) else "unknown",frames=stack)
            raise
    return call

def wire():
    n.runtime_source();n.need(n.data(n.R/"LAB-ONLY.json")["run"]==os.environ["GITHUB_RUN_ID"],"unowned LAB")
    n.wire();r,pp,c=n.modules()
    c.STARTUP_ROOT=n.REG;c.STARTUP_DB=n.volume()/"SQLite.db"
    from gfctl.adapters import ssh_daily_deploy as daily, single_host_deploy as stock
    ctrl=n.CTX["ctrl"]
    daily.ENTRY=n.R/"LAB-ONLY.json";daily.TRUST=n.R/"unconfigured-external-policy"
    daily._controller=lambda:ctrl;daily._consumer=lambda:FixtureAuthority
    import ssh_management as managed
    managed.bind()
    return daily,stock,ctrl

def load_slot(stock,ctrl):
    """The same lock flavor and FD validation used by stock. LAB cannot claim a real cold installation."""
    stock.VIEW_HOME=n.BIN/"runtime"
    fd=os.open(stock.VIEW_HOME,os.O_RDONLY|os.O_CLOEXEC|os.O_DIRECTORY|os.O_NOFOLLOW)
    fcntl.flock(fd,fcntl.LOCK_SH)
    source=n.BIN/"gfctl-live-r4.pyz"
    sys.path.insert(0,str(source))
    from live_bundle import unpack
    manifest,entries=unpack(source.read_bytes())
    # Compare every byte, not just wheel/module file names. Cache baseline bytes only after reviewing signed/pinned package.
    n.need(manifest["source_sha"]==n.data(n.META)["tool"] and n.digest(source.read_bytes())==n.data(n.META)["kit_pyz_sha256"],"wrong installed wheel")
    def recheck():
        ctrl.current_v2_ingress()
        for name,val in entries.items():
            dest=stock.VIEW_HOME/name;st=dest.lstat()
            n.need(st.st_uid==0 and not st.st_mode&0o222 and st.st_nlink==1 and not dest.is_symlink() and dest.read_bytes()==val,"installed LAB slot changed")
    stock.bind_tool_lease(fd,recheck)
    return fd

def advance(slot):
    n.wire()
    before={"next":"v2","next2":"next"}[slot];n.need(n.phase()==before,"wrong predecessor")
    ctrl=n.CTX["ctrl"];st=ctrl.load()
    n.need(st["active"] is None and st["owner"]=="v2" and n.localgit("rev-parse","HEAD")==n.subject("v2" if slot=="next2" else before)["revision"]
        and any(v["action"]=="deploy" and v["target"]==n.subject(before)["revision"] and v["status"]=="release-completed" for v in st["requests"].values()),
        "no stock completed predecessor")
    used=n.STATE/n.CTX["pp"].FIRST_USED
    first=n.digest(used.read_bytes())
    n.need(n.data(used)["target"]==n.subject("v2")["revision"],"first grant not spent")
    if slot=="next": n.write(n.R/"one-time-before.json",dict(grant=first,inode=n.describe(used),custody=n.alias_snapshot()))
    else:
        n.need(n.data(n.R/"one-time-before.json")==dict(grant=first,inode=n.describe(used),custody=n.alias_snapshot()),"unexpected new owner role or first grant")
    n.create_canary(slot,n.volume());n.write(n.R/("before-"+slot+".json"),n.database_basis())
    n.cmd("git","--git-dir",n.MIRROR,"update-ref","refs/heads/PROD2",n.subject(slot)["revision"],n.subject(before)["revision"])
    n.write(n.R/"phase.json",{"slot":slot})

def main():
    os.umask(0o077);n.runtime_source();mode=sys.argv[1]
    if mode=="init":
        paths=[Path(v).resolve(strict=True) for v in sys.argv[2:]];n.need(len(paths)==4,"expected four fixed paths")
        n.init(*paths,ssh=True)
        for tag in ("v2","next","next2"):
            f=paths[0]/("catalog-"+tag+".json");n.need(f.is_file() and not f.is_symlink() and f.stat().st_size<16<<20,"unreviewed LAB catalog")
            n.write(n.R/f.name,f.read_bytes())
        import ssh_management as m
        m.setup()
        return
    n.need(n.data(n.R/"LAB-ONLY.json")["run"]==os.environ["GITHUB_RUN_ID"],"unowned LAB")
    if mode=="transport":
        n.need(os.getuid()==os.geteuid()==0 and os.isatty(0) and os.isatty(1),"not an authenticated real PTY")
        print("GF3 LAB SSH terminal verified",flush=True);return
    if mode in ("next","next2"):return advance(mode)
    if mode=="rollback-point":
        n.wire();n.need(n.phase()=="next" and n.localgit("rev-parse","HEAD")==n.subject("next")["revision"],"rollback must begin at B")
        n.create_canary("pre-rollback",n.volume());n.write(n.R/"rollback-witness.json",n.database_basis());return
    if mode=="check-rollback":
        n.wire();r,pp,c=n.modules();target=n.subject("v2")
        state=n.CTX["ctrl"].load()
        valid=[k for k,v in state["requests"].items() if v["action"]=="rollback-image" and v["status"]=="rollback-completed"]
        manifest=n.data(r.active_bundle()/"release.json")
        n.need(len(valid)==1 and state["active"] is None and manifest["managed_image_rollback"]==valid[0] and
               manifest["sha"]==n.localgit("rev-parse","HEAD")==target["revision"] and r.container("gf3-app")["Image"]==target["image"]
               and n.database_basis()==n.data(n.R/"rollback-witness.json"),"stock managed rollback lost its physical/data proof")
        pp.verify_health(target["revision"],r.topology(),n.NGINX)
        n.append("rollback-confirmed",request=valid[0],sqlite_same=True,pre_rollback_gif_preserved=True,actual_git_reverted=True,actual_https_db=True);return
    if mode=="check":
        n.wire()
        if n.phase()!="next2":n.appcheck(n.phase());return
        import sqlite3,contextlib,ssh_migration as migration
        base=n.data(n.R/"before-next2.json");now=n.database_basis();r,pp,_=n.modules();s=n.subject("next2")
        n.need(now["ef"]==base["ef"]+[migration.MID] and {k:v for k,v in now.items() if k!="ef"}=={k:v for k,v in base.items() if k!="ef"}
               and n.localgit("rev-parse","HEAD")==n.data(r.active_bundle()/"release.json")["sha"]==s["revision"]
               and r.container("gf3-app")["Image"]==s["image"],"real corrected EF migration changed prior data/identity")
        db=n.volume()/"SQLite.db"
        with contextlib.closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as cx:
            cx.execute("PRAGMA query_only=ON")
            row=[c for c in cx.execute("PRAGMA table_info(communication_message)") if c[1]==migration.COLUMN]
            n.need(len(row)==1 and row[0][2:] == ("TEXT",0,None,0) and
                   cx.execute("SELECT COUNT(*) FROM communication_message WHERE gfctl_disposable_note IS NOT NULL").fetchone()==(0,),
                   "uncertain real nullable migration result")
        pp.verify_health(s["revision"],r.topology(),n.NGINX)
        n.append("corrected-ef-deploy",migration=migration.MID,history_before=len(base["ef"]),history_after=len(now["ef"]),
            sqlite_inode=now["inode"],rows_sha256=now["rows"],media_files=len(now["media"]),existing_records_and_gifs_preserved=True,actual_https_db=True,
            prior_first_grant_reissued=False);return
    if mode!="menu":raise ValueError("unknown SSH LAB portion")
    daily,stock,ctrl=wire()
    daily.plan=diag("plan",daily.plan);daily.apply=diag("apply",daily.apply)
    from gfctl.tui.single_host_deploy import ManagedConsole
    fd=load_slot(stock,ctrl)
    try: stock.verify_tools();ManagedConsole(stock.status(),ctrl.current_v2_ingress).run()
    finally:os.close(fd)

if __name__=="__main__":
    try:main()
    except Exception as ex:
        # Keep terminal, env and credentials private; deepest traceback names/line numbers are enough.
        print("Isolated native SSH stage failed:",type(ex).__name__,[(Path(x.filename).name,x.lineno) for x in traceback.extract_tb(ex.__traceback__)[-5:]],file=sys.stderr)
        raise SystemExit(1)
