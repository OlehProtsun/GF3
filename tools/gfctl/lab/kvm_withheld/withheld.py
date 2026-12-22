"""Negative real prelease path: prove the rehearsed SELECTED point cannot silently become the later cold point."""
from __future__ import annotations
import base64, json, os, re, secrets, shutil, sys, time, uuid
from pathlib import Path
H=Path(__file__).resolve().parent
sys.path.insert(0,str(H))
sys.path.insert(0,str(H.parent/'kvm_disk_loss'))
import controller as k
import checks

def extra(vm,verb,*ids):
    k.require(verb in ('held','warm','advance','final') and len(ids)==(2 if verb=='final' else 0)
              and all(re.fullmatch('[a-f0-9]{64}',s) for s in ids),'invalid fixed witness')
    words=[verb,vm.runid,vm.vm,vm.disk,*ids]
    body=vm.ssh('sudo -n python3 -IB - '+' '.join(words),blob=(H/'held_guest.py').read_bytes(),timeout=185).stdout
    k.require(0<len(body)<=32768,'oversized synthetic observations')
    return json.loads(body)


def main():
    k.require(os.environ.get('GITHUB_ACTIONS')=='true' and os.environ.get('GITHUB_REPOSITORY')=='OlehProtsun/GF3' and
              os.environ.get('GITHUB_REF')==k.STOCK_BRANCH and os.environ.get('RUNNER_ENVIRONMENT')=='github-hosted' and
              os.environ.get('RUNNER_TEMP')==str(k.T.parent) and k.PLANNED and os.geteuid()!=0 and not Path('/opt/gf').exists(),
              'isolated authenticated hosted runner only')
    k.require(k.T.is_dir() and not k.T.is_symlink() and k.T.stat().st_uid==os.geteuid() and (k.T/'media').is_dir() and
              not (k.T/'a').exists() and shutil.disk_usage(k.T).free>5000<<20,'wrong or reused preparation')
    k.require(k.STOCK.is_dir() and not k.STOCK.is_symlink() and all((k.STOCK/n).is_file() for n in ('a-only.iso','b-only.iso')),
              'distinct original and recovery media required')
    candidate=k.REPO/'candidate'
    head=k.run('git','-C',candidate,'rev-parse','HEAD').stdout.decode().strip()
    k.require(re.fullmatch('[a-f0-9]{40}',head) and head==os.environ.get('CANDIDATE_SHA'),'not the pinned candidate')
    wheel,=(k.T/'media').glob('gfctl-*-py3-none-any.whl')
    k.require(k.sha(wheel)==os.environ.get('CANDIDATE_WHEEL_SHA256'),'wrong input wheel')
    sys.path.insert(0,str(candidate/'tools/gfctl'))
    from gfctl.adapters import host_restore_peer as peer
    from gfctl.contracts import digest
    k.authenticated_image()
    k.network()
    fpr,pub=k.provision_signing()
    k.tls(k.T,'192.0.2.13')
    ca=(k.T/'tls.crt').read_text()
    runid=uuid.uuid4().hex; inst=uuid.uuid4().hex
    user='gfctl-append-'+runid; hp=secrets.token_urlsafe(34); rp=secrets.token_urlsafe(34)
    ht=k.run('htpasswd','-niB',user,bytes_=(hp+'\n').encode()).stdout.decode()
    public=k.newkey(k.T/'restore')
    cred=dict(user=user,http_password=hp,repo_password=rp,ca=ca,planned=True,withheld=True,workload='stock-r3-three-guest')
    a=k.VM('a',runid,dict(cred,source_instance=inst))
    b=k.VM('b',runid,dict(cred,gpg_public=pub,restore_ssh_pub=public)) # no GF3 credentials or cloned source DB on B
    s=k.VM('storage',runid,dict(user=user,htpasswd=ht,repo_password=rp,ca=ca,tls_key=(k.T/'tls.key').read_text(),withheld=True))
    k.require(len({x.vm for x in (a,b,s)})==len({x.disk for x in (a,b,s)})==3,'distinct OS guests and data disks required')
    physical=k.PhysicalEvidence(a,b,s,pub,fpr)
    class Receiver:
        def call(self,verb,payload=None,**kw):
            cmd=' '.join(peer.command(verb,**kw))
            res=b.ssh(cmd,role=True,blob=k.packed(payload) if payload else None,check=False)
            k.require(0<len(res.stdout)<=32768,'missing/oversized installed response')
            obj=json.loads(res.stdout)
            if res.returncode:checks.policy_denial(obj,res.returncode)
            return obj
    def final_args(point):
        return dict(backup_id=point['backup'],backup_manifest_sha256=point['manifest'],repository_id=point['repository'],
                    snapshot=point['snapshot'],source_disk_uuid=a.disk,storage_vm_uuid=s.vm,storage_disk_uuid=s.disk,
                    source_instance=inst,captured_at=point['captured_at'])
    def origin_matches(src,point):
        k.require(all(point[k]==src[k] for k in ('backup','manifest','snapshot')) and point['backup_type']=='full-dr' and
                  point['repository']==store['repository'],'A and independent storage disagree')
    try:
        s.start(); a.start()
        s.wait(); store=s.guest('storage'); s.guest('sink-start')
        a_boot=a.wait(); k.delivery_fence(b,True)
        a.guest('source')
        origin=extra(a,'warm'); warm=s.guest('storage-read'); origin_matches(origin,warm)
        b.start(); first=b.wait(); obs=b.guest('target-prepare'); b.shutdown()
        console=k.signed_b(b,a,s,inst,obs,warm,fpr,wheel)
        b.start(auth=True); second=b.wait()
        k.require(first['boot']!=second['boot'] and first['machine']==second['machine'],'not the same B')
        setup=json.loads(b.ssh('sudo -n python3 -IB /mnt/gfctl-dr-input/target.py',blob=k.packed(console),timeout=200).stdout)
        k.require(setup.get('actual_b_worker') is True and setup.get('signed') is True,'B not enrolled')
        target=Receiver()
        plan={'current':{'vms':[{'host':'lab-a','uuid':a.vm,'image_digest':warm['image']},
                {'host':'lab-b','uuid':b.vm,'backup_manifest_sha256':warm['manifest']}]},
              'consent':{'review_digest':digest(final_args(warm))}}
        peer.preflight(target,plan,warm['backup'])
        rec=peer.restore(target,'warm-'+runid,plan,final_args(warm))
        held=extra(b,'held')
        k.require(held['staged']['operation']==rec['restore_operation_id'] and held['staged']['marker_sha256']==origin['marker']
                  and a.hardware()=={str(a.root),str(a.data)} and
                  b.guest('target-delivery-held')=={'delivery_denied':True} and s.guest('sink-result')=={'deliveries':[]},
                  'no live-source rehearsal or private held target')
        physical.append('approved-rehearsal',dict(restore_event=rec['restore_event_sha256'],primary=held['primary_sha256'],
                        backup=warm['backup'],manifest=warm['manifest'],source_disk_rw=True,delivery_count=0))
        changed=extra(a,'advance')
        k.require(changed['before']==origin['marker'],'wrong source before final')
        k.delivery_fence(a,True)
        a.shutdown(); a.readonly=True; a.start(); reboot=a.wait()
        k.require(reboot['machine']==a_boot['machine'] and reboot['boot']!=a_boot['boot'],'not a new boot of old A')
        a.hardware(); cold_src=a.guest('cold-final')
        k.require(cold_src['write_denied'] and cold_src['delivery_denied'] and cold_src['source_instance']==inst
                  and cold_src['marker_sha256']==changed['after'],'missing actual cold/source evidence')
        final=extra(s,'final',warm['snapshot'],cold_src['snapshot']); origin_matches(cold_src,final)
        checks.distinct_points(warm,final,origin['marker'],cold_src['marker_sha256'])
        custody=a.forced_off()
        physical.append('cold-point-and-fence',dict(custody=custody,backup=final['backup'],manifest=final['manifest'],
                       old_reboot_observed=True,cold_marker=cold_src['marker_sha256'],source_write_denied=True,
                       source_delivery_denied=True))
        # The authenticated rehearsal selection on B has deliberately NOT been rotated. The separate final snapshot
        # must not silently become authorized merely because the same restic repository can read it.
        final_plan=dict(plan,consent={'review_digest':digest(final_args(final))})
        checks.decline_locked_selection(target,final['backup'],'withheld-'+runid,final_plan,final_args(final))
        peer.preflight(target,plan,warm['backup']) # Distinguish outage/role failure from the selector rejecting only final.
        k.require(extra(b,'held')==held and b.guest('target-delivery-held')=={'delivery_denied':True} and
                  s.guest('sink-result')=={'deliveries':[]} and not a.data.exists() and not a.root.exists() and
                  a.ssh('true',check=False,timeout=6).returncode!=0,'changed primary, restored rehearsal, sender, or old fence')
        k.verify_net()
        physical.append('unapproved-final-denied',dict(final_backup=final['backup'],still_selected=warm['backup'],
                        rc=3,restore_submit_count=0,primary_sha256=held['primary_sha256'],
                        rehearsal_restore_event=rec['restore_event_sha256'],writer_runtime_absent=True,deliveries=0))
        print('GFCTL_D05_PRELEASE_REFUSAL '+json.dumps(dict(status='PASS',candidate=head,wheel_sha256=k.sha(wheel),
              physical_host_count=1,gates='installed restore selection before writer activation',signed_physical_chain=physical.digests,
              signed_cutover_authority=False,full_installed_mover=False,D05_writer_cutover=False,restored_point='rehearsal',
              final_plan_rc=3,final_restore_submissions=0,changed_business_primary=False,deliveries=0),sort_keys=True),flush=True)
    finally:
        for v in (a,b,s):
            if v.p is not None and v.p.poll() is None:
                try:v.shutdown()
                except Exception:
                    try:k.qmp(v.q,'quit')
                    except Exception:pass

if __name__=='__main__':
    os.umask(0o077)
    try:main()
    except Exception as exc:
        # Never report exception messages from SSH or subprocesses that may contain private inputs.
        print('GFCTL_D05_PRELEASE_BLOCKED',type(exc).__name__,getattr(exc,'returncode',None),flush=True)
        raise SystemExit(3)
