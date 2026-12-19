"""Host-owned release policy; no shell, network, Docker, credentials or production adapter.

The synthetic publisher/trust wrapper is intentionally not an authentication scheme for
production. The verifier consumes independent CI observations, not the candidate's claims.
"""
from __future__ import annotations

import gzip
import hashlib
import io
import hmac
import json
import re
from dataclasses import dataclass
from typing import Callable

from gfctl.contracts import record, validate

REPO = "OlehProtsun/GF3"
REF = "refs/heads/PROD2"
WORKFLOW = ".github/workflows/ci.yml"
WORKFLOW_ID = 306281689
LAB_ISSUER = "gfctl-v2:synthetic-publisher"
POLICY = "gfctl-lab-release/2"
HEX40 = re.compile(r"[0-9a-f]{40}\Z")
HEX64 = re.compile(r"[0-9a-f]{64}\Z")
OCI_DIGEST = re.compile(r"sha256:[0-9a-f]{64}\Z")
OCI_MANIFEST = "application/vnd.oci.image.manifest.v1+json"
OCI_CONFIG = "application/vnd.oci.image.config.v1+json"
OCI_LAYER = "application/vnd.oci.image.layer.v1.tar+gzip"
SHARDS = {"chromium": 2, "mobile-chrome": 2, "webkit-laptop": 4, "webkit-iphone-x": 4}
JOBS = frozenset({
    "Backend tests", "Frontend lint and unit tests", "Host Guard tests", "Browser frontend build and inventory",
    "Build and test", "Browser API publish", "Critical browser smoke", "Playwright smoke",
    "Synthetic release fixtures", "Docker image",
} | {f"Browser regression ({p}-{i})" for p, n in SHARDS.items() for i in range(1, n + 1)})


class Blocked(ValueError):
    """No mutation or host activation permitted."""


def need(test, why):
    if not test:
        raise Blocked(why)


def canonical(doc):
    return json.dumps(doc, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()


def fingerprint(doc):
    return hashlib.sha256(canonical(doc)).hexdigest()


def content_digest(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def parse_json(blob):
    def pairs(items):
        result = dict(items)
        need(len(result) == len(items), "duplicate JSON key")
        return result
    try:
        return json.loads(blob, object_pairs_hook=pairs, parse_constant=lambda _: need(False, "invalid JSON number"))
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise Blocked("invalid release JSON") from exc


def integer(n):
    return type(n) is int and n >= 0


def matches(pattern, value):
    return type(value) is str and bool(pattern.fullmatch(value))


def ci_profile(event, ref, paths, *, hotfix=False):
    """This returns requirements, never authorizes publication. Ambiguous diffs fail closed."""
    need(event in {"push", "pull_request", "workflow_dispatch", "schedule"}, "unknown event")
    need(isinstance(ref, str) and ref.startswith("refs/"), "unknown ref")
    known = isinstance(paths, (tuple, list)) and bool(paths) and all(
        type(p) is str and p and not p.startswith(("/", "\\")) and "\\" not in p
        and not any(part in {"", ".", ".."} for part in p.split("/")) for p in paths
    )
    paths = [p.lower() for p in paths] if known else []
    ef = any(p.startswith(("dataaccesslayer/", "gf3.webapi/infrastructure/", "gf3.webapi/program.cs")) for p in paths)
    infra = any(p.startswith(("deploy/", "tools/gfctl/", ".github/", "docker", "nginx/", "scripts/")) for p in paths)
    # A new dispatch/profile, unknown area, or source renamed across areas must not narrow CI.
    recognized = all(p.startswith(("frontend/", "gf3.tests/", "docs/")) for p in paths)
    full = event != "push" or ref == REF or hotfix or not known or not recognized or ef or infra
    nightly = event == "schedule"
    return {"profile": "nightly" if nightly else "full" if full else "dev-diff",
            "required": sorted(JOBS) if full else ["targeted-diff"],
            "ef": ef or not known or nightly, "infra": infra or not known or nightly,
            "publication": False, "deploy": False}


def protected_publication_eligible(event, ref, *, opted_in=False, protected=False, verified=False):
    """Eligibility only; this project has no public push/deployment adapter."""
    return event == "push" and ref == REF and all(v is True for v in (opted_in, protected, verified))


def _identity(doc):
    need(matches(HEX40, doc.get("sha")) and integer(doc.get("run")) and doc["run"] > 0
         and integer(doc.get("attempt")) and doc["attempt"] > 0, "missing or ill-typed CI identity")
    return (doc["sha"], doc["run"], doc["attempt"])


def sign_synthetic(manifest, key):
    need(type(key) is bytes and len(key) >= 32, "synthetic issuer key missing")
    message = b"gfctl/synthetic/manifest/v2\0" + canonical(manifest)
    return {"issuer": LAB_ISSUER, "manifest": manifest, "mac": hmac.digest(key, message, "sha256").hex()}


def checked_descriptor(get_blob, desc, media):
    need(isinstance(desc, dict) and desc.get("mediaType") == media and not desc.get("urls")
         and not desc.get("data") and matches(OCI_DIGEST, desc.get("digest"))
         and integer(desc.get("size")), "invalid or external OCI descriptor")
    data = get_blob(desc["digest"])
    need(isinstance(data, bytes) and len(data) == desc["size"] and content_digest(data) == desc["digest"],
         "registry component digest/size mismatch")
    return data


def verify_release(envelope, observation, *, expected_sha, trusted_key, get_blob: Callable[[str], bytes],
                   migration_digest, expected_platform="linux/amd64", protocol=2):
    """Verify an exact platform manifest and all referenced blobs, never an index/tag.

    observation is the *host's* latest complete CI result from its trusted evidence
    source. trusted_key is supplied by the isolated test runner, not by the envelope.
    """
    need(isinstance(envelope, dict) and envelope.get("issuer") == LAB_ISSUER, "unknown publisher")
    m = envelope.get("manifest")
    need(isinstance(m, dict) and type(envelope.get("mac")) is str
         and hmac.compare_digest(sign_synthetic(m, trusted_key)["mac"], envelope["mac"]), "publisher proof failed")
    validate(m)
    need(m.get("kind") == "ReleaseManifest" and m.get("repository") == REPO and m.get("workflow") == WORKFLOW
         and m.get("ref") == REF and m.get("workflow_id") == WORKFLOW_ID
         and matches(HEX40, expected_sha) and m.get("sha") == expected_sha
         and matches(OCI_DIGEST, m.get("platform_digest"))
         and integer(m.get("run")) and m["run"] > 0 and integer(m.get("attempt")) and m["attempt"] > 0,
         "unexpected release identity")
    need(matches(HEX64, migration_digest) and m.get("migration_plan") == migration_digest, "migration proof changed")
    r = m.get("protocol_range")
    need(isinstance(r, list) and len(r) == 2 and all(integer(x) for x in r)
         and r[0] <= protocol <= r[1], "incompatible release protocol")
    need(m.get("provenance") == {"issuer": LAB_ISSUER, "repository": REPO, "platform": expected_platform,
                                  "image": "lab/gf3", "subject": m["platform_digest"],
                                  "build_id": f"{m['sha']}-{m['run']}-{m['attempt']}"},
         "provenance mismatch")
    c = observation
    need(isinstance(c, dict) and c.get("complete") is True and c.get("latest") is True and c.get("source") == LAB_ISSUER
         and c.get("status") == "completed" and c.get("conclusion") == "success"
         and c.get("repository") == REPO and c.get("head_repository") == REPO and c.get("ref") == REF
         and c.get("workflow") == WORKFLOW and c.get("workflow_id") == WORKFLOW_ID and c.get("event") == "push"
         and c.get("protected") is True and _identity(c) == _identity(m), "CI source, ref, event or attempt mismatch")
    rows = c.get("jobs")
    need(isinstance(rows, list) and all(isinstance(j, dict) for j in rows)
         and integer(c.get("job_count")) and c["job_count"] == len(rows), "incomplete CI job inventory")
    for name in sorted(JOBS):
        j = [row for row in rows if row.get("name") == name]
        need(len(j) == 1 and _identity(j[0]) == _identity(m)
             and j[0].get("status") == "completed" and j[0].get("conclusion") == "success",
             f"missing, repeated, stale or unsuccessful CI job: {name}")
    need(c.get("qualified_digest") == m["platform_digest"], "CI did not test this platform digest")
    raw = get_blob(m["platform_digest"])
    need(isinstance(raw, bytes) and content_digest(raw) == m["platform_digest"], "platform digest mismatch")
    d = parse_json(raw)
    need(isinstance(d, dict) and d.get("schemaVersion") == 2 and d.get("mediaType") == OCI_MANIFEST,
         "expected a single OCI platform manifest, not an index")
    cfg = parse_json(checked_descriptor(get_blob, d.get("config"), OCI_CONFIG))
    need(isinstance(cfg, dict) and f"{cfg.get('os')}/{cfg.get('architecture')}" == expected_platform, "wrong platform")
    layers = d.get("layers")
    need(isinstance(layers, list) and layers, "no platform layers")
    rootfs = cfg.get("rootfs")
    need(isinstance(rootfs, dict) and rootfs.get("type") == "layers" and isinstance(rootfs.get("diff_ids"), list)
         and len(rootfs["diff_ids"]) == len(layers), "rootfs descriptor missing or inconsistent")
    for layer, expected_diff in zip(layers, rootfs["diff_ids"]):
        need(matches(OCI_DIGEST, expected_diff), "invalid uncompressed layer identity")
        raw_layer = checked_descriptor(get_blob, layer, OCI_LAYER)
        total, result = 0, hashlib.sha256()
        try:
            with gzip.GzipFile(fileobj=io.BytesIO(raw_layer)) as unpacked:
                for piece in iter(lambda: unpacked.read(64 * 1024), b""):
                    total += len(piece)
                    need(total <= 16 << 20, "synthetic uncompressed layer exceeds quota")
                    result.update(piece)
        except (OSError, EOFError) as exc:
            raise Blocked("invalid synthetic compressed layer") from exc
        need("sha256:" + result.hexdigest() == expected_diff, "uncompressed layer/config identity mismatch")
    return m


def make_manifest(sha, run, attempt, platform_digest, migration_digest):
    return record("ReleaseManifest", repository=REPO, workflow=WORKFLOW, workflow_id=WORKFLOW_ID, ref=REF,
                  sha=sha, run=run, attempt=attempt, platform_digest=platform_digest, protocol_range=[2, 2],
                  migration_plan=migration_digest,
                  provenance={"issuer": LAB_ISSUER, "repository": REPO, "platform": "linux/amd64",
                              "image": "lab/gf3", "subject": platform_digest, "build_id": f"{sha}-{run}-{attempt}"})


# All costs are *additional* beyond observed free capacity; retained releases are already in use.
# Reserve is additional and cannot be offset by future prune. Group logical paths by filesystem ID.
COST_STAGES = {
    "missing_layers": ("stage", "rehearse", "seal", "migrate", "verify"),
    "temporary_volume": ("rehearse",), "wal": ("rehearse", "seal", "migrate", "verify"),
    "rebuild": ("rehearse", "migrate"), "sorting": ("rehearse", "migrate", "verify"),
    "full_copy": ("seal", "migrate", "verify"), "restore": ("verify",),
    "journal": ("stage", "rehearse", "seal", "migrate", "verify"),
    "reserve": ("stage", "rehearse", "seal", "migrate", "verify"),
}


def capacity(available, costs):
    need(isinstance(available, dict) and bool(available) and set(costs) == set(COST_STAGES), "incomplete sizing")
    def pair(values):
        return isinstance(values, (tuple, list)) and len(values) == 2 and all(integer(v) for v in values)
    need(all(pair(v) for v in available.values()), "unknown free bytes/inodes")
    for by_fs in costs.values():
        need(isinstance(by_fs, dict) and bool(by_fs) and set(by_fs) <= set(available)
             and all(pair(v) for v in by_fs.values()), "unknown allocation or volume")
    result = {}
    for fs, free in available.items():
        phases = {phase: [sum(costs[k].get(fs, (0, 0))[i] for k, states in COST_STAGES.items() if phase in states)
                          for i in range(2)] for phase in COST_STAGES["reserve"]}
        peak = [max(v[i] for v in phases.values()) for i in range(2)]
        need(all(p <= f for p, f in zip(peak, free)), f"insufficient free bytes or inodes on {fs}")
        result[fs] = {"peak": peak, "phases": phases}
    return result


@dataclass(frozen=True)
class HostBinding:
    """Critical evidence remeasured before any write boundary, not a TTL-only check."""
    target_id: str
    volume_id: str
    active_digest: str
    database: str
    media: str
    policy: str
    environment: str
    writer_owner: str
    config: str


@dataclass(frozen=True)
class ReleasePlan:
    release_id: str
    migration_digest: str
    rehearsal_id: str
    binding: HostBinding
    prepared_at: float

    def seal(self):
        return fingerprint({**vars(self), "binding": vars(self.binding)})

    def verify(self, manifest, binding, approval, now):
        need(self.release_id == fingerprint(manifest) and self.migration_digest == manifest["migration_plan"],
             "release artifact changed")
        need(binding == self.binding and binding.environment == "lab" and binding.writer_owner == "v2",
             "host, DB, media, policy, volume, active image, writer ownership or config changed")
        need(0 <= now - self.prepared_at <= 86400, "rehearsal no longer fresh")
        need(approval.get("accepted") is True and approval.get("plan") == self.seal()
             and type(approval.get("time")) in (float, int) and self.prepared_at <= approval["time"] <= now
             and now - approval["time"] <= 600, "missing, stale or different consent")
        return True
