import copy, json, os, stat, subprocess, sys, unittest
from types import SimpleNamespace as NS
from pathlib import Path
from unittest.mock import patch, Mock
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'lab/single_host'))
import hosted_ssh_session_probe as h
import hosted_ssh_session_probe_guest as g
import hosted_ssh_session_probe_media as media
import hosted_ssh_session_probe_transport as m
P={'vm_uuid':'12345678-1111-2222-3333-444444444444','machine_id':'a'*32,'boot_id':'12345678-2222-3333-4444-555555555555'}
N='gf3ev-adoption-deadbeef'
class TransportProbe(unittest.TestCase):
    def test_exact_target_and_immutable_mode(self):
        for v in ('sudo','sample; true','setup\n'):self.assertRaises(ValueError,h.entry,v,P,N)
        for k in P:self.assertRaises(ValueError,h.entry,'sample',{**P,k:P[k]+';id'},N)
        self.assertRaises(ValueError,h.entry,'sample',P,N+'\n')
        self.assertIn(' -I -S -B ',h.entry('sample',P,N))
    def test_control_versus_separate_transport(self):
        a,b=m.client(['/usr/bin/ssh'],Path('/tmp/a'),'cmd'),m.direct(['/usr/bin/ssh'],'cmd',tty=True)
        self.assertIn('-oProxyCommand=/usr/bin/false',a);self.assertEqual(a[-2:],[m.TARGET,'cmd'])
        self.assertNotIn('-S',b);self.assertIn('-tt',b);self.assertIn('-oControlPath=none',b);self.assertNotIn('-oProxyCommand=/usr/bin/false',b)
    def test_dead_master_is_not_a_reconnect(self):
        fake=Mock();fake.root.lstat.side_effect=FileNotFoundError();fake.proc.poll.return_value=None
        with patch.object(m.subprocess,'run') as invoke:
            self.assertRaises(ValueError,m.Master.alive,fake);invoke.assert_not_called()
        for rc,output in [(0,b''),(255,b'GF3_READONLY_REACHED'),(0,b'GF3_READONLY_REACHED')]:
            with patch.object(h.subprocess,'run',return_value=subprocess.CompletedProcess([],rc,output)) as run:
                self.assertRaises(ValueError,h.forbidden_fallback,[],Path('/tmp/missing'))
                self.assertIn('-oProxyCommand=/usr/bin/false',run.call_args.args[0])
    def test_only_exact_twenty_quiet_observations(self):
        base={'sid':'a'*64,'stamp':'b'*64,'digest':'c'*64,'quiet_calls':2}
        self.assertEqual(h.SAMPLES,10);self.assertEqual(h.record([base]*10),base)
        for key in ('sid','stamp','digest','quiet_calls'):
            for bad in ([None,'0'*64] if key!='quiet_calls' else [True,1,3]):
                self.assertRaises(ValueError,h.record,[base]*9+[{**base,key:bad}])
        for rows in ([base],[base]*9,[base]*11,[{**base,'extra':True}]*10):self.assertRaises(ValueError,h.record,rows)
    def test_framing_and_duplicates(self):
        self.assertEqual(h.obj(b'{"a":1}\n','a'),{'a':1})
        for v in (b'{"b":true}\n',b'{"a":1}',b'{"a":1,"a":1}\n',b'{"a":1}\n{}\n',b'raw\n',b'x'*4096):
            with self.assertRaises(Exception):h.obj(v,'a')
    def test_original_refusal_no_second_application(self):
        for data,code in [(b'{"blocked":"stock-refused-2"}\n','guest-stock-refused-2'),(b'{"blocked":"unreviewed"}\n','guest-refused'),(b'{"sid":"ok"}\n','guest-refused')]:
            call=Mock(return_value=subprocess.CompletedProcess([],3,data,b'not for receipt'))
            with self.assertRaisesRegex(ValueError,'^'+code+'$'):h.ask(call,'sample',P,N,'sid')
            self.assertEqual(call.call_count,1)
    def test_positive_without_mutation_or_unreviewed_scope(self):
        doc=Path(g.__file__).read_text()
        self.assertIn('s._scheduler_inventory_rows()',doc);self.assertIn("frame.f_code is s._quiet_scheduler.__code__",doc)
        self.assertNotIn('s._quiet_scheduler=',doc);self.assertNotIn('setattr(s,',doc)
        self.assertIn("'/bin/sleep'",doc);self.assertIn("src=q.FIRST/'application.oci.tar';g.integrity(src,slot[1])",doc)
        self.assertNotIn('docker.sock:/',doc);self.assertEqual(g.NEG,'gfctl-ssh-probe-pending.service')
    def test_scheduler_job_requires_exact_presence_and_stock_denial(self):
        class Refused(Exception):pass
        for line,exc,ok in (('2 '+g.NEG+' start running',Refused('system scheduler transaction active or unknown; no ownership change'),True),
            ('2 another.service start running',Refused('system scheduler transaction active or unknown; no ownership change'),False),
            ('2 '+g.NEG+' start running',Refused('different'),False),('2 '+g.NEG+' start running',None,False)):
            s=Mock();s.EMPTY_JOBS=['list'];s.Refused=Refused;s._scheduler_inventory_rows.side_effect=exc
            with patch.object(g,'stock',return_value=s),patch.object(g,'native',side_effect=[b'not-found\n',b'',line.encode()]):
                if ok:self.assertEqual(g.negative(),{'observed_job':True,'stock_refused':True})
                else:self.assertRaises(ValueError,g.negative)
    def test_same_protected_container_under_missing_and_empty_tmpfs(self):
        from test_ubuntu_ssh_probe_inspect import C,IMAGE,LABEL,config
        for empty in ('absent',None,{}):
            d=config()
            if empty!='absent':d['HostConfig']['Tmpfs']=empty
            g.confirm_inert(json.dumps([d]).encode(),C,IMAGE,LABEL,'created',d['Config']['Env'])
        negatives=[('HostConfig','Tmpfs',{'/x':'rw'}),('HostConfig','Binds',['/host:/x']),('HostConfig','Binds',''),
            ('HostConfig','Mounts',[{}]),('HostConfig','PublishAllPorts',True),('HostConfig','PortBindings',{'80/tcp':[]}),
            ('HostConfig','NetworkMode','host'),('HostConfig','Privileged',True),('HostConfig','ReadonlyRootfs',False),
            ('HostConfig','CapDrop',[]),('HostConfig','SecurityOpt',[]),('Config','Volumes',{'/data':{}}),('Config','Env',['SECRET=not-authorized']),
            ('Config','Entrypoint',['dotnet']),('State','Pid',42),(None,'Mounts',[{'Destination':'/data'}])]
        for part,key,v in negatives:
            d=config();area=d[part] if part else d;area[key]=v
            self.assertRaises(ValueError,g.confirm_inert,json.dumps([d]).encode(),C,IMAGE,LABEL,'created',config()['Config']['Env'])
        for part,k in [('HostConfig','Binds'),('HostConfig','PortBindings'),('HostConfig','ReadonlyRootfs'),('Config','Env'),(None,'Mounts')]:
            d=config();del (d[part] if part else d)[k]
            self.assertRaises(ValueError,g.confirm_inert,json.dumps([d]).encode(),C,IMAGE,LABEL,'created',config()['Config']['Env'])
        d=config();d['State'].update(Status='running',Running=True,Pid=4);g.confirm_inert(json.dumps([d]).encode(),C,IMAGE,LABEL,'running',d['Config']['Env'])
    def test_bounded_cli_errors_only(self):
        from qualification import canon
        for rc,err,cat in [(1,b'map has no entry for key "Tmpfs" PRIVATE','template-key'),(125,b'Error: permission denied /private','denied'),(1,b'secret long command','other')]:
            with patch.object(g.subprocess,'run',return_value=subprocess.CompletedProcess([],rc,b'private payload',err)):
                with self.assertRaises(g.NativeCLI) as e:g.native('inspect-created','/usr/bin/docker')
            d=e.exception.detail;self.assertTrue(g.cli_detail(d));self.assertEqual(d,dict(blocked='native-cli',stage='inspect-created',rc=rc,category=cat))
            call=Mock(return_value=subprocess.CompletedProcess([],3,canon(d)+b'\n',b'admin secret'))
            with self.assertRaises(h.ProbeCLI) as got:h.ask(call,'setup',P,N,'kernel',limit=30)
            self.assertEqual(call.call_count,1);self.assertEqual(got.exception.detail,d)
        for k,v in [('stage','free-form value'),('rc',True),('rc',999),('category','private stderr'),('extra','private')]:
            self.assertFalse(g.cli_detail({**d,k:v}))
    def test_workflow_only_own_branch(self):
        wf=(Path(__file__).resolve().parents[3]/'.github/workflows/r4-ubuntu-ssh-session-probe.yml').read_text()
        self.assertIn(h.BRANCH,wf);self.assertIn(h.PARENT,wf);self.assertIn(g.PRODUCT,wf)
        self.assertNotIn('workflow_dispatch',wf);fetch,vm=wf.split('  ubuntu-transport:',1)
        self.assertNotIn('checkout@',fetch);self.assertEqual(fetch.count('gh api --method GET '),2)
        self.assertNotIn('contents: write',vm);self.assertNotIn('GH_TOKEN:',vm);self.assertIn('needs: fetch-original',vm)
        self.assertIn(media.ARCHIVE,wf);self.assertIn('930639922',fetch)
        key='key: ssh-probe-original-02804ec3-${{ github.run_id }}-${{ github.run_attempt }}'
        self.assertIn(key,fetch);self.assertIn(key,vm);self.assertNotIn('restore-keys',wf);self.assertNotIn('upload-artifact',fetch)
        self.assertEqual(fetch.count('path: ${{ runner.temp }}/ssh-probe-input/original.zip'),1)
    def test_exact_data_free_media_only(self):
        src='unmodified-before\n    '+media.ORIGINAL_LIST+'\n        original-body-and-QMP'
        self.assertEqual(media.first_media_only(src),src.replace(media.ORIGINAL_LIST,media.ONLY))
        for bad in (src.replace('manager-name','other'),src+src,src+media.ONLY):self.assertRaises(ValueError,media.first_media_only,bad)
    def test_socket_inode_and_bound_pid(self):
        proc=Mock(pid=321);proc.poll.return_value=None
        z=m.Master([]);z.root=Mock();z.path=Mock();z.proc=proc;z.root_id=(1,2);z.sock_id=(1,3)
        z.root.lstat.return_value=NS(st_dev=1,st_ino=2,st_mode=stat.S_IFDIR|0o700,st_uid=111)
        s=NS(st_dev=1,st_ino=3,st_mode=stat.S_IFSOCK|0o600,st_uid=111);z.path.lstat.return_value=s
        with patch.object(m.os,'geteuid',return_value=111,create=True),patch.object(m.subprocess,'run') as r:
            r.return_value=subprocess.CompletedProcess([],0,b'',b'Master running (pid=321)\r\n');z.alive()
            r.return_value=subprocess.CompletedProcess([],0,b'',b'Master running (pid=322)\n');self.assertRaises(ValueError,z.alive)
            s.st_ino=4;r.reset_mock();self.assertRaises(ValueError,z.alive);r.assert_not_called()
    def test_finite_command_rechecks_identity_without_replay(self):
        z=m.Master([]);z.path=Path('/not-physical');z.alive=Mock(side_effect=[None,ValueError('identity lost')])
        with patch.object(m.subprocess,'run',return_value=subprocess.CompletedProcess([],0,b'private',b'')) as r:
            self.assertRaises(ValueError,z.command,'read');self.assertEqual(r.call_count,1);self.assertEqual(z.alive.call_count,2)
