# Operations: release line, migrations, backups

How the Command Center is run on the owner's Mac. Plain rules first, then the steps.

## The rules
1. **The live services run only from `~/cc-live`.** That is a symlink to `~/cc-releases/<tag>`, a checkout at a git tag with its own `.venv` and a production build of the interface. Only `ops/deploy.sh` (and `ops/rollback.sh`) move it.
2. **Builders never touch the live services.** They edit in the working tree (`~/Documents/command-center`, branch `next-ui`), one builder at a time, commit and push every build day, then ask for a deploy.
3. **Data does not move with releases.** One data folder and one `.env` for everything: `~/Documents/command-center/data` and `.../.env`. Every release folder has `data` and `.env` as symlinks to them (made by the deploy script), so the database, logs, handoffs, worktrees, reels and `web.token` are the same for every release and for the working tree. The code finds them through `config.yaml` (`db_path: data/cc.sqlite`, `env_file: .env`, both relative to the release root), so nothing in the engine changed. `config.yaml` `paths:` records the stable locations for the scripts. This was the smallest safe way: no new setting, no code reading a second path.
   - Careful: the working tree's `data/` is the live data. A builder who runs `cc tick`, `cc worker`, `cc import` or `cc init-db` there writes the live database. Safe from the working tree: `pytest`, `cc tick --dry-run`, `cc status`, `cc schedule list`, `cc migrate --dry-run`.
4. **A repair is a migration, not start-up code.** `db.init_db` only creates tables and adds columns. Data repairs run once, from `cc migrate`, after a backup.
5. **One bad module cannot take everything down.** `cc/cli.py` imports only `config`, `db` and `registry` at the top; every other module loads when its command needs it. `registry.load` imports each optional module on its own, logs the error (secrets removed) and carries on; the tick keeps the failures in setting `registry.failed`.
6. **Tests never write the live `data/`.** `tests/conftest.py` gives every test a temp `config.ROOT` (copies of `apps/` and the config files, its own empty `data/`), a temp database and env file, and temp backup folders.

## Layout
```
~/cc-live            symlink -> ~/cc-releases/rel-<date>-<sha>
~/cc-releases/rel-*/  code (git archive of the tag), .venv, ui/ (built), data -> live data, .env -> live .env
~/cc-plists-backup/   the plists install.sh replaced
~/Documents/command-center/data   the live data (cc.sqlite, logs/, handoffs/, worktrees/, web.token)
```
Services (plists in `ops/launchd/`): `web` (`cc serve`, 127.0.0.1:3440), `worker` (`cc worker`), `tick` (`cc tick`, every 900 s), `ui` (`next start` on 127.0.0.1:3450). All four set a PATH with the nvm Node bin, Homebrew and the system dirs, so ffmpeg and node are found. Logs go to `data/logs/{web,worker,tick.out,ui}.log`.
Builders run the dev interface on another port: `cd ui && npm run dev -- -p 3451` (it reads the same engine on 3440).

## Deploy
`ops/deploy.sh [--dry-run] [--no-restart] [--build-only] [--skip-tests] [--no-push] <ref>`
The ref must be committed (what is not committed is not in the release). Steps:
1. Build the release folder from the ref (`git archive`; the venv is an APFS clone of the working `.venv` with its paths fixed and this release first on the path, so no download) and run `ops/import_check.py` and the full suite inside it.
2. Tag `rel-<date>-<sha>`.
3. Link `data` and `.env`; clone `ui/node_modules` (or `npm ci --prefer-offline` when `package-lock.json` changed) and run `npm run build`.
4. `cc backup now`.
5. `cc migrate` (backs up again as `...-pre-migrate.sqlite` and prints what changed).
6. Move `~/cc-live` (one atomic rename).
7. `launchctl kickstart -k` for web, worker, tick, ui.
8. Health: `cc health --wait 120` (web 200 on `/api/v1/status`, worker beat under 30 s), `data/today.md` written after the restart (the tick ran), the interface answers on 3450.
9. If step 8 fails: the link goes back to the previous release, the services restart, the health check runs again, and the script exits 1.
10. `cc release mark <tag>` writes `release.revision`.
11. Push the tag and the branch to `origin` (never forced).
Only one deploy runs at a time (`~/cc-releases/.deploy.lock`). Rehearse any time with `--dry-run` (prints every step) or `--build-only --skip-tests` (builds and checks a release folder, changes nothing live; set `CC_RELEASES=/tmp/x` to keep it out of `~/cc-releases`).

## First cutover (the four services are still loaded from the working tree)
1. The CEO commits the working tree to `next-ui` (the release is built from a commit).
2. `ops/deploy.sh --dry-run next-ui`, read it.
3. `ops/deploy.sh --no-restart --no-push next-ui`: builds, runs the suite, tags, backs up, migrates, moves `~/cc-live`. The old services keep running.
4. `ops/launchd/install.sh`: keeps the old plists in `~/cc-plists-backup/<time>/`, then replaces and bootstraps all four, now running from `~/cc-live`.
5. `~/cc-live/.venv/bin/cc health --wait 120`, then look at `data/logs/*.log` and the screen on 3450.
6. `~/cc-live/.venv/bin/cc release mark <tag>`, then `git push origin <tag> next-ui`.
**Roll back the cutover:** `ops/launchd/install.sh --legacy` puts the old plists back (they run from the working tree). The database keeps its migrations; they only add, and the old code ignores them. To undo the data too, restore a backup (below).

## Roll back a release
`ops/rollback.sh [rel-folder]` moves `~/cc-live` to the previous (or the named) release, restarts the four services, checks health and marks the revision.

## Migrations
- A file `cc/migrations/NNNN_name.py` with `NAME` and `run(conn) -> [lines]`. Number next, never reuse, never edit one that has run. It runs once in its own transaction; `schema_migrations` records it with what it printed.
- `cc migrate` backs up first and prints each change; `cc migrate --dry-run` lists what is pending; `cc status` shows the count.
- 0001 records the old start-up repairs (`backfill_templates`, `_close_answered_questions`) as applied, without running them. 0002 reopens `m_7434ced65e` (status waiting, no approval signature, the ledger line "Reopened: ..."), the state `decision_work` offers a work plan for.
- Keep migrations backward compatible: the old release may run for a minute after one is applied, and a rollback keeps the data.
- `appspec.seed` (registers the apps in `apps/*.yaml`) still runs at start: it is a sync from yaml, not a repair.

## Backups
- `cc backup now`, and the schedule entry `backup.daily` (on, 03:00 local, run by the tick; free; not held back by the stop switch). SQLite backup API, then `PRAGMA integrity_check`, then rename into place.
- Folders and count in `config.yaml` `backup:` (override in `config.local.yaml`): e.g. a folder on the files drive and optionally iCloud. Newest 14 each. A missing drive is never created. Each folder is tried alone.
- Settings: `backup.last_at` (a good copy exists), `backup.last_error` (JSON of failed folders, empty when fine), `backup.last_detail`.
- **Restore drill:** `sqlite3 <backup> "PRAGMA integrity_check; select count(*) from mission"` on a copy. To restore: `launchctl bootout` the four services (or `ops/launchd/uninstall.sh`), move `data/cc.sqlite*` aside, copy the backup to `data/cc.sqlite`, run `ops/launchd/install.sh`.

## Not covered here
Time Machine, the Mac power and update settings, and the outside dead-man check belong to other streams or to the owner.
