"""One physical GF3 startup from an installed owner's verified local Backup. Disposable guest only."""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import time
import subprocess
import uuid

import qualification as q
import managed_backup_witness as witness

DOCKER=('/usr/bin/docker','--host=unix:///run/docker.sock')
MEDIA=Path('/run/gf3-evening-media')
DEFAULT_KEYS=('ASPNETCORE_ENVIRONMENT DOTNET_ENVIRONMENT ASPNETCORE_URLS AllowedHosts ConnectionStrings__Default '
              'GF3_CONNECTION_STRING GF3_ADMIN_ENABLED GF3_ADMIN_ALLOW_REMOTE GF3_ADMIN_ALLOW_WRITE GF3_ADMIN_DEVELOPER_PASSWORD '
              'GF3_BOOTSTRAP_MANAGER_PASSWORD Jwt__SigningKey Push__Enabled DatabaseStartup__RequireExistingDatabase '
              'DatabaseStartup__BackupBeforeMigrate GF3_TRUSTED_PROXY_CIDR').split()


def docker(*args, stdin=None, timeout=30, limit=1<<20):
    r=subprocess.run((*DOCKER,*map(str,args)),input=stdin,stdin=subprocess.DEVNULL if stdin is None else None,
                     stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=timeout,env=q.ENV,cwd='/')
    q.need(r.returncode==0 and len(r.stdout)<=limit,'isolated-GF3-Docker-command-did-not-complete')
    return r.stdout


def app_content(name,root):
    q.need(q.match(r'gf3-v2-verify-[a-f0-9]{32}',name),'unexpected-GF3-recovery-name')
    # Authenticate against this new clone only. Also read the real message and its GF3-authenticated media bytes.
    sql='SELECT id,gif_attachment_json FROM communication_message WHERE gif_attachment_json IS NOT NULL ORDER BY id'
    with contextlib.closing(sqlite3.connect((root/'SQLite.db').as_uri()+'?immutable=1&mode=ro',uri=True)) as db:
        db.execute('pragma trusted_schema=off'); db.execute('pragma query_only=on')
        rows=db.execute(sql).fetchmany(65)
    q.need(0<len(rows)<=64,'invalid-synthetic-message-inventory')
    def wire(method,path,body=None,token=None):
        config='url = "http://127.0.0.1:8080'+path+'"\nrequest = "'+method+'"\nheader = "Content-Type: application/json"\n'
        if token:
            q.need(q.match(r'[A-Za-z0-9._-]{8,8192}',token),'invalid-ephemeral-synthetic-GF3-session')
            config+='header = "Authorization: Bearer '+token+'"\n'
        if body:config+='data = '+json.dumps(json.dumps(body,separators=(',',':')))+'\n'
        return docker('exec','-i',name,'/usr/bin/curl','--noproxy','*','--fail','--silent','--max-time','8','--config','-',
                      stdin=config.encode(),timeout=12,limit=witness.MAX_GIF)
    login=json.loads(wire('POST','/api/auth/login',{'username':q.read(MEDIA/'manager-name',100).decode().strip(),
                                                  'password':q.read(MEDIA/'manager-password',256).decode().strip()}))
    q.need(login['session']['isSystemManager'] is False,'not-an-ordinary-fixture-manager')
    mode=json.loads(wire('POST','/api/auth/manager-mode',{'mode':'pc'},login['accessToken']))
    q.need(mode['session']['workspaceMode']=='pc','missing-GF3-manager-session')
    token=mode['accessToken'];messages=json.loads(wire('GET','/api/communications',token=token));receipts=[]
    q.need(type(messages) is list and len(messages)<=4096,'invalid-GF3-communications-index')
    for mid,raw in rows:
        meta={k.lower():v for k,v in json.loads(raw,object_pairs_hook=witness.unique).items()}
        key=uuid.UUID(meta['key'])
        q.need(type(mid) is int and mid>0 and type(meta['size']) is int and 0<meta['size']<=witness.MAX_GIF and
               any(item.get('id')==mid and item.get('gif') and uuid.UUID(item['gif']['key'])==key for item in messages),
               'restored-linked-msg-not-published-by-GF3')
        expected,_=witness.fileinfo(root/witness.MEDIA/(key.hex+'.gif'),witness.MAX_GIF,private=True)
        body=wire('GET',f'/api/communications/{mid}/gif/{key}',token=token)
        q.need(len(body)==expected['size']==meta['size'] and hashlib.sha256(body).hexdigest()==expected['sha256'],
               'restored-GF3-returned-different-GIF')
        receipts.append({'message_id':mid,'media_bytes':len(body),'sha256':expected['sha256']})
    return receipts


def run(ct,g,where,observed,w,p,keys):
    from gfctl.adapters import single_host_backup as backup,single_host_restore as restore
    from gfctl.core import backup_fs as fs
    from gfctl.tui.single_host_ops import _finish_on_hangup
    import hosted_owner_guest as owner
    q.need(g['action']=='v2-restore-trial' and all(g[k] is v for k,v in owner.perm.DENIAL.items()) and
           g['verb']=='arm-terminal' and ct.load()['owner']=='v2' and ct.load()['active'] is None,'unadmitted-native-v2-restore')
    rid=g['request'];request=input('Номер завершеної копії: ').strip()
    q.need(q.match(q.H32,request) and request!=rid,'wrong-native-v2-restore-request')
    row=ct.load()['requests'].get(request);q.need(row and row['action']=='backup-local' and
        row['status']=='backup-completed','incomplete-native-v2-restore-point')
    review=restore.plan(ct,request)
    q.need(review['release']==observed['release'] and review['manifest_sha256']==row['result_sha256'],'unbound-v2-recovery-point')
    print('LAB_V2_RESTORE_REVIEW '+request,flush=True)
    if input('Введіть RESTORE: ').strip()!='RESTORE':return None
    with _finish_on_hangup():
        def admission():
            q.need(q.admission()==(where,w,p,keys) and int(time.time())<g['expires'] and owner.side(where)==observed
                   and ct.load()['requests'][request]==row,'changed-one-host-restore-admission')
        admission();out=restore.materialize(ct,review,'RESTORE '+request)
        point=ct.state.parent/'managed-local-backups'/('local-'+request)
        copy=ct.state.parent/restore.ROOT/('local-'+request)
        physical=witness.basis(copy,sealed=True);src=witness.basis(point,sealed=True)
        q.need(physical['content']==src['content'] and physical['volume']!=src['volume'] and physical['db_inode']!=src['db_inode']
               and out['verified_separate_copy'] is True and out['application_started'] is False
               and out['manifest_sha256']==row['result_sha256'],'reopened-copy-not-independent')
        with ct.app_locks() as fds:
            ct._app_locks_held(fds);ct.current_v2_ingress();ct.maintenance_idle();admission()
            volume='gf3-v2-verify-'+rid;clone=volume
            nonce=where['hostname'][-8:];inputs=Path('/root')/('gf3-v1-qual-'+nonce)/'restore-input.json'
            source=json.loads(q.read(inputs,16384),object_pairs_hook=witness.unique)
            uid=source['uid'];env=source['env']
            q.need(source['volume']=='gf3-analogue-'+nonce and type(uid) is int and 0<uid<65535 and
                   set(env)==set(DEFAULT_KEYS) and all(type(v) is str and not any(c in v for c in ('\x00','\n','\r')) for v in env.values()) and
                   env['Push__Enabled']==env['GF3_ADMIN_ALLOW_REMOTE']==env['GF3_ADMIN_ALLOW_WRITE']==env['GF3_ADMIN_ENABLED']=='false' and
                   env['GF3_CONNECTION_STRING']==env['ConnectionStrings__Default']=='Data Source=/data/SQLite.db' and
                   source['gf3_runtime']==observed['app_image'],'wrong-restore-input-or-release')
            q.need(not docker('volume','ls','--quiet','--filter','name=^'+volume+'$').strip() and
                   not docker('ps','--all','--quiet','--filter','name=^/'+clone+'$').strip(),'preexisting-restore-volume-or-app')
            site=ct.state.parent/('recovery-drill-'+rid);site.mkdir(mode=0o700);owner.fsync_dir(site.parent)
            owner.exclusive(site/'intent.json',q.canon({'request':rid,'point':request,'manifest':row['result_sha256'],
                'boot':ct.boot_id(),'vm':where['vm_uuid'],'release':observed['release'],'incumbent':observed['app']}))
            # The first Docker effect follows a freshly confirmed, bounded SSH operator grant. Do not retry on loss.
            admission()
            q.need(docker('volume','create','--label','gfctl.test-only=one-host-restore','--label','gfctl.request='+rid,volume).decode().strip()==volume,
                   'isolated-volume-create-did-not-bind')
            permitted=owner.VOL/volume/'_data'
            raw=docker('volume','inspect',volume);[v]=json.loads(raw)
            q.need(v['Name']==volume and v['Mountpoint']==str(permitted) and v['Driver']=='local' and
                   v['Labels']=={'gfctl.test-only':'one-host-restore','gfctl.request':rid}
                   and not v.get('Options') and permitted.resolve(strict=True)==permitted and not list(permitted.iterdir())
                   and witness.node(permitted.stat())!=[observed['volume']['mount_device'],observed['volume']['mount_inode']],'different-test-only-Docker-volume')
            os.chmod(permitted,0o700);media=permitted/witness.MEDIA;media.mkdir(mode=0o700)
            paths=[witness.DB,*[witness.MEDIA+'/'+n for n in src['content']['media']]]
            for rel in paths:
                size,sh=fs.copy_private(copy/rel,permitted/rel)
                info,_=witness.fileinfo(copy/rel,witness.MAX_DB,private=True)
                q.need((size,sh)==(info['size'],info['sha256']),'different-restored-GF3-input-bytes')
                os.chown(permitted/rel,uid,uid);os.chmod(permitted/rel,0o600)
            os.chown(media,uid,uid);os.chmod(permitted,0o700);os.chown(permitted,uid,uid)
            q.need(witness.basis(permitted)['content']==physical['content'],'logical-restored-content-differs')
            env_bytes=''.join(k+'='+env[k]+'\n' for k in sorted(env)).encode()
            with q.sealed(env_bytes) as (efd,):
                # docker CLI opens /proc/self/fd in its own process: pass the sealed anonymous fd explicitly.
                cmd=(*DOCKER,'create','--name',clone,'--label','gfctl.test-only=one-host-restore','--label','gfctl.request='+rid,
                  '--pull','never','--network','none','--read-only','--restart','no','--cap-drop','ALL','--security-opt','no-new-privileges:true',
                  '--pids-limit','192','--memory','1g','--memory-swap','1g','--tmpfs','/tmp:rw,noexec,nosuid,nodev,size=64m',
                  '--mount','type=volume,source='+volume+',target=/data,volume-nocopy','--env-file','/proc/self/fd/'+str(efd),
                  '--log-driver','local','--log-opt','max-size=2m','--log-opt','max-file=1',observed['app_image'])
                r=subprocess.run(cmd,pass_fds=(efd,),stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=45,env=q.ENV)
                created=r.stdout.decode().strip();q.need(r.returncode==0 and q.match(q.H64,created),'failed-to-create-dedicated-disconnected-GF3')
            def inspect():
                [a]=json.loads(docker('container','inspect',created));hc=a['HostConfig']
                q.need(a['Id']==created and a['Name']=='/'+clone and a['Image']==observed['app_image'] and
                       a['Config']['Labels']['gfctl.request']==rid and hc['NetworkMode']=='none' and
                       not hc.get('PortBindings') and hc['RestartPolicy']['Name']=='no' and not hc['Privileged']
                       and hc['ReadonlyRootfs'] is True and hc['CapDrop']==['ALL'] and
                       len(a['Mounts'])==1 and all(a['Mounts'][0].get(k)==val for k,val in
                      {'Type':'volume','Name':volume,'Source':str(permitted),'Destination':'/data','RW':True}.items()),
                       'GF3-clone-is-not-private-independent-and-off-network')
                return a
            q.need(inspect()['State']['Status']=='created','clone-unexpectedly-running')
            try:
                # The intent encloses one exact already-created immutable ID, never the active app.
                q.need(docker('start',created).decode().strip()==created,'GF3-copy-not-started')
                deadline=time.monotonic()+120
                while time.monotonic()<deadline:
                    state=inspect()['State'];q.need(state['Status']=='running','restored-GF3-exited')
                    if state.get('Health',{}).get('Status')=='healthy':break
                    time.sleep(2)
                else:raise ValueError('restored-GF3-did-not-become-healthy')
                health=json.loads(docker('exec',created,'/usr/bin/curl','--noproxy','*','--fail','--silent','--max-time','8','http://127.0.0.1:8080/api/health'))
                q.need(health['status']=='ok' and health['canConnect'] is True,'restored-GF3-HTTP-DB-unhealthy')
                readback=app_content(clone,copy)
            finally:
                # This distinct restore copy is also shut down gracefully. No implicit hard kill.
                old=inspect();started=old['State']['StartedAt']
                if old['State']['Running'] is True:
                    docker('container','stop','--signal=SIGTERM','--timeout=-1','--',created,timeout=65)
                from gfctl.adapters.single_host_rollback import _clean_exit
                _clean_exit(inspect()['State'],started)
            q.need(inspect()['State']['Running'] is False and witness.basis(copy,sealed=True)==physical and witness.basis(point,sealed=True)==src
                   and owner.side(where)==observed,'incumbent-or-source-point-not-preserved')
            evidence={'kind':'LAB_INSTALLED_V2_SAME_HOST_RESTORE_TO_NEW_GF3/1','backup_request':request,'restore_request':rid,
                'manifest_sha256':row['result_sha256'],'source_release':observed['release'],'config_id':observed['app_image'],
                'clone_id':created,'independent_volume':True,'independent_machine':False,'restored_http_ok':True,'can_connect':True,
                'network_none':True,'source_untouched':True,'clone_stopped':True,'ef_count':len(src['content']['ef']),
                'managed_messages_authenticated':readback,'same_server_lab_only':True,'production_authorized':False}
            owner.exclusive(site/'complete.json',q.canon(evidence));print('LAB_V2_RESTORE_HTTP_DB_GIF_VERIFIED',flush=True)
            return evidence
