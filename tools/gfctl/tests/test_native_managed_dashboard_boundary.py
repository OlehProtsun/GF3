"""Private contract tests: known reader teardown must never replace stock admission."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

D=Path(__file__).resolve().parents[1]/'lab/single_host'
sys.path.insert(0,str(D))
import hosted_dashboard_boundary as b
import hosted_pty_boundary as boundary

BOOT='11111111-2222-3333-4444-555555555555'
RAW=BOOT+'\n'
IDS=list(range(11,23))
TARGETS=sorted(boundary.scope_digest(RAW,f'session-{n}.scope') for n in IDS)
PROPS='Name=gfctl-v1-lab-reader\nService=sshd\nRemote=yes\nScope=session-11.scope\nUser=24687\nState=active'
MANAGER_PROPS='Name=gfctl-v1-lab-reader\nService=systemd-user\nRemote=no\nScope=\nUser=24687\nState=active\nClass=manager\nLeader=1234'
MANAGER_UNIT=f'Id={b.MANAGER_UNIT}\nLoadState=loaded\nActiveState=active\nControlGroup={b.MANAGER_CGROUP}\nMainPID=1234'
def no_query(*a):raise ValueError('unknown session does not have positive manager proof')
def manager_query(*a):return MANAGER_PROPS if 'show-session' in a else MANAGER_UNIT
def own(rows,witness=None,query=no_query):
    return b._reader_session_names(rows,RAW,set(TARGETS),witness or b.ManagerWitness(),query)
def reader_user(query,manager=None,witness=None):
    return b._reader_user(query,RAW,set(TARGETS),manager,witness or b.ManagerWitness())
def services(active=False):
    return '\n\n'.join(f'Id={n}\nLoadState=loaded\nActiveState={"active" if active else "inactive"}\nSubState={("running" if "@24687.service" in n and "runtime-dir" not in n else "active" if ".slice" in n else "exited") if active else "dead"}' for n in b.UNITS)

class DashboardBoundary(unittest.TestCase):
    def test_exact_named_reader_kernel_and_logind_scope_only(self):
        cg='0::/user.slice/user-24687.slice/session-11.scope\n'
        expected=boundary.scope_digest(RAW,'session-11.scope')
        self.assertEqual(b._reader_digest(cg,PROPS,RAW),expected)
        for bad in (PROPS.replace('24687','1000'),PROPS.replace(b.ROLE,'gfctl-lab'),PROPS.replace('sshd','login'),
                    PROPS.replace('Remote=yes','Remote=no'),PROPS.replace('State=active','State=closing'),
                    PROPS.replace('session-11','session-12')):
            with self.assertRaises(ValueError):b._reader_digest(cg,bad,RAW)
        with self.assertRaises(ValueError):b._reader_digest(cg.replace('24687','1000'),PROPS,RAW)
    def test_exact_one_raw_marker_and_all_distinct_sessions(self):
        row=('LAB_DASHBOARD_SCOPE_'+TARGETS[0]+'_END\n').encode()
        self.assertEqual(b.parse_marker(b'view\r\n'+row+b'next'),TARGETS[0])
        for bad in (b'',row+row,b'prefix-'+row,row.replace(b'_END',b'_OTHER')):
            with self.assertRaises(ValueError):b.parse_marker(bad)
        self.assertEqual(b.targets_exact(list(reversed(TARGETS))),TARGETS)
        for bad in (TARGETS[:-1],TARGETS+[TARGETS[0]],TARGETS[:-1]+[TARGETS[0]],TARGETS[:-1]+['not-a-hash']):
            with self.assertRaises(ValueError):b.targets_exact(bad)
    def test_unknown_reader_or_known_session_with_another_user_is_never_waited(self):
        owned=['11 24687 gfctl-v1-lab-reader - -','1 1000 gfctl-lab - -']
        self.assertEqual(own(owned),({boundary.scope_digest(RAW,'session-11.scope')},None))
        for row in ('44 24687 gfctl-v1-lab-reader - -','11 1000 gfctl-lab - -',
                    '11 3333 gfctl-v1-lab-reader - -','11 24687 somebody - -','c1 24687 gfctl-v1-lab-reader - -'):
            with self.assertRaises(ValueError):own([row])
    def test_positive_master_required_for_dedicated_reader_user_absence_and_no_linger(self):
        master='1000 gfctl-lab'
        with patch.object(b.os.path,'lexists',return_value=False):
            self.assertTrue(reader_user(lambda *a:master))
            for invalid in ('','0 root','24687 somebody','1000 gfctl-v1-lab-reader'):
                with self.assertRaises(ValueError):reader_user(lambda *a:invalid)
            def query(*args):
                if 'list-users' in args:return master+'\n24687 gfctl-v1-lab-reader'
                return f'UID=24687\nName={b.ROLE}\nState=closing\nLinger=no\nSessions=11'
            self.assertFalse(reader_user(query))
            for suffix in ('Linger=yes\nSessions=11','Linger=no\nSessions=99'):
                with self.assertRaises(ValueError):
                    reader_user(lambda *a:master+'\n24687 '+b.ROLE if 'list-users' in a else
                            f'UID=24687\nName={b.ROLE}\nState=closing\n'+suffix)
        with patch.object(b.os.path,'lexists',return_value=True),self.assertRaises(ValueError):
            reader_user(lambda *a:master)
    def test_exact_systemd_user_manager_only_after_actual_kernel_and_unit_witness(self):
        for path in (b.MANAGER_CGROUP,b.MANAGER_CGROUP+'/init.scope'):
            with patch.object(b.Path,'read_text',return_value='0::'+path+'\n'):
                b._manager_session(manager_query,'c2')
        for path in ('/user.slice/user-1000.slice/user@1000.service',b.MANAGER_CGROUP+'/unknown.scope'):
            with patch.object(b.Path,'read_text',return_value='0::'+path+'\n'),self.assertRaises(ValueError):
                b._manager_session(manager_query,'c2')
        with patch.object(b,'_manager_kernel') as kernel:
            b._manager_session(manager_query,'c2')
            self.assertEqual(kernel.call_count,2);kernel.assert_called_with('1234')
            for bad in (MANAGER_PROPS.replace('manager','user'),MANAGER_PROPS.replace('systemd-user','sshd'),
                        MANAGER_PROPS.replace('Remote=no','Remote=yes'),MANAGER_PROPS.replace('Scope=','Scope=session-c2.scope'),
                        MANAGER_PROPS.replace('User=24687','User=1000'),MANAGER_PROPS.replace(b.ROLE,'gfctl-lab')):
                with self.assertRaises(ValueError):b._manager_session(lambda *a:bad if 'show-session' in a else MANAGER_UNIT,'c2')
            for bad in (MANAGER_UNIT.replace('MainPID=1234','MainPID=0'),MANAGER_UNIT.replace('MainPID=1234','MainPID=999'),
                        MANAGER_UNIT.replace('user-24687.slice','user-1000.slice'),MANAGER_UNIT.replace('ActiveState=active','ActiveState=failed')):
                with self.assertRaises(ValueError):b._manager_session(lambda *a:MANAGER_PROPS if 'show-session' in a else bad,'c2')

    def test_one_known_manager_incomplete_until_absent_and_never_accepted_as_ssh_target(self):
        manager='c2 24687 '+b.ROLE
        w=b.ManagerWitness();master='1000 gfctl-lab'
        with patch.object(b,'_manager_kernel'),patch.object(b.os.path,'lexists',return_value=False):
            self.assertEqual(own([manager],w,manager_query),(set(),'c2'))
            def user(*a):
                return master+'\n24687 '+b.ROLE if 'list-users' in a else (
                    f'UID=24687\nName={b.ROLE}\nState=closing\nLinger=no\nSessions=c2')
            self.assertFalse(reader_user(user,'c2',w))
            # The same initially witnessed manager may close naturally; no new
            # identity query is issued and it is never counted in twelve SSH targets.
            self.assertEqual(own([manager],w),(set(),'c2'))
            self.assertFalse(reader_user(lambda *a:master,'c2',w))
            self.assertEqual(own([],w),(set(),None));self.assertTrue(reader_user(lambda *a:master,None,w))
            with self.assertRaises(ValueError):own([manager],w,manager_query)
            for rows in ([manager,'c3 24687 '+b.ROLE],[manager,'c2 1000 gfctl-lab']):
                with self.assertRaises(ValueError):own(rows,query=manager_query)
            new=b.ManagerWitness();self.assertEqual(own([],new),(set(),None))
            with self.assertRaises(ValueError):own([manager],new,manager_query)
            unbound=b.ManagerWitness();own([manager],unbound,manager_query)
            with self.assertRaises(ValueError):reader_user(lambda *a:master,'c2',unbound)
            unbound=b.ManagerWitness();own([manager],unbound,manager_query)
            with self.assertRaises(ValueError):reader_user(lambda *a:user(*a).replace('Sessions=c2','Sessions=c3'),'c2',unbound)

    def test_only_exact_uid_units_and_valid_known_states(self):
        self.assertTrue(b._units_inactive(services()))
        self.assertFalse(b._units_inactive(services(True)))
        for bad in (services().replace('inactive','failed',1),
                    services().replace(str(b.UID),'777',1),
                    services().replace('SubState=dead','SubState=unknown',1),
                    services().split('\n\n')[0]):
            with self.assertRaises(ValueError):b._units_inactive(bad)
    def test_no_stock_queue_poll_and_only_naturally_complete_observations_can_succeed(self):
        before=(11,False,False,False,False);after=(12,True,True,True,True)
        ticks=[0.0]
        def clock():return ticks[0]
        def sleep(s):ticks[0]+=s
        with patch.object(b,'_boot',return_value=RAW),patch.object(b,'_delay',return_value=10_000_000),\
             patch.object(b,'_observe',side_effect=[before,after]) as observe:
            row=b.await_reader_closure(lambda *a:None,BOOT,TARGETS,now=clock,sleep=sleep)
            self.assertEqual(observe.call_count,2);b.verify_closure(row,BOOT,TARGETS)
        for bad in ({**row,'closed':False},{**row,'reader_user_absent':1},{**row,'session_count':True},
                    {**row,'boot_sha256':'0'*64},{**row,'sessions_sha256':'0'*64},{**row,'extra':'private'}):
            with self.assertRaises(ValueError):b.verify_closure(bad,BOOT,TARGETS)
        with patch.object(b,'_boot',return_value=RAW),patch.object(b,'_delay',return_value=0),\
             patch.object(b,'_observe',return_value=before):
            with self.assertRaisesRegex(ValueError,'closure-timeout'):
                b.await_reader_closure(lambda *a:None,BOOT,TARGETS,now=clock,sleep=sleep)
        with patch.object(b,'_boot',return_value=RAW),patch.object(b,'_delay',return_value=1),\
             patch.object(b,'_observe',side_effect=ValueError('unknown')) as observe:
            with self.assertRaisesRegex(ValueError,'unknown'):b.await_reader_closure(lambda *a:None,BOOT,TARGETS,now=clock,sleep=sleep)
            self.assertEqual(observe.call_count,1)
    def test_actual_logind_delay_is_bounded_not_hardcoded(self):
        self.assertEqual(b._delay(lambda *a:'t 10000000'),10_000_000)
        for raw in ('t 18446744073709551615','t 20000001','x 10','t -1','error'):
            with self.assertRaises(ValueError):b._delay(lambda *a:raw)

if __name__=='__main__':unittest.main()
