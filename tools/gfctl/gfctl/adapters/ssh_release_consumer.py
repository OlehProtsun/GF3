"""One-host [11] release intake. This module never executes or tags an image.

The discovery tag is an untrusted pointer, not release authority. Only the exact
attested linux/amd64 manifest with fresh independent GitHub observations may be
staged. Missing enrollment, tools, network, or ambiguous proof means HOLD.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import selectors
import signal
import stat
import subprocess
import time
from pathlib import Path

from gfctl.core.release import OCI_CONFIG, OCI_LAYER, OCI_MANIFEST, REF, REPO

REPO_ID = 1086715477
GATE_ID = 'gf3-single-host-release'
REQUIRED = {'compiled-ef', 'exact-protected-push', 'qualified-platform-image', 'reviewed-ci-controls'}
CI_PATH = r'\.github/workflows/[A-Za-z0-9][A-Za-z0-9_.-]{0,100}\.ya?ml'
PUBLISHER = '.github/workflows/gfctl-release-publisher.yml'
MASTER = 'refs/heads/master'
PREDICATE = 'https://github.com/OlehProtsun/GF3/attestations/single-host-release/v1'
TRUST = Path('/etc/gfctl-v2/ssh-release-trust.json')
TOKEN = Path('/etc/gfctl-v2/ssh-release/github.token')
REGISTRY = Path('/etc/gfctl-v2/ssh-release/registry/config.json')
DIGEST = r'sha256:[a-f0-9]{64}'
SHA = r'[a-f0-9]{40}'
SAFE_NAME = r'ghcr\.io/olehprotsun/[a-z0-9]+(?:[._-][a-z0-9]+)*'
MIB = 1 << 20
GIB = 1 << 30


class ReleaseHold(RuntimeError):
    """Safe, operator-displayable failure; never includes argv, tokens or remote output."""


def need(ok, reason):
    if not ok:
        raise ReleaseHold(reason)


def matches(pattern, value):
    return isinstance(value, str) and re.fullmatch(pattern, value) is not None


def pos(value):
    return type(value) is int and 0 < value < 1 << 63


def digest(raw):
    return 'sha256:' + hashlib.sha256(raw).hexdigest()


def encoded(value):
    return json.dumps(value, separators=(',', ':'), sort_keys=True, ensure_ascii=True, allow_nan=False).encode('ascii')


def doc(raw):
    def pairs(xs):
        d = dict(xs)
        need(len(d) == len(xs), 'duplicate evidence fields')
        return d
    try:
        return json.loads(raw, object_pairs_hook=pairs, parse_constant=lambda _: need(False, 'invalid evidence number'))
    except (ValueError, RecursionError, UnicodeError):
        raise ReleaseHold('invalid release evidence JSON') from None


def enrollment(p):
    need(type(p) is dict and set(p) == {'schema', 'repository_id', 'image_name', 'publisher_sha'}
         and type(p['schema']) is int and p['schema'] == 1 and p['repository_id'] == REPO_ID
         and type(p['repository_id']) is int and matches(SAFE_NAME, p['image_name']) and len(p['image_name']) <= 160
         and matches(SHA, p['publisher_sha']), 'reviewed SSH release policy required')
    return p


def protected_bytes(path, limit):
    """Follow neither links nor a mutable ancestor. No credential appears in an error."""
    fd = os.open('/', os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        for part in path.parts[1:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=fd)
            os.close(fd)
            fd = child
            s = os.fstat(fd)
            need(s.st_uid == s.st_gid == 0 and not s.st_mode & 0o022, 'release enrollment custody invalid')
        with os.fdopen(os.open(path.name, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=fd), 'rb') as f:
            s = os.fstat(f.fileno())
            need(stat.S_ISREG(s.st_mode) and stat.S_IMODE(s.st_mode) == 0o600 and s.st_uid == s.st_gid == 0
                 and s.st_nlink == 1 and 0 < s.st_size <= limit, 'release enrollment custody invalid')
            out = f.read(limit + 1)
            need(len(out) == s.st_size, 'release enrollment changed while reading')
            return out
    except OSError:
        raise ReleaseHold('SSH release enrollment or pull-only credential unavailable') from None
    finally:
        os.close(fd)


def bounded(argv, env, *, limit, timeout, label):
    deadline = time.monotonic() + timeout
    try:
        proc = subprocess.Popen(argv, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True)
    except OSError:
        raise ReleaseHold(label + ': required executable unavailable') from None
    try:
        out = bytearray()
        with selectors.DefaultSelector() as sel:
            sel.register(proc.stdout, selectors.EVENT_READ)
            while True:
                left = deadline - time.monotonic()
                need(left > 0 and sel.select(left), label + ': timed out')
                b = os.read(proc.stdout.fileno(), min(65536, 1 + limit - len(out)))
                if not b:
                    break
                out.extend(b)
                need(len(out) <= limit, label + ': output exceeds bound')
        need(proc.wait(timeout=max(0.01, deadline - time.monotonic())) == 0, label + ': failed or unavailable')
        return bytes(out)
    except (OSError, subprocess.TimeoutExpired):
        raise ReleaseHold(label + ': failed or timed out') from None
    finally:
        proc.stdout.close()
        try:
            # Kill descendants holding pipes even if the group leader has exited on failure.
            if proc.returncode is None:
                os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait()


def live_overlay(raw):
    # The kernel exposes the overlay's backing capacity via fstatvfs(proc/PID/root).
    # Do not depend on textual upperdir= or Docker's legacy GraphDriver.Data field.
    need(0 < len(raw) <= 2*MIB, 'active app mount inventory unavailable')
    roots = []
    for line in raw.splitlines():
        left, _, right = line.partition(b' - ')
        cols, opts = left.split(), right.split()
        if len(cols) > 4 and cols[4] == b'/':
            roots.append(opts[0] if opts else None)
    need(roots == [b'overlay'], 'unqualified active app root filesystem')


def stage_floor(proof):
    # Absolute worst-case tar entry count, rather than a fixed inode threshold only.
    unpacked = proof['unpacked_bytes']
    return 2*GIB + 3*unpacked + 2*proof['compressed_bytes'], 65536 + (unpacked + 511)//512


class System:
    def __init__(self):
        self.p = enrollment(doc(protected_bytes(TRUST, 8192)))
        auth = doc(protected_bytes(REGISTRY, 32768))
        need(isinstance(auth, dict) and set(auth) == {'auths'} and isinstance(auth['auths'], dict)
             and set(auth['auths']) == {'ghcr.io'} and type(auth['auths']['ghcr.io']) is dict
             and set(auth['auths']['ghcr.io']) == {'auth'} and matches(r'[A-Za-z0-9+/=]{4,8192}', auth['auths']['ghcr.io']['auth']),
             'dedicated GHCR pull-only Docker config required')
        raw = protected_bytes(TOKEN, 4096).rstrip(b'\n')
        need(re.fullmatch(rb'[A-Za-z0-9_.-]{10,4096}', raw), 'dedicated GitHub read credential required')
        self.token = raw.decode('ascii')
        self.env = {'PATH': '/usr/sbin:/usr/bin:/sbin:/bin', 'HOME': '/root', 'LC_ALL': 'C',
                    'GH_NO_UPDATE_NOTIFIER': '1', 'GH_NO_EXTENSION_UPDATE_NOTIFIER': '1', 'GH_PROMPT_DISABLED': '1',
                    'GH_CONFIG_DIR': '/etc/gfctl-v2/ssh-release/gh', 'GH_HOST': 'github.com',
                    'DOCKER_CONFIG': str(REGISTRY.parent)}

    def api(self, path):
        prefix = '/repos/' + REPO
        output = bounded(['/usr/bin/gh', 'api', '--hostname', 'github.com', '--method', 'GET',
                          '-H', 'X-GitHub-Api-Version: 2022-11-28', '-H', 'Cache-Control: no-cache', prefix + path],
                         {**self.env, 'GH_TOKEN': self.token}, limit=4 * MIB, timeout=16, label='GitHub release read')
        return doc(output)

    def manifest(self, ref):
        return bounded(['/usr/bin/skopeo', 'inspect', '--tls-verify=true', '--authfile', str(REGISTRY), '--raw', 'docker://' + ref],
                       self.env, limit=512 * 1024, timeout=25, label='GHCR manifest read')

    def attestations(self, ref):
        # Read verified certificate digests below, not an unsigned ref/manifest hint.
        result = bounded(['/usr/bin/gh', 'attestation', 'verify', 'oci://' + ref, '--hostname', 'github.com', '--repo', REPO,
                          '--signer-workflow', REPO + '/' + PUBLISHER, '--source-ref', MASTER, '--deny-self-hosted-runners',
                          '--cert-oidc-issuer', 'https://token.actions.githubusercontent.com', '--predicate-type', PREDICATE,
                          '--limit', '32', '--format', 'json'], {**self.env, 'GH_TOKEN': self.token},
                         limit=4 * MIB, timeout=45, label='official GitHub attestation verification')
        return doc(result)

    def docker(self, *args, limit=256 * 1024, timeout=20):
        return bounded(['/usr/bin/docker', '--host=unix:///var/run/docker.sock', '--config', str(REGISTRY.parent), *args],
                       self.env, limit=limit, timeout=timeout, label='local Docker ' + args[0])

    def space(self, proof):
        # Fixed names/sockets and bounded metadata only; no command is run in the app.
        fmt = '{{json .DockerRootDir}} {{json .OSType}} {{json .Architecture}}'
        info = self.docker('info', '--format', fmt).strip().split()
        need(len(info) == 3 and (doc(info[0]), doc(info[1])) == ('/var/lib/docker', 'linux') and doc(info[2]) in ('amd64','x86_64'),
             'unqualified Docker engine or data store path')
        def app_pid():
            pid = doc(self.docker('container', 'inspect', '--format', '{{json .State.Pid}}', 'gf3-gf3-app-1'))
            need(pos(pid) and pid > 1, 'no running stock GF3 app to establish storage layout')
            return pid
        pid = app_pid()
        with open(f'/proc/{pid}/mountinfo', 'rb') as f:
            live_overlay(f.read(2*MIB + 1))
        fd = os.open(f'/proc/{pid}/root', os.O_PATH | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            capacities = [os.fstatvfs(fd)]
            need(pid == app_pid(), 'active snapshot mount changed')
        finally:
            os.close(fd)
        for path in map(Path, ('/', '/var/lib/docker', '/var/lib/containerd')):
            need(path.resolve(strict=True) == path and path.is_dir(), 'storage directory not canonical or unavailable')
            capacities.append(os.statvfs(path))
        floor, inodes = stage_floor(proof)
        need(all(c.f_bavail*c.f_frsize >= floor and c.f_favail >= inodes for c in capacities),
             'insufficient verified disk/inode headroom for image staging')

    def pull(self, ref):
        self.docker('pull', '--quiet', '--platform=linux/amd64', ref, limit=64 * 1024, timeout=900)

    def local(self, ref):
        return doc(self.docker('image', 'inspect', ref, limit=2*MIB))


def inventory(d, name):
    rows = d.get(name) if type(d) is dict else None
    need(type(rows) is list and 0 < len(rows) <= 100 and type(d.get('total_count')) is int and d['total_count'] == len(rows)
         and all(type(x) is dict for x in rows), 'incomplete GitHub ' + name + ' inventory')
    return rows


def repository(r):
    return type(r) is dict and r.get('full_name') == REPO and type(r.get('id')) is int and r['id'] == REPO_ID


def branch(h, name):
    b = h.api('/branches/'+name)
    need(isinstance(b, dict) and b.get('name') == name and b.get('protected') is True,
         'protected ' + name + ' branch required for release admission')
    c = b.get('commit', {})
    sha = c.get('sha'); tree = c.get('commit', {}).get('tree', {}).get('sha')
    need(matches(SHA, sha) and matches(SHA, tree), 'invalid protected branch HEAD/tree')
    return sha, tree


def witness(value, sha):
    need(type(value) is dict and all(pos(value.get(k)) for k in ('workflow_id','run_id','run_attempt')) and
         matches(CI_PATH, value.get('path')) and value['path'] != PUBLISHER and matches(SHA, value.get('blob_sha')) and
         value.get('event') == 'push' and value.get('head_sha') == sha, 'invalid signed source CI witness')
    return {k:value[k] for k in ('workflow_id','path','blob_sha','run_id','run_attempt','event','head_sha')}


def current_ci(h, c):
    sha, wid, path = c['head_sha'], c['workflow_id'], c['path']
    f = h.api(f'/contents/{path}?ref={sha}')
    need(type(f) is dict and f.get('type') == 'file' and f.get('path') == path and f.get('sha') == c['blob_sha'],
         'current release gate contradicts the exact source workflow blob')
    runs = inventory(h.api(f'/actions/workflows/{wid}/runs?branch=PROD2&event=push&head_sha={sha}&per_page=100'), 'workflow_runs')
    ids, ns = set(), set()
    for r in runs:
        need(r.get('workflow_id') == wid and r.get('path') in (path, path+'@'+REF) and r.get('head_branch') == 'PROD2'
             and r.get('head_sha') == sha and r.get('event') == 'push' and repository(r.get('repository')) and repository(r.get('head_repository'))
             and all(pos(r.get(k)) for k in ('id', 'run_number', 'run_attempt')) and r['id'] not in ids and r['run_number'] not in ns,
             'ambiguous or unexpected source CI identity')
        ids.add(r['id']); ns.add(r['run_number'])
    latest = max(runs, key=lambda x:x['run_number'])
    need(latest.get('status') == 'completed' and latest.get('conclusion') == 'success', 'latest exact source CI not green')
    return (latest['id'], latest['run_attempt'])


def kernel(h, sha):
    f = h.api(f'/contents/{PUBLISHER}?ref={sha}')
    need(type(f) is dict and f.get('type') == 'file' and f.get('path') == PUBLISHER and matches(SHA, f.get('sha')) and f.get('encoding') == 'base64'
         and type(f.get('size')) is int and 0 < f['size'] <= 128*1024 and type(f.get('content')) is str, 'publisher kernel unavailable at exact revision')
    raw = base64.b64decode(''.join(f['content'].splitlines()), validate=True)
    need(len(raw) == f['size'] and hashlib.sha1(f'blob {len(raw)}\0'.encode() + raw).hexdigest() == f['sha'], 'publisher kernel content mismatch')
    return hashlib.sha256(raw).digest()


def descriptor(x, media):
    return (type(x) is dict and set(x) <= {'mediaType','size','digest','annotations'}
            and x.get('mediaType') in media and matches(DIGEST, x.get('digest')) and pos(x.get('size')))


def manifest_facts(raw):
    d = doc(raw)
    need(type(d) is dict and d.get('mediaType') == OCI_MANIFEST and d.get('schemaVersion') == 2
         and type(d['schemaVersion']) is int and set(d) <= {'schemaVersion','mediaType','config','layers','annotations'},
         'requires a single OCI image manifest, never a mutable tag or image index')
    cfg = d.get('config')
    need(descriptor(cfg, {OCI_CONFIG}) and cfg['size'] <= 2*MIB, 'invalid OCI configuration descriptor')
    layers = d.get('layers')
    need(type(layers) is list and 0 < len(layers) <= 128 and all(descriptor(x, {OCI_LAYER, 'application/vnd.oci.image.layer.v1.tar'}) for x in layers),
         'unsupported, external or ambiguous OCI image layers')
    size = sum(x['size'] for x in layers)
    need(size <= 2*GIB, 'compressed image exceeds single-host staging limit')
    return digest(raw), cfg['digest'], size


def reviewed_paths(value):
    if value is None:
        return None  # Old V1 is still valid, but cannot authorize a CI-control path exception.
    need(type(value) is dict and type(value.get('version')) is int and value['version'] == 1,
         'unsupported signed CI control path schema')
    rows = value.get('entries')
    need(type(rows) is list and len(rows) <= 64, 'signed CI control paths exceed bound')
    out = []
    seen = set()
    for r in rows:
        name = r.get('path') if type(r) is dict else None
        need(matches(r'[a-zA-Z0-9._/-]{1,256}', name) and not any(x in ('.','..','') for x in name.split('/')) and
             name not in seen and name != PUBLISHER and not name.startswith('.github/gfctl_publisher/'), 'ambiguous or protected signed CI path')
        scoped = (matches(r'\.github/workflows/[a-z0-9]+(?:-[a-z0-9]+)*\.ya?ml', name)
                  or name.startswith(('scripts/agent/', 'FrontEnd/scripts/ci-browser/')) or matches(r'FrontEnd/playwright[a-zA-Z0-9_.-]*\.config\.ts', name))
        need(scoped and not any(word in name.lower() for word in ('publish','deploy','attest','signer','credential','security','enroll','retention')),
             'signed CI exception crosses the permitted test-only control boundary')
        seen.add(name)
        state = r.get('state'); previous = r.get('previous_blob_sha')
        need((state == 'present' and r.get('mode') == '100644' and matches(SHA, r.get('blob_sha')) and (previous is None or matches(SHA, previous))) or
             (state == 'absent' and r.get('mode') is None and r.get('blob_sha') is None and matches(SHA, previous)),
             'unsupported signed CI path change')
        out.append({'path':name, 'state':state, 'mode':r.get('mode'), 'blob_sha':r.get('blob_sha'), 'previous_blob_sha':previous})
    return {'version':1, 'entries':sorted(out, key=lambda x:x['path'])}


def signed(h, rows, want, facts):
    sha, tree = want
    platform, cfg, compressed = facts
    p = h.p
    need(type(rows) is list and 0 < len(rows) < 32, 'missing or truncated verified attestation set')
    accepted = []
    for row in rows:
        v = row['verificationResult']; stmt = v['statement']; cert = v['signature']['certificate']; pred = stmt['predicate']
        need(type(pred) is dict and type(pred.get('schema')) is int and pred['schema'] == 1, 'unsupported signed release manifest version')
        gate = pred.get('gate'); ef = pred.get('ef')
        need(type(gate) is dict and gate.get('id') == GATE_ID and type(gate.get('version')) is int and gate['version'] == 1,
             'unsupported signed Release Gate ID or version')
        crit = gate.get('critical')
        need(type(crit) is list and len(crit) == len(REQUIRED) and all(type(x) is str for x in crit) and set(crit) == REQUIRED
             and 'critical' not in pred, 'unknown or missing critical Release Gate guarantees')
        need(gate.get('result') == 'passed' and matches(SHA, gate.get('policy_revision')), 'qualified release gate did not pass')
        need(type(ef) is dict and ef.get('format') == 'gfctl-ef/v1' and ef.get('provider') == 'Microsoft.EntityFrameworkCore.Sqlite' and
             matches(r'[a-f0-9]{64}', ef.get('catalog_sha256')) and matches(r'[a-f0-9]{64}', ef.get('history_sha256')) and
             type(ef.get('migration_count')) is int and 0 < ef['migration_count'] <= 8192, 'unsupported or incomplete signed EF catalog')
        need(stmt.get('_type') == 'https://in-toto.io/Statement/v1' and stmt.get('predicateType') == PREDICATE and
             stmt.get('subject') == [{'name':p['image_name'], 'digest':{'sha256':platform.removeprefix('sha256:')}}], 'attestation subject mismatch')
        source = pred['source']; ci = pred['ci']; pub = pred['publisher']
        need(type(source) is dict and source.get('repository') == REPO and type(source.get('repository_id')) is int and source['repository_id'] == REPO_ID
             and source.get('ref') == REF and source.get('sha') == sha and source.get('tree') == tree, 'signed source/head/tree differs')
        primary = witness(ci, sha); extra = ci.get('additional_required_runs', [])
        need(type(extra) is list and len(extra) <= 7, 'unsupported source CI witness set')
        proofs = [primary] + [witness(x, sha) for x in extra]
        need(len({c['workflow_id'] for c in proofs}) == len(proofs), 'ambiguous source CI witness set')
        need(type(pub) is dict and pub.get('workflow') == PUBLISHER and matches(SHA,pub.get('sha')) and
             all(pos(pub.get(k)) for k in ('run_id','run_attempt')), 'unapproved release publisher')
        run_url = f"https://github.com/{REPO}/actions/runs/{pub['run_id']}/attempts/{pub['run_attempt']}"
        signer = f'https://github.com/{REPO}/{PUBLISHER}@{MASTER}'
        need(type(v.get('verifiedTimestamps')) is list and bool(v['verifiedTimestamps']) and type(cert) is dict
             and all(cert.get(k) == val for k,val in {'runInvocationURI':run_url, 'sourceRepositoryIdentifier':str(REPO_ID),
                   'runnerEnvironment':'github-hosted','sourceRepositoryRef':MASTER,'sourceRepositoryDigest':pub['sha'],
                   'buildSignerURI':signer,'buildSignerDigest':pub['sha'],'buildTrigger':'workflow_run',
                   'issuer':'https://token.actions.githubusercontent.com'}.items()), 'publisher signing identity or invocation not verified')
        o = pred['oci']
        need(type(o) is dict and o.get('name') == p['image_name'] and o.get('platform') == 'linux/amd64' and
             o.get('manifest_digest') == platform and o.get('config_digest') == cfg and cfg != platform and pos(o.get('unpacked_bytes')) and
             o['unpacked_bytes'] <= 8*GIB and matches(r'[a-f0-9]{64}', o.get('rootfs_sha256')), 'signed OCI identity/layers/size not admitted')
        accepted.append({'target_sha':sha,'tree':tree,'ci_run_id':primary['run_id'],'ci_attempt':primary['run_attempt'],'ci_blob_sha':primary['blob_sha'],
                'ci_workflow_id':primary['workflow_id'],'ci_path':primary['path'],'ci_witnesses':proofs,'ci_paths':reviewed_paths(pred.get('ci_paths')),
                'gate_id':GATE_ID,'gate_version':1,'gate_policy_revision':gate['policy_revision'],
                'ef_catalog_sha256':ef['catalog_sha256'],'ef_history_sha256':ef['history_sha256'],'ef_migration_count':ef['migration_count'],
                'image_name':p['image_name'],'image_ref':p['image_name']+'@'+platform,'platform_digest':platform,'config_digest':cfg,
                'rootfs_sha256':o['rootfs_sha256'],'unpacked_bytes':o['unpacked_bytes'],'compressed_bytes':compressed,
                'publisher_run_id':pub['run_id'],'publisher_attempt':pub['run_attempt'],'publisher_sha':pub['sha']})
    return accepted


def current_publisher(h, release):
    run, attempt = release['publisher_run_id'], release['publisher_attempt']
    r = h.api('/actions/runs/' + str(run))
    need(isinstance(r, dict) and pos(r.get('run_attempt')) and r.get('id') == run and r['run_attempt'] == attempt
         and r.get('path') in (PUBLISHER, PUBLISHER+'@'+MASTER) and r.get('head_branch') == 'master' and r.get('event') == 'workflow_run'
         and r.get('head_sha') == release['publisher_sha'] and r.get('status') == 'completed' and r.get('conclusion') == 'success'
         and repository(r.get('repository')) and repository(r.get('head_repository')), 'attesting publication run not current and green')


def policy_tree(h, sha):
    rows = h.api('/contents/.github?ref='+sha)
    need(type(rows) is list and 0 < len(rows) < 1000, 'release policy tree inventory unavailable or truncated')
    selected = [x for x in rows if type(x) is dict and x.get('path') == '.github/gfctl_publisher']
    need(len(selected) == 1 and selected[0].get('type') == 'dir' and matches(SHA, selected[0].get('sha')), 'active release policy tree missing')
    return selected[0]['sha']


def active_issuer(h, r, current):
    # Never authorize an old signed gate if the current protected issuer has changed
    # its rules. An unrelated master commit is fine if kernel bytes and policy tree remain unchanged.
    anchor = h.p['publisher_sha']; sign = r['publisher_sha']; head = current[0]
    need(all(policy_tree(h, s) == r['gate_policy_revision'] for s in {sign, head}),
         'release policy has changed; current gate must requalify this exact release')
    if sign != anchor or head != anchor:
        approved = kernel(h,anchor)
        need(all(kernel(h,s) == approved for s in {sign,head}-{anchor}), 'publisher workflow changed; separate trust approval required')


def inspect(h):
    tip = branch(h, 'PROD2'); issuer_tip = branch(h, 'master')
    facts = manifest_facts(h.manifest(f"{h.p['image_name']}:sha-{tip[0]}"))
    ref = h.p['image_name'] + '@' + facts[0]
    proofs = signed(h, h.attestations(ref), tip, facts)
    # Ignore former attempts only when live GitHub proves them superseded. No fall-back to older green.
    # Cache identical lookups for multiple signatures; reject unexpectedly large evidence graphs.
    live, eligible = {}, []
    for release in proofs:
        fresh = True
        for c in release['ci_witnesses']:
            key = (c['workflow_id'], c['path'], c['blob_sha'])
            if key not in live:
                need(len(live) < 8, 'source CI proof set exceeds bounded live verification')
                live[key] = current_ci(h,c)
            if live[key] != (c['run_id'], c['run_attempt']):
                fresh = False
        if fresh:
            eligible.append(release)
    need(eligible and all(x == eligible[0] for x in eligible), 'no unique signed release for the latest source CI attempts')
    result = eligible[0]; current_publisher(h, result)
    active_issuer(h, result, issuer_tip)
    need(branch(h,'PROD2') == tip and branch(h,'master') == issuer_tip, 'PROD2 or protected publisher changed during verification')
    return result


def local_image(rows, r):
    need(type(rows) is list and len(rows) == 1 and type(rows[0]) is dict, 'staged image missing or ambiguous')
    d = rows[0]; desc = d.get('Descriptor')
    need(d.get('Os') == 'linux' and d.get('Architecture') == 'amd64' and
         d['Config']['Labels'].get('org.opencontainers.image.revision') == r['target_sha'] and d['RootFS'].get('Type') == 'layers',
         'staged platform, revision or filesystem mismatch')
    layers = d['RootFS'].get('Layers')
    need(type(layers) is list and 0 < len(layers) <= 128 and all(matches(DIGEST, v) for v in layers)
         and hashlib.sha256(encoded(layers)).hexdigest() == r['rootfs_sha256'], 'staged root filesystem chain differs')
    if desc is None:
        need(d.get('Id') == r['config_digest'] and type(d.get('RepoDigests')) is list and r['image_ref'] in d['RepoDigests'],
             'staged classic image lacks exact qualified registry digest')
    else:
        need(type(desc) is dict and desc.get('mediaType') == OCI_MANIFEST and desc.get('digest') == r['platform_digest'] == d.get('Id'),
             'staged containerd image lacks exact platform descriptor')


def stage(h, release):
    current = inspect(h)
    need(type(release) is dict and encoded(release) == encoded(current), 'selected release changed; re-open Deploy')
    h.space(current)
    # No tag, retag, compose, service operation, migration or app execution here.
    h.pull(current['image_ref'])
    local_image(h.local(current['image_ref']), current)
    current_publisher(h, current)
    issuer_tip = branch(h,'master'); active_issuer(h,current,issuer_tip)
    for c in current['ci_witnesses']:
        need(current_ci(h,c) == (c['run_id'],c['run_attempt']), 'source CI changed while staging; active release untouched')
    need(branch(h,'PROD2') == (current['target_sha'],current['tree']) and branch(h,'master') == issuer_tip,
         'PROD2 or protected publisher changed while staging; active release untouched')
    return current


def safe(call, *args):
    try:
        return call(*args)
    except ReleaseHold:
        raise
    except (OSError, ValueError, UnicodeError, KeyError, TypeError, RecursionError, IndexError, AttributeError):
        raise ReleaseHold('release evidence missing, unreadable or malformed') from None


def configured():
    """Local enrollment/credential custody only: not image, network or deployment readiness."""
    safe(System)
    return True


def inspect_verified_release():
    return safe(inspect, safe(System))


def stage_verified_image(release):
    return safe(stage, safe(System), release)
