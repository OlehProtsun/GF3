"""Read-only continuity for Daily [11] after the installed, qualified image rollback.

A confirmed reversal already moved the clean local Git branch and active bundle.
Never repair a divergent worker, reinterpret an old qualification as deploy authority,
restore its data witness, or offer the discarded revision again.
"""
from __future__ import annotations

from pathlib import Path
import re

from gfctl.adapters import single_host_rollback as rb
from gfctl.core.lab import Blocked


NAME = re.compile(r"release-([a-f0-9]{12})-rollback([a-f0-9]{32})")


def need(ok, reason):
    if not ok:
        raise Blocked(reason)


def _landed(ctrl, prep, reviewed, next_sha, installed):
    current, folder, manifest = reviewed[:3]
    need(type(manifest) is dict and manifest.get("sha") == current,
         "current-Git-and-active-release-disagree; no automatic repair")
    marker = NAME.fullmatch(folder.name)
    if not marker and not {"managed_image_rollback", "source_sha", "qualification_sha256"}.intersection(manifest):
        return None  # ordinary releases still pass every other native and daily gate
    need(marker is not None and rb.stock.exact(current, 40) and marker[1] == current[:12]
         and manifest.get("managed_image_rollback") == marker[2], "unidentified-managed-rollback-bundle")
    rid = marker[2]
    state = ctrl.load()
    row = state["requests"].get(rid, {})
    need(state["owner"] == "v2" and row.get("action") == rb.ACTION and row.get("status") == "rollback-completed"
         and row.get("generation") == state["generation"], "managed-rollback-not-completed-by-current-owner")
    review, entries = rb._read(ctrl, row, rid)  # checks the protected, fsynced journal chain against the ledger
    plan, native, _ = rb._valid(review)
    need(plan["review"] == state["review"] and entries[-1]["phase"] == "verified", "no-complete-managed-rollback-receipt")
    # The historical completion readback checks its target, image, data/Guard witness, signatures and ledger hash.
    # The terminal verified branch of _finish performs NO reconciliation or Docker operation (commit=False).
    result = rb._finish(ctrl, review, row, entries, None, None, commit=False)
    bad = result["source"]
    need(rb.stock.exact(bad, 40) and rb.stock.exact(next_sha, 40) and result["target"] == current
         and native["source"] == bad and native["target"] == current and bad != current
         and manifest == {"sha": current, "baseline": list(reviewed[6]), "managed_image_rollback": rid,
                          "source_sha": bad, "qualification_sha256": native["qualification"]}
         and native["baseline"] == list(reviewed[6]), "landed-rollback-does-not-match-active-release")
    # A new green CI for the failed commit, a tag move or an empty re-commit is not a corrected release.
    need(next_sha not in (bad, current), "rolled-back-release-withheld; waiting-for-a-corrected-release")
    r = prep.release
    r.git("merge-base", "--is-ancestor", current, bad)
    r.git("merge-base", "--is-ancestor", bad, next_sha)
    need(r.git("rev-parse", "--verify", bad + "^{tree}").strip() !=
         r.git("rev-parse", "--verify", next_sha + "^{tree}").strip(), "corrected-release-has-the-discarded-tree")
    rt = installed(ctrl)
    need(rt.candidate(native) == folder and rt.placements(native) == (current, folder), "active-rollback-placement-changed")
    rt.verify_candidate(native)  # reconstructs and byte/field-checks the expected protected configuration
    app = r.container("gf3-app")
    need(app["State"]["Running"] is True and app["State"]["Health"]["Status"] == "healthy"
         and app["Id"] == reviewed[7][0] == result["container_id"] and app["Image"] == result["image_id"]
         and app["Config"]["Labels"].get("org.opencontainers.image.revision") == current,
         "current-container-is-not-the-verified-rollback")
    db = rt.db(); d = rb.fs.regular(db); v = Path(db).parent.lstat()
    need([d.st_dev, d.st_ino] == native["data"]["db_inode"] and
         [v.st_dev, v.st_ino] == native["data"]["volume_inode"], "rolled-back-storage-identity-changed")
    # Do NOT compare or restore yesterday's rows/media; the normal new backup, current writer,
    # restore rehearsal and cutover checks must independently include every intervening business write.
    return result["result_sha256"]


def verify_landed_rollback(ctrl, prep, reviewed, next_sha):
    """Called under native prepare/deploy locks. No class, path, source SHA or receipt from the UI."""
    return _landed(ctrl, prep, reviewed, next_sha, rb.Installed)
