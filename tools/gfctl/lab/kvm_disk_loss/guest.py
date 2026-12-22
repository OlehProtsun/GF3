"""Fixed single-use guest steps for real disk-loss evidence. Not an install method or site service."""
from __future__ import annotations
from contextlib import closing
import hashlib, json, os, pwd, re, secrets, shutil, socket, sqlite3, subprocess, sys
from pathlib import Path
C=Path("/etc/gfctl-kvm-dr-fixture.json"); CD=Path("/mnt/gfctl-dr-input"); DATA=Path("/var/lib/gfctl-dr-disk")
INFO=json.loads(C.read_bytes())
def need(v,s):
    if not v:raise RuntimeError(s)
def run(*a,bytes_=None,check=True,timeout=170,env=None):
    return subprocess.run(list(map(str,a)),input=bytes_,stdin=subprocess.DEVNULL if bytes_ is None else None,
        stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=timeout,check=check,
        env=(dict(PATH="/usr/sbin:/usr/bin:/sbin:/bin",HOME="/root",LC_ALL="C",GOMAXPROCS="2")|dict(env or {})))
def sha(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def write(p,buf,mode=0o600):
    with p.open('xb') as f:f.write(buf)
    p.chmod(mode)
def no_route():
    return all(not any(x.get('dst')=='default' for x in json.loads(run('ip','-j',v,'route','show','table','all').stdout)) for v in ('-4','-6'))
def guard():
    i=INFO; role=i['role'];need(os.geteuid()==0 and role in ('a','b','storage') and not Path('/opt/gf').exists(),'disposable guest only')
    need(re.fullmatch(r'[0-9a-f]{32}',i['run']) and socket.gethostname()==('gf3ev-recovery-b-'+i['run'][:8] if role=='b' and i.get('workload')=='stock-r3-three-guest' else 'gfctl-dr-'+role+'-'+i['run'][:8])
         and Path('/sys/class/dmi/id/product_uuid').read_text().strip().lower()==i['vm_uuid'],'wrong firmware or name')
    need(Path('/etc/os-release').read_text().find('VERSION_ID="26.04"')>=0 and run('systemd-detect-virt','--vm').stdout.strip() in (b'kvm',b'qemu'),'wrong guest base')
    need(no_route() and not run('findmnt','-rn','-t','cifs,nfs,nfs4,vboxsf,9p,virtiofs','-o','TARGET',check=False).stdout,'external route or filesystem')
    dev=Path('/dev/disk/by-uuid')/i['disk_uuid'];need(dev.resolve()==Path('/dev/vdb') and dev.is_block_device(),'not the independently enrolled data disk')
    need(run('lsblk','-dnro','SERIAL',dev).stdout.decode().strip()==i['serial'],'hypervisor disk serial differs')
    if not os.path.ismount(DATA):
        DATA.mkdir(mode=0o755,exist_ok=True);run('mount','-t','ext4','-o','ro,noload,nodev,nosuid' if role=='a' and run('blockdev','--getro',dev).stdout.strip()==b'1' else 'nodev,nosuid',dev,DATA)
    need(run('findmnt','-nro','UUID','-T',DATA).stdout.decode().strip()==i['disk_uuid'],'private volume changed')
    if not os.path.ismount(CD):
        CD.mkdir(mode=0o755,exist_ok=True);run('mount','-t','iso9660','-o','ro,nosuid,nodev','/dev/disk/by-label/GF3_DR_MEDIA',CD)
    need('ro' in run('findmnt','-nro','OPTIONS','-T',CD).stdout.decode().strip().split(','),'input media is not read-only')
    return {'role':role,'vm_uuid':i['vm_uuid'],'machine':Path('/etc/machine-id').read_text().strip(),'disk':i['disk_uuid'],
            'serial':i['serial'],'boot':Path('/proc/sys/kernel/random/boot_id').read_text().strip(),'no_external_route':True}
def storage_init():
    i=INFO;need(i['role']=='storage' and not (DATA/'repo').exists(),'storage must be fresh')
    run('useradd','--system','--user-group','--no-create-home','--shell','/usr/sbin/nologin','gfctl-dr-store')
    uid=pwd.getpwnam('gfctl-dr-store').pw_uid; gid=pwd.getpwnam('gfctl-dr-store').pw_gid
    repo=DATA/'repo';repo.mkdir(mode=0o700);os.chown(repo,uid,gid)
    private=Path('/var/lib/gfctl-dr-store');private.mkdir(mode=0o750);private.chmod(0o750);os.chown(private,0,gid)
    for k in ('htpasswd','tls_key','ca','repo_password'):
        p=private/k;write(p,(i[k].rstrip('\n')+'\n').encode(),0o440);os.chown(p,0,gid)
    run('runuser','-u','gfctl-dr-store','--',CD/'restic','-r',repo/i['user'],'--password-file',private/'repo_password','init','--repository-version','2')
    run('systemd-run','--unit=gfctl-dr-store','--service-type=exec','--property=User=gfctl-dr-store','--property=NoNewPrivileges=yes','--property=RestrictAddressFamilies=AF_INET AF_UNIX',
        '--',CD/'rest-server','--listen','192.0.2.13:8443','--path',repo,'--htpasswd-file',private/'htpasswd','--private-repos','--append-only',
        '--tls','--tls-key',private/'tls_key','--tls-cert',private/'ca')
    return {'repository':json.loads(run(CD/'restic','-r',repo/i['user'],'--password-file',private/'repo_password','cat','config').stdout)['id']}
def rest_local(*args):
    need(INFO['role']=='storage','storage-only')
    return run(CD/'restic','-r',DATA/'repo'/INFO['user'],'--password-file','/var/lib/gfctl-dr-store/repo_password',*args).stdout
def read_storage():
    rows=json.loads(rest_local('snapshots','--json'));need(len(rows)==1,'storage did not observe exactly one immutable point')
    sid=rows[0]['id'];raw=rest_local('dump',sid,'/manifest.json');doc=json.loads(raw);rest_local('check','--read-data')
    return dict(snapshot=sid,manifest=hashlib.sha256(raw).hexdigest(),backup=doc['backup_id'],captured_at=doc['captured_at'],
                backup_type=doc['backup_type'],release=doc['compatibility']['release'],image=doc['compatibility']['image_digest'],
                files=[{k:x[k] for k in ('name','size','sha256')} for x in doc['files']],repository=json.loads(rest_local('cat','config'))['id'])
def wheel_load():
    # The sealed wheel itself is zip-imported for the single-use producer only. The B service is installed in its own venv.
    files=list(CD.glob('gfctl-*-py3-none-any.whl'));need(len(files)==1,'no unique pinned GF wheel');sys.path.insert(0,str(files[0]))
def upload(i,bundle):
    cfg=Path('/var/lib/gfctl-cold-client') if i.get('planned') else DATA/'client';cfg.mkdir(mode=0o700)
    write(cfg/'ca',i['ca'].encode());write(cfg/'pass',(i['repo_password']+'\n').encode())
    rp=f"rest:https://192.0.2.13:8443/{i['user']}/"
    z=subprocess.run([str(CD/'restic'),'--repo',rp,'--password-file',str(cfg/'pass'),'--cacert',str(cfg/'ca'),
          'backup','--host','gfctl-disposable-lab','--tag',bundle.name,'--json','.'],cwd=bundle,check=True,
          stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=180,stdin=subprocess.DEVNULL,
          env={'LANG':'C','HOME':'/root','GOMAXPROCS':'2','RESTIC_REST_USERNAME':i['user'],'RESTIC_REST_PASSWORD':i['http_password']})
    snapshots=[x['snapshot_id'] for x in map(json.loads,z.stdout.splitlines()) if x.get('message_type')=='summary']
    need(len(snapshots)==1,'no exact snapshot')
    return snapshots

def postboot_backup():
    need(INFO['role']=='b' and INFO['workload']=='stock-r3-three-guest','not the enrolled B')
    state=Path('/var/lib/gfctl-lab');media=Path('/mnt/gfctl-offline')
    need(not os.path.ismount(state) and not os.path.ismount(media) and not (DATA/'client').exists(),'not a fresh boot for next B capture')
    run('mount','-t','iso9660','-o','ro,nosuid,nodev','/dev/disk/by-label/GF3_DR_AUTH',media)
    run('mount','--bind',DATA/'private-worker',state)
    result=read_target()
    from gfctl.core import backup
    inv=json.loads(Path('/etc/gfctl-disposable.json').read_bytes());sel=inv['restore_selection']
    origin=state/('gfctl-lab-'+inv['instance'])/'work'/'installed-restores'/result['volume']
    vault=DATA/'next-vault';vault.mkdir(mode=0o700)
    bundle=backup.capture(vault,origin/backup.DB,release=sel['release'],image_digest=sel['image_digest'],kind='full-dr')
    doc=backup.verify(bundle)
    need(doc['backup_type']=='full-dr' and sorted(x['name'] for x in doc['files'])==sorted(result['files']),'incomplete next backup')
    return dict(original=result,disk=INFO['disk_uuid'],backup=doc['backup_id'],snapshot=upload(INFO,bundle)[0])

def storage_followup():
    rows=json.loads(rest_local('snapshots','--json'));need(len(rows)==2,'expected exactly two snapshots')
    rest_local('check','--read-data')
    docs=[json.loads(rest_local('dump',row['id'],'/manifest.json')) for row in rows]
    files=sorted(x['name'] for x in docs[0]['files'])
    need(all(d['backup_type']=='full-dr' and sorted(x['name'] for x in d['files'])==files for d in docs),'wrong full recovery set')
    for row,d in zip(rows,docs):
        for x in d['files']:
            need(hashlib.sha256(rest_local('dump',row['id'],'/'+x['name'])).hexdigest()==x['sha256'],'remote file differs')
    return dict(ids=[x['id'] for x in rows],backups=[x['backup_id'] for x in docs],files=files)

def sink_start():
    need(INFO['role']=='storage','storage only')
    code="""import socket,pathlib
with socket.socket() as sock:
    sock.bind(('192.0.2.13',19055));sock.listen()
    while True:
        c,addr=sock.accept()
        with c:
            c.settimeout(4)
            if c.recv(64)==b'gfctl-lab':
                with open('/run/gfctl-test-receipts','a') as out:out.write(addr[0]+chr(10))
                c.sendall(b'ok')
"""
    run('systemd-run','--unit=gfctl-dr-sink','--service-type=exec','--','/usr/bin/python3','-IB','-c',code)
    return {'started':True}

def deliver():
    with socket.create_connection(('192.0.2.13',19055),timeout=3) as c:
        c.sendall(b'gfctl-lab');need(c.recv(8)==b'ok','wrong test receipt')

def sink_result():
    need(INFO['role']=='storage' and run('systemctl','is-active','gfctl-dr-sink').stdout.strip()==b'active',
         'independent sink is inactive')
    receipts=Path('/run/gfctl-test-receipts')
    return {'deliveries':receipts.read_text().splitlines() if receipts.exists() else []}

def target_delivery_held():
    need(INFO['role']=='b' and INFO['planned'],'planned target only')
    try:deliver()
    except TimeoutError:return {'delivery_denied':True}
    raise RuntimeError('private B can deliver before the lab test boundary')

def cold_final():
    i=INFO;need(i['role']=='a' and i['planned'],'not old A')
    need(run('blockdev','--getro','/dev/vdb').stdout.strip()==b'1','source disk is writable')
    import errno
    db=DATA/'source/state/SQLite.db'
    try:fd=os.open(db,os.O_WRONLY|os.O_NOFOLLOW)
    except OSError as e:need(e.errno==errno.EROFS,'unexpected disk failure')
    else:os.close(fd);raise RuntimeError('source write possible')
    try:deliver()
    except TimeoutError:pass
    else:raise RuntimeError('source delivery possible')
    wheel_load();from gfctl.core import backup
    vault=Path('/var/lib/gfctl-final');vault.mkdir(mode=0o700)
    bundle=backup.capture(vault,db,release='3da3c9d10177e75ceeb9508dcecfe7fd06049492',
            image_digest='sha256:4c1b3242a7d09a785451ff86f10f7c2d7f03132a926e11e0309ad3da8e49456d',kind='full-dr')
    doc=backup.verify(bundle)
    return dict(write_denied=True,delivery_denied=True,source_instance=i['source_instance'],marker_sha256=(DATA/'prepared-marker').read_text(),
        backup=doc['backup_id'],manifest=backup.manifest_digest(bundle),snapshot=upload(i,bundle)[0])

def source():
    i=INFO;need(i['role']=='a','source only');wheel_load()
    from gfctl.core import backup,dr_lab
    from gfctl.core.backup_fs import mkdir
    d=DATA/'source';d.mkdir(mode=0o700);v=mkdir(d,'vault');s=mkdir(d,'state')
    release='f'*40;image='sha256:'+hashlib.sha256(b'kvm-dr-synthetic-component-not-an-OCI-image').hexdigest()
    extra={}
    if i.get('workload')=='stock-r3-three-guest':
        sd=Path('/mnt/gfctl-stock-origin');sd.mkdir(mode=0o700);run('mount','-t','iso9660','-o','ro,nosuid,nodev,noexec','/dev/disk/by-label/GF3_R3_A',sd)
        need(not Path('/dev/disk/by-label/GF3_R3_B').exists(),'A must never own B runtime media')
        (s/backup.MEDIA).mkdir(mode=0o700)
        key='aabbccddeeff00112233445566778899.gif'
        for n in (backup.DB,backup.MEDIA+'/'+key):shutil.copyfile(sd/n,s/n);(s/n).chmod(0o600)
        need(sha(s/backup.MEDIA/key)=='ef1955ae757c8b966c83248350331bd3a30f658ced11f387f8ebf05ab3368629','wrong synthetic origin media')
        # Created ONLY inside A, with a WAL transaction held open through the real online backup.
        tag='GF3-A-'+secrets.token_hex(18);extra={'marker_sha256':hashlib.sha256(tag.encode()).hexdigest()}
        release='3da3c9d10177e75ceeb9508dcecfe7fd06049492';image='sha256:4c1b3242a7d09a785451ff86f10f7c2d7f03132a926e11e0309ad3da8e49456d'
        with closing(sqlite3.connect(s/backup.DB)) as db:
            db.execute('pragma journal_mode=WAL');db.execute('pragma wal_autocheckpoint=0')
            need(db.execute('select count(*) from "__EFMigrationsHistory"').fetchone()==(90,) and db.execute('update communication_message set title=?',(tag,)).rowcount==1,'wrong 90-migration source')
            db.commit();need((s/(backup.DB+'-wal')).stat().st_size>0,'unexercised WAL')
            if i.get('planned'):
                db.execute('pragma wal_checkpoint(TRUNCATE)')
                need(db.execute('pragma journal_mode=DELETE').fetchone()==('delete',),'cannot close source WAL')
                write(DATA/'prepared-marker',extra['marker_sha256'].encode())
                return {'source_stopped':True}
            bundle=backup.capture(v,s/backup.DB,release=release,image_digest=image,kind='full-dr')
    else:
        with dr_lab.fixture(s):bundle=backup.capture(v,s/backup.DB,release=release,image_digest=image)
    doc=backup.verify(bundle);pin=backup.manifest_digest(bundle)
    snapshots=upload(i,bundle)
    # A reversible source-only mutation demonstrates restored state is never populated by copying A's live disk.
    with closing(sqlite3.connect(s/backup.DB)) as db:
        db.execute("UPDATE communication_message SET title='newer-unbacked-source'" if extra else "UPDATE marker SET value='source-only-change-after-accepted-snapshot'");db.commit()
    return {'backup':doc['backup_id'],'manifest':pin,'snapshot':snapshots[0],'source_instance':i['source_instance'],'withheld_postbackup_mutation':True,**extra}
def expose_target_observations():
    need(INFO['role']=='b','target role only')
    mount=DATA/'prepared';mount.mkdir(mode=0o750,exist_ok=True);db=mount/'SQLite.db'
    if not db.exists():
        with closing(sqlite3.connect(db)) as q:q.execute('CREATE TABLE empty_enrollment(x)');q.commit()
    return {'volume_device':mount.stat().st_dev,'volume_inode':mount.stat().st_ino,'db_device':db.stat().st_dev,
            'db_inode':db.stat().st_ino,'machine_id':Path('/etc/machine-id').read_text().strip()}
def read_target():
    need(INFO['role']=='b','B only');wheel_load();from gfctl.core import dr_lab,backup
    d=json.loads((Path('/mnt/gfctl-offline')/'offsite-network.json').read_bytes()); cfg=d['binding']; store=Path('/var/lib/gfctl-lab')/('gfctl-lab-'+cfg['instance'])
    inv=json.loads((Path('/etc/gfctl-disposable.json')).read_bytes()); selected=inv['restore_selection']
    receipt=json.loads((store/'work'/'installed-independent-recovery.json').read_bytes())
    e=receipt['evidence'];p=store/'work'/'installed-restores'/e['private_volume']
    extra={}
    if INFO.get('workload')=='stock-r3-three-guest':
        need(not Path('/dev/disk/by-label/GF3_R3_A').exists(),'B has access to source seed media')
        with closing(sqlite3.connect((p/backup.DB).as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
            ef=db.execute('SELECT COUNT(*) FROM "__EFMigrationsHistory"').fetchone();rows=db.execute('SELECT title FROM communication_message').fetchall()
            need(ef==(90,) and len(rows)==1 and re.fullmatch('GF3-A-[a-f0-9]{36}',rows[0][0]) and db.execute('PRAGMA integrity_check').fetchall()==[('ok',)] and not db.execute('PRAGMA foreign_key_check').fetchall(),'restored stock data not verified')
            extra={'ef_entries':90,'marker_sha256':hashlib.sha256(rows[0][0].encode()).hexdigest()}
    else:need(dr_lab.synthetic_smoke(p),'wrong independent materialization')
    need(e['backup']==selected['backup_id'] and e['snapshot']==selected['snapshot'] and e['manifest']==selected['manifest'],'independent storage evidence differs')
    need((store.stat().st_dev,p.stat().st_dev)==(DATA.stat().st_dev,DATA.stat().st_dev),'materialized data not on B disk')
    need(not (store/'work'/'installed-vault').exists() and no_route(),'B source relay or route changed')
    return {'volume':p.name,'operation':receipt['operation'],'disk':INFO['disk_uuid'],'bytes':e['bytes'],
            'files':{str(x.relative_to(p)):sha(x) for x in p.rglob('*') if x.is_file()},'read_only_probe':True,'gf3_booted':False,**extra}
if __name__=='__main__':
    os.umask(0o077)
    try:
        g=guard();ops={'cold-final':cold_final,'sink-start':sink_start,'sink-result':sink_result,
                      'target-delivery-held':target_delivery_held,'postboot-backup':postboot_backup,
                      'storage-followup':storage_followup,'source':source,'storage':storage_init,
                      'storage-read':read_storage,'target-files':read_target,
                      'target-prepare':expose_target_observations,'probe':lambda:g}
        need(len(sys.argv)==2 and sys.argv[1] in ops,'unknown guest step')
        print(json.dumps(ops[sys.argv[1]](),sort_keys=True),flush=True)
    except Exception as e:
        # Never emit command arguments or private source bytes when diagnosing a fixture failure.
        print('GFCTL_DR_GUEST_REFUSAL',sys.argv[-1],type(e).__name__,getattr(e,'returncode',None),file=sys.stderr)
        if isinstance(e,RuntimeError):print(str(e),file=sys.stderr)
        raise SystemExit(3)
