"""Import an already verified LAB OCI by its original immutable reference into one empty guest daemon.
No public registry, image builder, docker tag or production mode.
"""
import contextlib,hashlib,importlib.util,json,os,re,subprocess,sys,tarfile
from pathlib import Path
M=Path('/run/gf3-evening-media')
P='sha256:4c1b3242a7d09a785451ff86f10f7c2d7f03132a926e11e0309ad3da8e49456d'
C='sha256:eba6f5939eb404e0a077c4e5c0040a16b54494b94519f71befe706852206ea8e'
APP='3da3c9d10177e75ceeb9508dcecfe7fd06049492'
A='3a52204b22c8255d751ef3aaa95ce4a96a032ea957354c90638494632974b283'
def need(cv,m):
    if not cv:raise RuntimeError(m)
def sha(f):
    with f.open('rb') as s:return hashlib.file_digest(s,'sha256').hexdigest()
def get(*av,seconds=60):
    return subprocess.run(list(map(str,av)),stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=True,timeout=seconds).stdout
identity=sys.argv[1]
need(os.geteuid()==0 and re.fullmatch('[a-f0-9-]{36}',identity) and Path('/etc/gf3-qemu-attached').read_text().strip()==identity==Path('/sys/class/dmi/id/product_uuid').read_text().strip().lower(),'wrong witnessed synthetic guest')
need(M.is_mount() and all(not get('ip',af,'route','show','default').strip() for af in ('-4','-6')) and not Path('/opt/gf').exists(),'missing sealed media or routed/foreign machine')
docker=['/usr/bin/docker','--host','unix:///run/docker.sock']
need(not get(*docker,'ps','--all','--quiet').strip() and not get(*docker,'image','ls','--all','--quiet').strip(),'requires a truly empty independent daemon')
need(sha(M/'issuer.gpg')=='0335c682ab849a0f44baaddb063f93269c80ef2b2afeec88e378f5b8e7bb6015','wrong lab publisher')
get('/usr/bin/gpgv','--keyring',M/'issuer.gpg',M/'offhost-oci.json.sig',M/'offhost-oci.json')
m=json.loads((M/'offhost-oci.json').read_bytes());archive=M/'application.oci.tar'
need(m['scope']=='disposable-lab-only' and m['release_eligible'] is False and m['image_id']==C and m['image_digest']==P and m['release']==APP and sha(archive)==m['archive_sha256']==A,'source provenance mismatch')
with tarfile.open(archive,'r:') as t:
    def obj(d):
        ent=t.getmember('blobs/sha256/'+d[7:]);need(ent.isfile() and ent.size<4<<20,'bad member')
        data=t.extractfile(ent).read();need(hashlib.sha256(data).hexdigest()==d[7:],'wrong OCI metadata');return json.loads(data)
    man=obj(P);cfg=obj(C)
need(man['config']['digest']==C and cfg['config']['Labels']['org.opencontainers.image.revision']==APP and len(man['layers'])==len(cfg['rootfs']['diff_ids'])==9,'incorrect source tree or platform')
spec=importlib.util.spec_from_file_location('offline_distribution',M/'distribution.py');dist=importlib.util.module_from_spec(spec);spec.loader.exec_module(dist)
ref='localhost:5000/gfctl-disposable@'+P
with dist.exact_pull_source(archive,P,man) as requested:
    get(*docker,'pull','--platform','linux/amd64',ref,seconds=360)
    need(requested=={P,C,*[z['digest'] for z in man['layers']]},'not all original OCI content requested')
im=json.loads(get(*docker,'image','inspect',ref))[0]
need(im['Id'] in (P,C) and ref in im['RepoDigests'] and (im['Os'],im['Architecture'])==('linux','amd64') and im['RootFS']['Layers']==cfg['rootfs']['diff_ids'] and all(im['Config'][k]==cfg['config'][k] for k in ('Entrypoint','WorkingDir','User','Healthcheck','Labels')),'native image identity not preserved')
print(json.dumps(dict(format='gf3-private-digest-import/1',source_sha=APP,manifest=P,config=C,runtime_id=im['Id'],ordered_diffIDs=9,empty_daemon_original=True,default_routes=0,private_only=True)))
