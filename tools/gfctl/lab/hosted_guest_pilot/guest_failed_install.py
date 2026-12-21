"""Read bounded state only on the already identified disposable guest after a refused install. No repair or retry."""
import http.client,ipaddress,json,os,pwd,re,sqlite3,ssl,stat,subprocess,sys
from pathlib import Path
vm,boot,run=sys.argv[1:]
assert os.geteuid()==0 and re.fullmatch('[a-f0-9]{32}',run)
assert Path('/etc/gf3-qemu-attached').read_text().strip()==Path('/sys/class/dmi/id/product_uuid').read_text().strip().lower()==vm
assert Path('/proc/sys/kernel/random/boot_id').read_text().strip()==boot and not Path('/opt/gf').exists()
def cmd(*a,timeout=10):return subprocess.run(list(map(str,a)),stdin=subprocess.DEVNULL,timeout=timeout,capture_output=True,check=False)
def uid(n):
    try:return pwd.getpwnam(n).pw_uid
    except KeyError:return None
def system(n):
    z=cmd('systemctl','show',n,'-p','LoadState','-p','UnitFileState','-p','ActiveState','-p','SubState','-p','Result','-p','ExecMainStatus')
    return {k:v[:80] for k,v in (j.split('=',1) for j in z.stdout.decode().splitlines() if '=' in j)}
assert not any(cmd('ip',af,'route','show','default').stdout.strip() for af in ('-4','-6'))
paths=('/etc/gfctl-disposable.json','/etc/gfctl-lab-trust/publisher.gpg','/mnt/gfctl-offline/installed-manifest.json','/etc/gfctl-v2/installed-enrollment.json','/etc/gfctl-v2/installed-container.json','/etc/gfctl-v2/writer-boundary.json','/run/gfctl-lab/writer-permit.json','/opt/gfctl-lab/verified/bin/python','/usr/libexec/gfctl-lab/installed_host.py','/usr/local/bin/gfctl-v2','/run/gfctl-lab-monitor/cache.json','/var/lib/gfctl-lab')
units=('docker.service','containerd.service','gfctl-lab-app.service','gfctl-lab-nginx.service','gfctl-lab.socket','gfctl-lab-release.socket','gfctl-lab-monitor.service','gfctl-lab-observe.timer','gfctl-lab-observe.service')
roles=('gfctl-operator','gfctl-viewer','gfctl-runner','gfctl-proxy','gfctl-backup-operator','gfctl-restore-operator')
out={'kind':'gfctl-enrollment-passive-failure/1','vm_uuid':vm,'boot_id':boot,'run':run,'paths_present':{n:Path(n).exists() for n in paths},'unit_states':{n:system(n) for n in units},'role_ids':{n:uid(n) for n in roles},'app':None,'native_probe':{},'no_remediation_attempted':True,'mutating_commands':0}
def health(host,port,tls=False):
    try:
        if tls:
            c=ssl.create_default_context(cafile='/etc/gfctl-v2/lab-tls.crt');h=http.client.HTTPSConnection('localhost',port,timeout=3,context=c)
        else:h=http.client.HTTPConnection(host,port,timeout=3)
        try:
            h.request('GET','/api/health',headers={'Host':'localhost','Connection':'close'});r=h.getresponse();data=r.read(4097)
            try:j=json.loads(data) if len(data)<=4096 else {}
            except ValueError:j={}
            return {'http':r.status,'can_connect':j.get('canConnect') is True if isinstance(j,dict) else False,'gf3_ok':j.get('status')=='ok' if isinstance(j,dict) else False}
        finally:h.close()
    except (OSError,ValueError,http.client.HTTPException) as e:
        return {'http':None,'type':type(e).__name__,'errno':getattr(e,'errno',None)}
dk=['/usr/bin/docker','--host','unix:///run/docker.sock']
# Only fixed metadata; the raw descriptor's environment and TLS materials NEVER leave the VM.
cfg=Path('/etc/gfctl-v2/installed-compose.json')
m=out['compose_meta']={'descriptor_present':cfg.is_file() and not cfg.is_symlink(),'checked_sources':[]}
v=cmd(*dk,'compose','version','--short').stdout.decode(errors='replace').strip()
m['version']=v if re.fullmatch(r'v?[0-9]+\.[0-9]+\.[0-9]+(?:\+[a-zA-Z0-9._-]{1,60})?',v) else None
if m['descriptor_present'] and cfg.stat().st_uid==0 and cfg.stat().st_size<262144:
    try:
        raw=json.loads(cfg.read_bytes())['services']['app']
        x=cmd(*dk,'compose','--project-directory','/etc/gfctl-v2','--env-file','/dev/null','--file',cfg,'config','--format','json')
        m['normalized_rc']=x.returncode
        if x.returncode==0 and len(x.stdout)<262144:
            full=json.loads(x.stdout); final=full['services']['app']
            onlynet=final.get('networks')=={'sealed':{'ipv4_address':'172.30.246.2'}}
            m.update(one_app=sorted(full.get('services',{}))==['app'],one_network=sorted(full.get('networks',{}))==['sealed'],no_volumes=not full.get('volumes'),no_build=final.get('build') is None,identical_image=final.get('image')==raw.get('image'),no_published_ports=final.get('ports') in (None,[]),no_network_mode=not final.get('network_mode'),expected_internal_fixed_ipv4=onlynet)
            def mode(b):
                a=b.get('bind',{})
                return {'create_false_explicit':a.get('create_host_path') is False,'create_absent':'create_host_path' not in a,'rprivate_explicit':a.get('propagation')=='rprivate','rw':not b.get('read_only',False),'type_bind':b.get('type')=='bind'}
            for i,b in enumerate(raw.get('volumes',[])[:3]):
                other=[z for z in final.get('volumes',[]) if z.get('target')==b.get('target')]
                rawpath=b.get('source','')
                expected={'/data':'/var/lib/gfctl-lab-data/'+run+'/primary','/run/gfctl/enrolled-generation':'/etc/gfctl-v2/enrolled-generation','/run/gfctl/enrolled-volume':'/etc/gfctl-v2/enrolled-volume'}
                if not isinstance(rawpath,str) or expected.get(b.get('target'))!=rawpath:continue
                source=Path(rawpath)
                m['checked_sources'].append({'index':i,'exists':source.exists(),'is_symlink':source.is_symlink(),'is_directory':source.is_dir(),'raw':mode(b),'same_source':len(other)==1 and other[0].get('source')==rawpath,'merged':mode(other[0]) if len(other)==1 else None})
    except (OSError,ValueError,TypeError,KeyError,AttributeError) as e:
        m['error_type']=type(e).__name__
ids=cmd(*dk,'ps','--no-trunc','-aq').stdout.decode().split()
if len(ids)<=3 and all(re.fullmatch('[a-f0-9]{64}',x) for x in ids):
    for iid in ids:
        rows=json.loads(cmd(*dk,'inspect',iid).stdout)
        if len(rows)!=1:continue
        row=rows[0];cfg=row['Config'];img='localhost:5000/gfctl-disposable@sha256:4c1b3242a7d09a785451ff86f10f7c2d7f03132a926e11e0309ad3da8e49456d'
        if cfg['Image']!=img or not row['Image'].startswith('sha256:'):continue
        s=row['State'];h=row['HostConfig']
        out['app']={'container':iid,'state':s['Status'],'exit':s['ExitCode'],'restarting':s['Restarting'],'oomkilled':s['OOMKilled'],'health':s.get('Health',{}).get('Status'),'restart':h['RestartPolicy']['Name'],'loopback_18080_requested':h.get('PortBindings')=={'8080/tcp':[{'HostIp':'127.0.0.1','HostPort':'18080'}]},'loopback_18080_effective':row['NetworkSettings'].get('Ports',{}).get('8080/tcp')==[{'HostIp':'127.0.0.1','HostPort':'18080'}]}
        app=out['app']; app['safe_runtime_shape']={'unpublished':not h.get('PortBindings') and all(z is None for z in (row['NetworkSettings'].get('Ports') or {}).values()),'no_privileged':h.get('Privileged') is False,'readonly_rootfs':h.get('ReadonlyRootfs') is True,'all_caps_dropped':'ALL' in (h.get('CapDrop') or []),'no_caps_added':not h.get('CapAdd'),'no_devices':not h.get('Devices'),'nnp':any(q in ('no-new-privileges:true','no-new-privileges=true') for q in (h.get('SecurityOpt') or [])),'data_mounts':len(row.get('Mounts') or []),'host_mount_specs':len(h.get('Mounts') or []),'host_binds':bool(h.get('Binds')),'networks':len(row['NetworkSettings'].get('Networks') or {}),'no_public_egress':not any(cmd('ip',af,'route','show','default').stdout.strip() for af in ('-4','-6'))}
        shape=app['safe_runtime_shape'];shape.update(tmpfs_config_key_present='Tmpfs' in h,tmpfs_tmp_only=set((h.get('Tmpfs') or {}).keys())=={'/tmp'},command_is_exact=(row.get('Path')=='dotnet' and row.get('Args')==['WebApi.dll']),user_is_exact=cfg.get('User')=='1654:1654',working_dir_exact=cfg.get('WorkingDir')=='/app',net_mode_single_owned=False)
        endpoints=row['NetworkSettings'].get('Networks',{})
        name=h.get('NetworkMode','');owned_spec=json.loads(Path('/etc/gfctl-v2/installed-compose.json').read_bytes()).get('networks',{}).get('sealed',{}).get('name') if Path('/etc/gfctl-v2/installed-compose.json').is_file() and not Path('/etc/gfctl-v2/installed-compose.json').is_symlink() else None
        if name==owned_spec and re.fullmatch('[a-z0-9][a-z0-9-]{0,80}-sealed',name) and set(endpoints)=={name}:
            shape['net_mode_single_owned']=True
            state=cmd(*dk,'network','inspect',name);nd=json.loads(state.stdout)[0] if not state.returncode and len(state.stdout)<65536 else {}
            if nd.get('Name')==name and nd.get('Scope')=='local' and re.fullmatch('[0-9a-f]{64}',nd.get('Id','')) and json.loads(cmd(*dk,'network','inspect',nd['Id']).stdout)[0].get('Id')==nd['Id']:
                ipam=nd.get('IPAM') or {};raws=ipam.get('Config') or [];end=endpoints[name]
                app['sealed_network']={'ipv4':nd.get('EnableIPv4'),'ipv6':nd.get('EnableIPv6'),'internal':nd.get('Internal'),'driver_is_bridge':nd.get('Driver')=='bridge','ipam_default':ipam.get('Driver')=='default','only_expected_ipam_options':not ipam.get('Options'),'ipam_rows':len(raws),'is_stopped_endpoint':not end.get('EndpointID'),'live_endpoints':len(nd.get('Containers') or {}),'conn_net_id_matches':end.get('NetworkID')==nd['Id'],'static_addr_expected':(end.get('IPAMConfig') or {}).get('IPv4Address')=='172.30.246.2','ipam_shapes':[{'keys':[k for k in ('Subnet','Gateway','IPRange','AuxiliaryAddresses') if k in t],'unknown_keys_count':len(set(t)-{'Subnet','Gateway','IPRange','AuxiliaryAddresses'}),'subnet_correct':t.get('Subnet')=='172.30.246.0/28','gateway_correct':t.get('Gateway')=='172.30.246.1','empty_range_exact':t.get('IPRange')=='','no_aux_addresses':not t.get('AuxiliaryAddresses')} for t in raws if isinstance(t,dict)]}
        for nw in row['NetworkSettings'].get('Networks',{}).values():
            nid=nw.get('NetworkID','');ip=nw.get('IPAddress','')
            if not (re.fullmatch('[a-f0-9]{64}',nid) and re.fullmatch(r'172\.30\.246\.[0-9]{1,2}',ip)):continue
            n=json.loads(cmd(*dk,'network','inspect',nid).stdout)[0]
            if n['Id']==nid and n.get('Internal') is True and any(z.get('Subnet')=='172.30.246.0/28' for z in n['IPAM']['Config']) and ipaddress.ip_address(ip) in ipaddress.ip_network('172.30.246.0/28'):
                out['native_probe']['inside_verified_internal_bridge']=health(ip,8080)
        if s['Running']:
            p=cmd(*dk,'exec',iid,'curl','--noproxy','*','--silent','--max-time','4','-o','/dev/null','-w','%{http_code}','http://127.0.0.1:8080/api/health')
            out['native_probe']['inside_exact_container_curl_status']=p.stdout[:3].decode(errors='ignore')
out['native_probe']['guest_loopback_app']=health('127.0.0.1',18080)
out['native_probe']['private_pinned_TLS']=health('127.0.0.1',18443,True)
print(json.dumps(out,sort_keys=True))
