"""Actual SSH menu views + typed terminal confirmation; fixture receipts, no daemon calls."""
from contextlib import contextmanager, nullcontext, redirect_stdout
import io
import time
import unittest
from unittest.mock import Mock, patch

from textual.widgets import Button
from gfctl.adapters import single_host_deploy as stock, single_host_lifecycle as native
from gfctl.core.lab import Blocked
from gfctl.tui import single_host_lifecycle as panel
from gfctl.tui.review import visible
from gfctl.tui.single_host_deploy import ManagedConsole, DeployConsole


BOOT = "11111111-2222-3333-4444-555555555555"
REQ = "b"*32
IDLE = {"kind":stock.KIND,"owner":"v2","active":None,"generation":1,"operation_state":"idle"}


def envelope(action):
    word = panel.COMMANDS[action].lower()
    before = {"boot":BOOT,"container":"c"*64,"image":"sha256:"+"d"*64,"revision":"a"*40,
              "mount_dev":7,"mount_ino":8,"db_dev":7,"db_ino":9,"restart_policy":"unless-stopped",
              "state":native.ACTIONS[word][0],"started_at":"2026-03-19T13:00:00Z"}
    n = native.review(word,REQ,before,now=int(time.time()))
    return {"native":n,"plan":{"kind":stock.KIND+"-app-plan","owner":"v2","action":action,"request":REQ,
                               "generation":1,"boot":BOOT,"target":native.digest(n),
                               "issued":n["issued"],"expires":n["expires"]}}


def receipt(e):
    p=e["plan"]
    return {**{k:p[k] for k in ("action","target","generation","boot","issued")},
            "approval":native.digest(p),"status":"lifecycle-completed","result_sha256":"e"*64}


class Choice(unittest.IsolatedAsyncioTestCase):
    async def _ready(self, app, pilot):
        for _ in range(60):
            if isinstance(app.screen,panel.LifecycleMenu) and "Перевіряю власника" not in visible(app):
                return
            await pilot.pause(.02)
        self.fail("no final lifecycle view")

    async def test_read_only_choices_match_known_container_and_fixed_review_route(self):
        for size, state, actions, keys in (((80,24),"running",["app-stop","app-restart"],["2","3"]),
                                          ((120,36),"exited",["app-start"],["1"])):
            for action, key in zip(actions, keys):
                app=ManagedConsole(IDLE,lambda:None)
                ctl = Mock()
                ctl.status.return_value={"owner":"v2","generation":1,"active":None,"state":state,
                                         "can_review_actions":actions}
                with patch.object(panel,"_backend",return_value=ctl), patch.object(stock,"status",return_value=IDLE), \
                     patch.object(DeployConsole,"suspend",lambda self:nullcontext()), patch.object(panel,"run_review") as review:
                    async with app.run_test(size=size) as pilot:
                        await pilot.press("a")
                        await self._ready(app,pilot)
                        frame=visible(app)
                        for i,k in enumerate(panel.COMMANDS,1):
                            self.assertIn(f"[{i}] {panel.COMMANDS[k].title()}",frame)
                            self.assertEqual(app.screen.query_one("#"+k,Button).disabled,k not in actions)
                        self.assertIn("[I] Стан запиту",frame)
                        if state=="running":
                            await pilot.press("1")  # noneligible shortcut is not a way around the disabled button
                        self.assertIsInstance(app.screen,panel.LifecycleMenu)
                        ctl.plan.assert_not_called(); ctl.apply.assert_not_called()
                        await pilot.press(key)
                        await pilot.pause()
                        review.assert_called_once_with(action,1,app._admitted)

    async def test_waiting_request_allows_only_its_receipt_and_never_opens_plan(self):
        current={**IDLE,"active":REQ,"operation_state":"running-or-unresolved"}
        app=ManagedConsole(current,lambda:None)
        with patch.object(stock,"status",return_value=current), patch.object(panel,"_backend") as backend, \
             patch.object(DeployConsole,"suspend",lambda self:nullcontext()), patch.object(panel,"run_receipt") as info, \
             patch.object(panel,"run_review") as review:
            async with app.run_test(size=(80,24)) as pilot:
                await pilot.press("a")
                await self._ready(app,pilot)
                self.assertIn("Є незавершений запит",visible(app))
                await pilot.press("1","2","3","i")
                info.assert_called_once_with(1,app._admitted,REQ)
                review.assert_not_called(); backend.assert_not_called()


class TerminalReview(unittest.TestCase):
    @contextmanager
    def terminal(self,ctl,answer,current=IDLE):
        out=io.StringIO()
        with patch.object(panel,"_backend",return_value=ctl), patch.object(stock,"root_terminal"), \
             patch.object(stock,"status",return_value=current), patch("builtins.input",side_effect=answer), \
             patch("gfctl.tui.single_host_ops._finish_on_hangup",return_value=nullcontext()), redirect_stdout(out):
            yield out

    def test_exact_actions_require_one_typed_consent_and_matching_independent_receipt(self):
        for action,word in panel.COMMANDS.items():
            ctl=Mock(); e=envelope(action)
            ctl.plan.return_value=e
            ctl.apply.return_value={"replayed_readback":False,"receipt":receipt(e)}
            ctl.inspect_request.return_value={"request":REQ,"action":action,"status":"lifecycle-completed"}
            admit=Mock()
            with self.terminal(ctl,[word]) as out:
                self.assertEqual(panel.run_review(action,1,admit),0)
            ctl.plan.assert_called_once_with(action)
            ctl.apply.assert_called_once_with(e,word)
            ctl.inspect_request.assert_called_once_with(REQ)
            self.assertIn("виконання підтверджено квитанцією",out.getvalue())
            self.assertIn("a"*40,out.getvalue())
            self.assertGreaterEqual(admit.call_count,3)

    def test_stop_explains_renewal_without_signing_or_retrying(self):
        for when in ("plan","after-confirm"):
            ctl=Mock();ctl.plan.return_value=envelope("app-stop")
            (ctl.plan if when=="plan" else ctl.apply).side_effect=panel.bridge.RenewBeforeStop()
            with self.terminal(ctl,[] if when=="plan" else ["STOP"]) as out:
                self.assertEqual(panel.run_review("app-stop",1,lambda:None),3)
            self.assertIn("30 хвилин",out.getvalue());self.assertIn("gfctl-v2 --lifecycle-proposal",out.getvalue())
            self.assertNotIn("виконання підтверджено",out.getvalue())
            if when=="plan":
                self.assertIn("Stop не запускали",out.getvalue());ctl.apply.assert_not_called()
            else:
                self.assertIn(REQ,out.getvalue());ctl.apply.assert_called_once()
            ctl.inspect_request.assert_not_called()

    def test_explicit_lab_presentation_never_selects_stock_controller(self):
        scope=Mock(); e=envelope("app-stop"); scope.plan.return_value=e
        scope.apply.return_value={"receipt":receipt(e)}
        scope.inspect_request.return_value={"request":REQ,"action":"app-stop","status":"lifecycle-completed"}
        session=panel.AppSession(1,Mock(),lambda:IDLE,lambda:scope,panel.LAB_CAPTION)
        out=io.StringIO()
        with patch.object(stock,"root_terminal"),patch.object(stock,"status") as stock_state, \
             patch.object(panel,"_backend") as stock_backend,patch("builtins.input",side_effect=["STOP",REQ]), \
             patch("gfctl.tui.single_host_ops._finish_on_hangup",return_value=nullcontext()), redirect_stdout(out):
            self.assertEqual(panel.review_at_terminal(session,"app-stop"),0)
            self.assertEqual(panel.receipt_at_terminal(session),0)
        stock_state.assert_not_called();stock_backend.assert_not_called()
        scope.apply.assert_called_once_with(e,"STOP")
        self.assertEqual(scope.inspect_request.call_count,2)
        self.assertEqual(out.getvalue().count(panel.LAB_CAPTION),2)

    def test_wrong_word_swapped_plan_or_withdrawal_cannot_reach_apply(self):
        for mode in ("cancel","wrong","expiry","withdraw","changed","other-action","other-generation"):
            ctl=Mock(); e=envelope("app-stop")
            if mode=="other-action":
                e=envelope("app-start")
            if mode=="other-generation":
                e["plan"]["generation"]=8
            ctl.plan.return_value=e
            def answer(_):
                if mode=="expiry": e["native"]["expires"]=e["plan"]["expires"]=1
                if mode=="changed": e["plan"]["request"]="d"*32
                return "" if mode=="cancel" else "RESTART" if mode=="wrong" else "STOP"
            admit=Mock(side_effect=[None,Blocked()] if mode=="withdraw" else None)
            with self.terminal(ctl,answer) as out:
                self.assertIn(panel.run_review("app-stop",1,admit), (0,3))
            ctl.apply.assert_not_called(); ctl.inspect_request.assert_not_called()
            self.assertNotIn("виконання підтверджено",out.getvalue())

    def test_missing_receipt_wrong_request_or_lost_reply_is_unknown_and_never_reapplies(self):
        for mode in ("lost","mismatch","unresolved","different-approval"):
            ctl=Mock();e=envelope("app-restart"); ctl.plan.return_value=e
            row=receipt(e)
            if mode=="lost": ctl.apply.side_effect=OSError()
            elif mode=="different-approval": row["approval"]="f"*64
            ctl.apply.return_value={"receipt":row}
            ctl.inspect_request.return_value={"request":REQ if mode!="mismatch" else "a"*32,
                                             "action":"app-restart","status":"live-intent" if mode=="unresolved" else "lifecycle-completed"}
            with self.terminal(ctl,["RESTART"]) as out:
                self.assertEqual(panel.run_review("app-restart",1,lambda:None),3)
            ctl.apply.assert_called_once(); self.assertIn("Не повторюйте",out.getvalue())
            self.assertIn(REQ,out.getvalue())

    def test_reconnect_read_only_and_foreign_action_refused(self):
        ctl=Mock(); current={**IDLE,"active":REQ,"operation_state":"running-or-unresolved"}
        for action,phase,ok in (("app-restart","live-intent",True),("app-start","lifecycle-completed",True),
                               ("app-stop","refused-before-live-intent",True),("deploy","release-completed",False)):
            ctl.inspect_request.return_value={"request":REQ,"action":action,"status":phase}
            with self.terminal(ctl,[""],current) as out:
                self.assertEqual(panel.run_receipt(1,lambda:None,REQ),0 if ok else 3)
            self.assertIn(REQ,out.getvalue())
            ctl.inspect_request.assert_called_with(REQ)
            ctl.plan.assert_not_called(); ctl.apply.assert_not_called()
