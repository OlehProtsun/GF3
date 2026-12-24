"""Optional no-egress QEMU-only physical two-rescue-boot rehearsal; no live host argument.

Never mints a production grant. Uses the same isolated disposable machine, original stock rescue
test, real boot media and actual kernel resets. Only a separate private, signed test shelf is written
with the stock pre-write/renew/write functions; this is explicitly NOT a positive production install.
"""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import select
import socket
import stat
import struct
import subprocess
import time

from hosted_scope import require_owner_hosted
import qualification as q

GUEST=Path(__file__).with_name('hosted_rescue_guest.py')
STAGE_NS='gf3-lab-only-private-hook-stage-v1'
BASE_MENU='582200f62900359d7e7593ba430c3d35ce10129e47842826bd585bab9b7b995a'
PROGRAMS=('gfctl-v2-setup','gf3_release.py','gf3_prepare_release.py','commission.py','manifest.py','stage.py','stock_control.py','hosted_rescue_guest.py')
NS='gf3-lab-only-private-rescue-shelf-v1'
SCOPE='DISPOSABLE_QEMU_CONSOLE_PRIVATE_FILES_ONLY_NOT_A_PRODUCTION_GRANT'
HOME='/var/lib/gfctl-cold-console-only-lab'
READ_IN='/run/gfctl-v1-fixture/qualification/cold-console'
ARG='-I -S -B'
START='sudo -n /usr/bin/python3 '+ARG+' '
PROBE='/usr/bin/python3 '+ARG+' '+HOME+'/hosted_rescue_guest.py '
SSH_CHECK='/usr/bin/cat /proc/sys/kernel/random/boot_id'
TAG=b'GF3_RESCUE_RESULT '
PROMPT=rb'(?:root@[^\r\n]{1,130}|(?:ba)?sh-[0-9.]+|\(repair filesystem\))[^\r\n]{0,72}#[ \r\n]*'
REBOOT_RESULT=rb'(?:^|[\r\n])GF3_R4_REBOOT_RC_([0-9]{1,3})_END[\r\n]+'
NORMAL_REBOOT=b"/usr/bin/systemctl reboot; /usr/bin/printf 'GF3_R4_REBOOT_RC_%d_END\\n' \"$?\""
UUID=r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}'
def need(ok,key):
    if not ok:raise ValueError(key)
class RescueRefused(ValueError):
    def __init__(self,row):
        reason=row.get('reason') if isinstance(row,dict) else None
        self.reason=reason if isinstance(reason,str) and re.fullmatch(r'[a-z-]{1,70}',reason) else 'refused'
        site=row.get('site') if isinstance(row,dict) else None
        self.site=site if valid_site(site,('guest','commission','control','stage','manifest','setup')) else None
        super().__init__('lab-physical-rescue-'+self.reason)

def valid_site(site,roles):
    return (type(site) is dict and set(site)=={'module','line'} and site['module'] in roles
            and type(site['line']) is int and 1<=site['line']<=10000)

def failure_site(e,known):
    tb=e.__traceback__;found=None
    while tb:
        code=tb.tb_frame.f_code
        role=known.get(Path(code.co_filename).name)
        if role and code.co_name not in ('need','require','refuse','__init__'):
            found={'module':role,'line':tb.tb_lineno}
        tb=tb.tb_next
    return found if valid_site(found,tuple(known.values())) else None

class RescueProgress:
    # Each receipt marks only an already observed original gate; "transmitted"
    # and "reset-ack" deliberately never assert the next OS has booted.
    PHASES=('normal-topology','arm','serial-peer','first-reboot-request',
            'cut-console','cut-ssh-negative','cut-challenge','cut-action','cut-reset-ack',
            'resume-console','resume-ssh-negative','resume-challenge','resume-action',
            'restore-normal-config','normal-console-ready','normal-reboot-transmitted','normal-guest-reset','normal-pinned-ssh',
            'normal-topology-returned','normal-stock-readback')
    def __init__(self,a,pf,save):
        self.a=a;self.save=save;self.vm=pf['vm_uuid'];self.phase=None;self.index=0
    def begin(self,phase):
        need(self.phase is None and self.index<len(self.PHASES) and self.PHASES[self.index]==phase,
             'unknown-rescue-diagnostic-phase')
        self.phase=phase
    def _row(self,status,phase,**fields):
        row={'kind':'LAB_PHYSICAL_RESCUE_STEP/1','source_sha':q.SOURCE,'vm_uuid':self.vm,
             'phase':phase,'status':status,'production_authorized':False,**fields}
        tag=phase if status=='observed' else 'refused'
        self.save(self.a.out/('lab-physical-rescue-step-'+tag+'.json'),q.canon(row))
    def complete(self,**fields):
        valid=(set(fields)=={'guest_reset','command_rc'} and fields['guest_reset'] is True and
               (fields['command_rc'] is None or type(fields['command_rc']) is int and fields['command_rc']==0)
               if self.phase=='normal-guest-reset' else not fields)
        need(self.phase is not None and valid,'missing-rescue-diagnostic-phase')
        self._row('observed',self.phase,**fields);self.index+=1;self.phase=None
    def refuse(self,e):
        category=('pinned-ssh-timeout' if type(e) is TimeoutError and str(e)=='No pinned SSH response' else
                  'timeout' if isinstance(e,(TimeoutError,subprocess.TimeoutExpired)) else
                  'console-milestone-timeout' if type(e) is ValueError and str(e)=='bounded-console-milestone-not-observed' else
                  'guest-refusal' if isinstance(e,RescueRefused) else
                  'process-failed' if isinstance(e,subprocess.CalledProcessError) else
                  'value-gate' if isinstance(e,ValueError) else
                  'io' if isinstance(e,OSError) else 'other')
        site=failure_site(e,{'hosted_rescue.py':'rescue','hosted_owner_transport.py':'owner-transport',
                             'hosted.py':'hosted','controller.py':'history-controller'})
        fields={'category':category,'site':site}
        if isinstance(e,RebootRefused):
            fields.update(category=e.category,command_rc=e.rc)
        if isinstance(e,RescueRefused):fields.update(guest_reason=e.reason,guest_site=e.site)
        # A diagnostic is not causality, permission, retry or an effect readback.
        self._row('refused',self.phase or 'between-observations',**fields)

class RebootRefused(ValueError):
    CATEGORIES=('command-refused','unexpected-qmp-reset','unexpected-qmp-event','qmp-closed',
                'serial-closed','invalid-qmp-event','guest-reset-timeout','qmp-preexisting-event')
    def __init__(self,category,rc=None):
        need(category in self.CATEGORIES and (rc is None or type(rc) is int and 0<=rc<=255),'invalid-reboot-diagnostic')
        self.category=category;self.rc=rc
        super().__init__('lab-normal-reboot-'+category)

def sigbytes(doc):return json.dumps(doc,sort_keys=True,separators=(',',':'),ensure_ascii=True).encode()+b'\n'
def h(b):return hashlib.sha256(b).hexdigest()

def serial_args(prefix):
    """Keep the original COM1 and its logfile; add private duplex to that same UART, never another console."""
    old="'-serial','file:'+str(d/'guest.serial')"
    need(prefix.count(old)==1 and prefix.count("    cmd+=['-netdev',netdev,'-device'")==1
         and prefix.count("'-serial'")==1,'unknown-reviewed-QEMU-prefix')
    new="'-chardev','socket,id=gfrescue,path='+str(d/'rescue.serial')+',server=on,wait=off,logfile='+str(d/'guest.serial')+',logappend=off','-serial','chardev:gfrescue'"
    return prefix.replace(old,new)

def media(a,checked,save):
    # This optional module is on the test-only branch, not in the distributed installer.
    require_owner_hosted()
    repo=Path.cwd()/'product';need(repo.resolve()==repo and checked('/usr/bin/git','-C',repo,'rev-parse','HEAD').decode().strip()==q.SOURCE,
                                  'rescue-product-checkout-not-exact')
    root=a.tree/'qualification/cold-console';root.mkdir(mode=0o700)
    for n in PROGRAMS:
        sources={n:'deploy/security/'+n for n in ('gf3_release.py','gf3_prepare_release.py')}
        sources.update({'stock_control.py':'deploy/security/gf3_same_host_control.py','gfctl-v2-setup':'tools/gfctl-existing-v1/preflight.py'})
        path=sources.get(n,'tools/gfctl-managed-hooks/'+n)
        b=GUEST.read_bytes() if n==GUEST.name else checked('/usr/bin/git','-C',repo,'show',q.SOURCE+':'+path)
        need(0<len(b)<=256<<10,'unexpected-source-bytes-for-console-test')
        if n=='commission.py':
            need(b'def cold_status(' in b and b'def pending(' in b and b'def rescue(' in b and b'def bound_files(' in b and b'def _publish_hooks_locked(' in b,
                 'product-lacks-the-cold-recovery-implementation')
        save(root/n,b)

def process_sock(d,p):
    need(p in (d/'qmp',d/'rescue.serial') and p.resolve()==p and stat.S_ISSOCK(p.lstat().st_mode)
         and p.stat().st_uid==os.getuid() and stat.S_IMODE(d.lstat().st_mode)==0o700,'not-a-private-qemu-console')
    sock=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM);sock.settimeout(4)
    try:
        sock.connect(str(p))
        pid,uid,_=struct.unpack('3i',sock.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
        args=Path('/proc',str(pid),'cmdline').read_bytes().split(b'\0')
        ch=b'socket,id=gfrescue,path='+os.fsencode(str(d/'rescue.serial'))+b',server=on,wait=off,logfile='+os.fsencode(str(d/'guest.serial'))+b',logappend=off'
        pairs=list(zip(args,args[1:]))
        need(uid==os.getuid() and Path(os.readlink(f'/proc/{pid}/exe')).name.startswith('qemu-system-')
             and (b'-chardev',ch) in pairs and pairs.count((b'-serial',b'chardev:gfrescue'))==1
             and args.count(b'-serial')==1 and args.count(b'-chardev')==1,'unknown-qemu-serial-peer')
    except BaseException:
        sock.close();raise
    return sock,pid

def reset_same_vm(d,pf,attest,serial_pid):
    attest(pf)
    sock,pid=process_sock(d,d/'qmp')
    with sock:
        need(serial_pid==pid,'cold-console-and-qmp-are-not-the-same-qemu')
        with sock.makefile('rwb',buffering=0) as f:
            def data():
                line=f.readline(65537);need(0<len(line)<=65536,'unbounded-qmp-reply');return json.loads(line)
            need('QMP' in data(),'no-qmp-greeting')
            def cmd(verb,tag):
                f.write(sigbytes({'execute':verb,'id':tag}))
                for _ in range(24):
                    x=data()
                    if x.get('id')==tag:
                        need('return' in x and 'error' not in x,'physical-qmp-control-declined');return x['return']
                raise ValueError('qmp-proof-event-window-exceeded')
            cmd('qmp_capabilities',1);v=cmd('query-uuid',2);k=cmd('query-kvm',3)
            need(v['UUID'].lower()==pf['vm_uuid'] and k.get('enabled') is k.get('present') is True,'wrong-qemu-reset-target')
            cmd('system_reset',4)

class Wire:
    def __init__(self,sock):self.sock=sock;self.buffer=b''
    def send(self,b):
        need(type(b) is bytes and 0<len(b)<=4096 and b'\n' not in b and b'\r' not in b,'invalid-typed-console-line')
        self.sock.sendall(b+b'\r')
    def match(self,expression,timeout):
        stop=time.monotonic()+timeout
        while time.monotonic()<stop:
            m=re.search(expression,self.buffer,re.I|re.M)
            if m:
                value=m.group();self.buffer=self.buffer[m.end():];return value
            self.sock.settimeout(min(3,max(.1,stop-time.monotonic())))
            try:b=self.sock.recv(16384)
            except TimeoutError:continue
            need(bool(b),'private-console-closed')
            self.buffer=(self.buffer+b)[-131072:]
        raise ValueError('bounded-console-milestone-not-observed')
    def enter(self,password):
        # Wait for the password prompt, never inject secrets into a shell or the normal login prompt.
        self.match(rb'(?:Give root password|Enter root password)[^\r\n]{0,100}:\s*|(?:Give root password|Enter root password)[^\x00]{0,240}?\):\s*',140)
        self.send(password.encode())
        self.match(PROMPT,20)
    def row(self):
        val=self.match(rb'(?:^|[\r\n])GF3_RESCUE_RESULT (\{[^\r\n]{1,8192}\})[\r\n]+',25)
        o=json.loads(val.split(TAG,1)[1])
        need(isinstance(o,dict),'untyped-rescue-console-reply')
        if o.get('result')=='LAB_ONLY_COLD_REFUSED':
            raise RescueRefused(o)
        return o
def await_guest_reset(qmp,serial,*,timeout=60):
    # A single already-transmitted command, no control requests here. Keep the
    # actual serial chardev connected and drained until independent QMP RESET.
    until=time.monotonic()+timeout;pending=b'';tty=b'';total=0;rc=None
    while time.monotonic()<until:
        ready,_,_=select.select((serial,qmp),(),(),min(1,max(0,until-time.monotonic())))
        if serial in ready:
            raw=serial.recv(16384)
            if not raw:raise RebootRefused('serial-closed',rc)
            total+=len(raw);need(total<2<<20,'unbounded-normal-console-observation')
            tty+=raw
            mark=re.search(REBOOT_RESULT,tty)
            if mark:
                value=int(mark[1])
                need(value<=255 and rc is None,'invalid-normal-command-return')
                rc=value
                if rc:raise RebootRefused('command-refused',rc)
                tty=tty[mark.end():]
            tty=tty[-4096:]
        if qmp in ready:
            raw=qmp.recv(16384)
            if not raw:raise RebootRefused('qmp-closed',rc)
            pending+=raw;need(len(pending)<=65536,'unbounded-normal-qmp-event')
            while b'\n' in pending:
                line,pending=pending.split(b'\n',1)
                try:event=json.loads(line)
                except (ValueError,TypeError):raise RebootRefused('invalid-qmp-event',rc) from None
                if not isinstance(event,dict) or 'event' not in event:raise RebootRefused('invalid-qmp-event',rc)
                if event['event']!='RESET':raise RebootRefused('unexpected-qmp-event',rc)
                data=event.get('data')
                if type(data) is not dict or set(data)!={'guest','reason'} or data['guest'] is not True or data['reason']!='guest-reset':
                    raise RebootRefused('unexpected-qmp-reset',rc)
                return {'guest_reset':True,'command_rc':rc}
    raise RebootRefused('guest-reset-timeout',rc)

def normal_reboot(wire,d,pf,attest,serial_pid,progress):
    progress.begin('normal-console-ready')
    wire.match(PROMPT,20);attest(pf)
    sock,pid=process_sock(d,d/'qmp')
    with sock:
        need(pid==serial_pid,'cold-console-and-qmp-are-not-the-same-qemu')
        with sock.makefile('rwb',buffering=0) as f:
            def data():
                line=f.readline(65537);need(0<len(line)<=65536,'unbounded-qmp-reply');return json.loads(line)
            need('QMP' in data(),'no-qmp-greeting')
            def query(verb,tag):
                f.write(sigbytes({'execute':verb,'id':tag}))
                result=data()
                need(result.get('id')==tag and 'return' in result and 'error' not in result,
                     'normal-reboot-qmp-observation-refused')
                return result['return']
            query('qmp_capabilities',1);v=query('query-uuid',2);k=query('query-kvm',3);st=query('query-status',4)
            need(v['UUID'].lower()==pf['vm_uuid'] and k.get('enabled') is k.get('present') is True
                 and st.get('running') is True and st.get('status')=='running','wrong-normal-reboot-qmp-peer')
            if select.select((sock,),(),(),0)[0]:raise RebootRefused('qmp-preexisting-event')
            progress.complete();progress.begin('normal-reboot-transmitted')
            wire.send(NORMAL_REBOOT);progress.complete()
            progress.begin('normal-guest-reset')
            progress.complete(**await_guest_reset(sock,wire.sock))

def ssh_result(result):
    if result.returncode==3 and 1<=len(result.stdout)<=16384 and result.stdout.startswith(TAG):
        try:row=json.loads(result.stdout[len(TAG):])
        except (ValueError,TypeError):row=None
        if type(row) is dict and row.get('result')=='LAB_ONLY_COLD_REFUSED':raise RescueRefused(row)
    need(result.returncode==0 and len(result.stdout)<=16384 and result.stdout.startswith(TAG),'native-SSH-cold-step-refused')
    return json.loads(result.stdout[len(TAG):])

def safe_profile_refusal(result,expected):
    if result.returncode!=3 or not 1<=len(result.stdout)<=16384 or not result.stdout.startswith(TAG):return None
    try:
        o=json.loads(result.stdout[len(TAG):]);d=o['difference']
        need(set(o)=={'result','reason','production_authorized','difference'} and o['production_authorized'] is False
             and o['result']=='LAB_ONLY_SIGNED_RESCUE_NORMAL_DIFFER' and o['reason']=='signed-rescue-profile-differs-on-normal'
             and set(d)=={'signed_rescue_sha256','normal_sha256','removed','added','row_order_only'} and type(d['row_order_only']) is bool
             and d['signed_rescue_sha256']==expected and re.fullmatch(r'[0-9a-f]{64}',d['normal_sha256']) and expected!=d['normal_sha256'],'wrong-cross-boot-shape')
        for side in ('removed','added'):
            v=d[side];samples=v['samples']
            need(set(v)=={'count','samples'} and type(v['count']) is int and 0<=v['count']<=12000 and type(samples) is list
                 and len(samples)<=min(12,v['count']) and all(type(e) is dict and set(e)=={'path_sha256','category','row_sha256'}
                     and e['category'] in ('generator','systemd','transient','scheduler') and
                     all(re.fullmatch(r'[0-9a-f]{64}',e[k]) for k in ('path_sha256','row_sha256')) for e in samples),'unrecognized-cross-boot-diagnostic')
        return o
    except (ValueError,TypeError,KeyError):return None
def run(a,d,*,ssh,waitssh,proof,pf,attest,save,reboot_once,rescue_probe):
    temp=require_owner_hosted()
    need(d==temp/'gf3-r4-v1-qualification-kvm' and getattr(a,'same_guest_owner',False) and
         str(pf.get('qmp_path'))==str(d/'qmp') and q.match('[a-f0-9]{40}',q.SOURCE)
         and pf['accel']=='KVM' and pf['egress_denied'] is True and pf['shared_mounts']==0
         and pf['guest_address']=='192.0.2.15' and pf['port']==54911,'not-the-isolated-owner-KVM')
    progress=RescueProgress(a,pf,save)
    try:return _run(a,d,ssh=ssh,waitssh=waitssh,proof=proof,pf=pf,attest=attest,save=save,
                    reboot_once=reboot_once,rescue_probe=rescue_probe,progress=progress)
    except Exception as e:
        progress.refuse(e);raise

def _run(a,d,*,ssh,waitssh,proof,pf,attest,save,reboot_once,rescue_probe,progress):
    progress.begin('normal-topology')
    before=proof(pf['boot_id']);need(before==pf,'pre-rescue-topology-changed');attest(before)
    progress.complete();progress.begin('arm')
    own=d/'test-authority/rescue-console-ephemeral';need(not os.path.lexists(own),'disposable-rescue-role-already-exists')
    subprocess.run(('/usr/bin/ssh-keygen','-q','-t','ed25519','-N','','-f',str(own)),stdin=subprocess.DEVNULL,
                   capture_output=True,check=True,timeout=10)
    public=' '.join(own.with_suffix('.pub').read_text('ascii').split()[:2])
    need(re.fullmatch(r'ssh-ed25519 [A-Za-z0-9+/]{68}',public) is not None,'unexpected-ephemeral-rescue-key')
    password=secrets.token_hex(24)
    hashes={n:h((a.tree/'qualification/cold-console'/n).read_bytes()) for n in PROGRAMS}
    rid=secrets.token_hex(16)
    arm={'vm':pf['vm_uuid'],'machine':pf['machine_id'],'normal_boot':pf['boot_id'],'source':q.SOURCE,'hashes':hashes,
         'password':password,'key':public,'request':rid}
    stamp=int(time.time())
    stage={'kind':'gf3-private-inert-stage/1','scope':'LAB_ONLY_PRIVATE_SIGNED_HOOK_BYTES','request':rid,'source':q.SOURCE,
           'machine_sha256':h(('LAB-ONLY:'+pf['machine_id']).encode()),'boot_sha256':h(('LAB-ONLY:'+pf['boot_id']).encode()),
           'vm':pf['vm_uuid'],'hashes':hashes,'issued':stamp,'expires':stamp+120,'production_authorized':False}
    stage_sig=subprocess.run(('/usr/bin/ssh-keygen','-Y','sign','-f',str(own),'-n',STAGE_NS,'-'),input=sigbytes(stage),
                             capture_output=True,check=True,timeout=10).stdout
    arm.update(stage=stage,stage_sig=base64.b64encode(stage_sig).decode())
    ds=ssh(SSH_CHECK,check=False);need(ds.returncode==0 and ds.stdout.decode().strip()==pf['boot_id'],'normal-boot-id-unavailable')
    armed=ssh_result(ssh(START+READ_IN+'/hosted_rescue_guest.py arm',limit=30,check=False,stdin=sigbytes(arm)))
    need(armed.get('result')=='LAB_ONLY_NORMAL_CHECKPOINT' and armed['source']==q.SOURCE and armed['boot']==pf['boot_id']
         and armed['vm']==pf['vm_uuid'] and armed['scheduler_domain']=='gf3-same-host-scheduler/2' and all(isinstance(armed.get(k),str) and re.fullmatch(r'[a-f0-9]{64}',armed[k])
               for k in ('normal_scheduler_sha256','normal_raw_scheduler_sha256','normal_workload_sha256','cmdline_sha256','console_sha256'))
         and armed['isolated_root_console_only'] is True and armed['production_authorized'] is False,
         'disposable-rescue-not-armed')
    progress.complete();progress.begin('serial-peer')
    sock,pid=process_sock(d,d/'rescue.serial')
    grants=[];signed_schedulers=[];boots=[];slots=[]
    with sock:
        wire=Wire(sock);attest(pf)
        progress.complete();progress.begin('first-reboot-request')
        reboot=reboot_once(pf,limit=15,rescue=True);need(reboot.returncode in (0,255),'first-disposable-reboot-refused')
        progress.complete()
        for action,outcome in [('cut','LAB_ONLY_PARTIAL_COMMISSION_HELD'),('resume','LAB_ONLY_RECOVERED_WITH_NEW_SIGNED_GRANT')]:
            progress.begin(action+'-console')
            wire.enter(password);attest(pf)
            progress.complete();progress.begin(action+'-ssh-negative')
            remote=rescue_probe()
            need(remote.returncode==255 and not remote.stdout,'SSH-must-be-unavailable-in-rescue')
            progress.complete();progress.begin(action+'-challenge')
            wire.send((PROBE+'challenge').encode());reply=wire.row()
            g=reply['grant'];facts=reply['facts'];b=facts['boot']
            need(facts['scheduler_domain']=='gf3-same-host-scheduler/2','wrong-signed-test-cold-domain')
            expected={'kind':'gf3-cold-private-probe/2','scope':SCOPE,'request':rid,'review':h(sigbytes({k:arm[k] for k in ('hashes','source','vm','machine')})),
                  'menu_sha256':BASE_MENU,'publishing_boot':b,
                  'scheduler_sha256':g.get('scheduler_sha256'),'issued':g['issued'],'expires':g['expires']}
            need(reply['result']=='LAB_ONLY_COLD_CHALLENGE' and g==expected and re.fullmatch(UUID,b)
                 and b not in [*boots,pf['boot_id']] and facts=={'boot':b,'vm':pf['vm_uuid'],'machine':pf['machine_id'],
                    'source':q.SOURCE,'inactive_stock_services':13,'persistent_default':'rescue.target','scheduler_domain':'gf3-same-host-scheduler/2',
                    'cmdline_sha256':armed['cmdline_sha256'],'console_sha256':armed['console_sha256']}
                 and re.fullmatch(r'[a-f0-9]{64}',g['scheduler_sha256']) and type(g['issued']) is type(g['expires']) is int
                 and abs(time.time()-g['issued'])<60 and g['expires']==g['issued']+300,'unbound-disposable-rescue-challenge')
            raw=sigbytes(g)
            sig=subprocess.run(('/usr/bin/ssh-keygen','-Y','sign','-f',str(own),'-n',NS,'-'),input=raw,
                             capture_output=True,check=True,timeout=10).stdout
            need(sig.startswith(b'-----BEGIN SSH SIGNATURE-----') and len(sig)<2048,'failed-disposable-cold-signature')
            progress.complete();progress.begin(action+'-action')
            wire.send((PROBE+action+' '+str(g['issued'])+' ').encode()+base64.b64encode(sig));record=wire.row()
            need(record['result']==outcome and record['facts']==facts,'wrong-test-slot-outcome')
            grants.append(h(raw));signed_schedulers.append(g['scheduler_sha256']);boots.append(b)
            if action=='cut':
                need(record.get('partial_on_disk') is True and record.get('signed_slots')==2,'cut-did-not-leave-two-real-slots')
                slots.append(2)
                progress.complete();progress.begin('cut-reset-ack')
                reset_same_vm(d,pf,attest,pid);progress.complete()
            else:
                need(record.get('sealed_slots')==3 and record.get('distinct_grants')==2,'recovery-not-durable')
                slots.append(3);progress.complete()
        progress.begin('restore-normal-config')
        wire.send((PROBE+'normal').encode());done=wire.row()
        need(done=={'result':'LAB_ONLY_RESTORED_EXACT_PREVIOUS_BOOT','boot':boots[-1],'production_authorized':False},'default-or-root-lock-not-restored')
        progress.complete()
        normal_reboot(wire,d,pf,attest,pid,progress)
    progress.begin('normal-pinned-ssh')
    end=waitssh(pf['boot_id']);need(end not in [pf['boot_id'],*boots],'normal-boot-not-distinct')
    progress.complete();progress.begin('normal-topology-returned')
    after=proof(end);attest(after)
    need(pf.keys()==after.keys() and all(pf[k]==after[k] for k in pf if k!='boot_id'),'native-after-rescue-topology-drift')
    progress.complete();progress.begin('normal-stock-readback')
    normal=ssh(START+HOME+'/hosted_rescue_guest.py check-normal',check=False,limit=90)
    refusal=safe_profile_refusal(normal,signed_schedulers[-1])
    if refusal is not None:
        save(a.out/'lab-physical-rescue-scheduler-diagnostic.json',q.canon(refusal))
        raise ValueError('signed-rescue-profile-differs-on-normal')
    returned=ssh_result(normal)
    need(returned.get('result')=='LAB_ONLY_NORMAL_RETURN' and returned['boot']==end and returned['root_locked_again'] is True
         and returned['signed_rescue_scheduler_sha256']==returned['normal_scheduler_sha256']==signed_schedulers[-1]
         and returned['fixed_setup_denied']==15 and returned['scheduler_rechecked'] is True and all(returned[k]==armed[k] for k in
                 ('scheduler_domain','normal_scheduler_sha256','normal_raw_scheduler_sha256','normal_workload_sha256','cmdline_sha256','console_sha256'))
         and returned['grub_sha256']==armed['grub_sha256'] and returned['production_authorized'] is False,'original-normal-boot-not-confirmed')
    progress.complete()
    return after,{'kind':'GFCTL_PHYSICAL_KVM_COLD_RESUME_AND_NORMAL_RETURN_LAB_ONLY/1','source_sha':q.SOURCE,
            'exact_product_module_sha256':hashes['commission.py'],'restored_boot_config_sha256':armed['grub_sha256'],'restored_complete_scheduler_sha256':returned['normal_raw_scheduler_sha256'],
            'restored_scheduler_authority_sha256':returned['normal_scheduler_sha256'],'scheduler_domain':returned['scheduler_domain'],
            'signed_rescue_schedulers':signed_schedulers,'final_signed_rescue_equals_normal_authority':True,
            'same_workload_during_normal_return_sha256':returned['normal_workload_sha256'],
            'unchanged_original_console_and_kernel':{'cmdline_sha256':returned['cmdline_sha256'],'console_sha256':returned['console_sha256']},
            'boots':[pf['boot_id'],*boots,end],'QMP_forced_reset_during_process':True,'fresh_private_cold_grant_shas':grants,
            'original_stock_rescue_gate_passed_twice':True,'actual_fixed_standard_bootstrap_all_15_verbs_refused_on_LAB':True,'stock_production_admission_still_denied':True,
            'exact_candidate_product_helpers_exercised':['_publish_stage_locked','_publish_hooks_locked','rescue','bound_files','pending','write_slot','scheduler_inventory'],
            'real_copied_v1_incumbent_menu_sha256':BASE_MENU,'actual_full_candidate_preparer_engine_control_bytes_in_private_target':True,
            'persistent_private_binding_files_before_and_after':slots,'separate_LAB_test_shelf_only':True,
            'manual_normal_target_restored':returned['original_normal_default'],'console_account_originally_locked_and_relocked':True,
            'root_SSH_password_disabled_throughout':True,'normal_SSH_restored':True,
            'production_installer_positively_admitted':False,'actual_production_hook_paths_written':False,'production_authorized':False}
