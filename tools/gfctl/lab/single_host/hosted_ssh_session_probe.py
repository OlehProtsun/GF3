"""Focused OpenSSH transport proof only. No GF3 app operation, deployment, grant or production authority."""
import contextlib, json, os, re, select, socket, stat, subprocess, sys, time
from pathlib import Path
import hosted as h
import hosted_ssh_session_probe_media as inputs
import hosted_reboot as reboot
import hosted_scope as scope
import qualification as q
import qualification_witness as qw
import hosted_scheduler_probe_guest as g
import hosted_ssh_session_probe_guest as guest
import hosted_ssh_session_probe_transport as transport
from prepare import OLD,read_blob

DIR=Path(__file__).resolve().parent
PARENT='15a088ce3ae2ae8ce89ad2d3dd55aedbb8e2697b'
BRANCH='refs/heads/codex/gf3-v20-ubuntu-ssh-session-probe-1224'
NAME='gf3-ssh-session-probe'
PREFIX='sudo -n /usr/bin/python3 -I -S -B /run/gfctl-v1-fixture/qualification/hosted_ssh_session_probe_guest.py'
SAMPLES=10
PROGRESS='start'
def require(v,code):
    if not v:raise ValueError(code)
def obj(raw,want):
    require(type(raw) is bytes and 0<len(raw)<4096 and raw.endswith(b'\n') and raw.count(b'\n')==1,'response-frame')
    body=raw[:-1];doc=json.loads(body,object_pairs_hook=g.unique)
    require(q.canon(doc)==body and q.shape(doc,want),'response-shape')
    return doc
def entry(mode,pf,name):
    require(mode in guest.MODES and q.match(q.UUID,pf['vm_uuid']) and q.match(q.H32,pf['machine_id']) and q.match(q.UUID,pf['boot_id']) and q.match(r'gf3ev-adoption-[a-f0-9]{8}',name),'command-identity')
    return ' '.join((PREFIX,mode,pf['vm_uuid'],pf['machine_id'],pf['boot_id'],name))
class ProbeCLI(Exception):
    def __init__(self,detail):self.detail=detail

def ask(call,mode,pf,name,want,*,limit=15,stdin=None):
    r=call(entry(mode,pf,name),limit=limit,check=False,stdin=stdin)
    if r.returncode:
        # Exact safe metadata only. Never place raw stderr, command, argument or container document into a receipt.
        try:detail=obj(r.stdout,'blocked stage rc category')
        except Exception:detail=None
        if detail is not None:
            if guest.cli_detail(detail):raise ProbeCLI(detail)
            raise ValueError('guest-refused')
        try:
            label=obj(r.stdout,'blocked')['blocked'];require(re.fullmatch(r'[a-z][a-z-0-9]{0,40}',label) and label in GUEST_CAUSES,'invalid-refusal')
        except Exception:raise ValueError('guest-refused') from None
        raise ValueError('guest-'+label)
    require(len(r.stderr)<4096,'response-frame')
    return obj(r.stdout,want)
GUEST_CAUSES={'guest-attestation','guest-media','stock-bytes','session-cgroup','session-owner','session-journal','foreign-containers','guest-version','inert-identity','inert-config','inert-scope','unexpected-profile','queue-or-stamp','negative-preexisting','negative-job-unseen','wrong-negative','unknown-queued-job-accepted','session-count','not-a-tty','input','stock-refused-0','stock-refused-1','stock-refused-2','unsafe-inputs','native-cli','witness-input','guest-prerequisite'}
def record(fields):
    require(len(fields)==SAMPLES and all(q.shape(d,'sid stamp digest quiet_calls') and all(q.match(q.H64,d[x]) for x in ('sid','stamp','digest'))
            and type(d['quiet_calls']) is int and d['quiet_calls']==2 for d in fields),'sample-schema')
    require(all(v==fields[0] for v in fields),'sample-drift')
    return fields[0]
@contextlib.contextmanager
def separate(base,cmd):
    p=subprocess.Popen(transport.direct(base,cmd,tty=True),stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,bufsize=0)
    try:yield p
    finally:
        if p.poll() is None:p.terminate();p.wait(timeout=8)
        p.stdin.close();p.stdout.close()
def recv(p,want):
    deadline=time.monotonic()+15;raw=b''
    while len(raw)<4096 and not raw.endswith(b'\n'):
        t=deadline-time.monotonic();require(t>0 and select.select([p.stdout],[],[],max(t,0))[0],'pty-timeout')
        b=os.read(p.stdout.fileno(),1);require(b,'pty-closed');raw+=b
    return obj(raw.replace(b'\r\n',b'\n'),want)
def forbidden_fallback(base,path):
    # Exercise OpenSSH itself (without the additional live-socket check in Master.command).
    r=subprocess.run(transport.client(base,path,'/usr/bin/printf GF3_READONLY_REACHED'),stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=8)
    require(r.returncode!=0 and r.stdout==b'','unexpected-direct-fallback')
def once(history,out,ssh,proof,boot,nonce,name,sock,d,waitssh):
    global PROGRESS
    pf=proof(boot);raw=read_blob(history,OLD,'tools/gfctl-install/lab/side_by_side.py',512<<10)
    def attest(p):qw.attest_hypervisor(raw,p,p['port'])
    attest(pf);PROGRESS='reboot'
    h.guest_result('enable-services',ssh('sudo -n /usr/bin/systemctl enable docker.service containerd.service',limit=30,check=False))
    pf,_=reboot.shift(ssh,waitssh,proof,pf,attest);attest(pf)
    base=transport.pinned(d,pf['port'])
    fixed={'kind':'isolated-ubuntu-ssh-session-probe/1','harness':os.environ['GITHUB_SHA'],'product':guest.PRODUCT,
        'stock_sha256':guest.STOCK,'kvm':True,'fresh_boot_verified':True,'shared_mounts':0,'external_routes':0,'production_authorized':False,
        'GF3_application_or_deployment_test':False}
    h.save(out/'isolation.json',q.canon(fixed))
    PROGRESS='master-setup'
    with transport.Master(base) as mux:
        prep=ask(mux.command,'setup',pf,name,'kernel packages inert_no_data',limit=270)
        require(prep['inert_no_data'] is True and prep['kernel']=='7.0.0-48-generic' and q.shape(prep['packages'],'docker.io systemd openssh-server') and
            prep['packages']['systemd']=='259.9-0ubuntu0.1' and prep['packages']['docker.io']=='29.1.3-0ubuntu4.1' and
            re.fullmatch(r'1:10\.2p1-[a-zA-Z0-9.~+:-]{1,48}',prep['packages']['openssh-server']),'environment-not-pinned')
        PROGRESS='stable-admissions'
        observed=record([ask(mux.command,'sample',pf,name,'sid stamp digest quiet_calls',limit=35) for _ in range(SAMPLES)])
        h.save(out/'stable.json',q.canon(dict(prep,samples=SAMPLES,checks_per_sample=2,same_kernel_session=True,same_transient_stamp=True,same_authority=True)))
        PROGRESS='independent-pty'
        with separate(base,entry('witness',pf,name)) as p:
            direct=recv(p,'sid starts');require(q.match(q.H64,direct['sid']) and direct['sid']!=observed['sid'] and type(direct['starts']) is int and 0<direct['starts']<256,'pty-identity')
        # Observe only the closed scope of our explicit disposable PTY, never wait on any scheduler job.
        for n in range(24):
            gone=ask(mux.command,'closed',pf,name,'absent',stdin=(direct['sid']+'\n').encode())
            require(type(gone['absent']) is bool,'closure-shape')
            if gone['absent']:break
            require(n<23,'separate-pty-not-closed');time.sleep(.25)
        require(ask(mux.command,'identity',pf,name,'sid')=={'sid':observed['sid']},'master-lost-after-pty')
        PROGRESS='unknown-job-negative'
        negative=ask(mux.command,'negative',pf,name,'observed_job stock_refused')
        require(negative=={'observed_job':True,'stock_refused':True},'negative-not-confirmed')
        PROGRESS='fallback-negatives'
        # A separate live observer counts actual journaled logind starts while the mux is missing and then dead.
        with separate(base,entry('witness',pf,name)) as witness:
            before=recv(witness,'sid starts');require(q.match(q.H64,before['sid']) and before['sid'] not in {direct['sid'],observed['sid']} and type(before['starts']) is int and 0<before['starts']<256,'witness-identity')
            forbidden_fallback(base,mux.root/'absent')
            mux.stop()
            # The original path now has no live master. Create one separate, non-listening socket to also prove
            # the stale-path alternative with the same reachable pinned server and an independent journal witness.
            stale=mux.root/'deliberately-stale'
            with socket.socket(socket.AF_UNIX) as dead:dead.bind(str(stale))
            stale_stat=stale.lstat();require(stat.S_ISSOCK(stale_stat.st_mode),'no-stale-socket')
            try:forbidden_fallback(base,stale)
            finally:
                require(os.path.samestat(stale_stat,stale.lstat()),'stale-socket-identity');stale.unlink()
            forbidden_fallback(base,mux.path)
            witness.stdin.write(b'COUNT\n');witness.stdin.flush()
            require(recv(witness,'starts')=={'starts':before['starts']},'negative-created-new-session')
    PROGRESS='final-isolation';attest(proof(pf['boot_id']))
    h.save(out/'result.json',q.canon(dict(fixed,**prep,samples=SAMPLES,quiet_calls_each=2,same_kernel_session=True,same_transient_stamp=True,
        same_authority=True,master_pid_socket_inode_checked_before_and_after=True,independent_pty_session=True,independent_pty_closed=True,original_master_survived_pty=True,
        observed_foreign_queue_refused=True,missing_no_fallback=True,dead_no_fallback=True,no_additional_logind_starts=True)))
    print('KVM_OPENSSH_TRANSPORT_PROBE_PASSED',flush=True)
def media(d,product):
    tree=d/'second-media';tree.mkdir(mode=0o700);sub=tree/'qualification';sub.mkdir(mode=0o700)
    for name in ('qualification.py','hosted_scheduler_probe_guest.py','hosted_ssh_session_probe_guest.py'):h.save(sub/name,(DIR/name).read_bytes())
    for name,path,pin in [('stock.py','deploy/security/gf3_same_host_control.py',guest.STOCK),('runtime.py','tools/gfctl/gfctl/adapters/release_runtime.py',g.RUNTIME)]:
        raw=read_blob(product,guest.PRODUCT,path,2<<20);require(q.sha(raw)==pin,'wrong-exact-observed-source');h.save(sub/name,raw)
    iso=d/'ssh-fixture.iso'
    h.checked('/usr/bin/genisoimage','-quiet','-R','-J','-uid','0','-gid','0','-file-mode','0444','-dir-mode','0555','-V','GF3_R4_V1','-o',iso,tree)
    return iso
def main():
    global PROGRESS
    require(len(sys.argv)==2 and sys.argv[1] in ('inputs','probe'),'unsupported-phase')
    tmp=scope.HOSTED_TEMP;require(os.geteuid()!=0 and os.environ.get('GITHUB_ACTIONS')=='true' and os.environ.get('GITHUB_EVENT_NAME')=='push' and
        os.environ.get('RUNNER_ENVIRONMENT')=='github-hosted' and os.environ.get('GITHUB_REPOSITORY')==scope.HOSTED_REPO and
        os.environ.get('GITHUB_REF')==BRANCH and os.environ.get('RUNNER_TEMP')==str(tmp) and not Path('/opt/gf').exists() and Path('/dev/kvm').is_char_device(),'wrong-disposable-runner')
    history=Path.cwd()/'exact-history';product=Path.cwd()/'product';os.umask(0o077)
    tip=h.checked('/usr/bin/git','rev-parse','HEAD').decode().strip()
    require(tip==os.environ.get('GITHUB_SHA') and q.match(r'[a-f0-9]{40}',tip) and h.checked('/usr/bin/git','rev-parse','HEAD^').decode().strip()==PARENT
        and h.checked('/usr/bin/git','-C',product,'rev-parse','HEAD').decode().strip()==guest.PRODUCT
        and h.checked('/usr/bin/git','-C',history,'rev-parse','HEAD').decode().strip()==h.LEGACY_NATIVE,'unexpected-parent-or-product')
    if sys.argv[1]=='inputs':inputs.stage(tmp);return
    out=tmp/NAME;out.mkdir(mode=0o700)
    try:
        PROGRESS='immutable-inputs'
        d=tmp/'gf3-r4-v1-qualification-kvm';d.mkdir(mode=0o700);old=d/'old-reviewed-inputs';old.mkdir(mode=0o700)
        for name,pin in h.PINNED.items():
            raw=read_blob(history,h.LEGACY_NATIVE,h.PILOT+name,1<<20);require(q.sha(raw)==pin,'wrong-pinned-input');h.save(old/name,raw)
        prep,launch=h.boot_adapter(read_blob(history,h.LEGACY_NATIVE,h.PILOT+'controller.py',512<<10),old,ssh_probe_oci_only=True)
        prep(d);iso=media(d,product);PROGRESS='first-boot';launch(d,iso,lambda *a:once(history,out,*a))
    except Exception as e:
        allowed={'guest-'+v for v in GUEST_CAUSES}|{'guest-refused','response-frame','response-shape','sample-schema','sample-drift',
            'separate-pty-not-closed','pty-identity','witness-identity','master-lost-after-pty','pty-closed','pty-timeout',
            'unexpected-direct-fallback','negative-created-new-session','negative-not-confirmed','no-stale-socket',
            'ssh-private-directory','ssh-master-unavailable','ssh-master-check','environment-not-pinned'}
        reason=str(e) if str(e) in allowed else 'unavailable'
        failure={'phase':PROGRESS,'reason':reason,'production_authorized':False}
        if isinstance(e,ProbeCLI) and guest.cli_detail(e.detail):failure.update(reason='guest-native-cli',detail=e.detail)
        h.save(out/'incomplete.json',q.canon(failure))
        raise ValueError('isolated-probe-incomplete') from None
if __name__=='__main__':
    try:main()
    except Exception:print('KVM_OPENSSH_TRANSPORT_PROBE_INCOMPLETE',flush=True);sys.exit(3)
