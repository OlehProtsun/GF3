"""Boot the pinned R3 GF3 ONLY on a new private copy of B's completed restore; never release a writer."""
from __future__ import annotations
from contextlib import closing
import hashlib,importlib.util,json,os,re,secrets,shutil,sqlite3,subprocess,sys,time,uuid
from pathlib import Path
C=Path('/mnt/gfctl-dr-input');s=importlib.util.spec_from_file_location('fixture',C/'guest.py');f=importlib.util.module_from_spec(s);s.loader.exec_module(f)
R=Path('/run/gf3-evening-media');APP='3da3c9d10177e75ceeb9508dcecfe7fd06049492';P='sha256:4c1b3242a7d09a785451ff86f10f7c2d7f03132a926e11e0309ad3da8e49456d'
CONF='sha256:eba6f5939eb404e0a077c4e5c0040a16b54494b94519f71befe706852206ea8e';REF='localhost:5000/gfctl-disposable@'+P
def dock(*argv,bytes_=None,check=True,timeout=70):
    return f.run('/usr/bin/docker','--host','unix:///run/docker.sock',*argv,bytes_=bytes_,check=check,timeout=timeout)
def main():
    os.umask(0o077);g=f.guard();i=f.INFO;f.need(g['role']=='b' and i.get('workload')=='stock-r3-three-guest' and not Path('/opt/gf').exists(),'not an independently staged disposable recovery B')
    truth=f.read_target();f.need(truth['ef_entries']==90 and truth['disk']==g['disk'],'fresh verified stock restore on B disk required')
    f.need(not Path('/dev/disk/by-label/GF3_R3_A').exists() and not Path('/run/docker.sock').exists(),'foreign source media or existing unrelated container engine')
    R.mkdir(mode=0o755);f.run('mount','-t','iso9660','-o','ro,nosuid,nodev,noexec','/dev/disk/by-label/GF3_R3_B',R)
    f.need(not any(p.name in ('SQLite.db','manager-name','manager-password') for p in R.rglob('*')),'data on B application media')
    f.run('python3','-IB',R/'guest_install_debs.py',R/'ubuntu-debs.tar','--start-lab-docker',env={'GF3_TEST_NONCE':i['run'][:8]},timeout=700)
    load=json.loads(f.run('python3','-IB',R/'guest_stage_oci.py',g['vm_uuid'],timeout=570).stdout)
    f.need(load.get('source_sha')==APP and load.get('manifest')==P and load.get('config')==CONF and load['runtime_id'] in (P,CONF)
           and load.get('ordered_diffIDs')==9 and load['empty_daemon_original'] is True,'stock OCI identity not independently retained')
    config=json.loads(Path('/etc/gfctl-v2/disposable-lab.json').read_bytes());origin=Path(config['root'])/'work'/'installed-restores'/truth['volume']
    f.need(origin.is_relative_to(Path('/var/lib/gfctl-lab')) and origin.stat().st_dev==f.DATA.stat().st_dev,'wrong authoritative material')
    before={n:f.sha(origin/n) for n in truth['files']};f.need(before==truth['files'] and len(before)==2,'unexpected restore or copy set')
    fd=f.DATA/'private-stock-rehearsal';fd.mkdir(mode=0o700);clone=fd/'data';clone.mkdir(mode=0o700)
    media=clone/'communication-gifs';media.mkdir(mode=0o700)
    for name in before:
        a=origin/name;b=clone/name;shutil.copyfile(a,b);b.chmod(0o600);f.need(f.sha(b)==before[name] and not a.samefile(b),'clone is not independently materialized')
    for p in [clone,media,*[clone/n for n in before]]:os.chown(p,1654,1654)
    vol=secrets.token_hex(16)
    for x,body in ((fd/'generation','v2'),(fd/'volume',vol),(clone/'.gfctl-volume-id',vol)):f.write(x,(body+'\n').encode(),0o444)
    with closing(sqlite3.connect((origin/'SQLite.db').as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
        rows=db.execute('SELECT id, title, gif_attachment_json FROM communication_message').fetchall();f.need(len(rows)==1,'ambiguous synthetic communication')
        msg,tag,gif=rows[0];attrs={k.lower():v for k,v in json.loads(gif).items()};gid=uuid.UUID(attrs['key']);f.need(gid.hex=='aabbccddeeff00112233445566778899' and hashlib.sha256(tag.encode()).hexdigest()==truth['marker_sha256'],'wrong recovered A-specific marker')
    # A private trusted proxy range is required by stock GF3 even with all container network interfaces disabled.
    bridge='gf3dr-private-smoke';f.need(not dock('network','inspect',bridge,check=False).returncode==0,'foreign smoke network')
    dock('network','create','--internal','--subnet','192.168.248.0/29',bridge)
    net=json.loads(dock('network','inspect',bridge).stdout)[0]
    f.need(net['Internal'] is True and not net.get('Containers') and len(net['IPAM']['Config'])==1 and net['IPAM']['Config'][0]['Subnet']=='192.168.248.0/29','unexpected private network')
    vals={'ASPNETCORE_ENVIRONMENT':'Production','DatabaseStartup__Generation':'v2','DatabaseStartup__RequireExistingDatabase':'true','DatabaseStartup__BackupBeforeMigrate':'true','DatabaseStartup__ExpectedSchemaSha256':'409025dbfc4154af603c0966cc9f5f390b5cf0ee4560695dab43deab6a002263','ConnectionStrings__Default':'Data Source=/data/SQLite.db','AllowedHosts':'localhost;127.0.0.1','Jwt__SigningKey':secrets.token_hex(48),'GF3_TRUSTED_PROXY_CIDR':'192.168.248.0/29','Push__Enabled':'false','Smtp__Host':'127.0.0.1','Smtp__Port':'2525','AdminTools__Enabled':'false'}
    envf=fd/'workload.env';f.write(envf,(''.join(k+'='+v+'\n' for k,v in vals.items())).encode())
    bindings=[(clone,'/data',False),(fd/'generation','/run/gfctl/enrolled-generation',True),(fd/'volume','/run/gfctl/enrolled-volume',True)]
    args=['create','--pull','never','--network','none','--cap-drop','ALL','--security-opt','no-new-privileges','--restart','no','--env-file',str(envf)]
    for src,dst,ro in bindings:args+=['--mount',f'type=bind,source={src},target={dst},bind-propagation=rprivate'+(',readonly' if ro else '')]
    cid=dock(*args,REF).stdout.decode().strip();f.need(re.fullmatch(r'[a-f0-9]{64}',cid),'unknown container')
    def check():
        k=json.loads(dock('container','inspect',cid).stdout)[0]
        f.need(k['Id']==cid and k['Image']==load['runtime_id'] and k['Config']['Image']==REF and k['HostConfig']['NetworkMode']=='none'
               and k['HostConfig']['RestartPolicy']['Name']=='no' and not k['HostConfig']['PortBindings']
               and sorted((m['Source'],m['Destination'],m['RW'],m['Type']) for m in k['Mounts'])==sorted((str(x),y,not z,'bind') for x,y,z in bindings),'unexpected writable attachment, image, publication or route')
        return k['State']
    def http(method,path,body=None,token=None):
        f.need(method in ('GET','POST') and re.fullmatch(r'[/a-zA-Z0-9._-]+',path),'unapproved request target')
        cfg='url = "http://127.0.0.1:8080'+path+'"\n'
        if token:f.need(re.fullmatch(r'[A-Za-z0-9._-]+',token),'improper test auth token');cfg+='header = "Authorization: Bearer '+token+'"\n'
        if body is not None:
            v=json.dumps(body,separators=(',',':'));cfg+='header = "Content-Type: application/json"\ndata-binary = "'+v.replace('\\','\\\\').replace('"','\\"')+'"\n'
        r=dock('exec','--interactive',cid,'curl','--noproxy','*','--max-time','7','--silent','--show-error','--request',method,'--header','Host: localhost','--write-out','\n%{http_code}','--config','-',bytes_=cfg.encode(),check=False,timeout=15)
        if r.returncode:return None
        raw,status=r.stdout.rsplit(b'\n',1);return raw if status==b'200' and len(raw)<8<<20 else None
    f.need(check()['Status']=='created','did not create stock app without starting it')
    dock('start',cid)
    try:
        for _ in range(90):
            f.need(check()['Running'],'stock private GF3 did not stay alive')
            if json.loads(http('GET','/api/health') or b'null')=={'status':'ok','canConnect':True}:break
            time.sleep(1)
        else:raise RuntimeError('private stock GF3 health unavailable')
        f.need(dock('exec',cid,'id','-u').stdout.strip()==b'1654','wrong stock UID')
        login=json.loads(http('POST','/api/auth/login',i['manager']) or b'null')
        f.need(login and login['session']['isSystemManager'] is False,'disposable non-system manager unavailable')
        mode=json.loads(http('POST','/api/auth/manager-mode',{'mode':'pc'},login['accessToken']) or b'null')
        f.need(mode and mode['session']['workspaceMode']=='pc','missing stock operator session')
        rows=json.loads(http('GET','/api/communications',token=mode['accessToken']) or b'null')
        f.need(any(m['id']==msg and m['title']==tag and uuid.UUID(m['gif']['key'])==gid for m in rows if m.get('gif')),'stock API did not serve exactly the A-specific restored row')
        got=http('GET',f'/api/communications/{msg}/gif/{gid}',token=mode['accessToken'])
        f.need(got is not None and len(got)==attrs['size']==42 and hashlib.sha256(got).hexdigest()==before['communication-gifs/'+gid.hex+'.gif'],'wrong authenticated recovery media bytes')
        if i.get('planned'):
            import datetime
            now=datetime.datetime.now(datetime.timezone.utc)
            marker='GF3-B-'+i['run']
            new=json.loads(http('POST','/api/communications',{'title':marker,'body':'Private move witness',
                'visibleFromUtc':(now-datetime.timedelta(minutes=1)).isoformat(),'deadlineAtUtc':(now+datetime.timedelta(days=1)).isoformat()},mode['accessToken']) or b'null')
            f.need(new and new['title']==marker and new['id']!=msg,'B commit missing')
            with closing(sqlite3.connect((clone/'SQLite.db').as_uri()+'?mode=ro',uri=True)) as db:
                f.need(db.execute('SELECT id FROM communication_message WHERE title=?',(marker,)).fetchall()==[(new['id'],)],'wrong business row')
            f.deliver()
        idx=http('GET','/');assets=json.loads((R/'producer.json').read_bytes())['independently_verified_contents']
        f.need(idx and hashlib.sha256(idx).hexdigest()==assets['app/wwwroot/index.html']['sha256']
            and json.loads(http('GET','/version.json'))==assets['app/wwwroot/version.json'],'wrong actual frontend')
    finally:
        if check()['Running']:dock('stop','--time','15',cid,timeout=25)
    f.need(check()['Running'] is False and f.no_route() and all(f.sha(origin/n)==v for n,v in before.items()),'working B recovery volume changed or application left running')
    print(json.dumps({'health':'ok','database_connected':True,'media_hash_matches':True,'stock_non_system_manager_authenticated':True,
          'source_marker_sha256':truth['marker_sha256'],'unchanged_primary':True,'application_stopped':True,'external_network':False,
          'image_immutable_platform':P,'image_runtime_id':load['runtime_id'],'source_revision':APP,'actual_ef_entries':90,'stock_frontend_archive_match':True,
          'data_served_from':'new clone of independently restored B disk, never A or a shared seed','business_write_read_back':i.get('planned') is True,'real_cutover':False},sort_keys=True))
if __name__=='__main__':
    try:main()
    except Exception as e:
        print('GFCTL_DR_STOCK_REFUSAL',type(e).__name__,getattr(e,'returncode',None),file=sys.stderr)
        if isinstance(e,RuntimeError):print(str(e),file=sys.stderr)
        if isinstance(e,subprocess.CalledProcessError):
            for l in (e.stderr or b'').decode(errors='replace').splitlines():
                if l.startswith(('RuntimeError:','AssertionError:')):print(l[:180],file=sys.stderr)
        raise SystemExit(3)
