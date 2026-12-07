# Sourced by the shell wrappers. Reads KEY=value lines from the env file the same way the Python
# scripts do: a variable that is already set wins, values are taken literally (never evaluated),
# one pair of surrounding quotes is dropped.
GIO_ENV="${GIO_ENV:-$HOME/.config/garmin-intervals-obsidian/env}"

_gio_load_env() {
  local line key val
  [ -f "$GIO_ENV" ] || return 0
  while IFS= read -r line || [ -n "$line" ]; do
    [[ "$line" =~ ^[[:space:]]*# ]] && continue
    [[ "$line" == *=* ]] || continue
    key="${line%%=*}"; val="${line#*=}"
    key="${key//[[:space:]]/}"
    val="${val#"${val%%[![:space:]]*}"}"; val="${val%"${val##*[![:space:]]}"}"
    case "$val" in \"*\"|\'*\') [ "${#val}" -ge 2 ] && val="${val:1:${#val}-2}" ;; esac
    [[ "$key" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || continue
    [ -n "${!key+x}" ] || export "$key=$val"
  done < "$GIO_ENV"
}

_gio_expand() {  # a leading ~/ becomes $HOME/ (systemd and quotes both leave it alone)
  case "$1" in "~") printf '%s' "$HOME" ;; "~/"*) printf '%s' "$HOME/${1#\~/}" ;; *) printf '%s' "$1" ;; esac
}

_gio_load_env
VAULT=$(_gio_expand "${VAULT:-}"); export VAULT
BRIDGE_DATA_DIR=$(_gio_expand "${BRIDGE_DATA_DIR:-$HOME/.local/share/garmin-intervals-bridge}"); export BRIDGE_DATA_DIR
GARMIN_TOKEN_DIR=$(_gio_expand "${GARMIN_TOKEN_DIR:-$BRIDGE_DATA_DIR/tokens}"); export GARMIN_TOKEN_DIR
BRIDGE_BIN=$(_gio_expand "${BRIDGE_BIN:-$HOME/.venvs/gib/bin/garmin-intervals-bridge}")
# TIMEZONE unset: the bridge and these scripts use the computer's own zone
[ -z "${TIMEZONE:-}" ] || export BRIDGE_TIMEZONE="${BRIDGE_TIMEZONE:-$TIMEZONE}"
