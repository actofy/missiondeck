#!/bin/sh
# Rehearsal stack for the new engine. It never uses the live ports 3550 and 3540.
set -eu
cd "$(dirname "$0")"
case "${1:-}" in
  up) docker compose -f compose.next.yaml -p cc-next up -d ;;
  down) docker compose -f compose.next.yaml -p cc-next down ;;
  *) echo "usage: ops/container/next.sh up|down" >&2; exit 2 ;;
esac
