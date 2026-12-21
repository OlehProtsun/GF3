#!/usr/bin/env python3
"""Offline guest package pre-stage only. Requires previously checked serial test-media host and exact independent plan."""
import argparse,hashlib,json,os,re,stat,subprocess,sys,tarfile,tempfile
from pathlib import Path
from contextlib import contextmanager
PIN='741e1ab25fcb95f06aecb29d56c28fadb4e78a5f8fede058c52daa9f5e03cff5'
def run(a,**kw):
 return subprocess.run(a,stdin=subprocess.DEVNULL,check=True,encoding="utf-8",errors="replace",**kw)
def file_sha(p):
 with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def need(x,msg):
 if not x:raise RuntimeError(msg)
def verify_env():
 assert os.geteuid()==0
 n=os.environ['GF3_TEST_NONCE'];assert re.fullmatch('[a-f0-9]{8}',n)
 host=Path('/etc/hostname').read_text().strip();assert re.fullmatch(r'gf3ev-[a-z][a-z0-9-]{0,16}-'+n,host)
 need(run(['systemd-detect-virt','--vm'],capture_output=True).stdout.strip()=='kvm','requires new KVM guest')
 uid=Path('/sys/class/dmi/id/product_uuid').read_text().lower().strip()
 need(re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}',uid) and Path('/etc/gf3-qemu-attached').read_text().strip()==uid,'out of band kernel identity required')
 for fam in ('-4','-6'):need(not run(['ip',fam,'route','show','default'],capture_output=True).stdout.strip(),'routable host refused')
 need(not Path('/opt/gf').exists(),'pre-stage only, never on a v1 host')
 need(Path('/run/gf3-evening-media').is_mount() and 'ro' in run(['findmnt','-n','-o','OPTIONS','--target','/run/gf3-evening-media'],capture_output=True).stdout.strip().split(','),'missing independent read-only media')
def main():
 a=argparse.ArgumentParser();a.add_argument('bundle',type=Path);a.add_argument('--start-lab-docker',action='store_true');z=a.parse_args();verify_env()
 with tempfile.TemporaryDirectory(prefix='gf3-debs-') as tmp:
  root=Path(tmp)
  with tarfile.open(z.bundle,'r:') as t:
   count=0;names=set()
   for info in t:
    assert info.isfile() and '/' not in info.name and '\\' not in info.name and info.name not in names and info.size<400<<20 and (info.name=='verified-packages.json' or re.fullmatch(r'[A-Za-z0-9_+.%~-]+\.deb',info.name))
    names.add(info.name);count+=1;assert count<=257
    with t.extractfile(info) as src,(root/info.name).open('xb') as dst:
     import shutil
     shutil.copyfileobj(src,dst,1<<20)
  doc=json.loads((root/'verified-packages.json').read_text());rows=doc['packages'];assert doc['sha256_plan']==PIN
  raw=json.dumps([{k:v for k,v in x.items() if k!='file'} for x in rows],separators=(',',':'),sort_keys=True).encode()
  need(hashlib.sha256(raw).hexdigest()==PIN,'data does not reconstruct the independently observed native plan')
  assert names=={x['file'] for x in rows}|{'verified-packages.json'}
  for x in rows:
   p=root/x['file'];assert p.stat().st_size==x['bytes'] and file_sha(p)==x['sha256']
   for key,col in [('Package','package'),('Version','version'),('Architecture','arch')]:
    need(run(['/usr/bin/dpkg-deb','-f',str(p),key],capture_output=True).stdout.strip()==x[col], 'package metadata mismatch '+x['package'])
  def pending():
   out=[]
   for x in rows:
    a=subprocess.run(['dpkg-query','-W','-f=${Status} ${Version} ${Architecture}',x['package']],encoding='utf-8',capture_output=True)
    if a.returncode!=0 or a.stdout!='install ok installed '+x['version']+' '+x['arch']:out.append(str(root/x['file']))
   return out
  services=['docker.service','docker.socket','nginx.service','containerd.service','restic-rest-server.service']
  states={x:subprocess.run(['systemctl','is-active',x],capture_output=True,encoding='utf-8').stdout.strip() for x in services}
  need(not any(x=='active' for x in states.values()),'this pre-stage requires no existing application/container/remote-backup service')
  policy=Path('/usr/sbin/policy-rc.d'); need(not policy.exists() and not policy.is_symlink(),'existing policy refused')
  with policy.open('x') as f:f.write('#!/bin/sh\nexit 101\n')
  policy.chmod(0o755)
  for n in ('nginx','docker','containerd','ssh','polkit'):
   assert subprocess.run([str(policy),n,'start']).returncode==101
  pkgs=pending()
  try:
   if pkgs:
    log=root/'installation.log'
    with log.open('w') as f:p=subprocess.run(['dpkg','--force-confold','--install',*pkgs],stdout=f,stderr=subprocess.STDOUT,stdin=subprocess.DEVNULL,env={**os.environ,'DEBIAN_FRONTEND':'noninteractive','NEEDRESTART_MODE':'l'},timeout=600)
    if p.returncode:
     print('GF3_RESULT dpkg-errors', ' | '.join(l.strip()[:165] for l in log.read_text(errors='replace').splitlines() if 'error' in l.lower() or 'depends' in l.lower())[-1100:],flush=True);raise RuntimeError('authenticated dpkg transaction failed')
   need(not run(['dpkg','--audit'],capture_output=True).stdout.strip(),'offline dependency problems')
   need(not pending(),'second preflight not idempotent')
   need(not any(subprocess.run(['systemctl','is-active','--quiet',x]).returncode==0 for x in services),'unexpected service start during packaging')
  finally:
   assert policy.is_file() and policy.read_text()=='#!/bin/sh\nexit 101\n';policy.unlink()
  print('GF3_RESULT debs-native authenticated',len(rows),'applied',len(pkgs),'second_pending',len(pending()),'dpkg_audit=clean unexpected_service_starts=0',flush=True)
 if z.start_lab_docker:
  run(['systemctl','start','containerd','docker'])
  vals=run(['docker','info','--format','{{.OSType}}/{{.Architecture}}'],capture_output=True).stdout.strip()
  need(vals in ('linux/x86_64','linux/amd64'),'not real Linux/amd64 Docker')
  compose=run(['docker','compose','version'],capture_output=True).stdout.strip()
  buildx=run(['docker','buildx','version'],capture_output=True).stdout.strip()
  print('GF3_RESULT docker-native',vals,compose,buildx,flush=True)
 a=subprocess.run(['ansible-playbook','--version'],env={**os.environ,'LC_ALL':'C.UTF-8','LANG':'C.UTF-8'},capture_output=True,text=True)
 if a.returncode:
  print('GF3_RESULT ansible-error',a.stderr.strip()[:340],flush=True);raise RuntimeError('native Ansible validation failed')
 print('GF3_RESULT ansible-native',a.stdout.splitlines()[0],flush=True)
if __name__=='__main__':main()
