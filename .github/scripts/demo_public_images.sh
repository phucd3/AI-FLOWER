#!/usr/bin/env bash
set -euo pipefail

evidence="$RUNNER_TEMP/demo-public-images"
mkdir -p "$evidence"
backend="ai-flower-release-api:$GITHUB_SHA"
frontend="ai-flower-release-web:$GITHUB_SHA"
build_flags=()
[[ "${W07_FULL_SCAN:-}" != 1 ]] || build_flags+=(--no-cache)
labels=(--label "org.opencontainers.image.revision=$GITHUB_SHA"
        --label "org.opencontainers.image.source=https://github.com/phucd3/AI-FLOWER")

docker build "${build_flags[@]}" --platform linux/amd64 --provenance=false --sbom=false "${labels[@]}" --metadata-file "$evidence/backend-build.json" \
  --tag "$backend" --file backend/Dockerfile.commercial backend
# The public bundle uses the allowed open-tile fallback. Do not bake a
# credential-bearing VIETMAP tile URL into a distributable image.
docker build "${build_flags[@]}" --platform linux/amd64 --provenance=false --sbom=false "${labels[@]}" --metadata-file "$evidence/frontend-build.json" \
  --tag "$frontend" --file frontend/Dockerfile \
  --build-arg VITE_COMMERCIAL_LIVE=true \
  --build-arg VITE_COMMERCIAL_TERMS_APPROVED=true \
  --build-arg VITE_COMMERCIAL_PUBLIC_REGISTRATION_TERMS=true \
  --build-arg VITE_COMMERCIAL_PUBLIC_REGISTRATION_TERMS_APPROVED=true \
  --build-arg 'VITE_COMMERCIAL_OPERATOR_NAME=Trương Thành Phúc – AI FLOWER' \
  --build-arg 'VITE_COMMERCIAL_OPERATOR_ADDRESS=48 Ngọc Trục, phường Đại Mỗ, thành phố Hà Nội, Việt Nam' \
  --build-arg VITE_COMMERCIAL_SUPPORT_EMAIL=floweraimarket@gmail.com \
  --build-arg VITE_COMMERCIAL_ORDERS_RETENTION_MONTHS=24 \
  --build-arg VITE_COMMERCIAL_DELIVERY_EVIDENCE_RETENTION_MONTHS=12 \
  --build-arg VITE_COMMERCIAL_PAYMENTS_RETENTION_MONTHS=120 frontend

scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT
export COMMERCIAL_TEST_API_IMAGE
export COMMERCIAL_TEST_WEB_IMAGE
COMMERCIAL_TEST_API_IMAGE=$(docker image inspect --format '{{.Id}}' "$backend")
COMMERCIAL_TEST_WEB_IMAGE=$(docker image inspect --format '{{.Id}}' "$frontend")

for component in backend frontend; do
  image=$COMMERCIAL_TEST_API_IMAGE
  [[ "$component" != frontend ]] || image=$COMMERCIAL_TEST_WEB_IMAGE
  docker image save --output "$scratch/image.tar" "$image"
  python .github/scripts/demo_public_image_audit.py "$scratch/image.tar" "$component" "$GITHUB_SHA" \
    > "$evidence/$component-content.json"
done

{
  printf 'DEMO_RELEASE_BACKEND_ID=%s\n' "$COMMERCIAL_TEST_API_IMAGE"
  printf 'DEMO_RELEASE_FRONTEND_ID=%s\n' "$COMMERCIAL_TEST_WEB_IMAGE"
} >> "$GITHUB_ENV"
# Hotfix scans run in exclusive phase directories after runtime contracts.
if [[ "${W07_BUILD_ONLY:-}" == 1 ]]; then exit 0; fi

rc=0
(cd frontend && npm audit --json --audit-level=high --package-lock-only) > "$evidence/npm-audit.json" || rc=$?
echo "$rc" > "$evidence/npm-audit.exit"
docker run --rm --network none "$COMMERCIAL_TEST_API_IMAGE" python -c 'from importlib.metadata import distributions; print("\n".join(sorted("{}=={}".format(p.metadata["Name"], p.version) for p in distributions())))' > "$evidence/backend-runtime.txt"
python -m pip install --quiet pip-audit
rc=0
python -m pip_audit --strict --no-deps --disable-pip --format json \
  -r "$evidence/backend-runtime.txt" > "$evidence/python-audit.json" || rc=$?
echo "$rc" > "$evidence/python-audit.exit"
FLOWER_SCAN_IMAGE_SECRETS=1 bash .github/scripts/rc_security_scan.sh "$evidence"
python .github/scripts/rc_security_gate.py "$evidence"
