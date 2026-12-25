"""GET-only GitHub transport for external daily admission, NOT the installed control.

No environment/argv credentials, proxy, redirects, caching, network retries or
alternate provider. A protected, separately provisioned fine-grained read-only
credential on each participating node is required. No keys are transferred.
"""
import io
import os
import http.client
import re
import stat
import time
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, ProxyHandler, Request

BASE = 'https://api.github.com/repos/OlehProtsun/GF3/'
REF = 'git/ref/heads/PROD2'
RUNS = 'actions/workflows/306281689/runs'
SITE = Path('/usr/local/libexec/gf3-publisher-import')
AUTH_FLOOR = 240  # conservative headroom on EACH read, not a reservation
ANON_FLOOR = 32  # for the unchanged stock ordinary [11], never consumes the credential
MAX_BODY = 4_000_000

class Hold(RuntimeError):
    """Fixed safe code only; OS/HTTP exceptions never printed with credentials."""
    def __init__(self, code, wait=0):
        super().__init__('GFCTL_QUOTA_HOLD ' + code + ' retry_after_s=' + str(wait))

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None

def _token_file(role):
    if role == 'site':
        return Path('/etc/gfctl-v2/credentials/github-read-token')
    if role == 'owner':
        try: import pwd
        except ImportError: raise Hold('owner_requires_linux_or_wsl') from None
        return Path(pwd.getpwuid(os.geteuid()).pw_dir) / '.config/gfctl/credentials/github-read-token'
    raise Hold('role')

WIN_TARGET = 'GF3/gfctl-v2/GitHub-read/OlehProtsun-GF3'
WIN_USER = 'gfctl-readonly'
def _windows_record(target, username, persist, kind, raw):
    if (target,username,kind)!=(WIN_TARGET,WIN_USER,1) or persist not in (1,2) or not 1<=len(raw)<=512:
        raise Hold('windows_credential_metadata')
    try:
        # Windows Generic credentials entered through the Windows UI use UTF-16LE.
        token = raw.decode('utf-16-le') if b'\0' in raw else raw.decode('ascii')
    except UnicodeError:raise Hold('windows_credential_format') from None
    if not re.fullmatch('github_pat_[A-Za-z0-9_]{20,240}',token):raise Hold('requires_fine_grained_read_only_PAT')
    return token

def _windows_token():
    import ctypes
    from ctypes import wintypes as w
    class Credential(ctypes.Structure):
        _fields_=[('Flags',w.DWORD),('Type',w.DWORD),('TargetName',w.LPWSTR),('Comment',w.LPWSTR),
                  ('LastWritten',w.FILETIME),('CredentialBlobSize',w.DWORD),('CredentialBlob',ctypes.POINTER(ctypes.c_ubyte)),
                  ('Persist',w.DWORD),('AttributeCount',w.DWORD),('Attributes',ctypes.c_void_p),
                  ('TargetAlias',w.LPWSTR),('UserName',w.LPWSTR)]
    pc=ctypes.POINTER(Credential)
    api=ctypes.WinDLL('Advapi32.dll',use_last_error=True,winmode=0x800)  # LOAD_LIBRARY_SEARCH_SYSTEM32
    api.CredReadW.argtypes=[w.LPCWSTR,w.DWORD,w.DWORD,ctypes.POINTER(pc)];api.CredReadW.restype=w.BOOL
    api.CredFree.argtypes=[ctypes.c_void_p];api.CredFree.restype=None
    entry=pc()
    if not api.CredReadW(WIN_TARGET,1,0,ctypes.byref(entry)):raise Hold('windows_credential_unavailable')
    try:
        c=entry.contents
        if not c.CredentialBlob or not 1<=c.CredentialBlobSize<=512:raise Hold('windows_credential_format')
        raw=ctypes.string_at(c.CredentialBlob,c.CredentialBlobSize)
        return _windows_record(c.TargetName,c.UserName,c.Persist,c.Type,raw)
    finally:api.CredFree(entry)

def _token(role):
    """Open path relative to checked directory FDs (no symlinks, FIFO, device, hardlink)."""
    try:
        if os.name=='nt' and role=='owner':return _windows_token()
        if os.name!='posix':raise Hold('unsupported_node')
        uid = os.geteuid()
        if os.getuid() != uid or (role == 'site' and uid != 0):
            raise Hold('credential_owner')
        path = _token_file(role)
        if not path.is_absolute() or '..' in path.parts:
            raise Hold('credential_path')
        kind = os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC
        dfd = os.open('/', kind)
        try:
            for part in path.parts[1:-1]:
                new = os.open(part, kind, dir_fd=dfd)
                os.close(dfd)
                dfd = new
                ds = os.fstat(dfd)
                if ds.st_uid not in (0, uid) or ds.st_mode & 0o022:
                    raise Hold('credential_directory')
            fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=dfd)
            with os.fdopen(fd, 'rb', buffering=0) as f:
                s = os.fstat(fd)
                if (not stat.S_ISREG(s.st_mode) or s.st_nlink != 1 or s.st_uid != uid or
                    stat.S_IMODE(s.st_mode) not in (0o400, 0o600) or not 1 <= s.st_size <= 256):
                    raise Hold('credential_permissions')
                raw = f.read(257)
                t = os.fstat(fd)
                if (t.st_ctime_ns, t.st_size, t.st_nlink) != (s.st_ctime_ns, len(raw), 1):
                    raise Hold('credential_changed')
        finally:
            os.close(dfd)
    except Hold:
        raise
    except (OSError, KeyError, ValueError):
        raise Hold('credential_unavailable') from None
    if not re.fullmatch(rb'github_pat_[A-Za-z0-9_]{20,240}\n?', raw):
        raise Hold('requires_fine_grained_read_only_PAT')
    return raw.rstrip(b'\n').decode('ascii')

def _route(url):
    if not url.startswith(BASE):
        raise Hold('denied_endpoint')
    u = urlsplit(url)
    if u.scheme != 'https' or u.netloc != 'api.github.com' or u.fragment:
        raise Hold('denied_endpoint')
    path = u.path.removeprefix('/repos/OlehProtsun/GF3/')
    try:
        pairs = parse_qsl(u.query, strict_parsing=True, keep_blank_values=True, max_num_fields=4)
    except ValueError:
        raise Hold('denied_query') from None
    q = dict(pairs)
    if len(q) != len(pairs): raise Hold('denied_query')
    if path == REF and not q: return
    if path == RUNS and set(q) == {'branch','event','head_sha','per_page'} and q['branch']=='PROD2' and q['event']=='push' and q['per_page']=='100' and re.fullmatch('[a-f0-9]{40}',q['head_sha']): return
    if re.fullmatch(r'actions/runs/[1-9][0-9]{0,18}/attempts/[1-9][0-9]{0,18}/jobs',path) and q == {'per_page':'100'}: return
    raise Hold('denied_endpoint')

def _num(headers, name):
    v = headers.get(name, '')
    return int(v) if isinstance(v,str) and re.fullmatch(r'[0-9]{1,12}',v) else None

def _wait(h, now):
    # No automatic retry. 3601 means beyond the one-hour local wait bound;
    # explicitly re-observe later, never treat a capped interval as permission.
    retry = _num(h,'Retry-After')
    if retry is None and h.get('Retry-After'):
        try: retry = int(parsedate_to_datetime(h.get('Retry-After')).timestamp()) - now
        except (OverflowError, OSError, TypeError, ValueError): pass
    reset = _num(h, 'X-RateLimit-Reset')
    delta = (reset-now) if reset is not None and _num(h,'X-RateLimit-Remaining') == 0 else 0
    return min(3601, max(1, retry or 0, delta or (0 if retry else 60)))

def _quota(headers, floor, now, authenticated):
    n = _num(headers,'X-RateLimit-Remaining')
    lim = _num(headers,'X-RateLimit-Limit')
    reset = _num(headers,'X-RateLimit-Reset')
    if (str(headers.get('X-RateLimit-Resource','')).lower() != 'core'
        or None in (n,lim,reset) or not 0 <= n < lim or not now-2 <= reset <= now+7200
        or (authenticated and lim < 500) or (not authenticated and lim < 60)):
        raise Hold('unknown_quota')
    if n < floor:
        raise Hold('insufficient_headroom', min(3601,max(1,reset-now)))

class Response(io.BytesIO):
    def __init__(self, data, url):
        super().__init__(data)
        self._url = url
        self.status = 200
    def geturl(self):
        return self._url

class Transport:
    """Fresh, bounded direct reads. The stock parser never sees token or headers."""
    def __init__(self, role, *, entry=False):
        self.role = role
        self.entry = entry
    def open(self, request, timeout=15):
        if request.get_method() != 'GET' or request.data is not None:
            raise Hold('denied_method')
        url = request.full_url
        _route(url)
        auth = self.role != 'stock-reserve'
        if not auth and url != BASE + REF: raise Hold('denied_endpoint')
        headers = {'Accept':'application/vnd.github+json','X-GitHub-Api-Version':'2022-11-28',
                   'User-Agent':'gfctl-daily-canonical','Cache-Control':'no-cache'}
        if auth: headers['Authorization'] = 'Bearer ' + _token(self.role)
        q = Request(url, headers=headers)
        try:
            with build_opener(ProxyHandler({}),NoRedirect()).open(q,timeout=15) as f:
                if f.status != 200 or f.geturl() != url: raise Hold('unexpected_response')
                _quota(f.headers, (340 if self.entry=='transfer' else (440 if self.role=='site' else 450) if self.entry else AUTH_FLOOR) if auth else ANON_FLOOR, int(time.time()), auth)
                data = f.read(MAX_BODY+1)
                if not 0 < len(data) <= MAX_BODY: raise Hold('invalid_size')
        except HTTPError as exc:
            with exc:
                wait = _wait(exc.headers or {},int(time.time()))
                code = ('limited_or_forbidden' if exc.code in (403,429) else
                        'server_unavailable' if 500 <= exc.code < 600 else 'http_refused')
            raise Hold(code,wait) from None
        except (URLError, OSError, TimeoutError, http.client.HTTPException):
            raise Hold('connection_unavailable',60) from None
        return Response(data,url)

def use_preparer(m, role):
    # Only the freshly loaded PINNED EXTERNAL COPY's HTTP opener changes.
    # public_tip/verify_ci and every identity/attempt/job predicate stay intact.
    m.build_opener = lambda *_: Transport(role)
    return m

def use_control(ctl):
    # This one ephemeral control object belongs to a helper, never installed [11].
    load = ctl.stock_preparer
    ctl.stock_preparer = lambda: use_preparer(load(),'site')
    return ctl

def headroom_target(target, role, entry=False):
    import json
    q=Request(BASE+REF)
    with Transport(role,entry=entry).open(q) as f:
        try: doc = json.load(f)
        except (ValueError,TypeError): raise Hold('stock_ref_unknown') from None
    if type(doc) is not dict or doc.get('ref')!='refs/heads/PROD2' or type(doc.get('object')) is not dict or doc['object'].get('type')!='commit' or doc['object'].get('sha')!=target:
        raise Hold('stock_target_changed')

def stock_headroom(target):
    headroom_target(target,'stock-reserve')

def describe(error):
    # Receivers suppress arbitrary stderr; only finite safe codes may cross SSH.
    s = str(error)
    return s if re.fullmatch(r'GFCTL_QUOTA_HOLD [a-zA-Z0-9_]{1,64} retry_after_s=[0-9]{1,4}',s) else ''
