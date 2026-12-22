"""Independent nested-VM carrier-loss witness. Target is a fixed read-only GF3 watch on the sole private NIC."""
import json,os,re,select,shlex,socket,stat,subprocess,time
from pathlib import Path

def need(ok,why):
    if not ok: raise RuntimeError(why)
def conn(line):
    v=line.split()
    need(len(v)==5 and v[0]=='CONN' and v[1]=='192.0.2.2' and v[2].isdigit() and 0<int(v[2])<65536 and v[3:]==['192.0.2.15','22'],'unrecognized authenticated GF3 test connection')
    return v[1:]
def overlapping(points,journal,accepted):
    need(type(accepted) is int and accepted>0 and type(journal) is dict and journal.get('same_boot_device') is True,'missing same-boot guest carrier timeline')
    lo,hi=journal.get('carrier_down_guest_mono_ns'),journal.get('carrier_up_guest_mono_ns')
    need(type(lo) is int and type(hi) is int and accepted<=lo and 120_000_000_000<=hi-lo<=175_000_000_000,'invalid guest carrier duration')
    need(type(points) is list and len(points)==26 and all(type(r) is list and len(r)==2 and type(r[0]) is int and type(r[1]) is int and r[1]>0 for r in points) and [r[0] for r in points]==list(range(1,27)) and all(a[1]<b[1] for a,b in zip(points,points[1:])),'not 26 strictly ordered native samples')
    actual=[n for n,stamp in points if lo<=stamp<=hi]
    need(len(actual)>=20 and actual==list(range(actual[0],actual[-1]+1)),'insufficient real application samples inside measured guest carrier outage')
    return actual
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
found=p['call']('show',{'id':rid});assert found['operation_id']==one['operation_id'] and found['state'] in ('ACCEPTED','RUNNING') and found['terminal'] is False
head=found['event'];assert head['phase'] in ('intent','started','progress') and head['boot_id']==expected_boot and head['request_id']==rid
print('CONN '+os.environ['SSH_CONNECTION'],flush=True)
print(json.dumps({'request_id':rid,'operation_id':found['operation_id'],'phase':head['phase'],'cursor':found['cursor'],'accepted_mono_ns':time.monotonic_ns(),'boot':expected_boot}),flush=True)
# Remain genuinely connected; the controller cuts the physical analogue and kills only its own SSH client.
time.sleep(240)
"""
LINK_JOURNAL=r"""import json,os,subprocess,re,sys
from pathlib import Path
assert os.geteuid()==0
vm,boot,stage=sys.argv[1:]
assert Path('/sys/class/dmi/id/product_uuid').read_text().strip().lower()==vm==Path('/etc/gf3-qemu-attached').read_text().strip()
assert Path('/proc/sys/kernel/random/boot_id').read_text().strip()==boot and stage in ('arm','read') and not Path('/opt/gf').exists()
def get(*a):
    p=subprocess.run(a,stdin=subprocess.DEVNULL,timeout=12,check=True,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
    assert len(p.stdout)<1_000_000;return p.stdout
assert not any(get('ip',af,'route','show','default').strip() for af in ('-4','-6'))
ips=json.loads(get('ip','-j','address','show'))
ifs=[x['ifname'] for x in ips if any(a.get('local')=='192.0.2.15' and a.get('prefixlen')==24 for a in x.get('addr_info',[]))]
assert len(ifs)==1 and re.fullmatch('[a-zA-Z0-9._-]{1,15}',ifs[0]);nic=ifs[0]
import time
dev=Path('/sys/class/net')/nic
record=Path('/run/gfctl-physical-link-'+boot)
def value(name):return int((dev/name).read_text().strip())
def stamp():return [value('ifindex'),value('carrier_down_count'),value('carrier_up_count')]
if stage=='arm':
    assert not record.exists() and value('carrier')==1
    end=time.monotonic()+240
    with record.open('x') as out:
        os.chmod(record,0o600)
        prior=None
        while time.monotonic()<end:
            current=value('carrier')
            if current!=prior:
                out.write(json.dumps([boot,nic,current,time.monotonic_ns(),stamp()])+'\n');out.flush()
                if current==1 and prior==0:break
                prior=current
            time.sleep(.1)
else:
    assert record.stat().st_uid==0 and record.stat().st_size<=1000 and not record.is_symlink()
    rows=[json.loads(line) for line in record.read_text().splitlines()]
    assert [r[:3] for r in rows]==[[boot,nic,x] for x in (1,0,1)]
    idx,l,h=rows[0][4]
    assert rows[-1][4]==stamp()==[idx,l+1,h+1] and value('carrier')==1
    print(json.dumps(dict(same_boot_device=True,source="sysfs carrier and kernel transition counters",carrier_down_guest_mono_ns=rows[1][3],carrier_up_guest_mono_ns=rows[2][3])))
"""
CATCH_UP="import json,os,runpy,sys\nrun,rid=sys.argv[1:]\np=runpy.run_path('/mnt/gfctl-offline/qualify_installed_watch.py');official=p['verify'](run,rid)\ndef fetch(k,c,n):return p['call']('page',{'id':k,'cursor':c,'limit':n})\npoints=[]\nfor page in p['pages'](fetch,rid,limit=7,seconds=15,poll=.25):\n    assert not page.get('gap') and page['operation_id']==official['operation_id']\n    for e in page['events']:\n        assert e['request_id']==rid and e['boot_id']==official['boot_id']\n        if e['checkpoint']=='health-observation':points.append([e['result']['sample'],e['result']['observed_monotonic_ns']])\nassert len(points)==26 and [r[0] for r in points]==list(range(1,27)) and all(type(r[1]) is int and r[1]>0 for r in points) and all(a[1]<b[1] for a,b in zip(points,points[1:]))\nprint('CONN '+os.environ['SSH_CONNECTION'],flush=True)\nprint(json.dumps({'official':official,'points':points}),flush=True)"
def witness(d,state,proof,rev,stock,query,admin):
    temp=Path(os.environ['RUNNER_TEMP']).resolve()
    need(os.geteuid()!=0 and d==temp/'gf3-r4-kvm' and d==d.resolve() and state.parent==temp and state==state.resolve() and state.name.startswith('gf3-r4-issuer-') and os.environ.get('GITHUB_REPOSITORY')=='OlehProtsun/GF3' and os.environ.get('GITHUB_REF')=='refs/heads/codex/gf3-r4-lab-native-8d0bb09-1222','test runner only')
    port=proof['port'];run=stock['run'];rid='carrier-'+run;q=Path(proof['qmp_path'])
    need(re.fullmatch('[a-f0-9]{32}',run) and stock['status']=='INSTALLED_SSH_DISCONNECT_PROVEN' and stock['tool_sha']==rev and stock['vm_uuid']==proof['vm_uuid'] and stock['stock_evidence']['request_id']!=rid,'another completed stock witness required')
    need(proof['kind']=='gf3-ephemeral-qemu/1' and type(port) is int and 49152<=port<=65535 and proof['host_netdev']==f'user,id=g0,restrict=on,ipv6=off,net=192.0.2.0/24,host=192.0.2.2,dhcpstart=192.0.2.15,hostfwd=tcp:127.0.0.1:{port}-192.0.2.15:22' and q==d/'qmp' and stat.S_ISSOCK(q.lstat().st_mode) and q.lstat().st_uid==os.getuid(),'unqualified hypervisor or private NIC')
    need(query(q,'query-uuid')['UUID'].lower()==proof['vm_uuid'] and query(q,'query-kvm')['enabled'] and query(q,'query-status')['running'] and 'g0' in query(q,'human-monitor-command',{'command-line':'info network'}) and banner(port),'not an active attested LAB VM')
    key=state/'operators/gfctl-operator';known=state/'fixed-known-hosts'
    need(key.is_file() and not key.is_symlink() and key.stat().st_uid==os.getuid() and stat.S_IMODE(key.stat().st_mode)==0o600 and known.read_text()==f"[127.0.0.1]:{port} {proof['host_key']}\n",'invalid ephemeral operator or host key pin')
    cli=['/usr/bin/ssh','-F','/dev/null','-T','-p',str(port),'-i',str(key),'-oBatchMode=yes','-oIdentitiesOnly=yes','-oIdentityAgent=none','-oControlMaster=no','-oControlPath=none','-oProxyCommand=none','-oClearAllForwardings=yes','-oStrictHostKeyChecking=yes','-oGlobalKnownHostsFile=/dev/null','-oUserKnownHostsFile='+str(known),'-oHostKeyAlgorithms=ssh-ed25519','-oLogLevel=ERROR','-oConnectTimeout=5','gfctl-operator@127.0.0.1']
    # Independent kernel counters survive loss of the SSH client. No dependency on networkd log wording.
    priv=proof['vm_uuid']+' '+proof['boot_id']
    arm="sudo -n systemd-run --quiet --service-type=exec --unit=gfctl-physical-watch -- /usr/bin/python3 -IB -c "+shlex.quote(LINK_JOURNAL)+" "+priv+" arm"
    need(admin(arm,20,False).returncode==0,'independent carrier watch refused')
    ready=admin("sudo -n /usr/bin/python3 -IB -c "+shlex.quote("import time,pathlib; p=pathlib.Path('/run/gfctl-physical-link-"+proof['boot_id']+"');assert any((p.is_file() and p.stat().st_size>0) or time.sleep(.1) for _ in range(60))"),10,False)
    need(ready.returncode==0,'kernel observer not armed')
    claim=d/'carrier-observe-only-claimed.json'
    with claim.open('x') as f:json.dump({'run':run,'rid':rid,'rev':rev},f)
    cmd='exec /opt/gfctl-lab/verified/bin/python -IBu -c '+shlex.quote(SINGLE)+' '+run+' '+rid+' '+proof['boot_id']
    with subprocess.Popen([*cli,cmd],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,bufsize=0) as p:
        cut=False
        try:
            a,r=first_lines(p);need(p.poll() is None and r.get('request_id')==rid and r.get('operation_id') and r.get('boot')==proof['boot_id'] and r.get('phase') in ('intent','started','progress') and type(r.get('accepted_mono_ns')) is int and r['accepted_mono_ns']>0,'first SSH not connected to an active accepted watch')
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
    remote='exec /opt/gfctl-lab/verified/bin/python -IBu -c '+shlex.quote(CATCH_UP)+' '+run+' '+rid
    z=subprocess.run([*cli,remote],stdin=subprocess.DEVNULL,capture_output=True,timeout=195)
    need(z.returncode==0 and len(z.stdout)<16000,'reattach failed after hard carrier loss')
    lines=z.stdout.decode().splitlines();need(len(lines)==2,'unexpected reattach response')
    b=conn(lines[0]);decoded=json.loads(lines[1]);out=decoded['official'];need(a!=b and out['operation_id']==r['operation_id']!=stock['stock_evidence']['operation_id'] and out['request_id']==rid and out['boot_id']==proof['boot_id'] and out['terminal']=='succeeded' and out['sample_count']==26 and out['actual_observation_span_seconds']>120,'unable to prove original durable job and independent reauthentication')
    private=admin('sudo -n /usr/bin/python3 -IB - '+proof['vm_uuid']+' '+proof['boot_id']+' read',40,False,stdin=LINK_JOURNAL.encode())
    need(private.returncode==0 and len(private.stdout)<1000,'no independently joined same-boot guest carrier timeline')
    j=json.loads(private.stdout);points=overlapping(decoded['points'],j,r['accepted_mono_ns'])
    return dict(status='INSTALLED_PHYSICAL_CARRIER_LOSS_OBSERVED',guest_carrier_journal=j,real_samples_during_loss=points,tool_sha=rev,run=run,vm_uuid=proof['vm_uuid'],start_boot=proof['boot_id'],one_apply_request=True,no_replay_after_cut=True,request_id=rid,operation_id=r['operation_id'],pre_cut_phase=r.get('phase'),qemu_carrier_down_seconds=round(dt,3),no_SSH_banner_while_cut=True,forcibly_terminated_sender=True,new_authenticated_TCP_peer=True,terminal=out)
