"""Canonical signed records and protected byte intake for the live tool-only lane."""
from contextlib import contextmanager
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess

SCOPE = 'existing-v1-tool-placement-only'
ROOT = Path('/etc/gfctl-v2-live-placement')
TRUST = ROOT/'trust'
INBOX = Path('/var/lib/gfctl-v2-live-placement/inbox')
HOME = Path('/opt/gfctl-v2-live-tool')
PKG = 'gfctl-live-r4.pyz'
HEX32 = r'[a-f0-9]{32}'
HEX40 = r'[a-f0-9]{40}'
HEX64 = r'[a-f0-9]{64}'
UUID = r'[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}'
GEN = r'gen-[a-f0-9]{64}'
MAX_BUNDLE = 20 << 20
ROLES = ('release','site','observation','operation')
ENV = {'LC_ALL':'C','PATH':'/usr/bin:/bin','HOME':'/nonexistent'}


class Refused(ValueError):
    pass


def need(ok,reason):
    if not ok: raise Refused(reason)


def match(rx,s): return type(s) is str and re.fullmatch(rx,s) is not None


def sha(raw): return hashlib.sha256(raw).hexdigest()


def canonical(doc):
    return (json.dumps(doc,ensure_ascii=True,sort_keys=True,separators=(',',':'),allow_nan=False)+'\n').encode('ascii')


def doc(raw):
    def pairs(xs):
        d=dict(xs);need(len(d)==len(xs),'duplicate-record-field');return d
    decoded=json.loads(raw,object_pairs_hook=pairs)
    need(type(decoded) is dict and canonical(decoded)==raw,'noncanonical-record')
    return decoded


def stamp(st):
    return (st.st_dev,st.st_ino,st.st_uid,st.st_gid,st.st_mode,st.st_nlink,st.st_size,st.st_mtime_ns,st.st_ctime_ns)


def safe(s, directory=False):
    return s.st_uid==0 and not stat.S_IMODE(s.st_mode)&0o022 and (stat.S_ISDIR(s.st_mode) if directory else
        stat.S_ISREG(s.st_mode) and s.st_nlink==1)


def protected(p, *, directory=False):
    p=Path(p)
    need(p.is_absolute() and '..' not in p.parts and not str(p).startswith('//'),'foreign-local-path')
    for i in reversed(p.parents): need(safe(i.lstat(),True),'untrusted-root-ancestor')
    need(safe(p.lstat(),directory),'untrusted-root-input')
    return p


@contextmanager
def opened(p, *, directory=False, limit=None, allow_empty=False):
    protected(p,directory=directory)
    fd=os.open(p,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC|(os.O_DIRECTORY if directory else os.O_NONBLOCK))
    try:
        s=os.fstat(fd)
        need(safe(s,directory) and os.path.samestat(s,p.lstat()) and (limit is None or (0 if allow_empty else 1)<=s.st_size<=limit),'bound-root-input')
        need(not {'system.posix_acl_access','system.posix_acl_default'}.intersection(os.listxattr(fd)), 'unexpected-placement-acl')
        yield fd,s
    finally:os.close(fd)


def read(p,limit,*,allow_empty=False):
    with opened(p,limit=limit,allow_empty=allow_empty) as (fd,s):
        with os.fdopen(os.dup(fd),'rb') as f:raw=f.read(limit+1)
        need(len(raw)==s.st_size and stamp(s)==stamp(os.fstat(fd))==stamp(p.lstat()),'changed-root-input')
        return raw


def key_role(role):
    if role in ("tool-release", "tool-core"):
        return "gfctl-" + role, "gfctl-" + role + "-v1"
    need(role in ROLES,'unknown-live-authority')
    return 'gfctl-live-'+role,'gfctl-live-placement-'+role+'-v1'


def public(raw,role):
    who,ns=key_role(role)
    prefix=f'{who} namespaces="{ns}" ssh-ed25519 '.encode('ascii')
    need(raw.startswith(prefix) and raw.endswith(b'\n') and raw.count(b'\n')==1,'wrong-scope-authority')
    content=raw[len(prefix):-1]
    need(re.fullmatch(rb'[A-Za-z0-9+/]{68}',content) is not None,'wrong-authority-key-shape')
    material=base64.b64decode(content,validate=True)
    ed=b'\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20'
    need(material.startswith(ed) and len(material)==len(ed)+32,'wrong-authority-key-type')
    return sha(material)


def verify(payload,signature,authority,role):
    """Stock OpenSSH verification of the same captured bytes, not loose paths."""
    import fcntl
    who,ns=key_role(role)
    public(authority,role)
    need(signature.startswith(b'-----BEGIN SSH SIGNATURE-----\n') and len(signature)<=2048,'unsupported-live-signature')
    seals=('F_ADD_SEALS','F_GET_SEALS','F_SEAL_WRITE','F_SEAL_GROW','F_SEAL_SHRINK','F_SEAL_SEAL')
    need(hasattr(os,'memfd_create') and all(hasattr(fcntl,x) for x in seals),'missing-native-sealed-descriptor-support')
    flags=fcntl.F_SEAL_WRITE|fcntl.F_SEAL_GROW|fcntl.F_SEAL_SHRINK|fcntl.F_SEAL_SEAL
    fds=[]
    try:
        for raw in (authority,signature):
            fd=os.memfd_create('gfctl-live-verify',os.MFD_CLOEXEC|os.MFD_ALLOW_SEALING);fds.append(fd)
            need(os.write(fd,raw)==len(raw),'cannot-freeze-live-authority')
            os.lseek(fd,0,os.SEEK_SET)
            fcntl.fcntl(fd,fcntl.F_ADD_SEALS,flags)
            need(fcntl.fcntl(fd,fcntl.F_GET_SEALS)&flags==flags,'cannot-seal-live-authority')
        res=subprocess.run(['/usr/bin/ssh-keygen','-Y','verify','-I',who,'-n',ns,'-f',f'/proc/self/fd/{fds[0]}','-s',f'/proc/self/fd/{fds[1]}'],
              input=payload,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,pass_fds=tuple(fds),timeout=10,
              env=ENV,cwd='/',check=False)
        need(res.returncode==0,'separate-live-signature-refused')
    finally:
        for fd in fds:os.close(fd)


def authorities(include_observation=True):
    keys={r:read(TRUST/r,512) for r in ROLES if include_observation or r!="observation"}
    pins={r:public(x,r) for r,x in keys.items()}
    need(len(set(pins.values()))==len(keys),'live-authorities-not-independent')
    return keys,pins


def envelope(path,limit,key,role):
    raw=read(path,limit);sig=read(Path(str(path)+'.sig'),2048)
    verify(raw,sig,key,role)
    return raw,sig
