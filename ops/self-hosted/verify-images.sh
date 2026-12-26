#!/usr/bin/env bash
set -euo pipefail
images=$(/usr/bin/docker compose --env-file "$1" -p "$2" config --images)
[[ -n "$images" ]]
while IFS= read -r image; do
    if [[ ! "$image" =~ @sha256:[a-f0-9]{64}$ ]]; then
        echo 'SELF_HOSTED requires immutable image digests.' >&2
        exit 1
    fi
done <<< "$images"
