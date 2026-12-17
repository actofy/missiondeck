# Missiondeck

**Say yes once. Code runs the rest.**

Local operator console for an app business. Research the short-form market, approve mission cards, and let workers run to a measured result. Models propose JSON — **no model holds a tool that acts**.

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

![Agentic marketing filter — How the market loop runs](docs/images/market.jpg)

<p align="center"><sub>The agentic marketing filter: sources → outlier gate → AI decode → pattern library → your pick → reel → post queue.</sub></p>

## Why it exists

Most “AI marketing” tools hand a model the keys. Missiondeck keeps the loop visible and gated:

1. **Ingest** short-form from YouTube (optional Instagram / TikTok / ads)
2. **Filter** outliers (views vs the account’s usual)
3. **Decode** hooks, formats, and beats with AI agents
4. **You pick** which patterns become cards
5. **Workers** only run after your yes

Spend, store publishes, emails, and cap raises always need a human.

## Surfaces

| Surface | What you see |
|---|---|
| **Market loop** | Live node graph of the marketing filter — every source, rule, agent, and store |
| **Market reels** | Outlier map of captured reels; open one to see the decode |
| **Lanes** | One lane per niche; run live, suggest, send the best card to the Queue |
| **Whiteboard** | Posting engine board — agents, prompts, and lanes on one canvas |
| **Queue** | Mission cards with Yes / Tweak / No; approvals bind to the exact card |

![Market reels — outlier performance map](docs/images/market-reels.jpg)

![Market lanes — research cards and Best to build](docs/images/lanes.jpg)

![Whiteboard — posting engine](docs/images/whiteboard.jpg)

![Queue — mission cards waiting for your yes](docs/images/queue.jpg)

Screenshots use a generic **Demo** workspace. Keep your real product name, keys, and drive paths in gitignored `config.local.yaml` / `.env`.

## Quick start

Requires **Python 3.14+**, **Node 24**, and (for video/covers) **ffmpeg**.

```bash
git clone <this-repo-url>
cd missiondeck

cp .env.example .env                 # optional keys; empty is fine for UI + dry runs
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'

.venv/bin/cc init-db                 # data/cc.sqlite (gitignored)
.venv/bin/cc mock seed               # sample metrics, fonts, workspace import
.venv/bin/cc serve                   # API  http://127.0.0.1:3440
```

```bash
cd ui && npm ci && npm run dev       # UI   http://127.0.0.1:3450
```

Open [Today](http://127.0.0.1:3450/today), the [Queue](http://127.0.0.1:3450/queue), [Market → How it runs](http://127.0.0.1:3450/market#engine), or the [Whiteboard](http://127.0.0.1:3450/whiteboard).

A committed `mock/` tree stands in for a files drive so a fresh clone runs without private paths or paid keys. See [mock/README.md](mock/README.md).

## How the loop works

```
Sense → Decide → Act → Measure → (repeat)
```

| Step | What happens |
|---|---|
| **Sense** | Collectors pull store, ads, product analytics, and post results |
| **Decide** | Morning round drafts cards; you approve, tweak, or reject |
| **Act** | Worker runs jobs (content, store, coding handoffs, outreach) |
| **Measure** | Evidence and verdicts feed the next round |

## Configuration

| File | Purpose |
|---|---|
| `.env` | Secrets by name (from `.env.example`). **Never commit.** |
| `config.yaml` | Caps, schedules, ports, mock drive defaults |
| `config.local.yaml` | Machine overlay (drive, backups, keys). Copy `config.example.local.yaml`. **Gitignored.** |
| `apps/<slug>.yaml` | Workspace seed — import with `cc mock seed` |

The bundled seed workspace is named **Demo**. Point product repos, store ids, and domains at your own app in `config.local.yaml` or after import.

Paid providers are gated by monthly caps in `config.yaml` (`caps_monthly_usd`).

## Everyday commands

```bash
cc collect [--app A] [--days N] [--source S]
cc brain [--app A] [--dry-run]
cc ask [--app A] "question" [--dry-run]
cc tick [--dry-run]
cc worker
cc schedule list
cc stop on|off
```

## Architecture

| Piece | Role |
|---|---|
| Engine (`cc serve`) | Local API, token-guarded |
| Worker | Short and long job lanes |
| Tick | Collect, schedule, backup, morning/weekly work |
| UI (Next.js) | Today, Queue, Market loop, Whiteboard, Stores, Settings |

More detail: [docs/workflow.md](docs/workflow.md) · [docs/architecture.md](docs/architecture.md) · [docs/api-v1.md](docs/api-v1.md)

## Security

- `.env`, `keys/`, `*.p8`, `*.token`, `data/`, `config.local.yaml`, and `output/` are gitignored  
- Secret **values** are never logged (names only)  
- Sandboxed agent runs cannot read home keystores or the live data folder  
- Keep real drive paths, product names, and API keys in `config.local.yaml` / `.env` only  

## Tests

```bash
.venv/bin/pytest -q -p no:cacheprovider
```

## License

[MIT](LICENSE)
