"""Public host CLI: plans are read-only; apply is a separately approved exact request."""
import argparse
import copy
import re
import sys
from datetime import datetime, timezone

from gfctl.contracts import Invalid, digest, utc, validate
from gfctl.core.hosts import plan_bootstrap, plan_move
from gfctl.core.lab import Blocked
from gfctl.adapters import qualified_hosts as controller


class UniqueOption(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest, None) is not None:
            raise argparse.ArgumentError(self, "duplicate selector")
        setattr(namespace, self.dest, values)


def check_host_options(a, group):
    if group not in ("bootstrap", "migrate"):
        if any((a.from_host, a.to_host, a.target_host, a.scenario, a.controller_dir, a.apply)):
            raise Invalid("host workflow selectors require bootstrap or migrate")
        return
    if a.lab or a.service or a.backup_id or a.parent:
        raise Invalid("host operations never select a fixture, service socket, or unbound backup")
    if group == "bootstrap" and (a.from_host or a.to_host or a.target_host or not a.host):
        raise Invalid("bootstrap requires exactly --host; it does not accept a second host")
    if group == "migrate" and a.scenario is not None and a.scenario != "planned-move":
        raise Invalid("migrate always uses planned-move")
    if not a.apply and (a.confirm is not None or (a.request_id is not None and not a.controller_dir)):
        raise Invalid("review is not execution; a separate --apply request is required")
    if a.apply and (not a.request_id or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}", a.request_id)):
        raise Invalid("--apply requires a stable --request-id (1..64 letters, digits, hyphens or underscores)")


def select(a):
    if a.group == "bootstrap":
        return a.host, None, a.scenario or "new"
    for old, new in ((a.host, a.from_host), (a.target_host, a.to_host)):
        if old is not None and new is not None and old != new:
            raise Invalid("conflicting source or destination aliases")
    src, dst = a.from_host or a.host, a.to_host or a.target_host
    if not src or not dst or src == dst:
        raise Invalid("migrate requires two distinct explicit hosts: --from SOURCE --to DESTINATION")
    return src, dst, "planned-move"


def review_digest(doc):
    clone = copy.deepcopy(doc)
    clone["consent"].pop("review_digest", None)
    return digest(clone)


def make(a):
    src, dst, scenario = select(a)
    doc = plan_move(src, dst) if dst else plan_bootstrap(src, scenario)
    doc["target"].update(source=src if dst else None, destination=dst or src)
    doc["target"]["effect"] = ("fenced cutover, never preparation alone" if dst else
                               "stage private restore-only target; no writer, application start, restore or cutover"
                               if src=="lab-b" and scenario in {"planned-move","disk-loss"} else
                               "install private lab host; never change public traffic")
    plan_info = controller.observe([src, dst] if dst else [src], scenario, a.controller_dir, doc["policy"]["example_profile"])
    doc["current"]["vms"] = plan_info["vms"]
    doc["target"]["controller"] = plan_info["adapter"]
    doc["policy"]["apply_blocks"] = plan_info["blocks"]
    doc["policy"]["apply"] = "blocked" if plan_info["blocks"] else "separate exact approval; recheck under lock"
    doc["policy"]["no_mutations_during_review"] = True
    doc["preconditions"]["external_checks"] = "execute only after independent verification; receipt is not a live check"
    if plan_info["expires_at"]:
        doc["expires_at"] = min(utc(doc["expires_at"]), utc(plan_info["expires_at"])).isoformat()
    validate(doc)
    doc["consent"]["review_digest"] = review_digest(doc)
    return doc


def wizard(doc, stream):
    t = doc["target"]
    def tell(label, data):
        print(f"{label}: {data}", file=stream)
    tell("Review only", doc["action"] + " / " + t["scenario"])
    tell("Source", t.get("source") or "not applicable")
    tell("Destination", t["destination"])
    for row in doc["current"]["vms"]:
        print(row["host"] + ":", file=stream)
        for label, field in (("VM UUID","uuid"),("Installation","installation_id"),("Disk","volume_id"),
                             ("Backup manifest","backup_manifest_sha256"),("Image","image_digest")):
            tell("  " + label, row[field] or ("not needed for new" if field=="backup_manifest_sha256" and t["scenario"]=="new" else "UNKNOWN"))
    tell("Effect", t["effect"])
    tell("Risks", "; ".join(doc["risks"]))
    tell("Expires UTC", doc["expires_at"])
    tell("Approval SHA-256", doc["consent"]["review_digest"])
    if doc["policy"]["apply_blocks"]:
        tell("Blocked", "; ".join(doc["policy"]["apply_blocks"]))
    else:
        tell("Apply", "separate --apply --request-id RID; type this run's digest in the wizard or supply the saved plan with --confirm")


def check_approval(original, fresh, supplied):
    try:
        validate(original)
        if original["kind"] != "OperationPlan":
            raise ValueError()
        token = original["consent"].get("review_digest")
        if not (token and token == supplied == review_digest(original)):
            raise ValueError()
        now = datetime.now(timezone.utc)
        start, end = utc(original["timestamp"]), utc(original["expires_at"])
        if not start <= now < end or (end - start).total_seconds() > 601 or end > utc(fresh["expires_at"]):
            raise ValueError()
        def effect(doc):
            # Creation time, ID and current review digest are not evidence of equivalent targets.
            return {k:v for k,v in doc.items() if k not in ("timestamp","id","expires_at","consent")}, {
                k:v for k,v in doc["consent"].items() if k != "review_digest"}
        if effect(original) != effect(fresh):
            raise ValueError()
    except (ValueError, KeyError, TypeError):
        raise Blocked("approval does not match the current action, targets, evidence, expiry and exact plan") from None


def read_approval():
    """Reject duplicate keys and oversize inputs, rather than silently accepting a different review."""
    import json
    def pairs(items):
        if len(dict(items)) != len(items):
            raise Invalid("duplicate approval field")
        return dict(items)
    stream = getattr(sys.stdin, "buffer", sys.stdin)
    value = stream.read(32769)
    if len(value) > 32768:
        raise Invalid("approved plan exceeds the host request limit")
    try:
        return json.loads(value, object_pairs_hook=pairs, parse_constant=lambda _: reject_constant())
    except (UnicodeError, RecursionError):
        raise Invalid("invalid approval encoding or nesting") from None


def reject_constant():
    raise Invalid("nonfinite numbers are not allowed in an approval")


def host_cli(a):
    if a.request_id is not None and not a.apply:
        source,dest,scenario=select(a)
        if a.group=="bootstrap":
            result=controller.bootstrap_status(a.controller_dir,a.request_id,source,scenario)
        else:
            from gfctl.adapters.host_dispatch import status
            result=status(a.controller_dir,a.request_id,source,dest)
        return result,(0 if result["state"]=="VERIFIED_COMPLETED" else 6 if result["state"]=="RECOVERY_REQUIRED" else 7)
    fresh = make(a)
    tty = not a.json and sys.stdin.isatty() and sys.stderr.isatty()
    if tty:
        wizard(fresh, sys.stderr)
    if not a.apply:
        return fresh, 0
    if a.confirm is None:
        if not tty:
            raise Invalid("noninteractive apply requires saved OperationPlan on stdin and --confirm SHA256")
        if fresh["policy"]["apply_blocks"]:
            raise Blocked("; ".join(fresh["policy"]["apply_blocks"]))
        print("Type the full approval digest (anything else cancels): ", end="", flush=True, file=sys.stderr)
        supplied = sys.stdin.readline(132).strip()
        approved = fresh
    else:
        approved, supplied = read_approval(), a.confirm
    check_approval(approved, fresh, supplied)
    if fresh["policy"]["apply_blocks"]:
        raise Blocked("; ".join(fresh["policy"]["apply_blocks"]))
    return controller.apply(a.controller_dir, approved, a.request_id, recheck=lambda: check_approval(approved, make(a), supplied)), 0
