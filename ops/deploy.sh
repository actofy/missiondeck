#!/bin/bash
# Retired 2026-12-07: the app runs in its container (ops/container/live.sh, UI 127.0.0.1:3550). This launchd flow stays for reference and rollback
# only, and refuses to run unless CC_LEGACY_LAUNCHD=1 is set, so it never starts a second app beside the container's on the same data.
[ "${CC_LEGACY_LAUNCHD:-}" = 1 ] || { echo "Retired: the app runs in its container (ops/container/live.sh). Set CC_LEGACY_LAUNCHD=1 to run this anyway." >&2; exit 1; }
# The only way the live Command Center changes. Usage: ops/deploy.sh [--dry-run] [--no-restart] [--build-only] [--skip-tests] [--no-push] <ref>
#
#   <ref>          a committed branch, tag or sha (what is not committed is not in the release)
#   --dry-run      print every step and the command it would run; change nothing
#   --no-restart   build, back up, migrate and move ~/cc-live, then stop (the first cutover; then run ops/launchd/install.sh)
#   --build-only   rehearsal: build the release folder and check it (steps 1 and 3), then stop. No tag, no backup, no migration, no link, no restart, no push.
#   --skip-tests   with --build-only only: skip the test suite
#   --no-push      do not push the tag and branch (step 11)
#
# Steps, in order. A failure before step 6 changes nothing live. A failure of the health check at step 8 moves the link back (step 9) and restarts.
#   1 build a release folder from the ref (git archive, a clone of the working venv) and run the import check and the full test suite in it
#   2 tag the ref (rel-<date>-<sha>)
#   3 finish the release folder: data and .env links, the interface built (next build)
#   4 back up the database (the 2 TB drive and iCloud Drive)
#   5 cc migrate (backs up again, prints what changed)
#   6 move ~/cc-live to the release (one atomic rename)
#   7 restart web, worker, tick and ui
#   8 health check: web 200, worker beat under 30 s, a tick ran, the interface answers
#   9 on a failed health check: put ~/cc-live back and restart
#  10 write the revision into settings (release.revision)
#  11 push the tag and the branch to origin (never forced)
# Settings by environment (for tests and rehearsals): CC_SRC (repo), CC_RELEASES, CC_LIVE, CC_DATA, CC_ENV, CC_VENV (venv to clone), CC_NODE_BIN, CC_REMOTE.
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
SRC=${CC_SRC:-$(cd "$HERE/.." && pwd)}
RELEASES=${CC_RELEASES:-$HOME/cc-releases}
LIVE=${CC_LIVE:-$HOME/cc-live}
DATA=${CC_DATA:-$HOME/Documents/command-center/data}
ENVFILE=${CC_ENV:-$HOME/Documents/command-center/.env}
VENV_SRC=${CC_VENV:-$SRC/.venv}
NODE_BIN=${CC_NODE_BIN:-$HOME/.nvm/versions/node/v24.16.0/bin}
REMOTE=${CC_REMOTE:-origin}
export PATH="$NODE_BIN:$PATH"   # node and npm for the interface build
LABELS="web worker tick ui"
DOMAIN="gui/$(id -u)"

DRY=0; NORESTART=0; BUILDONLY=0; SKIPTESTS=0; NOPUSH=0; REF=""
for a in "$@"; do
  case "$a" in
    --dry-run) DRY=1 ;; --no-restart) NORESTART=1 ;; --build-only) BUILDONLY=1 ;; --skip-tests) SKIPTESTS=1 ;; --no-push) NOPUSH=1 ;;
    -h|--help) sed -n '2,26p' "$0"; exit 0 ;;
    -*) echo "deploy: unknown option $a" >&2; exit 2 ;;
    *) REF="$a" ;;
  esac
done
[ -n "$REF" ] || { echo "deploy: give the ref to release, e.g. ops/deploy.sh next-ui" >&2; exit 2; }
[ "$SKIPTESTS" = 0 ] || [ "$BUILDONLY" = 1 ] || { echo "deploy: --skip-tests is only for --build-only" >&2; exit 2; }

N=0
step() { N=$((N+1)); printf '\n== step %s: %s\n' "$1" "$2"; }
say() { printf '   %s\n' "$*"; }
# run: print the command; run it unless this is a dry run
run() { printf '   + %s\n' "$*"; [ "$DRY" = 1 ] || "$@"; }
# runin: like run, inside a folder
runin() { local d="$1"; shift; printf '   + (cd %s && %s)\n' "$d" "$*"; [ "$DRY" = 1 ] || (cd "$d" && "$@"); }
die() { echo "deploy: $*" >&2; exit 1; }

# ---- before step 1: the ref, the lock, what is needed ---------------------------------------------------------------------------
cd "$SRC"
SHA=$(git rev-parse --verify --quiet "$REF^{commit}") || die "'$REF' is not a commit in $SRC"
SHORT=$(git rev-parse --short=7 "$SHA")
STAMP=$(date -u +%Y%m%d-%H%M)
TAG="rel-$STAMP-$SHORT"
REL="$RELEASES/$TAG"
BRANCH=""; git show-ref --verify --quiet "refs/heads/$REF" && BRANCH="$REF"
DIRTY=$(git status --porcelain | wc -l | tr -d ' ')
echo "deploy $REF -> $SHA ($TAG)  dry-run=$DRY no-restart=$NORESTART build-only=$BUILDONLY"
[ "$DIRTY" = 0 ] || say "note: $DIRTY uncommitted files in the working tree are NOT in this release"
[ -d "$VENV_SRC" ] || die "no venv to clone at $VENV_SRC (set CC_VENV)"
[ -x "$NODE_BIN/node" ] || die "no node at $NODE_BIN (set CC_NODE_BIN)"
if [ "$BUILDONLY" = 0 ]; then
  [ -d "$DATA" ] || die "data folder $DATA is not there"
  [ -f "$ENVFILE" ] || die "env file $ENVFILE is not there"
  if [ "$NORESTART" = 0 ]; then
    for n in $LABELS; do
      if ! launchctl print "$DOMAIN/ai.missiondeck.$n" >/dev/null 2>&1; then
        MSG="service $n is not loaded: for the first cutover use --no-restart, then ops/launchd/install.sh"
        [ "$DRY" = 1 ] && say "warning: $MSG" || die "$MSG"
      fi
    done
  fi
fi
LOCK="$RELEASES/.deploy.lock"
if [ "$DRY" = 0 ]; then
  mkdir -p "$RELEASES"
  mkdir "$LOCK" 2>/dev/null || die "another deploy holds $LOCK (remove it if none is running)"
  trap 'rmdir "$LOCK" 2>/dev/null || true' EXIT
fi
PREV=""; [ -L "$LIVE" ] && PREV=$(readlink "$LIVE") || true
say "release folder: $REL"
say "live link now:  ${PREV:-none (first deploy)}"

# ---- step 1: build the release folder and check it --------------------------------------------------------------------------------
step 1 "release folder from $SHORT, import check, full test suite"
[ "$DRY" = 1 ] || [ ! -e "$REL" ] || die "$REL exists"
run mkdir -p "$REL"
say "+ git archive $SHA | tar -x -C $REL"
[ "$DRY" = 1 ] || git archive "$SHA" | tar -x -C "$REL"
for f in cc/schema.sql config.yaml apps ui/package.json ui/package-lock.json pyproject.toml; do
  [ "$DRY" = 1 ] || [ -e "$REL/$f" ] || die "the ref has no $f"
done
say "venv: clone of $VENV_SRC (APFS clone, no download), paths fixed, editable install of the working tree removed, this release first on the path"
if [ "$DRY" = 0 ]; then
  cp -cR "$VENV_SRC" "$REL/.venv"
  grep -rIl -- "$VENV_SRC" "$REL/.venv/bin" 2>/dev/null | while read -r f; do sed -i '' "s#$VENV_SRC#$REL/.venv#g" "$f"; done
  SITE=$(ls -d "$REL"/.venv/lib/python*/site-packages)
  rm -rf "$SITE"/__editable__*command_center* "$SITE"/command_center-*.dist-info
  echo "$REL" > "$SITE/cc_release.pth"
  say "venv ready: $SITE"
else
  say "+ cp -cR $VENV_SRC $REL/.venv ; fix shebangs ; rm the editable command_center files ; echo $REL > site-packages/cc_release.pth"
fi
say "import check: every optional module loads, and the code comes from the release folder, not the working tree"
runin "$REL" "$REL/.venv/bin/python" "$REL/ops/import_check.py" "$REL"
if [ "$SKIPTESTS" = 1 ]; then say "tests skipped (--skip-tests, rehearsal)"; else
  say "the suite runs inside the release folder; tests write only their own temp folders (tests/conftest.py)"
  runin "$REL" "$REL/.venv/bin/python" -m pytest -q -x
fi

# ---- step 2: tag --------------------------------------------------------------------------------------------------------------------
step 2 "tag $SHA as $TAG"
if [ "$BUILDONLY" = 1 ]; then say "skipped (--build-only)"; else run git -C "$SRC" tag -a "$TAG" "$SHA" -m "release $TAG"; fi

# ---- step 3: finish the folder ------------------------------------------------------------------------------------------------------
step 3 "data and .env links, interface build"
run ln -s "$DATA" "$REL/data"
run ln -s "$ENVFILE" "$REL/.env"
if [ "$DRY" = 0 ] && cmp -s "$SRC/ui/package-lock.json" "$REL/ui/package-lock.json" && [ -d "$SRC/ui/node_modules" ]; then
  run cp -cR "$SRC/ui/node_modules" "$REL/ui/node_modules"
elif [ "$DRY" = 1 ]; then
  say "+ cp -cR $SRC/ui/node_modules $REL/ui/node_modules   (or npm ci --prefer-offline when package-lock.json changed)"
else
  say "package-lock.json changed: npm ci --prefer-offline"
  runin "$REL/ui" npm ci --prefer-offline --no-audit --no-fund
fi
runin "$REL/ui" env NEXT_TELEMETRY_DISABLED=1 npm run build
if [ "$BUILDONLY" = 1 ]; then
  echo; echo "build-only: $REL is built and checked. Nothing live changed. (Remove it with: rm -rf $REL)"; exit 0
fi

# ---- steps 4-5: back up, migrate ------------------------------------------------------------------------------------------------
CC="$REL/.venv/bin/cc"
step 4 "back up the database"
runin "$REL" "$CC" backup now
step 5 "migrate"
runin "$REL" "$CC" migrate

# ---- step 6: move the link ---------------------------------------------------------------------------------------------------------------
swap() {  # swap <target>: one atomic rename over the link
  [ "$DRY" = 1 ] && { say "+ ln -s $1 $LIVE.new && mv -h $LIVE.new $LIVE"; return; }
  rm -f "$LIVE.new"; ln -s "$1" "$LIVE.new"; python3 -c "import os,sys; os.replace(sys.argv[1], sys.argv[2])" "$LIVE.new" "$LIVE"
}
step 6 "move $LIVE -> $REL"
swap "$REL"
if [ "$NORESTART" = 1 ]; then
  echo; echo "no-restart: $LIVE now points at $REL. Services still run what they ran. Next: ops/launchd/install.sh, then: $CC health --wait 120"
  exit 0
fi

# ---- steps 7-9: restart, health, roll back --------------------------------------------------------------------------------
restart_all() { for n in $LABELS; do run launchctl kickstart -k "$DOMAIN/ai.missiondeck.$n"; done; }
health() {  # health <cc>: web 200 and worker beat (cc health), a tick ran since T0, the interface answers
  local cc="$1" t0="$2" ok=1
  "$cc" health --wait 120 || ok=0
  local waited=0 m=0
  while [ "$waited" -lt 240 ]; do
    m=$(stat -f %m "$DATA/today.md" 2>/dev/null || echo 0)
    [ "$m" -ge "$t0" ] && break
    sleep 5; waited=$((waited+5))
  done
  [ "$m" -ge "$t0" ] && say "tick ran (today.md written)" || { say "tick did not run within 240 s"; ok=0; }
  curl -fsS -o /dev/null --max-time 10 http://127.0.0.1:3450/ && say "interface answers on 3450" || { say "interface does not answer on 3450"; ok=0; }
  [ "$ok" = 1 ]
}
step 7 "restart web, worker, tick, ui"
T0=$(date +%s)
restart_all
step 8 "health check"
if [ "$DRY" = 1 ]; then say "+ $CC health --wait 120 ; wait for $DATA/today.md newer than the restart ; curl http://127.0.0.1:3450/"; else
  if ! health "$CC" "$T0"; then
    step 9 "health check FAILED: rolling back"
    if [ -n "$PREV" ]; then
      swap "$PREV"; restart_all
      T1=$(date +%s)
      "$LIVE/.venv/bin/cc" health --wait 120 && echo "rolled back to $PREV and healthy" || echo "rolled back to $PREV but it is NOT healthy: look at $DATA/logs" >&2
    else
      echo "no previous release to go back to. Run: ops/launchd/install.sh --legacy" >&2
    fi
    exit 1
  fi
fi
if [ "$DRY" = 1 ]; then
  step 9 "if step 8 fails: put the link back and restart"
  say "+ ln -s ${PREV:-<previous release>} $LIVE.new && mv -h $LIVE.new $LIVE ; restart the four services ; health check again"
else
  step 9 "not needed: the health check passed"
fi

# ---- steps 10-11 -----------------------------------------------------------------------------------------------------------------------
step 10 "write the revision into settings"
runin "$REL" "$CC" release mark "$TAG"
step 11 "push the tag and the branch"
if [ "$NOPUSH" = 1 ]; then say "skipped (--no-push)"; else
  run git -C "$SRC" push "$REMOTE" "refs/tags/$TAG"
  [ -z "$BRANCH" ] && say "ref is not a branch: only the tag is pushed" || run git -C "$SRC" push "$REMOTE" "$BRANCH"
fi
[ "$DRY" = 1 ] && { echo; echo "dry run done: nothing was changed."; exit 0; }
echo; echo "deployed $TAG ($SHORT). ~/cc-live -> $REL. Previous: ${PREV:-none}. Roll back by hand: ops/rollback.sh"
