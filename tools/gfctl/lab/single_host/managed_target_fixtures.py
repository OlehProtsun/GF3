"""Read-only qualification input resolver, present only on disposable test media.
These frozen synthetic OCI releases are never production CI. No pull, import or deploy.
"""
import hashlib
import io
import json
import os
import re
import stat
import subprocess
import zipfile
from dataclasses import dataclass
from pathlib import Path
import qualification as q

# Exact independent five-KVM evidence, previously admitted by kvm_release_media.REVIEWED_ARTIFACT.
NATIVE=(17454503373,189159,'36d5825813f0e42d7e7eb30315dbb9504e50e63aeff165f0528dd4f53ee85b71')
RELEASES=(
 ('3da3c9d10177e75ceeb9508dcecfe7fd06049492','a0bf238fb368d59d23ad5334f275da8280f37902',50821646278,17447070793,90),
 ('864b7e52e410a47165103f9fb4256c3a7e7787ee','64c48421537cde2766366c90003cb731b78b6d9e',50832901780,17449959734,90),
 ('e65a767ad7c58d983484375073a958bd944f6a93','894924dfd9877b652edcb4d47a052d1c8d16f721',50832901780,17452655284,91),
 ('4967efe8d66d1e5d27022ff944c54cdd83cb47d1','d82520f07b2d977891ec9c4d3829b27cd952dfb2',50832901780,17451911723,92),
 ('059cd0030a23e64272cb2af1235b8bfd46d2ab89','a9509b4bc8676d97af3702d6a70165866799a541',50832901780,17450299057,92))
REVS=tuple(r[0] for r in RELEASES)
RINGS={"source":("source-issuer.gpg","1F66984DDE4C1333B61DB4BC7B4A1FCFD217E699","35e5929eb6476537b90c33669e203f93ea1aa357804405226cf98fb74cdb1bec"),
       "runtime":("r4-consumer.gpg","083D74689CD3E35077F1716B1270A74449B21121","0966180241c878f59a25f8ebd8de43a8d0fdcd216d39193bc355b71a7c10430d")}


def unpack(raw):
    def pairs(xs):
        d=dict(xs);q.need(len(d)==len(xs),'duplicate-offline-proof-field');return d
    v=json.loads(raw,object_pairs_hook=pairs)
    q.need(type(v) is dict,'nonobject-offline-proof');return v


def detached(sig,raw,ring,role):
    _,fp,checksum=RINGS[role]
    q.need(q.sha(ring)==checksum and 0<len(sig)<8192,'wrong-offline-signer')
    with q.sealed(ring,sig,raw) as fds:
        k,s,p=[f'/proc/self/fd/{n}' for n in fds]
        native=Path('/usr/bin/gpgv').is_file()
        args=(['/usr/bin/gpgv','--homedir','/nonexistent','--keyring',k,'--status-fd','1',s,p] if native else
              ['/usr/bin/sqv','--keyring',k,'--signature-file',s,p])
        # sqv is Debian's system PGP signature verifier. Do not retry with another
        # program if the installed verifier refuses a signature, key or algorithm.
        rs=subprocess.run(args,pass_fds=fds,stdin=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                          stdout=subprocess.PIPE,cwd='/',env=q.ENV,timeout=8)
    q.need(rs.returncode==0 and 0<len(rs.stdout)<8192,'invalid-offline-source-or-runner-signature')
    if not native:q.need(rs.stdout.decode('ascii').splitlines()==[fp],'unknown-offline-certificate');return
    rows=rs.stdout.decode('ascii').splitlines();ok=[r.split() for r in rows if r.startswith('[GNUPG:] VALIDSIG ')]
    q.need(len(ok)==1 and len(ok[0])>=12 and ok[0][9] in {'8','9','10'} and fp in (ok[0][2],ok[0][-1]) and
           not any(r.split()[1] in {'BADSIG','ERRSIG','EXPSIG','EXPKEYSIG','REVKEYSIG','KEYREVOKED','NO_PUBKEY','FAILURE'}
                   for r in rows if r.startswith('[GNUPG:] ') and len(r.split())>1),'unknown-offline-certificate')


@dataclass(frozen=True)
class Slot:
    release:str; tree:str; run:int; artifact:int; ef_ids:tuple; schema:str; compiled:str; archive:str; size:int
    platform:str; config:str; guest_uuid:str; guest_machine:str


def slot(raw,release):
    q.need(release in REVS,'not-a-fixed-lab-oci-subject')
    q.need(type(raw) is bytes and (len(raw),q.sha(raw))==NATIVE[1:],'not-original-native-fixture-bundle')
    sha,tree,run,aid,n=RELEASES[REVS.index(release)]
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        q.need(len(z.namelist())==len(set(z.namelist()))==53,'ambiguous-offline-evidence-inventory')
        def f(k):
            info=z.getinfo(release+'/'+k);q.need(0<info.file_size<=2<<20,'oversize-offline-member');return z.read(info)
        off,obs,producer=f('offhost-oci.json'),f('clean-consumer.json'),f('producer.json')
        detached(f('offhost-oci.json.sig'),off,z.read(RINGS['source'][0]),'source')
        detached(f('clean-consumer.json.sig'),obs,z.read(RINGS['runtime'][0]),'runtime')
        o,c,p=map(unpack,(off,obs,producer));compiled,guest,host=f('compiled-ef.json'),f('guest-observed.json'),f('host-witness.json')
    keys=('product_sha','product_tree','archive_sha256','platform_digest','config_digest')
    q.need(all(c.get(k)==o.get(k) for k in keys) and c['scope']==o['scope']=='disposable-lab-only' and
           c['format']=='gfctl-clean-oci/1' and o['format']=='gfctl-verified-export-subject/1' and
           o['release_eligible'] is c['release_eligible'] is p['release_eligible'] is p['registry_publication'] is False and
           (o['product_sha'],o['product_tree'],o['run'],o['artifact_id'],o['ef_count'],o['attempt'])==(sha,tree,run,aid,n,1) and
           q.sha(producer)==o['producer_bytes_sha256'] and o['source_signer']==c['source_issuer']==RINGS['source'][1] and
           c['runtime_issuer']==RINGS['runtime'][1] and c['consumer_run']==50837936791 and c['consumer_workflow_sha']=='bef0070c22598270747fba9e047da90a08d40b93' and
           q.sha(compiled)==c['compiled_bytes_sha256'] and q.sha(guest)==c['consumer_guest_result_sha256'] and
           q.sha(host)==c['independent_host_witness_sha256'] and type(c['producer_run_id']) is int and c['producer_run_id']==run and c['ef_entry_count']==n,
           'different-lab-source-runtime-or-domain')
    g,h=unpack(guest),unpack(host);cat=unpack(compiled)
    q.need(all(c.get(k) is g.get(k) is True for k in ('health_200','html_equals_archive','authenticated_gif_verified','integrity_ok','no_external_route',
           'producer_signature_verified','actual_native_daemon_started_empty','real_authorized_gf_write_committed')) and
           type(c['fk_violations']) is int and c['fk_violations']==0 and h['vm_uuid']==g['consumer_vm_uuid']==c['consumer_vm_uuid'] and
           h['machine_id']==g['consumer_machine_id']==c['consumer_machine_id'] and h['boot_id']==g['boot_id']==c['boot_id'] and
           h['accel']=='KVM' and h['egress_denied'] is True and h['shared_mounts']==0,'not-a-distinct-native-oci-consumer')
    ids=tuple(m['id'] for m in cat['migrations']);size=p['archive_bytes']
    q.need(len(ids)==len(set(ids))==n and list(ids)==sorted(ids) and q.match(q.H64,o['archive_sha256']) and
           q.match(q.H64,o['schema']) and all(q.match('sha256:'+q.H64,o[k]) for k in ('platform_digest','config_digest')) and
           type(size) is int and 0<size<400<<20 and p['archive_sha256']==o['archive_sha256'],'invalid-signed-oci-shape')
    return Slot(sha,tree,run,aid,ids,o['schema'],q.sha(compiled),o['archive_sha256'],size,o['platform_digest'],o['config_digest'],h['vm_uuid'],h['machine_id'])


def check_stream(reader,s):
    # Used only with an open, read-only ISO file or the exact historical ZIP entry in tests. No extraction.
    count=0;h=hashlib.sha256()
    while m:=reader.read(1<<20):
        count+=len(m);q.need(count<=s.size,'oversize-lab-oci');h.update(m)
    q.need((count,h.hexdigest())==(s.size,s.archive),'lab-oci-bytes-differ-from-both-signed-subjects')
    return h.hexdigest()


def iso_oci(s):
    path=q.MEDIA/'qualification/managed-fixtures'/s.release/'application.oci.tar'
    q.need(path==path.resolve(strict=True),'redirected-lab-oci')
    for par in path.parents:
        st=par.lstat();q.need(stat.S_ISDIR(st.st_mode) and st.st_uid==0 and not st.st_mode&0o022,'untrusted-lab-oci-parent')
    with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC),'rb') as f:
        st=os.fstat(f.fileno());q.need(stat.S_ISREG(st.st_mode) and st.st_nlink==1 and st.st_size==s.size and st.st_uid==0 and not st.st_mode&0o022 and os.path.samestat(path.lstat(),st),'untrusted-lab-oci-file')
        sha=check_stream(f,s);q.need(os.path.samestat(path.lstat(),st) and os.fstat(f.fileno()).st_ctime_ns==st.st_ctime_ns,'lab-oci-changed');return sha
