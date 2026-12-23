#!/usr/bin/env python3
"""One unchanged Docker create/start in a new, QMP-attested, private real Ubuntu guest. No owner/deploy grant."""
import contextlib,hashlib,json,os,platform,re,shutil,sqlite3,subprocess,sys,time
from pathlib import Path
BASE=Path('/run/gfctl-v1-fixture/qualification')
if __name__=='__main__':
    if not (sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode and Path(__file__)==BASE/'hosted_restore_oci_guest.py'):raise SystemExit(3)
    sys.path.insert(0,str(BASE))
import qualification as q
import managed_backup_witness as witness
import hosted_managed_restore as template
from hosted_restore_oci_report import classify

DOCKER=template.DOCKER
R3='3da3c9d10177e75ceeb9508dcecfe7fd06049492'
CONFIG='sha256:eba6f5939eb404e0a077c4e5c0040a16b54494b94519f71befe706852206ea8e'
PLATFORM='sha256:4c1b3242a7d09a785451ff86f10f7c2d7f03132a926e11e0309ad3da8e49456d'
GIF='communication-gifs/aabbccddeeff00112233445566778899.gif'
GIF_SHA='ef1955ae757c8b966c83248350331bd3a30f658ced11f387f8ebf05ab3368629'
SCOPE='isolated-native-restore-oci-diagnostic'
def clone_command(clone,rid,volume,efd,observed):
    return (*DOCKER,'create','--name',clone,'--label','gfctl.test-only=one-host-restore','--label','gfctl.request='+rid,
        '--pull','never','--network','none','--read-only','--restart','no','--cap-drop','ALL','--security-opt','no-new-privileges:true',
        '--pids-limit','192','--memory','1g','--memory-swap','1g','--tmpfs','/tmp:rw,noexec,nosuid,nodev,size=64m',
        '--mount','type=volume,source='+volume+',target=/data,volume-nocopy','--env-file','/proc/self/fd/'+str(efd),
        '--log-driver','local','--log-opt','max-size=2m','--log-opt','max-file=1',observed['app_image'])
def run(argv,t=30,pass_fds=()):
    return subprocess.run(argv,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=t,env=q.ENV,cwd='/',pass_fds=pass_fds)
def raw(*args,t=30):
    x=run(args,t);q.need(x.returncode==0 and len(x.stdout)<=2<<20,'probe-command-refused');return x.stdout
def docker(*args):return raw(*DOCKER,*args)
def ds(*args):return json.loads(docker(*args),object_pairs_hook=witness.unique)
def bound_request(s):
    q.need(len(sys.argv)==1 and os.geteuid()==0 and Path(__file__)==BASE/'hosted_restore_oci_guest.py' and os.uname().machine=='x86_64' and
        platform.freedesktop_os_release().get('ID')=='ubuntu' and platform.freedesktop_os_release().get('VERSION_ID')=='26.04' and
        q.query('/usr/bin/systemd-detect-virt','--vm') in ('kvm','qemu') and os.sysconf('SC_NPROCESSORS_ONLN')==2 and
        3500000<=int(Path('/proc/meminfo').read_text().split()[1])<=4250000,'not-matching-private-kvm-guest')
    q.need(type(s) is dict and set(s)=={'scope','boot','old_boot','machine','uuid','hostname','inventory','rid'} and
        s['scope']==SCOPE and q.match(q.UUID,s['old_boot']) and q.match(q.UUID,s['boot']) and s['old_boot']!=s['boot'] and
        s['boot']==Path('/proc/sys/kernel/random/boot_id').read_text().strip() and q.match(q.UUID,s['uuid']) and
        s['uuid']==q.read(Path('/etc/gf3-qemu-attached'),128).decode().strip()==Path('/sys/devices/virtual/dmi/id/product_uuid').read_text().strip().lower() and
        q.match(q.H32,s['machine']) and s['machine']==q.read(Path('/etc/machine-id'),64).decode().strip() and
        q.match(r'gf3ev-adoption-[a-f0-9]{8}',s['hostname']) and s['hostname']==q.query('/usr/bin/hostname') and
        q.match(q.H64,s['inventory']) and s['inventory']==q.sha(q.read(q.MEDIA/'inventory.json',16384)) and q.match(q.H32,s['rid']),'unattested-disposable-run')
    q.need(not any(os.path.lexists(p) for p in (*q.FORBIDDEN,q.ROOT,q.SLOT)) and
        not re.search(rb' - (?:vboxsf|9p|virtiofs|nfs4?|cifs|fuse\.sshfs) ',Path('/proc/self/mountinfo').read_bytes()) and
        all(not q.query('/usr/sbin/ip',fam,'route','show','table','all','default') for fam in ('-4','-6')),'external-target-not-permitted')
    for p in (q.MEDIA,q.FIRST):
        line=q.query('/usr/bin/findmnt','-n','-T',str(p),'-o','TARGET,FSTYPE,OPTIONS').split()
        q.need(len(line)==3 and line[:2]==[str(p),'iso9660'] and 'ro' in line[2].split(','),'not-private-readonly-media')
def clean_trace(data,env):
    if not isinstance(data,bytes) or len(data)>131072:raise ValueError('oversized-runtime-diagnostic')
    s=data
    for k,v in env.items():
        if v and any(t in k.lower() for t in ('password','signingkey','token')):s=s.replace(v.encode(),b'?')
    s=re.sub(rb'(?i)(?:password|passwd|secret|bearer|signingkey|authorization|access[_-]?token|jwt__|https?://)[^\r\n]*',b'?',s)
    return classify(s)
def journal(cid,stamp,env):
    x=run(('/usr/bin/journalctl','--no-pager','--quiet','-b','--since','@'+str(stamp),'-n','150',
         '-u','docker.service','-u','containerd.service','-o','cat'),15)
    if x.returncode!=0 or len(x.stdout)>262144:return []
    lines=[z for z in x.stdout.splitlines() if cid.encode() in z and len(z)<=4096]
    return [clean_trace(z,env) for z in lines[-5:]]
def image_map(xs):
    q.need(type(xs) is list and all(isinstance(z,str) and '=' in z for z in xs),'bad-private-image-env')
    o=dict(z.split('=',1) for z in xs);q.need(len(o)==len(xs),'duplicate-private-env');return o
def tmp_profile(mapping):
    if type(mapping) is not dict or set(mapping)!={'/tmp'} or type(mapping['/tmp']) is not str:return False
    flags=mapping['/tmp'].split(',')
    return (len(flags)==len(set(flags))==5 and {'rw','noexec','nosuid','nodev'}<=set(flags) and
       (set(flags)-{'rw','noexec','nosuid','nodev'}) in ({'size=64m'},{'size=65536k'},{'size=67108864'}))
def profile(x,cid,clone,volume,rid,root,gf,icfg,env):
    a=x['Config'];h=x['HostConfig'];m=x['Mounts']
    return {'exact_id':x['Id']==cid and x['Name']=='/'+clone and x['Image']==gf and a['Labels'].get('gfctl.request')==rid
         and a['Labels'].get('gfctl.test-only')=='one-host-restore',
        'no_network':h['NetworkMode']=='none' and not h.get('PortBindings') and not h.get('PublishAllPorts'),
        'one_volume':len(m)==1 and all(m[0].get(k)==v for k,v in {'Type':'volume','Name':volume,'Source':str(root),'Destination':'/data','RW':True}.items()),
        'caps':h['Privileged'] is False and h['CapDrop']==['ALL'] and not h.get('CapAdd'), 'rootfs':h['ReadonlyRootfs'] is True,
        'tmpfs':tmp_profile(h['Tmpfs']), 'restart':h['RestartPolicy']['Name']=='no',
        'memory':h['Memory']==h['MemorySwap']==1<<30,'pids':h['PidsLimit']==192,
        'local_logs':h['LogConfig']=={'Type':'local','Config':{'max-size':'2m','max-file':'1'}},
        'nnp':h['SecurityOpt'] in (['no-new-privileges:true'],['no-new-privileges=true'],['no-new-privileges']),
        'identity':a['User']==icfg['User']=='app' and a['Entrypoint']==icfg['Entrypoint']==['dotnet','WebApi.dll'] and
            a.get('Cmd') in (None,[]) and icfg.get('Cmd') in (None,[]) and a['WorkingDir']==icfg['WorkingDir']=='/app',
        'env':image_map(a['Env'])=={**image_map(icfg['Env']),**env}}
def never_started(s):
    return (s.get('status')=='created' and s.get('running') is False and s.get('pid_zero') is True and
        type(s.get('started')) is str and s['started'].startswith('0001-01-01') and type(s.get('finished')) is str and s['finished'].startswith('0001-01-01'))
def safe_packages():
    res={}
    for n in ('docker.io','containerd','runc'):
        z=run(('/usr/bin/dpkg-query','-W','-f=$'+'{Version}',n),8);v=z.stdout.decode('ascii','ignore')
        res[n]=v if z.returncode==0 and q.match(r'[0-9][0-9a-zA-Z.+:~-]{0,80}',v) else None
    return res
def exercise(spec):
    bound_request(spec);nonce=spec['hostname'][-8:];w=Path('/root')/('gf3-v1-qual-'+nonce);rid=spec['rid']
    inp=json.loads(q.read(w/'restore-input.json',16384));prev=json.loads(q.read(w/'restore-evidence.json',16384))
    gf=inp['gf3_runtime'];uid=inp['uid'];env=inp['env']
    q.need(prev['synthetic'] is True and prev['actual_restored_gf3_http_health'] is True and prev['integrity'] is True and
       gf in (CONFIG,PLATFORM) and inp['gf3_config']==CONFIG and inp['volume']=='gf3-analogue-'+nonce and type(uid) is int and uid==1654
       and set(env)==set(template.DEFAULT_KEYS) and all(type(v) is str and not any(k in v for k in ('\x00','\r','\n')) for v in env.values())
       and env['Push__Enabled']==env['GF3_ADMIN_ALLOW_REMOTE']==env['GF3_ADMIN_ALLOW_WRITE']==env['GF3_ADMIN_ENABLED']=='false'
       and env['GF3_CONNECTION_STRING']==env['ConnectionStrings__Default']=='Data Source=/data/SQLite.db','not-actual-immutable-R3-restore-source')
    [img]=ds('image','inspect',gf);icfg=img['Config'];q.need(img['Os']=='linux' and img['Architecture']=='amd64' and
       icfg['Labels']['org.opencontainers.image.revision']==R3,'wrong-loaded-R3-image')
    vol='gf3-v2-verify-'+rid;clone='gf3-v2-verify-'+rid
    q.need(not docker('volume','ls','--quiet','--filter','name=^'+vol+'$').strip() and not docker('ps','-a','--quiet','--filter','name=^/'+clone+'$').strip(),'probe-already-exists')
    q.need(docker('volume','create','--label','gfctl.test-only=one-host-restore','--label','gfctl.request='+rid,vol).decode().strip()==vol,'new-volume-mismatch')
    [dv]=ds('volume','inspect',vol);dest=Path('/var/lib/docker/volumes')/vol/'_data'
    q.need(dv['Name']==vol and dv['Driver']=='local' and dv['Mountpoint']==str(dest) and not dv.get('Options') and dv['Labels']=={'gfctl.test-only':'one-host-restore','gfctl.request':rid}
           and dest==dest.resolve(strict=True) and not list(dest.iterdir()),'unexpected-dedicated-volume')
    for rel,lim in [('SQLite.db',128<<20),(GIF,1<<20)]:
        path=w/'recovery-point'/rel;target=dest/rel
        q.need(path.is_file() and path.resolve(strict=True)==path and 0<path.stat().st_size<=lim,'foreign-synthetic-point')
        target.parent.mkdir(exist_ok=True,mode=0o700)
        with path.open('rb') as left,target.open('xb') as right:shutil.copyfileobj(left,right,1<<16);right.flush();os.fsync(right.fileno())
        h=lambda f:hashlib.sha256(f.read_bytes()).hexdigest()
        q.need(h(target)==h(path) and (rel!=GIF or h(target)==GIF_SHA) and not os.path.samestat(path.stat(),target.stat()),'point-copy-mismatch')
        os.chown(target,uid,uid);os.chmod(target,0o600);os.chown(target.parent,uid,uid);os.chmod(target.parent,0o700)
    with contextlib.closing(sqlite3.connect((dest/'SQLite.db').as_uri()+'?immutable=1&mode=ro',uri=True)) as sql:
        sql.execute('pragma trusted_schema=off');sql.execute('pragma query_only=on')
        q.need(sql.execute('pragma integrity_check').fetchall()==[('ok',)] and not sql.execute('pragma foreign_key_check').fetchone() and sql.execute('select count(*) from "__EFMigrationsHistory"').fetchone()==(90,),'synthetic-source-not-EF90')
    with q.sealed(''.join(k+'='+env[k]+'\n' for k in sorted(env)).encode()) as (efd,):
        x=run(clone_command(clone,rid,vol,efd,{'app_image':gf}),40,(efd,))
    cid=x.stdout.decode('ascii','ignore').strip();q.need(x.returncode==0 and q.match(q.H64,cid),'identical-container-create-refused')
    def inspect():return ds('container','inspect',cid)[0]
    c=inspect();p=profile(c,cid,clone,vol,rid,dest,gf,icfg,env)
    for key,ok in p.items():q.need(ok,'profile-refused-'+key.replace('_','-'))
    q.need(never_started(template.safe_state(c['State'])),'not-exact-static-clone-profile')
    startwall=int(time.time())-1;start=time.monotonic();z=run((*DOCKER,'start',cid),35)
    prior=inspect();q.need(profile(prior,cid,clone,vol,rid,dest,gf,icfg,env)==p,'changed-clone-profile')
    s=template.safe_state(prior['State']);cg=Path('/sys/fs/cgroup')
    report={'scope':SCOPE,'kind':'single-host-kvm-oci-probe/1','test_only':True,'production_authorized':False,
        'installation_or_restore_qualified':False,'snapshot':'stock-v1-synthetic-recovery-point','legacy_restore_proven':True,
        'ef_count':90,'fixture':R3,'product':q.SOURCE,'kernel':platform.release(),'packages':safe_packages(),'profile':p,
        'cgroup_controllers':sorted(x for x in (cg/'cgroup.controllers').read_text().split() if x in ('cpuset','cpu','io','memory','hugetlb','pids','rdma','misc','dmem')),
        'swap_controller':(cg/'memory.swap.max').exists(),'elapsed_start_ms':int((time.monotonic()-start)*1000),
        'start_status':z.returncode,'start':clean_trace(z.stderr,env),'state_error':clean_trace(prior['State'].get('Error','').encode(),env),
        'state':s,'journal':journal(cid,startwall,env),'result':None,'clean_exit':False}
    if z.returncode!=0:
        q.need(never_started(s) and s['has_error'] and s['oom'] is False,'start-outcome-indeterminate')
        report['result']='refused-before-process-no-stop-issued'
    else:
        q.need(z.stdout==cid.encode()+b'\n' and s['status']=='running' and s['running'] is True,'start-outcome-indeterminate')
        try:
            t=time.monotonic()+120
            while time.monotonic()<t:
                st=inspect()['State'];q.need(st['Status']=='running','clone-exited-before-health')
                if st.get('Health',{}).get('Status')=='healthy':break
                time.sleep(2)
            else:raise ValueError('clone-not-healthy')
            response=json.loads(docker('exec',cid,'/usr/bin/curl','--noproxy','*','--fail','--silent','--max-time','8','http://127.0.0.1:8080/api/health'))
            q.need(str(response.get('status','')).lower()=='ok' and response.get('canConnect') is True,'clone-database-not-healthy')
            report['result']='served-database-and-health'
        finally:
            pr=inspect();q.need(profile(pr,cid,clone,vol,rid,dest,gf,icfg,env)==p and pr['State']['Running'] is True,'no-clean-stop-available')
            stop=run((*DOCKER,'container','stop','--signal=SIGTERM','--timeout=-1',cid),85);fin=template.safe_state(inspect()['State'])
            report['clean_exit']=(stop.returncode==0 and fin['status']=='exited' and fin['exit']==0 and fin['pid_zero'] is True and fin['oom'] is False and
                fin['has_error'] is False and all(fin[k] is False for k in ('paused','running','restarting','dead')) and fin['started']==s['started'] and fin['finished']>fin['started'])
            q.need(report['clean_exit'],'clean-stop-not-confirmed')
    return report
STAGES='not-matching-private-kvm-guest unattested-disposable-run external-target-not-permitted not-private-readonly-media not-actual-immutable-R3-restore-source wrong-loaded-R3-image probe-already-exists new-volume-mismatch unexpected-dedicated-volume foreign-synthetic-point point-copy-mismatch synthetic-source-not-EF90 identical-container-create-refused not-exact-static-clone-profile clone-did-not-return-original-GIF changed-clone-profile start-outcome-indeterminate clone-exited-before-health clone-not-healthy clone-database-not-healthy no-clean-stop-available clean-stop-not-confirmed probe-command-refused'.split()
STAGES+=['profile-refused-'+k.replace('_','-') for k in 'exact_id no_network one_volume caps rootfs tmpfs restart memory pids local_logs nnp identity env'.split()]
if __name__=='__main__':
    try:out=exercise(q.record(sys.stdin.buffer.read(8193)));print(q.canon(out).decode('ascii'),flush=True)
    except Exception as fault:
        # Fixed stage labels only, not subprocess streams or exception text.

        print(q.canon({'probe_stage':str(fault) if str(fault) in STAGES else 'fixed-guest-prerequisite-unavailable'}).decode('ascii'));sys.exit(3)
