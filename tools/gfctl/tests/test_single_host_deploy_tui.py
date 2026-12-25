"""Exercise the actual Textual Deploy UI and fixed stock gateway without a network or server."""

from contextlib import contextmanager, redirect_stdout, redirect_stderr
import hashlib
import io
import json
import time
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from gfctl.adapters import single_host_deploy as stock
from gfctl.cli import main
from gfctl.core.lab import Blocked
from gfctl.tui.review import visible
from gfctl.tui.single_host_deploy import ConfirmRelease, DeployConsole, DeployReceiptScreen, ManagedConsole, _show_dialog_result
from textual.widgets import Button, Input, Static


SHA = "a" * 40
REQUEST = "b" * 32
BOOT = "11111111-2222-3333-4444-555555555555"
NOW = int(time.time())
IDLE = {"kind": stock.KIND, "owner": "v2", "generation": 1, "active": None, "operation_state": "idle"}


def document(**kw):
    d = {"kind": stock.KIND+"-plan", "request": REQUEST, "action": "deploy", "owner": "v2",
         "generation": 1, "review": "b"*64, "ledger_sha256": "c"*64, "boot": BOOT,
         "workload_sha256":"d"*64, "target": SHA, "issued": NOW, "expires": NOW+300,
         "ci":{"run": 10034, "attempt": 2}}
    d.update(kw)
    return {"plan":d,"confirmation":hashlib.sha256(stock.canonical(d)).hexdigest()}


def ledger_receipt(phase="release-completed", **changes):
    active = REQUEST if phase in stock.PENDING else None
    return {**IDLE, "active":active, "operation_state":"running-or-unresolved" if active else "idle",
            "request":{"action":"deploy","target":SHA,"generation":1,"boot":BOOT,"issued":1,
                       "approval":"e"*64,"status":phase,**changes}}


class Gateway(unittest.TestCase):
    def test_reconnect_is_only_the_fixed_request_status_command(self):
        value = ledger_receipt()
        with patch.object(stock,"verify_tools"), patch.object(stock.subprocess,"Popen") as child, \
                patch.object(stock.subprocess,"run",return_value=SimpleNamespace(returncode=0,stdout=json.dumps(value).encode())) as proc:
            for malformed in ("",None,REQUEST.upper(),REQUEST+"0"," "+REQUEST,"latest"):
                with self.subTest(malformed=malformed), self.assertRaises(Blocked):
                    stock.inspect_receipt(malformed)
            proc.assert_not_called()
            receipt = stock.inspect_receipt(REQUEST)
            self.assertEqual((receipt.request,receipt.target,receipt.phase,receipt.terminal,receipt.issued),
                             (REQUEST,SHA,"release-completed",True,1))
            proc.assert_called_once_with([stock.PYTHON,"-I","-S","-B",str(stock.GATE),"status","--request",REQUEST],
                                         env=stock.ENV,cwd="/",stdin=stock.subprocess.DEVNULL,
                                         stdout=stock.subprocess.PIPE,stderr=stock.subprocess.DEVNULL,timeout=10,check=False)
            child.assert_not_called()

    def test_reconnect_checks_terminal_owner_active_and_historical_receipt_shape(self):
        for phase in stock.RESULT:
            self.assertEqual(stock.reviewed_receipt(ledger_receipt(phase),REQUEST).terminal, phase in stock.TERMINAL)
        # Old, explicitly named receipts remain readable after a generation
        # change, but cannot confer any current grant or become "Latest".
        previous={**ledger_receipt(),"owner":"v1","generation":2}
        self.assertTrue(stock.reviewed_receipt(previous,REQUEST).terminal)
        for value in (IDLE, {**ledger_receipt(),"result":True}, ledger_receipt(action="backup-local"),
                      ledger_receipt(target="a"*39),ledger_receipt(boot="0"*36),
                      ledger_receipt(approval=None),ledger_receipt(generation=True),ledger_receipt(issued=True),
                      ledger_receipt(phase="applied"),ledger_receipt(phase="unknown"),
                      {**ledger_receipt("running"),"active":"c"*32},
                      {**ledger_receipt("running"),"generation":2},
                      {**ledger_receipt("running"),"owner":"v1"},
                      {**ledger_receipt(),"active":REQUEST,"operation_state":"running-or-unresolved"}):
            with self.subTest(value=value), self.assertRaises(Blocked):
                stock.reviewed_receipt(value,REQUEST)

    def test_missing_or_unadmitted_lookup_creates_no_subprocess(self):
        with patch("sys.platform","linux"), patch("os.geteuid",return_value=1000,create=True), \
                patch("os.getuid",return_value=1000,create=True), patch.object(stock.subprocess,"run") as proc:
            with self.assertRaises(Blocked):
                stock.inspect_receipt(REQUEST)
            proc.assert_not_called()

    def test_return_to_menu_gives_time_to_read_the_receipt_without_replay(self):
        for terminal,side_effect,count in ((True,None,1),(True,EOFError,1),(False,None,0)):
            with self.subTest(terminal=terminal, side_effect=side_effect), \
                    patch("sys.stdin.isatty",return_value=terminal), patch("sys.stdout.isatty",return_value=terminal), \
                    patch("builtins.input",side_effect=side_effect,return_value="") as ack:
                _show_dialog_result()
                self.assertEqual(ack.call_count,count)

    def test_exact_fresh_plan_owner_request_sha_ci_and_digest(self):
        actual = stock.reviewed_plan(document(), REQUEST, NOW)
        self.assertEqual(actual.plan["ci"], {"run":10034,"attempt":2})
        for row in (document(owner="v1"), document(target="--all"), document(ci={"run":1,"attempt":False}),
                    document(action="app-stop"), document(issued=NOW-300,expires=NOW),
                    {**document(),"confirmation":"e"*64}):
            with self.subTest(row=row), self.assertRaises(Blocked):
                stock.reviewed_plan(row, REQUEST, NOW)
        with self.assertRaises(Blocked):
            stock.reviewed_plan(document(), "c"*32, NOW)

    def test_plan_cannot_dispatch_when_v1_owns_control(self):
        with patch.object(stock,"status", return_value={**IDLE,"owner":"v1"}), patch.object(stock,"_json_gate") as gate:
            with self.assertRaises(Blocked):
                stock.plan(REQUEST)
            gate.assert_not_called()

    def test_discovery_uses_only_fixed_no_input_root_command_and_rejects_other_routes(self):
        value = document()
        with patch.object(stock,"verify_tools"), patch.object(stock.subprocess,"run",
             return_value=SimpleNamespace(returncode=0,stdout=json.dumps(value).encode())) as proc:
            self.assertEqual(stock._json_gate("plan",REQUEST),value)
            args, kw = proc.call_args
            self.assertEqual(args[0],[stock.PYTHON,"-I","-S","-B",str(stock.GATE),"plan","deploy","--request",REQUEST])
            self.assertEqual(kw["env"],stock.ENV)
            self.assertEqual(kw["cwd"],"/")
            self.assertFalse(kw.get("shell",False))
            with self.assertRaises(Blocked):
                stock._json_gate("apply",REQUEST)
            with self.assertRaises(Blocked):
                stock._json_gate("status","--all")
            proc.assert_called_once()

    def test_apply_exact_native_tty_and_verified_receipt_not_exit_code(self):
        review = stock.reviewed_plan(document(), REQUEST, NOW)
        receipt={"action":"deploy","target":SHA,"generation":1,"boot":BOOT,"issued":NOW,
                 "approval":review.approval,"status":"release-completed"}
        child=Mock()
        child.wait.side_effect=(KeyboardInterrupt(), 0)
        with patch.object(stock,"status",return_value=IDLE), patch.object(stock,"verify_tools"), \
                patch.object(stock.time,"time",return_value=NOW), patch.object(stock.subprocess,"Popen",return_value=child) as p, \
                patch.object(stock,"_json_gate",return_value={**IDLE,"request":receipt}):
            with self.assertRaises(Blocked):
                stock.apply(review,"z"*40)
            p.assert_not_called()
            # Direct callers without the installed operator lease cannot launch a writer.
            with self.assertRaises(Blocked):
                stock.apply(review,SHA)
            p.assert_not_called()
            with patch.object(stock,"_retained_view",return_value=42):
                self.assertEqual(stock.apply(review,SHA),"release-completed")
            p.assert_called_once_with([stock.PYTHON,"-I","-S","-B",str(stock.PREPARER),"--same-host-deploy",SHA,
                                       "--request",REQUEST,"--issued",str(NOW),"--confirm",review.approval],
                                      env=stock.ENV,cwd="/",pass_fds=(42,))
            self.assertEqual(child.wait.call_count,2)
        with patch.object(stock,"status",return_value=IDLE), patch.object(stock,"verify_tools"), \
                 patch.object(stock.time,"time",return_value=NOW), patch.object(stock,"_terminal_prepare",return_value=0), \
                 patch.object(stock,"_json_gate",return_value={**IDLE,"request":{**receipt,"approval":"e"*64}}):
            self.assertEqual(stock.apply(review,SHA),"unknown")

    def test_cli_deploy_has_no_unprivileged_facade_or_options(self):
        with redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()), \
                patch("sys.stdin.isatty",return_value=True), patch("sys.stdout.isatty",return_value=True), \
                patch("sys.platform","linux"), patch("os.geteuid",return_value=1000,create=True), patch("os.getuid",return_value=1000,create=True), \
                patch("gfctl.tui.single_host_deploy.run") as launched:
            self.assertEqual(main(["production","deploy"]),3)
            for args in (["--json"],["--service"],["--lab","/fake"],["--confirm","a"*64]):
                self.assertEqual(main(["production","deploy",*args]),2)
            launched.assert_not_called()

    def test_direct_root_cli_cannot_bypass_installed_operator_and_read_only_dashboard_remains(self):
        with patch("sys.stdin.isatty",return_value=True), patch("sys.stdout.isatty",return_value=True), \
                patch("sys.platform","linux"), patch("os.geteuid",return_value=0,create=True), patch("os.getuid",return_value=0,create=True), \
                patch("gfctl.tui.single_host_deploy.run",return_value=0) as writer, \
                patch("gfctl.tui.single_host.run",return_value=7) as reader:
            self.assertEqual(main(["production","dashboard"]),7)
            writer.assert_not_called()
            self.assertEqual(main(["production","deploy"]),3)
            reader.assert_called_once_with()
            writer.assert_not_called()


class TextualDeploy(unittest.IsolatedAsyncioTestCase):
    @staticmethod
    @contextmanager
    def suspended(app):
        yield

    async def wait_for_review(self, app, pilot):
        for _ in range(25):
            if isinstance(app.screen,ConfirmRelease):
                return
            await pilot.pause(.02)
        self.fail("the actual Deploy dialog did not open")

    async def test_v1_console_has_disabled_deploy_and_no_plan(self):
        app = DeployConsole({**IDLE,"owner":"v1","generation":0})
        with patch.object(stock,"plan") as discover, patch.object(stock,"apply") as apply:
            async with app.run_test(size=(100,32)) as pilot:
                self.assertTrue(app.query_one("#deploy-11",Button).disabled)
                await pilot.press("d")
                await pilot.pause()
                discover.assert_not_called()
                apply.assert_not_called()

    async def test_tui_exact_shas_visible_cancel_does_not_apply(self):
        review=stock.reviewed_plan(document(),REQUEST,NOW)
        app=DeployConsole(IDLE)
        with patch.object(stock,"plan",return_value=review), patch.object(stock,"apply") as apply:
            async with app.run_test(size=(100,32)) as pilot:
                await pilot.click("#deploy-11")
                await self.wait_for_review(app,pilot)
                self.assertIn(SHA, visible(app))
                self.assertIn("запуск 10034, спроба 2", visible(app))
                self.assertIn(REQUEST, visible(app))
                await pilot.press("escape")
                await pilot.pause()
                self.assertIn("Скасовано",app.note)
                apply.assert_not_called()

    async def test_visible_actions_include_literal_shortcuts_at_both_ssh_sizes(self):
        for size in ((80,24), (120,36)):
            app=ManagedConsole(IDLE, lambda: None)
            async with app.run_test(size=size) as pilot:
                await pilot.pause()
                # Final terminal cells, not label strings, widget bounds, CSS or bindings.
                frame = visible(app)
                for label in ("[11] Deploy PROD2", "[X] Rollback", "[B] Backup",
                              "[S] Storage / очищення", "[R] Квитанція Deploy",
                              "[I] Стан Backup", "[V] Стан Rollback"):
                    with self.subTest(size=size, label=label):
                        self.assertIn(label,frame)

    async def test_single_explicit_choice_reaches_native_confirmation_for_displayed_plan_once(self):
        review=stock.reviewed_plan(document(),REQUEST,NOW)
        for size in ((80,24), (120,36)):
            app=ManagedConsole(IDLE, lambda: None)
            with patch.object(DeployConsole,"suspend",new=TextualDeploy.suspended), patch.object(stock,"plan",return_value=review), \
                    patch.object(stock,"apply",return_value="release-completed") as apply:
                async with app.run_test(size=size) as pilot:
                    await pilot.press("1","1")
                    await self.wait_for_review(app,pilot)
                    self.assertFalse(app.screen.query(Input))
                    frame = visible(app)
                    for text in (SHA, REQUEST, "запуск 10034, спроба 2", "До штатного підтвердження"):
                        self.assertIn(text, frame)
                    self.assertTrue(app.screen.query_one("#release-cancel",Button).has_focus)
                    await pilot.press("tab")
                    self.assertTrue(app.screen.query_one("#release-continue",Button).has_focus)
                    apply.assert_not_called()
                    await pilot.press("enter")
                    await pilot.pause()
                    apply.assert_called_once_with(review,SHA)
                    self.assertIn("підтвердив завершення",app.note)

    async def test_enter_on_default_is_cancel_and_changed_request_cannot_be_substituted(self):
        review=stock.reviewed_plan(document(),REQUEST,NOW)
        for replace in (False, True):
            app=ManagedConsole(IDLE, lambda: None)
            with patch.object(DeployConsole,"suspend",new=TextualDeploy.suspended), patch.object(stock,"plan",return_value=review), \
                    patch.object(stock,"apply") as apply:
                async with app.run_test(size=(80,24)) as pilot:
                    await pilot.press("1","1")
                    await self.wait_for_review(app,pilot)
                    if replace:
                        # Even the same SHA/CI from a different request is not what was displayed.
                        app.pending=stock.reviewed_plan(document(request="e"*32),"e"*32,NOW)
                        await pilot.click("#release-continue")
                    else:
                        await pilot.press("enter")
                    await pilot.pause()
                    self.assertIn("Скасовано",app.note)
                    apply.assert_not_called()

    async def test_nonstock_equivalent_dto_cannot_open_production_release_dialog(self):
        app=ManagedConsole(IDLE, lambda: None)
        with patch.object(stock,"plan",return_value=SimpleNamespace(plan=document()["plan"])), \
                patch.object(stock,"apply") as apply:
            async with app.run_test(size=(80,24)) as pilot:
                await pilot.press("1","1")
                await pilot.pause(.15)
                self.assertNotIsInstance(app.screen, ConfirmRelease)
                self.assertIn("Не підтверджено",app.note)
                apply.assert_not_called()

    async def test_tui_unknown_effect_keeps_request_visible_and_refuses_new_plan(self):
        review=stock.reviewed_plan(document(),REQUEST,NOW)
        app=DeployConsole(IDLE)
        with patch.object(DeployConsole,"suspend",new=TextualDeploy.suspended), patch.object(stock,"plan",return_value=review) as plan, \
                patch.object(stock,"apply",return_value="unknown") as apply:
            async with app.run_test(size=(100,32)) as pilot:
                await pilot.press("d")
                await self.wait_for_review(app,pilot)
                await pilot.click("#release-continue")
                await pilot.pause()
                self.assertIn(REQUEST,app.note)
                self.assertTrue(app.query_one("#deploy-11",Button).disabled)
                await pilot.press("d")
                await pilot.pause()
                plan.assert_called_once()
                apply.assert_called_once()

    async def test_literal_11_is_scoped_and_only_opens_a_review(self):
        for size in ((80,24),(120,36)):
            with self.subTest(size=size):
                app=ManagedConsole(IDLE, lambda: None)
                review=stock.reviewed_plan(document(),REQUEST,NOW)
                with patch.object(stock,"plan",return_value=review) as plan, patch.object(stock,"apply") as apply:
                    async with app.run_test(size=size) as pilot:
                        await pilot.press("1","z","1")
                        plan.assert_not_called()
                        await pilot.press("1")
                        await self.wait_for_review(app,pilot)
                        plan.assert_called_once()
                        cancel=app.screen.query_one("#release-cancel",Button)
                        self.assertTrue(cancel.has_focus)
                        self.assertTrue(cancel.region.bottom <= size[1])
                        await pilot.press("1","1")
                        self.assertIsInstance(app.screen,ConfirmRelease)
                        plan.assert_called_once()
                        apply.assert_not_called()
                        await pilot.press("escape")
                        apply.assert_not_called()

    async def test_11_fails_closed_for_busy_owner_stale_generation_and_revocation(self):
        for initial in ({**IDLE,"owner":"v1"}, {**IDLE,"active":REQUEST}):
            app=ManagedConsole(initial, lambda: None)
            with patch.object(stock,"plan") as plan:
                async with app.run_test(size=(80,24)) as pilot:
                    await pilot.press("1","1","b")
                    plan.assert_not_called()
                    self.assertTrue(app.query_one("#operator-backup",Button).disabled)
        other=stock.reviewed_plan(document(generation=3),REQUEST,NOW)
        for admit,expected in ((Mock(side_effect=ValueError()),0),(lambda: None,1)):
            app=ManagedConsole(IDLE, admit)
            with patch.object(stock,"plan",return_value=other) as plan, patch.object(stock,"apply") as apply:
                async with app.run_test(size=(80,24)) as pilot:
                    await pilot.press("1","1")
                    await pilot.pause(.15)
                    self.assertEqual(plan.call_count,expected)
                    self.assertNotIsInstance(app.screen,ConfirmRelease)
                    apply.assert_not_called()

    async def test_withdrawn_menu_between_review_and_confirmation_never_spawns_stock(self):
        app=ManagedConsole(IDLE,Mock(side_effect=[None,ValueError()]))
        review=stock.reviewed_plan(document(),REQUEST,NOW)
        with patch.object(DeployConsole,"suspend",new=TextualDeploy.suspended), \
                patch.object(stock,"plan",return_value=review),patch.object(stock,"apply") as apply:
            async with app.run_test(size=(80,24)) as pilot:
                await pilot.press("1","1")
                await self.wait_for_review(app,pilot)
                await pilot.click("#release-continue")
                apply.assert_not_called()

    async def test_fixed_backup_route_and_stale_generation_have_no_cli_argument(self):
        for current,expected in ((IDLE,1),({**IDLE,"generation":2},0)):
            backup=Mock(return_value=0)
            app=ManagedConsole(IDLE,lambda: None)
            with patch.dict(sys.modules,{"gfctl.tui.single_host_ops":SimpleNamespace(run_backup=backup)}), \
                    patch.object(stock,"status",return_value=current), \
                    patch.object(DeployConsole,"suspend",new=TextualDeploy.suspended):
                async with app.run_test(size=(80,24)) as pilot:
                    await pilot.press("b")
                    await pilot.pause()
                    self.assertEqual(backup.call_count,expected)
                    if expected: backup.assert_called_once_with()
                    else: self.assertTrue(app.query_one("#operator-backup",Button).disabled)

    async def test_i_inspects_existing_request_without_creating_or_replaying_a_backup(self):
        current={**IDLE,"active":REQUEST,"operation_state":"running-or-unresolved"}
        info,start=Mock(return_value=0),Mock()
        app=ManagedConsole(current, lambda: None)
        with patch.dict(sys.modules,{"gfctl.tui.single_host_ops":SimpleNamespace(run_backup=start,run_backup_status=info)}), \
                patch.object(stock,"status",return_value=current), \
                patch.object(DeployConsole,"suspend",new=TextualDeploy.suspended):
            async with app.run_test(size=(80,24)) as pilot:
                self.assertTrue(app.query_one("#operator-backup",Button).disabled)
                self.assertFalse(app.query_one("#operator-backup-status",Button).disabled)
                await pilot.press("i")
                info.assert_called_once_with()
                start.assert_not_called()

    async def test_r_uses_explicit_active_id_and_reports_nonterminal_without_replay(self):
        value = ledger_receipt("live-intent")
        receipt = stock.reviewed_receipt(value,REQUEST)
        app = ManagedConsole({k:v for k,v in value.items() if k != "request"},lambda: None)
        with patch.object(stock,"inspect_receipt",return_value=receipt) as inspect, \
                patch.object(stock,"plan") as plan, patch.object(stock,"apply") as apply:
            async with app.run_test(size=(80,24)) as pilot:
                await pilot.press("r")
                self.assertIsInstance(app.screen,DeployReceiptScreen)
                field=app.screen.query_one("#deploy-receipt-request",Input)
                self.assertEqual(field.value, REQUEST)
                self.assertTrue(field.has_focus)
                inspect.assert_not_called()
                await pilot.press("enter")
                for _ in range(25):
                    if not app.screen.busy:
                        break
                    await pilot.pause(.02)
                inspect.assert_called_once_with(REQUEST)
                result = str(app.screen.query_one("#deploy-receipt-result",Static).content)
                for marker in (REQUEST,SHA,"Deploy PROD2","Нетермінальний", "live-intent", "Не запускайте повторно"):
                    self.assertIn(marker,result)
                self.assertLessEqual(app.screen.query_one("#deploy-receipt-close",Button).region.bottom, 24)
                await pilot.press("escape")
                self.assertTrue(app.query_one("#deploy-11",Button).disabled)
                plan.assert_not_called()
                apply.assert_not_called()

    async def test_reconnect_terminal_unknown_and_invalid_id_keep_their_own_states(self):
        terminal = stock.reviewed_receipt(ledger_receipt(),REQUEST)
        cases=((REQUEST, terminal, "Термінальний стан",1), (REQUEST, Blocked(), "Невідомо",1),
               (REQUEST+"a", None, "32-символьний ID",0),
               (REQUEST.upper(), None, "32-символьний ID",0))
        for req,response,msg,want in cases:
            with self.subTest(response=response, req=req):
                app=ManagedConsole(IDLE,lambda: None)
                with patch.object(stock,"inspect_receipt",side_effect=response if isinstance(response,Exception) else None,
                                  return_value=response) as inspect, patch.object(stock,"plan") as plan, patch.object(stock,"apply") as apply:
                    async with app.run_test(size=(120,36)) as pilot:
                        await pilot.press("r")
                        self.assertIsInstance(app.screen,DeployReceiptScreen)
                        field=app.screen.query_one("#deploy-receipt-request",Input)
                        self.assertEqual(field.value,"")
                        await pilot.press("1","1")
                        self.assertEqual(field.value,"11")
                        field.value=req
                        await pilot.press("enter")
                        for _ in range(25):
                            if not app.screen.busy:
                                break
                            await pilot.pause(.02)
                        output=str(app.screen.query_one("#deploy-receipt-result",Static).content)
                        self.assertIn(msg,output)
                        if response is terminal:
                            self.assertIn("не підтверджує поточний активний реліз",output)
                        else:
                            self.assertNotIn(SHA,output)
                        self.assertEqual(inspect.call_count,want)
                        plan.assert_not_called()
                        apply.assert_not_called()

    async def test_lookup_rechecks_signed_entry_before_delivering_historical_receipt(self):
        app=ManagedConsole(IDLE,Mock(side_effect=[None,ValueError()]))
        receipt=stock.reviewed_receipt(ledger_receipt(),REQUEST)
        with patch.object(stock,"inspect_receipt",return_value=receipt), patch.object(stock,"plan") as plan, patch.object(stock,"apply") as apply:
            async with app.run_test(size=(80,24)) as pilot:
                await pilot.press("r")
                app.screen.query_one("#deploy-receipt-request",Input).value=REQUEST
                await pilot.press("enter")
                for _ in range(25):
                    if not app.screen.busy:
                        break
                    await pilot.pause(.02)
                output=str(app.screen.query_one("#deploy-receipt-result",Static).content)
                self.assertIn("Невідомо",output)
                self.assertNotIn(SHA,output)
                plan.assert_not_called()
                apply.assert_not_called()

    async def test_storage_enters_only_fixed_dialog_and_preserves_receipt_mode(self):
        for size in ((80, 24), (120, 36)):
            for active in (None, REQUEST):
                with self.subTest(size=size, active=active):
                    current = {**IDLE, "active": active}
                    app = ManagedConsole(current, lambda: None)
                    with patch.object(DeployConsole, "suspend", new=TextualDeploy.suspended), \
                            patch.object(stock, "status", return_value=current), \
                            patch("gfctl.tui.single_host_ops.run_storage") as storage, \
                            patch.object(stock, "apply") as apply:
                        async with app.run_test(size=size) as pilot:
                            await pilot.press("s")
                            storage.assert_called_once_with()
                            apply.assert_not_called()
                            self.assertEqual(app.ownership["active"], active)
                            self.assertIn("Storage", app.note)

    async def test_storage_refuses_withdrawn_menu_or_changed_owner(self):
        for current, withdrawn in (({**IDLE, "owner": "v1"}, False), (IDLE, True)):
            def admit():
                if withdrawn:
                    raise Blocked("revoked")
            app = ManagedConsole(IDLE, admit)
            with patch.object(stock, "status", return_value=current), \
                    patch("gfctl.tui.single_host_ops.run_storage") as storage:
                async with app.run_test(size=(80, 24)) as pilot:
                    await pilot.press("s")
                    storage.assert_not_called()
                    self.assertIn("Storage", app.note)

    async def test_app_menu_does_not_grant_an_action_without_current_evidence(self):
        for size in ((80,24),(120,36)):
            check=Mock()
            app=ManagedConsole(IDLE,check)
            with patch.object(stock,"plan") as plan, patch.object(stock,"apply") as apply, \
                    patch.object(stock,"status", return_value=IDLE), \
                    patch("gfctl.tui.single_host_lifecycle._backend",side_effect=Blocked()) as backend:
                async with app.run_test(size=size) as pilot:
                    self.assertIn("[A] Застосунок", visible(app))
                    await pilot.press("a")
                    for _ in range(25):
                        if "Керування заблоковано" in visible(app):
                            break
                        await pilot.pause(.02)
                    self.assertIn("Керування заблоковано",visible(app))
                    for key in ("app-start","app-stop","app-restart"):
                        self.assertTrue(app.screen.query_one("#"+key,Button).disabled)
                    await pilot.press("1","2","3")
                    self.assertIn("Керування заблоковано",visible(app))
                    await pilot.press("escape")
                    backend.assert_called_once()
                    plan.assert_not_called()
                    apply.assert_not_called()

    async def test_rollback_menu_reserves_new_action_for_idle_owner(self):
        for size in ((80, 24), (120, 36)):
            for active in (None, REQUEST):
                current = {**IDLE, "active": active}
                app = ManagedConsole(current, lambda: None)
                with patch.object(DeployConsole, "suspend", new=TextualDeploy.suspended), \
                        patch.object(stock, "status", return_value=current), \
                        patch("gfctl.tui.single_host_ops.run_rollback") as rollback, \
                        patch("gfctl.tui.single_host_ops.run_rollback_status") as receipt:
                    async with app.run_test(size=size) as pilot:
                        for name in ("deploy-11", "operator-rollback", "operator-storage", "operator-rollback-status"):
                            region = app.query_one("#"+name, Button).region
                            self.assertLessEqual(region.bottom, size[1])
                            self.assertLessEqual(region.right, size[0])
                        await pilot.press("x")
                        self.assertEqual(rollback.call_count, int(active is None))
                        await pilot.press("v")
                        receipt.assert_called_once_with()


if __name__=="__main__":
    unittest.main()
