"""Run only on ordinary GitHub-hosted KVM, no guest NIC, no external guest communication.
Historic pinned Ubuntu 26.04 base and stock c83 retained; report scoped synthetic test only.
"""
import tempfile, base64, hashlib, json, os, re, secrets, shutil, socket, stat, subprocess, sys, time, urllib.request, uuid
from pathlib import Path
C83='c83ffed259fce347d84163a9217dc59373238e6d'
CONTROL='deploy/security/gf3_same_host_control.py'
IMAGE='ubuntu-26.04-server-cloudimg-amd64.img'
IMG_SHA='3deac6366b7ab3a2f0c60e96292362ec707ea245c8a5d3cbdff02f5afaa6f1c0'
UPSTREAM='https://cloud-images.ubuntu.com/releases/resolute/release-20261212/'
BRANCH='refs/heads/codex/gfctl-scheduler-successor-kvm-lab'
HERE=Path(__file__).absolute().parent
def need(x,key):
    if not x:raise RuntimeError(key)
def sha(b):return hashlib.sha256(b).hexdigest()
def digest(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def run(*a,timeout=60,stdin=None):return subprocess.run([str(x) for x in a],input=stdin,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=timeout,check=True)
def get(url,p,lim):
    with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'GF3-ephemeral-Ubuntu-LAB/1'}),timeout=100) as s,p.open('xb') as f:
        need(s.geturl()==url,'historical-image-redirected')
        total=0
        while raw:=s.read(1<<20):
            total+=len(raw);need(total<=lim,'oversized-image');f.write(raw)
    need(total>0,'empty-image')
def image(d):
    # Identical earlier e9673714f685f33d0729e2d9a32725a56c428a5a image pin and official signature, not latest mutable release.
    for n in ('SHA256SUMS','SHA256SUMS.gpg'):get(UPSTREAM+n,d/n,1<<20)
    g=run('gpgv','--keyring','/usr/share/keyrings/ubuntu-cloudimage-keyring.gpg','--status-fd','1',d/'SHA256SUMS.gpg',d/'SHA256SUMS')
    need(b'[GNUPG:] VALIDSIG D2EB44626FDDC30B513D5BB71A5D6C4C7DB87C81 ' in g.stdout,'cloud-image-signer-differs')
    lines=(d/'SHA256SUMS').read_text().splitlines();need([l for l in lines if l.endswith(' *'+IMAGE)]==[IMG_SHA+' *'+IMAGE],'signed-historical-image-pin-differs')
    get(UPSTREAM+IMAGE,d/IMAGE,1250<<20);need(digest(d/IMAGE)==IMG_SHA,'historical-image-differs')
def git(repo,rev,path):return run('/usr/bin/git','-C',repo,'show',rev+':'+path).stdout
def receive(f):
    b=f.readline(65537);need(0<len(b)<=65536 and b.endswith(b'\n'),'missing-bounded-guest-message')
    d=json.loads(b);need(type(d) is dict,'nonobject-guest-receipt');return d
def verified_source(repo,tool):
    # The public runner receives one audited product file only. Native Git verifies its
    # actual immutable TOOL commit and tree path instead of trusting a pasted file checksum.
    # No production snapshot, host evidence, keys, or the remainder of the local test checkout.
    src=(HERE/'source-proof.json').read_bytes();need(len(src)<180_000,'bounded-path-proof')
    box=json.loads(src);need(set(box)=={'kind','objects'} and box['kind']=='exact-tool-file-only/1','wrong-source-envelope')
    items=box['objects'];need([i.get('type') for i in items]==['commit','commit','tree','tree','tree','blob'] and
        all(set(i)=={'type','raw','oid'} and re.fullmatch('[a-f0-9]{40}',i['oid']) for i in items),'wrong-Git-proof-parts')
    with tempfile.TemporaryDirectory() as tmp:
        run('/usr/bin/git','-c','init.defaultBranch=main','init','--bare','--template=',tmp)
        def local(*args,body=None):
            return run('/usr/bin/git','--no-replace-objects','--git-dir',tmp,'-c','protocol.allow=never',*args,stdin=body).stdout
        for i in items:
            raw=base64.b64decode(i['raw'],validate=True)
            actual=local('hash-object','-t',i['type'],'-w','--stdin',body=raw).decode().strip()
            need(actual==i['oid'],'unverified-Git-object')
        need(items[1]['oid']==tool and local('cat-file','commit',tool).splitlines()[1]==b'parent '+items[0]['oid'].encode() and
             local('cat-file','commit',items[0]['oid']).splitlines()[1]==b'parent '+C83.encode(),'different-reviewed-parent-chain')
        payload=local('cat-file','blob',tool+':'+CONTROL)
        need(payload==base64.b64decode(items[-1]['raw']) and sha(payload)=='43681e0fdd6c62a0e1c0b3ba96c6f853db00dbe11127a7b958c42fe275f033e1',
             'unverified-selected-product-path')
        need(run('/usr/bin/git','-C',repo,'rev-parse','--verify',C83+'^{commit}').stdout.decode().strip()==C83,'unknown-public-predecessor')
        return payload
def main():
    need(os.environ.get('GITHUB_ACTIONS')=='true' and os.environ.get('RUNNER_ENVIRONMENT')=='github-hosted' and
        os.environ.get('GITHUB_REF')==BRANCH and os.environ.get('GITHUB_REPOSITORY')=='OlehProtsun/GF3' and os.geteuid()!=0 and
        not Path('/opt/gf').exists() and stat.S_ISCHR(Path('/dev/kvm').stat().st_mode),'wrong-disposable-runner')
    repo=Path.cwd();tool=os.environ.get('TOOL_SOURCE','')
    need(re.fullmatch('[a-f0-9]{40}',tool),'unknown-exact-final-source')
    old,new=git(repo,C83,CONTROL),verified_source(repo,tool)
    need(sha(old)=='7746d47b99165e766d23a7d841c9bf7fc3062b7cdf49349998fa302efb6d6126' and b'SUCCESSOR_KIND' in new,'predecessor-or-successor-not-exact')
    temp=Path(os.environ['RUNNER_TEMP']).resolve();d=temp/'gfctl-scheduler-kvm-private';d.mkdir(mode=0o700)
    out=temp/'gfctl-scheduler-kvm-receipts';out.mkdir(mode=0o700)
    need(shutil.disk_usage(d).free>=5<<30,'insufficient-free-runner-disk')
    image(d);run('ssh-keygen','-q','-t','ed25519','-N','','-f',d/'site')
    pub=b' '.join((d/'site.pub').read_bytes().split()[:2])+b'\n';instance=str(uuid.uuid4())
    path='/var/lib/gfctl-scheduler-kvm-lab/'
    def config_file(name,body):
        return {'path':path+name,'permissions':'0400','owner':'root:root','encoding':'b64','content':base64.b64encode(body).decode()}
    cfg={'hostname':'gfctl-scheduler-lab.invalid','preserve_hostname':False,'disable_root':True,'ssh_pwauth':False,
        'package_update':False,'package_upgrade':False,'ssh':{'emit_keys_to_console':False},'no_ssh_fingerprints':True,
        'write_files':[{'path':'/etc/gfctl-scheduler-kvm-disposable','permissions':'0444','content':instance+'\n'},
         {'path':'/etc/gfctl-disposable.json','permissions':'0444','content':json.dumps({'scope':'isolated-scheduler-native-boot-only'})},
         config_file('guest.py',(HERE/'guest.py').read_bytes()),config_file('v3.py',old),config_file('v4.py',new),config_file('site.pub',pub)],
        'runcmd':[['/usr/bin/python3','-ISB',path+'guest.py','setup']]}
    (d/'userdata').write_text('#cloud-config\n'+json.dumps(cfg)+'\n');(d/'metadata').write_text(json.dumps({'instance-id':instance,'local-hostname':'gfctl-scheduler-lab'}))
    (d/'network').write_text('version: 2\nethernets: {}\n')
    run('cloud-localds','--network-config',d/'network',d/'seed.iso',d/'userdata',d/'metadata')
    run('qemu-img','create','-f','qcow2','-F','qcow2','-b',d/IMAGE,d/'os.qcow2','8G')
    # No guest NIC, shared filesystem, external management address, guest agent or production credential.
    # Retain exactly one regular UART for kernel proof, separate virtio audit channel (not a kernel console).
    qmp=d/'qmp';wire=d/'wire'
    argv=['qemu-system-x86_64','-name','gfctl-scheduler-lab','-uuid',instance,'-machine','q35,accel=kvm,smbios-entry-point-type=64','-cpu','host',
         '-m','3072','-smp','2','-display','none','-nodefaults','-no-user-config','-monitor','none','-device','VGA','-serial','file:'+str(d/'serial-private.log'),
         '-nic','none','-drive','if=virtio,format=qcow2,file='+str(d/'os.qcow2'),
         '-device','virtio-scsi-pci,id=scsi0','-drive','if=none,id=seed,media=cdrom,format=raw,readonly=on,file='+str(d/'seed.iso'),'-device','scsi-cd,id=seed-cd,drive=seed,bus=scsi0.0',
         '-qmp','unix:'+str(qmp)+',server=on,wait=off','-device','virtio-serial-pci',
         '-chardev','socket,id=audit,path='+str(wire)+',server=on,wait=on','-device','virtserialport,chardev=audit,name=org.gfctl.scheduler.audit']
    started=time.monotonic()
    with (d/'qemu-private.log').open('wb') as log:
        proc=subprocess.Popen(argv,stdin=subprocess.DEVNULL,stdout=log,stderr=log)
        try:
            def connect(path):
                end=time.monotonic()+15
                while time.monotonic()<end:
                    s=socket.socket(socket.AF_UNIX)
                    try:s.connect(str(path));s.settimeout(340);return s
                    except OSError:s.close();time.sleep(.3)
                raise RuntimeError('private-QEMU-socket-not-ready')
            with connect(wire) as channel,connect(qmp) as manager,channel.makefile('rwb',buffering=0) as f,manager.makefile('rwb',buffering=0) as mp:
                need('QMP' in receive(mp),'unexpected-hypervisor')
                def qmpcall(method,ident):
                    mp.write((json.dumps({'execute':method,'id':ident})+'\n').encode())
                    for _ in range(25):
                        row=receive(mp)
                        if row.get('id')==ident:
                            need('return' in row,'QMP-refused');return row['return']
                    raise RuntimeError('QMP-receipt-window')
                qmpcall('qmp_capabilities',1)
                k=qmpcall('query-kvm',2);need(k['enabled'] is k['present'] is True and qmpcall('query-uuid',3)['UUID']==instance,'not-real-private-KVM')
                saved=[];proofs=[];stages=['normal-before','cold-signed','normal-signed','complete']
                purposes=['gfctl-lab-v3-cold-profile','gfctl-lab-v4-normal-successor-profile']
                for _ in range(6):
                    row=receive(f);event=row.get('event')
                    if event=='refused':raise RuntimeError('guest-refused-phase-'+str(row.get('phase','?'))+'-line-'+str(row.get('line','?')))
                    if event=='challenge':
                        purpose=row.get('purpose');need(purposes and purpose==purposes.pop(0),'unexpected-guest-signing-purpose')
                        body=base64.b64decode(row['body'],validate=True);doc=json.loads(body)
                        kind=('LAB_ONLY_HISTORICAL_COLD_PROFILE/1' if not proofs else 'LAB_ONLY_SUCCESSOR_PROFILE/1')
                        need(doc['kind']==kind and len(body)<2048,'refuse-non-LAB-signature')
                        sig=run('ssh-keygen','-Y','sign','-f',d/'site','-n',purpose,stdin=body).stdout
                        proofs.append(sha(body));f.write((json.dumps({'signature':base64.b64encode(sig).decode()})+'\n').encode());continue
                    need(stages and event==stages.pop(0) and all(re.fullmatch('[a-f0-9]{64}',row.get(k,'')) for k in ('domain3','domain4')) and
                         row.get('boot') not in {p['boot'] for p in saved},'wrong-reboot-stage-or-replayed-boot')
                    saved.append(row)
                    (out/(event+'.json')).write_text(json.dumps(row,sort_keys=True)+'\n')
                need(not purposes and not stages and len(saved)==4 and len(proofs)==2 and len({p['domain4'] for p in saved})==1 and
                    saved[1]['domain3']!=saved[2]['domain3']==saved[3]['domain3'] and
                    saved[3]['result']=='KVM_STOCK_SCHEDULER_AND_SYNTHETIC_DATA_ONLY' and saved[3]['production_authorized'] is False,
                    'incomplete-native-boot-check')
                (out/'terminal.json').write_text(json.dumps({'tool_source':tool,'control_sha256':sha(new),'predecessor':C83,'ubuntu_cloud_sha256':IMG_SHA,
                    'actual_private_kvm':True,'kernel_reboots_observed':3,'historical_and_successor_profile_signatures':2,
                    'elapsed_seconds':round(time.monotonic()-started,1),'production_authorized':False,'actual_production_native_qualification':False,
                    'real_gf3_workload':False,'real_certbot_renewal':False,'synthetic_sqlite_and_readonly_mount_preserved':True},sort_keys=True)+'\n')
        finally:
            proc.terminate()
            try:proc.wait(20)
            except subprocess.TimeoutExpired:proc.kill();proc.wait(5)
if __name__=='__main__':
    if sys.argv[1:]==['verify-source']:
        need(sha(verified_source(Path.cwd(),os.environ['TOOL_SOURCE']))=='43681e0fdd6c62a0e1c0b3ba96c6f853db00dbe11127a7b958c42fe275f033e1','wrong-source')
        print('EXACT_REVIEWED_TOOL_PATH_VERIFIED')
    else:
        need(len(sys.argv)==1,'no-configuration-arguments');main()
