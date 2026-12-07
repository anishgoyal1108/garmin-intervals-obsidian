#!/usr/bin/env bash
# Set this machine up as a (standby or active) host:
#   • garmin-intervals-bridge (Garmin Connect → Intervals.icu) in ~/.venvs/gib
#   • daily-metrics-sync (Intervals + bridge archive → daily-note frontmatter, Garmin → activity notes)
#   • garmin-activities-poll (watch activities from Garmin Connect every 5 min via a garmin-connect MCP server)
#   • systemd --user timers, gated by host.sh so only the elected machine runs them
#
#   install-host.sh --vault DIR                 # fresh install; asks for the Intervals key, runs the Garmin login
#   install-host.sh --from [USER@]HOST[:PORT]   # copy the env file, the Garmin tokens and ~/.garmin-mcp from a machine
#                                               # that is already set up (scp; --ssh-key FILE picks the key, port 22 by default)
#   install-host.sh --takeover [LABEL]          # also elect this machine (do this on the standby when the main one is down)
#   install-host.sh --no-enable                 # install scripts and units without enabling the timers
#
# Idempotent: re-run after pulling changes to refresh units and symlinks.
set -euo pipefail
HERE=$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")
CONF="$HOME/.config/garmin-intervals-obsidian"
ENVF="${GIO_ENV:-$CONF/env}"
VAULT_ARG=""; FROM=""; SSH_KEY=""; TAKEOVER=0; LABEL=""; ENABLE=1
while [ $# -gt 0 ]; do case "$1" in
  --vault) VAULT_ARG="$2"; shift 2;;
  --from) FROM="$2"; shift 2;;
  --ssh-key) SSH_KEY="$2"; shift 2;;
  --takeover) TAKEOVER=1; shift; if [ $# -gt 0 ] && [ "${1#--}" = "$1" ]; then LABEL="$1"; shift; fi;;
  --no-enable) ENABLE=0; shift;;
  -h|--help) sed -n '2,15p' "$0"; exit 0;;
  *) echo "unknown argument $1" >&2; exit 2;;
esac; done

set_key() {  # set_key KEY VALUE: replace (or add) one line of the env file, the value written literally
  python3 - "$ENVF" "$1" "$2" <<'PY'
import re, sys
path, key, val = sys.argv[1:4]
try:
    lines = open(path, encoding="utf-8").read().splitlines()
except OSError:
    lines = []
new, done = f'{key}="{val}"' if " " in val else f"{key}={val}", False
for i, ln in enumerate(lines):
    if re.match(rf"\s*#?\s*{re.escape(key)}=", ln) and not done:
        lines[i], done = new, True
if not done:
    lines.append(new)
open(path, "w", encoding="utf-8").write("\n".join(lines) + "\n")
PY
}
get_key() { sed -n "s/^$1=//p" "$ENVF" 2>/dev/null | head -1 | sed -e 's/^"//' -e 's/"$//'; }

echo "== 1. python venv + bridge"
[ -x "$HOME/.venvs/gib/bin/garmin-intervals-bridge" ] || { python3 -m venv "$HOME/.venvs/gib"; "$HOME/.venvs/gib/bin/pip" install -q garmin-intervals-bridge; }
python3 -c "import yaml" 2>/dev/null || echo "   ! PyYAML missing: install your distribution's python-yaml / python3-yaml package"
command -v npx >/dev/null || echo "   ! npx missing: install npm (garmin-activities-poll starts the garmin-connect MCP server with it)"

echo "== 2. config + tokens"
mkdir -p "$CONF" "$HOME/.local/share/garmin-intervals-bridge/tokens" "$HOME/.local/bin" "$HOME/.config/systemd/user"
chmod 700 "$CONF"
if [ -n "$FROM" ]; then
  PORT="${FROM##*:}"; if [ "$PORT" = "$FROM" ]; then PORT=22; else FROM="${FROM%:*}"; fi
  case "$FROM" in *@*) RUSER="${FROM%@*}"; RHOST="${FROM#*@}";; *) RUSER="$USER"; RHOST="$FROM";; esac
  # a Tailscale machine name resolves through `tailscale ip` even where MagicDNS does not
  if command -v tailscale >/dev/null; then TSIP=$(tailscale ip -4 "$RHOST" 2>/dev/null | head -1 || true); [ -z "$TSIP" ] || RHOST="$TSIP"; fi
  SCP=(scp -q -P "$PORT" -o StrictHostKeyChecking=accept-new)
  if [ -n "$SSH_KEY" ]; then
    [ -f "$SSH_KEY" ] || { echo "ssh key $SSH_KEY not found" >&2; exit 1; }
    SCP+=(-i "$SSH_KEY" -o IdentitiesOnly=yes)
  fi
  FROM="$RUSER@$RHOST"
  "${SCP[@]}" "$FROM:.config/garmin-intervals-obsidian/env" "$ENVF"
  "${SCP[@]}" -r "$FROM:.local/share/garmin-intervals-bridge/tokens/." "$HOME/.local/share/garmin-intervals-bridge/tokens/"
  mkdir -p -m 700 "$HOME/.garmin-mcp"
  "${SCP[@]}" -r "$FROM:.garmin-mcp/." "$HOME/.garmin-mcp/" && chmod -R go-rwx "$HOME/.garmin-mcp" \
    || echo "   ! no ~/.garmin-mcp on $FROM: garmin-activities-poll needs a launcher there (see the README)"
  echo "   copied the env file, Garmin tokens and MCP launcher from $FROM (port $PORT)"
  [ -z "$VAULT_ARG" ] || set_key VAULT "$VAULT_ARG"   # the vault may live elsewhere on this machine
elif [ ! -f "$ENVF" ]; then
  cp "$HERE/.env.example" "$ENVF"
  [ -n "$VAULT_ARG" ] || read -rp "   Vault folder: " VAULT_ARG
  set_key VAULT "$VAULT_ARG"
  read -rp "   Intervals.icu API key: " k
  set_key INTERVALS_API_KEY "$k"
elif [ -n "$VAULT_ARG" ]; then
  set_key VAULT "$VAULT_ARG"
fi
chmod 600 "$ENVF"
VAULT=$(get_key VAULT); VAULT="${VAULT/#\~/$HOME}"
[ -d "$VAULT" ] || { echo "vault not found at '$VAULT' (pass --vault DIR, or fix VAULT in $ENVF)" >&2; exit 1; }
if [ -z "$(ls -A "$HOME/.local/share/garmin-intervals-bridge/tokens" 2>/dev/null)" ]; then
  echo "   Garmin login (interactive; MFA ok; never retry a 429 in a loop):"
  ( . "$HERE/env.sh"; "$BRIDGE_BIN" login )
fi

echo "== 3. scripts + units"
for s in daily-metrics-sync.py garmin-bridge-watch.sh garmin-bridge-sync.sh garmin-activities-poll.py host.sh; do
  chmod +x "$HERE/$s"; ln -sf "$HERE/$s" "$HOME/.local/bin/$s"
done
cp "$HERE"/systemd/*.service "$HERE"/systemd/*.timer "$HOME/.config/systemd/user/"
systemctl --user daemon-reload
if [ $ENABLE -eq 1 ]; then
  systemctl --user enable --now garmin-intervals-bridge.timer garmin-intervals-bridge-watch.timer daily-metrics-sync.timer garmin-activities-poll.timer
fi
[ -x "$HOME/.garmin-mcp/run.sh" ] || [ -n "$(get_key GARMIN_MCP)" ] || echo "   ! ~/.garmin-mcp/run.sh missing: garmin-activities-poll can't reach Garmin (see the README)"
loginctl show-user "$USER" -p Linger 2>/dev/null | grep -q yes || echo "   (optional) loginctl enable-linger $USER  → timers run before you log in after a reboot"

echo "== 4. election"
if [ $TAKEOVER -eq 1 ]; then "$HERE/host.sh" takeover ${LABEL:+"$LABEL"}; fi
"$HERE/host.sh" status
echo "done. Dry run: ~/.local/bin/daily-metrics-sync.py --dry-run --no-aw"
