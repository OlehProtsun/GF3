"""Build the official, byte-pinned Linux/amd64 Nginx OCI fixture outside the air-gapped guest."""
import gzip, hashlib, io, json, os, re, tarfile, urllib.parse, urllib.request
from pathlib import Path

MAN="sha256:e34b30a4e3653605a212b827a52133b54fb40b187547e5899ecd5f0cbe5f9e90"
CFG="sha256:4e1344beeb5325f610d40944e24a9cdfda2854969343779710cd8bfab9b5b09b"
ARCHIVE="8028cc0a5c6bdf8137347a94860f9047c310e058a0ca18b275e7b534bef4d4de"
I="application/vnd.oci.image.index.v1+json";M="application/vnd.oci.image.manifest.v1+json"
def need(c,m):
    if not c:raise ValueError(m)
def h(b):return hashlib.sha256(b).hexdigest()
def digest(b):return "sha256:"+h(b)

class HTTPSOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,r,*a):
        p=urllib.parse.urlsplit(a[-1]); origin=urllib.parse.urlsplit(r.full_url)
        need(p.scheme=="https" and not p.username and not p.password,"unsafe registry redirect")
        target=super().redirect_request(r,*a)
        if p.netloc!=origin.netloc:target.remove_header("Authorization")
        return target

def obtain(destination,cache=None):
    if cache:
        b=Path(cache).read_bytes();need(len(b)==28538880 and h(b)==ARCHIVE,"wrong official Nginx input")
        with destination.open("xb") as f:f.write(b)
        return
    opener=urllib.request.build_opener(HTTPSOnly())
    def get(url,bound,token=None):
        headers={"User-Agent":"gfctl-isolated-fixture/1","Accept-Encoding":"identity","Accept":M}
        if token:headers["Authorization"]="Bearer "+token
        with opener.open(urllib.request.Request(url,headers=headers),timeout=120) as s:raw=s.read(bound+1)
        need(0<len(raw)<=bound,"official dependency exceeded its pinned size");return raw
    token=json.loads(get("https://auth.docker.io/token?service=registry.docker.io&scope=repository:library/nginx:pull",65536))["token"]
    origin="https://registry-1.docker.io/v2/library/nginx"
    man=get(origin+"/manifests/"+MAN,65536,token);need(digest(man)==MAN,"wrong official Nginx manifest")
    m=json.loads(man);need(m["config"]["digest"]==CFG and len(m["layers"])==8,"wrong Nginx config or layer count")
    blobs={"blobs/sha256/"+MAN[7:]:man}
    for ref in [m["config"],*m["layers"]]:
        d,n=ref["digest"],ref["size"];need(re.fullmatch("sha256:[0-9a-f]{64}",d) and 0<n<64*1024**2,"bad blob descriptor")
        b=get(origin+"/blobs/"+d,n,token);need(n==len(b) and digest(b)==d,"wrong Nginx blob")
        blobs["blobs/sha256/"+d[7:]]=b
    cfg=json.loads(blobs["blobs/sha256/"+CFG[7:]])
    need(cfg["os"]=="linux" and cfg["architecture"]=="amd64" and len(cfg["rootfs"]["diff_ids"])==len(m["layers"]),"wrong Nginx platform")
    for x,target in zip(m["layers"],cfg["rootfs"]["diff_ids"]):
        with gzip.GzipFile(fileobj=io.BytesIO(blobs["blobs/sha256/"+x["digest"][7:]])) as f:raw=f.read(256*1024**2+1)
        need(len(raw)<=256*1024**2 and digest(raw)==target,"unexpected diff-id")
    tag="docker.io/library/nginx:gf3-offline-"+MAN[7:23]
    ix={"schemaVersion":2,"mediaType":I,"manifests":[{"mediaType":m["mediaType"],"digest":MAN,"size":len(man),"platform":{"os":"linux","architecture":"amd64"},"annotations":{"org.opencontainers.image.ref.name":tag,"io.containerd.image.name":tag}}]}
    blobs.update({"index.json":(json.dumps(ix,sort_keys=True,separators=(",",":"))+"\n").encode(),"oci-layout":b'{"imageLayoutVersion":"1.0.0"}\n'})
    with tarfile.open(destination,"x",format=tarfile.PAX_FORMAT) as ar:
        for name,data in sorted(blobs.items()):
            entry=tarfile.TarInfo(name);entry.size=len(data);entry.mode=0o444;entry.mtime=0;ar.addfile(entry,io.BytesIO(data))
    with destination.open("rb") as f:need(hashlib.file_digest(f,"sha256").hexdigest()==ARCHIVE,"official OCI archive checksum differs")
