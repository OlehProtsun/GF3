"""Disposable-VM pre-admission observation only. No acceptance, command retry or process control."""
import os
from pathlib import Path
import re
import stat
import subprocess
import time

# Only these closed, pre-existing native SSH sessions can drain before the first stock check.
SESSION = re.compile(r'session-([1-9][0-9]{0,9})\.scope')
DOCKER = re.compile(r'docker-[a-f0-9]{64}\.scope')
CLASSES = ('session','guard','apt','docker','other')
QUEUE = 'system scheduler transaction active or unknown; no ownership change'
CODES = {
    'pending or unknown at/batch job; no ownership change':'sc-at-entry',
    'pending at/batch spool; no ownership change':'sc-at-spool',
    'transient unit directory changed during admission':'sc-dir-stamp',
    'scheduler inventory changed during inspection':'sc-file-stamp',
    'scheduler path changed during inspection':'sc-path-stamp',
    'scheduler file changed':'sc-file-raced',
    'unknown transient session scope':'sc-session-shape',
}
PRE = ('sc-pre-timeout','sc-pre-changing','sc-pre-shape','sc-pre-unverified','sc-pre-replaced')
# h = quiescence precheck; i = stock scan initial queue; f = its final queue; x = other call.
PATTERN = (r'(?:sc-q-[hifx]-(?:unknown|failed|timeout|io|[0-9]{1,4}(?:-[0-9]{1,4}){4})|'
           + '|'.join((*CODES.values(),*PRE))+')')

def queue_counts(result):
    if result is None:return 'unknown'
    if result.returncode!=0:return 'failed'
    raw=result.stdout
    if type(raw) is not bytes or len(raw)>65536:return 'unknown'
    try:lines=raw.decode('ascii').strip().splitlines()
    except UnicodeError:return 'unknown'
    if lines==['No jobs running.']:lines=[]
    if len(lines)>1024:return 'unknown'
    counts=dict.fromkeys(CLASSES,0)
    for line in lines:
        cells=line.split()
        if len(cells)!=4 or not cells[0].isdecimal() or cells[3] not in ('running','waiting'):return 'unknown'
        unit=cells[1];key='other'
        if SESSION.fullmatch(unit) or re.fullmatch(r'user(?:@|-runtime-dir@)[0-9]+\.service|user-[0-9]+\.slice',unit):key='session'
        elif unit in ('gf3-guard.service','gf3-guard.timer'):key='guard'
        elif unit in ('apt-daily.service','apt-daily-upgrade.service','unattended-upgrades.service'):key='apt'
        elif DOCKER.fullmatch(unit) or unit in ('docker.service','containerd.service'):key='docker'
        counts[key]+=1
    return '-'.join(str(counts[k]) for k in CLASSES)

def refusal(fault):
    """Report what the pinned stock scanner actually saw, not a later observation."""
    msg=str(fault)
    if type(fault) is ValueError and msg in PRE:return msg
    t=fault.__traceback__;stage='x';seen=False;quiet=None
    while t:
        f=t.tb_frame;fn=f.f_code.co_name
        if Path(f.f_code.co_filename).name=='control.py':
            if fn=='_scheduler_inventory_rows':stage='f';seen=True
            if fn=='scheduler_raw_observation_rows':stage='i';seen=True
            if fn=='_quiet_scheduler':quiet=f;seen=True
        elif fn=='_pty_quiet' and Path(f.f_code.co_filename).name=='hosted_pty_boundary.py':stage='h'
        t=t.tb_next
    if not seen:return None
    if quiet is not None:
        if isinstance(fault,subprocess.TimeoutExpired):return 'sc-q-'+stage+'-timeout'
        if isinstance(fault,OSError):return 'sc-q-'+stage+'-io'
        if isinstance(fault,UnicodeError):return 'sc-q-'+stage+'-unknown'
        if msg==QUEUE:return 'sc-q-'+stage+'-'+queue_counts(quiet.f_locals.get('res'))
    return CODES.get(msg)

def check(value,code):
    if not value:raise ValueError(code)

def _point():
    d=Path('/run/systemd/transient')
    def stamp(s):return (s.st_dev,s.st_ino,s.st_mode,s.st_uid,s.st_gid,s.st_nlink,s.st_mtime_ns,s.st_ctime_ns)
    start=stamp(d.lstat());check(stat.S_ISDIR(start[2]) and start[3:5]==(0,0) and not start[2]&0o022,'sc-pre-shape')
    rows={}
    with os.scandir(d) as entries:
        for e in entries:
            check(len(rows)<128,'sc-pre-shape')
            v=stamp(e.stat(follow_symlinks=False))
            if SESSION.fullmatch(e.name):
                check(stat.S_ISREG(v[2]) and v[3:5]==(0,0) and v[5]==1 and not v[2]&0o022,'sc-pre-shape')
            rows[e.name]=v
    check(start==stamp(d.lstat()),'sc-pre-changing')
    return start,rows

def _closing(scope,deadline):
    # Positive same-guest, named SSH/PAM session; an arbitrary session-like name is never enough.
    sid=SESSION.fullmatch(scope)[1];remaining=deadline-time.monotonic()
    check(remaining>0,'sc-pre-timeout')
    fields=('State','Scope','Service','Name','Remote')
    try:
        r=subprocess.run(('/usr/bin/loginctl','--no-pager','show-session',sid,*('--property='+p for p in fields)),
            stdin=subprocess.DEVNULL,stderr=subprocess.DEVNULL,stdout=subprocess.PIPE,cwd='/',
            env={'PATH':os.defpath,'LC_ALL':'C','HOME':'/nonexistent'},timeout=min(1.,remaining))
    except subprocess.TimeoutExpired:raise ValueError('sc-pre-timeout') from None
    except OSError:raise ValueError('sc-pre-unverified') from None
    # If logind lost the session while we sampled, don't infer its identity or approve an effect.
    check(r.returncode==0 and 0<len(r.stdout)<1024,'sc-pre-unverified')
    try:pairs=[line.split('=',1) for line in r.stdout.decode('ascii').splitlines()]
    except UnicodeError:raise ValueError('sc-pre-unverified') from None
    check(len(pairs)==len(fields) and all(len(row)==2 for row in pairs),'sc-pre-unverified')
    values=dict(pairs)
    check(set(values)==set(fields) and values['Scope']==scope,'sc-pre-unverified')
    if values['State'] in ('active','online'):return False
    check(values=={'State':'closing','Scope':scope,'Service':'sshd','Name':'gfctl-lab','Remote':'yes'},'sc-pre-unverified')
    return True

def _settle(quiet,point,closing,now,sleep):
    deadline=now()+4.
    quiet()  # never wait for an observed real queue/spool to disappear
    mark,original=point()
    sessions=[n for n in original if SESSION.fullmatch(n)]
    check(len(sessions)<=16,'sc-pre-shape')
    pending={n for n in sessions if closing(n,deadline)}
    initially=len(pending);last=dict(original);stable=now()
    while True:
        quiet()
        m,rows=point();n=now()
        check(n<deadline,'sc-pre-timeout')
        check(m[:6]==mark[:6] and all(k in last and last[k]==v for k,v in rows.items()),'sc-pre-replaced')
        lost=last.keys()-rows.keys()
        check(lost<=pending and (bool(lost) or m==mark),'sc-pre-changing')
        if lost:pending-=lost;stable=n
        if not pending and n-stable>=.25:
            # Counts are diagnostic only. The caller must still execute the untouched full admission.
            return len(sessions),initially
        mark,last=m,rows;sleep(min(.1,max(0.,deadline-n)))

def _pty_quiet(stock):
    stock._quiet_scheduler(stock.AT_SPOOLS,stock.EMPTY_JOBS,rescue=False)

def pre_terminal(stock):
    try:return _settle(lambda:_pty_quiet(stock),_point,_closing,time.monotonic,time.sleep)
    except OSError as fault:
        # Preserve stock's exact failing queue frame; expose only a constant if the directory disappeared.
        if refusal(fault) is not None:raise
        raise ValueError('sc-pre-unverified') from None
