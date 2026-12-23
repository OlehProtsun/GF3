"""Prove the narrow existing-container adapter without any Docker invocation."""
import copy
import subprocess
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from gfctl.adapters import single_host_lifecycle as l
from gfctl.core.lab import Blocked, Recovery

NOW=1_798_000_000
REQUEST="1"*32
BASE={"boot":"12345678-1234-1234-1234-123456789012","container":"2"*64,
      "image":"sha256:"+"3"*64,"revision":"4"*40,"mount_dev":9,"mount_ino":10,
      "db_dev":9,"db_ino":11,"restart_policy":"unless-stopped",
      "state":"running","started_at":"2026-12-22T13:00:00.123456789Z"}
STARTED="2026-12-22T13:01:00.123456789Z"
HEALTHY={key:{"value":"ok"} for key in l.HEALTH_FIELDS}
WAITING={"https_reachable":{"value":"fail"}}


def monotonic_fixture():
    t=[0.0]
    def elapsed(): return t[0]
    def sleep(sec): t[0]+=sec
    return SimpleNamespace(monotonic=elapsed,sleep=sleep)



class Lifecycle(unittest.TestCase):
    def execute(self, plan, approval, effect, read, invoke, health, *, clock=lambda:NOW+1):
        with patch.object(l.sys,"platform","linux"),patch.object(l.os,"geteuid",return_value=0,create=True):
            return l.apply(plan,approval,effect,clock=clock,current=read,invoke=invoke,health=health)

    def test_digest_binds_request_exact_container_and_expiry(self):
        plan=l.review("restart",REQUEST,BASE,now=NOW)
        other=l.review("restart","a"*32,BASE,now=NOW)
        self.assertNotEqual(l.digest(plan),l.digest(other))
        self.assertEqual(plan["expires"],NOW+90)
        for kwargs in ({"action":"destroy"},{"action":"start"},{"request_id":"../../escape"},
                       {"before":{**BASE,"container":"--all"}},{"before":{**BASE,"restart_policy":"no"}}):
            with self.subTest(kwargs=kwargs),self.assertRaises(Blocked):
                l.review(**({"action":"restart","request_id":REQUEST,"before":BASE,"now":NOW}|kwargs))

    def test_wrong_approval_or_pre_effect_drift_never_acts(self):
        plan=l.review("restart",REQUEST,BASE,now=NOW)
        for approval,before in (("9"*64,BASE),(l.digest(plan),{**BASE,"db_ino":12})):
            effect,invoke=Mock(),Mock()
            with self.assertRaises(Blocked):
                self.execute(plan,approval,effect,Mock(return_value=before),invoke,Mock())
            effect.assert_not_called()
            invoke.assert_not_called()

    def test_exact_actions_one_effect_no_implicit_compose(self):
        for action,start,end,ts in (("start","exited","running",STARTED),("stop","running","exited",BASE["started_at"]),
                                    ("restart","running","running",STARTED)):
            with self.subTest(action=action):
                b={**BASE,"state":start};a={**b,"state":end,"started_at":ts}
                plan=l.review(action,REQUEST,b,now=NOW)
                events=[]
                effect=Mock(side_effect=lambda *v:events.append(("intent",v)))
                invoke=Mock(side_effect=lambda argv:events.append(("exec",argv)))
                health=Mock(return_value=HEALTHY)
                result=self.execute(plan,l.digest(plan),effect,Mock(side_effect=(b,b,a,a)),invoke,health)
                self.assertEqual(result["native_readback_sha256"],l.digest(a))
                self.assertEqual([x[0] for x in events],["intent","exec"])
                self.assertEqual(events[1][1],[*l.SELECT,action,
                    *(["--signal=SIGTERM","--timeout=-1"] if action!="start" else []),"--",BASE["container"]])
                self.assertTrue(result["database_inode_unchanged"])
                self.assertEqual(health.call_count,0 if action=="stop" else 1)

    def test_restart_waits_for_real_readback_without_reissuing_docker(self):
        plan=l.review("restart",REQUEST,BASE,now=NOW)
        after={**BASE,"started_at":STARTED}
        clock=monotonic_fixture()
        health=Mock(side_effect=(WAITING,WAITING,HEALTHY))
        effect,invoke=Mock(),Mock()
        read=Mock(side_effect=(BASE,BASE,after,after,after,after))
        with patch.object(l,"time",clock):
            result=self.execute(plan,l.digest(plan),effect,read,invoke,health)
        effect.assert_called_once_with(REQUEST,l.digest(plan))
        invoke.assert_called_once_with([*l.SELECT,"restart","--signal=SIGTERM","--timeout=-1","--",BASE["container"]])
        self.assertEqual(health.call_count,3)
        self.assertEqual(clock.monotonic(),l.HEALTH_INTERVAL*2)
        self.assertEqual(result["native_readback_sha256"],l.digest(after))

    def test_health_timeout_and_late_ok_are_unresolved_without_replay(self):
        plan=l.review("restart",REQUEST,BASE,now=NOW)
        after={**BASE,"started_at":STARTED}
        for late in (False,True):
            with self.subTest(late=late):
                time=monotonic_fixture()
                def probe(_now):
                    if late:
                        time.sleep(l.HEALTH_WINDOW+1)
                        return HEALTHY
                    return WAITING
                samples=Mock(side_effect=probe)
                reads=Mock(side_effect=[BASE,BASE]+[after]*(l.HEALTH_ATTEMPTS+1))
                effect,invoke=Mock(),Mock()
                with patch.object(l,"time",time),self.assertRaisesRegex(Recovery,"health was not confirmed"):
                    self.execute(plan,l.digest(plan),effect,reads,invoke,samples)
                effect.assert_called_once()
                invoke.assert_called_once()
                self.assertEqual(samples.call_count,1 if late else l.HEALTH_ATTEMPTS)
                if not late: self.assertLessEqual(time.monotonic(),l.HEALTH_WINDOW)

    def test_even_green_health_does_not_confirm_changed_post_effect_identity(self):
        plan=l.review("restart",REQUEST,BASE,now=NOW)
        after={**BASE,"started_at":STARTED}
        for drift in ({**after,"db_ino":12},{**after,"started_at":"2026-12-22T13:02:00.123456789Z"}):
            with self.subTest(drift=drift):
                effect,invoke=Mock(),Mock()
                read=Mock(side_effect=(BASE,BASE,after,drift))
                with patch.object(l,"time",monotonic_fixture()),self.assertRaisesRegex(Recovery,"identity changed"):
                    self.execute(plan,l.digest(plan),effect,read,invoke,Mock(return_value=HEALTHY))
                effect.assert_called_once()
                invoke.assert_called_once()

    def test_expiry_after_durable_boundary_no_command(self):
        plan=l.review("restart",REQUEST,BASE,now=NOW)
        effect,invoke=Mock(),Mock()
        with self.assertRaises(Recovery):
            self.execute(plan,l.digest(plan),effect,Mock(return_value=BASE),invoke,Mock(),
                         clock=Mock(side_effect=(NOW+1,NOW+91)))
        effect.assert_called_once()
        invoke.assert_not_called()

    def test_digest_drift_after_durable_boundary_no_command(self):
        plan=l.review("restart",REQUEST,BASE,now=NOW); approval=l.digest(plan)
        effect=Mock(side_effect=lambda *_:plan["before"].update(revision="9"*40))
        invoke=Mock()
        with self.assertRaises(Recovery):
            self.execute(plan,approval,effect,Mock(return_value=BASE),invoke,Mock())
        invoke.assert_not_called()

    def test_unknown_effect_never_replays_or_autorestarts(self):
        plan=l.review("restart",REQUEST,BASE,now=NOW)
        for inv,end in ((Mock(side_effect=subprocess.TimeoutExpired("docker",1)),BASE),
                        (Mock(),{**BASE,"db_ino":12,"started_at":STARTED}),
                        (Mock(),{**BASE,"started_at":STARTED})):
            with self.subTest(end=end),self.assertRaises(Recovery):
                self.execute(plan,l.digest(plan),Mock(),Mock(side_effect=(BASE,BASE,end)),inv,Mock(return_value={}))
            self.assertEqual(inv.call_count,1)

    def test_low_level_adapter_denies_arbitrary_argv(self):
        with patch.object(l.subprocess,"run") as call:
            for argv in ([*l.SELECT,"rm","--",BASE["container"]],["/bin/sh","-c","id"],[*l.SELECT,"stop","--",BASE["container"]],
                         [*l.SELECT,"stop","--time=1","--",BASE["container"]]):
                with self.assertRaises(Blocked):
                    l.docker_effect(argv)
            call.assert_not_called()


if __name__=="__main__":
    unittest.main()
