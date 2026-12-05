#!/usr/bin/env bash
set -euo pipefail

evidence=${1:?evidence directory required}
work=$(mktemp -d "$RUNNER_TEMP/w07-go.XXXXXX")
container=""
cleanup() {
  if [[ -n "$container" ]]; then docker rm -f "$container" >/dev/null; fi
  rm -rf "$work"
}
trap cleanup EXIT
builder="ai-flower-w07-go:$GITHUB_SHA"
docker build --platform linux/amd64 --target caddy-build --tag "$builder" frontend
# GOSUMDB validates the pinned tool module graph during provisioning.
docker run --rm --cpus 2 --memory 1200m --pids-limit 160 \
  --mount "type=bind,source=$work,target=/output" \
  --entrypoint sh "$builder" -ec \
  'GOBIN=/output GOTOOLCHAIN=local go install golang.org/x/vuln/cmd/govulncheck@v1.10.0; go version -m /output/govulncheck > /output/tool.txt'
cp "$work/tool.txt" "$evidence/govulncheck-build-info.txt"
curl --fail --silent --show-error --location --retry 2 --max-time 120 \
  https://vuln.go.dev/vulndb.zip -o "$work/db.zip"
sha256sum "$work/db.zip" > "$evidence/go-db.sha256"
cp "$work/db.zip" "$evidence/go-db.zip"
python - "$work" <<'PY'
from pathlib import Path, PurePosixPath
from zipfile import ZipFile
import sys
root = Path(sys.argv[1])
with ZipFile(root/"db.zip") as archive:
    for item in archive.infolist():
        path = PurePosixPath(item.filename)
        if path.is_absolute() or ".." in path.parts or "\\" in item.filename:
            raise ValueError("Unsafe vulnerability database path")
    archive.extractall(root/"db")
PY
cp "$work/db/index/db.json" "$evidence/go-db-metadata.json"
container=$(docker create --network none "$COMMERCIAL_TEST_WEB_IMAGE")
docker cp "$container:/usr/bin/caddy" "$work/caddy"
docker cp "$container:/usr/share/doc/caddy/build-info.txt" "$evidence/caddy-build-info.txt"
docker rm "$container" >/dev/null
container=""
printf '%s\n' '8a110cbac478ea547328c1942dc69f99176ef38dca5e97d1fe82aaee14801f49  '"$work/caddy" | sha256sum -c -
for mode in source binary; do
  args=(./cmd/caddy)
  if [[ "$mode" == binary ]]; then args=(-mode binary /input/caddy); fi
  status=0
  docker run --rm --network none --cpus 2 --memory 1500m --pids-limit 180 \
    --mount "type=bind,source=$work,target=/input,readonly" --entrypoint /input/govulncheck \
    "$builder" -db file:///input/db -format json "${args[@]}" \
    > "$evidence/go-$mode.jsonl" || status=$?
  printf '%s\n' "$status" > "$evidence/go-$mode.exit"
  if [[ "$status" != 0 ]]; then echo "Go $mode gate failed" >&2; exit 1; fi
done
python .github/scripts/w07_go_record.py "$evidence" "$work/caddy"
