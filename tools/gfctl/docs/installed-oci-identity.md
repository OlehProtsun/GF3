# Installed LAB: OCI manifest, configuration, and Docker runtime identity

This is admission for an independently enrolled **disposable installed guest**, not a production command, not a way to sign host media, and not authorization to create a writer.

The signed host manifest keeps its existing meanings:

* `image_digest`: the exact Linux/amd64 **platform manifest**, not a multi-platform index.
* `image_id`: the OCI **configuration blob digest**. This name is retained for compatibility; it is **not** an assumption about what a particular Docker Engine prints as `.Id`.

The packager checks the revision label against the separately approved source SHA, and independently verifies raw manifest/config bytes, every compressed layer, and every ordered uncompressed diff ID. A label alone is not evidence that the builder used that source. It can then create a **new output directory** with two byte-for-byte metadata files:

```text
python3 -I -B tools/gfctl/pipeline/inspect_oci.py reviewed-linux-amd64.oci.tar --sha FULL_REVIEWED_GIT_SHA --export-runtime-metadata NEW_OUTPUT_DIRECTORY
```

Include the resulting `installed-oci-manifest.json` and `installed-oci-config.json` verbatim at the immutable CD's root. Do not copy reformatted inspect output. Their SHA-256 values are already authorized by the two fields above; the platform descriptor must point at the exact config and its size. `inspect_installed_media.py` compares the CD files against the **fully reverified** archive. Off-host output intentionally says `NOT_OBSERVED_OFF_HOST` for the runtime ID.

On the authorized guest, the helper reads only its two fixed CD files and its fixed local Docker socket. It compares revision, Linux/amd64 platform, canonical pinned repository reference, runtime configuration and the entire ordered rootfs chain. **No fetch/import/rebuild occurs during admission.**

* **Config-ID agreement (legacy-compatible):** a missing Descriptor alone proves no store or API version. The canonical platform-pinned repository lookup **and a second independent local lookup by the exact config digest** must resolve the same verified config, pin, platform and complete ordered rootfs. The observed container must then use that same config ID and platform-pinned reference. A container descriptor, if supplied, must agree. A missing, unsupported or contradictory lookup blocks.
* **Platform-descriptor agreement:** a real single-platform image Descriptor must match the signed platform's digest, media type and raw length. Only that platform digest is admitted as the image ID. The independently inspected container must refer to the same pinned repository reference and the same runtime ID, and must have the matching platform-specific `ImageManifestDescriptor`. No "either digest" fallback; missing or inconsistent metadata blocks the operation.

The version-3 container enrollment records distinct platform/config/runtime IDs, the observed ID semantics (not a guessed storage implementation), exact container ID, and the digest of the ordered rootfs chain. Version-2 root observations, operation targets, effects and saved receipts retain those separate identities. The common effect summary field image_digest always denotes the platform manifest. Missing evidence, old unversioned receipts and incomplete Docker facts never authorize reconciliation; malformed input returns a machine-readable BLOCKED result with status 3. Existing incomplete records are **not** silently upgraded. Unqualified variants, including index-only Docker output, require a separate profile review. All previous permissions, isolation, three-bind, capability, image/startup, signature, volume, and writer checks still apply.

The observed Ubuntu 26.04 Docker 29.1.3 Nginx lab used a manifest-form image and container ID, genuinely served private HTTP, and independently matched all eight diff IDs and its separate config blob. This is **not** a native GF3 installation, complete descriptor capture, or legacy-daemon qualification; the two GF3-shaped store branches are tested as contracts until the actual GF3 image and host media pass. Docker's [Engine API version history](https://docs.docker.com/reference/api/engine/version-history/) documents image Descriptor and container ImageManifestDescriptor.
