"""Isolated ordinary-release rehearsal, deliberately separate from production authority.

Only this LAB branch may create local synthetic child commits and copied fixtures.
The native engine and exact installed Textual kit are unchanged from LAB7.
"""
import contextlib, json, os, re, shutil, sqlite3, stat, subprocess as sp
from pathlib import Path
import native as n
import prepare_images as p
from primary_network import primary_network_witness
from compile_diagnostic import observe_compile

ORDINARY=("next","next2")
ASSETS={"next":p.ASSET,"next2":"FrontEnd/public/gfctl-daily-b-lab.txt"}
PREVIOUS={"next":"v2","next2":"next"}
REF="refs/heads/codex/gf3-single-server-simplified-lab-1225"

def exact_ordinary(repo, previous, target, slot):
    n.need(slot in ORDINARY and all(re.fullmatch(r"[a-f0-9]{40}",v) for v in (previous,target)) and previous!=target,
           "expected one exact isolated ordinary child")
    n.need(p.git(repo,"rev-parse",target+"^")==previous and
           p.git(repo,"diff","--name-status","--no-renames",previous,target,"--")=="A\t"+ASSETS[slot] and
           p.git(repo,"rev-parse",previous+":DataAccessLayer/Migrations")==p.git(repo,"rev-parse",target+":DataAccessLayer/Migrations")==p.MIGRATIONS,
           "ordinary rehearsal must be exactly one new inert asset, no EF or tool changes")
    return p.git(repo,"rev-parse",target+"^{tree}")

def make_second(repo, first, path):
    n.need(not path.exists() and re.fullmatch(r"[a-f0-9]{40}",first),"expected unique second child workspace")
    n.cmd("git","-c","safe.directory="+str(repo),"-C",repo,"worktree","add","--detach",path,first)
    a=path/ASSETS["next2"]
    n.need(not a.exists() and a.parent.is_dir() and not a.parent.is_symlink(),"unexpected second asset")
    with a.open("xb") as f:f.write(b"Disposable second ordinary GF3 release. No product features or migration.\n")
    env={**os.environ,"GIT_AUTHOR_DATE":"2026-12-25T10:00:00Z","GIT_COMMITTER_DATE":"2026-12-25T10:00:00Z"}
    git=("git","-c","safe.directory="+str(path),"-C",path,"-c","core.hooksPath=/dev/null")
    n.cmd(*git,"add","--",ASSETS["next2"])
    n.cmd(*git,"-c","user.name=GF3 Isolated LAB","-c","user.email=lab@example.invalid",
          "commit","--no-gpg-sign","-m","Exercise a second ordinary asset-only successor in the isolated lab",env=env)
    target=p.git(path,"rev-parse","HEAD");exact_ordinary(path,first,target,"next2")
    n.need(not p.git(path,"status","--porcelain"),"ordinary child checkout is dirty")
    return target

def restore_fixture(slot, out):
    """Actual stock referenced SQLite/media snapshot, fresh restore, and no source mutation proof."""
    n.runtime_source();n.need(slot in ORDINARY and not out.exists() and out.parent==n.R,"not a private synthetic restore root")
    r,_,c=n.modules();src=n.volume();db=src/"SQLite.db"
    current=n.localgit("rev-parse","HEAD");n.need(current==n.subject(PREVIOUS[slot])["revision"],"wrong qualification predecessor")
    before=n.database_basis();physical=n.describe(db),n.describe(src)
    tool=r.maintenance_tool(current,n.BIN/"gf3_prepare_release.py");ids=tuple(n.data(n.META)["ids"])
    n.mkdir(out);bundle=out/"snapshot";n.mkdir(bundle)
    snap=bundle/"SQLite.db"
    tool.snapshot(db,snap,ids,quiesced=False)
    media=tool.copy_media_snapshot(snap,src/"communication-gifs",bundle/"communication-gifs",full=False)
    tool.checkpoint_for_read_only_health(snap)
    manifest=tool._write_backup_manifest(bundle,snap,media,"referenced")
    tool.verify_backup_bundle(bundle)
    def sealed_copy(dbp):
        # Only the disposable snapshot/copy. No service data or live journal is checkpointed here.
        tool.checkpoint_for_read_only_health(dbp)
        n.need(tool.digest_file(dbp)==manifest["database"]["sha256"] and all(not os.path.lexists(dbp.with_name(dbp.name+suffix))
               for suffix in ("-wal","-shm","-journal")),"private verified database was not standalone")
    sealed_copy(snap)
    restored=out/"restored";shutil.copytree(bundle,restored,symlinks=False)
    for old in (bundle,*bundle.rglob("*")):
        new=restored/old.relative_to(bundle);info=old.lstat()
        n.need(stat.S_ISDIR(info.st_mode) or (stat.S_ISREG(info.st_mode) and info.st_nlink==1),"unsafe source copy type")
        os.chown(new,info.st_uid,info.st_gid);os.chmod(new,stat.S_IMODE(info.st_mode))
        n.need(n.describe(old)!=n.describe(new),"restored data aliases snapshot")
    tool.verify_backup_bundle(restored)
    with contextlib.closing(sqlite3.connect((restored/"SQLite.db").as_uri()+"?mode=ro",uri=True)) as verify:tool.verify(verify,ids)
    sealed_copy(restored/"SQLite.db")
    fingerprints=list(c._startup_catalog(db))
    n.need(list(c._startup_catalog(restored/"SQLite.db",fenced=True))==fingerprints and n.database_basis()==before
           and physical==(n.describe(db),n.describe(src)),"synthetic copied fixture or live source changed")
    n.append("publisher-restored-fixture",slot=slot,schema=fingerprints[0],history=fingerprints[1],
             source_image=n.subject(PREVIOUS[slot])["image"],backup_verified=True,restore_verified=True,
             media_count=len(media),db_inode_distinct=n.describe(restored/"SQLite.db")!=n.describe(db),source_unchanged=True)
    return restored

def assert_first_spend_and_kit(completed):
    n.wire();_,pp,_=n.modules();used=n.STATE/pp.FIRST_USED
    saved=n.data(n.R/"spent-once.json");n.need(saved=={"inode":n.describe(used),"sha":n.digest(used.read_bytes()),"tools_and_roles":n.alias_snapshot()},
                                               "first grant, tool or enrolled roles changed")
    st=n.CTX["ctrl"].load()
    rows=[v for v in st["requests"].values() if v["action"]=="deploy"]
    n.need(st["owner"]=="v2" and st["generation"]==1 and st["active"] is None and len(rows)==completed and
           all(v["status"]=="release-completed" for v in rows),"controller is not at exact idle completed revision")

def retained_mismatch_negative(site_observe):
    """Retained-image recovery is not a managed [X] Git rollback. Do not repair it here."""
    n.runtime_source();n.wire();r,pp,c=n.modules();n.need(n.phase()=="next2","not the second ordinary child")
    assert_first_spend_and_kit(3);a,b=(n.subject(slot) for slot in ORDINARY)
    before=n.database_basis();ledger=n.CTX["ctrl"].load()
    n.need(before["messages"]==3 and len(before["media"])==3 and len(before["ef"])==90 and before["checks"]==["ok",0],"not the three protected synthetic messages/GIFs and EF90 baseline")
    bundle=Path(n.data(r.active_bundle()/"release.json")["previous"])
    n.need(bundle.parent==n.STATE and n.data(bundle/"release.json")["sha"]==a["revision"],"wrong retained image bundle")
    from gfctl.adapters.single_host_rollback import git_pair
    n.need(git_pair(r.git,b["revision"],a["revision"],b["tree"],a["tree"])==[ASSETS["next2"]],
           "not a verified asset-only retained pair")
    with n.CTX["ctrl"].app_locks():
        n.need(n.CTX["ctrl"].load()["active"] is None and n.CTX["ctrl"].current_v2_ingress() and n.database_basis()==before,
               "retained image recovery input changed")
        r.perform(__import__("types").SimpleNamespace(action="rollback",bundle=bundle))
    def physical():
        return (n.localgit("rev-parse","HEAD"),n.data(r.active_bundle()/"release.json")["sha"],r.container("gf3-app")["Image"],
                r.container("gf3-app")["Id"],r.container("nginx")["Id"],n.database_basis())
    recovered=physical()
    n.need(recovered[0]==b["revision"] and recovered[1]==a["revision"] and recovered[2]==a["image"] and recovered[5]==before,
           "retained recovery changed Git or data or selected wrong image")
    try:
        # Exact stock ordinary preparation as [11] calls it. This must fail before CI or release engine.
        pp.prepare_ordinary(True,b["revision"],b["revision"],expected_ci=tuple(n.m_ci()))
    except r.ReleaseError as e:n.need("Git HEAD differs from the active release" in str(e),"unexpected mismatch refusal")
    else:raise ValueError("stock ordinary prepare accepted divergent HEAD and active release")
    # The real stock workload and installed TUI review path must refuse too, before confirmation or a request row.
    import secrets
    try:n.CTX["sd"].plan(secrets.token_hex(16))
    except c.Refused as e:n.need("existing stock GF3 checkout" in str(e),"unexpected installed review refusal")
    else:raise ValueError("installed [11] review admitted a divergent release")
    # Independent site observer must refuse before an owner profile can be generated/signed.
    site_observe(n.REG/"qualification.json",n.REG/"qualification.json.sig",expect_divergence=True)
    n.need(physical()==recovered and n.CTX["ctrl"].load()==ledger,"divergence refusal changed host effects")
    n.append("retained-image-divergence-refused",head=recovered[0],manifest=recovered[1],image=recovered[2],
             stock_prepare_refused=True,installed_review_refused=True,site_observer_refused=True,no_effect=True,data_unchanged=True,
             note="emergency retained bundle; not managed [X] or stock Git reconciliation")

def publisher():
    # Support files are exact reviewed source copies, pinned by SHA256 in the hosted entry.
    import sys
    d=n.HERE/"daily_support"
    n.need(d.is_dir() and not d.is_symlink(),"missing reviewed daily support")
    sys.path.insert(0,str(d))
    import publisher_image
    return publisher_image

def stage_publisher_subject(checkout, revision, tool, work, slot):
    """Build only once and load only in a clean secondary engine; primary site stays absent."""
    import tempfile
    n.need(slot in ORDINARY and tool.is_dir() and re.fullmatch(r"[a-f0-9]{40}",revision),"not a fixed ordinary publisher subject")
    pub=publisher()
    tree=p.git(checkout,"rev-parse","HEAD^{tree}")
    out=work/("publisher-"+slot)
    p.need(not out.exists(),"publisher output must be new")
    pub.build_once(checkout,revision,out,tool=tool,expected_tree=tree,builder_name="gf3-first-lab-builder",scope="isolated-lab")
    artifact=n.data(out/"image.json")
    with tempfile.TemporaryDirectory(prefix="gf3ds-") as scratch:
        with pub.fresh_daemon(Path(scratch)) as (sock,data_root):
            private_umask_receipt(pub,sock)
            loaded=pub.load_exact(out,sock,tool=tool,data_root=data_root)
            with observe_compile(p,"sp",sock=sock,data_root=data_root,identity=loaded,phase="first-clean-import",slot=slot,work=work):
                raw=p.current_catalog_raw(loaded["release_image_id"],socket=sock)
    subject={ "revision":revision,"tree":tree,"image":loaded["release_image_id"],"config":loaded["config_digest"],
              "platform":loaded["platform_digest"],"semantics":loaded["id_semantics"],"layers":loaded["rootfs_sha256"],
              "archive_sha256":artifact["archive_sha256"] }
    n.need(artifact["target"]==revision and artifact["release_tree"]==tree and
           sp.run(["docker","image","inspect",subject["image"]],capture_output=True,timeout=10).returncode!=0,
           "publisher target already exists on the site or source does not match")
    (work/("catalog-"+slot+".json")).write_bytes(raw)
    return subject


def owner_modules():
    support=n.HERE/"daily_support"
    return (n.mod("daily_admission_under_lab",support/"daily-admission.py"),
            n.mod("daily_site_under_lab",support/"daily-site-observe.py"))

def observed_site(qpath,sigpath,*,expect_divergence=False):
    """Same read-only stock observer core as the public SSH source, synthetic endpoint only."""
    n.wire();_,_,c=n.modules();control=n.CTX["ctrl"];_,site=owner_modules()
    # Existing LAB-only controller scope; these fixed fixture paths already bind the stock gate.
    c.STARTUP_ROOT=n.REG;c.STARTUP_DB=n.volume()/"SQLite.db";c.STARTUP_KEY=n.TRUST/"startup-profile"
    if not expect_divergence:return site.observe(c,control,qpath.read_bytes(),sigpath.read_bytes())
    q=n.data(qpath)
    for act in (lambda:site.incumbent(c,control,q["before"],q["target"]),
                lambda:site.observe(c,control,qpath.read_bytes(),sigpath.read_bytes())):
        try:act()
        except (ValueError,c.Refused) as exc:n.need(("checkout/active release mismatch" in str(exc) or "existing stock GF3 checkout" in str(exc)),"site refusal was not the actual divergence")
        else:raise ValueError("site accepted a divergent Git/active release")

def publisher_normal_refusal(exc):
    """Bounded diagnostic, never raw subprocess stderr, exception text, paths or DB content."""
    known=("ValueError","KeyError","TypeError","OSError","PermissionError","FileNotFoundError",
           "TimeoutExpired","OperationalError","DatabaseError","IntegrityError","JSONDecodeError","Refused","ReleaseError")
    reason=type(exc).__name__ if type(exc).__name__ in known else "other"
    category="other-normal-refusal";rc=None
    if type(exc) is ValueError:
        messages={
            "missing normal image config":"image-config-missing",
            "normal image entrypoint or default command is not exact zero-argument GF3":"image-command-mismatch",
            "missing normal container config":"container-config-missing",
            "normal container command, user or network differs":"container-command-user-network-mismatch",
            "unknown private normal probe marker scope":"marker-scope-mismatch",
            "synthetic enrollment marker identity or mode differs":"marker-identity-mode-mismatch",
            "unexpected new fixture container":"container-identity-mismatch",
            "probe is not owned disposable container":"container-ownership-mismatch",
            "unexpected normal startup arguments, network or mounts":"container-mount-network-mismatch",
            "actual normal verify-only app did not return healthy SQLite":"normal-health-refused",
            "normal application did not exit gracefully":"normal-exit-refused",
            "source or protected data/schema drifted during normal startup":"protected-data-drift",
            "same OCI disappeared or changed":"archive-identity-mismatch",
            "new compiled migration catalog differs; no ordinary same-schema qualification":"compiled-baseline-mismatch",
            "unexpected compiled EF catalog":"compiled-catalog-refused",
            "invalid exact compiled migrations":"compiled-catalog-refused",
            "unexpected compiled EF output budget":"compiled-catalog-refused",
            "pending or differing schema/history; ordinary verify-only not allowed":"restored-schema-history-mismatch",
            "source restore is not a standalone checkpointed database":"restored-source-sidecars",
            "restored database integrity failed":"restored-integrity-refused",
            "restored database foreign key errors":"restored-integrity-refused",
            "independent restored copy diverged":"restored-copy-mismatch",
            "unresolved rollback journal":"restored-source-sidecars",
            "missing locally qualified image":"image-identity-mismatch"}
        detail=str(exc)
        category=messages.get(detail,category)
        match=re.fullmatch(r"docker --host failed \(rc=(-?[0-9]{1,3})\); no positive observation",detail)
        if match and -255<=int(match[1])<=255:category="docker-command-refused";rc=int(match[1])
    elif reason=="KeyError":category="required-inspection-field-missing"
    elif reason=="TimeoutExpired":category="command-timeout"
    return {"exception":reason,"category":category,"returncode":rc}


def publisher_normal_readiness(obs):
    """Emit only the already verified fixed normal observation, not a local replacement for it."""
    expected={"argv_count":0,"network":"none","actual_exit_code":0,"http_status":200,"can_connect":True,
              "integrity_ok":True,"foreign_key_errors":0,"source_unchanged":True,"db_inode_unchanged":True,"media_unchanged":True}
    normal=obs.get("normal") if type(obs) is dict else None
    n.need(type(normal) is dict and set(normal)==set(expected) and
           all(type(normal[k]) is type(v) and normal[k]==v for k,v in expected.items()),"actual normal evidence incomplete")
    return normal.copy()


def seal_daily(slot):
    """Actual publisher and owner-document derivation; disposable role keys stay in the LAB."""
    import tempfile,time
    n.runtime_source();n.wire();n.need(slot==n.phase() and slot in ORDINARY,"wrong ordinary slot")
    r,_,c=n.modules();control=n.CTX["ctrl"];admission,site=owner_modules()
    paths=n.data(n.R/"daily-paths.json");work,tool=map(Path,(paths["work"],paths["tool"]))
    n.need(work.is_dir() and tool.is_dir() and paths["kind"]=="isolated-daily-workspace/1","unknown publisher workspace")
    before=n.subject(PREVIOUS[slot]);target=n.subject(slot)
    # First prove the idle exact incumbent with the known LAB-only candidate provider.
    c.STARTUP_ROOT=n.REG;c.STARTUP_DB=n.volume()/"SQLite.db";c.STARTUP_KEY=n.TRUST/"startup-profile"
    incumbent=site.incumbent(c,control,before["revision"],target["revision"])
    n.need(incumbent["before"]==before["revision"] and incumbent["target"]==target["revision"] and
           incumbent["ci"]==dict(zip(("run","attempt"),n.m_ci())),"incorrect fixture incumbent")
    basis=n.database_basis()
    restored=restore_fixture(slot,n.R/("publisher-restore-"+slot))
    pub=publisher();out=work/("publisher-"+slot);previous_raw=work/("catalog-"+PREVIOUS[slot]+".json")
    # Also extract the actual current active image again; a stored prior catalog alone is insufficient.
    n.need(json.loads(p.current_catalog_raw(before["image"]))==json.loads(previous_raw.read_bytes()),"current compiled baseline image no longer matches")
    # No canonical grants/issuer shortcuts: this is the hosted LAB gate, using the *same* private
    # receiver lease/cleanup as the owner. Reuse one root (but never a daemon/store) across both real releases.
    pub.scope_guard("isolated-lab");n.need(os.geteuid()==0 and os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted" and
        os.environ.get("GITHUB_REF")==REF,"not the isolated two-release hosted rehearsal")
    receiver_root=n.R/"daily-receivers"
    if slot=="next":receiver_root.mkdir(mode=0o700)
    n.need(receiver_root.resolve(strict=True)==receiver_root and receiver_root.stat().st_uid==0 and
        receiver_root.stat().st_mode&0o777==0o700 and not list(receiver_root.iterdir()),"receiver root not private and empty before release")
    with pub._receiver_lease(receiver_root) as (sock,data_root):
        umask_proof=private_umask_receipt(pub,sock)
        n.need(umask_proof["parent_umask_before"]=="0077","native LAB parent umask is not unchanged 0077")
        n.append("publisher-daemon-umask",slot=slot,**umask_proof)
        loaded=pub.load_exact(out,sock,tool=tool,data_root=data_root)
        try:
            with observe_compile(pub,"subprocess",sock=sock,data_root=data_root,identity=loaded,phase="daily-normal",slot=slot,work=work):
                obs=pub.qualify_normal(out,sock,restored,tool=tool,data_root=data_root,before=before["revision"],baseline_compiled=previous_raw)
        except Exception as exc:
            try:n.append("publisher-normal-refused",slot=slot,**publisher_normal_refusal(exc))
            except Exception:pass
            raise
    n.need(not list(receiver_root.iterdir()),"private receiver was not retired cleanly")
    n.append("owner-receiver-retired",slot=slot,reused_parent=True,new_isolated_socket=True,
        containerd_separately_owned=True,private_root_empty=True,source_unchanged=n.database_basis()==basis,archive_sha256=target["archive_sha256"])
    n.need(obs["image"]==loaded and obs["canonical_push_verified"] is False and n.database_basis()==basis,
           "publisher normal verification did not preserve source/identity/scope")
    n.append("publisher-normal-observed",slot=slot,normal=publisher_normal_readiness(obs))
    # Negative production admission, before signing anything: isolated artifact cannot be canonical.
    pin=n.digest((out/"publisher-observation.json").read_bytes())
    try:admission.derive_qualification(out,pin,scope="publisher-canonical",previous_catalog=previous_raw)
    except ValueError:pass
    else:raise ValueError("production publisher admitted a LAB-only artifact")
    qraw,ci,meta=admission.derive_qualification(out,pin,scope="isolated-lab",previous_catalog=previous_raw)
    n.need(ci["canonical_push_verified"] is False and json.loads(qraw)["before"]==before["revision"] and
           json.loads(qraw)["target"]==target["revision"] and json.loads(qraw)["release_image_id"]==target["image"],
           "wrong automatically derived LAB qualification")
    # Sign the exact common publisher-derived receipt in its private LAB-only box (never the live registry).
    fingerprint=n.cmd("ssh-keygen","-lf",n.R/"keys/publisher.pub").decode().split()[1]
    rr=admission.make_publisher_receipt(qraw,meta,ci,n.machine_sha(),fingerprint)
    n.signed(out/"qualification.json",qraw,"publisher","gf3-single-host-startup-qualification-v1")
    n.signed(out/"publisher-signing-receipt.json",rr,"publisher","gf3-daily-publisher-receipt-v1")
    received=transfer_to_site(admission,out,previous_raw,target["revision"])
    importer,receiver=receiver_components()
    daemon=importer.p.Daemon(Path("/var/run/docker.sock"),Path("/var/lib/docker"))
    _,preparer,_=n.modules()
    params=dict(c=c,ctl=control,trust=n.TRUST,box=received,daemon=daemon,tool=tool,target=target["revision"],
                before_checkout=preparer.check_checkout,scope="isolated-lab")
    plan=importer.site_step("plan",**params)
    n.need(plan["subject"]["image_present"] is False,"no clean target-absent site import proof")
    approval=importer.canon(plan);n.signed(out/"import-approval.json",approval,"approval",importer.APPROVAL_NAMESPACE)
    import base64,io
    envelope=receiver.canon({"approval":base64.b64encode(approval).decode("ascii"),
                            "sig":base64.b64encode((out/"import-approval.json.sig").read_bytes()).decode("ascii")})
    accepted=receiver.stage_import_approval(importer,c,control,daemon,tool,n.R/"publisher-incoming",n.TRUST,
                                            target["revision"],io.BytesIO(envelope),scope="isolated-lab")
    n.need(accepted["approval_sha256"]==n.digest(approval) and not accepted["imported"] and not accepted["deploy_authorized"],
           "site import approval transfer unexpectedly changed release or image")
    if slot=="next":
        try:importer.site_step("apply",confirmation="0"*64,**params)
        except ValueError as exc:n.need("explicit exact owner import approval hash required" in str(exc),"wrong import denial")
        else:raise ValueError("unapproved site image import was accepted")
        n.need(daemon.inspect(target["platform"]) is None and daemon.inspect(target["config"]) is None and n.database_basis()==basis,
               "failed import approval introduced an image or changed source data")
        n.append("negative-site-import-approval",slot=slot,rejected_wrong_hash=True,target_absent=True,source_unchanged=True)
    placement=importer.site_step("apply",confirmation=n.digest(approval),**params)
    site_loaded=placement["image"]
    n.need(placement["result"]=="imported-exact" and placement["scope"]=="isolated-lab" and placement["old_images_preserved"] and
           placement["runtime_inventory_unchanged"] and placement["deploy_authorized"] is False and site_loaded==loaded and
           pub.verify_loaded(received,Path("/var/run/docker.sock"),tool=tool,data_root=Path("/var/lib/docker"))==loaded,
           "guarded site's stock exact-image import or inventory proof differs from clean verifier")
    site_obs=observed_site(received/"qualification.json",received/"qualification.json.sig")
    n.need(site_obs["before"]==incumbent["before"] and site_obs["before_schema"]==incumbent["before_schema"] and
           site_obs["before_history"]==incumbent["before_history"] and site_obs["workload_sha256"]==incumbent["workload_sha256"] and
           site_obs["ledger_sha256"]==incumbent["ledger_sha256"] and site_obs["ingress_sha256"]==incumbent["ingress_sha256"],
           "site changed during publication")
    profile=admission.make_profile(qraw,site.canon(site_obs),n.machine_sha(),dict(zip(("run","attempt"),n.m_ci())),int(time.time()))
    # Shared stage plan/apply/readback places exactly the four signed startup files. No in-place hand-written JSON.
    box=n.R/("site-stage-input-"+slot);n.mkdir(box)
    n.signed(box/"profile.json",profile,"site",c.STARTUP_NS)
    stage=n.mod("daily_stage_under_lab",n.HERE/"daily_support/daily-stage-admission.py")
    rows={name:(received/name if name.startswith("qualification") else box/name).read_bytes() for name in stage.FILES}
    extras={name:(received/name).read_bytes() for name in stage.RCPT}
    plan_stage=stage.plan(site,c,control,rows,extras,lab=True)
    approve_stage=stage.canon(plan_stage)
    n.signed(box/"stage-approval.json",approve_stage,"approval",stage.NS)
    if slot=="next":
        previous={name:(n.REG/name).read_bytes() for name in stage.FILES}
        try:stage.apply(site,c,control,rows,extras,approve_stage,(out/"import-approval.json.sig").read_bytes(),lab=True)
        except c.Refused as exc:n.need("local site signature is not authorized" in str(exc),"wrong stage signature denial")
        else:raise ValueError("a different purpose's signature staged startup authority")
        n.need(previous=={name:(n.REG/name).read_bytes() for name in stage.FILES} and not (n.REG/"daily-stage.pending").exists(),
               "failed stage approval changed the existing signed pair")
        n.append("negative-site-stage-approval",slot=slot,rejected_other_namespace=True,previous_pair_unchanged=True)
    result=stage.apply(site,c,control,rows,extras,approve_stage,(box/"stage-approval.json.sig").read_bytes(),lab=True)
    status=stage.status(site,c,control,rows,extras,request=plan_stage["request"],lab=True)
    n.need(result["target"]==target["revision"] and not result["deployment_performed"] and not result["installation_grants_other_than_profile"] and
           status["state"]=="EXACT_COMPLETED_CURRENT_PAIR" and status["ready"] and not status["pending"] and status.get("terminal")==result and
           rows=={name:(n.REG/name).read_bytes() for name in stage.FILES} and n.database_basis()==basis,
           "guarded daily stage readback or data preservation failed")
    # Export bounded hashes and verified booleans only. No raw q/profile, signatures, machine id, keys, media or OCI.
    image=n.data(out/"image.json")
    n.append("automatic-daily-admission",slot=slot,before=before["revision"],target=target["revision"],tree=target["tree"],
             image=site_loaded,archive_sha256=image["archive_sha256"],archive_bytes=image["archive_bytes"],
             build_id=image["publisher_build_id"],observed_digest=pin,compiled_digest=obs["compiled_sha256"],
             baseline_compiled=obs["baseline_catalog_sha256"],normal=obs["normal"],source_unchanged=True,
             independent_build=True,clean_daemon_import=True,site_exact_import=True,stock_verify_image=True,
             qualification_sha256=n.digest(qraw),profile_sha256=n.digest(profile),separate_test_roles=True,
             site_observer_verified=True,old_kit_unchanged=True,owner_import_approval=n.digest(approval),
             publisher_receipt_sha256=n.digest(rr),stock_site_inventory_preserved=True,
             stage_approval_sha256=n.digest(approve_stage),stage_terminal_ready=True,stage_deployed=False,
             canonical_push_verified=False,scope="isolated fixture canonical provider; no production signing or admission")

def prepare_following():
    n.runtime_source();n.wire();n.need(n.phase()=="next","not at first ordinary successor")
    assert_first_spend_and_kit(2)
    a,b=(n.subject(slot) for slot in ORDINARY)
    exact_ordinary(n.SRC,a["revision"],b["revision"],"next2")
    n.create_canary("next2",n.volume());n.write(n.R/"before-next2.json",n.database_basis())
    n.cmd("git","--git-dir",n.MIRROR,"update-ref","refs/heads/PROD2",b["revision"],a["revision"])
    n.write(n.R/"phase.json",{"slot":"next2"});seal_daily("next2")


def receiver_components():
    support=n.HERE/"daily_support"
    return (n.mod("daily_site_import_under_lab",support/"site_image_import.py"),
            n.mod("daily_inbox_under_lab",support/"daily-inbox-receive.py"))

def receive_process(target, manifest_sha):
    """Actual protected receiver on a local child pipe instead of a real SSH connection."""
    import sys
    n.runtime_source();n.wire()
    n.need(n.phase() in ORDINARY and target==n.subject()["revision"] and re.fullmatch(r"[a-f0-9]{64}",manifest_sha),
           "isolated receiver target or manifest mismatch")
    _,_,c=n.modules();control=n.CTX["ctrl"];importer,receiver=receiver_components()
    paths=n.data(n.R/"daily-paths.json")
    daemon=importer.p.Daemon(Path("/var/run/docker.sock"),Path("/var/lib/docker"))
    result=receiver.stream_receive(importer,c,control,daemon,Path(paths["tool"]),n.R/"publisher-incoming",n.TRUST,
                                   target,manifest_sha,sys.stdin.buffer,scope="isolated-lab")
    sys.stdout.buffer.write(receiver.canon(result));sys.stdout.buffer.flush()

def transfer_to_site(admission,out,previous_raw,target):
    """Exercise exact owner sender and protected receiver; no real network or host key is simulated as trusted."""
    import sys
    n.need(re.fullmatch(r"[a-f0-9]{40}",target),"invalid isolated transfer target")
    inbox=n.R/"publisher-incoming"
    if not inbox.exists():n.mkdir(inbox)
    n.need(inbox.is_dir() and not inbox.is_symlink() and not (inbox/target).exists(),"unexpected existing private inbox")
    paths,stamps,manifest=admission.artifact_roster(out,out,previous_raw)
    pin=n.digest(manifest);expected=f"/usr/bin/python3 -I -S -B {admission.FIXED_SITE_TOOL}/daily-inbox-receive.py receive --target {target} --manifest-sha256 {pin}"
    # This is the only substituted transport boundary. The owner writes its actual streaming archive
    # to this local child's stdin; the actual guarded receiver validates and writes a *different* inode.
    def local_pipe(host,command):
        n.need(host=="root@isolated.invalid" and command==expected,"unexpected outgoing LAB transfer target/argv")
        return [sys.executable,"-I","-S","-B",str(n.HERE/"entry.py"),"daily-receive",target,pin]
    admission.ssh_command=local_pipe
    receipt=admission.transfer_remote("root@isolated.invalid",target,paths,stamps,manifest)
    box=inbox/target
    n.need(receipt["kind"]=="gf3-publisher-incoming-received/1" and receipt["target"]==target and receipt["manifest_sha256"]==pin and
           not receipt["imported"] and not receipt["deploy_authorized"] and receipt["files"]==len(paths) and receipt["machine_sha256"]==n.machine_sha() and
           receipt["archive_sha256"]==n.data(out/"image.json")["archive_sha256"] and n.describe(box/"image.oci.tar")!=n.describe(out/"image.oci.tar") and
           all((box/name).is_file() and not (box/name).is_symlink() for name in paths),
           "publisher and isolated site did not transfer different exact private archive nodes")
    n.append("immutable-site-transfer",slot=n.phase(),target=target,manifest_sha256=pin,archive_sha256=receipt["archive_sha256"],
             payload_inode_distinct=True,files=receipt["files"],imported=False,deploy_authorized=False,
             transport="actual owner streaming bytes and protected receiver over local isolated child pipe; no real SSH host")
    return box

def private_containerd_inventory(socket,data_root):
    """Independent actual ctr readback ONLY through the helper-owned private socket."""
    home=socket.parent;ct=home/"ct.sock";ctroot=home/"ct-root";ctstate=home/"ct-state"
    n.need(stat.S_ISSOCK(ct.lstat().st_mode) and not ct.is_symlink() and ct!=socket and
           all(z.is_dir() and not z.is_symlink() for z in (ctroot,ctstate)) and len({data_root,ctroot,ctstate})==3,
           "private containerd endpoint or storage roots not distinct")
    def ctr(*args):return n.cmd("/usr/bin/ctr","--address",str(ct),*args,timeout=10).decode("ascii").splitlines()
    names=ctr("namespaces","list","-q")
    matches=[v for v in names if re.fullmatch(r"gf3-pub-[0-9a-f]{12}",v)]
    n.need(len(names)==len(set(names))<=8 and len(matches)==1 and all(re.fullmatch(r"[a-zA-Z0-9_.-]{1,80}",v) for v in names),
           "unknown private containerd namespace inventory")
    counts=[len(ctr("--namespace",v,"images","ls","-q"))+len(ctr("--namespace",v,"containers","ls","-q")) for v in names]
    n.need(not any(counts),"secondary containerd namespaces contain objects")
    return {"containerd_socket_distinct":True,"containerd_roots_distinct":True,"containerd_namespace_proven":True,
            "containerd_namespace_count":len(names),"containerd_objects":sum(counts)}

def private_config_receipt(pub,socket):
    """Bounded private config-dump proof created before either owned process starts."""
    home=socket.parent
    doc,_=pub.canonical_file(home/"containerd-effective.json",16384)
    config_hash,_=pub.file_sha(home/"containerd.toml",16384)
    n.need(set(doc)=={"kind","config_version","root_state_endpoints_exact_private",
                      "tcp_debug_metrics_cri_nri_disabled","config_sha256","effective_dump_sha256"} and
           doc["kind"]=="gf3-private-containerd-effective-config/1" and
           type(doc["config_version"]) is int and doc["config_version"] in (3,4) and
           doc["root_state_endpoints_exact_private"] is True and
           doc["tcp_debug_metrics_cri_nri_disabled"] is True and
           doc["config_sha256"]==config_hash and
           type(doc["effective_dump_sha256"]) is str and re.fullmatch(r"[a-f0-9]{64}",doc["effective_dump_sha256"]),
           "private effective config proof absent or mismatching")
    return doc


def private_network_receipt(pub,socket):
    """Actual helper process network-namespace proof, no host addresses or namespace IDs."""
    doc,_=pub.canonical_file(socket.parent/"containerd-network-isolation.json",16384)
    stages=("checked_before_dockerd","containerd_after_start","dockerd_after_start")
    n.need(set(doc)=={"kind","private_namespace_distinct","containerd_dockerd_same_namespace",*stages} and
           doc["kind"]=="gf3-private-daemon-network-isolation/1" and
           doc["private_namespace_distinct"] is True and doc["containerd_dockerd_same_namespace"] is True and
           all(type(doc[k]) is dict and set(doc[k])=={"only_loopback","no_ipv4_routes","no_nonloopback_ipv6_routes"} and
               all(v is True for v in doc[k].values()) for k in stages),
           "private daemon network isolation proof absent or mismatching")
    return doc


def private_umask_document(doc):
    """The actual owned overlay creator uses 022; the restrictive caller is not changed."""
    n.need(type(doc) is dict and set(doc)=={"kind","containerd_umask","parent_umask_before","parent_umask_after",
           "private_root_dirs_mode_0700","private_config_files_mode_0600"} and
           doc["kind"]=="gf3-private-containerd-child-umask/1" and doc["containerd_umask"]=="0022" and
           type(doc["parent_umask_before"]) is str and re.fullmatch(r"[0-7]{4}",doc["parent_umask_before"]) and
           doc["parent_umask_before"]==doc["parent_umask_after"] and
           doc["private_root_dirs_mode_0700"] is True and doc["private_config_files_mode_0600"] is True,
           "private containerd umask proof absent or mismatching")
    return doc


def private_umask_receipt(pub,socket):
    path=socket.parent/"containerd-umask.json"
    n.need(path.exists() and not path.is_symlink(),"private containerd umask proof absent or mismatching")
    before=pub.distinct(path)
    n.need(before.st_uid==os.geteuid() and stat.S_IMODE(before.st_mode)==0o600,
           "private containerd umask proof file mode or owner mismatch")
    doc,_=pub.canonical_file(path,16384)
    n.need(pub.stkey(before)==pub.stkey(pub.distinct(path)),"private containerd umask proof changed")
    return private_umask_document(doc)


def early_clean_daemon(out):
    """Physical secondary-store discriminator before any expensive GF3 image build."""
    import tempfile
    n.runtime_source()
    n.need(out.name=="early-daemon.json" and out.parent.is_dir() and not out.parent.is_symlink() and not os.path.lexists(out),"unsafe bounded early receipt")
    pub=publisher()
    primary=pub.Daemon(Path("/var/run/docker.sock"),Path("/var/lib/docker"))
    def inventory(d):
        return {key:sorted(d.command(*args).stdout.decode("ascii").splitlines()) for key,args in {
            "images":("image","ls","--no-trunc","--digests","--format","{{.ID}}|{{.Repository}}|{{.Tag}}|{{.Digest}}"),
            "containers":("container","ls","-aq","--no-trunc"),"volumes":("volume","ls","-q"),
            "networks":("network","ls","-q","--no-trunc")}.items()}
    before=inventory(primary)
    proof={"kind":"gf3-isolated-clean-daemon-preflight/1","scope":"hosted disposable LAB only, no GF3 build or deploy",
           "result":"refused","primary_engine":primary.doc("info","--format","{{json .}}",timeout=30)["ServerVersion"],
           "primary_nonempty":bool(before["images"] and before["containers"]),
           "primary_image_rows":len(before["images"]),"primary_containers":len(before["containers"]),
           "primary_before_sha256":n.digest(n.canon(before))}
    before_network=None;finished=False
    def finish():
        nonlocal finished
        if finished:return
        finished=True
        after=inventory(primary);proof.update(primary_after_sha256=n.digest(n.canon(after)),primary_unchanged_after=after==before)
        if before_network is not None:
            now=primary_network_witness(pub,primary)
            proof.update(primary_network_after=now,primary_network_unchanged_after=now==before_network)
            n.need(now==before_network,"primary Buildx kernel network changed after isolated daemon")
        n.need(after==before,"primary inventory changed during independent daemon qualification")
    try:
        n.need(proof["primary_nonempty"],"the existing primary Buildx fixture must be nonempty before isolation test")
        before_network=primary_network_witness(pub,primary);proof["primary_network_before"]=before_network
        with tempfile.TemporaryDirectory(prefix="gf3de-") as scratch:
            with pub.fresh_daemon(Path(scratch)) as (sock,data_root):
                proof["effective_containerd_config"]=private_config_receipt(pub,sock)
                proof["private_daemon_network_isolation"]=private_network_receipt(pub,sock)
                proof["containerd_child_umask"]=private_umask_receipt(pub,sock)
                n.need(proof["containerd_child_umask"]["parent_umask_before"]=="0077","native LAB parent umask is not unchanged 0077")
                observed=primary_network_witness(pub,primary)
                proof.update(primary_network_during=observed,primary_network_unchanged_during=observed==before_network)
                n.need(observed==before_network,"primary Buildx kernel network changed during isolated daemon")
                other=pub.Daemon(sock,data_root);seen=inventory(other)
                proof.update(secondary_engine=other.doc("info","--format","{{json .}}",timeout=30)["ServerVersion"],
                             secondary_image_rows=len(seen["images"]),secondary_containers=len(seen["containers"]),
                             distinct_socket=n.describe(primary.socket)!=n.describe(other.socket),distinct_data_root=primary.root!=other.root,
                             primary_unchanged_during=inventory(primary)==before)
                proof.update(private_containerd_inventory(sock,data_root))
                n.need(not seen["images"] and not seen["containers"] and proof["distinct_socket"] and proof["distinct_data_root"] and proof["primary_unchanged_during"],
                       "secondary store is not physically isolated/empty")
        finish()
        proof["result"]="qualified"
    except BaseException as e:
        proof["error_type"]=type(e).__name__
        # No raw dockerd/containerd log or endpoint paths cross the artifact boundary.
        for marker in ("new Docker engine is not empty","clean isolated containerd Docker engine did not start",
                       "isolated explicit containerd endpoint did not start","new separate containerd namespace is not empty",
                       "new separate Docker/containerd engine not empty","clean local dockerd with explicit private containerd did not start",
                       "clean secondary Docker lacks actual containerd snapshotter","isolated Docker/containerd did not cleanly stop",
                       "private effective config proof absent or mismatching",
                       "private containerd config changed before introspection","unavailable or changed effective private config",
                       "unexpected effective private config version","effective private containerd root/state mismatch",
                       "effective CRI/NRI isolation mismatch","unknown effective v3 listener config",
                       "unknown effective v4 plugins","unknown effective v4 listener config",
                       "effective private gRPC/TTRPC endpoint mismatch",
                       "effective private containerd has unexpected TCP/debug/metrics listener","private endpoint appeared before daemon launch",
                       "private daemon network isolation proof absent or mismatching",
                       "private containerd umask proof absent or mismatching","private containerd umask proof file mode or owner mismatch",
                       "private containerd umask proof changed","native LAB parent umask is not unchanged 0077",
                       "invalid process for private umask proof","unbounded private process status","actual private process umask unavailable",
                       "owned containerd exited before umask proof","private containerd child umask or caller umask mismatch",
                       "private daemon root/config file modes changed","private umask proof file mode changed",
                       "private containerd network namespace not distinct","owned containerd exited before network isolation proof",
                       "private daemon namespace has unexpected interface or route","owned containerd network namespace changed",
                       "private daemon did not join the owned network namespace","owned daemon network namespace changed",
                       "private or host network namespace stamp changed","unbounded private network inventory","private network interfaces unavailable",
                       "primary Buildx kernel network changed during isolated daemon","primary Buildx kernel network changed after isolated daemon",
                       "primary builder registry DNS query failed","primary builder did not resolve a global registry IPv4 address",
                       "primary builder registry HTTPS transport failed","primary builder registry HTTPS did not return trusted authentication challenge",
                       "primary bridge or veth kernel link not healthy","primary host/guest IPv4 route differs from Docker endpoint",
                       "primary host/guest veth relationship differs","primary inventory changed during independent daemon qualification",
                       "secondary store is not physically isolated/empty","the existing primary Buildx fixture must be nonempty before isolation test"):
            if marker in str(e):proof["category"]=marker;break
        else:proof["category"]="other-isolation-refusal"
        if m:=re.fullmatch(r"new separate Docker/containerd engine not empty counts=\[([0-9]{1,6}), ([0-9]{1,6}), ([0-9]{1,6}), ([0-9]{1,6})\]",str(e)):
            proof["secondary_inventory_counts"]=list(map(int,m.groups()))
        finish()
        raise
    finally:
        fd=os.open(out,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
        with os.fdopen(fd,"wb") as stream:
            stream.write(n.canon(proof)+b"\n");stream.flush();os.fsync(stream.fileno())
