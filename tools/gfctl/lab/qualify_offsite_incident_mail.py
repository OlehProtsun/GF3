"""LAB ONLY: signed synthetic enrollment, production adapter main, real Restic/OpenSSH-SFTP pipe,
fresh synthetic APP, real verified weekly restore and actual SMTP envelope to ephemeral loopback sink.
Host/stock binding, role UID and transport/recipient paths are LAB fixtures; no real target arguments.
No service provisioning, external network/Box, host keys, signing keys or SMTP recipients are used.
"""
from argparse import ArgumentParser
from contextlib import contextmanager, ExitStack, redirect_stdout
from datetime import datetime, timedelta, timezone
from email import policy as email_policy
from email.parser import BytesParser
import io
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import threading
from types import SimpleNamespace
from unittest.mock import patch

from gfctl.adapters import offsite_enrolled as e, operator_mail as m
from gfctl.adapters import offsite_point as p, single_host_offsite as job
from gfctl.adapters.restic_pins import platform_pin
from gfctl.core import backup_fs as fs, single_host_retention as r
from gfctl.core.dr_lab import fixture, HISTORY
from qualify_single_host_offsite import Physical, synthetic_app


@contextmanager
def sink():
    with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as srv:
        srv.bind(('127.0.0.1',0));srv.listen(1);srv.settimeout(.1)
        stopped=threading.Event();received=[];errors=[]
        def serve():
            while not stopped.is_set():
                try:conn,peer=srv.accept()
                except socket.timeout:continue
                try:
                    with conn,conn.makefile('rb') as lines:
                        assert peer[0]=='127.0.0.1';conn.settimeout(4);conn.sendall(b'220 lab\r\n')
                        for cmd,reply in ((b'HELO localhost',b'250 ok'),(b'MAIL FROM:<gfctl@localhost>',b'250 ok'),
                                          (b'RCPT TO:<lab-only>',b'250 ok'),(b'DATA',b'354 data')):
                            assert lines.readline(512).strip()==cmd;conn.sendall(reply+b'\r\n')
                        data=b''
                        for _ in range(150):
                            ln=lines.readline(1024)
                            if ln==b'.\r\n':break
                            assert ln;data+=ln;assert len(data)<=8192
                        else:raise AssertionError('unbounded synthetic email')
                        msg=BytesParser(policy=email_policy.default).parsebytes(data)
                        assert msg['To']=='lab-only';received.append(str(msg['Subject']));conn.sendall(b'250 lab-only\r\n')
                except Exception as exc:errors.append(str(exc));return
        thread=threading.Thread(target=serve);thread.start()
        try:yield srv.getsockname(),received
        finally:stopped.set();thread.join(5);assert not thread.is_alive() and not errors,errors


def qualify(exe,out):
    fs.need(os.getuid()==os.geteuid()!=0,'run only as a non-root LAB user')
    fs.need(out.is_absolute() and not os.path.lexists(out),'new absolute LAB evidence filename required')
    fs.no_links(out.parent)
    fs.need(fs.digest_file(exe)[1]==platform_pin()[1],'wrong official Restic build')
    os.umask(0o077)
    result={'scope':'synthetic signed enrollment and root/host binding fixture; real worker, local SFTP, Restic, SQLite/GIF and loopback SMTP; not native systemd or provider acceptance',
            'production_contact':False,'public_network':False,'external_mail':False}
    with tempfile.TemporaryDirectory(prefix='gfctl-a3-private-') as tmp, tempfile.TemporaryDirectory(
         prefix='gfctl-a3-drill-',dir='/dev/shm') as other, ExitStack() as st, sink() as (relay,received):
        root=Path(tmp);drill=Path(other);assert root.stat().st_dev!=drill.stat().st_dev
        config=fs.mkdir(root,'config');before=fs.mkdir(root,'before-state');after=fs.mkdir(root,'after-state')
        mb=fs.mkdir(root,'outbox');src=fs.mkdir(root,'app');ring=fs.mkdir(src,'backups')
        sql=st.enter_context(fixture(src));peer=Physical(root,exe,'isolated');writer=peer.writer()
        machine=root/'machine-id';p.write(root,'machine-id',b'1234567890abcdef1234567890abcdef\n')
        p.write(config,'known_hosts',b'NOT AN SSH CONNECTION: LOCAL SFTP PIPE ONLY\n')
        enc=config/'enrollment.json';key=config/'signing-fixture'
        subprocess.run(['/usr/bin/ssh-keygen','-q','-t','ed25519','-N','','-f',str(key)],check=True)
        allowed=b'backup-policy-owner namespaces="gfctl-single-host-offsite-v1" '+b' '.join(key.with_suffix('.pub').read_bytes().split()[:2])+b'\n'
        p.write(config,'owner.allowed',allowed)
        start=datetime(2026,12,20,3,tzinfo=timezone.utc);hour=timedelta(hours=1)
        tpl={k:(k+'\n').encode() for k in p.CONFIG}
        ctx=dict(release='f'*40,app_oci_digest='sha256:'+'1'*64,nginx_oci_digest='sha256:'+'2'*64,
                 ef_ids_sha256=r.digest(r.canonical([x[0] for x in HISTORY])),
                 approved_templates={k:r.digest(v) for k,v in tpl.items()})
        doc={'schema':'gfctl-single-host-offsite/1','machine':r.digest(machine.read_bytes().strip()),
             'hostname':'u000000.your-storagebox.de','account':'u000000-sub1','repository':peer.expected,
             'legacy_repository':'8587c74a'+'0'*56,'namespace':e.NS,'policy':r.DEFAULT,
             'known_hosts_sha256':r.digest((config/'known_hosts').read_bytes()),'stock_registry_sha256':'3'*64,
             'cold_ingress_sha256':'4'*64,'recovery_templates':ctx['approved_templates'],
             'legacy_separation':'old-principal-denied-new-namespace-old-timer-preserved','external_keys':'owner-recovery-tested',
             'sftp_delete_assurance':'NOT-WORM-owner-accepted-external-protection','boundary_observed_utc':r.stamp(start-timedelta(days=1)),
             'quota_bytes':10**12}
        p.write(config,enc.name,r.canonical(doc))
        subprocess.run(['/usr/bin/ssh-keygen','-Y','sign','-n','gfctl-single-host-offsite-v1','-f',str(key),str(enc)],
                       check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        (config/'enrollment.json.sig').rename(config/'enrollment.sig')
        def fixed_fixture_file(path,limit):
            path=machine if path==Path('/etc/machine-id') else path
            assert path==machine or path in (enc,config/'owner.allowed',config/'enrollment.sig',config/'known_hosts')
            raw=path.read_bytes();assert len(raw)<=limit;return raw
        now=start
        class Clock(datetime):
            @classmethod
            def now(cls,tz=None):return now
        mode='before';calls=0
        class Loss:
            def __getattr__(self,k):return getattr(writer,k)
            def upload(self,stage,tags):
                nonlocal calls
                calls+=1
                if mode=='before':raise ConnectionError('synthetic before commit')
                sid=writer.upload(stage,tags)
                if mode=='after':raise ConnectionError('synthetic after commit')
                return sid
        data=None;sourced=0
        def exact_context(d,when,check):
            @contextmanager
            def held():
                nonlocal sourced
                assert d==doc and data is not None;sourced+=1;check()
                yield data,ctx,tpl,src/p.db.MEDIA
                check()
            return held
        store=m.store
        for ns,name,new in [(e,'CFG',config),(e,'os',SimpleNamespace(getuid=lambda:0,geteuid=lambda:0)),
                      (e,'trusted_file',fixed_fixture_file),(e,'datetime',Clock),(e,'DRILLS',drill),
                      (e,'writer',lambda d:Loss()),(e,'context',exact_context),(e.sys,'argv',['lab-offsite-run']),
                      (m,'policy',lambda:{'recipient_alias':'lab-only','cooldown_seconds':86400}),
                      (m,'host_name',lambda:'lab-only'),(m,'store',lambda _:store(mb,os.getuid())),(m,'RELAY',relay)]:
            st.enter_context(patch.object(ns,name,new))
        def tick(home,at,seq=None):
            nonlocal now,data
            now=at+timedelta(seconds=30)
            data=None if seq is None else synthetic_app(ring,src,sql,at,seq)
            with patch.object(job,'HOME',home),redirect_stdout(io.StringIO()):
                rc=e.main(lambda:None)
            status=job._project_status(fs.read_json(home/'status.json'),now+timedelta(seconds=60))
            # The scheduled transport is deliberately restricted to this loopback sink. Flush the fixture's queue
            # like successive notification ticks (the real hourly worker drains one message per invocation).
            for _ in range(12):
                res=m.tick({},status,wall=int((now+timedelta(seconds=60)).timestamp()))
                assert res in ('accepted','idle'),res
                if res=='idle':return rc,status
            raise AssertionError('synthetic mail queue not empty')
        rc,status=tick(before,start,0)
        assert rc==3 and status['reason']=='unresolved-operation' and len(received)==1 and 'Резервування' in received[0]
        rc,status=tick(before,start+hour)
        assert rc==3 and calls==1 and not writer.inventory() and len(received)==1
        result.update(before_commit_hold=True,before_commit_upload_attempts=1,before_commit_snapshots=0,real_initial_alert_accepted=True)
        # Fresh independent ledger and equivalent stock point, not erasure or repair of the unresolved one.
        # 2h later uses same Sunday window but a distinct, verifiably captured APP point.
        mode='after';at=start+2*hour;rc,st1=tick(after,at,1)
        assert rc==3 and calls==2 and len(writer.inventory())==1
        mode='ok';rc,st2=tick(after,at+hour)
        assert rc==0 and calls==2 and len(writer.inventory())==1 and sourced==2
        ledger=job._state(after,peer.expected);sid,=ledger['points']
        assert ledger['pending'] is None and st2['last_verified_weekly_utc']==r.stamp(at) and sid in ledger['drills']
        assert st2['rto_seconds']>0 and st2['last_restore_utc'] is not None
        rc,st3=tick(after,at+2*hour,2);assert rc==0 and len(writer.inventory())==2
        assert any('Резервування: Відновлено' in s for s in received)
        rc,st4=tick(after,at+52*hour,3);assert rc==0 and st4['last_gap']['missing_slots']==49
        assert len([s for s in received if 'Історія пропусків backup' in s])==2 # distinct 1-slot & 49-slot gaps
        result.update(actual_uploads_after_lost_ack=1,lost_ack_reconciled_without_replay=True,
                      verified_weekly_restore=True,restore_rto_seconds=st2['rto_seconds'],
                      source_operations=sourced,actual_snapshots=len(writer.inventory()),
                      gap_slots=st4['last_gap']['missing_slots'],actual_local_smtp_messages=len(received),
                      scoped_signatures_verified=True)
        with fs.new_file(out) as ev:
            ev.write((json.dumps(result,sort_keys=True,indent=2)+'\n').encode());ev.flush();os.fsync(ev.fileno())

if __name__=='__main__':
    a=ArgumentParser();a.add_argument('--restic',required=True,type=Path);a.add_argument('--evidence',required=True,type=Path)
    opt=a.parse_args();qualify(opt.restic.resolve(),opt.evidence)
