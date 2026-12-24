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
def setup(name):
    check(not g.docker('container','ls','--all','--quiet').strip() and not g.docker('volume','ls','--quiet').strip(),'foreign-containers')
    pkg={p:g.call('/usr/bin/dpkg-query','-W','-f=${Version}',p).decode() for p in ('docker.io','systemd','openssh-server')}
    check(pkg['systemd']=='259.9-0ubuntu0.1' and pkg['docker.io']=='29.1.3-0ubuntu4.1' and re.fullmatch(r'1:10\.2p1-[a-zA-Z0-9.~+:-]{1,48}',pkg['openssh-server']) and
          g.docker('info','--format','{{.CgroupDriver}}/{{.CgroupVersion}}').decode().strip()=='systemd/2' and platform.release()=='7.0.0-48-generic','guest-version')
    im=g.image(g.SLOTS[0],q.FIRST/'application.oci.tar')
    args=iter(g.options(q.read(ROOT/'runtime.py',131072)));opts=[]
    for a in args:
        if a=='--tmpfs':next(args);continue
        opts.append(a)
    label='probe-'+name[-8:]
    cid=g.docker('container','create',*opts,'--entrypoint','/bin/sleep','--restart','no','--no-healthcheck','--label','gfctl.test-only='+label,
        '--label','com.docker.compose.project=gf3','--label','com.docker.compose.service=gf3-app','--name','gf3-gf3-app-1',im,'600').decode().strip()
    check(q.match(q.H64,cid),'inert-identity')
    fields=['.Id','.Image','.Config.Entrypoint','.Config.Cmd','.Config.User','.Mounts','.HostConfig.NetworkMode','.HostConfig.ReadonlyRootfs','.HostConfig.Privileged','.HostConfig.CapDrop',
        '.HostConfig.SecurityOpt','.HostConfig.Binds','.HostConfig.Tmpfs','.HostConfig.PortBindings','.HostConfig.RestartPolicy.Name','(index .Config.Labels "gfctl.test-only")','.State.Status']
    fmt='['+','.join('{{json '+v+'}}' for v in fields)+']'
    def confirm(state):
        row=json.loads(g.docker('inspect','--format',fmt,'--',cid))
        check(row[:11]==[cid,im,['/bin/sleep'],['600'],'1654:1654',[],'none',True,False,['ALL'],['no-new-privileges:true']] and
             not any(row[11:14]) and row[14:]==['no',label,state],'inert-config')
    confirm('created');g.docker('container','start','--',cid);confirm('running')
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
    check(q.query('/usr/bin/systemctl','show','-p','LoadState','--value',NEG)=='not-found','negative-preexisting')
    g.call('/usr/bin/systemd-run','--quiet','--collect','--no-block','--property=Type=oneshot','--property=PrivateNetwork=yes',
        '--property=NoNewPrivileges=yes','--property=ProtectSystem=strict','--unit='+NEG,'/usr/bin/sleep','120')
    lines=q.query(*s.EMPTY_JOBS).splitlines()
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
    except Exception as e:
        allowed={'guest-attestation','guest-media','stock-bytes','session-cgroup','session-owner','session-journal','foreign-containers','guest-version','inert-identity','inert-config','inert-scope','unexpected-profile','queue-or-stamp','negative-preexisting','negative-job-unseen','wrong-negative','unknown-queued-job-accepted','session-count','not-a-tty','input','stock-refused-0','stock-refused-1','stock-refused-2','unsafe-inputs','native-cli','witness-input'}
        emit({'blocked':str(e) if str(e) in allowed else 'guest-prerequisite'});sys.exit(3)
