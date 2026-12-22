"""Optional, isolated hosted-KVM *media preparation*. Makes no enrollment or signed request.
Called only by hosted.prepare_media; does not execute CLI/SSH, grant writes, or touch a host.
"""
import os
import shutil
import stat
from pathlib import Path
import qualification as q
import managed_target_fixtures as fx
from managed_target_entry import PINNED_SCHEMA_READER
from hosted_scope import require_hosted


def stage(a,state,checked,save,*,all_slots=True):
    root=require_hosted();job=root/'gf3-r4-v1-qualification-kvm';qual=a.tree/'qualification'
    q.need(a.tree==job/'second-media' and state==job/'test-authority' and
           all(p.resolve()==p and p.stat().st_uid==os.getuid() and stat.S_ISDIR(p.lstat().st_mode) and not p.stat().st_mode&0o077 for p in (job,a.tree,qual,state)),
           'not-ephemeral-existing-v1-native-job')
    repo=Path.cwd()/'product';q.need(repo==repo.resolve() and checked('/usr/bin/git','-C',repo,'rev-parse','HEAD').decode().strip()==q.SOURCE,'wrong-hosted-product-selector')
    m=checked('/usr/bin/git','-C',repo,'show',q.SOURCE+':tools/gfctl/gfctl/core/migrations.py');q.need(q.sha(m)==PINNED_SCHEMA_READER,'different-stock-schema-reader')
    pack=root/'gf3-r4-release-input'/'native.zip'
    q.need(pack==pack.resolve(strict=True) and pack.stat().st_uid==os.getuid() and stat.S_ISREG(pack.lstat().st_mode) and pack.stat().st_size==fx.NATIVE[1], 'no-fixed-original-native-artifact')
    raw=pack.read_bytes();q.need(q.sha(raw)==fx.NATIVE[2],'different-original-native-archive');slots=[fx.slot(raw,k) for k in fx.REVS]
    folder=qual/'managed-fixtures';folder.mkdir(mode=0o700);save(folder/'native.zip',raw);save(folder/'migrations-reader.py',m)
    for name in ('managed_target_entry.py','managed_target_fixtures.py'):shutil.copyfile(Path(__file__).parent/name,qual/name)
    for label,s in zip(('r3','baseline','first','second','control'),slots,strict=True):
        if not all_slots and label!='baseline':continue
        src=root/'gf3-clean-subjects'/label/'application.oci.tar';q.need(src==src.resolve(strict=True),'redirected-historical-lab-archive')
        dst=folder/s.release;dst.mkdir(mode=0o700)
        with os.fdopen(os.open(src,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC),'rb') as inp, (dst/'application.oci.tar').open('xb') as out:
            st=os.fstat(inp.fileno());q.need(stat.S_ISREG(st.st_mode) and st.st_size==s.size and st.st_uid==os.getuid() and os.path.samestat(st,src.lstat()),'wrong-historical-lab-archive')
            fx.check_stream(inp,s);inp.seek(0);shutil.copyfileobj(inp,out,length=1<<20);out.flush();os.fsync(out.fileno())
            q.need(os.fstat(inp.fileno()).st_ctime_ns==st.st_ctime_ns and os.path.samestat(st,src.lstat()),'original-lab-archive-changed')
        with (dst/'application.oci.tar').open('rb') as out:fx.check_stream(out,s)
    # Host-only disposable preview key. The ISO receives only the public key;
    # it cannot authorize a worker nor stock. No signed preview is issued here.
    key=state/'expected-ref-operator';q.need(not os.path.lexists(key),'do-not-reuse-preview-key')
    checked('/usr/bin/openssl','genpkey','-algorithm','ED25519','-out',key)
    public=checked('/usr/bin/openssl','pkey','-in',key,'-pubout');q.need(len({q.pub_id(public),*(q.pub_id((qual/'keys'/n).read_bytes()) for n in ('operator.pem','hypervisor.pem'))})==3,'preview-key-not-separate')
    save(folder/'expected-ref-operator.pem',public)
