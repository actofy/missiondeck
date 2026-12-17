# Architecture review 2: closed against the repo

Date: 2026-12-09. Compared with [architecture](architecture.md) after the owner asked for the remaining build, and again after the name-clash and sources pass.

## Decisions now in the repo

| Decision | Where it landed |
|---|---|
| No Touch ID on this Mac. Confirmation is the local session | [architecture](architecture.md) section 7 and the standing rules |
| Postgres driver psycopg 3.3.10, Temporal SDK temporalio 1.38.0, server image 1.25.2 | `pyproject.toml`, `ops/container/compose.next.yaml`, architecture section 12 |
| Name clashes stay on the old modules. The engine uses new names | Architecture section 9, `cc/engine/store.py`, `cc/read_sources.py` |
| Flow spec version 1, planner ranking, and the allocation prior | `cc/engine/spec.py`, `cc/coverage.py` |
| Read-today sources: state, last fetch, age. A missing key is named and its value is never returned | `cc/read_sources.py`, `GET /api/v2/sources`, the Lanes screen |
| Effect ledger, approvals, grants, Watch / Publish / Handoff, context, documents, lanes | `cc/engine/`, `tests/test_engine.py`, `tests/test_engine_flow.py` |

## Still outside this repo

- The website passing `ct` to the store link.
- The mobile app's install and purchase events.
- Connecting a publish account, and the owner checking one real post.
- Measuring Postgres and Temporal beside a render on this Mac.
- An encrypted backup and who holds that key.
- A browser harness for keyboard tests.
- The paid sources marked "to add" in the architecture. Each waits until the owner connects it.

Twenty-two of the twenty-five lanes are listed and say they are not built. Building each one is a later lane task once its sources exist. Approvals for spend, email, store changes and cap raises stay in place.
