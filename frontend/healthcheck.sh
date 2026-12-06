#!/bin/ash
# shellcheck shell=dash
set -eu
# Health processes do not inherit exports made by the start command. Read the
# sole actual Caddy process, including when an init/shell remains PID 1.
pid=$(pidof caddy) || exit 1
case "$pid" in ''|*[!0-9]*) exit 1;; esac
test "$(readlink "/proc/$pid/exe")" = /usr/bin/caddy || exit 1
test -r "/proc/$pid/environ" || exit 1
start=$(awk '{print $22}' "/proc/$pid/stat") || exit 1
case "$start" in ''|*[!0-9]*) exit 1;; esac
read_caddy_port() {
  # Preserve record boundaries without depending on shell-specific NUL read.
  # Embedded newlines cannot manufacture a second PORT record. A failed proc
  # read is fatal, before parsing; no pipeline can hide its exit status.
  environment=$(LC_ALL=C tr '\n\000' '\001\n' < "/proc/$pid/environ") || return 1
  test -n "$environment" || return 1
  value=8080
  found=0
  while IFS= read -r entry; do
    case "$entry" in
      PORT=*)
        test "$found" -eq 0 || return 1
        found=1
        value=${entry#PORT=}
        ;;
    esac
  done <<EOF
$environment
EOF
  printf '%s' "$value"
}
port=$(read_caddy_port) || exit 1
case "$port" in *[!0-9]*) exit 1;; esac
test "$port" -ge 1 && test "$port" -le 65535 || exit 1
work=$(mktemp -d /tmp/aiflower-health.XXXXXX)
trap 'rm -f "$work/request" "$work/response"; rmdir "$work"' EXIT
trap 'exit 1' HUP INT TERM
# One raw loopback request. No proxy handling, DNS or redirect-following client.
printf 'GET /frontend-health HTTP/1.0\r\nHost: healthcheck.railway.app\r\nConnection: close\r\n\r\n' > "$work/request"
if ! (ulimit -f 8; timeout 2 nc -n -w 2 127.0.0.1 "$port" \
      < "$work/request" > "$work/response" 2>/dev/null); then
  exit 1
fi
awk 'BEGIN {RS="\r\n\r\n"}
     NR==1 {split($0, lines, "\r\n"); split(lines[1], status, " ");
            good=(status[1] ~ /^HTTP\/1[.][01]$/ && status[2]=="200")}
     NR==2 {good=(good && $0=="ok")}
     END {exit !(NR==2 && good)}' "$work/response"
current=$(awk '{print $22}' "/proc/$pid/stat") || exit 1
test "$current" = "$start" && test "$(readlink "/proc/$pid/exe")" = /usr/bin/caddy
