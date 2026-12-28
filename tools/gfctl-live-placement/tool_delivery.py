"""Read the pinned TOOL registry or the local signed transition repository."""
import base64
from http.client import HTTPException, HTTPSConnection
from io import BytesIO
import json
import os
from pathlib import Path
import stat
from urllib.parse import urlsplit
from zipfile import ZIP_STORED, ZipFile

from live_wire import HEX64, Refused, doc, match, need, opened, read, sha
from tool_release import MAX_ARCHIVE

CREDENTIAL = Path("/etc/gfctl-tool/ghcr-read")
PACKAGE = "olehprotsun/gfctl-tool"
BASE = "/v2/" + PACKAGE
MANIFEST = "application/vnd.oci.image.manifest.v1+json"
LAYER = "application/vnd.gfctl.tool.channel.v1+zip"
FILES = ("gfctl-tool.zip", "gfctl-tool.zip.sig", "gfctl-tool.core.sig")


def credential():
    if not os.path.lexists(CREDENTIAL):
        return None
    with opened(CREDENTIAL, limit=8192) as (fd, info):
        need(stat.S_IMODE(info.st_mode) == 0o600, "private-tool-credential-required")
        raw = os.read(fd, 8193)
    try:
        auth = json.loads(raw)["auths"]["ghcr.io"]["auth"]
        need(match(r"[A-Za-z0-9+/]+=*", auth) and b":" in base64.b64decode(auth, validate=True),
             "invalid-tool-credential")
        return auth
    except (ValueError, KeyError, TypeError, RecursionError):
        raise Refused("invalid-tool-credential") from None


def get(path, auth, limit, *, accept=None, blob=False, host="ghcr.io"):
    try:
        connection = HTTPSConnection(host, timeout=8)
        try:
            headers = {"Authorization": auth} if auth else {}
            if accept:
                headers["Accept"] = accept
            connection.request("GET", path, headers=headers)
            response = connection.getresponse()
            if response.status in (401, 403):
                raise Refused("tool-access-expired")
            if blob and response.status in (302, 307):
                url = urlsplit(response.getheader("Location", ""))
                need(url.scheme == "https" and url.netloc == "pkg-containers.githubusercontent.com"
                     and url.path.startswith("/") and not url.fragment, "invalid-tool-redirect")
                return get(url.path + ("?" + url.query if url.query else ""), None, limit, host=url.netloc)
            need(response.status == 200, "tool-source-unavailable")
            body = response.read(limit + 1)
            need(0 < len(body) <= limit, "invalid-tool-response-size")
            return body, response.getheader("Docker-Content-Digest")
        finally:
            connection.close()
    except (OSError, HTTPException, UnicodeError):
        raise Refused("tool-source-unavailable") from None


def stable(auth):
    raw, _ = get("/token?service=ghcr.io&scope=repository%3A" + PACKAGE + "%3Apull", "Basic " + auth, 32768)
    try:
        token = json.loads(raw)["token"]
        need(match(r"[A-Za-z0-9._~+/-]+=*", token) and len(token) <= 16384, "invalid-tool-token")
    except (KeyError, ValueError, TypeError, RecursionError):
        raise Refused("invalid-tool-token") from None
    bearer = "Bearer " + token
    data, digest = get(BASE + "/manifests/stable", bearer, 16384, accept=MANIFEST)
    need(digest == "sha256:" + sha(data), "tool-manifest-digest-differs")
    try:
        row = doc(data)
        layer, = row["layers"]
        need(row["schemaVersion"] == 2 and row["mediaType"] == MANIFEST
             and row["config"] == {"mediaType": "application/vnd.oci.empty.v1+json",
                                   "size": 2, "digest": "sha256:" + sha(b"{}")}
             and layer["mediaType"] == LAYER and match("sha256:" + HEX64, layer["digest"])
             and type(layer["size"]) is int and 0 < layer["size"] <= MAX_ARCHIVE + 8192,
             "invalid-tool-manifest")
    except (KeyError, ValueError, TypeError, RecursionError):
        raise Refused("invalid-tool-manifest") from None
    return digest, layer, bearer


def registry_candidate(auth):
    digest, layer, bearer = stable(auth)
    body, _ = get(BASE + "/blobs/" + layer["digest"], bearer, layer["size"], blob=True)
    need(len(body) == layer["size"] and "sha256:" + sha(body) == layer["digest"], "tool-layer-differs")
    with ZipFile(BytesIO(body)) as archive:
        need(tuple(archive.namelist()) == FILES, "unexpected-tool-layer-files")
        for item, limit in zip(archive.infolist(), (MAX_ARCHIVE, 2048, 2048)):
            need(item.compress_type == ZIP_STORED and item.compress_size == item.file_size
                 and 0 < item.file_size <= limit and item.external_attr >> 16 == stat.S_IFREG | 0o444
                 and not item.flag_bits and item.orig_filename == item.filename, "invalid-tool-layer-file")
        return digest, tuple(archive.read(name) for name in FILES)


def local_candidate(repository):
    """The channel marker locates bytes. Only TOOL admission authenticates them."""
    index = doc(read(repository / "stable.json", 1024))
    need(index.keys() == {"kind", "sha256"} and index["kind"] == "gfctl-tool-channel/1"
         and match(HEX64, index["sha256"]), "invalid-tool-channel-marker")
    digest = index["sha256"]
    payload = read(repository / (digest + ".zip"), MAX_ARCHIVE)
    need(sha(payload) == digest, "tool-download-digest-differs")
    signature = read(repository / (digest + ".zip.sig"), 2048)
    try:
        core_approval = read(repository / (digest + ".core.sig"), 2048)
    except FileNotFoundError:
        core_approval = None
    return payload, signature, core_approval
