"""Isolated hosted component cost trial, not native installed release admission.

Real public v2 launcher, signed-in OpenSSH PTYs, core socket policy and Textual.
Only the synthetic SQLite volume is supplied. Missing roles must remain unknown.
No external destinations, no customer content and no app or release control.
"""
import contextlib, fcntl, hashlib, json, os, pwd, grp, pty, re, secrets, socket, sqlite3, struct, subprocess, sys, termios, threading, time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from gfctl.adapters import channel, installed_monitor as mon
from gfctl.core.lab import Blocked, atomic_json
from gfctl.core.service_jobs import DurableService

SRC=Path('/opt/gfctl-lab/cost.py')
PY='/opt/gfctl-lab/verified/bin/python'
BASE=Path('/var/lib/gfctl-cost-component')
LAB=BASE/'telemetry'
INFO=BASE/'case.json'
CACHE=LAB/'cache.json'
OBS=LAB/'observations.json'
SOCK=Path(channel.SOCKET)
BOOT=Path('/proc/sys/kernel/random/boot_id').read_text().strip()
VIEW='gfctlview'
RUNNER='gfctl-runner'
PORT=22448
MARK=b'Shared measurements /'
def need(b,reason):
    if not b: raise RuntimeError(reason)
def profile():
    return json.loads(INFO.read_text())
def cache():
    return mon.cached_snapshot(profile(),BOOT,cache=CACHE)
def no_source(*a,**kw):
    raise Blocked('role not enrolled in component lab')
def worker():
    conf=profile()
    with contextlib.closing(sqlite3.connect(LAB/'SQLite.db')) as db:
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('CREATE TABLE __EFMigrationsHistory(MigrationId TEXT PRIMARY KEY)')
        db.execute("INSERT INTO __EFMigrationsHistory VALUES ('20261221000000_LabTelemetry')")
        db.commit()
        wall=mon.Collector(conf,BOOT,CACHE)
        mount=LAB.stat();file=(LAB/'SQLite.db').stat()
        vol=SimpleNamespace(path=LAB,identity=dict(mount_device=mount.st_dev,mount_inode=mount.st_ino,db_device=file.st_dev,db_inode=file.st_ino))
        with contextlib.ExitStack() as stack:
            stack.enter_context(patch.object(mon,'resolve_volume',return_value=vol))
            for fn in ('app_signals','proxy_signals','system_signals','automatic_backup_signals','kernel_signals','reboot_signals','cert_signals','backups'):
                stack.enter_context(patch.object(mon,fn,no_source))
            while True:
                begin=time.monotonic();wall.tick()
                time.sleep(max(.1,begin+mon.PERIOD-time.monotonic()))
def server():
    peer=pwd.getpwnam(VIEW).pw_uid
    allow={peer}; pids={}
    # Socket is root-created by the parent, with exactly the installed socket permissions.
    with socket.socket(fileno=int(sys.argv[2])) as listener:
        need(listener.getsockname()==str(SOCK),'wrong socket')
        engine=DurableService(LAB,factory=None,identity=None,boot_id=BOOT,authorize=lambda uid,role: uid==peer and role=='view',snapshot=cache)
        try:
            while True:
                c,_=listener.accept()
                with c:
                    c.settimeout(4)
                    pid,uid,gid=struct.unpack('3i',c.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
                    frame=channel.read_frame(c)
                    need(uid==peer and frame.get('verb')=='snapshot','unexpected peer or non-observation request')
                    v=channel.dispatch(engine,frame,uid,allow); c_tick=v['collector_tick']
                    old=pids.get(str(pid),{'calls':0}); pids[str(pid)]={'calls':old['calls']+1,'tick':c_tick}
                    atomic_json(OBS,pids);channel.send_frame(c,{'code':0,'value':v})
        finally:engine.close()
def ids(user):
    u=pwd.getpwnam(user);return u.pw_uid,u.pw_gid
def launch(role,*fds):
    # Explicit, fresh processes with no inherited job or provider credentials.
    uid,gid=ids(RUNNER)
    return subprocess.Popen([PY,'-I','-B',str(SRC),role,*map(str,fds)],user=uid,group=gid,extra_groups=(),pass_fds=fds,
        stdin=subprocess.DEVNULL,env={'PATH':'/usr/bin:/bin','LANG':'C.UTF-8'})
def readpid(pid):
    r=(Path('/proc',str(pid),'stat')).read_text().rsplit(')',1)[1].split()
    rss=int(next(l.split()[1] for l in Path('/proc',str(pid),'status').read_text().splitlines() if l.startswith('VmRSS:')))*1024
    return sum(int(i) for i in r[11:15]),rss,int(r[19])
def net():
    a=next(l for l in Path('/proc/net/dev').read_text().splitlines() if l.split(':',1)[0].strip()=='lo').split(':',1)[1].split()
    return int(a[0]),int(a[8])
def ssh_count():
    return sum(1 for line in Path('/proc/net/tcp').read_text().splitlines()[1:] if line.split()[3]=='01' and line.split()[1].endswith(':'+format(PORT,'04X')))
def wait_for(f,desc,workers=(),seconds=12):
    until=time.monotonic()+seconds
    while time.monotonic()<until:
        if any(p.poll() is not None for p in workers):raise RuntimeError('worker exited during '+desc)
        try:
            v=f()
            if v:return v
        except (FileNotFoundError,KeyError,ValueError):pass
        time.sleep(.1)
    raise RuntimeError('no evidence: '+desc)
def cold_guard():
    need(os.geteuid()==0,'disposable root driver required')
    need(sys.argv[1:] == ['trial'] and re.fullmatch('[a-f0-9]{40}',os.environ.get('LAB_SHA','')) is not None,'invalid launch')
    need([v.split(':')[0].strip() for v in Path('/proc/net/dev').read_text().splitlines()[2:]]==['lo'],'network namespace is not sealed')
    need(not SOCK.exists() and not SOCK.is_symlink() and not BASE.exists() and not BASE.is_symlink(),'existing lab inputs')
def driver():
    cold_guard()
    import importlib.util
    spec=importlib.util.spec_from_file_location('r4_monitor_viewer','/opt/gfctl-lab/monitor_viewer.py')
    witness=importlib.util.module_from_spec(spec);spec.loader.exec_module(witness)
    uid,gid=ids(RUNNER); gid_ops=grp.getgrnam('gfctl-operators').gr_gid
    BASE.mkdir(mode=0o755);BASE.chmod(0o755); LAB.mkdir(mode=0o700);os.chown(LAB,uid,gid)
    INFO.write_text(json.dumps({'root':str(LAB),'host_id':'lab-a','instance':secrets.token_hex(16),'machine_id':secrets.token_hex(16),'run_id':secrets.token_hex(16)}));INFO.chmod(0o644)
    host=BASE/'host';viewer=BASE/'viewer';known=BASE/'known_hosts'
    def run(*cmd):subprocess.run(cmd,check=True,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL)
    for k in (host,viewer):run('/usr/bin/ssh-keygen','-q','-t','ed25519','-N','','-f',str(k))
    home=Path(pwd.getpwnam(VIEW).pw_dir); pubdir=home/'.ssh';pubdir.mkdir(mode=0o700);vp,vg=ids(VIEW);os.chown(pubdir,vp,vg)
    auth=pubdir/'authorized_keys';auth.write_bytes(viewer.with_suffix('.pub').read_bytes());auth.chmod(0o600);os.chown(auth,vp,vg)
    known.write_text('gf3-private-cost '+' '.join(host.with_suffix('.pub').read_text().split()[:2])+'\n');known.chmod(0o600)
    config=BASE/'sshd_config'
    config.write_text('''ListenAddress 127.0.0.1
Port 22448
HostKey /var/lib/gfctl-cost-component/host
PidFile /var/lib/gfctl-cost-component/sshd.pid
PasswordAuthentication no
KbdInteractiveAuthentication no
AuthenticationMethods publickey
UsePAM no
PermitRootLogin no
AllowUsers gfctlview
DisableForwarding yes
X11Forwarding no
PermitTunnel no
PermitUserEnvironment no
PermitUserRC no
PermitTTY yes
StrictModes yes
ForceCommand /usr/local/bin/gfctl-v2 dashboard
LogLevel ERROR
''')
    run('/usr/sbin/sshd','-t','-f',str(config))
    def rows():return json.loads(OBS.read_text()) if OBS.exists() else {}
    def tick():return json.loads(CACHE.read_text())
    running=[];sessions=[]
    try:
        # Pass only the root-created listener, regardless of descriptor allocation.
        listener=socket.socket(socket.AF_UNIX)
        listener.bind(str(SOCK));os.chown(SOCK,0,gid_ops);os.chmod(SOCK,0o660);listener.listen(5)
        service=launch('server',listener.fileno());running.append(service);listener.close()
        writer=launch('writer');running.append(writer)
        daemon=subprocess.Popen(['/usr/sbin/sshd','-D','-e','-f',str(config)],stdin=subprocess.DEVNULL);running.append(daemon)
        wait_for(lambda:tick()['tick']>=3,'fresh shared cache',running)
        def new_session():
            old=set(rows()); k=len(sessions)+1
            master,slave=pty.openpty()
            fcntl.ioctl(slave,termios.TIOCSWINSZ,struct.pack('HHHH',38,128,0,0))
            shell=subprocess.Popen(['/usr/bin/ssh','-tt','-F','/dev/null','-p',str(PORT),'-i',str(viewer),'-o','BatchMode=yes',
                '-o','IdentitiesOnly=yes','-o','IdentityAgent=none','-o','StrictHostKeyChecking=yes','-o','ConnectTimeout=5',
                '-o','HostKeyAlias=gf3-private-cost','-o','UserKnownHostsFile='+str(known),'-o','GlobalKnownHostsFile=/dev/null',VIEW+'@127.0.0.1','dashboard'],
                stdin=slave,stdout=slave,env={'TERM':'xterm-256color','PATH':'/usr/bin:/bin','LANG':'C.UTF-8'})
            os.close(slave);out=bytearray();row={'p':shell,'fd':master,'output':out};sessions.append(row)
            def drain():
                try:
                    while data:=os.read(master,65536):
                        out.extend(data)
                        if len(out)>524288:del out[:-262144]
                except OSError:pass
            threading.Thread(target=drain,daemon=True).start()
            pid=int(wait_for(lambda:next((p for p,v in rows().items() if p not in old and v['calls']>=1),0),'new authenticated TUI peer',running+[shell]))
            cmd=Path('/proc',str(pid),'cmdline').read_bytes().split(b'\0')
            need(cmd[:7]==[PY.encode(),b'-I',b'-B',b'-m',b'gfctl',b'--service',b'dashboard'],'wrong active program')
            wait_for(lambda:b'Dashboard' in out,'initial dashboard',running+[shell]);os.write(master,b'm')
            def marker():
                data=re.sub(rb'\x1b\[[0-?]*[ -/]*[@-~]',b'',bytes(out))
                return MARK in data
            wait_for(marker,'visible M / shared measurements',running+[shell])
            row['pid']=pid;row['proof']=witness.witness(pid,'fresh',{str(vp):['view']})
        results=[]
        for n in (0,1,3):
            while len(sessions)<n:new_session()
            need(ssh_count()==n,'SSH count before window')
            need(len({s['proof'][2] for s in sessions})==n,'duplicate terminal')
            start_rows=rows();first=tick();before=net()
            pids={'collector':writer.pid,'snapshot_service':service.pid}
            pids.update({'tui_'+str(i+1):p['pid'] for i,p in enumerate(sessions)})
            initial={k:readpid(p) for k,p in pids.items()}; peak={k:v[1] for k,v in initial.items()}
            t=time.monotonic();samples=0
            while time.monotonic()-t<16:
                need(ssh_count()==n and all(p.poll() is None for p in running) and all(s['p'].poll() is None for s in sessions),'lost worker or viewer')
                for k,p in pids.items():
                    cpu,rss,ident=readpid(p);need(ident==initial[k][2],'replaced process');peak[k]=max(peak[k],rss)
                samples+=1;time.sleep(.4)
            end=time.monotonic();after=net();last=tick();end_rows=rows();elapsed=end-t
            need(ssh_count()==n and last['tick']-first['tick']>=6,'stalled shared collector')
            need(all(s['proof']==witness.witness(s['pid'],'fresh',{str(vp):['view']}) for s in sessions),'different SSH foreground viewer at end of window')
            need(last['signals']['cpu_percent']['quality']=='fresh' and last['signals']['db_connectivity']['quality']=='fresh','CPU or synthetic DB unknown')
            need(last['signals']['private_health']['value'] is None,'unavailable role reported health')
            stats={k:{'cpu_percent_one_core':round(100*(readpid(p)[0]-initial[k][0])/os.sysconf('SC_CLK_TCK')/elapsed,3),
                      'peak_rss_bytes':peak[k]} for k,p in pids.items()}
            calls=[end_rows[str(s['pid'])]['calls']-start_rows[str(s['pid'])]['calls'] for s in sessions]
            need(all(v>=2 for v in calls) and len(end_rows)==n,'unrefreshed or unexpected peer')
            results.append({'ssh_viewers':n,'elapsed_s':round(elapsed,3),'samples':samples,'processes':stats,'collector_ticks':last['tick']-first['tick'],
               'socket_reads_per_tui':calls,'confirmed_monitor_terminals':n,'kernel_ssh_foreground_viewers_bound':n,
               'loopback_rx_bytes':after[0]-before[0],'loopback_tx_bytes':after[1]-before[1]})
        receipt={'evidence':'r4-hosted-monitor-component/2','source_sha':os.environ['LAB_SHA'],'entry':'/usr/local/bin/gfctl-v2 dashboard; M',
            'hostname_contacted':'127.0.0.1 in sealed network namespace','platform':'disposable hosted Ubuntu component, NOT enrolled target VM',
            'store':'synthetic SQLite WAL, three stable sampling windows; absent roles unknown','rows':results,
            'limits':'CPU per process per core; RSS sampled and non-additive. Loopback RX and TX each include both directions and protocol overhead. Not per-direction application payload, a production load claim, a real GF3 container, or side-by-side enrollment proof.'}
        print(json.dumps(receipt,sort_keys=True),flush=True)
    finally:
        for s in sessions:
            with contextlib.suppress(OSError):os.write(s['fd'],b'q')
        for s in sessions:
            try:s['p'].wait(timeout=3)
            except subprocess.TimeoutExpired:s['p'].terminate();s['p'].wait(timeout=5)
            os.close(s['fd'])
        for p in reversed(running):p.terminate()
        for p in running:
            try:p.wait(timeout=4)
            except subprocess.TimeoutExpired:p.kill();p.wait(timeout=4)
if __name__=='__main__':
    os.umask(0o077)
    if len(sys.argv)==3 and sys.argv[1]=='server' and sys.argv[2].isdecimal() and int(sys.argv[2])>=3:server()
    elif sys.argv[1:]==['writer']:worker()
    else:driver()
