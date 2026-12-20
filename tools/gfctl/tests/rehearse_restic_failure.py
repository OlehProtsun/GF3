"""Controlled unavailable/corrupt offsite and reviewed retention against a NEW disposable local Restic repo."""
from contextlib import closing
import argparse
import json
from pathlib import Path
import stat
import tempfile

from gfctl.adapters.restic_local import LocalRepository
from gfctl.core.backup import DB, capture, manifest_digest, materialize
from gfctl.core.backup_fs import BackupError, mkdir, private, regular
from gfctl.core.backup_retention import fingerprint
from gfctl.core.dr_lab import fixture, RELEASE, IMAGE, synthetic_smoke


def run(binary, sha):
    # All mutations, corruption, prune and automatic deletion are restricted to our own newly allocated directory.
    with tempfile.TemporaryDirectory(prefix="gfctl-synthetic-restic-failure-") as tmp:
        root = private(Path(tmp), True)
        vault, target, src, local = (mkdir(root, n) for n in ("vault","target","source","independent"))
        r = LocalRepository.initialize(local, binary, sha)
        docs=[]
        with fixture(src):
            for i in range(3):
                b=capture(vault,src/DB,release=RELEASE,image_digest=IMAGE)
                # Synthetic retention fixture: intentionally select three points in the same historical UTC bucket.
                m=b/"manifest.json"
                d=json.loads(m.read_text())
                d["captured_at"]=f"2024-01-01T04:0{i}:00Z"
                m.write_text(json.dumps(d,sort_keys=True),encoding="utf-8")
                docs.append(r.uploader().upload(b))
        old, middle, newest = (d["snapshot"] for d in docs)
        r.verifier().check(old)
        recovered=r.driller().restore(old)
        v=materialize(recovered,target,"data",expected_digest=docs[0]["manifest"])
        r.driller().attest(old,recovered,v,synthetic_smoke)
        planner=r.pruner()
        plan=planner.plan(active_rollback=set(),incidents=set())
        assert plan["candidates"] == [middle], "newest and last good must survive"
        try:
            planner.apply(plan,approved_digest=fingerprint(plan),active_rollback={middle},incidents=set())
        except BackupError:
            pass
        else:
            raise RuntimeError("stale prune authorization was accepted")
        assert r.snapshot_ids()=={old,middle,newest}
        count=planner.apply(plan,approved_digest=fingerprint(plan),active_rollback=set(),incidents=set())
        assert count==1 and r.snapshot_ids()=={old,newest}
        # Only the synthetic repository this invocation created is detached then reattached; simulate an outage.
        r.repo.rename(local/"detached")
        try:
            r.verifier().check(newest)
        except (OSError, BackupError):
            pass
        else:
            raise RuntimeError("unavailable repository reported verified")
        (local/"detached").rename(r.repo)
        packs=[f for f in (r.repo/"data").rglob("*") if f.is_file()]
        assert packs, "expected synthetic repository pack"
        pack = packs[0]
        original_mode = stat.S_IMODE(regular(pack).st_mode)
        # Restic can seal its packs read-only on POSIX. Inject the failure only
        # inside this run's fresh disposable repo, then restore its exact mode.
        pack.chmod(original_mode | stat.S_IWUSR)
        try:
            with pack.open("r+b") as f:
                a=f.read(1); f.seek(0); f.write(bytes([a[0]^1]))
        finally:
            pack.chmod(original_mode)
        try:
            r.verifier().check(newest)
        except BackupError:
            pass
        else:
            raise RuntimeError("damaged repository reported verified")
        assert not (r.evidence/(newest+"-verified.json")).exists()
        return {"stale_prune":"STOP","reviewed_synthetic_snapshots_removed":count,
                "latest_and_restore_tested_survived":True,"offline":"STOP","corrupt_pack":"STOP",
                "false_verified_receipt":False,"external_store":False}


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--restic",type=Path,required=True);p.add_argument("--restic-sha256",required=True)
    a=p.parse_args()
    print(json.dumps(run(a.restic,a.restic_sha256),sort_keys=True))
