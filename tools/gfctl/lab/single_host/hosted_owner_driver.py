"""One independently witnessed LAB owner lifecycle, on one real existing-v1 KVM guest."""
import base64
import errno
import fcntl
import os
from pathlib import Path
import pty
import re
import secrets
import select
import struct
import subprocess
import termios
import time

import qualification as q
import hosted_owner_contract as perm
import hosted_owner_guest as guest
import hosted_reboot
import hosted_pty_boundary as boundary
from hosted_scope import require_owner_hosted


SCRIPT='sudo -n /usr/bin/python3 -I -S -B '+str(guest.SELF)+' '
TERM='sudo -n /usr/local/bin/gfctl'
EFFECT_SITE=boundary.PATTERN+r'|[a-z-]{2,28}-(?:[0-9]{1,4}|unknown)|canary-(?:login|mode|upload|list|gif)-[0-9]{1,3}-http-[0-9]{1,3}'
UNIT='gfctl-owner-lab-pending.service'


def require_dashboard_media(folder):
    # Dashboard media precedes full owner media; both dependencies are already immutable.
    for n in ('hosted_dashboard_boundary.py','hosted_pty_boundary.py'):
        p=folder/n
        q.need(p.is_file() and not p.is_symlink() and p.read_bytes()==(Path(__file__).parent/n).read_bytes(),
               'exact-dashboard-boundary-media-required')


def media(a,state,checked,save):
    base=require_owner_hosted();folder=a.tree/'qualification'
    q.need(a.tree==base/'gf3-r4-v1-qualification-kvm/second-media' and state==a.tree.parent/'test-authority',
           'not-managed-owner-worker-media')
    require_dashboard_media(folder)
    repo=Path.cwd()/'product'
    q.need(checked('/usr/bin/git','-C',repo,'rev-parse','HEAD').decode('ascii').strip()==q.SOURCE,
           'owner-product-revision-changed')
    private=folder/'owner-inputs';private.mkdir(mode=0o700)
    fixed=checked('/usr/bin/git','-C',repo,'show',q.SOURCE+':deploy/security/gf3_same_host_control.py')
    q.need(q.sha(fixed)==perm.CONTROL_SHA,'owner-test-requires-exact-stock-control')
    save(private/'control.py',fixed)
    sqlite=base/'r4-v1-qualification-prep/sqlite/usr/bin/sqlite3'
    q.need(sqlite.is_file() and not sqlite.is_symlink() and 0<sqlite.stat().st_size<=2<<20,
           'missing-pinned-lab-v1-sqlite-cli')
    save(private/'sqlite3',sqlite.read_bytes())
    reader=checked('/usr/bin/git','-C',repo,'show',q.SOURCE+':tools/gfctl/gfctl/core/migrations.py')
    q.need(q.sha(reader)==guest.native.PINNED_SCHEMA_READER,'owner-test-requires-exact-schema-reader')
    f=folder/'managed-fixtures';f.mkdir(mode=0o700);save(f/'migrations-reader.py',reader)
    for n in ('managed_target_entry.py','managed_target_fixtures.py','hosted_owner_guest.py','hosted_owner_contract.py','hosted_managed_restore.py','hosted_managed_release.py','hosted_managed_ingress_trace.py',
              'hosted_managed_release_inputs.py','hosted_precold_mirror.py','hosted_managed_lifecycle.py','hosted_managed_canary.py'):
        save(folder/n,(Path(__file__).parent/n).read_bytes())
    key=state/'managed-owner-test'
    q.need(not os.path.lexists(key),'never-reuse-managed-LAB-private-role')
    checked('/usr/bin/openssl','genpkey','-algorithm','ED25519','-out',key)
    public=checked('/usr/bin/openssl','pkey','-in',key,'-pubout')
    q.need(len({q.pub_id(public),*(q.pub_id((folder/'keys'/n).read_bytes()) for n in ('hypervisor.pem','operator.pem'))})==3,
           'owner-key-must-differ-from-passive-keys')
    save(private/'owner.pem',public)
    import hosted_managed_release_media as releases, hosted_managed_storage_driver as storage
    releases.media(a,state,checked,save);storage.media(a,state,checked,save)
    role=state/'managed-lifecycle-test';q.need(not os.path.lexists(role),'fresh-LAB-lifecycle-role-required')
    checked('/usr/bin/openssl','genpkey','-algorithm','ED25519','-out',role)
    save(folder/'keys/managed-lifecycle.pem',checked('/usr/bin/openssl','pkey','-in',role,'-pubout'))
    mirror_role=state/'pre-cold-mirror-test';q.need(not os.path.lexists(mirror_role),'fresh-separate-readonly-bootstrap-authority-required')
    checked('/usr/bin/openssl','genpkey','-algorithm','ED25519','-out',mirror_role)
    save(folder/'keys/pre-cold-mirror.pem',checked('/usr/bin/openssl','pkey','-in',mirror_role,'-pubout'))
    pubs=[folder/n for n,s in guest.ROLE_FILES.items() if n.endswith('.pem')]+[folder/'keys/hypervisor.pem',folder/'keys/operator.pem']
    q.need(len({q.pub_id(k.read_bytes()) for k in pubs})==len(pubs)==7,'all-ephemeral-effect-roles-must-differ')


def program_digest(folder):
    return q.sha(q.canon({**{n:q.sha((folder/n).read_bytes()) for n in guest.MODULES},
             'control.py':perm.CONTROL_SHA,'schema_reader':guest.native.PINNED_SCHEMA_READER,
             'v1-sqlite3':q.sha((folder/'owner-inputs/sqlite3').read_bytes()),
             **{n:q.sha((folder/n).read_bytes()) for n in guest.ROLE_FILES},
             'terminal_wrapper':q.sha(guest.WRAPPER),'legacy_fence':q.sha(guest.FENCE),'runtime':q.BUNDLE}))


def validate_context(pf,t,p,b,before,prg):
    c=perm.console(q.sha(pf['host_key'].encode('ascii')),pf['boot_id'])
    q.need(pf['accel']=='KVM' and pf['egress_denied'] is True and pf['shared_mounts']==0
           and pf['guest_address']=='192.0.2.15' and pf['port']==perm.PORT
           and t['vm_uuid']==pf['vm_uuid'] and t['boot_sha256']==q.local_binding('boot',pf['boot_id'])
           and t['machine_sha256']==q.local_binding('machine',pf['machine_id'])
           and p['verb']=='facts' and p['witness_sha256']==q.sha(q.canon(t))
           and b['console']==c and b['programs_sha256']==prg and b['source']==q.SOURCE
           and b['stock_production_entry_denied'] is True
           and all(b[k] is v for k,v in perm.DENIAL.items()) and b['workload']==before,
           'control-and-actual-LAB-machine-ingress-differ')
    return c


def cold_view_checks(mirror,view,boot):
    # Check every independently attested predicate; a refused observation may never transfer ownership.
    f=mirror['files']
    return {'active':view['unit_enabled_and_active'] is True,'kernel_readonly':view['kernel_readonly'] is True,
            'current_boot':q.match(q.UUID,boot) and view['boot']==boot,
            'new_boot':q.match(q.UUID,mirror['prepared_boot']) and view['boot']!=mirror['prepared_boot'],
            'enrollment_file_bytes':q.match(q.H64,f['enrollment_sha256']) and view['enrollment_sha256']==f['enrollment_sha256'],
            'source_inode':all(type(view[k]) is type(f[k]) is int and f[k]>0 and view[k]==f[k] for k in ('source_dev','source_ino'))}


def restored_scheduler(observed,approved,mirror):
    # Require the *signed* live authority, never a fallback to raw observation or a freshly accepted basis.
    pin=approved['scheduler_sha256']
    q.need(approved['scheduler_domain']==mirror['scheduler_domain']=='gf3-same-host-scheduler/3' and
           all(q.match(q.H64,mirror[k]) for k in ('raw_scheduler_before','raw_scheduler_after')) and
           mirror['raw_scheduler_before']!=mirror['raw_scheduler_after'] and pin!=mirror['raw_scheduler_after']
           and q.match(q.H64,pin) and pin==mirror['scheduler_after'] and pin!=mirror['scheduler_before'] and
           mirror['exact_two_scheduler_entries_added'] is True,'lost-independent-full-post-placement-scheduler-pin')
    return observed==pin


def terminal_argv(pf,d):
    q.need(pf['guest_address']=='192.0.2.15' and pf['port']==perm.PORT
           and pf['egress_denied'] is True and pf['shared_mounts']==0,'not-the-bound-owner-SSH-terminal')
    return ['/usr/bin/ssh','-tt','-F','/dev/null','-p',str(perm.PORT),'-i',str(d/'id_ssh'),
      '-oBatchMode=yes','-oStrictHostKeyChecking=yes','-oIdentitiesOnly=yes','-oIdentityAgent=none','-oHostKeyAlgorithms=ssh-ed25519',
      '-oGlobalKnownHostsFile=/dev/null','-oUserKnownHostsFile='+str(d/'known_hosts'),'-oClearAllForwardings=yes',
      '-oControlMaster=no','-oControlPath=none','-oEscapeChar=none','-oProxyJump=none','-oProxyCommand=none','-oConnectTimeout=5',
      'gfctl-lab@127.0.0.1',TERM]


def _terminal_refusal(raw,code):
    fault=ValueError('lab-owner-terminal-'+code)
    fault.queue_observation=boundary.decode_queue_detail(raw,code)
    return fault


class Pty:
    """Real separate SSH PTY; constructor initializes its optional close observer.

    A deliberate local drain-only test fixture constructed without SSH must
    explicitly disable the observer, never fabricate a session identity.
    """
    def __init__(self,argv,closed_notice=None):
        self.closed_notice=closed_notice;self.scope_notified=False
        self.master,slave=pty.openpty()
        try:
            fcntl.ioctl(slave,termios.TIOCSWINSZ,struct.pack('HHHH',36,120,0,0))
            self.proc=subprocess.Popen(argv,stdin=slave,stdout=slave,stderr=slave,close_fds=True,
                 env={**q.ENV,'TERM':'xterm-256color','LC_ALL':'C.UTF-8'})
        except BaseException:
            os.close(self.master);raise
        finally:os.close(slave)
        import pyte
        self.screen=pyte.Screen(120,36);self.feed=pyte.ByteStream(self.screen)
        self.raw=bytearray()
    def __enter__(self):return self
    def __exit__(self,*args):
        os.close(self.master)
        if self.proc.poll() is None:self.cut(observe=False)
    def cut(self,*,observe=True):
        self.proc.kill();self.proc.wait(timeout=10)
        if observe:self.notice_closure()
    def notice_closure(self):
        if self.closed_notice is None:return
        q.need(not self.scope_notified,'lab-own-pty-closure-duplicate')
        self.scope_notified=True
        self.closed_notice(boundary.terminal_scope(self.raw))
    def boundary_counts(self):
        rows=re.findall(rb'LAB_PTY_BOUNDARY_READY_([0-9]{1,2})_([0-9]{1,2})_END',self.raw)
        q.need(len(rows)==1 and 0<=int(rows[0][1])<=int(rows[0][0])<=16,'unverified-pty-precheck-receipt')
        return {'observed_sessions':int(rows[0][0]),'observed_closing_then_absent':int(rows[0][1])}
    def send(self,b):os.write(self.master,b)
    def wait(self,*labels,limit=35):
        start=time.monotonic();end=start+limit;reason='deadline'
        while time.monotonic()<end:
            screen='\n'.join(self.screen.display)
            raw=self.raw.decode('utf-8','replace')
            refused=re.search(r'LAB_NATIVE_REFUSED ('+EFFECT_SITE+r') END',raw)
            if refused:raise _terminal_refusal(self.raw,refused[1])
            early=re.search(r'"effect_site":"('+EFFECT_SITE+r')"',raw)
            if early and '"kind":"LAB_OWNER_REFUSED"' in raw:raise _terminal_refusal(self.raw,early[1])
            if all(x in screen or x in raw for x in labels):return
            if not select.select([self.master],[],[],.3)[0]:
                if self.proc.poll() is not None:reason='child-exit';break
                continue
            try:r=os.read(self.master,65536)
            except OSError as fault:
                reason='pty-eio' if fault.errno==errno.EIO else 'pty-io';break
            if not r:reason='pty-eof';break
            self.raw+=r;q.need(len(self.raw)<2<<20,'unbounded-LAB-owner-terminal')
            self.feed.feed(r)
        # Keep the original refusal and never send a recovery key or rerun an effect.
        # This is fixed-shape observation only: the raw terminal stays private.
        fault=ValueError('fixed-LAB-owner-terminal-milestone-not-observed')
        code=self.proc.poll()
        fault.terminal_wait={'kind':'LAB_PTY_WAIT_FAILURE/1','reason':reason,
            'elapsed_ms':min(2_000_000,max(0,int((time.monotonic()-start)*1000))),
            'exit_code':code if type(code) is int and -255<=code<=255 else None}
        raise fault
    def ok(self, *, timeout=15):
        # ssh must be able to drain terminal output while it closes the session.
        deadline=time.monotonic()+timeout
        while self.proc.poll() is None:
            remaining=deadline-time.monotonic()
            q.need(remaining>0,'lab-owner-terminal-close-timeout')
            if not select.select([self.master],[],[],min(remaining,.3))[0]:
                continue
            try:
                if os.read(self.master,65536):
                    continue
            except OSError as fault:
                if fault.errno!=errno.EIO:raise
            try:self.proc.wait(timeout=max(0,deadline-time.monotonic()))
            except subprocess.TimeoutExpired:raise ValueError('lab-owner-terminal-close-timeout') from None
        q.need(self.proc.returncode==0,'lab-owner-terminal-not-closed-cleanly')
        self.notice_closure()


def bounded_guest_doc(verb,response):
    # A full fixed-schema, per-phase read-only release trace may be larger than an action receipt.
    maximum=196608 if verb=='release-diagnostic' else 32768
    q.need(0<len(response)<maximum,'bounded-native-managed-guest-result-required')
    v=q.record(response.strip())
    q.need(all(v.get(k) is flag for k,flag in perm.DENIAL.items()),'untrusted-guest-managed-scope')
    return v

def run(a,keys,d,*,ssh,waitssh,proof,pf,attest,refresh,post_view_facts,reboot_once,rebind,first,data_basis,sign,save):
    current=pf
    prg=program_digest(a.tree/'qualification')
    def ask(verb,wire=None,expect=None,*,pre_cold=False,expected_report=None,operation=None):
        q.need(verb in ('basis','observe-basis','pty-closed','status','guard','guard-window','backup-readback','v2-backup-readback','restore-readback','restore-diagnostic','operation','storage-readback','mirror-readback','release-readback','release-diagnostic','stage-readback','stage-diagnostic','canary-readback','refused-readback','rollback-readback'),'unexpected-managed-LAB-command')
        q.need(not pre_cold or (verb=='operation' and wire and set(q.record(wire)) in ({'grant','owner_signature','console_signature','mirror_signature'},{'grant','owner_signature','console_signature','startup_signature'})),'invalid-long-pre-cold-window')
        r=ssh(SCRIPT+verb,stdin=wire,limit=3 if verb=='pty-closed' else 10 if verb=='guard-window' else 95 if pre_cold else 50,check=False)
        v=bounded_guest_doc(verb,r.stdout)
        if expect is not None:
            q.need(r.returncode==3 and v['kind']=='LAB_OWNER_REFUSED' and v['reason']==expect,
                   'expected-lab-owner-refusal-missing-'+expect)
        elif r.returncode:
            site=v.get('effect_site')
            if q.match(EFFECT_SITE,site):
                raise ValueError('lab-owner-guest-'+site)
            reason=v.get('reason')
            if reason=='owner-basis-boot-ip-code-or-ledger-drift' and expected_report is not None and r.returncode==3:
                try:
                    comparison=boundary.basis_delta(expected_report,v['basis_report'])
                    checkpoint('owner-basis-refused',operation=operation,comparison=comparison)
                except Exception:pass  # retain original refusal; never request another observation
            raise ValueError('lab-owner-'+reason if q.match(r'[A-Za-z0-9-]{1,82}',reason) else 'native-LAB-owner-refused')
        return v
    pending_scope=None;closed_count=0
    def remember_scope(sid):
        nonlocal pending_scope
        q.need(pending_scope is None and q.match(q.H64,sid),'lab-own-pty-closure-unresolved')
        pending_scope=(sid,q.local_binding('boot',current['boot_id']))
    def owner_pty(argv):return Pty(argv,closed_notice=remember_scope)
    def drain_scope():
        nonlocal pending_scope,closed_count
        if pending_scope is None:return
        sid,boot=pending_scope
        q.need(boot==q.local_binding('boot',current['boot_id']),'lab-own-pty-closure-different-boot')
        refresh()
        boundary.await_own_closure(lambda h:ask('pty-closed',(h+'\n').encode('ascii')),sid,boot)
        closed_count+=1
        checkpoint('own-pty-closed-'+str(closed_count),same_boot=True,own_scope_absent=True,admission_authorized=False)
        pending_scope=None
    def now_state():
        refresh();return ask('status')
    guard_scheduling=False;guard_distinct=None;guard_window_count=0
    def guard_prepare(needed,*,allow_wait=True):
        nonlocal guard_distinct,guard_window_count
        if not guard_scheduling:return
        drain_scope()
        def read_window():
            refresh();return ask('guard-window')
        def quiet():
            # No pending/unknown scheduler transaction is ever observed and then
            # waited out. Original full stock authority must already be quiet.
            t,p=refresh();attest(current);obs=ask('observe-basis')
            q.need(obs['kind']==boundary.BASIS_KIND,'lab-owner-basis-observation-shape')
            b=obs['basis'];report=boundary.checked_report(obs['report'])
            q.need(report==boundary.basis_report(b,report['scheduler_refusal']),'lab-owner-basis-observation-shape')
            validate_context(current,t,p,b,before,prg)
            q.need(b['scheduler_sha256']==fresh_basis['scheduler_sha256'] and q.match(q.H64,b['scheduler_sha256']),
                   'lab-natural-Guard-window-scheduler-'+(report['scheduler_refusal'] or 'changed'))
            state=now_state()
            q.need(state['boot']==current['boot_id'] and state['active'] is None and state['entry_idle'] is True
                   and state['workload']==before,'lab-natural-Guard-window-not-idle')
            return state
        def unchanged(previous):
            q.need(now_state()==previous,'lab-natural-Guard-window-custody-changed')
        reservation=boundary.guard_window(read_window,quiet,unchanged,current['boot_id'],needed,
                                           distinct_from=guard_distinct,allow_wait=allow_wait)
        deadline=time.monotonic()+reservation['remaining_s']-1
        guard_distinct=None;guard_window_count+=1
        checkpoint('natural-guard-window-'+str(guard_window_count),**reservation,admission_authorized=False)
        return deadline

    t,p=refresh();attest(current);initial=ask('basis');before=initial['workload']
    validate_context(current,t,p,initial,before,prg)
    q.need(all(before[k]==first[k] for k in ('app','app_image','nginx','nginx_image','release'))
           and before['db_inode']==data_basis['db_inode'] and before['data_sha256']==data_basis['basis_sha256']
           and before['https_db_ok'] is True and initial['scheduler_sha256'] is not None
           and initial['ledger_sha256'] is initial['publication_sha256'] is None,
           'independent-incumbent-identity-not-reproduced-by-owner-LAB')
    def issue(verb,request=None,action=None,review=None,stale=None,*,guard_deadline=None):
        drain_scope()
        t,p=refresh();attest(current);observation=ask('observe-basis')
        q.need(observation['kind']==boundary.BASIS_KIND,'lab-owner-basis-observation-shape')
        basis=observation['basis'];report=boundary.checked_report(observation['report'])
        q.need(report==boundary.basis_report(basis,report['scheduler_refusal']),'lab-owner-basis-observation-shape')
        c=validate_context(current,t,p,basis,before,prg);now=int(time.time())
        expiry=min(now+(90 if verb in ('arm-terminal','enroll-existing-data','prepare-readonly-view') else 65),t['expires'],p['expires'])
        q.need(now+(76 if verb in ('enroll-existing-data','prepare-readonly-view') or action in ('v2-lifecycle-pair','v2-lifecycle-restart') else 27)<=expiry,'insufficient-isolated-owner-grant-window')
        from hosted import witness_clock_ready
        witness_clock_ready(ssh,now,expiry)
        g={'kind':perm.KIND,'scope':perm.SCOPE,'product':q.SOURCE,'test_issuer_only':True,**perm.DENIAL,
           'issued':now,'expires':expiry,'verb':verb,'action':action,'request':request or secrets.token_hex(16),
           'approval':None if review is None else review['confirmation'],
           'reviewed_issued':None if review is None else review['plan']['issued'],
           'stale_boot':None if stale is None else stale[0],'stale_generation':None if stale is None else stale[1],
           **{k:t[k] for k in ('machine_sha256','boot_sha256','vm_uuid')},
           'witness_sha256':q.sha(q.canon(t)),'console_sha256':q.sha(q.canon(c)),'programs_sha256':prg,
           'basis_sha256':q.sha(q.canon(basis))}
        q.need(guard_deadline is None or guard_deadline-time.monotonic()>=expiry-now+5,'lab-natural-Guard-window-missed')
        raw=q.canon(perm.shape(g))
        import hosted_managed_release as rel, hosted_managed_storage as storage, hosted_managed_lifecycle as life
        sigs={'grant':raw,'owner_signature':sign(keys,'managed-owner-test',raw),'console_signature':sign(keys,'hypervisor',raw)}
        if verb in ('enroll-existing-data','prepare-readonly-view'):
            import hosted_precold_mirror as mirror
            sigs['startup_signature' if verb=='enroll-existing-data' else 'mirror_signature']=sign(keys,'pre-cold-mirror-test',q.canon(mirror.binding(g)))
        if action in rel.KINDS:sigs['release_signature']=sign(keys,'managed-release-test',q.canon(rel.binding(g,basis)))
        if action in life.RING:sigs['lifecycle_signature']=sign(keys,'managed-lifecycle-test',q.canon(life.binding(g,basis)))
        if action in storage.ACTIONS:sigs['storage_signature']=sign(keys,'managed-storage-test',raw)
        q.need(guard_deadline is None or guard_deadline-time.monotonic()>=max(0,expiry-int(time.time()))+5,
               'lab-natural-Guard-window-missed')
        return q.canon({k:base64.b64encode(b).decode('ascii') for k,b in sigs.items()}),report,{'verb':verb,'action':action,'request':g['request']}
    def op(verb,request=None,action=None,review=None,stale=None,*,denial=None):
        # The negative held/stale/orphan tests must still exercise the real denial,
        # not wait in a scheduling helper. A previously reviewed Apply cannot defer.
        deadline=guard_prepare(110 if verb=='arm-terminal' else 150 if verb=='plan' else 85,allow_wait=verb!='apply') if denial is None else None
        wire,report,operation=issue(verb,request,action,review,stale,guard_deadline=deadline)
        return ask('operation',wire,denial,pre_cold=verb in ('enroll-existing-data','prepare-readonly-view'),
                   expected_report=report,operation=operation)
    def check(state,owner,generation):
        q.need(state['kind']=='LAB_EXISTING_V1_OWNER_STATUS/1' and state['owner']==owner and state['generation']==generation
               and state['active'] is None and state['boot']==current['boot_id'] and state['workload']==before
               and state['stock_production_entry_denied'] is True,'LAB-owner-or-runtime-state-not-as-expected')
        return state
    def plan(action,request,*,denial=None):
        return op('plan',request,action,denial=denial)
    def switch(action,expected,generation):
        rid=secrets.token_hex(16);r=plan(action,rid);pl=r['plan']
        q.need(q.sha(q.canon(pl))==r['confirmation'] and pl['request']==rid and pl['action']==action and
               pl['generation']==generation-1 and pl['boot']==current['boot_id'] and pl['target'] is None and 'ci' not in pl,
               'same-LAB-owner-plan-not-exact')
        checkpoint(action+'-planned')
        a=op('apply',rid,action,r)
        q.need(a['created'] is True and a['receipt']['status']=='applied'
               and a['receipt']['approval']==r['confirmation'],'missing-durable-native-control-switch')
        checkpoint(action+'-apply-acknowledged')
        after=check(now_state(),expected,generation)
        q.need(after['requests'][rid]==a['receipt'],'switch-receipt-not-read-from-stock-control-ledger')
        checkpoint(action+'-ledger-confirmed',request=rid,generation=generation)
        replay=op('apply',rid,action,r)
        q.need(replay['created'] is False and replay['receipt']==a['receipt'] and check(now_state(),expected,generation)==after,
               'stock-apply-retry-reexecuted-instead-of-readback')
        checkpoint(action+'-replay-confirmed')
        return after,{'request':rid,'approval_sha256':r['confirmation'],'terminal_replay_readback':True}
    def arm(action,rid=None):
        rid=rid or secrets.token_hex(16)
        q.need(op('arm-terminal',rid,action)['result']=='LAB_TERMINAL_ARMED','no-fresh-LAB-SSH-terminal-arm')
        return rid
    def guard_result():
        refresh();return ask('guard')
    def reboot(expected,generation,previous,excluded_run):
        nonlocal current
        drain_scope();deadline=guard_prepare(45)
        def planned_reboot(expected,*,limit=20):
            q.need(deadline is None or deadline-time.monotonic()>=limit+5,'lab-natural-Guard-window-missed')
            return reboot_once(expected,limit=limit)
        start=time.monotonic()
        current,ack=hosted_reboot.shift(ssh,waitssh,proof,current,attest,reboot_once=planned_reboot)
        rebind(current)
        last=None;runid=None
        while time.monotonic()-start<550:
            try: g=guard_result()
            except ValueError as fault:
                # journalctl --grep can exit before the natural Guard receipt exists.
                # A failed observation can only continue the bounded wait.
                if str(fault) not in (
                    'lab-owner-native-LAB-owner-gate-unavailable',
                    'lab-owner-native-LAB-boot-services-not-enabled',
                    'lab-owner-guest-command-failed',
                    'lab-owner-guest-command-timeout',
                ):
                    raise
            else:
                q.need(g['boot']==current['boot_id'] and g['autostart_verified'] is True,'boot-service-proof-from-wrong-boot')
                if g['successful_run'] is not None:
                    q.need(q.match(q.H32,g['successful_run']) and g['successful_run']!=excluded_run,'not-a-new-LAB-Guard-run')
                    runid=g['successful_run'];break
            time.sleep(5)
        q.need(runid is not None,'current-boot-natural-Guard-did-not-complete')
        last=check(now_state(),expected,generation)
        q.need(last['requests']==previous['requests'] and last['menu']==previous['menu'] and
               last['prepare_inode']==previous['prepare_inode'] and last['entry_inode']==previous['entry_inode'] and
               last['boot']!=previous['boot'],'owner-ledger-menu-or-persistent-lock-did-not-survive-cold-reboot')
        return last, runid, {'boot_sha256':q.local_binding('boot',last['boot']),'boot_elapsed_s':round(time.monotonic()-start,2),
                            'ack':ack,'real_GF3_HTTPS_DB_ready':True,'natural_guard':True}
    def verify_fences():
        for k,arg in (('prepare','--check-only'),('engine',None)):
            command='sudo -n /usr/bin/python3 -I -S -B '+str(guest.ROOT_FILES[k])+(' '+arg if arg else '')
            r=ssh(command,limit=10,check=False)
            q.need(r.returncode==3 and r.stderr==b'LAB_LEGACY_RELEASE_ENTRY_CLOSED\n' and r.stdout==b'',
                   'legacy-raw-writer-did-not-deny')
    def checkpoint(stage,**fields):
        save(a.out/('lab-owner-step-'+stage+'.json'),q.canon({'kind':'LAB_OWNER_STEP/1','stage':stage,
             'product':q.SOURCE,'vm_uuid':current['vm_uuid'],**perm.DENIAL,**fields}))
    identity=op('enroll-existing-data')
    q.need(identity['kind']=='LAB_FIXED_VOLUME_BEFORE_COLD/1' and identity['owner']=='untouched-v1'
       and identity['startup_identity']['result']=='STARTUP_IDENTITY_PLACED_NO_HANDOVER' and identity['scheduler_unchanged']==initial['scheduler_sha256'],
       'exact-shared-stock-volume-enrollment-not-confirmed')
    checkpoint('independent-pre-cold-volume-identity',evidence=identity)
    mirror=op('prepare-readonly-view')
    q.need(mirror['kind']=='LAB_BEFORE_COLD_MIRROR/2' and mirror['scheduler_domain']==initial['scheduler_domain']=='gf3-same-host-scheduler/3' and
        all(q.match(q.H64,mirror[k]) for k in ('raw_scheduler_before','raw_scheduler_after')) and mirror['raw_scheduler_before']!=mirror['raw_scheduler_after'] and mirror['owner']=='untouched-v1' and mirror['scheduler_before']==initial['scheduler_sha256']
        and mirror['scheduler_after']!=mirror['scheduler_before'] and mirror['exact_two_scheduler_entries_added'] is True and
        mirror['startup_identity_sha256']==q.sha(q.canon(identity)) and mirror['request']!=identity['request']
        and mirror['files']['activated_by_setup'] is False and mirror['prepared_boot']==current['boot_id'] and mirror['files']['installed_source_bytes'] is True,
        'unexpected-early-readonly-view-or-unreviewed-scheduler-change')
    # A *fresh*, independent, signed complete inventory now contains the unit and wanted link.
    # No previous publication is edited, and no scheduling entry is ignored or overwritten.
    checkpoint('pre-cold-mirror-prepared',evidence=mirror)  # qualified placement only, NOT fresh custody
    attest(current);t,p,observation=post_view_facts();attest(current)
    q.need(q.shape(observation,'kind basis scheduler_refusal '+' '.join(perm.DENIAL)) and observation['kind']==boundary.POST_VIEW_KIND and
           all(observation[k] is v for k,v in perm.DENIAL.items()),'untrusted-post-view-custody-response')
    fresh_basis=observation['basis'];validate_context(current,t,p,fresh_basis,before,prg)
    checks=boundary.custody_observation(fresh_basis,mirror['scheduler_after'],observation['scheduler_refusal'])
    checkpoint('pre-cold-fresh-custody-observed',checks=checks)  # diagnostic only; stock gate below remains mandatory
    q.need(fresh_basis['scheduler_sha256']==mirror['scheduler_after'] and fresh_basis['publication_sha256'] is None
           and fresh_basis['ledger_sha256'] is None,'no-full-post-view-precommission-custody')
    checkpoint('pre-cold-verified-boot-mirror',evidence=mirror)
    pub=op('publish')
    q.need(pub['kind']=='LAB_EXISTING_V1_OWNER_PUBLISHED/1' and pub['owner']=='v1' and pub['activation_authorized'] is False
           and pub['cold_boot_required'] is True,'no-separately-signed-LAB-publication')
    verify_fences()
    no_old=now_state()
    check(no_old,'v1',0)
    plan('activate-v2',secrets.token_hex(16),denial='post-install-cold-boot-required')
    checkpoint('published',stock_gate_unchanged=True,active_owner='v1',same_boot_transfer_refused=True)
    s,guard,boot1=reboot('v1',0,no_old,first['guard_current_boot']['completed']['id'])
    first_boot_view=ask('mirror-readback')
    cold_checks=cold_view_checks(mirror,first_boot_view,current['boot_id'])
    checkpoint('pre-owner-boot-view-observed',checks=cold_checks,observed=first_boot_view,approved=mirror['files'],prepared_boot=mirror['prepared_boot'])
    q.need(all(cold_checks.values()),'pre-commissioned-boot-view-not-reopened-before-owner-switch')
    checkpoint('cold-boot',**boot1)
    # A real systemd transaction occupies the queue; the synthetic command never reads/mutates GF3.
    task='sudo -n /usr/bin/systemd-run --quiet --collect --no-block --property=Type=oneshot --unit='+UNIT+' /usr/bin/sleep 120'
    q.need(ssh(task,limit=5,check=False).returncode==0,'cannot-stage-inert-LAB-pending-job')
    try:
        job=ssh('/usr/bin/systemctl --system --plain --no-pager --no-legend list-jobs',limit=5,check=False)
        q.need(job.returncode==0 and UNIT.encode('ascii') in job.stdout,'real-pending-systemd-job-not-observed')
        plan('activate-v2',secrets.token_hex(16),denial='pending-systemd-job')
        q.need(check(now_state(),'v1',0)==s,'queued-work-mutated-owner')
    finally:
        r=ssh('sudo -n /usr/bin/systemctl stop '+UNIT,limit=12,check=False)
        q.need(r.returncode==0,'could-not-stop-inert-LAB-scheduler-probe')
    end=time.monotonic()+60
    while time.monotonic()<end:
        refresh()
        if restored_scheduler(ask('basis')['scheduler_sha256'],fresh_basis,mirror):break
        time.sleep(2)
    else:raise ValueError('scheduler-inventory-did-not-return-to-approved-LAB-baseline')
    rid=arm('v1-menu')
    with owner_pty(terminal_argv(current,d)) as session:
        session.wait('LAB_V1_TERMINAL_LEASE_HELD','LAB v1:')
        plan('activate-v2',secrets.token_hex(16),denial='stock-lock-held')
        session.cut()
    end=time.monotonic()+35
    while time.monotonic()<end:
        s=check(now_state(),'v1',0)
        if s['entry_idle'] is True and s['menu'] is not None and s['menu']['request']==rid and s['menu']['result']=='no-command':break
        time.sleep(1)
    else:raise ValueError('no-stock-v1-orphan-journal-after-SSH-loss')
    plan('activate-v2',secrets.token_hex(16),denial='v1-menu-unresolved')
    q.need(op('reconcile-no-command',rid)['result']=='reconciled-no-command','stock-no-command-reconcile-not-verified')
    checkpoint('v1-queue-and-ssh-loss',pending_systemd_refused=True,held_terminal_refused=True,
               orphan_refused=True,no_command_reconciled_without_effect=True)
    preboot2,activation=switch('activate-v2','v2',1)
    op('arm-terminal',secrets.token_hex(16),'v1-menu',denial='other-installed-owner-controls-this-host')
    verify_fences()
    checkpoint('v2-legacy-ingress-refused')
    arm('v2-menu')
    checkpoint('v2-terminal-armed')
    with owner_pty(terminal_argv(current,d)) as session:
        session.wait('LAB_V2_TERMINAL_LEASE_HELD','Власник керування','gfctl v2')
        plan('return-v1',secrets.token_hex(16),denial='stock-lock-held')
        checkpoint('v2-terminal-live-lock-refused')
        session.send(b'q');session.ok()
    checkpoint('v2-owner',activation=activation,ssh_textual_present=True,competing_v1_refused=True,
               unsupported_actions_disabled=True)
    backup_request=arm('v2-backup')
    checkpoint('v2-initial-backup-armed',request=backup_request)
    with owner_pty(terminal_argv(current,d)) as session:
        session.wait('LAB_V2_TERMINAL_LEASE_HELD','Власник керування','gfctl v2')
        checkpoint('v2-initial-backup-pty-ready',request=backup_request,pty=session.boundary_counts())
        session.send(b'b')
        session.wait('LAB_V2_BACKUP_REVIEW '+backup_request,'Введіть BACKUP')
        checkpoint('v2-initial-backup-confirmation-boundary',request=backup_request,confirmation_may_be_sent=True)
        session.send(b'BACKUP\n')
        session.wait('LAB_V2_BACKUP_PUBLISHED_AND_REOPENED','LAB_V2_BACKUP_ENTER_TO_CLOSE',limit=49)
        session.send(b'\n')
        session.wait('Власник керування','gfctl v2','LAB_V2_BACKUP_FINISHED')
        session.send(b'q');session.ok()
    refresh();copied=ask('v2-backup-readback',backup_request.encode())
    q.need(copied['kind']=='LAB_INSTALLED_V2_BACKUP_READBACK/1' and copied['owner']=='v2'
           and copied['generation']==1 and copied['data_reopened'] is copied['ledger_reopened'] is True
           and copied['receipt']['request']==backup_request and copied['receipt']['ef_count']==90
           and copied['receipt']['media_count']==before['media_count'] and copied['receipt']['foreign_key_errors']==0,
           'expected-independent-managed-v2-DB-EF-GIF-backup-not-verified')
    preboot2=check(now_state(),'v2',1)
    q.need(preboot2['requests'][backup_request]['result_sha256']==copied['manifest_sha256'],'managed-v2-ledger-backup-mismatch')
    checkpoint('v2-physical-backup',backup=copied)
    restore_request=arm('v2-restore-trial')
    try:
        with owner_pty(terminal_argv(current,d)) as session:
            session.wait('LAB_V2_TERMINAL_LEASE_HELD','Власник керування','gfctl v2')
            session.send(b'i');session.wait('Номер завершеної копії')
            session.send(backup_request.encode()+b'\n');session.wait('LAB_V2_RESTORE_REVIEW '+backup_request,'Введіть RESTORE')
            session.send(b'RESTORE\n');session.wait('LAB_V2_RESTORE_HTTP_DB_GIF_VERIFIED','LAB_V2_RESTORE_ENTER_TO_CLOSE',limit=180)
            session.send(b'\n');session.wait('LAB_V2_RESTORE_FINISHED');session.send(b'q');session.ok()
    except Exception:
        try:
            refresh();diag=ask('restore-diagnostic',restore_request.encode())
            q.need(diag['request']==restore_request and diag['backup']==backup_request and diag['complete'] is diag['contains_raw_output'] is False,
                   'not-this-disposable-restore-refusal')
            checkpoint('v2-trial-refusal-diagnostic',diagnostic=diag)
        except Exception:pass # Failure to obtain a separate receipt does not change the original terminal outcome.
        raise
    refresh();restored=ask('restore-readback',restore_request.encode())
    q.need(restored['kind']=='LAB_INSTALLED_V2_SAME_HOST_RESTORE_TO_NEW_GF3/1' and restored['manifest_sha256']==copied['manifest_sha256']
           and restored['independent_volume'] is restored['restored_http_ok'] is restored['can_connect'] is restored['network_none'] is True
           and restored['independent_machine'] is False and restored['backup_request']==backup_request and restored['restore_request']==restore_request
           and restored['source_untouched'] is restored['clone_stopped'] is True and len(restored['managed_messages_authenticated'])>0,
           'v2-copy-not-booted-and-authenticated-by-real-GF3')
    checkpoint('v2-physical-restored-GF3',verification=restored)
    from hosted_managed_release_driver import exercise,roll
    import hosted_managed_storage_driver as storage_driver, hosted_managed_lifecycle_driver as lifecycle_driver
    def advance(proved,expected,*,changed_container,same_data=False,new_media=False):
        nonlocal before
        # Independently re-open actual Docker/SQLite/Guard/TLS under live QMP witness, not a result-only transition.
        t,passive=refresh();attest(current);b=ask('basis');new=b['workload']
        validate_context(current,t,passive,b,new,prg)
        q.need(new==proved and new['https_db_ok'] is True and new['release']==expected and
               all(new[k]==before[k] for k in ('nginx','nginx_image','db_inode','volume')) and
               (new['app']!=before['app'])==changed_container and (new['app_image']!=before['app_image'])==changed_container and
               new['media_count']==before['media_count']+(1 if new_media else 0) and
               (not same_data or new['data_sha256']==before['data_sha256']) and (not new_media or new['data_sha256']!=before['data_sha256']),
               'unreviewed-native-effect-on-real-incumbent')
        before=new
    deployed,canary,latest=exercise(arm,current,d,owner_pty,terminal_argv,checkpoint,refresh,ask,advance)
    storage=storage_driver.exercise(arm,current,d,owner_pty,terminal_argv,checkpoint,refresh,ask)
    # #30's actual next natural Guard transaction raced the lifecycle arm. Plan
    # the remaining daily-ops tail once in a new verified natural Guard interval.
    guard_scheduling=True;guard_distinct=guard
    rolled=roll(arm,current,d,owner_pty,terminal_argv,checkpoint,refresh,ask,advance,canary)
    app=lifecycle_driver.exercise(arm,current,d,owner_pty,terminal_argv,checkpoint,refresh,ask)
    preboot2=check(now_state(),'v2',1)
    original_view=ask('mirror-readback')
    _,_,boot2=reboot('v2',1,preboot2,guard)
    refresh();q.need(ask('v2-backup-readback',backup_request.encode())==copied and ask('v2-backup-readback',latest['receipt']['request'].encode())==latest and ask('storage-readback')==storage,'managed-v2-backup-changed-across-reboot')
    new_view=ask('mirror-readback')
    q.need(new_view['boot']==current['boot_id'] and original_view['boot']==preboot2['boot'] and new_view['boot']!=original_view['boot']
           and all(new_view[k]==original_view[k] for k in ('kind','source_dev','source_ino','enrollment_sha256','helper_sha256','unit_sha256'))
           and new_view['unit_enabled_and_active'] is new_view['kernel_readonly'] is True and
           [new_view['source_dev'],new_view['source_ino']]==[before['volume']['mount_device'],before['volume']['mount_inode']],
           'native-readonly-volume-view-did-not-autostart-or-changed-custody')
    checkpoint('managed-reboot',**boot2,backup_reopened_after_reboot=True,boot_mirror=new_view)
    fresh_app=lifecycle_driver.exercise(arm,current,d,owner_pty,terminal_argv,checkpoint,refresh,ask,postboot=True)
    q.need(fresh_app['postboot'] is True and fresh_app['boot']==new_view['boot'] and set(fresh_app['actions'])=={'app-restart'},
           'no-fresh-effective-installed-lifecycle-operation-after-reboot')
    old=(s['boot'],s['generation'])
    final,returned=switch('return-v1','v1',2)
    op('test-stale-lease',stale=old,denial='stale-stock-ticket')
    op('arm-terminal',secrets.token_hex(16),'v2-menu',denial='other-installed-owner-controls-this-host')
    arm('v1-backup')
    checkpoint('v1-return-backup-armed')
    with owner_pty(terminal_argv(current,d)) as session:
        session.wait('LAB_V1_TERMINAL_LEASE_HELD')
        checkpoint('v1-return-backup-lease-held')
        session.wait('LAB_V1_ORIGINAL_BACKUP_EXIT');session.ok()
    refresh();copy=ask('backup-readback')
    q.need(copy['kind']=='LAB_REAL_V1_BACKUP_AFTER_RETURN/1' and copy['logical_data_matches'] is copy['separate_inode'] is True
           and copy['ef_count']==92,'missing-physical-v1-operation-after-return')
    returned_state=check(now_state(),'v1',2)
    q.need(returned_state['requests']==final['requests'] and returned_state['menu']['result']=='terminal-exit','v1-backup-closed-without-stock-menu-readback')
    refresh();q.need(ask('v2-backup-readback',backup_request.encode())=={**copied,'owner':'v1','generation':2} and ask('storage-readback')==storage,
                     'protected-v2-backup-changed-after-return-to-legacy-v1')
    checkpoint('v1-return-physical-backup',backup=copy,v2_point_still_verified=True)
    # Finish with real ambiguity, not a forged ledger row. A harmless selection
    # is journaled as command-possible, then the SSH transport is cut.
    ambiguity=arm('v1-menu')
    with owner_pty(terminal_argv(current,d)) as session:
        session.wait('LAB_V1_TERMINAL_LEASE_HELD')
        session.send(b's\n');session.wait('LAB_V1_SELECTION_JOURNALED');session.cut()
    close_end=time.monotonic()+35
    while time.monotonic()<close_end:
        s=check(now_state(),'v1',2)
        if s['entry_idle'] is True and s['menu']['request']==ambiguity and s['menu']['result']=='command-possible':break
        time.sleep(1)
    else:raise ValueError('no-authentic-orphaned-selection')
    plan('activate-v2',secrets.token_hex(16),denial='v1-menu-unresolved')
    op('reconcile-no-command',ambiguity,denial='v1-menu-command-possible')
    verify_fences()
    return {'kind':'LAB_NATIVE_EXISTING_V1_OWNER_HANDOVER/1','source':q.SOURCE,'vm_uuid':current['vm_uuid'],**perm.DENIAL,
            'exact_common_control_sha256':perm.CONTROL_SHA,'separate_LAB_commission_not_stock_installer':True,
            'exact_stock_default_refused':True,'protected_existing_v1_data_preserved':True,'LAB_GF3_release_intentionally_changed':True,
            'real_systemd_queue_refused':True,'live_stock_entry_lock_blocks_both_transfers':True,'ssh_orphan_refused':True,
            'same_vm_two_kernel_reboots':[boot1,boot2],'old_lease_denied':True,'ownership':[activation,returned],
            'actual_v2_owner_ssh_TUI':True,'v2_full_backup':copied,'v2_copy_started_by_Genuine_GF3':restored,'v2_full_backup_reopened_after_reboot':True,'v2_full_backup_unchanged_after_return_to_v1':True,
            'legacy_original_backup_after_v1_return':copy,
            'ambiguous_choice_left_blocked':True,'finished_owner':'v1','finished_generation':2,
            'disposable_deploy_results':deployed,'authenticated_postdeploy_message':canary,'latest_backup':latest,'image_only_rollback':rolled,'lifecycle':app,'verified_boot_volume':new_view,'actual_postboot_lifecycle':fresh_app,'real_storage':storage,'lab_deploy_or_rollback_tested':True,'production_readiness':False}
