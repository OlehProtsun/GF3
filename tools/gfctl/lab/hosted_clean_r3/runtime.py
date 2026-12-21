from pathlib import Path
import contextlib,hashlib,json,os,re,secrets,sqlite3,subprocess,sys,tarfile,time,urllib.parse,uuid
p=Path('/root/gf3-oci-consumer'); assert os.geteuid()==0 and Path.cwd()==p and os.uname().nodename == 'gf3ev-clean-oci-r3-'+os.environ['GF3_TEST_NONCE'] and os.readlink('/proc/self/ns/net')!=os.environ['GF3_NETNS'] and not Path('/opt/gf').exists()
s='3da3c9d10177e75ceeb9508dcecfe7fd06049492';r=json.loads((p/'producer.json').read_text());archive=Path('/run/gf3-evening-media/application.oci.tar');assert r['source_sha']==s and r['producer_passed'] is True and r['clean_runtime_import']=='PENDING separate VM'
def sha(f):
 with f.open('rb') as z:return hashlib.file_digest(z,'sha256').hexdigest()
def proc(a,data=None,deadline=60,nothrow=False):
 z=subprocess.run(a,input=data,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=deadline)
 if z.returncode and not nothrow:
  # Never dump container env, authentication payloads or DB content.
  public=z.stderr.decode(errors='replace')[-600:] if len(a)>3 and a[3] in ('pull','start','create','load') else ''
  raise RuntimeError('command refused '+Path(a[0]).name+' rc='+str(z.returncode)+' '+public)
 return z
def dock(*argv,data=None,t=60,soft=False):return proc(['/usr/bin/docker','--host','unix:///run/docker.sock',*map(str,argv)],data,t,soft)
import importlib.util
spec=importlib.util.spec_from_file_location('r4_stock_checked_host',p/'installed_host.py');host=importlib.util.module_from_spec(spec);spec.loader.exec_module(host)
doc=p/'offhost-oci.json'
v=proc(['/usr/bin/gpgv','--homedir',str(p/'empty-verifier'),'--keyring','/etc/gf3-diagnostic-issuer/issuer.gpg','--status-fd','1',str(p/'offhost-oci.json.sig'),str(doc)])
host.verified_signature(v.stdout.decode('ascii'),'412EA2E2E81A93751012DDAB7FEA9C42D00820B7')
m=json.loads(doc.read_bytes(),object_pairs_hook=host.pairs)
assert m['scope']=='disposable-lab-only' and m['release_eligible'] is False and m['format']=='gfctl-stock-oci-input/1' and m['release']==s and m['image_digest']==r['platform_digest'] and m['image_id']==r['config_digest'] and m['archive_sha256']==r['sha256'] and m['clean_witness_sha256']==sha(p/'producer.json')
print('GF3_RESULT independent-offhost-OCI-identity verified_pinned_disposable_issuer=true host_identity_code_raw_git=true',flush=True)
assert sha(archive)==r['sha256'] and archive.stat().st_size==r['bytes'];assert all(not proc(['ip',fam,'route','show','default']).stdout.strip() for fam in ('-4','-6'))
assert not dock('image','ls','--all','--quiet').stdout.strip() and not dock('container','ls','--all','--quiet').stdout.strip() and not dock('volume','ls','--quiet').stdout.strip()
checked=p/'create-proxy-bridge.py';assert sha(checked)=='6f64e95ae34bb0cbe038d44602c2ff2392e922331f29c18a147ac6893d74c16d';proc(['/usr/bin/python3','-I','-B',str(checked)],deadline=120)
bridge=json.loads((p/'authenticated-proxy-bridge.json').read_text());assert bridge['cidr']=='192.168.248.0/29' and bridge['internal'] and bridge['no_external_route']
pd=r['platform_digest'];cf=r['config_digest'];ref='localhost:5000/gfctl-disposable:'+s;pinned='localhost:5000/gfctl-disposable@'+pd
with tarfile.open(archive,'r:') as tar:
 def obj(d):
  assert re.fullmatch('sha256:[0-9a-f]{64}',d);q=tar.getmember('blobs/sha256/'+d[7:]);assert q.isfile() and q.size<16<<20
  with tar.extractfile(q) as f:value=f.read()
  assert 'sha256:'+hashlib.sha256(value).hexdigest()==d;return json.loads(value)
 man=obj(pd);cfg=obj(cf);assert man['config']['digest']==cf and pd!=cf and cfg['config']['Labels']['org.opencontainers.image.revision']==s and len(man['layers'])==len(cfg['rootfs']['diff_ids'])==r['layers']
assert not dock('image','inspect',pinned,soft=True).returncode==0
print('GF3_RESULT native-stock-import-start',flush=True)
store=os.environ['GF3_NATIVE_STORE'];assert store in ('snapshotter','classic')
if store=='snapshotter':
 dock('image','load','--input',archive,t=480);transport='docker-load-original-oci'
else:
 import importlib.util
 spec2=importlib.util.spec_from_file_location('distribution',p/'distribution.py');dist=importlib.util.module_from_spec(spec2);spec2.loader.exec_module(dist)
 with dist.exact_pull_source(archive,pd,man) as requested:
  dock('pull','--platform','linux/amd64',pinned,t=480)
  assert requested=={pd,cf,*[layer['digest'] for layer in man['layers']]}
 transport='native-engine-pull-exact-manifest-from-no-egress-loopback-of-same-OCI-bytes'
print('GF3_RESULT native-stock-import-finished',flush=True)
if dock('image','inspect',pinned,soft=True).returncode:
 print('GF3_RESULT plain-load-retained-no-repository-pin requiring-separate-verified-transport-no-tag-fallback=true',flush=True)
 raise RuntimeError('immutable pinned repository lookup unavailable after image load')
identity=host.image(m);seen=[]
print('GF3_RESULT production-identity-rules '+json.dumps(host.receipt_image(identity),sort_keys=True),flush=True)

for x in ((ref,pinned) if store=='snapshotter' else (cf,pinned)):
 im=json.loads(dock('image','inspect',x).stdout);assert len(im)==1;im=im[0];rid=im['Id'];seen.append(rid)
 assert rid in (pd,cf) and im['Os']=='linux' and im['Architecture']=='amd64' and len(im.get('RepoDigests') or [])>0 and pinned in im['RepoDigests']
 assert im['RootFS']['Layers']==cfg['rootfs']['diff_ids'] and all(im['Config'][k]==cfg['config'][k] for k in ('Entrypoint','WorkingDir','User','Healthcheck','Labels'))
 if rid==pd:assert im.get('Descriptor',{}).get('digest')==pd
 elif im.get('Descriptor'):assert im['Descriptor']['digest']==pd
assert len(set(seen))==1 and identity['id_semantics']==('descriptor-platform-id' if store=='snapshotter' else 'config-id-match');print('GF3_RESULT clean-OCI-import exact_source='+s+' fresh-hosted-Ubuntu-26.04-engine=true official-OCI-content-digests-verified=true no-inference-of-OCI-publisher-signatures platform='+pd+' config='+cf+' native_runtime_image_id='+rid+' full_ordered_diff_chain=true prior_images=0',flush=True)
f=p/'seed/SQLite.db';base=p/'seed/communication-gifs';assert f.is_file() and base.is_dir()
fixture=json.loads((p/'fixture.json').read_text());assert sha(f)==fixture['database_sha256']
with contextlib.closing(sqlite3.connect(f.resolve().as_uri()+'?mode=ro&immutable=1',uri=True)) as c:
 assert c.execute('PRAGMA integrity_check').fetchall()==[('ok',)] and c.execute('PRAGMA foreign_key_check').fetchall()==[] and len(c.execute('select * from __EFMigrationsHistory').fetchall())==90
 rr=c.execute('select id,gif_attachment_json from communication_message where gif_attachment_json is not null').fetchall();assert len(rr)==1
 msg,fields=rr[0];attrs={k.lower():v for k,v in json.loads(fields).items()};gid=uuid.UUID(attrs['key']);media=base/(gid.hex+'.gif');assert sha(media)==fixture['original_gif_sha256'] and media.stat().st_size==attrs['size']
home=Path('/var/lib/gfctl-clean-oci-validation');assert not home.exists();home.mkdir(mode=0o755)
import shutil
data=home/'synthetic';shutil.copytree(p/'seed',data)
uid=1654
for entry in [data,*data.rglob('*')]:
 assert not entry.is_symlink() and (entry.is_file() or entry.is_dir());os.chown(entry,uid,uid);entry.chmod(0o700 if entry.is_dir() else 0o600)
markers=home/'public-enrollment';markers.mkdir(mode=0o755);markers.chmod(0o755);ticket=secrets.token_hex(16)
for f,body in ((markers/'generation','v2'),(markers/'volume',ticket),(data/'.gfctl-volume-id',ticket)):
 assert not f.exists();f.write_text(body+'\n');f.chmod(0o444);assert f.stat().st_uid==0
secretfile=p/'workload.env';assert not secretfile.exists()
values={'ASPNETCORE_ENVIRONMENT':'Production','DatabaseStartup__Generation':'v2','DatabaseStartup__RequireExistingDatabase':'true','DatabaseStartup__BackupBeforeMigrate':'true','DatabaseStartup__ExpectedSchemaSha256':'409025dbfc4154af603c0966cc9f5f390b5cf0ee4560695dab43deab6a002263','ConnectionStrings__Default':'Data Source=/data/SQLite.db','AllowedHosts':'localhost;127.0.0.1','Jwt__SigningKey':secrets.token_hex(48),'GF3_TRUSTED_PROXY_CIDR':bridge['cidr'],'Push__Enabled':'false','Smtp__Host':'127.0.0.1','Smtp__Port':'2525','AdminTools__Enabled':'false'}
secretfile.write_text(''.join(k+'='+v+'\n' for k,v in values.items()));secretfile.chmod(0o600)
bindings=[(data,'/data',False),(markers/'generation','/run/gfctl/enrolled-generation',True),(markers/'volume','/run/gfctl/enrolled-volume',True)];cmd=['create','--pull','never','--network','none','--cap-drop','ALL','--security-opt','no-new-privileges','--restart','no','--env-file',str(secretfile)]
for src,dst,ro in bindings:cmd+=['--mount',f'type=bind,source={src},target={dst},bind-propagation=rprivate'+(',readonly' if ro else '')]
cid=dock(*cmd,pinned).stdout.decode().strip();assert re.fullmatch('[a-f0-9]{64}',cid)
def check():
 row=json.loads(dock('container','inspect',cid).stdout)[0];assert row['Id']==cid and row['Image']==rid and row['Config']['Image']==pinned and row['HostConfig']['NetworkMode']=='none' and not row['HostConfig']['PortBindings']
 assert sorted((m['Source'],m['Destination'],m['RW'],m['Type']) for m in row['Mounts'])==sorted((str(src),dst,not ro,'bind') for src,dst,ro in bindings)
 if rid==pd:assert row['ImageManifestDescriptor']['digest']==pd
 elif row.get('ImageManifestDescriptor'):assert row['ImageManifestDescriptor']['digest']==pd
 host.verified_container_image(m,row,identity)
 return row
created=check();assert created['State']['Status']=='created'
bad=json.loads(json.dumps(created));bad['Image']=cf if bad['Image']!=cf else pd
try:host.verified_container_image(m,bad,identity)
except host.Refused:pass
else:raise RuntimeError('unexpectedly admitted independent wrong runtime ID')
print('GF3_RESULT real-container-readback verified_exact_pinned_ref_and_id=true strict_negative_refused=true',flush=True)
def http(method,pa,body=None,token=None):
 assert method in ('GET','POST') and pa.startswith('/') and re.fullmatch(r'[/a-zA-Z0-9._-]+',pa)
 opts=['exec','--interactive',cid,'curl','--noproxy','*','--max-time','7','--silent','--show-error','--request',method,'--header','Host: localhost','--write-out','\n%{http_code}','--config','-']
 # Pass authenticated data only over the process stdin; no token, password or endpoint response is printed.
 cfg='url = "http://127.0.0.1:8080'+pa+'"\n'
 if token:assert re.fullmatch(r'[A-Za-z0-9._-]+',token);cfg+='header = "Authorization: Bearer '+token+'"\n'
 if body is not None:
  obj=json.dumps(body,separators=(',',':'));cfg+='header = "Content-Type: application/json"\ndata-binary = "'+obj.replace('\\','\\\\').replace('"','\\"')+'"\n'
 z=dock(*opts,data=cfg.encode(),t=12,soft=True);assert z.returncode==0
 raw,status=z.stdout.rsplit(b'\n',1);assert status==b'200' and len(raw)<8<<20;return raw
dock('start',cid)
try:
 ready=False
 for _ in range(80):
  state=check()['State'];assert state['Running'],'real GF3 exited with code '+str(state['ExitCode'])
  try:ready=json.loads(http('GET','/api/health'))=={'status':'ok','canConnect':True}
  except (ValueError,AssertionError,OSError):pass
  if ready:break
  time.sleep(1)
 assert ready;assert dock('exec',cid,'id','-u').stdout.strip()==str(uid).encode()
 idx=http('GET','/');vv=json.loads(http('GET','/version.json'));expected=r['independently_verified_contents'];assert hashlib.sha256(idx).hexdigest()==expected['app/wwwroot/index.html']['sha256'] and vv==expected['app/wwwroot/version.json']
 asset=re.search(rb'(?:src|href)="(/assets/[A-Za-z0-9._-]+[.]js)"',idx);assert asset;js=http('GET',asset[1].decode());assert len(js)>100
 user=json.loads(http('POST','/api/auth/login',{'username':(p/'manager-name').read_text().strip(),'password':(p/'manager-password').read_text().strip()}));assert user['session']['isSystemManager'] is False
 mode=json.loads(http('POST','/api/auth/manager-mode',{'mode':'pc'},user['accessToken']));assert mode['session']['workspaceMode']=='pc'
 listing=json.loads(http('GET','/api/communications',token=mode['accessToken']));assert any(m['id']==msg and uuid.UUID(m['gif']['key'])==gid for m in listing if m.get('gif'))
 got=http('GET',f'/api/communications/{msg}/gif/{gid}',token=mode['accessToken']);assert len(got)==attrs['size'] and hashlib.sha256(got).hexdigest()==fixture['original_gif_sha256']
 print('GF3_RESULT clean-runtime-health '+json.dumps({'source':s,'OCI_platform':pd,'config':cf,'runtime_image':rid,'container_ImageManifestDescriptor':(check().get('ImageManifestDescriptor') or {}).get('digest'),'actual_UID':uid,'health_200':True,'Vite_actual_buildId':vv['buildId'],'served_html_digest_matches_archive':True,'actual_JS_bytes':len(js),'authenticated_non_system_manager_and_existing_GIF':True,'GIF_verified_bytes':len(got),'external_NIC':False,'port_publication':False,'other_provisioning':'no installed gfctl v2 or v1 adoption claimed','synthetic_data_on_clean_VM_OS_not_signed_dedicated_install':True},sort_keys=True),flush=True)
finally:
 if check()['State']['Running']:dock('stop','--time','25',cid,t=50)
assert not check()['State']['Running']
with contextlib.closing(sqlite3.connect((data/'SQLite.db').as_uri()+'?mode=ro',uri=True)) as c:
 assert c.execute('pragma integrity_check').fetchall()==[('ok',)] and not c.execute('pragma foreign_key_check').fetchall() and c.execute('select count(*) from __EFMigrationsHistory').fetchone()==(90,)
print('GF3_RESULT clean-runtime-stopped sole-test-container-not-running=true EF90-integrity-FK-verified=true',flush=True)

receipt=dict(format='gfctl-clean-oci-hosted-netns/1',scope_note='real fresh Ubuntu 26.04 hosted VM; daemon in private process/network namespaces; not a NIC-free guest or installed v2',hosted_machine_had_runner_uplink=True,workload_had_external_route=False,protected_runner_artifact_digest='02804ec3fee9eeecd1b5ec2fd2b7cef2ba028e2a0eea9995174ec26c59b48bc8',producer_artifact_id=17447070793,scope='disposable-lab-only',release_eligible=False,docker_store=store,docker_transport=transport,product_sha=s,product_tree=r['source_tree'],producer_run_id=r['run_id'],producer_attempt=r['attempt'],producer_workflow_sha=r['workflow_sha'],archive_sha256=r['sha256'],platform_digest=pd,config_digest=cf,runtime_image_id=identity['runtime_image_id'],id_semantics=identity['id_semantics'],rootfs_chain_sha256=identity['rootfs_chain_sha256'],container_id=cid,consumer_vm_uuid=Path('/sys/class/dmi/id/product_uuid').read_text().strip(),consumer_machine_id=Path('/etc/machine-id').read_text().strip(),health_200=True,html_equals_archive=True,actual_js_bytes=len(js),authenticated_gif_verified=True,ef_entry_count=90,integrity_ok=True,fk_violations=0,no_external_route=all(not proc(['ip',fam,'route','show','default']).stdout.strip() for fam in ('-4','-6')),producer_signature_verified=True)
assert receipt['no_external_route'];print('GF3_RESULT R4-clean-receipt '+json.dumps(receipt,sort_keys=True,separators=(',',':')),flush=True)

(p/'hosted-receipt.json').write_text(json.dumps(receipt,sort_keys=True,indent=2)+'\n')
