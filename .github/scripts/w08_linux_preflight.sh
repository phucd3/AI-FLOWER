#!/usr/bin/env bash
# Run from a disposable Linux runner with the same runtimes as W08.
set -euo pipefail
umask 077

source_repo=$(realpath "${1:?Pass the local candidate repository path}")
revision=${2:?Pass the full candidate SHA}
[[ "$revision" =~ ^[0-9a-f]{40}$ && "$(uname -s)" == Linux && -z "${GITHUB_ACTIONS:-}" ]]
[[ "$(python -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')" == 3.12 ]]
[[ "$(node --version)" == v22.* ]]
work=$(mktemp -d "${TMPDIR:-/tmp}/aiflower-w08.XXXXXXXX")
export RUNNER_TEMP="$work/evidence"
mkdir "$RUNNER_TEMP"
printf 'Local preflight evidence: %s\n' "$RUNNER_TEMP"

# Keep existing public refs in scope and add exactly the proposed local commit.
git clone --quiet --no-checkout https://github.com/phucd3/AI-FLOWER.git "$work/source"
cd "$work/source"
git fetch --quiet --no-tags "$source_repo" "$revision"
git update-ref refs/heads/w08-local-preflight "$revision"
git -c core.autocrlf=false checkout --quiet --detach "$revision"
[[ "$(git rev-parse HEAD)" == "$revision" && -z "$(git status --porcelain)" ]]
python -m venv "$work/python"
export PATH="$work/python/bin:$PATH"
python -m pip install -r backend/requirements-dev.txt pip-audit==2.10.1
export GITHUB_SHA="$revision" GITHUB_ENV="$work/image-env"
: > "$GITHUB_ENV"
unset FLOWER_GO_CANONICAL_SNAPSHOT FLOWER_FULL_CERTIFICATION

status=0
printf 'candidate\t%s\nscope\tLOCAL_PREFLIGHT\n' "$revision" > "$RUNNER_TEMP/gates.tsv"
record() {
  printf '%s\t%s\t%s\n' "$1" "$2" "${3:-}" | tee -a "$RUNNER_TEMP/gates.tsv"
}
run_gate() {
  local gate=$1
  shift
  if "$@" > "$RUNNER_TEMP/$gate.log" 2>&1; then
    record "$gate" PASS
  else
    record "$gate" FAIL
    status=1
    return 1
  fi
}
blocked() {
  record "$1" BLOCKED "$2"
  status=1
}

scanner=ghcr.io/gitleaks/gitleaks:v8.30.0@sha256:691af3c7c5a48b16f187ce3446d5f194838f91238f27270ed36eef6359a574d9
scanner_canary() (
  local status=0
  mkdir "$work/canary" || exit
  token="ghp_$(openssl rand -hex 18)" || exit
  printf 'token = "%s"\n' "$token" > "$work/canary/canary.txt" || exit
  docker run --rm --network none -v "$work/canary:/canary:ro" "$scanner" \
    dir --redact=100 --no-banner --exit-code=23 /canary || status=$?
  rm -f "$work/canary/canary.txt"
  [[ "$status" -eq 23 ]]
)
run_gate gitleaks-canary scanner_canary || :
run_gate gitleaks docker run --rm --network none \
  --env GIT_CONFIG_COUNT=1 --env GIT_CONFIG_KEY_0=safe.directory --env GIT_CONFIG_VALUE_0=/repo \
  -v "$PWD:/repo:ro" -w /repo "$scanner" git --redact=100 --log-opts=--all /repo || :

backend_tests() (
  cd backend || exit
  export APP_ENV=test DATABASE_URL=sqlite:///:memory:
  export JWT_SECRET DELIVERY_OTP_SECRET DELIVERY_OTP_LEGACY_SECRET
  JWT_SECRET=$(openssl rand -hex 32) || exit
  DELIVERY_OTP_SECRET=$(openssl rand -hex 32) || exit
  DELIVERY_OTP_LEGACY_SECRET=$(openssl rand -hex 32) || exit
  python -m pytest -q -rs tests/test_*.py --junitxml="$RUNNER_TEMP/backend-unit-raw.xml"
)
if run_gate backend-unit backend_tests; then
  export BUSINESS_UNIT_JUNIT="$RUNNER_TEMP/backend-unit-raw.xml"
  export BUSINESS_PG_EVIDENCE="$RUNNER_TEMP/business-pg-closure"
  run_gate postgres-closure python -B .github/scripts/business_pg_closure.py --local-preflight || :
else
  blocked postgres-closure 'Backend baseline contains failures'
fi
if [[ -s "$RUNNER_TEMP/backend-unit-raw.xml" ]]; then
  python -B .github/scripts/business_pg_closure.py --sanitize-junit \
    "$RUNNER_TEMP/backend-unit-raw.xml" "$RUNNER_TEMP/backend-unit.xml"
  mv "$RUNNER_TEMP/backend-unit-raw.xml" "$work/backend-unit-raw.xml"
fi

frontend_tests() (
  cd frontend || exit
  npm ci || exit
  node --test test/*.test.js || exit
  npm run build
)
browser_tests() (
  cd frontend || exit
  npx playwright install chromium || exit
  export BROWSER_EXECUTABLE
  BROWSER_EXECUTABLE=$(node -p 'require("playwright").chromium.executablePath()') || exit
  export VITE_COMMERCIAL_LIVE=true COMMERCIAL_UI_ORIGIN=http://127.0.0.1:5177
  export COMMERCIAL_UI_EVIDENCE="$RUNNER_TEMP/commercial-ui"
  node node_modules/vite/bin/vite.js --host 127.0.0.1 --port 5177 --strictPort &
  pid=$!
  trap 'kill "$pid" 2>/dev/null || true' EXIT
  for _ in {1..30}; do
    kill -0 "$pid" || exit
    if curl --silent --fail --max-time 2 "$COMMERCIAL_UI_ORIGIN/" >/dev/null; then
      node e2e/commercial-ui-ux.mjs
      exit
    fi
    sleep 1
  done
  exit 1
)
if run_gate frontend-unit frontend_tests; then
  run_gate commercial-ui browser_tests || :
else
  blocked commercial-ui 'Frontend build failed'
fi

academic() (
  export ACADEMIC_TEST_API_IMAGE="$DEMO_RELEASE_BACKEND_ID" ACADEMIC_AI_SCREENSHOTS="$RUNNER_TEMP/academic-screenshots"
  export BROWSER_EXECUTABLE
  BROWSER_EXECUTABLE=$(cd frontend && node -p 'require("playwright").chromium.executablePath()') || exit
  docker build --platform linux/amd64 --label "org.opencontainers.image.revision=$GITHUB_SHA" \
    --build-arg VITE_ACADEMIC_DEMO=true --build-arg VITE_COMMERCIAL_LIVE=false \
    --tag "aiflower-local-academic:$GITHUB_SHA" --file frontend/Dockerfile frontend || exit
  ACADEMIC_TEST_WEB_IMAGE=$(docker image inspect --format '{{.Id}}' "aiflower-local-academic:$GITHUB_SHA") || exit
  export ACADEMIC_TEST_WEB_IMAGE
  python -B backend/tests/integration/run_academic_public.py
)

ci04() (
  rollback='ghcr.io/phucd3/ai-flower-demo-backend@sha256:42cf8e375fa2a692ecdeb6b4a4a639bb29f5fd5c6ce6850407b42600b4c8f5aa'
  docker pull --platform linux/amd64 "$rollback" || exit
  CI04_ROLLBACK_IMAGE=$(docker image inspect --format '{{.Id}}' "$rollback") || exit
  export CI04_ROLLBACK_IMAGE
  python -B .github/scripts/w07_ci04_contract.py "$evidence"
)

run_gate policy-contract python -m unittest discover -s .github/scripts/tests -v || :
if run_gate image-build env W07_BUILD_ONLY=1 W07_FULL_SCAN=1 bash .github/scripts/demo_public_images.sh; then
  # The exact build script writes only the two verified image IDs.
  source "$GITHUB_ENV"
  export COMMERCIAL_TEST_API_IMAGE="$DEMO_RELEASE_BACKEND_ID"
  export COMMERCIAL_TEST_WEB_IMAGE="$DEMO_RELEASE_FRONTEND_ID"
  export GITHUB_RUN_ID=0 GITHUB_RUN_ATTEMPT=1 GITHUB_REPOSITORY=phucd3/AI-FLOWER GITHUB_REF_NAME=w08-local-preflight
  export W07_FULL_SCAN=1
  evidence="$RUNNER_TEMP/demo-public-images"
  if run_gate image-binding python .github/scripts/w07_bind.py "$evidence"; then
    run_gate runtime python .github/scripts/w07_runtime_contract.py "$evidence" || :
    run_gate academic academic || :
    postgres='pgvector/pgvector@sha256:484e838076e04939d27d3e176e91c86eea96236126023be8d3059761122e579f'
    if run_gate postgres-image docker pull "$postgres"; then
      run_gate p2-contract python -B .github/scripts/w07_p2_contract.py "$evidence" || :
    else
      blocked p2-contract 'Pinned PostgreSQL image unavailable'
    fi
    run_gate ci04 ci04 || :
    go_done=false
    scan_done=false
    if run_gate go-report-generation bash .github/scripts/w07_go_scan.sh "$evidence"; then go_done=true; fi
    if run_gate image-report-generation python .github/scripts/w07_scan.py "$evidence" pre; then scan_done=true; fi
    if "$go_done" && "$scan_done"; then
      # The actual Go database and reports are bound to the same image and run.
      # Use the Hosted admission checks without sealing or publishing locally.
      run_gate scanner-and-runtime-admission python -c '
import sys
sys.path.insert(0, ".github/scripts")
from w07_certification import verify_pair
verify_pair(sys.argv[1], sys.argv[2], sealed=False)
' "$evidence" "$revision" || :
    else
      blocked scanner-and-runtime-admission 'Mandatory scanner reports incomplete'
    fi
  else
    blocked image-dependent-gates 'Exact image binding failed'
  fi
else
  blocked image-dependent-gates 'Exact candidate images could not be built'
fi

(
  cd "$RUNNER_TEMP"
  find . -type f ! -name SHA256SUMS ! -name '*-raw.xml' ! -name 'raw-*.xml' -print0 |
    sort -z | xargs -0 -r sha256sum > SHA256SUMS
  test -s SHA256SUMS
  sha256sum -c SHA256SUMS
)
exit "$status"
