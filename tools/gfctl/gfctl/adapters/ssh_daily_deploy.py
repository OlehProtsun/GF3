"""One confirmed daily release on a previously commissioned single host.

The external release signer and local observation are deliberately distinct:
the stock first-transition and old signed-profile route are unmodified. Nothing
in this module accepts a ref, host, command, checkout or token from the operator.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, asdict, is_dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import time

from gfctl.adapters import single_host_deploy as stock, ssh_daily_site as site
from gfctl.adapters.single_host_backup import open_controller
from gfctl.core.lab import Blocked

TRUST=Path("/etc/gfctl-v2/ssh-release-trust.json")
ENTRY=Path("/etc/profile.d/gfctl-ssh-entry.sh")


def enabled():
    # Invalid, dangling or partly removed enrollment remains on the fail-closed daily route.
    for path in (ENTRY,TRUST):
        try: path.lstat()
        except FileNotFoundError: continue
        return True
    return False


def require(ok,reason):
    site.need(ok,reason)


@dataclass(frozen=True)
class DailyReview:
    native: stock.Review
    body: bytes

    @property
    def plan(self):
        return self.native.plan

    @property
    def detail(self):
        return json.loads(self.body,object_pairs_hook=stock.pairs)


class DailyHold(Blocked):
    def __init__(self, step):
        super().__init__(step)
        self.step=step


@contextmanager
def _at(step):
    # Keep raw stderr, remote strings, private paths and release configuration out of the TUI.
    try: yield
    except DailyHold: raise
    except Exception as error: raise DailyHold(step) from error


def _consumer():
    from gfctl.adapters import ssh_release_consumer
    return ssh_release_consumer


def _source_gate(value):
    require(type(value) is dict and value.get("gate_id")=="gf3-single-host-release" and
            type(value.get("gate_version")) is int and value["gate_version"]==1 and
            stock.exact(value.get("target_sha"),40) and
            all(type(value.get(k)) is int and value[k]>0 for k in ("ci_run_id","ci_attempt")),
            "unrecognized-release-gate-contract")
    return value["target_sha"],value["ci_run_id"],value["ci_attempt"]


def _controller():
    ctrl=open_controller()
    # The native locked Control offers a candidate provider. ONLY this route chooses one:
    # an independent, hardcoded, revalidated release-contract consumer; no argv/env/source overrides.
    def candidate(target):
        values=_source_gate(_consumer().inspect_verified_release())
        require(target is None or target==values[0],"verified-release-gate-tip-changed")
        return values
    return type(ctrl)(candidate=candidate)


def _observed_state(prep,e):
    # Same existing stock site observations as maintenance_state, independently of CI's
    # mutable display/job names. The trusted external gate supplies *only* its verified run/attempt.
    target,run,attempt=_source_gate(e)
    r=prep.release;r.no_active_maintenance()
    before=prep.check_checkout()
    require(before!=target and prep.fetch_tip()==target,"wrong-tip-or-already-current")
    bundle,manifest=prep.active_release()
    require(manifest["sha"]==before,"checkout-and-physical-activation-disagree")
    approval=prep.read_approval()
    environment=prep.protected_file(r.ROOT/"deploy/.env")
    review=prep.protected_file(prep.MAINTENANCE_TOOLING_REVIEW) if os.path.lexists(prep.MAINTENANCE_TOOLING_REVIEW) else b""
    baseline=r.topology();prep.verify_health(before,baseline,approval[2])
    ids=tuple(r.container(n)["Id"] for n in ("gf3-app","nginx"))
    return (before,bundle,manifest,approval,environment,review,baseline,ids,
            prep.protected_file(bundle/"compose.json"),(run,attempt))


def _ci_only(prep, before, e):
    """Match only signed, independently reviewed test-control path transitions to real Git objects.

    An unchanged workflow is never an exemption and its name is immaterial. Authority
    and runtime paths cannot be converted into a CI-only change even by a malformed inventory.
    """
    r=prep.release;target=e["target_sha"];ci=e["ci_path"]
    require(type(ci) is str and re.fullmatch(r"\.github/workflows/[A-Za-z0-9][A-Za-z0-9_.-]{0,100}\.ya?ml",ci)
            and stock.exact(e.get("ci_blob_sha"),40)
            and r.git("ls-tree",target,"--",ci).strip()==f"100644 blob {e['ci_blob_sha']}\t{ci}",
            "unrecognized-ci-policy-path")
    # The consumer revalidates the signed inventory schema/namespace. Do not silently
    # permit an unreviewed .github policy file via native legacy app-path defaults.
    inv=e.get("ci_paths")
    if inv is not None:
        inv=_consumer().reviewed_paths(inv)
    rows={} if inv is None else {a["path"]:a for a in inv["entries"]}
    parts=r.git("diff","--raw","--no-abbrev","--no-renames","--no-ext-diff","-z",before,target,"--").split("\0")
    require(parts[-1]=="" and len(parts)%2==1,"malformed-release-diff")
    approved=set()
    for hdr,path in zip(parts[:-1:2],parts[1::2],strict=True):
        zero="0"*40
        row=rows.get(path)
        # Native application and migration classification remains in force below.
        # Unknown new .github controls (incl. CODEOWNERS/publisher policy) always HOLD.
        control=(path.lower().startswith((".github/","tools/gfctl/","frontend/scripts/ci-browser/"))
                 or re.fullmatch(r"FrontEnd/playwright[A-Za-z0-9_.-]*\.config\.ts",path) or path in rows)
        if not control: continue
        require(row is not None,"unreviewed-ci-or-authority-path")
        prev=row.get("previous_blob_sha")
        if row["state"]=="absent":
            want=f":100644 000000 {prev} {zero} D"
        elif prev is None:
            want=f":000000 100644 {zero} {row['blob_sha']} A"
        else:
            want=f":100644 100644 {prev} {row['blob_sha']} M"
        require(hdr==want,"reviewed-ci-before-after-or-mode-disagrees")
        approved.add(path)
    return frozenset(approved)


def _ordinary_changes(prep,before,target,ci):
    if not ci:
        prep.changed_paths(before,target)
        return
    parts=prep.release.git("diff","--raw","--no-abbrev","--no-renames","--no-ext-diff","-z",before,target,"--").split("\0")
    require(parts[-1]=="" and len(parts)%2==1,"malformed-release-diff")
    for hdr,path in zip(parts[:-1:2],parts[1::2],strict=True):
        require(bool(re.fullmatch(r":(?:000000|100644) (?:000000|100644) [a-f0-9]{40} [a-f0-9]{40} [AMD]",hdr))
                and (path in ci or not prep.critical_path(path)),"separate-maintenance-review-required")


def _evidence(value, native):
    require(type(value) is dict and value["target_sha"]==native["target"] and
            (value["ci_run_id"],value["ci_attempt"])==(native["ci"]["run"],native["ci"]["attempt"]),
            "canonical-ci-and-publisher-disagree")
    return value


def first_review(ctrl,gate,prep,e):
    r=prep.release; target=e["target_sha"]
    delta=prep.first_transition_delta(r.git,prep.FIRST_SOURCE,target)
    _,hooks=ctrl.reviewed_tools()
    for role,name in prep.FIRST_HOOKS.items():
        require(r.git("cat-file","blob",f"{target}:{name}").encode("utf-8","surrogateescape")==hooks[role],
                "first-transition-runtime-differs-from-installed-hook")
    raw=gate.sealed_read(r.STARTUP_ROOT/"first-transition.json",ctrl.uid,16384,private=True)
    sig=gate.sealed_read(r.STARTUP_ROOT/"first-transition.json.sig",ctrl.uid,8192)
    gate.verify_first_approval(raw,sig,uid=ctrl.uid)
    d=gate.decode(raw)
    machine=gate.sealed_read(ctrl.machine,ctrl.uid,64).strip()
    expect={**delta,"machine_sha256":site.sha(b"gf3-same-host-release-v1:"+machine),
            "ci":{"run":e["ci_run_id"],"attempt":e["ci_attempt"]},"issued":d["issued"],"expires":d["expires"]}
    require(type(d["issued"]) is type(d["expires"]) is int and 0<d["issued"]<=int(ctrl.now())<d["expires"]<=d["issued"]+86400
            and gate.canonical(expect)+b"\n"==raw and not os.path.lexists(r.STATE/prep.FIRST_USED),
            "first-approval-stale-spent-or-changed")
    return site.sha(raw),d["expires"]


def _facts(ctrl,prep,gate,evidence,seal):
    r=prep.release;target=evidence["target_sha"]
    reviewed=_observed_state(prep,evidence)
    from gfctl.adapters.ssh_rollback_continuity import verify_landed_rollback
    verify_landed_rollback(ctrl,prep,reviewed,target)
    before,_,_,_,_,review,baseline,*_=reviewed
    require(baseline[2]=="gf3-data","unrecognized-volume")
    require(tuple(reviewed[-1])==(evidence["ci_run_id"],evidence["ci_attempt"]) and
            r.git("rev-parse","--verify",target+"^{tree}").strip()==evidence["tree"],
            "release-source-or-ci-changed")
    r.git("merge-base","--is-ancestor",before,target)
    tool=r.maintenance_tool(target,Path(prep.__file__).absolute())
    old=tool.migration_ids(r.git,before);new=tool.migration_ids(r.git,target)
    if before==prep.FIRST_SOURCE:
        with _at("first"): first_review(ctrl,gate,prep,evidence)
        require(old==new,"first-transition-schema-must-not-change")
        cols=()
    elif old==new:
        _ordinary_changes(prep,before,target,_ci_only(prep,before,evidence))
        require(r.migration_fingerprint(r.ROOT,before)==r.migration_fingerprint(r.ROOT,target),
                "maintenance-needs-independent-review")
        cols=()
    else:
        with _at("migration"):
            ci=_ci_only(prep,before,evidence)
            if not ci:
                _,b,t,cols=prep.maintenance_changes(tool,before,target,review,True)
            else:
                bootstrap=tool.bootstrap_paths(r.git,before,target,review)
                _,b,t=tool.classify(r.git,before,target,lambda path:path in ci or path in bootstrap or not prep.critical_path(path,build_inputs=True))
                cols=tool.migration_plan(r.git,before,target,t[len(b):])
        require(b==old and t==new and new[:len(old)]==old and len(new)>len(old),"unsupported-migration-delta")
    db=r.maintenance_database(baseline[2])
    with _at("site"): ident=site.anchor(ctrl,gate,prep,db)
    if before!=prep.FIRST_SOURCE:
        spent=gate.decode(gate.sealed_read(r.STATE/prep.FIRST_USED,ctrl.uid,4096,private=True))
        history=ctrl.load()
        previous=history["requests"].get(spent.get("request"),{})
        require(spent.get("before")==prep.FIRST_SOURCE and previous.get("target")==spent.get("target") and
                previous.get("generation")==history["generation"] and previous.get("action")=="deploy" and
                previous.get("status")=="release-completed" and
                ("enrollment_sha256" not in spent or spent["enrollment_sha256"]==ident),
                "first-transaction-not-completed-on-this-site")
        r.git("merge-base","--is-ancestor",spent["target"],before)
    if seal:
        with _at("capacity"): site.reserve(r,db,tool)
        with _at("writer"): site.writer(r,db)
    return reviewed,tool,db,old,new,cols,ident


def _materialize(tool,source,dest):
    dest.mkdir(mode=0o700)
    import shutil
    shutil.copyfile(source/"SQLite.db",dest/"SQLite.db");(dest/"SQLite.db").chmod(0o600)
    tool.copy_media_snapshot(dest/"SQLite.db",source/tool.MEDIA_DIRECTORY,dest/tool.MEDIA_DIRECTORY,full=True)


def _media(tool,root):
    d=root/tool.MEDIA_DIRECTORY
    return {p.name:tool.digest_file(p) for p in d.iterdir()}


@contextmanager
def _proof_lease(r, request, evidence):
    """Fixed single pre-effect reservation. A process killed between create and cleanup cannot duplicate a clone."""
    require(stock.exact(request,32),"invalid-private-rehearsal-request")
    marker=r.STATE/"daily-preview-pending.json"
    base=r.STATE/("daily-preview-"+request)
    entry={"kind":"gf3-private-release-rehearsal/1","request":request,"directory":base.name,
           "container_label":"gf3.daily-proof="+request,"target":evidence["target_sha"]}
    require(not os.path.lexists(base),"existing-private-restore-directory")
    r.first_consume(marker,entry) # O_EXCL|O_NOFOLLOW, file fsync, parent fsync
    try:
        base.mkdir(mode=0o700)
        yield base
    finally:
        # Cleanup only after we proved every container for this request has gone.
        # Hard process death leaves the record and one bounded labelled set for inspection; never prune.
        remaining=r.command("docker","ps","-aq","--no-trunc","--filter","label="+entry["container_label"],timeout=20)
        require(not remaining.strip() and r.protected_json(marker)==entry,"orphaned-restore-rehearsal-needs-inspection")
        r.safe_path(base,private=True)
        import shutil
        shutil.rmtree(base)
        marker.unlink();fd=os.open(r.STATE,os.O_RDONLY|os.O_DIRECTORY)
        try: os.fsync(fd)
        finally: os.close(fd)


def _rehearse(ctrl,prep,gate,facts,image,base,request,image_evidence):
    reviewed,tool,db,old,new,cols,_=facts
    r=prep.release;before=gate._startup_catalog(db)
    incumbent=r.container("gf3-app")["Image"]
    compiled=site.catalog(r,image["release_image_id"],new,request)
    new_catalog=compiled["migrations"]
    history=hashlib.sha256(b"gfctl-sqlite-history-v1\0")
    for mid in new:
        raw=mid.encode("utf-8");history.update(len(raw).to_bytes(4,"big")+raw)
    e=image_evidence
    require(len(new)==e["ef_migration_count"] and history.hexdigest()==e["ef_history_sha256"] and
            site.sha(json.dumps(compiled,sort_keys=True,ensure_ascii=False,allow_nan=False,separators=(",",":")).encode("utf-8"))==e["ef_catalog_sha256"],
            "actual-compiled-catalog-differs-from-independent-release-gate")
    if reviewed[0]!=prep.FIRST_SOURCE:
        old_catalog=site.catalog(r,incumbent,old,request)["migrations"]
        require(new_catalog[:len(old_catalog)]==old_catalog,"existing-compiled-ef-prefix-changed")
    else:
        # Legacy v1 has no catalog command. Only the exact native same-migrations 13-path first bridge is admitted.
        require(old==new,"first-transition-schema-must-not-change")
    backup=base/"restore";backup.mkdir(mode=0o700)
    with _at("backup"):
        r.backup(backup,"gf3-data",db,tool)
        tool.verify_backup_bundle(backup)
    require(gate._startup_catalog(backup/"SQLite.db",fenced=True)==before,"restored-catalog-mismatch")
    src=backup
    if new!=old:
        probe=base/"migration";probe.mkdir(mode=0o700);data=probe/"data";_materialize(tool,src,data)
        start=int(time.time())
        site.clone_run(r,probe,image["release_image_id"],data,image,request,migrate=True)
        tool.checkpoint_for_read_only_health(data/"SQLite.db")
        tool.verify_migration(backup/"SQLite.db",data/"SQLite.db",old,new,cols,
                              migration_window=(start,int(time.time())))
        require(_media(tool,data)==_media(tool,backup),"rehearsed-migration-modified-media")
        src=data
    expected=gate._startup_catalog(src/"SQLite.db",fenced=True)
    proof={**image,"before_schema":before[0],"before_history":before[1],"schema":expected[0],
           "expected_history":expected[1],"release_tree":r.git("rev-parse",image["target"]+"^{tree}").strip(),
           "source_root":str(r.STARTUP_ROOT)}
    if reviewed[0]!=prep.FIRST_SOURCE:
        # Now that the expected SQL catalog is known, prove the actual v2 fenced
        # migration (or its same-schema verify-only return) on a fresh copy.
        probe=base/"enrolled-migration";probe.mkdir(mode=0o700)
        staged=probe/"data";_materialize(tool,backup,staged)
        start=int(time.time())
        site.clone_run(r,probe,image["release_image_id"],staged,proof,request,migrate=True,enrolled_migration=True)
        tool.checkpoint_for_read_only_health(staged/"SQLite.db")
        tool.verify_migration(backup/"SQLite.db",staged/"SQLite.db",old,new,cols,
                              migration_window=(start,int(time.time())))
        require(gate._startup_catalog(staged/"SQLite.db",fenced=True)==expected and
                _media(tool,staged)==_media(tool,backup),"enrolled-migration-catalog-or-media-differs")
        src=staged
    probe=base/"normal";probe.mkdir(mode=0o700);data=probe/"data";_materialize(tool,src,data)
    site.clone_run(r,probe,image["release_image_id"],data,proof,request)
    tool.checkpoint_for_read_only_health(data/"SQLite.db")
    # Confirm actual normal zero-argument startup did not change rows, EF, schema or media on the restored copy.
    tool.verify_migration(src/"SQLite.db",data/"SQLite.db",new,new,())
    require(_media(tool,data)==_media(tool,backup) and gate._startup_catalog(data/"SQLite.db",fenced=True)==expected,
            "normal-startup-changed-restored-data")
    tool.verify_backup_bundle(backup)
    require(gate._startup_catalog(db)==before,"live-schema-changed-during-copy")
    return proof


def plan(request):
    with _at("owner"):
        stock._retained_view()
        ctrl=_controller()
    with _at("release"):
        remote=_consumer()
        e=remote.inspect_verified_release()
    with ctrl.app_locks() as fds:
        ctrl._app_locks_held(fds)
        data=ctrl.load()
        require(data["owner"]=="v2" and data["active"] is None,"owner-not-idle")
        ctrl.maintenance_idle()
        prep=ctrl.stock_preparer(); gate=prep.release.same_host_module()
        with _at("site"): facts=_facts(ctrl,prep,gate,e,True)
        with _at("restore"), _proof_lease(prep.release,request,e) as base:
            with _at("registry"):
                require(remote.stage_verified_image(e)==e,"registry-release-changed")
                image=site.image_profile(prep.release,e)
                require(image["rootfs_sha256"]==e["rootfs_sha256"],"local-layer-chain-differs-from-attestation")
            proof=_rehearse(ctrl,prep,gate,facts,image,base,request,e)
        with _at("site"): fresh=_facts(ctrl,prep,gate,e,True)
        require(fresh[0]==facts[0] and fresh[2:5]==facts[2:5] and fresh[-1]==facts[-1] and
                (asdict(fresh[5]) if is_dataclass(fresh[5]) else fresh[5])==
                (asdict(facts[5]) if is_dataclass(facts[5]) else facts[5]) and remote.inspect_verified_release()==e,
                "state-changed-during-restore")
        # The 5 minute confirmation clock starts AFTER the potentially lengthy rehearsal.
        doc=ctrl.plan(ctrl.load(),"deploy",request,e["target_sha"])
        _evidence(e,doc)
        body=stock.canonical(doc)
        native=stock.reviewed_plan({"plan":doc,"confirmation":hashlib.sha256(body).hexdigest()},request,int(time.time()))
        require(doc["ledger_sha256"]==gate.digest(data),"ownership-ledger-changed")
        detail={"release":e,"proof":proof,"before":facts[0][0],"review":prep.review_digest(facts[0]),
                "anchor":facts[-1],"first_grant":first_review(ctrl,gate,prep,e)[0] if facts[0][0]==prep.FIRST_SOURCE else None,"pending":list(facts[4][len(facts[3]):])}
        return DailyReview(native,stock.canonical(detail))


@contextmanager
def _admitted_startup(ctrl,prep,gate,fds,native,detail,db):
    # Alternate purpose-specific producer for the stock engine's scoped startup callback.
    # No caller-supplied profile path, signature flag, key, environment variable or daemon.
    r=prep.release;p=detail["proof"]
    require(r._CURRENT_STARTUP.get() is None,"conflicting-managed-startup-context")
    site_sha=site.sha(stock.canonical({"request":native.plan["request"],"approval":native.approval,
                                      "detail":site.sha(stock.canonical(detail))}))
    def read(stage):
        before=stage in ("before","fenced-before")
        require(stage in ("before","fenced-before","after","fenced-after"),"unknown-stock-startup-stage")
        ctrl._app_locks_held(fds)
        state,row=ctrl._owned(native.plan["request"])
        require(row["action"]=="deploy" and row["approval"]==native.approval and
                row["target"]==p["target"]==native.plan["target"] and state["owner"]=="v2" and
                row["generation"]==state["generation"] and row["status"] in ("running","live-intent") and
                row.get("ingress_sha256")==ctrl.current_v2_ingress() and
                r.git("rev-parse","HEAD").strip() in ((detail["before"],) if before else (detail["before"],p["target"])) and
                site.anchor(ctrl,gate,prep,db)==detail["anchor"] and r.maintenance_database("gf3-data")==db,
                "commissioned-site-or-request-changed")
        expected=(p["before_schema"],p["before_history"]) if before else (p["schema"],p["expected_history"])
        require(gate._startup_catalog(db,fenced=stage.startswith("fenced-"))==expected,"live-ef-or-schema-changed")
        return {**p,"site_sha256":site_sha}
    read("before")
    token=r._CURRENT_STARTUP.set(read)
    try: yield
    finally: r._CURRENT_STARTUP.reset(token)


class _PriorHealthy(Exception):
    """Native recovery must be independently reobserved before releasing the request lease."""


def _previous_healthy(r,prep,journal,before,target,prior,baseline,pin,original_id):
    require(not os.path.lexists(r.STATE/"maintenance-active.json")
            and r.active_bundle()==prior and r.git("rev-parse","HEAD").strip()==before,
            "prior-release-unproven")
    row=r.protected_json(journal.bundle/"transaction.json")
    require(row["phase"]=="RECOVERED" and row["before"]==before and row["target"]==target
            and r.container("gf3-app")["Image"]==original_id,"unexpected-recovered-release")
    prep.verify_health(before,baseline,pin)


class _EqualSchemaRecovery:
    """Narrow extension: existing DB may reopen instead of replace; never after WRITES_MAY_RESUME.

    Delegate ordinary transitions to the stock Journal. Exactly once, after a fresh
    full-data witness, permit VERIFYING/ACTIVATING_GIT -> RECOVERY_READY. Do not invent
    a RESTORING event or copy/replace the actual database, WAL, SHM, media or marker.
    """
    def __init__(self, tool, journal, release, before, previous_active, ids):
        self.tool,self.native,self.r,self.before,self.previous,self.ids=tool,journal,release,before,previous_active,ids
        self.witness=None
    def __getattr__(self,name): return getattr(self.native,name)
    def advance(self,phase,**fields):
        if self.witness is None:
            return self.native.advance(phase,**fields)
        require(phase=="RECOVERY_READY" and not fields,"unexpected-equal-schema-recovery-transition")
        record,verify=self.witness
        verify()
        self.native.write({**record,"phase":"RECOVERY_READY","failed_in":record["phase"],
                           "database_restored":False,"recovery":"verified-existing-data/no-replacement"})
        self.witness=None
    def verify_existing(self,db,bundle,metadata,quiet,consume_restore,expected_stamp=None,record_progress=None):
        state=self.native.read(); m=self.tool;r=self.r
        require(bundle==self.native.bundle and self.witness is None and state["phase"] in
                ("MIGRATING","VERIFYING","ACTIVATING_GIT") and state.get("mode")=="gf3-ssh-equal-schema/1"
                and state["writes_may_resume"] is False and state["before"]==self.before
                and state["volume"]=="gf3-data" and metadata==state["backup"] and tuple(metadata["history"])==self.ids,
                "same-schema-recovery-not-provable")
        def verify():
            quiet()
            p=r.startup_proof("fenced-before")
            require(p is not None and p["schema"]==p["before_schema"] and p["before_history"]==p["expected_history"]
                    and r.git("rev-parse","HEAD").strip()==self.before and r.active_bundle()==self.previous
                    and r.maintenance_database("gf3-data")==db and self.native.read()==state
                    and m.database_stamp(db)==expected_stamp and expected_stamp[db.name][:2]==metadata["source"][db.name][:2]
                    and m.media_stamp(db.parent/m.MEDIA_DIRECTORY)==metadata["media_stamp"],
                    "same-schema-recovery-drift")
        verify()
        backup=m.verify_final_backup(bundle,metadata)
        m.verify_migration(backup,db,self.ids,self.ids,())
        verify()
        self.witness=(state,verify)


class _NoDbReplacement:
    def __init__(self, tool, recovery=None): self._tool,self._recovery=tool,recovery
    def __getattr__(self,name): return getattr(self._tool,name)
    def restore_database(self,*args,**kwargs):
        if self._recovery is None: raise self._tool.MaintenanceError("same-schema recovery may not replace the live database")
        return self._recovery.verify_existing(*args,**kwargs)


def _cutover(ctrl,gate,prep,fds,review,detail,facts,remote):
    r=prep.release;state,tool,db,old,new,cols,anchor=facts
    before,_,_,approval,env,_,baseline,*_=state
    target=detail["release"]["target_sha"]; request=review.plan["request"]
    original_id=r.container("gf3-app")["Image"]
    require(before==detail["before"] and anchor==detail["anchor"] and
            list(new[len(old):])==detail["pending"] and prep.review_digest(state)==detail["review"] and
            site.image_profile(r,detail["release"])=={k:detail["proof"][k] for k in
            ("target","release_image_id","platform_digest","config_digest","id_semantics","rootfs_sha256")},
            "reviewed-image-migration-or-health-changed")
    with _admitted_startup(ctrl,prep,gate,fds,review.native,detail,db):
        # Preflight and a newly measured backup must both pass while the incumbent serves traffic.
        with prep.candidate(target,env) as work:
            with r.lock(r.RUNTIME/"state/guard.lock"):
                r.preflight(work,target,baseline)
        with tempfile.TemporaryDirectory(prefix="daily-recheck-",dir=r.STATE) as td:
            r.backup(Path(td),"gf3-data",db,tool); tool.verify_backup_bundle(Path(td))
        first=before==prep.FIRST_SOURCE
        # Stage all candidate, rollback and config files BEFORE admitting the first live effect.
        bundle=Path(tempfile.mkdtemp(prefix=f"maintenance-{target[:12]}-",dir=r.STATE))
        candidate=Path(tempfile.mkdtemp(prefix=f"release-{target[:12]}-",dir=r.STATE))
        prev=Path(tempfile.mkdtemp(prefix="rollback-",dir=r.STATE))
        with prep.candidate(target,env) as work:
            r.stage_bundle(candidate,work,baseline[1],baseline[2],approval[2],detail["proof"]["release_image_id"])
        r.snapshot(prev,baseline[2]); r.store(prev/"baseline.json",baseline);r.store(prev/"release.json",{"sha":before})
        r.store(candidate/"release.json",{"sha":target,"previous":str(prev),"baseline":baseline,"maintenance":str(bundle)})
        r.nginx_test(prev);r.verify_web(prev)
        r.command("nft","-c","-f","-",data=r.fence_rules(baseline))
        r.store(bundle/"daily-review.json",{"kind":"gf3-ssh-daily-consent/1","native":review.native.approval,
                "request":request,"details_sha256":site.sha(review.body),"before":before,"target":target,
                "digest":detail["release"]["platform_digest"],"restore_verified":True,
                "source_image":original_id,"source_bundle":str(state[1]),"source_db":site.node(db),
                "before_schema":detail["proof"]["before_schema"],"before_history":detail["proof"]["before_history"]})
        tool.sync_dir(bundle)
        from gfctl.adapters import ssh_managed_site
        ssh_managed_site.prepare(ctrl,prep,fds,review.native,detail,candidate,bundle,state)
        require(_observed_state(prep,detail["release"])==state and
                remote.inspect_verified_release()==detail["release"] and
                int(ctrl.now())<review.plan["expires"],"expired-or-changed-before-effects")
        stock._retained_view()
        site.reserve(r,db,tool); site.writer(r,db)
        r.verify_profile_image(r.startup_proof("before"))
        if first:
            grant,until=prep.first_transition_grant(before,target,state[-1],ctrl,gate,request)
            require(grant==detail["first_grant"] and int(ctrl.now())<until,"first-approval-changed")
        ctrl.effect(request,fds[1],target,prepare_fd=fds[0])
        journal=tool.Journal(r.STATE,bundle,r.store)
        mode={}
        if first:
            require(int(ctrl.now())<min(until,review.plan["expires"]),"first-grant-expired-before-spend")
            r.first_consume(r.STATE/prep.FIRST_USED,{"request":request,"before":before,"target":target,
                  "grant_sha256":grant,"ci":list(state[-1]),"transaction":bundle.name,
                  "enrollment_sha256":anchor})
            mode={"mode":prep.FIRST_KIND}
        if old==new and not first:
            mode={"mode":"gf3-ssh-equal-schema/1"}
        journal.begin({**mode,"before":before,"target":target,"volume":baseline[2],"previous":str(prev),
                       "candidate":str(candidate),"image":detail["proof"]["release_image_id"]})
        prep.approve(approval,target)
        # No-schema daily still uses the real fence and last-writer full backup.
        # With an already verified target schema, the native v2 runner returns from
        # VerifyAsync without issuing a migration. Never replace an unchanged DB.
        use_tool=tool
        if old==new and not first:
            journal=_EqualSchemaRecovery(tool,journal,r,before,state[1],old)
            use_tool=_NoDbReplacement(tool,journal)
        try:
            r.maintenance_cutover(use_tool,journal,candidate,prev,before,target,baseline,old,new,cols,first_same_schema=first)
        except r.ReleaseError:
            _previous_healthy(r,prep,journal,before,target,state[1],baseline,approval[2],original_id)
            raise _PriorHealthy(bundle) from None
        prep.verify_health(target,baseline,approval[2])
        r.verify_profile_image(r.startup_proof("after"))
        active=r.container("gf3-app")
        require(active["Image"]==detail["proof"]["release_image_id"] and active["Config"]["Labels"].get(
                "org.opencontainers.image.revision")==target,"post-cutover-running-image-mismatch")
        ssh_managed_site.seal(ctrl,prep,fds,review.native,detail,candidate,bundle)


def apply(review):
    """Called ONLY for the same object returned by the one SSH confirmation. Never replays an effect."""
    require(type(review) is DailyReview,"unrecognized-daily-plan")
    stock._retained_view();ctrl=_controller()
    native=review.native;doc=native.plan;request=doc["request"];detail=review.detail
    stock.reviewed_plan({"plan":doc,"confirmation":native.approval},request,int(ctrl.now()))
    remote=_consumer()
    require(remote.inspect_verified_release()==_evidence(detail["release"],doc),"release-changed-before-apply")
    with ctrl.app_locks() as fds:
        created,row=ctrl.apply("deploy",request,doc["issued"],native.approval,target=doc["target"],prepare_fd=fds[0],deploy_fd=fds[1])
        if not created: return row["status"]
        ok=False;recovered=False
        try:
            prep=ctrl.stock_preparer();gate=prep.release.same_host_module()
            facts=_facts(ctrl,prep,gate,detail["release"],True)
            _cutover(ctrl,gate,prep,fds,review,detail,facts,remote)
            ok=True
        except _PriorHealthy as landed:
            # Native gate re-proves the whole recovered terminal state from its own sealed files.
            row=ctrl.finish_recovered(request,landed.args[0],fds=fds)
            recovered=True
        finally:
            # Unknown or partially executed requests remain reserved across SSH loss and reboot.
            if not recovered: row=ctrl.finish(request,fds[1],success=ok)
        return row["status"]
