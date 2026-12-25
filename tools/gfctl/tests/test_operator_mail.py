import json
import os
import subprocess
import sys
import tempfile
import unittest
from email import policy
from email.parser import BytesParser
from pathlib import Path
from unittest.mock import Mock,patch

from gfctl.adapters import operator_mail as m
from gfctl.adapters.monitor_sources import reading
from gfctl.monitor_signals import utc

NOW=1798000000
CFG={'recipient_alias':'gf3-admin','cooldown_seconds':3600}

class Queue(unittest.TestCase):
    def test_real_child_mailbox_sink_retry_recovery_cooldown_dedup_without_network(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)/'state';root.mkdir(mode=0o700);messages=Path(td)/'mailbox';messages.mkdir()
            def sink(alias,raw):
                self.assertEqual('gf3-admin',alias)
                # Separate process exercising bounded RFC822/pipe bytes. No SMTP/network or real address.
                path=messages/(str(len(list(messages.iterdir())))+'.eml')
                run=subprocess.run([sys.executable,'-I','-c',
                    'import sys;from pathlib import Path;Path(sys.argv[1]).write_bytes(sys.stdin.buffer.read(8192))',str(path)],
                    input=raw,capture_output=True,timeout=2);return 'accepted' if run.returncode==0 else 'deferred'
            with m.store(root,os.getuid()) as (doc,save):
                self.assertTrue(m.incidents(doc,{'disk':True},'test-host',NOW,3600));save()
                self.assertEqual('deferred',m.drain(doc,save,'gf3-admin',NOW,lambda *_:'deferred'))
                self.assertFalse(m.incidents(doc,{'disk':True},'test-host',NOW+20,3600));self.assertFalse(m.incidents(doc,{'disk':None},'test-host',NOW+40,3600))
                self.assertEqual('idle',m.drain(doc,save,'gf3-admin',NOW+299,sink));self.assertEqual('accepted',m.drain(doc,save,'gf3-admin',NOW+300,sink))
                self.assertFalse(m.incidents(doc,{'disk':True},'test-host',NOW+500,3600))
                self.assertTrue(m.incidents(doc,{'disk':False},'test-host',NOW+510,3600));save()
            with m.store(root,os.getuid()) as (doc,save):
                self.assertEqual('accepted',m.drain(doc,save,'gf3-admin',NOW+515,sink));self.assertFalse(m.incidents(doc,{'disk':False},'test-host',NOW+530,3600))
                self.assertEqual('idle',m.drain(doc,save,'gf3-admin',NOW+9000,sink))
                self.assertEqual(doc['active'],{});self.assertEqual(len(doc['recent']),2)
            mail=[BytesParser(policy=policy.default).parsebytes(x.read_bytes()) for x in sorted(messages.iterdir())]
            self.assertEqual(2,len(mail));self.assertIn('Потребує уваги',mail[0]['subject']);self.assertIn('Відновлено',mail[1]['subject']);self.assertIn('Не видаляйте',mail[1].get_content())
    def test_timeout_and_interrupted_delivery_are_not_blindly_retried(self):
        for ambiguous in ('sending','ambiguous'):
            d=m.new_state();e=m.event('test-01','deploy','completed',NOW,'1',request='1'*32,sha='2'*40)
            m.put(d,e)
            if ambiguous=='ambiguous':
                self.assertEqual('unknown',m.drain(d,lambda:None,'gf3-admin',NOW,Mock(side_effect=subprocess.TimeoutExpired('fake',2))))
            else:d['queue'][0]['phase']='sending'
            self.assertEqual(d['queue'][0]['phase'],ambiguous)
            bad=Mock();self.assertEqual('idle',m.drain(d,lambda:None,'gf3-admin',NOW+5000,bad));bad.assert_not_called();self.assertFalse(m.put(d,e))
    def test_repeated_closed_ssh_receipt_is_deduplicated_and_failure_is_separate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);origin=m.store
            with patch.object(m,'policy',return_value=CFG),patch.object(m,'host_name',return_value='test-host'),patch.object(m,'store',lambda r:origin(root,os.getuid())):
                for _ in range(2):self.assertEqual('queued',m.deploy('1'*32,'a'*40,'release-completed',5))
                with origin(root,os.getuid()) as (doc,_):
                    self.assertEqual(1,len(doc['queue']));self.assertIn('не простій',BytesParser(policy=policy.default).parsebytes(m.render(doc['queue'][0]['event'],'gf3-admin')).get_content())
                self.assertEqual('notification-error',m.deploy('bad\nTo: secret','a'*40,'unknown'))
            with patch.object(m,'policy',return_value=None),patch.object(m,'send') as send:
                self.assertEqual('disabled',m.tick({},{}));self.assertEqual('disabled',m.deploy('1'*32,'a'*40,'release-completed',1));send.assert_not_called()
    def test_corrupt_state_clock_and_queue_budget_fail_closed(self):
        d=m.new_state();d['recent']=['bad'];self.assertRaises(ValueError,m.checked,d)
        d=m.new_state();m.incidents(d,{'guard':True},'site',NOW,3600);self.assertFalse(m.incidents(d,{'guard':False},'site',NOW-60,3600))
        d=m.new_state();
        for i in range(m.MAX_PENDING):self.assertTrue(m.put(d,m.event('site','deploy','completed',NOW,str(i))))
        self.assertRaises(ValueError,m.put,d,m.event('site','deploy','completed',NOW,'overflow'))
    def test_only_trusted_typed_observations_drive_alerts_and_no_fake_guard_error(self):
        sig={k:reading(v,NOW) for k,v in [('app_state','stopped'),('disk_free_percent',2),('tls_remaining_days',8),('guard_cycle','first_scheduled')]}
        off={'state':'hold','observed_utc':utc(NOW),'reason':'restore-failed','missed_hours':1,'high_water':True}
        out=m.checks(sig,off,NOW);self.assertTrue(all(out[k] for k in ('gf3','disk','tls','restore','missed','offsite-space')));self.assertIsNone(out['guard'])
        self.assertTrue(all(v is None for v in m.checks({},dict(off,observed_utc=utc(NOW-7300)),NOW).values()))
    def test_file_symlinks_and_invalid_data_sanitize_no_untrusted_logs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'outbox.json').symlink_to(root/'other')
            with self.assertRaises(OSError):
                with m.store(root,os.getuid()):pass
        with self.assertRaises(ValueError): m.event('raw/private-key','guard','alert',NOW,'')

class Wire(unittest.TestCase):
    def test_exact_smtp_success_reject_and_uncertain_after_data_with_actual_socket(self):
        import socket,threading,time
        for final,want in [(b'250 OK\r\n','accepted'),(b'451 temporary\r\n','deferred'),(b'','unknown')]:
            received=[];args=[];errors=[];a,b=socket.socketpair();limit=time.monotonic()+3
            def local_sink():
                try:
                    with b,b.makefile('rb') as f:
                        b.settimeout(2);b.sendall(b'220-local fake sink\r\n220 ready\r\n')
                        for ans in (b'250 OK\r\n',b'250 ok\r\n',b'250 ok\r\n',b'354 input\r\n'):
                            args.append(f.readline(512).strip());b.sendall(ans)
                        while len(received)<150:
                            line=f.readline(1024)
                            if line==b'.\r\n':break
                            if not line:raise ValueError('unexpected end')
                            received.append(line)
                        if final:b.sendall(final)
                except Exception as e:errors.append(str(e))
            t=threading.Thread(target=local_sink);t.start()
            try:
                data=m.render(m.event('hf-lab','guard','alert',NOW,'valid'),'gf3-admin')
                with a:self.assertEqual(want,m._submit(a,'gf3-admin',data,limit))
            finally:t.join(3)
            self.assertFalse(errors);self.assertFalse(t.is_alive())
            self.assertEqual(args,[b'HELO localhost',b'MAIL FROM:<gfctl@localhost>',b'RCPT TO:<gf3-admin>',b'DATA'])
            self.assertEqual(b''.join(received),data); self.assertTrue(data.isascii())
    def test_smtp_bad_reply_before_data_must_not_deliver(self):
        import socket,time
        a,b=socket.socketpair()
        with a,b:
            b.sendall(b'220 '+b'x'*800+b'\r\n')
            data=m.render(m.event('hf-lab','guard','alert',NOW,1),'gf3-admin')
            self.assertEqual('deferred',m._submit(a,'gf3-admin',data,time.monotonic()+1))
            self.assertRaises(ValueError,m._submit,a,'a\r\nDATA',data,time.monotonic()+1)
    def test_disabled_scheduler_never_opens_socket_or_reads_box(self):
        with patch.object(m,'policy',return_value=None),patch.object(m.socket,'socket') as sock,\
              patch('gfctl.adapters.operator_summary.offsite_status') as off:
            self.assertEqual('disabled',m.scheduled_tick());sock.assert_not_called();off.assert_not_called()
    def test_hostname_change_does_not_transfer_problem_state(self):
        doc=m.new_state();m.incidents(doc,{'disk':True},'old-host',NOW,300)
        self.assertRaises(ValueError,m.incidents,doc,{'disk':False},'new-host',NOW+500,300)
    def test_only_new_success_closes_backup_or_restore_incident(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);origin=m.store
            with patch.object(m,'policy',return_value=CFG),patch.object(m,'host_name',return_value='test-host'),\
                 patch.object(m,'store',lambda r:origin(root,os.getuid())),patch.object(m,'drain',return_value='idle'):
                for topic in ('backup','restore'):
                    m.tick({},{'state':'hold','observed_utc':utc(NOW),'reason':topic+'-failed'},wall=NOW)
                off={'state':'ok','observed_utc':utc(NOW+1),'last_success_utc':utc(NOW-999),'last_restore_utc':utc(NOW-888)}
                m.tick({},off,wall=NOW+1)
                with origin(root,os.getuid()) as (doc,_):self.assertEqual(set(doc['active']),{'backup','restore'})
                m.tick({},dict(off,last_success_utc=utc(NOW+1),last_restore_utc=utc(NOW+1)),wall=NOW+2)
                with origin(root,os.getuid()) as (doc,_):self.assertFalse(doc['active']);self.assertEqual(len(doc['queue']),4)
    def test_real_loopback_mta_submission_and_refused_socket(self):
        import socket,threading
        self.assertEqual(m.RELAY,('127.0.0.1',25))
        q=m.new_state();m.put(q,m.event('loop-lab','deploy','completed',NOW,'1',sha='a'*40,request='b'*32))
        body=[];args=[];errors=[]
        with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as listener:
            listener.bind(('127.0.0.1',0));listener.listen(1);listener.settimeout(3);addr=listener.getsockname()
            self.assertEqual(addr[0],'127.0.0.1')
            def serve():
                try:
                    conn,peer=listener.accept(); self.assertEqual(peer[0],'127.0.0.1')
                    with conn,conn.makefile('rb') as f:
                        conn.settimeout(2);conn.sendall(b'220 synthetic mailbox\r\n')
                        for ans in (b'250 ok\r\n',b'250 ok\r\n',b'250 ok\r\n',b'354 input\r\n'):
                            args.append(f.readline(512).strip());conn.sendall(ans)
                        for _ in range(150):
                            line=f.readline(1024)
                            if line==b'.\r\n': break
                            if not line:raise ValueError('unexpected EOF')
                            body.append(line)
                        conn.sendall(b'250 lab-queued\r\n')
                except Exception as e:errors.append(str(e))
            w=threading.Thread(target=serve);w.start()
            try:
                with patch.object(m,'RELAY',addr):
                    self.assertEqual('accepted',m.drain(q,lambda:None,'gf3-admin',NOW))
            finally:w.join(3)
        self.assertFalse(errors);self.assertEqual(len(body)>0,True);self.assertEqual(args[-1],b'DATA')
        message=BytesParser(policy=policy.default).parsebytes(b''.join(body));self.assertIn('GF3',message['Subject'])
        self.assertEqual(message['To'],'gf3-admin');self.assertIn('a'*40,message.get_content())
        # Same loopback port now has no listening peer. Nothing is reported accepted or sent.
        with patch.object(m,'RELAY',addr):self.assertEqual('deferred',m.send('gf3-admin',b'hello\r\n'))
