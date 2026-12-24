"""Private KVM-only cold-resume qualification. Never installed or included in the product.
The test shelves below contain no v1, live app, DB, GF3 hook, release or production key.
Only original product write_slot/pending/bound_files/rescue are exercised. No host bypass.
"""
import base64
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import stat
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace

MEDIA=Path('/run/gfctl-v1-fixture/qualification/cold-console')
WORK=Path('/var/lib/gfctl-cold-console-only-lab')
GRUB=Path('/boot/grub/grub.cfg')
DEFAULT=Path('/etc/systemd/system/default.target')
TARGET='/usr/lib/systemd/system/rescue.target'
SETUP=Path('/usr/local/libexec/gfctl-v2-setup')
STOCK_KIT=Path('/var/lib/gfctl-v2-existing-v1-kit')
ORIGINAL=Path('/var/lib/gfctl-existing-v1-owner-rehearsal-lab')
STAGE_NS='gf3-lab-only-private-hook-stage-v1'
BASE_MENU='582200f62900359d7e7593ba430c3d35ce10129e47842826bd585bab9b7b995a'
FILES=('gfctl-v2-setup','gf3_release.py','gf3_prepare_release.py','commission.py','manifest.py','stage.py','stock_control.py','hosted_rescue_guest.py')
NS='gf3-lab-only-private-rescue-shelf-v1'
WHO='temporary-qemu-cold-controller'
SCOPE='DISPOSABLE_QEMU_CONSOLE_PRIVATE_FILES_ONLY_NOT_A_PRODUCTION_GRANT'
UUID=r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}'
PRE=b'GF3_RESCUE_RESULT '
INACTIVE=("ssh.service","ssh.socket","sshd.service","systemd-user-sessions.service","cron.service","atd.service",
          "gf3-guard.timer","gfctl-offsite-backup.timer","docker.socket","docker.service","containerd.service",
          "multi-user.target","graphical.target")


class Refused(ValueError):pass

def need(v,what):
    if not v:raise Refused(what)
def h(b):return hashlib.sha256(b).hexdigest()
def canon(d):return json.dumps(d,sort_keys=True,separators=(',',':'),ensure_ascii=True).encode()+b'\n'
def match(r,s):return isinstance(s,str) and re.fullmatch(r,s) is not None
def verify_normal_scheduler(before,after):
    need(match(r'[a-f0-9]{64}',before) and after==before,'normal-scheduler-inventory-differs')
    return after
def kernel_lineage(*,rescue=False):
    # Only the digest leaves the guest. The full boot args (which can carry private values) never do.
    raw=Path('/proc/cmdline').read_bytes().strip()
    need(0<len(raw)<16384 and b'\x00' not in raw and b'\n' not in raw,'unknown-physical-kernel-command-line')
    tokens=raw.split();unit=b'systemd.unit=rescue.target'
    need([v for v in tokens if v.startswith(b'systemd.unit=')]==([unit] if rescue else []),'unexpected-kernel-boot-target')
    # Preserve console order: last console is relevant for a duplex sulogin prompt.
    consoles=[v for v in tokens if v.startswith(b'console=')]
    need(consoles and consoles[-1].split(b',')[0]==b'console=ttyS0','original-primary-console-not-COM-one')
    return {'cmdline_sha256':h(b' '.join(v for v in tokens if v!=unit)),
            'console_sha256':h(b' '.join(consoles))}
def profile_notes(stock,*,rescue=False):
    rows=stock._scheduler_inventory_rows(rescue=rescue);digest=stock.scheduler_profile_digest(rows)
    need(match(r'[a-f0-9]{64}',digest) and len(rows)<=12000,'unknown-versioned-profile-on-physical-boot')
    tags=[]
    for row in rows:
        need(type(row) is list and len(row)>=2 and type(row[0]) is str and type(row[1]) is str,'unknown-versioned-profile-row')
        path=row[0]
        area=('generator' if path.startswith('/run/systemd/generator') else 'transient' if path.startswith('/run/systemd/transient')
              else 'systemd' if '/systemd/' in path else 'scheduler')
        tags.append([h(path.encode()),area,h(canon(row))])
    return {'digest':digest,'tags':tags}
def differing_profile(signed,before,after):
    need(match(r'[a-f0-9]{64}',signed) and signed==before['digest'] and match(r'[a-f0-9]{64}',after['digest']),
         'cold-profile-report-is-not-the-signed-rescue-view')
    if after['digest']==signed:return None
    # Paths and contents never leave this guest. Each category is fixed; counts include all rows, even if details are capped.
    from collections import Counter
    b,a=(Counter(tuple(x) for x in t['tags']) for t in (before,after))
    minus,plus=b-a,a-b
    def safe(c):
        return {'count':sum(c.values()),'samples':[{'path_sha256':k[0],'category':k[1],'row_sha256':k[2]}
                       for k in sorted(c)[:12]]}
    return {'signed_rescue_sha256':signed,'normal_sha256':after['digest'],'removed':safe(minus),'added':safe(plus),
            'row_order_only':not(minus or plus)}
class ProfileMismatch(Refused):
    def __init__(self,report):super().__init__('signed-rescue-profile-differs-on-normal');self.report=report
def scheduler_observation(stock):
    need(stock.COLD_KIND=='gf3-same-host-cold-commission/3' and getattr(stock,'SCHEDULER_PROFILE',None)=='gf3-same-host-scheduler/3' and callable(stock.scheduler_profile_digest)
        and callable(stock.scheduler_raw_observation_rows),'versioned-stock-cold-scanner-required')
    args=('/usr/bin/docker','--host','unix:///var/run/docker.sock','container','inspect','--format','{{.Id}}|{{.State.Running}}','--','gf3-gf3-app-1','gf3-nginx-1')
    lines=run(*args).decode('ascii').splitlines()
    need(len(lines)==2 and len(set(lines))==2 and all(match(r'[a-f0-9]{64}\|true',line) for line in lines),'same-two-running-physical-containers-required')
    raw=stock.digest(stock.scheduler_raw_observation_rows());auth=stock.scheduler_inventory()
    need(match(r'[a-f0-9]{64}',raw) and match(r'[a-f0-9]{64}',auth) and raw!=auth,'raw-inventory-is-not-a-versioned-authority')
    return {'scheduler_domain':'gf3-same-host-scheduler/3','normal_scheduler_sha256':auth,
            'normal_raw_scheduler_sha256':raw,'normal_workload_sha256':h(canon(lines))}
def compare_scheduler_observations(before,after):
    keys={'scheduler_domain','normal_scheduler_sha256','normal_raw_scheduler_sha256','normal_workload_sha256'}
    need(type(before) is type(after) is dict and set(before)==set(after)==keys and before['scheduler_domain']==after['scheduler_domain']=='gf3-same-host-scheduler/3',
         'invalid-physical-scheduler-evidence')
    # Only the very same originally enrolled workload gets a raw before/after comparison.
    for field in ('normal_workload_sha256','normal_scheduler_sha256','normal_raw_scheduler_sha256'):
        verify_normal_scheduler(before[field],after[field])
    return after
def run(*a,body=None):
    v=subprocess.run(a,input=body,capture_output=True,timeout=10,cwd='/',env={'PATH':'/usr/bin:/bin:/usr/sbin:/sbin','LC_ALL':'C'})
    need(v.returncode==0,'fixed-guest-read-or-action-refused')
    return v.stdout
def send(d):
    sys.stdout.buffer.write(PRE+canon(d));sys.stdout.buffer.flush()
def read(p,lim):
    s=p.lstat()
    need(stat.S_ISREG(s.st_mode) and not p.is_symlink() and s.st_uid==0 and s.st_gid==0
         and not s.st_mode&0o022 and 0<s.st_size<=lim,'unsafe-or-unexpected-lab-input')
    b=p.read_bytes();need(len(b)==s.st_size and os.path.samestat(s,p.lstat()),'changed-lab-input')
    return b
def sync(p):
    fd=os.open(p,os.O_DIRECTORY|os.O_CLOEXEC|os.O_NOFOLLOW)
    try:os.fsync(fd)
    finally:os.close(fd)
def initial(p,data):
    with p.open('xb') as f:f.write(data);os.fchmod(f.fileno(),0o600);f.flush();os.fsync(f.fileno())
    sync(p.parent)
def replace_grub(data,expected,mode):
    need(read(GRUB,2<<20)==expected and GRUB.parent.is_dir() and not GRUB.parent.is_symlink(),'unexpected-boot-config')
    with tempfile.NamedTemporaryFile(dir=GRUB.parent,prefix='.gfctl-lab-cold-',delete=False) as f:
        f.write(data);os.fchmod(f.fileno(),mode);f.flush();os.fsync(f.fileno());name=f.name
    try:
        run('/usr/bin/grub-script-check',name);need(read(GRUB,2<<20)==expected,'changed-boot-config')
        os.replace(name,GRUB);sync(GRUB.parent);need(read(GRUB,2<<20)==data,'boot-config-readback-failed')
    finally:
        if os.path.lexists(name):os.unlink(name)
def rescue_config(raw):
    # Mark *all* original Linux entries in this throwaway VM. Keep vendor config/normal boot bytes separately.
    need(0<len(raw)<2<<20 and b'systemd.unit=' not in raw and not b'\x00' in raw,'unsupported-lab-grub')
    n=0;out=[]
    for line in raw.splitlines(keepends=True):
        if re.match(rb'^\s*linux(?:efi)?[ \t]',line):
            need(b'root=' in line and line.endswith(b'\n') and not line.rstrip().endswith(b'\\'),'unreviewed-kernel-boot-line')
            # Preserve every byte of the original console options and all other original kernel input.
            line=line[:-1]+b' systemd.unit=rescue.target\n';n+=1
        out.append(line)
    need(1<=n<=16,'unreviewed-lab-kernel-entry-count')
    return b''.join(out)

def boot_id():return Path('/proc/sys/kernel/random/boot_id').read_text('ascii').strip()
def attested(vm,machine):
    name=socket.gethostname();boot=boot_id()
    need(os.getuid()==os.geteuid()==0 and match(r'gf3ev-adoption-[a-f0-9]{8}',name) and match(UUID,vm)
         and match(r'[a-f0-9]{32}',machine) and match(UUID,boot)
         and Path('/etc/machine-id').read_text('ascii').strip()==machine
         and Path('/sys/class/dmi/id/product_uuid').read_text('ascii').strip().lower()==vm
         and read(Path('/etc/gf3-qemu-attached'),100).decode().strip()==vm
         and any(os.path.lexists(p) for p in (Path('/etc/gfctl-r4/disposable-v1.json'),Path('/etc/gfctl-v2/disposable-lab.json'),
                                             Path('/etc/gfctl-disposable.json')))
         and run('/usr/bin/systemd-detect-virt','--vm').strip()==b'kvm','not-the-hosted-disposable-ubuntu-guest')
    return boot
def init_product(here,hashes):
    need(here in (MEDIA,WORK) and tuple(sorted(hashes))==tuple(sorted(FILES))
         and all(match(r'[a-f0-9]{64}',v) and h(read(here/n,256<<10))==v for n,v in hashes.items()),
         'disposable-product-files-changed')
    sys.path.insert(0,str(here))
    try:
        import commission as product
        import stock_control as control
        need(product.s.LAB_MARKERS and product.s.site_facts is not None,'missing-disposable-product-denial')
        try:product.s.site_facts()
        except product.s.Refused as fault:need(str(fault)=='disposable-identity-refused','stock-disposable-denial-differs')
        else:raise Refused('unsafe-missing-stock-disposable-denial')
    finally:sys.path.pop(0)
    return product,control
def native_setup_denials(expected,request):
    # This is the actual executable at its fixed path in the attested guest's real filesystem.
    # No marker or signed config is hidden/replaced. Placement is exclusively for this negative test.
    need(h(read(SETUP,256<<10))==expected and stat.S_IMODE(SETUP.lstat().st_mode)==0o700
         and not os.path.lexists(STOCK_KIT),'foreign-standard-setup-or-preexisting-kit')
    dig='1'*64;argvs=[('inspect',),('passive-plan','--request',request),('passive-place','--request',request,'--expires','90','--confirm',dig),
        ('stage','--request',request,'--confirm',dig),('cold-challenge','--request',request),('cold-publish','--request',request,'--confirm',dig),
        ('cold-status','--request',request),('operator-plan',),('operator-place','--confirm',dig),
        ('startup-enroll-plan','--request',request),('startup-enroll','--request',request,'--confirm',dig),
        ('mirror-plan','--request',request),('mirror-place','--request',request,'--confirm',dig),
        ('mirror-withdraw-plan','--request',request),('mirror-withdraw','--request',request,'--confirm',dig)]
    need(len(argvs)==len({item[0] for item in argvs})==15,'incomplete-standard-installer-negative-matrix')
    for args in argvs:
        v=subprocess.run((str(SETUP),*args),stdin=subprocess.DEVNULL,capture_output=True,timeout=8,cwd='/',
                         env={'PATH':'/usr/bin:/bin','LC_ALL':'C','HOME':'/nonexistent'})
        need(v.returncode==3 and len(v.stdout)<=2048 and not v.stderr,'unexpected-standard-setup-admission')
        result=json.loads(v.stdout)
        need(result.get('reason')=='disposable-identity-refused' and result.get('activation_authorized') is False
             and (result.get('writes') is False if args[0]=='inspect' else result.get('phase')==args[0])
             and not os.path.lexists(STOCK_KIT),'production-setup-did-not-refuse-disposable')
    return len(argvs)

def get_default():return run('/usr/bin/systemctl','get-default').decode().strip()
def account():
    # Only an already locked, disposable root is eligible. No other shadow record is read/returned.
    fields=run('/usr/bin/getent','shadow','root').decode().strip().split(':')
    need(len(fields)==9 and fields[0]=='root','unexpected-disposable-account')
    return fields[1],fields[2]
def shadow_lock(row):
    # Last change may be empty (unbounded). Use chage -1 for that fixture state.
    run('/usr/sbin/usermod','-p',row['root_lock'],'root')
    run('/usr/bin/chage','-d',row['root_day'] if row['root_day'] else '-1','root')
    need(account()==(row['root_lock'],row['root_day']),'original-disposable-root-lock-not-restored')

def arm(d):
    need(Path(__file__)==MEDIA/'hosted_rescue_guest.py' and not os.path.lexists(WORK)
         and set(d)=={'vm','machine','normal_boot','hashes','source','key','request','password','stage','stage_sig'},'unknown-arm-context')
    boot=attested(d['vm'],d['machine']);need(boot==d['normal_boot'] and match(r'[a-f0-9]{40}',d['source'])
        and match(r'[a-f0-9]{32}',d['request']) and match(r'ssh-ed25519 [A-Za-z0-9+/]{68}',d['key'])
        and match(r'[A-Za-z0-9]{48}',d['password']),'unbound-arm-context')
    need(not run('/usr/sbin/ip','-4','route','show','default') and not run('/usr/sbin/ip','-6','route','show','default'),
         'isolation-has-changed')
    columns=dict(l.split(' ',1) for l in run('/usr/sbin/sshd','-T','-C','user=root,addr=192.0.2.2,host=localhost').decode().splitlines() if ' ' in l)
    need(columns.get('passwordauthentication')=='no' and columns.get('kbdinteractiveauthentication')=='no'
         and columns.get('permitrootlogin') in ('prohibit-password','without-password','no') and
         columns.get('permitemptypasswords')=='no','disposable-SSH-password-must-remain-disabled')
    pk,stock=init_product(MEDIA,d['hashes']);need(tuple(pk.INACTIVE)==INACTIVE,'stock-cold-ingress-set-differs')
    original_scheduler=scheduler_observation(stock)
    default=get_default();need(default in ('multi-user.target','graphical.target'),'unknown-normal-default')
    link=None
    if os.path.lexists(DEFAULT):
        need(DEFAULT.is_symlink() and DEFAULT.lstat().st_uid==0 and DEFAULT.resolve(strict=True)==Path('/usr/lib/systemd/system')/default,'unknown-default-override')
        link=os.readlink(DEFAULT)
    old=read(GRUB,2<<20);new=rescue_config(old);mode=stat.S_IMODE(GRUB.lstat().st_mode)
    locked,day=account()
    need(locked in ('!','!!','*','!*') and match(r'[0-9]{0,6}',day),'disposable-test-requires-originally-locked-root')
    private={'vm':d['vm'],'machine':d['machine'],'normal_boot':boot,'hashes':d['hashes'],'source':d['source'],'request':d['request'],
             'default':default,'link':link,'root_lock':locked,'root_day':day,'mode':mode,'before':h(old),'rescue':h(new),'original_scheduler':original_scheduler,'original_kernel':kernel_lineage()}
    WORK.mkdir(mode=0o700);(WORK/'shelf').mkdir(mode=0o700)
    for n in FILES:initial(WORK/n,read(MEDIA/n,256<<10))
    need(not os.path.lexists(SETUP) and not os.path.lexists(STOCK_KIT),'foreign-standard-kit-or-setup')
    pk.write_slot(SETUP,read(MEDIA/'gfctl-v2-setup',256<<10),0o700,None)
    native_setup_denials(d['hashes']['gfctl-v2-setup'],d['request'])
    initial(WORK/'normal-grub',old);initial(WORK/'state.json',canon(private))
    initial(WORK/'test-key',(WHO+' namespaces="'+NS+'" '+d['key']+'\n').encode())
    initial(WORK/'stage-key',(WHO+' namespaces="'+STAGE_NS+'" '+d['key']+'\n').encode())
    files,op,proof=stage_files(pk,d)
    shelf=WORK/'shelf';(shelf/'stage').mkdir(mode=0o700);(shelf/'live').mkdir(mode=0o700)
    # Copy the actual three *original* installed v1 files that the owner rehearsal retained. Never copy back to it.
    for role,oldsha in [('menu',BASE_MENU),('prepare',pk.s.PAYLOAD['prepare'][1]),('engine',pk.s.PAYLOAD['engine'][1])]:
        orig=read(ORIGINAL/('legacy-'+role),256<<10);need(h(orig)==oldsha,'saved-real-v1-fixture-predecessor-changed')
        initial(shelf/'live'/role,orig)
    os.symlink(str(shelf/'live/menu'),shelf/'gfctl-alias');sync(shelf)
    for lock in ('prepare.lock','deploy.lock'):initial(shelf/lock,b'')
    with held(stock) as stable:
        staged=pk.s._publish_stage_locked(files,op,h(proof),lambda:stage_files(pk,d)[:2],stable,lambda phase:None,
                 staging=shelf/'stage',scope=op['scope'],terminal='LAB_ONLY_INERT_HOOKS_STAGED')
        need(staged['readback_only'] is False and staged['scope']==op['scope'] and staged['source']==d['source']
             and staged['install_authorized'] is staged['writer_authorized'] is False,'inert-stage-witness-mismatch')
    run('/usr/sbin/chpasswd',body=('root:'+d['password']+'\n').encode())
    run('/usr/bin/systemctl','set-default','rescue.target')
    need(DEFAULT.is_symlink() and DEFAULT.resolve(strict=True)==Path(TARGET),'persistent-rescue-default-did-not-set')
    replace_grub(new,old,mode)
    send({'result':'LAB_ONLY_NORMAL_CHECKPOINT','boot':boot,'source':d['source'],'vm':d['vm'],'grub_sha256':h(old),**original_scheduler,**private['original_kernel'],
          'isolated_root_console_only':True,'production_authorized':False})

def lab_sig(raw,sig,key,ns):
    need((key,ns) in ((WORK/'test-key',NS),(WORK/'stage-key',STAGE_NS)) and len(sig)<=2048
         and read(key,512).startswith((WHO+' namespaces="'+ns+'" ').encode()),'wrong-test-signature-role')
    with tempfile.TemporaryFile(dir=WORK/'shelf') as f:
        f.write(sig);f.flush()
        v=subprocess.run(('/usr/bin/ssh-keygen','-Y','verify','-I',WHO,'-n',ns,
             '-f',str(key),'-s',f'/proc/self/fd/{f.fileno()}'),input=raw,pass_fds=(f.fileno(),),
             stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=8,cwd='/',env={'LC_ALL':'C','PATH':'/usr/bin:/bin'})
        need(v.returncode==0,'bad-synthetic-stage-or-cold-signature')

def stage_files(m,d):
    op=d['stage'];raw=canon(op);sig=base64.b64decode(d['stage_sig'],validate=True)
    t=op['issued'];fixed={'kind':'gf3-private-inert-stage/1','scope':'LAB_ONLY_PRIVATE_SIGNED_HOOK_BYTES',
          'request':d['request'],'source':d['source'],'machine_sha256':h(('LAB-ONLY:'+d['machine']).encode()),
          'boot_sha256':h(('LAB-ONLY:'+d['normal_boot']).encode()),'vm':d['vm'],'hashes':d['hashes'],
          'issued':t,'expires':t+120,'production_authorized':False}
    need(op==fixed and type(t) is int and t<=int(time.time())<t+120 and boot_id()==d['normal_boot'],
         'stale-or-foreign-private-inert-stage')
    lab_sig(raw,sig,WORK/'stage-key',STAGE_NS)
    codes={name:read(WORK/('stock_control.py' if role=='control' else name),256<<10) for role,(name,pin) in m.s.PAYLOAD.items()}
    files={**codes,'approval.json':raw,'approval.json.sig':sig}
    return files,op,raw

@contextlib.contextmanager
def held(stock):
    a=WORK/'shelf/prepare.lock';b=WORK/'shelf/deploy.lock'
    with stock.locked(a,0) as aa,stock.locked(b,0) as bb:
        def stable():stock.verify_held(a,aa,0);stock.verify_held(b,bb,0)
        stable();yield stable;stable()

class LabCold:
    COLD_KIND='gf3-cold-private-probe/2'
    COLD_SCOPE=SCOPE
    COLD_KEY=WORK/'test-key'
    @staticmethod
    def verify_cold_signature(raw,sig,key,uid):
        need(uid==0 and key==LabCold.COLD_KEY,'wrong-private-cold-key')
        lab_sig(raw,sig,key,NS)

def staged_inputs(m,d):
    folder=WORK/'shelf/stage'/('request-'+d['request'])
    op=read(folder/'approval.json',8192);sig=read(folder/'approval.json.sig',2048)
    lab_sig(op,sig,WORK/'stage-key',STAGE_NS)
    stage=m.s.decode(op)
    need(stage['scope']=='LAB_ONLY_PRIVATE_SIGNED_HOOK_BYTES' and stage['production_authorized'] is False
         and stage['request']==d['request'] and stage['source']==d['source'] and stage['vm']==d['vm']
         and stage['hashes']==d['hashes'] and stage['machine_sha256']==h(('LAB-ONLY:'+d['machine']).encode())
         and stage['boot_sha256']==h(('LAB-ONLY:'+d['normal_boot']).encode()),'previous-inert-stage-custody-does-not-match')
    code={r:read(folder/name,256<<10) for r,(name,_) in m.s.PAYLOAD.items()}
    names={m.s.PAYLOAD[r][0]:b for r,b in code.items()}
    need(all(h(v)==d['hashes']['stock_control.py' if r=='control' else m.s.PAYLOAD[r][0]] for r,v in code.items()),
         'stock-code-no-longer-matches-normal-signed-stage')
    receipt=read(folder/'receipt.json',16384);rr=m.s.decode(receipt)
    allfiles={**names,'approval.json':op,'approval.json.sig':sig}
    need(rr=={'kind':'gf3-same-host-hook-stage/1','result':'LAB_ONLY_INERT_HOOKS_STAGED','scope':stage['scope'],
              'request':d['request'],'approval_sha256':h(op),'machine_sha256':stage['machine_sha256'],'boot_sha256':stage['boot_sha256'],
              'source':d['source'],'files':{k:h(v) for k,v in allfiles.items()},'writer_authorized':False,'install_authorized':False,
              'service_start':False},'unrecognized-inert-stage-receipt')
    m.s.checked_tree(folder,{**allfiles,'receipt.json':receipt})
    return code


def guest(cmd,params):
    need(Path(__file__)==WORK/'hosted_rescue_guest.py' and stat.S_IMODE(WORK.lstat().st_mode)==0o700
         and not WORK.is_symlink() and WORK.stat().st_uid==0,'unprepared-test-only-recovery')
    raw=read(WORK/'state.json',8192);d=json.loads(raw);need(canon(d)==raw,'foreign-test-latch-state')
    boot=attested(d['vm'],d['machine']);m,stock=init_product(WORK,d['hashes'])
    if cmd=='check-normal':
        need(kernel_lineage()==d['original_kernel'],'original-normal-kernel-arguments-not-restored')
        need(get_default()==d['default'] and (os.readlink(DEFAULT) if os.path.lexists(DEFAULT) else None)==d['link']
             and h(read(GRUB,2<<20))==d['before'] and account()==(d['root_lock'],d['root_day'])
             and 'systemd.unit=' not in Path('/proc/cmdline').read_text('ascii') and boot!=d['normal_boot']
             and boot not in [read(WORK/('boot-'+i),80).decode() for i in ('1','2')],'normal-boot-or-custody-not-restored')
        try:m.rescue()
        except m.s.Refused as e:need(str(e)=='persistently-closed-rescue-default-required','wrong-normal-stock-refusal')
        else:raise Refused('normal-boot-incorrectly-passed-stock-cold-gate')
        denied=native_setup_denials(d['hashes']['gfctl-v2-setup'],d['request'])
        need(h(read(SETUP,256<<10))==d['hashes']['gfctl-v2-setup'],'private-standard-bootstrap-changed')
        cold_raw=read(WORK/'shelf'/m.BINDINGS[0],8192);cold_sig=read(WORK/'shelf'/m.BINDINGS[1],2048)
        LabCold.verify_cold_signature(cold_raw,cold_sig,LabCold.COLD_KEY,0)
        final=m.s.decode(cold_raw)
        need(final['kind']==LabCold.COLD_KIND and final['scope']==LabCold.COLD_SCOPE and final['request']==d['request'] and
             final['publishing_boot']==read(WORK/'boot-2',80).decode() and m.s.canonical(final)==cold_raw and
             read(WORK/'shelf'/m.BINDINGS[2],8192)==m.bound_files(cold_raw,cold_sig)[2],'signed-rescue-grant-not-restored')
        raw_notes=read(WORK/'signed-rescue-profile.json',4<<20);notes=json.loads(raw_notes)
        need(canon(notes)==raw_notes,'changed-physical-rescue-profile-record')
        observed=scheduler_observation(stock);live_profile=profile_notes(stock)
        need(live_profile['digest']==observed['normal_scheduler_sha256'],'normal-profile-changed-during-physical-read')
        mismatch=differing_profile(final['scheduler_sha256'],notes,live_profile)
        if mismatch is not None:raise ProfileMismatch(mismatch)
        current_sched=compare_scheduler_observations(d['original_scheduler'],observed)
        SETUP.unlink();sync(SETUP.parent)
        send({'result':'LAB_ONLY_NORMAL_RETURN','fixed_setup_denied':denied,'boot':boot,'grub_sha256':d['before'],'original_normal_default':d['default'],'scheduler_rechecked':True,'signed_rescue_scheduler_sha256':final['scheduler_sha256'],**current_sched,**d['original_kernel'],
              'root_locked_again':True,'production_authorized':False});return
    m.rescue()
    need(kernel_lineage(rescue=True)==d['original_kernel'],'rescue-original-kernel-and-console-differ')
    need(os.isatty(0) and os.ttyname(0) in ('/dev/console','/dev/ttyS0') and
         boot!=d['normal_boot'] and h(read(GRUB,2<<20))==d['rescue'],'not-the-firmware-local-rescue-console')
    # The kernel already confirmed one rescue override, PID1, closed sessions, and actual inactive services.
    need(stock.COLD_KIND=='gf3-same-host-cold-commission/3' and getattr(stock,'SCHEDULER_PROFILE',None)=='gf3-same-host-scheduler/3','different-stock-cold-policy')
    native_scheduler=stock.scheduler_inventory(rescue=True)
    need(match(r'[a-f0-9]{64}',native_scheduler),'physical-scheduler-inventory-unavailable')
    facts={'boot':boot,'vm':d['vm'],'machine':d['machine'],'source':d['source'],
           'inactive_stock_services':len(m.INACTIVE),'persistent_default':'rescue.target','scheduler_domain':'gf3-same-host-scheduler/3',**d['original_kernel']}
    shelf=WORK/'shelf';code=staged_inputs(m,d)
    ledger=SimpleNamespace(incomplete=shelf/'hold',state=shelf/'state',policy=shelf/'policy',original_menu=shelf/'original-menu',
                           entry=shelf/'entry.lock',boot_id=boot_id)
    legacy={k:shelf/'live'/k for k in ('menu','prepare','engine','control')};alias=shelf/'gfctl-alias'
    original=read(ORIGINAL/'legacy-menu',256<<10);need(h(original)==BASE_MENU,'lost-real-legacy-menu')
    class Cap(LabCold):
        MENU_WRAPPER=stock.MENU_WRAPPER
        checked_alias=staticmethod(stock.checked_alias)
        scheduler_inventory=staticmethod(stock.scheduler_inventory)
    intent={'kind':'gf3-one-host-publication-intent/2','request':d['request'],'review':h(canon({k:d[k] for k in ('hashes','source','vm','machine')})),
            'menu_sha256':BASE_MENU}
    def grant(t):
        return {'kind':LabCold.COLD_KIND,'scope':SCOPE,'request':d['request'],'review':intent['review'],
                'menu_sha256':intent['menu_sha256'],'scheduler_sha256':native_scheduler,
                'publishing_boot':boot,'issued':t,'expires':t+300}
    if cmd=='challenge':
        native_setup_denials(d['hashes']['gfctl-v2-setup'],d['request'])
        send({'result':'LAB_ONLY_COLD_CHALLENGE','facts':facts,'grant':grant(int(time.time()))});return
    if cmd in ('cut','resume'):
        need(len(params)==2 and match(r'[0-9]{10}',params[0]) and match(r'[A-Za-z0-9=+/]{100,2800}',params[1]),'bad-test-console-request')
        t=int(params[0]);record=grant(t);r=m.s.canonical(record);sig=base64.b64decode(params[1],validate=True)
        LabCold.verify_cold_signature(r,sig,LabCold.COLD_KEY,0)
        need(t<=int(time.time())<t+300 and stock.scheduler_inventory(rescue=True)==native_scheduler,'expired-test-cold-signature')
        prior,gs,prev=m.pending(LabCold,ledger,intent);first=cmd=='cut'
        need((first and prior is None and not gs and prev==(None,None,None)) or
             (not first and prior is not None and len(gs)==1 and prev[0:2]==m.bound_files(m.s.canonical(gs[0]['cold']),gs[0]['signature'].encode())[:2]
              and prev[2] is None and gs[0]['cold']['publishing_boot']!=boot and read(WORK/'boot-1',80).decode()==gs[0]['cold']['publishing_boot']),
             'old-boot-inert-receipt-not-observed')
        review={'kind':'gf3-private-existing-v1-review/1','source':d['source'],'input_sha256':intent['review'],
                'menu':BASE_MENU,'hooks':{k:h(v) for k,v in code.items()}}
        initial_state={'kind':'gf3-private-existing-v1-state/1','owner':'v1','generation':0,'active':None,'requests':{},
                       'production_authorized':False,'review':intent['review']}
        def witness(phase):
            if first and phase=='cold-signature':
                # Physical process loss precisely after the second real binding write, during *stock* publish.
                need(ledger.incomplete.is_file() and all(m.slot(legacy[k])==v for k,v in code.items())
                     and m.slot(ledger.original_menu)==original and m.slot(legacy['menu'])==stock.MENU_WRAPPER
                     and m.slot(ledger.state)==m.s.canonical(initial_state) and m.slot(shelf/m.BINDINGS[2]) is None,
                     'actual-private-hook-effects-not-yet-at-interruption')
                initial(WORK/'boot-1',boot.encode())
                send({'result':'LAB_ONLY_PARTIAL_COMMISSION_HELD','facts':facts,'signed_slots':2,'partial_on_disk':True})
                time.sleep(120);raise Refused('expected-physical-reset-not-observed')
        with held(stock) as stable:
            need(m.pending(Cap,ledger,intent)==(prior,gs,prev),'private-cold-custody-changed')
            m._publish_hooks_locked(Cap,ledger,code,original,True,review,initial_state,intent,record,r,sig,stable,time.time,witness,
                                    legacy=legacy,alias=alias)
        vals=m.bound_files(r,sig)
        need(not first and not os.path.lexists(ledger.incomplete) and all(m.slot(shelf/n,8192)==v for n,v in zip(m.BINDINGS,vals))
             and m.slot(ledger.original_menu)==original and all(m.slot(legacy[k])==v for k,v in code.items()),
             'common-product-hooks-and-slots-not-complete')
        sealed_profile=profile_notes(stock,rescue=True)
        need(sealed_profile['digest']==record['scheduler_sha256'],'persisted-cold-profile-does-not-match-signed-grant')
        initial(WORK/'signed-rescue-profile.json',canon(sealed_profile));initial(WORK/'boot-2',boot.encode())
        send({'result':'LAB_ONLY_RECOVERED_WITH_NEW_SIGNED_GRANT','facts':facts,'sealed_slots':3,'distinct_grants':2});return
    need(cmd=='normal' and not params and read(WORK/'boot-2',80).decode()==boot and
         not os.path.lexists(ledger.incomplete),'new-signed-lab-recovery-not-confirmed')
    r=read(WORK/'shelf'/m.BINDINGS[0],8192);sig=read(WORK/'shelf'/m.BINDINGS[1],2048)
    LabCold.verify_cold_signature(r,sig,LabCold.COLD_KEY,0)
    dat=m.s.decode(r);need(dat['publishing_boot']==boot and dat==grant(dat['issued']) and
          m.bound_files(r,sig)[2]==read(WORK/'shelf'/m.BINDINGS[2],8192),'wrong-recovery-grant-before-normal')
    was=read(WORK/'normal-grub',2<<20);need(h(was)==d['before'] and h(rescue_config(was))==d['rescue'],'lost-original-grub-custody')
    replace_grub(was,rescue_config(was),d['mode'])
    need(DEFAULT.is_symlink() and DEFAULT.resolve(strict=True)==Path(TARGET),'changed-rescue-default')
    if d['link'] is None:
        DEFAULT.unlink();sync(DEFAULT.parent)
    else:
        candidate=DEFAULT.with_name('.gf3-synthetic-normal-'+d['request']);os.symlink(d['link'],candidate)
        os.replace(candidate,DEFAULT);sync(DEFAULT.parent)
    shadow_lock(d)
    send({'result':'LAB_ONLY_RESTORED_EXACT_PREVIOUS_BOOT','boot':boot,'production_authorized':False})

def main():
    os.umask(0o077)
    try:
        need(len(sys.argv)>=2,'no-typed-guest-phase')
        if sys.argv[1:] == ['arm']:
            b=sys.stdin.buffer.read(16385);need(0<len(b)<=16384,'unknown-arm-payload');arm(json.loads(b))
        else:guest(sys.argv[1],sys.argv[2:])
        return 0
    except ProfileMismatch as e:
        send({'result':'LAB_ONLY_SIGNED_RESCUE_NORMAL_DIFFER','reason':'signed-rescue-profile-differs-on-normal',
              'production_authorized':False,'difference':e.report});return 3
    except Exception as e:
        # Never publish exception details, remote stdout, bootstrap inputs, account facts, or credentials.
        code=str(e) if isinstance(e,(Refused,)) and match(r'[a-z-]{1,90}',str(e)) else 'stock-gate-or-local-operation-refused'
        known={'hosted_rescue_guest.py':'guest','commission.py':'commission','stock_control.py':'control',
               'stage.py':'stage','manifest.py':'manifest','gfctl-v2-setup':'setup'}
        tb=e.__traceback__;site=None
        while tb:
            frame=tb.tb_frame.f_code;name=known.get(Path(frame.co_filename).name)
            if name and frame.co_name not in ('need','require','refuse','__init__') and 1<=tb.tb_lineno<=10000:
                site={'module':name,'line':tb.tb_lineno}
            tb=tb.tb_next
        send({'result':'LAB_ONLY_COLD_REFUSED','reason':code,'site':site});return 3

if __name__=='__main__':raise SystemExit(main())
