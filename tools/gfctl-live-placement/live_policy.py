"""Separate production same-host enrollment, current v1 evidence, and exact action approval.
This code cannot change a v1, database, Docker host, systemd unit or signed record.
"""
import hashlib
import os
from pathlib import Path
import re
import stat
import sys
import time

from live_wire import SCOPE, ROOT, HEX32, HEX40, HEX64, UUID, Refused, canonical, doc, envelope, match, need, opened, read, sha, stamp

ENROLLMENT=ROOT/'enrollment.json'
OBSERVATION=ROOT/'observation.json'
APPROVAL=ROOT/'approval.json'
HOME_V1=Path('/var/lib/docker/volumes')
OS_RELEASE=Path('/usr/lib/os-release')
MACHINE_ID=Path('/etc/machine-id')
PRODUCT_UUID=Path('/sys/devices/virtual/dmi/id/product_uuid')
BOOT_ID=Path('/proc/sys/kernel/random/boot_id')
V1_PROFILE='1a8d5da3f2a1e874bba2a8e59232fee01cec880f'
LAB_MARKERS=(Path('/etc/gfctl-r4/disposable-v1.json'),Path('/etc/gfctl-v2/disposable-lab.json'),Path('/etc/gfctl-disposable.json'))
PLACE={'place','upgrade'}
ACTIONS=PLACE|{'tool-rollback','withdraw'}
MANAGED_VIEW='same-host-operator-presentation-only/1'
HOST=r'[a-z][a-z0-9-]{0,62}'
STABLE_FIELDS={'host','checkout','active','app','guard','menu','capacity','helpers','maintenance_clear','proxy'}


def _binding(kind,value):
    return sha(('gfctl-live-placement-'+kind+'-v1:'+value).encode('ascii'))


def _kernel_identity(path):
    # procfs/sysfs often report a size unrelated to the returned bytes. Limit
    # the real read, still refuse non-regular/symlink/non-root/changed inputs.
    with opened(path) as (fd,s):
        raw=os.read(fd,65)
        need(0<len(raw)<=64 and stamp(s)==stamp(os.fstat(fd))==stamp(path.lstat()),'untrusted-live-kernel-identity')
    return raw.removesuffix(b'\n').decode('ascii')


def host_identity():
    # Fixed local root-only metadata, no v1 inventory, site grant or registry writes.
    need(sys.platform=='linux' and os.geteuid()==0 and os.uname().machine=='x86_64','live-linux-amd64-root-required')
    need(not any(os.path.lexists(p) for p in LAB_MARKERS),'disposable-identity-refused')
    platform={}
    for row in read(OS_RELEASE,8192).decode('ascii').splitlines():
        k,sep,v=row.partition('=')
        if sep and k in {'ID','VERSION_ID'}:
            need(k not in platform,'ambiguous-live-os-release')
            platform[k]=v[1:-1] if v.startswith('"') and v.endswith('"') else v
    need(platform=={'ID':'ubuntu','VERSION_ID':'26.04'},'live-ubuntu-26.04-required')
    local=read(MACHINE_ID,64).removesuffix(b'\n').decode('ascii')
    fw=_kernel_identity(PRODUCT_UUID).lower()
    need(match(HEX32,local) and local!='0'*32 and match(UUID,fw) and fw not in {'00000000-0000-0000-0000-000000000000','ffffffff-ffff-ffff-ffff-ffffffffffff'},
         'unknown-live-host-identity')
    need(not any(os.path.lexists(p) for p in LAB_MARKERS),'disposable-identity-refused')
    return {'machine_sha256':_binding('machine',local),'firmware_sha256':_binding('firmware',fw)}


def host_facts():
    base=host_identity()
    boot=_kernel_identity(BOOT_ID)
    need(match(UUID,boot) and boot!='00000000-0000-0000-0000-000000000000','unknown-live-host-boot')
    return {**base,'boot_sha256':_binding('boot',boot)}


def live_label(h):
    return (match(HOST,h) and h not in {'lab','demo','staging','production-example'} and not h.startswith('lab-'))


def identify_enrollment(raw,h,bundle,source,now):
    d=doc(raw)
    fixed={'kind':'gfctl-live-placement-enrollment/1','scope':SCOPE,'machine_sha256':h['machine_sha256'],
      'firmware_sha256':h['firmware_sha256'],'bundle_sha256':bundle,'source_sha':source,'v1_profile':V1_PROFILE}
    need(set(d)==set(fixed)|{'host_id','issued','expires'} and all(d[k]==v for k,v in fixed.items()) and live_label(d['host_id'])
        and type(d['issued']) is int and type(d['expires']) is int and 0<d['issued']<=now<d['expires']<=d['issued']+86400,
        'wrong-or-expired-live-host-enrollment')
    return d


def capture_baseline():
    # Exact shipped v1 compatibility sources; they only query fixed read verbs
    # and metadata, never open live SQLite, invoke v1 helpers or start services.
    import observer
    import compatibility
    need(compatibility.V1_PROFILE==V1_PROFILE,'foreign-v1-compatibility-profile')
    one=observer.inventory()
    need(not compatibility.blockers(one),'live-v1-compatibility-not-proven')
    volume=one['app']['volume']
    need(match(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,80}',volume),'unverified-v1-volume')
    p=HOME_V1/volume
    observer.protected(p,directory=True)
    fd=os.open(p/'_data',os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
    try:
        a=os.fstat(fd)
        def db():
            s=os.stat('SQLite.db',dir_fd=fd,follow_symlinks=False)
            need(stat.S_ISREG(s.st_mode) and s.st_nlink==1 and s.st_size>0,'unsafe-v1-database-metadata')
            return [s.st_dev,s.st_ino,s.st_uid,s.st_gid]
        ident=db()
        two=observer.inventory()
        need(not compatibility.blockers(two) and all(one[k]==two[k] for k in STABLE_FIELDS)
          and os.path.samestat(a,(p/'_data').lstat()) and not a.st_mode&0o022 and db()==ident,'v1-identity-changed-during-observation')
    finally:os.close(fd)
    # DB/WAL timestamps/sizes intentionally do not bind approval: legitimate
    # v1 business writes need not pause. The directory/SQLite inode is bound.
    return {**{k:two[k] for k in STABLE_FIELDS},'v1_profile':V1_PROFILE,
      'volume_directory_identity':[a.st_dev,a.st_ino,a.st_uid,a.st_gid],'sqlite_file_identity':ident}


def observe_compatibility(raw,h,host,base,now):
    d=doc(raw)
    fixed={'kind':'gfctl-live-v1-observation/1','scope':SCOPE,'host_id':host,'machine_sha256':h['machine_sha256'],
      'boot_sha256':h['boot_sha256'],'baseline_sha256':sha(canonical(base)),'v1_writer':'v1-only'}
    times=('issued','expires','backup_created')
    need(set(d)==set(fixed)|set(times)|{'schema','backup_id','backup_manifest_sha256','restore_verified','https_db_verified'}
      and all(d[k]==v for k,v in fixed.items()) and all(type(d[k]) is int for k in times)
      and 0<d['issued']<=now<d['expires']<=d['issued']+300
      and d['issued']>=d['backup_created']>0 and now-d['backup_created']<=7200
      and match(r'[0-9]{14}_[A-Za-z][A-Za-z0-9_]{0,100}',d['schema'])
      and match(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,127}',d['backup_id']) and match(HEX64,d['backup_manifest_sha256'])
      and d['backup_manifest_sha256']!='0'*64 and d['restore_verified'] is True and d['https_db_verified'] is True,
      'wrong-or-expired-independent-v1-evidence')
    return d


def approve_action(raw,p,now,*,reconcile=False):
    d=doc(raw)
    managed=p.get("scope")==MANAGED_VIEW
    need((managed and p.get("kind")=="gfctl-managed-presentation-plan/1" and p["action"] in {"upgrade","tool-rollback"}
          and "managed" in p and not p.get("observation")) or (not managed and p.get("scope")==SCOPE),"wrong-tool-plan-scope")
    fixed={'kind':'gfctl-managed-presentation-approval/1' if managed else 'gfctl-live-placement-approval/1',
      'scope':MANAGED_VIEW if managed else SCOPE,'host_id':p['host_id'],'machine_sha256':p['machine_sha256'],
      'boot_sha256':p['boot_sha256'],'request_id':p['request_id'],'action':p['action'],'plan_sha256':sha(canonical(p)),
      'bundle_sha256':p['bundle_sha256'],'before':p['before'],'target':p['target'],'expires':p['expires'],
      'writer_authorized':False,'activation_authorized':False}
    need(set(d)==set(fixed)|{'issued'} and all(d[k]==v for k,v in fixed.items())
      and d['writer_authorized'] is False and d['activation_authorized'] is False
      and type(d['expires']) is int and type(d['issued']) is int and 0<d['issued']<=now
      and d['issued']<d['expires']<=d['issued']+120 and (reconcile or now<d['expires']),
      'missing-exact-live-approval')
    return d
