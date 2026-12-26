"""Read-only bounded observations for the admitted one-host menu; never an action grant."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import stat
import time

from gfctl.adapters import postboot_sources as system, single_host_observation as workload
from gfctl.adapters.installed_identity import boot_id, trusted_file
from gfctl.adapters.monitor_sources import host_signals
from gfctl.adapters.production_observer import _system
from gfctl.contracts.production_observation import machine_binding
from gfctl.core.backup_fs import pairs
from gfctl.core.lab import Blocked
from gfctl.monitor_signals import epoch, sample, utc

BASE = Path('/var/lib/gf3-deploy')
UNKNOWN = 'невідомо'
MAX_AGE = 65
HOST = re.compile(r'[a-z0-9][a-z0-9.-]{0,62}')
HEX = re.compile(r'[0-9a-f]{40}')

def _active():
    p = BASE / 'active'
    s = p.lstat()
    if not stat.S_ISLNK(s.st_mode) or s.st_uid != 0:
        return None
    target = BASE / os.readlink(p)
    if target.parent != BASE or not re.fullmatch(r'(?:release|rollback)-[A-Za-z0-9_-]{1,120}', target.name):
        return None
    # trusted_file verifies all parent directories and the nofollow, root-owned leaf.
    raw = trusted_file(target/'release.json', 16384)
    sha = json.loads(raw, object_pairs_hook=pairs).get('sha')
    if type(sha) is str and HEX.fullmatch(sha):
        return (sha, target, s.st_ino, s.st_ctime_ns)
    return None

def current_release():
    try:
        src = _active()
        if src:
            line = system.run([*workload.DOCKER, '--format',
                '{{.State.Running}}|{{index .Config.Labels "org.opencontainers.image.revision"}}',
                '--', workload.APP], limit=120)
            if line == f'true|{src[0]}\n' and _active() == src:
                return src[0]
    except workload.FAIL:
        pass
    return None

def offsite_status():
    # The opt-in P2 collector owns access, retention and timestamps; never contact the Box here.
    try:
        from gfctl.adapters.single_host_offsite import read_status
        value = read_status()
        return value if type(value) is dict else {}
    except (ImportError, *workload.FAIL):
        return {}

def snapshot():
    """One read, on worker only. No plan, ledger write, approval, shell, GB scan or GitHub call."""
    first = time.monotonic()
    wall = time.time()
    boot = boot_id()
    machine = machine_binding(trusted_file(workload.MACHINE, 64))
    signals = workload.read(now=wall, machine=machine, boot=boot)
    # A same-host manager may read fixed observational sources directly; never borrow the reader UID/grant.
    # If the existing projection is incomplete, display missing fields rather than refetching every probe.
    if not signals:
        signals = {**workload.capture(), **workload.single_host_guard.capture(boot)}
    signals = {**system.kernel_signals(time.time()), **system.reboot_signals(time.time()),
               **_system(time.time(), time.monotonic()), **signals}
    _, prior = host_signals(Path('/'), time.time(), {}, include_io=False)
    time.sleep(.15)
    local, _ = host_signals(Path('/'), time.time(), prior, include_io=False)
    signals.update(local)
    site = offsite_status()
    sha = current_release()
    now = time.time()
    if (time.monotonic()-first>15 or abs((now-wall)-(time.monotonic()-first))>2 or boot!=boot_id()
            or machine!=machine_binding(trusted_file(workload.MACHINE,64))):
        raise Blocked('discard incomplete observation')
    label = os.uname().nodename
    return {'at':now, 'host':label if HOST.fullmatch(label) else None,
            'signals':signals, 'current':sha, 'offsite':site}

def usable(view, now):
    return (type(view) is dict and type(view.get('at')) in (int,float) and
            0 <= now-view['at'] <= MAX_AGE and type(view.get('signals')) is dict)

def value(view, key):
    # A labelled point-in-time view. Validate each source age at its capture, never re-stamp it.
    rec = sample(key, view['signals'].get(key), view['at'])
    return rec['value'] if rec['quality']=='fresh' else None

def number(v, unit=''):
    return f'{v:.0f}{unit}' if type(v) in (int,float) else UNKNOWN

def stamp(v):
    t = epoch(v)
    return utc(t) if t is not None and 0 <= t < 253402300799 else UNKNOWN

def size(v):
    return f'{v/2**30:.2f} GiB' if type(v) is int and 0<=v<=2**53 else UNKNOWN

def site_lines(s, detail=False):
    s = s if type(s) is dict else {}
    state={'ok':'справне', 'warning':'увага', 'hold':'зупинено'}.get(s.get('state'),UNKNOWN)
    lines=[f"BX11: {state} · зайнято {size(s.get('used_bytes'))} · вільно {size(s.get('free_bytes'))}",
           f"Offsite: {stamp(s.get('last_success_utc'))} · RPO {number(s.get('rpo_seconds'),' с')}",
           f"Перевірене відновлення: {stamp(s.get('last_restore_utc'))} · RTO {number(s.get('rto_seconds'),' с')}"]
    if detail:
        lines += [f"Знімків: {number(s.get('snapshots'))} · захищених weekly: {number(s.get('weekly'))}",
                  f"Місткість: {size(s.get('capacity_bytes'))} · прогноз до межі: {number(s.get('days_to_full'),' дн.')}",
                  "Перевірена weekly, дані від: "+stamp(s.get("last_verified_weekly_utc")),
                  "Наступна межа перевірки weekly: "+stamp(s.get("weekly_deadline_utc")),
                  "Чинність дозволу backup: "+stamp(s.get("enrollment_expires_utc"))]
        reasons={"unresolved-operation":"Непідтверджена операція. Не повторюйте і не стирайте журнал.",
                 "weekly-verification-overdue":"Прострочено перевірену тижневу копію.",
                 "enrollment-renewal-due":"Потрібно поновити незалежно підписаний дозвіл.",
                 "backup-overdue":"Немає свіжої погодинної копії."}
        if s.get("reason") in reasons:lines.append(reasons[s["reason"]])
        pending=s.get("pending_upload")
        if type(pending) is dict and type(pending.get("manifest")) is str and re.fullmatch('[a-f0-9]{64}',pending["manifest"]):
            lines.append("Звірка: "+stamp(pending.get("captured_utc"))+" · manifest "+pending["manifest"][:12])
        gap=s.get("last_gap")
        if type(gap) is dict:
            lines.append("Останній пропуск: "+number(gap.get("missing_slots")," год.")+
                         " між "+stamp(gap.get("after_utc"))+" та "+stamp(gap.get("resumed_utc")))
        lines.append('Історія копій (до 12):')
        rows = s.get('history')
        if not isinstance(rows,list) or not rows:
            lines.append('Немає перевіреної історії.')
        for r in rows[:12] if isinstance(rows,list) else []:
            if not isinstance(r,dict): continue
            sid=r.get('snapshot'); tags=r.get('classes')
            if type(sid) is not str or not re.fullmatch('[a-f0-9]{64}',sid) or type(tags) is not list: continue
            classes='/'.join(x for x in ('hourly','nightly','weekly','pre-deploy') if x in tags) or UNKNOWN
            lines.append(f"{stamp(r.get('captured_utc'))} · {sid[:12]} · {classes}"+
                         (' · захищено' if r.get('protected') is True else ''))
    return lines

def compact(view, now, *, title="GF3 Control"):
    ok=usable(view,now)
    s=view if ok else {'signals':{},'at':now}
    val=lambda k:value(s,k)
    desc=lambda k: val(k) if val(k) is not None else UNKNOWN
    cp,ram,free=(val(k) for k in ('cpu_percent','ram_used_percent','disk_free_percent'))
    busy = None if free is None else 100-free
    svc=[val(k) for k in ('app_container_health','nginx_container_state','https_reachable','gf3_db_health')]
    failed=any(x in ('fail','unhealthy','exited','dead') for x in svc)
    complete=svc==['healthy','running','ok','ok']
    host=s.get('host'); host=host if type(host) is str and HOST.fullmatch(host) else UNKNOWN
    lines=[f"{title} · {host} · "+('несправність GF3' if failed else 'GF3 справний' if complete else 'стан GF3 неповний'),
           'Знімок: '+(utc(s['at'])+' UTC' if ok else 'немає свіжих даних')+
           ' · Uptime '+number(val('host_uptime_s')/3600 if val('host_uptime_s') is not None else None,' год'),
           'CPU '+number(cp,'%')+' · RAM '+number(ram,'%')+' · диск / '+number(busy,'%'),
           'GF3 '+desc('app_container_health')+' · Nginx '+desc('nginx_container_state')+
           ' · HTTPS '+desc('https_reachable')+' · SQLite '+desc('gf3_db_health')]
    cycle=val('guard_cycle'); last=val('guard_last_completed_at'); nxt=val('guard_next_at')
    guard= 'очікує першого запуску' if cycle in ('first_scheduled','first_dispatch') and last is None else (cycle or UNKNOWN)
    lines += [f"Guard: {guard} · останній {stamp(last) if last else 'ще не було' if guard=='очікує першого запуску' else UNKNOWN}",
              'Наступний Guard: '+stamp(nxt)+' · локальна копія: '+stamp(val('auto_backup_latest_at'))]
    details=val('guard_details'); scan=details.get('scan') if type(details) is dict else None
    if scan is not None:
        total=len(scan['feeds']); n=sum(f['state_at_scan']=='fresh' for f in scan['feeds'].values())
        lines += [f"Guard: {n}/{total} джерел були свіжими під час сканування {scan['at']}"]
    lines += site_lines(s.get('offsite') or {})
    rev=s.get('current')
    lines.append('Реліз: '+(rev[:12] if type(rev) is str and HEX.fullmatch(rev) else UNKNOWN)+
                 ' · Доступний / CI: невідомо до перевірки [11]')
    return '\n'.join(lines)
