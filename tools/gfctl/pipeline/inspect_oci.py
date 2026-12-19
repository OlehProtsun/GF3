#!/usr/bin/env python3
"""Read a single-platform Buildx OCI archive without extracting or running anything.

The returned digest is an OCI *platform manifest*, not an index, image ID or tag.
A matching revision label is necessary but never sufficient to attest CI/provenance.
"""
import argparse
from contextlib import closing
import gzip
import hashlib
import json
from pathlib import Path
import re
import tarfile

HEX = re.compile(r"sha256:[0-9a-f]{64}\Z")
MANIFEST = "application/vnd.oci.image.manifest.v1+json"
INDEX = "application/vnd.oci.image.index.v1+json"
CONFIG = "application/vnd.oci.image.config.v1+json"
GZIP = "application/vnd.oci.image.layer.v1.tar+gzip"
TAR = "application/vnd.oci.image.layer.v1.tar"
MAX_METADATA = 16 << 20
MAX_LAYER = 8 << 30
MAX_TOTAL = 20 << 30


def require(ok, why):
    if not ok:
        raise ValueError(why)


def metadata(stream):
    def pairs(xs):
        d = dict(xs)
        require(len(xs) == len(d), "duplicate OCI metadata property")
        return d
    raw = stream.read(MAX_METADATA + 1)
    require(len(raw) <= MAX_METADATA, "OCI metadata exceeds quota")
    return json.loads(raw, object_pairs_hook=pairs)


def hash_stream(stream, limit):
    total = 0
    h = hashlib.sha256()
    for part in iter(lambda: stream.read(1 << 20), b""):
        total += len(part)
        require(total <= limit, "OCI content exceeds configured quota")
        h.update(part)
    return total, "sha256:" + h.hexdigest()


def inspect_archive(filename, sha, *, os_name="linux", arch="amd64"):
    require(re.fullmatch(r"[a-f0-9]{40}", sha or ""), "exact SHA required")
    require((os_name,arch) == ("linux", "amd64"), "unsupported qualification platform")
    with tarfile.open(filename, mode="r:") as archive:
        members = {}
        for member in archive:
            require(len(members) <= 8192, "excessive archive inventory")
            key = member.name.removeprefix("./").rstrip("/")
            if member.isdir():
                require(key in {"", ".", "blobs","blobs/sha256"}, "unexpected OCI directory")
                continue
            require(member.isfile() and key not in members and (key in {"oci-layout", "index.json", "manifest.json"}
                    or re.fullmatch(r"blobs/sha256/[0-9a-f]{64}",key)), "non-regular, duplicate or unrecognized OCI file")
            if key == "manifest.json":
                require(member.size <= MAX_METADATA, "Docker compatibility metadata exceeds quota")
            members[key] = member  # optional Docker manifest.json is never an OCI identity/trust source
        def file(name):
            require(name in members, "absent OCI member")
            return archive.extractfile(members[name])
        with closing(file("oci-layout")) as f:
            require(metadata(f) == {"imageLayoutVersion":"1.0.0"}, "unknown OCI layout")
        with closing(file("index.json")) as f:
            root = metadata(f)
        def descriptor(desc, allowed, limit):
            require(isinstance(desc,dict) and desc.get("mediaType") in allowed and not desc.get("urls")
                    and not desc.get("data") and HEX.fullmatch(str(desc.get("digest")))
                    and type(desc.get("size")) is int and 0 <= desc["size"] <= limit, "invalid OCI descriptor")
            name = "blobs/sha256/" + desc["digest"][7:]
            require(name in members and members[name].size == desc["size"], "OCI blob missing or wrong size")
            with closing(file(name)) as f:
                require(hash_stream(f,limit) == (desc["size"], desc["digest"]), "OCI blob digest mismatch")
            return name
        candidates = []
        def select(index, depth=0):
            require(depth < 3 and index.get("schemaVersion") == 2 and isinstance(index.get("manifests"),list),
                    "invalid or excessively nested OCI index")
            for desc in index["manifests"]:
                require(isinstance(desc,dict), "invalid index entry")
                if desc.get("annotations",{}).get("vnd.docker.reference.type") == "attestation-manifest":
                    # Not an image; its independent verification/acceptance is the publisher's job.
                    descriptor(desc, {MANIFEST}, MAX_METADATA)
                    continue
                platform = desc.get("platform")
                if platform is not None:
                    require(isinstance(platform,dict), "invalid OCI platform")
                    if (platform.get("os"),platform.get("architecture")) != (os_name,arch):
                        continue
                name = descriptor(desc, {MANIFEST, INDEX}, MAX_METADATA)
                with closing(file(name)) as f:
                    doc = metadata(f)
                require(doc.get("mediaType") == desc["mediaType"] and doc.get("schemaVersion")==2, "metadata mismatch")
                if desc["mediaType"] == INDEX:
                    select(doc, depth+1)
                else:
                    candidates.append((desc["digest"],doc))
        select(root)
        require(len(candidates) == 1, "missing or ambiguous exact platform image")
        digest, doc = candidates[0]
        cfg = descriptor(doc.get("config"), {CONFIG}, MAX_METADATA)
        with closing(file(cfg)) as f:
            config = metadata(f)
        require((config.get("os"),config.get("architecture")) == (os_name,arch)
                and config.get("config",{}).get("Labels",{}).get("org.opencontainers.image.revision") == sha,
                "image platform or source revision mismatch")
        if "rootfs" not in config or not isinstance(config["rootfs"],dict):
            raise ValueError("missing rootfs")
        diff_ids = config["rootfs"].get("diff_ids")
        layers = doc.get("layers")
        require(config["rootfs"].get("type") == "layers" and isinstance(layers,list) and layers
                and isinstance(diff_ids,list) and len(layers) == len(diff_ids), "incomplete rootfs identity")
        total = 0
        for layer, expected_diff in zip(layers,diff_ids):
            require(HEX.fullmatch(str(expected_diff)), "invalid rootfs digest")
            name = descriptor(layer, {GZIP,TAR}, MAX_LAYER)
            with closing(file(name)) as f:
                if layer["mediaType"] == GZIP:
                    with gzip.GzipFile(fileobj=f) as uncompressed:
                        size, found = hash_stream(uncompressed, min(MAX_LAYER,MAX_TOTAL-total))
                else:
                    size, found = hash_stream(f, min(MAX_LAYER,MAX_TOTAL-total))
            require(found == expected_diff, "qualified layer differs from declared root filesystem")
            total += size
        return {"source_sha":sha,"platform":f"{os_name}/{arch}","platform_digest":digest,
                "config_digest":doc["config"]["digest"],"layers":len(layers),"verified_unpacked_bytes":total}


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("archive", type=Path)
    ap.add_argument("--sha", required=True)
    args = ap.parse_args()
    print(json.dumps(inspect_archive(args.archive,args.sha),sort_keys=True))
