"""One disposable Ubuntu guest only. Real kernel/systemd scheduler scan; no production installer/keys/data."""
import hashlib, importlib.util, json, os, re, secrets, sqlite3, subprocess, sys, time
from pathlib import Path
from types import SimpleNamespace
R=Path('/var/lib/gfctl-scheduler-kvm-lab')
MARKER=Path('/etc/gfctl-scheduler-kvm-disposable')
T=Path('/etc/systemd/system/snap.certbot.renew.timer')
S=T.with_suffix('.service')
W=T.parent/'timers.target.wants'/T.name
G=Path('/boot/grub/grub.cfg')
STATE=R/'phase'
TIMER=b"""[Unit]
# Auto-generated, DO NOT EDIT
Description=Timer renew for snap application certbot.renew
Requires=snap-certbot-7001.mount
After=snap-certbot-7001.mount
X-Snappy=yes

[Timer]
Unit=snap.certbot.renew.service
OnCalendar=*-*-* 08:35
OnCalendar=*-*-* 14:25

[Install]
WantedBy=timers.target
"""
NEW=TIMER.replace(b'08:35',b'02:08').replace(b'14:25',b'21:37')
def need(x,key):
    if not x:raise RuntimeError(key)
def sha(b):return hashlib.sha256(b).hexdigest()
def canon(d):return json.dumps(d,sort_keys=True,separators=(',',':'),ensure_ascii=True,allow_nan=False).encode()+b'\n'
def cmd(*args,check=True,stdin=None):return subprocess.run(args,capture_output=True,check=check,input=stdin,timeout=45,env={'PATH':'/usr/bin:/usr/sbin:/bin:/sbin','LC_ALL':'C'})
def put(path,data,mode=0o600):
    n=path.with_name(path.name+'.new')
    with n.open('xb') as f:f.write(data);os.fchmod(f.fileno(),mode);f.flush();os.fsync(f.fileno())
    os.replace(n,path)
    fd=os.open(path.parent,os.O_DIRECTORY);os.fsync(fd);os.close(fd)
def assert_lab():
    need(os.geteuid()==0 and MARKER.is_file() and re.fullmatch('[a-f0-9-]{36}\n',MARKER.read_text()) and
         Path('/sys/class/dmi/id/product_uuid').read_text().lower()==MARKER.read_text() and
         cmd('/usr/bin/systemd-detect-virt','--vm').stdout.strip() in (b'kvm',b'qemu') and
         {p.name for p in Path('/sys/class/net').iterdir()}=={'lo'} and
         Path('/etc/gfctl-disposable.json').is_file() and not Path('/opt/gf').exists(),'disposable-kvm-no-nic-required')
def boot_id():return Path('/proc/sys/kernel/random/boot_id').read_text().strip()
def phase(p):put(STATE,str(p).encode())
def root_record():
    fields=cmd('/usr/bin/getent','shadow','root').stdout.decode('ascii').strip().split(':')
    need(len(fields)==9 and fields[0]=='root','unexpected-disposable-shadow')
    return fields[1],fields[2]
def prepare_rescue_account():
    passwd,day=root_record()
    need(passwd in ('!','!!','*','!*') and re.fullmatch(r'[0-9]{0,6}',day),'fresh-disposable-root-must-be-locked')
    put(R/'root-lock.json',canon([passwd,day]))
    # Fresh in-guest-only random password. Neither host nor logs receive it; no NIC, no external ingress.
    cmd('/usr/sbin/chpasswd',stdin=('root:'+secrets.token_urlsafe(36)+'\n').encode())
def restore_rescue_account():
    passwd,day=json.loads((R/'root-lock.json').read_bytes())
    cmd('/usr/sbin/usermod','-p',passwd,'root');cmd('/usr/bin/chage','-d',day or '-1','root')
    need(root_record()==(passwd,day),'original-root-lock-not-restored')
def real_normal_transient_root(c3):
    if c3.TRANSIENT.exists():return
    # unit_make_transient creates the root lazily on the pinned Ubuntu. A real, finished harmless
    # ephemeral unit may initialize it on a VM without Docker. Never fabricate the directory.
    cmd('/usr/bin/systemd-run','--unit=gfctl-scheduler-lab-warm.service','--wait','--collect','/usr/bin/true')
    until=time.monotonic()+15
    while time.monotonic()<until:
        if c3.TRANSIENT.is_dir() and not (c3.TRANSIENT/'gfctl-scheduler-lab-warm.service').exists():return
        time.sleep(.2)
    raise RuntimeError('transient-root-not-created-and-collected')
def reboot(rescue,n):
    raw=G.read_text()
    def rewrite(m):
        line=re.sub(r'(?<=\s)(?:console|systemd.unit)=[^\s]+','',m.group(0))
        return line+' console=tty1'+(' systemd.unit=rescue.target' if rescue else ' console=ttyS0')
    v,count=re.subn(r'^\s*linux(?:efi)?[ \t][^\n]+',rewrite,raw,flags=re.M)
    need(1<=count<=32,'unsupported-pinned-grub-config')
    p=G.with_name('gfctl-lab-grub.check');put(p,v.encode(),0o600);cmd('/usr/bin/grub-script-check',str(p))
    put(G,v.encode(),0o600);p.unlink()
    cmd('/usr/bin/systemctl','set-default','rescue.target' if rescue else 'multi-user.target');phase(n)
    os.sync();cmd('/usr/bin/systemctl','reboot')
def setup():
    assert_lab()
    need(not STATE.exists() and not T.exists() and not S.exists(),'nonfresh-lab')
    R.chmod(0o700)
    # This is a fixed synthetic timer fixture, not a real Certbot certificate action.
    # No actual production hostname, credential, service binary or network is present.
    put(T,TIMER,0o644);put(S,b'[Unit]\nDescription=LAB synthetic certbot renewal target\n[Service]\nType=oneshot\nExecStart=/usr/bin/true\n',0o644)
    mount=T.parent/'snap-certbot-7001.mount'
    Path('/snap/certbot/7001').mkdir(parents=True,exist_ok=True)
    put(mount,b'[Mount]\nWhat=tmpfs\nWhere=/snap/certbot/7001\nType=tmpfs\nOptions=ro,nosuid,nodev,noexec,size=1048576\n',0o644)
    W.parent.mkdir(exist_ok=True);W.symlink_to(T)
    # Real SQLite/media and a true bind-mount readback, explicitly synthetic (not live GF3).
    (R/'data').mkdir();(R/'mirror').mkdir()
    with sqlite3.connect(R/'data/SQLite.db') as c:
        c.execute('create table business(id integer primary key,value text)');c.execute("insert into business values(1,'lab-original')")
    put(R/'data/one.gif',b'GIF89a-LAB-SYNTHETIC')
    program=T.parent/'gfctl-scheduler-kvm-lab.service'
    put(program,('[Unit]\nDescription=Disposable no-network test worker\nAfter=local-fs.target\n[Service]\nType=simple\nExecStart=/usr/bin/python3 -ISB '+str(R/'guest.py')+'\n[Install]\nWantedBy=multi-user.target rescue.target\n').encode(),0o644)
    for target in ('multi-user','rescue'):
        p=T.parent/(target+'.target.wants');p.mkdir(exist_ok=True);(p/program.name).symlink_to(program)
    cmd('/usr/bin/systemctl','daemon-reload');reboot(False,1)
def mod(n):
    p=R/(n+'.py');sp=importlib.util.spec_from_file_location(n,p);m=importlib.util.module_from_spec(sp);sp.loader.exec_module(m);return m
def data_identity():
    d=R/'data';db=d/'SQLite.db'
    cmd('/usr/bin/mount','-o','bind,ro,nosuid,nodev,noexec',str(d),str(R/'mirror'))
    target=R/'mirror';opts=cmd('/usr/bin/findmnt','-n','-o','OPTIONS','-M',str(target)).stdout.decode().strip().split(',')
    need({'ro','nosuid','nodev','noexec'}<=set(opts) and (target/'SQLite.db').stat().st_ino==db.stat().st_ino,'real-mirror-not-read-only')
    with sqlite3.connect('file:'+str(target/'SQLite.db')+'?mode=ro',uri=True) as c:
        need(c.execute('pragma integrity_check').fetchall()==[('ok',)] and c.execute('select * from business').fetchall()==[(1,'lab-original')],'sqlite-fixture-damaged')
    return {'db':sha(db.read_bytes()),'media':sha((d/'one.gif').read_bytes()),'inode':[db.stat().st_dev,db.stat().st_ino],
            'mirror_readonly':True}
def scan(c3,c4,rescue):
    # All real stock roots, actual PID1 queries/kernel cgroups, no scheduler mocks.
    until=time.monotonic()+120
    while True:
        try:
            old=c3._scheduler_inventory_rows(rescue=rescue);new=c4._scheduler_inventory_rows(rescue=rescue)
            return c3.scheduler_profile_digest(old),c4.scheduler_profile_digest(new),old
        except (c3.Refused,c4.Refused,FileNotFoundError,ProcessLookupError):
            if time.monotonic()>=until:raise
            time.sleep(2)
def sign(port,domain,body):
    import base64
    port.write(canon({'event':'challenge','purpose':domain,'body':base64.b64encode(body).decode()}))
    ans=json.loads(port.readline(4096));need(ans.keys()=={'signature'},'wrong-LAB-host-response')
    return base64.b64decode(ans['signature'],validate=True)
def main():
    assert_lab()
    c3,c4=mod('v3'),mod('v4')
    need(c3.COLD_KIND.endswith('/3') and c4.COLD_KIND.endswith('/4') and c4.SUCCESSOR_KIND.endswith('/1') and
         sha((R/'v3.py').read_bytes())==c4.PREDECESSOR_CONTROL,'exact-source-check')
    fd=os.open('/dev/virtio-ports/org.gfctl.scheduler.audit',os.O_RDWR|os.O_NOCTTY)
    with os.fdopen(fd,'r+b',buffering=0) as port:
        try:
            n=int(STATE.read_bytes());rescue=n==2
            words=Path('/proc/cmdline').read_text().split();cons=[s for s in words if s.startswith('console=')]
            need(cons==(['console=tty1'] if rescue else ['console=tty1','console=ttyS0']) and
                 ('systemd.unit=rescue.target' in words)==rescue,'wrong-real-kernel-console')
            if not rescue:real_normal_transient_root(c3)
            identity=data_identity()
            if n==1:put(R/'seed.json',canon(identity))
            else:need(json.loads((R/'seed.json').read_bytes())==identity,'synthetic-data-or-inode-changed')
            h3,h4,rows=scan(c3,c4,rescue);boot=boot_id()
            # Prove original normal->rescue differs only by real serial target creation; current
            # rescue->normal also has the controlled, exact two OnCalendar substitutions.
            if n==1:
                put(R/'normal1.json',canon({'old':h3,'new':h4,'boot':boot,'rows':rows}))
                port.write(canon({'event':'normal-before','domain3':h3,'domain4':h4,'boot':boot}))
                prepare_rescue_account();reboot(True,2);return
            b=json.loads((R/'normal1.json').read_bytes());need(b['boot']!=boot and b['new']==h4,'new-projection-not-stable')
            kpub=(R/'site.pub').read_bytes()
            def verify(raw,sig,who,ns):
                allowed=R/'allowed';put(allowed,(who+' namespaces="'+ns+'" ').encode()+kpub)
                q=R/'signature';put(q,sig)
                need(cmd('/usr/bin/ssh-keygen','-Y','verify','-I',who,'-n',ns,'-f',str(allowed),'-s',str(q),stdin=raw,check=False).returncode==0,'bad-LAB-SSHSIG')
            if n==2:
                need(b['old']!=h3 and T.read_bytes()==TIMER,'original-v3-did-not-observe-real-console-drift')
                body=canon({'kind':'LAB_ONLY_HISTORICAL_COLD_PROFILE/1','old':h3,'projection':h4,'boot':boot})
                sig=sign(port,'gfctl-lab-v3-cold-profile',body);verify(body,sig,'gfctl-lab-site','gfctl-lab-v3-cold-profile')
                put(R/'cold.json',body);put(R/'cold.sig',sig);put(R/'cold-rows.json',canon(rows))
                put(T,NEW,0o644)
                port.write(canon({'event':'cold-signed','domain3':h3,'domain4':h4,'boot':boot,'cold_sha256':sha(body)}))
                restore_rescue_account();reboot(False,3);return
            raw=(R/'cold.json').read_bytes();cold=json.loads(raw);verify(raw,(R/'cold.sig').read_bytes(),'gfctl-lab-site','gfctl-lab-v3-cold-profile')
            need(boot!=cold['boot'] and h3!=cold['old'] and cold['projection']==h4 and T.read_bytes()==NEW,'actual-timer-drift-not-observed')
            # Independent replay: modify only the two exact timer/link bytes and two console rows.
            rows3=json.loads((R/'cold-rows.json').read_bytes())
            by={r[0]:r for r in rows};d=str(c4.GETTY_GENERATED/'getty.target.wants');l=d+'/serial-getty@ttyS0.service'
            need(d in by and l in by and by[l][2]==str(c4.GETTY_TEMPLATE),'missing-real-generated-serial-edge')
            expected=[r[:-1]+[sha(TIMER)] if r[0] in {str(T),str(W)} else r for r in rows if r[0] not in {d,l}]
            need(expected==rows3 and c3.scheduler_profile_digest(expected)==cold['old'],'additional-change-not-explained')
            if n==3:
                body=canon({'kind':'LAB_ONLY_SUCCESSOR_PROFILE/1','cold_sha256':sha(raw),'normal_v3':h3,'stable_v4':h4,'boot':boot,'data':identity})
                sig=sign(port,'gfctl-lab-v4-normal-successor-profile',body);verify(body,sig,'gfctl-lab-site','gfctl-lab-v4-normal-successor-profile')
                put(R/'successor.json',body);put(R/'successor.sig',sig)
                port.write(canon({'event':'normal-signed','domain3':h3,'domain4':h4,'boot':boot,'successor_sha256':sha(body)}))
                reboot(False,4);return
            need(n==4,'unknown-LAB-phase')
            body=(R/'successor.json').read_bytes();g=json.loads(body);verify(body,(R/'successor.sig').read_bytes(),'gfctl-lab-site','gfctl-lab-v4-normal-successor-profile')
            need(g['boot']!=boot and g['normal_v3']==h3 and g['stable_v4']==h4 and g['cold_sha256']==sha(raw) and g['data']==identity,'successor-reboot-proof-failed')
            port.write(canon({'event':'complete','domain3':h3,'domain4':h4,'boot':boot,'result':'KVM_STOCK_SCHEDULER_AND_SYNTHETIC_DATA_ONLY',
                              'real_reboots':3,'physical_db_marker_unchanged':True,'mirror_readonly':True,'native_install_qualified':False,
                              'gf3_workload_qualified':False,'production_authorized':False,'synthetic_certbot_timer':True}))
        except Exception as fault:
            # fixed class/line only; no scheduler command contents or private paths.
            import traceback
            lines=[t.lineno for t in traceback.extract_tb(fault.__traceback__) if t.filename==__file__]
            port.write(canon({'event':'refused','phase':STATE.read_text()[:2],'class':type(fault).__name__,'line':lines[-1] if lines else 0}))
            raise
if __name__=='__main__':
    setup() if sys.argv[1:]==['setup'] else main()
