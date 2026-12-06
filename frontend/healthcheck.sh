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
mkfifo "$work/request"
# Keep the sending side open until the response arrives. Early stdin EOF makes
# netcat half-close TCP and can cancel a legitimate reverse-proxy request (499).
exec 3<> "$work/request"
printf 'GET /frontend-health HTTP/1.0\r\nHost: healthcheck.railway.app\r\nConnection: close\r\n\r\n' >&3
status=0
(ulimit -f 8; timeout 2 nc -n -w 1 127.0.0.1 "$port" \
      < "$work/request" > "$work/response") 2>/dev/null || status=$?
# BusyBox nc can wait for stdin after a complete HTTP/1.0 response. The outer
# deadline terminates that wait; it never makes an absent/partial body valid.
case "$status" in 0|143) ;; *) exit 1;; esac
exec 3>&-
LC_ALL=C awk -v bytes="$(wc -c < "$work/response")" 'BEGIN {RS="\r\n\r\n"}
     NR==1 {header_bytes=length($0); n=split($0, lines, "\r\n"); split(lines[1], status, " ");
            good=(status[1] ~ /^HTTP\/1[.][01]$/ && status[2]=="200"); lengths=0;
            for (i=2;i<=n;i++) {
              field=tolower(lines[i]);
              if (field ~ /^content-length:/) {lengths++; good=(good && field ~ /^content-length:[ \t]*2[ \t]*$/)}
              if (field ~ /^(transfer-encoding|content-encoding):/) good=0;
            }
            good=(good && lengths==1)}
     NR==2 {good=(good && $0=="ok")}
     END {exit !(NR==2 && good && bytes==header_bytes+6)}' "$work/response"
current=$(awk '{print $22}' "/proc/$pid/stat") || exit 1
test "$current" = "$start" && test "$(readlink "/proc/$pid/exe")" = /usr/bin/caddy
