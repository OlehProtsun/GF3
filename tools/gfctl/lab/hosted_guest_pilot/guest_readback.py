"""Fixed non-mutating readback in the test guest; print counts, timestamps and opaque IDs, not user data."""
import contextlib,datetime,hashlib,json,os,re,sqlite3,subprocess,sys,uuid
from pathlib import Path
assert os.geteuid()==0 and re.fullmatch(r"[a-z0-9-]{36}",sys.argv[1]) and sys.argv[2] in ("guard","snapshot")
def cmd(a,timeout=12,check=True):
    return subprocess.run(a,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=timeout,check=check)
def field(*args):return cmd(list(args)).stdout.decode().strip()
def sha(p):
    with p.open("rb") as f:return hashlib.file_digest(f,'sha256').hexdigest()
uid=Path("/sys/class/dmi/id/product_uuid").read_text().strip().lower();assert uid==sys.argv[1] and Path('/etc/gf3-qemu-attached').read_text().strip()==uid
assert re.fullmatch(r"gf3ev-adoption-[a-f0-9]{8}",field("hostname"))
boot=Path("/proc/sys/kernel/random/boot_id").read_text().strip();mid=Path("/etc/machine-id").read_text().strip()
assert not field("ip","-4","route","show","default") and not field("ip","-6","route","show","default")
assert not cmd(["findmnt","-rn","-t","9p,virtiofs,vboxsf,cifs,nfs,nfs4","-o","TARGET"],check=False).stdout.strip()
services={u:(cmd(["systemctl","is-active",u],check=False).stdout.decode().strip(),cmd(["systemctl","is-enabled",u],check=False).stdout.decode().strip()) for u in ["docker.service","containerd.service","gf3-guard.timer","ssh.socket","ssh.service"]}
assert all(services[u]==("active","enabled") for u in ["docker.service","containerd.service","gf3-guard.timer"]) and ("active","enabled") in (services["ssh.socket"],services["ssh.service"])
arr=json.loads(cmd(["docker","inspect","gf3-gf3-app-1","gf3-nginx-1"]).stdout)
assert len(arr)==2 and all(r['State']['Status']=='running' for r in arr) and arr[0]['State']['Health']['Status']=='healthy'
names=[r['Name'].removeprefix('/') for r in arr]
def view(fun):return {n:fun(r) for n,r in zip(names,arr)}
assert names==["gf3-gf3-app-1","gf3-nginx-1"]
for c in arr:
    assert re.fullmatch("[a-f0-9]{64}",c["Id"]) and re.fullmatch("sha256:[a-f0-9]{64}",c["Image"])
    assert c["HostConfig"]["RestartPolicy"]["Name"]=="unless-stopped"
# Admit the exact non-published bridge route before any external HTTPS sample.
proxy=arr[1];keys=proxy['NetworkSettings']['Networks']
assert list(keys)==['gf3_gf3-internal'] and keys['gf3_gf3-internal']['IPAddress']=='172.29.76.3'
network=json.loads(cmd(['docker','network','inspect','gf3_gf3-internal']).stdout)[0]
assert network['Driver']=='bridge' and network['Internal'] is True and keys['gf3_gf3-internal']['NetworkID']==network['Id']
assert [x['Subnet'] for x in network['IPAM']['Config'] if ':' not in x['Subnet']]==['172.29.76.0/24']
assert not any((proxy['HostConfig'].get('PortBindings') or {}).values())
assert not any((proxy['NetworkSettings'].get('Ports') or {}).values())
def closure():
    date=field("uptime","-s")
    return date
root=Path('/opt/gf');git=field("git","-C",str(root),"rev-parse","HEAD")
manifest=json.loads(Path('/var/lib/gf3-deploy/active/release.json').read_bytes())['sha']
assert git==manifest==arr[0]['Config']['Labels']['org.opencontainers.image.revision']
v=[x for x in arr[0]['Mounts'] if x['Destination']=='/data'];assert len(v)==1 and v[0]['RW'] and v[0]['Type']=='volume' and re.fullmatch(r'gf3-analogue-[a-f0-9]{8}',v[0]['Name'])
d=Path(v[0]['Source']);assert d==Path('/var/lib/docker/volumes')/v[0]['Name']/'_data' and not d.is_symlink()
file=d/'SQLite.db';media=d/'communication-gifs'
assert file.is_file() and not file.is_symlink() and media.is_dir() and not media.is_symlink()
with contextlib.closing(sqlite3.connect(file.resolve().as_uri()+'?mode=ro',uri=True)) as db:
    db.execute('pragma query_only=ON')
    assert db.execute('PRAGMA integrity_check').fetchall()==[('ok',)] and not db.execute('PRAGMA foreign_key_check').fetchall()
    history=[x[0] for x in db.execute('SELECT MigrationId FROM __EFMigrationsHistory ORDER BY MigrationId')]
    hits=db.execute('SELECT gif_attachment_json FROM communication_message WHERE gif_attachment_json IS NOT NULL').fetchall()
    assert len(history)==90 and len(hits)==1
    xs=[]
    for row in hits:
        a={k.lower():x for k,x in json.loads(row[0]).items()};k=uuid.UUID(a['key']).hex
        f=media/(k+'.gif');assert k=='aabbccddeeff00112233445566778899' and f.is_file() and not f.is_symlink() and f.stat().st_size==a['size']==42
        g=sha(f);assert g=='ef1955ae757c8b966c83248350331bd3a30f658ced11f387f8ebf05ab3368629';xs.append(g)
state=root/'deploy/security/runtime/state/state.json'
s=json.loads(state.read_bytes()) if state.is_file() else {}
g=None
if sys.argv[2]=="guard":
    logs=cmd(["journalctl","-b","-u","gf3-guard.service","--no-pager","-o","json","-n","100"]).stdout.decode().splitlines()
    for line in reversed(logs):
        v=json.loads(line)
        if v.get('_BOOT_ID')!=boot.replace('-',''):continue
        try:m=json.loads(v['MESSAGE'])
        except (ValueError,TypeError,KeyError):continue
        if not isinstance(m,dict) or not re.fullmatch("[a-f0-9]{32}",str(m.get("last_run_id"))) or m.get('last_error') is not None or not isinstance(m.get('reloaded'),bool) or not isinstance(m.get('sources'),dict):continue
        if m["last_run_id"]!=s.get('last_run_id'):continue
        if field("systemctl","show","gf3-guard.service","-p","Result","--value")!="success":continue
        g={"run_id":m['last_run_id'],"boot":boot,"time_us":int(v['__REALTIME_TIMESTAMP']),"reloaded":m['reloaded'],"service_result":"success","trigger":"stock-active-timer; no manual start during sampling","offline_source_fetch_errors":sum(1 for x in m['sources'].values() if x.get('last_error'))};break
o=dict(boot=boot,machine_id=mid,checkout=git,release=manifest,container_ids=view(lambda r:r['Id']),image_ids=view(lambda r:r['Image']),image_refs=view(lambda r:r['Config']['Image']),restart=view(lambda r:r['HostConfig']['RestartPolicy']['Name']),starts=view(lambda r:r['State']['StartedAt']),app_health='healthy',services=services,guard_id=s.get('last_run_id'),fresh_guard=g,schema_rows=len(history),schema_head=history[-1],integrity='ok',fk=0,media={'referenced':len(xs),'sha256':xs})
print(json.dumps(o,separators=(',',':'),sort_keys=True))
