#!/usr/bin/env bash
set -euo pipefail

evidence=$1
work=$(mktemp -d "$RUNNER_TEMP/rc-trivy.XXXXXX")
archive="$work/trivy.tar.gz"
version=0.76.2
curl --fail --silent --show-error --location --retry 2 --max-time 90 \
  "https://github.com/aquasecurity/trivy/releases/download/v$version/trivy_${version}_Linux-64bit.tar.gz" -o "$archive"
echo "bc0fc726e017b8927a62b2d3531d7a84ee01769daf5c99ed866dced54089fdbf  $archive" | sha256sum -c
tar -xzf "$archive" -C "$work" trivy
scanner="$work/trivy"
cache="$work/cache"
"$scanner" image --cache-dir "$cache" --download-db-only --timeout 3m
"$scanner" version --cache-dir "$cache" --format json > "$evidence/trivy-version.json"

for component in backend frontend; do
  if [[ "$component" == backend ]]; then image=ai-flower-commercial-api:blockers
  else image=ai-flower-commercial-web:blockers
  fi
  docker image inspect --format '{{.Id}}' "$image" > "$evidence/$component-os.id"
  docker image save --output "$work/image.tar" "$image"
  status=0
  "$scanner" image --input "$work/image.tar" --cache-dir "$cache" --timeout 2m \
    --skip-db-update --offline-scan --ignorefile /dev/null --scanners vuln --pkg-types os --list-all-pkgs \
    --format json --output "$evidence/$component-os.json" || status=$?
  printf '%s\n' "$status" > "$evidence/$component-os.exit"
done
