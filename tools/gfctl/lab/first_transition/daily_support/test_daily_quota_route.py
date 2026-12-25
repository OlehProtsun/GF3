#!/usr/bin/env python3
"""LAB-only interoperability tests: genuine SQLite/OCI bytes/OpenSSH; Docker/GitHub/host control test seams explicit."""
import argparse,contextlib,copy,hashlib,importlib.util,io,json,os,re,sqlite3,stat,subprocess,sys,tarfile,tempfile,time,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

HERE=Path(__file__).resolve().parent
# Supply OWNER/stock-tool from the verified frozen DAILY INSTALL supplement (not the LAB source checkout).
TOOL=Path(os.environ['GFCTL_TEST_FROZEN_TOOL']).resolve(strict=True);STOCK=TOOL/'deploy/security';KIT=STOCK
def load(name,p):
    s=importlib.util.spec_from_file_location(name,p);m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m
m=load('daily_owner',HERE/'daily-admission.py');obs=load('daily_observer',HERE/'daily-site-observe.py');stage=load('daily_stage',HERE/'daily-stage-admission.py');receiver=load('daily_receiver',HERE/'daily-inbox-receive.py');importer=load('daily_importer',HERE/'site_image_import.py');c=load('stock_daily',STOCK/'gf3_same_host_control.py');pr=load('stock_prep',STOCK/'gf3_prepare_release.py');r=pr.release

def run(*args,**kw):return subprocess.run(args,capture_output=True,check=True,timeout=10,**kw).stdout

def file(p,b):p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(b);return p

def tarbytes(rows):
    out=io.BytesIO()
    with tarfile.open(fileobj=out,mode='w') as t:
        for n,b in rows.items():
            info=tarfile.TarInfo(n);info.size=len(b);info.mode=0o644;t.addfile(info,io.BytesIO(b))
    return out.getvalue()

def fixture_archive(where,target):
    layer=tarbytes({'fixture.txt':b'LAB only, not a Docker build or normal startup witness\n'});buildid='publisher-'+target+'-'+'1'*24
    cfg=m.canon({'architecture':'amd64','os':'linux','config':{'Labels':{'org.opencontainers.image.revision':target,'io.gf3.publisher.build-id':buildid}},'rootfs':{'type':'layers','diff_ids':['sha256:'+m.sha(layer)]}})
    desc=lambda b,kind:{'mediaType':kind,'digest':'sha256:'+m.sha(b),'size':len(b)}
    man=m.canon({'schemaVersion':2,'mediaType':'application/vnd.oci.image.manifest.v1+json','config':desc(cfg,'application/vnd.oci.image.config.v1+json'),'layers':[desc(layer,'application/vnd.oci.image.layer.v1.tar')]})
    index=m.canon({'schemaVersion':2,'manifests':[{**desc(man,'application/vnd.oci.image.manifest.v1+json'),'platform':{'os':'linux','architecture':'amd64'}}]})
    data=tarbytes({'oci-layout':m.canon({'imageLayoutVersion':'1.0.0'}),'index.json':index,**{'blobs/sha256/'+m.sha(b):b for b in (cfg,man,layer)}})
    file(where/'image.oci.tar',data);file(where/'installed-oci-manifest.json',man);file(where/'installed-oci-config.json',cfg)
    rootfs=m.sha(json.dumps(['sha256:'+m.sha(layer)],separators=(',',':')).encode('ascii'))
    image={'kind':'gf3-publisher-oci/1','scope':'isolated-lab','target':target,'release_tree':'2'*40,'archive_sha256':m.sha(data),'archive_bytes':len(data),'platform_digest':'sha256:'+m.sha(man),'config_digest':'sha256:'+m.sha(cfg),'rootfs_sha256':rootfs,'rootfs_layers':['sha256:'+m.sha(layer)],'git_source_file_count':1,'provenance':'independent-publisher-build-once','publisher_build_id':buildid}
    qimage={k:image[k] for k in ('platform_digest','config_digest','rootfs_sha256')};qimage.update(release_image_id=image['platform_digest'],id_semantics='descriptor-platform-id');return image,qimage

class DailyRouteFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Stock sealed path traversal needs owned protected ancestors; not /tmp.
        t=tempfile.TemporaryDirectory(prefix='GF3-LAB-interop-',dir=HERE);cls.t=t;cls.root=Path(t.name);cls.before='a'*40;cls.target='b'*40;cls.now=int(time.time());cls.ci_run={'run':831,'attempt':2};cls.machine='a'*32;cls.machine_hash=m.sha(('gf3-same-host-release-v1:'+cls.machine).encode('ascii'));cls.boot='11111111-2222-4333-8444-555555555555';cls.review='9'*64;cls.uid=os.geteuid();need=lambda x:None if x else (_ for _ in ()).throw(AssertionError())
        cls.start=cls.root/'startup';cls.start.mkdir(mode=0o700);cls.trust=cls.root/'trust';cls.trust.mkdir(mode=0o700);cls.db=cls.root/'gf3-data/_data/SQLite.db';cls.db.parent.mkdir(parents=True,mode=0o700);cls.db.parent.parent.chmod(0o700); token=b'5'*32+b'\n'
        for p,b in ((cls.start/'enrolled-generation',b'v2\n'),(cls.start/'enrolled-volume',token),(cls.db.parent/'.gfctl-volume-id',token)):
            file(p,b);p.chmod(0o444)
        mid='20260101000000_LAB';cls.ids=[mid];con=sqlite3.connect(cls.db);con.executescript('CREATE TABLE "__EFMigrationsHistory" (MigrationId TEXT PRIMARY KEY, ProductVersion TEXT); CREATE TABLE marker (key INTEGER PRIMARY KEY, label TEXT);');con.execute('INSERT INTO "__EFMigrationsHistory" VALUES (?,?)',(mid,'10.0.16'));con.execute("INSERT INTO marker VALUES (1,'NON-PRODUCTION')");con.commit();con.close();cls.pair=c._startup_catalog(cls.db,fenced=False)
        cls.e=cls.root/'evidence';cls.e.mkdir();cls.image,cls.qimg=fixture_archive(cls.e,cls.target);ef={'format':'gfctl-ef/v1','provider':'Microsoft.EntityFrameworkCore.Sqlite','efVersion':'10.0','providerVersion':'10.0','nativeSqlite':'3.51','hasRuntimeSeed':False,'migrations':[{'id':mid,'operations':[],'commands':[]}]};efraw=m.canon(ef)
        cls.ci={'kind':'gf3-publisher-ci-subject/1','scope':'isolated-lab','target':cls.target,'canonical_push_verified':False};normal={'argv_count':0,'network':'none','actual_exit_code':0,'http_status':200,'can_connect':True,'integrity_ok':True,'foreign_key_errors':0,'source_unchanged':True,'db_inode_unchanged':True,'media_unchanged':True}
        cls.o={'kind':'gf3-publisher-observation/1','scope':'isolated-lab','before':cls.before,'target':cls.target,'release_tree':cls.image['release_tree'],'image_json_sha256':m.sha(m.canon(cls.image)),'archive_sha256':cls.image['archive_sha256'],'image':cls.qimg,'compiled_sha256':m.sha(efraw),'compiled_ids':cls.ids,'baseline_catalog_sha256':m.sha(efraw),'before_schema':cls.pair[0],'before_history':cls.pair[1],'expected_schema':cls.pair[0],'expected_history':cls.pair[1],'normal':normal,'canonical_ci_sha256':m.sha(m.canon(cls.ci)),'canonical_push_verified':False}
        for n,b in [('canonical-ci.json',m.canon(cls.ci)),('image.json',m.canon(cls.image)),('compiled-catalog.json',efraw),('baseline-compiled-catalog.json',efraw),('publisher-observation.json',m.canon(cls.o))]:file(cls.e/n,b)
        cls.keys=cls.root/'keys';cls.keys.mkdir();cls.pubs={};cls.priv={};cls.h=m.load('owner-sshsig.py');roster={}
        for role,who,ns in [('publisher',m.QWHO,m.QNS),('site',m.SWHO,m.SNS)]:
            k=cls.keys/('TEST-'+role);run('/usr/bin/ssh-keygen','-q','-t','ed25519','-N','','-f',str(k));cls.priv[role]=str(k);pub,pin=cls.h['public_bytes'](k.with_suffix('.pub'));cls.pubs[role]=pub;roster['managed-'+role]=pin;file(cls.keys/('managed-'+role+'.pub'),pub)
            n='startup-qualification' if role=='publisher' else 'startup-profile';file(cls.trust/n,(who+' namespaces="'+ns+'" ').encode('ascii')+pub).chmod(0o600);file(cls.trust/role,(f'gf3-hook-{role} namespaces="gf3-same-host-managed-hooks-{role}-v1" ').encode('ascii')+pub).chmod(0o600)
        k=cls.keys/'TEST-approval';run('/usr/bin/ssh-keygen','-q','-t','ed25519','-N','','-f',str(k));cls.priv['approval']=str(k);pub,pin=cls.h['public_bytes'](k.with_suffix('.pub'));cls.pubs['approval']=pub;roster['managed-approval']=pin;file(cls.keys/'managed-approval.pub',pub);file(cls.trust/'approval',b'gf3-hook-approval namespaces="gf3-same-host-managed-hooks-stage-approval-v1" '+pub).chmod(0o600)
        file(cls.keys/'pins.json',m.canon(roster));cls.qraw,_,_=m.derive_qualification(cls.e,m.sha(m.canon(cls.o)),scope='isolated-lab');cls.qsig=m.sign(cls.h,cls.pubs['publisher'],m.QWHO,m.QNS,cls.qraw,cls.priv['publisher'])
        cls.paths={x:cls.root/(x+'.lock') for x in ('entry','prepare','deploy')};[file(p,b'').chmod(0o600) for p in cls.paths.values()];cls.machinefile=file(cls.root/'machine',cls.machine.encode()+b'\n');cls.machinefile.chmod(0o600)
        cls.toolbytes={k:(KIT/n).read_bytes() for k,n in [('control','gf3_same_host_control.py'),('engine','gf3_release.py'),('prepare','gf3_prepare_release.py')]}
        cls.docker_image={'Id':cls.qimg['release_image_id'],'Config':{'Labels':{'org.opencontainers.image.revision':cls.target}},'Os':'linux','Architecture':'amd64','RootFS':{'Type':'layers','Layers':cls.image['rootfs_layers']},'Descriptor':{'digest':cls.qimg['platform_digest'],'mediaType':'application/vnd.oci.image.manifest.v1+json'}}
    @classmethod
    def tearDownClass(cls):cls.t.cleanup()
    def setUp(self):
        self.stack=contextlib.ExitStack();self.addCleanup(self.stack.close)
        for k,v in [('STARTUP_ROOT',self.start),('STARTUP_DB',self.db),('STARTUP_KEY',self.trust/'startup-profile')]:self.stack.enter_context(patch.object(c,k,v))
        self.stack.enter_context(patch.object(r,'docker_json',return_value=[self.docker_image]))
        self.state={'owner':'v2','active':None,'generation':1,'review':self.review};self.head=self.before;self.manifest=self.before;self.request='8'*32
        prep=SimpleNamespace(check_checkout=lambda:self.head,active_release=lambda:(self.root,{'sha':self.manifest}),release=SimpleNamespace(topology=lambda:('fixture','172.30.0.0/24','gf3-data'),maintenance_database=lambda _:self.db,container=lambda _:{'Config':{'Labels':{'org.opencontainers.image.revision':self.before}},'State':{'Running':True,'Health':{'Status':'healthy'}},'Mounts':[{'Destination':'/data','Name':'gf3-data','Type':'volume','Source':str(self.db.parent),'RW':True}]},verify_profile_image=r.verify_profile_image))
        class Fixture:pass
        self.ctl=Fixture();t=self.ctl;t.uid=self.uid;t.machine=self.machinefile;t.entry,t.prepare,t.deploy=(self.paths[x] for x in ('entry','prepare','deploy'));t.load=lambda:copy.deepcopy(self.state);t.reviewed_tools=lambda:(self.review,self.toolbytes);t.current_v2_ingress=lambda:'7'*64;t.workload=lambda:'6'*64;t.maintenance_idle=lambda:None;t.boot_id=lambda:self.boot;t.now=time.time;t.candidate=lambda target:(target,self.ci_run['run'],self.ci_run['attempt']);t.stock_preparer=lambda:prep;t.both_locks=lambda **kw:c.Control.both_locks(t,**kw);t.app_locks=lambda:c.Control.app_locks(t);t._app_locks_held=lambda fds:c.Control._app_locks_held(t,fds);t._owned=lambda req:(self.state,{'action':'deploy','target':self.target,'generation':1,'status':'running','ingress_sha256':'7'*64})
    def _canonical_test_fixture(self,path):
        # ONLY inside disposable test, never a genuine CI result or production evidence. Both
        # canonical HTTP and target/host are explicitly fixture-substituted in the CLI tests.
        import shutil
        shutil.copytree(self.e,path);scope='publisher-canonical'
        d={**self.ci,'scope':scope,'canonical_push_verified':True,'repository':'OlehProtsun/GF3','event':'push','branch':'PROD2','run_id':self.ci_run['run'],'attempt':self.ci_run['attempt'],'required_jobs':['Build and test','Docker image','Playwright smoke'],'observed_utc':int(time.time())}
        r=m.canon(d);im=m.canon({**self.image,'scope':scope});record=m.canon({**self.o,'scope':scope,'canonical_push_verified':True,'image_json_sha256':m.sha(im),'canonical_ci_sha256':m.sha(r)})
        file(path/'canonical-ci.json',r);file(path/'image.json',im);file(path/'publisher-observation.json',record);return m.sha(record)
    def drive(self, network, scenario):
        # Real local staged transfer/plan/memfd signature/stock SQLite checks. Docker and canonical
        # GitHub responses are explicit synthetic fixtures; the real VM checks physical effects separately.
        import base64
        alt=self.root/'unified-start';alt.mkdir(mode=0o700)
        import shutil
        for n in ('enrolled-generation','enrolled-volume'):shutil.copy2(self.start/n,alt/n)
        self.stack.enter_context(patch.object(c,'STARTUP_ROOT',alt));self.stack.enter_context(patch.object(m,'terminal',lambda:None));self.stack.enter_context(patch.object(m,'prompt',lambda *unused:None));e=self.root/'unified-publication';pin=self._canonical_test_fixture(e);cistatement=m.obj((e/'canonical-ci.json').read_bytes());inbox=self.root/'unified-inbox';inbox.mkdir(mode=0o700);tool=TOOL
        network.install(self,importer,tool)
        # Actual Control.stock_candidate and pinned preparer's public_tip/verify_ci on offline HTTP;
        # workload, machine, dedicated intake, and Docker observations are synthetic.
        prep = self.ctl.stock_preparer
        real = network.preparer('site')
        def candidate(target):
            proxy=SimpleNamespace(stock_preparer=lambda:real)
            return c.Control.stock_candidate(proxy,target)
        self.ctl.stock_candidate=candidate;self.ctl.candidate=candidate
        self.stack.enter_context(patch.object(m,'remote_incumbent',lambda host,before,target:m.canon(obs.incumbent(c,self.ctl,before,target))))
        self.stack.enter_context(patch.object(m,'remote_observation',lambda host,raw,sig:m.canon(obs.observe(c,self.ctl,raw,sig))))
        self.stack.enter_context(patch.object(m,'remote_source',lambda host,call:(network.rest('site').headroom_target(self.target,'site',entry=True),m.canon(obs.incumbent(c,self.ctl,None,self.target)))[1]))

        sock=file(self.root/'fixture-socket-metadata',b'lab');present=[False]
        identity=self.qimg
        class FakeDaemon:
            socket=sock
            def inspect(_,d):return dict(self.docker_image) if present[0] and d==self.qimg['platform_digest'] else None
            def command(_,action,*args,**kw):
                assert action=='load' and not present[0], 'one fixture import only';present[0]=True;network.loads+=1;return SimpleNamespace(stdout=b'',returncode=0)
        daemon=FakeDaemon();self.stack.enter_context(patch.object(importer.p,'identity_for',side_effect=lambda *a,**kw:identity if present[0] else (_ for _ in ()).throw(ValueError('not imported'))))
        inventory=lambda *a,**kw:{'containers':[],'volumes':[],'networks':[],'images':[{'ID':self.qimg['platform_digest']}] if present[0] else []}
        self.stack.enter_context(patch.object(importer,'site_inventory',side_effect=inventory))
        self.stack.enter_context(patch.object(r,'docker_json',side_effect=lambda *a:[self.docker_image] if present[0] else []))
        def stream_(host,target,paths,stamps,manifest):
            network.rest('site').stock_headroom(target);network.rest('site').headroom_target(target,'site',entry='transfer');self.ctl.stock_candidate(target)  # fixed receive main before first write
            raw={n:v.read_bytes() for n,v in paths.items()};return receiver.stream_receive(importer,c,self.ctl,daemon,tool,inbox,self.trust,target,m.sha(manifest),io.BytesIO(tarbytes({'delivery-manifest.json':manifest,**raw})),scope='publisher-canonical')
        self.stack.enter_context(patch.object(m,'transfer_remote',side_effect=stream_))
        def import_(host,mode,target,extra=None,data_=None):
            network.rest('site').stock_headroom(target)
            if mode=='receive-approval': self.ctl.stock_candidate(target)
            if mode=='receive-approval':return receiver.stage_import_approval(importer,c,self.ctl,daemon,tool,inbox,self.trust,target,io.BytesIO(data_),scope='publisher-canonical')
            answer=importer.site_step(mode,c=c,ctl=self.ctl,trust=self.trust,box=inbox/target,daemon=daemon,tool=tool,target=target,before_checkout=lambda:self.head,scope='publisher-canonical',confirmation=extra)
            if mode=='plan' and scenario=='expired-import':answer['expires']=int(time.time())-1
            return answer
        self.stack.enter_context(patch.object(m,'importer_remote',side_effect=import_))
        self.stack.enter_context(patch.object(m,'importer_readback',lambda host,kind,target,proof:receiver.local_readback(importer,c,self.ctl,daemon,tool,inbox,self.trust,target,kind,proof)['state']))

        def stage_(host,mode,rows,extras,approval=None,sig=None):
            if mode in ('plan','apply'):network.rest('site').stock_headroom(self.target)
            if mode=='plan':out=stage.plan(obs,c,self.ctl,rows,extras)
            elif mode=='status':out=stage.status(obs,c,self.ctl,rows,extras,approval)
            else:out=stage.apply(obs,c,self.ctl,rows,extras,approval,sig)
            return m.canon(out)
        self.stack.enter_context(patch.object(m,'stage_remote',side_effect=stage_));self.stack.enter_context(patch('builtins.input',lambda msg:'TRANSFER '+self.target[:12]));site=file(self.root/'unified-site.json',m.canon({'host':'root@only-fixture.invalid','machine_sha256':self.machine_hash}));pf=file(self.root/'unified-pin.txt',(pin+'\n').encode());out=self.root/'unified-output'
        with contextlib.redirect_stdout(io.StringIO()) as log:
            m.main(['publisher-request','--site',str(site),'--out',str(self.root/'read-only-request.json')])
            network.checkpoint('publisher-request')
            if scenario=='positive':
                e=self.publisher_phase(network,self.root/'read-only-request.json');pf=e.parent/(e.name+'.publisher-observation.sha256')
                network.checkpoint('prepare_canonical')

            args=['prepare-release','--site',str(site),'--keys',str(self.keys),'--evidence',str(e),'--observation-pin-file',str(pf),'--out',str(out),'--publisher-key-file',self.priv['publisher'],'--site-key-file',self.priv['site'],'--approval-key-file',self.priv['approval']]
            network.failure=scenario;network.out=out
            if scenario=='wrong-archive':
                (e/'image.oci.tar').write_bytes(b'unrelated, never accepted')

            if scenario!='positive':
                with self.assertRaises((ValueError,RuntimeError,c.Refused,r.ReleaseError)):m.main(args)
                self.assertEqual(present[0],scenario=='after-import-limited')
                self.assertFalse((out/'stage/stage-status.json').exists())
                if scenario in ('post-transfer-attempt','after-import-limited'):
                    self.assertTrue((out/'intent-transfer.json').is_file())
                if scenario=='after-import-limited':
                    self.assertTrue((out/'intent-import.json').is_file());self.assertEqual(network.loads,1)
                    read=m.obj((out/'interrupted-readback.json').read_bytes());self.assertEqual(read['state'],'EXACT_IMAGE_PRESENT_NOT_TERMINAL_RECEIPT');self.assertFalse(read['replay_authorized'])
                return
            m.main(args)
        network.checkpoint('prepare-release');self.assertTrue(present[0]);self.assertTrue(m.obj((out/'stage/stage-status.json').read_bytes())['ready']);self.assertFalse((alt/'daily-stage.pending').exists());self.assertFalse(m.obj((out/'image-import-result.json').read_bytes())['deploy_authorized'])
        self.assertEqual({p.name for p in out.glob('intent-*.json')},{'intent-transfer.json','intent-import.json','intent-stage.json'})
        self.state['active']=self.request
        with self.ctl.app_locks() as fds:
            actual=c.read_startup_site(self.ctl,self.request,self.target,self.db,'gf3-data',fds=fds,before=self.before,stage='before',root=alt,key=self.trust/'startup-profile',fixed_db=self.db)
        self.assertEqual(actual['release_image_id'],identity['release_image_id'])
    def publisher_phase(self,network,request):
        """Actual prepare/build_once/load_exact/qualify_normal flow; Docker / UID / source interfaces are LAB fakes."""
        import shutil
        cc=load('quota_publisher_prepare',HERE/'prepare_canonical.py');p=cc.p
        qdir=self.root/'quota-publisher-output'
        baseline=self.e/'baseline-compiled-catalog.json';restored=self.root/'quota-publisher-restore';restored.mkdir();shutil.copyfile(self.db,restored/'SQLite.db');(restored/'communication-gifs').mkdir()
        known=dict(self.qimg);run_state={'loaded':False,'running':False,'label':'','id':'e'*64}
        class OS:
            def __getattr__(_,n):return getattr(os,n)
            def geteuid(_):return 0  # disposable root namespace and chown are fixture seams
            def chown(_,p,uid,gid):pass
        class Docker:
            def __init__(_,sock,root):_.socket=Path(sock);_.root=Path(root)
            def inspect(_,digest):
                return {'Config':{'Entrypoint':['dotnet','WebApi.dll'],'Cmd':None}} if run_state['loaded'] else None
            def command(_,cmd,*args,**kw):
                result=b''
                if cmd=='buildx':
                    # Supply reproducible synthetic OCI generated in this test, not a real Docker build.
                    shutil.copyfile(self.e/'image.oci.tar',qdir/'image.oci.tar')
                elif cmd=='load': run_state['loaded']=True
                elif cmd=='run':
                    run_state['label']=args[args.index('--label')+1].split('=',1)[1];run_state['running']=True;result=run_state['id'].encode()
                elif cmd=='exec': result=b'{"canConnect":true}'
                elif cmd=='stop':run_state['running']=False
                elif cmd not in ('image','container','rm'):raise AssertionError(cmd)
                return SimpleNamespace(stdout=result,returncode=0)
            def doc(_,cmd,sub,ident):
                assert (cmd,sub,ident)==('container','inspect',run_state['id'])
                return [{'Id':ident,'Image':known['release_image_id'],'Path':'dotnet','Args':['WebApi.dll'],'Config':{'Entrypoint':['dotnet','WebApi.dll'],'Cmd':None,'User':'1654:1654','Labels':{'gf3.publisher.private':run_state['label']}},'HostConfig':{'NetworkMode':'none','PortBindings':{}},'State':{'Running':run_state['running'],'ExitCode':0,'OOMKilled':False},'Mounts':[{'Destination':x,'RW':x=='/data'} for x in ('/data','/run/gfctl/enrolled-volume','/run/gfctl/enrolled-generation')],'NetworkSettings':{'Ports':{}}}]
        with contextlib.ExitStack() as st:
            # Patch only explicit local process/runtime dependencies. All eight canonical_ci checks and
            # the discover public_tip run without patches to their data/decision functions.
            st.enter_context(patch.object(p,'rest_transport',lambda:network.rest('publisher')))
            st.enter_context(patch.object(p,'Daemon',Docker));st.enter_context(patch.object(p,'verify_builder',return_value=('docker','test')))
            st.enter_context(patch.object(p,'scope_guard',return_value=None));st.enter_context(patch.object(p,'os',OS()))
            st.enter_context(patch.object(p,'write_normal_probe_markers',return_value=None));st.enter_context(patch.object(p,'git_source',return_value=1))
            st.enter_context(patch.object(cc,'exact_checkout',return_value=(self.root,self.image['release_tree'])))
            original=p.secrets.token_hex;st.enter_context(patch.object(p.secrets,'token_hex',lambda n:'1'*24 if n==12 else original(n)))
            st.enter_context(patch.object(p,'identity_for',side_effect=lambda *a,**kw:known if run_state['loaded'] else None))
            st.enter_context(patch.object(p,'compile_observe',return_value=baseline.read_bytes()))
            args=SimpleNamespace(tool=TOOL,incumbent=request,restored_dir=restored,baseline_compiled=baseline,builder_socket='publisher-builder',builder_root='publisher-builder-root',clean_socket='publisher-qualified',clean_root='publisher-qualified-root',out=qdir,source_repo=self.root,builder='default')
            prepared=cc.prepare(args)
        self.assertEqual(prepared['canonical_ci'],self.ci_run);self.assertFalse(prepared['deploy_authorized'])
        return qdir

from collections import Counter
import socket, urllib.error, urllib.request
from urllib.parse import urlsplit, parse_qs

class Responses:
    """Fake server at the HTTP boundary with per-account and per-IP counters."""
    def __init__(self, shared):
        self.shared=shared;self.target='b'*40;self.run=831;self.attempt=2
        self.count=Counter();self.by_role=Counter();self.phase=[];self.failure='positive';self.out=None;self.loads=0
    def rest(self,role):
        t=load('quota_fixture_'+role,HERE/'daily_rest.py')
        t._token=lambda node: 'github_pat_'+'0'*24+node  # disposable noncredential
        t.build_opener=lambda *unused:SimpleNamespace(open=lambda req,timeout:self.reply(role,req))
        return t
    def preparer(self,role):
        module=load('quota_stock_'+role,STOCK/'gf3_prepare_release.py')
        return self.rest(role).use_preparer(module,role)
    def install(self,case,imp,tool):
        case.stack.enter_context(patch.object(imp.p,'rest_transport',lambda:self.rest('site')))
        # Simulate root-owned installed location selection for importer publisher_ci reads;
        # no change to real original canonical_ci(), Control.stock_candidate(), public_tip(), verify_ci() or ci().
        rr=self.rest('site')
        rr.SITE=HERE
        case.stack.enter_context(patch.object(imp.p,'rest_transport',lambda:rr))
        orig=m.load
        case.stack.enter_context(patch.object(m,'load',lambda name:self.rest('owner').__dict__ if name=='daily_rest.py' else orig(name)))
        case.stack.enter_context(patch.object(socket.socket,'connect',side_effect=AssertionError('no public network in offline test')))
    def checkpoint(self,name):self.phase.append((name,dict(self.by_role),dict(self.count)))
    def reply(self,role,req):
        u=urlsplit(req.full_url);path=u.path.split('/GF3/',1)[1]
        auth=req.get_header('Authorization');ip='one-ip' if self.shared else role
        bucket='one-account' if auth else ip
        self.count[bucket]+=1;self.by_role[(role,'auth' if auth else 'anon')]+=1
        limit=5000 if auth else 60
        h={'X-RateLimit-Limit':str(limit),'X-RateLimit-Remaining':str((451 if auth else 60)-self.count[bucket]),'X-RateLimit-Resource':'core','X-RateLimit-Reset':str(int(time.time())+1800)}
        if self.failure=='anonymous-before-transfer' and not auth: h['X-RateLimit-Remaining']='20'
        is_received=bool(self.out and (self.out/'intent-transfer.json').is_file())
        if self.failure=='after-import-limited' and self.loads:
            raise urllib.error.HTTPError(req.full_url,429,'LAB',{'Retry-After':'42'},io.BytesIO(b'never printed'))
        nowattempt=3 if self.failure=='post-transfer-attempt' and is_received else self.attempt
        run=832 if self.failure=='newer-run' else self.run
        target='e'*40 if self.failure=='wrong-head' else self.target
        repo={'full_name':'OlehProtsun/GF3'}
        if path=='git/ref/heads/PROD2': doc={'ref':'refs/heads/other' if self.failure=='wrong-ref' else 'refs/heads/PROD2','object':{'type':'commit','sha':target}}
        elif path=='actions/workflows/306281689/runs':
            doc={'total_count':1,'workflow_runs':[{'id':run,'run_number':100,'run_attempt':nowattempt,'head_sha':target,'head_branch':'PROD2','event':'push','path':'.github/workflows/ci.yml','workflow_id':306281689,'name':'CI','status':'in_progress' if self.failure=='pending' else 'completed','conclusion':'success','repository':repo,'head_repository':repo}]}
        elif path==f'actions/runs/{run}/attempts/{nowattempt}/jobs':
            doc={'total_count':3,'jobs':[{'name':name,'run_id':run,'run_attempt':nowattempt,'head_branch':'PROD2','workflow_name':'CI','head_sha':target,'status':'completed','conclusion':'success'} for name in ('Build and test','Playwright smoke','Docker image')]}
        else: raise AssertionError('unexpected HTTP call: '+path)
        class Reply(io.BytesIO):
            status=200;headers=h
            def geturl(self):return req.full_url
        return Reply(json.dumps(doc).encode())

def make_case(net_shared,scenario):
    class Claims(DailyRouteFixture):
        def runTest(self):
            net=Responses(net_shared)
            self.drive(net,scenario)
            if scenario=='positive':
                # Count the ordinary frozen [11] canonical providers separately: two stock plan reads
                # (separate TUI plan and admission), plus two real verify_ci calls in frozen prepare_ordinary.
                # This is not a native [11] deployment. Check call-site accounting separately at source pins.
                live=load('quota_stock_anonymous',STOCK/'gf3_prepare_release.py')
                live.build_opener=lambda *args:SimpleNamespace(open=lambda req,timeout:net.reply('site',req))
                control=self.ctl
                self.state.update(requests={},active=None)
                control.stock_preparer=lambda:live;control.stock_candidate=lambda tgt:c.Control.stock_candidate(control,tgt)
                control.candidate=control.stock_candidate;control.plan=lambda *a,**kw:c.Control.plan(control,*a,**kw)
                control.state=self.root/'quota-ordinary-fixture-ledger';rid='d'*32
                plan=control.plan(self.state,'deploy',rid,target=None)
                with patch.object(c,'write_state',side_effect=lambda path,state:None):
                    ok,receipt=c.Control._apply(control,'deploy',rid,plan['issued'],c.digest(plan),self.target)
                self.assertTrue(ok);self.assertEqual(receipt['approved_ci'],[831,2])
                # Actual prepare_ordinary branch; replace only physical host/TTY/engine boundaries with
                # harmless fixture outputs. Git fetch_tip uses Git protocol, not an API GET.
                real=live.release;after=[False]
                with contextlib.ExitStack() as st,contextlib.redirect_stdout(io.StringIO()):
                    for mod,name,func in [
                        (real,'lock',lambda path:contextlib.nullcontext(SimpleNamespace(fileno=lambda:1))),
                        (live,'check_checkout',lambda:self.target if after[0] else self.before),
                        (live,'active_release',lambda:(self.root,{'sha':self.target if after[0] else self.before})),
                        (live,'fetch_tip',lambda:self.target),(live,'changed_paths',lambda *unused: [('M','fixture.txt')]),
                        (live,'read_approval',lambda:('fixture','fixture','fixture-nginx')),(live,'source_env',lambda:{}),
                        (real,'topology',lambda:('fixture',)),(live,'verify_health',lambda *unused:None),
                        (live,'rollback_status',lambda *unused:'fixture'),(live,'candidate',lambda *unused:contextlib.nullcontext(self.root)),
                        (real,'git',lambda *unused:'fixture'),(real,'verify_tooling',lambda *unused:None),
                        (live,'engine',lambda command,*unused: (after.__setitem__(0,True) or 0) if command=='deploy' else 0),
                        (live,'confirm',lambda sha:sha==self.target),(live,'approve',lambda *unused:None)]:
                        st.enter_context(patch.object(mod,name,func))
                    self.assertEqual(live.prepare_ordinary(False,self.before,self.target,expected_ci=(831,2)),0)
                    self.assertTrue(after[0])
                net.checkpoint('frozen-ordinary-[11]-canonical-functions')
                self.assertEqual(net.count['one-ip' if net_shared else 'site'],16)
                self.assertEqual(net.by_role[('owner','auth')],43)
                self.assertEqual(net.by_role[('site','auth')],95)
                self.assertEqual(net.by_role[('publisher','auth')],49);self.assertEqual(net.count['one-account'],187)
                print('D1 HTTP',('shared' if net_shared else 'separate'),str(net.phase))
    Claims.__name__='Route_'+scenario+'_'+str(net_shared)
    return Claims()

if __name__=='__main__':
    cases=[make_case(x,'positive') for x in [False,True]]
    cases.extend(make_case(True,reason) for reason in ('anonymous-before-transfer','post-transfer-attempt','after-import-limited','wrong-head','wrong-ref','newer-run','pending','wrong-archive','expired-import'))
    outcome=unittest.TextTestRunner(verbosity=2).run(unittest.TestSuite(cases))
    raise SystemExit(0 if outcome.wasSuccessful() else 1)
