#!/bin/sh
set -eu
# The archived Railway command exports PORT immediately before exec caddy.
# Docker exec/HEALTHCHECK inherits image env, so inspect PID 1's exec environment.
test -r /proc/1/environ || exit 1
port=$(tr '\000' '\n' < /proc/1/environ | sed -n 's/^PORT=//p')
port=${port:-8080}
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
