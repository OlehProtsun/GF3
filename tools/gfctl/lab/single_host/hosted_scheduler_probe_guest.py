"""Private KVM only: measure the real stock admission inputs across Docker effects. Never authorize a writer."""
import ast, concurrent.futures, hashlib, json, os, platform, re, stat, subprocess, sys, time
from pathlib import Path
from types import ModuleType
BASE=Path('/run/gfctl-v1-fixture/qualification')
if __name__=='__main__':
    if Path(__file__)!=BASE/'hosted_scheduler_probe_guest.py' or not (sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode):raise SystemExit(3)
    sys.path.insert(0,str(BASE))
import qualification as q

IDLE_SCRIPT="trap 'exit 0' TERM; n=0; while [ \"$n\" -lt 300 ]; do /bin/sleep 0.25; n=$((n+1)); done; exit 75"
DEPS=('Requires','Wants','Requisite','BindsTo','PartOf','OnSuccess','OnFailure','Triggers','TriggeredBy','Upholds','After','Before','Conflicts','PropagatesStopTo','PropagatesReloadTo')
SAFE_UNITS={'system.slice','-.slice','shutdown.target','basic.target','slices.target','sysinit.target','docker.service','containerd.service','network.target','network-online.target','umount.target'}
TAGS={'not-set','yes','no','true','false','infinity','number','self-pid','self-description','system.slice','resource-scalar','unclassified'}
SUBJECT='7042a12d75dce734ba9f74f0d08c5b24975687b7'
CTRL='54b6035f24bb6021f87b1744b53110f154514e07d43fbcd23446cda5ef2d3df1'
RUNTIME='0e48339c77a60fc760af243d8069903a18aa1565e6085f6643f614267688638a'
SCOPE='single-disposable-ubuntu26-scheduler-observation'
TR=Path('/run/systemd/transient')
DOCKER=('/usr/bin/docker','--host=unix:///run/docker.sock')
SLOTS=(
 ('3da3c9d10177e75ceeb9508dcecfe7fd06049492','3a52204b22c8255d751ef3aaa95ce4a96a032ea957354c90638494632974b283','eba6f5939eb404e0a077c4e5c0040a16b54494b94519f71befe706852206ea8e','4c1b3242a7d09a785451ff86f10f7c2d7f03132a926e11e0309ad3da8e49456d','b125b152bb4f01e9253641035eaac19b9ff03d41f3767175216fdba9df94fe99',90),
 ('4967efe8d66d1e5d27022ff944c54cdd83cb47d1','941b79a2d86b825a957b263145a49f3270ed51e73a695f62dcee10ede50040a1','c64c9348fa3b06ad44a918af67e1919fb618acbb1781d2b76a14e4d84dce92d5','611faa6477121b623e4d9f28200d746b7c97bc29c224979cd096aa7b73be0138','ff66312d693d101f633ef4249a71a3d675ad18d4cdcac685c5d460aee0f5ffe9',92))
PHASES=('before','catalog90','catalog92','created','started','stopped','same_id_started','first_removed','replacement_started','all_removed')
CATS=('docker_scope','docker_scope_dropin','other_transient','other_scheduler')
FILTERS={'Slice','Description','Documentation','DefaultDependencies','Delegate','DelegateSubgroup','CPUAccounting','IOAccounting','BlockIOAccounting','MemoryAccounting','TasksAccounting','TasksMax','MemoryMax','MemorySwapMax','CPUWeight','IOWeight','AllowedCPUs','AllowedMemoryNodes','MemoryLow','MemoryMin','MemoryHigh','MemoryZSwapMax','DeviceAllow','DevicePolicy','CollectMode','KillMode','KillSignal','TimeoutStopSec','PIDs','PIDFDs','AddRef','Controller','ManagedOOMSwap','ManagedOOMMemoryPressure','MemoryOOMGroup','OOMPolicy','User','Group','Requires','Wants','Requisite','BindsTo','PartOf','OnFailure','OnSuccess','Before','After','Upholds','Conflicts','PropagatesStopTo','JobTimeoutAction','FailureAction','SuccessAction','ExecStart'}
FAIL={'system scheduler transaction active or unknown; no ownership change':'jobs','pending or unknown at/batch job; no ownership change':'at','pending at/batch spool; no ownership change':'at','scheduler inventory changed during inspection':'race','scheduler file changed':'race','scheduler path changed during inspection':'race'}
STEPS=('admission','images','driver','inventory','catalog90','catalog92','created','started','stopped','same_id_started','first_removed','replacement_started','all_removed')
PROGRESS={'phase':'admission','driver':None,'first_running':None,'successful_stock_digests':{},'last_stock_refusals':[]}
REASONS={'not-attested','unsafe-inputs','native-cli','setup','inventory','foreign-instance','unattested-profile','catalog-not-identical','missing-snapshot','queue-negative','unexpected-output','timeout','out-of-room'}
def need(v,why):
    if not v:raise ValueError(why)
def call(*args,limit=35):
    r=subprocess.run(args,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,cwd='/',env=q.ENV,timeout=limit)
    need(r.returncode==0 and len(r.stdout)<=8<<20,'native-cli')
    return r.stdout
def docker(*args,limit=35):return call(*DOCKER,*args,limit=limit)
def unique(pairs):
    x=dict(pairs);need(len(x)==len(pairs),'unexpected-output');return x
def dec(raw):return json.loads(raw,object_pairs_hook=unique)
def options(raw):
    need(q.sha(raw)==RUNTIME,'unsafe-inputs')
    cls=[x for x in ast.parse(raw).body if isinstance(x,ast.ClassDef) and x.name=='Runtime']
    need(len(cls)==1,'unsafe-inputs')
    fun=[x for x in cls[0].body if isinstance(x,ast.FunctionDef) and x.name=='run_options']
    need(len(fun)==1 and len(fun[0].body)==1 and isinstance(fun[0].body[0],ast.Return),'unsafe-inputs')
    opts=ast.literal_eval(fun[0].body[0].value)
    need(type(opts) is list and all(type(v) is str for v in opts) and not {'--mount','--volume','-v','--privileged','--device'}&set(opts),'unsafe-inputs')
    return opts
def load_stock(raw):
    need(q.sha(raw)==CTRL,'unsafe-inputs')
    stock=ModuleType('_exact_stock_diagnostic_only');stock.__file__=str(BASE/'stock.py');exec(compile(raw,stock.__file__,'exec'),stock.__dict__)
    return stock
def scope_class(path):
    p=Path(path)
    if TR not in p.parents:return 'other_scheduler'
    r=p.relative_to(TR).parts
    if len(r)==1 and q.match(r'docker-[a-f0-9]{64}\.scope',r[0]):return 'docker_scope'
    if r and q.match(r'docker-[a-f0-9]{64}\.scope\.d',r[0]):return 'docker_scope_dropin'
    return 'other_transient'
def statrow(stock,rows):
    return {'sha':stock.digest(rows),'n':len(rows)}
def groups(stock,rows):
    return {k:statrow(stock,[r for r in rows if scope_class(r[0])==k]) for k in CATS}
def delta(a,b):
    dic=lambda x:{v[0]:v for v in x}
    l,r=dic(a),dic(b)
    need(len(l)==len(a) and len(r)==len(b),'inventory')
    return {k:[sum(1 for p in (r.keys()-l.keys()) if scope_class(p)==k),
               sum(1 for p in (l.keys()-r.keys()) if scope_class(p)==k),
               sum(1 for p in l.keys()&r if scope_class(p)==k and l[p]!=r[p])] for k in CATS}
def scan(stock):
    # No substituted list-jobs, spools, roots, expected hash or positive status.
    try:return stock._scheduler_inventory_rows(),None
    except stock.Refused as e:return None,FAIL.get(str(e),'other-refused')
    except FileNotFoundError:return None,'race'
JOB_CLASSES=('guard','docker_scope','session_scope','another_service','another_timer','another_socket','another_scope','another_target','other')
def job_classes(raw):
    lines=raw.decode('ascii').strip().splitlines();need(len(lines)<=256,'inventory')
    count={k:0 for k in JOB_CLASSES}
    if lines==['No jobs running.']:lines=[]
    for line in lines:
        bits=line.strip().split()
        if len(bits)!=4 or not bits[0].isdecimal():tag='other'
        else:
            u=bits[1]
            if u in ('gf3-guard.service','gf3-guard.timer'):tag='guard'
            elif q.match(r'docker-[a-f0-9]{64}\.scope',u):tag='docker_scope'
            elif q.match(r'session-[0-9]+\.scope',u):tag='session_scope'
            else:
                tail=u.rsplit('.',1)[-1];tag='another_'+tail if 'another_'+tail in JOB_CLASSES else 'other'
        count[tag]+=1
    return count
def snapshot(stock):
    reasons=[];a=time.monotonic()
    # Independent adjacent observation only. The scanner still opens its actual separate job snapshot.
    jobs0=job_classes(call(*stock.EMPTY_JOBS))
    for _ in range(12):
        rows,why=scan(stock)
        if rows is not None:return rows,{'wait_ms':int((time.monotonic()-a)*1000),'unavailable':reasons,'adjacent_jobs_before':jobs0,'adjacent_jobs_after':job_classes(call(*stock.EMPTY_JOBS))}
        reasons.append(why)
        if why not in ('jobs','race'):break
        time.sleep(0.25)
    return None,{'wait_ms':int((time.monotonic()-a)*1000),'unavailable':reasons,'adjacent_jobs_before':jobs0,'adjacent_jobs_after':job_classes(call(*stock.EMPTY_JOBS))}
def scope_names():
    return {p.name for p in TR.iterdir() if q.match(r'docker-[a-f0-9]{64}\.scope',p.name)} if TR.is_dir() else set()
def integrity(path,want):
    x=path.lstat();need(stat.S_ISREG(x.st_mode) and not stat.S_IMODE(x.st_mode)&0o222 and x.st_uid==0 and x.st_size==310362112 and path.resolve(strict=True)==path,'unsafe-inputs')
    with path.open('rb') as f:need(hashlib.file_digest(f,'sha256').hexdigest()==want,'unsafe-inputs')
def image(slot,path):
    integrity(path,slot[1]);docker('image','load','--quiet','--input',str(path),limit=240)
    seen=set(docker('image','ls','--all','--quiet','--no-trunc').decode().splitlines())&{'sha256:'+slot[i] for i in (2,3)}
    need(len(seen)==1,'unsafe-inputs');hashed=next(iter(seen));[im]=dec(docker('image','inspect',hashed))
    cfg=im['Config'];need(im['Id']==hashed and im['Os']=='linux' and im['Architecture']=='amd64' and cfg['Labels']['org.opencontainers.image.revision']==slot[0] and cfg['User']=='app' and cfg['Entrypoint']==['dotnet','WebApi.dll'] and not cfg.get('Volumes'),'unsafe-inputs')
    return hashed
def catalog(slot,im,opts):
    before=scope_names()
    # The exact two no-volume --rm catalogue reads from native run #13. No ownership/Deploy admission is called.
    cmd=(*DOCKER,'run','--rm',*opts,'--env','DOTNET_ENVIRONMENT=GfctlEvidenceLab','--env','ASPNETCORE_ENVIRONMENT=GfctlEvidenceLab',im,'--gfctl-v2-inspect-ef')
    seen=set()
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        future=pool.submit(call,*cmd,limit=140)
        while not future.done():
            seen|=scope_names()-before;time.sleep(.02)
        data=dec(future.result())
    need(q.sha(q.canon(data))==slot[4] and len(data['migrations'])==slot[5],'catalog-not-identical')
    return {'count':slot[5],'canonical':slot[4],'new_named_scope_count_observed':len(seen)}
def verify_instance(cid,name,im,tag,state,*,limited=True):
    need(q.match(q.H64,cid),'foreign-instance')
    [v]=dec(docker('container','inspect',cid))
    h=v['HostConfig'];c=v['Config'];s=v['State']
    need(v['Id']==cid and v['Name']=='/'+name and v['Image']==im and c['Labels'].get('gfctl.test-only')==tag and c['Entrypoint']==['/bin/sh'] and c['Cmd']==['-c',IDLE_SCRIPT] and c['User']=='1654:1654' and c['Healthcheck']['Test']==['NONE'] and
         not v.get('Mounts') and not h.get('Binds') and not c.get('Volumes') and h['NetworkMode']=='none' and not h.get('PortBindings') and not h.get('PublishAllPorts') and
         h['ReadonlyRootfs'] is True and h['Privileged'] is False and h['RestartPolicy']['Name']=='no' and h['CapDrop']==['ALL'] and
         h['SecurityOpt']==['no-new-privileges:true'] and (h['Memory']==h['MemorySwap']==1<<30 and h['PidsLimit']==192 if limited else h['Memory']==h['MemorySwap']==0 and h['PidsLimit'] in (None,0)) and s['Status']==state and s['Running']==(state=='running'),'unattested-profile')
    if state=='exited':need(s['ExitCode']==0 and s['Pid']==0 and not s['OOMKilled'] and s['Error']=='','unattested-profile')
    if state=='running':
        # No retry of an actuator: bounded kernel-only observation that this exact PID1 will handle SIGTERM.
        pid=s['Pid'];need(type(pid) is int and pid>1,'unattested-profile')
        for _ in range(25):
            st=dict(l.split(':',1) for l in Path('/proc',str(pid),'status').read_text('ascii').splitlines() if ':' in l)
            if st['NSpid'].split()[-1]=='1' and st['Name'].strip() in ('sh','dash') and int(st['SigCgt'],16)&(1<<14):break
            time.sleep(.02)
        else:raise ValueError('unattested-profile')
    return s
def classify_value(key,value,cid,pid):
    if not value:return 'not-set'
    if key=='Description' and value in {s+cid for s in ('libcontainer container ','docker container ','Docker container ','containerd container ')}:return 'self-description'
    if key in ('PIDs','PIDFDs') and value==str(pid):return 'self-pid'
    if value in ('yes','no','true','false','infinity','system.slice'):return value
    if q.match(r'[0-9]{1,24}',value):return 'number'
    if q.match(r'[0-9]{1,16}(?:[KMGT]|us|ms|s|%)',value):return 'resource-scalar'
    return 'unclassified'
def dep_shape(s):
    if s is None:return {'reported':False,'known':[],'unknown':0}
    names=set(s.split());need(len(names)<=256,'inventory')
    return {'reported':True,'known':sorted(names&SAFE_UNITS),'unknown':len(names-SAFE_UNITS)}
def scope_detail(cid,state):
    pid=state['Pid'];fname='docker-'+cid+'.scope';fp=TR/fname
    cgroup=Path('/proc',str(pid),'cgroup').read_text('ascii').splitlines()
    out={'kernel_scope':any(u.endswith('/'+fname) for u in cgroup),'fragment_owned':False,'manager_fragment':False,'transient':False,'keys':[],'sections':[],'typed_values':{},'dependencies':{},'unknown_keys':0,'dropin_count':0,'outside_dropin_count':0}
    if not fp.exists():return out
    a=fp.lstat();need(stat.S_ISREG(a.st_mode) and a.st_uid==0 and not stat.S_IMODE(a.st_mode)&0o022 and a.st_nlink==1 and a.st_size<=131072 and fp.resolve(strict=True)==fp,'inventory')
    props=call('/usr/bin/systemctl','--system','show',fname,'--all',*('--property='+k for k in ('Transient','FragmentPath','DropInPaths',*DEPS))).decode().splitlines()
    pd=dict(line.split('=',1) for line in props);need({'Transient','FragmentPath','DropInPaths'}<=set(pd)<=set(('Transient','FragmentPath','DropInPaths',*DEPS)),'inventory')
    out['dependencies']={k:dep_shape(pd.get(k)) for k in DEPS}
    pieces=pd['DropInPaths'].split()
    out.update(fragment_owned=True,manager_fragment=pd['FragmentPath']==str(fp),transient=pd['Transient']=='yes',
               dropin_count=len(pieces),outside_dropin_count=sum(Path(z).parent!=TR/(fname+'.d') for z in pieces))
    keys=set();sections=set();values={}
    for line in fp.read_text('utf-8').splitlines():
        if line.startswith('['):sections.add(line if line in ('[Unit]','[Scope]') else '[other]')
        elif line and not line.startswith(('#',';')):
            k,sep,val=line.partition('=');k=k.strip();keys.add(k)
            if k in FILTERS:values.setdefault(k,set()).add(classify_value(k,val.strip(),cid,pid))
    out.update(keys=sorted(keys&FILTERS),sections=sorted(sections),typed_values={k:sorted(vals) for k,vals in values.items()},unknown_keys=len(keys-FILTERS))
    return out
def exercise(req,*,scope_material=False):
    # Separate diagnostic scope; no v1 host, user credentials or live data mounted or used.
    need(os.geteuid()==0 and Path(__file__)==BASE/'hosted_scheduler_probe_guest.py' and q.shape(req,'scope machine uuid boot hostname')
         and req['scope']==SCOPE and q.match(q.UUID,req['uuid']) and q.match(q.UUID,req['boot']) and q.match(q.H32,req['machine']) and
         req['uuid']==q.read(Path('/etc/gf3-qemu-attached'),128).decode().strip()==Path('/sys/class/dmi/id/product_uuid').read_text().strip().lower() and
         req['machine']==Path('/etc/machine-id').read_text().strip() and req['boot']==Path('/proc/sys/kernel/random/boot_id').read_text().strip() and
         req['hostname']==q.query('/usr/bin/hostname') and q.match(r'gf3ev-adoption-[a-f0-9]{8}',req['hostname']) and platform.freedesktop_os_release().get('VERSION_ID')=='26.04' and
         q.query('/usr/bin/systemd-detect-virt','--vm')=='kvm' and not any(os.path.lexists(p) for p in (*q.FORBIDDEN,q.ROOT,q.SLOT,Path('/opt/gf'),Path('/var/lib/gf3-deploy'))) and
         not re.search(rb' - (?:vboxsf|9p|virtiofs|nfs4?|cifs|fuse\.sshfs) ',Path('/proc/self/mountinfo').read_bytes()) and
         all(not q.query('/usr/sbin/ip',fam,'route','show','table','all','default') for fam in ('-4','-6')),'not-attested')
    for p in (q.MEDIA,q.FIRST):
        line=q.query('/usr/bin/findmnt','-n','-T',str(p),'-o','TARGET,FSTYPE,OPTIONS').split()
        need(len(line)==3 and line[:2]==[str(p),'iso9660'] and {'ro','nodev','nosuid','noexec'}<=set(line[2].split(',')),'not-attested')
    stock=load_stock(q.read(BASE/'stock.py',2<<20));opts=options(q.read(BASE/'runtime.py',131072))
    need(not docker('container','ls','--all','--quiet').strip() and not docker('volume','ls','--quiet').strip(),'foreign-instance')
    PROGRESS['phase']='images'
    images=[image(s,p) for s,p in zip(SLOTS,(q.FIRST/'application.oci.tar',q.MEDIA/'second.oci.tar'),strict=True)]
    PROGRESS['phase']='driver'
    drv=docker('info','--format','{{.CgroupDriver}}/{{.CgroupVersion}}').decode().strip()
    need(drv in ('systemd/2','cgroupfs/2','systemd/1','cgroupfs/1'),'inventory')
    PROGRESS['driver']=drv;PROGRESS['phase']='inventory'
    pkg={p:call('/usr/bin/dpkg-query','-W','-f=${Version}',p).decode() for p in ('docker.io','containerd','runc','systemd')}
    need(all(q.match(r'[0-9][0-9A-Za-z.+:~-]{0,80}',v) for v in pkg.values()),'inventory')
    if scope_material:
        import hosted_scheduler_scope_material as details
        return details.run(req,images,opts,drv,pkg)
    result={'scope':SCOPE,'subject':SUBJECT,'stock_sha':CTRL,'kernel':platform.release(),'native_packages':pkg,'cgroup_driver_version':drv,
            'catalogs':[],'states':{},'kernel_scope_witness':{},'two_distinct_containers':False,'job_negative_is_simulated':True,
            'simulated_foreign_job_refused':False,'production_authorized':False,'deployment_or_handoff_qualified':False}
    need(q.match(r'[0-9]+\.[0-9.]+-[0-9]+-[a-z0-9-]{1,24}',result['kernel']),'inventory')
    # Negative only: this separately marked read-only fixture never feeds a successful stock observation.
    try:stock._scheduler_inventory_rows(roots=(),at_spools=(),jobs=('/usr/bin/printf','100 unknown-deferred-test.service start waiting\n'))
    except stock.Refused as err:result['simulated_foreign_job_refused']=FAIL.get(str(err))=='jobs'
    need(result['simulated_foreign_job_refused'],'queue-negative')
    base=None
    def mark(name):
        nonlocal base
        rows,report=snapshot(stock)
        PROGRESS['last_stock_refusals']=report['unavailable']
        if rows is not None:PROGRESS['successful_stock_digests'][name]=stock.digest(rows)
        if rows is not None:
            if name=='before':base=rows
            need(base is not None,'missing-snapshot')
            report.update(actual=statrow(stock,rows),groups=groups(stock,rows),delta=delta(base,rows))
        elif name=='before':raise ValueError('missing-snapshot')
        result['states'][name]=report
    mark('before')
    for s,im in zip(SLOTS,images,strict=True):
        PROGRESS['phase']='catalog'+str(s[-1]);result['catalogs'].append(catalog(s,im,opts));mark('catalog'+str(s[-1]))
    tag='scheduler-observation-'+req['hostname'][-8:];ids=[]
    for num in (0,1):
        name=tag+'-'+str(num);im=images[num]
        PROGRESS['phase']=('created','replacement_started')[num]
        cid=docker('container','create',*opts,'--entrypoint','/bin/sh','--restart','no','--no-healthcheck','--label','gfctl.test-only='+tag,'--name',name,im,'-c',IDLE_SCRIPT).decode().strip()
        ident=lambda state:verify_instance(cid,name,im,tag,state)
        ident('created');need(cid not in ids,'foreign-instance');ids.append(cid)
        if num==0:mark('created')
        PROGRESS['phase']=('started','replacement_started')[num]
        docker('container','start','--',cid);s=ident('running');key=('started','replacement_started')[num];result['kernel_scope_witness'][key]=scope_detail(cid,s);mark(key)
        if not num and 'delta' in result['states'][key]:PROGRESS['first_running']={'scope':result['kernel_scope_witness'][key],'delta':result['states'][key]['delta']}
        if num==0:
            PROGRESS['phase']='stopped'
            docker('container','stop','--signal=SIGTERM','--timeout=-1','--',cid);ident('exited');mark('stopped')
            PROGRESS['phase']='same_id_started'
            docker('container','start','--',cid);s=ident('running');result['kernel_scope_witness']['same_id_started']=scope_detail(cid,s);mark('same_id_started')
        PROGRESS['phase']=('first_removed','all_removed')[num]
        ident('running');docker('container','stop','--signal=SIGTERM','--timeout=-1','--',cid);ident('exited')
        docker('container','rm','--',cid);mark(('first_removed','all_removed')[num])
    result['two_distinct_containers']=len(set(ids))==2
    need(result['two_distinct_containers'] and not docker('container','ls','--all','--quiet').strip() and not docker('volume','ls','--quiet').strip(),'foreign-instance')
    return result
if __name__=='__main__':
    try:print(q.canon(exercise(q.record(sys.stdin.buffer.read(2049)),scope_material=True)).decode(),flush=True)
    except Exception as fault:
        print(q.canon({'probe_stage':str(fault) if str(fault) in REASONS else 'unavailable','progress':PROGRESS,'production_authorized':False}).decode(),flush=True);sys.exit(3)
