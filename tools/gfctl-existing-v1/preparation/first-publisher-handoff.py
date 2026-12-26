#!/usr/bin/python3 -ISB
"""One fixed, owner-local, keyless partition handoff. No process/network/site, keys, restore, CI decision, signing or deploy."""
import argparse, contextlib, grp, hashlib, json, os, pwd, re, socket, stat, sys
from pathlib import Path
BEFORE='1a8d5da3f2a1e874bba2a8e59232fee01cec880f';TARGET='566390e0ac3be1c75311c712b7a52234b904e24f';TREE='7ac0982e4c1369a6f57ecd8e51f4e83401fc3d09'
ROOT=Path('/var/lib/gfctl-owner-publisher/first')/TARGET
EXPORT=Path('/var/lib/gfctl-first-export');CONFIG=Path('/etc/gfctl-owner-publisher.json')
CAP={'image.oci.tar':20<<30,'image.json':1<<20,'installed-oci-manifest.json':4<<20,'installed-oci-config.json':4<<20,'canonical-ci.json':1<<20,'publisher-observation.json':8<<20,'compiled-catalog.json':16<<20}
ACL={'system.posix_acl_access','system.posix_acl_default'};sha=lambda b:hashlib.sha256(b).hexdigest();canon=lambda x:(json.dumps(x,ensure_ascii=True,sort_keys=True,separators=(',',':'),allow_nan=False)+'\n').encode('ascii')
def need(ok,msg):
 if not ok:raise ValueError(msg)
def pairs(rows):
 v=dict(rows);need(len(v)==len(rows),'duplicate JSON fields');return v
def obj(b):
 d=json.loads(b,object_pairs_hook=pairs,parse_constant=lambda _:(_ for _ in ()).throw(ValueError('invalid JSON number')));need(type(d) is dict,'object required');return d
def signature(st):return (st.st_dev,st.st_ino,st.st_mode,st.st_uid,st.st_gid,st.st_nlink,st.st_size,st.st_ctime_ns,st.st_mtime_ns)
def acl_free(path):need(not ACL.intersection(os.listxattr(path)),'ACL-controlled paths not supported')
def parents(path):
 need(path.is_absolute() and '..' not in path.parts,'absolute fixed local path required')
 for n in (*reversed(path.parents),path):
  st=n.lstat();need(stat.S_ISDIR(st.st_mode) and st.st_uid==0 and not st.st_mode&0o022,'untrusted issuer directory');acl_free(n)
def fd_input(p,cap,private=True):
 parents(p.parent);s=p.lstat();need(stat.S_ISREG(s.st_mode) and s.st_uid==0 and s.st_nlink==1 and not s.st_mode&(0o077 if private else 0o022) and 0<s.st_size<=cap,'invalid issuer input type/custody/size')
 f=os.fdopen(os.open(p,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC),'rb')
 try:need(signature(os.fstat(f.fileno()))==signature(s)==signature(p.lstat()),'issuer input changed');acl_free(f.fileno());return f,s
 except BaseException:f.close();raise
def stable(p,f,st):need(signature(st)==signature(os.fstat(f.fileno()))==signature(p.lstat()),'issuer input changed while reading')
def small(p,cap,private=True):
 f,st=fd_input(p,cap,private)
 with f:
  b=f.read(cap+1);need(len(b)==st.st_size,'input changed');stable(p,f,st);return b
def group_for(reader):
 c=obj(small(CONFIG,16384,False));gid=c.get('reader_gid');need(type(gid) is int and 0<gid<2**32-1,'a dedicated configured reader_gid required');entry=pwd.getpwnam(reader);g=grp.getgrgid(gid);need(entry.pw_uid>0 and re.fullmatch('[a-z_][a-z0-9_-]{0,30}',reader) and g.gr_name not in ('sudo','docker','adm','wheel','root','users','nogroup','staff'),'dedicated nonprivileged single-reader group required')
 members={x.pw_name for x in pwd.getpwall() if x.pw_gid==gid}|set(g.gr_mem)
 need(members=={reader} and gid in os.getgrouplist(reader,entry.pw_gid),'reader_gid must map to this sole enrolled local reader');return gid,tuple(os.getgrouplist(reader,entry.pw_gid))

def subjects(obs,ci,img,octets):
 need(obs.get('kind')=='gf3-publisher-observation/1' and obs.get('scope')==ci.get('scope')==img.get('scope')=='publisher-canonical' and obs.get('before')==BEFORE and obs.get('target')==ci.get('target')==img.get('target')==TARGET and obs.get('release_tree')==img.get('release_tree')==TREE and obs.get('baseline_catalog_sha256','missing') is None,'not the accepted exact first issuer subject')
 need(ci.get('kind')=='gf3-publisher-ci-subject/1' and ci.get('repository')=='OlehProtsun/GF3' and ci.get('event')=='push' and ci.get('branch')=='PROD2' and all(type(ci.get(k)) is int and ci[k]>0 for k in ('run_id','attempt')) and obs.get('canonical_push_verified') is ci.get('canonical_push_verified') is True,'not observed canonical push CI')
 need(img.get('kind')=='gf3-publisher-oci/1' and img.get('provenance')=='independent-publisher-build-once' and obs.get('canonical_ci_sha256')==sha(octets['canonical-ci.json']) and obs.get('compiled_sha256')==sha(octets['compiled-catalog.json']) and obs.get('image_json_sha256')==sha(octets['image.json']) and obs.get('archive_sha256')==img.get('archive_sha256') and type(img.get('archive_bytes')) is int and 0<img['archive_bytes']<=CAP['image.oci.tar'],'observation evidence hashes disagree')
 for n,key in (('installed-oci-manifest.json','platform_digest'),('installed-oci-config.json','config_digest')):
  need(img.get(key)=='sha256:'+sha(octets[n]) and obs['image'].get(key)==img[key],'issuer metadata bytes/digest differ')
 need(obs['image'].get('id_semantics')=='descriptor-platform-id' and obs['image'].get('release_image_id')==img['platform_digest'] and img['platform_digest']!=img['config_digest'],'exact runtime descriptor required')

def private_dir(p):
 p.mkdir(mode=0o700);parents(p);s=p.lstat();need(s.st_uid==s.st_gid==0 and stat.S_IMODE(s.st_mode)==0o700,'unsafe new private directory')
def publish_dir(p,gid):
 fd=os.open(p,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
 try:os.fchown(fd,0,gid);os.fchmod(fd,0o710);os.fsync(fd)
 finally:os.close(fd)
def output(path,source,expect,size,gid):
 # Only a copy; never change source mode, owner, ACL or other members. Bound memory even for OCI archive.
 fd=os.open(path,os.O_WRONLY|os.O_NOFOLLOW|os.O_CREAT|os.O_EXCL,0o600);h=hashlib.sha256();count=0
 with os.fdopen(fd,'wb') as out:
  for chunk in iter(lambda:source.read(1<<20),b''):
   count+=len(chunk);need(count<=size,'source grew');h.update(chunk);out.write(chunk)
  need(count==size and h.hexdigest()==expect,'issuer data changed');out.flush();os.fchown(out.fileno(),0,gid);os.fchmod(out.fileno(),0o440);os.fsync(out.fileno());acl_free(out.fileno())
def issuer_guard():
 need(sys.platform=='linux' and os.getuid()==os.geteuid()==0 and socket.gethostname().split('.')[0].lower()!='gf-prod-01' and not any(os.environ.get(k) for k in ('SSH_AGENT_PID','SSH_AUTH_SOCK','SSH_CONNECTION','SSH_CLIENT','SSH_TTY','GITHUB_TOKEN','GH_TOKEN','WSL_INTEROP','DOCKER_HOST','DOCKER_CONTEXT','CI','GITHUB_ACTIONS')),'local keyless Linux issuer only, never production')
 os.umask(0o077)

def prepare(reader):
 issuer_guard();group_for(reader);parents(ROOT.parent.parent)
 if not os.path.lexists(ROOT.parent):private_dir(ROOT.parent)
 parents(ROOT.parent);s=ROOT.parent.lstat();need(s.st_gid==0 and stat.S_IMODE(s.st_mode)==0o700,'unsafe existing first issuer root')
 private_dir(ROOT);return dict(kind='gfctl-first-publisher-private-input/1',target=TARGET,private_input=str(ROOT),server_accessed=False)

def run(reader):
 issuer_guard();gid,gids=group_for(reader);src=ROOT/'material';parents(src);need(stat.S_IMODE(src.lstat().st_mode)==0o700 and src.lstat().st_gid==0 and set(os.listdir(src))==set(CAP),'private completed 7-member first capture is required; no other material may be shared');need(stat.S_IMODE(ROOT.lstat().st_mode)==0o700,'private separately captured stdout required')
 observed=small(ROOT/'observe.stdout.json',CAP['publisher-observation.json']);files={n:small(src/n,cap) for n,cap in CAP.items() if n!='image.oci.tar'};need(observed==files['publisher-observation.json'] and canon(obj(observed))==observed,'independently captured successful observe-canonical stdout differs');obs=obj(observed);ci=obj(files['canonical-ci.json']);img=obj(files['image.json']);subjects(obs,ci,img,files);pin=sha(observed)
 parents(EXPORT.parent)
 for p in (EXPORT.parent,*EXPORT.parent.parents):
  st=p.lstat();need(st.st_mode & (0o010 if st.st_gid in gids else 0o001),'owner cannot traverse export ancestor')
 if not os.path.lexists(EXPORT):private_dir(EXPORT);publish_dir(EXPORT,gid)
 parents(EXPORT);es=EXPORT.lstat();need(es.st_gid==gid and stat.S_IMODE(es.st_mode)==0o710,'unexpected reader namespace permissions');claim=EXPORT/TARGET
 # Existing complete or partial claims are never overwritten. Reader cannot traverse until publication commits.
 private_dir(claim);dst=claim/'material';private_dir(dst)
 import io
 for n,b in files.items():output(dst/n,io.BytesIO(b),sha(b),len(b),gid)
 ar=src/'image.oci.tar';f,st=fd_input(ar,CAP['image.oci.tar'])
 with f:
  need(st.st_size==img['archive_bytes'],'archive byte count changed');output(dst/'image.oci.tar',f,img['archive_sha256'],st.st_size,gid);stable(ar,f,st)
 # Stamp from separate local publisher-received stdout, not from destination data. Caller must compare with that trusted result.
 raw=(pin+'\n').encode('ascii');output(claim/'verified-observation.sha256',io.BytesIO(raw),sha(raw),len(raw),gid);publish_dir(dst,gid);publish_dir(claim,gid)
 fd=os.open(EXPORT,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
 try:os.fsync(fd)
 finally:os.close(fd)
 return dict(kind='gfctl-first-publisher-read-only-export/1',target=TARGET,files=7,receipt_sha256=pin,owner_evidence=str(dst),owner_pin=str(claim/'verified-observation.sha256'),signed=False,server_accessed=False)
if __name__=='__main__':
 p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False);p.add_argument('--reader',required=True,help='only enrolled local non-root owner account in the publisher reader group');p.add_argument('--prepare-input',action='store_true',help='create only a new root-private first capture before running the publisher');a=p.parse_args()
 try:print(canon((prepare if a.prepare_input else run)(a.reader)).decode().strip())
 except (ValueError,TypeError,OSError,KeyError,AttributeError) as e:raise SystemExit('STOP. Export not confirmed. Inspect the private issuer claim before any retry: '+str(e))
