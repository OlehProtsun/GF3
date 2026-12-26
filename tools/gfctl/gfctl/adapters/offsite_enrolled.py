"""Inert production binding. No setup, no key creation, no remote init, no real retention CLI.
Fixed write target on the existing Box, one signed profile, no default role or destination.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
from types import ModuleType

from gfctl.adapters import offsite_point as p, offsite_restic as transport, single_host_offsite as job
from gfctl.adapters import single_host_observation as obs, single_host_deploy as stock
from gfctl.adapters.installed_identity import trusted_file
from gfctl.adapters.restic_pins import platform_pin
from gfctl.core import backup_fs as fs
from gfctl.core import single_host_retention as r

CFG=Path("/etc/gfctl-v2-offsite")
BIN=Path("/usr/local/libexec/gfctl-v2/restic")
NS="gfctl-v2-complete"
ALIAS="gfctl-v2-box"
SSH="/usr/bin/ssh"
SFTP="/usr/bin/sftp"
DRILLS=Path("/var/lib/gfctl-v2-restore-drills")


def enrollment_deadline(d):
    return r.when(d["boundary_observed_utc"])+timedelta(days=30)


def enrollment():
    # Normal stock admission governs all actual control operations. Only read an equally pinned stock
    # controller to acquire its EXISTING locks and inspect its state; no fabricated TTY, plan, apply or deploy.
    fs.need(sys.platform=="linux" and os.getuid()==os.geteuid()==0,"installed unattended root service required")
    raw=trusted_file(CFG/"enrollment.json",8192)
    for name in ("owner.allowed","enrollment.sig","known_hosts"):
        trusted_file(CFG/name,16384)
    subprocess.run(["/usr/bin/ssh-keygen","-Y","verify","-f",str(CFG/"owner.allowed"),"-I","backup-policy-owner",
                    "-n","gfctl-single-host-offsite-v1","-s",str(CFG/"enrollment.sig")],
                   input=raw,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True,timeout=5,
                   env={"PATH":"/usr/bin:/bin","LC_ALL":"C","HOME":"/"})
    d=json.loads(raw,object_pairs_hook=fs.pairs)
    fs.need(set(d)=={"schema","machine","hostname","account","repository","legacy_repository","namespace","policy",
                     "known_hosts_sha256","stock_registry_sha256","cold_ingress_sha256","recovery_templates","legacy_separation","external_keys",
                     "sftp_delete_assurance","boundary_observed_utc","quota_bytes"} and d["schema"]=="gfctl-single-host-offsite/1"
            and d["machine"]==r.digest(trusted_file(Path("/etc/machine-id"),256).strip())
            and re.fullmatch(r"u[0-9]+\.your-storagebox\.de",str(d["hostname"])) and
            re.fullmatch(r"u[0-9]+-sub[0-9]+",str(d["account"])) and d["account"].split("-")[0]==d["hostname"].split(".")[0]
            and all(r.HEX.fullmatch(str(d[k])) for k in ("repository","legacy_repository","known_hosts_sha256","stock_registry_sha256","cold_ingress_sha256"))
            and d["legacy_repository"].startswith("8587c74a") and d["repository"]!=d["legacy_repository"] and d["namespace"]==NS and d["external_keys"]=="owner-recovery-tested"
            and d["sftp_delete_assurance"]=="NOT-WORM-owner-accepted-external-protection"
            and d["legacy_separation"]=="old-principal-denied-new-namespace-old-timer-preserved"
            and type(d["quota_bytes"]) is int and 0<d["quota_bytes"]<=2**50
            and r.when(d["boundary_observed_utc"])<=datetime.now(timezone.utc)<enrollment_deadline(d),
            "missing/stale independently signed enrollment; no network access")
    r.policy(d["policy"]);fs.need(r.digest(trusted_file(CFG/"known_hosts",8192))==d["known_hosts_sha256"],
                                  "wrong host-key trust file")
    return d


def writer(d):
    # No main account, privilege escalation, environment lookup, password prompt, auto accept/host-key write,
    # SSH multiplex, proxy, arbitrary host/path or prune/delete role in this entrypoint.
    for file in ("repository.pass","writer.key"):
        fs.need(fs.private(CFG/file).stat().st_uid==0,"private fixed writer credential required")
    for folder in (job.HOME,DRILLS,job.HOME/"temp",job.HOME/"cache"):
        fs.private(folder,True)
    _,pin,_=platform_pin()
    fs.need(BIN.lstat().st_uid==0 and not BIN.lstat().st_mode&0o022 and fs.digest_file(BIN)[1]==pin,
            "unapproved Restic binary")
    for folder in BIN.parents:
        st=folder.lstat();fs.need(stat.S_ISDIR(st.st_mode) and st.st_uid==0 and not st.st_mode&0o022,"untrusted binary path")
    env={"PATH":"/usr/bin:/bin","HOME":str(job.HOME),"TMPDIR":str(job.HOME/"temp"),"LC_ALL":"C","TZ":"UTC","GOMAXPROCS":"2"}
    opts=["-F","/dev/null","-oBatchMode=yes","-oIdentitiesOnly=yes","-oIdentityAgent=none",
          "-oForwardAgent=no","-oClearAllForwardings=yes","-oControlMaster=no","-oControlPath=none",
          "-oProxyCommand=none","-oStrictHostKeyChecking=yes","-oUpdateHostKeys=no",
          "-oGlobalKnownHostsFile=/dev/null","-oUserKnownHostsFile="+str(CFG/"known_hosts"),
          "-oConnectTimeout=10","-oServerAliveInterval=30","-oServerAliveCountMax=2","-i",str(CFG/"writer.key")]
    host=d["account"]+"@"+d["hostname"]
    command=" ".join([SSH,*opts,"-p","23","-s",host,"sftp"])
    def execute(argv,cwd=None):
        def current_upload():
            transport.require_write_lease(datetime.now(timezone.utc),enrollment_deadline(d))
        return transport.process([str(BIN),"-r","sftp:"+ALIAS+":"+NS,"-o","sftp.command="+command,
                                  "--password-file",str(CFG/"repository.pass"),"--cache-dir",str(job.HOME/"cache"),*argv],
                                 cwd=cwd or job.HOME,env=env,before_spawn=current_upload if argv[:1]==["backup"] else None)
    def capacity():
        raw=transport.process([SFTP,*opts,"-P","23","-b","-",host],cwd=job.HOME,env=env,input=("df "+NS+"\n").encode())
        used,free,total=transport.available(raw)
        # Disk-wide provider stats are not a subaccount quota. Mismatching observations cannot authorize uploads.
        fs.need(total<=d["quota_bytes"],"SFTP did not expose a bounded Box/subaccount quota")
        return used,free,total
    return transport.Writer(execute,capacity,d["repository"])


def controller(d):
    raw=trusted_file(stock.REVIEW,8192)
    fs.need(r.digest(raw)==d["stock_registry_sha256"],"different reviewed stock controller registry")
    registry=json.loads(raw,object_pairs_hook=fs.pairs)
    gate=trusted_file(stock.GATE,2<<20)
    fs.need(registry.get("engine")=="gf3-stock-same-host-release-v1" and r.digest(gate)==registry["sha256"]["control"],
            "unreviewed stock reader")
    mod=ModuleType("_gfctl_offsite_stock_reader");mod.__file__=str(stock.GATE)
    exec(compile(gate,mod.__file__,"exec",dont_inherit=True),mod.__dict__)
    ctrl=mod.Control();ctrl.reviewed_tools()
    return ctrl


def running_digest(image, container):
    fs.need(image.get("Id")==container["Image"],"running image changed")
    ds=image.get("Descriptor")
    if ds is not None:
        fs.need(type(ds) is dict and ds.get("mediaType") in
                ("application/vnd.oci.image.manifest.v1+json","application/vnd.docker.distribution.manifest.v2+json")
                and p.db.IMAGE.fullmatch(str(ds.get("digest"))),"ambiguous image manifest descriptor")
        return ds["digest"]
    refs={v.split("@",1)[1] for v in image.get("RepoDigests") or [] if type(v) is str and v.count("@")==1}
    fs.need(len(refs)==1 and p.db.IMAGE.fullmatch(next(iter(refs))),"retrievable image digest unavailable")
    return next(iter(refs))


def context(d,now,revalidate):
    @contextmanager
    def held():
        revalidate()
        ctrl=controller(d)
        with ctrl.app_locks() as fds:
            state=ctrl.load()
            fs.need(state["owner"]=="v2" and state["active"] is None,"single-host writer unavailable")
            ctrl.maintenance_idle();ctrl._app_locks_held(fds)
            fs.need(ctrl.current_v2_ingress()==d["cold_ingress_sha256"],"scheduler/cold approval no longer applies")
            prep=ctrl.stock_preparer();rel=prep.release;sha=prep.check_checkout();bundle,active=prep.active_release()
            app,nginx=rel.container("gf3-app"),rel.container("nginx")
            fs.need(active.get("sha")==sha and app["Config"]["Labels"].get("org.opencontainers.image.revision")==sha
                    and app["State"].get("Health",{}).get("Status")=="healthy" and nginx["State"]["Running"] is True,
                    "release not current and healthy")
            ctx={"release":sha,"approved_templates":d["recovery_templates"]}
            # An image ID is not a registry manifest digest. Ask Docker for its immutable RepoDigest and require uniqueness.
            for k,container in (("app_oci_digest",app),("nginx_oci_digest",nginx)):
                im,=rel.docker_json("image","inspect",container["Image"])
                ctx[k]=running_digest(im,container)
            _,blobs=ctrl.reviewed_tools();hf=ModuleType("_gfctl_backup_ef_reader");hf.__file__=str(ctrl.files["maintenance"])
            exec(compile(blobs["maintenance"],hf.__file__,"exec",dont_inherit=True),hf.__dict__)
            ctx["ef_ids_sha256"]=r.digest(r.canonical(list(hf.migration_ids(rel.git,sha))))
            templates={k:rel.git("show",sha+":"+k).encode("utf-8") for k in p.CONFIG}
            vol=obs.volume();location=p.latest(vol.path/"backups",now)
            # Do not export the most recent stock copy across a release boundary. Exact release is observed now;
            # if deployment changed AFTER the capture, wait for the next unambiguous APP point.
            fs.need((bundle/"release.json").stat().st_mtime <= r.when(fs.read_json(location/p.META)["createdAtUtc"]).timestamp(),
                    "capture predates current release")
            yield location,ctx,templates,vol.path/p.db.MEDIA
            revalidate();ctrl._app_locks_held(fds)
            fs.need(ctrl.current_v2_ingress()==d["cold_ingress_sha256"] and ctrl.load()==state and prep.active_release()==(bundle,active) and
                    obs.volume().identity==vol.identity,"stock state changed")
    return held


def main(revalidate):
    fs.need(callable(revalidate) and len(sys.argv)==1,"no parameters accepted")
    now=datetime.now(timezone.utc)
    dispatched=False
    try:
        revalidate();d=enrollment();repo=writer(d);revalidate();dispatched=True
        job.tick(job.HOME,repo,d["policy"],context(d,now,revalidate),DRILLS,now,
                 enrollment_expires_utc=r.stamp(enrollment_deadline(d)))
    except Exception:
        if not dispatched:
            try:job.failure(fs.private(job.HOME,True),now,"offsite-unavailable")
            except (OSError,ValueError,TypeError):pass
        # Never disclose raw SFTP errors, paths, credentials, addresses, DB or mail recipients.
        print('{"result":"offsite-not-confirmed"}');return 3
    print('{"result":"offsite-confirmed"}');return 0


if __name__=="__main__":
    raise SystemExit("Use the fixed signed and leased systemd entry; no direct commands accepted")
