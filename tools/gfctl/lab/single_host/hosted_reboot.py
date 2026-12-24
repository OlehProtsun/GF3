"""One opt-in reboot of the already-admitted native LAB; no post-reboot writer/start actions."""
import subprocess
import time

import qualification as q
from hosted_reboot_guest import BLOCKED_REASONS

GET_BOOT='/usr/bin/cat /proc/sys/kernel/random/boot_id'
REBOOT='sudo -n /usr/bin/systemctl reboot'
FIND_FIRST='/usr/bin/findmnt -rn -M /run/gf3-evening-media -o TARGET,FSTYPE,OPTIONS'
FIND_SECOND='/usr/bin/findmnt -rn -M /run/gfctl-v1-fixture -o TARGET,FSTYPE,OPTIONS'
MOUNT_SECOND=('sudo -n /usr/bin/install -m 0755 -d /run/gfctl-v1-fixture && '
              'sudo -n /usr/bin/mount -t iso9660 -o ro,nosuid,nodev,noexec '
              '/dev/disk/by-label/GF3_R4_V1 /run/gfctl-v1-fixture')
READBACK='sudo -n /usr/bin/python3 -I -S -B /run/gfctl-v1-fixture/qualification/hosted_reboot_guest.py'
STABLE=('app','app_image','nginx','nginx_image','database','legacy','gif_sha','release','schema',
        'local_fixture_restore_witness_sha256','immutable_clone_schema_sha256','immutable_clone_linked_row_sha256')


def boot_bytes(r,old):
    q.need(r.returncode==0 and len(r.stdout)<=40 and r.stdout.decode('ascii').strip()==old,'pre-reboot-ssh-boot-changed')


def same_guest(before,after,boot):
    q.need(q.match(q.UUID,boot) and q.match(q.UUID,before.get('boot_id')) and boot!=before['boot_id'] and after.get('boot_id')==boot
           and before.keys()==after.keys() and all(v==after[k] for k,v in before.items() if k!='boot_id')
           and q.match(q.UUID,before.get('vm_uuid')) and q.match(q.H32,before.get('machine_id'))
           and before.get('accel')=='KVM' and before.get('egress_denied') is True and before.get('shared_mounts')==0,
           'same-isolated-guest-new-boot-not-proven')


def mount_proof(out,dest):
    q.need(out.returncode==0 and len(out.stdout)<=4096,'fixed-reboot-media-mount-unavailable')
    row=out.stdout.decode('ascii').split()
    q.need(len(row)==3 and row[:2]==[dest,'iso9660'] and {'ro','nosuid','nodev','noexec'}<=set(row[2].split(',')),
           'fixed-reboot-media-not-read-only')


def shift(ssh,waitssh,proof,first,attest,*,sleep=time.sleep,reboot_once=None):
    # A transport close is not proof of reboot. Never dispatch a second request.
    old=first['boot_id'];q.need(q.match(q.UUID,old),'invalid-pre-reboot-kernel-id')
    attest(first);boot_bytes(ssh(GET_BOOT,limit=8,check=False),old)
    try:r=ssh(REBOOT,limit=20,check=False) if reboot_once is None else reboot_once(first,limit=20)
    except subprocess.TimeoutExpired:ack='transport-timeout'
    else:
        q.need(r.returncode in (0,255),'reboot-request-explicitly-refused')
        ack='returned-zero' if r.returncode==0 else 'transport-closed'
    boot=waitssh(old);after=proof(boot);same_guest(first,after,boot);attest(after)
    # The historical pinned adapter installed first-media fstab before the first workload.
    # Do NOT hide first-media automount failure by manually mounting it here.
    for i in range(10):
        first_mount=ssh(FIND_FIRST,limit=8,check=False)
        if first_mount.returncode==0:
            mount_proof(first_mount,'/run/gf3-evening-media');break
        q.need(first_mount.returncode==1 and not first_mount.stdout and i<9,'fixed-reboot-media-mount-unavailable')
        sleep(2)
    second=ssh(MOUNT_SECOND,limit=20,check=False)
    q.need(second.returncode==0,'second-read-only-lab-media-did-not-reattach')
    mount_proof(ssh(FIND_SECOND,limit=8,check=False),'/run/gfctl-v1-fixture')
    return after,ack


def status_unchanged(before,after):
    q.need(before.get('result')=='PLACEMENT_READBACK' and after==before and q.match('gen-'+q.H64,after.get('generation'))
           and after['state']['slot']==q.BUNDLE and after['state']['source_sha']==q.SOURCE
           and after['state']['activation_authorized'] is after['state']['writer_authorized'] is False,
           'reboot-changed-passive-slot-or-original-installed-receipt')


def compare_workload(before,after,pf):
    q.need(after.get('boot_id')==pf['boot_id'] and after.get('vm_uuid')==pf['vm_uuid'] and
           after.get('machine_sha256')==q.sha(pf['machine_id'].encode('ascii')) and
           all(after[k]==before[k] for k in STABLE) and after['https'] is after['sole_live_consumer'] is True and
           after['guard_timer_enabled_active'] is True,'reboot-changed-incumbent-v1-release-or-data')


def startup(ssh,current,probe_sha,before,placed):
    boot=q.local_binding('boot',current['boot_id'])
    answer=ssh(READBACK,limit=30,check=False,stdin=q.canon({'boot_sha256':boot,'probe_source_sha256':probe_sha}))
    q.need(len(answer.stdout)<=4096,'unbounded-reboot-startup-projection')
    out=q.record(answer.stdout.removesuffix(b'\n'))
    if answer.returncode:
        if (answer.returncode==3 and q.shape(out,'result production_authorized reason')
            and out['result']=='LAB_V1_REBOOT_STARTUP_BLOCKED' and out['production_authorized'] is False
            and type(out['reason']) is str and out['reason'] in BLOCKED_REASONS):
            raise ValueError(out['reason'])
        q.need(answer.returncode==3 and out=={'result':'LAB_V1_REBOOT_STARTUP_PENDING','production_authorized':False},
               'known-autostart-preconditions-refused')
        return None
    q.need(q.shape(out,'result production_authorized writer_authorized boot_sha256 probe_source_sha256 signed_boot_witness_sha256 signed_status_approval_sha256 app nginx installed_slot ssh_autostart '
                  'docker_autostart containerd_autostart guard_timer_autostart runtime_lock_tmpfs systemd_launches_sha256')
           and out['result']=='LAB_V1_REBOOT_STARTUP_READBACK' and out['boot_sha256']==boot and out['probe_source_sha256']==probe_sha
           and out['production_authorized'] is out['writer_authorized'] is False
           and out['ssh_autostart'] in ('socket','service') and all(q.match(q.H64,out[x]) for x in
               ('systemd_launches_sha256','signed_boot_witness_sha256','signed_status_approval_sha256'))
           and out['docker_autostart'] is out['containerd_autostart'] is out['guard_timer_autostart'] is out['runtime_lock_tmpfs'] is True
           and out['installed_slot']=={'generation':placed['generation'],'state_sha256':q.sha(q.canon(placed['state'])),
                                      'verified_slot':q.BUNDLE}
           and all(out[k]=={'id':before[k],'image':before[k+'_image'],'restart':'unless-stopped'} for k in ('app','nginx')),
           'wrong-reboot-autostart-identity')
    return out


def lock_readback(before,after):
    # Only the /var/lib stock lock is persistent. /run is remade at reboot; the natural Guard must open it again.
    q.need(after.get('prepare')==before.get('prepare') and q.shape(after.get('deploy'),'device inode') and
           all(type(v) is int and v>0 for v in after['deploy'].values()) and after['deploy']!=after['prepare']
           and after.get('order')==['prepare','deploy'] and after.get('external_contention_test') is True,
           'reboot-persistent-legacy-lock-or-fresh-runtime-lock-not-proven')


def cycle(*,ssh,waitssh,proof,pf,attest,rebind,status,placed,baseline,row,prelock,incumbent,incumbent_row,probe_sha,
          clock=time.monotonic,sleep=time.sleep):
    q.need(q.match(q.H64,probe_sha) and incumbent['boot_id']==pf['boot_id'] and
           q.match(q.H32,incumbent['guard_current_boot']['completed']['id']),'missing-authenticated-preboot-v1-baseline')
    status_unchanged(placed,placed)
    t0=clock();current,ack=shift(ssh,waitssh,proof,pf,attest,sleep=sleep);rebind(current)
    ssh_s=round(clock()-t0,2)
    status_unchanged(placed,status())  # Caller issues genuinely new lab-read-only signed records for the new boot.
    signed_at=clock();ready=None
    end=min(t0+535,clock()+135)
    while clock()<end:
        if clock()-signed_at>=65:status_unchanged(placed,status());signed_at=clock()
        ready=startup(ssh,current,probe_sha,incumbent,placed)
        if ready is not None:break
        sleep(3)
    q.need(ready is not None,'docker-gf3-nginx-ssh-autostart-timeout')
    startup_s=round(clock()-t0,2)
    pending=False;https_s=None;guard=None
    while clock()<t0+535:
        after=baseline('observe',False)
        if after is not None:
            compare_workload(incumbent,after,current)
            if https_s is None:https_s=round(clock()-t0,2)
            x=after['guard_current_boot'];run=x.get('completed');gap=x.get('pending_next_s')
            if run is not None:
                q.need(q.match(q.H32,run.get('id')) and run['id']!=incumbent['guard_current_boot']['completed']['id']
                       and gap is None and type(run.get('reloaded')) is bool,'prior-boot-guard-receipt-cannot-qualify')
                guard=run;break
            if type(gap) is int:
                q.need(0<=gap<=400,'invalid-first-guard-timer-due');pending=True
        sleep(5)
    q.need(https_s is not None and guard is not None,'no-natural-current-boot-guard-with-healthy-v1')
    q.need(row()==incumbent_row,'live-sqlite-row-or-schema-changed-after-reboot')
    new_locks=baseline('locks',True)['locks'];lock_readback(prelock,new_locks)
    status_unchanged(placed,status())
    verified=startup(ssh,current,probe_sha,incumbent,placed)
    witness_keys={'signed_boot_witness_sha256','signed_status_approval_sha256'}
    q.need(verified is not None and all(verified[k]==v for k,v in ready.items() if k not in witness_keys),
           'autostart-identities-changed-after-natural-guard')
    receipt={'kind':'gfctl-native-v1-passive-reboot/1','scope':'one-disposable-kvm-only','source_sha':q.SOURCE,
            'boot_before_sha256':q.local_binding('boot',pf['boot_id']),'boot_after_sha256':ready['boot_sha256'],
            'reboot_request_attempts':1,'reboot_ack':ack,'same_vm':True,'passive_state_unchanged':True,
            'original_generation':placed['generation'],'unchanged_state_sha256':q.sha(q.canon(placed['state'])),
            'fresh_boot_bound_read_only_status':True,'preboot_apply_replayed':False,'reachable_pinned_ssh':True,
            'ssh_autostart':ready['ssh_autostart'],'docker_autostart':True,'containerd_autostart':True,
            'same_gf3_nginx_autostart':True,'https_db_ready':True,'active_db_row_schema_and_gif_unchanged':True,
            'same_v1_helpers_menu_and_guard_units':True,'same_persistent_prepare_lock_inode':True,
            'volatile_runtime_lock_verified_after_guard':True,'first_guard_pending_seen':pending,'current_boot_guard_completed_naturally':True,
            'guard_manually_started':False,'guard_reported_proxy_reload':guard['reloaded'],'applications_manually_started_after_reboot':False,
            'first_lab_media_auto_read_only':True,'second_lab_media_reattached_read_only':True,
            'elapsed_ssh_rebind_and_readonly_media_s':ssh_s,'elapsed_autostart_s':startup_s,'elapsed_https_db_first_s':https_s,
            **{k:verified[k] for k in sorted(witness_keys)},'elapsed_guard_proof_s':round(clock()-t0,2),
            'production_authorized':False,'activation_authorized':False,'writer_authorized':False}
    return receipt,new_locks
