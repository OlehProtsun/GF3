"""Publish the qualified TOOL OCI layout to its dedicated private GHCR channel."""
import argparse
import base64
import json
import os
import sys
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import parse_qsl, urlencode, urlsplit
from urllib.request import Request

sys.path.insert(0, str(Path(__file__).resolve().parent))
from publisher import CONFIG, LAYER, MANIFEST, PACKAGE, descriptor, read
from qualify import OPEN, REPO, REPO_ID, event, get, inspect, natural
from live_wire import HEX64, doc, match, need, sha
from tool_release import MAX_ARCHIVE

HOST = "https://ghcr.io"
BASE = f"/v2/{PACKAGE}"


def registry_token(user, password):
    scope = urlencode({"service": "ghcr.io", "scope": f"repository:{PACKAGE}:pull,push"})
    basic = base64.b64encode(f"{user}:{password}".encode()).decode("ascii")
    req = Request(HOST + "/token?" + scope, headers={"Authorization": "Basic " + basic})
    with OPEN(req, timeout=30) as response:
        raw = response.read(32769)
    need(len(raw) <= 32768, "tool-registry-credential-response-too-large")
    token = json.loads(raw)["token"]
    need(type(token) is str and 0 < len(token) <= 16384, "invalid-tool-registry-token")
    return token


def request(token, method, path, *, data=None, headers=None, status, limit=0):
    need(path.startswith(BASE + "/"), "foreign-tool-registry-path")
    req = Request(HOST + path, method=method, data=data,
                  headers={"Authorization": "Bearer " + token, **(headers or {})})
    try:
        response = OPEN(req, timeout=90)
    except HTTPError as error:
        if error.code not in status:
            raise
        response = error
    with response:
        need(response.code in status, "unexpected-tool-registry-status")
        body = response.read(limit + 1)
        need(len(body) <= limit, "tool-registry-response-too-large")
        return response.code, response.headers, body


def upload(token, raw):
    digest = "sha256:" + sha(raw)
    status, _, _ = request(token, "HEAD", BASE + "/blobs/" + digest, status={200, 404})
    if status == 200:
        return
    _, headers, _ = request(token, "POST", BASE + "/blobs/uploads/", data=b"", status={202})
    url = urlsplit(headers["Location"])
    prefix, _, session = url.path.rpartition("/")
    need((not url.scheme and not url.netloc or url.scheme == "https" and url.netloc == "ghcr.io") and
         prefix in {BASE + "/blobs/uploads", BASE + "/blobs/upload"} and
         match(r"[A-Za-z0-9._~=-]{1,512}", session) and session not in {".", ".."} and not url.fragment,
         "unexpected-tool-registry-upload-location")
    params = parse_qsl(url.query, strict_parsing=True)
    need(not any(key == "digest" for key, _ in params), "unexpected-tool-registry-digest")
    path = url.path + "?" + urlencode([*params, ("digest", digest)])
    _, headers, _ = request(token, "PUT", path, data=raw, status={201},
                            headers={"Content-Type": "application/octet-stream"})
    need(headers.get("Docker-Content-Digest") == digest, "tool-registry-blob-digest-differs")


def blob(root, subject, kind, limit):
    digest = subject["digest"]
    need(digest.startswith("sha256:") and match(HEX64, digest[7:]), "invalid-tool-oci-digest")
    raw = read(root / digest[7:], limit)
    need(descriptor(kind, raw) == subject, "tool-oci-descriptor-differs")
    return raw


def ensure_private():
    approved_id = natural(int(os.environ["GFCTL_TOOL_PACKAGE_ID"]))
    package = get("/users/OlehProtsun/packages/container/gfctl-tool", endpoint="https://api.github.com")
    need(package["id"] == approved_id and package["name"] == "gfctl-tool" and
         package["package_type"] == "container" and package["visibility"] == "private" and
         package["owner"]["login"] == "OlehProtsun" and package["repository"]["full_name"] == REPO and package["repository"]["id"] == REPO_ID,
         "tool-ghcr-package-is-not-private-and-enrolled")


def push(layout):
    ensure_private()
    index = doc(read(layout / "index.json", 16384))
    manifest_ref, = index["manifests"]
    names = manifest_ref["annotations"]
    need(names == {"org.opencontainers.image.ref.name": "stable"}, "unexpected-tool-oci-tag")
    root = layout / "blobs" / "sha256"
    raw = blob(root, {k: v for k, v in manifest_ref.items() if k != "annotations"}, MANIFEST, 16384)
    body = doc(raw)
    item, = body["layers"]
    config = blob(root, body["config"], CONFIG, 64)
    layer = blob(root, item, LAYER, MAX_ARCHIVE + 8192)
    token = registry_token(os.environ["GITHUB_ACTOR"], os.environ["REGISTRY_TOKEN"])
    upload(token, config)
    upload(token, layer)
    ensure_private()
    inspect(*event())
    _, headers, _ = request(token, "PUT", BASE + "/manifests/stable", data=raw, status={201},
                            headers={"Content-Type": MANIFEST})
    need(headers.get("Docker-Content-Digest") == "sha256:" + sha(raw), "tool-registry-manifest-digest-differs")
    _, _, observed = request(token, "GET", BASE + "/manifests/stable", status={200}, limit=16384,
                             headers={"Accept": MANIFEST})
    need(observed == raw, "tool-registry-stable-readback-differs")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--oci-layout", type=Path, required=True)
    push(parser.parse_args().oci_layout)
