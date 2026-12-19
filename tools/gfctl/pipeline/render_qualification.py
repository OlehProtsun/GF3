#!/usr/bin/env python3
"""Render (stdout only) a future build-once variant of the existing CI workflow.

Never edits .github, changes settings, dispatches jobs, publishes to GHCR or deploys.
Unrecognized source structure raises ValueError rather than dropping a baseline gate.
"""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[3]
BASE = ROOT / ".github" / "workflows" / "ci.yml"
HERE = Path(__file__).resolve().parent


def render(original):
    if (original.count("\n  docker:\n") != 1
            or original.count("      - name: Build image\n") != 1
            or "  release-fixtures:" not in original or "docker/build-push-action@v6" not in original):
        raise ValueError("review changed CI before integration")
    before, tail = original.split("\n  docker:\n")
    src = "      - name: Build image\n"
    build_start = tail.index(src)
    build_end = tail.index("\n      - ", build_start+len(src)) + 1
    old = tail[build_start:build_end]
    required = ("uses: docker/build-push-action@", "load: true", "tags: gf3-web:ci", "GF3_BUILD_ID", "cache-from:", "cache-to:")
    if not all(x in old for x in required) or any(t in old for t in ("push: true","packages: write")):
        raise ValueError("candidate build changed; do not generate a partial qualification")
    # Keep original content, cache policy, tag, build args, labels and all tests. Replace exactly this candidate exporter.
    export = old.replace("          load: true\n",
        "          platforms: linux/amd64\n"
        "          provenance: mode=max\n"
        "          outputs: type=oci,dest=\u0024{{ runner.temp }}/gfctl-candidate.oci.tar,compression=gzip,force-compression=true\n")
    snippet = (HERE / "load-qualified-image.steps.yml.template").read_text(encoding="utf-8")
    tail = tail[:build_start] + export.rstrip() + "\n\n" + snippet.rstrip() + "\n\n" + tail[build_end:]
    if "\n  " in tail[tail.index("      - name: Test isolated HTTP and HTTPS ingress"):]:
        # Appending steps is safe only while this is the last top-level job.
        import re
        if re.search(r"^  [A-Za-z0-9_-]+:\s*$",tail,flags=re.MULTILINE):
            raise ValueError("Docker is not the final top-level job; review handoff placement")
    handoff = (HERE / "handoff.steps.yml.template").read_text(encoding="utf-8")
    result = before + "\n  docker:\n" + tail.rstrip() + "\n\n" + handoff.rstrip() + "\n"
    if result.count("uses: docker/build-push-action@") != original.count("uses: docker/build-push-action@"):
        raise ValueError("candidate build count changed")
    return result


if __name__ == "__main__":
    sys.stdout.write(render(BASE.read_text(encoding="utf-8")))
