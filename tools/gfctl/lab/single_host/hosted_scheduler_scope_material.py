"""Disposable-guest observation only: attest the actual resource drop-ins; this is not a scheduling exemption."""
import os,re,stat
from pathlib import Path
import hosted_scheduler_probe_guest as g
import qualification as q
KEYS=set(g.FILTERS)|{'IPAccounting','MemoryLimit','MemorySwapMax','MemoryZSwapWriteback','MemoryPressureWatch','MemoryPressureThresholdSec','CPUQuota','CPUQuotaPeriodSec','StartupCPUWeight','TasksMax','DeviceAllow','DevicePolicy','IOWeight','StartupIOWeight','MemoryOOMGroup','ManagedOOMPreference'}
RESNAMES={f'{pref}-{k}.conf' for k in KEYS for pref in ('50','47','45')}
IDENT={'Description','DefaultDependencies','Slice','Delegate','IOAccounting','TasksAccounting','MemoryAccounting'}
TR=g.TR

def safe_value(key,value,cid):
    if key=='Description':
        for p in ('libcontainer container ','docker container ','Docker container ','containerd container '):
            if value==p+cid:return p+'<ID>'
        return 'unclassified'
    if value in ('','no','yes','true','false','system.slice','infinity','auto','strict','closed','max'):return value
    if re.fullmatch(r'[0-9]{1,20}(?:[KMGT]|us|ms|s|%)?',value):return value
    if key=='DeviceAllow' and re.fullmatch(r'(?:/dev/(?:char|block)/[0-9]{1,4}:[0-9]{1,6}|/dev/(?:null|zero|urandom|random|full|tty|ptmx|net/tun)|(?:char|block)-(?:\*|[0-9]{1,4}(?::(?:[0-9]{1,6}|\*))?|pts|pty|tty|mem)) (?:r|w|m|rw|rm|wm|rwm)',value):return value
    return 'unclassified'

def material(raw,cid):
    g.need(len(raw)<=8192 and re.fullmatch(r'[0-9a-f]{64}',cid) is not None,'inventory');text=raw.decode('ascii');lines=[];section='none';valid=0
    for s in text.splitlines():
        if not s or s.startswith(('#',';')):continue
        if s.startswith('['):section=s if s in ('[Unit]','[Scope]') else '[other]';continue
        k,sep,v=s.partition('=');safe=k if k in KEYS and sep else 'other';lines.append([section,safe,safe_value(safe,v,cid) if safe!='other' else 'unclassified'])
        if safe=='Description' and lines[-1][-1].endswith('<ID>'):valid+=1
    g.need(len(lines)<=128,'inventory');return {'bytes':len(raw),'sha256':g.q.sha(raw),'normalized_sha256':g.q.sha(raw.replace(cid.encode(),b'0'*64)) if valid==1 and raw.count(cid.encode())==1 else None,'typed_directives':lines}

def capture(fp,cid):
    a=fp.lstat();g.need(stat.S_ISREG(a.st_mode) and a.st_uid==0 and a.st_nlink==1 and not a.st_mode&0o022 and 0<a.st_size<=8192 and fp.resolve(strict=True)==fp,'inventory')
    fd=os.open(fp,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC)
    with os.fdopen(fd,'rb') as f:
        raw=f.read(8193);b=os.fstat(f.fileno());c=fp.lstat();g.need(all((x.st_dev,x.st_ino,x.st_mode,x.st_size,x.st_mtime_ns,x.st_ctime_ns)==(a.st_dev,a.st_ino,a.st_mode,a.st_size,a.st_mtime_ns,a.st_ctime_ns) for x in (b,c)) and len(raw)==a.st_size,'inventory')
    return {'mode':stat.S_IMODE(a.st_mode),**material(raw,cid)}

def scope_files(cid,s):
    fn='docker-'+cid+'.scope';fp=TR/fn;d=TR/(fn+'.d');std=g.scope_detail(cid,s);g.need(std['kernel_scope'] and std['fragment_owned'] and std['manager_fragment'] and std['transient'] and not std['outside_dropin_count'],'inventory')
    extra=('Id','Names','LoadState','ActiveState','SubState','ControlGroup','Slice','NeedDaemonReload','Transient','FragmentPath','DropInPaths','FailureAction','SuccessAction','StartLimitAction','JobTimeoutAction','StopWhenUnneeded','RefuseManualStop','RefuseManualStart','Delegate','IOAccounting','MemoryAccounting','TasksAccounting','DefaultDependencies','OOMPolicy','UnitFileState','ControlGroupId')
    pd=dict(l.split('=',1) for l in g.call('/usr/bin/systemctl','--system','show',fn,'--all',*('--property='+k for k in extra)).decode().splitlines());g.need(set(pd)<=set(extra),'inventory')
    fixed={'Id':fn,'Names':fn,'ControlGroup':'/system.slice/'+fn,'FragmentPath':str(fp),'Slice':'system.slice'}
    shape={k:pd.get(k)==v for k,v in fixed.items()};shape['kernel_exact']=Path('/proc',str(s['Pid']),'cgroup').read_text('ascii').splitlines()==['0::/system.slice/'+fn]
    tags={'yes','no','loaded','active','running','none','kill','stop','continue','transient','disabled','enabled','static','failed','inactive','exited',''}
    values={k:(pd[k] if pd.get(k) in tags else 'not-reported' if k not in pd else 'unclassified') for k in extra if k not in (*fixed,'DropInPaths','ControlGroupId')}
    files=[];mode=None
    if d.exists():
        info=d.lstat();g.need(stat.S_ISDIR(info.st_mode) and info.st_uid==0 and not info.st_mode&0o022 and d.resolve(strict=True)==d,'inventory');mode=stat.S_IMODE(info.st_mode)
        for f in sorted(d.iterdir()):
            files.append({'file':f.name if f.name in RESNAMES else 'other',**capture(f,cid)})
    expected={str(f) for f in d.iterdir()} if d.exists() else set();g.need(len(files)<=12 and set(pd.get('DropInPaths','').split())==expected,'inventory')
    return {'actual_scope':std,'fixed_manager_identity':shape,'effective_defaults':values,'fragment':capture(fp,cid),'dropin_dir_mode':mode,'own_dropins':files}

def run(req,images,opts,drv,pkg):
    g.need(drv=='systemd/2' and len(set(images))==2,'inventory');out={}
    for limited,im,name in zip((False,True),images,('gf3-gf3-app-1','gf3-nginx-1'),strict=True):
        tag='scheduler-material-'+req['hostname'][-8:];service='nginx' if limited else 'gf3-app';key='test_1GiB_192pids' if limited else 'stock_zero_unspecified_pids'
        cfg=[];it=iter(opts)
        for qopt in it:
            if not limited and qopt in ('--memory','--memory-swap','--pids-limit'):next(it);continue
            cfg.append(qopt)
        cid=g.docker('container','create',*cfg,'--entrypoint','/bin/sh','--restart','no','--no-healthcheck','--label','gfctl.test-only='+tag,'--label','com.docker.compose.project=gf3','--label','com.docker.compose.service='+service,'--label','com.docker.compose.container-number=1','--label','com.docker.compose.oneoff=False','--name',name,im,'-c',g.IDLE_SCRIPT).decode().strip()
        g.verify_instance(cid,name,im,tag,'created',limited=limited);g.docker('container','start','--',cid)
        state=g.verify_instance(cid,name,im,tag,'running',limited=limited);out[key]=scope_files(cid,state)
        g.docker('container','stop','--signal=SIGTERM','--timeout=-1','--',cid);g.verify_instance(cid,name,im,tag,'exited',limited=limited);g.docker('container','rm','--',cid)
    g.need(not g.docker('container','ls','--all','--quiet').strip() and not g.docker('volume','ls','--quiet').strip(),'foreign-instance');return {'kind':'isolated-runtime-resource-files/1','subject':g.SUBJECT,'driver':drv,'packages':pkg,'real_GF3_server':False,'production_authorized':False,'profiles':out}
