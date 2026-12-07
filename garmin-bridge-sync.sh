#!/usr/bin/env bash
# Bridge 30-minute full sync (activities + wellness), gated on being the active host.
# daily-metrics-sync runs afterwards via the unit's OnSuccess= (itself gated too).
HERE=$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")
. "$HERE/env.sh"
"$HERE/host.sh" is-active || { echo "not the active host; skipping"; exit 0; }
# the timer's catch-up fires on boot/resume ~10 s before the network is back, and a user
# manager has no network-online.target; still down after a minute, let the sync report it
for (( i = 0; i < ${GARMIN_NET_WAIT:-60}; i += 5 )); do
    timeout 5 bash -c '</dev/tcp/connect.garmin.com/443' 2>/dev/null && break; sleep 5
done
# The 1-minute watch fires in the same second as this timer and holds the bridge's locks for a few
# seconds; the bridge then skips the busy scope and still exits 0. Retry only that lock contention;
# other failures keep their original exit status.
tries=${BRIDGE_RETRY_MAX:-12} wait_s=${BRIDGE_RETRY_WAIT:-11}
retry_log=$(mktemp) || exit 1
trap 'rm -f "$retry_log"' EXIT
for (( attempt = 1; attempt <= tries; attempt++ )); do
    "$BRIDGE_BIN" sync --apply "$@" >"$retry_log" 2>&1
    result=$?
    cat "$retry_log"
    (( result == 0 )) || exit "$result"
    grep -q 'Another bridge instance is running' "$retry_log" || exit 0
    # Never retry a Garmin failure alongside a partially skipped sync.
    if grep -Eqi 'GarminBlocked|rate.limit|backing off|401|403|429|ERROR|Traceback' "$retry_log"; then
        exit 1
    fi
    (( attempt < tries )) || break
    echo "Bridge lock busy; retrying in $wait_s seconds ($attempt/$tries)"
    sleep "$wait_s"
done
echo "Bridge sync still busy after $tries attempts" >&2
exit 1
