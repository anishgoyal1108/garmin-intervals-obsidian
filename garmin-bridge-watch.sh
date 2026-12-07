#!/usr/bin/env bash
# Bridge 1-minute watch, gated on being the active host. When the watch found or enriched
# an activity, immediately pushes it into the vault (activities-only sync) instead of
# waiting for the 30-min sync.
set -o pipefail
HERE=$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")
. "$HERE/env.sh"
"$HERE/host.sh" is-active || { echo "not the active host; skipping"; exit 0; }
out=$("$BRIDGE_BIN" watch --apply 2>&1)
rc=$?
printf '%s\n' "$out"
if [ $rc -eq 0 ] && printf '%s' "$out" | grep -Eq '"(new|enriched|files)": *[1-9]'; then
  echo "watch found new activity data -> fast vault sync"
  "$HERE/daily-metrics-sync.py" --activities-only --no-aw
fi
exit $rc
