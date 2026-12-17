#!/bin/sh
# Retired 2026-12-07: the app runs in its container (ops/container/live.sh, UI 127.0.0.1:3550). This launchd flow stays for reference and rollback
# only, and refuses to run unless CC_LEGACY_LAUNCHD=1 is set, so it never starts a second app beside the container's on the same data.
[ "${CC_LEGACY_LAUNCHD:-}" = 1 ] || { echo "Retired: the app runs in its container (ops/container/live.sh). Set CC_LEGACY_LAUNCHD=1 to run this anyway." >&2; exit 1; }
# Installs (or refreshes) all four Command Center services for this user: web (the engine), worker, tick (the timer) and ui (the interface).
# Safe to run again. They run from ~/cc-live, so that link must exist first (ops/deploy.sh makes it).
#   install.sh            install the plists in this folder (the release line)
#   install.sh --legacy   put the old plists back (they run from the working tree: the rollback of the cutover)
# Each existing plist is kept in ~/cc-plists-backup/<time>/ before it is replaced.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
src="$here"
[ "${1:-}" = "--legacy" ] && src="$here/legacy"
agents="$HOME/Library/LaunchAgents"
domain="gui/$(id -u)"
stamp=$(date +%Y%m%dT%H%M%S)
if [ "$src" = "$here" ] && [ ! -e "$HOME/cc-live/.venv/bin/cc" ]; then
  echo "install.sh: ~/cc-live is not there yet. Run ops/deploy.sh first (with --no-restart for the first time)." >&2
  exit 1
fi
mkdir -p "$agents" "$HOME/Documents/command-center/data/logs" "$HOME/cc-plists-backup/$stamp"
for name in web worker tick ui; do
  label="ai.missiondeck.$name"
  plist="$agents/$label.plist"
  [ -f "$plist" ] && cp "$plist" "$HOME/cc-plists-backup/$stamp/"
  launchctl bootout "$domain/$label" 2>/dev/null || true   # not loaded yet is fine
  # wait until the service is really gone (bootout returns while it is still unloading): poll every 0.5 s, at most 15 s
  waited=0
  while launchctl print "$domain/$label" >/dev/null 2>&1 && [ "$waited" -lt 30 ]; do
    sleep 0.5
    waited=$((waited + 1))
  done
  # Repo plists use __HOME__ so no username is committed; expand to this machine on install.
  sed "s|__HOME__|$HOME|g" "$src/$label.plist" > "$plist"
  if ! launchctl bootstrap "$domain" "$plist"; then
    sleep 2
    launchctl bootstrap "$domain" "$plist" || { echo "install.sh: could not bootstrap $label" >&2; exit 1; }
  fi
  state=$(launchctl print "$domain/$label" 2>/dev/null | grep -m1 'state =' || true)
  echo "$label: $(echo "${state:-not loaded}" | sed 's/^[[:space:]]*//')"
done
echo "old plists kept in ~/cc-plists-backup/$stamp"
