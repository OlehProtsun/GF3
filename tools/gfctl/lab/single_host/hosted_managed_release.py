"""Existing-v1 single-server *disposable* workload effect, not a canonical CI callback or stock enrollment.

Only the installed literate menu, the two actual stock flocks, separately signed immutable
LAB choices, an unshared guest and an fsync'd one-use intent can reach this data path.
"""
import contextlib,copy,hashlib,io,json,os,secrets,stat,subprocess,sys,time
from pathlib import Path
from types import ModuleType
import qualification as q
import managed_backup_witness as iv
import hosted_managed_ingress_trace as trace
import hosted_managed_release_inputs as src
from hosted_managed_restore import DOCKER,docker
import hosted_owner_guest as owner

KINDS={'v2-stage-release-inputs':'stage-inputs','v2-deploy-ef92':'deploy','v2-deploy-compatible':'deploy',
       'v2-rollback-compatible':'rollback','v2-refuse-incompatible':'reject','v2-write-canary':'api-only-fixture-row'}
ARROW={'v2-deploy-ef92':(src.R3,src.TWO),'v2-deploy-compatible':(src.TWO,src.COMPAT),
       'v2-rollback-compatible':(src.COMPAT,src.TWO),'v2-refuse-incompatible':(src.COMPAT,src.ONE),'v2-write-canary':(src.COMPAT,src.COMPAT)}
ANCHOR=Path('/etc/gfctl-v2-managed-hooks/startup')
LATCH=owner.STORE/'release-active.lab'
INTRO=owner.STORE/'immutable-stage.json'
UNIT='gf3-app'
def engine():
    f=src.ROOT/'locked-effect-engine.py';b=q.read(f,300<<10)
    q.need(q.sha(b)==q.read(src.ROOT/'effect-engine-sha256',64).decode(),'changed-candidate-native-effect-helpers')
    # No stock main/preparer/argv, no host selection and no hostname/SSH request.
    x=ModuleType('_gfctl_readonly_iso_release_methods');x.__file__=str(f);exec(compile(b,str(f),'exec'),x.__dict__)
    q.need(x.ROOT==Path('/opt/gf') and x.STATE==owner.PREEXISTING and x.PROJECT=='gf3','different-stock-release-workload')
    return x
def binding(g,basis):
    q.need(g['verb']=='arm-terminal' and g['action'] in KINDS,'no-named-release-test-role')
    pair=ARROW.get(g['action'],(src.R3,src.TWO))
    return {'kind':'gfctl-native-existing-v1-no-prod2-effect/1','effect':KINDS[g['action']],'from':pair[0],'target':pair[1],
       'product':q.SOURCE,'vm_uuid':g['vm_uuid'],'boot_sha256':g['boot_sha256'],'machine_sha256':g['machine_sha256'],
       'request':g['request'],'owner_grant_sha256':q.sha(q.canon(g)),'basis_sha256':g['basis_sha256'],
       'expires':g['expires'],'test_only':True,'production_authorized':False,'canonical_ci_authorized':False,
       'detached_synthetic_checkout_only':True}
def validate_role(g,owner_key,passives,extra):
    own=q.read(q.KEYS/'managed-release.pem',512);raw=q.canon(binding(g,None))
    q.need(len({q.pub_id(k) for k in (own,owner_key,*passives)})==4 and q.verify(raw,extra,own)==q.record(raw),'unbound-existing-v1-LAB-effect-role')
def volume(where):
    name='gf3-analogue-'+where['hostname'][-8:]
    return name,owner.VOL/name/'_data'
def mirror_inputs():
    path=src.ROOT/'workload-mirror.py';raw=q.read(path,32768)
    obj=ModuleType('_immutable_product_readonly_mirror')
    obj.__file__=str(path);exec(compile(raw,str(path),'exec'),obj.__dict__)
    q.need(obj.TARGET==Path('/run/gfctl-v2-workload-mirror/data') and obj.SERVICE=='gfctl-v2-workload-mirror.service' and
           obj.HELPER==Path('/usr/local/libexec/gfctl-v2-workload-mirror'),'wrong-fixed-readonly-view-product')
    return obj,raw
def mirror_view(where):
    # Independent SSH/status and all invariant checks reconstruct the enrolled volume from the physically attested machine.
    m,raw=mirror_inputs();vol,root=volume(where);doc=m.record(m.raw_file(m.CONFIG/'approved.json',4096,0o600))
    q.need(doc==m.enrollment(vol,raw) and m.raw_file(m.HELPER,32768,0o700)==raw,'wrong-fixed-LAB-view-enrollment-or-byte-side')
    m.systemd_ready();q.need(m.systemctl('is-active',m.SERVICE)==b'active','boot-time-readonly-view-service-inactive')
    ctl=m.verify_view(doc)
    q.need(ctl['kind']=='gfctl-fixed-readonly-boot/1' and ctl['kernel_readonly'] is True and ctl['boot']==Path('/proc/sys/kernel/random/boot_id').read_text('ascii').strip()
        and [ctl['source_dev'],ctl['source_ino']]==iv.node(root.stat()) and os.path.samestat(root.stat(),m.TARGET.stat())
        and os.statvfs(m.TARGET).f_flag&m.FLAGS==m.FLAGS and m.raw_file(m.UNITFILE,4096,0o644)==m.UNIT,
        'kernel-mirror-not-the-attested-native-boot-volume')
    return {**ctl,'unit_enabled_and_active':True,'helper_sha256':q.sha(raw),'unit_sha256':q.sha(m.UNIT)}
def base_image(slot):
    ids=set(docker('image','ls','--all','--quiet','--no-trunc').decode().splitlines())&{slot.platform,slot.config}
    q.need(len(ids)==1,'missing-or-ambiguous-pinned-OCI');item=next(iter(ids))
    [im]=json.loads(docker('image','inspect',item))
    q.need(im['Id']==item and im['Config']['Labels']['org.opencontainers.image.revision']==slot.release and
           (im['Os'],im['Architecture'],im['Config']['User'],im['Config']['Entrypoint'])==('linux','amd64','app',['dotnet','WebApi.dll']),
           'Docker-revision-runtime-or-user-doesnt-match-slot')
    return item
def actual_catalog(slot):
    from gfctl.adapters.release_runtime import Runtime
    raw=docker('run','--rm',*Runtime.run_options(),'--env','DOTNET_ENVIRONMENT=GfctlEvidenceLab',
               '--env','ASPNETCORE_ENVIRONMENT=GfctlEvidenceLab',base_image(slot),'--gfctl-v2-inspect-ef',limit=8<<20,timeout=140)
    cat=json.loads(raw,object_pairs_hook=iv.unique)
    q.need(cat==src.catalog(slot),'actual-Docker-EF-differs-from-independently-signed-metadata')
    return cat
def app_marker(path,value):
    q.need(not os.path.lexists(path) and (value==b'v2\n' or q.match(q.H32,value.decode('ascii').removesuffix('\n'))),
           'unknown-or-stale-fixed-volume-marker')
    fd=os.open(path,os.O_WRONLY|os.O_NOFOLLOW|os.O_CREAT|os.O_EXCL|os.O_CLOEXEC,0o400)
    with os.fdopen(fd,'wb') as out:
        out.write(value);out.flush();os.fchmod(out.fileno(),0o444);os.fsync(out.fileno())
        stat1=os.fstat(out.fileno());q.need(stat1.st_nlink==1 and stat1.st_uid==0 and stat.S_IMODE(stat1.st_mode)==0o444
              and os.path.samestat(stat1,path.lstat()),'enrollment-marker-not-owned-and-readable-to-the-nonroot-app')
    owner.fsync_dir(path.parent)

# These are the five original bind destinations in the immutable v1 HTTPS fixture, not user inputs.
NGINX_BIND_MODES={'/etc/nginx/conf.d/default.conf':False,'/etc/nginx/gf3-security':False,
    '/var/log/nginx/gf3-security':True,'/etc/nginx/certs/fullchain.pem':False,'/etc/nginx/certs/privkey.pem':False}
def protected_nginx_mounts(rows):
    from gfctl.adapters.single_host_rollback import canonical_mount_rows
    mounted=canonical_mount_rows(rows)
    q.need(set(row['Destination'] for row in mounted)==set(NGINX_BIND_MODES) and
           all(row.get('Type')=='bind' and row.get('RW') is NGINX_BIND_MODES[row['Destination']] for row in mounted),
           'original-five-Nginx-binds-or-modes-changed')
    return mounted
def protection():
    e=engine();n=e.container('nginx');network,=e.docker_json('network','inspect',e.NETWORK)
    q.need(n['State']['Running'] is True and e.timer_state()==(True,True) and n['HostConfig']['RestartPolicy']['Name']=='unless-stopped' and
        network['Name']==e.NETWORK and network['Driver']=='bridge' and network['Internal'] is True,'existing-host-protected-Guard-network-changed')
    return {'nginx':n['Id'],'nginx_image':n['Image'],'nginx_start':n['State']['StartedAt'],
            'nginx_fingerprint':q.sha(q.canon([protected_nginx_mounts(n['Mounts']),n['HostConfig']])),'network_id':network['Id'],'guard_timer':list(e.timer_state())}
def git(*args):
    env={**q.ENV,'GIT_CONFIG_NOSYSTEM':'1','GIT_CONFIG_GLOBAL':'/dev/null','GIT_CONFIG_SYSTEM':'/dev/null','GIT_ALLOW_PROTOCOL':'',
         'GIT_NO_LAZY_FETCH':'1','GIT_NO_REPLACE_OBJECTS':'1','GIT_TERMINAL_PROMPT':'0'}
    cli=('/usr/bin/git','--no-optional-locks','-C','/opt/gf','-c','core.hooksPath=/dev/null','-c','core.fsmonitor=false','-c','submodule.recurse=false')
    return subprocess.check_output((*cli,*args),env=env,stderr=subprocess.DEVNULL,stdin=subprocess.DEVNULL,timeout=35).decode('utf8').removesuffix('\n')
def admissible_git(target):
    q.need(git('remote')=='' and git('status','--porcelain','--untracked-files=no')=='' and git('rev-parse',target.release+'^{tree}')==target.tree,
           'different-dirty-or-nonlocal-GF3-tree')
def choose_git(old,new):
    admissible_git(new);q.need(git('rev-parse','HEAD')==old.release,'source-checkout-drift')
    # This qualification never moves any PROD2 ref, even in the disposable guest. Use detached, fixed exact SHA only.
    pin=git('rev-parse','refs/heads/PROD2');git('checkout','--detach','--no-recurse-submodules','--no-overwrite-ignore',new.release)
    q.need(git('rev-parse','HEAD')==new.release and git('rev-parse','refs/heads/PROD2')==pin,'wrong-selected-or-changed-incumbent-branch')
def probe_binds(image,work):
    # A missing fixed sentinel must *not* be created by Compose/engine. No app is run and no network/port is published.
    never=work/'does-not-exist';name='gfctl-bind-proof'
    q.need(not os.path.lexists(never) and not docker('ps','--all','-q','--filter','label=com.docker.compose.project='+name).strip(),'unclean-bind-negative-probe')
    doc={'services':{'probe':{'image':image,'network_mode':'none','entrypoint':['/bin/false'],'volumes':[{'type':'bind','source':str(never),
                       'target':'/run/gfctl/probe','read_only':True,'bind':{'create_host_path':False}}]}}}
    path=work/'bind-probe.json';owner.exclusive(path,q.canon(doc))
    cmd=(*DOCKER,'compose','--env-file','/dev/null','-p',name,'-f',str(path),'create','--no-build','--pull','never','probe')
    r=subprocess.run(cmd,env=q.ENV,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,timeout=35)
    fixed=('bind source path does not exist','bind source path is not a directory','bind source path is not accessible')
    def specific(error):return any(v.encode() in error.lower() for v in fixed)
    actual=docker('ps','--all','--quiet','--no-trunc','--filter','label=com.docker.compose.project='+name).decode().splitlines()
    q.need(not os.path.lexists(never),'absent-bind-was-created')
    if r.returncode:
        q.need(not actual and specific(r.stderr),'noncreating-stock-binds-not-proven')
        return
    # Some daemon versions validate a bind only at start, not create.
    q.need(len(actual)==1 and q.match(q.H64,actual[0]),'unexpected-bind-counterexample-container')
    cid=actual[0];[item]=json.loads(docker('container','inspect',cid))
    q.need(item['State']['Status']=='created' and item['State']['Running'] is False and item['Image']==image and
           item['Config']['Entrypoint']==['/bin/false'] and item['Config']['Labels']['com.docker.compose.project']==name and
           item['HostConfig']['NetworkMode']=='none' and not item['HostConfig']['PortBindings'],'inert-probe-not-verifiably-isolated')
    st=subprocess.run((*DOCKER,'container','start','--',cid),env=q.ENV,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,timeout=30)
    [ended]=json.loads(docker('container','inspect',cid))
    q.need(st.returncode!=0 and specific(st.stderr) and not os.path.lexists(never) and ended['State']['Running'] is False
           and ended['Id']==cid and ended['State']['StartedAt'].startswith('0001-01-01'),'engine-allowed-unproven-noncreating-mount')
    docker('container','rm','--',cid);q.need(not os.path.lexists(never),'missing-bind-changed-after-negative-probe')
def stage_inputs(ct,g,where,w,p,keys,observed):
    q.need(g['action']=='v2-stage-release-inputs' and observed['release']==src.R3 and not os.path.lexists(INTRO) and
           ANCHOR.is_dir() and q.read(ANCHOR/'enrolled-generation',64)==b'v2\n','not-a-new-fixed-disposable-qualification')
    vol,root=volume(where)
    with ct.app_locks() as fds:
        ct._app_locks_held(fds);ct.current_v2_ingress();ct.maintenance_idle()
        owner.admit_held_operation(ct,g,where,w,p,keys)
        folder=owner.STORE/'source-staging';folder.mkdir(mode=0o700);owner.fsync_dir(folder.parent)
        state=ct.load();deadline=time.monotonic()+540
        intent=q.canon({'request':g['request'],'owner_generation':state['generation'],'boot':ct.boot_id(),'basis':g['basis_sha256']})
        owner.exclusive(folder/'intent.json',intent)
        def ongoing():
            ct._app_locks_held(fds)
            q.need(q.guest()==where and ct.load()==state and ct.ingress() and time.monotonic()<deadline and
                   q.read(folder/'intent.json',1024)==intent and not os.path.lexists(INTRO) and owner.refs()==owner.INSTALLED,
                   'accepted-source-staging-lease-or-machine-changed')
        ongoing()
        old=src.slot(src.R3);q.need(base_image(old)==observed['app_image'],'wrong-initial-existing-v1-image')
        setup=json.loads(q.read(Path('/root')/('gf3-v1-qual-'+where['hostname'][-8:])/'restore-input.json',16384),object_pairs_hook=iv.unique)
        def uid(image):
            raw=docker('run','--rm','--pull','never','--network','none','--read-only','--cap-drop','ALL','--security-opt','no-new-privileges:true','--entrypoint','/usr/bin/id',image,'-u',limit=32,timeout=20)
            return raw==b'1654\n'
        q.need(setup['gf3_runtime']==observed['app_image'] and setup['volume']==vol and setup['uid']==1654 and root.stat().st_uid==1654
               and uid(observed['app_image']),'candidate-non-root-runtime-id-or-volume-changed')
        candidates=[]
        for sha in (src.TWO,src.COMPAT):
            slot=src.slot(sha);archive=src.archive_path(slot)
            docker('load','--input',archive,limit=16384,timeout=240)
            item=base_image(slot);q.need(uid(item),'candidate-nonroot-UID-differs');actual_catalog(slot);candidates.append([sha,item])
        path=src.ROOT/'qualified-release.pack';raw=q.read(path,90<<20);q.need(q.sha(raw)==q.read(src.ROOT/'pack-sha256',64).decode(),'wrong-exact-LAB-Git-trees')
        q.need(git('remote')=='' and git('rev-parse','HEAD')==old.release,'no-isolated-existing-Git-tree')
        subprocess.run(('/usr/bin/git','-C','/opt/gf','-c','core.hooksPath=/dev/null','index-pack','--stdin'),input=raw,stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL,env=q.ENV,timeout=90,check=True)
        # A second disconnected fixture history is complete through its own pinned BASE root.
        # Do not publish a disconnected pack with missing parents as if it were a verified graph.
        shallow=Path('/opt/gf/.git/shallow');baseline=(src.R3+'\n').encode()
        q.need(q.read(shallow,256)==baseline and git('rev-parse','refs/heads/PROD2')==src.R3,'not-the-original-test-only-shallow-history')
        owner.replace_reviewed(shallow,q.sha(baseline),baseline+(src.BASE+'\n').encode(),0o600)
        for sha in (src.BASE,src.ONE,src.TWO,src.PROTECTED,src.COMPAT):admissible_git(src.slot(sha))
        git('fsck','--strict','--no-reflogs','--no-dangling',src.R3,src.PROTECTED,src.COMPAT)
        from gfctl.adapters import single_host_rollback as rb
        q.need(rb.git_pair(git,src.COMPAT,src.TWO,src.COMPAT_TREE,src.slot(src.TWO).tree)==['FrontEnd/public/gfctl-rollback-lab.txt'],
               'real-rollback-safe-path-check-not-passed')
        try:rb.git_pair(git,src.PROTECTED,src.TWO,src.slot(src.PROTECTED).tree,src.slot(src.TWO).tree)
        except rb.Blocked:pass
        else:raise ValueError('old-protected-fixture-diff-not-refused')
        probe_binds(observed['app_image'],folder)
        # The authenticated cold inventory already includes the exact boot unit and wanted link.
        # STAGE consumes the pre-enrolled stock markers and natural-boot mirror. It does not create, start or reload either.
        import hosted_precold_mirror as pre
        stamp=q.read(ANCHOR/'enrolled-volume',64)
        q.need(q.read(ANCHOR/'enrolled-generation',64)==b'v2\n' and pre.volume_stamp(root,stamp)
               and owner.side(where)==observed,'different-LAB-enrollment-or-source-volume')
        ongoing()
        mirror=mirror_view(where);admission,initial=owner.trusted_publication(owner.control_code())
        q.need(pre.identity_read(where)[0]==pre.receipt()['startup_identity_sha256'] and mirror['enrollment_sha256']==pre.receipt()['files']['enrollment_sha256'] and
               owner.scheduler(owner.control_code())==admission['scheduler_sha256']==pre.receipt()['scheduler_after'],
               'published-cold-scheduler-or-existing-readonly-view-changed')
        out={'kind':'LAB_ONE_HOST_IMMUTABLE_INPUTS/1','request':g['request'],'source':old.release,'images':candidates,
             'source_inode':iv.node(root.stat()),'boot_mirror':mirror,'new_noncreating_compose_proved':True,'old_protected_diff_refused':True,'no_PROD2_ref_changed':True}
        owner.exclusive(INTRO,q.canon(out));q.need(owner.side(where)==observed,'staging-changed-application-or-database')
        return out

def input_plan(ct,g,where,observed):
    from gfctl.core import migrations
    from gfctl.adapters import single_host_rollback as rb
    f,t=ARROW[g['action']];old,new=src.slot(f),src.slot(t)
    q.need(observed['release']==f and not os.path.lexists(LATCH) and os.path.lexists(INTRO) and ct.load()['owner']=='v2'
           and ct.load()['active'] is None,'unqualified-or-overlapping-existing-LAB-release')
    oldcat,newcat=src.catalog(old),src.catalog(new)
    actual=owner.native.live(where['hostname']);q.need(actual['release']==f and actual['image_id']==observed['app_image']==base_image(old)
              and actual['ef']==list(old.ef_ids) and actual['schema']==old.schema and owner.side(where)==observed,'live-workload-is-not-the-reviewed-source')
    op=migrations.plan(oldcat,newcat,actual['ef'],baseline_schema=old.schema,observed_schema=actual['schema'])
    if g['action']=='v2-refuse-incompatible':
        q.need(op['eligible'] is False and len(new.ef_ids)<len(old.ef_ids),'mismatching-EF-rollback-was-not-refused')
        try:rb.git_pair(git,old.release,new.release,old.tree,new.tree)
        except rb.Blocked:pass
        else:raise ValueError('incompatible-rollback-was-also-a-migration-safe-Git-diff')
        return {'blocked':True,'stock_git_policy_refused':True,'reason':'target-cannot-open-current-EF-history','from':f,'target':t,'request':g['request'],'count':len(old.ef_ids)}
    q.need(op['eligible'] is True and op['risk'] in ('N','A','A*') and newcat['hasRuntimeSeed'] is False and
           base_image(new)!=base_image(old),'non-additive-or-unknown-release-fixture')
    if g['action']=='v2-rollback-compatible':
        q.need(old.schema==new.schema and old.ef_ids==new.ef_ids and old.compiled==new.compiled and op['risk']=='N' and
            rb.git_pair(git,old.release,new.release,old.tree,new.tree)==['FrontEnd/public/gfctl-rollback-lab.txt'],'rollback-not-an-authorized-safe-diff')
    q.need(git('rev-parse','refs/heads/PROD2')==src.R3,'even-disposable-baseline-ref-was-modified')
    state=ct.load();return {'kind':'LAB_EXISTING_V1_TEST_RELEASE_REVIEW/1','effect':KINDS[g['action']],'from':f,'target':t,'request':g['request'],
        'from_image':observed['app_image'],'target_image':base_image(new),'data':observed['data_sha256'],'source_container':observed['app'],'source_started':engine().container('gf3-app')['State']['StartedAt'],
        'volume':observed['volume'],'db_node':observed['db_inode'],'risk':op['risk'],'pending':op['pending'],'ingress':ct.current_v2_ingress(),
        'generation':state['generation'],'boot':ct.boot_id(),'ledger_sha256':q.sha(q.canon(state)),'protected':protection(),'production_authorized':False}
def bundle():
    root=owner.PREEXISTING;p=root/'active';x=p.resolve(strict=True)
    q.need(p.is_symlink() and x.parent==root and q.match(r'release-[a-f0-9]{12}-[a-zA-Z0-9_-]{1,72}',x.name),'wrong-existing-v1-release-pointer')
    return x
def cfg_at(d):
    return json.loads(q.read(d/'compose.json',1<<20),object_pairs_hook=iv.unique)
def fixed_env(d):
    env=cfg_at(d)['services']['gf3-app']['environment']
    from hosted_managed_restore import DEFAULT_KEYS
    extra={'DatabaseStartup__Generation','DatabaseStartup__ExpectedSchemaSha256','DatabaseStartup__BeforeSchemaSha256','DatabaseStartup__BeforeHistorySha256'}
    q.need(set(env) in (set(DEFAULT_KEYS),set(DEFAULT_KEYS)|extra) and all(type(v) is str and not any(c in v for c in ('\x00','\n','\r','$')) for v in env.values()) and
        env['Push__Enabled']==env['GF3_ADMIN_ALLOW_REMOTE']==env['GF3_ADMIN_ALLOW_WRITE']==env['GF3_ADMIN_ENABLED']=='false'
        and env['ConnectionStrings__Default']==env['GF3_CONNECTION_STRING']=='Data Source=/data/SQLite.db','live-config-outside-disposable-GF3-profile')
    return env
def runner_failure(result,mode):
    from hosted_managed_restore import classified
    status,size=result.returncode,len(result.stdout)
    if status:
        reason=('docker-run-reserved-exit' if status in (125,126,127) else
                'gf3-refused' if status==78 else 'process-failed')
    elif not size:reason='stdout-empty'
    elif size>=1<<20:reason='stdout-too-large'
    elif mode=='ordinary':return None
    else:
        receipts=[]
        for line in result.stdout.splitlines():
            if line.startswith(b'{'):
                try:d=json.loads(line)
                except ValueError:continue
                if type(d) is dict and 'gfctl' in d:receipts.append(d)
        if receipts==[{'gfctl':'v2','mode':'restore' if mode=='verify' else 'migrate','schemaVerified':True,'workersStarted':False}]:
            return None
        reason='invalid-receipt'
    return reason,status,size,classified(result.stderr) if len(result.stderr)<=3<<20 else []

def offline_mounts(data,volmarker,readonly,volume_name=None):
    option=',readonly' if readonly else ''
    if volume_name is None:
        db_mount=f'type=bind,source={data},target=/data,bind-propagation=rprivate'+option
    else:
        q.need(q.match(r'gf3-analogue-[a-z0-9]{8}',volume_name) and data==owner.VOL/volume_name/'_data',
               'unexpected-existing-LAB-data-volume')
        db_mount=f'type=volume,source={volume_name},target=/data,volume-nocopy'+option
    return ['--mount',db_mount,
            '--mount',f'type=bind,source={ANCHOR/"enrolled-generation"},target=/run/gfctl/enrolled-generation,bind-propagation=rprivate,readonly',
            '--mount',f'type=bind,source={volmarker},target=/run/gfctl/enrolled-volume,bind-propagation=rprivate,readonly']

def readonly_mount_probes(image,data,volmarker,volume_name):
    from gfctl.adapters.release_runtime import Runtime
    from hosted_managed_restore import classified
    result={}
    for kind,name in (('bind',None),('volume',volume_name)):
        p=subprocess.run((*DOCKER,'run','--rm',*Runtime.run_options(),*offline_mounts(data,volmarker,True,name),
                          '--entrypoint','/usr/bin/test',image,'-r','/data/SQLite.db'),
                         stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,env=q.ENV,timeout=35)
        result[kind]={'exit':p.returncode,'classes':classified(p.stderr) if len(p.stderr)<=3<<20 else []}
    return trace.exact_mount_probes(result)

def runner(image,data,volmarker,mode,target,source_env,report=None,*,volume_name=None):
    from gfctl.adapters.release_runtime import Runtime,prepare_readonly_verification
    q.need(mode in ('migrate','verify','ordinary'),'unsupported-offline-rehearsal-mode')
    q.need(mode in ('migrate','verify') or volume_name is None,'ordinary-rehearsal-requires-private-copy')
    args=['run',*([] if mode=='ordinary' else ['--rm']),*Runtime.run_options()]
    if mode=='ordinary':args+=['--label','gfctl.test-only=private-restore-rehearsal','--restart','no']
    args+=offline_mounts(data,volmarker,mode=='verify',volume_name)
    if mode=='verify':prepare_readonly_verification(data/'SQLite.db')
    env={**source_env,'DatabaseStartup__Generation':'v2','DatabaseStartup__ExpectedSchemaSha256':target['after_schema'],
         'DatabaseStartup__BeforeSchemaSha256':target['before_schema'],'DatabaseStartup__BeforeHistorySha256':target['before_history']}
    raw=''.join(k+'='+v+'\n' for k,v in sorted(env.items())).encode()
    with q.sealed(raw) as (fd,):
        args+=['--env-file','/proc/self/fd/'+str(fd)]
        cmds={'migrate':['--gf3-maintenance-migrate'],'verify':['--gfctl-v2-verify-restore'],'ordinary':[]}
        if mode=='ordinary':args+=['--detach']
        try:
            p=subprocess.run((*DOCKER,*args,image,*cmds[mode]),stdin=subprocess.DEVNULL,pass_fds=(fd,),
                             stdout=subprocess.PIPE,stderr=subprocess.PIPE,env=q.ENV,timeout=240,check=False)
        except subprocess.TimeoutExpired as fault:
            failure=('timeout',None,len(fault.stdout or b''),[])
        except OSError:
            failure=('docker-cli-not-started',None,None,[])
        else:
            failure=runner_failure(p,mode)
        if failure is not None:
            if report is not None:report(*failure)
            raise ValueError(failure[0])
    if mode in ('migrate','verify'):return
    cid=p.stdout.decode().strip();q.need(q.match(q.H64,cid),'private-rehearsal-not-an-isolated-GF3')
    try:
        until=time.monotonic()+70
        while time.monotonic()<until:
            [item]=json.loads(docker('container','inspect',cid))
            q.need(item['State']['Running'] is True and item['Image']==image and item['HostConfig']['NetworkMode']=='none'
               and not item['HostConfig']['PortBindings'],'unexpected-private-GF3-rehearsal')
            if item['State'].get('Health',{}).get('Status')=='healthy':break
            time.sleep(1)
        else:raise ValueError('networkless-normal-writer-did-not-become-healthy')
        health=json.loads(docker('exec',cid,'/usr/bin/curl','--noproxy','*','--fail','--silent','--max-time','5','http://127.0.0.1:8080/api/health'))
        q.need(health['status']=='ok' and health['canConnect'] is True,'stock-GF3-could-not-serve-its-private-restored-volume')
    finally:
        [scoped]=json.loads(docker('container','inspect',cid))
        q.need(scoped['Id']==cid and scoped['Image']==image and scoped['Config']['Labels']['gfctl.test-only']=='private-restore-rehearsal'
               and scoped['HostConfig']['NetworkMode']=='none' and not scoped['HostConfig']['PortBindings']
               and scoped['HostConfig']['RestartPolicy']['Name']=='no','ambiguous-test-only-private-instance')
        stamp=scoped['State']['StartedAt']
        if scoped['State']['Running'] is True:
            docker('container','stop','--signal=SIGTERM','--timeout=-1','--',cid,timeout=65)
        [done]=json.loads(docker('container','inspect',cid))
        q.need(done['Id']==cid,'changed-test-only-rehearsal-instance');clean_exit(done,stamp)
        docker('container','rm','--',cid)
def qualify(tag,job,old,new,point,details,env):
    from gfctl.core import backup,migrations,backup_fs as fs
    from gfctl.adapters.release_runtime import media_hashes
    base=job/tag;base.mkdir(mode=0o700);clone=backup.materialize(point,base,'clone',expected_digest=backup.manifest_digest(point))
    stamp=secrets.token_hex(16).encode()+b'\n';marker=base/'enrolled-volume'
    app_marker(marker,stamp);app_marker(clone/'.gfctl-volume-id',stamp)
    for f in (clone/'communication-gifs').iterdir():os.chown(f,1654,1654)
    for f in (clone/'SQLite.db',clone/'communication-gifs',clone):os.chown(f,1654,1654)
    runner(base_image(new),clone,marker,'migrate',details,env);runner(base_image(new),clone,marker,'verify',details,env)
    v=migrations.verify_rehearsal(src.catalog(old),src.catalog(new),point/'SQLite.db',clone/'SQLite.db',baseline_schema=old.schema,
          before_media=media_hashes(point),after_media=media_hashes(clone),scratch_root=job,quota_bytes=512<<20,timeout=240)
    q.need(v['allowed'] is True and v['targetSchema']==new.schema,'restored-EF-migration-normal-path-rejected')
    runner(base_image(new),clone,marker,'ordinary',details,env)
    return {k:v[k] for k in ('targetSchema','targetHistory','checkedRows','checkedTables','risk')}

def clean_exit(app,started):
    from gfctl.adapters.single_host_rollback import _clean_exit
    s=app['State'];_clean_exit(s,started)
    from datetime import datetime
    def parse(stamp):return datetime.fromisoformat(stamp.replace('Z','+00:00'))
    q.need(s['Status']=='exited' and s['StartedAt']==started and type(s['ExitCode']) is int and s['ExitCode']==0
      and type(s['Pid']) is int and s['Pid']==0 and all(s[k] is False for k in ('Running','Restarting','Paused','Dead','OOMKilled'))
      and s['Error']=='' and parse(s['FinishedAt'])>parse(started),'real-app-did-not-shut-down-cleanly')
def fenced(old_id,view,db,vol,*,host_sqlite=True):
    e=engine(); [old]=json.loads(docker('container','inspect',old_id))
    q.need(old['Id']==old_id and old['State']['Running'] is old['State']['Restarting'] is False
           and old['HostConfig']['RestartPolicy']['Name']=='no' and not docker('ps','--quiet','--filter','volume='+vol).strip()
           and [db.stat().st_dev,db.stat().st_ino]==view['db_node']
           and [db.parent.stat().st_dev,db.parent.stat().st_ino]==[view['volume']['mount_device'],view['volume']['mount_inode']],
           'LAB-existing-application-writer-or-volume-fence-missing')
    clean_exit(old,view['source_started']);e.docker_data_users(db,vol,{old_id})
    if host_sqlite:
        e.host_database_users(db,lambda p:[p,*(p.with_name(p.name+s) for s in ('-wal','-shm','-journal'))])
    return True
def prepare_candidate(d,old,new,g,where,details,old_image,*,rollback=False):
    from gfctl.adapters.single_host_rollback import _compose_mounts
    from gfctl.core import backup_fs as fs
    e=engine();vol,root=volume(where);raw=cfg_at(d)
    m=json.loads(q.read(d/'release.json',1<<16))
    q.need(m['sha']==old.release and set(raw['services'])=={'gf3-app','nginx'} and raw['name']=='gf3' and
        raw['networks']['gf3-internal']['internal'] is True and raw['services']['nginx']['ports']==['127.0.0.1:18443:443'],
        'different-fixed-single-server-GF3-topology')
    cfg=copy.deepcopy(raw);s=cfg['services']['gf3-app']
    q.need(s['restart']=='unless-stopped' and s['pull_policy']=='never' and s['networks']==['gf3-internal'] and not (set(s)-{'restart','pull_policy','image','networks','environment','volumes'}),
           'unknown-app-command-configuration-or-mounts')
    prior=None
    if not rollback:
        prior=owner.PREEXISTING/('rollback-'+g['request'])
        q.need(not os.path.lexists(prior) and not docker('image','ls','--quiet','--filter','reference=gf3-gf3-app:'+prior.name).strip(),'preexisting-or-ambiguous-rollback-retention')
        prior.mkdir(mode=0o700);owner.exclusive(prior/'release.json',q.canon({'sha':old.release,'baseline':m['baseline']}))
        owner.exclusive(prior/'compose.json',q.read(d/'compose.json',1<<20));owner.exclusive(prior/'guard-enabled',b'')
        # Call precisely the stock snapshot tag naming function on the already identified incumbent immutable OCI.
        q.need(e.local_image(old_image,'gf3-gf3-app:'+prior.name)=='gf3-gf3-app:'+prior.name,
               'previous-OCI-not-actually-retained')
    s['image']=base_image(new)
    if old.release==src.R3:
        q.need(raw['volumes']=={'gf3-data':{'external':True,'name':vol}} and s['volumes']==['gf3-data:/data'],'not-the-incumbent-single-volume-compose')
        cfg['volumes']={vol:{'external':True,'name':vol}};s['volumes']=[{'type':'volume','source':vol,'target':'/data'}]
        e.project_startup(cfg,{'schema':new.schema,'before_schema':old.schema,'before_history':details['before_history']})
    else:
        _compose_mounts(cfg,vol)
        q.need(cfg['volumes']=={vol:{'external':True,'name':vol}} and s['environment']['DatabaseStartup__Generation']=='v2','managed-source-lost-verified-binds')
        s['environment'].update(DatabaseStartup__ExpectedSchemaSha256=new.schema,DatabaseStartup__BeforeSchemaSha256=old.schema,
                                 DatabaseStartup__BeforeHistorySha256=details['before_history'])
    _compose_mounts(cfg,vol)
    dest=owner.PREEXISTING/('release-'+new.release[:12]+'-rehearsal'+g['request']);dest.mkdir(mode=0o700)
    owner.exclusive(dest/'compose.json',q.canon(cfg));owner.exclusive(dest/'guard-enabled',b'')
    mm={'sha':new.release,'baseline':m['baseline'],'lab_request':g['request']}
    if prior is not None:mm['previous']=str(prior)
    owner.exclusive(dest/'release.json',q.canon(mm));q.need(cfg_at(dest)==cfg,'persisted-LAB-Compose-differs')
    # Never infer non-creating semantics from the normalized config alone. An actual missing-bind test ran during signed staging.
    resolved=e.docker_json(*e.compose_args(),'-f',str(dest/'compose.json'),'config','--format','json')
    ap=resolved['services']['gf3-app'];q.need(ap['image']==s['image'] and ap['environment']==s['environment'] and
        set(ap.get('networks') or {})=={'gf3-internal'} and 'build' not in ap and not ap.get('ports'),'effective-Compose-changed-target')
    expected={r['target']:r for r in s['volumes']};actual={r['target']:r for r in ap['volumes']}
    q.need(len(actual)==len(ap['volumes'])==3 and set(expected)==set(actual),'unexpected-effective-app-mount')
    for dst,row in expected.items():
        a=actual[dst]
        if dst=='/data':q.need(a['type']=='volume' and a['source']==vol and not a.get('read_only'),'data-Compose-drift')
        else:q.need(a['type']=='bind' and a['source']==row['source'] and a['read_only'] is True and a.get('bind') in ({},{'create_host_path':False}),
                    'unsafe-effective-enrolled-binds')
    return dest
def challenge(ct,g,where,w,p,keys,observed):
    owner.admit_held_operation(ct,g,where,w,p,keys)
    with ct.app_locks() as fds:
        ct._app_locks_held(fds);ct.maintenance_idle()
        return input_plan(ct,g,where,observed)
def accepted_release_custody(ct,fds,raw,view,state,enroll,started,where):
    # One fixed site per refusal. No values, command output, raw inspect or credentials leave this guest.
    ct._app_locks_held(fds)
    q.need(q.read(LATCH,2048)==raw,'accepted-native-release-latch-differs')
    q.need(ct.boot_id()==view['boot'],'accepted-native-release-boot-differs')
    q.need(ct.load()==state,'accepted-native-release-owner-state-differs')
    q.need(ct.ingress()==enroll,'accepted-native-release-ingress-differs')
    q.need(time.monotonic()-started<1200,'accepted-native-release-window-ended')
    q.need(protection()==view['protected'],'accepted-native-release-protected-witness-differs')
    q.need(q.read(q.MARKER,8192),'accepted-native-release-private-marker-missing')
    q.need(fixed_origin(where)==where,'accepted-native-release-isolated-identity-differs')
    q.need(owner.refs()==owner.INSTALLED,'accepted-native-release-incumbent-files-differ')
    return True
def deploy(ct,g,where,w,p,keys,observed,view):
    from gfctl.adapters import single_host_rollback as rb
    from gfctl.adapters.release_runtime import media_hashes
    from gfctl.core import backup,backup_fs as fs,migrations
    from gfctl.core.release_space import release_floor
    e=engine();old,new=src.slot(view['from']),src.slot(view['target'])
    vol,root=volume(where);db=root/'SQLite.db';ident=view['source_container'];rid=g['request']
    q.need(view['effect']=='deploy' and (old.release,new.release) in ((src.R3,src.TWO),(src.TWO,src.COMPAT)),'unsupported-native-positive-deploy')
    # All output below is sanitized; the private runtime configuration never leaves the guest.
    with ct.app_locks() as fds,owner.control_code().locked(e.RUNTIME/'state/guard.lock',0):
        ct._app_locks_held(fds);ct.maintenance_idle()
        q.need(view==input_plan(ct,g,where,observed),'selected-native-review-drifted-before-commit')
        owner.admit_held_operation(ct,g,where,w,p,keys)
        job=owner.STORE/('release-'+rid);q.need(not os.path.lexists(job),'duplicate-native-LAB-release-intent')
        shelf=owner.STORE/'release-vault'
        if not os.path.lexists(shelf):shelf.mkdir(mode=0o700)
        fs.private(shelf,True);budget=release_floor(db.stat().st_size,sum(v['size'] for v in iv.media(root/'communication-gifs',private=False).values())+db.stat().st_size,
              len(iv.media(root/'communication-gifs',private=False)))
        disk=os.statvfs(shelf);q.need(budget.database_within_limit and disk.f_bavail*disk.f_frsize>=budget.required_bytes and disk.f_favail>=budget.required_free_inodes,
                  'no-space-for-fenced-independent-rehearsals')
        job.mkdir(mode=0o700);owner.fsync_dir(job.parent)
        fs.write_json(job/'review.json',view);raw=q.canon({'request':rid,'approval':q.sha(q.canon(view)),'from':old.release,'target':new.release,'boot':ct.boot_id()})
        # The signed admission is consumed while valid. This one accepted operation may finish only on this boot, both held
        # FDs, frozen owner generation and the exact durable target; a new action or reconnect cannot replay the grant.
        owner.exclusive(LATCH,raw);started=time.monotonic();state=ct.load();enroll=ct.current_v2_ingress()
        stock=owner.control_code();publication,_=owner.trusted_publication(stock)
        q.need(q.sha(q.canon(publication))==enroll==view['ingress'],'release-trace-baseline-not-the-signed-scheduler')
        owner.exclusive(job/'observer-baseline-binding.json',q.canon({'scheduler_sha256':publication['scheduler_sha256'],'scheduler_domain':publication['scheduler_domain'],'request':rid,'ingress':enroll}))
        phase='accepted'
        def mark(name,expected=None):
            nonlocal phase
            phase=name;trace.mark(job,name,stock,ident,owner.exclusive,expected=expected)
        mark('accepted',publication['scheduler_sha256'])
        def admitted():
            try:return accepted_release_custody(ct,fds,raw,view,state,enroll,started,where)
            except Exception as fault:
                # Best-effort sanitized evidence cannot convert an original refusal into an allowed action or replace it.
                try:trace.fail(job,phase,fault,stock,ident,owner.exclusive)
                except Exception:pass
                raise
        def step(n,d=None):admitted();owner.exclusive(job/(n+'.json'),q.canon({'request':rid,'phase':n,'data':d or {}}))
        def placed():
            admitted();q.need(iv.node(db.stat())==view['db_node'] and iv.node(root.stat())==[view['volume']['mount_device'],view['volume']['mount_inode']],
                              'enrolled-volume-drifted');return True
        env=fixed_env(bundle());details={'before_schema':old.schema,'after_schema':new.schema,'before_history':migrations.history_stamp(old.ef_ids)}
        mark('before-original-catalog')
        q.need(actual_catalog(old)==src.catalog(old),'signed-and-actual-original-EF-mismatch');mark('after-original-catalog')
        q.need(actual_catalog(new)==src.catalog(new),'signed-and-actual-target-EF-mismatch');mark('after-target-catalog')
        mark('before-online-backup')
        online=backup.capture(shelf,db,release=old.release,image_digest=old.platform,kind='full-dr',source_guard=placed)
        mark('before-first-clone')
        first=qualify('initial-rehearsal',job,old,new,online,details,env)
        q.need(owner.side(where)==observed,'incumbent-changed-during-private-rehearsal')
        mark('after-first-clone')
        step('01-private-verified',first)
        current=bundle();dest=prepare_candidate(current,old,new,g,where,details,observed['app_image'])
        step('02-fence-intent');e.docker_data_users(db,vol,{ident})
        # Persist an explicit no-restart policy before stopping. Kernel/SSH loss cannot reopen the old image automatically.
        mark('before-old-stop')
        docker('container','update','--restart=no',ident);docker('container','stop','--signal=SIGTERM','--timeout=-1','--',ident,timeout=65)
        mark('after-old-stop')
        def external_fence():
            # A pre-release capture holds its own checked SQLite BEGIN IMMEDIATE; external writers must still be absent.
            placed();fenced(ident,view,db,vol,host_sqlite=False)
            mine=os.getpid()
            for proc in Path('/proc').iterdir():
                if not proc.name.isdecimal() or int(proc.name)==mine:continue
                try:
                    for fd in (proc/'fd').iterdir():
                        try:opened=os.readlink(fd)
                        except FileNotFoundError:continue
                        if opened==str(root) or opened.startswith(str(root)+'/'):
                            flags=next(line.split()[1] for line in (proc/'fdinfo'/fd.name).read_text().splitlines() if line.startswith('flags:'))
                            q.need(int(flags,8)&os.O_ACCMODE==0,'second-writer-to-existing-GF3-data')
                except (FileNotFoundError,ProcessLookupError):continue
            return True
        fenced(ident,view,db,vol);step('03-source-quiesced')
        mark('before-fenced-backup')
        point=backup.capture(shelf,db,release=old.release,image_digest=old.platform,kind='pre-release',fence=external_fence,source_guard=placed)
        mark('after-fenced-backup')
        ph=backup.manifest_digest(point)
        # A host read of the live WAL database can create sidecars under the host UID.
        first_protected=iv.sqlite_basis(point,sealed=True)[0]
        step('04-final-point',{'point':point.name,'manifest_sha256':ph})
        mark('before-final-clone')
        second=qualify('fenced-rehearsal',job,old,new,point,details,env);q.need(first==second,'online-and-final-rehearsals-differ')
        fenced(ident,view,db,vol);placed()
        mark('after-final-clone')
        old_data=[m for m in e.container('gf3-app')['Mounts'] if m['Destination']=='/data']
        q.need(len(old_data)==1 and old_data[0].get('Type')=='volume' and old_data[0].get('Name')==vol
               and old_data[0].get('Driver')=='local' and old_data[0].get('Source')==str(root),
               'stopped-incumbent-does-not-hold-exact-LAB-volume')
        if view['pending']:mark('before-live-migrate')
        image=base_image(new)
        probes=readonly_mount_probes(image,root,ANCHOR/'enrolled-volume',vol)
        owner.exclusive(trace.phase_path(job,'mount-probes'),q.canon(probes))
        q.need(probes['volume']['exit']==0,'read-only-live-volume-probe-refused')
        fenced(ident,view,db,vol);placed()
        def report_runner(reason,status,size,classes):
            import sqlite3
            database='unknown'
            try:
                # Observe only with the writer fence intact and no journal to ignore.
                fenced(ident,view,db,vol)
                sidecars=[db.with_name(db.name+suffix) for suffix in ('-wal','-shm','-journal')]
                if not any(os.path.lexists(path) for path in sidecars):
                    with contextlib.closing(sqlite3.connect(db.as_uri()+'?mode=ro&immutable=1',uri=True)) as connection:
                        connection.execute('PRAGMA trusted_schema=OFF')
                        actual=(migrations.schema_stamp(connection),migrations.read_history(connection))
                    fenced(ident,view,db,vol)
                    if not any(os.path.lexists(path) for path in sidecars):
                        database=('before' if actual==(old.schema,list(old.ef_ids)) else
                                  'target' if actual==(new.schema,list(new.ef_ids)) else 'other')
            except Exception:
                pass
            record={'phase':phase,'reason':reason,'exit':status,'stdout_bytes':size,'classes':classes,'database':database}
            try:
                owner.exclusive(trace.phase_path(job,'runner-failure'),q.canon(trace.exact_runner_failure(record)))
            except Exception:
                pass
        if view['pending']:
            step('05-schema-write-boundary');runner(image,root,ANCHOR/'enrolled-volume','migrate',details,env,report_runner,volume_name=vol)
        mark('before-live-verify')
        runner(image,root,ANCHOR/'enrolled-volume','verify',details,env,report_runner,volume_name=vol);fenced(ident,view,db,vol);placed()
        applied=migrations.verify_rehearsal(src.catalog(old),src.catalog(new),point/'SQLite.db',db,baseline_schema=old.schema,
              before_media=media_hashes(point),after_media=media_hashes(root),scratch_root=job,quota_bytes=512<<20,timeout=240)
        q.need(applied['allowed'] is True and all(applied[k]==second[k] for k in ('targetSchema','targetHistory','checkedRows','checkedTables','risk')),
               'actual-EF-migration-differs-from-fenced-rehearsal')
        mark('before-activate-target')
        step('06-final-rehearsal-matched',second);choose_git(old,new);step('07-detached-tree-selected')
        q.need(not os.path.lexists(e.STATE/'.active-next'),'foreign-active-pointer-transition');e.activate(dest);fs.sync_dir(e.STATE);q.need(bundle()==dest and git('rev-parse','HEAD')==new.release,'release-pointer-did-not-match')
        step('08-writer-may-resume')
        e.backend(dest)  # Actual pinned stock no-build/no-pull app-only actuator, real app health.
        mark('after-activate-target')
        app=e.container('gf3-app')
        q.need(app['Id']!=ident and app['Image']==base_image(new) and
               rb._app_policy(app,new.schema,vol) and bundle()==dest and protection()==view['protected'],
               'real-selected-GF3-or-protected-bind-not-proven')
        r=owner.side(where);q.need(r['release']==new.release and r['db_inode']==view['db_node'] and r['volume']==view['volume']
              and r['https_db_ok'] is True and r['media_count']==observed['media_count'],'protected-data-service-or-checkout-drift-after-new-writer')
        post={'kind':'LAB_INSTALLED_V2_TEST_DEPLOY/1','request':rid,'from':old.release,'to':new.release,'from_image':observed['app_image'],
            'to_image':r['app_image'],'before_count':len(old.ef_ids),'after_count':len(new.ef_ids),'pending':view['pending'],'risk':view['risk'],
            'writer':r['app'],'schema':r['schema'],'db_inode':r['db_inode'],'volume':r['volume'],'readiness':'LAB only, not stock release admission',
            'health_and_db':True,'nginx_and_guard_unchanged':True,'real_fenced_point':ph,'two_actual_private_rehearsals':True,
            'exact_stock_backend_argv':True,'source_legacy_ref_untouched':True,'protected_ingress':True,'old_content_proof':q.sha(q.canon(first_protected)),
            'two_visible_readonly_inodes_checked':True,'mount_probes':probes,'outer_basis_sha256':g['basis_sha256'],'final_observed':r}
        mark('completed')
        step('09-complete',post);owner.exclusive(job/'receipt.json',q.canon(post))
        q.need(q.read(LATCH,2048)==raw,'competing-operation-latch');LATCH.unlink();owner.fsync_dir(owner.STORE);return post
def fixed_origin(where):
    result=q.guest();q.need(result==where,'changed-disposable-guest-identity');return result

def rollback_factory(g,where,w,p,keys):
    """Use the installed rollback state machine on the exact marked guest, never a fake production signature."""
    from gfctl.adapters import single_host_rollback as rb
    from gfctl.core import backup_fs as fs
    vol,root=volume(where);old,new=src.slot(src.COMPAT),src.slot(src.TWO)
    class VM(rb.Installed):
        def __init__(self,ct):
            q.need(g['action']=='v2-rollback-compatible','not-the-immutable-return-role');self.ctrl=ct;self.r=engine()
        def db(self):return root/'SQLite.db'
        def protected(self):return protection()
        def retained(self,d):
            m=json.loads(q.read(d/'release.json',1<<16));v=m['previous']
            target=Path(v)
            q.need(target.parent==owner.PREEXISTING and q.match(r'rollback-[a-f0-9]{32}',target.name) and target.resolve(strict=True)==target
                  and json.loads(q.read(target/'release.json',1<<16))['sha']==new.release and
                  docker('image','inspect','--format','{{.Id}}','gf3-gf3-app:'+target.name).decode().strip()==base_image(new),
                  'the-prior-deploy-was-not-retained-on-this-machine')
            return {'bundle':target.name,'manifest_sha256':q.sha(q.read(target/'release.json',1<<16)),'image':base_image(new)}
        def plan(self,rid):
            d=bundle();r=self.r;cur,config=cfg_at(d),q.read(d/'compose.json',1<<20);manifest=q.read(d/'release.json',1<<16);m=json.loads(manifest)
            app=r.container('gf3-app');witness=rb.data.proof(self.db());protected=self.protected()
            q.need(git('rev-parse','HEAD')==m['sha']==old.release and [old.schema,old.ef_ids,old.compiled]==[new.schema,new.ef_ids,new.compiled]
                and rb.git_pair(git,old.release,new.release,old.tree,new.tree)==['FrontEnd/public/gfctl-rollback-lab.txt']
                and m['baseline']==[protected['network_id'],'172.29.76.0/24',vol] and app['Image']==base_image(old) and
                witness['schema']==old.schema and q.sha(q.canon([i[0] for i in iv.sqlite_basis(root,sealed=False)[0]['ef']]))==q.sha(q.canon(old.ef_ids)),
                'unqualified-rollback-pair-or-workload')
            rb._compose_mounts(cur,vol); r.docker_data_users(self.db(),vol,{app['Id']});current=owner.side(where)
            qualification=q.sha(q.canon({'role':binding(g,None),'retained':self.retained(d),'old':old.archive,'new':new.archive}))
            q.need(current['https_db_ok'] is True and current['app']==app['Id'] and self.ctrl.load()['owner']=='v2','wrong-rollback-owner-or-live-app')
            return {'kind':'gfctl-observed-image-only-rollback/1','request':rid,'source':old.release,'target':new.release,
                'source_bundle':d.name,'source_manifest_sha256':q.sha(manifest),'source_compose_sha256':q.sha(config),
                'source_container':app['Id'],'source_started':app['State']['StartedAt'],'source_id':app['Image'],'target_id':base_image(new),
                'qualification':qualification,'baseline':m['baseline'],'protected':protected,'app_runtime_sha256':rb._app_policy(app,new.schema,vol),
                'data':witness,'backup':rb._latest_backup(self.ctrl,witness,old.release,new.release)}
        def source(self,n):
            q.need(q.match(r'release-[a-f0-9]{12}-[a-zA-Z0-9_-]{1,72}',n['source_bundle']),'unbound-prior-release-directory')
            d=owner.PREEXISTING/n['source_bundle'];self.r.safe_path(d,private=True);return d
        def static(self,n):
            d=self.source(n);q.need(self.protected()==n['protected'] and q.sha(q.read(d/'compose.json',1<<20))==n['source_compose_sha256']
                and q.sha(q.read(d/'release.json',1<<16))==n['source_manifest_sha256'] and
                n['qualification']==q.sha(q.canon({'role':binding(g,None),'retained':self.retained(d),'old':old.archive,'new':new.archive})),
                'LAB-return-inputs-drift')
            rb.git_pair(git,old.release,new.release,old.tree,new.tree)
        def files(self,n):
            d=self.source(n);cfg=cfg_at(d);rb._compose_mounts(cfg,vol)
            q.need(q.sha(q.read(d/'compose.json',1<<20))==n['source_compose_sha256'] and
                cfg['volumes']=={vol:{'name':vol,'external':True}} and cfg['services']['gf3-app']['image']==n['source_id'] and
                fixed_env(d)['DatabaseStartup__ExpectedSchemaSha256']==old.schema,'retained-rollback-compose-is-not-reviewable')
            cfg['services']['gf3-app']['image']=n['target_id']
            return cfg,{'sha':new.release,'baseline':n['baseline'],'managed_image_rollback':n['request'],'source_sha':old.release,'qualification_sha256':n['qualification']}
        def placements(self,n):return git('rev-parse','HEAD'),bundle()
        def stop(self,n):
            app=self.r.container('gf3-app')
            q.need(self.placements(n)==(old.release,self.source(n)) and app['Id']==n['source_container'] and app['Image']==n['source_id']
                  and rb._app_policy(app,old.schema,vol)==n['app_runtime_sha256'],'unreviewed-stop-for-rollback')
            self.r.docker_data_users(self.db(),vol,{app['Id']});docker('container','stop','--signal=SIGTERM','--timeout=-1','--',app['Id'],timeout=65)
        def quiet(self,n):
            app=self.r.container('gf3-app')
            q.need(app['Id']==n['source_container'] and app['Image']==n['source_id'] and app['State']['Status']=='exited'
                  and app['State']['Running'] is False and app['HostConfig']['RestartPolicy']['Name']=='unless-stopped','source-not-stopped-for-image-only-rollback')
            clean_exit(app,n['source_started']);self.r.docker_data_users(self.db(),vol,{app['Id']})
            self.r.host_database_users(self.db(),lambda pp:[pp,*(pp.with_name(pp.name+s) for s in ('-wal','-shm','-journal'))])
            q.need(rb.data.proof(self.db(),frozen=True)==n['data'] and self.protected()==n['protected'],'data-changed-while-rollback-source-stopped')
        def select_git(self,n):choose_git(old,new)
        def verified(self,n):
            self.verify_candidate(n);app=self.r.container('gf3-app');r=owner.side(where)
            q.need(self.placements(n)==(new.release,self.candidate(n)) and self.protected()==n['protected'] and app['Id']!=n['source_container']
                  and app['Image']==n['target_id'] and app['Config']['Labels']['org.opencontainers.image.revision']==new.release
                  and r['release']==new.release and r['app']==app['Id'] and r['https_db_ok'] is True and
                  rb._app_policy(app,new.schema,vol)==n['app_runtime_sha256'] and rb.data.proof(self.db())==n['data'],'post-rollback-runtime-or-business-data-not-preserved')
            self.r.docker_data_users(self.db(),vol,{app['Id']})
            return {'request':n['request'],'state':'verified','source':n['source'],'target':new.release,'git_head':new.release,
                    'active_manifest':new.release,'image_id':app['Image'],'container_id':app['Id'],'data_proof_sha256':rb.backup.digest(n['data']),
                    'protected_sha256':rb.backup.digest(n['protected']),'qualification_sha256':n['qualification'],'restored_database':False,'replay_allowed':False}
    return VM

def rollback_at_terminal(ct,g,where,w,p,keys,observed):
    from gfctl.adapters import single_host_rollback as rb
    from gfctl.tui.single_host_ops import _finish_on_hangup
    owner.admit_held_operation(ct,g,where,w,p,keys);q.need(owner.side(where)==observed,'return-source-changed')
    factory=rollback_factory(g,where,w,p,keys);rev=rb.plan(ct,runtime=factory);native=rev['native'];rid=native['request']
    print('LAB_V2_ROLLBACK_REVIEW '+rid+' '+native['target'],flush=True)
    typed=input('Введіть ROLLBACK і цільовий SHA: ').strip()
    if typed!='ROLLBACK '+native['target']:return None
    owner.admit_held_operation(ct,g,where,w,p,keys)
    with _finish_on_hangup():out=rb.apply(ct,rev,typed,runtime=factory)
    replay=rb.apply(ct,rev,typed,runtime=factory)
    q.need(replay['historical'] is True and replay['result_sha256']==out['result_sha256'] and out['committed'] is True and
          out['restored_database'] is False and out['replay_allowed'] is False and ct.load()['requests'][rid]['status']=='rollback-completed',
          'durable-rollback-not-confirmed-or-request-replayed')
    ev={'kind':'LAB_INSTALLED_ROLLBACK_HOLDING_REAL_DATA/1','arm':g['request'],'request':rid,'old':native['source'],'target':native['target'],
        'result_sha256':out['result_sha256'],'replayed_readback_only':True,'restored_database':False,'protected':native['protected'],'rows':native['data']['rows_sha256'],
        'media':native['data']['media_sha256'],'db_inode':native['data']['db_inode'],'volume_inode':native['data']['volume_inode'],
        'same_machine_only':True,'production_authorized':False,'final_observed':owner.side(where)}
    owner.exclusive(owner.STORE/('rollback-receipt-'+g['request']+'.json'),q.canon(ev));return ev
