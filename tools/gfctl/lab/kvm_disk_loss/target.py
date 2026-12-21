"""Actual B worker and fixed TLS helper installation for a private data-path probe, not the public bootstrap."""
from __future__ import annotations
import grp,importlib.util,json,os,pwd,secrets,shutil,stat,subprocess,sys,sysconfig,zipfile
from pathlib import Path
src=Path("/mnt/gfctl-dr-input/guest.py");sp=importlib.util.spec_from_file_location('fixture',src);f=importlib.util.module_from_spec(sp);sp.loader.exec_module(f)
def fixed_copy(src,dest,mode):
    f.need(not dest.exists() and not dest.is_symlink(),'component destination already exists');data=src.read_bytes();f.write(dest,data,mode)
def main():
    g=f.guard();i=f.INFO;f.need(g['role']=='b','only freshly enrolled B')
    media=Path('/mnt/gfctl-offline');media.mkdir(mode=0o755)
    f.run('mount','-t','iso9660','-o','ro,nosuid,nodev','/dev/disk/by-label/GF3_DR_AUTH',media)
    c=json.load(sys.stdin);f.need(c['uuid']==g['vm_uuid'] and c['host']=='lab-b' and c['run']==i['run'],'independent identity differs')
    f.write(Path('/etc/gfctl-disposable.json'),json.dumps(c).encode(),0o644)
    m=json.loads((media/'installed-manifest.json').read_bytes());f.need(m['machine_id']==g['machine'] and m['vm_uuid']==g['vm_uuid'],'wrong actual machine')
    etc=Path('/etc/gfctl-v2');lib=Path('/usr/libexec/gfctl-lab');opt=Path('/opt/gfctl-lab')
    trust=Path('/etc/gfctl-lab-trust')
    for p in (etc,lib,opt,trust):
        f.need(not p.exists(),'non-fresh guest or previous setup');p.mkdir(mode=0o755);p.chmod(0o755)
    # The authority public key is on the independent initial per-run seed, not adopted from the signed candidate CD.
    import base64
    f.write(trust/'publisher.gpg',base64.b64decode(i['gpg_public']),0o644)
    for n in ('installed_host.py','offsite_network.py'):fixed_copy(f.CD/n,lib/n,0o644)
    f.run('groupadd','--system','gfctl-operators');f.run('useradd','--system','--user-group','--no-create-home','--shell','/usr/sbin/nologin','gfctl-runner')
    f.run('useradd','-m','-g','gfctl-operators','-s','/bin/sh','gfctl-restore-operator')
    u=pwd.getpwnam('gfctl-restore-operator');rg=grp.getgrnam('gfctl-runner').gr_gid;r=pwd.getpwnam('gfctl-runner')
    f.run('chpasswd',bytes_=b'gfctl-restore-operator:'+secrets.token_urlsafe(34).encode()+b'\n')
    home=Path(u.pw_dir);keys=home/'.ssh';keys.mkdir(mode=0o700);os.chown(keys,u.pw_uid,u.pw_gid)
    f.write(keys/'authorized_keys',('restrict '+i['restore_ssh_pub']+'\n').encode());os.chown(keys/'authorized_keys',u.pw_uid,u.pw_gid)
    for target,data in [('offsite-append.secret',i['http_password']),('offsite-key.secret',i['repo_password'])]:
        f.write(etc/target,(data+'\n').encode(),0o640);os.chown(etc/target,0,rg)
    # Check actual image-provided Ubuntu package and run the stock Ubuntu bpftool; no kernel check is waived.
    if not any(Path(s).exists() for s in ('/usr/sbin/bpftool','/usr/bin/bpftool')):
        debs=sorted((f.CD/'debs').glob('*.deb'));f.need(0<len(debs)<=8,'missing exact offline bpftool package')
        install=[]
        for deb in debs:
            name=f.run('dpkg-deb','-f',deb,'Package').stdout.decode().strip()
            done=f.run('dpkg-query','-W','-f=${Status}',name,check=False).stdout.strip()==b'install ok installed'
            if name=='bpftool' or not done:install.append(deb)
        f.run('dpkg','-i',*install,timeout=140)
    files=list(f.CD.glob('gfctl-*-py3-none-any.whl'));f.need(len(files)==1 and f.sha(files[0])==m['files'][files[0].name],'wrong pinned software')
    f.run('python3','-m','venv','--without-pip',opt/'verified')
    py=opt/'verified/bin/python';pkg=Path(f.run(py,'-I','-c','import sysconfig;print(sysconfig.get_paths()["purelib"])').stdout.decode().strip())
    f.need(pkg.is_relative_to(opt/'verified'),'wrong wheel destination')
    with zipfile.ZipFile(files[0]) as z:
        for member in z.infolist():
            n=Path(member.filename);f.need(not n.is_absolute() and '..' not in n.parts and not member.is_dir(),'unknown wheel structure')
            dst=pkg/n;dst.parent.mkdir(parents=True,exist_ok=True)
            fixed=(z.read(member));f.write(dst,fixed,0o644)
    f.run('chmod','-R','a+rX',opt/'verified')
    fixed_copy(f.CD/'gfctl-installed',Path('/usr/local/bin/gfctl-v2'),0o755)
    sroot=f.DATA/'private-worker';sroot.mkdir(mode=0o755);sroot.chmod(0o755);state=Path('/var/lib/gfctl-lab');state.mkdir(mode=0o755)
    f.run('mount','--bind',sroot,state)
    inst=c['instance'];root=state/('gfctl-lab-'+inst);root.mkdir(mode=0o700);os.chown(root,r.pw_uid,rg)
    profile={'host_id':'lab-b','machine_id':g['machine'],'root':str(root),'instance':inst,'operator_console':True,'isolated':True,
             'v1_disabled':True,'vm_uuid':g['vm_uuid'],'run_id':i['run'],'roles':{str(u.pw_uid):['view','restore']}}
    f.write(etc/'disposable-lab.json',json.dumps(profile).encode(),0o644)
    f.write(Path('/run/lock/gf3-prod-deploy.lock'),b'',0o644)
    pin=c['offsite_network_sha256'];f.run('/usr/bin/python3','-I','-B',lib/'offsite_network.py','stage-public',pin)
    selection=c['offsite_selection_sha256'];f.run(py,'-I','-B',lib/'offsite_network.py','stage-selection',selection)
    before=(etc/'offsite-recovery.json').stat().st_ino;f.run(py,'-I','-B',lib/'offsite_network.py','stage-selection',selection)
    f.need((etc/'offsite-recovery.json').stat().st_ino==before and json.loads((etc/'offsite-recovery.json').read_bytes())==c['restore_selection'],'B signed recovery selection is not exact or idempotent')
    f.run('/usr/bin/python3','-I','-B',lib/'offsite_network.py','record',pin)
    f.run('runuser','-u','gfctl-runner','--',py,'-I','-B','-m','gfctl.adapters.linux_lab','init-state')
    for n in ('gfctl-lab.socket','gfctl-lab.service','gfctl-lab-offsite.socket','gfctl-lab-offsite@.service'):
        fixed_copy(f.CD/n,Path('/etc/systemd/system')/n,0o644)
    f.run('systemctl','daemon-reload');f.run('systemctl','start','gfctl-lab-offsite.socket','gfctl-lab.socket')
    f.need(os.path.ismount(state) and f.run('findmnt','-nro','UUID','-T',root).stdout.decode().strip()==g['disk'],'wrong B state disk')
    f.need(not Path('/run/docker.sock').exists() and not Path('/usr/local/bin/gfctl').exists(),'a writer or v1 was unexpectedly present')
    print(json.dumps({'actual_b_worker':True,'actual_roles':{'restore':1},'image_not_started':True,'disk':g['disk'],'signed':True}))
if __name__=='__main__':
    os.umask(0o077)
    try:main()
    except Exception as e:
        print('GFCTL_DR_TARGET_REFUSAL',type(e).__name__,getattr(e,'returncode',None),file=sys.stderr)
        if isinstance(e,subprocess.CalledProcessError):
            a=e.cmd;print('program:',Path(str(a[0])).name,'subcommand:',next((v for v in ('stage-public','stage-selection','record','init-state','install','-i','venv') if v in a),'other'),file=sys.stderr)
            # Fixed helper prefixes only; never output a credential or incoming guest data.
            for row in (e.stderr or b'').decode(errors='replace').splitlines():
                if row.startswith(('Offsite relay refused: ','dpkg: dependency problems','dpkg: error processing package')):print(row[:180],file=sys.stderr)
        elif isinstance(e,RuntimeError):print(str(e),file=sys.stderr)
        raise SystemExit(3)
