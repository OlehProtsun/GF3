#!/usr/bin/env bash
# Disposable hosted runner only. Inputs are exact checkout identities; no registry credentials/signing here.
set -euo pipefail
: "${RUNNER_TEMP:?}" "${GITHUB_OUTPUT:?}" "${APP_SHA:?}" "${APP_TREE:?}" "${BASELINE_SHA:?}" "${RELEASE_BUILD_ID:?}" "${AGE_RECIPIENT:?}"
[[ "$APP_SHA" =~ ^[0-9a-f]{40}$ && "$APP_TREE" =~ ^[0-9a-f]{40}$ && "$BASELINE_SHA" == 1a8d5da3f2a1e874bba2a8e59232fee01cec880f ]]
[[ "$AGE_RECIPIENT" =~ ^age1[023456789acdefghjklmnpqrstuvwxyz]{58}$ ]]
[[ $(git -C app rev-parse HEAD) == "$APP_SHA" && $(git -C app rev-parse 'HEAD^{tree}') == "$APP_TREE" && $(git -C baseline rev-parse HEAD) == "$BASELINE_SHA" ]]
root=$(mktemp -d "$RUNNER_TEMP/gf3-oci.XXXXXXXX"); chmod 700 "$root"
builder="gf3-qual-${GITHUB_RUN_ID:?}-${GITHUB_RUN_ATTEMPT:?}"
trap 'docker buildx rm "$builder" >/dev/null 2>&1 || true; rm -rf -- "$root"' EXIT
# A separate BuildKit daemon cannot access the host socket/secrets. git archive excludes .git and credentials.
docker buildx create --use --name "$builder" --driver docker-container
git -C app archive --format=tar "$APP_SHA" | docker buildx build --builder "$builder" --platform linux/amd64 --provenance=false --sbom=false \
  --build-arg "GF3_BUILD_ID=$RELEASE_BUILD_ID" --label "org.opencontainers.image.revision=$APP_SHA" \
  --output "type=oci,oci-mediatypes=true,compression=gzip,force-compression=true,dest=$root/image.oci" -
git -C baseline archive --format=tar "$BASELINE_SHA" | docker buildx build --builder "$builder" --platform linux/amd64 --provenance=false --load \
  --build-arg "GF3_BUILD_ID=disposable-baseline-$BASELINE_SHA" --label "org.opencontainers.image.revision=$BASELINE_SHA" --tag gf3-qualification:parent -
docker buildx stop "$builder"
code=$(realpath trust/.github/gfctl_publisher)
# No CI environment/credential passed through sudo; target only executes inside bounded, networkless containers.
sudo -n env -i PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin HOME=/root PYTHONDONTWRITEBYTECODE=1 \
    /usr/bin/python3 "$code/rehearse.py" "$root/image.oci" "$APP_SHA" "$BASELINE_SHA" "$root/tested.json"
# Report is only non-secret measured sizes/hashes. The only inter-job archive is encrypted before upload.
age --encrypt --recipient "$AGE_RECIPIENT" --output "$root/release.oci.age" "$root/image.oci"
install -m 0600 "$root/release.oci.age" "$RUNNER_TEMP/release.oci.age"
{ printf 'manifest=%s\n' "$(jq -er .manifest_digest "$root/tested.json")"; printf 'config=%s\n' "$(jq -er .config_digest "$root/tested.json")"; printf 'ef_catalog=%s\n' "$(jq -er .ef_catalog_sha256 "$root/tested.json")"; printf 'ef_history=%s\n' "$(jq -er .ef_history_sha256 "$root/tested.json")"; printf 'ef_count=%s\n' "$(jq -er .ef_count "$root/tested.json")"; printf 'cipher=%s\n' "$(sha256sum "$RUNNER_TEMP/release.oci.age" | cut -d' ' -f1)"; } >> "$GITHUB_OUTPUT"
