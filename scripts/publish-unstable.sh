#!/usr/bin/env bash
set -euo pipefail

fail() { echo "$*" >&2; exit 1; }

[[ ${GITHUB_ACTIONS:-} == true && ${GITHUB_EVENT_NAME:-} == workflow_run &&
   ${GITHUB_REF:-} == refs/heads/main && ${GITHUB_REPOSITORY:-} == Jetscale-ai/Thruster ]] ||
  fail 'Run only in the main-branch unstable publisher.'

repo="repos/$GITHUB_REPOSITORY"
run_url="$GITHUB_SERVER_URL/$GITHUB_REPOSITORY/actions/runs"
require_current_source() {
  local current
  current=$(gh api "$repo/git/ref/heads/unstable" --jq '.object.sha')
  [[ $current == "$SOURCE_SHA" ]] || fail 'Unstable tip changed; not publishing.'
}

stable=$(gh api "$repo/releases/latest" --jq 'select(.prerelease == false and .draft == false) | .tag_name')
[[ $stable =~ ^v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]] || fail 'No stable SemVer baseline.'
[[ $GITHUB_RUN_ID =~ ^[1-9][0-9]*$ && $GITHUB_RUN_ATTEMPT =~ ^[1-9][0-9]*$ ]] || fail 'Invalid publication run identity.'
version="${stable#v}-unstable.$GITHUB_RUN_ID.$GITHUB_RUN_ATTEMPT"
tag="v$version"

require_current_source
[[ $(gh api "$repo/git/matching-refs/tags/$tag" --jq length) == 0 ]] || fail "Git tag already exists: $tag"
[[ $(gh api graphql -f 'query=query($tag: String!) {
  repository(owner: "Jetscale-ai", name: "Thruster") { release(tagName: $tag) { id } }
}' -f tag="$tag" --jq '.data.repository | . != null and .release == null') == true ]] || fail "Release already exists or could not be checked: $tag"

work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
export DOCKER_CONFIG="$work/docker"

manifest_status() {
  local image=$1 token=$2
  printf 'header = "Authorization: Bearer %s"\n' "$token" |
    curl --config - --silent --show-error --head --connect-timeout 10 --max-time 30 \
      --header 'Accept: application/vnd.oci.image.manifest.v1+json, application/vnd.oci.image.index.v1+json, application/vnd.docker.distribution.manifest.v2+json, application/vnd.docker.distribution.manifest.list.v2+json' \
      --dump-header "$work/headers" --output /dev/null --write-out '%{http_code}' \
      "https://ghcr.io/v2/jetscale-ai/$image/manifests/$version"
}

targets=(thruster thruster-dev)
declare -A tokens digests
for image in "${targets[@]}"; do
  # These packages are public. Authorization or transport errors are not absence.
  token=$(curl --fail --silent --show-error --connect-timeout 10 --max-time 30 \
    "https://ghcr.io/token?service=ghcr.io&scope=repository:jetscale-ai/$image:pull" | jq -er '.token')
  [[ $token =~ ^[a-zA-Z0-9_./+=~-]+$ ]] || fail "Invalid registry response for $image."
  tokens[$image]=$token
  status=$(manifest_status "$image" "$token")
  [[ $status == 404 ]] || fail "Registry tag exists or could not be checked: $image:$version"
done

# Load data from the verified build; do not execute the candidate with write credentials.
docker image load --input "$1"
for image in "${targets[@]}"; do
  [[ $(docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' \
    "thruster-test:$image") == "$SOURCE_SHA" ]] || fail "Wrong image revision: $image"
done
printf '%s' "$GH_TOKEN" | docker login ghcr.io --username "$GITHUB_ACTOR" --password-stdin
for image in "${targets[@]}"; do
  require_current_source
  ref="ghcr.io/jetscale-ai/$image:$version"
  docker image tag "thruster-test:$image" "$ref"
  docker image push "$ref" | tee "$work/push"
  digest=$(awk '$2 == "digest:" { print $3 }' "$work/push")
  [[ $digest =~ ^sha256:[0-9a-f]{64}$ ]] || fail "No push digest for $ref."
  status=$(manifest_status "$image" "${tokens[$image]}")
  [[ $status == 200 ]] || fail "Cannot read published manifest: $ref"
  actual=$(awk 'tolower($1) == "docker-content-digest:" { sub(/\r$/, "", $2); print $2 }' "$work/headers")
  [[ $actual == "$digest" ]] || fail "Registry digest mismatch for $ref."
  digests[$image]=$digest
done

require_current_source
# Creating a ref is atomic and refuses to replace an existing tag.
created=$(gh api --method POST "$repo/git/refs" -f ref="refs/tags/$tag" -f sha="$SOURCE_SHA" --jq '.object.sha')
[[ $created == "$SOURCE_SHA" ]] || fail "Tag SHA mismatch: $tag"

cat > "$work/notes" <<EOF
Source: \`$SOURCE_SHA\`

- Validation: [$SOURCE_RUN attempt $SOURCE_ATTEMPT]($run_url/$SOURCE_RUN/attempts/$SOURCE_ATTEMPT)
- Publication: [$GITHUB_RUN_ID attempt $GITHUB_RUN_ATTEMPT]($run_url/$GITHUB_RUN_ID/attempts/$GITHUB_RUN_ATTEMPT), using Thruster's GitHub Actions token
- Runtime: \`ghcr.io/jetscale-ai/thruster@${digests[thruster]}\`
- Dev: \`ghcr.io/jetscale-ai/thruster-dev@${digests[thruster-dev]}\`
EOF
require_current_source
release_url=$(gh api --method POST "$repo/releases" -f tag_name="$tag" -f name="$tag" \
  -f target_commitish="$SOURCE_SHA" -F "body=@$work/notes" -F prerelease=true -f make_latest=false \
  --jq 'select(.prerelease == true and .draft == false) | .html_url')
[[ -n $release_url ]] || fail "Could not verify the prerelease: $tag"
{
  printf '## [Thruster %s](%s)\n\n' "$tag" "$release_url"
  cat "$work/notes"
} >> "$GITHUB_STEP_SUMMARY"
