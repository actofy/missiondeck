#!/bin/sh
# The Command Center itself, in containers: engine, worker, the 15-minute timer and the UI, with its own volume for the database and queue.
# The code is mounted read-only from this repo; the keys come from the repo's .env; the folders and key files it needs from this computer are
# worked out from the settings on every start (`cc container mounts`), never written here. Uses podman when it is installed, else docker.
#
#   ops/container/live.sh up                 start it (or apply a change to the settings' folders): UI http://127.0.0.1:3550/queue
#   ops/container/live.sh mounts             what it mounts from this computer, and why
#   ops/container/live.sh cc <args>          one cc command in the running app (cc status, cc migrate --dry-run ...)
#   ops/container/live.sh logs [service] | ps | restart (all: e.g. after an engine code change) | down
#   ops/container/live.sh import-data <folder>   once: copy another install's data folder (database, reels, examples ...) into this app's volume
set -eu
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../.." && pwd)
project=command-center
image=localhost/cc-sandbox:latest
if command -v podman >/dev/null 2>&1; then tool=podman; elif command -v docker >/dev/null 2>&1; then tool=docker; else
  echo "Neither podman nor docker is installed." >&2; exit 1; fi
base="-f $here/compose.yaml -f $here/compose.live.yaml"
generated="$here/compose.mounts.yaml"
compose() { # shellcheck disable=SC2086
  $tool compose -p "$project" $base "$@"; }
full() { # shellcheck disable=SC2086
  $tool compose -p "$project" $base -f "$generated" --profile tick "$@"; }

q() { printf '"%s"' "$(printf '%s' "$1" | sed 's/\\/\\\\/g; s/"/\\"/g')"; }

# Ask the app what it needs (run inside the image, with this computer's HOME and repo folder), keep what exists here, write the compose file.
write_mounts() { # $1: extra compose file to run with (the previous pass's), or empty
  extra=""; [ -n "${1:-}" ] && extra="-f $1"
  # shellcheck disable=SC2086
  want=$($tool compose -p "$project" $base $extra run --rm --no-deps -T -e HOME="$HOME" -e CC_HOST_ROOT="$root" engine cc container mounts)
  tmp="$generated.part"
  {
    echo "# Written by ops/container/live.sh from \`cc container mounts\` (the settings) on every start. Do not edit: change the settings."
    echo "x-host: &host"
    echo "  environment:"
    echo "    HOME: $(q "$HOME")   # this computer's home, so ~/... in the settings means the same file inside"
    echo "  volumes:"
    echo "    - {type: tmpfs, target: $(q "$HOME")}"
    printf '%s\n' "$want" | while IFS="$(printf '\t')" read -r mode src dst why; do
      case "$mode" in ro|rw) ;; skip) echo "    # skipped: $src ($why)"; continue ;; *) continue ;; esac
      if [ ! -e "$src" ]; then echo "    # not on this computer, not mounted: $src ($why)"; continue; fi
      ro=true; [ "$mode" = rw ] && ro=false
      echo "    - {type: bind, source: $(q "$src"), target: $(q "$dst"), read_only: $ro, bind: {create_host_path: false}}   # $why"
    done
    echo "services:"
    echo "  engine: *host"
    echo "  worker: *host"
    echo "  tick: *host"
  } > "$tmp"
  mv "$tmp" "$generated"
}

mounts() {
  # Pass 1 finds the env files; pass 2 reads them (with them mounted) for the key and token paths they hold.
  write_mounts ""
  cp "$generated" "$generated.pass1"
  write_mounts "$generated.pass1"
  rm -f "$generated.pass1"
}

sandbox_running() { $tool ps --filter label=com.docker.compose.project=cc-sandbox --filter status=running -q 2>/dev/null | grep -q .; }

cmd=${1:-help}; [ $# -gt 0 ] && shift
case "$cmd" in
  up)
    $tool image inspect "$image" >/dev/null 2>&1 || { echo "No image yet: run ops/container/sandbox.sh build first." >&2; exit 1; }
    if sandbox_running; then echo "Stopping the sandbox (it uses the same ports; its volume is kept)."; "$here/sandbox.sh" down; fi
    mounts
    full up -d
    echo "UI http://127.0.0.1:3550/queue   engine http://127.0.0.1:3540   (mounts: $0 mounts, logs: $0 logs)" ;;
  mounts)
    mounts
    grep -E '^ +- \{type: bind|# (not on this computer|skipped)' "$generated" | sed 's/^ *- {type: bind, source: //; s/, bind: {create_host_path: false}}//; s/^ *# //' ;;
  cc) full exec engine cc "$@" ;;
  logs) full logs -f --tail 100 "$@" ;;
  ps) full ps ;;
  restart) full stop; full up -d ;;   # all of them, the engine first: worker, timer and UI share its network and wait for it to be healthy
  down) [ -f "$generated" ] && full down || compose --profile tick down ;;
  import-data)
    src=${1:?import-data needs the data folder to copy from, e.g. $root/data}
    src=$(cd "$src" && pwd)
    [ -f "$src/cc.sqlite" ] || { echo "No cc.sqlite in $src." >&2; exit 2; }
    printf 'Replace this app'"'"'s database and files with the ones in %s? The app is stopped while it copies. [y/N] ' "$src"; read -r ok
    [ "$ok" = y ] || { echo "Nothing copied."; exit 0; }
    snap=$(mktemp -d "${TMPDIR:-/tmp}/cc-import.XXXXXX")
    sqlite3 "$src/cc.sqlite" ".backup '$snap/cc.sqlite'"   # a consistent copy, safe even while the other install writes
    [ "$(sqlite3 "$snap/cc.sqlite" 'PRAGMA integrity_check;')" = ok ] || { echo "The copy of the database failed its check; nothing changed." >&2; exit 1; }
    [ -f "$generated" ] && full down || compose --profile tick down
    compose create --no-recreate engine >/dev/null   # makes the volume (owned by the app's user) without starting anything
    # Everything in the data folder but the database files (copied above), the git worktrees and locks of the old install, its engine token
    # (this app makes its own) and its backup folder (the backups stay where they are).
    $tool run --rm -v "${project}_data:/data" -v "$src:/from:ro" -v "$snap:/snap:ro" --entrypoint sh "$image" -c '
      set -e
      rm -f /data/cc.sqlite /data/cc.sqlite-wal /data/cc.sqlite-shm
      cp /snap/cc.sqlite /data/cc.sqlite
      for f in /from/* /from/.[!.]*; do
        [ -e "$f" ] || continue
        case "$(basename "$f")" in cc.sqlite*|worktrees|locks|*.lock|web.token|backup|*.sqlite-journal) continue ;; esac
        rm -rf "/data/$(basename "$f")"
        cp -R "$f" /data/
        echo "  copied $(basename "$f")"
      done'
    rm -rf "$snap"
    mounts
    full run --rm --no-deps -T engine cc migrate
    echo "Copied. Start the app with: $0 up" ;;
  *) sed -n '2,11p' "$0" | sed 's/^# \{0,1\}//'; exit 2 ;;
esac
