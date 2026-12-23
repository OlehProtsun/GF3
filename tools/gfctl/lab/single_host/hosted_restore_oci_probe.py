#!/usr/bin/env python3
"""Dedicated read-only-scope CI, one disposable nested Ubuntu guest, one fixed Docker clone. Not an install."""
import argparse,json,os,re,stat,subprocess,sys,uuid
from pathlib import Path
import hosted as h
import hosted_reboot as reboot
import hosted_r3_inputs as hosted_r3
import hosted_scope as scope
import qualification as q
import qualification_witness as qw
import hosted_restore_oci_guest as guest
from hosted_restore_oci_report import validate_trace
from prepare import OLD,read_blob
REF='refs/heads/codex/gf3-v20-restore-oci-diagnostic-1223'
DIR=Path(__file__).resolve().parent
FILES=('hosted_restore_oci_report.py','hosted_restore_oci_guest.py','qualification.py','managed_backup_witness.py','hosted_managed_restore.py')
def guard():
    q.need(os.geteuid()!=0 and os.environ.get('GITHUB_ACTIONS')=='true' and os.environ.get('GITHUB_EVENT_NAME')=='push' and
        os.environ.get('RUNNER_ENVIRONMENT')=='github-hosted' and os.environ.get('GITHUB_REPOSITORY')==scope.HOSTED_REPO and
        os.environ.get('GITHUB_REF')==REF and os.environ.get('RUNNER_TEMP')==str(scope.HOSTED_TEMP) and
        not Path('/opt/gf').exists() and Path('/dev/kvm').exists() and stat.S_ISCHR(Path('/dev/kvm').lstat().st_mode),'wrong-disposable-diagnostic-runner')
    return scope.HOSTED_TEMP
def media(d,prepared):
    tree=d/'second-media';tree.mkdir(mode=0o700);(tree/'fixture').mkdir();(tree/'qualification').mkdir()
    inv=q.record(qw.bounded(prepared/'inventory.json',16384));expected={'v1-menu','source.pack','baseline-only.py','linked_gif.py','verified_nginx.py','verify_restore.py','assemble_stack.py','lock_probe.py','nginx.oci.tar'}
    q.need(inv['candidate']==q.SOURCE and inv['status']=='MEDIA_CONTENTS_READY_NOT_BOOTED' and inv['writer_authorized'] is False
        and inv['r3']==guest.R3 and set(inv['files'])==expected and set(x.name for x in (prepared/'fixture').iterdir())==expected,'invalid-native-input-tree')
    for n in sorted(expected):
        raw=qw.bounded(prepared/'fixture'/n,60<<20);q.need(q.sha(raw)==inv['files'][n],'fixture-bytes-differ');h.save(tree/'fixture'/n,raw)
    for n in FILES:h.save(tree/'qualification'/n,(DIR/n).read_bytes())
    raw=q.canon(inv);h.save(tree/'inventory.json',raw);iso=d/'v1-fixture.iso'
    h.checked('/usr/bin/genisoimage','-quiet','-R','-J','-uid','0','-gid','0','-file-mode','0444','-dir-mode','0555','-V','GF3_R4_V1','-o',iso,tree)
    return iso,q.sha(raw)
def validate(d):
    fields='scope kind test_only production_authorized installation_or_restore_qualified snapshot legacy_restore_proven ef_count fixture product kernel packages profile cgroup_controllers swap_controller elapsed_start_ms start_status start state_error state journal result clean_exit'
    q.need(q.shape(d,fields) and d['scope']==guest.SCOPE and d['kind']=='single-host-kvm-oci-probe/1' and d['test_only'] is True
        and d['production_authorized'] is d['installation_or_restore_qualified'] is False and d['legacy_restore_proven'] is True
        and d['snapshot']=='stock-v1-synthetic-recovery-point' and d['ef_count']==90 and d['fixture']==guest.R3 and d['product']==q.SOURCE,
        'unexpected-diagnostic-envelope')
    q.need(q.match(r'[0-9]+\.[0-9.]+-[0-9]+-[a-z0-9-]{1,24}',d['kernel']) and
        q.shape(d['packages'],'docker.io containerd runc') and all(v is None or q.match(r'[0-9][0-9a-zA-Z.+:~-]{0,80}',v) for v in d['packages'].values())
        and q.shape(d['profile'],'exact_id no_network one_volume caps rootfs tmpfs restart memory pids local_logs nnp identity env')
        and all(v is True for v in d['profile'].values()) and type(d['cgroup_controllers']) is list and
        set(d['cgroup_controllers'])<={'cpuset','cpu','io','memory','hugetlb','pids','rdma','misc','dmem'} and type(d['swap_controller']) is bool
        and type(d['elapsed_start_ms']) is int and 0<=d['elapsed_start_ms']<=90000 and type(d['start_status']) is int and 0<=d['start_status']<=255,
        'unbounded-native-runtime-fields')
    validate_trace(d['start']);validate_trace(d['state_error'])
    q.need(type(d['journal']) is list and len(d['journal'])<=5,'too-many-scoped-journal-rows')
    for row in d['journal']:validate_trace(row)
    s=d['state']
    q.need(q.shape(s,'status health exit pid_zero oom running restarting paused dead has_error started finished error_classes')
        and s['status'] in ('created','running','exited') and s['health'] in (None,'starting','healthy','unhealthy','none')
        and type(s['exit']) is int and 0<=s['exit']<=255 and all(type(s[k]) is bool for k in ('pid_zero','oom','running','restarting','paused','dead','has_error'))
        and all(q.match(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,9})?Z',s[k]) for k in ('started','finished'))
        and type(s['error_classes']) is list and set(s['error_classes'])<=set(guest.template.LOG_CLASSES),'unexpected-docker-readback')
    q.need((d['result']=='refused-before-process-no-stop-issued' and d['start_status']!=0 and guest.never_started(s) and
        s['has_error'] is True and not s['oom'] and d['clean_exit'] is False) or
        (d['result']=='served-database-and-health' and d['start_status']==0 and s['running'] is True and d['clean_exit'] is True),
        'indeterminate-docker-effect')
    return d
def once(history,out,inventory,ssh,proof,boot,nonce,name,sock,d,waitssh):
    pf=proof(boot);qmp=read_blob(history,OLD,'tools/gfctl-install/lab/side_by_side.py',512<<10)
    def attest(p):qw.attest_hypervisor(qmp,p,p['port'])
    attest(pf);h.guest_result('mount',ssh(reboot.MOUNT_SECOND,limit=30,check=False))
    h.guest_result('enable-services',ssh('sudo -n /usr/bin/systemctl enable docker.service containerd.service',limit=30,check=False))
    b=q.canon({'scope':'isolated-existing-v1-single-host-lab','phase':'setup','nonce':nonce,'uuid':pf['vm_uuid'],'machine_id':pf['machine_id'],'boot_id':boot,'inventory_sha256':inventory})
    base=json.loads(h.guest_result('baseline-setup',ssh('sudo -n /usr/bin/python3 -I -B /run/gfctl-v1-fixture/fixture/baseline-only.py setup',limit=1100,check=False,stdin=b)).stdout)
    q.need(base['restore_preboot_health'] is True and base['sole_live_consumer'] is True,'original-v1-restore-did-not-pass')
    # Match the native owner's post-kernel-reboot setup without copying any original signing or mutation scope.
    pf2,ack=reboot.shift(ssh,waitssh,proof,pf,attest);attest(pf2)
    s={'scope':guest.SCOPE,'uuid':pf2['vm_uuid'],'machine':pf2['machine_id'],'boot':pf2['boot_id'],'old_boot':boot,
       'hostname':name,'inventory':inventory,'rid':uuid.uuid4().hex}
    h.save(out/'diagnostic-baseline.json',q.canon({'scope':guest.SCOPE,'original_v1_independent_clone_healthy':True,
        'same_attested_guest_new_kernel_boot':True,'vm_uuid':s['uuid'],'old_boot':boot,'new_boot':s['boot'],'inventory_sha256':inventory,
        'source':guest.R3,'target_container_request':s['rid'],'production_authorized':False}))
    r=ssh('sudo -n /usr/bin/python3 -I -S -B /run/gfctl-v1-fixture/qualification/hosted_restore_oci_guest.py',limit=300,check=False,stdin=q.canon(s))
    q.need(len(r.stdout)<=65536 and len(r.stderr)<=65536,'unexpected-guest-output-size')
    if r.returncode!=0:
        try:stage=json.loads(r.stdout).get('probe_stage')
        except Exception:stage=None
        if stage in guest.STAGES:raise ValueError('diagnostic-'+stage)
        raise ValueError('diagnostic-guest-refused')
    doc=validate(json.loads(r.stdout,object_pairs_hook=guest.witness.unique));attest(proof(pf2['boot_id']))
    h.save(out/'diagnostic-container.json',q.canon(doc))
    print(q.canon({'scope':guest.SCOPE,'result':doc['result'],'start':doc['start']['classes'],'runtime':doc['state_error']['classes'],'production_authorized':False}).decode(),flush=True)
def main():
    if len(sys.argv)!=2 or sys.argv[1] not in ('inputs','probe'):raise ValueError('unsupported-probe-phase')
    temp=guard();history=Path.cwd()/'exact-history';os.umask(0o077)
    q.need(h.checked('/usr/bin/git','-C',history,'rev-parse','HEAD').decode().strip()==h.LEGACY_NATIVE,'unexpected-historical-source')
    if sys.argv[1]=='inputs':hosted_r3.prepare(history,temp);return
    d=temp/'gf3-r4-v1-qualification-kvm';d.mkdir(mode=0o700);old=d/'old-reviewed-inputs';old.mkdir(mode=0o700)
    out=temp/'gf3-restore-oci-diagnostic';out.mkdir(mode=0o700)
    for n,sha in h.PINNED.items():
        b=read_blob(history,h.LEGACY_NATIVE,h.PILOT+n,1<<20);q.need(q.sha(b)==sha,'changed-native-input-plan');h.save(old/n,b)
    inputs,launch=h.boot_adapter(read_blob(history,h.LEGACY_NATIVE,h.PILOT+'controller.py',512<<10),old)
    inputs(d);iso,inv=media(d,temp/'restore-oci-input'/'v1-tree');launch(d,iso,lambda *a:once(history,out,inv,*a))
if __name__=='__main__':
    try:main()
    except Exception as fault:
        msg=str(fault);stage=msg if msg.startswith(('guest-baseline-','diagnostic-')) and q.match(r'[a-z0-9-]{1,100}',msg) else 'hosted-diagnostic-prerequisite'
        print(q.canon({'scope':guest.SCOPE,'result':'incomplete','stage':stage,'production_authorized':False}).decode(),flush=True);sys.exit(3)
