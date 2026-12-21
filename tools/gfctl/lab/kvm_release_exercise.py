#!/usr/bin/env python3
"""Public installed CLI/TUI + separate real SQLite/HTTPS witnesses, single fresh synthetic release matrix; never retries a write."""
import argparse,json,os,re,shlex,sys,time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
import kvm_installed_qualification as q
import kvm_release_media as media
from gfctl.contracts import digest
def need(v,why):
    if not v:raise ValueError(why)
def execute(a):
    s,proof,f,c,m=q.original(a);tool=m["tool_sha"];run=c["run"];boot=f["boot_id"];uuid=proof["vm_uuid"];vol=c["volume_id"]
    initial=q.m.readj(s/"bootstrap-terminal.json");imports=q.m.readj(s/"native-slots.json")
    need(initial["status"]=="installed" and initial["run_id"]==run and c["r4_release_lane"]=="isolated-qualification@1" and
         m["app_sha"]==media.REVISIONS[0] and imports["boot_id"]==boot and imports["vm_uuid"]==uuid and len(imports["slots"])==5,
         "full individually enrolled installation and native preloaded releases required")
    q.m.put(s/"native-release-started.json",q.m.raw({"boot_id":boot,"instance":c["instance"],"phase":"release-suite-may-have-started"}))
    root=s/"native-release-checkpoints";root.mkdir(mode=0o700)
    def client(words,raw=None,role="gfctl-operator"):
        need(role in ("gfctl-operator","gfctl-backup-operator"),"wrong scoped release or backup account")
        need(all(type(k) is str and re.fullmatch(r"[a-z0-9-]{1,80}",k) for k in words),"unmanaged CLI token")
        cmd="LC_ALL=C /usr/local/bin/gfctl-v2 --json "+" ".join(map(shlex.quote,words))+"; rc=$?; printf '\\nGFCTL_RC:%s\\n' \"$rc\""
        result=q.ssh(proof,s,role,cmd,stdin=raw,timeout=140)
        doc,sep,n=result.rpartition(b"\nGFCTL_RC:");need(sep and re.fullmatch(rb"[0-9]{1,3}\n",n),"not a public CLI response");return int(n),json.loads(doc)
    def observe(rev,mode):
        need(rev in media.REVISIONS and mode in ("read","one-write"),"unknown independent witness request")
        prog=q.m.cmd("git","show",tool+":tools/gfctl/lab/kvm_release_observe.py")
        return json.loads(q.ssh(proof,s,"gfctl-lab","sudo -n /usr/bin/python3 -IB - "+boot+" "+uuid+" "+rev+" "+mode,stdin=prog,timeout=120))
    def same(out,n,marker=None):
        need(out["ef_count"]==n and out["boot_id"]==boot and out["vm_uuid"]==uuid and out["volume_id"]==vol and out["integrity_ok"] is True and
             out["db_inode"]==f["db_inode"] and out["db_device"]==f["db_device"] and out["gif_sha256"]==f["gif_sha256"] and
             out["fk_count"]==0 and out["healthy"] is True,"independent installed state differs")
        if marker is not None:need(out["business_marker_count"]==1 and out["business_marker_id"]==marker,"previous committed GF row lost or substituted")
    def plan(which,old,new,pending):
        pc={"deploy":["deploy","plan"],"rollback":["rollback","plan"],"release-rehearse":["deploy","rehearse"]}[which]
        rc,p=client(pc);need(rc==0 and p["mode"]=="plan-only" and p["digest"]==digest(p["plan"]) and p["plan"]["action"]==which,"no canonical admitted release from installed client")
        t=p["plan"]["target"];need(t["from_release"]==old and t["release"]==new and t["release_eligible"] is False and
             t["qualification_lane"]=="isolated-qualification@1" and t["boot_id"]==boot and t["volume_id"]==vol and t["db_inode"]==f["db_inode"]
             and len(t["pending"])==pending and t["risk"] in (("A","A*") if pending else ("N",)),"wrong installed plan or migration count")
        return p
    receipts=[]
    def checkpoint(p):q.m.put(root/(str(len(receipts)).zfill(2)+".json"),q.m.raw(p));receipts.append(p)
    def act(n,which,old,new,pending,ui=False):
        p=plan(which,old,new,pending)
        if ui:
            import kvm_tui_release
            typed=kvm_tui_release.drive(s,proof,old,new,vol,p["plan"]["target"],request_prefix="r4-first-additive")
            q.m.put(s/"tui-release-terminal.json",q.m.raw(typed));look=typed["operation_id"]
        else:
            rid="r4-"+n+"-"+run
            ac={"deploy":["deploy","apply"],"rollback":["rollback","apply"],"release-rehearse":["deploy","rehearse"]}[which]
            q.m.put(s/("dispatch-"+rid+".json"),q.m.raw({"plan_sha256":p["digest"],"request_id":rid,"phase":"send-may-have-started"}))
            rc,res=client([*ac,"--request-id",rid,"--confirm",p["digest"]],q.m.raw(p))
            need(rc==0 and res.get("operation_id"),"release job acceptance not proved; do not send again");look=res["operation_id"]
        need(re.fullmatch(r"[a-f0-9]{32}",look),"no bounded real operation identity")
        due=time.monotonic()+540
        while time.monotonic()<due:
            rc,last=client(["ops","show",look]);need(rc in (0,7) and last.get("state")!="RECOVERY_REQUIRED","unresolved real release, no replay")
            if last.get("terminal"):break
            time.sleep(2)
        else:raise ValueError("release worker did not report a terminal result, no replay")
        need(rc==0 and last["state"]=="SUCCEEDED" and last["event"]["boot_id"]==boot,"no successful stock release terminal receipt")
        # Terminal events summarize; raw physical data below is the independent second channel.
        if not ui:need(last["request_id"]==rid,"returned terminal belongs to a different request")
        checkpoint({"entry":"real-ssh-textual" if ui else "actual-installed-cli","op":which,"from":old,"to":new,"pending":pending,
                    "operation":last["operation_id"],"request_id":last["request_id"],"terminal":last["state"],"boot_id":boot,
                    "plan_digest":"separate-actual-tui-plan" if ui else p["digest"]})
    r3,baseline,one,two,control=media.REVISIONS
    before=observe(r3,"read");same(before,90);need(before["business_marker_count"]==0,"not a pristine business dataset");checkpoint(before)
    def capture_original():
        # This is the distinct installed BACKUP-role service, not a release pre-migration clone.
        role="gfctl-backup-operator";rc,p=client(["backup","create"],role=role)
        if rc==3:
            checkpoint({"entry":"installed-backup","state":"preflight-refused-no-submission","code":rc});return None
        need(rc==0 and p["mode"]=="plan-only" and p["plan"]["action"]=="backup" and p["digest"]==digest(p["plan"]) and
             p["plan"]["target"]["source_identity"]["release"]==r3,"no independently bound original backup plan")
        req="r4-baseline-backup-"+run
        q.m.put(s/("dispatch-"+req+".json"),q.m.raw({"plan_sha256":p["digest"],"request_id":req,"phase":"send-may-have-started"}))
        rc,out=client(["backup","create","--request-id",req,"--confirm",p["digest"]],q.m.raw(p),role)
        need(rc==0 and re.fullmatch(r"[a-f0-9]{32}",str(out.get("operation_id"))),"no authenticated backup submission; do not retry")
        op=out["operation_id"];due=time.monotonic()+210
        while time.monotonic()<due:
            rc,last=client(["ops","show",op],role=role)
            if last.get("state") in ("SUCCEEDED","FAILED_NO_EFFECT","RECOVERY_REQUIRED","RECONCILED"):break
            need(rc in (0,7) and last.get("operation_id")==op,"backup attach/readback unavailable; do not retry");time.sleep(2)
        need(rc==0 and last["state"]=="SUCCEEDED" and last["request_id"]==req and last["event"]["boot_id"]==boot,"no durable exact original backup receipt")
        result=last["event"]["result"]
        need(result["stage"]=="CREATED" and re.fullmatch("gf-[0-9a-f]{32}",result["backup"]) and re.fullmatch("[0-9a-f]{64}",result["manifest_digest"])
             and result["offsite"] is False and result["restore_tested"] is False,"not a real sealed installed backup")
        evidence={"entry":"installed-backup","state":"captured-not-restored","original_release":r3,"backup_id":result["backup"],
                  "manifest_digest":result["manifest_digest"],"request_id":req,"operation_id":op,"boot_id":boot}
        checkpoint(evidence);return evidence
    original_backup=capture_original()
    act("baseline","deploy",r3,baseline,0);base=observe(baseline,"read");same(base,90);checkpoint(base)
    act("private","release-rehearse",baseline,one,1)
    unchanged=observe(baseline,"read");same(unchanged,90);need(unchanged["container_id"]==base["container_id"],"private rehearsal replaced the live writer");checkpoint(unchanged)
    act("first","deploy",baseline,one,1,ui=True)
    after=observe(one,"one-write");mark=after["business_marker_id"];same(after,91,mark);need(type(mark) is int and mark>0 and after["post_commit_tls_503_then_200"] is True,"no durable authorized GF canary after 503");checkpoint(after)
    act("second","deploy",one,two,1);after=observe(two,"read");same(after,92,mark);checkpoint(after)
    rc,blocked=client(["rollback","plan"]);need(rc==3 and "error" in blocked,"incompatible image was not refused at plan")
    after_block=observe(two,"read");same(after_block,92,mark);need(after_block["container_id"]==after["container_id"],"blocked rollback changed live writer")
    checkpoint({"entry":"incompatible-rollback-refused","rc":rc,"writer_unchanged":True,"marker":mark})
    act("control","deploy",two,control,0);fn=observe(control,"read");same(fn,92,mark);checkpoint(fn)
    act("compatible","rollback",control,two,0);back=observe(two,"read");same(back,92,mark);checkpoint(back)
    final={"format":"gfctl-native-public-release-chain/1","scope":"isolated per-guest release controller, not release CI or production readiness",
          "vm_uuid":uuid,"boot_id":boot,"tool_sha":tool,"input_set":c["r4_release_set_sha256"],"entrypoints":["installed-cli","actual-ssh-textual"],
          "slots":list(media.REVISIONS),"ef_counts":[90,90,91,92,92,92],"durable_GF_marker_id":mark,"original_gif_sha256":back["gif_sha256"],
          "installed_original_backup":original_backup,"incompatible_rollback_refused":True,"same_schema_image_only_rollback":True,"unchanged_db_inode":back["db_inode"],"checkpoints":receipts}
    q.m.put(s/"native-release-terminal.json",q.m.raw(final));return final
if __name__=="__main__":
    p=argparse.ArgumentParser()
    for n in ("state","qmp-proof","guest-facts"):p.add_argument("--"+n,required=True,type=Path)
    aa=p.parse_args();os.umask(0o077);print(json.dumps(execute(aa),sort_keys=True))
