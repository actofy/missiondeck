# Command Center UI

The local operator interface for Demo and Outreach. Demo has Today, Market, Search, Product, Queue, Prompts and Settings. Outreach has Scout, Queue, Prompts and Settings. Queue History shows recorded tasks and their outcomes. See the [product review](../docs/product-review.md) for the operator workflow and its current limits.

**Reading data** goes through `/api/engine/*`, a GET-only proxy to the local engine. Event streams follow the selected workspace. **Taking an action** goes through `POST /api/act`. The server validates the operation and its inputs against the allowlist in `lib/act.ts`, enforces local host and origin checks, and attaches the engine token server-side. Approving a card requires its current signature.

## Run

```
npm ci
npm run dev      # http://127.0.0.1:3450
npm run build && npm start
npm run lint
npm test         # frontend regression tests
npx tsc --noEmit
```

The engine must be running (default `http://127.0.0.1:3440`). If it is not, the screen says so and offers "Try again"; the live stream reconnects by itself.

## Environment

| Variable | Default | Meaning |
|---|---|---|
| `ENGINE_TOKEN_FILE` | `../data/web.token` (then `data/web.token`) | The engine's token file, read on the server for actions. |
| `ENGINE_URL` | `http://127.0.0.1:3440` | Where the engine listens. Read on the server at run time. Also the base for the links that open the engine's own pages in a new tab. |

Telemetry is off (`NEXT_TELEMETRY_DISABLED=1` is set in the npm scripts). The interface uses system fonts and builds without downloading font assets.

API fields are described in `../docs/api-v1.md`.
