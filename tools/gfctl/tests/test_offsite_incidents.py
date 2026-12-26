"""A3. Exact worker through first failures, return of service, UTC calendar and durable mail state.
The fake is only the transport/fault boundary; source, SQLite/GIF sealing, weekly restore/hash
verification, worker locks, on-disk receipts and installed projection code all run normally.
"""
from contextlib import contextmanager, ExitStack, redirect_stdout
from datetime import datetime, timedelta, timezone
from email import policy as email_policy
from email.parser import BytesParser
import io
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from gfctl.adapters import offsite_enrolled as enrolled, offsite_point as p, operator_mail as mail
from gfctl.adapters import operator_summary as summary, single_host_offsite as job
from gfctl.core import backup_fs as fs, single_host_retention as r
from gfctl.core.dr_lab import fixture, HISTORY
from gfctl.core.lab import atomic_json
from lab.qualify_single_host_offsite import synthetic_app

T=datetime(2026,12,20,3,tzinfo=timezone.utc) # Sunday, normal weekly slot
H=timedelta(hours=1)
RID='a'*64
CFG={'recipient_alias':'fixture','cooldown_seconds':86400}

class TestTransport:
    def __init__(self,root):self.root=root;self.raw=[];self.calls=0;self.mode=''
    def identity(self):return RID
    def inventory(self):return list(self.raw)
    def capacity(self):return (0,10**9,10**9)
    def upload(self,stage,tags):
        self.calls+=1
        if self.mode=='before':raise ConnectionError('controlled loss before remote commit')
        sid=r.digest((str(self.calls)+p.hashpoint(stage)).encode())
        shutil.copytree(stage,self.root/sid)
        self.raw.append({'id':sid,'hostname':'gfctl-one-host','tags':list(tags)})
        if self.mode=='after':raise ConnectionError('controlled lost response, remote committed')
        return 'b'*64 if self.mode=='wrong-id' else sid
    def descriptor(self,sid):return (self.root/sid/p.DESC).read_bytes()
    def restore(self,sid,target):shutil.copytree(self.root/sid,target,dirs_exist_ok=True)
    def check(self):pass # data hashes, SQLite/FK and manifest verification run in actual restore_locked()


class Incidents(unittest.TestCase):
    def setUp(self):
        stack=ExitStack();self.addCleanup(stack.close)
        root=Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.home=fs.mkdir(root,'state');self.src=fs.mkdir(root,'source');self.dest=fs.mkdir(root,'drill')
        self.repo=TestTransport(fs.mkdir(root,'repo'));self.ring=fs.mkdir(self.src,'backups')
        self.sql=stack.enter_context(fixture(self.src));self.i=0
        self.templates={k:(k+'\n').encode() for k in p.CONFIG}
        self.ctx=dict(release='f'*40,app_oci_digest='sha256:'+'1'*64,nginx_oci_digest='sha256:'+'2'*64,
            ef_ids_sha256=r.digest(r.canonical([x[0] for x in HISTORY])),
            approved_templates={k:r.digest(v) for k,v in self.templates.items()})
        self.mailroot=fs.mkdir(root,'mail')
    def source(self,t):
        self.i+=1;src=synthetic_app(self.ring,self.src,self.sql,t,self.i)
        @contextmanager
        def view():yield src,self.ctx,self.templates,self.src/p.db.MEDIA
        return view
    def run_at(self,t,*,readback=False,**options):
        def forbidden():raise AssertionError('attempted to materialize/replay previously pending upload')
        return job.tick(self.home,self.repo,r.DEFAULT,forbidden if readback else self.source(t),self.dest,
                        t+timedelta(seconds=30),**options)
    def status(self,t):return job._project_status(fs.read_json(self.home/'status.json'),t+timedelta(seconds=32))
    def checks(self,t):return mail.checks({},self.status(t),int((t+timedelta(seconds=32)).timestamp()))
    def notify(self,t,out):
        store=mail.store
        with patch.object(mail,'policy',return_value=CFG),patch.object(mail,'host_name',return_value='backup-lab'),\
             patch.object(mail,'store',lambda _:store(self.mailroot,os.getuid())),patch.object(mail,'drain',return_value='idle'):
            self.assertEqual('idle',mail.tick({},out,wall=int(t.timestamp())))
        return fs.read_json(self.mailroot/'outbox.json')

    def test_initial_uncommitted_upload_stays_held_alerts_without_success_and_does_not_replay(self):
        self.repo.mode='before'
        for delta in (0,1,25):
            t=T+delta*H
            with self.assertRaises((ConnectionError,ValueError)):self.run_at(t,readback=delta!=0)
            out=self.status(t);ledger=job._state(self.home,RID)
            self.assertEqual((len(ledger['points']),self.repo.calls,len(self.repo.raw)),(0,1,0))
            self.assertEqual(out['reason'],'unresolved-operation')
            self.assertEqual(out['pending_upload'],{'captured_utc':r.stamp(T),'manifest':ledger['pending']['manifest']})
            self.assertIsNone(out['last_success_utc'])
            self.assertIs(self.checks(t)['backup'],True)
            doc=self.notify(t+timedelta(seconds=40),out)
        self.assertIn('backup',doc['active']);self.assertEqual([(i['event']['topic'],i['event']['state'])
            for i in doc['queue']],[('backup','alert')])

    def test_response_lost_after_commit_readback_exactly_once_and_recovers(self):
        self.repo.mode='after'
        with self.assertRaises(ConnectionError):self.run_at(T)
        first=self.status(T);self.notify(T+timedelta(seconds=40),first)
        self.repo.mode='';sid,out=self.run_at(T+H,readback=True)
        self.assertEqual((self.repo.calls,len(self.repo.raw),sid),(1,1,self.repo.raw[0]['id']))
        self.assertIsNone(job._state(self.home,RID)['pending']);self.assertIsNone(out['pending_upload'])
        self.assertEqual(out['last_verified_weekly_utc'],r.stamp(T));self.assertIsNotNone(out['last_restore_utc'])
        # Recovery is based on actually newer captured data, not merely a later readback timestamp.
        _,ok=self.run_at(T+2*H); self.assertEqual('ok',ok['state'])
        self.notify(T+2*H+timedelta(seconds=40),ok)
        doc=self.notify(T+2*H+timedelta(seconds=41),ok)
        self.assertEqual([x['event']['state'] for x in doc['queue'] if x['event']['topic']=='backup'],['alert','recovery'])
        self.assertNotIn('backup',doc['active'])

    def test_different_returned_id_is_sticky_and_cannot_clear_on_next_tick(self):
        self.repo.mode='wrong-id'
        for i in (0,1):
            with self.assertRaisesRegex(ValueError,'conflicting upload receipt'):self.run_at(T+i*H,readback=i==1)
            self.assertEqual(job._state(self.home,RID)['pending']['reported'],'b'*64)
            self.assertEqual(len(job._state(self.home,RID)['points']),0)
        self.assertEqual(self.repo.calls,1)

    def test_ambiguous_match_or_missing_prior_admitted_point_holds_before_acceptance(self):
        self.run_at(T);self.repo.mode='after'
        with self.assertRaises(ConnectionError):self.run_at(T+H)
        first,second=self.repo.raw[:]
        for rows,reason in (([first,second,second|{'id':'c'*64}],'ambiguous'),([second],'missing')):
            self.repo.raw=rows
            with self.assertRaisesRegex(ValueError,reason):self.run_at(T+2*H,readback=True)
            self.assertEqual((len(job._state(self.home,RID)['points']),self.repo.calls),(1,2))
    def test_preexisting_published_point_never_admitted_again_or_unverified_descriptor_bound(self):
        self.repo.mode='after'
        with self.assertRaises(ConnectionError):self.run_at(T)
        d=job._state(self.home,RID);d['pending']['captured_utc']=r.stamp(T+H);job._save(self.home,d)
        with self.assertRaisesRegex(ValueError,'remote capture'):self.run_at(T+2*H,readback=True)

    def test_gap_captured_even_on_success_durable_dedup_and_mail_contents(self):
        self.run_at(T);end=T+50*H;_,ok=self.run_at(end)
        self.assertEqual(ok['missed_hours'],0);self.assertEqual(ok['last_gap'],
            dict(after_utc=r.stamp(T),resumed_utc=r.stamp(end),missing_slots=49))
        t=end+timedelta(seconds=40);doc=self.notify(t,ok)
        e,=[i['event'] for i in doc['queue'] if i['event']['topic']=='gap']
        body=BytesParser(policy=email_policy.default).parsebytes(mail.render(e,'fixture')).get_content()
        self.assertIn('49',body);self.assertIn('2026-12-20',body)
        self.assertIn('Останній пропуск','\n'.join(summary.site_lines(ok,True)))
        # Retention/mail state can outlive a short recent-ID ring; a restarted process must not resend.
        doc['queue']=[];doc['recent']=[];atomic_json(self.mailroot/'outbox.json',doc)
        self.assertFalse(self.notify(t+timedelta(seconds=1),ok)['queue'])
        _,next_hour=self.run_at(end+H);self.assertEqual(next_hour['last_gap'],ok['last_gap'])
        self.assertFalse(self.notify(t+H,next_hour)['queue'])
        _,again=self.run_at(end+4*H)
        self.assertEqual(again['last_gap']['missing_slots'],2)
        self.assertEqual(len(self.notify(t+4*H,again)['queue']),1)

    def test_missing_week_not_green_or_masked_by_fresh_hourly_nightly_and_nonweekly_restore(self):
        self.run_at(T);mon=T+timedelta(days=29);sid,ok=self.run_at(mon)
        self.assertEqual(ok['rpo_seconds']//60,0)
        self.assertEqual(ok['state'],'warning');self.assertEqual(ok['reason'],'weekly-verification-overdue')
        self.assertTrue(self.checks(mon)['weekly'])
        d=job._state(self.home,RID)
        job.restore_locked(self.home,d,self.repo,sid,self.dest,mon+timedelta(seconds=60))
        _,again=self.run_at(mon+H);self.assertEqual(again['last_verified_weekly_utc'],r.stamp(T))
        self.assertTrue(self.checks(mon+H)['weekly'])
        now=mon+H+timedelta(seconds=40)
        self.assertIn('weekly',self.notify(now,again)['active'])
        # Valid signed schedule change alone cannot clear the earlier incident; its weekly proof is still old.
        unearned=again|{'weekly_deadline_utc':r.stamp(mon+2*H)}
        self.assertIn('weekly',self.notify(now+timedelta(seconds=1),unearned)['active'])
        sun=mon+timedelta(days=6);_,fresh=self.run_at(sun);self.assertIs(self.checks(sun)['weekly'],False)
        self.assertNotIn('weekly',self.notify(sun+timedelta(seconds=40),fresh)['active'])

    def test_first_weekly_not_due_at_enrollment_waits_until_qualified_window(self):
        mon=T+timedelta(days=1);self.run_at(mon)
        self.assertIsNone(self.checks(mon)['weekly'])
        due=T+timedelta(days=7,hours=1)
        self.assertEqual(job._state(self.home,RID)['first_hourly_utc'],r.stamp(mon))
        _,out=self.run_at(due+timedelta(days=1))  # skipped all Sunday opportunities
        self.assertIsNone(out['last_verified_weekly_utc']);self.assertTrue(self.checks(due+timedelta(days=1))['weekly'])

    def test_expiry_warns_before_cutoff_holds_without_remote_access_and_clears_after_revalidation(self):
        original=T-timedelta(days=28)
        ex=enrolled.enrollment_deadline({'boundary_observed_utc':r.stamp(original)})
        _,out=self.run_at(T,enrollment_expires_utc=r.stamp(ex))
        self.assertEqual(out['reason'],'enrollment-renewal-due');self.assertTrue(self.checks(T)['enrollment'])
        with patch.object(self.repo,'identity',side_effect=AssertionError('access after expiry')),\
             self.assertRaisesRegex(ValueError,'enrollment expired'):
            self.run_at(ex,enrollment_expires_utc=r.stamp(ex))
        self.assertTrue(self.checks(ex)['enrollment']);self.assertTrue(self.checks(ex)['backup'])
        later=ex+H;self.run_at(later,enrollment_expires_utc=r.stamp(later+timedelta(days=30)))
        self.assertIs(self.checks(later)['enrollment'],False)

    def test_old_ledger_sparse_history_never_fabricates_missed_slots_old_mail_not_lost(self):
        self.run_at(T);self.run_at(T+50*H)
        ledger=job._state(self.home,RID);self.assertEqual(49,ledger.pop('last_gap')['missing_slots'])
        ledger.pop('first_hourly_utc');ledger['version']=1;atomic_json(self.home/'ledger.json',ledger)
        self.assertIsNone(job._state(self.home,RID)['last_gap'])
        _,out=self.run_at(T+51*H);self.assertIsNone(out['last_gap'])
        old=mail.new_state();old.pop('last_gap_end');old['format']=1
        mail.put(old,mail.event('backup-lab','backup','alert',int(T.timestamp()),1))
        old['queue'][0]['phase']='ambiguous';atomic_json(self.mailroot/'outbox.json',old)
        self.assertEqual(self.notify(T+51*H+timedelta(seconds=40),out)['queue'][0]['phase'],'ambiguous')

    def test_invalid_fresh_projection_not_accepted_and_stale_evidence_no_recovery(self):
        # Older status projects new fields as unknown. Do not clear existing incidents from stale input.
        old=job.unknown()
        for k in ('last_gap','last_verified_weekly_utc','last_weekly_restore_utc','weekly_deadline_utc','enrollment_expires_utc','pending_upload'):old.pop(k)
        self.assertIsNone(job._project_status(old,T)['last_gap'])
        for val in (dict(after_utc=r.stamp(T),resumed_utc=r.stamp(T+2*H),missing_slots=True),
                    dict(after_utc=r.stamp(T),resumed_utc=r.stamp(T+2*H),missing_slots=2)):
            with self.assertRaises(ValueError):job._project_status(job.unknown()|{'last_gap':val},T+3*H)
        self.assertTrue(all(v is None for v in mail.checks({},job.unknown(),int(T.timestamp())).values()))

    def test_prior_enrollment_missing_tick_alert_is_absent_confirmation_not_remote_outage(self):
        _,out=self.run_at(T);later=T+3*H
        stale=job._project_status(out,later);self.assertEqual(stale['reason'],'stale-observation')
        signals=mail.checks({},stale,int(later.timestamp()))
        self.assertTrue(signals['missed']);self.assertIsNone(signals['backup'])
        blank=job._project_status(job.unknown(),later)
        self.assertIsNone(mail.checks({},blank,int(later.timestamp()))['missed'])

    def test_stale_projection_cannot_clear_enrollment_or_weekly_incident(self):
        for delta in (4201,4500,7199):
            old=T-timedelta(seconds=60);now=T+timedelta(seconds=delta)
            late=job.unknown()|{'state':'ok','reason':None,'observed_utc':r.stamp(T),'last_success_utc':r.stamp(T),
                'last_weekly_restore_utc':r.stamp(T),'last_verified_weekly_utc':r.stamp(T),
                'weekly_deadline_utc':r.stamp(T+timedelta(days=7)),'enrollment_expires_utc':r.stamp(T+timedelta(days=25))}
            stale=job._project_status(late,now);self.assertEqual(stale['reason'],'stale-observation')
            d=mail.new_state();d.update(host='backup-lab',active={k:int(old.timestamp()) for k in ('weekly','enrollment')})
            atomic_json(self.mailroot/'outbox.json',d)
            after=self.notify(now,stale)
            self.assertEqual(after['active'],d['active']);self.assertFalse(after['queue'])

    def test_full_queue_can_drain_with_new_hold_and_gap_and_never_resubmits_ambiguous(self):
        real_store,real_drain=mail.store,mail.drain;base=int(T.timestamp());d=mail.new_state()
        for i in range(mail.MAX_PENDING):
            req=f'{i+1:032x}';mail.put(d,mail.event('backup-lab','deploy','completed',base-i-1,req,request=req))
        d['queue'][0]['phase']='ambiguous';d['queue'][1]['phase']='sending'
        untouched=d['queue'][:2];atomic_json(self.mailroot/'outbox.json',d)
        calls=[]
        def attempt(alias,body):
            msg=BytesParser(policy=email_policy.default).parsebytes(body)
            calls.append(str(msg['Message-ID']));return 'deferred' if len(calls)==1 else 'accepted'
        with patch.object(mail,'policy',return_value=CFG),patch.object(mail,'host_name',return_value='backup-lab'),\
            patch.object(mail,'store',lambda _:real_store(self.mailroot,os.getuid())),\
            patch.object(mail,'drain',lambda doc,save,alias,wall:real_drain(doc,save,alias,wall,attempt)):
            for idx,want in enumerate(('deferred','accepted','accepted')):
                now=T+idx*H;wall=int(now.timestamp())
                off=job.unknown()|{'state':'hold','reason':'unresolved-operation','observed_utc':r.stamp(now),
                    'last_gap':{'after_utc':r.stamp(T-3*H),'resumed_utc':r.stamp(T),'missing_slots':2}}
                self.assertEqual(mail.tick({},off,wall=wall),want);self.assertEqual(len(calls),idx+1)
                doc=fs.read_json(self.mailroot/'outbox.json');self.assertEqual(doc['queue'][:2],untouched)
                if idx==0:
                    self.assertNotIn('backup',doc['active']);self.assertIsNone(doc['last_gap_end'])
        self.assertEqual(sum(q['event']['topic']=='backup' for q in doc['queue']),1)
        self.assertEqual(sum(q['event']['topic']=='gap' for q in doc['queue']),1)
        self.assertEqual(len(doc['queue']),mail.MAX_PENDING)
        self.assertEqual(doc['last_gap_end'],base);self.assertIn('backup',doc['active'])
        self.assertTrue(all(f"<{q['event']['id']}@gfctl.local>" not in calls for q in untouched))

    def test_expiry_crossing_intent_fsync_refuses_before_first_remote_dispatch(self):
        clock=[10.];orig=job._save
        def delayed(home,doc):
            orig(home,doc)
            if doc['pending'] is not None:clock[0]=12.
        from types import SimpleNamespace
        with patch.object(job,'_save',delayed),patch.object(job,'time',SimpleNamespace(monotonic=lambda:clock[0])),\
             self.assertRaisesRegex(ValueError,'enrollment expired'):
            self.run_at(T,enrollment_expires_utc=r.stamp(T+timedelta(seconds=31)))
        self.assertEqual((self.repo.calls,self.repo.inventory()),(0,[]))
        # This invocation actually knows it never called upload. Not a general 'clear pending' operation.
        self.assertIsNone(job._state(self.home,RID)['pending'])

    def test_enrolled_writer_refuses_expired_lease_after_tempfile_and_before_process_launch(self):
        from gfctl.adapters import offsite_restic as tr
        from types import SimpleNamespace
        # The fixed argv & process path run; fixture credentials and binary root-ownership facts only.
        # trap subprocess.run as a final independent assertion that no command or remote connection starts.
        class FixtureRooted(type(Path())):
            def lstat(self):return SimpleNamespace(st_uid=0,st_mode=super().lstat().st_mode)
        exe=FixtureRooted('/usr/bin/true');cfg=fs.mkdir(self.home,'fixture-config')
        for k in ('cache','temp'):fs.mkdir(self.home,k)
        d={'account':'u000000-sub1','hostname':'u000000.your-storagebox.de','repository':RID,
           'boundary_observed_utc':'2010-01-01T00:00:00Z'}
        fp=fs.private
        def private(path,directory=False):
            if path in (cfg/'writer.key',cfg/'repository.pass'):
                return SimpleNamespace(stat=lambda:SimpleNamespace(st_uid=0))
            return fp(path,directory)
        with patch.object(enrolled,'CFG',cfg),patch.object(enrolled,'DRILLS',self.dest),patch.object(job,'HOME',self.home),patch.object(enrolled,'BIN',exe),\
             patch.object(enrolled,'platform_pin',return_value=(None,fs.digest_file(exe)[1],None)),\
             patch.object(fs,'private',private),patch.object(tr.subprocess,'run') as actual:
            writer=enrolled.writer(d)
            with self.assertRaises(tr.EnrollmentExpiredBeforeUpload):
                writer.upload(self.src,['fixture'])
            actual.assert_not_called()

    def test_a_week_verified_under_previous_window_satisfies_current_iso_week(self):
        early=T-2*H;d={'captured_utc':r.stamp(early),'classes':['hourly','nightly','weekly']}
        self.assertNotIn('weekly',r.classes_at(r.stamp(T+H),r.DEFAULT,completed=(d,)))
        self.assertEqual(job._weekly_deadline(r.stamp(early),r.DEFAULT,True),r.stamp(T+timedelta(days=7,hours=1)))

    def test_production_worker_propagates_only_verified_expiration_no_new_enrollment_on_its_own(self):
        d={'policy':r.DEFAULT,'boundary_observed_utc':r.stamp(T)}
        with patch.object(enrolled,'writer',return_value=self.repo),patch.object(enrolled,'enrollment',return_value=d),\
             patch.object(enrolled,'context',return_value='fixed-stock-context'),patch.object(job,'tick') as tick,\
             patch.object(enrolled.sys,'argv',['offsite']),redirect_stdout(io.StringIO()):
            self.assertEqual(enrolled.main(lambda:None),0)
            self.assertEqual(tick.call_args.kwargs,{'enrollment_expires_utc':r.stamp(T+timedelta(days=30))})
