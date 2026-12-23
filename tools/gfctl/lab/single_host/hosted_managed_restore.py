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


# Only finite diagnostics from a real materialized test clone. Never export raw container output,
# exception messages, deserialized Docker environment, DB rows, source paths or credentials.
_PHASES={'image-config','created-config','start','wait-health','loopback-http-db','authenticate-and-read-gif','served'}
LOG_CLASSES={
 'filesystem-readonly':(b'read-only file system',b'readonly filesystem'),
 'filesystem-permission':(b'permission denied',b'unauthorizedaccessexception'),
 'database-readonly':(b'attempt to write a readonly database',),
 'database-open':(b'unable to open database file',),
 'dotnet-jit-memory':(b'failed to create coreclr',b'failed to allocate executable memory'),
 'dotnet-icu':(b'icu package installed',),
 'database-config':(b'missing protected sqlite database',b'maintenance requires the protected production sqlite configuration'),
 'native-volume-enrollment':(b'gfctl_v2_refused',),
 'sqlite-io':(b'disk i/o error',), 'sqlite-lock':(b'database is locked',),
 'managed-memory':(b'outofmemoryexception',b'out of memory'),
 'dotnet-unhandled':(b'unhandled exception',),'graceful-lifetime':(b'application is shutting down',),
 'kestrel-listening':(b'now listening on:',b'application started.'),
 'dotnet-dataprotection':(b'microsoft.aspnetcore.dataprotection',),
 'native-loader':(b'dllnotfoundexception',b'cannot open shared object file'),
 'oci-create':(b'oci runtime create failed',b'runc create failed'),
 'task-create':(b'failed to create task',),'log-driver-init':(b'failed to initialize logging driver',),
 'bind-source-missing':(b'bind source path does not exist',),
 'mount-config-invalid':(b'invalid mount config',b'invalid volume specification',b'duplicate mount point'),
 'env-file-open':(b'open /proc/self/fd/',),'docker-daemon-unavailable':(b'cannot connect to the docker daemon',),
 'docker-runtime-system':(b'error response from daemon',b'error during container init'),
 'log-single-file-compression':(b'compression cannot be enabled when max file count is 1',),
 'cgroup':(b'cgroup',b'failed to write'),
 'namespace-or-mount':(b'failed to create namespace',b'error mounting',b'failed to mount',b'mount propagation'),
 'operation-denied':(b'operation not permitted',),
 'seccomp':(b'seccomp',),'apparmor':(b'apparmor',),'disk-full':(b'no space left',),
 'memory-policy':(b'cannot allocate memory',b'memory limit',b'cannot set memory'),
}
def classified(raw):
    q.need(type(raw) is bytes and len(raw)<=3<<20,'unbounded-clone-log-input')
    raw=raw.lower()
    return sorted(k for k,phrases in LOG_CLASSES.items() if any(s in raw for s in phrases))
def bounded_local_log(config):
    # The Docker local driver defaults to compressing *rotated* files. With a one-file cap
    # its real logger constructor refuses startup unless compression is explicitly disabled.
    return config=={'Type':'local','Config':{'max-size':'2m','max-file':'1','compress':'false'}}

def extra_isolation(hc):
    # Same native readbacks already observed by the short KVM probe. No added capability,
    # automatic published ports or weaker /tmp options even when the kernel normalizes the size.
    opt=hc.get('Tmpfs')
    if not (hc.get('CapAdd') in (None,[]) and hc.get('PublishAllPorts') in (None,False) and
            type(opt) is dict and set(opt)=={'/tmp'} and type(opt['/tmp']) is str):return False
    flags=opt['/tmp'].split(',')
    return (len(flags)==len(set(flags))==5 and {'rw','noexec','nosuid','nodev'}<=set(flags) and
            (set(flags)-{'rw','noexec','nosuid','nodev'}) in ({'size=64m'},{'size=65536k'},{'size=67108864'}))

def safe_state(raw):
    health=raw.get('Health',{});h=health.get('Status') if isinstance(health,dict) else None
    status=raw.get('Status');exit_=raw.get('ExitCode');pid=raw.get('Pid')
    def stamp(key):
        value=raw.get(key);return value if type(value) is str and re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,9})?Z',value) else None
    def boolean(key):
        a=raw.get(key);return a if type(a) is bool else None
    error=raw.get('Error');error_classes=classified(error.encode('utf-8','replace')) if isinstance(error,str) and len(error)<=16000 else None
    return {'status':status if status in ('created','running','paused','restarting','removing','exited','dead') else None,
      'health':h if h in ('none','starting','healthy','unhealthy') else None,'exit':exit_ if type(exit_) is int and -1<=exit_<=255 else None,
      'pid_zero':(pid==0) if type(pid) is int and pid>=0 else None,'oom':boolean('OOMKilled'),'running':boolean('Running'),
      'restarting':boolean('Restarting'),'paused':boolean('Paused'),'dead':boolean('Dead'),'has_error':bool(raw.get('Error')),
      'started':stamp('StartedAt'),'finished':stamp('FinishedAt'),'error_classes':error_classes}
def failure_kind(e):
    if e is None:return None
    if isinstance(e,(TimeoutError,subprocess.TimeoutExpired)):return 'timeout'
    if isinstance(e,sqlite3.Error):return 'sqlite'
    if isinstance(e,OSError):return 'filesystem-or-process'
    if isinstance(e,(KeyError,TypeError,json.JSONDecodeError)):return 'schema'
    if isinstance(e,(ValueError,RuntimeError)):return 'refused'
    return 'unknown'
def attempt(phase_effect,finish,diagnose):
    phase='image-config';primary=cleanup=None
    def step(v):
        nonlocal phase
        q.need(v in _PHASES,'unknown-clone-phase');phase=v
    try: readback=phase_effect(step)
    except BaseException as fault:primary=fault
    try: finish()
    except BaseException as fault:cleanup=fault
    if primary is not None or cleanup is not None:
        try:diagnose(phase,failure_kind(primary),failure_kind(cleanup))
        except Exception:pass # Never replace the primary/cleanup exception with a reporting failure.
        if primary is not None:raise primary
        raise cleanup
    return readback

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
                  '--log-driver','local','--log-opt','max-size=2m','--log-opt','max-file=1','--log-opt','compress=false',observed['app_image'])
                r=subprocess.run(cmd,pass_fds=(efd,),stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=45,env=q.ENV)
                created=r.stdout.decode().strip();q.need(r.returncode==0 and q.match(q.H64,created),'failed-to-create-dedicated-disconnected-GF3')
            samples={};profile={};t0=time.monotonic()
            start_report={'attempted':False,'acknowledged':False,'cli_status':None,'message_classes':None}
            def envmap(entries):
                q.need(type(entries) is list and all(type(v) is str and '=' in v for v in entries),'invalid-independent-environment-list')
                parsed=dict(e.split('=',1) for e in entries);q.need(len(parsed)==len(entries),'duplicate-independent-environment-setting')
                return parsed
            def inspect():
                # A non-changing, separately-created clone must be established before reading more details or sending SIGTERM.
                [a]=json.loads(docker('container','inspect',created));hc=a['HostConfig']
                q.need(a['Id']==created and a['Name']=='/'+clone and a['Image']==observed['app_image'] and
                       a['Config']['Labels']['gfctl.request']==rid and hc['NetworkMode']=='none' and
                       not hc.get('PortBindings') and hc['RestartPolicy']['Name']=='no' and not hc['Privileged']
                       and hc['ReadonlyRootfs'] is True and hc['CapDrop']==['ALL'] and extra_isolation(hc) and
                       len(a['Mounts'])==1 and all(a['Mounts'][0].get(k)==val for k,val in
                      {'Type':'volume','Name':volume,'Source':str(permitted),'Destination':'/data','RW':True}.items()),
                       'GF3-clone-is-not-private-independent-and-off-network')
                return a
            def observe(label):
                q.need(label in ('before-cleanup','after-cleanup'),'unknown-clone-cleanup-observation')
                s=inspect()['State'];samples[label]=safe_state(s);return s
            def serve(step):
                # The one-use intent is already bound to this exact private immutable container.
                step('image-config');[image]=json.loads(docker('image','inspect',observed['app_image']));cfg=image['Config']
                profile['official_workload']=cfg['Entrypoint']==['dotnet','WebApi.dll'] and cfg.get('Cmd') in (None,[]) and cfg['User']=='app' and cfg['WorkingDir']=='/app'
                q.need(profile['official_workload'],'different-immutable-clone-process')
                expected_env={**envmap(cfg['Env']),**env}
                step('created-config');a=inspect();hc=a['HostConfig'];actual=a['Config']
                profile.update(bounded_local_log=bounded_local_log(hc.get('LogConfig')),
                    memory_limit=hc['Memory']==hc['MemorySwap']==1<<30,pids=hc['PidsLimit']==192,
                    no_new_privileges=hc['SecurityOpt'] in (['no-new-privileges:true'],['no-new-privileges=true'],['no-new-privileges']),
                    same_process=actual['Entrypoint']==cfg['Entrypoint'] and actual.get('Cmd') in (None,[]) and actual['WorkingDir']=='/app' and actual['User']=='app',
                    exact_private_env=envmap(actual['Env'])==expected_env,initially_created=a['State']['Status']=='created')
                q.need(all(x is True for x in profile.values()),'nonmatching-private-clone-configuration')
                step('start');start_report['attempted']=True
                proc=subprocess.run((*DOCKER,'start',created),stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=30,env=q.ENV,cwd='/')
                start_report['cli_status']=proc.returncode if 0<=proc.returncode<=255 else -1
                start_report['message_classes']=classified(proc.stderr) if len(proc.stderr)<=65536 else None
                start_report['acknowledged']=proc.returncode==0 and proc.stdout==created.encode('ascii')+b'\n'
                q.need(start_report['acknowledged'],'GF3-copy-not-started')
                step('wait-health');deadline=time.monotonic()+120
                while time.monotonic()<deadline:
                    state=inspect()['State'];q.need(state['Status']=='running','restored-GF3-exited')
                    if state.get('Health',{}).get('Status')=='healthy':break
                    time.sleep(2)
                else:raise ValueError('restored-GF3-did-not-become-healthy')
                step('loopback-http-db')
                health=json.loads(docker('exec',created,'/usr/bin/curl','--noproxy','*','--fail','--silent','--max-time','8','http://127.0.0.1:8080/api/health'))
                q.need(health['status']=='ok' and health['canConnect'] is True,'restored-GF3-HTTP-DB-unhealthy')
                step('authenticate-and-read-gif');items=app_content(clone,copy);step('served');return items
            def finish():
                # This distinct restore copy is also shut down gracefully. No implicit hard kill.
                if not start_report['attempted']:return  # The attestation refused before any start. No service is stopped.
                old=observe('before-cleanup');started=old['StartedAt']
                if old['Running'] is True:
                    docker('container','stop','--signal=SIGTERM','--timeout=-1','--',created,timeout=65)
                from gfctl.adapters.single_host_rollback import _clean_exit
                _clean_exit(observe('after-cleanup'),started)
            def diagnose(phase,primary,cleanup):
                logs=None
                try:
                    c=inspect();samples['latest']=safe_state(c['State']);q.need(start_report['attempted'] and bounded_local_log(c['HostConfig'].get('LogConfig')),'unexpected-private-log-bound')
                    r=subprocess.run((*DOCKER,'logs','--tail','48',created),stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                                     env=q.ENV,cwd='/',timeout=8,check=False)
                    if r.returncode==0:logs=classified(r.stdout)
                except (KeyError,TypeError,ValueError,RuntimeError,OSError,subprocess.SubprocessError):pass
                record={'kind':'LAB_NATIVE_RESTORE_REFUSED_DIAGNOSTIC/1','request':rid,'backup':request,'phase':phase,'primary_class':primary,
                        'cleanup_class':cleanup,'static_profile':profile,'docker_start':start_report,'samples':samples,'log_classes':logs,'elapsed_ms':min(2000000,max(0,int((time.monotonic()-t0)*1000))),
                        'contains_raw_output':False,'complete':False,'verified_separate_files':True,'verified_manifest_sha256':row['result_sha256'],
                        'ef_rows':len(src['content']['ef']),'production_authorized':False}
                owner.exclusive(site/'refusal.json',q.canon(record))
            readback=attempt(serve,finish,diagnose)
            q.need(inspect()['State']['Running'] is False and witness.basis(copy,sealed=True)==physical and witness.basis(point,sealed=True)==src
                   and owner.side(where)==observed,'incumbent-or-source-point-not-preserved')
            evidence={'kind':'LAB_INSTALLED_V2_SAME_HOST_RESTORE_TO_NEW_GF3/1','backup_request':request,'restore_request':rid,
                'manifest_sha256':row['result_sha256'],'source_release':observed['release'],'config_id':observed['app_image'],
                'clone_id':created,'independent_volume':True,'independent_machine':False,'restored_http_ok':True,'can_connect':True,
                'network_none':True,'source_untouched':True,'clone_stopped':True,'ef_count':len(src['content']['ef']),
                'managed_messages_authenticated':readback,'same_server_lab_only':True,'production_authorized':False}
            owner.exclusive(site/'complete.json',q.canon(evidence));print('LAB_V2_RESTORE_HTTP_DB_GIF_VERIFIED',flush=True)
            return evidence
