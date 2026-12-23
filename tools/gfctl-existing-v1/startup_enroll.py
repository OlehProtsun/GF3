"""One fixed, separately approved, pre-commission enrollment of an existing local GF3 volume.

The public dispatcher does not accept paths, a volume name, a token, a signer or a Docker endpoint.
No database/wal/SHM, application, release, owner or service operations; only three no-replace markers.
"""
import io
import zipfile
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess

DATA=Path('/var/lib/docker/volumes/gf3-data/_data')
START=Path('/etc/gfctl-v2-managed-hooks/startup')
SOCKET=Path('/run/docker.sock')
NS='gf3-existing-v1-startup-volume-identity-v1'
KIND='gf3-existing-v1-startup-identity/1'
SCOPE='record-existing-gf3-data-only;no-deploy-no-migration-no-control'
NAMES=('enrolled-volume','.gfctl-volume-id','enrolled-generation')
ACL={'system.posix_acl_access','system.posix_acl_default'}
OD=os.O_RDONLY|os.O_NOFOLLOW|os.O_DIRECTORY|os.O_CLOEXEC
OR=os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC
ENV={'HOME':'/nonexistent','LC_ALL':'C','PATH':'/usr/bin:/bin'}


def need(ok,reason):
    if not ok:raise ValueError(reason)


def ids(s):return [s.st_dev,s.st_ino]


def trusted(path):
    for p in (*reversed(path.parents),path):
        s=p.lstat()
        need(stat.S_ISDIR(s.st_mode) and s.st_uid==s.st_gid==0 and not s.st_mode&0o022 and
             not ACL.intersection(os.listxattr(p,follow_symlinks=False)),'untrusted-enrollment-parent')


def physical(data_dir):
    # The historic app may own the volume leaf and its DB; no root ownership/permissions are changed.
    trusted(data_dir.parent);d=data_dir.lstat()
    need(stat.S_ISDIR(d.st_mode) and not d.st_mode&0o022 and not ACL.intersection(os.listxattr(data_dir,follow_symlinks=False)),
         'untrusted-existing-gf3-data')
    datafd=os.open(data_dir,OD)
    try:
        need(ids(os.fstat(datafd))==ids(d),'existing-volume-replaced')
        observed=os.stat('SQLite.db',dir_fd=datafd,follow_symlinks=False)
        need(stat.S_ISREG(observed.st_mode) and observed.st_nlink==1 and observed.st_dev==d.st_dev,
             'unverified-existing-gf3-sqlite-inode')
        fd=os.open('SQLite.db',OR|os.O_NOATIME,dir_fd=datafd)
        try:
            s=os.fstat(fd)
            need(os.path.samestat(observed,s) and stat.S_ISREG(s.st_mode) and s.st_nlink==1 and s.st_dev==d.st_dev and s.st_uid in (0,d.st_uid) and
                 not s.st_mode&0o7002 and not ACL.intersection(os.listxattr(fd)) and s.st_size>=100 and
                 os.pread(fd,16,0)==b'SQLite format 3\0' and ids(s)==ids(os.stat('SQLite.db',dir_fd=datafd,follow_symlinks=False)),
                 'unverified-existing-gf3-sqlite-inode')
        finally:os.close(fd)
        need(ids(d)==ids(data_dir.lstat()),'existing-volume-replaced')
        return {'volume_inode':ids(d),'database_inode':ids(s),'volume_owner':[d.st_uid,d.st_gid],'database_owner':[s.st_uid,s.st_gid]}
    finally:os.close(datafd)


def _mounted_below(data):
    name=os.fsencode(data)
    with open('/proc/self/mountinfo','rb') as f:raw=f.read((2<<20)+1)
    need(len(raw)<=2<<20 and not any(c in name for c in (b' ',b'\\',b'\t',b'\n')),'unavailable-local-mount-attestation')
    rows=[r.split(b' ') for r in raw.splitlines()];need(rows and all(len(r)>=10 for r in rows),'unavailable-local-mount-attestation')
    return any(r[4]==name or r[4].startswith(name+b'/') for r in rows)


def docker_binding():
    trusted(SOCKET.parent);s=SOCKET.lstat()
    need(stat.S_ISSOCK(s.st_mode) and s.st_uid==0 and not s.st_mode&0o002,'untrusted-local-docker-socket')
    def query(args):
        p=subprocess.run(('/usr/bin/docker','--host','unix:///run/docker.sock',*args),stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=12,env=ENV,cwd='/')
        need(p.returncode==0 and 0<len(p.stdout)<2048,'local-docker-binding-not-available')
        return p.stdout.decode('ascii').rstrip('\n')
    volume=query(('volume','inspect','--format','{{.Name}}|{{.Driver}}|{{.Scope}}|{{.Mountpoint}}|{{if .Options}}nonempty{{else}}none{{end}}','gf3-data'))
    need(volume=='gf3-data|local|local|'+str(DATA)+'|none','different-or-nonlocal-gf3-data')
    template='{{.Id}}|{{.Image}}|{{.Name}}|{{index .Config.Labels "com.docker.compose.project"}}|{{index .Config.Labels "com.docker.compose.service"}}|{{.State.Running}}|{{.State.Health.Status}}|{{.State.StartedAt}}{{range .Mounts}}{{if eq .Destination "/data"}}|{{.Type}}:{{.Name}}:{{.Source}}:{{.RW}}{{end}}{{end}}'
    row=query(('container','inspect','--format',template,'gf3-gf3-app-1')).split('|')
    need(len(row)==9 and re.fullmatch('[a-f0-9]{64}',row[0]) and re.fullmatch('sha256:[a-f0-9]{64}',row[1]) and
         row[2:7]==['/gf3-gf3-app-1','gf3','gf3-app','true','healthy'] and re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,9})?Z',row[7])
         and row[8]=='volume:gf3-data:'+str(DATA)+':true' and ids(SOCKET.lstat())==ids(s) and not _mounted_below(DATA),
         'unverified-running-gf3-source-mount')
    return {'container':row[0],'image':row[1],'started':row[7],'socket_inode':ids(s)}


def slots(start,data,token):
    need(type(token) is str and re.fullmatch('[a-f0-9]{32}',token) and token!='0'*32,'invalid-enrollment-token')
    value=(token+'\n').encode('ascii')
    return ((start,NAMES[0],value),(data,NAMES[1],value),(start,NAMES[2],b'v2\n'))


def _existing(parent,name,expected):
    path=parent/name
    try:observed=path.lstat()
    except FileNotFoundError:return None
    need(stat.S_ISREG(observed.st_mode) and observed.st_uid==observed.st_gid==0 and observed.st_nlink==1 and
         stat.S_IMODE(observed.st_mode)==0o444,'existing-startup-identity-conflicts')
    fd=os.open(path,OR|os.O_NOATIME)
    try:
        st=os.fstat(fd)
        need(os.path.samestat(st,observed) and stat.S_ISREG(st.st_mode) and st.st_uid==st.st_gid==0 and st.st_nlink==1 and stat.S_IMODE(st.st_mode)==0o444
             and not ACL.intersection(os.listxattr(fd)) and st.st_size==len(expected) and os.pread(fd,len(expected)+1,0)==expected
             and os.path.samestat(st,path.lstat()),'existing-startup-identity-conflicts')
        return ids(st)
    finally:os.close(fd)


def prefix(start,data,token):
    trusted(start.parent)
    if os.path.lexists(start):
        trusted(start)
        need({p.name for p in start.iterdir()}<={NAMES[0],NAMES[2]},'unknown-or-already-commissioned-startup-files')
    row=[_existing(p,n,b) for p,n,b in slots(start,data,token)]
    count=sum(x is not None for x in row)
    need(all(x is not None for x in row[:count]) and not any(row[count:]) and len({tuple(x) for x in row if x})==count,
         'unowned-or-nonprefix-startup-identity')
    return row


def _new(parent,name,raw,expected_parent):
    # No named temp file in /data; O_TMPFILE + no-replace link exposes exactly one complete 0444 inode.
    d=os.open(parent,OD)
    try:
        need(ids(os.fstat(d))==expected_parent==ids(parent.lstat()),'enrollment-parent-changed')
        fd=os.open('.',os.O_TMPFILE|os.O_WRONLY|os.O_CLOEXEC,0o400,dir_fd=d)
        try:
            os.fchown(fd,0,0);os.fchmod(fd,0o444)
            need(os.write(fd,raw)==len(raw),'short-volume-identity-write');os.fsync(fd)
            os.link('/proc/self/fd/'+str(fd),name,dst_dir_fd=d,follow_symlinks=True)
            os.fsync(d)
            need(_existing(parent,name,raw)==ids(os.fstat(fd)),'enrollment-publication-not-verified')
        finally:os.close(fd)
    finally:os.close(d)


def _place_locked(startup_dir,data_dir,token,identity,revalidate,checkpoint=lambda phase:None):
    """Effect shared with an independently authorized, private LAB role. Neither role nor path comes from CLI."""
    def checked():
        revalidate()
        need(physical(data_dir)==identity,'enrolled-volume-or-database-replaced')
        return prefix(startup_dir,data_dir,token)
    before=checked()
    if not os.path.lexists(startup_dir):
        trusted(startup_dir.parent)
        pd=os.open(startup_dir.parent,OD)
        try:
            os.mkdir(startup_dir.name,0o755,dir_fd=pd);os.fsync(pd)
        finally:os.close(pd)
    trusted(startup_dir);home=ids(startup_dir.lstat())
    for i,(p,n,data) in enumerate(slots(startup_dir,data_dir,token)):
        current=checked()
        need(ids(startup_dir.lstat())==home,'enrollment-parent-changed')
        if current[i] is None:
            _new(p,n,data,identity['volume_inode'] if p==data_dir else home)
            checkpoint(n)
    final=checked();need(all(final) and ids(startup_dir.lstat())==home,'incomplete-startup-identity')
    return {'result':'STARTUP_IDENTITY_ALREADY_VERIFIED' if all(before) else 'STARTUP_IDENTITY_PLACED_NO_HANDOVER',
            'marker_inode':final[1],'source_inodes':[final[0],final[2]],'volume_identity':identity,
            'writer_authorized':False,'handover':False,'release_authorized':False}


def phase(k,a,index,kit,parts,report,clock):
    k.need(a.action in ('startup-enroll-plan','startup-enroll') and k.hexval(a.request,32) and a.request!='0'*32,
           'unknown-startup-enrollment-request')
    k.need(report['hooks']['installed'].get('state')=='known-untouched-v1' and report['passive']['enrollment']=='verified'
           and report['passive']['runtime'].get('state')=='exact-runtime-verified','precommission-signed-passive-v1-required')
    names=('live_wire','live_bundle','live_policy','live_slots')
    with zipfile.ZipFile(io.BytesIO(parts['passive-package'])) as archive:
        need(len(archive.infolist())<=64 and all(archive.namelist().count(n+'.py')==1 and 0<archive.getinfo(n+'.py').file_size<=65536 for n in names),
             'unverified-native-passive-inputs')
        passive=[(n,archive.read(n+'.py')) for n in names]
    inputs=(*passive,('manifest',parts['hooks-builder']),('stage',parts['hooks-stage']),('gfctl_startup_enrollment_control',parts['hooks-control']))
    with k.captured_modules(inputs) as (wire,_,policy,selected,hm,s,c):
        ctl=c.Control();box=k.HOOK_TRUST.parent/'inbox'/'startup-identity'
        def key():return k.public(k.read(k.HOOK_TRUST/'site',512),'gf3-hook-site','gf3-same-host-managed-hooks-site-v1')
        def signed(name):
            p=box/(name+'.json');sg=box/(name+'.json.sig')
            if not (os.path.lexists(p) or os.path.lexists(sg)):return None,None
            raw=k.read(p,8192);k.verify(raw,k.read(sg,2048),key(),'gf3-hook-site',NS)
            return k.document(raw),k.sha(raw)
        with s.both_stock_locks() as held:
            def snapshot():
                held();host=s.site_facts();stock=s.stock();ctl.maintenance_idle()
                timestamp=int(clock());ph=policy.host_facts();keys,_=wire.authorities();cert,_=wire.envelope(policy.ENROLLMENT,4096,keys['site'],'site')
                policy.identify_enrollment(cert,ph,k.sha(parts['passive-package']),index['source'],timestamp)
                active=k.checked_slot(wire,policy,selected,index,parts,ph,timestamp)
                need(active==report['passive']['runtime'] and active.get('state')=='exact-runtime-verified','selected-passive-runtime-changed')
                need(not any(os.path.lexists(x) for x in (*k.MARKERS,ctl.entry,ctl.menu_journal,ctl.original_menu,ctl.incomplete,
                     ctl.policy,ctl.state,ctl.files['control'],k.OP_DEST,Path('/usr/local/bin/gfctl-v2'),
                     *(ctl.state.parent/n for n in ('gfctl-operator-enrollment.json','gfctl-operator-enrollment.json.sig','gfctl-operator-publication.json')))),
                     'unknown-or-commissioned-v1-identity-phase-refused')
                live_menu=s.read(s.LEGACY['menu'],s.MAX_SOURCE)
                need(c.checked_alias(k.LEGACY_ALIAS,s.LEGACY['menu'],0,(live_menu,)) in (True,False) and
                     s.sha(live_menu)==stock['menu'] and stock['menu'] in c.MENU_PINS,'different-incumbent-entry')
                base={'kit':kit,'source':index['source'],'machine':host['machine_sha256'],'firmware':host['firmware_sha256'],
                      'volume':'gf3-data','database':'SQLite.db','local':physical(DATA),'stock':k.sha(k.canonical(stock)),
                      'trusted_parent_inode':ids(START.parent.lstat()),'passive_generation':active['generation'],
                      'passive_slot':active['slot_sha256']}
                live={'boot':host['boot_sha256'],'docker':docker_binding(),'scheduler':c.scheduler_inventory()}
                held();return base,live
            base,live=snapshot();initial,digest=signed('initial');planning=a.action=='startup-enroll-plan'
            def shape(doc):
                need(type(doc) is dict and set(doc)=={'kind','scope','request','base','live','issued','expires','token','initial_sha256','already_present'}
                    and doc['kind']==KIND and doc['scope']==SCOPE and doc['request']==a.request and doc['base']==base and
                    type(doc['issued']) is type(doc['expires']) is int and 0<doc['issued'] and doc['expires']==doc['issued']+300
                    and k.hexval(doc['token'],32) and doc['token']!='0'*32,'different-signed-startup-enrollment')
            def new(token,original,observed):
                now=int(clock());return {'kind':KIND,'scope':SCOPE,'request':a.request,'base':base,'live':live,'issued':now,'expires':now+300,
                                         'token':token,'initial_sha256':original,'already_present':observed}
            if initial is None:
                need(planning,'signed-initial-startup-identity-required')
                token=secrets.token_hex(16);seen=prefix(START,DATA,token)
                need(seen==[None,None,None] and not any(os.path.lexists(box/n) for n in ('renewal.json','renewal.json.sig')),
                     'startup-identity-already-present-without-its-original-approval')
                return new(token,None,seen)
            shape(initial);need(initial['initial_sha256'] is None and initial['already_present']==[None,None,None],
                                'invalid-initial-startup-enrollment')
            token=initial['token'];seen=prefix(START,DATA,token);now=int(clock())
            if planning:
                return initial if initial['live']==live and initial['issued']<=now<initial['expires'] else new(token,digest,seen)
            record,proof=(initial,digest) if a.confirm==digest else signed('renewal')
            shape(record);need(proof==a.confirm and record['token']==token and
                  (record is initial or record['initial_sha256']==digest),'wrong-startup-identity-approval')
            initial_prefix=record['already_present']
            need(type(initial_prefix) is list and len(initial_prefix)==3 and
                 all(v is None or (type(v) is list and len(v)==2 and all(type(n) is int and n>=0 for n in v)) for v in initial_prefix),
                 'invalid-prior-enrollment-inodes')
            def authorize():
                now=int(clock());need(record['issued']<=now<record['expires'] and (record['base'],record['live'])==snapshot(),
                                      'expired-or-changed-startup-enrollment')
                seen=prefix(START,DATA,token)
                need(all(prior is None or current==prior for current,prior in zip(seen,initial_prefix)),
                     'prior-signed-startup-inode-replaced')
            result=_place_locked(START,DATA,token,base['local'],authorize)
            return {**result,'request':a.request,'approval_sha256':proof,'owner':'v1'}
