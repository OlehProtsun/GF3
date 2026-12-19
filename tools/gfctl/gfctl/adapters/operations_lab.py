"""Source-controlled synthetic workflows. Never infer a normal GF application directory."""
import re
import tempfile
from pathlib import Path
from gfctl.contracts import digest
from gfctl.core.lab import Blocked, Recovery, atomic_json, private_path, read_private
from gfctl.core import backup
from gfctl.core.dr_lab import fixture, RELEASE, IMAGE

class LabDataAdapter:
    supported={"backup":"capture","restore":"new-copy","release-rehearse":"synthetic-release","dr-rehearse":"synthetic-dr"}

    def __init__(self,root,*,backup_id=None):
        self.root=Path(root)
        self.work=self.root/"work"
        self.path=self.work/"operation-evidence.json"
        if backup_id is not None and not re.fullmatch("gf-[0-9a-f]{32}",backup_id):
            raise Blocked("invalid backup ID")
        self.backup_id=backup_id

    def observe(self):
        return read_private(self.path) if self.path.is_file() else {"generation":0,"last_operation":None,"copies":{}}

    def target(self,action,marker):
        out={"host_id":marker["host_id"],"instance":marker["instance"],"component":"synthetic-workflow",
             "state":self.supported[action],"source":"generated fixtures only"}
        if action=="restore":
            idx=self.observe()["copies"]
            if self.backup_id not in idx:
                raise Blocked("select a known backup ID")
            out.update(backup_id=self.backup_id,manifest=idx[self.backup_id],destination="fresh lab volume only")
        return out

    def execute(self,action,op,target):
        index=self.observe()
        folder=Path(tempfile.mkdtemp(prefix="run-",dir=private_path(self.work,directory=True)))
        if action=="release-rehearse":
            from gfctl.adapters.release_cli import stage
            report=stage(self.root)
            if report.get("phase") not in {"prepared","completed"} or report.get("production_authorized") is not False:
                raise Recovery("synthetic release failed verification")
            evidence={**report, "source":"isolated persistent release rehearsal"}
        elif action=="dr-rehearse":
            from gfctl.core.dr_lab import run_drill
            report=run_drill(folder)
            evidence={"source":"synthetic DR drill; external offsite not run","drill":report}
        elif action=="backup":
            vault=self.work/"vault"
            vault.mkdir(mode=0o700,exist_ok=True)
            data=folder/"sample-volume"
            data.mkdir(mode=0o700)
            with fixture(data):
                bundle=backup.capture(vault,data/backup.DB,release=RELEASE,image_digest=IMAGE)
            sha=backup.manifest_digest(bundle)
            index["copies"][bundle.name]=sha
            evidence={"source":"synthetic WAL/media capture","backup":bundle.name,"manifest_digest":sha}
        elif action=="restore":
            bundle=self.work/"vault"/target["backup_id"]
            copy=backup.materialize(bundle,folder,"restored",expected_digest=target["manifest"])
            from gfctl.core.dr_lab import synthetic_smoke
            if not synthetic_smoke(copy):
                raise Recovery("restored synthetic volume failed smoke")
            evidence={"source":"new isolated volume (never the origin)","backup":target["backup_id"],"health":"synthetic smoke passed"}
        else:
            raise Blocked("no data adapter")
        atomic_json(self.path,{**index,"last_operation":op,"generation":index["generation"]+1,"last_target":target,
                               "last_evidence":evidence})
        return evidence

    def reconcile(self,op,target):
        i=self.observe()
        return i["last_operation"]==op and i.get("last_target")==target

    def verify_copy(self,backup_id):
        idx=self.observe()["copies"]
        if backup_id not in idx or not re.fullmatch("gf-[0-9a-f]{32}",backup_id):
            raise Blocked("select a known backup ID")
        doc=backup.verify(self.work/"vault"/backup_id,expected_digest=idx[backup_id])
        return {"backup":backup_id,"verified_manifest":idx[backup_id],"files":len(doc["files"]),
                "restore_tested":False,"note":"Integrity verification alone is not restore evidence."}
