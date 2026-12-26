# Existing-v1 preparation overlay (A4–A6)

This is **offline packaging source** for the operator's preparation bundle. It is not a host installer or an alternate signing path. The historical unsigned installation ZIP, stock hooks, tool flags, application, production branch, server and external repository are not changed by running it. Source fragments are inlined so the strengthened host preflight remains a single file streamed by the owner; do not copy this development directory to the server.

1. Rebuild and independently verify the **actual release's** inner ZIP, normal preparation repin and /opt ACL patch. Use their exact full TOOL commit and independently verified inner ZIP SHA256; do not reuse an old release's values or signatures. The original source shaping, byte manifests, first release seal and shared signer are checked before patching. Unexpected source shape is a stop, not an instruction to override a hash.
2. On the offline build machine, where `HERE` is this directory and the destination does not exist:

   ```sh
   python3 -ISB "$HERE/augment-preparation.py" --acl "$REPIN_ACL_STAGE" \
     --base "$REPIN_BASE_STAGE" --expect-tool "$EXACT_TOOL" \
     --expect-inner-sha256 "$EXACT_INNER_SHA256" --out "$NEW_OVERLAY"
   ```

3. Package the entire **new** `preparation-preview/` with its exact `SHA256SUMS.txt`, not the original repin stage's copy. Place `READINESS-DELTA.json` in the audit evidence. Update any enclosing rosters, hashes, extraction tests, preflight tool references, and operator instructions to these bytes. Do not silently drop it during a later repack, apply it twice or describe unsigned material as enrolled. The Ukrainian `CLEAN-V1-RUNBOOK.uk.md` is linked from the generated operator entry page.
4. Verification: in a new disposable offline directory, provide the existing stage's unchanged `install/`, `audit/` and exact inner `PREVIEW-INSTALL-<short>.zip` beside the output's `suites/` and `first-transition/`. Run `suites/test-gf3-prod-preflight.py`, `suites/test-draft-offline.py`, `first-transition/test-first-transition-owner.py` with `python3 -ISB`; also run:

   ```sh
   python3 -ISB "$HERE/test-readiness-overlay.py" --overlay "$NEW_OVERLAY" --install "$EXTRACTED_FULL_OWNER_INSTALL"
   (cd "$NEW_OVERLAY/preparation-preview" && sha256sum --strict -c SHA256SUMS.txt)
   python3 -ISB "$NEW_OVERLAY/preparation-preview/first-transition/first-transition-owner.py" \
     inspect --repo "$COMPLETE_LOCAL_TRUSTED_GIT_REPO" --kit "$EXTRACTED_INNER/kit"
   ```

   The test fixture keys are disposable; nothing in these tests is a production signature or restore receipt. A shallow clone which cannot prove ancestry is correctly rejected. Verify packaged helper hashes again **after** extracting the final outer delivery; a green source test is not a complete installation rehearsal or permission to serve traffic. The host's preflight observes lock state, **not an acquired fence**. An accepted containerd-store marker is **not** proof of the target OCI descriptor.
