"""Pure release phase and write-boundary read model shared by runner, CLI and TUI."""
from __future__ import annotations

import re

WRITE_BOUNDARY = "WRITES_MAY_RESUME"
RELEASE_PHASES = (
    "prepared", "approved", "maintenance", "drained", "fenced", "final_backup", "migrated",
    "schema_data_verified", "private_healthy", WRITE_BOUNDARY, "activated", "ingress_open", "healthy", "completed",
)


def split_image_rollback(phases):
    """Retain the original release trace separately from ONE ordered, independent image-only operation."""
    if not isinstance(phases,(tuple,list)) or not all(isinstance(p,str) for p in phases): return None
    split=next((i for i,p in enumerate(phases) if p.startswith("rollback:")),len(phases))
    primary,suffix=phases[:split],phases[split:]
    if not suffix: return primary,None
    m=re.fullmatch(r"rollback:([a-zA-Z0-9][a-zA-Z0-9-]{0,62}):intent",suffix[0])
    if not m or WRITE_BOUNDARY not in primary: return None
    expected=[f"rollback:{m[1]}:{phase}" for phase in ("intent",WRITE_BOUNDARY,"complete")]
    if len(suffix)>3 or list(suffix)!=expected[:len(suffix)]: return None
    return primary,{"operation":m[1],"phase":("intent","writes-may-resume","complete")[len(suffix)-1]}


def _parse_trace(phases):
    """Only acknowledged intent/result pairs count. Keep the final open intent separate."""
    complete, pending, runner_seen = [], None, False
    split=split_image_rollback(phases)
    if split is None: return None
    phases,rollback=split
    if len(phases)>2*len(RELEASE_PHASES)+1: return None
    for event in phases:
        if not isinstance(event, str):
            return None
        if event in ("single-runner","no-migrations"):
            if pending != "migrated" or runner_seen:
                return None
            runner_seen = True
        elif len(complete) == len(RELEASE_PHASES):
            return None
        elif pending is None and event == "intent:" + RELEASE_PHASES[len(complete)]:
            pending = RELEASE_PHASES[len(complete)]
        elif pending is not None and event == pending and (pending != "migrated" or runner_seen):
            complete.append(pending)
            pending = None
        else:
            return None
    if rollback and not ("completed" in complete or ("activated" in complete and "ingress_open" in complete and pending=="healthy")):
        return None
    return complete, pending


def completed_trace(through):
    """Construct a clearly synthetic fixture trace from the same phase contract."""
    if through is None:
        return []
    order = RELEASE_PHASES[: RELEASE_PHASES.index(through) + 1]
    result = []
    for state in order:
        result.append("intent:" + state)
        if state == "migrated":
            result.append("single-runner")
        result.append(state)
    return result


def project_release(*, phases=(), current_writes_allowed=None, journal_verified=False,
                    synthetic_new_rows=None, no_unplanned_writes_proven=False,
                    failed_phase=None, final_copy_verified=False):
    """Project independent phase, fence and data observations; never grant rollback authority.

    synthetic_new_rows pertains to the cutover's formerly empty synthetic write table,
    not all writes to the original database. A current fence does not erase historical
    write possibility. A pending/unreadable journal is not negative evidence.
    """
    parsed = _parse_trace(phases) if journal_verified is True else None
    journal = parsed is not None
    complete, pending = parsed if journal else ([], None)
    marker = WRITE_BOUNDARY in complete if journal else None
    # A recorded intent with no acknowledgement is not proof the marker is absent.
    if pending == WRITE_BOUNDARY:
        marker = None
    observed_rows = synthetic_new_rows if type(synthetic_new_rows) is int and synthetic_new_rows >= 0 else None
    writes_now = current_writes_allowed if type(current_writes_allowed) is bool else None
    if observed_rows and observed_rows > 0:
        possible, proof = True, "positive-row"
    elif marker is True:
        possible, proof = True, "durable-boundary"
    elif marker is False and no_unplanned_writes_proven is True and observed_rows == 0:
        possible, proof = False, "verified-unchanged"
    else:
        possible, proof = None, "missing"
    quality = ("unknown" if not journal else "verified" if marker is not None and possible is not None and writes_now is not None else "partial")
    return {"phase_order": list(RELEASE_PHASES), "actual_phase": complete[-1] if complete else None,
            "intent_phase": pending, "completed_phases": complete,
            "failed_phase": failed_phase if failed_phase in RELEASE_PHASES else None,
            "current_writes_allowed": writes_now, "historical_writes_possible": possible,
            "evidence_quality": quality, "write_proof": proof, "journal_verified": journal,
            "durable_write_boundary": marker, "synthetic_new_rows": observed_rows,
            "rollback_allowed": False,
            "pre_boundary_recovery_proven": bool(writes_now is False and possible is False and final_copy_verified is True
                                                and "final_backup" in complete)}
