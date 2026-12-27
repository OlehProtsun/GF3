"""Opt-in single-host MTA outbox. No SMTP account, network client or operation authority."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
from email.message import EmailMessage
from email.policy import SMTP
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import socket
import stat
import subprocess
import time

from gfctl.adapters.installed_identity import trusted_file
from gfctl.adapters.single_host_offsite import MAX_STATUS_AGE, RENEW_LEAD
from gfctl.core.backup_fs import pairs
from gfctl.core.lab import Blocked
from gfctl.monitor_signals import epoch, utc

POLICY = Path('/etc/gfctl-v2/notifications.json')
STATE = Path('/var/lib/gfctl-v2-notify')
RELAY = ('127.0.0.1', 25)  # Existing host MTA only. No DNS, discovery, network credentials or configurable URL.
HOST = re.compile(r'[a-z0-9][a-z0-9.-]{0,62}')
HEX = re.compile(r'[a-f0-9]{64}')
CAP = 131072
MAX_PENDING=64
MAX_RECENT=128
TITLES = {'deploy':'Deploy','backup':'Резервування','missed':'Немає свіжого підтвердження копії','restore':'Пробне відновлення',
          'disk':'Вільний локальний диск','offsite-space':'Запас BX11','gf3':'Стан GF3','guard':'Стан Guard',
          'tls':'Термін HTTPS-сертифіката','weekly':'Перевірена тижнева копія',
          'enrollment':'Строк дозволу backup','gap':'Історія пропусків backup'}
ACTIONS = {'deploy':'Перевірте квитанцію [R], поточний реліз та HTTPS. Не повторюйте невідому операцію.',
           'backup':'Відкрийте [S] → O. Невизначений upload: не повторюйте й не очищайте журнал; дочекайтеся звірки. Не вимикайте старий backup.',
           'weekly':'Перевірте дату останньої відновленої weekly у [S] → O. Не видаляйте тижневі точки.',
           'gap':'Копіювання відновилося після пропуску. Перевірте історію та розклад у [S] → O.',
           'enrollment':'Повторно перевірте межі BX11 і погодьте новий підпис власника; не продовжуйте старе підтвердження автоматично.',
           'missed':'Перевірте розклад та час останньої успішної offsite-копії.',
           'restore':'Перевірте квитанцію restore. Не замінюйте робочу БД.',
           'disk':'Перегляньте [S]. Не видаляйте БД, томи, образи відкату чи копії.',
           'offsite-space':'Перевірте квоту BX11 та прогноз. Не видаляйте weekly.',
           'gf3':'Перевірте [M] → GF3, HTTPS та SQLite.', 'guard':'Відкрийте [M] → Guard і перегляньте запуски.',
           'tls':'Перевірте строк сертифіката через [M].'}
RESULTS = {'alert':'Потребує уваги','recovery':'Відновлено','completed':'Завершено за квитанцією',
           'recorded':'Зафіксовано','refused':'Відмовлено до змін','unknown':'Результат невідомий: не повторюйте'}

def need(ok):
    if not ok: raise ValueError('invalid fixed notification configuration or state')

def host_name():
    host=os.uname().nodename
    need(HOST.fullmatch(host) is not None)
    return host

def policy():
    # No recipient addresses or SMTP credentials in gfctl. A host MTA local alias is provisioned separately.
    if not os.path.lexists(POLICY): return None
    need(os.getuid()==os.geteuid()==0 and stat.S_IMODE(POLICY.lstat().st_mode)==0o600)
    cfg=json.loads(trusted_file(POLICY,1024),object_pairs_hook=pairs)
    need(type(cfg) is dict and cfg.keys()=={'kind','enabled','recipient_alias','cooldown_seconds'} and
         cfg['kind']=='gfctl-local-mail/1' and type(cfg['enabled']) is bool and type(cfg['recipient_alias']) is str
         and re.fullmatch(r'[a-z][a-z0-9-]{0,30}',cfg['recipient_alias']) and type(cfg['cooldown_seconds']) is int
         and 300<=cfg['cooldown_seconds']<=86400)
    return cfg if cfg['enabled'] else None

def new_state(): return {'format':2,'last_gap_end':None,'host':None,'active':{},'recent':[],'queue':[],'last_accepted':None}

def status():
    # Strictly read-only for Diagnostics: no directories, locks, retries or messages here.
    try:
        if policy() is None:return {'state':'disabled'}
        q=checked(json.loads(trusted_file(STATE/'outbox.json',CAP),object_pairs_hook=pairs))
        return {'state':'enabled','pending':len(q['queue']),
                'unknown':sum(row['phase'] in ('sending','ambiguous') for row in q['queue']),
                'last_mta_accepted_utc':utc(q['last_accepted']) if q['last_accepted'] else None}
    except (OSError,ValueError,TypeError,KeyError,Blocked,RecursionError):return {'state':'unknown'}


def checked_event(e):
    standard={'id','host','topic','state','when','sha','duration_s','request'}
    need(type(e) is dict and set(e) in (standard,standard|{'gap'})
         and type(e['id']) is str and HEX.fullmatch(e['id']) and type(e['host']) is str and HOST.fullmatch(e['host'])
         and e['topic'] in TITLES and e['state'] in RESULTS and type(e['when']) is int and 0<e['when']<2**32
         and (e['sha'] is None or type(e['sha']) is str and re.fullmatch('[a-f0-9]{40}',e['sha']))
         and (e['request'] is None or type(e['request']) is str and re.fullmatch('[a-f0-9]{32}',e['request']))
         and (e['duration_s'] is None or type(e['duration_s']) is int and 0<=e['duration_s']<=604800))
    if e['topic']=='gap':
        gap=e.get('gap')
        need(e['state']=='recorded' and type(gap) is list and len(gap)==3 and
             all(type(t) is int and 0<t<2**32 for t in gap) and gap[0]<gap[1]<=e['when'] and
             gap[2]==gap[1]//3600-gap[0]//3600-1)
    else:need('gap' not in e and e['state']!='recorded')
    return e

def checked(doc):
    if type(doc) is dict and type(doc.get('format')) is int and doc['format']==1 and doc.keys()==new_state().keys()-{'last_gap_end'}:
        doc=dict(doc,format=2,last_gap_end=None) # never lose existing queued, ambiguous or accepted events
    need(type(doc) is dict and doc.keys()==new_state().keys() and type(doc['format']) is int and doc['format']==2
         and (doc['last_gap_end'] is None or type(doc['last_gap_end']) is int and 0<doc['last_gap_end']<2**32)
         and (doc['host'] is None or type(doc['host']) is str and HOST.fullmatch(doc['host']))
         and type(doc['active']) is dict and doc['active'].keys()<=TITLES.keys()-{'deploy','gap'}
         and all(type(t) is int and 0<t<2**32 for t in doc['active'].values())
         and type(doc['recent']) is list and len(doc['recent'])<=MAX_RECENT
         and all(type(k) is str and HEX.fullmatch(k) for k in doc['recent'])
         and type(doc['queue']) is list and len(doc['queue'])<=MAX_PENDING
         and (doc['last_accepted'] is None or type(doc['last_accepted']) is int and 0<doc['last_accepted']<2**32))
    for q in doc['queue']:
        need(type(q) is dict and q.keys()=={'event','phase','next'} and q['phase'] in ('queued','sending','ambiguous')
             and type(q['next']) is int and 0<=q['next']<2**32)
        checked_event(q['event']);need(q['event']['host']==doc['host'])
    return doc

@contextmanager
def store(root,uid=0):
    """Fixed private system directory in use; tests supply a distinct private directory."""
    if uid==0:
        for p in (root,*root.parents):
            st=p.lstat();need(st.st_uid==0 and stat.S_ISDIR(st.st_mode) and not st.st_mode&0o022)
    st=root.lstat();need(stat.S_ISDIR(st.st_mode) and st.st_uid==uid and stat.S_IMODE(st.st_mode)==0o700)
    base=os.open(root,os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
    flags=os.O_NOFOLLOW|os.O_CLOEXEC|os.O_NONBLOCK
    def owned(fd,limit):
        s=os.fstat(fd);need(s.st_uid==uid and stat.S_ISREG(s.st_mode) and stat.S_IMODE(s.st_mode)==0o600 and
                           s.st_nlink==1 and s.st_size<=limit)
    try:
        lock=os.open('outbox.lock',os.O_RDWR|os.O_CREAT|flags,0o600,dir_fd=base)
        try:
            owned(lock,0);fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            try: fd=os.open('outbox.json',os.O_RDONLY|flags,dir_fd=base)
            except FileNotFoundError: doc=new_state()
            else:
                with os.fdopen(fd,'rb') as f:
                    owned(fd,CAP); doc=checked(json.loads(f.read(CAP+1),object_pairs_hook=pairs))
            def save():
                b=json.dumps(checked(doc),sort_keys=True,separators=(',',':'),allow_nan=False).encode('ascii');need(len(b)<=CAP)
                name='.notify-'+secrets.token_hex(8)
                fd=os.open(name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|flags,0o600,dir_fd=base)
                try:
                    with os.fdopen(fd,'wb') as f: f.write(b);f.flush();os.fsync(f.fileno())
                    os.replace(name,'outbox.json',src_dir_fd=base,dst_dir_fd=base);os.fsync(base)
                finally:
                    try:os.unlink(name,dir_fd=base)
                    except FileNotFoundError: pass
            yield doc, save
        finally: os.close(lock)
    finally:os.close(base)

def event(host,topic,status,now,key,*,sha=None,request=None,duration=None,gap=None):
    ident=hashlib.sha256(f'gfctl-mail-v1:{host}:{topic}:{status}:{key}'.encode('ascii')).hexdigest()
    return checked_event({'id':ident,'topic':topic,'state':status,'host':host,'when':now,
                          'sha':sha,'request':request,'duration_s':duration}|({'gap':gap} if gap is not None else {}))

def put(doc,e,*,backpressure=False):
    checked_event(e)
    if doc['host'] is None:doc['host']=e['host']
    need(doc['host']==e['host'])
    if e['id'] in doc['recent'] or any(q['event']['id']==e['id'] for q in doc['queue']): return False
    if len(doc['queue'])>=MAX_PENDING:
        if backpressure:return None   # no acknowledgement: active incident/ledger gap remains eligible
        raise ValueError('notification queue full')
    doc['queue'].append({'event':e,'phase':'queued','next':0});return True

def incidents(doc,checks,host,now,cooldown):
    need(doc['host'] in (None,host))
    changed=False
    for topic,bad in checks.items():
        need(topic in TITLES and topic not in ('deploy','gap') and (bad is None or type(bad) is bool))
        if bad is None: continue # Missing evidence is not a recovery, failure or zero.
        last=doc['active'].get(topic)
        if bad and (last is None or now>=last+cooldown):
            if any(q['event']['topic']==topic and q['event']['state']=='alert' for q in doc['queue']): continue
            if put(doc,event(host,topic,'alert',now,now),backpressure=True):
                doc['active'][topic]=now;changed=True
        elif not bad and last is not None and now>=last:
            if put(doc,event(host,topic,'recovery',now,last),backpressure=True):
                del doc['active'][topic];changed=True
    return changed

def render(e,alias):
    # Only bounded, schema-checked fields; no raw journal, exception, mail address, employee or DB data.
    checked_event(e); m=EmailMessage(policy=SMTP)
    m['To']=alias; m['From']='gfctl'; m['Message-ID']=f"<{e['id']}@gfctl.local>"
    m['Date']=datetime.fromtimestamp(e['when'],tz=timezone.utc)
    title=TITLES[e['topic']]; status=RESULTS[e['state']]
    m['Subject']=f"GF3 · {e['host']} · {title}: {status}"
    lines=[f"GF3 / {e['host']}",utc(e['when']),f'{title}: {status}']
    if 'gap' in e:
        a,b,count=e['gap'];lines.append(f"Між {utc(a)} і {utc(b)} UTC пропущено годинних точок: {count}.")
    if e['sha']:lines.append('SHA: '+e['sha'])
    if e['request']:lines.append('ID: '+e['request'])
    if e['duration_s'] is not None:lines.append(f"Від підтвердження у меню: {e['duration_s']} с (не простій).")
    lines.append(ACTIONS[e['topic']]);m.set_content('\n'.join(lines),cte='base64');return m.as_bytes()

def _submit(sock,alias,blob,until):
    """Fixed ASCII SMTP dialogue, bounded multi-line replies and one absolute I/O deadline."""
    need(type(alias) is str and re.fullmatch('[a-z][a-z0-9-]{0,30}',alias) and type(blob) is bytes
         and 0<len(blob)<=8192 and blob.isascii() and blob.endswith(b'\r\n'))
    pending=b''; submitted=False
    def timeout():
        left=until-time.monotonic()
        if left<=0:raise TimeoutError()
        sock.settimeout(left)
    def reply():
        nonlocal pending
        code=None
        for _ in range(8):
            while b'\r\n' not in pending:
                timeout();part=sock.recv(512)
                if not part or len(pending)+len(part)>1024:raise ValueError('invalid MTA response')
                pending+=part
            line,pending=pending.split(b'\r\n',1)
            if len(line)>510:raise ValueError('oversized MTA response')
            m=re.fullmatch(rb'([0-9]{3})([ -])[ -~]*',line)
            if not m or (code is not None and m[1]!=code):raise ValueError('invalid MTA code')
            code=m[1]
            if m[2]==b' ':
                if pending:raise ValueError('unsolicited MTA response')
                return int(code)
        raise ValueError('unbounded MTA continuation')
    try:
        if reply()!=220:return 'deferred'
        for command,allowed in ((b'HELO localhost',{250}),(b'MAIL FROM:<gfctl@localhost>',{250}),
                      (b'RCPT TO:<'+alias.encode('ascii')+b'>',{250,251}),(b'DATA',{354})):
            timeout();sock.sendall(command+b'\r\n')
            if reply() not in allowed:return 'deferred'
        timeout();submitted=True;sock.sendall(re.sub(rb'(?m)^\.',b'..',blob)+b'.\r\n')
        result=reply()
        return 'accepted' if result==250 else 'deferred' if 400<=result<=599 else 'unknown'
    except (OSError,ValueError):return 'unknown' if submitted else 'deferred'


def send(alias,blob):
    until=time.monotonic()+3
    try:
        with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as sock:
            sock.settimeout(3);sock.connect(RELAY)
            return _submit(sock,alias,blob,until)
    except OSError:return 'deferred'


def drain(doc,save,alias,now,transport=send):
    q=next((x for x in doc['queue'] if x['phase']=='queued' and x['next']<=now),None)
    if q is None: return 'idle'
    data=render(q['event'],alias)
    q['phase']='sending';save()  # A crash/timeout after local acceptance cannot cause blind resubmission.
    try: result=transport(alias,data)
    except (OSError,ValueError): result='deferred' # exec/provisioning error; no remote exception text.
    except subprocess.TimeoutExpired:result='unknown'
    if result=='accepted':
        doc['recent']=(doc['recent']+[q['event']['id']])[-MAX_RECENT:];doc['queue'].remove(q);doc['last_accepted']=now
    elif result=='deferred': q.update(phase='queued',next=now+300)
    else: q.update(phase='ambiguous',next=0)
    save();return result

def fresh_status(off,now):
    if (type(off) is not dict or off.get('state') not in ('ok','warning','hold') or
        off.get('reason')=='stale-observation'):return False
    age=epoch(off.get('observed_utc'))
    return age is not None and 0<=now-age<=MAX_STATUS_AGE


def checks(signals,off,now):
    def v(name):
        from gfctl.monitor_signals import sample
        rec=sample(name,signals.get(name),now)
        return rec['value'] if rec['quality']=='fresh' else None
    vals=[v(k) for k in ('https_reachable','gf3_db_health','private_health')]
    g=v('guard_details'); guard=None
    if type(g) is dict and g.get('journal')=='available' and g['runs']:
        row=g['runs'][0]; age=epoch(row['at']); outcome=row['outcome']
        if age is not None and 0<=now-age<=900 and outcome in ('failed','completed'):
            guard=outcome=='failed'
    if v('guard_service_state')=='failed' or v('guard_cycle')=='failed': guard=True
    free=v('disk_free_percent'); tls=v('tls_remaining_days')
    fresh_off=fresh_status(off,now)
    miss=off.get('missed_hours') if fresh_off else None
    rs=off.get('reason') if fresh_off else None
    # If some other scheduled tick still runs mail but the admitted backup worker stopped publishing, report
    # absent confirmation, never an invented repository failure. A never-enrolled/missing receipt is unknown.
    stale=(type(off) is dict and off.get('reason')=='stale-observation' and
           (observed:=epoch(off.get('observed_utc'))) is not None and now-observed>7200 and
           bool(off.get('pending_upload') or off.get('last_success_utc') or off.get('enrollment_expires_utc')))
    week=epoch(off.get('weekly_deadline_utc')) if fresh_off else None
    expires=epoch(off.get('enrollment_expires_utc')) if fresh_off else None
    verified=epoch(off.get('last_verified_weekly_utc')) if fresh_off else None
    return {'weekly':True if week is not None and now>=week else
                     False if week is not None and verified is not None and off.get('state')!='hold' else None,
            'enrollment':True if expires is not None and expires-now<=RENEW_LEAD.total_seconds() else
                         False if expires is not None and off.get('state')!='hold' else None,
            'disk': free<=10 if free is not None else None,
            'tls':tls<=14 if tls is not None else None,'guard':guard,
            'gf3':True if 'fail' in vals or v('app_state')=='stopped' else False if vals==['ok']*3 else None,
            'missed':True if stale else miss>0 if type(miss) is int and miss>=0 else None,
            'offsite-space':off['high_water'] if fresh_off and type(off.get('high_water')) is bool else None,
            'backup':True if rs in ('backup-failed','offsite-unavailable','capacity-hold','unresolved-operation') else None,
            'restore':True if rs=='restore-failed' else None}

def historical_gap(doc,off,host,now):
    if not fresh_status(off,now):return False
    g=off.get('last_gap')
    if type(g) is not dict:return False
    start,end=epoch(g.get('after_utc')),epoch(g.get('resumed_utc'))
    if start is None or end is None:return False
    a,b=int(start),int(end);count=g.get('missing_slots')
    need(0<a<b<=now and type(count) is int and count>0 and count==b//3600-a//3600-1)
    if b<=(doc['last_gap_end'] or 0):return False
    # The durable watermark is committed with the queued notification, not at delivery. Retain across restarts
    # and eviction of old message IDs. This is measured history, NOT a continuing outage or another recovery.
    accepted=put(doc,event(host,'gap','recorded',now,f'{a}:{b}',gap=[a,b,count]),backpressure=True)
    if accepted is None:return False  # saturated; a future observation can still enqueue this durable gap
    doc['last_gap_end']=b;return True


def tick(signals,off,*,wall=None):
    """One opt-in tick on the existing observer schedule; no wait/retry in a transaction."""
    try:
        cfg=policy()
        if not cfg:return 'disabled'
        now=int(time.time() if wall is None else wall); host=host_name()
        with store(STATE) as (doc,save):
            need(doc['host'] in (None,host))
            # Make progress even if new observations would overflow a full queue. Drain at most ONE
            # deliverable item. Ambiguous/sending entries are neither removed nor re-submitted.
            had_ready=any(q['phase']=='queued' and q['next']<=now for q in doc['queue'])
            sent=drain(doc,save,cfg['recipient_alias'],now) if had_ready and len(doc['queue'])>=MAX_PENDING-len(TITLES) else None
            live=checks(signals,off,now)
            if live['weekly'] is False and 'weekly' in doc['active']:
                # Merely moving a signed schedule, clearing a HOLD or restoring a nonweekly point is not recovery.
                verified=epoch(off.get('last_weekly_restore_utc'))
                if verified is None or not doc['active']['weekly']<verified<=now:live['weekly']=None
            changed=incidents(doc,live,host,now,cfg['cooldown_seconds'])
            for topic,stamp in (('backup','last_success_utc'),('restore','last_restore_utc')):
                proof = epoch(off.get(stamp))
                if (topic in doc['active'] and proof is not None and doc['active'][topic]<proof<=now
                    and off.get('state')=='ok' and fresh_status(off,now)):
                    changed=incidents(doc,{topic:False},host,now,cfg['cooldown_seconds']) or changed
            changed=historical_gap(doc,off,host,now) or changed
            if changed:save()
            return sent if sent is not None else drain(doc,save,cfg['recipient_alias'],now)
    except (OSError,ValueError,TypeError,KeyError,Blocked,RecursionError): return 'notification-error'

def deploy(request,sha,result,elapsed=None):
    """Local enqueue only; the transaction result is never changed by notification errors."""
    if result not in ('release-completed','deploy-recovered','refused-before-live-intent','unknown'):return 'no-notification'
    try:
        cfg=policy()
        if not cfg:return 'disabled'
        phase={'release-completed':'completed','deploy-recovered':'recovery','refused-before-live-intent':'refused','unknown':'unknown'}[result]
        e=event(host_name(),'deploy',phase,int(time.time()),request,sha=sha,request=request,duration=elapsed)
        with store(STATE) as (doc,save):
            if put(doc,e):save()
        return 'queued'
    except (OSError,ValueError,TypeError,KeyError,Blocked,RecursionError):return 'notification-error'


def scheduled_tick():
    """Called only by an explicitly provisioned stock-slot-verified local scheduler. No new daemon."""
    try:
        if policy() is None: return 'disabled'
        from gfctl.adapters import operator_summary as summary
        from gfctl.adapters.monitor_sources import reading
        off=summary.offsite_status(); signals={}
        # Absence of one source must not prevent delivery of an earlier queued event.
        try:
            boot=summary.boot_id(); machine=summary.machine_binding(trusted_file(summary.workload.MACHINE,64))
            signals=summary.workload.read(now=time.time(),machine=machine,boot=boot)
            if not signals:
                signals={**summary.workload.capture(),**summary.workload.single_host_guard.capture(boot)}
            if boot!=summary.boot_id(): signals={}
        except summary.workload.FAIL:signals={}
        try:
            fs=os.statvfs('/')
            if fs.f_blocks>0 and 0<=fs.f_bavail<=fs.f_blocks:
                signals['disk_free_percent']=reading(100*fs.f_bavail/fs.f_blocks,time.time())
        except OSError: pass
        return tick(signals,off)
    except (OSError,ValueError,TypeError,KeyError,Blocked,RecursionError):return 'notification-error'
