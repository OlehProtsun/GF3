"""Production-intended tool placement beside v1. No application write, cutover, or worker."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import time
import zipfile

import live_policy as policy
import live_slots as slots
from live_bundle import unpack
from live_wire import SCOPE,HOME,TRUST,MAX_BUNDLE,HEX32,HEX64,Refused,authorities,canonical,doc,envelope,match,need,read,sha,verify

PASSIVE={'scope':SCOPE,'application_writer':False,'activation_authorized':False,'worker_enabled':False,'v1_replaced':False}


def emit(v):print(canonical({**PASSIVE,**v}).decode('ascii'),end='')


def frozen(name,cap):
    n=os.environ.get(name,'')
    need(match(r'[1-9][0-9]{0,4}',n) and int(n)>2,'trusted-offline-bootstrap-required')
    f=int(n);st=os.fstat(f)
    flags=fcntl.F_SEAL_WRITE|fcntl.F_SEAL_GROW|fcntl.F_SEAL_SHRINK|fcntl.F_SEAL_SEAL
    need(stat.S_ISREG(st.st_mode) and 0<st.st_size<=cap and fcntl.fcntl(f,fcntl.F_GET_SEALS)&flags==flags,
         'unverified-bootstrap-fd')
    raw=os.pread(f,st.st_size,0)
    need(len(raw)==st.st_size,'short-verified-bootstrap-fd')
    return raw,f


def baseline_needed(a):return a in policy.PLACE


def context(raw,sig,m,action=None,*,observe=False):
    now=int(time.time());hash_pkg=sha(raw)
    keys,pins=authorities(include_observation=observe)
    verify(raw,sig,keys['release'],'release')
    h=policy.host_facts()
    ticket,_=envelope(policy.ENROLLMENT,4096,keys['site'],'site')
    site=policy.identify_enrollment(ticket,h,hash_pkg,m['source_sha'],now)
    witness=None
    if observe:
        need(baseline_needed(action),'cannot-bind-live-witness-here')
        base=policy.capture_baseline()
        receipt,proof=envelope(policy.OBSERVATION,4096,keys['observation'],'observation')
        opts=policy.observe_compatibility(receipt,h,site['host_id'],base,int(time.time()))
        witness={'evidence_sha256':sha(receipt),'evidence_signature_sha256':sha(proof),'baseline_sha256':opts['baseline_sha256'],
           'schema':opts['schema'],'backup_id':opts['backup_id'],'backup_manifest_sha256':opts['backup_manifest_sha256'],
           'backup_created':opts['backup_created'],'expires':opts['expires'],'reported_writer':'v1-only'}
    need(policy.host_facts()==h,'live-host-changed-during-inspection')
    return {'host':h,'site':site,'site_sha256':sha(ticket),'keys':keys,'key_pins':pins,'observation':witness,
            'bundle_sha256':hash_pkg,'bundle':m,'package':raw,'package_signature':sig}


def exact_applied(raw,sig,m,a):
    g,state=slots.inspect_current()
    if g!='gen-'+a.confirm:return None
    c=context(raw,sig,m)
    p=HOME/g
    pdoc=doc(read(p/slots.PPLAN,slots.MAX_PLAN))
    saved,saved_sig=envelope(p/slots.APROOF,4096,c['keys']['operation'],'operation')
    need(state['request_id']==a.request_id==pdoc['request_id'] and a.action==state['action']==pdoc['action']
      and pdoc['expires']==a.expires and pdoc['host_id']==c['site']['host_id'] and
      pdoc['machine_sha256']==c['host']['machine_sha256'] and pdoc['firmware_sha256']==c['host']['firmware_sha256']
      and pdoc['bundle_sha256']==c['bundle_sha256'] and pdoc['authority_sha256']['operation']==c['key_pins']['operation'],
      'different-already-applied-live-request')
    policy.approve_action(saved,pdoc,int(time.time()),reconcile=True)
    need(slots.inspect_current()==(g,state),'live-readback-pointer-changed')
    # The current generation proves completion; this path has no write and can
    # reconcile a lost acknowledgement. Never replays an expired request.
    return {'result':'ALREADY_APPLIED_READBACK_ONLY','request_id':a.request_id,'plan_sha256':a.confirm,'slot':state['slot']}


def run(a):
    if a.verb=='identity':
        m,_=unpack(Path(sys.argv[0]).read_bytes())
        emit({'result':'UNVERIFIED_PORTABLE_IDENTITY','source_sha':m['source_sha'],'signature_checked':False,'live_install_approved':False})
        return
    need(os.geteuid()==0,'separate-approved-host-administrator-required')
    raw,fd=frozen('GFCTL_LIVE_ARCHIVE_FD',MAX_BUNDLE)
    sig,_=frozen('GFCTL_LIVE_SIGNATURE_FD',2048)
    need(sys.argv[0]==f'/proc/self/fd/{fd}','unknown-verified-executable-descriptor')
    m,_=unpack(raw)
    if a.verb=='host-identity':
        verify(raw,sig,read(TRUST/'release',512),'release')
        emit({'result':'SIGNED_PLACEMENT_HOST_IDENTITY',**policy.host_identity(),
              'source_sha':m['source_sha'],'release_signature_checked':True,'site_enrollment_checked':False})
        return
    if a.verb in {'facts','status'}:
        c=context(raw,sig,m)
        if a.verb=='facts':
            v=policy.capture_baseline()
            emit({'result':'READ_ONLY_V1_FACTS','host_id':c['site']['host_id'],**c['host'],'source_sha':m['source_sha'],
                  'baseline_sha256':sha(canonical(v)),'v1':v,'independent_restore_verified':False,
                  'independent_writer_verified':False})
        else:
            name,state=slots.inspect_current()
            need(not state or (state['host_id']==c['site']['host_id'] and state['machine_sha256']==c['host']['machine_sha256']
                   and state['firmware_sha256']==c['host']['firmware_sha256']),'foreign-live-tool-machine')
            emit({'result':'PLACEMENT_READBACK','generation':name,'state':state})
        return
    # This original tool-only plan cannot reselect or withdraw a commissioned operator, even if ownership was returned to v1.
    # Managed presentation selection requires its separately signed operator admission in the fixed setup, not a v1 witness.
    blockers=(Path("/opt/gfctl-v2-operator"),Path("/usr/local/bin/gfctl-v2"),Path("/etc/gfctl/same-host-release-review.json"),
              Path("/var/lib/gf3-deploy/gfctl-same-host-control.json"),Path("/usr/local/libexec/gf3/gf3_same_host_control.py"))
    for mark in blockers:
        try:mark.lstat()
        except FileNotFoundError:continue
        need(False,"commissioned-host-use-dedicated-tool-plan")
    need(match(HEX32,a.request_id) and a.request_id!='0'*32,'typed-live-request-id-required')
    if a.verb=='apply':
        need(match(HEX64,a.confirm) and type(a.expires) is int,'exact-live-confirmation-required')
        found=exact_applied(raw,sig,m,a)
        if found is not None:emit(found);return
    expires=a.expires if a.expires is not None else int(time.time())+90
    def get_plan():
        c=context(raw,sig,m,a.action,observe=baseline_needed(a.action))
        return slots.plan(c,a.action,a.request_id,expires,int(time.time())),c
    if a.verb=='plan':
        p,_=get_plan()
        emit({'result':'PLAN_ONLY','plan':p,'plan_sha256':sha(canonical(p))})
        return
    def checked():
        p,c=get_plan()
        approval,sig2=envelope(policy.APPROVAL,4096,c['keys']['operation'],'operation')
        policy.approve_action(approval,p,int(time.time()))
        return p,c,approval,sig2
    p,c,approval,sig2=checked()
    emit(slots.apply((p,c),approval,sig2,a.confirm,checked,lambda:int(time.time())))


def main():
    p=argparse.ArgumentParser(description=__doc__,allow_abbrev=False);sub=p.add_subparsers(dest='verb',required=True)
    for x in ('identity','host-identity','facts','status'):sub.add_parser(x,allow_abbrev=False)
    for x in ('plan','apply'):
        a=sub.add_parser(x,allow_abbrev=False);a.add_argument('action',choices=sorted(policy.ACTIONS))
        a.add_argument('--request-id',required=True);a.add_argument('--expires',required=x=='apply',type=int)
        if x=='apply':a.add_argument('--confirm',required=True)
    a=p.parse_args()
    try:
        need(sys.flags.isolated and sys.flags.no_site and sys.flags.dont_write_bytecode,'isolated-python-required')
        run(a);return 0
    except (OSError,ValueError,TypeError,KeyError,AttributeError,RuntimeError,zipfile.BadZipFile,subprocess.SubprocessError) as fault:
        emit({'result':'LIVE_TOOL_BLOCKED','reason':str(fault) if isinstance(fault,Refused) and match(r'[a-z0-9-]{1,90}',str(fault))
              else 'unavailable-or-invalid-local-qualification'})
        return 3

if __name__=='__main__':raise SystemExit(main())
