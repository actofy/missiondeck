#!/bin/sh
# The Command Center sandbox: engine, worker and UI in containers, code read-only from this repo, database and queue in a container volume.
# Uses podman when it is installed, else docker. Nothing here touches the repo's data/ or .env.
#
#   ops/container/sandbox.sh build            build the image (tools and libraries; the code is mounted, not copied)
#   ops/container/sandbox.sh up [--drive] [--tick]   start engine, worker, UI (--drive: the files folder, read-only; --tick: the 15-minute tick)
#   ops/container/sandbox.sh test [pytest args]       run the engine tests inside the image (default: tests/test_units.py)
#   ops/container/sandbox.sh cc <args>        run one cc command in the sandbox (cc status, cc tick --dry-run ...)
#   ops/container/sandbox.sh logs | ps | down
#   ops/container/sandbox.sh reset            down, and delete the sandbox's database and queue (asks first)
set -eu
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../.." && pwd)
if command -v podman >/dev/null 2>&1; then tool=podman; elif command -v docker >/dev/null 2>&1; then tool=docker; else
  echo "Neither podman nor docker is installed." >&2; exit 1; fi
files="-f $here/compose.yaml"
compose() { # shellcheck disable=SC2086
  $tool compose $files "$@"; }

cmd=${1:-help}; [ $# -gt 0 ] && shift
case "$cmd" in
  build) exec $tool build -f "$here/Containerfile" -t localhost/cc-sandbox:latest "$root" ;;
  up)
    if $tool ps --filter label=com.docker.compose.project=command-center --filter status=running -q 2>/dev/null | grep -q .; then
      echo "The app itself is running on these ports (ops/container/live.sh). Stop it first with: ops/container/live.sh down" >&2; exit 1; fi
    profile=""
    for a in "$@"; do case "$a" in
      --drive)
        # the workspace's files folder: CC_DRIVE, else config.yaml's drive_root
        [ -n "${CC_DRIVE:-}" ] || CC_DRIVE=$(sed -n 's/^drive_root:[[:space:]]*["'"'"']\{0,1\}\([^"'"'"']*\)["'"'"']\{0,1\}[[:space:]]*$/\1/p' "$root/config.yaml" | head -n 1)
        [ -n "$CC_DRIVE" ] && [ -d "$CC_DRIVE" ] || { echo "--drive: no folder at '${CC_DRIVE:-}'. Set drive_root in config.yaml, or CC_DRIVE." >&2; exit 2; }
        export CC_DRIVE
        files="$files -f $here/compose.drive.yaml" ;;
      --tick) profile="--profile tick" ;;
      *) echo "up takes --drive and --tick" >&2; exit 2 ;;
    esac; done
    # shellcheck disable=SC2086
    compose $profile up -d
    echo "engine http://127.0.0.1:3540   UI http://127.0.0.1:3550/queue   (logs: $0 logs)" ;;
  test)
    [ $# -eq 0 ] && set -- tests/test_units.py
    # the tests set up their own temporary database and config, so they run without the sandbox's overlay
    compose run --rm --no-deps -e CC_CONFIG= engine python -m pytest -q -p no:cacheprovider "$@" ;;
  cc) compose run --rm --no-deps engine cc "$@" ;;
  logs) compose logs -f --tail 100 "$@" ;;
  ps) compose ps ;;
  down) compose --profile tick down ;;
  reset)
    printf 'Delete the sandbox database, queue and UI build (the repo is not touched)? [y/N] '; read -r ok
    [ "$ok" = y ] || { echo "Nothing deleted."; exit 0; }
    compose --profile tick down -v ;;
  *) sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'; exit 2 ;;
esac
