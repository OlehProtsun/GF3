"""Read bounded state only on the unique already enrolled A before / after its OS reboot."""
import contextlib,hashlib,json,os,pathlib,re,sqlite3,subprocess,sys,time
from pathlib import Path
assert os.geteuid()==0
vm,run,cid,stage=sys.argv[1:]
assert re.fullmatch('[a-f0-9-]{36}',vm) and re.fullmatch('[a-f0-9]{32}',run) and re.fullmatch('[a-f0-9]{64}',cid) and stage in ('before','after')
def read(p):return Path(p).read_text().strip()
def sha(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def get(a,ok=True,seconds=15):
    return subprocess.run(a,stdin=subprocess.DEVNULL,timeout=seconds,capture_output=True,check=ok)
assert read('/etc/gf3-qemu-attached')==read('/sys/class/dmi/id/product_uuid').lower()==vm and not Path('/opt/gf').exists()
assert not any(get(['/usr/sbin/ip',f,'route','show','default']).stdout.strip() for f in ('-4','-6'))
machine=read('/etc/machine-id');boot=read('/proc/sys/kernel/random/boot_id')
assert re.fullmatch('[0-9a-f]{32}',machine) and re.fullmatch('[0-9a-f-]{36}',boot)
units=('docker.service','containerd.service','ssh.socket','ssh.service','gfctl-lab-app.service','gfctl-lab-nginx.service','gfctl-lab.socket','gfctl-lab-release.socket','gfctl-lab-monitor.service','gfctl-lab-observe.timer','gf3-guard.timer')
# The role integrates Storage through the existing root-owned socket. Optional offsite units must not
# quietly activate when the separate per-host authority/endpoint are absent from this synthetic baseline.
optional=('gfctl-lab-hourly.service','gfctl-lab-hourly.timer','gfctl-lab-offsite-report.service','gfctl-lab-offsite-report.timer','gfctl-lab-offsite.socket')
units=(*units,'gfctl-lab-observe.service',*optional)
def unit(n):
    z=get(['/usr/bin/systemctl','show',n,'-p','LoadState','-p','UnitFileState','-p','ActiveState','-p','SubState','-p','Result'],False)
    return dict(x.split('=',1) for x in z.stdout.decode().splitlines() if '=' in x)
svc={n:unit(n) for n in units}
d=['/usr/bin/docker','--host','unix:///run/docker.sock'];rows=json.loads(get([*d,'inspect',cid]).stdout)
assert len(rows)==1 and rows[0]['Id']==cid and rows[0]['Config']['Image']=='localhost:5000/gfctl-disposable@sha256:4c1b3242a7d09a785451ff86f10f7c2d7f03132a926e11e0309ad3da8e49456d'
c=rows[0];policy=c['HostConfig']['RestartPolicy']['Name'];assert policy=='no'
perm=Path('/run/gfctl-lab/writer-permit.json');boundary=Path('/etc/gfctl-v2/writer-boundary.json');b=json.loads(boundary.read_bytes())
assert not boundary.is_symlink() and (b['run_id'],b['vm_uuid'],b['machine_id'])==(run,vm,machine)
assert svc['gf3-guard.timer']['LoadState']=='not-found'
assert not Path('/mnt/gfctl-offline/offsite-hourly.json').exists()
assert all(svc[n]['ActiveState'] not in ('active','activating') and svc[n].get('UnitFileState') not in ('enabled','enabled-runtime') for n in optional)

required=('docker.service','containerd.service','gfctl-lab-nginx.service','gfctl-lab.socket','gfctl-lab-release.socket','gfctl-lab-monitor.service','gfctl-lab-observe.timer')
unit_attention={n:svc[n] for n in required if svc[n]['UnitFileState']!='enabled' or svc[n]['ActiveState']!='active'}
if stage=='before':assert not unit_attention
assert any(svc[n]['ActiveState']=='active' and svc[n]['UnitFileState']=='enabled' for n in ('ssh.socket','ssh.service'))
assert svc['gfctl-lab-app.service']['UnitFileState']=='disabled'
if stage=='before':
    assert c['State']['Running'] and perm.is_file() and b['boot_id']==boot and not perm.is_symlink() and json.loads(perm.read_bytes())==b
else:
    assert not c['State']['Running'] and not os.path.lexists(perm) and b['boot_id']!=boot and svc['gfctl-lab-app.service']['ActiveState']=='inactive'
dbd=Path('/var/lib/gfctl-lab-data')/run/'primary'
assert any(z['Type']=='bind' and z['Source']==str(dbd) and z['Destination']=='/data' and z['RW'] is True for z in c['Mounts'])
db=dbd/'SQLite.db';media=dbd/'communication-gifs/aabbccddeeff00112233445566778899.gif'
with contextlib.closing(sqlite3.connect(db.resolve().as_uri()+'?mode=ro',uri=True)) as cn:
    cn.execute('pragma query_only=ON')
    assert cn.execute('pragma integrity_check').fetchall()==[('ok',)] and not cn.execute('pragma foreign_key_check').fetchall()
    hist=cn.execute('select count(*), max(MigrationId) from __EFMigrationsHistory').fetchone();assert hist==(90,'20261219160000_AddEmployeeHeroThemes')
    ix=cn.execute('select gif_attachment_json from communication_message where gif_attachment_json is not null').fetchall();assert len(ix)==1
    gif={k.lower():v for k,v in json.loads(ix[0][0]).items()};assert str(gif['key']).replace('-','').lower()=='aabbccddeeff00112233445566778899' and gif['size']==media.stat().st_size==42
hashgif=sha(media);assert hashgif=='ef1955ae757c8b966c83248350331bd3a30f658ced11f387f8ebf05ab3368629'
p=Path('/run/gfctl-lab-monitor/cache.json');cache={}
if p.is_file() and not p.is_symlink() and p.stat().st_size<=24576:
    raw=json.loads(p.read_bytes())
    if raw.get('boot')==boot and raw.get('format')==1 and type(raw.get('tick')) is int and raw['tick']>0 and raw.get('binding',{}).get('run_id')==run and isinstance(raw.get('signals'),dict):cache=raw
if stage=='before':assert cache
cd=get(['/usr/bin/findmnt','-n','-o','FSTYPE,OPTIONS','--mountpoint','/mnt/gfctl-offline'],False)
media_paths=Path('/dev/disk/by-label/GF3CTL').exists()
signed_media_auto=cd.returncode==0 and cd.stdout.startswith(b'iso9660 ') and b'ro' in cd.stdout.strip().split()[1].split(b',')
assert media_paths and (stage=='after' or signed_media_auto)
print(json.dumps(dict(stage=stage,firmware=vm,machine_id=machine,boot_id=boot,container_id=cid,source_image=c['Image'],docker_state=c['State']['Status'],restart_policy=policy,durable_writer_boot=b['boot_id'],
   writer_permit_present=perm.is_file(),db_integrity='ok',fk_violations=0,ef_count=hist[0],ef_head=hist[1],linked_gif_sha256=hashgif,cache_tick=cache.get('tick'),cache_signal_count=len(cache.get('signals',{})),fresh_monitor_boot=cache.get('boot'),signed_medium_physically_present=media_paths,source_medium_mounted_readonly=signed_media_auto,
   expected_control_unit_attention=unit_attention,optional_offsite_grant_absent_and_no_timer_enabled=True,optional_offsite_units={n:svc[n] for n in optional},units=svc)))
