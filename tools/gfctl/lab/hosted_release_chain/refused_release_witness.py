"""Read the exact synthetic release checkpoints and compare peer observations; never recover or replay."""
import json, os, re, stat, subprocess, sys
from pathlib import Path

def readback():
    vm,boot,run,op=sys.argv[1:]
    assert len(sys.argv)==5 and os.geteuid()==0 and re.fullmatch('[a-f0-9]{32}',run) and re.fullmatch('[a-f0-9]{32}',op)
    assert Path('/etc/gf3-qemu-attached').read_text().strip()==Path('/sys/class/dmi/id/product_uuid').read_text().strip().lower()==vm
    assert Path('/proc/sys/kernel/random/boot_id').read_text().strip()==boot and not Path('/opt/gf').exists()
    for af in ('-4','-6'):
        row=subprocess.run(['/usr/sbin/ip',af,'route','show','default'],capture_output=True,timeout=4)
        assert row.returncode==0 and not row.stdout.strip()
    def safe(path,limit):
        for parent in path.parents:
            s=parent.lstat();assert stat.S_ISDIR(s.st_mode) and s.st_uid==0 and not s.st_mode&0o022
        s=path.lstat();assert stat.S_ISREG(s.st_mode) and s.st_uid==0 and not s.st_mode&0o022 and s.st_nlink==1 and s.st_size<=limit
        return path.read_bytes()
    conf=json.loads(safe(Path('/etc/gfctl-disposable.json'),262144))
    assert conf['host']=='lab-a' and conf['run']==run and conf['uuid']==vm
    assert conf.get('kind')=='gfctl-disposable-vm' and conf.get('block_external_egress') is True and conf.get('independent_console') is True and conf.get('delivery_sinks')=='loopback-only'
    assert subprocess.run(['/usr/bin/systemd-detect-virt','--vm'],capture_output=True,timeout=4).stdout.strip() in (b'kvm',b'qemu')
    work=Path('/var/lib/gfctl-lab-data')/run/'release-jobs'/op
    etc=Path('/etc/gfctl-v2');rootrun=Path('/run/gfctl-lab')
    phase_names=('APPROVED','REHEARSING_PRIVATE_COPY','STOPPING_EXACT_WRITER','WRITES_QUIESCED','FINAL_RECOVERY_POINT','SCHEMA_WRITE_BOUNDARY','VERIFYING_CURRENT_VOLUME','REPLACING_STOPPED_IMAGE','WRITES_MAY_RESUME','COMPLETED')
    state=json.loads(safe(work/'state.json',4096)) if (work/'state.json').is_file() else {}
    receipt_names=('approved.json','pre-release.json','start-intent.json','before-writer.json','before-permit.json','complete.json')
    result={'root_phase':state.get('phase') if state.get('phase') in phase_names else None,
            'writes':state.get('writes') if state.get('writes') in ('unchanged','quiesced','unknown','may_resume') else None,
            'checkpoints':{p:(work/('checkpoint-%02d-%s.json'%(i,p.lower()))).is_file() for i,p in enumerate(phase_names)},
            'receipts':{n:(work/n).is_file() for n in receipt_names},
            'own_latch':None,'maintenance_marker':(etc/'maintenance.json').is_file(),
            'writer_grant':(etc/'writer-boundary.json').is_file(),'runtime_permit':(rootrun/'writer-permit.json').is_file()}
    if (etc/'release-inflight.json').is_file():
        result['own_latch']=json.loads(safe(etc/'release-inflight.json',4096)).get('operation')==op
    # Compare under stock broker's exact hardening and allowlists, with fixed source and only a terminal pipe instead of an accepted socket.
    props=('NoNewPrivileges=yes','PrivateTmp=yes','ProtectSystem=strict','ProtectHome=yes','ProtectKernelModules=yes',
           'ProtectKernelTunables=yes','ProtectControlGroups=yes','RestrictSUIDSGID=yes','RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6 AF_NETLINK',
           'IPAddressDeny=any','IPAddressAllow=localhost','IPAddressAllow=172.30.246.2/32',
           'ReadWritePaths=/etc/gfctl-v2 /run/gfctl-lab /var/lib/gfctl-lab-data','UMask=0077','MemoryMax=512M','TasksMax=32','User=root','Group=root')
    unit=safe(Path('/etc/systemd/system/gfctl-lab-release@.service'),16384).decode().splitlines()
    if not all(p in unit for p in props):return dict(result,profile_mismatch=True)
    args=['/usr/bin/python3','-IB','-',vm,boot,run]
    prefix=['/usr/bin/systemd-run','--quiet','--collect','--wait','--pipe','--service-type=exec',*['--property='+p for p in props],'--']
    for name,av in [('host',args),('broker_profile',prefix+args)]:
        try:
            row=subprocess.run(av,input=PEER_PROBE,capture_output=True,timeout=65)
            result[name+'_rc']=row.returncode
            if row.returncode==0 and len(row.stdout)<=16384:result[name]=json.loads(row.stdout)
        except (OSError,ValueError,subprocess.TimeoutExpired):result[name+'_rc']=None
    return result

if __name__=='__main__':print(json.dumps(readback(),sort_keys=True))
