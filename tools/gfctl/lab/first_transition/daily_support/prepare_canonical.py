#!/usr/bin/env python3
"""One owner-local preparation command, no manual target SHA. Does not connect to a real GF3 host."""
from __future__ import annotations
import argparse, contextlib, importlib.util, hashlib, os, re, sys, tempfile, time
from pathlib import Path
SOURCE_SHA="f554c8e8f2dfb34244ddf946a5319411a631959e5f73ee2c7eb9a26de68e960b"
source=Path(__file__).resolve().with_name("publisher_image.py")
if hashlib.sha256(source.read_bytes()).hexdigest()!=SOURCE_SHA:raise SystemExit("unreviewed publisher implementation")
spec=importlib.util.spec_from_file_location("publisher_image",source);p=importlib.util.module_from_spec(spec);spec.loader.exec_module(p)
REPO_URL="https://github.com/OlehProtsun/GF3.git"
BEFORE_FIELDS={"kind","scope","owner","before","target","machine_sha256","boot","generation","review","before_schema","before_history",
               "workload_sha256","ingress_sha256","ledger_sha256","ci","observed_utc"}

def valid(h,n):return type(h) is str and re.fullmatch(r"[a-f0-9]{%s}"%n,h) is not None and h!="0"*n
def incumbent(raw,ci,clock):
    o=p.json_doc(raw)
    p.need(type(o) is dict and p.canonical(o)==raw and set(o)==BEFORE_FIELDS and
        o["kind"]=="gf3-daily-site-incumbent/1" and o["scope"]=="read-only-before-publisher-consent" and o["owner"]=="v2" and
        valid(o["before"],40) and valid(o["target"],40) and o["before"]!=o["target"]==ci["target"] and
        all(valid(o[k],64) for k in ("machine_sha256","review","before_schema","before_history","workload_sha256","ingress_sha256","ledger_sha256")) and
        type(o["generation"]) is int and o["generation"]>0 and
        type(o["boot"]) is str and re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}",o["boot"]) and o["boot"].replace("-","")!="0"*32 and
        type(o["observed_utc"]) is int and 0<=clock-o["observed_utc"]<=180 and
        type(o["ci"]) is dict and o["ci"]=={"run":ci["run_id"],"attempt":ci["attempt"]} and all(type(v) is int and v>0 for v in o["ci"].values()),
        "owner-local actual incumbent observation missing, stale, not current target/attempt or mismatched")
    return o
def discover(tool):
    m=p.stock(tool,"deploy/security/gf3_prepare_release.py");target=m.public_tip()
    ci=p.canonical_ci(target,tool,"publisher-canonical")
    p.need(ci["canonical_push_verified"] is True and ci["target"]==target,"no independent current canonical tip")
    return ci
def exact_checkout(existing,target,temp):
    if existing is not None:
        repo=Path(existing).resolve(strict=True)
        try:
            if p.readref(repo,target+"^{commit}")==target:
                tree=p.readref(repo,target+"^{tree}");p.git_roster(repo,target,tree);return repo,tree
        except (ValueError,OSError):pass
    # Fresh read-only clone objects, not a fetch into the user's working branch and no credential.
    repo=Path(temp)/"source";repo.mkdir(mode=0o700)
    env={"GIT_CONFIG_NOSYSTEM":"1","GIT_CONFIG_GLOBAL":"/dev/null","GIT_TERMINAL_PROMPT":"0"}
    p.run(("git","-C",repo,"init","-q"),env=env)
    p.run(("git","-C",repo,"-c","credential.helper=","-c","http.followRedirects=false","fetch","--no-tags","--depth=1",REPO_URL,target),env=env,timeout=600)
    p.need(p.readref(repo,"FETCH_HEAD^{commit}")==target,"fetched exact canonical commit not matched")
    tree=p.readref(repo,target+"^{tree}");p.git_roster(repo,target,tree);return repo,tree
def publish_build_claim(out,raw):
    """Keyless Linux issuer only. Existing SHA, including an empty one, is never replaced."""
    import ctypes
    dest=out.parent;parent=dest.parent
    p.need(out.name=="material" and bool(p.SHA40.fullmatch(dest.name)),"wrong managed claim location")
    fn=getattr(ctypes.CDLL(None,use_errno=True),"renameat2",None)
    p.need(fn is not None,"exclusive directory publication unavailable; no build")
    fn.argtypes=(ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint);fn.restype=ctypes.c_int
    fd=os.open(parent,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    def rename(old,new):
        if fn(fd,os.fsencode(old),fd,os.fsencode(new),1):  # RENAME_NOREPLACE, same held directory
            e=ctypes.get_errno();raise OSError(e,os.strerror(e))
    try:
        p.need(os.path.samestat(parent.lstat(),os.fstat(fd)),"publisher release root changed")
        tmp=Path(tempfile.mkdtemp(prefix=".before-build-",dir=parent))
        ident=tmp.lstat();published=False
        try:
            p.write_new(tmp/"incumbent.json",raw);(tmp/"material").mkdir(mode=0o700)
            for path in (tmp/"material",tmp):
                leaf=os.open(path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
                try:os.fsync(leaf)
                finally:os.close(leaf)
            rename(tmp.name,dest.name);published=True
            os.fsync(fd)  # stdin, output and all ancestor entries are stable before the build subprocess
        except BaseException:
            # Synchronous local failure only: no caller could have issued Buildx yet. Retain
            # unknown nodes; never touch another SHA, image, live daemon or previously issued claim.
            if published and os.path.samestat(dest.lstat(),ident):rename(dest.name,tmp.name)
            if os.path.lexists(tmp) and os.path.samestat(tmp.lstat(),ident):
                marker=tmp/"incumbent.json";folder=tmp/"material"
                if os.path.lexists(marker):marker.unlink()
                if os.path.lexists(folder):folder.rmdir()
                tmp.rmdir();os.fsync(fd)
            raise
    finally:os.close(fd)


def prepare(args):
    tool=p.tool_pin(args.tool);p.scope_guard("publisher-canonical")
    ci=discover(tool);target=ci["target"];raw=p.read_bounded(args.incumbent,16384);o=incumbent(raw,ci,int(time.time()))
    restored=Path(args.restored_dir).resolve(strict=True);ctl=p.stock(tool,"deploy/security/gf3_same_host_control.py")
    p.need(str(restored)!="/data" and not str(restored).startswith(("/var/lib/docker/volumes/","/opt/gf/")),"owner must provide independently restored private copy, not live data")
    pre=p.restored_witness(restored,ctl,require_sidecar_free=True)
    p.need(pre["schema"]==o["before_schema"] and pre["history"]==o["before_history"],"local restored copy differs from actual incumbent schema/history")
    baseline=Path(args.baseline_compiled).resolve(strict=True) if args.baseline_compiled else None
    if baseline is not None:p.compiled_ids(p.read_bounded(baseline,16<<20))
    else:p.need(o["before"]=="1a8d5da3f2a1e874bba2a8e59232fee01cec880f","previous actual OCI compiled evidence required")
    # Do read-only source/CI checks *before* claiming this SHA. A quota or restore error cannot
    # poison <target>, and a new explicit operator invocation must observe the current subject again.
    managed=getattr(args,"owner_managed_receiver",False)
    out=Path(args.out).absolute();before_claim=out.parent
    if managed:
        p._check_owner_receiver()   # also required at lease acquisition; no arbitrary endpoints or options
        cfg=p.json_doc(p.read_bounded("/etc/gfctl-owner-publisher.json",65536))
        p.need(Path(args.tool)==Path("/opt/gfctl-owner/OWNER/stock-tool") and args.source_repo is None and
               (args.builder,args.builder_socket,args.builder_root,args.restored_dir)==tuple(cfg[k] for k in ("builder","builder_socket","builder_root","restore")) and
               baseline==Path("/var/lib/gfctl-owner-publisher/releases")/o["before"]/"material/compiled-catalog.json", "issuer settings differ from enrolled inputs")
        p.need(out==Path("/var/lib/gfctl-owner-publisher/releases")/target/"material" and
               not os.path.lexists(before_claim) and not args.clean_socket and not args.clean_root,
               "unexpected or already claimed owner result; no replay")
    p.need(not os.path.lexists(out) and not os.path.lexists(out.parent/(out.name+".publisher-observation.sha256")),"new exact result path required")
    build=p.Daemon(args.builder_socket,args.builder_root)
    with tempfile.TemporaryDirectory(prefix="gf3-public-source-") as td:
        repo,tree=exact_checkout(args.source_repo,target,td)
        p.same_ci(ci,p.canonical_ci(target,tool,"publisher-canonical"))
        receiver=p.owner_receiver() if managed else contextlib.nullcontext((args.clean_socket,args.clean_root))
        with receiver as (sock,rt):
            clean=p.Daemon(sock,rt)
            p.need(build.socket!=clean.socket and build.root!=clean.root and not clean.command("image","ls","-aq").stdout.strip()
                  and not clean.command("container","ls","-aq").stdout.strip(),"distinct empty local qualification daemon required")
            def claim():publish_build_claim(out,raw)
            image=p.build_once(repo,target,out,tool=tool,expected_tree=tree,builder_socket=build.socket,builder_root=build.root,
                               builder_name=args.builder,scope="publisher-canonical",**({"claim":claim} if managed else {}))
            loaded=p.load_exact(out,clean.socket,tool=tool,data_root=clean.root,require_empty=True)
            obs=p.qualify_normal(out,clean.socket,restored,tool=tool,data_root=clean.root,before=o["before"],baseline_compiled=baseline)
            p.need(obs["image"]==loaded and obs["target"]==target and obs["before"]==o["before"] and obs["before_schema"]==o["before_schema"]
                   and obs["before_history"]==o["before_history"] and p.restored_witness(restored,ctl,require_sidecar_free=True)==pre,
                   "actual publisher witness changed from reviewed incumbent/restore")
    p.same_ci(ci,p.canonical_ci(target,tool,"publisher-canonical"))
    observed_sha=p.file_sha(out/"publisher-observation.json",1<<20)[0]
    pin=out.parent/(out.name+".publisher-observation.sha256");p.write_new(pin,(observed_sha+"\n").encode("ascii"))
    if managed:p.write_new(out.parent/"receiver-retired.json",p.canonical({"kind":"gf3-owner-qualification-closed/1","target":target,
        "before":o["before"],"ci":o["ci"],"observation_sha256":observed_sha,"receiver_retired":True,"site_effects":False}))
    return {"kind":"gf3-owner-local-publisher-prepared/1","scope":"local preparation only; requires fresh owner/site checks and explicit signing/transfer","target":target,
       "release_tree":tree,"canonical_ci":{"run":ci["run_id"],"attempt":ci["attempt"]},"archive_sha256":image["archive_sha256"],
       "observation_sha256":observed_sha,"observation_pin_file":str(pin),"publisher_signature_issued":False,"site_import_authorized":False,"deploy_authorized":False}
def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument("--tool",required=True);ap.add_argument("--discover-only",action="store_true")
    for x in ("incumbent","restored-dir","baseline-compiled","source-repo","out","builder-socket","builder-root","clean-socket","clean-root"):
        ap.add_argument("--"+x)
    ap.add_argument("--owner-managed-receiver",action="store_true",help="fixed enrolled local issuer only; private receiver per preparation")
    ap.add_argument("--builder",default="default");args=ap.parse_args()
    if args.discover_only:result=discover(args.tool)
    else:
        p.need(all(getattr(args,x) for x in ("incumbent","restored_dir","out","builder_socket","builder_root")) and (args.owner_managed_receiver or (args.clean_socket and args.clean_root)),"actual incumbent, private restore, output, builder and clean daemon paths required")
        result=prepare(args)
    print(p.canonical(result).decode("ascii").strip())
if __name__=="__main__":
    try:main()
    except Exception as e:
        print(p.rest_transport().describe(e) or ("PREPARE_REFUSED: "+(str(e) if isinstance(e,ValueError) else type(e).__name__)),file=sys.stderr);raise SystemExit(3)
