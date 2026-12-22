"""Exercise the signed software slots beside the pinned v1 menu in an offline namespace."""

import errno
import fcntl
import hashlib
import json
import os
from pathlib import Path
import pty
import pwd
import re
import select
import shutil
import socket
import sqlite3
import struct
import subprocess
import sys
import termios
import time


INSTALL = Path('/opt/gfctl-v2-tool')
V1 = Path('/usr/local/bin/gfctl')
V2 = INSTALL / 'current/gfctl'
MENU_SHA = '582200f62900359d7e7593ba430c3d35ce10129e47842826bd585bab9b7b995a'
ENV = {'PATH': '/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin', 'HOME': '/root',
       'LANG': 'C.UTF-8', 'TERM': 'xterm-256color', 'GIT_CONFIG_NOSYSTEM': '1',
       'GIT_CONFIG_GLOBAL': '/dev/null', 'OPENSSL_CONF': '/dev/null'}


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def command(*args, expected=0, **kwargs):
    proc = subprocess.run([str(x) for x in args], cwd='/', env=ENV, stdin=subprocess.DEVNULL,
                          capture_output=True, timeout=16, **kwargs)
    require(proc.returncode == expected, f'{Path(str(args[0])).name} exited {proc.returncode}, expected {expected}')
    return proc.stdout


def terminal(args, markers, reply, expected=0):
    master, slave = pty.openpty()
    try:
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack('HHHH', 32, 120, 0, 0))
        proc = subprocess.Popen([str(x) for x in args], cwd='/', env=ENV, stdin=slave, stdout=slave,
                                stderr=slave, close_fds=True, start_new_session=True)
    finally:
        os.close(slave)
    buf = bytearray()
    try:
        deadline = time.monotonic() + 20
        replied = False
        while time.monotonic() < deadline and len(buf) < 1024**2:
            if select.select([master], [], [], 0.3)[0]:
                try:
                    chunk = os.read(master, 16384)
                except OSError as exc:
                    if exc.errno != errno.EIO:
                        raise
                    chunk = b''
                if not chunk:
                    break
                buf.extend(chunk)
            if not replied and all(word in buf for word in markers):
                os.write(master, reply(bytes(buf)) if callable(reply) else reply)
                replied = True
        if replied and time.monotonic() < deadline and len(buf) < 1024**2:
            require(proc.wait(timeout=8) == expected, 'interactive exit failed')
            return bytes(buf)
        missing = [word.decode('ascii') for word in markers if word not in buf]
        raise RuntimeError(f'{Path(str(args[0])).name} terminal exited {proc.poll()}, missing {missing}')
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        os.close(master)


def ssh_terminal(user):
    """Use isolated OpenSSH and the real selected program as the ordinary runner user."""
    transport = Path('/opt/ssh-component')
    transport.mkdir(mode=0o755)
    Path('/run/sshd').mkdir(mode=0o755)
    host = transport / 'host'
    key = transport / 'client'
    for path in (host, key):
        command('/usr/bin/ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', path)
    config = transport / 'sshd.conf'
    config.write_text(f'''Port 2222
ListenAddress 127.0.0.1
HostKey {host}
PidFile /run/sshd-component.pid
AuthorizedKeysFile {key}.pub
AuthenticationMethods publickey
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin no
PermitTTY yes
PermitUserRC no
UseDNS no
DisableForwarding yes
UsePAM yes
LogLevel VERBOSE
PrintMotd no
PrintLastLog no
AllowUsers {user.pw_name}
ForceCommand {V2}
''')
    known = transport / 'known_hosts'
    known.write_text('[127.0.0.1]:2222 ' + Path(f'{host}.pub').read_text())
    command('/usr/sbin/sshd', '-t', '-f', config)
    with subprocess.Popen(['/usr/sbin/sshd', '-D', '-e', '-f', str(config)], cwd='/', env=ENV,
                          stdin=subprocess.DEVNULL) as server:
        try:
            for _ in range(40):
                require(server.poll() is None, 'isolated sshd exited before binding')
                try:
                    with socket.create_connection(('127.0.0.1', 2222), timeout=0.25):
                        break
                except ConnectionRefusedError:
                    time.sleep(0.1)
            else:
                raise RuntimeError('isolated sshd did not listen')
            terminal(['/usr/bin/ssh', '-F', '/dev/null', '-tt', '-p', '2222', '-i', key,
                      '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes', '-o', 'IdentityAgent=none',
                      '-o', 'ClearAllForwardings=yes', '-o', 'StrictHostKeyChecking=yes',
                      '-o', 'GlobalKnownHostsFile=/dev/null', '-o', f'UserKnownHostsFile={known}',
                      f'{user.pw_name}@127.0.0.1'], [b'READ ONLY', b'GF3:', b'unknown'], b'q')
        finally:
            if server.poll() is None:
                server.terminate()
                try:
                    server.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    server.kill()


def check_namespace():
    require(os.geteuid() == 0 and os.getpid() == 1, 'preflight: expected root as PID 1')
    require(os.getenv('GFCTL_PTY_ISOLATED') == 'only-private-runner-mount', 'preflight: missing runner marker')
    require(socket.gethostname() == 'gfctl-side-by-side', 'preflight: unexpected UTS hostname')
    interfaces = Path('/proc/net/dev').read_text().splitlines()[2:]
    require({line.split(':', 1)[0].strip() for line in interfaces} == {'lo'},
            'preflight: network namespace has an interface other than loopback')

    mountinfo = Path('/proc/self/mountinfo').read_text().splitlines()
    for path in ('/opt', '/run', '/usr/local/bin', '/var/backups', '/var/lib', '/var/log'):
        # Resolve the mount ID of the opened directory. An overmounted target
        # such as /run can have multiple rows with the same mountpoint.
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fdinfo = Path(f'/proc/self/fdinfo/{fd}').read_text()
            mount_id = next(line.split()[1] for line in fdinfo.splitlines() if line.startswith('mnt_id:'))
            active = next((row for row in mountinfo if row.split(maxsplit=1)[0] == mount_id), '')
            fields, _, filesystem = active.partition(' - ')
            require(fields.split()[4:5] == [path] and filesystem.split()[:2] == ['tmpfs', 'gfctl-side-by-side'],
                    f'preflight: {path} is not the active private tmpfs')
            require(not os.listdir(fd), f'preflight: {path} private tmpfs is not empty')
        finally:
            os.close(fd)


def main(work, prior_sha, candidate_sha):
    check_namespace()
    require(all(re.fullmatch('[a-f0-9]{40}', rev) for rev in (prior_sha, candidate_sha)) and
            prior_sha != candidate_sha, 'distinct exact package sources required')
    user = pwd.getpwnam(os.environ['GFCTL_COMPONENT_USER'])
    require(user.pw_uid > 0 and user.pw_gid > 0 and re.fullmatch('[a-z][a-z0-9_-]*', user.pw_name),
            'ordinary runner identity required')

    def digest(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()

    shutil.copyfile(work / 'v1-menu', V1)
    V1.chmod(0o755)
    require(digest(V1) == MENU_SHA, 'unexpected legacy v1 menu')
    command('/bin/bash', '-n', V1)
    legacy = Path('/opt/gf')
    legacy.mkdir()
    command('git', '-C', legacy, 'init', '-q', '--initial-branch=PROD2')
    command('git', '-C', legacy, '-c', 'user.name=Component', '-c', 'user.email=component@invalid',
            'commit', '-q', '--allow-empty', '-m', 'Synthetic v1 baseline')
    db = legacy / 'SQLite.db'
    with sqlite3.connect(db) as con:
        con.execute('CREATE TABLE fixture (id INTEGER PRIMARY KEY, message TEXT)')
        con.execute('INSERT INTO fixture VALUES (1, ?)', ('synthetic v1 baseline',))
    baseline = digest(db)
    help_before = command('gfctl', 'help')
    require(b'GF3 Production Control' in help_before, 'default command is not the legacy help')
    v1_markers = [b'PRODUCTION CONSOLE', b'Local backup', b'Deploy PROD2', b'Rollback code', b'Select operation:']
    terminal(['gfctl'], v1_markers, b'0\n')

    pub = work / 'publisher.pem'
    candidate = work / 'candidate.pyz'
    prior = work / 'prior.pyz'
    for package in (prior, candidate):
        require(package.is_file() and not package.is_symlink(), 'invalid fixture package')
    media = Path('/opt/operator-component')
    media.mkdir(mode=0o700)
    for artifact in (candidate, Path(f'{candidate}.sig'), pub):
        shutil.copyfile(artifact, media / artifact.name)
    candidate = media / candidate.name
    pub = media / pub.name
    command('/usr/bin/openssl', 'pkeyutl', '-verify', '-rawin', '-pubin', '-inkey', pub, '-in', candidate,
            '-sigfile', f'{candidate}.sig')
    sys.path.insert(0, str(candidate))
    import payload
    import slots

    def load(package):
        command('/usr/bin/openssl', 'pkeyutl', '-verify', '-rawin', '-pubin', '-inkey', pub, '-in', package,
                '-sigfile', f'{package}.sig')
        return package.read_bytes()

    for path, revision in ((prior, prior_sha), (candidate, candidate_sha)):
        require(payload.unpack(load(path))[0]['source'] == revision, 'package source differs')

    now = int(time.time())

    admission = {'vm': {'machine': '2' * 64, 'not_after': now + 240},
                 'witness': {'issued': now, 'expires': now + 240, 'schema': 'synthetic'},
                 'v1': {'active': {'sha': 'a' * 40}, 'app': {'health': 'healthy'},
                        'proxy': {'image': 'sha256:' + '1' * 64}, 'guard': {'gf3-guard.timer': {'active': True}}}}

    def synthetic_admission(_):
        return admission

    def v1_parity():
        require(digest(db) == baseline and digest(V1) == MENU_SHA and
                command('gfctl', 'help') == help_before, 'v1 parity failed')

    def interactive_place(package, revision, target):
        # Only the admission and test signing inputs are synthetic. The signed
        # zipapp supplies the installer, plan, prompt, and atomic transaction.
        child = """
import json, os, runpy, subprocess, sys
from pathlib import Path

package, key, admission = sys.argv[1:]
assert os.getppid() == 1 and os.geteuid() == 0
subprocess.run(['/usr/bin/openssl', 'pkeyutl', '-verify', '-rawin', '-pubin',
                '-inkey', key, '-in', package, '-sigfile', package + '.sig'],
               cwd='/', stdin=subprocess.DEVNULL, capture_output=True, timeout=5, check=True)

sys.path.insert(0, package)
import profile

profile.RELEASE = Path(key)
profile.inspect_v1 = lambda _: json.loads(admission)
sys.argv = [package, 'observe-install']
runpy.run_path(package, run_name='__main__')
"""
        invocation = [sys.executable, '-I', '-S', '-B', '-c', child, package, pub,
                      json.dumps(admission)]
        pointer = INSTALL / 'current'
        before = os.readlink(pointer)
        contents = {entry.name for entry in INSTALL.iterdir()}
        prompt = [b'enter its full approval digest', b'Press Enter to cancel.']

        def records(transcript):
            return [json.loads(line) for line in transcript.splitlines() if line.startswith(b'{')]

        def accept(transcript):
            [offer] = records(transcript)
            plan = offer['plan']
            require(offer['result'] == 'PLAN_ONLY' and plan['before'] == before and
                    plan['source'] == revision and plan['target'] == target and
                    plan['host'] == admission['vm'] and plan['witness'] == admission['witness'] and
                    all(plan[k] is False for k in ('v1_replacement', 'database_restore', 'application_restart',
                                                   'service_start', 'writer_activation')) and
                    offer['approval'] == payload.sha(payload.compact(plan)), 'unexpected interactive plan')
            require(os.readlink(pointer) == before and {entry.name for entry in INSTALL.iterdir()} == contents,
                    'placement changed before approval')
            return offer['approval'].encode('ascii') + b'\n'

        denied = records(terminal(invocation, prompt, b'\n', expected=3))
        require([row['result'] for row in denied] == ['PLAN_ONLY', 'BLOCKED'] and
                denied[1]['reason'] == 'exact interactive plan approval required' and
                os.readlink(pointer) == before and {entry.name for entry in INSTALL.iterdir()} == contents,
                'rejected approval changed slot state')
        v1_parity()

        offer, placed = records(terminal(invocation, prompt, accept))
        receipt = offer['approval']
        require(placed['result'] == 'TOOL_PLACED' and placed['slot'] == target and
                placed['receipt'] == receipt and os.readlink(pointer) == 'gen-' + receipt,
                'approved terminal did not select the expected slot')
        body = load(package)
        require(slots.apply(INSTALL, body, Path(f'{package}.sig').read_bytes(), 'place', offer['expires'],
                            receipt, time.time, synthetic_admission, load)['result'] == 'ALREADY_APPLIED',
                'replay changed the interactively selected generation')
        v1_parity()

    def transact(package, action, result, target):
        body = load(package)
        plan = slots.plan(INSTALL, body, synthetic_admission(None), action, int(time.time()) + 100,
                          int(time.time()), load)
        receipt = payload.sha(payload.compact(plan))
        require(plan['target'] == target and all(plan[k] is False for k in
                ('v1_replacement', 'database_restore', 'application_restart', 'service_start', 'writer_activation')),
                'tool plan changed scope')
        before = os.readlink(INSTALL / 'current') if INSTALL.exists() else None
        args = (INSTALL, body, Path(f'{package}.sig').read_bytes(), action, plan['expires'], receipt,
                time.time, synthetic_admission, load)
        actual = slots.apply(*args)
        require(actual['result'] == result and actual['slot'] == target and actual['receipt'] == receipt,
                f'{action} did not yield {result}')
        selected = os.readlink(INSTALL / 'current')
        if result == 'NO_CHANGE':
            require(before == selected, 'repeat placement moved the selection')
        else:
            require(selected == 'gen-' + receipt and slots.apply(*args)['result'] == 'ALREADY_APPLIED',
                    'exact approved replay did not preserve the generation')
        require(os.readlink(INSTALL / 'current') == selected, 'replay changed the selection')
        v1_parity()

    def operator(revision):
        for identity in ({}, {'user': user.pw_uid, 'group': user.pw_gid, 'extra_groups': []}):
            status = json.loads(command(V2, '--json', 'status', **identity))
            require(status['source'] == revision and status['live'] is False and status['writer_connected'] is False,
                    'incorrect passive operator')
            blocked = json.loads(command(V2, '--json', 'app', 'start', expected=3, **identity))
            require(blocked['result'] == 'BLOCKED', 'writer unexpectedly accessible')
        self_check = json.loads(command(V2, '--json', 'self', 'check'))
        require(self_check['core'] == 'stdlib', 'installed operator self-check failed')

    prior_id = digest(prior)
    candidate_id = digest(candidate)
    require(prior_id != candidate_id, 'same signed bytes for both generations')
    transact(prior, 'place', 'TOOL_PLACED', prior_id)
    operator(prior_sha)
    interactive_place(candidate, candidate_sha, candidate_id)
    operator(candidate_sha)
    transact(candidate, 'place', 'NO_CHANGE', candidate_id)
    ssh_terminal(user)
    terminal(['gfctl'], v1_markers, b'0\n')
    transact(candidate, 'tool-rollback', 'TOOL_PLACED', prior_id)
    operator(prior_sha)
    transact(candidate, 'uninstall', 'TOOL_UNINSTALLED', None)
    transact(candidate, 'uninstall', 'NO_CHANGE', None)
    require(not V2.exists() and not (V2.parent / 'client.py').exists() and
            {p.name for p in INSTALL.glob('slot-*')} == {'slot-' + prior_id, 'slot-' + candidate_id} and
            len(list(INSTALL.glob('gen-*'))) == 4, 'removal did not retain both signed slots and four audit generations')
    terminal(['gfctl'], v1_markers, b'0\n')
    print(json.dumps({'scope': 'Linux component with synthetic slot admission', 'production': False,
                      'candidate': candidate_sha, 'prior': prior_sha, 'legacy_menu': MENU_SHA,
                      'placement_repeat_rollback_removal': 'PASS', 'legacy_menu_and_data_parity': 'PASS',
                      'ordinary_user_ssh_pty': 'PASS', 'interactive_observation_install_pty': 'PASS'}))


if __name__ == '__main__':
    main(Path(sys.argv[1]), *sys.argv[2:])
