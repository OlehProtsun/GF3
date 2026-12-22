"""One fresh GitHub-hosted QEMU instance. Nothing in this module accepts a production host."""
import argparse, base64, concurrent.futures, contextlib, datetime, hashlib, io, json, os, re, secrets, shutil, socket, subprocess, sys, tarfile, threading, time, urllib.parse, urllib.request, uuid
from pathlib import Path
from contextlib import closing
H=Path(__file__).resolve().parent
R=H.parents[3]
PIN="741e1ab25fcb95f06aecb29d56c28fadb4e78a5f8fede058c52daa9f5e03cff5"
IMG_SHA="3deac6366b7ab3a2f0c60e96292362ec707ea245c8a5d3cbdff02f5afaa6f1c0"
UPSTREAM="https://cloud-images.ubuntu.com/releases/resolute/release-20261212/"
def require(x,s):
    if not x: raise RuntimeError(s)
def digest(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def run(a,seconds=180,capture=False,stdin=None,check=True):
    return subprocess.run(list(map(str,a)),stdin=subprocess.DEVNULL if stdin is None else None,input=stdin,stdout=subprocess.PIPE if capture else None,stderr=subprocess.PIPE if capture else None,timeout=seconds,check=check)
def safe_get(url,out,lim):
    with urllib.request.urlopen(urllib.request.Request(url,headers={"User-Agent":"GF3-ephemeral-Ubuntu-LAB/1"}),timeout=120) as a, out.open('xb') as f:
        require(a.geturl()==url,'official download redirected')
        n=0
        while b:=a.read(1<<20):
            n+=len(b);require(n<=lim,'input too large');f.write(b)
    require(n>0,'empty official download')
def jobroot():
    require(os.environ.get("GITHUB_REPOSITORY")=="OlehProtsun/GF3" and os.environ.get("GITHUB_REF")=="refs/heads/codex/gf3-r4-lab-native-8d0bb09-1222" and os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted" and os.geteuid()!=0,'isolated owner workflow and nonroot runner required')
    d=Path(os.environ["RUNNER_TEMP"])/"gf3-r4-kvm"
    require(d.parent==Path("/home/runner/work/_temp") and not Path("/opt/gf").exists(),'unexpected host layout')
    return d
def inputs(d):
    require(shutil.disk_usage(d).free>8500<<20,'less than 8.5 GiB free before preparing nested runner')
    host=Path("/usr/share/keyrings/ubuntu-cloudimage-keyring.gpg")
    require(host.is_file(),'Ubuntu package cloud-image keyring missing')
    for s in ("SHA256SUMS","SHA256SUMS.gpg"):safe_get(UPSTREAM+s,d/s,1<<20)
    g=run(["gpgv","--keyring",host,"--status-fd","1",d/"SHA256SUMS.gpg",d/"SHA256SUMS"],capture=True)
    require("[GNUPG:] VALIDSIG D2EB44626FDDC30B513D5BB71A5D6C4C7DB87C81 " in g.stdout.decode(),'Canonical cloud image signature mismatch')
    fname="ubuntu-26.04-server-cloudimg-amd64.img"
    require([l for l in (d/"SHA256SUMS").read_text().splitlines() if l.endswith(" *"+fname)]==[IMG_SHA+" *"+fname],'signed Canonical image revision changed')
    safe_get(UPSTREAM+fname,d/fname,1250<<20);require(digest(d/fname)==IMG_SHA,'Canonical image bytes mismatch')
    meta=json.loads((H/"verified-packages.json").read_bytes()); rows=meta["packages"]
    require(len(rows)==29 and meta["sha256_plan"]==PIN and hashlib.sha256(json.dumps([{k:v for k,v in x.items() if k!='file'} for x in rows],separators=(',',':'),sort_keys=True).encode()).hexdigest()==PIN,'original authenticated Ubuntu plan mismatch')
    pkg=d/"debs";pkg.mkdir()
    def get(row):
        path=row["path"]
        require(row["arch"] in ("amd64","all") and re.fullmatch(r'pool/[a-zA-Z0-9/%._:+~-]+[.]deb',path) and '..' not in path and re.fullmatch(r'[a-zA-Z0-9%._:+~-]+[.]deb',row['file']),'bad package path')
        out=pkg/row['file'];safe_get("https://archive.ubuntu.com/ubuntu/"+urllib.parse.quote(path,safe="/+~._-"),out,row['bytes'])
        require(out.stat().st_size==row['bytes'] and digest(out)==row['sha256'],'Ubuntu pool hash mismatch')
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:list(pool.map(get,rows))
    with tarfile.open(d/'ubuntu-debs.tar','x:') as t:
        for x in rows:t.add(pkg/x['file'],arcname=x['file'],recursive=False)
        t.add(H/"verified-packages.json",arcname="verified-packages.json",recursive=False)
    print("Canonical QEMU base authenticated, same exact 29-pkg native Ubuntu inputs rehashed",flush=True)
def console(sock,cmd,params=None):
    with socket.socket(socket.AF_UNIX) as s:
        s.settimeout(8);s.connect(str(sock));f=s.makefile('rwb',buffering=0);json.loads(f.readline());f.write(b'{"execute":"qmp_capabilities","id":1}\n')
        while json.loads(f.readline()).get("id")!=1:pass
        f.write((json.dumps({"execute":cmd,"arguments":params or {},"id":2})+'\n').encode())
        while True:
            z=json.loads(f.readline())
            if z.get("id")==2:
                require("return" in z,"QMP command failed");return z['return']
def start(d,mode):
    require(mode in ('base','v1','installed-a'),'unexpected native scenario')
    v1=Path(os.environ['RUNNER_TEMP'])/'gf3-r4-v1-work'
    second=v1/'v1-fixture.iso'
    slots={}
    if mode=='v1':
        receipt=(v1/'v1-control/iso.sha256').read_text().strip()
        require(second.is_file() and not second.is_symlink() and digest(second)==receipt,'wrong sealed second v1 input')
        slots['v1']=second
    expected_extra={}

    def protected(p,body):p.write_text(body);p.chmod(0o600)
    key=d/'id_ssh'; hk=d/'host_ssh'
    for k in (key,hk):run(['ssh-keygen','-q','-t','ed25519','-N','','-f',k])
    hkpublic=hk.with_suffix('.pub').read_text().strip().split(); hostkey=' '.join(hkpublic[:2])
    nonce=secrets.token_hex(4); name='gf3ev-adoption-'+nonce; uid=str(uuid.uuid4())
    mac='52:54:00:'+':'.join(secrets.token_hex(1) for _ in range(3)); port=54911
    with socket.socket() as test:test.bind(('127.0.0.1',port))
    protected(d/'known_hosts',f'[127.0.0.1]:{port} {hostkey}\n')
    cfg={"hostname":name,"preserve_hostname":False,"prefer_fqdn_over_hostname":False,"fqdn":name+".invalid","manage_etc_hosts":True,"disable_root":True,"ssh_pwauth":False,"ssh_keys":{"ed25519_private":hk.read_text(),"ed25519_public":hostkey},"package_update":False,"package_upgrade":False,"ssh_quiet_keygen":True,"ssh":{"emit_keys_to_console":False},"no_ssh_fingerprints":True,
         "users":[{"name":"gfctl-lab","shell":"/bin/bash","lock_passwd":True,"sudo":"ALL=(ALL) NOPASSWD:ALL","ssh_authorized_keys":[key.with_suffix('.pub').read_text().strip()]}],
         "write_files":[{"path":"/etc/gf3-qemu-attached","owner":"root:root","permissions":"0444","content":uid+"\n"}]}
    protected(d/'user-data','#cloud-config\n'+json.dumps(cfg)+'\n');protected(d/'meta',json.dumps({'instance-id':uid,'local-hostname':name}))
    net={"version":2,"ethernets":{"lab0":{"match":{"macaddress":mac},"optional":True,"dhcp4":False,"dhcp6":False,"accept-ra":False,"link-local":[],"addresses":["192.0.2.15/24"]}}}
    protected(d/'net',json.dumps(net))
    run(["cloud-localds","--network-config",d/'net',d/'seed.iso',d/'user-data',d/'meta'])
    parent=d/'ubuntu-26.04-server-cloudimg-amd64.img';disk=d/'os.qcow2'
    run(['qemu-img','create','-f','qcow2','-F','qcow2','-b',parent,disk,'24G' if os.environ.get('GF3_FIVE_RELEASES')=='1' else '12G'])
    # Digital input set contains test-only data and no workstation secret. Private per-run synthetic credentials never leave this job.
    i=d/'cd';i.mkdir()
    before=Path(os.environ['RUNNER_TEMP'])/'gf3-r3-hosted-input'
    for n in ('seed','distribution.py','manager-name','manager-password','fixture.json','offhost-oci.json','offhost-oci.json.sig','producer.json','issuer.gpg','installed-oci-manifest.json','installed-oci-config.json','application.oci.tar'):
        src=before/n
        if src.is_dir():shutil.copytree(src,i/n)
        else:os.link(src,i/n)
    shutil.copyfile(H/'guest_install_debs.py',i/'guest_install_debs.py');os.link(d/'ubuntu-debs.tar',i/'ubuntu-debs.tar')
    run(['genisoimage','-quiet','-R','-J','-uid','0','-gid','0','-file-mode','0400','-dir-mode','0555','-V','GF3TEST','-o',d/'input.iso',i])
    # Persistent OS and two read-only CDs, no shared directory, no graphics, no tap or bridge into the facility network.
    q=d/'qmp'; cmd=['qemu-system-x86_64','-name',name,'-machine','q35,accel=kvm,smbios-entry-point-type=64','-cpu','host','-uuid',uid,'-smp','2','-m','4096',
        '-display','none','-nodefaults','-no-user-config','-monitor','none','-serial','file:'+str(d/'guest.serial'),'-qmp','unix:'+str(q)+',server=on,wait=off',
        '-drive','file='+str(disk)+',if=virtio,format=qcow2','-device','virtio-scsi-pci,id=scsi0']
    for id_,p in [('seed',d/'seed.iso'),('media',d/'input.iso'),*slots.items()]:
        cmd+=['-drive',f'file={p},if=none,id={id_},format=raw,media=cdrom,readonly=on','-device',f'scsi-cd,drive={id_},bus=scsi0.0']
    if mode=='installed-a':
        cmd+=['-drive','if=none,id=ctrl,media=cdrom,readonly=on','-device','scsi-cd,id=ctrl-cd,drive=ctrl,bus=scsi0.0']
    netdev=f'user,id=g0,restrict=on,ipv6=off,net=192.0.2.0/24,host=192.0.2.2,dhcpstart=192.0.2.15,hostfwd=tcp:127.0.0.1:{port}-192.0.2.15:22'
    cmd+=['-netdev',netdev,'-device','virtio-net-pci,netdev=g0,mac='+mac,'-sandbox','on,obsolete=deny,elevateprivileges=deny,spawn=deny,resourcecontrol=deny']
    def ssh(command,limit=15,check=True,stdin=None):
        return run(['ssh','-F','/dev/null','-p',port,'-i',key,'-oBatchMode=yes','-oStrictHostKeyChecking=yes','-oIdentitiesOnly=yes','-oIdentityAgent=none','-oHostKeyAlgorithms=ssh-ed25519','-oGlobalKnownHostsFile=/dev/null','-oUserKnownHostsFile='+str(d/'known_hosts'),'-oConnectTimeout=3','-oClearAllForwardings=yes','gfctl-lab@127.0.0.1',command],seconds=limit,capture=True,check=check,stdin=stdin)
    def waitssh(old=None):
        for i_ in range(120):
            require(vm.poll() is None,'QEMU exited early')
            z=ssh('cat /proc/sys/kernel/random/boot_id',check=False)
            if z.returncode==0:
                v=z.stdout.decode().strip()
                if re.fullmatch('[a-z0-9-]{36}',v) and v!=old:
                    x=ssh('sudo cloud-init status --wait',limit=130,check=False)
                    require(x.returncode in (0,2),'Cloud-init did not finish')
                    return v
            time.sleep(2)
        raise TimeoutError('No pinned SSH response')
    def fields():
        # Record typed kernel observations for specific refusal diagnosis, not arbitrary logs or credentials.
        script="sudo -n python3 -IB -c "+__import__('shlex').quote("""import json,subprocess,pathlib,socket
def get(*a):return subprocess.run(a,capture_output=True,check=False,text=True).stdout.strip()
p=pathlib.Path
print(json.dumps(dict(host=socket.gethostname(),console=p('/etc/gf3-qemu-attached').read_text().strip(),dmi=p('/sys/class/dmi/id/product_uuid').read_text().strip().lower(),os=__import__('platform').freedesktop_os_release().get('VERSION_ID'),machine=p('/etc/machine-id').read_text().strip(),net=get('ip','-j','addr','show'),default4=get('ip','-4','route','show','default'),default6=get('ip','-6','route','show','default'),shared=get('findmnt','-rn','-t','9p,virtiofs,vboxsf,cifs,nfs,nfs4','-o','TARGET'),virt=get('systemd-detect-virt','--vm'))))""")
        obs=json.loads(ssh(script).stdout)
        actual={x['ifname']: [(y.get('local'),y.get('prefixlen')) for y in x.get('addr_info',[]) if y.get('family')=='inet'] for x in json.loads(obs['net'])}
        checks={'hostname':obs['host']==name,'console_uuid':obs['console']==uid,'dmi_uuid':obs['dmi']==uid,'Ubuntu26':obs['os']=='26.04','machine_id':bool(re.fullmatch('[a-f0-9]{32}',obs['machine'])),'IPv4_default_absent':not obs['default4'],'IPv6_default_absent':not obs['default6'],'no_shared_fs':not obs['shared'],'pinned_private_nic':len([x for x in json.loads(obs['net']) if x.get('address','').lower()==mac and actual[x['ifname']]==[('192.0.2.15',24)]])==1,'KVM':obs['virt']=='kvm'}
        if not all(checks.values()):
            print('External enrollment mismatch',checks,'firmware_expected',uid,'firmware_read_back',obs['dmi'],'actual_net',actual,'observed_link_addresses',[(x.get('ifname'),x.get('address')) for x in json.loads(obs['net'])],'kernel_hypervisor',obs['virt'],'actual_distro',obs['os'],'hostname',obs['host'],flush=True)
            raise RuntimeError('guest console/identity/dedicated interface not qualified')
        return obs['machine']
    def proof(boot):
        k=console(q,'query-kvm');require(k.get('enabled') and k.get('present'),'no real hardware acceleration')
        disks=console(q,'query-block');files={x['inserted']['file']:x['inserted']['ro'] for x in disks if 'inserted' in x}
        require(files=={str(disk):False,str(d/'seed.iso'):True,str(d/'input.iso'):True,**{str(v):True for v in slots.values()},**expected_extra},'unexpected hypervisor block device')
        n=console(q,'human-monitor-command',{'command-line':'info network'});require('g0' in n and 'type=user' in n and n.count('type=nic')==1,'unknown QEMU net inventory')
        return {"kind":"gf3-ephemeral-qemu/1","vm_uuid":uid,"machine_id":fields(),"host_key":hostkey,"port":port,"serial_console":True,"shared_mounts":0,"egress_denied":True,"guest_address":"192.0.2.15","qmp_path":str(q),"host_netdev":netdev,"disks":files,"boot_id":boot,"accel":"KVM","firmware_console_independent":True}
    with (d/'qemu.log').open('wb') as log:
        vm=subprocess.Popen(cmd,stdin=subprocess.DEVNULL,stdout=log,stderr=log)
        try:
            b1=waitssh();pr=proof(b1);(d/'host-proof.json').write_text(json.dumps(pr))
            shell=f"sudo bash -ec 'test ! -e /opt/gf; install -m 0755 -d /run/gf3-evening-media; mount -t iso9660 -o ro,nosuid,nodev,noexec /dev/disk/by-label/GF3TEST /run/gf3-evening-media; GF3_TEST_NONCE={nonce} python3 -IB /run/gf3-evening-media/guest_install_debs.py /run/gf3-evening-media/ubuntu-debs.tar --start-lab-docker'"
            a=ssh(shell,600,False)
            if a.returncode:print((a.stdout+a.stderr).decode(errors='replace')[-1600:],flush=True);raise RuntimeError('guest refused pinned package prep')
            print(a.stdout.decode(errors='replace')[-1000:],flush=True)
            persist=ssh("sudo -n /usr/bin/python3 -IB -c "+__import__('shlex').quote(r'''from pathlib import Path
p=Path('/etc/fstab');assert 'GF3TEST' not in p.read_text()
with p.open('a') as f:f.write('\nLABEL=GF3TEST /run/gf3-evening-media iso9660 ro,nosuid,nodev,noexec,nofail 0 0\n')
'''))

            if mode=='v1':
                extra="sudo -n /usr/bin/python3 -IB -"
                persist2=ssh(extra,stdin=b"""import pathlib,subprocess
p=pathlib.Path('/etc/fstab')
assert 'GF3_R4_V1' not in p.read_text()
dst=pathlib.Path('/run/gfctl-v1-fixture');dst.mkdir(mode=0o755)
line='LABEL=GF3_R4_V1 /run/gfctl-v1-fixture iso9660 ro,nosuid,nodev,nofail 0 0'
subprocess.run(['/usr/bin/mount','-t','iso9660','-o','ro,nosuid,nodev','/dev/disk/by-label/GF3_R4_V1',str(dst)],check=True)
with p.open('a') as f:f.write(line+'\\n')
""")
                script=R/'v1tools/tools/gfctl-install/lab/side_by_side.py'
                args=['--work',v1,'--host-proof',d/'host-proof.json','--port',str(port),'--user','gfctl-lab','--identity',key,'--known-hosts',d/'known_hosts']
                first=run([sys.executable,'-Bu',script,'--phase','before',*args],seconds=1400,check=False)
                # The stock first writer may already work even if later software placement failed.
                # Independently gated partial proof is useful; do not pretend the separate installer passed.
                sys.path.insert(0,str(H))
                from reboot_witness import cycle
                receipt=cycle(pr,key,d/'known_hosts',nonce,H/'guest_readback.py',lambda:ssh('sudo systemctl reboot',20,False))
                b2=waitssh(b1);pr2=proof(b2)
                require(b2==receipt['new_boot'] and pr2['machine_id']==pr['machine_id'],'wrong independent second boot')
                (d/'host-proof.json').write_text(json.dumps(pr2))
                (d/'gf3-reboot.json').write_text(json.dumps(receipt,sort_keys=True,indent=2)+'\n')
                print('GF3_RESULT isolated trusted HTTPS and stock Guard recovered after real guest OS reboot',receipt['stop_requested_to_first_verified_https_secs'],receipt['elapsed_to_guard_observed_secs'],flush=True)
                require(first.returncode==0,'stock GF3 reboot witnessed but preboot v2 operator placement did not finish')
                run([sys.executable,'-Bu',script,'--phase','after',*args],seconds=800)
                for n in ('before-reboot.json','after-reboot.json'):
                    shutil.copyfile(v1/'v1-control'/n,d/n)
                return
            if mode=='installed-a':
                # A is not the previously populated legacy server; only an unused system proxy is masked here.
                # This precedes enrollment, package apply and any writer. No postboot starts/fixes.
                ssh("sudo -n systemctl mask nginx.service && ! systemctl is-active --quiet nginx.service")
                five=os.environ.get('GF3_FIVE_RELEASES')=='1'
                root=R/'product';tools=root/'tools/gfctl/lab'
                qualified=tools/'kvm_installed_qualification.py'
                issuer=tools/'kvm_enrollment.py'
                rev=os.environ['GF3_NATIVE_TOOL_SOURCE']
                require(re.fullmatch('[a-f0-9]{40}',rev) and run(['git','-C',root,'rev-parse','HEAD'],capture=True).stdout.decode().strip()==rev and issuer.is_file() and qualified.is_file(),'wrong tested implementation checkout')
                state=Path(os.environ['RUNNER_TEMP'])/('gf3-r4-issuer-'+nonce)
                run(['/usr/bin/python3','-IB',issuer,'init','--state',state])
                ident=json.loads((state/'identity.json').read_bytes())
                require(re.fullmatch('[0-9a-f]{32}',ident['run']) and re.fullmatch('vol-[0-9a-f]{32}',ident['volume_id']),'bad generated role or volume')
                folder=Path(os.environ['RUNNER_TEMP'])/'gf3-r3-hosted-input'
                cmdline='sudo -n /usr/bin/python3 -IB - --vm-uuid '+uid+' --boot-id '+b1+' --run '+ident['run']+' --volume '+ident['volume_id']+' --fixture-sha256 '+digest(folder/'fixture.json')
                res=ssh(cmdline,120,False,stdin=(tools/'kvm_guest_volume.py').read_bytes())
                if res.returncode:
                    reason=res.stderr.decode(errors='replace').splitlines()[-1:]
                    raise RuntimeError('new volume refused: '+str(reason)[:180])
                f=json.loads(res.stdout)
                require(f['kind']=='gfctl-native-fresh-volume/1' and f['vm_uuid']==uid and f['boot_id']==b1 and f['run']==ident['run'],'new guest volume disagreed with enrolled identity')
                (d/'volume-facts.json').write_bytes(res.stdout)
                image=ssh('sudo -n /usr/bin/python3 -IB - '+uid,450,False,stdin=(H/'guest_stage_oci.py').read_bytes())
                if image.returncode:
                    reason=image.stderr.decode(errors='replace').splitlines()[-1:]
                    raise RuntimeError('native immutable Docker lookup not obtained: '+str(reason)[:180])
                obj=json.loads(image.stdout);require(obj['format']=='gf3-private-digest-import/1' and obj['default_routes']==0,'no native immutable source')
                (d/'private-image.json').write_text(json.dumps(obj,sort_keys=True)+'\n')
                print('Real isolated guest digest-qualified baseline image imported to a fresh native daemon',obj['runtime_id'],flush=True)
                run(['/usr/bin/python3','-IB',issuer,'assemble','--state',state,'--qmp-proof',d/'host-proof.json','--guest-facts',d/'volume-facts.json','--fixture',folder/'fixture.json','--oci',folder/'application.oci.tar',*(['--release-bundle',d.parent/'gf3-r4-release-input'/'native.zip'] if five else []),'--wheels',d.parent/'gf3-r4-pinned-wheels','--ansible','/usr/bin/ansible-playbook','--tool-sha',rev,'--release','3da3c9d10177e75ceeb9508dcecfe7fd06049492','--code-archive-sha256','3a52204b22c8255d751ef3aaa95ce4a96a032ea957354c90638494632974b283'],seconds=540)
                signed=state/'installed.iso'
                media=json.loads((state/'media-receipt.json').read_bytes())
                require(signed.is_file() and media['status']=='MEDIA_CHECKED' and media['iso_sha256']==digest(signed),'no exact assembled source')
                shutil.copyfile(state/'media-receipt.json',d/'media-receipt.json')
                console(q,'blockdev-change-medium',{'id':'ctrl-cd','filename':str(signed),'format':'raw','read-only-mode':'read-only'})
                expected_extra[str(signed)]=True
                updated=proof(b1);require(updated['machine_id']==pr['machine_id'] and updated['disks']=={**pr['disks'],str(signed):True},'unexpected change after hot inserting independent signed disc')
                staged=ssh('sudo -n /usr/bin/python3 -IB - '+uid+' '+b1+' '+media['manifest_sha256'],95,False,stdin=(H/'guest_attach_media.py').read_bytes())
                if staged.returncode:
                    last=staged.stderr.decode(errors='replace').splitlines()[-1:]
                    raise RuntimeError('kernel optical stage refused: '+str(last)[:180])
                positive=json.loads(staged.stdout)
                require(positive['status']=='PINNED_READ_ONLY_MEDIUM_STAGED' and positive['manifest_sha256']==media['manifest_sha256'] and not positive['persisted_in_fstab'],'wrong guest optical receipt')
                print('Kernel observed native read-only GF3CTL in the same authenticated VM',positive['optical_block'],flush=True)
                args=['--state',state,'--qmp-proof',d/'host-proof.json','--guest-facts',d/'volume-facts.json']
                stages=[('bootstrap-fresh-a','bootstrap-terminal.json')]
                if not five:stages.append(('watch-over-two-ssh','watch-terminal.json'))
                for stage,path in stages:
                    z=run(['/usr/bin/python3','-IB','-u',qualified,stage,*args],seconds=2040 if stage=='bootstrap-fresh-a' else 540,check=False)
                    if stage=='bootstrap-fresh-a':
                        free=ssh("df --output=avail -B1 / | tail -1",15,False).stdout.strip()
                        if free.isdigit():print('Remaining root bytes after importing authenticated stock slots and bootstrap attempt',int(free),flush=True)
                    if z.returncode:
                        # We do not rerun or release a durable claim. Independently observe only, then shut down this disposable VM.
                        import sqlite3
                        local=state/'inventory/host-requests.sqlite';locked={}
                        if local.is_file():
                            with contextlib.closing(sqlite3.connect(local.resolve().as_uri()+'?mode=ro',uri=True)) as db:
                                r=db.execute('SELECT digest,result IS NULL FROM operations WHERE id=?',('first-'+ident['run'],)).fetchone()
                                if r:locked={'plan_sha256':r[0],'terminal_missing':bool(r[1]),'active_hosts':[h[0] for h in db.execute('SELECT host FROM active_hosts WHERE id=?',('first-'+ident['run'],)) if h[0] in ('lab-a','lab-b')]}
                                if r and db.execute("SELECT COUNT(*) FROM sqlite_master WHERE name='attempt_diagnostics'").fetchone()[0]==1:
                                    detail=db.execute("SELECT detail FROM attempt_diagnostics WHERE id=? AND digest=?",('first-'+ident['run'],r[0])).fetchone()
                                    if detail and len(detail[0])<1024:
                                        sys.path.insert(0,str(root/'tools/gfctl'))
                                        from gfctl.core.install_attempt import validated
                                        safe=validated(json.loads(detail[0]))
                                        if safe:locked['attempt_diagnostic']=safe
                        rez=ssh('sudo -n /usr/bin/python3 -IB - '+uid+' '+b1+' '+ident['run'],80,False,stdin=(H/'guest_failed_install.py').read_bytes())
                        if rez.returncode==0:
                            summary=json.loads(rez.stdout);summary.update(stage=stage,requested_tool=rev,controller_claim=locked)
                            (d/'refused-passive-state.json').write_text(json.dumps(summary,indent=2,sort_keys=True)+'\n')
                            print('GF3_RESULT independently read refused install states; unmodified claim; not a successful installation',json.dumps({'paths':summary['paths_present'],'app':summary['app'],'actual_health':summary['native_probe'],'controller_claim':locked}),flush=True)
                        raise RuntimeError('stock '+stage+' refused; never replayed; review passive observations')
                    doc=json.loads((state/path).read_bytes())
                    require((stage=='bootstrap-fresh-a' and doc.get('status')=='installed' and doc.get('approved_plan_sha256') and doc.get('run_id')==ident['run']) or (stage=='watch-over-two-ssh' and doc.get('status')=='INSTALLED_SSH_DISCONNECT_PROVEN' and doc.get('run')==ident['run']),'terminal qualification absent')
                    shutil.copyfile(state/path,d/path)
                if five:
                    shutil.copyfile(state/'native-slots.json',d/'native-slots.json')
                    try:
                        run(['/usr/bin/python3','-IB','-u',tools/'kvm_release_exercise.py',*args],seconds=3300)
                    finally:
                        for part in ('tui-release-terminal.json','native-release-terminal.json'):
                            if (state/part).is_file():shutil.copyfile(state/part,d/part)
                        checkpoints=state/'native-release-checkpoints'
                        if checkpoints.is_dir():shutil.copytree(checkpoints,d/checkpoints.name)
                    final=json.loads((d/'native-release-terminal.json').read_bytes())
                    require(final['boot_id']==b1 and final["format"]=="gfctl-native-public-release-chain/1" and final["vm_uuid"]==uid and final["tool_sha"]==rev and final["same_schema_image_only_rollback"] is True,"missing actual release receipt")
                    print("GF3_RESULT independently read clean native installed matrix, including EF91 via the real foreground SSH Textual",flush=True)
                    return
                # Reboot only after genuine terminal apply + independent reconnect. Never renew a fence or remount.
                sys.path.insert(0,str(H))
                sys.path.insert(0,str(tools))
                import app_witness
                app_witness.witness(d,state,proof(b1),rev,ssh)
                import abrupt_watch
                carrier_proven=False
                try:
                    c=abrupt_watch.witness(d,state,proof(b1),rev,json.loads((d/'watch-terminal.json').read_bytes()),console,ssh)
                    carrier_proven=True
                except (OSError,ValueError,TypeError,KeyError,AttributeError,RuntimeError,AssertionError,subprocess.SubprocessError) as fault:
                    # Report only fixed source location/type; do not dump guest output or private paths.
                    frames=[];tb=fault.__traceback__
                    while tb:
                        if Path(tb.tb_frame.f_code.co_filename).name=='abrupt_watch.py':frames.append(tb.tb_lineno)
                        tb=tb.tb_next
                    c={'status':'NATIVE_CARRIER_WITNESS_INCOMPLETE','type':type(fault).__name__,'lines':frames[:6],'no_resubmission':True,'vm_uuid':uid,'tool_sha':rev}
                    if (d/'carrier-observe-only-claimed.json').exists():time.sleep(140)
                (d/'abrupt-reattach.json').write_text(json.dumps(c,indent=2,sort_keys=True)+'\n')
                print('GF3_RESULT independent real carrier cut',json.dumps(c),flush=True)
                from fresh_a_reboot import witness
                installed=json.loads((d/'bootstrap-terminal.json').read_bytes())
                def rebind(old):
                    boot=waitssh(old)
                    return proof(boot)
                fence_evidence=witness(d,pr,ident['run'],installed['container_id'],lambda:ssh('sudo systemctl reboot',20,False),rebind)
                fence_evidence['source']=rev
                (d/'enrolled-actual-reboot.json').write_text(json.dumps(fence_evidence,sort_keys=True,indent=2)+'\n')
                print('GF3_RESULT genuine reboot of the enrolled, deliberately fail-closed writer',json.dumps({'new_boot':fence_evidence['after']['boot_id'],'fresh_monitor':bool(fence_evidence['after']['fresh_monitor_boot']),'media_auto_mounted':fence_evidence['after']['source_medium_mounted_readonly'],'writer_reauthorized':False}),flush=True)
                require(carrier_proven,'abrupt carrier witness incomplete; native OS reboot receipt preserved separately')
                return
            stable={"firmware":pr['vm_uuid'],"machine_id":pr['machine_id'],"boot1":b1,"image_id":IMG_SHA,"sealed_debs":PIN,"no_external_route":True,"no_shared_fs":True,"hypervisor":'KVM/QEMU',"private_ssh":True}
            # Only reboot the proven single-use VM over its console-bound pinned SSH session, never the outer runner.
            ssh('sudo systemctl reboot',limit=20,check=False)
            b2=waitssh(b1);pr2=proof(b2);require(pr['machine_id']==pr2['machine_id'],'guest identity changed on boot')
            z=ssh("sudo bash -ec 'set -eu; test -r /run/gf3-evening-media/fixture.json; test \"$(systemctl is-active docker)\" = active; test \"$(docker ps -aq | wc -l)\" = 0; docker version --format \"{{.Server.Version}}\"; docker compose version'",limit=40)
            stable.update(boot2=b2,reboot_survived=True,empty_native_Docker_after_reboot=True,versions=z.stdout.decode().strip().splitlines(),scope='empty Ubuntu analogue only, not a GF3 service or a side-by-side installation')
            (d/'host-proof.json').write_text(json.dumps(pr2))
            (d/'guest-base-receipt.json').write_text(json.dumps(stable,indent=2)+'\n');print(json.dumps(stable),flush=True)
        finally:
            if vm.poll() is None:
                try:ssh("sudo systemctl poweroff",limit=10,check=False);vm.wait(45)
                except (OSError,ValueError,subprocess.TimeoutExpired):vm.terminate();vm.wait(15)
            if not (d/'guest-base-receipt.json').exists():
                s=(d/'guest.serial')
                if s.is_file():
                    tail=s.read_text(errors='replace')[-24000:].splitlines()
                    # Never leak cloud-init SSH/private keys or workload data.
                    print("serial received",len(tail),"lines; indicators:",[(v,any(v in x for x in tail)) for v in ('login:','Reached target','Failed','panic','No bootable')],flush=True)
                print((d/'qemu.log').read_text(errors='replace')[-1200:],flush=True)
if __name__=='__main__':
    os.umask(0o077);p=argparse.ArgumentParser();p.add_argument('--mode',choices=('base','v1','installed-a'),default='base');a=p.parse_args()
    require(a.mode=='installed-a','this dedicated branch admits only a completely fresh installed-A run')
    t=jobroot();t.mkdir();inputs(t);start(t,a.mode)
