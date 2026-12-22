"""Emit inert exact-Git publisher material metadata. Never install, sign, launch or contact a host."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

BASE = 'deploy/security/'
FORMAT = 'gf3-same-host-managed-hook-publisher-material/1'
PUBLISHER_NAMESPACE = 'gf3-same-host-managed-hooks-publisher-v1'
PROFILE = '1a8d5da3f2a1e874bba2a8e59232fee01cec880f'
PAYLOAD = {
    'prepare': ('gf3_prepare_release.py', 'f1e30af2fa45ed254558008e7550f52b5df2c8009f28661cb915024f107e16c9'),
    'engine': ('gf3_release.py', '528cb72d40bf1f5df0b7cfb31461566e4071306b3398e98ff8181616099ddf4e'),
    'control': ('gf3_same_host_control.py', None),
}
PRESERVED = {
    'maintenance': ('gf3_maintenance.py', '318b96620fa41a22a83a8ea10f857a09fedae710f202067ceeb22feb8c7c0c28'),
    'guard': ('gf3_guard.py', '9ca23ea687268ff39d25c8c5951dbc5678f29d24bd95dd1e911b379eff1d5b91'),
    'guard_service': ('gf3-guard.service', '0981e50ffceaed4bbc5a41f7f7bc284b4aabba3675b8986b5d0c6e3ea2bfbe4e'),
    'guard_timer': ('gf3-guard.timer', 'cf467e8b0b63ecc526d055f0252e132608079cd09db1b540e7ab96a9518bcf81'),
}
HEX40 = r'[0-9a-f]{40}'
MAX_BLOB = 2 << 20
ENV = {'PATH': os.defpath, 'LC_ALL': 'C', 'HOME': '/nonexistent', 'GIT_OPTIONAL_LOCKS': '0',
       'GIT_ALLOW_PROTOCOL': '', 'GIT_NO_LAZY_FETCH': '1', 'GIT_TERMINAL_PROMPT': '0',
       'GIT_NO_REPLACE_OBJECTS': '1', 'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_NOSYSTEM': '1'}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def canonical(doc):
    return (json.dumps(doc, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False) + '\n').encode('ascii')


def source_material(repo, revision):
    require(re.fullmatch(HEX40, revision) is not None, 'exact reviewed commit required')

    def git(*args):
        return subprocess.check_output(['/usr/bin/git', '-C', os.fspath(repo), *args], env=ENV,
                                       stderr=subprocess.DEVNULL, timeout=30)

    require(git('rev-parse', '--verify', revision + '^{commit}').decode('ascii').strip() == revision,
            'source object differs from exact commit')
    tree = git('rev-parse', '--verify', revision + '^{tree}').decode('ascii').strip()
    require(re.fullmatch(HEX40, tree) is not None, 'unrecognized source tree')
    entries = {BASE + name: (key, pin) for key, (name, pin) in {**PAYLOAD, **PRESERVED}.items()}
    found = {}
    for row in git('ls-tree', '-r', '-z', revision, '--', *entries).split(b'\0'):
        if not row:
            continue
        left, name = row.split(b'\t', 1)
        mode, kind, oid = left.split()
        path = name.decode('ascii')
        obj = oid.decode('ascii')
        require(path in entries and path not in found and mode == b'100644' and kind == b'blob'
                and re.fullmatch(HEX40, obj) is not None, 'unexpected source path/mode/object')
        size = int(git('cat-file', '-s', obj))
        require(0 < size <= MAX_BLOB, 'managed source blob is outside its bound')
        raw = git('cat-file', 'blob', obj)
        require(len(raw) == size and hashlib.sha1(f'blob {size}\0'.encode('ascii') + raw).hexdigest() == obj,
                'managed raw Git object differs from tree')
        sha256 = hashlib.sha256(raw).hexdigest()
        role, pin = entries[path]
        if role in PRESERVED:
            require(sha256 == pin, 'preserved legacy component differs from reviewed profile')
        found[path] = (role, {'repository_path': path, 'git_blob': obj, 'sha256': sha256, 'bytes': size})
    require(found.keys() == entries.keys(), 'managed source allowlist is incomplete')
    payload = {role: row for role, row in found.values() if role in PAYLOAD}
    require(all(payload[k]['sha256'] != pin for k, (_, pin) in PAYLOAD.items()), 'missing managed hook modification')
    return {
        'kind': FORMAT, 'unsigned': True, 'installs': False, 'activates': False, 'service_enable': False,
        'intended_signature_namespace': PUBLISHER_NAMESPACE,
        'source_commit': revision, 'source_tree': tree, 'existing_v1_profile': PROFILE,
        'payload': payload,
        'must_preserve': {role: row for role, row in found.values() if role in PRESERVED},
        'managed_replacements_expected_before': {role: pin for role, (_, pin) in PAYLOAD.items()},
        'scope': 'publisher-material-only-no-site-or-writer-grant',
    }


def main():
    args = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    args.add_argument('--repo', required=True, type=Path)
    args.add_argument('--revision', required=True)
    o = args.parse_args()
    try:
        sys.stdout.buffer.write(canonical(source_material(o.repo, o.revision)))
        return 0
    except (OSError, ValueError, UnicodeError, subprocess.SubprocessError):
        print('MANAGED_SOURCE_MATERIAL_REFUSED', file=sys.stderr)
        return 3


if __name__ == '__main__':
    raise SystemExit(main())
