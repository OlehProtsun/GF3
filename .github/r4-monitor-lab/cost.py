"""Isolated hosted component cost trial, not native installed release admission.

Real public v2 launcher, signed-in OpenSSH PTYs, core socket policy and Textual.
Only the synthetic SQLite volume is supplied. Missing roles must remain unknown.
No external destinations, no customer content and no app or release control.
"""
import contextlib, fcntl, json, math, os, pwd, grp, pty, re, secrets, socket, sqlite3, struct, subprocess, sys, termios, threading, time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from gfctl.adapters import channel, installed_monitor as mon
from gfctl.core import journal
from gfctl.core.service_jobs import DurableService

SRC=Path('/opt/gfctl-lab/cost.py')
PY='/opt/gfctl-lab/verified/bin/python'
BASE=Path('/var/lib/gfctl-cost-component')
LAB=BASE/'telemetry'
INFO=BASE/'case.json'
CACHE=LAB/'cache.json'
SOCK=Path(channel.SOCKET)
BOOT=Path('/proc/sys/kernel/random/boot_id').read_text().strip()
VIEW='gfctlview'
RUNNER='gfctl-runner'
PORT=22448
MARK=b'Shared measurements /'
WINDOW=900
INTERVAL=1
HZ=os.sysconf('SC_CLK_TCK')
def need(b,reason):
    if not b: raise RuntimeError(reason)
def profile():
    return json.loads(INFO.read_text())
def cache():
    return mon.cached_snapshot(profile(),BOOT,cache=CACHE)
def worker():
    conf=profile()
    journal.initialize(LAB)
    with contextlib.closing(sqlite3.connect(LAB/'SQLite.db')) as db:
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('CREATE TABLE __EFMigrationsHistory(MigrationId TEXT PRIMARY KEY)')
        db.execute("INSERT INTO __EFMigrationsHistory VALUES ('20261221000000_LabTelemetry')")
        db.commit()
        wall=mon.Collector(conf,BOOT,CACHE)
        mount=LAB.stat();file=(LAB/'SQLite.db').stat()
        vol=SimpleNamespace(path=LAB,identity=dict(mount_device=mount.st_dev,mount_inode=mount.st_ino,db_device=file.st_dev,db_inode=file.st_ino))
        with patch.object(mon,'resolve_volume',return_value=vol):
            while True:
                begin=time.monotonic();wall.tick()
                time.sleep(max(.1,begin+mon.PERIOD-time.monotonic()))
def server():
    peer=pwd.getpwnam(VIEW).pw_uid
    allow={peer}
    audit=int(sys.argv[3])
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
                    v=channel.dispatch(engine,frame,uid,allow)
                    channel.send_frame(c,{'code':0,'value':v})
                    data=[pid,time.monotonic(),v['collector_tick'],v['collector_age_s'],v['collector_state']]
                    os.write(audit,(json.dumps(data)+'\n').encode())
        finally:engine.close()
def ids(user):
    u=pwd.getpwnam(user);return u.pw_uid,u.pw_gid
def launch(role,*fds):
    # Explicit, fresh processes with no inherited job or provider credentials.
    uid,gid=ids(RUNNER)
    return subprocess.Popen([PY,'-I','-B',str(SRC),role,*map(str,fds)],user=uid,group=gid,extra_groups=(),pass_fds=fds,
        stdin=subprocess.DEVNULL,env={'PATH':'/usr/bin:/bin','LANG':'C.UTF-8'})
def procstat(pid):
    return Path('/proc',str(pid),'stat').read_text().rsplit(')',1)[1].split()

def readpid(pid):
    row=procstat(pid)
    mem={line.split(':',1)[0]:int(line.split()[1])*1024
         for line in Path('/proc',str(pid),'status').read_text().splitlines()
         if line.startswith(('VmRSS:','VmHWM:'))}
    return sum(map(int,row[11:15])),mem['VmRSS'],mem['VmHWM'],int(row[19])

def hoststats():
    cpu=Path('/proc/stat').read_text().splitlines()[0].split()
    ticks=list(map(int,cpu[1:9]))
    mem={line.split(':',1)[0]:int(line.split()[1])*1024
         for line in Path('/proc/meminfo').read_text().splitlines()
         if line.startswith(('MemTotal:','MemAvailable:'))}
    return sum(ticks)-ticks[3]-ticks[4],sum(ticks),mem['MemTotal']-mem['MemAvailable']

def summary(values,average=None):
    if not values:return {'average':None,'p95':None,'max':None}
    ordered=sorted(values)
    return {'average':round(sum(values)/len(values) if average is None else average,6),
            'p95':round(ordered[math.ceil(.95*len(ordered))-1],6),'max':round(ordered[-1],6)}

def ssh_port(pid):
    sockets={os.readlink(fd) for fd in Path('/proc',str(pid),'fd').iterdir()}
    for row in Path('/proc/net/tcp').read_text().splitlines()[1:]:
        fields=row.split()
        if fields[2]==f'0100007F:{PORT:04X}' and fields[3]=='01' and f'socket:[{fields[9]}]' in sockets:
            return int(fields[1].split(':')[1],16)
    raise RuntimeError('SSH client has no exact loopback TCP endpoint')

def add_counters(run,session,port):
    for label,source,dest in (('c2s',port,PORT),('s2c',PORT,port)):
        run('/usr/sbin/iptables','-w','-A','OUTPUT','-o','lo','-p','tcp',
            '-s','127.0.0.1','-d','127.0.0.1','--sport',str(source),'--dport',str(dest),
            '-m','comment','--comment',f'gfctl-{session}-{label}')

def traffic():
    rules=subprocess.check_output(['/usr/sbin/iptables','-w','-xnvL','OUTPUT'],text=True,timeout=4)
    return {match.group(1):int(line.split()[1]) for line in rules.splitlines()
            if (match:=re.search(r'/\* gfctl-(\d+-[cs]2[cs]) \*/',line))}

def history():
    # Include the sealed head and every SQLite sidecar, but keep the fixture DB and runtime cache separate.
    files={'journal':{},'fixture_database':{},'snapshot_cache':{}}
    for path in LAB.iterdir():
        name=path.name
        if name in (journal.DB,'journal-head.json') or name.startswith(journal.DB+'-'):
            group='journal'
        elif name=='SQLite.db' or name.startswith('SQLite.db-'):
            group='fixture_database'
        elif path==CACHE:
            group='snapshot_cache'
        else:
            continue
        files[group][name]=path.stat().st_size
    return files

def descendants(parent):
    tree={}
    for path in Path('/proc').iterdir():
        if path.name.isdecimal():
            with contextlib.suppress(ProcessLookupError,FileNotFoundError):
                tree.setdefault(int(procstat(path.name)[1]),[]).append(int(path.name))
    result=set()
    queue=[parent]
    while queue:
        children=tree.get(queue.pop(),[])
        result.update(children)
        queue.extend(children)
    return result

def differences(values):
    return [b-a for a,b in zip(values,values[1:])]

def measure(n,pids,running,sessions,audit,tick):
    history_start=history()
    history_peak={key:sum(files.values()) for key,files in history_start.items()}
    before=traffic()
    expected={f'{i}-{direction}' for i in range(1,n+1) for direction in ('c2s','s2c')}
    need(before.keys()==expected,'missing or unexpected exact SSH accounting rule')
    start=time.monotonic()
    previous=start
    process_start={key:readpid(pid) for key,pid in pids.items()}
    old=process_start
    host_start=host_old=hoststats()
    host_cpu=[];intervals=[];host_memory=host_start[2]
    process_cpu={key:[] for key in pids}
    peak_rss={key:sample[1] for key,sample in old.items()}
    first=tick()
    last=first
    collector_ages=[]
    collector_updates=[first['mono_ns']]
    missed_ticks=0
    deadline=start+WINDOW
    while previous<deadline:
        target=min(start+(len(intervals)+1)*INTERVAL,deadline)
        time.sleep(max(0,target-time.monotonic()))
        now=time.monotonic()
        delta=now-previous
        need(delta>0,'nonpositive sample interval')
        need(ssh_count()==n and all(p.poll() is None for p in running)
             and all(s['p'].poll() is None for s in sessions),'lost worker or viewer')
        if n==0:
            need(not descendants(running[-1].pid),'SSH child in zero-viewer profile')
        current={key:readpid(pid) for key,pid in pids.items()}
        for key,row in current.items():
            need(row[3]==old[key][3],'replaced process')
            process_cpu[key].append(100*(row[0]-old[key][0])/(HZ*delta))
            peak_rss[key]=max(peak_rss[key],row[1])
        host=hoststats()
        host_cpu.append(100*(host[0]-host_old[0])/(host[1]-host_old[1]))
        host_memory=max(host_memory,host[2])
        published=tick()
        collector_ages.append(max(0,time.monotonic()-published['mono_ns']/1e9))
        if published['tick']!=last['tick']:
            missed_ticks+=max(0,published['tick']-last['tick']-1)
            collector_updates.append(published['mono_ns'])
            last=published
        files=history()
        for key,group in files.items():
            history_peak[key]=max(history_peak[key],sum(group.values()))
        intervals.append(delta)
        old,host_old,previous=current,host,now
    after=traffic()
    need(after.keys()==expected,'SSH accounting rules changed')
    elapsed=previous-start
    need(last['tick']>first['tick'] and last['signals']['cpu_percent']['quality']=='fresh'
         and last['signals']['db_connectivity']['quality']=='fresh','stalled collector or unavailable CPU/SQLite samples')
    need(last['signals']['private_health']['value'] is None,'unavailable role reported health')
    need({event[0] for event in audit}=={s['pid'] for s in sessions},'unexpected snapshot request peer')
    clients=[]
    whole_process_cpu={key:100*(row[0]-process_start[key][0])/(HZ*elapsed) for key,row in old.items()}
    for i,session in enumerate(sessions,1):
        readings=[event for event in audit if event[0]==session['pid'] and start<=event[1]<=previous]
        need(len(readings)>=2,'no evidence of viewer refresh')
        times=[r[1] for r in readings]
        ticks=[r[2] for r in readings if r[2] is not None]
        c2s=after[f'{i}-c2s']-before[f'{i}-c2s']
        s2c=after[f'{i}-s2c']-before[f'{i}-s2c']
        need(c2s>0 and s2c>0,'no bidirectional SSH traffic')
        rate=(c2s+s2c)/elapsed
        clients.append({'viewer':f'tui_{i}','ssh_bytes':{'client_to_server':c2s,'server_to_client':s2c},
                        'ssh_bytes_per_second':round(rate,3),'snapshot_reads':len(readings),
                        'snapshot_age_s':summary([r[3] for r in readings if r[3] is not None]),
                        'read_interval_s':summary(differences(times)),
                        'boundary_gap_s':round(max(times[0]-start,previous-times[-1]),6),
                        'non_live_responses':sum(r[4]!='live' for r in readings),
                        'coalesced_snapshot_generations':sum(max(0,gap-1) for gap in differences(ticks)),
                        'within_targets':{'tui_cpu':whole_process_cpu[f'tui_{i}']<2,
                                          'tui_sampled_rss':peak_rss[f'tui_{i}']<=96*1024**2,
                                          'ssh_traffic':rate<=10*1024}})
    return {'ssh_viewers':n,'elapsed_s':round(elapsed,6),'samples':len(intervals),'sample_target_s':INTERVAL,
            'sample_interval_s':summary(intervals),'cpu_jiffies_per_second':HZ,'logical_cpus':os.cpu_count(),
            'host':{'cpu_percent_aggregate':summary(host_cpu,100*(host_old[0]-host_start[0])/(host_old[1]-host_start[1])),
                    'peak_sampled_used_memory_bytes':host_memory},
            'processes':{key:{'cpu_percent_one_core':summary(process_cpu[key],whole_process_cpu[key]),
                              'peak_sampled_rss_bytes':peak_rss[key],'lifetime_peak_rss_bytes':old[key][2]} for key in pids},
            'clients':clients,'collector_ticks':last['tick']-first['tick'],
            'collector_sampled_age_s':summary(collector_ages),
            'collector_observed_update_interval_s':summary([d/1e9 for d in differences(collector_updates)]),
            'collector_generations_not_seen_by_sampler':missed_ticks,
            'lost_source_events':None,'confirmed_monitor_terminals':n,
            'history':{'initial_file_bytes':history_start,'final_file_bytes':history(),
                       'peak_sampled_group_bytes':history_peak,'persistent_monitor_history_bytes':None,
                       'journal_within_32_mib':history_peak['journal']<=32*1024**2},
            'signal_quality_at_end':{k:v['quality'] for k,v in last['signals'].items()}}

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
    need(os.geteuid()==0 and os.getpid()==1,'disposable root PID namespace driver required')
    need(len(sys.argv)==3 and sys.argv[1]=='trial' and sys.argv[2] in {'0','1','3'}
         and re.fullmatch('[a-f0-9]{40}',os.environ.get('LAB_SHA','')) is not None,'invalid launch')
    need([v.split(':')[0].strip() for v in Path('/proc/net/dev').read_text().splitlines()[2:]]==['lo'],'network namespace is not sealed')
    need(any(fields[4]=='/run' and ' - tmpfs ' in line for line in Path('/proc/self/mountinfo').read_text().splitlines()
             if len(fields:=line.split())>5),'private runtime mount required')
    need(not SOCK.exists() and not SOCK.is_symlink() and not BASE.exists() and not BASE.is_symlink(),'existing lab inputs')
def driver():
    cold_guard()
    n=int(sys.argv[2])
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
    def tick():return json.loads(CACHE.read_text())
    running=[];sessions=[];audit=[]
    audit_read,audit_write=os.pipe()
    def drain_audit():
        with os.fdopen(audit_read,'rb') as stream:
            for line in stream:audit.append(json.loads(line))
    audit_thread=threading.Thread(target=drain_audit,daemon=True)
    audit_thread.start()
    try:
        # Pass only the root-created listener, regardless of descriptor allocation.
        listener=socket.socket(socket.AF_UNIX)
        listener.bind(str(SOCK));os.chown(SOCK,0,gid_ops);os.chmod(SOCK,0o660);listener.listen(5)
        service=launch('server',listener.fileno(),audit_write);running.append(service);listener.close()
        writer=launch('writer');running.append(writer)
        daemon=subprocess.Popen(['/usr/sbin/sshd','-D','-e','-f',str(config)],stdin=subprocess.DEVNULL);running.append(daemon)
        wait_for(lambda:tick()['tick']>=3,'fresh shared cache',running)
        def new_session():
            old={event[0] for event in audit}; k=len(sessions)+1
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
            pid=wait_for(lambda:next((e[0] for e in audit if e[0] not in old),0),'new authenticated TUI peer',running+[shell])
            cmd=Path('/proc',str(pid),'cmdline').read_bytes().split(b'\0')
            need(cmd[:7]==[PY.encode(),b'-I',b'-B',b'-m',b'gfctl',b'--service',b'dashboard'],'wrong active program')
            wait_for(lambda:b'Dashboard' in out,'initial dashboard',running+[shell]);os.write(master,b'm')
            def marker():
                data=re.sub(rb'\x1b\[[0-?]*[ -/]*[@-~]',b'',bytes(out))
                return MARK in data
            wait_for(marker,'visible M / shared measurements',running+[shell])
            row['pid']=pid;row['proof']=witness.witness(pid,'fresh',{str(vp):['view']})
            add_counters(run,k,ssh_port(shell.pid))
        # Stabilize background collection before the common measurement window.
        for _ in range(n):new_session()
        wait_for(lambda:tick()['tick']>=10,'collector warm-up',running,seconds=25)
        need(ssh_count()==n and len({s['proof'][2] for s in sessions})==n,'wrong number of independent SSH terminals')
        pids={'collector':writer.pid,'snapshot_service':service.pid,'sshd_listener':daemon.pid,'measurement_driver':os.getpid()}
        for i,s in enumerate(sessions,1):
            pids[f'tui_{i}']=s['pid']
            pids[f'ssh_client_{i}']=s['p'].pid
        ssh_subtree=descendants(daemon.pid)
        for i,pid in enumerate(sorted(ssh_subtree-set(pids.values())),1):pids[f'sshd_descendant_{i}']=pid
        result=measure(n,pids,running,sessions,audit,tick)
        need(all(s['proof']==witness.witness(s['pid'],'fresh',{str(vp):['view']}) for s in sessions),'different SSH foreground viewer at end of window')
        for s in sessions:os.write(s['fd'],b'q')
        for s in sessions:need(s['p'].wait(timeout=8)==0,'SSH terminal did not exit cleanly')
        last_tick=tick()['tick']
        wait_for(lambda:tick()['tick']>=last_tick+2,'collector continues after exit',running)
        survivors=descendants(daemon.pid)
        result['post_exit']={'ssh_sockets':ssh_count(),'sshd_descendants':len(survivors),
                             'remaining_viewer_pids':sum(Path('/proc',str(s['pid'])).exists() for s in sessions),
                             'remaining_ssh_client_pids':sum(Path('/proc',str(s['p'].pid)).exists() for s in sessions),
                             'collector_alive':writer.poll() is None,'collector_tick_delta':tick()['tick']-last_tick}
        need(not any(result['post_exit'][key] for key in ('ssh_sockets','sshd_descendants','remaining_viewer_pids','remaining_ssh_client_pids')),
             'SSH or viewer process left after clean exit')
        receipt={'evidence':'r4-hosted-monitor-component/3','source_sha':os.environ['LAB_SHA'],
            'entry':'/usr/local/bin/gfctl-v2 dashboard → M', 'rows':[result],
            'scope':'Fresh hosted Ubuntu job per profile; sealed PID, network and mount namespaces, loopback-only SSH, synthetic SQLite WAL; collectors execute with unprovided deployed sources reported unknown.',
            'active_log_stream':{'status':'BLOCKED','reason':'Installed Logs exposes durable operation checkpoints. The installed read-only channel has no container log stream.'},
            'accuracy':{
                'cpu':'Linux cumulative jiffies. Process CPU includes reaped children, normalized to one logical CPU. Host busy CPU excludes idle and iowait and is normalized to aggregate capacity. Average uses whole-window deltas. Percentiles use nearest-rank interval samples.',
                'memory':'RSS is sampled kernel VmRSS and may miss subinterval peaks. VmHWM covers process lifetime including warm-up. RSS is non-additive. Host used memory is MemTotal minus MemAvailable.',
                'ssh_bytes':'Dedicated netfilter OUTPUT counters, matched on both IPv4 loopback endpoints and exact TCP ports. Count each direction once in kernel skb bytes at the IP hook, including observed headers, ACKs and retransmissions. Windows exclude SSH setup and exit. Loopback offload means this is neither a physical wire count nor application payload.',
                'history':'Sampled logical file sizes. Durable operation history includes journal DB, head and any sidecars. No persisted monitor timeline exists in this path. Shared snapshot cache and fixture SQLite are measured separately.',
                'lag':'Collector age sampled from published monotonic time. Per-viewer age and request cadence measured at successful service response, excluding client rendering and display. Skipped snapshot generations reflect polling coalescing, not lost source events.',
                'host':'Independent VMs use the same runner image and synthetic fixture with no added work. Ambient hosted-runner activity may differ; each host result includes the whole guest, including harness overhead.'}}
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
        os.close(audit_write)
        audit_thread.join(timeout=2)
if __name__=='__main__':
    os.umask(0o077)
    if len(sys.argv)==4 and sys.argv[1]=='server' and all(v.isdecimal() and int(v)>=3 for v in sys.argv[2:]):server()
    elif sys.argv[1:]==['writer']:worker()
    else:driver()
