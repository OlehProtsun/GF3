"""Host-side fixture builder. Only public synthetic inputs reach the second, read-only ISO."""
from pathlib import Path
import argparse,gzip,hashlib,io,json,os,re,shutil,subprocess,sys,tarfile,zipfile
import pinned_nginx
from pinned_nginx import need,h

ROOT=Path(__file__).absolute().parents[3]
LAB=Path(__file__).absolute().parent
R3="3da3c9d10177e75ceeb9508dcecfe7fd06049492"
R3_TREE="a0bf238fb368d59d23ad5334f275da8280f37902"
PRIOR="ca5a38e27824f4906d551e205374fde1194e4538"
def sh(*args,body=None,timeout=240):
    return subprocess.run([str(x) for x in args],input=body,stdin=None if body is not None else subprocess.DEVNULL,
       stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=True,timeout=timeout).stdout
def cmd(args):return sh(*args).decode().strip()
def write(p,b,mode=0o444):
    with p.open("xb") as f:f.write(b)
    p.chmod(mode)
def canon(d):return json.dumps(d,sort_keys=True,separators=(",",":"),allow_nan=False).encode()
def source(rev,path):
    return sh("git","-C",ROOT,"show",rev+":"+path)
def pack(target):
    need(cmd(["git","-C",ROOT,"rev-parse",R3+"^{tree}"])==R3_TREE,"missing exact R3 checkout; fetch authenticated experimental ref first")
    objects=sh("git","-C",ROOT,"rev-list","--objects","--no-object-names",R3+"^{tree}").splitlines()+[R3.encode()]
    need(len(objects)==len(set(objects)) and all(re.fullmatch(b"[0-9a-f]{40}",i) for i in objects),"R3 tree list malformed")
    raw=sh("git","-C",ROOT,"pack-objects","--stdout","--threads=1","--no-reuse-delta",body=b"\n".join(objects)+b"\n")
    need(len(raw)<60*1024**2,"unexpected source bundle size");write(target,raw);return h(raw)
def make(a):
    w=a.work.resolve(strict=True)
    need(w.is_dir() and not (w/"v1-control").exists() and not a.iso.exists(),"use a new fixture work area and ISO")
    need(re.fullmatch("[0-9a-f]{40}",a.candidate) and a.candidate!=PRIOR and cmd(["git","-C",ROOT,"rev-parse",a.candidate+"^{commit}"])==a.candidate,"exact candidate required")
    ctl=w/"v1-control";ctl.mkdir(mode=0o700);media=w/"v1-iso-tree";media.mkdir(mode=0o700)
    dependencies=a.wheels if a.wheels else ctl/"wheels"
    if not a.wheels:
        dependencies.mkdir();lock=ctl/"lock.txt";write(lock,source(a.candidate,"tools/gfctl/requirements-tui.lock"))
        sh(sys.executable,"-m","pip","--isolated","--disable-pip-version-check","download","--no-deps","--only-binary=:all:",
           "--require-hashes","--dest",dependencies,"-r",lock)
    trust=media/"trust";trust.mkdir()
    for role in ("publisher","observations","lab-authority"):
        k=ctl/(role+".private");sh("openssl","genpkey","-algorithm","ED25519","-out",k);k.chmod(0o600)
        write(trust/(role+".pem"),sh("openssl","pkey","-in",k,"-pubout"))
    pkgs={}
    for name,rev in (("prior",PRIOR),("candidate",a.candidate)):
        d=media/name;d.mkdir();pkg=d/"gfctl-r4.pyz"
        # Run the reviewed builder from the exact selected source; all package bytes are read via Git blobs.
        result=json.loads(sh(sys.executable,"-I","-S","-B",ROOT/"tools/gfctl-install/build.py","--repo",ROOT,"--revision",rev,
                             "--wheels",dependencies,"--out",pkg))
        need(result["source"]==rev and result["sha256"]==h(pkg.read_bytes()) and result["production"] is False,"wrong operator build")
        write(d/"gfctl-r4.pyz.sig",sh("openssl","pkeyutl","-sign","-rawin","-inkey",ctl/"publisher.private","-in",pkg))
        write(d/"run-verified",source(rev,"tools/gfctl-install/run-verified"),0o555);pkgs[name]=result
    md=media/"fixture";md.mkdir();menu=gzip.decompress((LAB/"v1-menu.gz").read_bytes())
    need(h(menu)=="582200f62900359d7e7593ba430c3d35ce10129e47842826bd585bab9b7b995a","pinned v1 menu differs")
    write(md/"v1-menu",menu);p=pack(md/"source.pack")
    pinned_nginx.obtain(md/"nginx.oci.tar",a.nginx_oci)
    for n in ("assemble_stack.py","verify_restore.py","verified_nginx.py","linked_gif.py","guest_cycle.py","lab_tls.py","synthetic_db.py"):write(md/n,(LAB/n).read_bytes())
    # No private keys, SSH credentials, running environment or untracked project files go into the fixture.
    shape={"r3":R3,"tree":R3_TREE,"source_pack_sha256":p,"packages":pkgs,"nginx_sha256":pinned_nginx.ARCHIVE,
           "media_sha256":"ef1955ae757c8b966c83248350331bd3a30f658ced11f387f8ebf05ab3368629"}
    write(media/"inventory.json",canon(shape));write(ctl/"inventory.json",canon(shape),0o600)
    if a.tree_only:
        print(json.dumps({"result":"TREE_ONLY","operator":pkgs,"fixture_files":sum(x.is_file() for x in media.rglob("*"))}));return
    sh("xorriso","-as","mkisofs","-quiet","-R","-J","-V","GF3_R4_V1","-uid","0","-gid","0","-file-mode","0444","-dir-mode","0555","-o",a.iso,media)
    with a.iso.open("rb") as f:iso_sha=hashlib.file_digest(f,"sha256").hexdigest()
    write(ctl/"iso.sha256",iso_sha.encode(),0o600);print(json.dumps({"result":"PREPARED_NOT_INSTALLED","operator":pkgs,"iso_sha256":iso_sha,"fixture_sha256":h(canon(shape))},sort_keys=True))
if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--work",required=True,type=Path);p.add_argument("--iso",required=True,type=Path)
    p.add_argument("--candidate",required=True);p.add_argument("--wheels",type=Path);p.add_argument("--nginx-oci",type=Path)
    p.add_argument("--tree-only",action="store_true",help="build/verify local input bytes without making an ISO or running a VM")
    make(p.parse_args())
