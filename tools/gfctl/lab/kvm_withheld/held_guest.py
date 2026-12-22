"""Private synthetic source data and destination readback for the withheld-selection qualification."""
import importlib.util
import json
import os
from pathlib import Path
import re
import secrets
import sys
import sqlite3
from contextlib import closing

CD = Path('/mnt/gfctl-dr-input')
spec = importlib.util.spec_from_file_location('fixture', CD / 'guest.py')
f = importlib.util.module_from_spec(spec)
spec.loader.exec_module(f)
point_re = re.compile('[a-f0-9]{64}')
release = '3da3c9d10177e75ceeb9508dcecfe7fd06049492'
image = 'sha256:4c1b3242a7d09a785451ff86f10f7c2d7f03132a926e11e0309ad3da8e49456d'


def source():
    i = f.INFO
    f.need(i['role'] == 'a' and i.get('planned') is True and i.get('workload') == 'stock-r3-three-guest',
           'pre-fence disposable source required')
    f.need(f.run('blockdev', '--getro', '/dev/vdb').stdout.strip() == b'0', 'source disk is not writable')
    db = f.DATA / 'source/state/SQLite.db'
    with closing(sqlite3.connect(db.as_uri() + '?mode=ro', uri=True)) as cx:
        rows = cx.execute('SELECT title FROM communication_message').fetchall()
    f.need(len(rows) == 1 and re.fullmatch('GF3-A-[a-f0-9]{36}', rows[0][0]), 'wrong fixture row')
    return db, rows[0][0]


def warm():
    db, tag = source()
    f.wheel_load()
    from gfctl.core import backup
    vault = f.DATA / 'warm-vault'
    vault.mkdir(mode=0o700)
    bundle = backup.capture(vault, db, release=release, image_digest=image, kind='full-dr')
    doc = backup.verify(bundle)
    # Select the normal writable per-source staging directory before the physical fence, never the cold session.
    auth = {k: f.INFO[k] for k in ('user', 'http_password', 'repo_password', 'ca')}
    return dict(backup=doc['backup_id'], manifest=backup.manifest_digest(bundle), snapshot=f.upload(auth, bundle)[0],
                marker=f.hashlib.sha256(tag.encode()).hexdigest())


def advance():
    db, old = source()
    new = 'GF3-A-' + secrets.token_hex(18)
    f.need(new != old, 'same fixture row')
    old_hash = f.hashlib.sha256(old.encode()).hexdigest()
    marker = f.DATA / 'prepared-marker'
    f.need(marker.read_text() == old_hash, 'wrong prepared source')
    with closing(sqlite3.connect(db.as_uri() + '?mode=rw', uri=True)) as cx:
        f.need(cx.execute('UPDATE communication_message SET title=? WHERE title=?', (new, old)).rowcount == 1,
               'not a unique synthetic source row')
        cx.commit()
    new_hash = f.hashlib.sha256(new.encode()).hexdigest()
    marker.write_text(new_hash, encoding='ascii')
    return dict(before=old_hash, after=new_hash)


def final(warm_sid, final_sid):
    f.need(f.INFO['role'] == 'storage' and all(point_re.fullmatch(x) for x in (warm_sid, final_sid))
           and warm_sid != final_sid, 'two distinct immutable storage IDs required')
    rows = json.loads(f.rest_local('snapshots', '--json'))
    f.need(len(rows) == 2 and {r['id'] for r in rows} == {warm_sid, final_sid}, 'unexpected immutable snapshot set')
    f.rest_local('check', '--read-data')
    raw = f.rest_local('dump', final_sid, '/manifest.json')
    doc = json.loads(raw)
    for entry in doc['files']:
        name = entry['name']
        f.need(name == 'SQLite.db' or bool(re.fullmatch('communication-gifs/[a-f0-9]{32}\\.gif', name)), 'unreviewed member')
        data = f.rest_local('dump', final_sid, '/' + name)
        f.need(f.hashlib.sha256(data).hexdigest() == entry['sha256'] and len(data) == entry['size'], 'wrong stored bytes')
    return dict(snapshot=final_sid, backup=doc['backup_id'], manifest=f.hashlib.sha256(raw).hexdigest(),
                captured_at=doc['captured_at'], backup_type=doc['backup_type'], release=doc['compatibility']['release'],
                image=doc['compatibility']['image_digest'], files=[{k:x[k] for k in ('name','size','sha256')} for x in doc['files']],
                repository=json.loads(f.rest_local('cat','config'))['id'])


def held():
    f.need(f.INFO['role'] == 'b' and f.INFO['planned'], 'destination only')
    out = f.read_target()  # Read-only SQLite/GIF/EF checks on an actual installed materialization.
    db = f.DATA / 'prepared/SQLite.db'
    f.need(db.is_file() and not db.is_symlink() and db.stat().st_dev == f.DATA.stat().st_dev, 'invalid primary')
    with closing(sqlite3.connect(db.as_uri() + '?mode=ro&immutable=1', uri=True)) as cx:
        f.need(cx.execute('SELECT name FROM sqlite_master WHERE type="table"').fetchall() == [('empty_enrollment',)],
               'primary was promoted or modified')
    absent = ('/etc/gfctl-v2/writer-boundary.json', '/run/gfctl-lab/writer-permit.json', '/run/docker.sock')
    f.need(all(not os.path.lexists(p) for p in absent), 'a writer or activation permit is present')
    return dict(staged=out, primary_sha256=f.sha(db), primary_inode=db.stat().st_ino,
                primary_device=db.stat().st_dev, writer_permit_absent=True, runtime_absent=True)


if __name__ == '__main__':
    os.umask(0o077)
    try:
        g=f.guard()
        f.need(f.INFO.get('withheld') is True and f.INFO['run'] == sys.argv[2] and
               g['vm_uuid'] == sys.argv[3] and g['disk'] == sys.argv[4], 'wrong isolated case')
        action = sys.argv[1]
        if action == 'final':
            f.need(len(sys.argv) == 7, 'two snapshot IDs required'); result=final(*sys.argv[5:])
        else:
            f.need(len(sys.argv) == 5, 'unexpected request'); result={'warm':warm,'advance':advance,'held':held}[action]()
        print(json.dumps(result,sort_keys=True))
    except Exception as exc:
        # Never include subprocess arguments or guest bytes, keys or credentials.
        print('GFCTL_DR_GUEST_REFUSAL withheld',type(exc).__name__,file=sys.stderr)
        raise SystemExit(3)
