"""Disposable-VM pre-admission observation only. No acceptance, command retry or process control."""
import base64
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

QUEUE_DETAIL_KIND='LAB_STOCK_QUEUE_OBSERVED/1'
QUEUE_DETAIL_CODE=re.compile(r'sc-q-[hifx]-([0-9]{1,4}(?:-[0-9]{1,4}){4})')
QUEUE_DETAIL_MARKER=rb'LAB_NATIVE_QUEUE_DETAIL ([A-Za-z0-9+/=]{1,16384}) END'
JOB_TYPES=('start','stop','reload','restart','verify-active','nop','try-restart','reload-or-start','try-reload')
UNIT_SUFFIXES=('service','scope','slice','mount','automount','timer','socket','target','device','path','swap','other')
KNOWN_UNITS={'gfctl-owner-lab-pending.service':'deliberate-LAB-negative',
             'gfctl-v2-workload-mirror.service':'stock-mirror',
             'gfctl-offsite-backup.service':'stock-offsite-service',
             'gfctl-offsite-backup.timer':'stock-offsite-timer',
             'gf3-guard.service':'stock-Guard-service','gf3-guard.timer':'stock-Guard-timer'}

def _queue_row_class(unit):
    if SESSION.fullmatch(unit) or re.fullmatch(r'user(?:@|-runtime-dir@)[0-9]+\.service|user-[0-9]+\.slice',unit):return 'session'
    if unit in ('gf3-guard.service','gf3-guard.timer'):return 'guard'
    if unit in ('apt-daily.service','apt-daily-upgrade.service','unattended-upgrades.service'):return 'apt'
    if DOCKER.fullmatch(unit) or unit in ('docker.service','containerd.service'):return 'docker'
    return 'other'

def checked_queue_detail(row,code):
    import qualification as q
    check(type(code) is str and QUEUE_DETAIL_CODE.fullmatch(code) is not None,'lab-stock-queue-detail-code')
    check(q.shape(row,'kind refusal rows rows_sha256 production_authorized contains_raw_output')
          and row['kind']==QUEUE_DETAIL_KIND and row['refusal']==code
          and row['production_authorized'] is row['contains_raw_output'] is False
          and type(row['rows']) is list and 0<len(row['rows'])<=32
          and q.match(q.H64,row['rows_sha256']),'lab-stock-queue-detail-shape')
    known={q.sha(u.encode('ascii')):label for u,label in KNOWN_UNITS.items()}
    job_hashes={q.sha(t.encode('ascii')):t for t in JOB_TYPES};counts=dict.fromkeys(CLASSES,0);ids=set()
    for entry in row['rows']:
        check(q.shape(entry,'unit_sha256 job_id_sha256 job_type job_type_sha256 state unit_class unit_suffix known_origin')
              and all(q.match(q.H64,entry[k]) for k in ('unit_sha256','job_id_sha256','job_type_sha256'))
              and entry['job_type']==job_hashes.get(entry['job_type_sha256'],'unknown')
              and entry['state'] in ('running','waiting') and entry['unit_class'] in CLASSES
              and entry['unit_suffix'] in UNIT_SUFFIXES and entry['known_origin']==known.get(entry['unit_sha256'])
              and entry['job_id_sha256'] not in ids,'lab-stock-queue-detail-row')
        ids.add(entry['job_id_sha256']);counts[entry['unit_class']]+=1
    check('-'.join(str(counts[k]) for k in CLASSES)==QUEUE_DETAIL_CODE.fullmatch(code)[1]
          and q.sha(q.canon(row['rows']))==row['rows_sha256'],'lab-stock-queue-detail-inventory')
    return row

def queue_detail_from_result(result,code):
    import qualification as q
    match=QUEUE_DETAIL_CODE.fullmatch(code) if type(code) is str else None
    if match is None or queue_counts(result)!=match[1]:return None
    rows=result.stdout.decode('ascii').strip().splitlines()
    if rows==['No jobs running.'] or not 0<len(rows)<=32:return None
    entries=[]
    for line in rows:
        job,unit,kind,state=line.split()
        if not (len(job)<=16 and 0<len(unit)<=255 and 0<len(kind)<=64):return None
        suffix=unit.rsplit('.',1)[-1] if '.' in unit else 'other'
        entries.append({'unit_sha256':q.sha(unit.encode('ascii')),'job_id_sha256':q.sha(job.encode('ascii')),
                        'job_type':kind if kind in JOB_TYPES else 'unknown','job_type_sha256':q.sha(kind.encode('ascii')),
                        'state':state,'unit_class':_queue_row_class(unit),'unit_suffix':suffix if suffix in UNIT_SUFFIXES else 'other',
                        'known_origin':KNOWN_UNITS.get(unit)})
    return checked_queue_detail({'kind':QUEUE_DETAIL_KIND,'refusal':code,'rows':entries,'rows_sha256':q.sha(q.canon(entries)),
                                 'production_authorized':False,'contains_raw_output':False},code)

def queue_observation(fault):
    # Reuse the identical original exception frame, never sample queues anew.
    # An unavailable/malformed record leaves the original stock refusal intact.
    try:
        code=refusal(fault);frames=[];t=fault.__traceback__
        while t:
            f=t.tb_frame
            if Path(f.f_code.co_filename).name=='control.py' and f.f_code.co_name=='_quiet_scheduler':frames.append(f)
            t=t.tb_next
        if len(frames)!=1:return None
        return queue_detail_from_result(frames[0].f_locals.get('res'),code)
    except Exception:return None

def emit_queue_detail(fault):
    import qualification as q
    try:
        row=queue_observation(fault)
        if row is not None:print('LAB_NATIVE_QUEUE_DETAIL '+base64.b64encode(q.canon(row)).decode('ascii')+' END',flush=True)
    except Exception:pass  # Never replace the original refusal.

def decode_queue_detail(raw,code):
    import qualification as q
    try:
        if type(raw) not in (bytes,bytearray) or len(raw)>=2<<20:return None
        parts=re.findall(QUEUE_DETAIL_MARKER,raw)
        if len(parts)!=1:return None
        return checked_queue_detail(q.record(base64.b64decode(parts[0],validate=True)),code)
    except Exception:return None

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

# A single fixed non-PTY SSH shell replaces two consecutive fixture transports; no new signer or command selector.
POST_VIEW_COMMAND=('/usr/bin/sudo -n /usr/bin/python3 -I -S -B /run/gfctl-v1-fixture/qualification/hosted_guest.py'
                   ' && exec /usr/bin/sudo -n /usr/bin/python3 -I -S -B /run/gfctl-v1-fixture/qualification/hosted_owner_guest.py post-view-basis')
POST_VIEW_KIND='LAB_PRECOMMISSION_VIEW_READBACK/1'
FACTS_RECORDS={'topology.json','topology.json.sig','approval.json','approval.json.sig'}

def post_view_transport(ssh,payload,parse):
    """The first existing command stages four witness facts. The second is read-only and runs once, only on success."""
    check(type(payload) is bytes and 0<len(payload)<=65536,'lab-owner-post-view-not-facts-only')
    req=parse(payload)
    check(req.get('action')=='records' and type(req.get('records')) is dict and set(req['records'])==FACTS_RECORDS,
          'lab-owner-post-view-not-facts-only')
    result=ssh(POST_VIEW_COMMAND,stdin=payload,limit=60,check=False)
    wire=result.stdout
    ok={'count':4,'production_authorized':False,'result':'LAB_RECORDS_STAGED'}
    if result.returncode:
        code='lab-owner-post-view-transport-failed'
        if result.returncode==3 and type(wire) is bytes and 0<len(wire)<32768 and wire.endswith(b'\n'):
            try:
                staged,denied=(parse(p) for p in wire[:-1].split(b'\n'));tag=denied.get('effect_site')
                if staged==ok and denied.get('kind')=='LAB_OWNER_REFUSED' and denied.get('production_authorized') is False and type(tag) is str and re.fullmatch(PATTERN,tag):
                    code='lab-owner-post-view-'+tag
            except (TypeError,ValueError,UnicodeError,AttributeError):pass
        raise ValueError(code)  # a failed command never returns any receipt or triggers another observation
    check(type(wire) is bytes and 0<len(wire)<32768 and wire.endswith(b'\n'),'lab-owner-post-view-response-incomplete')
    parts=wire[:-1].split(b'\n')
    check(len(parts)==2,'lab-owner-post-view-response-incomplete')
    try:first,second=(parse(p) for p in parts)
    except (TypeError,ValueError,UnicodeError):raise ValueError('lab-owner-post-view-response-incomplete') from None
    check(first==ok and type(first['count']) is int
          and first['production_authorized'] is False,'lab-owner-post-view-facts-not-confirmed')
    check(second.get('kind')==POST_VIEW_KIND and type(second.get('basis')) is dict and 'scheduler_refusal' in second,
          'lab-owner-post-view-response-incomplete')
    return second

def observe_scheduler(stock,observe,diagnostic=None):
    """The pre-existing negative-path semantics stay unchanged; side-channel only reports the exact observed refusal."""
    try:return observe(stock)
    except stock.Refused as fault:
        if diagnostic is not None:diagnostic.append(refusal(fault) or 'sc-unclassified')
        return None

def custody_observation(basis,expected,reason):
    observed=basis['scheduler_sha256']
    check(type(expected) is str and re.fullmatch(r'[0-9a-f]{64}',expected),'lab-owner-post-view-invalid-expected')
    present=type(observed) is str and re.fullmatch(r'[0-9a-f]{64}',observed) is not None
    check((present and reason is None) or (observed is None and type(reason) is str and
          (reason=='sc-unclassified' or re.fullmatch(PATTERN,reason))),'lab-owner-post-view-invalid-observation')
    return {'scheduler_present':present,'scheduler_matches_mirror':observed==expected,'scheduler_refusal':reason,
            'publication_absent':basis['publication_sha256'] is None,'ledger_absent':basis['ledger_sha256'] is None}

# Physically proven independent-session closure, not scheduler admission.
SESSION_MARKER=rb"LAB_PTY_SCOPE_([a-f0-9]{64})_END"
SCOPE_LINE=re.compile(r"session-([1-9][0-9]{0,9})\.scope(?:\.d)?")
BOOT_LINE=re.compile(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}\n")
CLOSURE_KIND="LAB_OWN_PTY_CLOSURE/1"


def scope_digest(boot,scope):
    import qualification as q
    check(BOOT_LINE.fullmatch(boot) and SCOPE_LINE.fullmatch(scope),"lab-own-pty-identity")
    return q.sha((boot+scope).encode("ascii"))


def session_digest(cgroup,properties,boot):
    m=re.fullmatch(r"0::/user\.slice/user-([0-9]+)\.slice/session-([1-9][0-9]{0,9})\.scope\n",cgroup)
    check(m is not None,"lab-own-pty-identity")
    uid,sid=m.groups();pairs=[p.split("=",1) for p in properties.splitlines()]
    check(len(pairs)==6 and all(len(row)==2 for row in pairs),"lab-own-pty-identity")
    props=dict(pairs)
    check(props.get("State") in ("online","active") and props=={"State":props["State"],"Scope":"session-"+sid+".scope",
          "User":uid,"Name":"gfctl-lab","Service":"sshd","Remote":"yes"},"lab-own-pty-identity")
    return scope_digest(boot,props["Scope"])


def own_session(query,boot):
    raw=Path("/proc/self/cgroup").read_text("ascii")
    m=re.fullmatch(r"0::/user\.slice/user-([0-9]+)\.slice/session-([1-9][0-9]{0,9})\.scope\n",raw)
    check(m is not None,"lab-own-pty-identity")
    return session_digest(raw,query("/usr/bin/loginctl","show-session",m[2],"-p","Name","-p","Service",
                    "-p","Remote","-p","Scope","-p","User","-p","State"),boot)


def session_absent(boot,master,target,logind,transient,physical):
    check(re.fullmatch(r"[a-f0-9]{64}",target) and re.fullmatch(r"[a-f0-9]{64}",master) and
          master!=target and all(len(x)<n for x,n in ((logind,96),(transient,256),(physical,128))),
          "lab-own-pty-absence-unverified")
    names=[]
    for row in logind:
        cols=row.split();check(bool(cols) and re.fullmatch(r"[A-Za-z0-9]{1,16}",cols[0]),"lab-own-pty-absence-unverified")
        if cols[0].isdigit():names.append("session-"+cols[0]+".scope")
    # Positive same-master visibility in every source makes an unavailable/empty inventory
    # distinguishable from the genuine disappearance of the known separate PTY.
    inventories=[]
    for source in (names,transient,physical):
        entries={scope_digest(boot,"session-"+m[1]+".scope") for x in source if (m:=SCOPE_LINE.fullmatch(x))}
        check(master in entries,"lab-own-pty-absence-unverified")
        inventories.append(entries)
    return all(target not in entries for entries in inventories)


def observed_absence(query,boot,target):
    master=own_session(query,boot)
    logind=query("/usr/bin/loginctl","list-sessions","--no-legend","--no-pager").splitlines()
    transient=list(Path("/run/systemd/transient").iterdir())
    users=Path("/sys/fs/cgroup/user.slice")
    check(users.is_dir() and not users.is_symlink(),"lab-own-pty-absence-unverified")
    slices=list(users.glob("user-*.slice"));check(len(slices)<64,"lab-own-pty-absence-unverified")
    physical=[]
    for u in slices:
        check(not u.is_symlink() and u.is_dir() and re.fullmatch(r"user-[0-9]+\.slice",u.name),"lab-own-pty-absence-unverified")
        physical.extend(u.glob("session-*.scope"))
        check(len(physical)<128,"lab-own-pty-absence-unverified")
    return session_absent(boot,master,target,logind,[x.name for x in transient],[x.name for x in physical])


def terminal_scope(raw):
    scopes=re.findall(SESSION_MARKER,raw)
    check(len(scopes)==1,"lab-own-pty-identity-unverified")
    return scopes[0].decode("ascii")


def await_own_closure(read,sid,boot,now=time.monotonic,sleep=time.sleep):
    deadline=now()+6.
    for _ in range(24):
        check(now()<deadline,"lab-own-pty-closure-timeout")
        row=read(sid)
        check(type(row) is dict and row.get("kind")==CLOSURE_KIND and row.get("sid")==sid and
              row.get("boot_sha256")==boot and type(row.get("absent")) is bool,
              "lab-own-pty-absence-unverified")
        check(now()<deadline,"lab-own-pty-closure-timeout")
        if row["absent"]:return
        sleep(min(.25,deadline-now()))
    raise ValueError("lab-own-pty-closure-timeout")


BASIS_KIND="LAB_OWNER_SIGNING_BASIS_READBACK/1"
BASIS_FIELDS={"kind","source","console","programs_sha256","layout_sha256","dashboard_marker_sha256",
              "storage_challenge_sha256","scheduler_sha256","scheduler_domain","startup_identity_sha256",
              "workload","ledger_sha256","publication_sha256","menu_journal_sha256","stock_production_entry_denied",
              "production_authorized","canonical_ci_authorized","release_effect_authorized","same_host_lab_only"}


def basis_report(basis,reason):
    # Only canonical per-field hashes or actual null; never raw workload, console,
    # ledger, paths, credentials or scheduler rows. Signature still covers full basis.
    import qualification as q
    check(type(basis) is dict and set(basis)==BASIS_FIELDS,"lab-owner-basis-observation-shape")
    vector={k:q.sha(q.canon(v)) if v is not None else None for k,v in basis.items()}
    return checked_report({"fields":vector,"scheduler_refusal":reason})


def checked_report(row):
    check(type(row) is dict and set(row)=={"fields","scheduler_refusal"} and type(row["fields"]) is dict and
          set(row["fields"])==BASIS_FIELDS and all(v is None or (type(v) is str and re.fullmatch(r"[a-f0-9]{64}",v)) for v in row["fields"].values()),
          "lab-owner-basis-observation-shape")
    reason=row["scheduler_refusal"]
    check((row["fields"]["scheduler_sha256"] is not None and reason is None) or
          (row["fields"]["scheduler_sha256"] is None and type(reason) is str and
           (reason=="sc-unclassified" or re.fullmatch(PATTERN,reason))),"lab-owner-basis-observation-shape")
    return row


def basis_delta(expected,observed):
    a=checked_report(expected);b=checked_report(observed);states={}
    for k in sorted(BASIS_FIELDS):
        old,new=a["fields"][k],b["fields"][k]
        states[k]="same" if old==new else "expected-null" if old is None else "observed-null" if new is None else "changed"
    return {"field_state":states,"expected_scheduler_refusal":a["scheduler_refusal"],"observed_scheduler_refusal":b["scheduler_refusal"],
            "complete":False,"contains_raw_output":False,"production_authorized":False}

# Host planning only: reserve a known future natural Guard interval *before*
# offering a new signed LAB operation. Never retry a refused scheduler or effect.
GUARD_WINDOW_KIND="LAB_NATURAL_GUARD_WINDOW/1"


def guard_window(read,quiet,readback,boot,needed,*,distinct_from=None,allow_wait=True,
                 now=time.monotonic,sleep=time.sleep):
    def point():
        start=now();row=read();end=now()
        check(type(row) is dict and row.get("kind")==GUARD_WINDOW_KIND and row.get("boot")==boot and
              row.get("autostart_verified") is row.get("service_idle") is row.get("timer_waiting") is True
              and type(row.get("successful_run")) is str and re.fullmatch(r"[a-f0-9]{32}",row["successful_run"])
              and type(row.get("guard_sha256")) is str and re.fullmatch(r"[a-f0-9]{64}",row["guard_sha256"])
              and all(type(row.get(k)) is int for k in ("sample_us","next_us","trigger_us","accuracy_us"))
              and 0<row["trigger_us"]<=row["sample_us"]<row["next_us"]
              and 0<=row["accuracy_us"]<=60_000_000 and 0<row["next_us"]-row["sample_us"]<=360_000_000,
              "lab-natural-Guard-window-unverified")
        span=(row["next_us"]-row["sample_us"])/1_000_000
        # The guest sample happened after request start; subtract transport age
        # rather than assuming clocks are synchronized.
        return row,start,end,span-(end-start)
    check(type(needed) is int and 30<=needed<=180 and (distinct_from is None or
          (type(distinct_from) is str and re.fullmatch(r"[a-f0-9]{32}",distinct_from))),"lab-natural-Guard-window-invalid-budget")
    first,start,end,remaining=point()
    need_new=distinct_from is not None and first["successful_run"]==distinct_from
    if remaining>=needed and not need_new:
        return {"waited":False,"run":first["successful_run"],"remaining_s":int(remaining),"required_s":needed}
    check(allow_wait and remaining>0,"lab-natural-Guard-window-missed")
    # Positive original complete scheduler inspection/idle custody is required
    # once BEFORE planning a wait. A queued/unknown refusal is terminal.
    custody=quiet()
    lower_deadline=end+remaining
    check(now()<lower_deadline,"lab-natural-Guard-window-missed")
    upper_due=end+(first["next_us"]-first["sample_us"])/1_000_000
    finish=upper_due+first["accuracy_us"]/1_000_000+15
    check(0<finish-now()<=435,"lab-natural-Guard-window-unverified")
    sleep(finish-now())  # intentionally schedule AFTER the known natural cycle; no queue polls
    second,_,finished,new_remaining=point()
    check(finished<=finish+15 and second["successful_run"]!=first["successful_run"] and
          second["next_us"]>first["next_us"] and second["trigger_us"]>=first["next_us"]
          and second["guard_sha256"]==first["guard_sha256"] and second["accuracy_us"]==first["accuracy_us"]
          and new_remaining>=needed,"lab-natural-Guard-next-cycle-unverified")
    readback(custody)  # same ledger/workload; no mutation or signing inside this observation
    remaining_after=new_remaining-(now()-finished)
    check(remaining_after>=needed,"lab-natural-Guard-window-missed")
    return {"waited":True,"run":second["successful_run"],"remaining_s":int(remaining_after),"required_s":needed}
