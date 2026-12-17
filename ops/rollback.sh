#!/bin/bash
# Retired 2026-12-07: the app runs in its container (ops/container/live.sh, UI 127.0.0.1:3550). This launchd flow stays for reference and rollback
# only, and refuses to run unless CC_LEGACY_LAUNCHD=1 is set, so it never starts a second app beside the container's on the same data.
[ "${CC_LEGACY_LAUNCHD:-}" = 1 ] || { echo "Retired: the app runs in its container (ops/container/live.sh). Set CC_LEGACY_LAUNCHD=1 to run this anyway." >&2; exit 1; }
# Put ~/cc-live back on an earlier release and restart the four services. Usage: ops/rollback.sh [release-folder-name]
# With no name it picks the release before the live one (by name; names sort by time). The database is not rolled back (migrations only add
# and are kept compatible); a backup from before each migration is in the backup folders. See docs/operations.md.
set -euo pipefail
RELEASES=${CC_RELEASES:-$HOME/cc-releases}
LIVE=${CC_LIVE:-$HOME/cc-live}
DOMAIN="gui/$(id -u)"
now=$(basename "$(readlink "$LIVE")")
if [ -n "${1:-}" ]; then target="$1"; else
  target=$(ls -1 "$RELEASES" | grep '^rel-' | sort | grep -B1 -x "$now" | head -1)
  [ "$target" != "$now" ] && [ -n "$target" ] || { echo "rollback: no earlier release than $now in $RELEASES" >&2; exit 1; }
fi
[ -d "$RELEASES/$target" ] || { echo "rollback: $RELEASES/$target is not a release folder" >&2; exit 1; }
echo "live: $now -> $target"
rm -f "$LIVE.new"; ln -s "$RELEASES/$target" "$LIVE.new"
python3 -c "import os,sys; os.replace(sys.argv[1], sys.argv[2])" "$LIVE.new" "$LIVE"
for n in web worker tick ui; do launchctl kickstart -k "$DOMAIN/ai.missiondeck.$n"; done
"$LIVE/.venv/bin/cc" health --wait 120
"$LIVE/.venv/bin/cc" release mark "$target"
echo "rolled back to $target"
