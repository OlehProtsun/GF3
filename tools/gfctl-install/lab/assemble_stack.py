"""Run the real reviewed GF3 and Nginx binaries on a new private v1-like deployment, never via production routes."""
from pathlib import Path
import ipaddress,json,os,re,secrets,sqlite3,subprocess,sys,time
w=Path.cwd();N=os.environ['GF3_TEST_NONCE'];A=json.loads((w/'analogue-objects.json').read_bytes());K=json.loads((w/'expected.json').read_bytes())
assert re.fullmatch('[a-f0-9]{8}',N) and Path('/etc/hostname').read_text().strip()=='gf3ev-adoption-'+N and os.geteuid()==0
def run(*a,timeout=60):
 r=subprocess.run(list(map(str,a)),stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=timeout)
 if r.returncode:raise RuntimeError('failed '+str(a[0])+' '+str(a[1] if len(a)>1 else '')+' rc '+str(r.returncode))
 return r.stdout.decode().strip()
def j(*a):return json.loads(run(*a))
def boot_health(name):
 for _ in range(120):
  st=run('docker','inspect','--format','{{.State.Status}}|{{if .State.Health}}{{.State.Health.Status}}{{end}}',name)
  if st=='running|healthy':return
  if st.startswith(('exited|','dead|')):break
  time.sleep(2)
 raise RuntimeError('actual GF3 did not reach healthy state: '+st)
assert not run('ip','-4','route','show','default') and not run('ip','-6','route','show','default')
assert not run('docker','ps','-aq')
# Qualify a real private Docker ID and its pinned Linux platform/config separately.
import importlib.util
spec=importlib.util.spec_from_file_location('vm_media_nginx',w/'verified_local_mirror.py');m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
proxy=m.establish();nginxpin=K['nginx_pin'];nginxcfg=proxy['daemon_image_id']
assert proxy['config_digest']==K['nginx_config'] and proxy['manifest_digest']==K['nginx_manifest'] and proxy['pin']==nginxpin
run('docker','load','--input',w/'gf3.oci.tar',timeout=300)
ids=set(run('docker','image','ls','--all','--no-trunc','--quiet').splitlines())
cands=ids.intersection({K['gf3_manifest'],K['gf3_config']})
assert len(cands)==1,('expected exactly one authentic GF3 runtime ID',sorted(cands))
gf=cands.pop();gfinfo=j('docker','image','inspect',gf)[0]
assert gfinfo['Os']=='linux' and gfinfo['Architecture']=='amd64' and gfinfo['Config']['Labels']['org.opencontainers.image.revision']==K['source_sha']
assert gfinfo['RootFS']['Layers']==K['gf3_diff_ids']
gftag='gf3-analogue/'+N+':verified-build'
run('docker','tag',gf,gftag)
assert run('docker','image','inspect','--format','{{.Id}}',gftag)==gf
for image in (gf,nginxcfg):assert run('docker','image','inspect','--format','{{.Os}}/{{.Architecture}}',image)=='linux/amd64'
vol='gf3-analogue-'+N; assert not run('docker','volume','ls','--quiet','--filter','name='+vol)
run('docker','volume','create',vol)
src=Path(run('docker','volume','inspect','--format','{{.Mountpoint}}',vol))
assert src==Path('/var/lib/docker/volumes')/vol/'_data' and not list(src.iterdir())
uid=int(run('docker','run','--rm','--network','none','--read-only','--entrypoint','/usr/bin/id',gf,'-u'));assert 1<=uid<65535
import shutil
for rel in ('SQLite.db','communication-gifs/aabbccddeeff00112233445566778899.gif'):
 p=src/rel; p.parent.mkdir(parents=True,exist_ok=True)
 shutil.copyfile(w/'synthetic'/rel,p);os.chmod(p,0o600);os.chown(p,uid,uid);os.chown(p.parent,uid,uid);os.chmod(p.parent,0o700)
os.chown(src,uid,uid);os.chmod(src,0o700)
bundle=Path('/var/lib/gf3-deploy')/('release-'+A['source_sha'][:12]+'-analogue')
bundle.mkdir(mode=0o700);(Path('/var/lib/gf3-deploy')/'active').symlink_to(bundle,target_is_directory=True)
trusted=Path('/etc/gfctl/approved-release.conf');trusted.write_text('APPROVED_SHA='+A['source_sha']+'\nNGINX_IMAGE='+nginxpin+'\n');trusted.chmod(0o600)
tls=w/'tls'
cert_spec=importlib.util.spec_from_file_location('fixture_tls',Path(__file__).with_name('lab_tls.py'))
certs=importlib.util.module_from_spec(cert_spec);cert_spec.loader.exec_module(certs);certs.issue(tls)
conf=bundle/'nginx-lab.conf'
runtime=Path('/opt/gf/deploy/security/runtime');geo=runtime/'nginx';logs=runtime/'logs'
for d in (geo,logs):
 assert d.is_dir() and not d.is_symlink()
for rule in ('allow-compiled.geo','blocked-compiled.geo'):
 with (geo/rule).open('xb') as f:pass
# Use v1's exact reviewed proxy/Guard template; substitute only the synthetic server name.
envname=Path('/opt/gf/deploy/.env')
with envname.open('x') as out:out.write('GF3_SERVER_NAME=gf3-v1-lab.invalid\n')
envname.chmod(0o600)
tpl=Path('/opt/gf/deploy/nginx/https-templates/gf3.conf.template').read_text()
assert set(re.findall(r"\$\{([A-Z0-9_]+)\}",tpl))=={'GF3_SERVER_NAME'} and 'server gf3-app:8080' in tpl
conf.write_text(tpl.replace('${GF3_SERVER_NAME}','gf3-v1-lab.invalid'))

venv={'ASPNETCORE_ENVIRONMENT':'Production','DOTNET_ENVIRONMENT':'Production','ASPNETCORE_URLS':'http://+:8080',
      'AllowedHosts':'gf3-v1-lab.invalid;localhost;127.0.0.1','ConnectionStrings__Default':'Data Source=/data/SQLite.db',
      'GF3_CONNECTION_STRING':'Data Source=/data/SQLite.db','GF3_ADMIN_ENABLED':'false',
      'GF3_ADMIN_ALLOW_REMOTE':'false','GF3_ADMIN_ALLOW_WRITE':'false',
      'GF3_ADMIN_DEVELOPER_PASSWORD':secrets.token_urlsafe(36),'GF3_BOOTSTRAP_MANAGER_PASSWORD':str(100000+secrets.randbelow(900000)),
      'Jwt__SigningKey':secrets.token_urlsafe(72),'Push__Enabled':'false',
      'DatabaseStartup__RequireExistingDatabase':'true','DatabaseStartup__BackupBeforeMigrate':'true','GF3_TRUSTED_PROXY_CIDR':'172.29.76.0/24'}
# Secrets generated inside this VM only; never export/log the compose or environment.
cfg={'name':'gf3','services':{
 'gf3-app':{'image':gftag,'pull_policy':'never','restart':'unless-stopped','environment':venv,'volumes':['gf3-data:/data'],'networks':{'gf3-internal':{'ipv4_address':'172.29.76.2'}}},
 'nginx':{'image':nginxpin,'pull_policy':'never','restart':'unless-stopped','depends_on':{'gf3-app':{'condition':'service_healthy'}},
          'entrypoint':['nginx'],'command':['-g','daemon off;'],
          'volumes':[str(conf)+':/etc/nginx/conf.d/default.conf:ro',str(geo)+':/etc/nginx/gf3-security:ro',str(logs)+':/var/log/nginx/gf3-security:rw',str(tls/'tls.crt')+':/etc/nginx/certs/fullchain.pem:ro',str(tls/'tls.key')+':/etc/nginx/certs/privkey.pem:ro'],
          'networks':{'gf3-internal':{'ipv4_address':'172.29.76.3'}}}},
 'volumes':{'gf3-data':{'external':True,'name':vol}},
 'networks':{'gf3-internal':{'internal':True,'ipam':{'config':[{'subnet':'172.29.76.0/24'}]}}}}
comp=bundle/'compose.json';comp.write_text(json.dumps(cfg));comp.chmod(0o600)
run('docker','compose','--project-name','gf3','-f',comp,'up','-d','--no-build','--pull','never',timeout=340)
boot_health('gf3-gf3-app-1')
net=j('docker','network','inspect','gf3_gf3-internal')[0];net_id=net['Id']
assert net['Internal'] is True and net['Driver']=='bridge' and net['IPAM']['Config'][0]['Subnet']=='172.29.76.0/24'
proxy_info=j('docker','inspect','gf3-nginx-1')[0]
assert proxy_info['NetworkSettings']['Networks']['gf3_gf3-internal']['IPAddress']=='172.29.76.3'
assert not proxy_info['HostConfig']['PortBindings'] and not any((proxy_info['NetworkSettings']['Ports'] or {}).values())
(bundle/'release.json').write_text(json.dumps({'sha':A['source_sha'],'baseline':[net_id,'172.29.76.0/24',vol]}))
(bundle/'guard-enabled').touch()
run('systemctl','daemon-reload');run('systemctl','enable','--now','gf3-guard.timer')
health=j('curl','--noproxy','*','--fail','--silent','--max-time','7','--cacert',tls/'lab-ca.pem','--resolve','gf3-v1-lab.invalid:443:172.29.76.3','https://gf3-v1-lab.invalid/api/health')
assert health['status']=='ok' and health['canConnect'] is True
(w/'restore-input.json').write_text(json.dumps({'volume':vol,'uid':uid,'gf3_runtime':gf,'nginx_runtime':nginxcfg,'gf3_config':K['gf3_config'],'env':venv}));os.chmod(w/'restore-input.json',0o600)
print('GF3_RESULT genuine_v1_analogue=git_tree_menu_helpers_Guard_timer_actual_GF3_Nginx_TLS_HTTP_ok private_bridge=true lab_only_credentials=true',flush=True)
