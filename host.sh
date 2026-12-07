#!/usr/bin/env bash
# Single-active-host guard for the background services (Garmin bridge, poll, metrics sync).
# Several machines can share one synced vault, but exactly one should run the services at a
# time. The elected machine is recorded in a small vault file (ACTIVE_HOST_FILE, default
# `active-host.md` in the vault root), so the election travels with whatever syncs the vault.
# Hostnames can collide (two machines installed from the same image), so the identity is
# /etc/machine-id plus a label you choose.
#
#   host.sh status            show the active host and whether this machine is it
#   host.sh takeover [label]  make this machine the active host (run it on the standby when the main one is down)
#   host.sh release           clear the election (every host idles until a takeover)
#   host.sh is-active         exit 0 if this machine is active (used by the wrappers); HOST_FORCE=1 overrides
set -euo pipefail
HERE=$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")
. "$HERE/env.sh"
[ -n "$VAULT" ] && [ -d "$VAULT" ] || { echo "VAULT is not set to an existing folder (see $GIO_ENV)" >&2; exit 2; }
FILE="${ACTIVE_HOST_FILE:-active-host.md}"
case "$FILE" in /*) ;; *) FILE="$VAULT/$FILE" ;; esac
ME=$(cat /etc/machine-id)
label_default=$(tailscale status --self --json 2>/dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin)["Self"]["DNSName"].split(".")[0])' 2>/dev/null || hostname)

active_id() { [ -f "$FILE" ] && awk 'NR==1{print $1}' "$FILE" || true; }
active_label() { [ -f "$FILE" ] && awk 'NR==1{$1=""; sub(/^ /,""); print}' "$FILE" || true; }

case "${1:-status}" in
  status)
    if [ -z "$(active_id)" ]; then echo "no active host (services idle everywhere)"; else
      echo "active host: $(active_label) [$(active_id)]"
      [ "$(active_id)" = "$ME" ] && echo "this machine ($label_default) IS the active host" || echo "this machine ($label_default) is NOT active"
    fi ;;
  takeover)
    label="${2:-$label_default}"
    mkdir -p "$(dirname "$FILE")"
    printf '%s %s\n%s\n' "$ME" "$label" "elected $(date -Is) from $(hostname)" > "$FILE"
    echo "this machine ($label) is now the active host; the previous host idles as soon as this file syncs to it" ;;
  release)
    : > "$FILE"; echo "released; no host is active" ;;
  is-active)
    [ "${HOST_FORCE:-0}" = "1" ] && exit 0
    [ "$(active_id)" = "$ME" ] ;;
  *) echo "usage: host.sh status|takeover [label]|release|is-active" >&2; exit 2 ;;
esac
