"""LAB-only positive teardown of the freshly enrolled dedicated dashboard reader.

No authority, queue polling, process control, service stops or retry of refused admission.
All observations happen through the original verified same-boot operator master before
the first owner grant. The 12 distinct direct SSH sessions are not replaced with mocks.
"""
import os
from pathlib import Path
import re
import stat
import time

import qualification as q
import hosted_pty_boundary as boundary

ROLE='gfctl-v1-lab-reader'
UID=24687
COUNT=12
MARKER=rb'(?:^|(?<=[\r\n]))LAB_DASHBOARD_SCOPE_([a-f0-9]{64})_END(?=[\r\n]|$)'
KIND='LAB_DASHBOARD_READER_CLOSURE/1'
UNITS=(f'user@{UID}.service',f'user-runtime-dir@{UID}.service',f'user-{UID}.slice')
BOOT=Path('/proc/sys/kernel/random/boot_id')
RCG=Path('/sys/fs/cgroup/user.slice')
TRANSIENT=Path('/run/systemd/transient')
RUNTIME=Path(f'/run/user/{UID}')
LINGER=Path('/var/lib/systemd/linger')/ROLE
PROPERTIES=('Name','Service','Remote','Scope','User','State')
MANAGER_PROPS=(*PROPERTIES,'Class','Leader')
MANAGER_ID=re.compile(r'c?[1-9][0-9]{0,14}')
MANAGER_CGROUP=f'/user.slice/user-{UID}.slice/user@{UID}.service'
MANAGER_UNIT=f'user@{UID}.service'

def need(ok):
    q.need(ok,'lab-dashboard-own-reader-custody-unverified')

def _props(raw, keys):
    rows=[line.split('=',1) for line in raw.splitlines()]
    need(len(rows)==len(keys) and all(len(row)==2 for row in rows))
    result=dict(rows);need(set(result)==set(keys))
    return result

def _boot(signed):
    raw=BOOT.read_text('ascii')
    need(q.match(q.UUID,signed) and raw==signed+'\n')
    return raw

def _reader_digest(cgroup,raw,boot):
    match=re.fullmatch(r'0::/user\.slice/user-24687\.slice/session-([1-9][0-9]{0,9})\.scope\n',cgroup)
    need(match is not None)
    props=_props(raw,PROPERTIES)
    need(props.get('State') in ('online','active') and props=={'Name':ROLE,'Service':'sshd','Remote':'yes',
         'Scope':'session-'+match[1]+'.scope','User':str(UID),'State':props['State']})
    return boundary.scope_digest(boot,props['Scope'])

def reader_marker(boot):
    # Caller already verified its signed single-boot claim, least privileges and fixed account.
    need(os.getuid()==os.geteuid()==UID)
    raw=_boot(boot);cg=Path('/proc/self/cgroup').read_text('ascii')
    m=re.fullmatch(r'0::/user\.slice/user-24687\.slice/session-([1-9][0-9]{0,9})\.scope\n',cg);need(m is not None)
    props=q.query('/usr/bin/loginctl','show-session',m[1],*('-p'+k for k in PROPERTIES))
    digest=_reader_digest(cg,props,raw)
    return ('LAB_DASHBOARD_SCOPE_'+digest+'_END\n').encode('ascii')

def parse_marker(raw):
    need(type(raw) is bytes and 0<len(raw)<2<<20)
    rows=re.findall(MARKER,raw);need(len(rows)==1)
    return rows[0].decode('ascii')

def targets_exact(targets):
    need(type(targets) in (tuple,list) and len(targets)==COUNT and all(q.match(q.H64,x) for x in targets)
         and len(set(targets))==COUNT)
    return sorted(targets)

def _delay(query):
    raw=query('/usr/bin/busctl','--system','get-property','org.freedesktop.login1','/org/freedesktop/login1',
              'org.freedesktop.login1.Manager','UserStopDelayUSec')
    m=re.fullmatch(r't ([0-9]{1,8})',raw)
    need(m is not None and 0<=int(m[1])<=20_000_000)
    return int(m[1])

def _rows(raw,max_rows):
    need(type(raw) is str and len(raw)<=16384)
    rows=raw.splitlines();need(len(rows)<max_rows)
    return rows

def _manager_kernel(pid):
    need(re.fullmatch(r'[1-9][0-9]{0,9}',pid) is not None)
    raw=Path('/proc',pid,'cgroup').read_text('ascii')
    need(raw in ('0::'+MANAGER_CGROUP+'\n','0::'+MANAGER_CGROUP+'/init.scope\n'))


def _manager_session(query,sid):
    # systemd v259 registers user@UID.service's PAM session with class
    # manager (or manager-early), service systemd-user, and no session scope.
    # An arbitrary cN, numeric ID, or same-UID process is NOT sufficient.
    need(MANAGER_ID.fullmatch(sid) is not None)
    row=_props(query('/usr/bin/loginctl','show-session',sid,'--all',*('-p'+k for k in MANAGER_PROPS)),MANAGER_PROPS)
    need(row['Class'] in ('manager','manager-early') and row['State'] in ('online','active','closing')
         and row['Name']==ROLE and row['User']==str(UID) and row['Service']=='systemd-user'
         and row['Remote']=='no' and row['Scope']=='')
    pid=row['Leader'];_manager_kernel(pid)
    unit_keys=('Id','LoadState','ActiveState','ControlGroup','MainPID')
    unit=_props(query('/usr/bin/systemctl','--system','show','--all',*('--property='+k for k in unit_keys),
                      '--',MANAGER_UNIT),unit_keys)
    need(unit=={'Id':MANAGER_UNIT,'LoadState':'loaded','ActiveState':unit['ActiveState'],
               'ControlGroup':MANAGER_CGROUP,'MainPID':pid}
         and unit['ActiveState'] in ('active','deactivating'))
    _manager_kernel(pid)


class ManagerWitness:
    """One actual PAM manager observed at most once, then natural disappearance.

    A known closing manager does not create a thirteenth approved SSH session.
    No different manager, new ID after absence, or missing initial proof can be
    waited on. The exact final user/service/cgroup/session absence still applies.
    """
    def __init__(self):
        self.initialized=False;self.sid=None;self.gone=False;self.user_confirmed=False

    def observe(self,sid,query):
        if not self.initialized:
            if sid is not None:_manager_session(query,sid)
            self.sid=sid;self.initialized=True
        elif sid is not None:
            need(sid==self.sid and not self.gone and self.user_confirmed)
        if sid is None:self.gone=True

    def confirm_user(self,manager,sessions):
        if manager is not None and not self.user_confirmed:
            need(manager==self.sid and manager in sessions)
            self.user_confirmed=True
        return manager is None or self.user_confirmed


def _reader_session_names(rows,boot,targets,witness,query):
    own=set();manager=None;encountered=set()
    for row in rows:
        words=row.split()
        need(len(words)>=3 and re.fullmatch(r'[A-Za-z0-9]{1,16}',words[0]) and words[1].isdigit() and words[0] not in encountered)
        encountered.add(words[0])
        is_reader=words[1]==str(UID) or words[2]==ROLE
        if is_reader:
            need(words[1]==str(UID) and words[2]==ROLE)
            sid=words[0];digest=(boundary.scope_digest(boot,'session-'+sid+'.scope')
                                if re.fullmatch(r'[1-9][0-9]{0,9}',sid) else None)
            if digest in targets:
                need(digest not in own);own.add(digest)
            else:
                need(manager is None and MANAGER_ID.fullmatch(sid) is not None);manager=sid
        elif re.fullmatch(r'[1-9][0-9]{0,9}',words[0]):
            need(boundary.scope_digest(boot,'session-'+words[0]+'.scope') not in targets)
    witness.observe(manager,query)
    return own,manager

def _reader_user(query,boot,targets,manager,witness):
    rows=_rows(query('/usr/bin/loginctl','list-users','--no-legend','--no-pager'),64)
    master=False;reader=False
    for row in rows:
        words=row.split();need(len(words)>=2 and words[0].isdigit())
        if words[1]=='gfctl-lab':master=True
        if words[0]==str(UID) or words[1]==ROLE:
            need(words[:2]==[str(UID),ROLE] and not reader);reader=True
    need(master and not os.path.lexists(LINGER))
    if reader:
        # A known dedicated account may be naturally closing. Failure of this
        # exact query is not an absent result and must not be retried.
        row=_props(query('/usr/bin/loginctl','show-user',str(UID),'-pUID','-pName','-pState','-pLinger','-pSessions'),
                   ('UID','Name','State','Linger','Sessions'))
        need(row['UID']==str(UID) and row['Name']==ROLE and row['Linger']=='no'
             and row['State'] in ('online','active','closing'))
        sessions=row['Sessions'].split()
        need(len(sessions)==len(set(sessions)) and all(x==manager or (
             re.fullmatch(r'[1-9][0-9]{0,9}',x) is not None and
             boundary.scope_digest(boot,'session-'+x+'.scope') in targets) for x in sessions))
        need(witness.confirm_user(manager,sessions))
    else:
        # A first observed manager without its positive user binding is unknown.
        need(witness.confirm_user(manager,()))
    return not reader and manager is None

def _units_inactive(raw):
    rows=raw.split('\n\n');need(len(rows)==len(UNITS))
    docs={}
    for row in rows:
        props=_props(row,('Id','LoadState','ActiveState','SubState'))
        name=props['Id'];need(name in UNITS and name not in docs)
        docs[name]=props
    need(set(docs)==set(UNITS))
    done=True
    for props in docs.values():
        inactive=props['LoadState'] in ('loaded','not-found') and props['ActiveState']=='inactive' and props['SubState']=='dead'
        closing=props['LoadState']=='loaded' and props['ActiveState'] in ('active','deactivating') and props['SubState'] in (
            'active','running','exited','stop','stop-sigterm','stop-sigkill','stop-post','final-sigterm','final-sigkill','dead')
        need(inactive or closing)
        done=done and inactive
    return done

def _dir(path,uid=0):
    s=path.lstat();need(stat.S_ISDIR(s.st_mode) and s.st_uid==uid and not s.st_mode&0o022)
    return path

def _own_scope_inventory(query,boot,targets,witness):
    master=boundary.own_session(query,boot)
    logind=_rows(query('/usr/bin/loginctl','list-sessions','--no-legend','--no-pager'),96)
    target_set=set(targets)
    _,manager=_reader_session_names(logind,boot,target_set,witness,query)
    transient=[x.name for x in _dir(TRANSIENT).iterdir()];need(len(transient)<256)
    physical=[];reader_slice=False
    users=list(_dir(RCG).glob('user-*.slice'));need(len(users)<64)
    for u in users:
        need(re.fullmatch(r'user-[0-9]+\.slice',u.name) is not None);_dir(u)
        ours=u.name==f'user-{UID}.slice';reader_slice|=ours
        for scope in u.glob('session-*.scope'):
            _dir(scope);need(len(physical)<128)
            if boundary.SCOPE_LINE.fullmatch(scope.name):
                digest=boundary.scope_digest(boot,scope.name)
                need((digest in target_set)==ours)
            else:need(not ours)  # unrelated console naming remains in the stock inventory
            physical.append(scope.name)
    absent=sum(boundary.session_absent(boot,master,x,logind,transient,physical) for x in targets)
    return absent,not reader_slice,manager

def _observe(query,boot,targets,witness):
    raw=_boot(boot);targets=set(targets)
    count,slice_absent,manager=_own_scope_inventory(query,raw,targets,witness)
    user_absent=_reader_user(query,raw,targets,manager,witness)
    runtime_absent=not os.path.lexists(RUNTIME)
    if not runtime_absent:_dir(RUNTIME,UID)
    units_inactive=_units_inactive(query('/usr/bin/systemctl','--system','show','--all',
            '--property=Id','--property=LoadState','--property=ActiveState','--property=SubState','--',*UNITS))
    need(_boot(boot)==raw)
    return count,user_absent,slice_absent,runtime_absent,units_inactive

def _receipt(boot,targets,delay):
    return {'kind':KIND,'boot_sha256':q.local_binding('boot',boot),'sessions_sha256':q.sha(q.canon(targets)),
            'session_count':COUNT,'closed':True,'reader_user_absent':True,'reader_slice_absent':True,
            'reader_runtime_absent':True,'reader_units_inactive':True,'delay_us':delay,'production_authorized':False}

def verify_closure(row,boot,targets):
    targets=targets_exact(targets);need(q.match(q.UUID,boot) and type(row) is dict and type(row.get('delay_us')) is int
                                         and 0<=row['delay_us']<=20_000_000 and type(row.get('session_count')) is int)
    exp=_receipt(boot,targets,row['delay_us'])
    need(row==exp and all(row[k] is v for k,v in exp.items() if type(v) is bool))

def await_reader_closure(query,boot,targets,*,now=time.monotonic,sleep=time.sleep):
    # No stock queue observation here. This waits ONLY for the named reader's
    # already observed clean sessions and naturally expiring logind user.
    targets=targets_exact(targets);_boot(boot);delay=_delay(query)
    deadline=now()+min(30.,delay/1_000_000+10.);witness=ManagerWitness()
    for _ in range(60):
        q.need(now()<deadline,'lab-dashboard-own-reader-closure-timeout')
        obs=_observe(query,boot,targets,witness)
        q.need(now()<deadline,'lab-dashboard-own-reader-closure-timeout')
        if obs==(COUNT,True,True,True,True):
            # A different delay configuration is not the measured teardown.
            need(_delay(query)==delay and now()<deadline)
            return _receipt(boot,targets,delay)
        sleep(min(.5,max(0.,deadline-now())))
    raise ValueError('lab-dashboard-own-reader-closure-timeout')
