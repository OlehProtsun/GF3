"""Wait for the guest kernel to see THIS QMP-inserted optical disk; stage its read-only tree once at setup."""
import hashlib,json,os,re,stat,subprocess,sys,time
from pathlib import Path
vm,boot,pin=sys.argv[1:]
def need(v,why):
    if not v:raise RuntimeError('A media: '+why)
def call(*args,timeout=10):
    return subprocess.run(list(map(str,args)),capture_output=True,timeout=timeout,stdin=subprocess.DEVNULL,check=False)
def sha(f):
    with f.open('rb') as src:return hashlib.file_digest(src,'sha256').hexdigest()
need(os.geteuid()==0 and re.fullmatch('[a-f0-9-]{36}',vm) and re.fullmatch('[a-f0-9-]{36}',boot) and re.fullmatch('[a-f0-9]{64}',pin),'unbound input')
need(Path('/etc/gf3-qemu-attached').read_text().strip()==Path('/sys/class/dmi/id/product_uuid').read_text().strip().lower()==vm and Path('/proc/sys/kernel/random/boot_id').read_text().strip()==boot,'wrong unique guest')
need(not Path('/opt/gf').exists() and not Path('/etc/gfctl-disposable.json').exists() and not Path('/etc/gfctl-lab-trust').exists(),'do not stage on existing/enrolled machine')
need(all(not call('ip',af,'route','show','default').stdout.strip() for af in ('-4','-6')),'routed host')
label=Path('/dev/disk/by-label/GF3CTL');diag={}
deadline=time.monotonic()+70
while True:
    for candidate in sorted(Path('/dev').glob('sr[0-9]*')):
        if not re.fullmatch(r'sr[0-9]{1,2}',candidate.name) or not stat.S_ISBLK(candidate.stat().st_mode):continue
        # Asking the kernel about the known optical drives also actually observes media arrival, no fake link.
        r=call('blkid','-p','-s','LABEL','-o','value',candidate,timeout=6)
        value=r.stdout.decode(errors='ignore').strip()
        diag[candidate.name]=(value if value in {'GF3TEST','GF3CTL','cidata','CIDATA'} else '(empty/other)')
    if label.exists():break
    need(time.monotonic()<deadline,'OS did not enumerate physically inserted GF3CTL: '+str(diag))
    time.sleep(1.2)
device=label.resolve(strict=True)
need(re.fullmatch(r'/dev/sr[0-9]{1,2}',str(device)) and stat.S_ISBLK(device.stat().st_mode) and diag.get(device.name)=='GF3CTL','unexpected kernel optical block device')
need(call('blkid','-p','-s','TYPE','-o','value',device).stdout.strip()==b'iso9660','foreign media filesystem')
dst=Path('/mnt/gfctl-offline')
if not dst.exists():dst.mkdir(mode=0o755)
need(dst.resolve()==dst and stat.S_ISDIR(dst.lstat().st_mode) and dst.stat().st_uid==0 and not dst.stat().st_mode&0o022 and not dst.is_mount() and not any(dst.iterdir()),'unfamiliar mount target')
p=call('/usr/bin/mount','-t','iso9660','-o','ro,nodev,nosuid,noexec',label,dst)
need(p.returncode==0,'native mount refused rc='+str(p.returncode))
arr=json.loads(call('findmnt','-J','-o','TARGET,FSTYPE,OPTIONS,SOURCE','--mountpoint',dst).stdout)['filesystems']
need(len(arr)==1 and arr[0]['target']==str(dst) and arr[0]['fstype']=='iso9660' and Path(arr[0]['source']).resolve()==device and {'ro','nodev','nosuid','noexec'}<=set(arr[0]['options'].split(',')),'mounted medium differs')
f=dst/'installed-manifest.json'
need(stat.S_ISREG(f.lstat().st_mode) and f.stat().st_size<65536 and sha(f)==pin,'external independent manifest pin differs')
print(json.dumps({'status':'PINNED_READ_ONLY_MEDIUM_STAGED','vm_uuid':vm,'boot_id':boot,'optical_block':device.name,'manifest_sha256':pin,'persisted_in_fstab':False}))
