# The Command Center in containers

The whole Command Center runs in containers: engine, worker, the 15-minute timer and the UI. The code comes from this repo, mounted read-only,
so an edit shows up on the next restart (the UI hot-reloads). Podman is used when it is installed, else Docker; the image and compose files work
with both. There are two stacks on the same image and the same ports, so only one runs at a time:

| | The app (`live.sh`) | The sandbox (`sandbox.sh`) |
|---|---|---|
| Data | its own volume: the database, queue, reels, examples, handoffs | its own, separate volume |
| Keys | the repo's `.env`, read-only | none (or `/data/sandbox.env` in its volume) |
| Folders from this computer | the ones the settings name (below) | the drive only, with `--drive` |
| Timer | on (`cc timer`, every `tick_minutes`) | off unless `--tick` |
| After a restart | comes back by itself | stays down |

The old launchd app (UI 3450, engine 3440, `ops/deploy.sh`, `ops/launchd/`) was retired on 2026-12-07 and its data copied into the app's
volume. Those scripts refuse to run unless `CC_LEGACY_LAUNCHD=1` is set, so they never start a second app on the same data.

## The app

```sh
ops/container/sandbox.sh build          # the image, once: Python 3.14, Node 24, ffmpeg, fonts, the pinned libraries (no code)
ops/container/live.sh up                # UI http://127.0.0.1:3550/queue, engine http://127.0.0.1:3540 (stops the sandbox if it runs)
ops/container/live.sh mounts            # what it mounts from this computer, and why
ops/container/live.sh cc status         # any cc command in the running app
ops/container/live.sh logs [service]    # follow engine, worker, tick and UI
ops/container/live.sh restart          # all services, e.g. after an engine code change
ops/container/live.sh down              # stop (the volume keeps everything)
ops/container/live.sh import-data DIR   # once: copy another install's data folder in (database, reels, examples ...), then migrate
```

Docker Desktop (or the Podman machine) must start at login for the app to come back after a restart of the Mac.

**No folder is written in code or in these files.** On every `up`, `live.sh` asks the app (`cc container mounts`, `cc/container.py`) what it
needs from this computer, keeps what exists and writes `compose.mounts.yaml` (generated, not committed). It comes from the settings:

- the user's (`config.yaml`, laid over by `live.yaml`): `drive_root` and `prompts_tools` (read-only), `cpp.source_root`, `cpp.catalog` and `cpp.manager_data` (read-only Demo design sources; the studio database is `cpp.data_dir` inside the volume, `/data/cpp`), `stores.key_dirs` (read-only),
  `backup.dirs` (written to), the env files, every `*_PATH` in them (key files read-only; a sign-in token's folder written to), and the
  folders the sign-in tokens live in by default;
- each workspace's (its saved settings, else `apps/*.yaml`): every folder or file they name, read-only.

Each one is mounted at the path it has on this computer, and the container's `HOME` is this computer's home (an empty folder in memory with
the mounts laid in it), so a path in the settings or the database means the same file inside and out. A relative path is the repo's, mounted
under `/app`. Never mounted: system folders, the whole home folder, and cloud-synced folders (iCloud Drive, `~/Library/CloudStorage`):
macOS asks before Docker may read them, and Docker's file sharing stalls for every container while it waits. Backups go to local folders.

To mount another folder, name it in the settings (a key folder, a backup folder, a workspace's folder) and run `live.sh up` again.

What cannot run in the container: work that needs this Mac itself. Engineering cards (`agent.code`) and the store fetcher run the Claude
command line inside macOS's `sandbox-exec`, so they report "not installed" here, and signing in to YouTube, Search Console or Gmail opens a
browser: run `cc youtube auth` (and the others) on the Mac; the token lands in the folder the container mounts.

## The sandbox

```sh
ops/container/sandbox.sh up --drive     # the same ports; refuses while the app runs
ops/container/sandbox.sh test           # tests/test_units.py inside the image; pass other paths or pytest flags to run more
ops/container/sandbox.sh cc status      # any cc command against the sandbox database
ops/container/sandbox.sh down | reset   # stop; reset also deletes the sandbox database and queue (asks first)
```

- `--drive` mounts the files folder read-only at its own path (`drive_root`, or `CC_DRIVE`). `--tick` runs the timer.
- Keys: none by default, so every model call in a rehearsal or dry run is a stand-in and nothing paid can run. To try a live unit, put only
  the keys you want into the sandbox's own `/data/sandbox.env`. Spend is still capped by the try's accepted amount and the monthly caps.

## Both

- Locked down: read-only root filesystem, no Linux capabilities, `no-new-privileges`, a non-root user. Ports are published on 127.0.0.1 only.
- The repo's `data/` inside the container is the stack's volume too (renders under `render_dir: data/reels`, media links), as a release's
  `data/` link was.
- The settings that differ from `config.yaml` are in `live.yaml` and `sandbox.yaml`, laid over it through `CC_CONFIG`. The app reads its
  settings once when it starts, so after editing `config.yaml` or `live.yaml`, run `live.sh restart`. `config.yaml` is mounted as a single
  file: an editor that saves by replacing the file leaves the running containers without it until that restart. That's why the live stack
  mounts the `ops/container` folder, not the `live.yaml` file.
- Local models (Ollama) run on this computer, not in the container: Docker on a Mac has no GPU. `live.yaml` points `local.url` at
  `host.docker.internal`. The models stay off until `local.enabled` is true in `config.yaml`, which is the owner's switch.
