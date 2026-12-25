"""Exercise the stock installed menu class and same run_managed entry, not a demo renderer."""
import asyncio
import io
import threading
import time
import unittest
from contextlib import redirect_stdout
from unittest.mock import Mock, patch

from gfctl.adapters import operator_summary as s, single_host_deploy as stock
from gfctl.adapters.monitor_sources import reading
from gfctl.monitor_signals import utc
from gfctl.tui import single_host_deploy as ui, single_host_ops as ops
from gfctl.tui.review import visible

IDLE={'kind':stock.KIND,'owner':'v2','active':None,'generation':1,'operation_state':'idle'}

def sample(now):
    signals={k:reading(v,now) for k,v in {'cpu_percent':12,'ram_used_percent':48,'disk_free_percent':60,
        'private_health':'ok','gf3_db_health':'ok','https_reachable':'ok','app_container_health':'healthy',
        'nginx_container_state':'running','guard_cycle':'first_scheduled','guard_next_at':utc(now+250),
        'kernel_active':'7.0.0-48-generic','guard_last_completed_at':None,'app_state':'running'}.items()}
    return {'at':now,'host':'unit-01','signals':signals,'current':'2'*40,
            'offsite':{'state':'ok','used_bytes':1<<30,'free_bytes':3<<30,'last_success_utc':utc(now-550),
            'rpo_seconds':550,'last_restore_utc':utc(now-800),'rto_seconds':3,'capacity_bytes':4<<30,
            'snapshots':35,'weekly':4,'history':[{'snapshot':'1'*64,'captured_utc':utc(now-550),'classes':['weekly'],'protected':True}]}}

class Projection(unittest.TestCase):
    def test_subsystem_health_is_not_host_health_and_expiry_removes_last_values(self):
        now=time.time(); d=sample(now);t=s.compact(d,now)
        for word in ('GF3 справний','CPU 12%','RAM 48%','диск / 40%','3.00 GiB','очікує першого запуску','RPO 550 с','RTO 3 с'):
            self.assertIn(word,t)
        del d['signals']['nginx_container_state'];self.assertNotIn('GF3 справний',s.compact(d,now))
        d['signals']['https_reachable']=reading('fail',now);self.assertIn('несправність',s.compact(d,now))
        d['signals']['cpu_percent']=reading(12,now-200);self.assertIn('CPU невідомо',s.compact(d,now))
        expired=s.compact(d,now+66); self.assertNotIn('222222222222',expired);self.assertIn('немає свіжих даних',expired)
        self.assertNotIn('1.00 GiB',expired)

    def test_offsite_projection_rejects_unsanitized_fields(self):
        t='\n'.join(s.site_lines({'state':'SECRET','capacity_bytes':-1,'history':[{'snapshot':'X',
                    'classes':['SECRET']}],'last_success_utc':'SECRET'},True))
        self.assertNotIn('SECRET',t);self.assertIn('невідомо',t)

    def test_release_requires_live_container_and_matching_manifest_twice(self):
        rev='b'*40; a=(rev,'p',1,22)
        for result,after,want in [(f'true|{rev}\n',a,rev),(f'false|{rev}\n',a,None),('true|'+'a'*40+'\n',a,None),
                                  (f'true|{rev}\n',(rev,'q',2,33),None)]:
            with patch.object(s,'_active',side_effect=[a,after]),patch.object(s.system,'run',return_value=result):
                self.assertEqual(s.current_release(),want)

    def test_storage_offsite_read_does_not_open_network_scan_or_clean(self):
        ctrl=Mock();ctrl.load.return_value=IDLE; managed=Mock(); out=io.StringIO()
        with patch('builtins.input',return_value='O'),patch.object(s,'offsite_status',return_value=sample(time.time())['offsite']),redirect_stdout(out):
            self.assertEqual(0,ops._storage_dialog(ctrl,managed))
        self.assertIn('захищених weekly: 4',out.getvalue());self.assertIn('· weekly · захищено',out.getvalue());self.assertEqual([],managed.mock_calls)

    def test_real_entry_preserves_admission_and_wires_reader_not_fixture(self):
        called=[]
        with patch('gfctl.tui._require_plain_terminal'),patch.object(stock,'status',return_value=IDLE),\
              patch.object(ui.ManagedConsole,'run',lambda obj:called.append(obj)):
            admit=Mock(); self.assertEqual(ui.run_managed(admit),0);admit.assert_called_once()
        self.assertIs(called[0].summary_read,s.snapshot)

class WiredRender(unittest.IsolatedAsyncioTestCase):
    async def test_real_menu_keys_read_no_changes_and_unknown(self):
        for size in ((80,24),(120,36)):
            read=Mock(side_effect=lambda:sample(time.time()));admit=Mock();app=ui.ManagedConsole(IDLE,admit,summary_read=read)
            with patch.object(stock,'plan',return_value=None) as plan,patch.object(stock,'apply') as apply:
                async with app.run_test(size=size) as pilot:
                    for i in range(50):
                        if app.summary is not None:break
                        await pilot.pause(.02)
                    home=visible(app)
                    for x in ('GF3 Control','12%','[11] Deploy PROD2','[M] Моніторинг'):self.assertIn(x,home)
                    self.assertLessEqual(max(map(len,home.splitlines())),size[0]);self.assertEqual(read.call_count,1)
                    await pilot.press('m','5');self.assertIn('7.0.0-48-generic',visible(app))
                    await pilot.press('4');self.assertIn('3.00 GiB',visible(app));await pilot.press('3');self.assertIn('помилка',visible(app))
                    await pilot.press('escape');await pilot.press('1','1');await pilot.pause(.05)
                    plan.assert_called_once();apply.assert_not_called();self.assertIn('Деплой не розпочато',visible(app))
                    read.side_effect=OSError('secret');app._refresh_summary()
                    for i in range(60):
                        if app.summary is None:break
                        await pilot.pause(.02)
                    self.assertNotIn('222222222222',visible(app));self.assertNotIn('secret',visible(app))
    async def test_slow_reader_does_not_block_keys_or_start_duplicate_probe_or_apply(self):
        wait=threading.Event();read=Mock(side_effect=lambda:wait.wait(3) and sample(time.time()));app=ui.ManagedConsole(IDLE,lambda:None,summary_read=read)
        try:
            async with app.run_test(size=(80,24)) as pilot:
                app._refresh_summary();await pilot.press('m');self.assertIsInstance(app.screen,ui.MonitorPanel)
                self.assertIn('Немає свіжого',visible(app));self.assertEqual(1,read.call_count)
                wait.set();await pilot.pause(.04);await pilot.press('escape')
        finally:wait.set()
