"""Single disposable fixture message through genuine GF3; private token never crosses the guest or argv."""
import contextlib,datetime,json,os,subprocess,uuid
from pathlib import Path
import qualification as q,hosted_owner_guest as owner,managed_backup_witness as iv
import hosted_managed_release as rel
from hosted_managed_restore import MEDIA,DOCKER,docker

# The same two frames as CommunicationGifTests, with the canonical loop extension.
# The legacy seed contains a single-frame artifact that GF3 can serve but cannot accept on upload.
GIF=(bytes.fromhex('47494638396101000100800000000000ffffff21ff0b')
     +b'NETSCAPE2.0'+bytes.fromhex('0301000000')
     +bytes.fromhex('2c0000000001000100000202440100')*2+b'\x3b')

@contextlib.contextmanager
def temporary_gif(container):
    q.need(q.match(q.H64,container),'unidentified-LAB-canary-workload')
    name=docker('exec',container,'/usr/bin/mktemp','/tmp/gfctl-canary.XXXXXXXX',limit=64).decode('ascii').strip()
    q.need(q.match(r'/tmp/gfctl-canary\.[a-zA-Z0-9]{8}',name),'unexpected-LAB-canary-tempfile')
    try:
        q.need(docker('exec','-i',container,'/usr/bin/tee',name,stdin=GIF,limit=len(GIF))==GIF,
               'incomplete-LAB-animation-fixture')
        yield name
    finally:
        # A failed cleanup of this disposable temporary file cannot overwrite an HTTP outcome.
        with contextlib.suppress(Exception):
            docker('exec',container,'/usr/bin/rm','--',name,limit=0)

def wire(container,phase,method,path,body=None,token=None,forms=()):
    q.need(q.match(q.H64,container) and phase in ('login','mode','upload','list','gif'),
           'unidentified-LAB-canary-workload-or-phase')
    q.need(method in ('POST','GET') and path.startswith('/api/') and not any(ch in path for ch in ('"','\\','\n','\r','?','#')),'unexpected-LAB-GF3-route')
    lines=['url = "http://127.0.0.1:8080'+path+'"','request = "'+method+'"']
    if token:
        q.need(q.match(r'[A-Za-z0-9._-]{8,8192}',token),'invalid-ephemeral-manager-token')
        lines.append('header = "Authorization: Bearer '+token+'"')
    if body is not None:lines+=['header = "Content-Type: application/json"','data = '+json.dumps(json.dumps(body,separators=(',',':')))]
    for form in forms:lines.append('form = '+json.dumps(form))
    result=subprocess.run((*DOCKER,'exec','-i',container,'/usr/bin/curl','--noproxy','*','--fail','--silent',
                           '--max-time','10','--write-out','\nLAB_HTTP_CODE:%{http_code}','--config','-'),
                          input=('\n'.join(lines)+'\n').encode(),stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                          env=q.ENV,cwd='/',timeout=15)
    payload,sep,status=result.stdout.rpartition(b'\nLAB_HTTP_CODE:')
    http=int(status) if sep and len(status)==3 and status.isdigit() else 0
    code=max(0,min(result.returncode,255))
    q.need(result.returncode==0 and 200<=http<300 and 0<len(payload)<=iv.MAX_GIF,
           f'canary-{phase}-{code}-http-{http}')
    return payload
def canary_root(rid):
    q.need(q.match(q.H32,rid),'foreign-fixed-business-check');return owner.STORE/('message-'+rid)
def run(ct,g,where,w,p,keys,observed):
    rid=g['request'];root=canary_root(rid);vol,data=rel.volume(where)
    q.need(g['action']=='v2-write-canary' and observed['release']==rel.src.COMPAT and not os.path.lexists(root),'unclean-or-unsupported-LAB-message')
    if input('Введіть MESSAGE лише для тестового запису: ').strip()!='MESSAGE':return None
    with ct.app_locks() as fds:
        ct._app_locks_held(fds);ct.current_v2_ingress();ct.maintenance_idle();owner.admit_held_operation(ct,g,where,w,p,keys)
        prior=iv.basis(data);q.need(q.sha(q.canon(prior))==observed['data_sha256'] and owner.side(where)==observed,'warm-fixture-changed')
        root.mkdir(mode=0o700);owner.exclusive(root/'intent',q.canon({'request':rid,'vm':where['vm_uuid'],'release':observed['release']}))
        app=observed['app']
        acct=json.loads(wire(app,'login','POST','/api/auth/login',{'username':q.read(MEDIA/'manager-name',100).decode().strip(),
              'password':q.read(MEDIA/'manager-password',256).decode().strip()}));q.need(acct['session']['isSystemManager'] is False,'not-ordinary-fixture-manager')
        mode=json.loads(wire(app,'mode','POST','/api/auth/manager-mode',{'mode':'pc'},acct['accessToken']))
        q.need(mode['session']['workspaceMode']=='pc','missing-GF3-PC-manager');token=mode['accessToken']
        media_keys=sorted(prior['content']['refs'])
        q.need(0<len(media_keys)<=64 and all(q.match(r'[a-f0-9]{32}[.]gif',n) for n in media_keys),'unexpected-real-GIF-source')
        now=datetime.datetime.now(datetime.timezone.utc)
        title='LAB rollback '+rid
        owner.admit_held_operation(ct,g,where,w,p,keys)
        with temporary_gif(app) as fixture:
            msg=json.loads(wire(app,'upload','POST','/api/communications/with-gif',token=token,forms=(
                'Title='+title,'Body=Preserve this independently created business message.',
                'VisibleFromUtc='+(now-datetime.timedelta(minutes=1)).isoformat(),
                'DeadlineAtUtc='+(now+datetime.timedelta(days=1)).isoformat(),
                'File=@'+fixture+';filename=gfctl-canary.gif;type=image/gif')))
        q.need(type(msg['id']) is int and msg['id']>0 and msg['title']==title and type(msg['gif']) is dict,'genuine-GF3-creation-not-confirmed')
        key=uuid.UUID(msg['gif']['key']);q.need(key.hex+'.gif' not in media_keys,'returned-existing-instead-of-new-GIF')
        owner.exclusive(root/'ephemeral-session',token.encode())
        out={'kind':'LAB_AUTHENTICATED_GF3_BUSINESS_WRITE/1','request':rid,'id':msg['id'],'key':str(key),'title':title,'vm':where['vm_uuid'],
             'release_at_write':observed['release'],'gif_sha256':q.sha(GIF),'gif_bytes':len(GIF),'data_inode':prior['db_inode'],
             'new_business_message':True,'production_authorized':False}
        owner.exclusive(root/'receipt.json',q.canon(out));return read(ct,where,rid)
def read(ct,where,rid):
    root=canary_root(rid);out=q.record(q.read(root/'receipt.json',4096));token=q.read(root/'ephemeral-session',12000).decode('ascii')
    q.need(out['request']==rid and out['vm']==where['vm_uuid'] and out['release_at_write']==rel.src.COMPAT and q.match(q.UUID,out['key'])
           and type(out['id']) is int and out['id']>0 and out['title']=='LAB rollback '+rid,'unbound-LAB-message')
    observed=owner.side(where)
    q.need(observed['release'] in (rel.src.COMPAT,rel.src.TWO),'unqualified-LAB-canary-readback-release')
    app=observed['app']
    messages=json.loads(wire(app,'list','GET','/api/communications',token=token))
    checked=[m for m in messages if m.get('id')==out['id'] and m.get('title')==out['title']]
    q.need(len(checked)==1 and str(uuid.UUID(checked[0]['gif']['key']))==out['key'],'genuine-GF3-did-not-return-message')
    body=wire(app,'gif','GET',f"/api/communications/{out['id']}/gif/{out['key']}",token=token)
    n=uuid.UUID(out['key']).hex+'.gif';v,r=rel.volume(where);f=iv.basis(r)
    q.need(len(body)==out['gif_bytes']==f['content']['refs'][n] and q.sha(body)==out['gif_sha256']==f['content']['media'][n]['sha256']
        and f['db_inode']==out['data_inode'],'new-business-row-or-attachment-lost')
    return out
