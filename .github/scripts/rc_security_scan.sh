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
  if [[ "$component" == backend ]]; then image=${COMMERCIAL_TEST_API_IMAGE:?missing Backend image ID}
  else image=${COMMERCIAL_TEST_WEB_IMAGE:?missing Frontend image ID}
  fi
  docker image inspect --format '{{.Id}}' "$image" | grep -Fx "$image"
  docker image save --output "$work/image.tar" "$image"
  # Engine IDs can identify a manifest index. Trivy identifies the config
  # of the single platform image exported from the same immutable ID.
  python - "$work/image.tar" > "$evidence/$component-os.id" <<'PY'
import hashlib
import json
import sys
import tarfile

with tarfile.open(sys.argv[1], "r") as archive:
    [manifest] = json.load(archive.extractfile("manifest.json"))
    config = archive.extractfile(manifest["Config"]).read()
    metadata = json.loads(config)
    if (metadata["os"], metadata["architecture"]) != ("linux", "amd64"):
        raise ValueError("unexpected Commercial RC image platform")
    print("sha256:" + hashlib.sha256(config).hexdigest())
PY
  status=0
  "$scanner" image --input "$work/image.tar" --cache-dir "$cache" --timeout 2m \
    --skip-db-update --offline-scan --ignorefile /dev/null --scanners vuln --pkg-types os --list-all-pkgs \
    --format json --output "$evidence/$component-os.json" || status=$?
  printf '%s\n' "$status" > "$evidence/$component-os.exit"
done
