"""Read-only measurements on a hard-attested disposable guest; setup creates only an inert Docker resource fixture."""
import hashlib, json, os, platform, re, stat, subprocess, sys
from pathlib import Path
from types import ModuleType

ROOT=Path('/run/gfctl-v1-fixture/qualification')
if __name__=='__main__':
    if Path(__file__)!=ROOT/'hosted_ssh_session_probe_guest.py' or not (sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode):raise SystemExit(4)
    sys.path.insert(0,str(ROOT))
import qualification as q
import hosted_scheduler_probe_guest as g

PRODUCT='3118387c43ea69e5d39e3c5beee9bbd81329d0a4'
STOCK='62d499bd21ff8c757f7979ddf54b08fd1de55a7351c080b22d6e7cc2a1b552da'
SESSION_START='8d45620c1a4348dbb17410da57c60c66'
MODES={'setup','sample','identity','witness','negative','count','closed'}
NEG='gfctl-ssh-probe-pending.service'
def check(ok,why):
    if not ok:raise ValueError(why)
def admit(mode,uuid,machine,boot,name):
    check(mode in MODES and os.geteuid()==0 and q.match(q.UUID,uuid) and q.match(q.UUID,boot) and q.match(q.H32,machine)
        and q.match(r'gf3ev-adoption-[a-f0-9]{8}',name) and uuid==q.read(Path('/etc/gf3-qemu-attached'),128).decode().strip()
        ==Path('/sys/class/dmi/id/product_uuid').read_text().strip().lower() and machine==Path('/etc/machine-id').read_text().strip()
        and boot==Path('/proc/sys/kernel/random/boot_id').read_text().strip() and name==q.query('/usr/bin/hostname')
        and platform.freedesktop_os_release().get('VERSION_ID')=='26.04' and q.query('/usr/bin/systemd-detect-virt','--vm')=='kvm'
        and not any(os.path.lexists(p) for p in (*q.FORBIDDEN,q.ROOT,q.SLOT,Path('/opt/gf'),Path('/var/lib/gf3-deploy')))
        and not re.search(rb' - (?:vboxsf|9p|virtiofs|nfs4?|cifs|fuse\.sshfs) ',Path('/proc/self/mountinfo').read_bytes())
        and all(not q.query('/usr/sbin/ip',fam,'route','show','table','all','default') for fam in ('-4','-6')),'guest-attestation')
    for p in (q.MEDIA,q.FIRST):
        row=q.query('/usr/bin/findmnt','-n','-T',str(p),'-o','TARGET,FSTYPE,OPTIONS').split()
        check(len(row)==3 and row[:2]==[str(p),'iso9660'] and {'ro','nodev','nosuid','noexec'}<=set(row[2].split(',')),'guest-media')
def stock():
    raw=q.read(ROOT/'stock.py',2<<20);check(q.sha(raw)==STOCK,'stock-bytes')
    m=ModuleType('_exact_stock_diagnostic_only');m.__file__=str(ROOT/'stock.py');exec(compile(raw,m.__file__,'exec'),m.__dict__);return m
def identity():
    raw=Path('/proc/self/cgroup').read_text('ascii')
    m=re.fullmatch(r'0::/user\.slice/user-([0-9]+)\.slice/session-([0-9]+)\.scope\n',raw);check(m is not None,'session-cgroup')
    uid,sid=m.groups();pairs=q.query('/usr/bin/loginctl','show-session',sid,'-p','Name','-p','Service','-p','Remote','-p','Scope','-p','User','-p','State').splitlines()
    doc=dict(p.split('=',1) for p in pairs)
    check(doc.get('State') in ('online','active') and doc.get('Scope')=='session-'+sid+'.scope' and doc.get('User')==uid and
          doc.get('Name')=='gfctl-lab' and doc.get('Service')=='sshd' and doc.get('Remote')=='yes','session-owner')
    return q.sha((Path('/proc/sys/kernel/random/boot_id').read_text()+doc['Scope']).encode())
def count_sessions():
    # systemd v259.9 public SD_MESSAGE_SESSION_START. Never persist journal text, user names or identifiers.
    out=q.query('/usr/bin/journalctl','--boot','--quiet','--no-pager','--output=json','--output-fields=MESSAGE_ID,SESSION_ID','MESSAGE_ID='+SESSION_START)
    rows=[json.loads(line) for line in out.splitlines()];this=re.fullmatch(r'0::/user\.slice/user-[0-9]+\.slice/session-([0-9]+)\.scope\n',Path('/proc/self/cgroup').read_text('ascii'))
    check(this is not None and 0<len(rows)<256 and all(r.get('MESSAGE_ID')==SESSION_START for r in rows) and any(r.get('SESSION_ID')==this[1] for r in rows),'session-journal')
    return len(rows)
STAGES={'container-list','volume-list','package-docker','package-systemd','package-ssh','docker-driver','image-load','image-list','image-inspect',
        'container-create','inspect-created','container-start','inspect-running','negative-presence','negative-submit','negative-queue'}
CATEGORIES={'timeout','unavailable','output-limit','template-key','missing-executable','daemon','option','mount','denied','conflict','other'}
class NativeCLI(Exception):
    def __init__(self,stage,rc,category):self.detail={'blocked':'native-cli','stage':stage,'rc':rc,'category':category}
def cli_detail(d):
    return q.shape(d,'blocked stage rc category') and d['blocked']=='native-cli' and type(d['stage']) is str and d['stage'] in STAGES and type(d['category']) is str and d['category'] in CATEGORIES and (
       d['rc'] is None and d['category'] in ('timeout','unavailable') or type(d['rc']) is int and -255<=d['rc']<=255 and (d['rc']!=0 or d['category']=='output-limit') and d['category'] not in ('timeout','unavailable'))
def native(stage,*args,limit=35):
    check(stage in STAGES,'input')
    try:r=subprocess.run(args,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=q.ENV,cwd='/',timeout=limit,check=False)
    except subprocess.TimeoutExpired:raise NativeCLI(stage,None,'timeout') from None
    except OSError:raise NativeCLI(stage,None,'unavailable') from None
    if r.returncode or len(r.stdout)>8<<20 or len(r.stderr)>65536:
        err=r.stderr[:65536].lower();cat='output-limit' if len(r.stdout)>8<<20 or len(r.stderr)>65536 else 'other'
        if cat=='other':
            for key,needles in [('template-key',(b'no entry for key',b'error executing template')),('missing-executable',(b'executable file not found',b'stat /bin/sleep')),
                ('daemon',(b'cannot connect to the docker daemon',b'failed to connect to',b'is the docker daemon running')),('option',(b'unknown flag',b'unknown shorthand flag')),
                ('mount',(b'invalid mount config',)),('denied',(b'permission denied',b'operation not permitted')),('conflict',(b'conflict.',))]:
                if any(v in err for v in needles):cat=key;break
        raise NativeCLI(stage,r.returncode if -255<=r.returncode<=255 else None,cat if -255<=r.returncode<=255 else 'unavailable')
    return r.stdout
def docker(stage,*args,limit=35):return native(stage,*g.DOCKER,*args,limit=limit)
def confirm_inert(raw,cid,im,label,state,expected_env):
    # Raw inspect is read locally for the one authenticated synthetic container only, never persisted/exported.
    # In the exact Moby schema empty Tmpfs is omitted. Positive no-mount, network and privilege proofs remain mandatory.
    try:
        docs=json.loads(raw,object_pairs_hook=g.unique);check(type(docs) is list and len(docs)==1,'inert-config')
        v=docs[0];h=v['HostConfig'];c=v['Config'];s=v['State'];labels=c['Labels'];policy=h['RestartPolicy']
        check(v['Id']==cid and v['Image']==im and v['Name']=='/gf3-gf3-app-1' and c['Entrypoint']==['/bin/sleep'] and c['Cmd']==['600'] and c['User']=='1654:1654'
            and type(expected_env) is list and c['Env']==expected_env and labels.get('gfctl.test-only')==label and labels.get('com.docker.compose.project')=='gf3'
            and labels.get('com.docker.compose.service')=='gf3-app' and c['Healthcheck']['Test']==['NONE'] and c.get('Volumes') in (None,{})
            and v['Mounts']==[] and h['Binds'] in (None,[]) and h.get('Mounts') in (None,[]) and h.get('Tmpfs') in (None,{})
            and h['NetworkMode']=='none' and h['PortBindings'] in (None,{}) and h['PublishAllPorts'] is False
            and h['ReadonlyRootfs'] is True and h['Privileged'] is False and h['CapDrop']==['ALL'] and h['SecurityOpt']==['no-new-privileges:true']
            and policy['Name']=='no' and h['Memory']==h['MemorySwap']==1<<30 and h['PidsLimit']==192
            and s['Status']==state and s['Running'] is (state=='running') and type(s['Pid']) is int and (s['Pid']>1 if state=='running' else s['Pid']==0),'inert-config')
    except (KeyError,TypeError,AttributeError,json.JSONDecodeError):raise ValueError('inert-config') from None
def setup(name):
    check(not docker('container-list','container','ls','--all','--quiet').strip() and not docker('volume-list','volume','ls','--quiet').strip(),'foreign-containers')
    pkg={p:native(stage,'/usr/bin/dpkg-query','-W','-f=${Version}',p).decode() for p,stage in [('docker.io','package-docker'),('systemd','package-systemd'),('openssh-server','package-ssh')]}
    check(pkg['systemd']=='259.9-0ubuntu0.1' and pkg['docker.io']=='29.1.3-0ubuntu4.1' and re.fullmatch(r'1:10\.2p1-[a-zA-Z0-9.~+:-]{1,48}',pkg['openssh-server']) and
          docker('docker-driver','info','--format','{{.CgroupDriver}}/{{.CgroupVersion}}').decode().strip()=='systemd/2' and platform.release()=='7.0.0-48-generic','guest-version')
    # Identical immutable original source/image checks to g.image, but give each native command its own safe failure stage.
    slot=g.SLOTS[0];src=q.FIRST/'application.oci.tar';g.integrity(src,slot[1]);docker('image-load','image','load','--quiet','--input',str(src),limit=240)
    seen=set(docker('image-list','image','ls','--all','--quiet','--no-trunc').decode().splitlines())&{'sha256:'+slot[i] for i in (2,3)}
    check(len(seen)==1,'unsafe-inputs');im=next(iter(seen));[image]=g.dec(docker('image-inspect','image','inspect',im))
    cfg=image['Config'];check(image['Id']==im and image['Os']=='linux' and image['Architecture']=='amd64' and cfg['Labels']['org.opencontainers.image.revision']==slot[0] and
        cfg['User']=='app' and cfg['Entrypoint']==['dotnet','WebApi.dll'] and not cfg.get('Volumes') and type(cfg['Env']) is list and len(cfg['Env'])<=128
        and all(type(e) is str and len(e)<=8192 for e in cfg['Env']),'unsafe-inputs')
    args=iter(g.options(q.read(ROOT/'runtime.py',131072)));opts=[]
    for a in args:
        if a=='--tmpfs':next(args);continue
        opts.append(a)
    label='probe-'+name[-8:]
    cid=docker('container-create','container','create',*opts,'--entrypoint','/bin/sleep','--restart','no','--no-healthcheck','--label','gfctl.test-only='+label,
        '--label','com.docker.compose.project=gf3','--label','com.docker.compose.service=gf3-app','--name','gf3-gf3-app-1',im,'600').decode().strip()
    check(q.match(q.H64,cid),'inert-identity')
    def confirm(state):confirm_inert(docker('inspect-'+state,'container','inspect','--',cid),cid,im,label,state,cfg['Env'])
    confirm('created');docker('container-start','container','start','--',cid);confirm('running')
    return {'inert_no_data':True,'kernel':platform.release(),'packages':pkg}
def sample():
    s=stock()
    check(len([p for p in s.SYSTEM_SLICE.iterdir() if s.DOCKER_GROUP.fullmatch(p.name)])==1,'inert-scope')
    before=s.stamp(s.TRANSIENT.lstat());calls=[]
    def observe(frame,event,arg):
        if event=='call' and frame.f_code is s._quiet_scheduler.__code__:calls.append('quiet')
    # No monkeypatch/mocking or changed comparison. This profiler counts entry to the original stock callable.
    check(sys.getprofile() is None,'unexpected-profile');sys.setprofile(observe)
    try: rows=s._scheduler_inventory_rows()
    except s.Refused:raise ValueError('stock-refused-'+str(min(len(calls),2))) from None
    finally:sys.setprofile(None)
    check(len(calls)==2 and before==s.stamp(s.TRANSIENT.lstat()),'queue-or-stamp')
    return {'sid':identity(),'stamp':q.sha(q.canon(before)),'digest':s.scheduler_profile_digest(rows),'quiet_calls':len(calls)}
def negative():
    s=stock()
    # Deliberately queue only our inert, no-network systemd job; no GF3 controller operation is submitted.
    check(native('negative-presence','/usr/bin/systemctl','show','-p','LoadState','--value',NEG).decode('ascii').strip()=='not-found','negative-preexisting')
    native('negative-submit','/usr/bin/systemd-run','--quiet','--collect','--no-block','--property=Type=oneshot','--property=PrivateNetwork=yes',
        '--property=NoNewPrivileges=yes','--property=ProtectSystem=strict','--unit='+NEG,'/usr/bin/sleep','120')
    lines=native('negative-queue',*s.EMPTY_JOBS).decode('ascii').splitlines()
    check(any(re.fullmatch(r'\s*[0-9]+\s+'+re.escape(NEG)+r'\s+start\s+(running|waiting)\s*',line) for line in lines),'negative-job-unseen')
    try:s._scheduler_inventory_rows()
    except s.Refused as e:
        check(str(e)=='system scheduler transaction active or unknown; no ownership change','wrong-negative')
        return {'observed_job':True,'stock_refused':True}
    raise ValueError('unknown-queued-job-accepted')
def emit(d):print(q.canon(d).decode(),flush=True)
def main():
    check(len(sys.argv)==6,'input');mode,uuid,machine,boot,name=sys.argv[1:];admit(mode,uuid,machine,boot,name)
    if mode=='setup':return setup(name)
    if mode=='sample':return sample()
    if mode=='identity':return {'sid':identity()}
    if mode=='count':return {'starts':count_sessions()}
    if mode=='negative':return negative()
    if mode=='closed':
        line=sys.stdin.buffer.readline(69);check(re.fullmatch(rb'[a-f0-9]{64}\n',line) is not None,'input')
        sid=line.decode().strip()
        # Only the one previously witnessed independent test PTY; no admission/queue is rechecked in this observation.
        ids=q.query('/usr/bin/loginctl','list-sessions','--no-legend','--no-pager').splitlines()
        seen={r.split()[0] for r in ids if r.split() and r.split()[0].isdigit()}
        transient=list(Path('/run/systemd/transient').iterdir());users=Path('/sys/fs/cgroup/user.slice');sl=list(users.glob('user-*.slice'));check(len(transient)<256 and len(sl)<64,'session-count')
        physical=[]
        for u in sl:
            check(not u.is_symlink() and u.is_dir() and re.fullmatch(r'user-[0-9]+\.slice',u.name),'session-count')
            physical.extend(u.glob('session-*.scope'))
        check(len(physical)<128,'session-count')
        for item in [*transient,*physical]:
            m=re.fullmatch(r'session-([0-9]+)\.scope(?:\.d)?',item.name)
            if m:seen.add(m[1])
        check(len(seen)<96,'session-count')
        return {'absent':sid not in {q.sha((Path('/proc/sys/kernel/random/boot_id').read_text()+'session-'+i+'.scope').encode()) for i in seen}}
    if mode=='witness':
        import termios
        check(sys.stdin.isatty() and sys.stdout.isatty() and sys.stderr.isatty(),'not-a-tty')
        attr=termios.tcgetattr(0);attr[3]&=~termios.ECHO;termios.tcsetattr(0,termios.TCSANOW,attr)
        emit({'sid':identity(),'starts':count_sessions()})
        check(sys.stdin.buffer.readline(7)==b'COUNT\n','witness-input');emit({'starts':count_sessions()})
        # Client is deliberately disconnected, not exited with a command. No GF3 work is pending.
        sys.stdin.buffer.readline(2);return {'ended':True}
    raise ValueError('input')
if __name__=='__main__':
    try:emit(main())
    except NativeCLI as e:
        check(cli_detail(e.detail),'invalid-cli-detail');emit(e.detail);sys.exit(3)
    except Exception as e:
        allowed={'guest-attestation','guest-media','stock-bytes','session-cgroup','session-owner','session-journal','foreign-containers','guest-version','inert-identity','inert-config','inert-scope','unexpected-profile','queue-or-stamp','negative-preexisting','negative-job-unseen','wrong-negative','unknown-queued-job-accepted','session-count','not-a-tty','input','stock-refused-0','stock-refused-1','stock-refused-2','unsafe-inputs','native-cli','witness-input'}
        emit({'blocked':str(e) if str(e) in allowed else 'guest-prerequisite'});sys.exit(3)
