"""Isolated test-only v1 snapshot. Restore on a second distinct synthetic volume and boot genuine GF3."""
import hashlib,json,os,re,shutil,sqlite3,subprocess,time
from pathlib import Path
w=Path.cwd();N=os.environ['GF3_TEST_NONCE'];assert re.fullmatch('[a-f0-9]{8}',N) and Path('/etc/hostname').read_text().strip()=='gf3ev-adoption-'+N and os.geteuid()==0
A=json.loads((w/'analogue-objects.json').read_bytes());K=json.loads((w/'expected.json').read_bytes());R=json.loads((w/'restore-input.json').read_bytes())
def run(*a,timeout=60):
 p=subprocess.run(list(map(str,a)),stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=timeout)
 if p.returncode:raise RuntimeError('failed '+str(a[0])+' '+str(a[1] if len(a)>1 else '')+' rc '+str(p.returncode))
 return p.stdout.decode().strip()
def sha(p):
 with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
assert not run('ip','-4','route','show','default') and not run('ip','-6','route','show','default')
vol=R['volume'];uid=R['uid'];assert vol=='gf3-analogue-'+N and R['gf3_config']==K['gf3_config'] and R['gf3_runtime'] in (K['gf3_config'],K['gf3_manifest']) and 1<=uid<65535
mount=Path(run('docker','volume','inspect','--format','{{.Mountpoint}}',vol))
assert mount==Path('/var/lib/docker/volumes')/vol/'_data' and mount.is_dir() and not mount.is_symlink()
rel='communication-gifs/aabbccddeeff00112233445566778899.gif'; expected=A['seed_files']['primary/'+rel]
assert sha(mount/rel)==expected
backup=w/'recovery-point';backup.mkdir(mode=0o700)
with sqlite3.connect((mount/'SQLite.db').as_uri()+'?mode=ro',uri=True) as src,sqlite3.connect(backup/'SQLite.db') as dst:
 src.execute('PRAGMA query_only=ON');src.backup(dst,pages=256,sleep=.1)
(backup/'communication-gifs').mkdir();shutil.copyfile(mount/rel,backup/rel)
stamp=int(time.time())
def check_db(p):
 # The immutable option here is safe: this is an independent quiescent synthetic snapshot, never the active DB.
 with sqlite3.connect(p.as_uri()+'?mode=ro&immutable=1',uri=True) as db:
  assert db.execute('pragma integrity_check').fetchall()==[('ok',)] and not db.execute('pragma foreign_key_check').fetchall()
  history=[x[0] for x in db.execute('SELECT MigrationId FROM __EFMigrationsHistory ORDER BY MigrationId')]
  assert len(history)==90 and history[-1]==A['prior_ef']
  # Synthetic baseline checksum aggregate, no row content is printed.
  tables=[r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
  counts=[]
  for t in tables:
   if not re.fullmatch('[A-Za-z_][A-Za-z0-9_]{0,100}',t):raise RuntimeError('unexpected synthetic schema table')
   counts.append((t,db.execute('SELECT COUNT(*) FROM "'+t+'"').fetchone()[0]))
  assert sum(n for t,n in counts if t!='__EFMigrationsHistory')>0
  return hashlib.sha256(json.dumps(counts,separators=(',',':'),sort_keys=True).encode()).hexdigest()
check=check_db(backup/'SQLite.db');assert sha(backup/rel)==expected
other='gf3-restore-'+N
assert not run('docker','volume','ls','--quiet','--filter','name='+other)
run('docker','volume','create',other);new=Path(run('docker','volume','inspect','-f','{{.Mountpoint}}',other))
assert new==Path('/var/lib/docker/volumes')/other/'_data' and not new.is_symlink() and new.stat().st_ino!=mount.stat().st_ino and not list(new.iterdir())
for name in ('SQLite.db',rel):
 p=new/name;p.parent.mkdir(exist_ok=True,parents=True);shutil.copyfile(backup/name,p)
 os.chown(p,uid,uid);os.chmod(p,0o600);os.chown(p.parent,uid,uid);os.chmod(p.parent,0o700)
os.chown(new,uid,uid);os.chmod(new,0o700)
assert check_db(new/'SQLite.db')==check and sha(new/rel)==expected
env=w/'restore-private.env';env.write_text(''.join(f'{k}={v}\n' for k,v in R['env'].items()));env.chmod(0o600)
c='gf3-restored-'+N
run('docker','run','--name',c,'--network','none','--env-file',env,'--mount',f'type=volume,source={other},target=/data','--pull','never','-d',R['gf3_runtime'])
for _ in range(120):
 st=run('docker','inspect','--format','{{.State.Status}}|{{if .State.Health}}{{.State.Health.Status}}{{end}}',c)
 if st=='running|healthy':break
 if st.startswith(('exited|','dead|')):break
 time.sleep(2)
assert st=='running|healthy',st
health=json.loads(run('docker','exec',c,'curl','--noproxy','*','--fail','--silent','--max-time','7','http://127.0.0.1:8080/api/health'))
assert health['status']=='ok' and health['canConnect'] is True
assert run('docker','inspect','--format','{{range .Mounts}}{{if eq .Destination "/data"}}{{.Name}}{{end}}{{end}}',c)==other
# Check the linked GIF via the actual restored application before taking the private clone down.
import importlib.util
spec=importlib.util.spec_from_file_location('restore_link',Path(__file__).with_name('linked_gif.py'));link=importlib.util.module_from_spec(spec);spec.loader.exec_module(link)
link.check(c,backup/'SQLite.db',json.loads(Path('/run/gf3-evening-media/fixture.json').read_bytes()))
run('docker','stop','--time','20',c,timeout=45)
assert run('docker','ps','--no-trunc','-q','--filter','volume='+vol)==run('docker','inspect','--format','{{.Id}}','gf3-gf3-app-1')
(w/'restore-evidence.json').write_text(json.dumps({'captured_at':stamp,'integrity':True,'media_sha':expected,
 'actual_restored_gf3_http_health':True,'row_count_digest':check,'independent_machine':False,'synthetic':True}))
print('GF3_RESULT local_v1_copy=real_SQLite_online_backup checked_full_EF90_counts_integrity_FK_and_GIF=true restored_genuine_GF3_HTTP_ok=true different_volume=true independent_host=false not_D04=true',flush=True)
