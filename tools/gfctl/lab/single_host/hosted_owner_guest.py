#!/usr/bin/python3
"""Installed ownership rehearsal only. No path, command, CI or production role is supplied by the caller."""
import base64
import contextlib
import json
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
from types import ModuleType

if __name__ == '__main__':
    sys.path.insert(0,str(Path(__file__).parent))
import qualification as q
import hosted_owner_contract as perm
import hosted_dashboard_guest as viewer
import managed_backup_witness as independent
import managed_target_entry as native

SELF = q.MEDIA/'qualification/hosted_owner_guest.py'
DATA = SELF.parent/'owner-inputs'
STORE = Path('/var/lib/gfctl-existing-v1-owner-rehearsal-lab')
ALIAS = Path('/usr/local/bin/gfctl')
VOL = Path('/var/lib/docker/volumes')
TLS = Path('/root')
SHELF = Path('/var/backups/gf3')
LEGACY_SQLITE_VERSION = '3.46.1-9ubuntu0.5'
LEGACY_SQLITE_DIR = STORE/'v1-bin'
PREEXISTING = Path('/var/lib/gf3-deploy')
ARM = STORE/'terminal-arm.json'
PUB = STORE/'publication.json'
ROOT_FILES = {
    'menu': ALIAS,
    'prepare': Path('/usr/local/libexec/gf3/gf3_prepare_release.py'),
    'engine': Path('/usr/local/libexec/gf3/gf3_release.py'),
    'maintenance': Path('/usr/local/libexec/gf3/gf3_maintenance.py'),
    'guard': Path('/usr/local/libexec/gf3/gf3_guard.py'),
    'guard_service': Path('/etc/systemd/system/gf3-guard.service'),
    'guard_timer': Path('/etc/systemd/system/gf3-guard.timer'),
}
ORIGINAL = {
    'menu':'582200f62900359d7e7593ba430c3d35ce10129e47842826bd585bab9b7b995a',
    'prepare':'f1e30af2fa45ed254558008e7550f52b5df2c8009f28661cb915024f107e16c9',
    'engine':'528cb72d40bf1f5df0b7cfb31461566e4071306b3398e98ff8181616099ddf4e',
    'maintenance':'318b96620fa41a22a83a8ea10f857a09fedae710f202067ceeb22feb8c7c0c28',
    'guard':'9ca23ea687268ff39d25c8c5951dbc5678f29d24bd95dd1e911b379eff1d5b91',
    'guard_service':'0981e50ffceaed4bbc5a41f7f7bc284b4aabba3675b8986b5d0c6e3ea2bfbe4e',
    'guard_timer':'cf467e8b0b63ecc526d055f0252e132608079cd09db1b540e7ab96a9518bcf81',
}
WRAPPER = b'#!/bin/sh\n[ "$#" -eq 0 ] || exit 3\nexec /usr/bin/python3 -I -S -B /run/gfctl-v1-fixture/qualification/hosted_owner_guest.py terminal\n'
FENCE = b'#!/usr/bin/python3 -I\nimport sys\nprint("LAB_LEGACY_RELEASE_ENTRY_CLOSED",file=sys.stderr)\nsys.exit(3)\n'
# LAB scope never leaves a known raw release entry executable. Preserve the full legacy bytes separately.
INSTALLED = {**ORIGINAL, 'menu':q.sha(WRAPPER),'prepare':q.sha(FENCE),'engine':q.sha(FENCE)}
MODULES = ('qualification.py','hosted_owner_contract.py','hosted_owner_guest.py','hosted_dashboard_guest.py',
           'managed_backup_witness.py','managed_target_fixtures.py','managed_target_entry.py','hosted_managed_restore.py','hosted_managed_release.py','hosted_managed_ingress_trace.py','hosted_pty_boundary.py','hosted_dashboard_boundary.py',
           'hosted_managed_release_inputs.py','hosted_precold_mirror.py','hosted_managed_storage.py','hosted_managed_lifecycle.py','hosted_managed_canary.py')

def control_code():
    path=DATA/'control.py'
    raw=q.read(path,2<<20)
    q.need(q.sha(raw)==perm.CONTROL_SHA,'wrong-exact-shared-control-code')
    m=ModuleType('_fixed_existing_v1_lab_control_kernel')
    m.__file__=str(path)
    exec(compile(raw,m.__file__,'exec'), m.__dict__)
    return m


def verified_console(witness, stock):
    ips=json.loads(q.query('/usr/sbin/ip','-j','-4','address','show','scope','global'))
    uplink=[]
    for row in ips:
        name=row['ifname']
        q.need(q.match(r'[A-Za-z0-9_.-]{1,15}',name),'unknown-LAB-network-interface')
        at=Path('/sys/class/net')/name
        addresses=[str(a['local'])+'/'+str(a['prefixlen']) for a in row['addr_info'] if a['family']=='inet']
        if not addresses:continue
        if os.path.lexists(at/'device'):
            q.need((at/'device/driver').resolve(strict=True).name=='virtio_net','unexpected-LAB-physical-uplink')
            uplink.extend(addresses)
        else:
            q.need(q.match(r'docker0|br-[a-f0-9]{12}',name) and (at/'bridge').is_dir(),
                   'unexpected-LAB-non-Docker-network-with-address')
    q.need(uplink==[perm.ADDRESS],'different-native-ssh-vm-address')
    pk=q.read(Path('/etc/ssh/ssh_host_ed25519_key.pub'),512).decode('ascii').split()
    q.need(len(pk)>=2 and pk[0]=='ssh-ed25519' and q.match(r'[A-Za-z0-9+/=]{60,100}',pk[1]),'invalid-verified-guest-ssh-public-key')
    ssh_public=q.sha((' '.join(pk[:2])).encode('ascii'))
    q.need(ssh_public==witness['serial_host_key_sha256'],'native-console-ssh-key-differs')
    return perm.console(ssh_public,stock.BOOT.read_text('ascii').strip())


ROLE_FILES={n:512 for n in ('owner-inputs/owner.pem','owner-inputs/storage.pem','keys/managed-release.pem','keys/managed-lifecycle.pem','keys/pre-cold-mirror.pem')}
ROLE_FILES.update({'managed-fixtures/native.zip':2<<20,'managed-fixtures/compatible.zip':2<<20,'managed-fixtures/pack-sha256':64,'managed-fixtures/effect-engine-sha256':64,'managed-fixtures/workload-mirror.py':32768,'managed-fixtures/startup-enroll.py':128<<10,'managed-fixtures/setup-transactions.py':128<<10})


def dependency_digest():
    reader=q.read(native.META/'migrations-reader.py',1<<20)
    q.need(q.sha(reader)==native.PINNED_SCHEMA_READER,'immutable-active-EF-reader-required')
    return q.sha(q.canon({**{n:q.sha(q.read(SELF.parent/n,160<<10)) for n in MODULES},
                        'control.py':perm.CONTROL_SHA, 'schema_reader':q.sha(reader),
                        **{n:q.sha(q.read(SELF.parent/n,ms)) for n,ms in ROLE_FILES.items()},
                        'v1-sqlite3':q.sha(q.read(DATA/'sqlite3',2<<20)),
                        'terminal_wrapper':q.sha(WRAPPER),'legacy_fence':q.sha(FENCE),'runtime':q.BUNDLE}))


def side(where):
    root=VOL/('gf3-analogue-'+where['hostname'][-8:])/'_data'
    app=native.live(where['hostname'])
    nginx=q.query('/usr/bin/docker','--host=unix:///run/docker.sock','container','inspect','--format',
                  '{{.Id}}|{{.Image}}|{{.State.Status}}|{{.HostConfig.RestartPolicy.Name}}|{{json (index .NetworkSettings.Ports "443/tcp")}}','--','gf3-nginx-1').split('|')
    q.need(len(nginx)==5 and q.match(q.H64,nginx[0]) and q.match('sha256:'+q.H64,nginx[1])
           and nginx[2:4]==['running','unless-stopped'] and json.loads(nginx[4])==[{'HostIp':'127.0.0.1','HostPort':'18443'}],
           'real-Nginx-loopback-port-not-healthy')
    viewer.tls_health(TLS/('gf3-v1-qual-'+where['hostname'][-8:])/'tls/lab-ca.pem',time.time(),lambda x,y:x)
    e=independent.basis(root)
    import hosted_managed_release_inputs as src
    if app['release']==src.R3:qualified=len(app['ef'])==90
    else:
        q.need(os.path.lexists(STORE/'immutable-stage.json') and app['release'] in (src.TWO,src.COMPAT),'unknown-managed-release')
        sl=src.slot(app['release']);qualified=(app['ef']==list(sl.ef_ids) and app['image_id'] in (sl.config,sl.platform) and app['schema']==sl.schema)
    q.need(qualified and app['ef']==[r[0] for r in e['content']['ef']] and e['content']['refs'],
           'actual-EF90-linked-LAB-data-not-proven')
    volume=root.parent.name
    cli=('/usr/bin/docker','--host=unix:///run/docker.sock')
    run=q.query(*cli,'ps','--quiet','--no-trunc','--filter','volume='+volume)
    q.need(run==app['application_id'] and q.query(*cli,'container','inspect','--format','{{.HostConfig.RestartPolicy.Name}}',
           '--','gf3-gf3-app-1')=='unless-stopped','not-the-single-autostarting-LAB-writer')
    active=PREEXISTING/'active';dest=active.resolve(strict=True)
    q.need(active.is_symlink() and dest.parent==PREEXISTING and dest.name.startswith('release-')
           and json.loads(q.read(dest/'release.json',1<<20))['sha']==lab_git('rev-parse','HEAD')==app['release']
           and lab_git('remote')=='', 'different-local-release-or-network-remote')
    return {'app':app['application_id'],'app_image':app['image_id'],'nginx':nginx[0],'nginx_image':nginx[1],
            'release':app['release'],'schema':app['schema'],'ef_sha256':q.sha(q.canon(app['ef'])),
            'data_sha256':q.sha(q.canon(e)), 'db_inode':e['db_inode'],'volume':e['volume'],
            'https_db_ok':True,'media_count':len(e['content']['media'])}


def refs():
    return {k:q.sha(q.read(p,2<<20)) for k,p in ROOT_FILES.items()}


def fixed_denial():
    binary=DATA/'control.py'
    q.need(q.sha(q.read(binary,2<<20))==perm.CONTROL_SHA and os.path.lexists(q.MARKER),'different-stock-code-or-LAB-marker')
    result=subprocess.run(('/usr/bin/python3','-I','-S','-B',str(binary),'status'),stdin=subprocess.DEVNULL,
               stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=10,cwd='/',env=q.ENV,check=False)
    q.need(result.returncode==3 and result.stdout==b'' and
           result.stderr==b'GF3 same-host control: disposable LAB cannot enroll the same-host adapter\n',
           'independent-unmodified-production-denial-missing')
    return True


def stable_hash(path):
    if not os.path.lexists(path):return None
    return q.sha(q.read(path,2<<20))


def scheduler(stock):
    # Stock implementation reads the real systemd job queue and exact scheduler files.
    import hosted_managed_ingress_trace as trace
    return trace.authority(stock)


def dashboard_marker(stock, where):
    # This independent marker is required by the read-only dashboard. Keep it
    # installed and bind its exact protected bytes to the signed owner snapshot.
    q.need(not any(os.path.lexists(path) for path in stock.LABS if path not in (q.MARKER, viewer.MARKER)),
           'foreign-LAB-marker-or-production-authority')
    raw = q.read(viewer.MARKER, 2048)
    q.need(q.record(raw) == {'kind': viewer.KIND, 'scope': viewer.SCOPE, 'vm_uuid': where['vm_uuid']},
           'foreign-LAB-dashboard-marker')
    return q.sha(raw)


def inspect(where, witness, stock, *, scheduler_diagnostic=None):
    import hosted_managed_storage as storage
    import hosted_precold_mirror as pre
    live=side(where)
    layout=refs(); present=os.path.lexists(STORE)
    q.need((present and layout==INSTALLED) or (not present and layout==ORIGINAL),
           'unknown-legacy-writer-layout')
    for p in (stock.STATE,stock.POLICY,stock.FILES['control'],Path('/opt/gf/ops/gfctl')):
        q.need(not os.path.lexists(p),'overlapping-stock-authority-or-existing-other-entry')
    q.need(not os.path.lexists(PREEXISTING/'maintenance-active.json'),'existing-v1-maintenance-state')
    if present:
        q.need(not os.path.lexists(STORE/'gfctl-operator-commissioning.incomplete'),'incomplete-lab-publication')
    import hosted_pty_boundary as boundary
    sched=boundary.observe_scheduler(stock,scheduler,scheduler_diagnostic)
    return {'kind':'LAB_EXISTING_V1_OWNER_BASIS/1','source':q.SOURCE,'console':verified_console(witness,stock),
            'programs_sha256':dependency_digest(), 'layout_sha256':q.sha(q.canon(layout)),
            'dashboard_marker_sha256':dashboard_marker(stock,where),'storage_challenge_sha256':storage.staged_digest(),
            'scheduler_sha256':sched,'scheduler_domain':'gf3-same-host-scheduler/3','startup_identity_sha256':stable_hash(pre.AREA/'identity-verified.json'),'workload':live, 'ledger_sha256':stable_hash(STORE/'control.json'),
            'publication_sha256':stable_hash(PUB), 'menu_journal_sha256':stable_hash(STORE/'gfctl-v1-session.json'),
            'stock_production_entry_denied':fixed_denial(), **perm.DENIAL}


def get_grant(doc, where, w, p, keys, basis):
    q.need(type(doc) is dict and {'grant','owner_signature','console_signature'} <= set(doc),'one-explicit-owner-envelope-required')
    raw,sig,console=[base64.b64decode(doc[k],validate=True) for k in ('grant','owner_signature','console_signature')]
    q.need(0<len(raw)<8192 and len(sig)==len(console)==64,'invalid-owner-envelope-length')
    key=q.read(DATA/'owner.pem',512)
    g=perm.bound(raw,sig,console,key,where=where,witness=w,passive=p,passive_keys=keys,facts=basis,now=int(time.time()))
    role_signatures(doc,g,raw,key,keys)
    return g,raw,sig,console


def role_signatures(doc,g,raw,key,keys):
    import hosted_managed_release as rel, hosted_managed_storage as storage, hosted_managed_lifecycle as life
    if g['verb'] in ('enroll-existing-data','prepare-readonly-view'):
        import hosted_precold_mirror as mirror
        purpose='startup_signature' if g['verb']=='enroll-existing-data' else 'mirror_signature'
        q.need(g['action'] is None and set(doc)=={'grant','owner_signature','console_signature',purpose},
               'only-independent-pre-cold-readonly-view-grant')
        mirror.validate(g,key,keys,base64.b64decode(doc[purpose],validate=True))
        return
    a=g['action'];extra=('release_signature' if a in rel.KINDS else 'storage_signature' if a in storage.ACTIONS else 'lifecycle_signature' if a in life.RING else None)
    q.need(set(doc)=={'grant','owner_signature','console_signature'}|({extra} if extra else set()),'wrong-fixed-LAB-role-envelope')
    if extra:
        signed=base64.b64decode(doc[extra],validate=True)
        q.need(len(signed)==64 and g['verb']=='arm-terminal','invalid-named-effect-approval')
        if a in rel.KINDS:rel.validate_role(g,key,keys,signed)
        elif a in storage.ACTIONS:q.need(storage.verify_storage_grant(raw,signed,key,keys)==g,'different-storage-arm')
        else:life.validate_role(g,key,keys,signed)


def admit_held_operation(ct,g,where,w,p,keys):
    # A stopped writer cannot supply a healthy status. Reopen original exact accepted signed
    # basis + one-shot PTY marker, verify current QMP evidence/custody, owner-generation/boot.
    q.need(q.admission()==(where,w,p,keys) and g['verb']=='arm-terminal' and ct.load()['owner']=='v2' and
        q.local_binding('boot',ct.boot_id())==where['boot_sha256'] and ct.ingress(),'invalid-held-disposable-lease')
    accepted=q.record(q.read(STORE/('terminal-basis-'+g['request']),32768))
    doc=q.record(q.read(ARM,16384).removesuffix(b'\n'))
    q.need(q.record(q.read(STORE/('terminal-used-'+g['request']),2048))=={'grant':q.sha(q.canon(doc))} and
        ct.load()['generation']==accepted['generation'] and get_grant(doc,where,w,p,keys,accepted['basis'])[0]==g,
        'different-consumed-native-lease-or-owner-generation')
    return True


def fsync_dir(path):
    fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
    try:os.fsync(fd)
    finally:os.close(fd)


def exclusive(path,raw,mode=0o600):
    fd=os.open(path,os.O_WRONLY|os.O_NOFOLLOW|os.O_EXCL|os.O_CREAT|os.O_CLOEXEC,mode)
    with os.fdopen(fd,'wb') as f:f.write(raw);f.flush();os.fsync(f.fileno())
    fsync_dir(path.parent)


def replace_reviewed(path, old, raw, mode):
    q.need(q.sha(q.read(path,2<<20))==old,'legacy-file-changed-before-LAB-gate-install')
    fd,name=tempfile.mkstemp(prefix='.gfctl-lab-owner-',dir=path.parent)
    try:
        with os.fdopen(fd,'wb') as f:
            os.fchmod(f.fileno(),mode)
            f.write(raw);f.flush();os.fsync(f.fileno())
        q.need(q.sha(q.read(path,2<<20))==old,'changed-legacy-publication-predecessor')
        os.replace(name,path);fsync_dir(path.parent)
        q.need(q.read(path,len(raw))==raw,'LAB-gate-publication-readback')
    finally:
        if os.path.lexists(name):Path(name).unlink()


def trusted_publication(stock):
    pub=q.record(q.read(PUB,8192))
    w=q.record(q.read(STORE/'install-console.json',8192))
    raw=q.read(STORE/'install-grant.json',8192)
    op=q.read(DATA/'owner.pem',512);hyper=q.read(q.KEYS/'hypervisor.pem',512)
    g=perm.shape(q.verify(raw,q.read(STORE/'install-grant.sig',128),op))
    q.need(q.verify(raw,q.read(STORE/'install-console.sig',128),hyper)==g and g['verb']=='publish'
           and g['programs_sha256']==dependency_digest() and refs()==INSTALLED
           and all(q.sha(q.read(STORE/('legacy-'+k),2<<20))==ORIGINAL[k] for k in ('menu','prepare','engine'))
           and pub=={'kind':'gfctl-existing-v1-lab-only-owner-published/2','grant_sha256':q.sha(raw),
                    'publishing_boot':w['console']['kernel_boot'],'scheduler_sha256':w['scheduler_sha256'],'scheduler_domain':w['scheduler_domain'],
                    'review_sha256':q.sha(q.canon(w)),'programs_sha256':dependency_digest()}
           and pub['scheduler_domain']=='gf3-same-host-scheduler/3' and pub['review_sha256']==g['basis_sha256'] and pub['publishing_boot'] is not None
           and w['console']==perm.console(w['console']['host_key_sha256'],pub['publishing_boot'])
           and g['boot_sha256']==q.local_binding('boot',pub['publishing_boot'])
           and g['console_sha256']==q.sha(q.canon(w['console']))
           and all(q.match(q.H64,pub[k]) for k in ('review_sha256','scheduler_sha256')),
           'unverified-LAB-only-owner-publication')
    return pub,g


def control(stock, where, w):
    # All paths and the two overridden identity providers are fixed here. Do not remove
    # LAB markers, modify stock defaults or make an optional branch in the product.
    class Lab(stock.Control):
        def reviewed_tools(self):
            q.need(not os.path.lexists(self.incomplete),'LAB-owner-publication-incomplete')
            p,g=trusted_publication(stock)
            q.need(g['vm_uuid']==where['vm_uuid'] and g['machine_sha256']==where['machine_sha256']
                   and q.match(q.H64,p['review_sha256']), 'different-LAB-owner-disk-or-machine')
            return p['review_sha256'], {}
        def stock_workload(self):
            return stock.digest(side(where))
        def stock_candidate(self,target):
            raise stock.Refused('LAB owns no canonical CI or release effect')
        def verified_ingress(self):
            p,g=trusted_publication(stock)
            q.need(g['vm_uuid']==where['vm_uuid'] and g['machine_sha256']==where['machine_sha256']
                   and self.boot_id()!=p['publishing_boot'], 'post-install-cold-boot-required')
            q.need(scheduler(stock)==p['scheduler_sha256'],'queued-or-changed-LAB-scheduler')
            return q.sha(q.canon(p))
        def maintenance_idle(self):
            super().maintenance_idle()
            q.need(not os.path.lexists(STORE/'release-active.lab'),'unresolved-accepted-LAB-release')
            q.need(not os.path.lexists(PREEXISTING/'maintenance-active.json'),'native-v1-maintenance-is-unresolved')
    ct=Lab(state=STORE/'control.json')
    ct.original_menu=STORE/'legacy-menu'
    return ct


def publish(stock,g,raw,sig,con,basis,where,w):
    q.need(not os.path.lexists(STORE) and basis['scheduler_sha256'] is not None and refs()==ORIGINAL
           and g['verb']=='publish' and fixed_denial(),'not-idle-original-existing-v1')
    with stock.locked(stock.PREPARE,0),stock.locked(stock.DEPLOY,0):
        import hosted_precold_mirror as mirror
        mirror.approvable(stock,where,basis)
        q.need(inspect(where,w,stock)==basis and int(time.time())<g['expires'],'publish-review-or-locks-changed')
        STORE.mkdir(mode=0o700)
        hold=STORE/'gfctl-operator-commissioning.incomplete'
        exclusive(hold,q.canon({'request':g['request'],'grant_sha256':q.sha(raw)}))
        for k in ('menu','prepare','engine'):
            exclusive(STORE/('legacy-'+k),q.read(ROOT_FILES[k],2<<20))
        # Close writer entry points first; LAB marker and stock tools' default gate remain separate.
        for k in ('prepare','engine'):
            replace_reviewed(ROOT_FILES[k],ORIGINAL[k],FENCE,0o755)
        replace_reviewed(ALIAS,ORIGINAL['menu'],WRAPPER,0o755)
        exclusive(STORE/'gfctl-operator-entry.lock',b'')
        for n,b in (('install-console.json',q.canon(basis)),('install-grant.json',raw),
                    ('install-grant.sig',sig),('install-console.sig',con)):
            exclusive(STORE/n,b)
        pub={'kind':'gfctl-existing-v1-lab-only-owner-published/2','grant_sha256':q.sha(raw),
             'publishing_boot':basis['console']['kernel_boot'],'scheduler_sha256':basis['scheduler_sha256'],'scheduler_domain':basis['scheduler_domain'],
             'review_sha256':g['basis_sha256'],'programs_sha256':g['programs_sha256']}
        exclusive(PUB,q.canon(pub))
        stock.write_state(STORE/'control.json',{'kind':stock.SCHEMA,'review':pub['review_sha256'],
                         'owner':'v1','generation':0,'active':None,'requests':{}})
        q.need(refs()==INSTALLED and trusted_publication(stock)[0]==pub and stock.BOOT.read_text('ascii').strip()==pub['publishing_boot']
               and scheduler(stock)==basis['scheduler_sha256'] and int(time.time())<g['expires'],
               'publication-not-complete-and-timely')
        # The pinned cloud image ships the matching library, not the CLI.
        q.need(q.query('/usr/bin/dpkg-query','-W','-f=${Version}','libsqlite3-0:amd64')==LEGACY_SQLITE_VERSION,
               'lab-v1-sqlite-library-version-mismatch')
        LEGACY_SQLITE_DIR.mkdir(mode=0o700)
        exclusive(LEGACY_SQLITE_DIR/'sqlite3',q.read(DATA/'sqlite3',2<<20),0o500)
        q.need(q.query(str(LEGACY_SQLITE_DIR/'sqlite3'),'--version').startswith('3.46.1 '),
               'lab-v1-sqlite-cli-version-mismatch')
        fsync_dir(LEGACY_SQLITE_DIR)
        hold.unlink();fsync_dir(STORE)
    return {'kind':'LAB_EXISTING_V1_OWNER_PUBLISHED/1','owner':'v1','generation':0,'activation_authorized':False,
            'cold_boot_required':True,**perm.DENIAL}


def v1_terminal(stock,ct,g):
    raw=q.read(ct.original_menu,256<<10)
    q.need(q.sha(raw)==ORIGINAL['menu'] and raw.count(stock.V1_PROMPT)==1,'wrong-pinned-installed-v1-menu')
    for p in stock.V1_BEFORE_WRITE_DIRS:stock.trusted_directory(p,0)
    # The stock v1 menu's premium status screen probes its real production
    # hostname. Never run that rendering in LAB. The held SSH intake spans
    # the stock kernel lease and real menu journal; only the separately
    # signed v1 Backup invokes the sealed original with its exact argv.
    with ct.legacy_session({},terminal=True) as (lease,ticket):
        with contextlib.ExitStack() as cleanup:
            fd=stock.secure_memfd('exact-installed-v1-menu',raw);cleanup.callback(os.close,fd)
            data=ct.load()
            record={'kind':'gf3-v1-operator-session/2','generation':data['generation'],'boot':ct.boot_id(),
               'request':g['request'],'result':'no-command', 'before':ct.workload(),
               'review':data['review'],'ingress':ct.ingress()}
            env={**q.ENV,'TERM':'xterm-256color','HOME':'/root',stock.V1_SESSION_ENV:g['request'],
                 stock.ENTRY_ENV:str(lease),stock.TICKET_ENV:ticket}
            stock.write_state(ct.menu_journal,record)
            print('LAB_V1_TERMINAL_LEASE_HELD',flush=True)
            if g['action']=='v1-backup':
                stock.trusted_directory(SHELF.parent,0)
                if os.path.lexists(SHELF):
                    stock.trusted_directory(SHELF,0)
                    q.need(not any(SHELF.iterdir()),'refuse-v1-retention-in-nonempty-LAB-shelf')
                q.need(q.read(LEGACY_SQLITE_DIR/'sqlite3',2<<20)==q.read(DATA/'sqlite3',2<<20),
                       'lab-v1-sqlite-cli-changed')
                env['PATH']=str(LEGACY_SQLITE_DIR)+':'+env['PATH']
                ct.mark_v1_selection(env)
                args=('/bin/bash','--noprofile','--norc',f'/proc/self/fd/{fd}','backup')
                rc=subprocess.run(args,cwd='/',env=env,pass_fds=(lease,fd),check=False).returncode
            else:
                cmd=input('LAB v1: [q] exit, [s] inspect: ').strip()
                if cmd=='s':
                    ct.mark_v1_selection(env)
                    print('LAB_V1_SELECTION_JOURNALED',flush=True)
                    cmd=input('LAB v1: [q] exit: ').strip()
                rc=0 if cmd=='q' else 3
            if rc==0:
                row=ct.menu_record()
                q.need(row['request']==g['request'],'unexpected-v1-menu-journal')
                stock.write_state(ct.menu_journal,{**row,'result':'terminal-exit'})
                if g['action']=='v1-backup':print('LAB_V1_ORIGINAL_BACKUP_EXIT',flush=True)
            return rc


@contextlib.contextmanager
def installed_runtime():
    raw=q.read(q.ROOT/'inbox/gfctl-live-r4.pyz',20<<20)
    sig=q.read(q.ROOT/'inbox/gfctl-live-r4.pyz.sig',2048)
    q.need((len(raw),q.sha(raw))==(q.BUNDLE_BYTES,q.BUNDLE),'unknown-immutable-installed-v2-runtime')
    with q.sealed(raw) as (fd,):
        stockzip=f'/proc/self/fd/{fd}';sys.path.append(stockzip)
        try:
            from live_slots import allowed_slot_bytes, full_tree
            from live_wire import verify
            q.need(all(sys.modules[n].__file__.startswith(stockzip+'/') for n in ('live_slots','live_wire','live_bundle')),
                   'untrusted-LAB-runtime-verifier')
            verify(raw,sig,q.read(q.TRUST/'release',512),'release')
            meta,want=allowed_slot_bytes(raw,sig)
            q.need(meta['source_sha']==q.SOURCE,'foreign-installed-LAB-runtime')
            slot=q.SLOT/('slot-'+q.BUNDLE)
            # Authenticate the whole installed slot using the stock verifier,
            # including legitimately empty marker files in the exact wheels.
            full_tree(slot,want)
        finally:sys.path.remove(stockzip)
        at=str(slot/'lib');sys.path.append(at)
        try:yield
        finally:sys.path.remove(at)


def lab_git(*args):
    env={**q.ENV,'GIT_CONFIG_NOSYSTEM':'1','GIT_CONFIG_GLOBAL':'/dev/null','GIT_ALLOW_PROTOCOL':'','GIT_NO_LAZY_FETCH':'1','GIT_NO_REPLACE_OBJECTS':'1'}
    return subprocess.check_output(('/usr/bin/git','--no-optional-locks','-C','/opt/gf',*args),
                 stdin=subprocess.DEVNULL,stderr=subprocess.DEVNULL,env=env,timeout=8).decode('utf-8').strip()


def backup_identity(ctrl,where,observed):
    view=side(where)
    q.need(view==observed,'one-LAB-v2-backup-incumbent-changed')
    root=VOL/('gf3-analogue-'+where['hostname'][-8:])/'_data'
    code=q.read(ROOT_FILES['maintenance'],2<<20)
    q.need(q.sha(code)==ORIGINAL['maintenance'],'changed-exact-stock-EF-migration-inventory')
    name='_gfctl_LAB_historical_EF_inventory'
    helper=ModuleType(name);helper.__file__=str(ROOT_FILES['maintenance'])
    q.need(name not in sys.modules,'ambiguous-mounted-EF-inventory-source')
    sys.modules[name]=helper
    try:
        exec(compile(code,helper.__file__,'exec'),helper.__dict__)
        ids=list(helper.migration_ids(lab_git,view['release']))
    finally:sys.modules.pop(name,None)
    q.need(len(ids) in (90,92) and q.sha(q.canon(ids))==view['ef_sha256'],'current-git-and-actual-EF-history-differ')
    pst=independent.directory(ctrl.state.parent,private=True)
    identity={'release':view['release'],'workload_sha256':q.sha(q.canon(view)),'app_container':view['app'],
              'volume':view['volume'],'db_inode':view['db_inode'],'shelf_parent':independent.node(pst),
              'ef_ids_sha256':q.sha(q.canon(ids))}
    return identity,root/'SQLite.db'


def backup_at_terminal(ct,g,where,w,p,keys,observed):
    from gfctl.adapters import single_host_backup as backup
    from gfctl.tui.single_host_ops import _finish_on_hangup
    rid=g['request']
    def read(control):
        q.need(int(time.time())<g['expires'] and q.admission()==(where,w,p,keys),'LAB-v2-backup-approval-expired-or-replaced')
        return backup_identity(control,where,observed)
    with ct.app_locks() as fds:
        identity,source=read(ct)
        baseline=independent.basis(source.parent)
        q.need(q.sha(q.canon(baseline))==observed['data_sha256'],'independent-LAB-backup-basis-changed')
        proposal=ct.backup_plan(rid,backup.digest(identity),fds=fds)
    review={'plan':proposal,'approval':backup.digest(proposal),'identity':identity}
    # These are the exact reviewed data and durable journal path; no production
    # adapter or CI permission is requested. Only one fixed action is available.
    print('LAB_V2_BACKUP_REVIEW '+rid,flush=True)
    if input('Введіть BACKUP для підтвердження: ').strip()!='BACKUP':return None
    with _finish_on_hangup():
        result=backup.apply(ct,review,'BACKUP '+rid,read=read)
    q.need(result['replayed_readback'] is False,'unexpected-replayed-LAB-v2-backup')
    terminal=ct.load()['requests'][rid]
    check=independent.witness(source.parent,ct.state.parent,before=baseline,review=review,ledger=terminal)
    q.need(check['manifest_sha256']==result['manifest_sha256'] and check['ef_count']==len(baseline['content']['ef'])
           and check['media_count']==observed['media_count'] and side(where)==observed,'LAB-v2-copy-or-incumbent-independent-witness-differs')
    exclusive(STORE/('backup-witness-'+rid+'.json'),q.canon({'plan':review,'basis_sha256':q.sha(q.canon(baseline)),
             'witness':check,'original':baseline,'manifest_sha256':result['manifest_sha256']}))
    print('LAB_V2_BACKUP_PUBLISHED_AND_REOPENED',flush=True)
    return check


def v2_backup_readback(ct,where,rid):
    q.need(q.match(q.H32,rid),'specific-durable-backup-id-required')
    ledger=ct.load();row=ledger['requests'][rid]
    q.need(ledger['active'] is None and row['action']=='backup-local' and row['status']=='backup-completed','not-a-terminal-managed-backup')
    saved=q.record(q.read(STORE/('backup-witness-'+rid+'.json'),256<<10));doc=saved['plan'];original=saved['original']
    q.need(q.sha(q.canon(original))==saved['basis_sha256'] and doc['plan']['request']==rid and doc['identity']['db_inode']==original['db_inode'],
           'different-recorded-inventory-or-source-of-physical-backup')
    with installed_runtime():
        from gfctl.adapters import single_host_backup as backup
        inspected=backup.inspect_request(ct,rid)
    iv=independent.point_witness(ct.state.parent,before=original,review=doc,ledger=row)
    q.need(inspected['status']=='verified' and inspected['manifest_sha256']==row['result_sha256']==saved['manifest_sha256']
           ==iv['manifest_sha256'] and saved['witness']==iv,'trusted-v2-SQLite-EF-GIF-ledger-readback-differs')
    return {'kind':'LAB_INSTALLED_V2_BACKUP_READBACK/1','receipt':iv,'manifest_sha256':row['result_sha256'],
            'data_reopened':True,'ledger_reopened':True,'physical_point_sha256':q.sha(q.canon(saved)),
            'release':doc['identity']['release'],'owner':ledger['owner'],'generation':ledger['generation'], **perm.DENIAL}


# Only fixed source labels and lines may be published. Never include Docker/SSH
# diagnostics, application output, filesystem names, input values or subprocess argv.
_FAULT_FILES={'hosted_precold_mirror.py':'pre-cold-mirror','hosted_managed_release.py':'release','hosted_managed_release_inputs.py':'release-inputs',
    'hosted_managed_canary.py':'message','hosted_managed_storage.py':'storage','hosted_managed_restore.py':'restore',
    'hosted_managed_lifecycle.py':'lifecycle','single_host_rollback.py':'rollback','single_host_lifecycle_control.py':'app-control',
    'single_host_lifecycle_admission.py':'app-proof','managed_backup_witness.py':'point','gf3_release.py':'stock-release',
    'locked-effect-engine.py':'stock-effects','workload-mirror.py':'workload-mirror','mirror.py':'workload-mirror'}
def fault_site(fault):
    import hosted_pty_boundary as boundary
    safe=boundary.refusal(fault)
    if safe is not None:return safe
    if isinstance(fault, ValueError) and q.match(r'canary-(login|mode|upload|list|gif)-[0-9]{1,3}-http-[0-9]{1,3}',str(fault)):
        return str(fault)
    site=None;t=fault.__traceback__
    while t is not None:
        key=Path(t.tb_frame.f_code.co_filename).name;line=t.tb_lineno
        if type(line) is int and 0<line<10000:
            if key in _FAULT_FILES:site=_FAULT_FILES[key]+'-'+str(line)
            if key=='hosted_owner_guest.py' and t.tb_frame.f_code.co_name in ('verified_ingress','trusted_publication','scheduler'):
                site='owner-ingress-'+str(line)
            if key=='control.py' and t.tb_frame.f_code.co_name in ('_scheduler_inventory_rows','visit'):
                site='stock-scheduler-'+str(line)
        t=t.tb_next
    return site

def v2_terminal(stock,ct,g,where,w,p,keys,observed):
    q.need(ct.load()['owner']=='v2' and ct.load()['active'] is None,'wrong-owner-for-LAB-v2-terminal')
    with installed_runtime():
        from gfctl.tui.single_host_deploy import ManagedConsole, Button
        class HandoverView(ManagedConsole):
            TITLE='GF3 v2 · Ізольований LAB'
            @contextlib.contextmanager
            def safe_terminal(self):
                with self.suspend():
                    try:yield
                    except Exception as fault:
                        self.result=False
                        from hosted_pty_boundary import emit_queue_detail
                        emit_queue_detail(fault)
                        print('LAB_NATIVE_REFUSED '+(fault_site(fault) or 'terminal-unknown')+' END',flush=True)
                        # Exit the panel rather than leave a partially executed request available.
                        self.exit()
                        raise RuntimeError('failed-native-reviewed-operation') from None
            def _draw(self):
                super()._draw()
                selected={'v2-backup':'operator-backup','v2-restore-trial':'operator-backup-status','v2-storage-clean':'operator-storage','v2-storage-stage':'operator-storage',
                    'v2-deploy-ef92':'deploy-11','v2-deploy-compatible':'deploy-11','v2-rollback-compatible':'operator-rollback','v2-refuse-incompatible':'operator-rollback'}
                for b in self.query(Button):
                    b.disabled=not (b.id==selected.get(g['action']) and self.result is None and self.ownership['owner']=='v2' and self.ownership['active'] is None)
                from rich.text import Text
                self.query_one('#deploy-11',Button).label=Text('[11] Deploy: лише ізольований LAB')
            def action_review(self):
                self.menu_prefix=False
                if g['action'] not in ('v2-deploy-ef92','v2-deploy-compatible') or self.result is not None or self.query_one('#deploy-11',Button).disabled:return
                import hosted_managed_release as rel
                from gfctl.tui.release_choice import ReleaseChoice
                from gfctl.tui.single_host_ops import _finish_on_hangup
                view=rel.challenge(ct,g,where,w,p,keys,observed)
                def confirmed(yes):
                    if yes is not True:return
                    self.result=False
                    with self.safe_terminal():
                        print('LAB_V2_DEPLOY_REVIEW '+g['request']+' '+view['target'],flush=True)
                        if input('Підтвердити лише LAB Deploy [y/N]: ').strip()=='y' and (not view['pending'] or
                            input('EF: введіть MIGRATE і повний цільовий SHA: ').strip()=='MIGRATE '+view['target']):
                            with _finish_on_hangup():self.result=bool(rel.deploy(ct,g,where,w,p,keys,observed,view))
                        if self.result:input('LAB_V2_DEPLOY_ENTER_TO_CLOSE: ')
                    self.ownership=ct.load();self.note='LAB_V2_DEPLOY_FINISHED';self._draw()
                    # The modal has returned and the actual Textual driver restarts
                    # its alternate screen after suspend. One further real repaint
                    # after that frame; no extra marker, key or operation.
                    self.call_after_refresh(self.refresh,repaint=True,layout=True)
                self.push_screen(ReleaseChoice(title='Лабораторний Deploy',target=view['target'],request=g['request'],
                  evidence='Ізольована VM · підписані OCI та EF · це не дозвіл PROD2.',
                  instruction='Перевірте ціль і запит. Активна збірка зміниться лише після наступного підтвердження.',
                  continue_label='Продовжити LAB'),confirmed)
            def action_deploy_receipt(self):return
            def _operator_dialog(self,kind,*,inspect,action=None):
                if kind=='Storage' and inspect and g['action'] in ('v2-storage-stage','v2-storage-clean') and self.result is None:
                    import hosted_managed_storage as storage
                    self.result=False
                    with self.safe_terminal():
                        self.result=bool(storage.run(ct,g,where,observed))
                        if self.result:input('LAB_V2_STORAGE_ENTER_TO_CLOSE: ')
                    self.ownership=ct.load();self.note='LAB_V2_STORAGE_FINISHED';self._draw();return
                if kind=='Rollback' and not inspect and g['action'] in ('v2-rollback-compatible','v2-refuse-incompatible') and self.result is None:
                    import hosted_managed_release as rel
                    self.result=False
                    with self.safe_terminal():
                        if g['action']=='v2-refuse-incompatible':
                            # Read-only planning only. A shorter EF history cannot be made positive by this LAB role.
                            r=rel.challenge(ct,g,where,w,p,keys,observed)
                            q.need(r['blocked'] is True and side(where)==observed,'wrong-return-not-refused-or-has-effect')
                            exclusive(STORE/('refused-'+g['request']+'.json'),q.canon(r));self.result=True
                        else:self.result=rel.rollback_at_terminal(ct,g,where,w,p,keys,observed) is not None
                        if self.result:input('LAB_V2_ROLLBACK_ENTER_TO_CLOSE: ')
                    self.ownership=ct.load();self.note='LAB_V2_ROLLBACK_FINISHED';self._draw();return
                if kind=='Backup' and inspect and g['action']=='v2-restore-trial' and self.result is None:
                    import hosted_managed_restore
                    self.result=False
                    with self.safe_terminal():
                        self.result=hosted_managed_restore.run(ct,g,where,observed,w,p,keys) is not None
                        if self.result:input('LAB_V2_RESTORE_ENTER_TO_CLOSE: ')
                    self.ownership=ct.load();self.note='LAB_V2_RESTORE_FINISHED';self._draw();return
                if kind!='Backup' or inspect or g['action']!='v2-backup' or self.result is not None:return
                self.result=False  # Never invite a live or disconnected request to run twice.
                with self.safe_terminal():
                    self.result=backup_at_terminal(ct,g,where,w,p,keys,observed) is not None
                    if self.result:input('LAB_V2_BACKUP_ENTER_TO_CLOSE: ')
                self.ownership=ct.load()
                self.note='LAB_V2_BACKUP_FINISHED'
                self._draw()
        with stock.locked(ct.entry,0):
            ct.ingress()
            state=ct.load()
            q.need(state['owner']=='v2' and state['active'] is None,'changed-LAB-owner-at-SSH-menu')
            print('LAB_V2_TERMINAL_LEASE_HELD',flush=True)
            if g['action'] in ('v2-lifecycle-restart','v2-lifecycle-pair'):
                import hosted_managed_lifecycle as life
                return life.run(ct,g,where,w,p,keys,observed)
            if g['action']=='v2-stage-release-inputs':
                import hosted_managed_release as rel
                q.need(input('Введіть STAGE для ізольованої VM: ').strip()=='STAGE','canceled-LAB-staging')
                result=rel.stage_inputs(ct,g,where,w,p,keys,observed)
                q.need(q.record(q.read(rel.INTRO,4096))==result,'LAB-inputs-not-staged');print('LAB_V2_INPUTS_SEALED',flush=True);return 0
            if g['action']=='v2-write-canary':
                import hosted_managed_canary as msg
                q.need(msg.run(ct,g,where,w,p,keys,observed),'LAB-write-not-performed');print('LAB_MESSAGE_READ_BACK',flush=True);return 0
            panel=HandoverView(state,ct.ingress);panel.result=None
            panel.run()
            if g['action'] in ('v2-storage-stage','v2-storage-clean'):
                import hosted_managed_storage as storage
                got=storage.terminal(ct,where);q.need(panel.result is True and
                    (got['phase']=='staged' and got.get('request')==g['request'] if g['action']=='v2-storage-stage' else
                     got['phase']=='complete' and got.get('terminal_request')==g['request']),'fixed-storage-request-not-physically-confirmed')
            if g['action'] in ('v2-deploy-ef92','v2-deploy-compatible','v2-refuse-incompatible','v2-rollback-compatible'):
                q.need(panel.result is True,'reviewed-native-effect-not-completed')
            if g['action']=='v2-restore-trial':
                q.need(panel.result is True and read_restore(ct,g['request'],where)['source_untouched'] is True,'no-native-restore-to-new-GF3')
            if g['action']=='v2-backup':
                q.need(panel.result is True and ct.load()['requests'][g['request']]['status']=='backup-completed',
                       'no-terminal-LAB-v2-backup-confirmation')
    return 0


def read_terminal_guard(stock,ct,where,w,p,keys):
    q.need(all(os.isatty(x) for x in (0,1,2)) and os.getuid()==os.geteuid()==0,'LAB-terminal-requires-actual-root-pty')
    # A new SSH connection owns a real PAM session. Observe prior closing sessions here,
    # before the first terminal admission. No pending queue, authority or effect gets retried.
    import hosted_pty_boundary as boundary
    n,closed=boundary.pre_terminal(stock)
    sid=boundary.own_session(q.query,Path('/proc/sys/kernel/random/boot_id').read_text('ascii'))
    print('LAB_PTY_SCOPE_'+sid+'_END',flush=True)
    print(f'LAB_PTY_BOUNDARY_READY_{n}_{closed}_END',flush=True)
    doc=q.record(q.read(ARM,16384).removesuffix(b'\n'));basis=inspect(where,w,stock)
    g,*_=get_grant(doc,where,w,p,keys,basis)
    q.need(g['verb']=='arm-terminal' and not os.path.lexists(STORE/('terminal-used-'+g['request'])),
           'no-unconsumed-LAB-owner-terminal')
    st=ct.load();ct.ingress()
    q.need(st['owner']==('v2' if g['action'].startswith('v2-') else 'v1') and st['active'] is None,'other-installed-owner-controls-this-host')
    # A refused/closed/old PTY is never silently replayed.
    exclusive(STORE/('terminal-basis-'+g['request']),q.canon({'basis':basis,'generation':st['generation']}))
    exclusive(STORE/('terminal-used-'+g['request']),q.canon({'grant':q.sha(q.canon(doc))}))
    return v2_terminal(stock,ct,g,where,w,p,keys,basis['workload']) if g['action'].startswith('v2-') else v1_terminal(stock,ct,g)


def _stage_dir_stamp(path):
    s=path.lstat();q.need(stat.S_ISDIR(s.st_mode) and s.st_uid==0 and not s.st_mode&0o022,
                         'untrusted-LAB-stage-diagnostic-directory')
    return (s.st_dev,s.st_ino,s.st_mode,s.st_uid,s.st_gid,s.st_mtime_ns,s.st_ctime_ns)

def _stage_present(path):
    try:path.lstat()
    except FileNotFoundError:return False
    return True

def read_stage_intent(ct,where,keys,rid):
    q.need(q.match(q.H32,rid) and rid!='0'*32,'foreign-LAB-stage-diagnostic')
    start=_stage_dir_stamp(STORE);state=ct.load();boot=ct.boot_id()
    q.need(state['owner']=='v2' and state['active'] is None and q.local_binding('boot',boot)==where['boot_sha256'],
           'foreign-LAB-stage-diagnostic-owner')
    doc=q.record(q.read(ARM,16384).removesuffix(b'\n'))
    raw,sig,console=[base64.b64decode(doc[k],validate=True) for k in ('grant','owner_signature','console_signature')]
    key=q.read(DATA/'owner.pem',512)
    q.need(len(keys)==2 and len({q.pub_id(k) for k in (*keys,key)})==3,'unbound-LAB-stage-signing-roles')
    g=perm.shape(q.verify(raw,sig,key))
    q.need(q.verify(raw,console,keys[0])==g and g['verb']=='arm-terminal' and g['action']=='v2-stage-release-inputs'
           and g['request']==rid and all(g[k]==where[k] for k in ('machine_sha256','boot_sha256','vm_uuid'))
           and g['programs_sha256']==dependency_digest(),'unbound-LAB-stage-diagnostic-arm')
    role_signatures(doc,g,raw,key,keys)
    basis=STORE/('terminal-basis-'+rid);used=STORE/('terminal-used-'+rid)
    consumed=_stage_present(used);q.need(consumed==_stage_present(basis),'partial-LAB-stage-terminal-marker')
    if consumed:
        b=q.record(q.read(basis,32768))
        q.need(q.shape(b,'basis generation') and b['generation']==state['generation'] and q.sha(q.canon(b['basis']))==g['basis_sha256']
               and q.record(q.read(used,2048))=={'grant':q.sha(q.canon(doc))},'unbound-LAB-stage-consumed-marker')
    folder=STORE/'source-staging';intent=folder/'intent.json';intent_state='absent-currently';digest=None
    if _stage_present(folder):
        q.need(consumed,'unbound-LAB-source-stage-directory')
        point=_stage_dir_stamp(folder)
        if _stage_present(intent):
            v=q.record(q.read(intent,1024))
            q.need(consumed and v=={'request':rid,'owner_generation':state['generation'],'boot':boot,'basis':g['basis_sha256']},
                   'unbound-LAB-source-stage-intent')
            intent_state='observed-bound';digest=q.sha(q.canon(v))
        else:intent_state='directory-without-intent'
        q.need(_stage_dir_stamp(folder)==point and _stage_present(intent)==(digest is not None),
               'changed-LAB-source-stage-intent')
    else:q.need(not _stage_present(folder),'changed-LAB-source-stage-directory')
    q.need(_stage_dir_stamp(STORE)==start and ct.load()==state and ct.boot_id()==boot
           and _stage_present(used)==consumed and _stage_present(basis)==consumed
           and q.record(q.read(ARM,16384).removesuffix(b'\n'))==doc,'changed-LAB-stage-diagnostic-custody')
    return {'kind':'LAB_SOURCE_STAGE_INTENT_OBSERVATION/1','request':rid,'boot_sha256':where['boot_sha256'],
            'intent_state':intent_state,'intent_sha256':digest,'terminal_consumed':consumed,
            'terminal_completed':False,'admission_authorized':False,'contains_raw_output':False,**perm.DENIAL}


def read_restore(ct,rid,where):
    q.need(q.match(q.H32,rid),'foreign-native-restore-receipt')
    folder=ct.state.parent/('recovery-drill-'+rid);intent=q.record(q.read(folder/'intent.json',2048))
    receipt=q.record(q.read(folder/'complete.json',16384));row=ct.load()['requests'][intent['point']]
    q.need(intent['vm']==where['vm_uuid'] and intent['request']==rid==receipt['restore_request']
           and intent['manifest']==receipt['manifest_sha256']==row['result_sha256'] and row['status']=='backup-completed'
           and receipt['kind']=='LAB_INSTALLED_V2_SAME_HOST_RESTORE_TO_NEW_GF3/1' and receipt['clone_stopped'] is True
           and receipt['independent_machine'] is receipt['production_authorized'] is False,
           'different-LAB-restore-receipt')
    return receipt


def state_result(stock,ct,where,w):
    s=ct.load()
    try:
        with stock.locked(ct.entry,0):entry_idle=True
    except stock.Refused as exc:
        if str(exc)!='legacy prepare/deploy or Guard is busy; no change':raise
        entry_idle=False
    return {'kind':'LAB_EXISTING_V1_OWNER_STATUS/1' ,'owner':s['owner'],'generation':s['generation'],'active':s['active'],
            'requests':s['requests'],'menu':ct.menu_record(),'workload':side(where),'boot':ct.boot_id(),'entry_idle':entry_idle,
            'prepare_inode':list((stock.PREPARE.stat().st_dev,stock.PREPARE.stat().st_ino)),
            'entry_inode':list((ct.entry.stat().st_dev,ct.entry.stat().st_ino)),
            'stock_production_entry_denied':fixed_denial(),**perm.DENIAL}


def guard_state():
    systemd='/usr/bin/systemctl'
    q.need(all(q.query(systemd,'is-enabled',u)=='enabled' and q.query(systemd,'is-active',u)=='active'
          for u in ('docker.service','containerd.service','gf3-guard.timer')),'native-LAB-boot-services-not-enabled')
    raw=q.query('/usr/bin/journalctl','--system','--boot','--no-pager','--quiet','--lines=1','--output=json',
       '--output-fields=MESSAGE,__REALTIME_TIMESTAMP','--grep="outcome": *"completed"','_SYSTEMD_UNIT=gf3-guard.service',
       '_TRANSPORT=stdout','_UID=0')
    completed=None
    if raw:
        q.need(len(raw)<=16384,'unexpected-Guard-receipt')
        entry=json.loads(raw);v=json.loads(entry['MESSAGE'])
        q.need(v['outcome']=='completed' and v['last_error'] is None and q.match(q.H32,v['last_run_id'])
               and 0<=time.time()-int(entry['__REALTIME_TIMESTAMP'])/1e6<=450 and
               q.query(systemd,'show','gf3-guard.service','-p','Result','--value')=='success',
               'current-boot-Guard-not-complete')
        completed=v['last_run_id']
    return {'kind':'LAB_MANAGED_GUEST_GUARD/1','boot':Path('/proc/sys/kernel/random/boot_id').read_text('ascii').strip(),
            'successful_run':completed,'autostart_verified':True,**perm.DENIAL}


def guard_window():
    # The systemd D-Bus property is microseconds on the guest CLOCK_MONOTONIC;
    # systemctl's localized human times are not authoritative. No unit writes.
    import re
    import hosted_pty_boundary as boundary
    from hosted_managed_lifecycle import real_guard
    g=guard_state();guard=real_guard()
    systemd='/usr/bin/systemctl'
    def props(unit,fields):
        lines=q.query(systemd,'show',unit,*('--property='+k for k in fields)).splitlines()
        pairs=[x.split('=',1) for x in lines]
        q.need(len(pairs)==len(fields) and all(len(x)==2 for x in pairs) and set(dict(pairs))==set(fields),
               'lab-natural-Guard-window-unverified')
        return dict(pairs)
    service=props('gf3-guard.service',('ActiveState','SubState','Result','ExecMainStatus'))
    timer=props('gf3-guard.timer',('ActiveState','SubState','UnitFileState'))
    q.need(service=={'ActiveState':'inactive','SubState':'dead','Result':'success','ExecMainStatus':'0'}
           and timer=={'ActiveState':'active','SubState':'waiting','UnitFileState':'enabled'}
           and q.match(q.H32,g['successful_run']),'lab-natural-Guard-window-unverified')
    bus=('/usr/bin/busctl','--system','--no-pager','get-property','org.freedesktop.systemd1',
         '/org/freedesktop/systemd1/unit/gf3_2dguard_2etimer','org.freedesktop.systemd1.Timer')
    def usec(prop):
        raw=q.query(*bus,prop);m=re.fullmatch(r't ([0-9]{1,19})',raw)
        q.need(m is not None,'lab-natural-Guard-window-unverified');return int(m[1])
    next_us=usec('NextElapseUSecMonotonic');trigger=usec('LastTriggerUSecMonotonic')
    accuracy=usec('AccuracyUSec')
    q.need(q.query(*bus,'WakeSystem')=='b false' and usec('RandomizedDelayUSec')==0
           and 0<=accuracy<=60_000_000,'lab-natural-Guard-window-unverified')
    # Bracket the idle service/timer and exact next event; any changed state refuses.
    q.need(service==props('gf3-guard.service',('ActiveState','SubState','Result','ExecMainStatus'))
           and timer==props('gf3-guard.timer',('ActiveState','SubState','UnitFileState'))
           and trigger==usec('LastTriggerUSecMonotonic') and next_us==usec('NextElapseUSecMonotonic')
           and g==guard_state(),'lab-natural-Guard-window-unverified')
    sample=time.monotonic_ns()//1000
    q.need(0<trigger<=sample<next_us and 0<next_us-sample<=360_000_000,'lab-natural-Guard-window-missed')
    return {'kind':boundary.GUARD_WINDOW_KIND,'boot':g['boot'],'successful_run':g['successful_run'],
            'guard_sha256':guard,'autostart_verified':True,'service_idle':True,'timer_waiting':True,
            'sample_us':sample,'next_us':next_us,'trigger_us':trigger,'accuracy_us':accuracy,**perm.DENIAL}


def backup_found(where):
    root=VOL/('gf3-analogue-'+where['hostname'][-8:])/'_data'
    paths=list(SHELF.iterdir())
    q.need(len(paths)==1 and q.match(r'gf3-[0-9]{4}-[0-9]{2}-[0-9]{2}_[0-9]{2}-[0-9]{2}-[0-9]{2}[.]sqlite',paths[0].name),
           'no-single-stock-v1-backup-point')
    f=paths[0];info,_=independent.fileinfo(f,128<<20)
    live=independent.basis(root)
    with contextlib.closing(sqlite3.connect(f.as_uri()+'?mode=ro&immutable=1',uri=True,timeout=2)) as r:
        r.execute('PRAGMA trusted_schema=OFF');r.execute('PRAGMA query_only=ON')
        q.need(r.execute('PRAGMA integrity_check').fetchall()==[('ok',)] and not r.execute('PRAGMA foreign_key_check').fetchone(),
               'stock-v1-return-backup-did-not-reopen')
        digest=__import__('hashlib').sha256()
        for i,statement in enumerate(r.iterdump()):
            b=statement.encode('utf-8')
            q.need(i<250000 and len(b)<32<<20,'stock-v1-copy-table-witness-oversize')
            digest.update(len(b).to_bytes(8,'big'));digest.update(b)
        rowcount=i+1
        hist=[list(x) for x in r.execute('SELECT MigrationId,ProductVersion FROM __EFMigrationsHistory ORDER BY MigrationId COLLATE binary')]
    q.need(digest.hexdigest()==live['content']['logical_db_sha256'] and hist==live['content']['ef'] and rowcount>90
           and os.lstat(f).st_ino!=live['db_inode'][1],'v1-return-backup-data-or-EF-differs')
    return {'kind':'LAB_REAL_V1_BACKUP_AFTER_RETURN/1','bytes':info['size'],'sha256':info['sha256'],
            'ef_count':len(hist),'logical_data_matches':True,'separate_inode':True,**perm.DENIAL}


def run():
    q.need(Path(__file__)==SELF and sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode
           and len(sys.argv)==2 and sys.argv[1] in ('basis','observe-basis','pty-closed','dashboard-closed','post-view-basis','status','guard','guard-window','backup-readback','v2-backup-readback','restore-readback','restore-diagnostic','storage-readback','mirror-readback','release-readback','release-diagnostic','stage-readback','stage-diagnostic','canary-readback','rollback-readback','refused-readback','terminal','operation'),'fixed-guest-owner-command-only')
    stock=control_code()
    where,w,p,keys=q.admission()
    q.need(p['verb']=='facts','fresh-independent-hypervisor-facts-required')
    verb=sys.argv[1]
    if verb=='dashboard-closed':
        # Read-only own-UID boundary; no stock scheduler or owner control construction.
        import hosted_dashboard_boundary as dashboard_boundary
        viewer.signed_self()
        request=sys.stdin.buffer.read(2049)
        q.need(0<len(request)<=2048,'bounded-dashboard-closure-request-required')
        boot=Path('/proc/sys/kernel/random/boot_id').read_text('ascii').strip()
        r=q.record(request)
        q.need(q.shape(r,'kind boot_sha256 sessions') and r['kind']=='LAB_DASHBOARD_CLOSURE_REQUEST/1'
               and r['boot_sha256']==q.local_binding('boot',boot) and type(r['sessions']) is list,
               'foreign-dashboard-closure-request')
        q.need(r['sessions']==sorted(set(r['sessions'])) and len(r['sessions'])==12
               and all(q.match(q.H64,n) for n in r['sessions']),'incomplete-dashboard-closure-session-set')
        return dashboard_boundary.await_reader_closure(q.query,boot,r['sessions'])
    ct=control(stock,where,w)
    if verb=='basis':return inspect(where,w,stock)
    if verb=='observe-basis':
        import hosted_pty_boundary as boundary
        reasons=[];b=inspect(where,w,stock,scheduler_diagnostic=reasons)
        return {'kind':boundary.BASIS_KIND,'basis':b,'report':boundary.basis_report(b,reasons[0] if reasons else None),**perm.DENIAL}
    if verb=='pty-closed':
        import hosted_pty_boundary as boundary
        import re
        line=sys.stdin.buffer.read(66)
        q.need(re.fullmatch(rb'[a-f0-9]{64}\n',line) is not None,'lab-own-pty-identity-unverified')
        sid=line.decode('ascii').strip()
        boot=Path('/proc/sys/kernel/random/boot_id').read_text('ascii')
        return {'kind':boundary.CLOSURE_KIND,'sid':sid,'boot_sha256':where['boot_sha256'],
                'absent':boundary.observed_absence(q.query,boot,sid),**perm.DENIAL}
    if verb=='post-view-basis':
        import hosted_pty_boundary as boundary
        reasons=[];b=inspect(where,w,stock,scheduler_diagnostic=reasons)
        return {'kind':boundary.POST_VIEW_KIND,'basis':b,'scheduler_refusal':reasons[0] if reasons else None,**perm.DENIAL}
    if verb=='status':return state_result(stock,ct,where,w)
    if verb=='guard':return guard_state()
    if verb=='guard-window':return guard_window()
    if verb=='backup-readback':return backup_found(where)
    if verb=='v2-backup-readback':return v2_backup_readback(ct,where,sys.stdin.buffer.read(33).decode('ascii'))
    if verb=='release-diagnostic':
        import hosted_managed_ingress_trace as trace
        rid=sys.stdin.buffer.read(33).decode('ascii');q.need(q.match(q.H32,rid),'bad-LAB-readback-id')
        # It is valid to read a refusal with the original writer stopped; do not call a healthy-workload shortcut.
        try:published=trusted_publication(stock)[0]
        except Exception as fault:
            return trace.result_wire({'kind':'LAB_OBSERVATION_WITHOUT_TRUSTED_PUBLICATION/1','request':rid,'reason':trace.code(fault),
                    'admission_authorized':False,'deployed':False})
        job=STORE/('release-'+rid)
        if not os.path.lexists(job/'review.json'):
            return trace.result_wire({'kind':'LAB_REVIEW_NOT_OBSERVED/1','request':rid,'admission_authorized':False,'deployed':False})
        return trace.result_wire(trace.readback(job,rid,stock,published))
    if verb=='stage-diagnostic':
        return read_stage_intent(ct,where,keys,sys.stdin.buffer.read(33).decode('ascii'))
    if verb=='mirror-readback':
        import hosted_managed_release as rel
        return {**rel.mirror_view(where),**perm.DENIAL}
    if verb=='storage-readback':
        import hosted_managed_storage as storage
        return storage.terminal(ct,where)
    if verb in ('release-readback','stage-readback','rollback-readback','refused-readback','canary-readback'):
        rid=sys.stdin.buffer.read(33).decode('ascii');q.need(q.match(q.H32,rid),'bad-LAB-readback-id')
        if verb=='canary-readback':
            import hosted_managed_canary as msg
            return {**msg.read(ct,where,rid),**perm.DENIAL}
        f={'release-readback':STORE/('release-'+rid)/'receipt.json','rollback-readback':STORE/('rollback-receipt-'+rid+'.json'),
           'stage-readback':STORE/'immutable-stage.json','refused-readback':STORE/('refused-'+rid+'.json')}[verb]
        result=q.record(q.read(f,32768));q.need(result.get('arm',result.get('request'))==rid,'mismatching-immutable-LAB-receipt')
        return {**result,**perm.DENIAL}
    if verb=='restore-diagnostic':
        rid=sys.stdin.buffer.read(33).decode('ascii');q.need(q.match(q.H32,rid),'foreign-LAB-diagnostic')
        d=ct.state.parent/('recovery-drill-'+rid);intent=q.record(q.read(d/'intent.json',2048));c=q.record(q.read(d/'refusal.json',8192))
        q.need(c['kind']=='LAB_NATIVE_RESTORE_REFUSED_DIAGNOSTIC/1' and c['request']==rid==intent['request'] and c['backup']==intent['point']
               and c['contains_raw_output'] is c['complete'] is False,'not-an-independent-refusal-receipt')
        return {**c,**perm.DENIAL}
    if verb=='restore-readback':
        rid=sys.stdin.buffer.read(33).decode('ascii')
        return {**read_restore(ct,rid,where),**perm.DENIAL}
    if verb=='terminal':return read_terminal_guard(stock,ct,where,w,p,keys)
    raw=sys.stdin.buffer.read(16385)
    q.need(0<len(raw)<=16384,'bounded-one-LAB-control-envelope')
    doc=q.record(raw);reasons=[];basis=inspect(where,w,stock,scheduler_diagnostic=reasons)
    try:g,payload,sig,console=get_grant(doc,where,w,p,keys,basis)
    except ValueError as fault:
        if str(fault)=='owner-basis-boot-ip-code-or-ledger-drift':
            try:
                import hosted_pty_boundary as boundary
                fault.lab_basis_report=boundary.basis_report(basis,reasons[0] if reasons else None)
            except Exception:pass  # No diagnostic must replace the exact original refusal.
        raise
    if g['verb'] in ('enroll-existing-data','prepare-readonly-view'):
        import hosted_precold_mirror as mirror
        return mirror.prepare(stock,ct,g,where,w,p,keys,basis)
    if g['verb']=='publish':return publish(stock,g,payload,sig,console,basis,where,w)
    state=ct.load()
    if g['verb']=='arm-terminal':
        with stock.locked(ct.entry,0):
            ct.ingress();ct.menu_idle()
            q.need(state==ct.load() and state['owner']==('v2' if g['action'].startswith('v2-') else 'v1')
                   and state['active'] is None,'other-installed-owner-controls-this-host')
            if os.path.lexists(ARM):
                last=q.record(q.read(ARM,16384).removesuffix(b'\n'))
                a=perm.shape(q.record(base64.b64decode(last['grant'],validate=True)))
                q.need(os.path.lexists(STORE/('terminal-used-'+a['request'])) or a['expires']<=int(time.time())
                       or a['boot_sha256']!=where['boot_sha256'],'unconsumed-LAB-terminal-still-pending')
            stock.write_state(ARM,doc)
        return {'result':'LAB_TERMINAL_ARMED','request':g['request'],**perm.DENIAL}
    if g['verb']=='test-stale-lease':
        q.need((g['stale_boot'],g['stale_generation'])!=(ct.boot_id(),state['generation']),'must-not-downgrade-a-current-lease')
        # A fresh FD with a stale generation never counts as a held old lease.
        with stock.locked(ct.entry,0) as fd:
            ct.verify_v1_fd(fd,g['stale_boot']+':'+str(g['stale_generation']))
        raise ValueError('stale-LAB-lease-was-not-refused')
    if g['verb']=='reconcile-no-command':
        return {**ct.reconcile_no_command(g['request']),**perm.DENIAL}
    if g['verb']=='plan':
        with ct.both_locks(switching=True):
            q.need(inspect(where,w,stock)==basis and int(time.time())<g['expires'],'owner-review-changed-before-plan')
            plan=ct.plan(ct.load(),g['action'],g['request'])
        return {'plan':plan,'confirmation':stock.digest(plan),**perm.DENIAL}
    q.need(g['verb']=='apply','not-an-explicit-LAB-owner-apply')
    # Use the exact shared locked transition below the separately verified
    # LAB envelope. Holding all three locks across the final signed snapshot
    # and shared effect closes the stale menu/scheduler/ledger window.
    with ct.both_locks(switching=True):
        q.need(inspect(where,w,stock)==basis and int(time.time())<g['expires'],
               'owner-review-changed-before-apply')
        created,receipt=ct._apply(g['action'],g['request'],g['reviewed_issued'],g['approval'],None)
    return {'created':created,'receipt':receipt,'request':g['request'],**perm.DENIAL}


REASONS = {
    'legacy prepare/deploy or Guard is busy; no change':'stock-lock-held',
    'legacy operator lease belongs to a different owner, generation or boot':'stale-stock-ticket',
    'an interrupted v1 menu has an uncertain outcome; inspect without replay':'v1-menu-unresolved',
    'expected an inherited, held legacy lock':'stale-stock-ticket',
    'legacy operation may have run; independent inspection required; no reconciliation':'v1-menu-command-possible',
    'system scheduler transaction active or unknown; no ownership change':'pending-systemd-job',
    'unexpected owner or running/unresolved request; no ownership change':'stock-control-busy',
    'exact same-host plan approval required':'stale-plan-or-approval',
    'pending or unknown at/batch job; no ownership change':'pending-at-job',
    'expired or future same-host plan':'expired-or-future-plan',
    'same-host plan expired during final workload verification':'plan-expired-during-workload-check',
    'request ID was used for a different plan':'request-id-conflict',
    'invalid or missing durable same-host control state':'invalid-control-ledger',
    'invalid same-host request receipt':'invalid-control-receipt',
    'invalid same-host operation target':'invalid-control-target',
    'different-LAB-owner-disk-or-machine':'different-lab-owner-disk-or-machine',
    'LAB-owner-publication-incomplete':'lab-owner-publication-incomplete',
    'queued-or-changed-LAB-scheduler':'queued-or-changed-lab-scheduler',
    'foreign-LAB-marker-or-production-authority':'foreign-lab-marker-or-production-authority',
    'foreign-LAB-dashboard-marker':'foreign-lab-dashboard-marker',
    'actual-EF90-linked-LAB-data-not-proven':'lab-data-or-ef-witness-mismatch',
    'not-the-single-autostarting-LAB-writer':'lab-writer-witness-mismatch',
    'real-Nginx-loopback-port-not-healthy':'lab-nginx-witness-mismatch',
    'different-local-release-or-network-remote':'lab-release-witness-mismatch',
}

FIXED_REFUSALS = {
    'fixed-guest-owner-command-only',
    'native-LAB-boot-services-not-enabled',
    'post-install-cold-boot-required',
    'other-installed-owner-controls-this-host',
    'owner-review-changed-before-plan',
    'owner-review-changed-before-apply',
    'owner-basis-boot-ip-code-or-ledger-drift',
    'lab-natural-Guard-window-unverified',
    'lab-natural-Guard-window-missed',
    'stale-isolated-owner-approval',
    'no-exact-native-switch-approval',
    'lab-v1-sqlite-library-version-mismatch',
    'lab-v1-sqlite-cli-version-mismatch',
    'lab-v1-sqlite-cli-changed',
    'overlapping-stock-authority-or-existing-other-entry',
    'owner-approval-not-bound-to-current-isolated-qmp-guest',
}

# Classify only fixed reasons and exception classes. Never return fault arguments
# from OS, JSON, or subprocess diagnostics.
def refusal_reason(fault):
    msg = str(fault)
    if msg in REASONS:
        return REASONS[msg]
    if msg in FIXED_REFUSALS:
        return msg
    if isinstance(fault, subprocess.TimeoutExpired):
        return 'guest-command-timeout'
    if isinstance(fault, subprocess.SubprocessError):
        return 'guest-command-failed'
    if isinstance(fault, OSError):
        return 'guest-io-failed'
    if isinstance(fault, sqlite3.Error):
        return 'guest-sqlite-failed'
    if isinstance(fault, (TypeError, AttributeError, KeyError, EOFError, json.JSONDecodeError)):
        return 'guest-data-contract-failed'
    return 'native-LAB-owner-gate-unavailable'


if __name__=='__main__':
    try:
        result=run()
        if type(result) is int:sys.exit(result)
        print(q.canon(result).decode('ascii'))
    except (ValueError,TypeError,AttributeError,KeyError,OSError,RuntimeError,ImportError,EOFError,sqlite3.Error,subprocess.SubprocessError) as fault:
        if sys.argv[1:]==['terminal'] and sys.stdout.isatty():
            from hosted_pty_boundary import emit_queue_detail
            emit_queue_detail(fault)
        result={'kind':'LAB_OWNER_REFUSED','reason':refusal_reason(fault),'effect_site':fault_site(fault),**perm.DENIAL}
        if result['reason']=='owner-basis-boot-ip-code-or-ledger-drift' and hasattr(fault,'lab_basis_report'):
            result['basis_report']=fault.lab_basis_report
        print(q.canon(result).decode('ascii'))
        sys.exit(3)
