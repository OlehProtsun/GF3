#!/usr/bin/python3 -ISB
"""LAB: kernel-enforced multi-user DAC, temporary files only. No live credentials, daemon, network, users/groups or system configuration changes."""
import argparse, grp, hashlib, importlib.util, json, os, pwd, re, shutil, socket, stat, struct, subprocess, sys, tempfile
from pathlib import Path
arg=argparse.ArgumentParser(allow_abbrev=False);arg.add_argument('--helper',type=Path,required=True);arg.add_argument('--expect-sha256',required=True);arg.add_argument('--mode',choices=('schema-only','hosted-multiuid'),required=True);a=arg.parse_args();helper=a.helper.resolve(strict=True);raw=helper.read_bytes();assert re.fullmatch('[a-f0-9]{64}',a.expect_sha256) and hashlib.sha256(raw).hexdigest()==a.expect_sha256
sp=importlib.util.spec_from_file_location('first_handoff',helper);m=importlib.util.module_from_spec(sp);sp.loader.exec_module(m);b=m.canon;digest=m.sha
# Synthetic *for permission tests only*, not an actual release, OCI qualification or proof of canonical CI.
def fixture():
 data={'installed-oci-config.json':b({'synthetic':'config'}),'installed-oci-manifest.json':b({'synthetic':'manifest'}),'image.oci.tar':b'NONPRODUCTION_SYNTHETIC_OCI_BYTE_ROSTER\n','compiled-catalog.json':b({'synthetic':'compiled'})};ci={'kind':'gf3-publisher-ci-subject/1','repository':'OlehProtsun/GF3','scope':'publisher-canonical','event':'push','branch':'PROD2','run_id':1,'attempt':1,'canonical_push_verified':True,'target':m.TARGET};data['canonical-ci.json']=b(ci)
 img={'kind':'gf3-publisher-oci/1','scope':'publisher-canonical','target':m.TARGET,'release_tree':m.TREE,'provenance':'independent-publisher-build-once','archive_sha256':digest(data['image.oci.tar']),'archive_bytes':len(data['image.oci.tar']),'platform_digest':'sha256:'+digest(data['installed-oci-manifest.json']),'config_digest':'sha256:'+digest(data['installed-oci-config.json'])};data['image.json']=b(img);obs={'kind':'gf3-publisher-observation/1','scope':'publisher-canonical','before':m.BEFORE,'target':m.TARGET,'release_tree':m.TREE,'canonical_push_verified':True,'baseline_catalog_sha256':None,'image_json_sha256':digest(data['image.json']),'archive_sha256':img['archive_sha256'],'compiled_sha256':digest(data['compiled-catalog.json']),'canonical_ci_sha256':digest(data['canonical-ci.json']),'image':{'id_semantics':'descriptor-platform-id','release_image_id':img['platform_digest'],'platform_digest':img['platform_digest'],'config_digest':img['config_digest']}};data['publisher-observation.json']=b(obs);return data,obs,ci,img
files,obs,ci,img=fixture();m.subjects(obs,ci,img,files);cnt=1
for o,c,i,v in ((dict(obs,before='a'*40),ci,img,files),(dict(obs,baseline_catalog_sha256='1'*64),ci,img,files),(obs,dict(ci,branch='master'),img,files),(obs,dict(ci,attempt=True),img,files),(obs,ci,img,dict(files,**{'installed-oci-config.json':b'changed'})),(dict(obs,image=dict(obs['image'],id_semantics='config-id-match')),ci,img,files)):
 try:m.subjects(o,c,i,v)
 except ValueError:cnt+=1
 else:raise AssertionError('unsafe scope/custody material passed')
if a.mode=='schema-only':print(f'SYNTHETIC SCHEMA ONLY {cnt}/{cnt}; no multi-user DAC claim');sys.exit(0)
# Never permitted on a user's server. Invoked with only this known pair of disposable-runner flags.
assert sys.platform=='linux' and os.getuid()==os.geteuid()==0 and os.environ.get('GITHUB_ACTIONS')=='true' and os.environ.get('RUNNER_ENVIRONMENT')=='github-hosted' and socket.gethostname().split('.')[0].lower()!='gf-prod-01'
# No new users/groups: the two pre-existing unprivileged Unix accounts are only test identities.
# Ubuntu base images do not guarantee that daemon's primary group is exclusive (e.g. bin/sys may be secondary members).
# Select, do not create or alter, two real service principals. The actual unmodified helper independently resolves NSS again.
accounts=pwd.getpwall();pool=[]
for name in ('daemon','bin','man','www-data','proxy','list','uucp','backup','games','news','irc','_apt','messagebus','syslog','systemd-timesync'):
 try:u=pwd.getpwnam(name);g=grp.getgrgid(u.pw_gid)
 except KeyError:continue
 if u.pw_uid>0 and u.pw_gid>0 and g.gr_name not in ('sudo','docker','adm','wheel','root','users','nogroup','staff') and ({x.pw_name for x in accounts if x.pw_gid==g.gr_gid}|set(g.gr_mem))=={u.pw_name} and g.gr_gid in os.getgrouplist(u.pw_name,u.pw_gid):pool.append(u)
reader,other=next((x,y) for x in pool for y in accounts if 0<y.pw_uid<65535 and x.pw_uid!=y.pw_uid and x.pw_gid!=y.pw_gid and x.pw_gid not in os.getgrouplist(y.pw_name,y.pw_gid))
with tempfile.TemporaryDirectory(prefix='gfctl-first-handoff-DISPOSABLE-',dir='/var/lib') as tmp:
 lab=Path(tmp);lab.chmod(0o755);owned=lab/'first';owned.mkdir(mode=0o700);cfg=lab/'reader.json';cfg.write_bytes(b({'reader_gid':reader.pw_gid}));cfg.chmod(0o600);source=lab/'exact-helper.py';source.write_bytes(raw);source.chmod(0o444);assert digest(source.read_bytes())==a.expect_sha256;sentinel=owned/'private-off-limits';sentinel.write_bytes(b'LAB dummy; never part of export');sentinel.chmod(0o600)
 def dirs(label):
  root=owned/label;root.mkdir(mode=0o700);src=root/'material';src.mkdir(mode=0o700);export=lab/('export-'+label)
  for n,v in files.items():(src/n).write_bytes(v);(src/n).chmod(0o400 if n=='image.oci.tar' else 0o600)
  (root/'observe.stdout.json').write_bytes(files['publisher-observation.json']);(root/'observe.stdout.json').chmod(0o600);return root,src,export
 def call(root,export,ok=True,prepare=False,extra_group=False):
  # Only addresses mapped into this private LAB root differ. Actual helper checks root + OS + grp/POSIX ACL and fd-based DAC in an isolated credentials-free process.
  code="import importlib.util,sys;from pathlib import Path;s=importlib.util.spec_from_file_location('actual',sys.argv[1]);m=importlib.util.module_from_spec(s);s.loader.exec_module(m);m.ROOT,m.EXPORT,m.CONFIG=map(Path,sys.argv[2:5]);from contextlib import nullcontext;from unittest.mock import patch;from types import SimpleNamespace;ctx=patch.object(m.grp,'getgrgid',return_value=SimpleNamespace(gr_name='dedicated_test',gr_mem=[sys.argv[5],'unrelated_member'])) if sys.argv[7]=='extra' else nullcontext();ctx.__enter__();print(m.canon((m.prepare if sys.argv[6]=='prepare' else m.run)(sys.argv[5])).decode().strip())"
  r=subprocess.run([sys.executable,'-ISB','-c',code,str(source),str(root),str(export),str(cfg),reader.pw_name,'prepare' if prepare else 'publish','extra' if extra_group else 'real'],env={'PATH':'/usr/bin:/bin','LANG':'C'},capture_output=True,timeout=10);assert (r.returncode==0)==ok,(r.returncode,r.stderr[-250:]);return r
 def as_user(uid,gid,cmd,*params):
  def demote():os.setgroups([]);os.setgid(gid);os.setuid(uid)
  r=subprocess.run([sys.executable,'-ISB','-c','import os,sys,stat,hashlib;from pathlib import Path;'+cmd,*map(str,params)],preexec_fn=demote,env={'PATH':'/usr/bin:/bin','LANG':'C'},capture_output=True,timeout=5);return r
 def deny(r):assert r.returncode!=0 and (b'PermissionError' in r.stderr or b'Permission denied' in r.stderr),r.stderr[-200:]
 # Genuine exclusive preparation; no changes to an existing path or secret-bearing directory.
 pr=owned/'new-private-root'/m.TARGET;call(pr,lab/'unused-export',prepare=True);assert stat.S_IMODE(pr.stat().st_mode)==0o700 and pr.stat().st_uid==0;call(pr,lab/'unused-export',False,prepare=True)
 root,src,export=dirs('group-roster');call(root,export,False,extra_group=True);assert not export.exists()
 root,src,export=dirs('export-symlink');private_target=lab/'do-not-change';private_target.mkdir(mode=0o700);export.symlink_to(private_target,target_is_directory=True);call(root,export,False);assert not list(private_target.iterdir())
 root,src,export=dirs('export-acl');export.mkdir(mode=0o710);os.chown(export,0,reader.pw_gid)
 acl=struct.pack('<I',2)+b''.join(struct.pack('<HHI',tag,bits,uid) for tag,bits,uid in ((1,7,0xffffffff),(2,1,reader.pw_uid),(4,1,0xffffffff),(16,1,0xffffffff),(32,0,0xffffffff)))
 os.setxattr(export,'system.posix_acl_default',acl);call(root,export,False);assert not (export/m.TARGET).exists()
 for label,mutate in (('extra',lambda root,src:(src/'unrelated-key').touch()),('capture',lambda root,src:(root/'observe.stdout.json').write_bytes(b'{}\n')),('linked',lambda root,src:os.link(src/'image.json',root/'alias.json')),('symlink',lambda root,src:((src/'image.json').unlink(),(src/'image.json').symlink_to(sentinel))),('weakmode',lambda root,src:(src/'image.json').chmod(0o664)),('changed',lambda root,src:(src/'image.oci.tar').write_bytes(b'X'*len(files['image.oci.tar'])))):
  root,src,export=dirs(label);mutate(root,src);call(root,export,False);claim=export/m.TARGET
  if claim.exists():assert stat.S_IMODE(claim.stat().st_mode)==0o700;deny(as_user(reader.pw_uid,reader.pw_gid,'open(sys.argv[1],"rb").read()',claim/'material'/'image.json'))
 root,src,export=dirs('valid');stamp=lambda p:(p.stat().st_dev,p.stat().st_ino,p.stat().st_uid,p.stat().st_gid,p.stat().st_mode,p.stat().st_mtime_ns,p.stat().st_ctime_ns);original={n:stamp(src/n) for n in files};deny(as_user(reader.pw_uid,reader.pw_gid,'open(sys.argv[1],"rb").read()',src/'image.oci.tar'));r=json.loads(call(root,export).stdout);assert r['files']==7 and r['signed'] is r['server_accessed'] is False;claim=export/m.TARGET;dest=claim/'material';pin=claim/'verified-observation.sha256';assert set(x.name for x in dest.iterdir())==set(m.CAP)
 for n,raw0 in files.items():
  target=dest/n;s=target.stat();assert s.st_uid==0 and s.st_gid==reader.pw_gid and stat.S_IMODE(s.st_mode)==0o440;rr=as_user(reader.pw_uid,reader.pw_gid,'print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())',target);assert rr.returncode==0 and rr.stdout.decode().strip()==digest(raw0);deny(as_user(reader.pw_uid,reader.pw_gid,'open(sys.argv[1],"ab").close()',target));deny(as_user(other.pw_uid,other.pw_gid,'open(sys.argv[1],"rb").read()',target))
 assert as_user(reader.pw_uid,reader.pw_gid,'print(Path(sys.argv[1]).read_text().strip())',pin).stdout.decode().strip()==digest(files['publisher-observation.json']);deny(as_user(reader.pw_uid,reader.pw_gid,'os.listdir(sys.argv[1])',dest));deny(as_user(reader.pw_uid,reader.pw_gid,'Path(sys.argv[1]).unlink()',dest/'image.json'));deny(as_user(reader.pw_uid,reader.pw_gid,'open(sys.argv[1],"rb").read()',sentinel));deny(as_user(other.pw_uid,other.pw_gid,'open(sys.argv[1],"rb").read()',pin));call(root,export,False);assert original=={n:stamp(src/n) for n in files}
 print(json.dumps({'scope':'isolated real multi-UID Linux DAC with synthetic evidence only','helper_sha256':a.expect_sha256,'source_uid':0,'reader_uid':reader.pw_uid,'unrelated_uid':other.pw_uid,'reader_group':reader.pw_gid,'controlled_publication_current':True,'owner_readable_files':7,'owner_writable_files':0,'unrelated_readable_files':0,'original_bytes_owner_mode_mtime_ctime_unchanged':True,'atime_not_asserted':True,'extra_group_member_refusal_mocked_roster':True,'actual_export_acl_symlink_refused':True,'production_access':False,'tested_deploy':False},sort_keys=True))
