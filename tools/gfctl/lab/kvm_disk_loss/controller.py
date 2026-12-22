"""Disposable GitHub-only, three actual QEMU/KVM domains. No external host, credentials or URLs as input."""
from __future__ import annotations
import base64,contextlib,grp,hashlib,ipaddress,json,os,pwd,re,secrets,shutil,signal,socket,stat,subprocess,sys,time,urllib.request,uuid
from pathlib import Path
H=Path(__file__).resolve().parent
REPO=H.parents[3];T=Path('/home/runner/work/_temp/gfctl-host-kvm-dr')
STOCK=Path('/home/runner/work/_temp/gfctl-dr-stock-inputs')
STOCK_BRANCH='refs/heads/codex/gf3-r4-lab-1221-a7'
PLANNED=os.environ.get('GF3_PLANNED_MOVE')=='1'
NS='gf3dr0'; HOST='192.0.2.1'; ROLES={'a':('192.0.2.11','tap-a',55111),'b':('192.0.2.12','tap-b',55112),'storage':('192.0.2.13','tap-s',55113)}
UP='https://cloud-images.ubuntu.com/releases/resolute/release-20261212/'
IMG='ubuntu-26.04-server-cloudimg-amd64.img';PIN='3deac6366b7ab3a2f0c60e96292362ec707ea245c8a5d3cbdff02f5afaa6f1c0'
def require(v,s):
    if not v:raise RuntimeError(s)
def run(*a,bytes_=None,timeout=160,check=True):
    return subprocess.run(list(map(str,a)),stdin=subprocess.DEVNULL if bytes_ is None else None,input=bytes_,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=timeout,check=check)
def sudo(*args,**kwargs):return run('sudo','-n',*args,**kwargs)
def proc_ns(*args,kvm=False):
    # A transient desktop-style uaccess ACL can disappear between guest boots. Scope the distro's
    # actual kvm GID to these unprivileged QEMU processes; do not make the device globally writable,
    # add any user to groups or run a guest emulator as root.
    if kvm:
        group=grp.getgrnam('kvm').gr_gid
        st=Path('/dev/kvm').stat();require(st.st_gid==group and stat.S_ISCHR(st.st_mode) and st.st_mode&0o060==0o060,
                                          'kernel device must already grant the distro kvm group')
        groups=['--groups='+str(group),'--no-new-privs']
    else:groups=['--init-groups']
    return ['sudo','-n','ip','netns','exec',NS,'setpriv','--reuid='+str(os.geteuid()),'--regid='+str(os.getegid()),*groups,'--',*map(str,args)]
def sha(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def write(p,data,mode=0o600):
    if not isinstance(data,bytes):data=data.encode()
    with p.open('xb') as f:f.write(data)
    p.chmod(mode)
def packed(doc):return json.dumps(doc,sort_keys=True,separators=(',',':')).encode()+b'\n'
def fresh(d):d.mkdir(mode=0o700)
def quick(a,b):return run(*a,timeout=b)
def copy(src,dst):shutil.copyfile(src,dst);dst.chmod(0o600)
def newkey(path):
    run('ssh-keygen','-q','-t','ed25519','-N','','-f',path);return ' '.join((path.with_suffix('.pub')).read_text().split()[:2])
def get(name,max_):
    with urllib.request.urlopen(UP+name,timeout=100) as response,(T/name).open('xb') as f:
        require(response.geturl()==UP+name,'unapproved image redirect');n=0
        while buf:=response.read(1<<20):
            n+=len(buf);require(n<=max_,'input exceeds image bound');f.write(buf)
        require(n>0,'empty official image')
def authenticated_image():
    for x in ('SHA256SUMS','SHA256SUMS.gpg'):get(x,1<<20)
    s=run('gpgv','--keyring','/usr/share/keyrings/ubuntu-cloudimage-keyring.gpg','--status-fd','1',T/'SHA256SUMS.gpg',T/'SHA256SUMS')
    require(b'[GNUPG:] VALIDSIG D2EB44626FDDC30B513D5BB71A5D6C4C7DB87C81 ' in s.stdout,'unapproved Canonical image signer')
    require([l for l in (T/'SHA256SUMS').read_text().splitlines() if l.endswith(' *'+IMG)]==[PIN+' *'+IMG],'not signed Canonical pinned image')
    get(IMG,1250<<20);require(sha(T/IMG)==PIN,'wrong Canonical Ubuntu image')
def qmp(path,action,args=None):
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(4);s.connect(str(path));f=s.makefile('rwb',buffering=0);require('QMP' in json.loads(f.readline(32768)),'unexpected monitor')
        for nr,(cmd,ar) in enumerate((('qmp_capabilities',{}),(action,args or {})),1):
            f.write(packed({'execute':cmd,'arguments':ar,'id':nr}))
            for _ in range(32):
                data=json.loads(f.readline(262144))
                if data.get('id')==nr:
                    require('return' in data,'monitor refused '+cmd);break
            else:raise RuntimeError('no bounded QEMU result')
        return data['return']
def network():
    # A standalone bridge in an empty namespace. No uplink, routing between domains only.
    require(not Path('/run/netns',NS).exists(),'pre-existing network')
    sudo('ip','netns','add',NS)
    for args in (('link','set','lo','up'),('link','add','br-dr','type','bridge'),('addr','add',HOST+'/24','dev','br-dr'),('link','set','br-dr','up')):
        sudo('ip','-n',NS,*args)
    for _,tap,_ in ROLES.values():
        sudo('ip','netns','exec',NS,'ip','tuntap','add','dev',tap,'mode','tap','user',pwd.getpwuid(os.geteuid()).pw_name)
        sudo('ip','-n',NS,'link','set',tap,'master','br-dr');sudo('ip','-n',NS,'link','set',tap,'up')
    verify_net()
def verify_net():
    n=json.loads(sudo('ip','-n',NS,'-j','link','show').stdout)
    require({x['ifname'] for x in n}=={'lo','br-dr',*[x[1] for x in ROLES.values()]},'foreign link on isolated network')
    for family in ('-4','-6'):require(not sudo('ip','-n',NS,family,'route','show','default').stdout,'namespace has an uplink')
def provision_signing():
    d=T/'issuer';fresh(d)
    run('gpg','--no-options','--homedir',d,'--batch','--pinentry-mode','loopback','--passphrase','','--quick-generate-key','GF3 one-use KVM component <nobody@invalid>','ed25519','sign','1d')
    fpr=next(l.split(':')[9] for l in run('gpg','--no-options','--homedir',d,'--with-colons','--list-keys').stdout.decode().splitlines() if l.startswith('fpr:'))
    pub=run('gpg','--no-options','--homedir',d,'--batch','--export').stdout
    return fpr,base64.b64encode(pub).decode()
def sign(p):
    run('gpg','--no-options','--homedir',T/'issuer','--batch','--pinentry-mode','loopback','--passphrase','','--detach-sign','--output',str(p)+'.sig',p)

class PhysicalEvidence:
    """Signed readback of lab component effects, with no migration admission or writer lease."""
    def __init__(self,a,b,storage,pub,fpr):
        self.dir=T/'physical-evidence';fresh(self.dir)
        self.public=self.dir/'observer.gpg';write(self.public,base64.b64decode(pub,validate=True))
        self.fingerprint=fpr
        candidate=run('git','-C',REPO/'candidate' if os.environ.get('GITHUB_REF')==STOCK_BRANCH else REPO,
                      'rev-parse','HEAD').stdout.decode().strip()
        self.binding=dict(run=a.runid,candidate=candidate,source_vm=a.vm,source_disk=a.disk,destination_vm=b.vm,
                          destination_disk=b.disk,storage_vm=storage.vm,storage_disk=storage.disk)
        self.digests=[]

    def append(self,stage,facts):
        from datetime import datetime,timezone
        path=self.dir/(stage+'.json')
        value=dict(kind='gfctl-hosted-physical-component-v1',stage=stage,**self.binding,
                   previous_evidence_sha256=self.digests[-1] if self.digests else None,
                   observed_at=datetime.now(timezone.utc).isoformat(),observations=facts)
        with path.open('xb') as handle:
            handle.write(packed(value));handle.flush();os.fsync(handle.fileno())
        sign(path)
        signature=Path(str(path)+'.sig')
        status=run('gpgv','--homedir',self.dir,'--keyring',self.public,'--status-fd','1',signature,path).stdout
        require(('[GNUPG:] VALIDSIG '+self.fingerprint+' ').encode() in status,'physical component signature does not match enrolled observer')
        require(json.loads(path.read_bytes())==value,'signed component bytes changed')
        for material in (signature,self.dir):
            fd=os.open(material,os.O_RDONLY)
            try:os.fsync(fd)
            finally:os.close(fd)
        self.digests.append(sha(path))

def delivery_fence(vm,enable):
    operation='add' if enable else 'delete'
    sudo('ip','netns','exec',NS,'tc','qdisc',operation,'dev',vm.tap,'clsact')
    if enable:
        sudo('ip','netns','exec',NS,'tc','filter','add','dev',vm.tap,'ingress','protocol','ip',
             'flower','ip_proto','tcp','dst_port','19055','action','drop')

def tls(dest,ip):
    run('openssl','req','-x509','-newkey','rsa:2048','-nodes','-days','1','-subj','/CN=GF3 ephemeral private storage','-addext','subjectAltName=IP:'+ip,'-keyout',dest/'tls.key','-out',dest/'tls.crt')
class VM:
    def __init__(self,role,runid,base):
        self.role=role;self.d=T/role;fresh(self.d);self.ip,self.tap,self.port=ROLES[role];self.vm=str(uuid.uuid4());self.disk=str(uuid.uuid4());self.serial='gf'+secrets.token_hex(8)
        self.mac='52:54:00:'+':'.join(secrets.token_hex(1) for _ in range(3));self.runid=runid
        self.name=('gf3ev-recovery-b-'+runid[:8]) if role=='b' and base.get('workload')=='stock-r3-three-guest' else ('gfctl-dr-'+role+'-'+runid[:8]);self.p=None;self.hk=newkey(self.d/'host');self.own=newkey(self.d/'admin')
        self.root=self.d/'os.qcow2';self.data=self.d/'data.raw';self.pidfile=self.d/'pid';self.q=self.d/'qmp'
        info=base|dict(run=runid,vm_uuid=self.vm,disk_uuid=self.disk,serial=self.serial,role=role)
        self.seed=info;self.readonly=False
        cfg={'hostname':self.name,'manage_etc_hosts':True,'preserve_hostname':False,'disable_root':True,'ssh_pwauth':False,
             'ssh_keys':{'ed25519_private':(self.d/'host').read_text(),'ed25519_public':self.hk},'ssh_quiet_keygen':True,'ssh':{'emit_keys_to_console':False},
             'no_ssh_fingerprints':True,'package_update':False,'package_upgrade':False,
             'users':[{'name':'gfctl-dr-setup','shell':'/bin/sh','lock_passwd':True,'sudo':'ALL=(ALL) NOPASSWD:ALL','ssh_authorized_keys':[self.own]}],
             'write_files':[{'path':'/etc/gfctl-kvm-dr-fixture.json','owner':'root:root','permissions':'0400','content':packed(info).decode()}]}
        if role=='b' and info.get('workload')=='stock-r3-three-guest':
            cfg['write_files'].append({'path':'/etc/gf3-qemu-attached','owner':'root:root','permissions':'0444','content':self.vm+'\n'})
        write(self.d/'user-data','#cloud-config\n'+json.dumps(cfg)+'\n');write(self.d/'meta',packed({'instance-id':self.vm,'local-hostname':self.name}))
        write(self.d/'net',packed({'version':2,'ethernets':{'lab0':{'match':{'macaddress':self.mac},'optional':True,'dhcp4':False,'dhcp6':False,'accept-ra':False,'link-local':[],'addresses':[self.ip+'/24']}}}))
        run('cloud-localds','--network-config',self.d/'net',self.d/'seed.iso',self.d/'user-data',self.d/'meta')
        write(self.d/'known',self.ip+' '+self.hk+'\n')
        run('qemu-img','create','-f','qcow2','-F','qcow2','-b',T/IMG,self.root,'6G')
        with self.data.open('xb') as f:f.truncate(128<<20)
        run('mkfs.ext4','-q','-F','-U',self.disk,'-L','GFDR'+role.upper(),self.data)
    def start(self,auth=False):
        require(self.p is None,'one domain only');cmd=['qemu-system-x86_64','-name',self.name,'-machine','q35,accel=kvm,smbios-entry-point-type=64','-cpu','host',
            '-uuid',self.vm,'-smp','2' if self.role!='storage' else '1','-m','4096' if self.role!='storage' else '896','-display','none','-nodefaults','-no-user-config','-monitor','none',
            '-serial','file:'+str(self.d/'serial'),'-qmp','unix:'+str(self.q)+',server=on,wait=off','-pidfile',str(self.pidfile),
            '-drive',f'file={self.root},if=none,id=osdrive,format=qcow2','-device','virtio-blk-pci,drive=osdrive,serial=os'+self.serial,
            '-drive',f'file={self.data},if=none,id=datadrive,format=raw,readonly={"on" if self.readonly else "off"}','-device','virtio-blk-pci,drive=datadrive,serial='+self.serial,'-device','virtio-scsi-pci,id=scsi0']
        extra=[]
        if self.seed.get('workload')=='stock-r3-three-guest' and self.role in ('a','b'):
            extra=[('stock',STOCK/('a-only.iso' if self.role=='a' else 'b-only.iso'))]
        for dev,p in [('seed',self.d/'seed.iso'),('tools',T/'tools.iso')]+([('signed',T/'signed.iso')] if auth else [])+extra:
            cmd+=['-drive',f'file={p},if=none,id={dev},format=raw,media=cdrom,readonly=on','-device',f'scsi-cd,drive={dev},bus=scsi0.0']
        cmd+=['-netdev','tap,id=private,ifname='+self.tap+',script=no,downscript=no','-device','virtio-net-pci,netdev=private,mac='+self.mac,
             '-sandbox','on,obsolete=deny,elevateprivileges=deny,spawn=deny,resourcecontrol=deny']
        log=(self.d/'vm.log').open('ab')
        check=run(*proc_ns('/usr/bin/python3','-IB','-c',"import os,fcntl;assert os.geteuid()!=0;f=os.open('/dev/kvm',os.O_RDWR);assert fcntl.ioctl(f,0xAE00)==12;os.close(f)",kvm=True),check=False)
        require(check.returncode==0,'unprivileged worker group cannot reach the actual KVM API')
        self.p=subprocess.Popen(proc_ns(*cmd,kvm=True),stdin=subprocess.DEVNULL,stdout=log,stderr=log);log.close()
    def ssh(self,cmd,*,blob=None,role=False,check=True,timeout=35):
        key=T/'restore' if role else self.d/'admin';name='gfctl-restore-operator' if role else 'gfctl-dr-setup'
        argv=['ssh','-T','-F','/dev/null','-p','22','-i',key,'-oBatchMode=yes','-oIdentitiesOnly=yes','-oIdentityAgent=none','-oStrictHostKeyChecking=yes',
              '-oUserKnownHostsFile='+str(self.d/'known'),'-oGlobalKnownHostsFile=/dev/null','-oClearAllForwardings=yes','-oConnectTimeout=3','-oLogLevel=ERROR',name+'@'+self.ip,cmd]
        z=run(*proc_ns(*argv),bytes_=blob,timeout=timeout,check=False)
        if check and z.returncode:
            # Generated and probed command is fixed; redact all guest data and credentials from logs.
            for line in z.stderr.decode(errors='replace').splitlines():
                if line.startswith(('GFCTL_DR_GUEST_REFUSAL','GFCTL_DR_TARGET_REFUSAL','GFCTL_DR_STOCK_REFUSAL','program:','Offsite relay refused:','dpkg: dependency problems','dpkg: error processing package')):print(line[:190],flush=True)
            raise RuntimeError(f'{self.role}: pinned guest command failed rc={z.returncode}')
        return z
    def wait(self):
        for _ in range(75):
            if self.p.poll() is not None:
                rows=(self.d/'vm.log').read_text(errors='replace').splitlines()[-7:]
                # QEMU hypervisor stderr never contains cloud-init inputs, passwords, private key bytes or guest files.
                for row in rows:
                    if row.startswith(('qemu-system','setpriv:','sudo:','ip:')):print('hypervisor:',row[:450],flush=True)
                cin=Path('/sys/fs/cgroup/memory.events');print('exit',self.p.returncode,'oom',cin.read_text().splitlines() if cin.is_file() else None,flush=True)
                raise RuntimeError(self.role+' domain exited unexpectedly')
            z=self.ssh('cat /proc/sys/kernel/random/boot_id',check=False,timeout=7)
            if z.returncode==0 and re.fullmatch('[a-f0-9-]{36}',z.stdout.decode().strip()):
                z=self.ssh('sudo -n cloud-init status --wait',check=False,timeout=120);require(z.returncode in (0,2),'cloud-init did not finish')
                break
            time.sleep(2)
        else: raise RuntimeError('no independently pinned '+self.role+' SSH response')
        self.ssh("sudo -n sh -ec 'test ! -e /opt/gf; test -c /dev/null; mkdir -p /mnt/gfctl-dr-input; mountpoint -q /mnt/gfctl-dr-input || mount -t iso9660 -o ro,nosuid,nodev /dev/disk/by-label/GF3_DR_MEDIA /mnt/gfctl-dr-input'")
        out=self.guest('probe');require(out['vm_uuid']==self.vm and out['disk']==self.disk and out['serial']==self.serial,'incorrect independently observed domain or disk')
        self.hardware();print('Real Ubuntu firmware, disk, serial and pinned SSH confirmed: '+self.role,flush=True)
        return out
    def hardware(self):
        require(qmp(self.q,'query-uuid')['UUID'].lower()==self.vm and qmp(self.q,'query-status')['running'] is True,'wrong QEMU machine or not running')
        rows=qmp(self.q,'query-block')
        writable={str(Path(x['inserted']['file']).resolve()) for x in rows if x.get('inserted') and not x['inserted']['ro']}
        if self.readonly:
            require(self.role=='a' and any(x.get('inserted',{}).get('file')==str(self.data) and x['inserted']['ro'] for x in rows),'no read-only A disk')
        require(writable==({str(self.root)} if self.readonly else {str(self.root),str(self.data)}),self.role+' domain exposes unexpected writable blocks')
        return writable
    def guest(self,op):return json.loads(self.ssh('sudo -n python3 -IB /mnt/gfctl-dr-input/guest.py '+op,timeout=185).stdout)
    def shutdown(self):
        if self.p is not None and self.p.poll() is None:
            self.ssh('sudo -n systemctl poweroff',check=False,timeout=15)
            self.p.wait(timeout=55)
        self.p=None
    def forced_off(self):
        self.hardware()
        pid=int(self.pidfile.read_text().strip());ref=Path('/proc',str(pid));require(ref.stat().st_uid==os.geteuid() and Path(os.readlink(ref/'exe')).name.startswith('qemu-system-x86_64'),'unrelated CPU process')
        fd=os.pidfd_open(pid);sudo('ip','-n',NS,'link','set',self.tap,'down')
        try:signal.pidfd_send_signal(fd,signal.SIGKILL)
        finally:os.close(fd)
        self.p.wait(timeout=18);self.p=None;require(not ref.exists(),'old domain still running')
        # Quarantine both original disk inodes across a failed source reboot. No copying or deletion, no topology supplied by guests.
        escaped=T/'a';require(escaped==self.d and self.root.parent==escaped and self.data.parent==escaped,'unrelated disk path')
        dest=T.parent/('gfctl-dr-fenced-'+self.runid)
        require(not dest.exists() and not dest.is_symlink(),'pre-existing custody directory')
        sudo('install','-d','-m0700','-o','root','-g','root',dest)
        before=[(p.stat().st_dev,p.stat().st_ino) for p in (self.root,self.data)]
        # Rename only on the same filesystem; no mv fallback that copies the original inode.
        helper="import os,sys,pathlib;d=pathlib.Path(sys.argv[1]);s=pathlib.Path(sys.argv[2]);assert d.parent==pathlib.Path('/home/runner/work/_temp') and d.name.startswith('gfctl-dr-fenced-') and s==pathlib.Path('/home/runner/work/_temp/gfctl-host-kvm-dr/a') and d.stat().st_dev==s.stat().st_dev;[(os.rename(s/n,d/n),os.chown(d/n,0,0),os.chmod(d/n,0o400)) for n in ('os.qcow2','data.raw')];print(*[str((d/n).stat().st_dev)+':'+str((d/n).stat().st_ino) for n in ('os.qcow2','data.raw')])"
        observed=sudo('python3','-IB','-c',helper,dest,self.d).stdout.decode().split()
        require(observed==[str(a)+':'+str(b) for a,b in before],'disk custody identity differs')
        for p in [self.root,self.data,dest/'os.qcow2',dest/'data.raw']:
            try:
                with p.open('rb'):pass
            except (FileNotFoundError,PermissionError):continue
            raise RuntimeError('old guest could still reach original disk')
        require(self.ssh('true',check=False,timeout=8).returncode!=0,'old inbound SSH still writable/reachable')
        verify_net()
        return dict(source_power='killed-by-hypervisor',old_endpoint_reachable=False,source_disks_in_root_custody=2,
             source_can_reopen_original_disks=False,source_tap_disabled=True,source_disk_uuid=self.disk)
def signed_b(b,a,storage,permit,obs,point,fpr,wheel):
    auth=T/'signed';fresh(auth);tls(auth,'127.0.0.1')
    copy(auth/'tls.crt',auth/'lab-tls.crt');copy(auth/'tls.key',auth/'lab-tls.key')
    copy(T/'media'/'restic',auth/'offsite-restic-linux-amd64');copy(T/'tls.crt',auth/'offsite-ca.pem');copy(wheel,auth/wheel.name)
    attrs={'format':1,'host_id':'lab-b','vm_uuid':b.vm,'machine_id':obs['machine_id'],'run_id':b.runid,'instance':secrets.token_hex(16),
           'installation_id':str(uuid.uuid4()),'volume_id':'vol-'+uuid.uuid4().hex,'release':point['release'],'image_digest':point['image'],
           'image_id':('sha256:eba6f5939eb404e0a077c4e5c0040a16b54494b94519f71befe706852206ea8e' if b.seed.get('workload')=='stock-r3-three-guest' else 'sha256:'+hashlib.sha256(b'synthetic-no-OCI-file').hexdigest()),
           'schema_sha256':('409025dbfc4154af603c0966cc9f5f390b5cf0ee4560695dab43deab6a002263' if b.seed.get('workload')=='stock-r3-three-guest' else hashlib.sha256(b'synthetic-no-application-loaded').hexdigest()),
           **{k:obs[k] for k in ('volume_device','volume_inode','db_device','db_inode')},'backup_manifest_sha256':point['manifest'],'scenario':'planned-move' if PLANNED else 'disk-loss',
           'files':{x:sha(auth/x) for x in (wheel.name,'lab-tls.crt','lab-tls.key')},'signer':fpr,'isolation':'internal-only-no-shares','generation':'v2','volume_type':'preexisting-synthetic'}
    write(auth/'installed-manifest.json',packed(attrs));sign(auth/'installed-manifest.json')
    witness={'run_id':b.runid,'host_id':'lab-b','vm_uuid':b.vm,'source_disk_uuid':a.disk,'storage_vm_uuid':storage.vm,'storage_disk_uuid':storage.disk,
             'repository_id':point['repository'],'ca_sha256':sha(auth/'offsite-ca.pem'),'network_id':'gfctl-final-'+b.runid[:8],'append_only':True}
    binding={k:attrs[k] for k in ('run_id','host_id','vm_uuid','machine_id','instance','installation_id','volume_id')}
    grant={'kind':'gfctl-offsite-network/1','policy':'fixed-testnet-restic-tls13-v1','binding':binding,'offsite':witness}
    write(auth/'offsite-network.json',packed(grant));sign(auth/'offsite-network.json')
    select={'format':1,'run_id':b.runid,'recovery_host':'lab-b','recovery_vm_uuid':b.vm,'storage_vm_uuid':storage.vm,'storage_disk_uuid':storage.disk,
            'repository_id':point['repository'],'source_host':'lab-a','source_vm_uuid':a.vm,'source_disk_uuid':a.disk,'source_instance':permit,
            'backup_id':point['backup'],'snapshot':point['snapshot'],'manifest':point['manifest'],'release':point['release'],
            'image_digest':point['image'],'captured_at':point['captured_at'],'backup_type':point['backup_type']}
    console={**{k:attrs[k] for k in ('installation_id','volume_id','instance','backup_manifest_sha256','signer','image_digest')},
           'kind':'gfctl-disposable-vm','uuid':b.vm,'run':b.runid,'host':'lab-b','independent_console':True,'block_external_egress':True,'delivery_sinks':'loopback-only',
           'v1_disabled':True,'qualified_guest':{'distribution':'Ubuntu','version':'26.04','architecture':'amd64','qualification':'candidate-only'},
           'offsite':witness,'offsite_network_sha256':sha(auth/'offsite-network.json'),'restore_selection':select}
    run('genisoimage','-quiet','-R','-J','-uid','0','-gid','0','-file-mode','0400','-dir-mode','0555','-V','GF3_DR_AUTH','-o',T/'signed.iso',auth)
    return console
def public_restore(b,point):
    base='/usr/local/bin/gfctl-v2 ';bid=point['backup'];require(re.fullmatch('gf-[a-f0-9]{32}',bid),'unrecognized restore id')
    d=json.loads(b.ssh(base+'offsite restore-plan --backup-id '+bid+' --json',role=True).stdout);plan=d['plan']; pin=d['digest'];sel=plan['target']['selection']
    require(plan['action']=='offsite-restore' and plan['host_id']=='lab-b' and sel['manifest']==point['manifest'] and sel['snapshot']==point['snapshot']
        and sel['repository_id']==point['repository'] and re.fullmatch('[a-f0-9]{64}',pin),'unbound target')
    req='dr-'+secrets.token_hex(12)
    out=json.loads(b.ssh(base+'offsite restore --backup-id '+bid+' --request-id '+req+' --confirm '+pin+' --json',role=True,blob=packed(plan)).stdout)
    require(re.fullmatch('[a-f0-9]{32}',out['operation_id']) and out['request_id']==req,'unacknowledged job, never replay')
    for _ in range(120):
        show=json.loads(b.ssh(base+'ops show '+req+' --json',role=True).stdout)
        require(show['operation_id']==out['operation_id'] and show['request_id']==req,'changed operation')
        if show.get('terminal'):
            require(show['state']=='SUCCEEDED' and show['event']['checkpoint']=='observed-effect','restore did not reach independent success: '+str(show['state']))
            return out['operation_id']
        time.sleep(1)
    raise RuntimeError('restore still active, no replay')
def main():
    require(Path(os.environ['RUNNER_TEMP'])==T.parent and os.environ.get('GITHUB_ACTIONS')=='true' and os.environ.get('GITHUB_REPOSITORY')=='OlehProtsun/GF3'
        and os.environ.get('GITHUB_REF') in ('refs/heads/codex/gf3-r4-host-kvm-qualification',STOCK_BRANCH) and os.environ.get('RUNNER_ENVIRONMENT')=='github-hosted'
        and os.geteuid()!=0 and not Path('/opt/gf').exists(),'fresh GitHub hosted only')
    require(T.exists() and T.is_dir() and T.stat().st_uid==os.geteuid() and not T.is_symlink() and (T/'media').is_dir() and not (T/'a').exists(),'wrong or reused preparation')
    require(shutil.disk_usage(T).free>5000<<20,'less than 5 GiB free before KVM run')
    authenticated_image();network();fpr,pub=provision_signing();tls(T,'192.0.2.13');ca=(T/'tls.crt').read_text()
    runid=uuid.uuid4().hex;user='gfctl-append-'+runid;hp=secrets.token_urlsafe(34);rp=secrets.token_urlsafe(34)
    ht=run('htpasswd','-niB',user,bytes_=(hp+'\n').encode()).stdout.decode();public=newkey(T/'restore')
    issued=uuid.uuid4().hex
    stock=os.environ.get('GITHUB_REF')==STOCK_BRANCH
    a_opts={'planned':PLANNED};b_opts={'planned':PLANNED}
    if stock:
        require(STOCK.is_dir() and not STOCK.is_symlink() and (STOCK/'a-only.iso').is_file() and (STOCK/'b-only.iso').is_file(),'distinct synthetic origin and runtime media required')
        a_opts['workload']=b_opts['workload']='stock-r3-three-guest'
        b_opts['manager']=json.loads((STOCK/'smoke-credential.json').read_bytes()) # ephemeral test account, never exposed in logs
    a=VM('a',runid,dict(user=user,http_password=hp,repo_password=rp,ca=ca,source_instance=issued,**a_opts))
    b=VM('b',runid,dict(user=user,http_password=hp,repo_password=rp,ca=ca,gpg_public=pub,restore_ssh_pub=public,**b_opts))
    s=VM('storage',runid,dict(user=user,htpasswd=ht,repo_password=rp,ca=ca,tls_key=(T/'tls.key').read_text()))
    require(len({x.vm for x in (a,b,s)})==len({x.disk for x in (a,b,s)})==3,'distinct guests and data disks required')
    physical=PhysicalEvidence(a,b,s,pub,fpr) if PLANNED else None
    started=time.monotonic()
    try:
        # Prepare C and accept a real GF bundle from A before B is able to obtain a restore plan.
        s.start();a.start();s.wait();store=s.guest('storage');before=a.wait()
        if PLANNED:s.guest('sink-start')
        if PLANNED:
            # The hypervisor blocks test delivery before freezing the disk, independent of the guest.
            delivery_fence(a,True)
            delivery_fence(b,True)
            a.guest('source');a.shutdown();a.readonly=True;a.start();after=a.wait()
            require(before['machine']==after['machine'] and before['boot']!=after['boot'],'old route did not reboot')
            a.hardware();src=a.guest('cold-final')
            require(src['write_denied'] and src['delivery_denied'],'old writer still available')
            print('Source reboot on the same hardware with read-only data and externally blocked test delivery',flush=True)
        else:src=a.guest('source')
        point=s.guest('storage-read')
        require(src['source_instance']==issued and point['repository']==store['repository'] and all(src[k]==point[k] for k in ('backup','manifest','snapshot')),'independent storage differs')
        print('Separate storage VM independently verified source snapshot and selected manifest',flush=True)
        from datetime import datetime,timezone
        lost=time.monotonic()
        rpo=(datetime.now(timezone.utc)-datetime.fromisoformat(point['captured_at'])).total_seconds()
        require(point['backup_type']=='full-dr' and 0<=rpo<=7200,'unexpected capture type or capture age')
        custody=a.forced_off();print('Source VM, route and both original disk inodes externally fenced',flush=True)
        if PLANNED:
            require(s.guest('sink-result')=={'deliveries':[]},'old sender reached the independent sink')
            physical.append('source-fenced',dict(**custody,source_rebooted=True,
                                                 source_write_denied=src['write_denied'],
                                                 source_delivery_denied=src['delivery_denied']))
            physical.append('cold-point',point)
        b.start();obs1=b.wait();obs=b.guest('target-prepare');b.shutdown()
        wheels=list((T/'media').glob('gfctl-*-py3-none-any.whl'));require(len(wheels)==1,'wrong wheel')
        console=signed_b(b,a,s,issued,obs,point,fpr,wheels[0])
        b.start(auth=True);obs2=b.wait();require(obs1['boot']!=obs2['boot'] and obs1['machine']==obs2['machine'],'not the same B after reboot')
        setup=json.loads(b.ssh('sudo -n python3 -IB /mnt/gfctl-dr-input/target.py',blob=packed(console),timeout=200).stdout);require(setup['actual_b_worker'] and setup['signed'],'no signed private B worker')
        if PLANNED:
            sys.path.insert(0,str(REPO/'candidate/tools/gfctl' if stock else H.parent.parent))
            from gfctl.adapters import host_restore_peer as peer
            from gfctl.contracts import digest
            class Guest:
                def call(self,verb,payload=None,**kw):
                    cmd=' '.join(peer.command(verb,**kw))
                    return json.loads(b.ssh(cmd,role=True,blob=packed(payload) if payload else None).stdout)
            final=dict(backup_id=point['backup'],backup_manifest_sha256=point['manifest'],repository_id=point['repository'],
                    snapshot=point['snapshot'],source_disk_uuid=a.disk,storage_vm_uuid=s.vm,storage_disk_uuid=s.disk,
                    source_instance=issued,captured_at=point['captured_at'])
            plan={'current':{'vms':[{'host':'lab-a','uuid':a.vm,'image_digest':point['image']},{'host':'lab-b','uuid':b.vm}]},
                  'consent':{'review_digest':digest(final)}}
            op=peer.restore(Guest(),'planned-'+runid,plan,final)['restore_operation_id']
        else:op=public_restore(b,point)
        out=b.guest('target-files')
        require(out['operation']==op and out['disk']==b.disk and out['bytes']==sum(x['size'] for x in point['files'])
                and out['files']=={x['name']:x['sha256'] for x in point['files']},'B restored foreign or unexpected data')
        require(a.ssh('true',check=False,timeout=6).returncode and not a.root.exists() and not a.data.exists(),'lost source returned')
        require(not ({str(a.root),str(a.data)} & (s.hardware()|b.hardware())),'source disk exposed elsewhere')
        if PLANNED:
            # Crash the coordinator after recording its intent. Re-read independent disk and route facts.
            intent=T/'handover-intent'
            child=run('python3','-IB','-c',"import os,sys,signal;f=open(sys.argv[1],'xb');f.write(sys.stdin.buffer.read());f.flush();os.fsync(f.fileno());os.kill(os.getpid(),signal.SIGKILL)",intent,bytes_=packed(final),check=False)
            require(child.returncode==-signal.SIGKILL and json.loads(intent.read_bytes())==final,'lost coordinator evidence')
            link=json.loads(sudo('ip','-n',NS,'-j','link','show',a.tap).stdout)
            require(len(link)==1 and 'UP' not in link[0]['flags'] and not a.data.exists() and not a.root.exists()
                and a.ssh('true',check=False,timeout=6).returncode!=0 and s.guest('storage-read')==point,'ambiguous source fence')
            require(b.guest('target-delivery-held')=={'delivery_denied':True} and s.guest('sink-result')=={'deliveries':[]},
                    'a sender escaped before the lab test boundary')
            physical.append('private-restore-and-old-route',dict(operation=op,manifest=point['manifest'],files=out['files'],
                            source_route_denied=True,target_delivery_denied=True,delivery_count=0))
            physical.append('allow-clone-smoke',dict(operation=op,manifest=point['manifest']))
            delivery_fence(b,False)
        app={}
        if stock:
            require(out.get('marker_sha256')==src.get('marker_sha256') and out.get('ef_entries')==90 and point['release']=='3da3c9d10177e75ceeb9508dcecfe7fd06049492','did not restore the genuine A-specific stock state')
            app=json.loads(b.ssh('sudo -n python3 -IB /mnt/gfctl-dr-input/stock_smoke.py',timeout=650).stdout)
            require(app.get('health')=='ok' and app.get('media_hash_matches') is True and app.get('external_network') is False
                  and app.get('source_marker_sha256')==out['marker_sha256'] and app.get('unchanged_primary') is True and app['application_stopped'] is True,'stock private GF3 did not verify')
            print('GFCTL_KVM_STOCK_APPLICATION '+json.dumps(app,sort_keys=True),flush=True)
        if PLANNED:
            require(app.get('business_write_read_back') and s.guest('sink-result')=={'deliveries':['192.0.2.12']},'exclusive test delivery absent')
            require(a.ssh('true',check=False,timeout=6).returncode!=0 and not a.data.exists() and not a.root.exists(),
                    'source route or disk returned after B smoke')
            physical.append('clone-commit-and-delivery',dict(commit_read_back=app['business_write_read_back'],
                            delivery_count=1,sender_vm=b.vm,source_route_denied=True,primary_unchanged=app['unchanged_primary']))
            print('GFCTL_SIGNED_PHYSICAL_COMPONENT '+json.dumps(dict(chain=physical.digests,
                  writer_lease=False,D05_writer_cutover=False),sort_keys=True),flush=True)
            print('GFCTL_PLANNED_COMPONENT_VERIFIED source cold and fenced, old reboot and route denied, controller intent recovered, B-only GF write and test delivery; external migration authority not exercised',flush=True)
            return
        rto=time.monotonic()-lost
        require(rto<=14400,'clean node recovery exceeded four hours')
        b.shutdown();b.start(auth=True);obs3=b.wait()
        require(obs3['boot']!=obs2['boot'] and obs3['machine']==obs2['machine'],'B did not restart after restore')
        follow=b.guest('postboot-backup')
        require(follow['original']==out and follow['backup']!=point['backup'] and follow['disk']==b.disk,'reboot changed restored identity')
        confirm=s.guest('storage-followup')
        require(set(confirm['ids'])=={point['snapshot'],follow['snapshot']} and set(confirm['backups'])=={point['backup'],follow['backup']}
                and confirm['files']==sorted(out['files']),'next backup not independently verified')
        result={'rpo_seconds':round(rpo,3),'rto_private_application_seconds':round(rto,3),'post_restore_reboot':True,
          'independent_next_full_backup':True,'site_failover':False,'kind':'actual-three-Ubuntu-KVM-synthetic-data-path','distinct_VMs':3,'distinct_data_disks':3,'verified_files':len(point['files']),
          'bytes':out['bytes'],'real_candidate_cli_service':'gfctl-v2 offsite restore','separate_GPG_signed_enrollment':True,'physical_site':'one hosted runner',
          'public_Ansible_bootstrap_exercised':False,'real_GF3_boot':bool(app),'D05_writer_cutover':False,'external_geographic_offsite':False,
          'duration_seconds':round(time.monotonic()-started,3),'source_postbackup_mutation_absent':True,'matches_independent_repository':True,**custody}
        print('GFCTL_KVM_DR_VERIFIED '+json.dumps(result,sort_keys=True),flush=True)
    finally:
        for v in (a,b,s):
            if v.p is not None and v.p.poll() is None:
                try:v.shutdown()
                except Exception:
                    try:qmp(v.q,'quit')
                    except Exception:pass
if __name__=='__main__':
    os.umask(0o077)
    try:main()
    except Exception as e:
        print('GFCTL_KVM_COMPONENT_BLOCKED',type(e).__name__,getattr(e,'returncode',None),flush=True)
        if isinstance(e,RuntimeError):print(str(e),flush=True)
        if isinstance(e,subprocess.CalledProcessError):print('Fixed program:',Path(str(e.cmd[0])).name,flush=True)
        raise SystemExit(3)
