"""Disposable provider-contract experiment. No production paths, hostnames, raw files, or secret output.

Three nonroot process roles (GF3, broker, verifier), matched read-write/read-only SSH credentials,
same remote object namespace, loopback-only kernel namespace, and entirely synthetic content.
"""
from __future__ import annotations
from datetime import datetime,timezone
from pathlib import Path
import base64,contextlib,functools,hashlib,http.client,json,os,pwd,re,secrets,shutil,socket,sqlite3,ssl,stat,subprocess,sys,threading,time,uuid
BASE=Path('/var/lib/gfctl-box-synthetic')
PUB=BASE/'bin'; APP=BASE/'source'; BR=BASE/'broker'; REC=BASE/'recovery'; JAIL=BASE/'sftp-root'
RESTIC=PUB/'restic'; BOX=PUB/'rclone'
SRC='gfbox-source'; BROKER='gfbox-broker'; READER='gfbox-reader'; STORE='gfbox-sftponly'; PATH='/usr/sbin:/usr/bin:/sbin:/bin'
NAME='gf3-append';PREFIX='/'+NAME+'/complete';ADDR='127.0.0.1'
ACCESS_ROLES=('access-create','access-deny','access-before','access-after','access-sign')
def need(v,s):
    if not v:raise RuntimeError(s)
def run(*a,who=None,home=None,inp=None,env=None,cwd=None,ok=True,timeout=140):
    args=list(map(str,a));v={'PATH':PATH,'LANG':'C','TZ':'UTC','HOME':str(home or '/root'),'GOMAXPROCS':'2',**(env or {})}
    if who:args=['/usr/sbin/runuser','-u',who,'--','/usr/bin/env','-i',*[k+'='+val for k,val in v.items()],*args]
    if a[0]==RESTIC and 'check' in args and not who:
        import signal
        with subprocess.Popen(args,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=v,cwd=cwd) as proc:
            try:out,err=proc.communicate(timeout=timeout)
            except subprocess.TimeoutExpired as e:
                proc.send_signal(signal.SIGQUIT)
                try:out,err=proc.communicate(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill();out,err=proc.communicate()
                keys=('net/http','ReadFull','backend/rest','backoff','retry','restic/internal/checker','LoadBlob','ForAllPacks','WaitGroup','chan receive','semacquire','time.Sleep','io.Pipe','lockManager','worker','pack')
                print('GFCTL_BOX_REST blocked', {k:err.count(k.encode()) for k in keys},'reaped',proc.returncode,file=sys.stderr,flush=True)
                raise
            p=subprocess.CompletedProcess(args,proc.returncode,out,err)
    else:
        p=subprocess.run(args,input=inp,stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=False,timeout=timeout,env=v,cwd=cwd)
    if ok and not p.returncode and who==SRC:
        for row in p.stderr.decode(errors='replace').splitlines():
            if row.startswith('GFCTL_BOX_REST'):print(row[:300],flush=True)
    if ok and p.returncode:
        # Never echo argv, credentials, config, payloads, or unfiltered dynamic provider output.
        bad=';'.join(next((tag for tag in ('Permission denied','connection refused','Connection refused','repository does not exist','unable to open config','not found','not allowed','Unable to open','unknown flag','Connection closed','unsupported','syntax error','Host key verification failed','No such file or directory') if tag in row),'') for row in p.stderr.decode(errors='replace').splitlines()[-4:])
        for row in p.stderr.decode(errors='replace').splitlines():
            if row.startswith(('GFCTL_BOX_REFUSED','GFCTL_BOX_DF_HEADER','GFCTL_BOX_REST','GFCTL_BOX_SLOT')):print(row[:300],file=sys.stderr,flush=True)
        raise RuntimeError(f'fixed program {Path(str(a[0])).name} rc={p.returncode} classified={bad}')
    return p
def file(path,data,mode=0o600,owner=None):
    if isinstance(data,str):data=data.encode()
    fd=os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,mode)
    with os.fdopen(fd,'wb') as f:f.write(data)
    path.chmod(mode)
    if owner:
        w=pwd.getpwnam(owner);os.chown(path,w.pw_uid,w.pw_gid)
def directory(p,mode,owner=None):
    p.mkdir(mode=mode);p.chmod(mode)
    if owner:
        w=pwd.getpwnam(owner);os.chown(p,w.pw_uid,w.pw_gid)
def scalar(p):return p.read_text().strip()
def j(p):return json.loads(p.read_bytes())
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def keys(p,owner=None):
    run('ssh-keygen','-q','-t','ed25519','-N','','-f',p)
    if owner:
        w=pwd.getpwnam(owner);os.chown(p,w.pw_uid,w.pw_gid)
def actor_program(role,who,home):
    return json.loads(run('/usr/bin/python3','-IB',PUB/'lab.py',role,who=who,home=home,timeout=350).stdout)
def native_rest(where,who,path,pw,*args,read=False,config=None,cwd=None):
    config=config or where/'ssh_config'
    return run(RESTIC,'--no-cache',*(['--no-lock'] if read else []),'--password-file',pw,'-o',
        'sftp.command=/usr/bin/ssh -F '+str(config)+' -s gfbox-endpoint sftp','-r','sftp:gfbox-endpoint:'+path,*args,
        who=who,home=where,cwd=cwd,timeout=260)
def primary_rest(*args,cwd=None):
    start=time.monotonic();verb=args[0];need(verb in ('cat','snapshots','backup','check','dump','ls','restore'),'unknown fixed Restic step')
    print('GFCTL_BOX_REST',verb,'start',file=sys.stderr,flush=True)
    try:out=run(RESTIC,'--no-cache','--cacert',APP/'ca.pem','--password-file',APP/'app.pass','-r','rest:https://127.0.0.1:18443'+PREFIX+'/',*args,
           env={'RESTIC_REST_USERNAME':NAME,'RESTIC_REST_PASSWORD':scalar(APP/'auth')},cwd=cwd,timeout=65).stdout
    except subprocess.TimeoutExpired as e:
        err=((e.stderr or b'')+b'\n'+(e.stdout or b'')).decode(errors='replace');classes=[k for k in ('temporary cache','lock','load indexes','check all packs','check snapshots','read all data','read all data packs','pack','retry','unable to','locked','Forbidden','denied','not exist','connection','not found','already exists','404','403','409','500','503','timeout','Invalid') if k.lower() in err.lower()]
        print('GFCTL_BOX_REST',verb,'timeout',classes,file=sys.stderr,flush=True);raise
    print('GFCTL_BOX_REST',verb,'success',round(time.monotonic()-start,2),file=sys.stderr,flush=True);return out
def restricted_http(method,path,body=None,span=None):
    c=ssl.create_default_context(cafile=str(APP/'ca.pem'));c.minimum_version=ssl.TLSVersion.TLSv1_3
    conn=http.client.HTTPSConnection(ADDR,18443,timeout=12,context=c)
    headers={'Authorization':'Basic '+base64.b64encode((NAME+':'+scalar(APP/'auth')).encode()).decode(),'Content-Type':'application/octet-stream'}
    if span:headers["Range"]=span
    try:
        conn.request(method,path,body,headers);r=conn.getresponse();data=r.read(16384)
        if span:need(r.getheader("Content-Range")=="bytes 1-16/31","wrong bounded range")
        return r.status,data
    finally:conn.close()
def app_source():
    need(os.geteuid()==pwd.getpwnam(SRC).pw_uid,'wrong synthetic source')
    need(all(not os.access(p,os.R_OK) for p in (BR/'sftp.key',REC/'sftp.key',REC/'recover.pass',BR/'rclone.conf',BR/'service.key')),'GF3 obtained direct storage, escrow, or broker credential')
    sys.path.insert(0,str(PUB/'pkg'))
    from unittest.mock import patch
    from gfctl.core import backup,dr_lab
    from gfctl.core.lab import create_lab,open_lab
    from gfctl.core.backup_fs import mkdir
    from gfctl.core.service_jobs import DurableService
    from gfctl.adapters import channel,hourly_offsite as h,installed_backup as ib,independent_restic as ir,installed_identity
    from gfctl.adapters.installed_volume import Volume
    from gfctl import PROTOCOL
    from gfctl.core import journal
    from gfctl.adapters.offsite_observations import observe
    before=primary_rest('cat','config');repo=json.loads(before)['id'];ids=j(APP/'public.json')
    # Non-backup, unregistered test namespace: only disposable probe data is used for DELETE attempts.
    probe='/'+NAME+'/canary';need(restricted_http('POST',probe+'/?create=true')[0] in (200,201,204),'synthetic canary namespace creation failed')
    payload=b'not-a-backup-append-only-canary';obj=hashlib.sha256(payload).hexdigest();phantom=hashlib.sha256(b'never-created').hexdigest()
    need(restricted_http('POST',probe+'/data/'+obj,payload)[0] in (200,201,204),'canary add failed')
    a=restricted_http('POST',probe+'/data/'+obj,b'not-the-original')[0];b=restricted_http('DELETE',probe+'/data/'+phantom)[0]
    existing=restricted_http('DELETE',probe+'/data/'+obj)[0]
    need(a==403 and b==403 and existing==403 and restricted_http('GET',probe+'/data/'+obj)==(200,payload),'provider policy did not block overwrite and ordinary data deletion before lookup')
    from concurrent.futures import ThreadPoolExecutor
    def read_slice(i):
        start=time.monotonic()
        status,buf=restricted_http('GET',probe+'/data/'+obj,span='bytes=1-16')
        return [status,buf==payload[1:17],round(time.monotonic()-start,3)]
    with ThreadPoolExecutor(max_workers=4) as pool:
        slices=[read_slice(0),*pool.map(read_slice,range(4))]
        print('GFCTL_BOX_REST canary serial and parallel slices',slices,file=sys.stderr,flush=True)
        need(all(status==206 and ok for status,ok,_ in slices),'incorrect partial response')
    gate=mkdir(APP,'state');root=create_lab(gate);m=open_lab(root);src=mkdir(APP,'gf3-data');home=mkdir(APP,'scheduler');who=os.geteuid()
    wit={'repository_id':repo,**ids};release='5'*40;img='sha256:'+'d'*64
    vol=Volume(src,{'release':release,'image_digest':img,'instance':m['instance'],'host_id':m['host_id']})
    pin=sha(RESTIC);need(pin=='01143daba61a1dc8afb0cb3d03ba83e6b118f55b6b146b27473a09efc3df13d6','unexpected Restic')
    class BrokerRepo(ir.IndependentRepository):
        def _exec(self,args,*,cwd=None):
            need(args[0] in ('cat','snapshots','backup','check','dump','ls','restore'),'forbidden fixture transport operation')
            return primary_rest(*args,cwd=cwd or self.lab).decode()
    class Transfer(ib.InstalledTransfer):
        def profile(self):return RESTIC,pin
        def _repo(self,target):
            need(target['repository']==repo and target['restic']==pin,'wrong synthetic repository or tool')
            return BrokerRepo(root,ib.directory(self.work,self.home.name),RESTIC,pin,wit)
    def factory(act,key):
        if act=='backup':return ib.InstalledBackup(root)
        if act=='offsite-upload':return Transfer(root,backup_id=key)
        raise RuntimeError('unexpected hourly action')
    with dr_lab.fixture(src) as db,patch.object(ib,'resolve_volume',return_value=vol),patch.object(installed_identity,'identity',side_effect=open_lab),patch.object(ir,'enrollment',return_value=wit):
        marker=secrets.token_hex(16);db.execute('INSERT INTO marker(id,value) VALUES(2,?)',(marker,));db.commit()
        service=DurableService(root,factory=factory,identity=open_lab,boot_id=str(uuid.uuid4()),authorize=lambda uid,role:uid==who and role in ('view','backup'),snapshot=lambda:{})
        try:
            path=APP/'gfctl-fixture.sock';listener=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM);listener.bind(str(path));listener.listen(3)
            def server():
                with listener.accept()[0] as c:
                    uid=channel.peer_uid(c)
                    try:r={'code':0,'value':channel.dispatch(service,channel.read_frame(c),uid,{who})}
                    except Exception as e:r={'code':3,'error':type(e).__name__}
                    channel.send_frame(c,r)
            def call(verb,body):
                thread=threading.Thread(target=server);thread.start()
                with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as c:
                    c.settimeout(35);c.connect(str(path));channel.send_frame(c,{'protocol':PROTOCOL,'verb':verb,'payload':body});r=channel.read_frame(c)
                thread.join(35);need(r['code']==0,'fixed socket request failed: '+verb+':'+str(r.get('error')));return r['value']
            pol={'binding':{'instance':m['instance']},'repository_id':repo}
            now=datetime.now(timezone.utc);stages=[]
            for _ in range(550):
                s=h.tick(home,pol,call,now)
                if not stages or s['status']!=stages[-1]:print('GFCTL_BOX_SLOT',j(home/'slot.json')['phase'],s['status'],file=sys.stderr,flush=True)
                stages.append(s['status'])
                if s['status']=='complete':break
                need(s['status']!='unknown-acceptance-no-replay','unknown native status')
                time.sleep(.2)
            else:raise RuntimeError('native hourly slot did not finish in bound')
            need(h.tick(home,pol,call,now)['status']=='already-verified' and stages.count('accepted')==2,'duplicate native capture or upload')
            slot=j(home/'slot.json');out=backup.verify(root/'work'/'installed-vault'/slot['backup'],slot['manifest'])
            need(out['backup_type']=='full-dr' and len(out['files'])==3,'incomplete file set')
            with journal.connect(root) as con:
                rows=[json.loads(raw) for (raw,) in con.execute('select body from events order by seq')]
            summary=observe(rows,datetime.now(timezone.utc),scheduled=True)
            need(summary['history']['capture_count']==summary['history']['verified_upload_count']==1 and summary['verification']['full_media'] and summary['rpo']['verified_capture_age_seconds'] is None,'unreconciled history must not assert present availability')
            return {'snapshot':slot['snapshot'],'manifest':slot['manifest'],'id':slot['backup'],'captured_at':out['captured_at'],'repository_id':repo,
                'files':{v['name']:v['sha256'] for v in out['files']},'marker_sha256':hashlib.sha256(marker.encode()).hexdigest(),'actual_submit_count':stages.count('accepted'),
                'overwrite_http_status':a,'delete_absent_canary_http_status':b,'delete_existing_canary_http_status':existing,'no_storage_key_on_source':True,'rpo_seconds':summary['rpo']['verified_capture_age_seconds']}
        finally:service.close()
def start_daemon(*a,who=None,home=None,label=None):
    f=(BASE/(label+'.log')).open('wb')
    argv=list(map(str,a)); env={'PATH':PATH,'HOME':str(home or '/root'),'LANG':'C','GOMAXPROCS':'2'}
    if who:argv=['/usr/sbin/runuser','-u',who,'--','/usr/bin/env','-i',*[k+'='+v for k,v in env.items()],*argv]
    return subprocess.Popen(argv,stdin=subprocess.DEVNULL,stdout=f,stderr=f,env=env)
def waitport(proc,port,tag):
    for _ in range(60):
        if proc.poll() is not None:
            rows=(BASE/(tag+'.log')).read_text(errors='replace');known=('unknown flag','permission denied','address already in use','Missing privilege separation','no such file','Failed to create file system','failed to parse')
            raise RuntimeError(tag+' stopped before readiness; classification: '+str([k for k in known if k.lower() in rows.lower()]))
        try:
            with socket.create_connection((ADDR,port),.5):return
        except OSError:time.sleep(.15)
    raise RuntimeError(tag+' did not listen')
def ssh_profile(directory,port,host,key,storeuser=STORE):
    hostkey=' '.join(scalar(Path(str(host)+'.pub')).split()[:2])
    file(directory/'known_hosts',f'[{ADDR}]:{port} {hostkey}\n',0o644)
    value=f'Host gfbox-endpoint\n HostName {ADDR}\n Port {port}\n User {storeuser}\n IdentityFile {key}\n UserKnownHostsFile {directory}/known_hosts\n GlobalKnownHostsFile /dev/null\n StrictHostKeyChecking yes\n BatchMode yes\n IdentitiesOnly yes\n IdentityAgent none\n PasswordAuthentication no\n ConnectTimeout 5\n'
    file(directory/'ssh_config',value,0o644)
def synthetic_preflight():
    W=Path(os.environ['W']);T=Path(os.environ['T'])
    need(os.geteuid()==0 and W==Path('/home/runner/work/GF3/GF3') and T==Path('/home/runner/work/_temp/gfctl-box-synthetic-inputs')
         and not BASE.exists() and not Path('/opt/gf').exists() and 'Hetzner' not in scalar(Path('/sys/class/dmi/id/sys_vendor')) and
         run('git','-c','safe.directory='+str(W),'-C',W,'branch','--show-current').stdout.strip()==b'codex/gf3-r4-rights-7a3c42a','refuse nonfresh or unrelated environment')
    run('ip','link','set','lo','up');need(not run('ip','route','show','default').stdout and not run('ip','-6','route','show','default').stdout,'outside route exists')
    # sysfs mount can reflect the parent mount namespace; rtnetlink and the process netns inode measure the current network stack.
    links=json.loads(run('ip','-j','link','show').stdout);names=[x['ifname'] for x in links]
    isolated_ns=os.readlink('/proc/self/ns/net')
    need(names==['lo'] and 'LOOPBACK' in links[0]['flags'] and re.fullmatch(r'net:\[[0-9]{1,20}\]',isolated_ns)
         and isolated_ns!=os.readlink('/proc/1/ns/net')
         and run('ip','route','get','192.0.2.1',ok=False).returncode!=0,'non-loopback external link or route in the current network namespace')
    print('GFCTL_BOX_NAMESPACE '+json.dumps({'actual_interface_names':names,'loopback_flag':True,'distinct_netns_inode':True,'default_ipv4_routes':0,'default_ipv6_routes':0,'outside_lookup_rejected':True}),flush=True)
    directory(BASE,0o755);directory(PUB,0o755)
    # Share only the non-secret namespace handle after root's full proof; no
    # ACCESS role gains permission to inspect PID 1 or change the namespace.
    file(BASE/'access-netns',isolated_ns,0o444)
    shutil.copyfile(T/'restic-test',RESTIC);RESTIC.chmod(0o755);shutil.copyfile(T/'rclone-test',BOX);BOX.chmod(0o755)
    need(sha(RESTIC)=='01143daba61a1dc8afb0cb3d03ba83e6b118f55b6b146b27473a09efc3df13d6','Restic executable differs')
    # The exact wheel built from the pinned product, never a lookalike module on this LAB branch.
    import zipfile
    wheel=T/'product.whl';need(sha(wheel)=='540f62a09a87292202ae33397f644b27c16de88d4ef04293a38ed1b71263b54e','wrong candidate wheel in the isolated kernel')
    directory(PUB/'pkg',0o755)
    with zipfile.ZipFile(wheel) as z:
        names=z.namelist()
        need(len(names)==len(set(names))==108 and 'gfctl/contracts/offsite_access.py' in names,'unexpected wheel membership')
        for row in z.infolist():
            name=row.filename
            if not name.startswith('gfctl/'):continue
            pp=Path(name)
            need('..' not in pp.parts and str(pp)==name and pp.suffix in ('.py','.tcss','.json') and row.file_size<=1048576,'invalid wheel member')
            dest=PUB/'pkg'/pp;dest.parent.mkdir(mode=0o755,parents=True,exist_ok=True)
            file(dest,z.read(row),0o644)
    print('GFCTL_R4_TYPED_PRODUCT product=7a3c42aa2fd188984e9095a9f766448d2aea8a0e wheel=540f62a09a87292202ae33397f644b27c16de88d4ef04293a38ed1b71263b54e',flush=True)
    for v in (PUB/'pkg').rglob('*'):
        need(not v.is_symlink(),'unexpected source link');v.chmod(0o755 if v.is_dir() else 0o644)
    shutil.copyfile(Path(__file__),PUB/'lab.py');(PUB/'lab.py').chmod(0o644)
    shutil.copyfile(Path(__file__).with_name('access_canary.py'),PUB/'access_canary.py');(PUB/'access_canary.py').chmod(0o644)
    leg=BASE/'legacy-job';legacy_user='gfbox-legacy';users=[SRC,BROKER,READER,STORE,legacy_user]
    for user in users:
        try:pwd.getpwnam(user)
        except KeyError:pass
        else:raise RuntimeError('preexisting account on runner')
        run('useradd','--system','--user-group','--no-create-home','--home-dir','/','--shell','/bin/sh',user)
    # OpenSSH rejects locked accounts even with publickey-only; set a random discarded password before disabling password auth.
    run('chpasswd',inp=(STORE+':'+secrets.token_urlsafe(34)+'\n').encode())
    for directory_,u in ((APP,SRC),(BR,BROKER),(REC,READER),(leg,legacy_user)):directory(directory_,0o700,u)
    directory(JAIL,0o755);directory(JAIL/'legacy',0o755);directory(JAIL/'legacy'/'v1',0o700,STORE)
    directory(JAIL/'new',0o755);directory(JAIL/'new'/'v2',0o700,STORE)
    keys(BASE/'host.key');Path('/run/sshd').mkdir(mode=0o755,exist_ok=True)
    aps=secrets.token_urlsafe(32);ind=secrets.token_urlsafe(32);old=secrets.token_urlsafe(32);http=secrets.token_urlsafe(32)
    for p,s,u in ((APP/'app.pass',aps,SRC),(APP/'auth',http,SRC),(REC/'recover.pass',ind,READER),(REC/'legacy.pass',old,READER),(leg/'legacy.pass',old,legacy_user),(BR/'initial.pass',aps,BROKER),(BR/'initial-independent.pass',ind,BROKER)):
        file(p,s+'\n',0o600,u)
    procs=[]
    try:
        # Distinct credentials and forced server modes over the same backing provider UID: fidelity to sub-account semantics, not distinct physical sites.
        for n,d,u,port,jail,force in (('append',BR,BROKER,12023,JAIL/'new','internal-sftp -d /'),('read',REC,READER,12024,JAIL,'internal-sftp -R -d /'),('legacy',leg,legacy_user,12025,JAIL/'legacy','internal-sftp -d /')):
            key=d/'sftp.key';keys(key,u);auth=BASE/('authorized-'+n)
            file(auth,'restrict '+scalar(key.with_suffix('.key.pub'))+'\n',0o644)
            ssh_profile(d,port,BASE/'host.key',key)
            config=f'Port {port}\nListenAddress {ADDR}\nHostKey {BASE}/host.key\nPidFile {BASE}/sshd-{n}.pid\nAuthorizedKeysFile {auth}\nPubkeyAuthentication yes\nPasswordAuthentication no\nKbdInteractiveAuthentication no\nUsePAM no\nPermitRootLogin no\nAllowUsers {STORE}\nAllowTcpForwarding no\nAllowAgentForwarding no\nX11Forwarding no\nPermitTTY no\nChrootDirectory {jail}\nSubsystem sftp internal-sftp\nForceCommand {force}\n'
            path=BASE/('sshd-'+n+'.conf');file(path,config)
            run('/usr/sbin/sshd','-t','-f',path);p=start_daemon('/usr/sbin/sshd','-D','-e','-f',path,label='sshd-'+n);procs.append(p);waitport(p,port,'sshd-'+n)
        # Exact old namespace, one real synthetic SQLite-only point. No forget, prune or existing-snapshot deletion, even here.
        olddata=leg/'legacy-seed';directory(olddata,0o700,legacy_user)
        run('/usr/bin/python3','-IB','-c','import sqlite3; c=sqlite3.connect("SQLite.db"); c.execute("create table retained(x)"); c.execute("insert into retained values(1)"); c.commit();c.close()',who=legacy_user,home=leg,cwd=olddata)
        native_rest(leg,legacy_user,'v1',leg/'legacy.pass','init','--repository-version','1')
        native_rest(leg,legacy_user,'v1',leg/'legacy.pass','backup','--host','sealed-legacy-synthetic','.',cwd=olddata)
        # Check actual jail: old writer still sees v1 but both sibling and traversal toward new are unavailable through the provider.
        for query in ('ls /new/v2','ls ../new/v2','ls /v2'):
            forbidden=run('sftp','-q','-F',leg/'ssh_config','-b','-','gfbox-endpoint',inp=(query+'\n').encode(),who=legacy_user,home=leg,ok=False)
            need(forbidden.returncode!=0,'legacy job sees new namespace')
        legacy_digest={str(p.relative_to(JAIL/'legacy')):sha(p) for p in (JAIL/'legacy').rglob('*') if p.is_file()}
        native_rest(BR,BROKER,'v2/'+NAME+'/complete',BR/'initial.pass','init','--repository-version','2')
        native_rest(BR,BROKER,'v2/'+NAME+'/complete',BR/'initial.pass','key','add','--new-password-file',BR/'initial-independent.pass')
        # A separate, empty scratch repository for a non-backup ordinary canary. Never insert into /complete.
        native_rest(BR,BROKER,'v2/'+NAME+'/permission-test',BR/'initial.pass','init','--repository-version','2')
        native_rest(BR,BROKER,'v2/'+NAME+'/permission-test',BR/'initial.pass','key','add','--new-password-file',BR/'initial-independent.pass')
        # After offline provisioning the broker cannot retain either Restic repository password; provider backend SSH key stays only on the independent broker.
        sealed=BASE/'offline-publisher-custody';directory(sealed,0o700)
        for k in ('initial.pass','initial-independent.pass'):(BR/k).rename(sealed/k)
        sys.path.insert(0,str(PUB/'pkg'));from gfctl.adapters.storage_broker import render
        names,broker_args=render(host=ADDR,port=12023,user=STORE,identity=BR/'sftp.key',known_hosts=BR/'known_hosts',root='v2',listen=ADDR+':18443',cert=BR/'service.crt',key=BR/'service.key',htpasswd=BR/'htpasswd',config=BR/'rclone.conf',binary=BOX,lab=True)
        file(BR/'rclone.conf',names,0o600,BROKER)
        scheme=run('htpasswd','-niB',NAME,inp=(http+'\n').encode()).stdout;file(BR/'htpasswd',scheme,0o600,BROKER)
        run('openssl','req','-x509','-newkey','rsa:2048','-sha256','-nodes','-days','1','-subj','/CN=synthetic-broker','-addext','subjectAltName=IP:127.0.0.1','-keyout',BR/'service.key','-out',BR/'service.crt')
        w=pwd.getpwnam(BROKER);os.chown(BR/'service.key',w.pw_uid,w.pw_gid);os.chown(BR/'service.crt',w.pw_uid,w.pw_gid)
        file(APP/'ca.pem',(BR/'service.crt').read_bytes(),0o644,SRC)
        p=start_daemon(*broker_args,'--log-level','DEBUG',who=BROKER,home=BR,label='rclone');procs.append(p);waitport(p,18443,'rclone')
        ids={'run_id':uuid.uuid4().hex,'storage_vm_uuid':str(uuid.uuid4()),'storage_disk_uuid':str(uuid.uuid4())};file(APP/'public.json',json.dumps(ids),0o600,SRC)
        print('Actual isolated SFTP read/write, independent read-only, scoped legacy endpoints and TLS append-only broker ready',flush=True)
        try:a=actor_program('source',SRC,APP)
        except RuntimeError:
            # Comparison only, after the source actor and its service-owned job are truly terminated. Never convert an incomplete source job into success.
            ns='new/v2/'+NAME+'/complete';listed=json.loads(native_rest(REC,READER,ns,REC/'recover.pass','snapshots','--json',read=True).stdout)
            print('GFCTL_BOX_INDEPENDENT_READ snapshot_count',len(listed),flush=True)
            if len(listed)==1:
                start=time.monotonic();native_rest(REC,READER,ns,REC/'recover.pass','check','--read-data',read=True)
                manifest=json.loads(native_rest(REC,READER,ns,REC/'recover.pass','dump',listed[0]['id'],'/manifest.json',read=True).stdout)
                print('GFCTL_BOX_INDEPENDENT_READ '+json.dumps({'separate_ssh_readonly':True,'restic_escrow_key':True,'entire_repository_read_data':True,'seconds':round(time.monotonic()-start,3),'kind':manifest['backup_type'],'file_count':len(manifest['files']),'original_source_job_succeeded':False}),flush=True)
            raise
        # Target only the non-backup canary created by this invocation, using the old synthetic credential.
        tag=hashlib.sha256(b'not-a-backup-append-only-canary').hexdigest()
        canary,=(JAIL/'new'/'v2'/NAME/'canary').rglob(tag)
        need(canary.is_file() and sha(canary)==tag,'canary not present')
        name=canary.relative_to(JAIL).as_posix()
        for path in ('/'+name,'../'+name):
            denial=run('sftp','-q','-F',leg/'ssh_config','-b','-','gfbox-endpoint',inp=('ls /v1/config\nrm '+path+'\n').encode(),who=legacy_user,home=leg,ok=False)
            need(denial.returncode!=0 and b'/v1/config' in denial.stdout and b'rm ' in denial.stdout and sha(canary)==tag,'legacy endpoint did not prove denial')
        # Quarantine the complete source home so the recovery process cannot reuse any source data, writer or repository credential.
        APP.rename(sealed/'source-credentials-and-volume')
        file(REC/'selected.json',json.dumps(a),0o600,READER);file(REC/'witness.json',json.dumps({**ids,'repository_id':a['repository_id']}),0o600,READER)
        result=actor_program('reader',READER,REC);measure=result.pop('sftp_capacity');meter=result.pop('signed_report_candidate')
        sys.path.insert(0,str(PUB));import access_canary
        probe_scope=access_canary.qualify(sys.modules[__name__], ids, a['repository_id'], http)
        # Transfer only public signed metrics and an independently pinned public verification key; the absent primary never obtains the SFTP or escrow credentials.
        from unittest.mock import patch
        from gfctl.adapters import offsite_observations as diagnostics
        trust=BASE/'independent-observer-public';directory(trust,0o755)
        for f in ('observation.json','observation.json.sig','storage-observer.gpg'):file(trust/f,(REC/f).read_bytes(),0o644)
        cn={'offsite_observer_fingerprint':result.pop('observer_fingerprint'),'offsite_observer_key_sha256':sha(trust/'storage-observer.gpg'),'signer':'A'*40,'offsite':{**ids,'repository_id':a['repository_id']}}
        with patch.object(diagnostics,'PUB',trust/'storage-observer.gpg'),patch.object(diagnostics,'STORAGE',trust):
            signed=diagnostics.provider_observation({'run_id':ids['run_id']},cn);need(signed==meter,'signed storage observation changed')
            opts=diagnostics.observe([],datetime.now(timezone.utc),provider=signed)
            need(opts['verification']['independent_read_credentials'] is None and opts['verification']['writer_cannot_delete'] is None and opts['rto']['scope']=='private-data-restore','old evidence overclaimed; actual original private restore still required')
            good=(trust/'observation.json').read_bytes();(trust/'observation.json').write_bytes(good+b' ')
            try:diagnostics.provider_observation({'run_id':ids['run_id']},cn)
            except Exception:pass
            else:raise RuntimeError('tampered independent observation trusted')
            (trust/'observation.json').write_bytes(good)
        # Verify the separately signed current receipt against independently pinned subject IDs. Wrong-repo remains unknown.
        report_dir=BASE/'independent-access-public';directory(report_dir,0o755)
        for dest,from_ in [('observation.json','access-observation.json'),('observation.json.sig','access-observation.json.sig'),
                           ('storage-observer.gpg','storage-observer.gpg')]:file(report_dir/dest,(REC/from_).read_bytes(),0o644)
        with patch.object(diagnostics,'PUB',report_dir/'storage-observer.gpg'),patch.object(diagnostics,'STORAGE',report_dir):
            probe_observer={**cn,'offsite':{**ids,'repository_id':probe_scope['repository_id']},'offsite_access_scope':probe_scope}
            verified=diagnostics.provider_observation({'run_id':ids['run_id']},probe_observer)
            observed=diagnostics.observe([],datetime.now(timezone.utc),provider=verified,access_scope=probe_scope)
            need(observed['verification']['writer_cannot_delete'] is True and observed['verification']['independent_read_credentials'] is None
                 and observed['verification']['legacy_writer_cannot_delete'] is None,'strong scope not projected accurately')
            other=diagnostics.observe([],datetime.now(timezone.utc),provider=verified,access_scope={**probe_scope,'repository_id':a['repository_id']})
            need(other['verification']['writer_cannot_delete'] is None,'test rights leaked into complete backup repository')
            from gfctl.tui.storage_offsite import offsite_view
            view={row.key:row.value for row in offsite_view(observed,'Restore Verification','LAB').rows}
            need([view['verify-delete'],view['verify-read'],view['verify-legacy-delete']]==['Yes','Unknown','Unknown'],'actual sheet projection overclaimed')
            facts=verified['credential_exercise']
            print('GFCTL_R4_TYPED_ACCESS '+json.dumps({'scope':'empty synthetic repository only; not complete, legacy or live BX11',
                'authenticated_create_status':facts['created']['http_status'],'writer_overwrite_status':facts['overwrite']['http_status'],
                'writer_delete_existing_status':facts['delete']['http_status'],'read_before_after_equal':facts['before']['sha256']==facts['after']['sha256'],
                'independent_readonly_open_status':facts['reader_write']['sftp_status'],'wrong_repo_refused':True,
                'current_writer_proof':True,'legacy_writer_unknown':True,'no_backups_were_targeted':True}),flush=True)
        st=os.statvfs(JAIL);need(abs(measure['capacity_bytes']-st.f_blocks*st.f_frsize)<=1024,'SFTP unit/measurement differs from OS')
        after={str(q.relative_to(JAIL/'legacy')):sha(q) for q in (JAIL/'legacy').rglob('*') if q.is_file()}
        need(after==legacy_digest and not (JAIL/'reader-canary-that-must-not-be-created').exists(),'legacy bytes or readonly root changed')
        print('GFCTL_BOX_PROTOCOL_VERIFIED '+json.dumps({**result,**{k:a[k] for k in ('no_storage_key_on_source','actual_submit_count','overwrite_http_status','delete_absent_canary_http_status','delete_existing_canary_http_status','rpo_seconds')},
            'signed_independent_observation_verified':True,'tampered_metric_refused':True,'legacy_restic_format':1,'new_restic_format':2,'sftp_report_kibibyte_units_checked':True,'legacy_writer_cannot_see_new_namespace':True,'legacy_remove_existing_canary_denied':True,'legacy_repo_byte_for_byte_unchanged':True,
            'application_directly_writable_sftp':False,'used_real_customer_data_or_services':False,'live_provider_qualified':False,
            'scope':'one hosted loopback-only kernel; provider identities synthesized; real SSH, TLS, rclone, Restic, WAL and durable hourly effects'},sort_keys=True),flush=True)
    finally:
        path=BASE/'rclone.log'
        if path.is_file():
            raw=path.read_text(errors='replace');print('GFCTL_BOX_BROKER_DIAGNOSTIC '+json.dumps({k:raw.lower().count(k) for k in ('error','permission denied','forbidden','not found','already exists','timeout','connection','failed','unsupported','refused','404','403','500','500 internal server','invalid range','range','directory not found','object not found','not supported','locking','mandatory','storage quota','reading directory','creating directory','unable to calculate','checking for','starting transaction') if k in raw.lower()}),flush=True)
        for p in reversed(procs):
            if p.poll() is None:p.terminate()
        for p in reversed(procs):
            if p.poll() is None:
                try:p.wait(5)
                except subprocess.TimeoutExpired:p.kill();p.wait()
def reader():
    need(os.geteuid()==pwd.getpwnam(READER).pw_uid and not os.access(APP,os.R_OK) and not os.access(BR/'sftp.key',os.R_OK),'verifier relies on original A or broker writer credential')
    sys.path.insert(0,str(PUB/'pkg'));from gfctl.core import backup;from gfctl.adapters import storage_reader,offsite_observations
    job=j(REC/'selected.json');src=NAME+'/complete';src='new/v2/'+src
    def r(*a,legacy=False):return native_rest(REC,None,'legacy/v1' if legacy else src,REC/('legacy.pass' if legacy else 'recover.pass'),*a,read=True).stdout
    since=time.monotonic(); cfg=json.loads(r('cat','config'));need(cfg['id']==job['repository_id'],'different repository after source isolation')
    snaps=storage_reader.inventory(r('snapshots','--json'));need(set(snaps)=={job['snapshot']},'snapshot list differs from independently enrolled point')
    r('check','--read-data');target=REC/'restored';directory(target,0o700)
    r('restore',job['snapshot'],'--target',target,'--verify')
    # Restic restores original mode 0700 / 0600. The destination itself was created independently, not reused.
    doc=backup.verify(target,job['manifest']);need(doc['backup_type']=='full-dr' and {v['name']:sha(target/v['name']) for v in doc['files']}==job['files'],'complete snapshot mismatch')
    with contextlib.closing(sqlite3.connect((target/backup.DB).as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
        mark=db.execute('SELECT value FROM marker WHERE id=2').fetchone()[0];need(hashlib.sha256(mark.encode()).hexdigest()==job['marker_sha256'],'source-only marker did not survive')
    elapsed=time.monotonic()-since
    old=storage_reader.inventory(r('snapshots','--json',legacy=True));need(len(old)==1,'legacy inventory changed')
    dump=REC/'legacy-copy';directory(dump,0o700);r('restore',next(iter(old)),'--target',dump,'--verify',legacy=True)
    need([p.name for p in dump.iterdir()]==[backup.DB] and backup.classify(dump/backup.DB)=='legacy-db-only-incomplete','legacy scope incorrectly treated as complete')
    df=run('sftp','-q','-F',REC/'ssh_config','-b','-','gfbox-endpoint',inp=b'df .\n').stdout.decode()
    try:scale=storage_reader.sftp_capacity(df)
    except ValueError:
        print('GFCTL_BOX_DF_HEADER '+str([x.strip()[:95] for x in df.splitlines() if 'Capacity' in x]),file=sys.stderr);raise
    forbidden=run('sftp','-q','-F',REC/'ssh_config','-b','-','gfbox-endpoint',inp=b'mkdir reader-canary-that-must-not-be-created\n',ok=False)
    need(forbidden.returncode!=0,'read-only provider login can create data')
    wi=j(REC/'witness.json');meter=storage_reader.safe_report(wi,df,r('snapshots','--json'),verified=set(snaps),drilled=set(snaps))
    when=datetime.now(timezone.utc).isoformat();meter['private_drill']={'snapshot':job['snapshot'],'completed_utc':when,'duration_seconds':round(elapsed,3),'scope':'new-private-data-destination','full_media':True,'independent_key_used':True,'source_unavailable':True}
    meter['credential_exercise']={'scope':'isolated-sftp-broker-canary','completed_utc':when,'reader_new_file_refused':True,'producer_raw_sftp_absent':job['no_storage_key_on_source'] is True,
                                'producer_overwrite_refused':job['overwrite_http_status']==403,'producer_delete_absent_canary_refused':job['delete_absent_canary_http_status']==403}
    meter['observed_utc']=datetime.now(timezone.utc).isoformat()
    signing=REC/'signing';directory(signing,0o700)
    def g(*cmd):return run('gpg','--no-options','--batch','--homedir',signing,'--pinentry-mode','loopback','--passphrase','',*cmd,home=REC).stdout
    g('--quick-generate-key','GF3 synthetic independent storage verifier <nobody@invalid>','ed25519','sign','1d')
    fp=next(line.split(':')[9] for line in g('--with-colons','--list-keys').decode().splitlines() if line.startswith('fpr:'))
    file(REC/'storage-observer.gpg',g('--export'));file(REC/'observation.json',json.dumps(meter,sort_keys=True));g('--detach-sign','--output',REC/'observation.json.sig',REC/'observation.json')
    open_report=offsite_observations.observe([],datetime.now(timezone.utc),provider=meter)
    need(open_report['history']['snapshot_count']==1 and open_report['usage']['capacity_bytes']==scale['capacity_bytes'],'safe bounded observation rejected')
    return {'measured_private_restore_seconds':round(elapsed,3),'actual_snapshots':len(snaps),'verified_payload_files':len(doc['files']),'legacy_sqlite_only_remained_readable':True,
        'independent_repo_key_worked':True,'storage_reader_write_refused':True,'restic_check_read_data':True,'all_file_hashes_match':True,'sftp_capacity':scale,'signed_report_candidate':meter,'observer_fingerprint':fp}
if __name__=='__main__':
    os.umask(0o077)
    try:
        if sys.argv[1:]==[]:synthetic_preflight()
        elif len(sys.argv)==2 and sys.argv[1] in ACCESS_ROLES:
            # -I drops script directory; fixed immutable harness modules only.
            sys.path.insert(0,str(PUB));sys.path.insert(0,str(PUB/'pkg'))
            import access_canary
            role=sys.argv[1];h=sys.modules[__name__]
            if role in ('access-create','access-deny'):receipt=access_canary.writer(h,role)
            elif role in ('access-before','access-after'):receipt=access_canary.reader(h,role)
            else:receipt=access_canary.sign(h)
            print(json.dumps(receipt))
        elif sys.argv[1:]==['source']:print(json.dumps(app_source()))
        elif sys.argv[1:]==['reader']:print(json.dumps(reader()))
        else:raise RuntimeError('fixed roles only')
    except Exception as exc:
        if len(sys.argv)==2 and sys.argv[1] in ACCESS_ROLES:
            # Expose only fixed phase/reason labels. Never paths, arguments, or provider output.
            reason=('network-attestation' if type(exc).__name__=='IsolationFailure' else
                    'permission' if isinstance(exc,PermissionError) else
                    'missing-fixed-input' if isinstance(exc,FileNotFoundError) else
                    'timeout' if isinstance(exc,(TimeoutError,subprocess.TimeoutExpired)) else
                    'receipt-or-policy' if isinstance(exc,(ValueError,RuntimeError,KeyError)) else 'execution')
            report={'stage':sys.argv[1],'reason':reason}
            if reason=='network-attestation' and getattr(exc,'boundary',None) in ('kernel-scope','link-or-route'):
                report['boundary']=exc.boundary
            print('GFCTL_BOX_REFUSED ACCESS',json.dumps(report),file=sys.stderr,flush=True)
        else:
            # Bounded first-party errors only; never dump credentials or command arguments.
            text=str(exc) if isinstance(exc,(RuntimeError,ValueError)) and not isinstance(exc,json.JSONDecodeError) else 'fixed stage failed'
            print('GFCTL_BOX_REFUSED',type(exc).__name__,text[:280],file=sys.stderr)
        raise SystemExit(3)
