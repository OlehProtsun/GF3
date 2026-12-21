"""Import an already verified LAB OCI by its original immutable reference into one empty guest daemon.
No public registry, image builder, docker tag or production mode.
"""
import contextlib,hashlib,importlib.util,json,os,re,ssl,subprocess,sys,tarfile,tempfile
from pathlib import Path
M=Path('/run/gf3-evening-media')
# These independently provisioned pins originate from the separate source-signing job.
expected=json.loads(Path('/etc/gf3-expected-stock.json').read_bytes())
P,C,APP,A=[expected[k] for k in ('platform_digest','config_digest','product_sha','archive_sha256')]
def need(cv,m):
    if not cv:raise RuntimeError(m)
def sha(f):
    with f.open('rb') as s:return hashlib.file_digest(s,'sha256').hexdigest()
def get(*av,seconds=60):
    return subprocess.run(list(map(str,av)),stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=True,timeout=seconds).stdout
identity=sys.argv[1]
need(os.geteuid()==0 and re.fullmatch('[a-f0-9-]{36}',identity) and Path('/etc/gf3-qemu-attached').read_text().strip()==identity==Path('/sys/class/dmi/id/product_uuid').read_text().strip().lower(),'wrong witnessed synthetic guest')
need(M.is_mount() and all(not get('ip',af,'route','show','default').strip() for af in ('-4','-6')) and not Path('/opt/gf').exists(),'missing sealed media or routed/foreign machine')
docker=['/usr/bin/docker','--host','unix:///run/docker.sock']
need(not get(*docker,'ps','--all','--quiet').strip() and not get(*docker,'image','ls','--all','--quiet').strip(),'requires a truly empty independent daemon')
ring=Path('/etc/gf3-independent-source.gpg')
need(sha(ring)==Path('/etc/gf3-independent-source.sha256').read_text().strip()==expected['source_ring_sha256'],'wrong out-of-band source issuer')
status=get('/usr/bin/gpgv','--keyring',ring,'--status-fd','1',M/'offhost-oci.json.sig',M/'offhost-oci.json').decode()
sign=[x.split() for x in status.splitlines() if x.startswith('[GNUPG:] VALIDSIG ')]
need(len(sign)==1 and expected['source_signer'] in (sign[0][2],sign[0][-1]),'independent source signature or signer differs')
m=json.loads((M/'offhost-oci.json').read_bytes());archive=M/'application.oci.tar'
need(m==expected and m['format']=='gfctl-verified-export-subject/1' and m['scope']=='disposable-lab-only' and m['release_eligible'] is False
     and sha(archive)==A and sha(M/'producer.json')==m['producer_bytes_sha256'],'source provenance changed')
with tarfile.open(archive,'r:') as t:
    def obj(d):
        ent=t.getmember('blobs/sha256/'+d[7:]);need(ent.isfile() and ent.size<4<<20,'bad member')
        data=t.extractfile(ent).read();need(hashlib.sha256(data).hexdigest()==d[7:],'wrong OCI metadata');return json.loads(data)
    man=obj(P);cfg=obj(C)
need(man['config']['digest']==C and cfg['config']['Labels']['org.opencontainers.image.revision']==APP and len(man['layers'])==len(cfg['rootfs']['diff_ids'])==m['layers']>0,'incorrect source tree or platform')
spec=importlib.util.spec_from_file_location('offline_distribution',M/'distribution.py');dist=importlib.util.module_from_spec(spec);spec.loader.exec_module(dist)
ref='localhost:5000/gfctl-disposable@'+P
env={**os.environ,'PATH':'/usr/sbin:/usr/bin:/sbin:/bin','LC_ALL':'C','DOCKER_CONFIG':'/nonexistent'}
def invoke(*a,timeout=60):
    return subprocess.run(list(map(str,a)),stdin=subprocess.DEVNULL,timeout=timeout,stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=False,env=env)
def available():return invoke(*docker,'image','inspect','--format','{{.Id}}',ref).returncode==0
need(not available(),'unexpected prior digest lookup')
driver=json.loads(get(*docker,'info','--format','{{json .DriverStatus}}') or b'null')
snapshotter=any(isinstance(x,list) and x==['driver-type','io.containerd.snapshotter.v1'] for x in (driver or []))
load_ran=False;served=set();transport='native-deb-engine-load-exact-OCI'
if snapshotter:
    z=invoke(*docker,'load','--input',archive,timeout=360);need(z.returncode==0,'native snapshotter rejected authenticated OCI load');load_ran=True
if not available():
    # The distro daemon can use classic storage. Serve the same manifest/config/layers on TLS ONLY;
    # import never patches a local image tag or uses a remote public registry.
    trust=Path('/etc/docker/certs.d/localhost:5000');need(not trust.exists() and not trust.is_symlink(),'unexpected registry trust material')
    trust.parent.mkdir(mode=0o755,exist_ok=True);trust.mkdir(mode=0o700)
    try:
        with tempfile.TemporaryDirectory(prefix='gf3-r4-registry-',dir='/root') as tmp:
            t=Path(tmp);ca=trust/'ca.crt'
            get('/usr/bin/openssl','req','-x509','-newkey','rsa:2048','-sha256','-nodes','-days','1','-subj','/CN=GF3 signed OCI loopback lab issuer','-keyout',t/'ca.key','-out',ca,'-addext','basicConstraints=critical,CA:TRUE,pathlen:0','-addext','keyUsage=critical,keyCertSign,cRLSign','-addext','subjectKeyIdentifier=hash')
            get('/usr/bin/openssl','req','-new','-newkey','rsa:2048','-nodes','-keyout',t/'tls.key','-out',t/'tls.csr','-subj','/CN=localhost')
            (t/'ext').write_text('basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\nsubjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid,issuer\nextendedKeyUsage=serverAuth\nsubjectAltName=DNS:localhost,IP:127.0.0.1\n')
            get('/usr/bin/openssl','x509','-req','-in',t/'tls.csr','-CA',ca,'-CAkey',t/'ca.key','-CAcreateserial','-CAserial',t/'ca.srl','-days','1','-sha256','-out',t/'tls.crt','-extfile',t/'ext')
            get('/usr/bin/openssl','verify','-x509_strict','-purpose','sslserver','-verify_hostname','localhost','-CAfile',ca,t/'tls.crt')
            ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);ctx.minimum_version=ssl.TLSVersion.TLSv1_2;ctx.load_cert_chain(str(t/'tls.crt'),str(t/'tls.key'))
            with dist.exact_pull_source(archive,P,man,tls=ctx) as requested:
                z=invoke(*docker,'pull','--platform','linux/amd64',ref,timeout=360)
                if z.returncode:
                    e=z.stderr.decode(errors='replace').lower()
                    allowed=('certificate','connect: connection refused','manifest unknown','timeout','network is unreachable','no such host','http: server gave http response','no space','not found','unexpected status','connection reset','digest','client sent an http request','failed to do request','permission denied','not supported')
                    info=','.join(x for x in allowed if x in e)
                    raise RuntimeError('immutable TLS loopback pull failed rc='+str(z.returncode)+' store='+str(snapshotter)+' configured-blobs-seen='+str(len(requested))+' flags='+info)
                served=requested.copy()
                if not load_ran:need(served=={P,C,*[z['digest'] for z in man['layers']]},'not all signed OCI content requested')
                transport='native-engine-TLS-loopback-exact-signed-OCI'
    finally:
        if (trust/'ca.crt').is_file():(trust/'ca.crt').unlink()
        trust.rmdir()
need(available(),'no post-import immutable runtime lookup')
im=json.loads(get(*docker,'image','inspect',ref))[0]
need(im['Id'] in (P,C) and ref in im['RepoDigests'] and (im['Os'],im['Architecture'])==('linux','amd64') and im['RootFS']['Layers']==cfg['rootfs']['diff_ids'] and all(im['Config'][k]==cfg['config'][k] for k in ('Entrypoint','WorkingDir','User','Healthcheck','Labels')),'native image identity not preserved')
print(json.dumps(dict(format='gf3-private-digest-import/1',source_sha=APP,manifest=P,config=C,runtime_id=im['Id'],ordered_diffIDs=len(man["layers"]),empty_daemon_original=True,default_routes=0,private_only=True,transport=transport,served_descriptors=len(served),distro_snapshotter=snapshotter)))
