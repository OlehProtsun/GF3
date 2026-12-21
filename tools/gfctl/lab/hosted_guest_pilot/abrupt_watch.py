"""Independent nested-VM carrier-loss witness. Target is a fixed read-only GF3 watch on the sole private NIC."""
import json,os,re,select,shlex,socket,stat,subprocess,time
from pathlib import Path

def need(ok,why):
    if not ok: raise RuntimeError(why)
def conn(line):
    v=line.split()
    need(len(v)==5 and v[0]=='CONN' and v[1]=='192.0.2.2' and v[2].isdigit() and 0<int(v[2])<65536 and v[3:]==['192.0.2.15','22'],'unrecognized authenticated GF3 test connection')
    return v[1:]
def banner(port):
    try:
        with socket.create_connection(('127.0.0.1',port),timeout=2) as s:
            s.settimeout(2.5)
            return s.recv(120).startswith(b'SSH-2.0-OpenSSH')
    except OSError:return False
def first_lines(p):
    data=b'';end=time.monotonic()+70
    while data.count(b'\n')<2:
        ready,_,_=select.select([p.stdout],[],[],max(0,end-time.monotonic()))
        need(ready and len(data)<16000,'no bounded durable acceptance at first SSH')
        b=os.read(p.stdout.fileno(),min(4096,16000-len(data)))
        need(b,'SSH ended before durable acceptance');data+=b
    parts=data.decode('utf-8').splitlines();need(len(parts)==2,'unexpected acceptance response')
    return conn(parts[0]),json.loads(parts[1])
SINGLE="""import json,os,runpy,sys,time
run,rid,expected_boot=sys.argv[1:]
p=runpy.run_path('/mnt/gfctl-offline/qualify_installed_watch.py')
p['proof'](run);p['valid_id'](rid)
assert open('/proc/sys/kernel/random/boot_id').read().strip()==expected_boot
doc=p['call']('plan',{'action':'observe-health'});assert doc.get('action')=='observe-health' and doc['target']['action']=='observe-health'
# Exactly one apply. Failure/ambiguity is not a reason to run or resend it.
one=p['call']('apply',{'plan':doc,'request_id':rid,'confirm':p['digest'](doc)})
found=p['call']('show',{'id':rid});assert found['operation_id']==one['operation_id'] and found.get('phase')!='succeeded'
print('CONN '+os.environ['SSH_CONNECTION'],flush=True)
print(json.dumps({'request_id':rid,'operation_id':found['operation_id'],'phase':found.get('phase'),'boot':expected_boot}),flush=True)
# Remain genuinely connected; the controller cuts the physical analogue and kills only its own SSH client.
time.sleep(240)
"""
def witness(d,state,proof,rev,stock,query):
    temp=Path(os.environ['RUNNER_TEMP']).resolve()
    need(os.geteuid()!=0 and d==temp/'gf3-r4-kvm' and d==d.resolve() and state.parent==temp and state==state.resolve() and state.name.startswith('gf3-r4-issuer-') and os.environ.get('GITHUB_REPOSITORY')=='OlehProtsun/GF3' and os.environ.get('GITHUB_REF')=='refs/heads/codex/gf3-r4-lab-native-installed-a','test runner only')
    port=proof['port'];run=stock['run'];rid='carrier-'+run;q=Path(proof['qmp_path'])
    need(re.fullmatch('[a-f0-9]{32}',run) and stock['status']=='INSTALLED_SSH_DISCONNECT_PROVEN' and stock['tool_sha']==rev and stock['vm_uuid']==proof['vm_uuid'] and stock['stock_evidence']['request_id']!=rid,'another completed stock witness required')
    need(proof['kind']=='gf3-ephemeral-qemu/1' and type(port) is int and 49152<=port<=65535 and proof['host_netdev']==f'user,id=g0,restrict=on,ipv6=off,net=192.0.2.0/24,host=192.0.2.2,dhcpstart=192.0.2.15,hostfwd=tcp:127.0.0.1:{port}-192.0.2.15:22' and q==d/'qmp' and stat.S_ISSOCK(q.lstat().st_mode) and q.lstat().st_uid==os.getuid(),'unqualified hypervisor or private NIC')
    need(query(q,'query-uuid')['UUID'].lower()==proof['vm_uuid'] and query(q,'query-kvm')['enabled'] and query(q,'query-status')['running'] and 'g0' in query(q,'human-monitor-command',{'command-line':'info network'}) and banner(port),'not an active attested LAB VM')
    key=state/'operators/gfctl-operator';known=state/'fixed-known-hosts'
    need(key.is_file() and not key.is_symlink() and key.stat().st_uid==os.getuid() and stat.S_IMODE(key.stat().st_mode)==0o600 and known.read_text()==f"[127.0.0.1]:{port} {proof['host_key']}\n",'invalid ephemeral operator or host key pin')
    cli=['/usr/bin/ssh','-F','/dev/null','-T','-p',str(port),'-i',str(key),'-oBatchMode=yes','-oIdentitiesOnly=yes','-oIdentityAgent=none','-oControlMaster=no','-oControlPath=none','-oProxyCommand=none','-oClearAllForwardings=yes','-oStrictHostKeyChecking=yes','-oGlobalKnownHostsFile=/dev/null','-oUserKnownHostsFile='+str(known),'-oHostKeyAlgorithms=ssh-ed25519','-oLogLevel=ERROR','-oConnectTimeout=5','gfctl-operator@127.0.0.1']
    claim=d/'carrier-observe-only-claimed.json'
    with claim.open('x') as f:json.dump({'run':run,'rid':rid,'rev':rev},f)
    cmd='exec /opt/gfctl-lab/verified/bin/python -IBu -c '+shlex.quote(SINGLE)+' '+run+' '+rid+' '+proof['boot_id']
    with subprocess.Popen([*cli,cmd],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,bufsize=0) as p:
        cut=False
        try:
            a,r=first_lines(p);need(p.poll() is None and r.get('request_id')==rid and r.get('operation_id') and r.get('boot')==proof['boot_id'] and r.get('phase') not in ('failed','succeeded','cancelled'),'first SSH not connected to an active accepted watch')
            query(q,'set_link',{'name':'g0','up':False});cut=True;started=time.monotonic()
            need(p.poll() is None,'original SSH ended before physical loss');p.kill();need(p.wait(5)==-9,'client not forcibly terminated')
            need(not banner(port),'private guest remained reachable during cut')
            time.sleep(max(0,127-(time.monotonic()-started)))
            need(not banner(port) and query(q,'query-status')['running'] and query(q,'query-uuid')['UUID'].lower()==proof['vm_uuid'],'guest, physical loss or UUID not stable')
            dt=time.monotonic()-started;need(dt>=127,'insufficient real link outage')
        finally:
            if cut:query(q,'set_link',{'name':'g0','up':True})
            if p.poll() is None:p.kill();p.wait(5)
    until=time.monotonic()+35
    while not banner(port):
        need(time.monotonic()<until,'guest SSH did not recover after restoring one private NIC');time.sleep(1)
    remote='printf \'CONN %s\\n\' "$SSH_CONNECTION"; exec /opt/gfctl-lab/verified/bin/python -IB /mnt/gfctl-offline/qualify_installed_watch.py verify --request-id '+rid+' --expected-disposable-run '+run
    z=subprocess.run([*cli,remote],stdin=subprocess.DEVNULL,capture_output=True,timeout=195)
    need(z.returncode==0 and len(z.stdout)<16000,'reattach failed after hard carrier loss')
    lines=z.stdout.decode().splitlines();need(len(lines)==2,'unexpected reattach response')
    b=conn(lines[0]);out=json.loads(lines[1]);need(a!=b and out['operation_id']==r['operation_id']!=stock['stock_evidence']['operation_id'] and out['request_id']==rid and out['boot_id']==proof['boot_id'] and out['terminal']=='succeeded' and out['sample_count']==26 and out['actual_observation_span_seconds']>120,'unable to prove original durable job and independent reauthentication')
    return dict(status='INSTALLED_PHYSICAL_CARRIER_LOSS_OBSERVED',tool_sha=rev,run=run,vm_uuid=proof['vm_uuid'],start_boot=proof['boot_id'],one_apply_request=True,no_replay_after_cut=True,request_id=rid,operation_id=r['operation_id'],pre_cut_phase=r.get('phase'),qemu_carrier_down_seconds=round(dt,3),no_SSH_banner_while_cut=True,forcibly_terminated_sender=True,new_authenticated_TCP_peer=True,terminal=out)

