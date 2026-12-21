"""Capture the exact owner GitHub export archives on one job; attest source independently of all native consumer private keys."""
from contextlib import closing
import argparse,hashlib,io,json,os,re,shutil,subprocess,sys,tarfile,zipfile
from pathlib import Path
H=Path(__file__).resolve().parent
R=H.parents[3]
sys.path.insert(0,str(H.parent.parent/"pipeline"))
from inspect_oci import inspect_archive
OWNER="OlehProtsun/GF3"
CONTROL="a6c305e15cda04aa574b07ea434327a6712d62a0"
PRIOR="252a41c029e4d0c72ef9a21bf9b3935e5d5d93d3"
SCHEMAS=("409025dbfc4154af603c0966cc9f5f390b5cf0ee4560695dab43deab6a002263","e7ee5687d83bb39bec77e1c2d8c5d4bcafb9c82b1a3ea29dc753331e5327574d","bde4830292ebd93813adfa191602ec59fedaa30a0e175511bfd888bda3cd03df")
SUBJECTS={
"r3":("3da3c9d10177e75ceeb9508dcecfe7fd06049492","a0bf238fb368d59d23ad5334f275da8280f37902",PRIOR,50821646278,"codex/gf3-r4-lab-oci-r3-pilot",90,SCHEMAS[0]),
"baseline":("864b7e52e410a47165103f9fb4256c3a7e7787ee","64c48421537cde2766366c90003cb731b78b6d9e",CONTROL,50832901780,"codex/gf3-r4-lab-release-oci-controls",90,SCHEMAS[0]),
"first":("e65a767ad7c58d983484375073a958bd944f6a93","894924dfd9877b652edcb4d47a052d1c8d16f721",CONTROL,50832901780,"codex/gf3-r4-lab-release-oci-controls",91,SCHEMAS[1]),
"second":("4967efe8d66d1e5d27022ff944c54cdd83cb47d1","d82520f07b2d977891ec9c4d3829b27cd952dfb2",CONTROL,50832901780,"codex/gf3-r4-lab-release-oci-controls",92,SCHEMAS[2]),
"control":("059cd0030a23e64272cb2af1235b8bfd46d2ab89","a9509b4bc8676d97af3702d6a70165866799a541",CONTROL,50832901780,"codex/gf3-r4-lab-release-oci-controls",92,SCHEMAS[2])}
def need(x,msg):
    if not x:raise ValueError(msg)
def sha(p):
    with p.open("rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()
def raw(d):return (json.dumps(d,sort_keys=True,separators=(",",":"),allow_nan=False)+"\n").encode()
def put(p,b):
    with p.open("xb") as f:f.write(b)
def run(*a,timeout=300):return subprocess.check_output(list(map(str,a)),stdin=subprocess.DEVNULL,timeout=timeout)
def unique(rows):
    need(len(dict(rows))==len(rows),"duplicate JSON field");return dict(rows)
def read(p):return json.loads(p.read_bytes(),object_pairs_hook=unique)
def api(path):return json.loads(run("gh","api","repos/"+OWNER+"/"+path))
def temp():
    root=Path("/home/runner/work/_temp")
    need(os.environ.get("GITHUB_REPOSITORY")==OWNER and os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted" and os.geteuid()!=0 and not Path("/opt/gf").exists()
         and os.environ.get("GITHUB_REF")=="refs/heads/codex/gf3-r4-lab-release-native-consumer" and Path(os.environ["RUNNER_TEMP"])==root,"fixed private hosted lab only")
    os.umask(0o077);return root

def gpg(home,*args):
    return run("/usr/bin/gpg","--no-options","--homedir",home,"--batch","--no-tty","--pinentry-mode","loopback","--passphrase","",*args,timeout=45)
def issuer(home,ring,role):
    home.mkdir(mode=0o700)
    gpg(home,"--quick-generate-key","GF3 isolated "+role+" "+os.environ["GITHUB_RUN_ID"]+" <test@lab.invalid>","ed25519","sign","14d")
    ids=[l.split(":")[9] for l in gpg(home,"--with-colons","--list-secret-keys").decode().splitlines() if l.startswith("fpr:")]
    need(len(ids)==1 and re.fullmatch(r"[A-F0-9]{40}|[A-F0-9]{64}",ids[0]),"unexpected issuer")
    put(ring,gpg(home,"--export",ids[0]));return ids[0]
def sign(home,fp,p):
    gpg(home,"--local-user",fp,"--digest-algo","SHA256","--detach-sign","--output",str(p)+".sig",p)

def download(ident,size,checksum,out):
    need(type(ident) is int and ident>0 and type(size) is int and 0<size<700<<20 and re.fullmatch(r"[0-9a-f]{64}",checksum),"unbounded artifact")
    with out.open("xb") as f:subprocess.run(["gh","api",f"repos/{OWNER}/actions/artifacts/{ident}/zip"],stdout=f,stdin=subprocess.DEVNULL,timeout=450,check=True)
    need(out.stat().st_size==size and sha(out)==checksum,"artifact raw ZIP bytes differ")

def assets(archive,platform):
    data={}
    with tarfile.open(archive,mode="r:") as outer:
        def entry(d):return outer.extractfile("blobs/sha256/"+d[7:])
        man=json.load(entry(platform))
        for layer in man["layers"]:
            with closing(entry(layer["digest"])) as stream,tarfile.open(fileobj=stream,mode="r|*") as t:
                for m in t:
                    n=m.name.removeprefix("./").rstrip("/")
                    parts=n.split("/")
                    need(".." not in parts and not n.startswith("/"),"unsafe OCI member")
                    if ".wh." in n and (n.startswith("app/wwwroot") or n in ("app/.wh.wwwroot","app/.wh..wh..opq",".wh.app",".wh..wh..opq")):
                        raise ValueError("ambiguous deleted static asset in stock layers")
                    if n not in ("app/wwwroot/index.html","app/wwwroot/version.json") and not re.fullmatch(r"app/wwwroot/assets/[A-Za-z0-9._-]+[.]js",n):continue
                    need(m.isfile() and 0<m.size<32<<20,"unqualified static asset")
                    with t.extractfile(m) as f:
                        if n.endswith("/index.html"):index=f.read();data[n]=hashlib.sha256(index).hexdigest()
                        else:data[n]=hashlib.file_digest(f,"sha256").hexdigest()
    js=re.search(rb'(?:src|href)="(/assets/[A-Za-z0-9._-]+[.]js)"',index)
    need(js is not None,"no stock JS reference")
    path=js[1].decode();return {"index":data["app/wwwroot/index.html"],"version":data["app/wwwroot/version.json"],"js_path":path,"js":data["app/wwwroot"+path]}

def acquire(root):
    root.mkdir(mode=0o700)
    pins=read(H/"artifact-pins.json");need(set(pins)==set(SUBJECTS),"missing fixed subject pin")
    for name,(s,tree,ctl,runid,branch,count,schema) in SUBJECTS.items():
        pin=pins[name];ident,size,checksum=pin["id"],pin["size"],pin["sha256"]
        run_info=api("actions/runs/"+str(runid));a=api("actions/artifacts/"+str(ident));wr=a["workflow_run"]
        need(run_info["workflow_id"]==462596404 and run_info["event"]=="push" and run_info["status"]=="completed" and run_info["conclusion"]=="success" and
             run_info["head_sha"]==ctl and run_info["head_branch"]==branch and run_info["repository"]["full_name"]==OWNER==run_info["head_repository"]["full_name"] and
             run_info["run_attempt"]==1 and wr["head_sha"]==ctl and wr["head_branch"]==branch and wr["id"]==runid and
             wr["head_repository_id"]==wr["repository_id"]==1086715477 and a["id"]==ident and a["name"]==f"r4-lab-stock-{name}-oci-{runid}-1"
             and a["size_in_bytes"]==size and a["digest"]=="sha256:"+checksum and not a["expired"],"unqualified build run or artifact for "+name)
        d=root/name;d.mkdir(mode=0o700);zipfile_=d/"source.zip";download(ident,size,checksum,zipfile_)
        with zipfile.ZipFile(zipfile_) as z:
            need(len(z.infolist())==4 and set(z.namelist())=={"application.oci.tar","oci.json","producer.json","SHA256SUMS"},"unexpected archive members")
            for n in z.namelist():
                item=z.getinfo(n);need(0<item.file_size<(650<<20 if n=="application.oci.tar" else 64<<10),"unbounded source member")
                with z.open(item) as src,(d/n).open("xb") as dst:shutil.copyfileobj(src,dst,1<<20)
        zipfile_.unlink()
        archive=d/"application.oci.tar";raw_meta={};q=inspect_archive(archive,s,metadata_out=raw_meta)
        doc=read(d/"producer.json");need(doc["product_sha"]==s and doc["product_tree"]==tree and doc["output"]==q==read(d/"oci.json")
             and doc["workflow_sha"]==ctl and str(doc["run_id"])==str(runid) and str(doc["attempt"])=="1" and doc["registry_publication"] is False
             and doc["release_eligible"] is False and doc["archive_bytes"]==archive.stat().st_size and doc["archive_sha256"]==sha(archive),"producer output differs")
        with tarfile.open(archive,mode="r:") as t:
            need(hashlib.sha256(t.extractfile("index.json").read()).hexdigest()==doc["index_json_sha256"],"wrong index")
        for n,b in raw_meta.items():put(d/n,b)
        out={"format":"gfctl-verified-export-subject/1","scope":"disposable-lab-only","release_eligible":False,"product_sha":s,"product_tree":tree,
             "controller_sha":ctl,"run":runid,"attempt":1,"artifact_id":ident,"artifact_sha256":checksum,"producer_bytes_sha256":sha(d/"producer.json"),
             "platform_digest":q["platform_digest"],"config_digest":q["config_digest"],"layers":q["layers"],"archive_sha256":doc["archive_sha256"],
             "assets":assets(archive,q["platform_digest"]),"schema":schema,"ef_count":count}
        put(d/"subject.json",raw(out))
        print("Verified original owner workflow, exact OCI and static asset bytes:",name,s,flush=True)

def source_sign(root,pub):
    pub.mkdir(mode=0o700);home=root.parent/"private-sourcesigner";fp=issuer(home,pub/"issuer.gpg","export-source")
    for n in SUBJECTS:
        d=pub/n;d.mkdir(mode=0o700)
        subj=read(root/n/"subject.json")|{"source_signer":fp,"source_ring_sha256":sha(pub/"issuer.gpg")}
        put(d/"offhost-oci.json",raw(subj));sign(home,fp,d/"offhost-oci.json")
        subprocess.run(["/usr/bin/gpgv","--keyring",pub/"issuer.gpg",d/"offhost-oci.json.sig",d/"offhost-oci.json"],check=True,capture_output=True)
    run("/usr/bin/gpgconf","--homedir",home,"--kill","gpg-agent")

def fetch_public(out):
    x=api("actions/artifacts/"+os.environ["SOURCE_ID"]);ident=int(os.environ["SOURCE_ID"]);size=x["size_in_bytes"]
    checksum=os.environ["SOURCE_ZIP_SHA"].removeprefix("sha256:");wr=x["workflow_run"]
    need(wr["id"]==int(os.environ["GITHUB_RUN_ID"]) and wr["head_sha"]==os.environ["GITHUB_SHA"] and x["name"]=="r4-independent-export-source-"+str(wr["id"])+"-"+os.environ["GITHUB_RUN_ATTEMPT"]
         and x["digest"]=="sha256:"+checksum and size<1<<20,"incorrect source trust job")
    zpath=out.parent/"signed-sources.zip";download(ident,size,checksum,zpath);out.mkdir(mode=0o700)
    with zipfile.ZipFile(zpath) as z:
        names={n+"/"+f for n in SUBJECTS for f in ("offhost-oci.json","offhost-oci.json.sig")}|{"issuer.gpg"}
        entries=[m for m in z.infolist() if not m.is_dir()]
        need(len(entries)==len(names) and set(m.filename for m in entries)==names,"unexpected public source trust members")
        for e in entries:
            need(e.file_size<48<<10,"oversize source evidence");p=out/e.filename;p.parent.mkdir(parents=True,exist_ok=True);put(p,z.read(e))

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("task",choices=["source","prepare-consumer"]);a=p.parse_args()
    base=temp();root=base/"gf3-clean-subjects";pub=base/"gf3-source-public";acquire(root)
    if a.task=="source":source_sign(root,pub)
    else: fetch_public(pub)
