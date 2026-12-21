"""Disposable offline loopback-only read-only origin for one authenticated nginx OCI artifact; never a registry publisher."""
from pathlib import Path
import contextlib,hashlib,http.server,json,os,re,ssl,subprocess,tarfile,tempfile,threading,urllib.parse
MAN='sha256:e34b30a4e3653605a212b827a52133b54fb40b187547e5899ecd5f0cbe5f9e90'
CFG='sha256:4e1344beeb5325f610d40944e24a9cdfda2854969343779710cd8bfab9b5b09b'
TARSHA='8028cc0a5c6bdf8137347a94860f9047c310e058a0ca18b275e7b534bef4d4de'
def cmd(*args,timeout=70):
 return subprocess.run(list(map(str,args)),check=True,stdin=subprocess.DEVNULL,stderr=subprocess.PIPE,stdout=subprocess.PIPE,timeout=timeout).stdout.decode().strip()
def simple(*args):
 r=subprocess.run(list(map(str,args)),stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=25)
 return None if r.returncode else r.stdout.decode().strip()
def h(b):return 'sha256:'+hashlib.sha256(b).hexdigest()
def genuine():
 n=os.environ['GF3_TEST_NONCE'];name=Path('/etc/hostname').read_text().strip()
 assert re.fullmatch('[a-f0-9]{8}',n) and name in ('gf3ev-nginx-'+n,'gf3ev-adoption-'+n) and os.geteuid()==0
 assert not cmd('ip','-4','route','show','default') and not cmd('ip','-6','route','show','default')
 assert all(not Path(p).exists() for p in ['/opt/gfctl-observer','/var/lib/gf3-deploy/active'])
 assert not cmd('docker','ps','-aq')
 p=Path('nginx.oci.tar').resolve()
 with p.open('rb') as f:assert hashlib.file_digest(f,'sha256').hexdigest()==TARSHA
 return n,p
def archive(p):
 with tarfile.open(p,'r:') as t:
  def blob(d):
   assert re.fullmatch('sha256:[a-f0-9]{64}',d);tarentry=t.getmember('blobs/sha256/'+d[7:]);assert tarentry.isfile() and tarentry.size<=64<<20
   out=t.extractfile(tarentry).read();assert h(out)==d;return out
  man=blob(MAN);item=json.loads(man);assert item['config']['digest']==CFG and len(item['layers'])==8
  data={d['digest']:blob(d['digest']) for d in [item['config'],*item['layers']]}
  assert all(len(data[d['digest']])==d['size'] for d in [item['config'],*item['layers']])
  cfg=json.loads(data[CFG]);assert cfg['architecture']=='amd64' and cfg['os']=='linux' and len(cfg['rootfs']['diff_ids'])==len(item['layers'])
  return man,item,data,cfg
def pull(p,n):
 assert not cmd('docker','ps','-aq')
 cfgfile=Path('/etc/docker/daemon.json')
 # An independently created daemon config is not ours to overwrite; only a blank LAB config is accepted.
 assert not cfgfile.exists() and not cfgfile.is_symlink()
 man,item,data,cfg=archive(p)
 with tempfile.TemporaryDirectory(prefix='gf3-registry-'+n+'-',dir='/root') as tmp:
  b=Path(tmp);ca=b/'ca.pem';cert=b/'leaf.pem';key=b/'leaf.key'
  cmd('openssl','req','-x509','-newkey','rsa:2048','-sha256','-nodes','-days','1','-subj','/CN=GF3 isolated media CA','-addext','basicConstraints=critical,CA:TRUE','-keyout',b/'ca.key','-out',ca)
  cmd('openssl','req','-new','-newkey','rsa:2048','-nodes','-keyout',key,'-out',b/'leaf.csr','-subj','/CN=127.0.0.1')
  (b/'san.ext').write_text('subjectAltName=IP:127.0.0.1\nextendedKeyUsage=serverAuth\n')
  cmd('openssl','x509','-req','-in',b/'leaf.csr','-CA',ca,'-CAkey',b/'ca.key','-CAcreateserial','-days','1','-sha256','-extfile',b/'san.ext','-out',cert)
  class Handler(http.server.BaseHTTPRequestHandler):
   protocol_version='HTTP/1.1'
   def log_message(self,*a):pass
   def do_HEAD(self):self.serve(False)
   def do_GET(self):self.serve(True)
   def serve(self,body):
    path=urllib.parse.urlsplit(self.path).path
    if path in ('/v2/','/v2'):obj,typ,dh=b'{}','application/json',None
    elif path=='/v2/library/nginx/manifests/'+MAN:obj,typ,dh=man,item['mediaType'],MAN
    elif path.startswith('/v2/library/nginx/blobs/') and path.split('/')[-1] in data:
     dh=path.split('/')[-1];obj=data[dh];typ='application/octet-stream'
    else:self.send_error(404);return
    self.send_response(200);self.send_header('Docker-Distribution-Api-Version','registry/2.0');self.send_header('Content-Type',typ)
    self.send_header('Content-Length',str(len(obj)))
    if dh:self.send_header('Docker-Content-Digest',dh)
    self.end_headers()
    if body:self.wfile.write(obj)
  svr=http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler)
  ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);ctx.minimum_version=ssl.TLSVersion.TLSv1_2;ctx.load_cert_chain(cert,key)
  svr.socket=ctx.wrap_socket(svr.socket,server_side=True)
  th=threading.Thread(target=svr.serve_forever,daemon=True);th.start()
  host='127.0.0.1:'+str(svr.server_port)
  cadir=Path('/etc/docker/certs.d')/host;assert not cadir.exists();cadir.mkdir(mode=0o755,parents=True)
  caout=cadir/'ca.crt';caout.write_bytes(ca.read_bytes())
  # Public CA only, tied to this VM; no change to default network isolation.
  catrust=Path('/usr/local/share/ca-certificates')/('gf3-single-mirror-'+n+'.crt');assert not catrust.exists()
  catrust.write_bytes(ca.read_bytes());cmd('update-ca-certificates')
  conf=(json.dumps({'registry-mirrors':['https://'+host]})+'\n').encode()
  with cfgfile.open('xb') as f:f.write(conf)
  try:
   cmd('dockerd','--validate','--config-file',cfgfile);cmd('systemctl','restart','docker')
   uri='https://'+host+'/v2/library/nginx/manifests/'+MAN
   assert h(subprocess.check_output(['curl','--noproxy','*','--cacert',str(ca),'--fail','--silent',uri],timeout=10))==MAN
   cmd('docker','pull','--platform','linux/amd64','nginx@'+MAN,timeout=100)
  finally:
   assert cfgfile.read_bytes()==conf and not cmd('docker','ps','-aq')
   cfgfile.unlink();assert caout.read_bytes()==ca.read_bytes();caout.unlink();cadir.rmdir()
   assert catrust.read_bytes()==ca.read_bytes();catrust.unlink();cmd('update-ca-certificates','--fresh')
   cmd('systemctl','restart','docker');svr.shutdown();svr.server_close();th.join(timeout=3)
  print('GF3_RESULT nginx_distribution_transport=loopback_TLS_verified_manifest_and_blobs no_upstream_route=true daemon_config_and_test_CA_restored=true',flush=True)
def establish():
 n,p=genuine();man,item,data,config=archive(p)
 pin='nginx@'+MAN;tag='docker.io/library/nginx:gf3-offline-e34b30a4e3653605'
 ver=cmd('docker','version','--format','{{.Server.Version}}');print('GF3_RESULT nginx_daemon='+ver,flush=True)
 assert not cmd('docker','image','ls','--quiet','--filter','reference=nginx*')
 load=cmd('docker','load','--input',p,timeout=300)
 def info(ref):
  out=simple('docker','image','inspect',ref)
  if not out:return None
  imgs=json.loads(out);return imgs[0] if len(imgs)==1 else None
 image=info(tag) or info(CFG) or info(pin)
 di=cmd('docker','image','ls','--all','--no-trunc','--format','{{.Repository}}:{{.Tag}}={{.ID}}|{{.Digest}}')
 print('GF3_RESULT nginx_after_load='+str(di)[:700].replace('\n',';')+' initially_resolves_pinned_name='+str(bool(info(pin))),flush=True)
 if not info(pin):
  r=subprocess.run(['ctr','--namespace','moby','images','import','--base-name','docker.io/library/nginx','--digests','--platform','linux/amd64',str(p)],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=180)
  print('GF3_RESULT isolated_ctr_import_code='+str(r.returncode)+' pinned_resolvable='+str(bool(info(pin))),flush=True)
 if not info(pin):pull(p,n)
 image=info(pin);assert image and image['Os']=='linux' and image['Architecture']=='amd64'
 # Docker 29's containerd store may report the manifest as its image ID and not the config blob. Bind both, rather than equating them.
 assert image['Id'] in (CFG,MAN),('runtime identity outside the independently verified manifest+config',image['Id'])
 assert image['RootFS']['Layers']==config['rootfs']['diff_ids'],'uncompressed rootfs not equal'
 assert all(image['Config'].get(k)==config['config'].get(k) for k in ('Entrypoint','Cmd','Env','WorkingDir','User')),'image startup config differs'
 ids={'config_digest':CFG,'manifest_digest':MAN,'daemon_image_id':image['Id'],'pin':pin,'layers':len(config['rootfs']['diff_ids'])}
 Path('nginx-native-identity.json').write_text(json.dumps(ids))
 print('GF3_RESULT nginx_verified_registry_pin='+MAN+' actual_daemon_id='+image['Id']+' verified_configuration_digest='+CFG+' all_rootfs_diff_ids=true',flush=True)
 return ids
if __name__=='__main__':establish()
