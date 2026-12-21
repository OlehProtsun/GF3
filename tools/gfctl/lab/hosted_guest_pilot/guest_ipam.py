"""Only on a new account-less, isolated QEMU analogue. Minimal never-started container, no GF3/user data."""
from io import BytesIO
from pathlib import Path
import ipaddress,json,os,re,subprocess,sys,tarfile
vm,boot=sys.argv[1:];assert os.geteuid()==0
assert Path('/etc/gf3-qemu-attached').read_text().strip()==Path('/sys/class/dmi/id/product_uuid').read_text().strip().lower()==vm and Path('/proc/sys/kernel/random/boot_id').read_text().strip()==boot
assert not Path('/opt/gf').exists() and not Path('/etc/gfctl-v2').exists() and not Path('/var/lib/gfctl-lab-data').exists()
def c(*args,body=None):
    p=subprocess.run(list(map(str,args)),input=body,stdin=None if body is not None else subprocess.DEVNULL,timeout=60,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
    if p.returncode:raise RuntimeError('fixed guest tool refused rc '+str(p.returncode))
    return p.stdout
assert not any(c('/usr/sbin/ip',af,'route','show','default').strip() for af in ('-4','-6'))
d=['/usr/bin/docker','--host=unix:///run/docker.sock']
assert not c(*d,'ps','--all','--quiet').strip() and not c(*d,'image','ls','--quiet').strip()
assert set(c(*d,'network','ls','--format','{{.Name}}').decode().splitlines())=={'host','bridge','none'}
# Build only a sterile sleeping process out of the signed Ubuntu guest's existing coreutils and runtime libs.
sleeper=Path('/usr/bin/sleep')
libs=set()
for line in c('/usr/bin/ldd',sleeper).decode().splitlines():
    for literal in re.findall(r'(?:^|\s)(/[^\s]+)',line):
        l=Path(literal);assert l.is_file() and l.resolve().is_relative_to('/usr/lib') and l.stat().st_uid==0
        libs.add(l)
assert 1<=len(libs)<=20 and sleeper.stat().st_uid==0
buf=BytesIO()
with tarfile.open(fileobj=buf,mode='w',dereference=True) as tar:
    for source in sorted({sleeper,*libs}):tar.add(source,arcname=source.as_posix().lstrip('/'),recursive=False)
c(*d,'import','-c','CMD ["/usr/bin/sleep","120"]','-','gfctl-engine-shape:local',body=buf.getvalue())
root=Path('/run/gfctl-ipam-distro-probe');root.mkdir(mode=0o700)
project='gfctl-shape-'+vm.replace('-','')[:8];sealed=project+'-sealed'
# Match the installed role's byte-level structural IPAM spec, using no real workload or mounts.
spec={'name':project,'services':{'app':{'image':'gfctl-engine-shape:local','pull_policy':'never','read_only':True,'restart':'no','cap_drop':['ALL'],'networks':{'sealed':{'ipv4_address':'172.30.246.2'}}}},'networks':{'sealed':{'name':sealed,'driver':'bridge','internal':True,'ipam':{'driver':'default','config':[{'subnet':'172.30.246.0/28','gateway':'172.30.246.1'}]}}}}
cfg=root/'compose.json';cfg.write_text(json.dumps(spec))
compose=['compose','--project-name',project,'--project-directory',root,'--file',cfg,'--env-file','/dev/null']
conf=json.loads(c(*d,*compose,'config','--format','json'))
c(*d,*compose,'create','--no-build','--pull','never','app')
a=json.loads(c(*d,'network','inspect',sealed));assert len(a)==1;n=a[0]
assert re.fullmatch('[a-f0-9]{64}',n['Id']) and json.loads(c(*d,'network','inspect',n['Id']))==a
row=json.loads(c(*d,'container','inspect',project+'-app-1'))[0];assert row['State']['Status']=='created' and not row['State']['Running'] and len(row['NetworkSettings']['Networks'])==1 and not row['HostConfig']['PortBindings']
assert n['Name']==sealed and n['Driver']=='bridge' and n['Internal'] is True and not n.get('Ingress') and not n.get('Attachable') and not n.get('Containers')
out={'format':'gf3-disposable-native-ipam-observation/1','boot':boot,'uuid':vm,'empty_daemon_original':True,'no_gf3_input':True,'no_start':True,'egress_routes':0,'read_by_name_and_id_equal':True,
 'engine':c(*d,'version','--format','{{.Server.Version}}').decode().strip(),'cli_api':c(*d,'version','--format','{{.Client.APIVersion}}/{{.Server.APIVersion}}').decode().strip(),'compose':c(*d,'compose','version','--short').decode().strip(),
 'raw_compose_ipam':spec['networks']['sealed']['ipam'],'rendered_compose_ipam':conf['networks']['sealed']['ipam'],'inspected_net':{k:n.get(k) for k in ('Driver','Internal','Scope','EnableIPv4','EnableIPv6','IPAM','Options')},
 'typed_network_fields':{k:type(n.get(k)).__name__ for k in ('EnableIPv4','EnableIPv6','IPAM')},'top_keys':sorted(n),'inspected_created_endpoint':{k:v for k,v in row['NetworkSettings']['Networks'][sealed].items() if k in ('IPAMConfig','Gateway','IPPrefixLen','IPAddress')},
 'no_outside_routes_final':not any(c('/usr/sbin/ip',af,'route','show','default').strip() for af in ('-4','-6'))}
assert out['engine']=='29.1.3' and out['compose']=='2.40.3+ds1-0ubuntu1' and out['no_outside_routes_final'] and len(json.dumps(out))<7000
def snap(expected):
    cname=project+'-app-1';r=json.loads(c(*d,'container','inspect',cname))[0];network=json.loads(c(*d,'network','inspect',n['Id']))[0]
    state=r['State'];assert r['Id']==row['Id'] and state['Status']==expected and state['Running']==(expected=='running') and not state['Restarting'] and not r['HostConfig']['PortBindings']
    e=r['NetworkSettings']['Networks'][sealed];peers=network.get('Containers') or {};assert set(peers)<={r['Id']} and network['Internal'] is True and network['IPAM']==n['IPAM']
    return {'state':expected,'container_id':r['Id'],'network_id':network['Id'],'bound_network_id':e.get('NetworkID'),'endpoint_id':e.get('EndpointID'),'inside_IPAddress':e.get('IPAddress'),'IPPrefixLen':e.get('IPPrefixLen'),'gateway':e.get('Gateway'),'static':e.get('IPAMConfig'),'IPv6Address':e.get('GlobalIPv6Address'),'peer_count':len(peers),'peer':({k:peers[r['Id']].get(k) for k in ('EndpointID','IPv4Address','IPv6Address')} if r['Id'] in peers else None)}
out['format']='gf3-disposable-native-ipam-observation/2'
out['no_GF3_or_real_application']=True
out['created_running_exited']=[snap('created')]
c(*d,'start',row['Id']);out['created_running_exited'].append(snap('running'))
c(*d,'stop','--timeout','5',row['Id']);out['created_running_exited'].append(snap('exited'))
assert not any(c('/usr/sbin/ip',af,'route','show','default').strip() for af in ('-4','-6'))
out.pop('no_start');print(json.dumps(out,sort_keys=True))
