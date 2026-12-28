"""Explicit, bounded owner-local GF3 runtime logs. Never used by the passive reader or Dashboard snapshot."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import json
import math
import os
import re
import selectors
import subprocess
import time

from gfctl.adapters import single_host_observation as obs
from gfctl.monitor_signals import utc

TAIL=60
SINCE='30m'
MAX_BYTES=64*1024
MAX_SECONDS=3
MAX_LINE=1024
MAX_RAW_LINE=4096
SOURCES={'backend':(0,obs.APP), 'nginx':(1,obs.NGINX)}
ENV={'LC_ALL':'C.UTF-8','PATH':'/usr/bin:/bin','HOME':'/','DOCKER_CONFIG':'/nonexistent'}
STAMP=re.compile(r'^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?Z) (.*)$')
CSI=re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]')
OSC=re.compile(r'\x1b\][^\x07\x1b]*(?:\x07|\x1b\\|$)')
SECRETS=re.compile(r'(?i)\b(?:authorization|bearer|cookie|password|passwd|secret|token|api[-_ ]?key|private[-_ ]?key|connection[-_ ]?string|pin|session[-_ ]?id|set-cookie|credential)s?\b|\b(?:gh[pousr]_|github_pat_)|\bBasic\s+[A-Za-z0-9+/=]{4,}|\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b|-----BEGIN .* KEY-----')
SQL=re.compile(r'(?i)\b(?:SELECT\s+|INSERT\s+INTO|UPDATE\s+\S+\s+SET|DELETE\s+FROM|DbCommand|Parameters=)')
ID_ASSIGNMENT=re.compile(r'(?i)\b(?:code|key|auth_code|username|user_name|userid|employeeid|managerid)\s*[:=]\s*\S+')
IPV4=re.compile(r'\b(?:\d{1,3}\.){3}\d{1,3}\b')
IPV6=re.compile(r'(?i)(?<![\w:])(?:[a-f0-9]{0,4}:){2,}[a-f0-9:]{0,39}(?![\w:])')
EMAIL=re.compile(r'(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]{1,128}@[A-Za-z0-9.-]{1,253}\.[A-Za-z]{2,63}\b')
OPAQUE=re.compile(r'(?<![A-Za-z0-9])(?:[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}|[A-Za-z0-9_+/=-]{24,})(?![A-Za-z0-9])')
LONG_ID=re.compile(r'\b\d{5,}\b')
URL=re.compile(r'[A-Za-z][A-Za-z0-9+.-]{0,20}://[^\s<>"\']+')
QUERY=re.compile(r'\?[^\s<>"\']+')
PATH=re.compile(r'(?<![\w/])/(?:[^\s<>"\',;)]*)')
QUOTED=re.compile(r'"[^"\n]*"|\'[^\'\n]*\'')
NGINX_KEYS=frozenset({'ts','ip','method','path','status','probe','vhost','request_time'})
METHODS=frozenset({'GET','HEAD','POST','PUT','PATCH','DELETE','OPTIONS'})
API_NAMES=frozenset({'auth','health','manager-home','employee-launches','admin','availability-groups','shops',
    'manager-profile','employee-profile','employee-shift-swaps','workflow-logs','manager-graph-fill-color-binds',
    'regulations','communications','manager-notepad','app-activity','containers','employee-shift-corrections',
    'manager-shift-correction-settings','availability-binds','employees','employee','employee-schedules',
    'employee-ui-state','priority-generation-settings','account-language','employee-push','public-holiday-settings',
    'employment-contract-settings','employee-availability','manager-graph-text-color-binds','system-news'})
PUBLIC_NAMES=frozenset({'assets','favicon.ico','index.html','manifest.json','service-worker.js','communication-gifs','hubs','signalr','swagger'})


class LogUnavailable(Exception):
    """Fixed reason only, never raw subprocess errors."""


@dataclass(frozen=True)
class LogLine:
    at: str
    stream: str
    text: str


@dataclass(frozen=True)
class LogView:
    state: str
    rows: tuple[LogLine,...] = ()
    hidden: int = 0
    clipped: int = 0
    observed_at: str = ''


def _bounded_read(argv, *, cap=MAX_BYTES, seconds=MAX_SECONDS):
    """Drain both local CLI pipes concurrently; do not capture unbounded output."""
    buffers={'stdout':bytearray(),'stderr':bytearray()}
    proc=subprocess.Popen(argv,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                          env=ENV,cwd='/',shell=False,close_fds=True)
    deadline=time.monotonic()+seconds
    try:
        with selectors.DefaultSelector() as selector:
            for name in buffers:
                pipe=getattr(proc,name)
                os.set_blocking(pipe.fileno(),False)
                selector.register(pipe,selectors.EVENT_READ,name)
            while selector.get_map():
                remain=deadline-time.monotonic()
                if remain<=0:
                    raise LogUnavailable('timeout')
                for key,_ in selector.select(remain):
                    left=cap-sum(map(len,buffers.values()))
                    try: data=os.read(key.fd,min(8192,left+1))
                    except BlockingIOError: continue
                    if not data:
                        selector.unregister(key.fileobj)
                    elif len(data)>left:
                        raise LogUnavailable('limit')
                    else:
                        buffers[key.data].extend(data)
        remain=deadline-time.monotonic()
        if remain<=0: raise LogUnavailable('timeout')
        try: rc=proc.wait(timeout=remain)
        except subprocess.TimeoutExpired: raise LogUnavailable('timeout') from None
        if rc!=0:
            raise LogUnavailable('unavailable')
        return bytes(buffers['stdout']),bytes(buffers['stderr'])
    finally:
        # Kill only the local Docker CLI child if its read is no longer needed.
        if proc.poll() is None:
            proc.kill()
            try: proc.wait(timeout=1)
            except subprocess.TimeoutExpired: pass
        proc.stdout.close();proc.stderr.close()


def _literal(body):
    body=OSC.sub('',CSI.sub('',body))
    # Strip all controls, bidi/format characters and non-printing characters;
    # no terminal control sequence or Rich markup is interpreted by the view.
    return ''.join(ch if ch.isprintable() else ' ' for ch in body).strip()


def _path(raw):
    """Allow only static known route prefixes; never return arbitrary path segments, IDs or query."""
    if raw=='/': return '/'
    if not raw.startswith('/'): return '<шлях приховано>'
    path=raw.split('?',1)[0].split('#',1)[0]
    parts=path.strip('/').split('/')
    if parts[0]=='api':
        prefix='/api'
        if len(parts)>1 and parts[1] in API_NAMES:
            prefix+='/'+parts[1]
        return prefix+('/…' if path.rstrip('/')!=prefix else '')
    if parts[0] in PUBLIC_NAMES:
        prefix='/'+parts[0]
        return prefix+('/…' if path.rstrip('/')!=prefix else '')
    return '/…'


def _backend(body):
    body=_literal(body)
    if SECRETS.search(body) or SQL.search(body) or ID_ASSIGNMENT.search(body) or body.startswith('{'):
        return None
    body=URL.sub('[URL приховано]',body)
    body=PATH.sub(lambda m:_path(m.group()),body)
    body=QUERY.sub('[query приховано]',body)
    body=QUOTED.sub('[значення приховано]',body)
    body=EMAIL.sub('[email приховано]',body)
    body=IPV4.sub('[IP приховано]',body)
    body=IPV6.sub('[IP приховано]',body)
    body=OPAQUE.sub('[ID приховано]',body)
    body=LONG_ID.sub('[ID приховано]',body)
    return body


def _pairs(items):
    result=dict(items)
    if len(result)!=len(items): raise ValueError('duplicate log field')
    return result


def _nginx_access(body):
    try:
        row=json.loads(body,object_pairs_hook=_pairs)
        if (type(row) is not dict or set(row)!=NGINX_KEYS or
            any(type(row[k]) is not str for k in ('ts','ip','method','path','vhost')) or
            row['method'] not in METHODS or type(row['status']) is not int or not 100<=row['status']<=599 or
            type(row['probe']) is not int or row['probe'] not in (0,1) or
            type(row['request_time']) not in (int,float) or not math.isfinite(row['request_time']) or
            not 0<=row['request_time']<=86400 or datetime.fromisoformat(row['ts']).utcoffset() is None):
            return None
        # Never render address, vhost, unknown fields or arbitrary URL components.
        return f"{row['status']}  {row['method']} {_path(row['path'])}  ·  {row['request_time']:.3f} с"+('  ·  probe' if row['probe']==1 else '')
    except (ValueError,TypeError,OverflowError,RecursionError):
        return None


def _nginx_error(body):
    # Current GF3 nginx config uses crit-level stderr. Hide request/client details.
    match=re.search(r'\[(crit|alert|emerg|error|warn)\]',body)
    if not match: return None
    message=re.split(r',\s*(?:client|server|request|upstream|host|referrer):',body[match.end():],maxsplit=1)[0]
    clean=_backend(message)
    return '['+match.group(1)+'] '+clean if clean else None


def project(source,stdout,stderr):
    """Keep exact timestamp/source, redact conventional sensitive values, never expose unverified raw rows."""
    if len(stdout)+len(stderr)>MAX_BYTES:
        return LogView('limit')
    lines=[];hidden=clipped=0
    for channel,raw in (('stdout',stdout),('stderr',stderr)):
        for line in raw.decode('utf8','replace').split('\n'):
            if not line: continue
            # Withhold an oversized attacker-influenced row before any regex
            # or JSON work, never truncate raw input into partially redacted text.
            if len(line)>MAX_RAW_LINE:
                hidden+=1;clipped+=1;continue
            match=STAMP.fullmatch(line)
            if not match:
                hidden+=1;continue
            stamp,body=match.groups()
            try: datetime.fromisoformat(stamp.replace('Z','+00:00'))
            except ValueError:
                hidden+=1;continue
            projected=(_backend(body) if source=='backend' else _nginx_access(body) if channel=='stdout' else _nginx_error(body))
            if not projected:
                hidden+=1;continue
            if len(projected)>MAX_LINE:
                projected=projected[:MAX_LINE]+'… [скорочено]';clipped+=1
            lines.append(LogLine(stamp,channel,projected))
    lines.sort(key=lambda line:line.at)
    if len(lines)>TAIL:
        clipped+=len(lines)-TAIL;lines=lines[-TAIL:]
    return LogView('ok' if lines else 'hidden' if hidden else 'empty',tuple(lines),hidden,clipped,utc(time.time()))


def capture(source,check,*,inventory=None,runner=None):
    """Exact local host/owner/container evidence before and after bounded read. No arbitrary target."""
    if type(source) is not str or source not in SOURCES: return LogView('unavailable')
    inventory=inventory or obs.inventory;runner=runner or _bounded_read
    index,name=SOURCES[source]
    try:
        before_state=check()
        if before_state['owner']!='v2': return LogView('unavailable')
        before=inventory(); selected=before[index]
        if not (len(before)==2 and re.fullmatch(r'[a-f0-9]{64}',selected[0]) and selected[1]=='/'+name):
            return LogView('unavailable')
        argv=['/usr/bin/docker','-H','unix:///var/run/docker.sock','container','logs',
              '--since',SINCE,'--tail',str(TAIL),'--timestamps','--',selected[0]]
        stdout,stderr=runner(argv)
        after=inventory();after_state=check()
        if (after_state['owner']!='v2' or before_state['generation']!=after_state['generation'] or
            before_state['active']!=after_state['active'] or before!=after):
            return LogView('unavailable')
        return project(source,stdout,stderr)
    except LogUnavailable as error:
        # Never render exceptions, stderr, command arguments or raw log text.
        return LogView(str(error) if str(error) in ('timeout','limit') else 'unavailable')
    except Exception:
        return LogView('unavailable')
