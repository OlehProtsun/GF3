"""One branch, short-lived KVM. Load only immutable inputs and upload a fixed-schema observation, not an installer."""
import json, os, re, shutil, stat, sys, zipfile
from pathlib import Path
import hosted as h
import hosted_r3_inputs as hosted_r3
import hosted_reboot as reboot
import hosted_scope as scope
import qualification as q
import qualification_witness as qw
import hosted_scheduler_probe_guest as g
import hosted_managed_release_media as source
from prepare import OLD,read_blob

REF='refs/heads/codex/gf3-v20-ubuntu-scheduler-probe-1223'
BASE_COMMIT='2f88dfe443cf377d41ad4f18b026f5a3fe054ecf'
SECOND=(17451911723,310364148,'34660b468e50e9dbdb2737490e1846e69a8ee55dd5accda5b6442d3c6dc6382d',50832901780,'a6c305e15cda04aa574b07ea434327a6712d62a0')
DIR=Path(__file__).resolve().parent
def guard():
    q.need(os.geteuid()!=0 and os.environ.get('GITHUB_ACTIONS')=='true' and os.environ.get('GITHUB_EVENT_NAME')=='push' and
        os.environ.get('RUNNER_ENVIRONMENT')=='github-hosted' and os.environ.get('GITHUB_REPOSITORY')==scope.HOSTED_REPO and
        os.environ.get('GITHUB_REF')==REF and os.environ.get('RUNNER_TEMP')==str(scope.HOSTED_TEMP) and
        not Path('/opt/gf').exists() and Path('/dev/kvm').is_char_device(),'wrong-disposable-diagnostic-runner')
    return scope.HOSTED_TEMP
def media(d,repo,src):
    tree=d/'second-media';tree.mkdir(mode=0o700);sub=tree/'qualification';sub.mkdir(mode=0o700)
    for name in ('qualification.py','hosted_scheduler_probe_guest.py','hosted_scheduler_scope_material.py'):h.save(sub/name,(DIR/name).read_bytes())
    for name,path,pin in [('stock.py','deploy/security/gf3_same_host_control.py',g.CTRL),('runtime.py','tools/gfctl/gfctl/adapters/release_runtime.py',g.RUNTIME)]:
        raw=read_blob(repo,g.SUBJECT,path,2<<20);q.need(q.sha(raw)==pin,'wrong-exact-observed-source');h.save(sub/name,raw)
    with zipfile.ZipFile(src) as z:
        q.need(len(z.namelist())==len(set(z.namelist())) and z.getinfo('application.oci.tar').file_size==310362112,'wrong-frozen-OCI')
        with z.open('application.oci.tar') as rd,(tree/'second.oci.tar').open('xb') as wr:shutil.copyfileobj(rd,wr,1<<20)
        with (tree/'second.oci.tar').open('rb') as f:q.need(__import__('hashlib').file_digest(f,'sha256').hexdigest()==g.SLOTS[1][1],'wrong-frozen-OCI')
    iso=d/'scheduler-fixture.iso'
    h.checked('/usr/bin/genisoimage','-quiet','-R','-J','-uid','0','-gid','0','-file-mode','0444','-dir-mode','0555','-V','GF3_R4_V1','-o',iso,tree)
    return iso
def complete(d):
    # Does not require drift (or lack of drift). Only require authenticated, shape-bounded actual evidence.
    integer=lambda n,hi:type(n) is int and 0<=n<=hi
    pair=lambda x:q.shape(x,'sha n') and q.match(q.H64,x['sha']) and integer(x['n'],12000)
    q.need(q.shape(d,'scope subject stock_sha kernel native_packages cgroup_driver_version catalogs states kernel_scope_witness two_distinct_containers job_negative_is_simulated simulated_foreign_job_refused production_authorized deployment_or_handoff_qualified')
        and d['scope']==g.SCOPE and d['subject']==g.SUBJECT and d['stock_sha']==g.CTRL and q.match(r'[0-9]+\.[0-9.]+-[0-9]+-[a-z0-9-]{1,24}',d['kernel'])
        and d['cgroup_driver_version'] in ('systemd/2','cgroupfs/2','systemd/1','cgroupfs/1') and
        q.shape(d['native_packages'],'docker.io containerd runc systemd') and all(q.match(r'[0-9][0-9A-Za-z.+:~-]{0,80}',v) for v in d['native_packages'].values()) and
        d['native_packages']['docker.io']=='29.1.3-0ubuntu4.1' and d['native_packages']['containerd']=='2.2.2-0ubuntu1.2' and d['native_packages']['runc']=='1.4.0-0ubuntu1' and
        d['two_distinct_containers'] is d['job_negative_is_simulated'] is d['simulated_foreign_job_refused'] is True and
        d['production_authorized'] is d['deployment_or_handoff_qualified'] is False,'not-complete-observation')
    q.need(type(d['catalogs']) is list and len(d['catalogs'])==2 and all(q.shape(c,'count canonical new_named_scope_count_observed')
        and (c['count'],c['canonical'])==(s[5],s[4]) and integer(c['new_named_scope_count_observed'],16) for c,s in zip(d['catalogs'],g.SLOTS,strict=True)), 'unexpected-catalog-evidence')
    q.need(type(d['states']) is dict and set(d['states'])==set(g.PHASES) and type(d['kernel_scope_witness']) is dict and set(d['kernel_scope_witness'])=={'started','same_id_started','replacement_started'},'unexpected-phases')
    for s in d['states'].values():
        q.need(q.shape(s,'wait_ms unavailable adjacent_jobs_before adjacent_jobs_after actual groups delta') and integer(s['wait_ms'],100000) and type(s['unavailable']) is list and len(s['unavailable'])<=12 and
            all(x in ('jobs','at','race','other-refused') for x in s['unavailable']) and pair(s['actual'])
            and type(s['groups']) is dict and set(s['groups'])==set(g.CATS) and all(pair(x) for x in s['groups'].values()) and sum(p['n'] for p in s['groups'].values())==s['actual']['n']
            and type(s['delta']) is dict and set(s['delta'])==set(g.CATS) and all(type(z) is list and len(z)==3 and all(integer(n,12000) for n in z) for z in s['delta'].values()),'unexpected-inventory')
    for s in d['kernel_scope_witness'].values():check_scope(s)
    return d
def check_scope(s):
    n=lambda v:type(v) is int and 0<=v<=256
    fields='kernel_scope fragment_owned manager_fragment transient keys sections unknown_keys typed_values dependencies dropin_count outside_dropin_count'
    q.need(q.shape(s,fields) and all(type(s[k]) is bool for k in ('kernel_scope','fragment_owned','manager_fragment','transient'))
        and type(s['keys']) is list and s['keys']==sorted(set(s['keys'])) and set(s['keys'])<=g.FILTERS
        and type(s['sections']) is list and s['sections']==sorted(set(s['sections'])) and set(s['sections'])<=set(('[Unit]','[Scope]','[other]'))
        and all(n(s[k]) for k in ('unknown_keys','dropin_count','outside_dropin_count')) and s['outside_dropin_count']<=s['dropin_count'],'unexpected-scope-observation')
    vals=s['typed_values'];dep=s['dependencies']
    q.need(type(vals) is dict and set(vals)==set(s['keys']) and all(type(v) is list and v==sorted(set(v)) and set(v)<=g.TAGS for v in vals.values())
        and type(dep) is dict and set(dep)==(set(g.DEPS) if s['fragment_owned'] else set()) and all(q.shape(d,'reported known unknown') and type(d['reported']) is bool
        and type(d['known']) is list and d['known']==sorted(set(d['known'])) and set(d['known'])<=g.SAFE_UNITS and n(d['unknown']) for d in dep.values()),'unexpected-scope-observation')
def partial(doc):
    q.need(q.shape(doc,'probe_stage progress production_authorized') and doc['production_authorized'] is False
        and doc['probe_stage'] in (g.REASONS|{'unavailable'}),'unexpected-partial')
    p=doc['progress']
    q.need(q.shape(p,'phase driver first_running successful_stock_digests last_stock_refusals') and p['phase'] in g.STEPS
        and p['driver'] in (None,'systemd/2','cgroupfs/2','systemd/1','cgroupfs/1') and
        type(p['successful_stock_digests']) is dict and set(p['successful_stock_digests'])<=set(g.PHASES) and
        all(q.match(q.H64,x) for x in p['successful_stock_digests'].values()) and type(p['last_stock_refusals']) is list and
        len(p['last_stock_refusals'])<=12 and all(x in ('jobs','at','race','other-refused') for x in p['last_stock_refusals']),'unexpected-partial')
    if p['first_running'] is not None:
        x=p['first_running'];q.need(q.shape(x,'scope delta') and type(x['delta']) is dict and set(x['delta'])==set(g.CATS) and
            all(type(v) is list and len(v)==3 and all(type(n) is int and 0<=n<=12000 for n in v) for v in x['delta'].values()),'unexpected-partial')
        check_scope(x['scope'])
    return doc
def once(history,out,ssh,proof,boot,nonce,name,sock,d,waitssh):
    pf=proof(boot);qmp=read_blob(history,OLD,'tools/gfctl-install/lab/side_by_side.py',512<<10)
    def attest(p):qw.attest_hypervisor(qmp,p,p['port'])
    attest(pf)
    # No GF3 stack or installer on this guest. Enable only the existing stock Docker pair for one physical normal reboot.
    h.guest_result('enable-services',ssh('sudo -n /usr/bin/systemctl enable docker.service containerd.service',limit=30,check=False))
    pf2,_=reboot.shift(ssh,waitssh,proof,pf,attest);attest(pf2)
    req={'scope':g.SCOPE,'uuid':pf2['vm_uuid'],'machine':pf2['machine_id'],'boot':pf2['boot_id'],'hostname':name}
    info={'subject':g.SUBJECT,'parent':BASE_COMMIT,'harness':os.environ['GITHUB_SHA'],'vm_reboot_verified':True,'qmp_kvm_verified':True,
          'shared_mounts':0,'external_routes':0,'production_authorized':False,'guard_installed':False,'gf3_stack_installed':False}
    h.save(out/'isolation.json',q.canon(info))
    r=ssh('sudo -n /usr/bin/python3 -I -S -B /run/gfctl-v1-fixture/qualification/hosted_scheduler_probe_guest.py',limit=540,check=False,stdin=q.canon(req))
    q.need(len(r.stdout)<=65536 and len(r.stderr)<=65536,'unexpected-output')
    if r.returncode:
        failure=partial(json.loads(r.stdout,object_pairs_hook=g.unique));attest(proof(pf2['boot_id']))
        h.save(out/'incomplete.json',q.canon(failure))
        raise ValueError('diagnostic-'+failure['probe_stage'])
    report=resource_report(json.loads(r.stdout,object_pairs_hook=g.unique));attest(proof(pf2['boot_id']))
    h.save(out/'scheduler.json',q.canon(report))
    print(q.canon({'kind':'KVM_RUNTIME_RESOURCE_FILES_OBSERVED','source':g.SUBJECT,'driver':report['driver'],'production_authorized':False}).decode(),flush=True)

def resource_report(d):
    import hosted_scheduler_scope_material as m
    q.need(q.shape(d,'kind subject driver packages real_GF3_server production_authorized profiles') and d['kind']=='isolated-runtime-resource-files/1' and d['subject']==g.SUBJECT and d['driver']=='systemd/2' and
      d['real_GF3_server'] is d['production_authorized'] is False and q.shape(d['packages'],'docker.io containerd runc systemd') and d['packages']=={'docker.io':'29.1.3-0ubuntu4.1','containerd':'2.2.2-0ubuntu1.2','runc':'1.4.0-0ubuntu1','systemd':'259.9-0ubuntu0.1'} and
      q.shape(d['profiles'],'test_1GiB_192pids stock_zero_unspecified_pids'),'unexpected-observation')
    for p in d['profiles'].values():
        q.need(q.shape(p,'actual_scope fixed_manager_identity effective_defaults fragment dropin_dir_mode own_dropins') and q.shape(p['fixed_manager_identity'],'Id Names ControlGroup FragmentPath Slice kernel_exact') and all(type(v) is bool for v in p['fixed_manager_identity'].values()) and
          q.shape(p['effective_defaults'],'LoadState ActiveState SubState NeedDaemonReload Transient FailureAction SuccessAction StartLimitAction JobTimeoutAction StopWhenUnneeded RefuseManualStop RefuseManualStart Delegate IOAccounting MemoryAccounting TasksAccounting DefaultDependencies OOMPolicy UnitFileState') and all(v in {'yes','no','loaded','active','running','none','kill','stop','continue','transient','disabled','enabled','static','failed','inactive','exited','','not-reported','unclassified'} for v in p['effective_defaults'].values()) and
          (p['dropin_dir_mode'] is None or type(p['dropin_dir_mode']) is int and 0<=p['dropin_dir_mode']<=0o777) and type(p['own_dropins']) is list and len(p['own_dropins'])<=12,'unexpected-observation')
        check_scope(p['actual_scope'])
        for entry in [p['fragment'],*p['own_dropins']]:
            drop=entry is not p['fragment'];q.need(q.shape(entry,'mode bytes sha256 normalized_sha256 typed_directives'+(' file' if drop else '')) and (not drop or entry['file'] in m.RESNAMES|{'other'}) and type(entry['mode']) is int and entry['mode'] in (0o600,0o640,0o644,0o400,0o444) and type(entry['bytes']) is int and 0<entry['bytes']<=8192 and q.match(q.H64,entry['sha256']) and (entry['normalized_sha256'] is None or q.match(q.H64,entry['normalized_sha256'])) and type(entry['typed_directives']) is list and len(entry['typed_directives'])<=128,'unexpected-observation')
            for row in entry['typed_directives']:
                q.need(type(row) is list and len(row)==3 and row[0] in ('none','[Unit]','[Scope]','[other]') and row[1] in m.KEYS|{'other'} and type(row[2]) is str and (row[2]=='unclassified' or row[2]==m.safe_value(row[1],row[2],'0'*64) or row[1]=='Description' and row[2] in {v+'<ID>' for v in ('libcontainer container ','docker container ','Docker container ','containerd container ')}),'unexpected-observation')
    return d

def main():
    q.need(len(sys.argv)==2 and sys.argv[1] in ('inputs','probe'),'unsupported-phase')
    tmp=guard();history=Path.cwd()/'exact-history';product=Path.cwd()/'product';os.umask(0o077)
    tip=h.checked('/usr/bin/git','rev-parse','HEAD').decode().strip()
    q.need(tip==os.environ.get('GITHUB_SHA') and q.match(r'[a-f0-9]{40}',tip) and h.checked('/usr/bin/git','rev-parse','HEAD^').decode().strip()==BASE_COMMIT and
        h.checked('/usr/bin/git','-C',product,'rev-parse','HEAD').decode().strip()==g.SUBJECT and h.checked('/usr/bin/git','-C',history,'rev-parse','HEAD').decode().strip()==h.LEGACY_NATIVE,'unexpected-parent-or-product')
    pkg=tmp/'scheduler-oci.zip'
    if sys.argv[1]=='inputs':
        hosted_r3.prepare(history,tmp);source.download(tmp,SECOND,pkg);return
    d=tmp/'gf3-r4-v1-qualification-kvm';d.mkdir(mode=0o700);old=d/'old-reviewed-inputs';old.mkdir(mode=0o700)
    out=tmp/'gf3-scheduler-probe';out.mkdir(mode=0o700)
    for name,pin in h.PINNED.items():
        raw=read_blob(history,h.LEGACY_NATIVE,h.PILOT+name,1<<20);q.need(q.sha(raw)==pin,'wrong-offline-boot-input');h.save(old/name,raw)
    prep,launch=h.boot_adapter(read_blob(history,h.LEGACY_NATIVE,h.PILOT+'controller.py',512<<10),old)
    prep(d);iso=media(d,product,pkg);launch(d,iso,lambda *a:once(history,out,*a))
if __name__=='__main__':
    try:main()
    except Exception as fault:
        msg=str(fault)
        print(q.canon({'scope':g.SCOPE,'result':'incomplete','stage':msg if re.fullmatch(r'(?:diagnostic-[a-z-]{1,40}|not-complete-observation|unexpected-(?:catalog-evidence|phases|inventory|scope-observation)|unexpected-parent-or-product)',msg) else 'host-prerequisite','production_authorized':False}).decode(),flush=True);sys.exit(3)
