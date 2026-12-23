"""One fixed read-only integration branch: stage verified OCI, source trees, separate public LAB role only."""
import os,re,shutil,zipfile
from pathlib import Path
import qualification as q
import hosted_managed_release_inputs as lit
import managed_target_fixtures as fx
from hosted_scope import require_owner_hosted
from hosted_original_oci import copy_original

def inputs():
    root=require_owner_hosted()
    q.need(lit.NEW_OCI and lit.NEW_RUN and lit.NEW_EVIDENCE,'compatible-OCI-not-yet-proven')
    wr=root/'gfctl-rehearsal-original-OCIs';wr.mkdir(mode=0o700)
    for name,pin in [('native',fx.NATIVE),('compatible',lit.NEW_EVIDENCE),
                     (lit.COMPAT,lit.NEW_OCI),(lit.TWO,lit.ORIGINAL[lit.TWO][:3])]:
        copy_original(*pin,wr/(name+'.zip'))

def fixed_product_media(repo,target,checked,save):
    """Read only the exact immutable product revision; independently exercisable before KVM."""
    engine=checked('/usr/bin/git','-C',repo,'show',q.SOURCE+':deploy/security/gf3_release.py')
    save(target/'locked-effect-engine.py',engine);save(target/'effect-engine-sha256',q.sha(engine).encode())
    mirror=checked('/usr/bin/git','-C',repo,'show',q.SOURCE+':tools/gfctl-existing-v1/mirror.py')
    q.need(0<len(mirror)<=32768 and q.sha(mirror)=='3a1a733e32f9ca850d116d42058c957845972f6484e61df308ad2efc5380be84','missing-exact-candidate-readonly-boot-helper')
    save(target/'workload-mirror.py',mirror)
    for name,filename,exact in (('startup_enroll.py','startup-enroll.py','73463696b455090a52085fdcd3b811c4a7449120b99f4660b732df31eb2cf866'),
                                ('transactions.py','setup-transactions.py','349a4adbd77c65934fa94127be8eff74bc17c9c41be7c5459a64b7c15b40aa0e')):
        code=checked('/usr/bin/git','-C',repo,'show',q.SOURCE+':tools/gfctl-existing-v1/'+name)
        q.need(500<=len(code)<=128<<10 and q.sha(code)==exact,'missing-exact-pre-cold-commission-helpers');save(target/filename,code)

def media(a,state,checked,save):
    base=require_owner_hosted();stage=base/'gfctl-rehearsal-original-OCIs';qual=a.tree/'qualification';target=qual/'managed-fixtures'
    q.need(qual==base/'gf3-r4-v1-qualification-kvm/second-media/qualification' and stage==stage.resolve(strict=True),'wrong-private-hosted-release-site')
    native=(stage/'native.zip').read_bytes();comp=(stage/'compatible.zip').read_bytes()
    slots=[lit.slot_from(r,native,comp) for r in (lit.R3,lit.BASE,lit.ONE,lit.TWO,lit.PROTECTED,lit.COMPAT)]
    save(target/'native.zip',native);save(target/'compatible.zip',comp)
    for s in slots:
        if s.release not in (lit.TWO,lit.COMPAT):continue  # Existing R3 workload and reject-only nonidentical slots have no target effect.
        dst=target/s.release;dst.mkdir(mode=0o700)
        with zipfile.ZipFile(stage/(s.release+'.zip')) as z:
            xs=z.namelist();q.need(len(set(xs))==len(xs) and z.getinfo('application.oci.tar').file_size==s.size,'wrong-sealed-LAB-OCI-export')
            with z.open('application.oci.tar') as rd,(dst/'application.oci.tar').open('xb') as wr:shutil.copyfileobj(rd,wr,1<<20)
        with (dst/'application.oci.tar').open('rb') as rd:fx.check_stream(rd,s)
    # Pin only these exact source trees/commits; do not copy credentials, working files or production refs.
    history=a.history;pool=set()
    for s in slots:
        q.need(checked('/usr/bin/git','-C',history,'rev-parse',s.release+'^{tree}').decode().strip()==s.tree,'exact-return-source-tree-unavailable')
        pool.update(checked('/usr/bin/git','-C',history,'rev-list','--objects','--no-object-names',s.release+'^{tree}').splitlines());pool.add(s.release.encode())
    q.need(0<len(pool)<80000 and all(re.fullmatch(b'[0-9a-f]{40}',n) for n in pool),'unbound-source-object-list')
    raw=checked('/usr/bin/git','-C',history,'pack-objects','--stdout','--threads=1','--no-reuse-delta',body=b'\n'.join(sorted(pool))+b'\n',timeout=200)
    q.need(len(raw)<90<<20,'oversize-exact-source-pack');save(target/'qualified-release.pack',raw);save(target/'pack-sha256',q.sha(raw).encode())
    fixed_product_media(Path.cwd()/'product',target,checked,save)
    signer=state/'managed-release-test';q.need(not os.path.lexists(signer),'new-disposable-release-role-required')
    checked('/usr/bin/openssl','genpkey','-algorithm','ED25519','-out',signer)
    save(qual/'keys/managed-release.pem',checked('/usr/bin/openssl','pkey','-in',signer,'-pubout'))
if __name__=='__main__':inputs()
