"""A tiny read-only, loopback-only OCI distribution test fixture; no real registries.

The only writer builds a deterministic synthetic OCI layout, once per specimen.
HTTP exposes an allowlisted, immutable, preexisting inventory. No proxy, redirects,
credentials, external descriptors, daemon or inherited environment are used.
"""
from __future__ import annotations

import gzip
import http.client
import io
import os
import re
import tarfile
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from gfctl.core.release import (Blocked, OCI_CONFIG, OCI_DIGEST, OCI_LAYER, OCI_MANIFEST,
                                canonical, content_digest, matches, need)

TEST_BLOB_LIMIT = 4 << 20


class Registry:
    def __init__(self, path: Path):
        # Caller provides only fresh directories owned by this invocation (never a live registry).
        need(path.is_dir() and not path.is_symlink() and not any(path.iterdir()), "fresh registry required")
        self.directory = path / "blobs"
        self.directory.mkdir(mode=0o700)
        self.manifests = set()
        self.build_count = 0

    def put(self, raw):
        digest = content_digest(raw)
        out = self.directory / digest[7:]
        if not out.exists():
            with out.open("xb") as f:
                f.write(raw)
                f.flush()
                os.fsync(f.fileno())
        need(self.get(digest) == raw, "local registry collision")
        return digest

    def get(self, digest):
        need(matches(OCI_DIGEST, digest), "exact digest required, no tags")
        path = self.directory / digest[7:]
        need(path.is_file() and not path.is_symlink() and path.stat().st_size <= TEST_BLOB_LIMIT, "missing local blob")
        return path.read_bytes()

    def build(self, revision, *, fixture_contract=None):
        self.build_count += 1
        # A real OCI platform manifest; deterministic uncompressed tar + gzip. Not the GF3 runtime image.
        archive = io.BytesIO()
        raw = ("GF synthetic release: " + revision + "\n").encode()
        with tarfile.open(fileobj=archive, mode="w") as t:
            member = tarfile.TarInfo("revision.txt")
            member.size, member.mode, member.mtime = len(raw), 0o444, 0
            t.addfile(member, io.BytesIO(raw))
        unpacked = archive.getvalue()
        layer = gzip.compress(unpacked, mtime=0)
        labels={"org.opencontainers.image.revision": revision}
        if fixture_contract is not None:
            labels["org.gfctl.synthetic.runtime-contract"]=canonical(fixture_contract).decode("ascii")
        config = canonical({"architecture": "amd64", "os": "linux",
                            "rootfs": {"type": "layers", "diff_ids": [content_digest(unpacked)]},
                            "config": {"Labels": labels}})
        def descriptor(data, content_type):
            return {"mediaType": content_type, "digest": self.put(data), "size": len(data)}
        manifest = canonical({"mediaType": OCI_MANIFEST, "schemaVersion": 2, "config": descriptor(config, OCI_CONFIG),
                              "layers": [descriptor(layer, OCI_LAYER)]})
        image = self.put(manifest)
        self.manifests.add(image)
        return image

    @contextmanager
    def serve(self):
        backend = self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                pass

            def do_GET(self):
                route = re.fullmatch(r"/v2/lab/gf3/(manifests|blobs)/(sha256:[0-9a-f]{64})", self.path)
                if route is None or ((route[1] == "manifests") != (route[2] in backend.manifests)):
                    self.send_error(404)
                    return
                try:
                    raw = backend.get(route[2])
                except (OSError, Blocked):
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", OCI_MANIFEST if route[1] == "manifests" else "application/octet-stream")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Docker-Content-Digest", route[2])
                self.end_headers()
                self.wfile.write(raw)
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=lambda: server.serve_forever(poll_interval=.025), daemon=True)
        thread.start()
        try:
            def read(digest):
                need(matches(OCI_DIGEST, digest), "registry accepts only immutable digests")
                conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
                try:
                    collection = "manifests" if digest in self.manifests else "blobs"
                    conn.request("GET", f"/v2/lab/gf3/{collection}/{digest}")
                    response = conn.getresponse()
                    need(response.status == 200 and response.getheader("Docker-Content-Digest") == digest,
                         "isolated registry dependency unavailable")
                    raw = response.read(TEST_BLOB_LIMIT + 1)
                    need(len(raw) <= TEST_BLOB_LIMIT and content_digest(raw) == digest, "local registry digest mismatch")
                    return raw
                except (OSError, http.client.HTTPException) as exc:
                    raise Blocked("isolated registry dependency unavailable") from exc
                finally:
                    conn.close()
            yield read
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
