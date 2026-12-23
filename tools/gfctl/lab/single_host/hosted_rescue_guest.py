"""Private KVM-only cold-resume qualification. Never installed or included in the product.
The test shelves below contain no v1, live app, DB, GF3 hook, release or production key.
Only original product write_slot/pending/bound_files/rescue are exercised. No host bypass.
"""
import base64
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
FILES=('gfctl-v2-setup','commission.py','manifest.py','stage.py','stock_control.py','hosted_rescue_guest.py')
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
            body=re.sub(rb'(?<=[ \t])(?:console|systemd.unit)=[^ \t\n]+',b'',line.rstrip())
            line=body+b' console=ttyS1,115200n8 systemd.unit=rescue.target\n';n+=1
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
        ('cold-status','--request',request),('operator-plan',),('operator-place','--confirm',dig)]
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
         and set(d)=={'vm','machine','normal_boot','hashes','source','key','request','password'},'unknown-arm-context')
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
    initial_sched=stock.scheduler_inventory()
    need(match(r'[a-f0-9]{64}',initial_sched),'unknown-disposable-normal-schedulers')
    default=get_default();need(default in ('multi-user.target','graphical.target'),'unknown-normal-default')
    link=None
    if os.path.lexists(DEFAULT):
        need(DEFAULT.is_symlink() and DEFAULT.lstat().st_uid==0 and DEFAULT.resolve(strict=True)==Path('/usr/lib/systemd/system')/default,'unknown-default-override')
        link=os.readlink(DEFAULT)
    old=read(GRUB,2<<20);new=rescue_config(old);mode=stat.S_IMODE(GRUB.lstat().st_mode)
    locked,day=account()
    need(locked in ('!','!!','*','!*') and match(r'[0-9]{0,6}',day),'disposable-test-requires-originally-locked-root')
    private={'vm':d['vm'],'machine':d['machine'],'normal_boot':boot,'hashes':d['hashes'],'source':d['source'],'request':d['request'],
             'default':default,'link':link,'root_lock':locked,'root_day':day,'mode':mode,'before':h(old),'rescue':h(new),'initial_sched':initial_sched}
    WORK.mkdir(mode=0o700);(WORK/'shelf').mkdir(mode=0o700)
    for n in FILES:initial(WORK/n,read(MEDIA/n,256<<10))
    need(not os.path.lexists(SETUP) and not os.path.lexists(STOCK_KIT),'foreign-standard-kit-or-setup')
    pk.write_slot(SETUP,read(MEDIA/'gfctl-v2-setup',256<<10),0o700,None)
    native_setup_denials(d['hashes']['gfctl-v2-setup'],d['request'])
    initial(WORK/'normal-grub',old);initial(WORK/'state.json',canon(private))
    initial(WORK/'test-key',(WHO+' namespaces="'+NS+'" '+d['key']+'\n').encode())
    run('/usr/sbin/chpasswd',body=('root:'+d['password']+'\n').encode())
    run('/usr/bin/systemctl','set-default','rescue.target')
    need(DEFAULT.is_symlink() and DEFAULT.resolve(strict=True)==Path(TARGET),'persistent-rescue-default-did-not-set')
    replace_grub(new,old,mode)
    send({'result':'LAB_ONLY_NORMAL_CHECKPOINT','boot':boot,'source':d['source'],'vm':d['vm'],'grub_sha256':h(old),
          'isolated_root_console_only':True,'production_authorized':False})

class LabCold:
    COLD_KIND='gf3-cold-private-probe/1'
    COLD_SCOPE=SCOPE
    COLD_KEY=WORK/'test-key'
    @staticmethod
    def verify_cold_signature(raw,sig,key,uid):
        # Distinct key/principal/namespace never accepted by the production commissioner.
        need(uid==0 and key==WORK/'test-key' and len(sig)<=2048
             and read(key,512).startswith((WHO+' namespaces="'+NS+'" ').encode()),'wrong-test-signature-role')
        with tempfile.TemporaryFile(dir=WORK/'shelf') as f:
            f.write(sig);f.flush()
            v=subprocess.run(('/usr/bin/ssh-keygen','-Y','verify','-I',WHO,'-n',NS,
                 '-f',str(key),'-s',f'/proc/self/fd/{f.fileno()}'),input=raw,pass_fds=(f.fileno(),),
                 stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=8,cwd='/',env={'LC_ALL':'C','PATH':'/usr/bin:/bin'})
            need(v.returncode==0,'bad-synthetic-cold-signature')

def guest(cmd,params):
    need(Path(__file__)==WORK/'hosted_rescue_guest.py' and stat.S_IMODE(WORK.lstat().st_mode)==0o700
         and not WORK.is_symlink() and WORK.stat().st_uid==0,'unprepared-test-only-recovery')
    raw=read(WORK/'state.json',8192);d=json.loads(raw);need(canon(d)==raw,'foreign-test-latch-state')
    boot=attested(d['vm'],d['machine']);m,stock=init_product(WORK,d['hashes'])
    if cmd=='check-normal':
        need(get_default()==d['default'] and (os.readlink(DEFAULT) if os.path.lexists(DEFAULT) else None)==d['link']
             and h(read(GRUB,2<<20))==d['before'] and account()==(d['root_lock'],d['root_day'])
             and 'systemd.unit=' not in Path('/proc/cmdline').read_text('ascii') and boot!=d['normal_boot']
             and boot not in [read(WORK/('boot-'+i),80).decode() for i in ('1','2')],'normal-boot-or-custody-not-restored')
        try:m.rescue()
        except m.s.Refused as e:need(str(e)=='persistently-closed-rescue-default-required','wrong-normal-stock-refusal')
        else:raise Refused('normal-boot-incorrectly-passed-stock-cold-gate')
        denied=native_setup_denials(d['hashes']['gfctl-v2-setup'],d['request'])
        need(h(read(SETUP,256<<10))==d['hashes']['gfctl-v2-setup'],'private-standard-bootstrap-changed')
        SETUP.unlink();sync(SETUP.parent)
        send({'result':'LAB_ONLY_NORMAL_RETURN','fixed_setup_denied':denied,'boot':boot,'grub_sha256':d['before'],'original_normal_default':d['default'],'scheduler_rechecked':match(r'[a-f0-9]{64}',stock.scheduler_inventory()),
              'root_locked_again':True,'production_authorized':False});return
    m.rescue()
    need(os.isatty(0) and os.ttyname(0) in ('/dev/console','/dev/ttyS1') and
         boot!=d['normal_boot'] and h(read(GRUB,2<<20))==d['rescue'],'not-the-firmware-local-rescue-console')
    # The kernel already confirmed one rescue override, PID1, closed sessions, and actual inactive services.
    native_scheduler=stock.scheduler_inventory(rescue=True)
    need(match(r'[a-f0-9]{64}',native_scheduler),'physical-scheduler-inventory-unavailable')
    facts={'boot':boot,'vm':d['vm'],'machine':d['machine'],'source':d['source'],
           'inactive_stock_services':len(m.INACTIVE),'persistent_default':'rescue.target'}
    ledger=SimpleNamespace(incomplete=WORK/'shelf/hold',state=WORK/'shelf/unused')
    intent={'kind':'gf3-one-host-publication-intent/2','request':d['request'],'review':h(canon({k:d[k] for k in ('hashes','source','vm','machine')})),
            'menu_sha256':h(b'private-rescue-canary-not-a-legacy-menu')}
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
        gs.append({'cold':record,'signature':sig.decode('ascii')});m.write_slot(ledger.incomplete,m.s.canonical({**intent,'grants':gs}),0o600,prior)
        vals=m.bound_files(r,sig)
        for i,n in enumerate(m.BINDINGS[:2] if first else m.BINDINGS):m.write_slot(WORK/'shelf'/n,vals[i],0o600,prev[i])
        if first:
            initial(WORK/'boot-1',boot.encode())
            send({'result':'LAB_ONLY_PARTIAL_COMMISSION_HELD','facts':facts,'signed_slots':2,'partial_on_disk':True})
            # The controller physically resets QEMU while this actual process is still alive.
            time.sleep(120);raise Refused('expected-physical-reset-not-observed')
        need(all(m.slot(WORK/'shelf'/n,8192)==v for n,v in zip(m.BINDINGS,vals)),
             'common-product-slots-not-complete')
        ledger.incomplete.unlink();m.s.syncdir(ledger.incomplete.parent)
        initial(WORK/'boot-2',boot.encode())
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
    except Exception as e:
        # Never publish exception details, remote stdout, bootstrap inputs, account facts, or credentials.
        code=str(e) if isinstance(e,(Refused,)) and match(r'[a-z-]{1,90}',str(e)) else 'stock-gate-or-local-operation-refused'
        send({'result':'LAB_ONLY_COLD_REFUSED','reason':code});return 3

if __name__=='__main__':raise SystemExit(main())
