"""Capture/re-verify offline release origin, not permission to roll back a live DB.

The caller binds the returned release and exact evidence to a successful historical
native transaction/host. A caller-provided digest or standalone directory is never a
rollback grant. No image is started, traffic changed or database rolled back here.
"""
from __future__ import annotations

import base64
import hashlib
import os
import re
import stat
import tempfile
from pathlib import Path

from gfctl.adapters import ssh_release_consumer as gate

ROOT = Path('/etc/gfctl-v2/ssh-managed/trusted-root.jsonl')
CAP = 3 << 20
FILES = {'release.json':64 << 10, 'manifest.raw':512 << 10, 'bundle.json':CAP, 'issuer-git.json':CAP}
NAMES = ('commit', 'root', 'github', 'workflows', 'issuer')
REVIEW_REPO = Path('/opt/gf/.git')


def need(ok, why):
    gate.need(ok, why)


def pin(x):
    need(gate.matches(r'[a-f0-9]{64}', x), 'missing separately enrolled SHA-256 trust pin')


def oid(kind, raw):
    # Git's standard object identification, not an independent authorization.
    return hashlib.sha1(kind.encode()+b' '+str(len(raw)).encode()+b'\0'+raw).hexdigest()


def entry(raw, needle, valid_modes):
    need(type(raw) is bytes and 0 < len(raw) <= 512 << 10, 'issuer Git tree is unavailable or unbounded')
    found = []; at = 0
    while at < len(raw):
        space = raw.find(b' ', at); nul = raw.find(b'\0', space+1)
        need(at < space < nul and nul+21 <= len(raw), 'malformed reviewed issuer Git tree')
        if raw[space+1:nul] == needle:
            need(raw[at:space] in valid_modes, 'issuer source is not an ordinary reviewed tree/blob')
            found.append(raw[nul+1:nul+21].hex())
        at=nul+21
    need(len(found) == 1, 'issuer Git tree entry missing or ambiguous')
    return found[0]


def root_oid(commit):
    first, sep, _ = commit.partition(b'\n')
    need(sep and re.fullmatch(rb'tree [0-9a-f]{40}',first), 'invalid signer Git commit root')
    return first[5:].decode('ascii')


def check_lineage(evidence, release, expected_kernel):
    """Prove reviewed YAML bytes AND gate policy belong to certificate's exact commit, entirely offline."""
    pin(expected_kernel)
    need(type(evidence) is dict and set(evidence) == set(NAMES), 'incomplete offline issuer provenance')
    objects = []
    for key in NAMES:
        value=evidence[key];need(type(value) is str and len(value)<=720 << 10,'unbounded offline issuer object')
        raw=base64.b64decode(value,validate=True);need(0 < len(raw) <= 512<<10,'empty or oversized offline issuer object');objects.append(raw)
    commit,root,github,workflows,issuer=objects
    need(oid('commit',commit)==release['publisher_sha'] and root_oid(commit)==oid('tree',root)
         and entry(root,b'.github',{b'40000'})==oid('tree',github)
         and entry(github,b'gfctl_publisher',{b'40000'})==release['gate_policy_revision']
         and entry(github,b'workflows',{b'40000'})==oid('tree',workflows)
         and entry(workflows,b'gfctl-release-publisher.yml',{b'100644'})==oid('blob',issuer)
         and hashlib.sha256(issuer).hexdigest()==expected_kernel, 'retained issuer kernel or policy is not in the signed Git revision')


def read_git(get, release):
    commit=get('commit',release['publisher_sha']);root=get('tree',root_oid(commit));github=get('tree',entry(root,b'.github',{b'40000'}))
    workflows=get('tree',entry(github,b'workflows',{b'40000'}));issuer=get('blob',entry(workflows,b'gfctl-release-publisher.yml',{b'100644'}))
    return {k:base64.b64encode(v).decode('ascii') for k,v in zip(NAMES,(commit,root,github,workflows,issuer))}


def obtain_git(h, release):
    """Try the existing complete owned checkout first. Otherwise fetch a bounded ephemeral
    promisor repo from the same fixed GitHub origin; no checkout, hooks, global config or deployment.
    Only five small original Git objects survive in the retained directory.
    """
    env={'PATH':'/usr/bin:/bin','HOME':'/nonexistent','LC_ALL':'C','GIT_CONFIG_NOSYSTEM':'1','GIT_CONFIG_GLOBAL':'/dev/null',
         'GIT_TERMINAL_PROMPT':'0','GIT_NO_REPLACE_OBJECTS':'1','GIT_OPTIONAL_LOCKS':'0','GIT_NO_LAZY_FETCH':'1'}
    def git(repo,args,ge,cap=512<<10):
        return gate.bounded(['/usr/bin/prlimit','--fsize=67108864','--as=1073741824','--cpu=30','--','/usr/bin/git',
                             '-c','protocol.allow=never','-c','protocol.https.allow='+('never' if repo==REVIEW_REPO else 'always'),'-c','http.followRedirects=false',
                             '-c','core.hooksPath=/dev/null','-c','core.fsmonitor=false','--git-dir='+str(repo),*args],
                            ge,limit=cap,timeout=45,label='read exact issuer Git objects')
    try:
        return read_git(lambda t,o:git(REVIEW_REPO,['cat-file',t,o],env),release)
    except gate.ReleaseHold:
        pass
    # Repo may be private. The credential never enters argv, logs, remote URL or stored config.
    credentials=base64.b64encode(('x-access-token:'+h.token).encode()).decode('ascii')
    url='https://github.com/'+gate.REPO+'.git'
    ge={**env,'GIT_CONFIG_COUNT':'1','GIT_CONFIG_KEY_0':'http.'+url+'.extraHeader','GIT_CONFIG_VALUE_0':'Authorization: Basic '+credentials}
    ge.pop('GIT_NO_LAZY_FETCH')
    with tempfile.TemporaryDirectory(prefix='gfctl-signer-source-') as td:
        repo=Path(td)/'git';git(repo,['init','--bare','--template='],ge,65536)
        git(repo,['remote','add','origin',url],ge,65536)
        git(repo,['fetch','--no-tags','--no-recurse-submodules','--depth=1','--filter=tree:0','origin',release['publisher_sha']],ge,65536)
        return read_git(lambda t,o:git(repo,['cat-file',t,o],ge),release)


def protected_dir(directory):
    directory=Path(directory)
    need(directory.is_absolute() and '..' not in directory.parts,'retained proof requires an absolute custody path')
    for ancestor in reversed([directory,*directory.parents]):
        s=ancestor.lstat();need(stat.S_ISDIR(s.st_mode) and not s.st_mode & 0o022 and s.st_uid==s.st_gid==0,'retained proof directory custody invalid')
    return directory


def root_pin(expected):
    pin(expected);need(hashlib.sha256(gate.protected_bytes(ROOT,512<<10)).hexdigest()==expected,'trusted Sigstore root changed; separate approval required')


def local_verify(directory, release):
    # Both files are bounded root-only regular files verified by the caller before invoking gh; the
    # trusted roots come from SEPARATE site custody and not from any release directory or network.
    env={'PATH':'/usr/bin:/bin','LC_ALL':'C','HOME':'/nonexistent','GH_CONFIG_DIR':'/nonexistent','GH_HOST':'github.com',
         'GH_PROMPT_DISABLED':'1','GH_NO_UPDATE_NOTIFIER':'1','GH_NO_EXTENSION_UPDATE_NOTIFIER':'1',
         'HTTP_PROXY':'http://127.0.0.1:9','HTTPS_PROXY':'http://127.0.0.1:9','NO_PROXY':''}
    sha=release['publisher_sha'];need(gate.matches(gate.SHA,sha),'invalid retained signer commit')
    raw=gate.bounded(['/usr/bin/gh','attestation','verify',str(directory/'manifest.raw'),'--bundle',str(directory/'bundle.json'),
                      '--custom-trusted-root',str(ROOT),'--repo',gate.REPO,'--signer-workflow',gate.REPO+'/'+gate.PUBLISHER,
                      '--source-ref',gate.MASTER,'--signer-digest',sha,'--source-digest',sha,'--deny-self-hosted-runners',
                      '--predicate-type',gate.PREDICATE,'--cert-oidc-issuer','https://token.actions.githubusercontent.com',
                      '--hostname','github.com','--format','json'],env,limit=4*gate.MIB,timeout=20,label='offline retained release signature')
    return gate.doc(raw)


def verify(directory, kernel_sha256, root_sha256):
    directory=protected_dir(directory)
    need(stat.S_IMODE(directory.lstat().st_mode)==0o700 and {x.name for x in directory.iterdir()}==FILES.keys(), 'retained release is incomplete or has unexpected files')
    raw={name:gate.protected_bytes(directory/name,cap) for name,cap in FILES.items()}
    root_pin(root_sha256);r=gate.doc(raw['release.json']);facts=gate.manifest_facts(raw['manifest.raw'])
    need(type(r) is dict and gate.matches(gate.SHA,r.get('target_sha')) and gate.matches(gate.SHA,r.get('tree')),'invalid retained release binding')
    check_lineage(gate.doc(raw['issuer-git.json']),r,kernel_sha256)
    # Only current enrollment; no GitHub/PAT/registry access for historical verification.
    class Local:
        p=gate.enrollment(gate.doc(gate.protected_bytes(gate.TRUST,8192)))
    verified=gate.signed(Local,local_verify(directory,r),(r['target_sha'],r['tree']),facts)
    need(len(verified)==1 and gate.encoded(verified[0])==gate.encoded(r),'stored admission differs from verified historical release')
    return verified[0]


def verify_retained_release(directory, *, kernel_sha256, root_sha256):
    return gate.safe(verify,directory,kernel_sha256,root_sha256)


class Capture:
    def __init__(self,h):self.real=h;self.p=h.p;self.api=h.api
    def manifest(self,ref):self.raw=self.real.manifest(ref);return self.raw
    def attestations(self,ref):self.rows=self.real.attestations(ref);return self.rows


def fsync_dir(p):
    fd=os.open(p,os.O_DIRECTORY|os.O_NOFOLLOW|os.O_RDONLY|os.O_CLOEXEC)
    try:os.fsync(fd)
    finally:os.close(fd)


def capture(release, directory, kernel_sha256, root_sha256):
    directory=Path(directory);protected_dir(directory.parent);need(directory.name not in ('.','..','') and not os.path.lexists(directory), 'retained destination exists')
    root_pin(root_sha256);pin(kernel_sha256)
    h=gate.System();t=Capture(h);actual=gate.inspect(t)
    need(gate.encoded(actual)==gate.encoded(release),'selected release is no longer current at capture')
    facts=gate.manifest_facts(t.raw);want=(actual['target_sha'],actual['tree'])
    bundle=None
    for row in t.rows:
        if gate.signed(h,[row],want,facts)==[actual]:
            b=row.get('attestation',{}).get('bundle')
            if type(b) is dict:
                bundle=gate.encoded(b);break
    need(bundle,'verified raw Sigstore bundle not returned')
    evidence=obtain_git(h,actual);check_lineage(evidence,actual,kernel_sha256)
    contents={'release.json':gate.encoded(actual),'manifest.raw':t.raw,'bundle.json':bundle,'issuer-git.json':gate.encoded(evidence)}
    need(all(0<len(b)<=FILES[n] for n,b in contents.items()),'retained source exceeds evidence budget')
    directory.mkdir(mode=0o700);created=[]
    try:
        for name,data in contents.items():
            p=directory/name;fd=os.open(p,os.O_WRONLY|os.O_NOFOLLOW|os.O_CLOEXEC|os.O_CREAT|os.O_EXCL,0o600);created.append(p)
            with os.fdopen(fd,'wb') as f:f.write(data);f.flush();os.fsync(f.fileno())
        fsync_dir(directory);fsync_dir(directory.parent)
        return verify(directory,kernel_sha256,root_sha256)
    except BaseException:
        # Only the files exclusively created here. Never garbage-collect past successful evidence.
        for p in reversed(created):p.unlink(missing_ok=True)
        directory.rmdir();fsync_dir(directory.parent);raise


def capture_retained_release(release, directory, *, kernel_sha256, root_sha256):
    return gate.safe(capture,release,directory,kernel_sha256,root_sha256)
