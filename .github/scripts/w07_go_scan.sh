#!/usr/bin/env bash
set -euo pipefail

evidence=${1:?evidence directory required}
work=$(mktemp -d "$RUNNER_TEMP/w07-go.XXXXXX")
container=""
initialized=0
cleanup() {
  local result=$?
  trap - EXIT
  if [[ -n "$container" ]]; then
    if ! docker rm -f "$container" >/dev/null; then
      if [[ "$result" == 0 ]]; then result=1; fi
    fi
  fi
  if ! rm -rf "$work"; then
    if [[ "$result" == 0 ]]; then result=1; fi
  fi
  if [[ "$initialized" == 1 ]]; then
    if ! python .github/scripts/w07_go_run.py finish "$evidence" "$result"; then
      if [[ "$result" == 0 ]]; then result=1; fi
    fi
  fi
  exit "$result"
}
trap cleanup EXIT
builder="ai-flower-w07-go:$GITHUB_SHA"
python .github/scripts/w07_go_run.py init "$evidence"
initialized=1
python .github/scripts/w07_go_run.py stage "$evidence" builder
docker build --platform linux/amd64 --target caddy-build --tag "$builder" frontend
python .github/scripts/w07_go_run.py metadata "$evidence" "$work" "$builder"
# GOSUMDB validates the pinned tool module graph during provisioning.
python .github/scripts/w07_go_run.py stage "$evidence" provisioning
docker run --rm --cpus 2 --memory 1200m --pids-limit 160 \
  --mount "type=bind,source=$work,target=/output" \
  --entrypoint sh "$builder" -ec \
  'GOBIN=/output GOTOOLCHAIN=local go install golang.org/x/vuln/cmd/govulncheck@v1.10.0; go version -m /output/govulncheck > /output/tool.txt'
cp "$work/tool.txt" "$evidence/govulncheck-build-info.txt"
python .github/scripts/w07_go_run.py metadata "$evidence" "$work" "$builder"
python .github/scripts/w07_go_run.py stage "$evidence" database
python .github/scripts/w07_go_database.py "$evidence" "$work"
python .github/scripts/w07_go_run.py metadata "$evidence" "$work" "$builder"
python .github/scripts/w07_go_run.py stage "$evidence" extracting
container=$(docker create --network none "$COMMERCIAL_TEST_WEB_IMAGE")
docker cp "$container:/usr/bin/caddy" "$work/caddy"
docker cp "$container:/usr/share/doc/caddy/build-info.txt" "$evidence/caddy-build-info.txt"
docker rm "$container" >/dev/null
container=""
python .github/scripts/w07_go_run.py metadata "$evidence" "$work" "$builder"
printf '%s\n' '015642816cacc8e0494941d9174a2538c1952f2eba1b7a934231df0432c45747  '"$work/caddy" | sha256sum -c -
python .github/scripts/w07_go_run.py prepare "$evidence" "$work" "$builder"
for mode in source binary; do
  python .github/scripts/w07_go_run.py run "$evidence" "$work" "$mode"
done
python .github/scripts/w07_go_run.py stage "$evidence" recording
python .github/scripts/w07_go_record.py "$evidence" "$work/caddy"
