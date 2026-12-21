"""Read ONLY the two fixed producer artifacts; prepare separate, sealed source-data and B runtime CDs."""
from __future__ import annotations
import base64,datetime,hashlib,json,os,re,secrets,shutil,sqlite3,subprocess,sys,tarfile,urllib.parse,urllib.request,uuid,zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
H=Path(__file__).resolve().parent;L=H.parent; T=Path('/home/runner/work/_temp/gfctl-dr-stock-inputs')
APP='3da3c9d10177e75ceeb9508dcecfe7fd06049492';UID='aabbccddeeff00112233445566778899'
P='sha256:4c1b3242a7d09a785451ff86f10f7c2d7f03132a926e11e0309ad3da8e49456d'
C='sha256:eba6f5939eb404e0a077c4e5c0040a16b54494b94519f71befe706852206ea8e'
PLAN='741e1ab25fcb95f06aecb29d56c28fadb4e78a5f8fede058c52daa9f5e03cff5'
def need(x,y):
    if not x:raise RuntimeError(y)
def sha(f):
    with f.open('rb') as s:return hashlib.file_digest(s,'sha256').hexdigest()
def artifact(i,r,s,h,digest,size,branch):
    url='repos/OlehProtsun/GF3/actions/artifacts/'+str(i);raw=subprocess.check_output(['gh','api',url]);api=json.loads(raw)
    need(api['id']==i and api['digest']=='sha256:'+digest and api['size_in_bytes']==size and not api['expired'] and api['name']==h,'foreign or expired fixture')
    wf=api['workflow_run'];need(wf['id']==r and wf['repository_id']==wf['head_repository_id']==1086715477 and wf['head_sha']==s and wf['head_branch']==branch,'wrong fixture producer run/branch')
    p=T/(str(i)+'.zip')
    with p.open('xb') as f:subprocess.run(['gh','api',url+'/zip'],stdout=f,check=True)
    need(p.stat().st_size==size and sha(p)==digest,'artifact transport differs')
    return zipfile.ZipFile(p)
def make():
    os.umask(0o077)
    need(os.environ.get('GITHUB_ACTIONS')=='true' and os.environ.get('GITHUB_REF')=='refs/heads/codex/gf3-r4-host-stock-recovery'
        and os.environ.get('RUNNER_ENVIRONMENT')=='github-hosted' and os.environ.get('GITHUB_REPOSITORY')=='OlehProtsun/GF3'
        and os.geteuid()>0 and Path(os.environ['RUNNER_TEMP'])==T.parent and not Path('/opt/gf').exists(),'only one test workflow on fresh hosted Ubuntu')
    T.mkdir(mode=0o700);a=T/'a-seed';a.mkdir();b=T/'b-runtime';b.mkdir();debs=T/'debs';debs.mkdir()
    with artifact(17447070793,50821646278,'252a41c029e4d0c72ef9a21bf9b3935e5d5d93d3','r4-lab-stock-r3-oci-50821646278-1','02804ec3fee9eeecd1b5ec2fd2b7cef2ba028e2a0eea9995174ec26c59b48bc8',310364744,'codex/gf3-r4-lab-oci-r3-pilot') as z:
        need(len(z.infolist())==4 and set(z.namelist())=={'application.oci.tar','oci.json','producer.json','SHA256SUMS'},'unexpected image artifact contents')
        ent=z.getinfo('application.oci.tar');need(ent.file_size==310362112,'image archive different')
        with z.open(ent) as inp,(b/'application.oci.tar').open('xb') as out:shutil.copyfileobj(inp,out,1<<20)
        need(sha(b/'application.oci.tar')=='3a52204b22c8255d751ef3aaa95ce4a96a032ea957354c90638494632974b283','image archive digest different')
    entries=json.loads((L/'hosted_clean_r3/public-receipts.json').read_bytes());need(set(entries)=={'issuer.gpg','offhost-oci.json.sig','offhost-oci.json','producer.json'},'unrecognized image evidence')
    for n,v in entries.items():(b/n).write_bytes(base64.b64decode(v,validate=True))
    need(sha(b/'issuer.gpg')=='0335c682ab849a0f44baaddb063f93269c80ef2b2afeec88e378f5b8e7bb6015' and sha(b/'producer.json')=='78861604bf317a66eb79c64257e07fe0aae1a974ae44f4bd42c2f5ac1689047f','wrong offhost public material')
    v=subprocess.run(['gpgv','--status-fd','1','--keyring',str(b/'issuer.gpg'),str(b/'offhost-oci.json.sig'),str(b/'offhost-oci.json')],check=True,capture_output=True)
    need(b'[GNUPG:] VALIDSIG 412EA2E2E81A93751012DDAB7FEA9C42D00820B7 ' in v.stdout,'wrong actual independent OCI signer')
    oc=json.loads((b/'offhost-oci.json').read_bytes());need(oc['image_digest']==P and oc['image_id']==C and oc['release']==APP and oc['scope']=='disposable-lab-only' and oc['release_eligible'] is False,'not the qualified stock lab image')
    with artifact(17376136643,50646739667,'efcfda06c29f3b934a1769bfab59060b824014e1','gf3-reviewed-prod2-baseline-3','62169273c9d0400c0f8a64f67ac5781c9b8facadcab3b3b28a0ee0e62d1fefae',876170,'codex/gf3-ci-matrix-qualified-source') as z:
        need(len(z.namelist())==len(set(z.namelist())),'duplicate fixture names')
        db,media='employee-hero/prefixes/prefix-1.db','employee-hero/communication-gifs/'+UID+'.gif'
        need(z.getinfo(db).file_size==827392 and z.getinfo(media).file_size==42,'not synthetic EF/GIF fixture')
        (a/'SQLite.db').write_bytes(z.read(db));(a/'communication-gifs').mkdir();gf=a/'communication-gifs'/(UID+'.gif');gf.write_bytes(z.read(media))
    need(sha(gf)=='ef1955ae757c8b966c83248350331bd3a30f658ced11f387f8ebf05ab3368629','unexpected original GIF')
    # Fresh disposable identity; nothing in this directory is published, reused on another job or shared with B as bytes.
    name='lab-'+secrets.token_hex(8);pw=f'{secrets.randbelow(1000000):06d}';salt=secrets.token_bytes(16)
    enc='$'.join(('pbkdf2-sha256','100000',base64.b64encode(salt).decode(),base64.b64encode(hashlib.pbkdf2_hmac('sha256',pw.encode(),salt,100000,32)).decode()))
    now=datetime.datetime.now(datetime.timezone.utc);st=now.isoformat()
    with closing(sqlite3.connect(a/'SQLite.db')) as d:
        need(d.execute('SELECT COUNT(*) FROM "__EFMigrationsHistory"').fetchone()==(90,) and d.execute('SELECT COUNT(*) FROM manager_account').fetchone()==(0,) and d.execute('SELECT COUNT(*) FROM communication_message').fetchone()==(0,),'original synthetic prerequisite differs')
        user=d.execute('INSERT INTO manager_account(language,username,display_name,password_hash,is_system,password_updated_at_utc,created_at_utc,updated_at_utc) VALUES (?,?,?,?,?,?,?,?)',('en',name,'Synthetic QA',enc,0,st,st,st)).lastrowid
        marker={'Key':str(uuid.UUID(UID)),'FileName':'test-only.gif','Size':42,'ContentType':'image/gif'}
        d.execute('INSERT INTO communication_message(title,body,deadline_at_utc,created_at_utc,created_by_manager_id,created_by_manager_name,visible_from_utc,gif_attachment_json) VALUES (?,?,?,?,?,?,?,?)',
          ('Synthetic placeholder','QA only',(now+datetime.timedelta(days=2)).isoformat(),st,user,'Synthetic QA',(now-datetime.timedelta(minutes=1)).isoformat(),json.dumps(marker,separators=(',',':'))));d.commit()
        need(d.execute('pragma integrity_check').fetchall()==[('ok',)] and not d.execute('pragma foreign_key_check').fetchall(),'seed integrity failure')
    (T/'smoke-credential.json').write_text(json.dumps({'username':name,'password':pw}))
    plan=L/'hosted_guest_pilot/verified-packages.json'; rows=json.loads(plan.read_bytes())['packages']
    need(len(rows)==29 and hashlib.sha256(json.dumps([{k:v for k,v in x.items() if k!='file'} for x in rows],separators=(',',':'),sort_keys=True).encode()).hexdigest()==PLAN,'original authenticated Ubuntu plan mismatch')
    def get(row):
        path=row['path'];need(re.fullmatch(r'pool/[a-zA-Z0-9/%._:+~-]+[.]deb',path) and '..' not in path and re.fullmatch(r'[a-zA-Z0-9%._:+~-]+[.]deb',row['file']),'unknown official package')
        adr='https://archive.ubuntu.com/ubuntu/'+urllib.parse.quote(path,safe='/+~._-');p=debs/row['file']
        with urllib.request.urlopen(adr,timeout=100) as response,p.open('xb') as out:
            need(response.geturl()==adr,'unexpected package redirect');shutil.copyfileobj(response,out,1<<20)
        need(p.stat().st_size==row['bytes'] and sha(p)==row['sha256'],'signed package differs')
    with ThreadPoolExecutor(max_workers=6) as pool:list(pool.map(get,rows))
    with tarfile.open(b/'ubuntu-debs.tar','x:') as t:
        for record in rows:t.add(debs/record['file'],arcname=record['file'],recursive=False)
        t.add(plan,arcname='verified-packages.json',recursive=False)
    for x in (L/'hosted_guest_pilot/guest_install_debs.py',L/'hosted_guest_pilot/guest_stage_oci.py',L/'hosted_clean_r3/distribution.py'):
        shutil.copyfile(x,b/x.name)
    need(not any(x.name in {'SQLite.db','manager-name','manager-password'} for x in b.rglob('*')),'source bytes or credentials must not be put on B input media')
    print('Exact stock OCI, two independently verified producer artifacts, synthetic 90-entry seed and official package pins prepared separately',flush=True)
if __name__=='__main__':make()
