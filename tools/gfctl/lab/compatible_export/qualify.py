"""One exact same-schema test-only OCI, never a deploy, PROD2 CI or registry push."""
import hashlib,importlib.util,io,json,os,re,shutil,subprocess,sys,tarfile,zipfile
from pathlib import Path

REF='refs/heads/codex/gf3-v20-lab-compatible-export-1223'
PRODUCT='1f82a51cee51824bad63267abf14a879340bdbd6'
PARENT='4967efe8d66d1e5d27022ff944c54cdd83cb47d1'
TREE='52c04459aaee736e927e43c4547bab6e895709f2'
ASSET='FrontEnd/public/gfctl-rollback-lab.txt'
ASSET_SHA='2af37e5aa9041a23d0b8b707b75b6af3a13803d5707941831bc5afb3b9ebd11a'
SOURCE_CTL='a6c305e15cda04aa574b07ea434327a6712d62a0'
ORIGINAL='4dead1a7d727b6c998dc9b15ebca39a776cd730084869e76a6ba08467d02c594'
INSPECT='7ce4843a2002ccedaa8475671c873d101bd36a846efc5a73982efc125fc0cfc7'
NATIVE=(17454503373,189159,'36d5825813f0e42d7e7eb30315dbb9504e50e63aeff165f0528dd4f53ee85b71')
TEMP=Path('/home/runner/work/_temp')
E={'PATH':'/usr/bin:/bin:/usr/local/bin','HOME':str(TEMP),'LC_ALL':'C.UTF-8'}
REPO='OlehProtsun/GF3'
def ok(v,reason):
    if not v:raise ValueError(reason)
def sha(b):return hashlib.sha256(b).hexdigest()
def file_sha(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def canon(d):return json.dumps(d,sort_keys=True,separators=(',',':'),ensure_ascii=True,allow_nan=False).encode()
def run(*a,body=None,limit=60):
    return subprocess.run(a,input=body,stdin=None if body is not None else subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=limit,check=True).stdout
def read_json(p):return json.loads(p.read_bytes())
def git(*a):return run('/usr/bin/git',*a)
def origin():
    h=os.environ['GITHUB_SHA'];ok(re.fullmatch('[a-f0-9]{40}',h) and git('rev-parse','HEAD').decode().strip()==h and
    git('rev-parse','HEAD^').decode().strip()==PRODUCT and git('rev-parse',PRODUCT+'^').decode().strip()==PARENT and
    git('rev-parse',PRODUCT+'^{tree}').decode().strip()==TREE and
    git('diff','--name-status','--no-ext-diff',PARENT,PRODUCT)==('A\t'+ASSET+'\n').encode() and
    sha(git('show',PRODUCT+':'+ASSET))==ASSET_SHA,'wrong-source-or-non-fixture-code')
    return h
def signed(path,role,doc):
    raw=canon(doc);k=TEMP/('gfctl-ephemeral-'+role+'.key');ok(not os.path.lexists(k),'new signer required')
    run('/usr/bin/openssl','genpkey','-algorithm','ED25519','-out',k)
    pub=run('/usr/bin/openssl','pkey','-in',k,'-pubout')
    (path/(role+'.pem')).write_bytes(pub);data=path/(role+'.json');data.write_bytes(raw)
    run('/usr/bin/openssl','pkeyutl','-sign','-inkey',k,'-rawin','-in',data,'-out',path/(role+'.sig'))
    return pub
def verify(path,role):
    f=path/(role+'.json');pub=path/(role+'.pem');sig=path/(role+'.sig')
    ok(sig.stat().st_size==64 and 0<f.stat().st_size<16384 and pub.stat().st_size<256,'invalid public signature metadata')
    run('/usr/bin/openssl','pkeyutl','-verify','-pubin','-inkey',pub,'-rawin','-in',f,'-sigfile',sig)
    doc=read_json(f);ok(canon(doc)==f.read_bytes(),'noncanonical signature subject');return doc
def boot():return sha(Path('/proc/sys/kernel/random/boot_id').read_bytes())
def builder():
    # Reuse the exact audited stock Dockerfile builder, including all pinned base images/BuildKit and native OCI validation.
    raw=git('show',SOURCE_CTL+':tools/gfctl/lab/export_serial_stock_oci.py')
    ok(sha(raw)==ORIGINAL and file_sha(Path('tools/gfctl/pipeline/inspect_oci.py'))==INSPECT,'changed-reviewed-builder')
    ns={'__file__':str(Path('tools/gfctl/lab/export_serial_stock_oci.py').resolve()),'__name__':'_reviewed_stock_oci_export'}
    exec(compile(raw,'<reviewed-stock-oci-builder>','exec'),ns)
    return ns
def source():
    head=origin();b=builder();out=TEMP/'gfctl-same-schema-oci';out.mkdir(0o700);ok(shutil.disk_usage(out).free>12_000_000_000,'lab disk too small')
    subprocess.run(['docker','buildx','create','--name','gf3-r4-stock-serial','--driver','docker-container','--driver-opt','image='+b['PINS']['buildkit'],'--use'],check=True)
    subprocess.run(['docker','buildx','inspect','--bootstrap'],check=True);b['one'](out,'same-schema',PRODUCT,TREE)
    folder=out/'same-schema';p=read_json(folder/'producer.json')
    d={'kind':'gfctl-same-host-asset-only-source/1','test_only':True,'production_authorized':False,'release_eligible':False,
        'product':PRODUCT,'tree':TREE,'parent':PARENT,'asset_sha256':ASSET_SHA,'producer_boot_sha256':boot(),'control':head,
        'run':int(os.environ['GITHUB_RUN_ID']),'attempt':int(os.environ['GITHUB_RUN_ATTEMPT']),'archive_sha256':p['archive_sha256'],
        'archive_bytes':p['archive_bytes'],'platform':p['output']['platform_digest'],'config':p['output']['config_digest']}
    ok(file_sha(folder/'application.oci.tar')==d['archive_sha256'],'OCI mismatch');signed(folder,'source',d);verify(folder,'source')

def download(aid,size,digest,run_id,head,path):
    exe=shutil.which('gh');ok(exe in ('/usr/bin/gh','/usr/local/bin/gh','/opt/gh/bin/gh') and os.environ.get('GH_TOKEN'),'no repository read token')
    args=[exe,'api','repos/'+REPO+'/actions/artifacts/'+str(aid)]
    env={**E,'GH_TOKEN':os.environ['GH_TOKEN'],'GH_HOST':'github.com','GH_PROMPT_DISABLED':'1'}
    doc=json.loads(subprocess.check_output(args,stdin=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=45,env=env))
    length=doc['size_in_bytes']
    ok(doc['id']==aid and doc['expired'] is False and doc['digest']=='sha256:'+digest and doc['workflow_run']['id']==run_id and
       doc['workflow_run']['head_sha']==head and ((0<length<650<<20) if size is None else length==size),'unbound repository artifact')
    with path.open('xb') as f:
        subprocess.run([*args[:-1],args[-1]+'/zip'],stdout=f,stdin=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=600,env=env,check=True)
    ok(path.stat().st_size==length and file_sha(path)==digest,'wrong artifact bytes');return doc

def consumer():
    head=origin();out=TEMP/'gfctl-irrevocable-oci-check';out.mkdir(0o700)
    aid=int(os.environ['LAB_ARCHIVE_ID']);digest=os.environ['LAB_ARCHIVE_SHA'].removeprefix('sha256:');ok(re.fullmatch('[0-9a-f]{64}',digest),'invalid source artifact digest')
    run_id=int(os.environ['GITHUB_RUN_ID']);attempt=int(os.environ['GITHUB_RUN_ATTEMPT'])
    download(aid,None,digest,run_id,head,out/'source.zip')
    download(*NATIVE,50837936791,'bef0070c22598270747fba9e047da90a08d40b93',out/'historical.zip')
    with zipfile.ZipFile(out/'source.zip') as z:
        names={'application.oci.tar','producer.json','oci.json','SHA256SUMS','source.json','source.pem','source.sig'}
        ok(len(z.infolist())==len(names) and set(z.namelist())==names,'wrong source artifact inventory')
        for n in names:
            size=z.getinfo(n).file_size;ok(0<size<(650<<20 if n=='application.oci.tar' else 64<<10),'unexpected artifact member')
            with z.open(n) as i,(out/n).open('xb') as f:shutil.copyfileobj(i,f,1<<20)
    s=verify(out,'source')
    ok(s['kind']=='gfctl-same-host-asset-only-source/1' and s['production_authorized'] is s['release_eligible'] is False
       and s['test_only'] is True and (s['run'],s['attempt'],s['control'],s['product'],s['tree'],s['parent'])==(run_id,attempt,head,PRODUCT,TREE,PARENT)
       and s['asset_sha256']==ASSET_SHA and s['producer_boot_sha256']!=boot() and s['archive_sha256']==file_sha(out/'application.oci.tar')
       and s['archive_bytes']==(out/'application.oci.tar').stat().st_size,'signed source subject differs')
    sys.path.insert(0,str(Path('tools/gfctl/pipeline').resolve()));from inspect_oci import inspect_archive
    o=inspect_archive(out/'application.oci.tar',PRODUCT)
    ok((o['platform_digest'],o['config_digest'])==(s['platform'],s['config']),'platform/config disagreement')
    with zipfile.ZipFile(out/'historical.zip') as z:base=z.read(PARENT+'/compiled-ef.json')
    run('/usr/bin/docker','load','--input',out/'application.oci.tar',limit=180)
    avail=set(run('/usr/bin/docker','image','ls','--all','--no-trunc','-q').decode().splitlines())&{s['platform'],s['config']}
    ok(len(avail)==1,'no unique actual local image');image=avail.pop()
    [im]=json.loads(run('/usr/bin/docker','image','inspect',image))
    ok(im['Os']=='linux' and im['Architecture']=='amd64' and im['Config']['Labels']['org.opencontainers.image.revision']==PRODUCT and
       im['Config']['Entrypoint']==['dotnet','WebApi.dll'] and im['Config']['User']=='app','different actual candidate runtime')
    args=('/usr/bin/docker','run','--rm','--network','none','--pull','never','--read-only','--cap-drop','ALL','--security-opt','no-new-privileges:true',
          '--pids-limit','192','--memory','1g','--tmpfs','/tmp:rw,noexec,nosuid,nodev,size=64m')
    prod=json.loads(run(*args,'--env','DOTNET_ENVIRONMENT=GfctlEvidenceLab','--env','ASPNETCORE_ENVIRONMENT=GfctlEvidenceLab',
                   image,'--gfctl-v2-inspect-ef',limit=120))
    ok(prod==json.loads(base) and len(prod['migrations'])==92,'compiled target not the identical EF92 catalog')
    got=run(*args,'--entrypoint','/bin/cat',image,'/app/wwwroot/gfctl-rollback-lab.txt')
    ok(sha(got)==ASSET_SHA,'asset missing from actual candidate image')
    public=TEMP/'gfctl-same-schema-evidence';public.mkdir(0o700)
    for n in ('source.sig','source.pem','source.json'):shutil.copyfile(out/n,public/n)
    (public/'compiled-ef.json').write_bytes(base)
    ev={'kind':'gfctl-same-host-asset-only-consumer/1','test_only':True,'production_authorized':False,'release_eligible':False,
         'product':PRODUCT,'parent':PARENT,'tree':TREE,'control':head,'run':run_id,'attempt':attempt,'source_artifact':aid,'source_zip_sha256':digest,
         'source_role_sha256':sha((public/'source.pem').read_bytes()),'source_statement_sha256':sha(canon(s)),'consumer_boot_sha256':boot(),
         'platform':s['platform'],'config':s['config'],'archive_sha256':s['archive_sha256'],'archive_bytes':s['archive_bytes'],
         'ef_catalog_sha256':sha(base),'ef_count':92,'asset_sha256':ASSET_SHA,'actual_oci_import':True,'isolated_ef_and_asset_read':True,
         'physical_GF3_serving_or_rollback_tested':False}
    key=signed(public,'consumer',ev);ok(key!=(public/'source.pem').read_bytes(),'issuer keys are not distinct');verify(public,'consumer')

if __name__=='__main__':
    ok(sys.argv[1:] in (['source'],['consumer']) and os.geteuid()!=0 and not Path('/opt/gf').exists()
       and os.environ.get('GITHUB_ACTIONS')=='true' and os.environ.get('RUNNER_ENVIRONMENT')=='github-hosted'
       and os.environ.get('GITHUB_REPOSITORY')==REPO and os.environ.get('GITHUB_REF')==REF and os.environ.get('RUNNER_TEMP')==str(TEMP),
       'only the exact private-qualification runner/branch may execute')
    os.umask(0o077);(source if sys.argv[1]=='source' else consumer)()
