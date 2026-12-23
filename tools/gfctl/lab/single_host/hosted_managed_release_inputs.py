"""Immutable historical and asset-only LAB slots. No URL, registry, fallback or release authority."""
import hashlib,io,json,os,zipfile
from dataclasses import dataclass
from pathlib import Path
import qualification as q
import managed_target_fixtures as fx

ROOT=q.MEDIA/'qualification/managed-fixtures'
COMPAT='1f82a51cee51824bad63267abf14a879340bdbd6'
COMPAT_TREE='52c04459aaee736e927e43c4547bab6e895709f2'
CONTROL='8e8f78de4fcd8bcd9ea9f9e2372510b24e8d5b87'
ASSET='2af37e5aa9041a23d0b8b707b75b6af3a13803d5707941831bc5afb3b9ebd11a'
R3,BASE,ONE,TWO,PROTECTED=fx.REVS
# Filled only after re-reading the independently completed source & consumer on GitHub.
# Without their pinned artifact IDs, sizes, digests and control/run no LAB effect can begin.
NEW_OCI=(17645532863,310364445,"9830da939e9bea8ffc46d1b9354d02d25b059c319703ee8150aa89b74fcc1366")
NEW_EVIDENCE=(17645063085,31725,"369b6cdbf869d569607998fb58e651790306496e234c1e6df302df59f3fcea69")
NEW_RUN=51292622084
SOURCE_CTL='a6c305e15cda04aa574b07ea434327a6712d62a0'
ORIGINAL={
  R3:(17447070793,310364744,'02804ec3fee9eeecd1b5ec2fd2b7cef2ba028e2a0eea9995174ec26c59b48bc8',50821646278,'252a41c029e4d0c72ef9a21bf9b3935e5d5d93d3'),
  BASE:(17449959734,310362100,'2eea5f04c33aeac2d149f12b41a3fa8ed45b11e5117e6ec811beb0a00a8194c4',50832901780,SOURCE_CTL),
  ONE:(17452655284,310362612,'8249be491890eddf6287a83b9c52d7a293ed7f70759b93f687df9c5591e94137',50832901780,SOURCE_CTL),
  TWO:(17451911723,310364148,'34660b468e50e9dbdb2737490e1846e69a8ee55dd5accda5b6442d3c6dc6382d',50832901780,SOURCE_CTL),
  PROTECTED:(17450299057,310363124,'bc08b73b59de7e2a89b760adcccec93351ccf95055bb13635b67446e10f2be86',50832901780,SOURCE_CTL),
}
@dataclass(frozen=True)
class AssetOnly:
    release:str; tree:str; run:int; artifact:int; ef_ids:tuple; schema:str; compiled:str; archive:str; size:int
    platform:str; config:str; independent_consumer_boot_sha256:str

def slot_from(rev,historical,comp=None):
    if rev in fx.REVS:return fx.slot(historical,rev)
    q.need(rev==COMPAT and type(NEW_RUN) is int and NEW_OCI and NEW_EVIDENCE and type(comp) is bytes and
           (len(comp),q.sha(comp))==NEW_EVIDENCE[1:],'asset-only-return-pair-is-not-qualified')
    old=fx.slot(historical,TWO)
    with zipfile.ZipFile(io.BytesIO(comp)) as z:
        names={r+'.'+e for r in ('source','consumer') for e in ('sig','pem','json')}|{'compiled-ef.json'}
        q.need(len(z.infolist())==len(names) and set(z.namelist())==names and
               all(0<i.file_size<8<<20 for i in z.infolist()),'wrong-LAB-source-return-witness')
        pub=[z.read(r+'.pem') for r in ('source','consumer')]
        q.need(q.pub_id(pub[0])!=q.pub_id(pub[1]),'producer-and-consumer-are-same-role')
        a,b=[q.verify(z.read(r+'.json'),z.read(r+'.sig'),key) for r,key in zip(('source','consumer'),pub,strict=True)]
        compiled=z.read('compiled-ef.json')
    q.need(a['kind']=='gfctl-same-host-asset-only-source/1' and b['kind']=='gfctl-same-host-asset-only-consumer/1' and
        all(d['production_authorized'] is d['release_eligible'] is False and d['test_only'] is True and
            (d['run'],d['attempt'],d['control'],d['product'],d['tree'],d['parent'],d['asset_sha256'])==
            (NEW_RUN,1,CONTROL,COMPAT,COMPAT_TREE,TWO,ASSET) for d in (a,b))
        and a['producer_boot_sha256']!=b['consumer_boot_sha256'] and all(q.match(q.H64,x) for x in (a['producer_boot_sha256'],b['consumer_boot_sha256']))
        and b['source_role_sha256']==q.sha(pub[0]) and b['source_statement_sha256']==q.sha(q.canon(a))
        and b['source_artifact']==NEW_OCI[0] and b['source_zip_sha256']==NEW_OCI[2] and
        all(a[k]==b[k] for k in ('archive_bytes','archive_sha256','platform','config')) and
        all(q.match('sha256:'+q.H64,b[k]) for k in ('platform','config')) and q.match(q.H64,b['archive_sha256']) and
        type(b['archive_bytes']) is int and 0<b['archive_bytes']<650<<20 and b['platform']!=b['config'] and
        b['isolated_ef_and_asset_read'] is b['actual_oci_import'] is True and b['physical_GF3_serving_or_rollback_tested'] is False and
        b['ef_count']==len(old.ef_ids)==92 and b['ef_catalog_sha256']==q.sha(compiled)==old.compiled,
        'candidate-and-independent-compiled-witness-do-not-bind')
    return AssetOnly(COMPAT,COMPAT_TREE,NEW_RUN,NEW_OCI[0],old.ef_ids,old.schema,old.compiled,a['archive_sha256'],a['archive_bytes'],
                   a['platform'],a['config'],b['consumer_boot_sha256'])

def slot(rev):
    raw=q.read(ROOT/'native.zip',fx.NATIVE[1])
    return slot_from(rev,raw,q.read(ROOT/'compatible.zip',NEW_EVIDENCE[1]) if rev==COMPAT and NEW_EVIDENCE else None)

def archive_path(s):
    q.need(s==slot(s.release) and fx.iso_oci(s)==s.archive,'untrusted-immutable-source-bytes')
    return ROOT/s.release/'application.oci.tar'

def catalog(s):
    raw=q.read(ROOT/'native.zip',fx.NATIVE[1]);q.need(q.sha(raw)==fx.NATIVE[2] and s==slot(s.release),'wrong-compiled-fixture')
    with zipfile.ZipFile(io.BytesIO(raw)) as z:buf=z.read((TWO if s.release==COMPAT else s.release)+'/compiled-ef.json')
    q.need(q.sha(buf)==s.compiled,'unbound-compiled-EF-catalog');return fx.unpack(buf)
