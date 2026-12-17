# Mock data

Committed stand-ins so a fresh **Missiondeck** clone runs without private machine paths, keys, or the real files drive.

| Path | Purpose |
|---|---|
| `mock/drive/` | Files-drive stand-in (`config.yaml` `drive_root`) |
| `mock/drive/store/` | Store / reels / pages / ads fixtures |
| `mock/drive/prompts/` | Prompts tools + scout file stubs |
| `mock/metrics/` | Sample `metric_daily` rows |
| `mock/fonts/` | Installed by `cc mock seed` from a system sans |
| `mock/cpp/` | Empty CPP studio placeholders |

## First run

```bash
cp .env.example .env          # optional keys; empty is fine for UI + dry runs
.venv/bin/pip install -e '.[dev]'
.venv/bin/cc init-db
.venv/bin/cc mock seed        # fonts + sample metrics + workspace import
.venv/bin/cc status
.venv/bin/cc serve
```

On a real machine, copy `config.example.local.yaml` to `config.local.yaml` and point it at your drive, key folders, and CPP paths. That file is gitignored.
