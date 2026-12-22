#!/usr/bin/env python3
"""Read-only autostart evidence after an independently admitted disposable boot."""
from datetime import datetime
import importlib
import json
from pathlib import Path
import re
import subprocess
import sys
import time

sys.path.insert(0,str(Path(__file__).parent))
import qualification as q

SELF=q.MEDIA/'qualification/hosted_reboot_guest.py'
FIELDS=frozenset(('Id','LoadState','UnitFileState','ActiveState','ActiveEnterTimestampMonotonic'))
DAEMON_FIELDS=frozenset(('MainPID','InvocationID'))
NAMES=('gf3-gf3-app-1','gf3-nginx-1')
FMT='|'.join(('{{.Name}}','{{.Id}}','{{.Image}}','{{.HostConfig.RestartPolicy.Name}}','{{.State.Status}}',
     '{{$health := index .State "Health"}}{{if eq $health nil}}none{{else}}{{$health.Status}}{{end}}','{{.State.StartedAt}}'))
PENDING=frozenset(('docker-boot-pending','containerd-boot-pending','guard-timer-boot-pending','containers-boot-pending'))
BLOCKED_REASONS=frozenset(('fresh-read-only-admission-required','invalid-autostart-unit-shape','unexpected-autostart-unit',
    'unit-not-entered-during-this-boot','expected-persistent-startup-unit-disabled','expected-startup-unit-failed',
    'missing-same-boot-daemon-identity','pinned-ssh-did-not-autostart','lock-mount-is-not-reboot-volatile',
    'missing-kernel-boot-time','unexpected-reboot-uptime','reboot-container-inspection-failed',
    'wrong-incumbent-container-startup-policy','unexpected-reboot-container-state','unknown-container-start-instant',
    'container-start-not-in-current-boot','daemon-or-guard-reentered-during-readback','changed-reboot-placement-input',
    'foreign-reboot-slot-reader','unexpected-reboot-active-slot','wrong-reboot-signed-slot-metadata',
    'changed-reboot-generation-entrypoints','changed-fresh-read-only-admission'))



def unit(name):
    fields=FIELDS|DAEMON_FIELDS if name.endswith('.service') else FIELDS
    out=q.query('/usr/bin/systemctl','show','--all',*('-p'+x for x in sorted(fields)),'--',name)
    q.need(0<len(out)<=4096,'invalid-autostart-unit-shape')
    rows=[row.split('=',1) for row in out.splitlines()]
    q.need(all(len(x)==2 for x in rows) and {x[0] for x in rows}==fields and len(rows)==len(fields),'invalid-autostart-unit-shape')
    d=dict(rows);q.need(d['Id']==name,'unexpected-autostart-unit');return d


def activation(d,now_us):
    t=d['ActiveEnterTimestampMonotonic']
    q.need(d['LoadState']=='loaded' and q.match(r'[1-9][0-9]{0,18}',t) and int(t)<=max(now_us,time.monotonic_ns()//1000),'unit-not-entered-during-this-boot')
    return int(t)


def active(name,pending,now_us,*,daemon=False):
    d=unit(name)
    q.need(d['LoadState']=='loaded' and d['UnitFileState']=='enabled','expected-persistent-startup-unit-disabled')
    q.need(d['ActiveState'] in ('active','inactive','activating'),'expected-startup-unit-failed')
    q.need(d['ActiveState']=='active',pending)
    activation(d,now_us)
    if daemon:
        q.need(q.match(r'[1-9][0-9]{0,12}',d['MainPID']) and q.match(q.H32,d['InvocationID']) and d['InvocationID']!='0'*32,
               'missing-same-boot-daemon-identity')
    return d


def ssh_mode(now_us):
    for key in ('socket','service'):
        d=unit('ssh.'+key)
        if d['UnitFileState']=='enabled' and d['ActiveState']=='active':
            activation(d,now_us);return key
    raise ValueError('pinned-ssh-did-not-autostart')


def birth():
    with Path('/proc/stat').open('rb') as f:raw=f.read(256*1024+1)
    m=re.findall(rb'^btime ([1-9][0-9]{0,11})$',raw,re.M)
    q.need(len(raw)<=256*1024 and len(m)==1,'missing-kernel-boot-time')
    return int(m[0])


def container(name,boot_epoch,now):
    # The caller proves docker.service and containerd.service are already active before opening the Docker socket.
    try:
        raw=q.query('/usr/bin/docker','--host=unix:///run/docker.sock','container','inspect','--format',FMT,'--',name)
    except (OSError,ValueError,TypeError,subprocess.SubprocessError) as fault:
        raise ValueError('reboot-container-inspection-failed') from fault
    cols=raw.split('|')
    q.need(len(raw)<=512 and len(cols)==7 and cols[0]=='/'+name and q.match(q.H64,cols[1]) and q.match('sha256:'+q.H64,cols[2])
           and cols[3]=='unless-stopped','wrong-incumbent-container-startup-policy')
    q.need(cols[4] in ('created','running','restarting','exited'),'unexpected-reboot-container-state')
    q.need(cols[4]=='running' and (cols[5]=='healthy' if name==NAMES[0] else cols[5] in ('none','healthy')),'containers-boot-pending')
    stamp=cols[6]
    q.need(q.match(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,9})?Z',stamp),
           'unknown-container-start-instant')
    epoch=datetime.fromisoformat(stamp[:-1]+'+00:00').timestamp()
    q.need(boot_epoch<=epoch<=now+3,'container-start-not-in-current-boot')
    return {'id':cols[1],'image':cols[2],'restart':'unless-stopped'}


def installed_slot():
    # Full stock read-only verification against the exact previously installed signed package.
    raw=q.read(q.ROOT/'inbox/gfctl-live-r4.pyz',20<<20);q.need(q.sha(raw)==q.BUNDLE,'changed-reboot-placement-input')
    with q.sealed(raw) as (fd,):
        base=f'/proc/self/fd/{fd}';sys.path.insert(0,base)
        try:
            wire=importlib.import_module('live_wire');policy=importlib.import_module('live_policy');slots=importlib.import_module('live_slots')
            q.need(all(x.__file__.startswith(base+'/') for x in (wire,policy,slots)),'foreign-reboot-slot-reader')
            old=slots.HOME;slots.HOME=q.SLOT
            try:
                g,state=slots.inspect_current()
                q.need(q.match('gen-'+q.H64,g) and state['slot']==q.BUNDLE and state['source_sha']==q.SOURCE
                       and state['action']=='place' and state['writer_authorized'] is state['activation_authorized'] is False,
                       'unexpected-reboot-active-slot')
                k=q.read(q.TRUST/'release',512);m,files=slots.load_slot(q.BUNDLE,k)
                q.need(m['source_sha']==q.SOURCE and q.sha(files['package.json'][0])==state['slot_metadata_sha256'],
                       'wrong-reboot-signed-slot-metadata')
                gen=q.SLOT/g;p=wire.doc(wire.read(gen/slots.PPLAN,slots.MAX_PLAN))
                a=wire.read(gen/slots.APROOF,4096);sig=wire.read(gen/(slots.APROOF+'.sig'),2048)
                wire.verify(a,sig,q.read(q.TRUST/'operation',512),'operation')
                policy.approve_action(a,p,int(time.time()),reconcile=True)  # Historic evidence only; never invoke apply.
                q.need(all(wire.read(gen/n,32768)==files[n][0] and (gen/n).lstat().st_mode&0o777==files[n][1]
                           for n in ('client.py','gfctl')) and slots.inspect_current()==(g,state),'changed-reboot-generation-entrypoints')
                return {'generation':g,'state_sha256':q.sha(q.canon(state)),'verified_slot':q.BUNDLE}
            finally:slots.HOME=old
        finally:sys.path.remove(base)


def run():
    q.need(Path(__file__)==SELF,'not-immutable-lab-reboot-observer')
    raw=sys.stdin.buffer.read(2049);q.need(0<len(raw)<=2048,'unbounded-reboot-observer-input')
    req=q.record(raw)
    ide,w,a,keys=q.admission()
    q.need(q.shape(req,'boot_sha256 probe_source_sha256') and req=={'boot_sha256':ide['boot_sha256'],
           'probe_source_sha256':q.sha(q.read(SELF,65536))} and a['verb']=='status','fresh-read-only-admission-required')
    now_us=time.monotonic_ns()//1000
    ssh=ssh_mode(now_us);dock=active('docker.service','docker-boot-pending',now_us,daemon=True)
    ctd=active('containerd.service','containerd-boot-pending',now_us,daemon=True)
    timer=active('gf3-guard.timer','guard-timer-boot-pending',now_us)
    volatile=q.query('/usr/bin/findmnt','-rn','-T','/run/lock','-o','TARGET,FSTYPE').split()
    q.need(volatile in (['/run','tmpfs'],['/run/lock','tmpfs']),'lock-mount-is-not-reboot-volatile')
    boot_epoch=birth();wall=time.time();q.need(0<=wall-boot_epoch<=1100,'unexpected-reboot-uptime')
    app,nginx=(container(n,boot_epoch,wall) for n in NAMES)
    q.need(unit('docker.service')==dock and unit('containerd.service')==ctd and unit('gf3-guard.timer')==timer,
           'daemon-or-guard-reentered-during-readback')
    slot=installed_slot()
    q.need(q.admission()==(ide,w,a,keys) and unit('docker.service')==dock and unit('containerd.service')==ctd
           and unit('gf3-guard.timer')==timer,'changed-fresh-read-only-admission')
    return {'result':'LAB_V1_REBOOT_STARTUP_READBACK','production_authorized':False,'writer_authorized':False,
            'boot_sha256':ide['boot_sha256'],'probe_source_sha256':req['probe_source_sha256'],
            'signed_boot_witness_sha256':q.sha(q.canon(w)),'signed_status_approval_sha256':q.sha(q.canon(a)),
            'app':app,'nginx':nginx,'installed_slot':slot,'ssh_autostart':ssh,'docker_autostart':True,'containerd_autostart':True,
            'guard_timer_autostart':True,'runtime_lock_tmpfs':True,'systemd_launches_sha256':q.sha(q.canon({
                k:{'enter':v['ActiveEnterTimestampMonotonic'],'invocation':v.get('InvocationID')} for k,v in
                    (('docker',dock),('containerd',ctd),('guard-timer',timer))}))}


if __name__=='__main__':
    try:
        q.need(len(sys.argv)==1,'reboot-probe-arguments-not-supported')
        print(q.canon(run()).decode('ascii'))
    except (OSError,ValueError,TypeError,KeyError,AttributeError,RuntimeError,subprocess.SubprocessError) as fault:
        result='LAB_V1_REBOOT_STARTUP_PENDING' if str(fault) in PENDING else 'LAB_V1_REBOOT_STARTUP_BLOCKED'
        out={'result':result,'production_authorized':False}
        if result=='LAB_V1_REBOOT_STARTUP_BLOCKED':
            reason=str(fault)
            out['reason']=reason if reason in BLOCKED_REASONS else 'unclassified-reboot-qualification-refusal'
        print(q.canon(out).decode('ascii'));raise SystemExit(3)
