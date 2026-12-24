"""Failure evidence only (isolated native VM): never a scheduler or operation admission.

Only fixed classes, counts and hashes are persisted/exported. No unit paths, commands, environment,
scheduler rows, subprocess text, credential contents, request arguments or observed service names.
"""
import os,re,subprocess
from pathlib import Path
import qualification as q

DOMAIN='gf3-same-host-scheduler/3'
COLD='gf3-same-host-cold-commission/3'
GROUPS=('docker-scope','docker-scope-sidecar','other-transient','system-generator','system-unit','user-unit','cron','protected-v1-script','other')
JOBS=('docker-runtime','guard','apt','session','other')
PHASES=('accepted','before-original-catalog','after-original-catalog','after-target-catalog','before-online-backup',
 'before-first-clone','after-first-clone','before-old-stop','after-old-stop','before-fenced-backup','after-fenced-backup',
 'before-final-clone','after-final-clone','before-live-migrate','before-live-verify','before-activate-target','after-activate-target','completed')
REASONS={'system scheduler transaction active or unknown; no ownership change':'scheduler-queue-not-provably-empty',
 'pending or unknown at/batch job; no ownership change':'pending-at','pending at/batch spool; no ownership change':'pending-at',
 'queued-or-changed-LAB-scheduler':'stable-scheduler-hash-differs','scheduler inventory changed during inspection':'unstable-read',
 'scheduler file changed':'unstable-read','unverified-LAB-only-owner-publication':'publication',
 'post-install-cold-boot-required':'cold-boot-identity','accepted-native-release-ingress-differs':'returned-ingress-digest-differs',
 'accepted-native-release-latch-differs':'latch','accepted-native-release-boot-differs':'boot',
 'accepted-native-release-owner-state-differs':'owner-state','accepted-native-release-window-ended':'duration',
 'accepted-native-release-protected-witness-differs':'protected','accepted-native-release-incumbent-files-differ':'incumbent',
 'unknown scheduler link target':'scheduler-link','unknown transient session scope':'session-shape',
 'unsafe scheduler configuration file':'unsafe-file','writable scheduler configuration directory':'unsafe-directory',
 'release-trace-baseline-not-the-signed-scheduler':'original-signed-inventory-not-reproduced'}
CODES=frozenset(REASONS.values())|{'other-refusal','ok','not-read','observation-unavailable','unknown-scheduler-shape','unstable-read','timeout'}
RUNNER_CODES={'docker-cli-not-started','docker-run-reserved-exit','gf3-refused','process-failed',
              'stdout-empty','stdout-too-large','invalid-receipt','timeout'}
DATABASE_STATES={'before','target','other','unknown'}

def exact_mount_probes(record):
    from hosted_managed_restore import LOG_CLASSES
    q.need(type(record) is dict and set(record)=={'bind','volume'},'bad-mount-probe-evidence')
    for row in record.values():
        q.need(type(row) is dict and set(row)=={'exit','classes'} and type(row['exit']) is int
               and -255<=row['exit']<=255 and type(row['classes']) is list
               and all(type(k) is str and k in LOG_CLASSES for k in row['classes'])
               and row['classes']==sorted(set(row['classes'])),'bad-mount-probe-result')
    return record

def exact_runner_failure(record):
    from hosted_managed_restore import LOG_CLASSES
    q.need(type(record) is dict and set(record)=={'phase','reason','exit','stdout_bytes','classes','database'}
           and record['phase'] in ('before-live-migrate','before-live-verify')
           and record['reason'] in RUNNER_CODES and record['database'] in DATABASE_STATES
           and (record['exit'] is None or type(record['exit']) is int and -255<=record['exit']<=255)
           and (record['stdout_bytes'] is None or type(record['stdout_bytes']) is int and record['stdout_bytes']>=0)
           and type(record['classes']) is list and all(type(k) is str and k in LOG_CLASSES for k in record['classes'])
           and record['classes']==sorted(set(record['classes'])),'bad-runner-failure-evidence')
    return record
def code(error):
    # Never publish an exception string; only compare against literal, public program reasons.
    if isinstance(error,(FileNotFoundError,ProcessLookupError)):return 'unstable-read'
    if isinstance(error,subprocess.TimeoutExpired):return 'timeout'
    return REASONS.get(str(error),'other-refusal') if isinstance(error,Exception) else 'other-refusal'
def group(name):
    if name.startswith('/run/systemd/transient/'):
        if re.fullmatch(r'/run/systemd/transient/docker-[0-9a-f]{64}\.scope',name):return 'docker-scope'
        if re.fullmatch(r'/run/systemd/transient/docker-[0-9a-f]{64}\.scope\.d(?:/[^/]+)?',name):return 'docker-scope-sidecar'
        return 'other-transient'
    if name.startswith('/run/systemd/generator'):return 'system-generator'
    if '/systemd/user' in name or name.startswith('/var/lib/systemd/linger'):return 'user-unit'
    if '/systemd/system' in name or name=='/run/systemd/transient':return 'system-unit'
    if '/cron' in name or name.startswith('/etc/anacron'):return 'cron'
    if name.startswith(('/opt/gf/ops/','/usr/local/libexec/gf3/')):return 'protected-v1-script'
    return 'other'
def require_stock_profile(stock):
    q.need(stock.COLD_KIND==COLD and getattr(stock,'SCHEDULER_PROFILE',None)==DOMAIN and all(callable(getattr(stock,n,None)) for n in
        ('scheduler_raw_observation_rows','_scheduler_inventory_rows','scheduler_profile_digest','scheduler_inventory')),
        'pinned-domain-three-scheduler-required')
def authority(stock):
    # Sole authorization identity comes from the stock /3 scanner and encoder; never raw hashes or class summaries.
    require_stock_profile(stock);value=stock.scheduler_inventory()
    q.need(q.match(q.H64,value),'stock-authority-digest-invalid');return value
def rows(stock,source_id):
    require_stock_profile(stock)
    values=stock.scheduler_raw_observation_rows()  # Diagnostic only; retain all scope/drop-in rows; default real queue/roots.
    q.need(type(values) is list and 0<len(values)<=12000 and q.match(q.H64,source_id),'unknown-scheduler-shape')
    parts={k:[] for k in GROUPS};orig='/run/systemd/transient/docker-'+source_id+'.scope'
    for row in values:
        q.need(type(row) is list and row and type(row[0]) is str,'unknown-scheduler-shape')
        parts[group(row[0])].append(row)
    return {'state':'ok','raw_sha256':stock.digest(values),'count':len(values),
        'groups':{k:[len(v),stock.digest(v)] for k,v in parts.items()},'source_writer_scope':any(r[0]==orig for r in values)}
def queue(stock):
    r=subprocess.run(stock.EMPTY_JOBS,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,stdin=subprocess.DEVNULL,
       env={'LC_ALL':'C','PATH':os.defpath,'HOME':'/nonexistent','SYSTEMD_PAGER':'cat'},cwd='/',timeout=8,check=False)
    if r.returncode!=0 or len(r.stdout)>65536:return None
    lines=r.stdout.decode('ascii').strip().splitlines();counts={k:0 for k in JOBS}
    if lines==['No jobs running.']:lines=[]
    if len(lines)>1024:return None
    for line in lines:
        cells=line.split()
        if len(cells)!=4 or not cells[0].isdecimal():return None
        name=cells[1]; key='other'
        if re.fullmatch(r'docker-[a-f0-9]{64}\.scope',name) or name in ('docker.service','containerd.service'):key='docker-runtime'
        elif name in ('gf3-guard.service','gf3-guard.timer'):key='guard'
        elif name.startswith(('apt-daily','unattended-upgrades')):key='apt'
        elif name.startswith(('session-','user@','user-runtime-dir@')):key='session'
        counts[key]+=1
    return counts
def snapshot(stock,source_id):
    try:r=rows(stock,source_id)
    except Exception as fault:r={'state':code(fault)}
    try:a={'state':'ok','domain':DOMAIN,'sha256':authority(stock)}
    except Exception as fault:a={'state':code(fault)}
    try:j=queue(stock)
    except Exception:j=None
    return {'inventory':r,'authority':a,'observed_job_classes':j}
def exact_snapshot(d):
    q.need(type(d) is dict and set(d)=={'inventory','authority','observed_job_classes'},'bad-safe-trace')
    r=d['inventory'];j=d['observed_job_classes'];a=d['authority']
    q.need(type(a) is dict and a.get('state') in CODES and ((a['state']=='ok' and set(a)=={'state','domain','sha256'}
        and a['domain']==DOMAIN and q.match(q.H64,a['sha256'])) or (a['state']!='ok' and set(a)=={'state'})),'bad-safe-authority-trace')
    q.need(type(r) is dict and r.get('state') in CODES and (j is None or type(j) is dict and set(j)==set(JOBS)
        and all(type(x) is int and 0<=x<=1024 for x in j.values()) and sum(j.values())<=1024),'bad-safe-trace')
    if r['state']=='ok':
        q.need(set(r)=={'state','raw_sha256','count','groups','source_writer_scope'} and q.match(q.H64,r['raw_sha256']) and
            type(r['count']) is int and 0<r['count']<=12000 and type(r['source_writer_scope']) is bool and type(r['groups']) is dict and
            set(r['groups'])==set(GROUPS) and all(type(v) is list and len(v)==2 and type(v[0]) is int and 0<=v[0]<=12000
            and q.match(q.H64,v[1]) for v in r['groups'].values()) and sum(v[0] for v in r['groups'].values())==r['count'],'bad-safe-trace')
    else:q.need(set(r)=={'state'},'bad-safe-trace')
    return d
def engine_profile():
    try:
        r=q.query('/usr/bin/docker','--host','unix:///var/run/docker.sock','info','--format','{{.CgroupDriver}}|{{.CgroupVersion}}')
        return r if r in ('systemd|2','cgroupfs|2','systemd|1','cgroupfs|1') else 'unavailable'
    except Exception:return 'unavailable'
def phase_path(job,name):return job/('observer-'+name+'.json')
def mark(job,phase,stock,src,write,*,expected=None):
    q.need(phase in PHASES,'unknown-fixed-phase')
    point=snapshot(stock,src) if expected is not None or phase in (*PHASES[:5],'after-first-clone','before-old-stop','after-old-stop','after-final-clone','before-activate-target','after-activate-target') else None
    if point is not None:exact_snapshot(point)
    write(phase_path(job,phase),q.canon({'phase':phase,'snapshot':point}))
    if expected is not None:q.need(phase=='accepted' and point['inventory']['state']=='ok' and point['authority']=={'state':'ok','domain':DOMAIN,'sha256':expected},'release-trace-baseline-not-the-signed-scheduler')
def fail(job,phase,error,stock,src,write):
    q.need(phase in PHASES,'unknown-fixed-phase')
    record={'phase':phase,'reason':code(error),'snapshot':exact_snapshot(snapshot(stock,src))}
    write(phase_path(job,'refusal'),q.canon(record))
def result_wire(doc):
    # This is a read-only evidence response, not an owner operation. Use precisely the same fixed denial fields the host requires.
    import hosted_owner_contract as perm
    q.need(type(doc) is dict and doc.get('admission_authorized') is False and doc.get('deployed') is False
           and all(k not in doc or doc[k] is v for k,v in perm.DENIAL.items()),'unexpected-diagnostic-authority')
    return {**doc,**perm.DENIAL}
def readback(job,rid,stock,published):
    # The stock backup_fs.write_json format carries exactly one final LF; LAB authority JSON carries none.
    raw=q.read(job/'review.json',8192);q.need(raw.endswith(b'\n'),'invalid-stock-review-encoding');review=q.record(raw[:-1])
    q.need(review['effect']=='deploy' and q.match(q.H32,rid) and rid==review['request'] and q.match(q.H64,review['source_container'])
        and q.match(q.H64,review['ingress']) and review['production_authorized'] is False,'not-an-accepted-test-only-release')
    phases=[]
    for phase in PHASES:
        path=phase_path(job,phase)
        if not os.path.lexists(path):continue
        row=q.record(q.read(path,8192));q.need(set(row)=={'phase','snapshot'} and row['phase']==phase,'bad-phase-evidence')
        if row['snapshot'] is not None:exact_snapshot(row['snapshot'])
        phases.append(row)
    fault=None;file=phase_path(job,'refusal')
    if os.path.lexists(file):
        fault=q.record(q.read(file,8192));q.need(set(fault)=={'phase','reason','snapshot'} and fault['phase'] in PHASES
             and fault['reason'] in CODES,'bad-refusal-evidence');exact_snapshot(fault['snapshot'])
    runner_file=phase_path(job,'runner-failure')
    runner_fault=exact_runner_failure(q.record(q.read(runner_file,2048))) if os.path.lexists(runner_file) else None
    mount_file=phase_path(job,'mount-probes')
    mounts=exact_mount_probes(q.record(q.read(mount_file,2048))) if os.path.lexists(mount_file) else None
    expected=q.record(q.read(job/'observer-baseline-binding.json',512))
    q.need(set(expected)=={'scheduler_sha256','scheduler_domain','request','ingress'} and expected['request']==rid and expected['scheduler_domain']==published['scheduler_domain']==DOMAIN and
       expected['ingress']==review['ingress']==q.sha(q.canon(published)) and expected['scheduler_sha256']==published['scheduler_sha256']
       and q.match(q.H64,expected['scheduler_sha256']),'wrong-published-scheduler-binding')
    return {'kind':'LAB_EXISTING_V1_DIAGNOSTIC_ONLY_RELEASE_PROGRESS/1','request':rid,'signed_scheduler_sha256':expected['scheduler_sha256'],'signed_scheduler_domain':DOMAIN,
       'engine':engine_profile(),'phases':phases,'refusal':fault,'runner_failure':runner_fault,'mount_probes':mounts,
       'fresh_read_only':exact_snapshot(snapshot(stock,review['source_container'])),
       'production_authorized':False,'admission_authorized':False,'deployed':False}
