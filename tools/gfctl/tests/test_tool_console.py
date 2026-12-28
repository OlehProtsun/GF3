"""Exercise the privileged APP intent boundary using synthetic release/receipt evidence."""
from contextlib import redirect_stdout, redirect_stderr
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import Mock, patch

from rich.console import Console
from gfctl.adapters import operator_mail
from gfctl.core.lab import Blocked
from gfctl.monitor_signals import utc


spec = importlib.util.spec_from_file_location(
    "tool_console", Path(__file__).resolve().parents[1] / "tool-core" / "console.py"
)
console = importlib.util.module_from_spec(spec)
with patch.object(sys, 'path', [str(Path(spec.origin).parent), *sys.path]):
    spec.loader.exec_module(console)
stock = console.stock
daily = console.daily

REQUEST = "b" * 32
TARGET = "a" * 40
BOOT = "11111111-2222-3333-4444-555555555555"
OWNER = {
    "kind": stock.KIND, "owner": "v2", "generation": 1,
    "active": None, "operation_state": "idle",
}


def review():
    issued = int(time.time())
    plan = {
        "kind": stock.KIND + "-plan", "request": REQUEST, "action": "deploy",
        "owner": "v2", "target": TARGET, "generation": 1, "boot": BOOT,
        "review": "a" * 64, "ledger_sha256": "b" * 64, "workload_sha256": "c" * 64,
        "issued": issued, "expires": issued + 300, "ci": {"run": 71, "attempt": 2},
    }
    body = stock.canonical(plan)
    native = stock.Review(body, hashlib.sha256(body).hexdigest())
    details = {
        "release": {"ci_run_id": 71, "ci_attempt": 2, "platform_digest": "sha256:" + "d" * 64},
        "before": "e" * 40, "pending": ["20260101000000_SyntheticMigration"],
    }
    return daily.DailyReview(native, stock.canonical(details))


class TrustedDispatch(unittest.TestCase):
    def test_tool_summary_counts_only_accepted_pairs(self):
        rows = [dict(action="update", outcome="accepted"),
                dict(action="update", outcome="restored"),
                dict(action="rollback", outcome="accepted"),
                dict(action="update", outcome="interrupted-before-switch")]
        self.assertEqual(console.tool_summary(rows), "Успішні переходи TOOL · 2 · з них повернень 1")
        self.assertIn("· 0 ·", console.tool_summary([]))

    def setUp(self):
        self.admit = Mock()
        self.output = self.enterContext(redirect_stdout(io.StringIO()))
        self.enterContext(redirect_stderr(self.output))
        self.enterContext(patch.object(stock, "root_terminal"))
        self.status = self.enterContext(patch.object(stock, "status", return_value=OWNER))
        self.notice = self.enterContext(patch.object(operator_mail, "deploy"))
        self.enterContext(patch.object(console.secrets, "token_hex", return_value=REQUEST))
        self.enterContext(patch.object(daily, "enabled", return_value=True))
        self.review = review()
        self.plan = self.enterContext(patch.object(daily, "plan", return_value=self.review))
        self.apply = self.enterContext(patch.object(daily, "apply", return_value="release-completed"))
        self.native_apply = self.enterContext(patch.object(stock, "apply"))
        self.readback = self.enterContext(patch.object(stock, "readback"))
        self.confirm = self.enterContext(patch.object(console, "_confirm", return_value="y"))
        self.enterContext(patch.object(console,'_storage_home',return_value='i'))
        self.enterContext(patch.object(console,'_action_home',return_value=True))

    def dispatch(self, intent="deploy"):
        return console.dispatch(intent, self.admit, 1)

    def test_one_confirmation_for_exact_daily_review(self):
        self.assertEqual(self.dispatch(), 0)
        self.plan.assert_called_once_with(REQUEST)
        self.confirm.assert_called_once()
        self.apply.assert_called_once_with(self.review)
        self.native_apply.assert_not_called()
        self.assertIn(TARGET, self.output.getvalue())
        self.assertIn("20260101000000_SyntheticMigration", self.output.getvalue())
        self.assertIn("release-completed", self.output.getvalue())
        self.assertIn("02  БАЗА ДАНИХ І ЗАХИСТ", self.output.getvalue())
        self.assertIn("HTTPS і SignalR", self.output.getvalue())
        self.assertIn("Це єдине підтвердження", self.output.getvalue())
        self.confirm.assert_called_once_with("Введіть Y для встановлення або Enter для скасування: ")

    def test_legacy_route_leaves_consent_with_the_native_preparer(self):
        self.native_apply.return_value = "release-completed"
        with patch.object(daily, "enabled", return_value=False), \
                patch.object(stock, "plan", return_value=self.review.native), \
                patch.object(console, "_flush_input") as flush:
            self.assertEqual(self.dispatch(), 0)
        self.confirm.assert_not_called()
        self.apply.assert_not_called()
        flush.assert_called_once()
        self.native_apply.assert_called_once_with(self.review.native, TARGET)

    def test_cancel_does_not_apply(self):
        for token in ("", "n", "\x1b", "y yes"):
            with self.subTest(token=token):
                self.confirm.return_value = token
                self.assertEqual(self.dispatch(), 1)
        self.apply.assert_not_called()
        self.notice.assert_not_called()

    def test_owner_generation_rechecked_after_fresh_confirmation(self):
        self.status.side_effect = [OWNER, OWNER, {**OWNER, "generation": 2}]
        self.assertEqual(self.dispatch(), 3)
        self.confirm.assert_called_once()
        self.apply.assert_not_called()

    def test_hold_safe_and_no_fallback_to_legacy(self):
        self.plan.side_effect = daily.DailyHold("release")
        self.assertEqual(self.dispatch(), 3)
        self.confirm.assert_not_called()
        self.apply.assert_not_called()
        self.native_apply.assert_not_called()

    def test_exception_after_apply_uses_receipt_without_retry(self):
        self.apply.side_effect = OSError("private runtime command")
        self.readback.return_value = "live-intent"
        self.assertEqual(self.dispatch(), 3)
        self.apply.assert_called_once_with(self.review)
        self.readback.assert_called_once_with(self.review.native)
        self.assertIn(REQUEST, self.output.getvalue())
        self.assertNotIn("private runtime command", self.output.getvalue())

    def test_receipt_intent_only_reads_named_request(self):
        self.confirm.return_value = REQUEST
        receipt = stock.DeployReceipt(REQUEST, TARGET, 1, BOOT, 1, "e" * 64, "release-completed")
        with patch.object(stock, "inspect_receipt", return_value=receipt) as inspect:
            self.assertEqual(self.dispatch("deploy-receipt"), 0)
            inspect.assert_called_once_with(REQUEST)
        self.plan.assert_not_called()
        self.apply.assert_not_called()
        self.assertIn(REQUEST, self.output.getvalue())

    def test_backup_cannot_write_after_operator_withdrawal(self):
        backend = console.ops.backup
        self.confirm.return_value = "BACKUP"
        self.admit.side_effect = [None, Blocked("owner withdrawn")]
        proposal = {"plan": {"request": REQUEST}, "identity": {"release": TARGET}}
        with patch.object(backend, "open_controller"), patch.object(backend, "plan", return_value=proposal), \
                patch.object(backend, "apply") as write:
            self.assertEqual(self.dispatch("backup"), 3)
            write.assert_not_called()

    def test_native_route_not_entered_when_card_lease_is_superseded(self):
        for intent in ('backup','backup-status','app-rollback','app-rollback-status','storage'):
            with self.subTest(intent=intent):
                self.status.side_effect=[OWNER,{**OWNER,'generation':2}]
                self.admit.side_effect=None
                native=Mock()
                with patch.dict(console.DIALOGS,{intent:native}):
                    self.assertEqual(self.dispatch(intent),3)
                native.assert_not_called()

    def test_stale_writes_hidden_while_receipts_available(self):
        self.status.return_value = {**OWNER, "active": REQUEST, "operation_state": "running-or-unresolved"}
        with patch.object(console, "_observe", return_value=None):
            card = console.snapshot()
        self.assertNotIn("deploy", card["allowed"])
        self.assertIn("deploy-receipt", card["allowed"])
        self.assertIn("storage", card["allowed"])
        self.assertEqual(card["active"], REQUEST)
        with self.assertRaises(Blocked):
            self.dispatch()
        self.plan.assert_not_called()

    def test_native_dialog_dispatch_keeps_exact_handler_and_confirmation(self):
        self.confirm.return_value = "SYNTHETIC"
        for intent in console.DIALOGS:
            with self.subTest(intent=intent):
                def handler(*, admit, confirm):
                    admit()
                    self.assertEqual(confirm("Existing exact prompt: "), "SYNTHETIC")
                    return 17
                native = Mock(side_effect=handler)
                with patch.dict(console.DIALOGS, {intent: native}):
                    self.assertEqual(self.dispatch(intent), 17)
                native.assert_called_once()
        self.plan.assert_not_called()
        self.apply.assert_not_called()
        self.assertEqual(self.confirm.call_count, len(console.DIALOGS))

    def test_lifecycle_actions_and_back_keep_native_routes(self):
        with patch.object(console.lifecycle, 'run_review', return_value=19) as native, \
             patch.object(console.lifecycle, 'run_receipt', return_value=18) as receipt:
            for key, action in [('1','app-start'),('2','app-stop'),('3','app-restart')]:
                self.confirm.return_value = key
                self.assertEqual(self.dispatch('lifecycle'),19)
                native.assert_called_with(action,1,self.admit,confirm=console.action_confirm)
            self.confirm.return_value = 'i'
            self.assertEqual(self.dispatch('lifecycle'),18)
            receipt.assert_called_once_with(1,self.admit,None)
            self.confirm.return_value = ''
            self.assertEqual(self.dispatch('lifecycle'),1)
            self.assertEqual(native.call_count,3)

    def test_snapshot_uses_existing_observation_timestamp_and_fresh_byte_units(self):
        now = time.time()
        def rec(value): return {'value': value, 'observed_at': utc(now)}
        view = {'at': now, 'host':'gf-lab-01', 'current': TARGET, 'offsite':{}, 'signals': {
            'ram_total_bytes':rec(4*2**30), 'ram_available_bytes':rec(3*2**30),
            'ram_used_percent':rec(25), 'disk_available_bytes':rec(40*2**30), 'disk_free_percent':rec(50)}}
        with patch.object(console,'_observe',return_value=view):
            card = console.snapshot()
        self.assertEqual(card['observed_at'],utc(now))
        self.assertEqual((card['ram_used'],card['ram_total'],card['disk_free']), ('1.00 GiB','4.00 GiB','40.00 GiB'))
        del view['signals']['ram_available_bytes']
        with patch.object(console,'_observe',return_value=view):
            card = console.snapshot()
        self.assertEqual(card['ram_used'],console.summary.UNKNOWN)


class MonitorPresentation(unittest.IsolatedAsyncioTestCase):
    async def test_real_monitor_menu_navigation_and_stale_observation(self):
        now = time.time()
        def rec(v): return {'value': v,'observed_at':utc(now)}
        view = {'at':now,'signals':{'cpu_percent':rec(12),'gf3_db_health':rec('ok'),
                'guard_cycle':rec('unverified'),'guard_last_completed_at':rec(utc(now-240)),
                'auto_backup_count':rec(3),'kernel_active':rec('7.0.0-48-generic')},'offsite':{}}
        app=console._Monitor(Mock())
        with patch.object(console,'_observe',return_value=view), \
             patch.object(operator_mail,'status',return_value={'state':'unknown'}):
            async with app.run_test(size=(80,24)) as pilot:
                await pilot.pause(.2)
                for key,expected in [('1','12 %'),('2','Справно (ok)'),('3','Не підтверджено (unverified)'),
                                     ('4','Кількість'),('5','7.0.0-48-generic'),('6','Пошта: невідомо')]:
                    await pilot.press(key); await pilot.pause()
                    self.assertEqual(app.screen.tab,int(key)-1)
                    sink=io.StringIO(); printer=Console(file=sink,width=80,force_terminal=False)
                    printer.print(app.screen.query_one('#summary-details').content)
                    self.assertIn(expected,sink.getvalue())
                    if key=='4': self.assertIn('ОКРЕМИЙ ЗВІТ BX11 v2',sink.getvalue())
                for w,h in ((80,24),(40,24),(116,32)):
                    await pilot.resize_terminal(w,h);await pilot.pause()
                    logs=app.screen.query_one('#monitor-tab-7')
                    self.assertLessEqual(logs.region.right,w);self.assertLessEqual(logs.region.bottom,h)
                    self.assertIn('GF3 Logs',logs.label.plain)
                    frame='\n'.join(line.text for line in app.screen._compositor.render_strips())
                    self.assertIn('GF3 Logs',frame);self.assertIn('Nginx Logs',frame)
                    await pilot.click('#monitor-tab-1');self.assertEqual(app.screen.tab,0)
                    await pilot.click('#monitor-tab-6');self.assertEqual(app.screen.tab,5)
                await pilot.resize_terminal(40,24)
                app.show_data({'at':now-1000,'signals':{},'offsite':{}})
                sink=io.StringIO(); Console(file=sink,width=40,force_terminal=False).print(app.screen.query_one('#summary-details').content)
                self.assertIn('Немає свіжого спостереження',sink.getvalue())
                await pilot.press('escape')

    async def test_real_runtime_log_tabs_are_explicit_and_never_auto_refresh(self):
        logs=console.runtime_logs
        app=console._Monitor(Mock(return_value=OWNER))
        row=logs.LogLine('2026-12-28T10:00:00Z','stdout','Synthetic diagnostic')
        result=logs.LogView('ok',(row,),observed_at='2026-12-28T10:00:01Z')
        with patch.object(console,'_observe',return_value=None),patch.object(logs,'capture',return_value=result) as capture:
            async with app.run_test(size=(80,24)) as pilot:
                await pilot.pause(.2);capture.assert_not_called()
                await pilot.press('7');await pilot.pause(.2)
                capture.assert_called_once();self.assertEqual(capture.call_args.args[0],'backend')
                self.assertEqual(app.screen.runtime_result,result)
                app.show_data(None);await pilot.pause();self.assertEqual(capture.call_count,1)
                await pilot.click('#monitor-tab-8');await pilot.pause(.2)
                self.assertEqual(capture.call_count,2);self.assertEqual(capture.call_args.args[0],'nginx')
                await pilot.press('r');await pilot.pause(.2);self.assertEqual(capture.call_count,3)
                await pilot.press('1');await pilot.pause();self.assertIsNone(app.screen.runtime_result)
                await pilot.press('escape')


class RuntimeLogs(unittest.TestCase):
    def setUp(self):
        self.logs=console.runtime_logs
        self.prefix=b'2026-12-28T10:00:00.000000000Z '
        self.containers=(('a'*64,'/gf3-gf3-app-1','running'),('b'*64,'/gf3-nginx-1','running'))

    def test_exact_fixed_container_id_bounded_argv_and_stale_refusal(self):
        run=Mock(return_value=(self.prefix+b'fail: ExampleException\n',b''))
        inventory=Mock(return_value=self.containers);check=Mock(return_value=OWNER)
        view=self.logs.capture('backend',check,inventory=inventory,runner=run)
        self.assertEqual(view.state,'ok');self.assertIn('ExampleException',view.rows[0].text)
        self.assertEqual(run.call_args.args[0],['/usr/bin/docker','-H','unix:///var/run/docker.sock','container','logs','--since','30m','--tail','60','--timestamps','--','a'*64])
        self.assertEqual(check.call_count,2);self.assertEqual(inventory.call_count,2)
        run.reset_mock();check.return_value={**OWNER,'owner':'v1'}
        self.assertEqual(self.logs.capture('backend',check,inventory=inventory,runner=run).state,'unavailable')
        self.assertEqual(self.logs.capture('arbitrary-target',check,inventory=inventory,runner=run).state,'unavailable');run.assert_not_called()
        check.return_value=OWNER;inventory.side_effect=[self.containers,(('c'*64,'/gf3-gf3-app-1','running'),self.containers[1])]
        self.assertEqual(self.logs.capture('backend',check,inventory=inventory,runner=run).state,'unavailable')

    def test_backend_controls_credentials_and_unverified_lines_hidden(self):
        data=b'\n'.join([self.prefix+b'fail: ExampleException \x1b[31mred\x1b[0m /api/health?x=abc 192.0.2.1',
             self.prefix+b'Authorization: Bearer synthetic-secret', self.prefix+b'SELECT data FROM demo',
             b'UNVERIFIED-RAW-TEXT', self.prefix+b'info: example@example.test id=12345678'])
        result=self.logs.project('backend',data,b'')
        shown='\n'.join(x.text for x in result.rows)
        for secret in ('\x1b','[31m','synthetic-secret','UNVERIFIED-RAW-TEXT','SELECT data','192.0.2.1','?x=abc','example@example.test','12345678'):
            self.assertNotIn(secret,shown)
        self.assertIn('ExampleException',shown);self.assertIn('/api/health',shown);self.assertEqual(result.hidden,3)

    def test_nginx_exact_schema_preserves_method_status_route_and_no_ip(self):
        event={'ts':'2026-12-28T10:00:00+00:00','ip':'192.0.2.1','method':'GET','path':'/api/employees/123456789?secret=hidden',
               'status':503,'probe':0,'vhost':'app-gf.com','request_time':0.125}
        raw=self.prefix+json.dumps(event).encode()+b'\n'+self.prefix+json.dumps({**event,'extra':'bad'}).encode()
        view=self.logs.project('nginx',raw,self.prefix+b'2026/12/28 [crit] connect() failed, client: 192.0.2.7, request: GET /secret')
        out='\n'.join(x.text for x in view.rows)
        self.assertIn('503  GET /api/employees/…',out);self.assertIn('0.125',out);self.assertIn('[crit] connect() failed',out)
        for value in ('192.0.2.1','192.0.2.7','123456789','secret=hidden','app-gf.com','/secret','extra'):self.assertNotIn(value,out)
        self.assertEqual(view.hidden,1)

    def test_bounded_pipe_reader_stops_on_cap_and_deadline(self):
        with self.assertRaisesRegex(self.logs.LogUnavailable,'limit'):
            self.logs._bounded_read([sys.executable,'-c','import sys; sys.stdout.write("x"*4096)'],cap=128,seconds=1)
        with self.assertRaisesRegex(self.logs.LogUnavailable,'timeout'):
            self.logs._bounded_read([sys.executable,'-c','import time; time.sleep(2)'],cap=128,seconds=.1)
        self.assertEqual(self.logs.project('backend',b'',b'').state,'empty')
        self.assertEqual(self.logs.project('backend',b'x'*(self.logs.MAX_BYTES+1),b'').state,'limit')

    def test_overlong_hostile_rows_and_standalone_query_are_withheld(self):
        raw=self.prefix+b'a-'*12000+b'\n'+self.prefix+b'info: query ?other=opaque-value\n'+self.prefix+b'code=short-secret\n'+self.prefix+b'info: postgresql://sampleuser:samplepass@db'
        view=self.logs.project('backend',raw,b'')
        self.assertEqual(view.clipped,1);self.assertEqual(view.hidden,2)
        self.assertEqual(len(view.rows),2)
        self.assertNotIn('opaque-value',view.rows[0].text)
        self.assertIn('query приховано',view.rows[0].text)
        self.assertIn('URL приховано',view.rows[1].text)
        self.assertNotIn('samplepass',view.rows[1].text)


class OverviewRoutes(unittest.TestCase):
    def test_storage_overview_only_reads_and_native_handoff_is_explicit(self):
        from gfctl.adapters import single_host_storage as managed
        report={'sampled_utc':int(time.time()),'filesystems':[],'unavailable_roles':[], 'categories':{},'sampled_entries':0,'entry_limit':2400}
        catalog={'items':[],'candidate_count':0,'candidate_allocated_bytes':0}
        with patch.object(console.overview,'page',side_effect=['v','back','o','back','a']) as page, \
             patch.object(console.ops.backup,'open_controller') as open_ctrl, \
             patch.object(managed,'usage',return_value=report) as usage, patch.object(managed,'view',return_value=catalog) as view, \
             patch.object(console.summary,'offsite_status',return_value={}) as offsite, \
             patch.object(managed,'scan') as scan, patch.object(managed,'plan') as plan, patch.object(managed,'apply') as apply:
            self.assertEqual(console._storage_home(Mock(return_value=OWNER)),'a')
            usage.assert_called_once(); view.assert_called_once(); offsite.assert_called_once()
            scan.assert_not_called(); plan.assert_not_called(); apply.assert_not_called()
            self.assertEqual(page.call_count,5)

    def test_busy_storage_does_not_measure_or_offer_mutations(self):
        from gfctl.adapters import single_host_storage as managed
        with patch.object(console.overview,'page',return_value='back') as page, patch.object(managed,'usage') as usage, patch.object(managed,'view') as view:
            self.assertIsNone(console._storage_home(Mock(return_value={**OWNER,'active':REQUEST})))
            usage.assert_not_called(); view.assert_not_called()
            offered=page.call_args.args[3]
            self.assertEqual([k for k,_,_,yes in offered if yes],['i','o'])

    def test_filesystem_exact_capacity_and_reserved_bytes(self):
        GiB=2**30
        card=console.overview.filesystem_card(dict(roles=['system','data'],capacity_bytes=100*GiB,used_bytes=30*GiB,available_bytes=60*GiB))
        for expected in ('30.00 GiB / 100.00 GiB','60.00 GiB','60.0%','Резерв / інше: 10.00 GiB'):
            self.assertIn(expected,card.plain)
        bad=console.overview.filesystem_card(dict(roles=['system'],capacity_bytes=100,used_bytes=80,available_bytes=50))
        self.assertIn(console.overview.UNKNOWN,bad.plain)
        self.assertNotIn('0%',bad.plain)
        self.assertEqual(console.overview.amount(274432),'268.00 KiB')
        self.assertEqual(console.overview.amount(20*2**20),'20.00 MiB')
        self.assertEqual(console.overview.amount(None),'невідомо')


class OverviewNavigation(unittest.IsolatedAsyncioTestCase):
    async def test_escape_exits_with_or_without_focus_and_enter_is_not_an_effect(self):
        ov=console.overview
        for focused in (False,True):
            app=ov.OverviewPage('ПЕРЕВІРКА','Лише читання',[ov.card('Дані','Невідомо')],(('b','Backup','Штатна перевірка',True),),enter='b')
            async with app.run_test(size=(80,24)) as pilot:
                if focused: app.query_one('#choice-b').focus(); await pilot.pause()
                await pilot.press('escape');await pilot.pause()
                self.assertEqual(app.return_value,'back')
        app=ov.OverviewPage('ПЕРЕВІРКА','Лише читання',[ov.card('Дані','Невідомо')],(('b','Backup','Штатна перевірка',True),),enter='b')
        async with app.run_test() as pilot:
            await pilot.press('enter');await pilot.pause()
            self.assertEqual(app.return_value,'b')

    async def test_native_handoff_disabled_actions_and_responsive_cards(self):
        ov=console.overview
        actions=(('i','Квитанція','Штатна перевірка',True),('o','Offsite','Тільки звіт',True),
                 ('v','Диск','Read only',False),('a','Аналіз','SCAN',False),('c','Очищення','CLEAN',False))
        app=ov.OverviewPage('ДИСК І СХОВИЩЕ','Лише читання',[ov.card('Дані','Невідомо'),ov.card('Захист','Нічого не видалено')],actions)
        async with app.run_test(size=(80,24)) as pilot:
            for w,h in ((80,24),(120,34),(40,24),(80,24)):
                await pilot.resize_terminal(w,h); await pilot.pause()
                self.assertLessEqual(app.query_one('#choice-i').region.right,w)
                self.assertTrue(app.query_one('#choice-v').disabled)
            await pilot.press('v','a','c')
            self.assertIsNone(app.return_value)
            await pilot.press('o')
        self.assertEqual(app.return_value,'o')


if __name__ == "__main__":
    unittest.main()
