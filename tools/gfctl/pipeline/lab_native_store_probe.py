"""An explicitly disposable Docker/BuildKit smoke test. Never imports/runs GF3 or changes a live daemon."""
from __future__ import annotations
import hashlib, json, os, re, shutil, subprocess, sys, tarfile, time
from pathlib import Path
from datetime import datetime, timezone

W=Path("/var/lib/gfctl-lab-native-smoke")
def require(v, why):
    if not v: raise RuntimeError(why)
def call(*args, deadline=100, check=True):
    p=subprocess.run(list(map(str,args)),stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=deadline)
    t=p.stdout.decode(errors="replace")
    if check and p.returncode:
        # Only known noncredentialed lab commands are called.
        print("GF3_RESULT probe-failure",args[0],args[1],p.returncode,t[-550:].replace("\n"," | "),flush=True)
        raise RuntimeError("native smoke subcommand failed")
    return t.strip(),p.returncode
def mark(k, **fields):
    print("GF3_RESULT native-probe "+json.dumps(dict(phase=k,mode=MODE,utc=datetime.now(timezone.utc).isoformat(),**fields),sort_keys=True),flush=True)
def dig(p):
    with p.open('rb') as f:return "sha256:"+hashlib.file_digest(f,'sha256').hexdigest()
def rec(x):
    return json.loads(call("docker","image","inspect",x)[0])[0]
def gate():
    require(os.geteuid()==0 and Path("/run/gf3-evening-media").is_mount() and
       re.fullmatch(r"gf3ev-r4-(?:classic|snap)-[a-f0-9]{8}",Path("/etc/hostname").read_text().strip()) and
       not Path('/opt/gf').exists() and all(not call("ip",a,"route","show","default")[0] for a in ('-4','-6'))
       and call('systemd-detect-virt','--vm')[0]=='oracle','non-disposable hostname/route/context')
    require(Path('/etc/os-release').read_text().find('VERSION_ID="26.04"')>=0,'wrong guest OS')
    require(not W.exists() and not Path('/etc/docker/daemon.json').exists(),'dirty guest refused')
def main():
    gate()
    W.mkdir(mode=0o700)
    require(not call("systemctl","is-active","--quiet","containerd.service",check=False)[1]==0,'containerd already active')
    require(not call("systemctl","is-active","--quiet","docker.service",check=False)[1]==0,'Docker already active')
    dc=Path("/etc/docker");dc.mkdir(mode=0o755,exist_ok=True)
    with (dc/"daemon.json").open("x") as f:json.dump({"features":{"containerd-snapshotter":MODE=="snap"}},f)
    for service in ("containerd","docker"):
        start=time.monotonic();mark("before-service",service=service)
        call("systemctl","start",service,deadline=140)
        require(call("systemctl","is-active",service)[0]=="active","unit did not stay active")
        mark("service-active",service=service,seconds=round(time.monotonic()-start,3))
    info=json.loads(call("docker","info","--format","{{json .}}",deadline=35)[0])
    require(not info["Images"] and not info["Containers"],"nonempty daemon")
    mark("daemon",driver=info["Driver"],driver_status=info["DriverStatus"],server=info.get("ServerVersion"))
    st=any("io.containerd.snapshotter" in str(t) for t in (info["DriverStatus"] or []))
    require(st==(MODE=="snap"),"requested store selection not independently observed")
    ctx=W/'ctx';ctx.mkdir();root=ctx/'root';root.mkdir()
    required={"/usr/bin/true"}
    deps=call('ldd','/usr/bin/true')[0]
    for s in re.findall(r'(/[A-Za-z0-9/_.+-]+)',deps):required.add(s)
    for s in required:
        src=Path(s);require(src.resolve().is_file(),"missing probe binary dependency")
        dst=root/s.lstrip('/');dst.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(src,dst)
    (ctx/"Dockerfile").write_text('FROM scratch\nCOPY root/ /\nLABEL org.gf3.lab.kind="native-trial-only"\nENTRYPOINT ["/usr/bin/true"]\n')
    ref="localhost:5000/gfctl-r4-qualification:probe";start=time.monotonic()
    mark("buildkit-start",builder="local default",network="none")
    call("docker","buildx","build","--load","--network=none","--pull=false","--provenance=false","--progress=plain","--tag",ref,ctx,deadline=220)
    img=rec(ref);require(img["Os"]=="linux" and img["Architecture"]=="amd64" and img["Config"]["Labels"]["org.gf3.lab.kind"]=="native-trial-only","wrong built probe")
    require(len(img["RootFS"]["Layers"])==1,"unexpected layer count")
    mark("buildkit-done",image_id=img["Id"],descriptor=(img.get("Descriptor") or {}).get("digest"),seconds=round(time.monotonic()-start,3))
    out=W/"probe.tar";call('docker','image','save','--output',out,ref,deadline=90)
    require(out.stat().st_size>32768,'empty native archive');archive_sha=dig(out)
    # This project-local image is the only one in this fresh fenced, disposable daemon; remove before a true import.
    call('docker','image','rm',ref)
    require(call('docker','image','inspect',ref,check=False)[1]!=0,'image persisted across removal')
    call('docker','image','load','--input',out,deadline=90)
    now=rec(ref);require(now['Id']==img['Id'] and now['RootFS']==img['RootFS'] and now['Config']['Entrypoint']==['/usr/bin/true'],'import differs from producer')
    cid=call('docker','create','--network=none','--pull=never',ref)[0]
    require(re.fullmatch('[a-f0-9]{64}',cid) is not None,'missing real CID')
    call('docker','start',cid)
    require(call('docker','wait',cid)[0]=='0','probe process failed')
    c=json.loads(call('docker','container','inspect',cid)[0])[0]
    require(c['Id']==cid and c['Image']==img['Id'] and c['HostConfig']['NetworkMode']=='none' and c['State']['ExitCode']==0,'wrong actual runtime')
    mark('roundtrip-and-run',archive_sha256=archive_sha,bytes=out.stat().st_size,runtime_image_id=c['Image'],container_id=cid,
        container_manifest=(c.get('ImageManifestDescriptor') or {}).get('digest'),ordered_diff_ids=now['RootFS']['Layers'],
        baked_original_id=img['Id'],proves='synthetic scratch process, not GF3')
if __name__=="__main__":
    MODE=sys.argv[1]
    require(MODE in {'snap','classic'},'invalid store')
    main()
