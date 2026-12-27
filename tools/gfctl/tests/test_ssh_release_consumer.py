"""Boundary tests, not signatures: only the real gh CLI can admit a public release."""
import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from gfctl.adapters import ssh_release_consumer as m

S, T, B, P = [x*40 for x in 'abcd']
L, C = ['sha256:'+x*64 for x in 'ef']
NAME = 'ghcr.io/olehprotsun/gf3-private'
RUN, A, PUB, PA = 900, 2, 901, 3
SIGNER = f'https://github.com/{m.REPO}/{m.PUBLISHER}@{m.MASTER}'
WID=1546283
WP='.github/workflows/release-gate.yml'
ROOTFS = m.digest(m.encoded([L]))[7:]
REPO = {'full_name':m.REPO,'id':m.REPO_ID}
POLICY = {'schema':1,'repository_id':m.REPO_ID,'image_name':NAME,'publisher_sha':P}


def descriptor(media, d, n):return {'mediaType':media,'digest':d,'size':n}


class Backend:
    def __init__(self):
        self.p = copy.deepcopy(POLICY)
        self.branch = {'name':'PROD2','protected':True,'commit':{'sha':S,'commit':{'tree':{'sha':T}}}}
        self.master = copy.deepcopy(self.branch);self.master['name']='master';self.master['commit']['sha']=P
        self.run = {'workflow_id':WID,'name':'CI','path':WP,'head_sha':S,'head_branch':'PROD2','event':'push',
                    'run_number':25,'id':RUN,'run_attempt':A,'status':'completed','conclusion':'success','repository':dict(REPO),'head_repository':dict(REPO)}
        self.pub_run = {'id':PUB,'run_attempt':PA,'path':m.PUBLISHER,'head_branch':'master','event':'workflow_run','head_sha':P,
                        'status':'completed','conclusion':'success','repository':dict(REPO),'head_repository':dict(REPO)}
        self.runs = {'total_count':1,'workflow_runs':[self.run]}
        self.ci_file = {'type':'file','path':WP,'sha':B}
        self.raw = m.encoded({'schemaVersion':2,'mediaType':m.OCI_MANIFEST,'config':descriptor(m.OCI_CONFIG,C,123),'layers':[descriptor(m.OCI_LAYER,L,3)]})
        dig = m.digest(self.raw)
        self.ref = NAME+'@'+dig
        self.cert = {'runInvocationURI':f'https://github.com/{m.REPO}/actions/runs/{PUB}/attempts/{PA}', 'sourceRepositoryIdentifier':str(m.REPO_ID),
              'runnerEnvironment':'github-hosted','sourceRepositoryRef':m.MASTER,'sourceRepositoryDigest':P,'buildSignerURI':SIGNER,
              'buildSignerDigest':P,'buildTrigger':'workflow_run','issuer':'https://token.actions.githubusercontent.com'}
        self.predicate = {'schema':1,'source':{'repository':m.REPO,'repository_id':m.REPO_ID,'ref':m.REF,'sha':S,'tree':T},
            'gate':{'id':m.GATE_ID,'version':1,'policy_revision':'5'*40,'result':'passed','critical':sorted(m.REQUIRED)},
            'ef':{'format':'gfctl-ef/v1','provider':'Microsoft.EntityFrameworkCore.Sqlite','catalog_sha256':'5'*64,'history_sha256':'7'*64,'migration_count':81},
            'ci':{'workflow_id':WID,'path':WP,'blob_sha':B,'run_id':RUN,'run_attempt':A,'event':'push','head_sha':S},
            'oci':{'name':NAME,'platform':'linux/amd64','manifest_digest':dig,'config_digest':C,'unpacked_bytes':1024,'rootfs_sha256':ROOTFS},
            'publisher':{'workflow':m.PUBLISHER,'sha':P,'run_id':PUB,'run_attempt':PA}}
        self.statement = {'_type':'https://in-toto.io/Statement/v1','predicateType':m.PREDICATE,'subject':[{'name':NAME,'digest':{'sha256':dig[7:]}}],
                          'predicate':self.predicate}
        self.verified = [{'verificationResult':{'verifiedTimestamps':[{'type':'Tlog'}], 'signature':{'certificate':self.cert}, 'statement':self.statement}}]
        self.image = [{'Id':C,'Os':'linux','Architecture':'amd64','Config':{'Labels':{'org.opencontainers.image.revision':S}},
                       'RootFS':{'Type':'layers','Layers':[L]},'RepoDigests':[self.ref]}]
        self.calls = []

    def api(self,path):
        self.calls.append(('api',path))
        if path.startswith('/contents/.github?ref='):return [{'path':'.github/gfctl_publisher','type':'dir','sha':'5'*40}]
        w=self.run['workflow_id']; p=self.run['path']
        return {'/branches/PROD2':self.branch,'/branches/master':self.master, f'/actions/workflows/{w}/runs?branch=PROD2&event=push&head_sha={S}&per_page=100':self.runs,
                f'/contents/{p}?ref={S}':self.ci_file,
                f'/actions/runs/{PUB}':self.pub_run}[path]

    def manifest(self, ref):
        assert ref == NAME + f':sha-{S}'
        self.calls.append(('manifest',ref));return self.raw

    def attestations(self, ref):
        self.calls.append(('attest',ref));return self.verified

    def space(self, proof):self.calls.append(('space',proof['image_ref']))
    def pull(self, ref):self.calls.append(('pull',ref))
    def local(self, ref):self.calls.append(('local',ref));return self.image


class GateTests(unittest.TestCase):
    def test_digest_only_pull_after_full_verification_and_two_runtime_semantics(self):
        for mode in ('classic','containerd'):
            h=Backend(); r=m.inspect(h)
            self.assertEqual((r['target_sha'],r['ci_run_id'],r['ci_attempt'],r['tree']), (S,RUN,A,T))
            self.assertTrue(all(k!='pull' for k,v in h.calls))
            if mode=='containerd':h.image[0].update(Id=r['platform_digest'],Descriptor={'mediaType':m.OCI_MANIFEST,'digest':r['platform_digest']})
            h.calls=[]; self.assertEqual(r,m.stage(h,r))
            order=[name for name,_ in h.calls];self.assertLess(order.index('attest'),order.index('space'));self.assertLess(order.index('space'),order.index('pull'))
            self.assertLess(order.index('pull'),order.index('local'));self.assertEqual([v for k,v in h.calls if k=='pull'],[h.ref])

    def test_absence_or_tampering_never_pulls(self):
        cases=[('branch',lambda h:h.branch.update(protected=False)),('workflow blob changed',lambda h:h.ci_file.update(sha='e'*40)),
               ('source repo id',lambda h:h.run['repository'].update(id=m.REPO_ID+1)),('fork',lambda h:h.run['head_repository'].update(full_name='another/GF3')),
               ('wrong event',lambda h:h.run.update(event='workflow_dispatch')),('wrong branch',lambda h:h.run.update(head_branch='master')),
               ('wrong workflow',lambda h:h.run.update(workflow_id=42)),('rereun pending',lambda h:h.run.update(conclusion=None,status='in_progress')),
               ('unprotected issuer',lambda h:h.master.update(protected=False)),('partial source runs',lambda h:h.runs.update(total_count=2)),
               ('empty verified set',lambda h:h.verified.clear()),('fake unsigned object',lambda h:h.verified.__setitem__(0,{'attestation':h.statement})),
               ('wrong subject',lambda h:h.statement['subject'][0].update(name='evil')),('wrong signed repo',lambda h:h.predicate['source'].update(repository='another/GF3')),
               ('wrong signed tree',lambda h:h.predicate['source'].update(tree='0'*40)),('old signed attempt',lambda h:h.predicate['ci'].update(run_attempt=A-1)),
               ('schema boolean',lambda h:h.predicate.update(schema=True)),('unknown critical attribute',lambda h:h.predicate['gate']['critical'].append('bypass')),
               ('wrong signed config',lambda h:h.predicate['oci'].update(config_digest=L)),('unpacked cap',lambda h:h.predicate['oci'].update(unpacked_bytes=30*m.GIB)),
               ('wrong signed platform',lambda h:h.predicate['oci'].update(platform='linux/arm64')),('untrusted signer commit',lambda h:h.predicate['publisher'].update(sha='0'*40)),
               ('wrong cert publisher invocation',lambda h:h.cert.update(runInvocationURI='https://github.com/other/actions/runs/0/attempts/0')),
               ('no trusted timestamp',lambda h:h.verified[0]['verificationResult'].update(verifiedTimestamps=[])),('wrong cert ID',lambda h:h.cert.update(sourceRepositoryIdentifier='1')),
               ('self hosted',lambda h:h.cert.update(runnerEnvironment='self-hosted')),('wrong issuer',lambda h:h.cert.update(issuer='other')),
               ('wrong publisher event',lambda h:h.pub_run.update(event='pull_request')),('new publisher attempt',lambda h:h.pub_run.update(run_attempt=PA+1)),
               ('publisher not yet green',lambda h:h.pub_run.update(status='in_progress',conclusion=None))]
        for label, change in cases:
            with self.subTest(case=label):
                h=Backend();r=m.inspect(h);change(h)
                with self.assertRaises(m.ReleaseHold):m.safe(m.stage,h,r)
                self.assertNotIn('pull',[x[0] for x in h.calls])

    def test_newest_non_green_run_blocks_despite_older_green(self):
        h=Backend();h.runs['workflow_runs'].append(dict(h.run,id=999,run_number=99,conclusion='failure'));h.runs['total_count']=2
        with self.assertRaisesRegex(m.ReleaseHold,'latest'):m.inspect(h)
        self.assertNotIn('pull',[x[0] for x in h.calls])

    def test_manifest_validation(self):
        for change in (lambda d:d.update(mediaType='application/vnd.oci.image.index.v1+json'),lambda d:d['layers'][0].update(urls=['https://other.invalid']),
                       lambda d:d['config'].update(data='aGVsbG8='),lambda d:d['layers'][0].update(size=9999999999999),lambda d:d['layers'][0].update(size=True),
                       lambda d:d['layers'][0].update(mediaType='application/vnd.docker.image.rootfs.foreign.diff.tar.gzip')):
            d=m.doc(Backend().raw);change(d)
            with self.assertRaises(m.ReleaseHold):m.manifest_facts(m.encoded(d))
        with self.assertRaisesRegex(m.ReleaseHold,'duplicate'):m.doc(b'{"a":1,"a":2}')

    def test_mutated_selection_before_effects(self):
        h=Backend();r=m.inspect(h);r['image_ref']=NAME+':latest'
        with self.assertRaisesRegex(m.ReleaseHold,'changed'):m.stage(h,r)
        self.assertNotIn('space',[x[0] for x in h.calls])

    def test_final_ci_race_stops_after_pull_before_activation(self):
        h=Backend();r=m.inspect(h);h.local=lambda ref:(h.run.update(status='queued',conclusion=None) or h.image)
        with self.assertRaisesRegex(m.ReleaseHold,'latest'):m.stage(h,r)
        self.assertIn(('pull',h.ref),h.calls)

    def test_tag_changes_between_preview_and_stage(self):
        h=Backend();r=m.inspect(h);h.raw+=b'\n'
        with self.assertRaises(m.ReleaseHold):m.stage(h,r)
        self.assertNotIn(('pull',h.ref),h.calls)

    def test_staged_readback_rejects_mismatches(self):
        cases=[lambda d:d.update(RepoDigests=[]),lambda d:d.update(RepoDigests=['other/repo@'+m.digest(Backend().raw)]),lambda d:d.update(Architecture='arm64'),
               lambda d:d['Config']['Labels'].update({'org.opencontainers.image.revision':T}), lambda d:d['RootFS'].update(Layers=[C]),
               lambda d:d.update(Descriptor={'digest':C,'mediaType':m.OCI_MANIFEST}),lambda d:d.update(Id='sha256:'+'1'*64)]
        for fn in cases:
            h=Backend();r=m.inspect(h);fn(h.image[0]);
            with self.assertRaises(m.ReleaseHold):m.local_image(h.image,r)

    def test_actual_storage_floor_does_not_depend_on_exposed_upperdir(self):
        kernel = b'432 320 0:200 / / rw,relatime - overlay overlay rw,lowerdir=/l,upperdir=/w\n'
        self.assertIsNone(m.live_overlay(kernel));self.assertIsNone(m.live_overlay(kernel.replace(b',lowerdir=/l,upperdir=/w',b'')))
        for raw in (kernel*2,kernel.replace(b' - overlay',b' - fuse'),b''):
            with self.assertRaises(m.ReleaseHold):m.live_overlay(raw)
        self.assertEqual(m.stage_floor({'unpacked_bytes':1024,'compressed_bytes':256}),(2*m.GIB+3*1024+512,65538))

    def test_no_space_no_pull(self):
        h=Backend();r=m.inspect(h);h.space=lambda _:m.need(False,'disk unavailable')
        with self.assertRaisesRegex(m.ReleaseHold,'disk'):m.stage(h,r)
        self.assertNotIn(('pull',h.ref),h.calls)

    def test_policy_enrollment_and_fail_closed_offline(self):
        self.assertEqual(m.enrollment(POLICY),POLICY)
        for kw in ({'image_name':'ghcr.io/other/gf3'},{'image_name':NAME+':latest'},{'publisher_sha':'master'},{'ci_blob_sha':'*'},{'schema':True},
                   {'repository_id':0},{'force':True}):
            with self.assertRaises(m.ReleaseHold):m.enrollment(dict(POLICY,**kw))
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'policy';p.write_bytes(b'{}');p.chmod(0o600)
            with self.assertRaises(m.ReleaseHold):m.protected_bytes(p,64)

    def test_cli_policy_and_secret_scope(self):
        h=object.__new__(m.System);h.p=POLICY;h.token='test-secret';h.env={'GH_HOST':'github.com'}
        with patch.object(m,'bounded',return_value=b'[]') as f:
            h.attestations(Backend().ref);argv,env=f.call_args.args
            required={'--source-ref':m.MASTER,'--signer-workflow':m.REPO+'/'+m.PUBLISHER,
                      '--cert-oidc-issuer':'https://token.actions.githubusercontent.com','--predicate-type':m.PREDICATE,'--repo':m.REPO,'--format':'json'}
            for k,v in required.items():self.assertEqual(argv[argv.index(k)+1],v)
            self.assertIn('--deny-self-hosted-runners',argv);self.assertEqual(env['GH_TOKEN'],'test-secret');self.assertNotIn('test-secret',argv)
            h.pull(Backend().ref);argv,env=f.call_args.args;self.assertEqual(argv[-3:],['--quiet','--platform=linux/amd64',Backend().ref]);self.assertNotIn('GH_TOKEN',env)
            h.manifest(NAME+':example');argv,env=f.call_args.args;self.assertIn('--tls-verify=true',argv);self.assertNotIn('GH_TOKEN',env)

    def test_inner_ci_is_opaque_and_can_change_ids_paths_jobs_and_runner_layout(self):
        h=Backend();before=m.inspect(h)
        info={'workflow_id':987654,'path':'.github/workflows/nightly-plus-review.yaml','blob_sha':'1'*40}
        h.run.update(workflow_id=info['workflow_id'],path=info['path'],name='aggregate CI after refactor');h.ci_file.update(path=info['path'],sha=info['blob_sha'])
        h.predicate['ci'].update(**info);h.predicate['ci'].update(internal_count=999,jobs=['whatever'],runner='changed')
        h.predicate['gate']['advisory_extension']={'new':True};h.predicate['oci']['sbom_reference']='optional';h.predicate['notes']='not authority'
        after=m.inspect(h);self.assertEqual(before['target_sha'],after['target_sha']);self.assertEqual(after['ci_workflow_id'],987654)
        self.assertEqual(after['ci_blob_sha'],info['blob_sha']);self.assertFalse(any('/jobs' in v for k,v in h.calls if k=='api'))

    def test_critical_contract_and_compiled_ef_fail_closed(self):
        for key,value in (('version',2),('critical',[]),('critical',sorted(m.REQUIRED|{'new-format'})),('id','another-gate'),('result','skipped')):
            h=Backend();h.predicate['gate'][key]=value
            with self.assertRaises(m.ReleaseHold):m.inspect(h)
        for key,value in (('provider','other'),('catalog_sha256','unavailable'),('migration_count',True),('format','gfctl-ef/v2')):
            h=Backend();h.predicate['ef'][key]=value
            with self.assertRaises(m.ReleaseHold):m.inspect(h)

    def test_retired_signed_attempt_can_coexist_but_never_override_new_red_run(self):
        h=Backend();old=copy.deepcopy(h.verified[0]);old['verificationResult']['statement']['predicate']['ci']['run_attempt']=A-1;h.verified.insert(0,old)
        self.assertEqual(m.inspect(h)['ci_attempt'],A);h.run.update(conclusion='failure');
        with self.assertRaises(m.ReleaseHold):m.inspect(h)

    def test_additional_required_workflow_is_rechecked_not_an_optional_hint(self):
        h=Backend();extra=dict(h.predicate['ci'],path='.github/workflows/acceptance.yaml',blob_sha='3'*40,workflow_id=78,run_id=9002)
        h.predicate['ci']['additional_required_runs']=[extra]; real=h.api; green=True
        def api(path):
            if '/contents/.github/workflows/acceptance.yaml' in path:return {'type':'file','path':extra['path'],'sha':extra['blob_sha']}
            if '/workflows/78/runs?' in path:return {'total_count':1,'workflow_runs':[dict(h.run,id=9002,workflow_id=78,path=extra['path'],conclusion='success' if green else 'failure')]}
            return real(path)
        h.api=api;self.assertEqual(len(m.inspect(h)['ci_witnesses']),2);green=False
        with self.assertRaisesRegex(m.ReleaseHold,'latest'):m.inspect(h)

    def test_signed_master_movement_preserves_byte_identical_issuer_kernel_only(self):
        import base64,hashlib
        h=Backend();new='7'*40;h.predicate['publisher']['sha']=new;h.pub_run['head_sha']=new
        h.cert.update(buildSignerDigest=new,sourceRepositoryDigest=new); same=True; real=h.api
        def api(path):
            if not path.startswith('/contents/'+m.PUBLISHER):return real(path)
            b=b'approved immutable workflow' if same or path.endswith(P) else b'modified signing job'
            return {'type':'file','path':m.PUBLISHER,'sha':hashlib.sha1(f'blob {len(b)}\0'.encode()+b).hexdigest(),'size':len(b),
                    'encoding':'base64','content':base64.b64encode(b).decode()}
        h.api=api;self.assertEqual(m.inspect(h)['publisher_sha'],new);same=False
        with self.assertRaisesRegex(m.ReleaseHold,'trust approval'):m.inspect(h)

    def test_changed_active_policy_rejects_stale_previously_signed_green_gate(self):
        h=Backend();r=m.inspect(h);h.master['commit']['sha']='7'*40;real=h.api
        def api(path):
            if path == '/contents/.github?ref='+'7'*40:return [{'path':'.github/gfctl_publisher','type':'dir','sha':'9'*40}]
            return real(path)
        h.api=api
        with self.assertRaisesRegex(m.ReleaseHold,'policy has changed'):m.stage(h,r)
        self.assertNotIn(('pull',h.ref),h.calls)

    def test_signed_optional_precise_ci_control_paths(self):
        h=Backend();self.assertIsNone(m.inspect(h)['ci_paths']);good={'version':1,'entries':[{'path':WP,'mode':'100644','state':'present','blob_sha':B},
                    {'path':'.github/workflows/old-ci.yml','mode':None,'state':'absent','blob_sha':None,'previous_blob_sha':'1'*40}]}
        h.predicate['ci_paths']=good; self.assertEqual(len(m.inspect(h)['ci_paths']['entries']),2)
        for path in (m.PUBLISHER, '../scripts', '.github/gfctl_publisher/publisher.py', '.github/workflows/*.yml','.github/workflows/evil-deploy.yml','deploy/readiness','hooks/a','scripts/agent/enrollment-helper.py'):
            h.predicate['ci_paths']['entries'][0]['path']=path
            with self.assertRaises(m.ReleaseHold):m.inspect(h)

    def test_bounded_subprocess_real(self):
        self.assertEqual(m.bounded(['/bin/echo','abc'],{},limit=4,timeout=1,label='test'),b'abc\n')
        with self.assertRaisesRegex(m.ReleaseHold,'output exceeds'):m.bounded(['/bin/echo','secret data'],{},limit=4,timeout=1,label='test')
        with self.assertRaisesRegex(m.ReleaseHold,'timed out'):m.bounded(['/bin/sleep','5'],{},limit=32,timeout=0.1,label='test')
        with self.assertRaisesRegex(m.ReleaseHold,'failed'):m.bounded(['/bin/false'],{},limit=32,timeout=1,label='test')


if __name__ == '__main__':unittest.main()
