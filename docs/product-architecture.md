# Command Center: product and architecture spec

Status: draft for review. Written from the repo's own docs (PLAN.md, docs/workflow.md, docs/operations.md, docs/product-review.md) and the code as it stands on `next-ui`. Nothing here is built yet unless the text says so.

Part 1 is the product. Part 2 is what the code does today. Part 3 is the findings. Part 4 is the target architecture. Part 5 is the growth path. Part 6 is a reusable build prompt. Part 7 lists the decisions that need an owner.

---

## 1. The product

Command Center is a control room for a business that runs on apps, content and data. It does three things:

1. **Reads the numbers** from every connected source (payments, analytics, store consoles, ads, social) into one database, with dates.
2. **Proposes work** as mission cards. Each card states the result it promises, the steps, what it will buy and spend (with a maximum), what it will publish or change, the checks each output must pass, and when it stops.
3. **Runs an approved card to its result** and reports back with numbers, cost and a verdict. The operator's only job is to read one card and answer Yes, Tweak or No.

The core rule is **models propose, code disposes**. A model returns fixed-shape JSON. Only deterministic code, running an approved card inside its limits, calls an outside service or changes anything.

### Who it serves

| User | Need | What they get |
|---|---|---|
| Solo founder (the current operator) | One place to see the business and approve the next move | Pulse, approval queue, one yes per card |
| Small app team (2-10 people) | Shared approvals, roles, per-app workspaces | Multiple users, roles, audit trail |
| Agency or studio (several clients) | Separate workspaces per client, reusable lanes and templates | Tenants, per-tenant secrets and spend caps, white-label later |

The first customer is the operator. Every decision below is judged on whether it helps the next customer without a rewrite.

---

## 2. What exists today (verified in the repo)

| Area | State |
|---|---|
| Size | 119 Python modules under `cc/` (about 37,000 lines), 116 test files, 5 migrations, 8 workspace definitions in `apps/` |
| Runtime | One Python process (FastAPI, `cc serve` on 127.0.0.1:3440), a worker, a 15-minute `tick`, and a Next.js UI on 3450. Runs as four macOS launchd services from a release folder |
| Storage | One SQLite file (`data/cc.sqlite`) with a backup API, integrity check and rotation |
| Workspaces | Defined in `apps/<app>.yaml`. Two live: Demo (a mobile app) and Outreach (no campaigns seeded yet) |
| Lanes | Config-driven since PLAN.md revision 2 (store search, SEO, AEO, YouTube, short video and others) |
| Workflow | Cards go through an approval signature, scheduled jobs, and completion checks (output, child task, metric, release). Transitions are logged in one transaction |
| Prompts | Keyed by name, resolved with `config.prompt_name(app, key)`; Langfuse-managed with local receipts |
| Deploy | `ops/deploy.sh` builds a tagged release, runs tests, backs up, migrates, switches a symlink and checks health; `ops/rollback.sh` reverts |
| Security | Localhost only, a web token, and a Host/Origin check on writes (per PLAN.md revision 1). No user accounts |

**Known coupling:** 30 of the 119 modules still name the Demo workspace (`studio.py` 15 mentions, `lanes.py` 7, `web.py` 5, `cpp_studio.py` 5, `reels.py` 4, `aso_lane.py` 4, `aso_brain.py` 4, and others). The owner's memory note says prompt constants in older modules still use `projects/demo/...` paths. This is the main blocker for multi-tenancy.

**Product-review findings already on record** (docs/product-review.md, 2026-12-06): the first paid transaction is not yet matched end to end; a conversion experiment has a denominator that does not match its title; the Outreach workspace has not run a live campaign; the prompt catalog does not yet capture failed attempts.

---

## 3. Findings by domain

Each finding has a severity (H = blocks growth or safety, M = slows growth, L = polish) and the action it implies. "Repo" marks findings grounded in the code or docs above. Others are standard practice for the domain, applied here.

### 3.1 Product

| # | Sev | Finding | Action |
|---|---|---|---|
| P1 | H | The value is a loop (numbers → card → yes → result). Users judge it by whether the result card arrives. | Make the result card the main deliverable. Every card must end in a result card, even when the result is "no effect". |
| P2 | H | The first live mission has not yet proven one full loop with a measured outcome. | Ship one end-to-end paid-free loop per lane before adding lanes. |
| P3 | M | Several lanes run under one yes, but the focus rule says "one channel at a time" (PLAN.md). The two conflict. | Pick one rule and encode it as a limit in config, not in prose. |
| P4 | M | Approvals happen on one Mac and need the Mac to be on (PLAN.md "What this will not do"). | Phone approval and a hosted runner are required for any customer. Plan them as a phase, not an add-on. |
| P5 | M | Onboarding of a new workspace is manual (YAML plus credentials). | A guided setup: connect sources, pick lanes, set caps, run a dry-run mission. |
| P6 | L | The Outreach workspace has no proof of a live send. | Prove one reviewed campaign to an internal address before selling outreach features. |

### 3.2 Design and UX

| # | Sev | Finding | Action |
|---|---|---|---|
| D1 | H | Three operator screens (Pulse, Queue, Deep-Dive) plus a command bar. Dense for a new user. | Give a new workspace one "Today" screen: the next decision, the last result, the spend. Keep the rest one click away. |
| D2 | H | A user cannot tell what a yes will spend or publish until the card is read. | Put the maximum spend, the channels touched and the stop rule in the first line of every card. The card format already has these fields; keep them above the fold. |
| D3 | M | Confirmation is per card. Users with many cards will approve in bulk and miss the risky one. | Flag cards that spend, publish externally or touch a store as "high stakes", and never bulk-approve them. |
| D4 | M | Tweak and No produce a new card that needs its own yes. Good for safety, slow for users. | Show the diff between the original card and the tweak, so the new yes is quick. |
| D5 | L | Accessibility is not specified. | Set WCAG 2.2 AA as the target for the UI, with keyboard approval of cards. |

### 3.3 Architecture

| # | Sev | Finding | Action |
|---|---|---|---|
| A1 | H | 30 modules hard-code one workspace (Repo). Adding a tenant means editing engine code. | Move every workspace fact to config or the database. Add a lint rule that fails on app names and absolute paths under `cc/`, `ui/` and `ops/` (the owner's memory note already sets this rule). |
| A2 | H | SQLite on one machine is a single point of failure and a single writer (Repo: the database and the worker share a file). | Keep SQLite for local and single-tenant use. Define the Postgres port now: a repository layer, with SQL that is portable and no SQLite-only features in new code. |
| A3 | H | No tenant column in the schema. | Add `workspace_id` to every table through a migration. Make every query filter on it. Tests must prove that one workspace cannot read another's rows. |
| A4 | M | The worker and the tick both run jobs. Duplicate execution is handled by idempotency keys (PLAN.md fix 9), but not everywhere. | Every external write gets an idempotency key and a receipt check before retry. Add a test that replays each write. |
| A5 | M | Lanes are config, but each lane still needs a Python executor. | Define a small executor interface (read numbers, plan, publish, verify). A new lane is config plus one class. |
| A6 | M | The release process is solid for one Mac (Repo: docs/operations.md). It does not cover multiple hosts. | Containerise the engine and UI for a hosted runner. Keep the symlink-release flow for the operator's Mac. |
| A7 | L | Dependencies are pinned, but no lock on the Node UI build is documented beyond `npm ci`. | Keep both lockfiles in CI. Add a dependency update schedule. |

### 3.4 Data and analytics

| # | Sev | Finding | Action |
|---|---|---|---|
| T1 | H | Numbers can disagree between sources (Repo: a 2026-12-03 pull found PostHog showing 0 first purchases while RevenueCat showed 2). | A nightly reconciliation between sources is required. Show the mismatch as pipeline health, and block verdicts that depend on a disputed number. |
| T2 | H | Attribution is weak on some platforms (Repo: iPhone installs cannot be tied to a single reel). | Tell the user which numbers are attributed, which are modelled and which are unknown, on every result card. |
| T3 | M | Measurement windows are fixed (24 h, 72 h, 7 days). Small samples lead to false verdicts (Repo: product-review says reaching a minimum sample is not proof of lift). | A verdict needs a minimum sample and a pre-set rule. Otherwise it reports "inconclusive". |
| T4 | M | Metric definitions live in a file, not in one place the UI shows. | Give each metric one written definition, shown on hover, versioned in the database. |
| T5 | L | Time zones are UTC in metrics and local in the schedule. | Store UTC everywhere; convert only in the UI. |

### 3.5 AI and agents

| # | Sev | Finding | Action |
|---|---|---|---|
| I1 | H | Prompt-injection risk: outside text (scraped pages, store reviews, comments) can reach a model that writes cards. | Treat all outside text as data. Models never receive a tool that acts. The existing "models propose, code disposes" rule stays a hard requirement, with a test for each model-facing tool. |
| I2 | H | Spend can run away on retries and loops. | Per-workspace monthly caps per provider, a per-card maximum, and a stop switch that the tick respects. Keep the caps in config, not in the model. |
| I3 | M | The critic and the planner use the same model family (PLAN.md fix 12). | Keep the critic mostly code (locks, limits, cited numbers) and score quality with a different model where possible. |
| I4 | M | Prompts are versioned in Langfuse, but failed attempts and pre-card planning are not captured (Repo: product-review). | Log every model call, including failures, with its prompt version and cost. |
| I5 | M | No evaluation set. A prompt change can make cards worse without anyone noticing. | Keep 20-50 saved cases per role with the expected verdict. Run them before any prompt change ships. |
| I6 | L | Local models are planned (PLAN.md revision 4) but not built. | Keep the provider interface narrow enough to add one later. |

### 3.6 Security and privacy

| # | Sev | Finding | Action |
|---|---|---|---|
| S1 | H | Secrets are in `.env` files and the keychain. Multi-tenant use needs per-tenant secret storage. | Store secrets in a secret manager keyed by workspace. Never log them. Redact them from receipts (the redaction code exists; extend its tests). |
| S2 | H | No user accounts. The web token protects one operator. | Add authentication (passkeys or an OIDC provider), roles (owner, approver, viewer) and per-workspace access. |
| S3 | H | A customer's store, ad and analytics accounts are high-value credentials. | Use the least scope each API allows (read-only where possible). Require re-approval when a new scope is requested. |
| S4 | M | Personal data from users and customers (emails, names) flows into prompts and receipts. | Data minimisation: store the smallest identifier, redact before any model call, and set retention periods per table. |
| S5 | M | Backups hold the full database, including secrets-adjacent data. | Encrypt backups. Test a restore once a quarter. |
| S6 | L | Dependencies are not scanned in CI. | Run a dependency and secret scan on every change. |

### 3.7 Operations and reliability

| # | Sev | Finding | Action |
|---|---|---|---|
| O1 | H | A silent stall (the Mac sleeps, a drive unplugs) stops the business without an alert (PLAN.md fix 7). | An outside dead-man check on every tick, and an alert to the operator when a heartbeat is missed. |
| O2 | H | Restore is documented but drilled only by hand. | Automate a restore drill on a copy each week and record the result in the Pulse. |
| O3 | M | Logs are rotated by the app (`cc logs rotate`). Structured logs and traces are not yet unified. | Emit one structured event per job with the workspace, card and trace ID. |
| O4 | M | Health checks cover the web and worker, not the external sources. | Show each source's last successful sync on the Settings page (product-review suggests this already). |
| O5 | L | Cost reports exist per provider. | Add a monthly cost statement per workspace for customers. |

### 3.8 Growth and business

| # | Sev | Finding | Action |
|---|---|---|---|
| G1 | H | Selling to other companies needs a clear buyer and a proven result for them, not just the operator. | Run 10 customer interviews (see the earlier discussion) before building multi-tenant features beyond the minimum. |
| G2 | H | Compliance: outreach features need consent handling. India's DPDP Act, 2023 and GDPR/CAN-SPAM apply depending on where contacts live. | Build consent and suppression lists into the Outreach lane before any send. Keep a sending log. |
| G3 | M | Store and platform rules limit automated actions on listings and reviews. | Encode each platform's rules as checks on the card. Refuse cards that break them. |
| G4 | M | Pricing is not defined. Per-workspace caps already exist, which suits usage pricing. | Price per workspace plus pass-through model cost, with the caps shown to the customer. |
| G5 | L | Brand and docs for customers do not exist. | Write a quickstart and a "what a card looks like" page before the first outside user. |

### 3.9 Testing and quality

| # | Sev | Finding | Action |
|---|---|---|---|
| Q1 | H | Tests use temp data (Repo: tests/conftest.py). Good, but no test proves tenant isolation. | Add tenant-isolation tests for every new query and endpoint. |
| Q2 | M | No end-to-end test of one full card, from quote to result card, in CI. | Add a dry-run mission test that runs in CI with fakes for every external source. |
| Q3 | M | Migrations run once and are not replayed on a copy in CI. | Replay all migrations on an empty database and on a copy of the last backup in CI. |

---

## 4. Target architecture

### 4.1 Layers

```
 ┌───────────────────────────────────────────────────────────────────────────┐
 │  UI (Next.js)        Today · Queue · Workspace · Settings · Command bar   │
 │  auth, roles, one origin per tenant, no secrets in the browser           │
 └───────────────▲───────────────────────────────────────────────────────────┘
                 │ typed REST + event stream (api v1)
 ┌───────────────┴───────────────────────────────────────────────────────────┐
 │  API (FastAPI)       auth · workspace scoping · idempotent writes          │
 └───────────────▲───────────────────────────────────────────────────────────┘
                 │
 ┌───────────────┴────────────────────────────── ENGINE (per workspace) ─────┐
 │  Planner (models: propose JSON)        Critic (code: locks, limits, cites)│
 │  Mission engine (cards, approval, state transitions, completion checks)   │
 │  Scheduler + worker (jobs, retries, leases, dry run)                      │
 │  Lanes (config + executor: read · plan · publish · verify)                │
 │  Adapters (sources and publishers, each with a price, scope and rate)     │
 │  Prompt registry (keys, versions, receipts)                               │
 └───────────────▲───────────────────────────────────────────────────────────┘
                 │
 ┌───────────────┴────────────────────────────────────────────────────────────┐
 │  Storage: SQL database (workspace_id on every row) · object store (media)   │
 │  Secrets: secret manager keyed by workspace · Backups: encrypted, restored │
 │  Observability: structured events, traces, cost ledger, health, heartbeat   │
 └────────────────────────────────────────────────────────────────────────────┘
```

### 4.2 Core rules (non-negotiable)

1. **Models propose, code disposes.** A model returns JSON in a fixed schema. Only code calls adapters or publishers, and only for an approved card, inside its limits.
2. **One workspace, one boundary.** Every row, job, secret, prompt, cap and log carries `workspace_id`. No query runs without it.
3. **Nothing outside the card.** A step that would exceed its quote, touch another channel or fail a check pauses the card and asks.
4. **Idempotent outside writes.** Each write has a key and a receipt; a retry verifies the receipt before writing again.
5. **Verdicts are rules, not opinions.** Thresholds and minimum samples are fixed on the card before the run. The model may write the lesson, never the verdict.
6. **Config over code.** A lane, source, cap, season or channel is a config entry plus at most one executor.

### 4.3 Data model (core tables)

| Table | Purpose | Key columns |
|---|---|---|
| `workspace` | A tenant (a product, a client or a business) | id, name, plan, created_at |
| `member` | Users and roles | workspace_id, user_id, role |
| `source` | Connected accounts and their scopes | workspace_id, kind, scope, status, last_ok_at |
| `metric_daily` | Every number by day | workspace_id, metric, dim, day, value, source_id |
| `fact` | Dated facts (valid_from, valid_to) | workspace_id, subject, predicate, value, valid_from, valid_to, recorded_at |
| `card` | Mission card (the ledger) | workspace_id, lane, template, promise, steps_json, limits_json, status, approved_by, approved_at |
| `job` | A step run | workspace_id, card_id, step, status, lease_until, attempt, idempotency_key |
| `receipt` | Proof of an outside write | workspace_id, job_id, provider, external_id, verified_at |
| `cost` | Spend per provider per call | workspace_id, provider, amount, currency, card_id, trace_id |
| `prompt_call` | Redacted prompt receipts | workspace_id, prompt_key, version, model, cost, trace_id |
| `asset` | Generated media and its tags | workspace_id, kind, tags_json, status |
| `result` | Result card and verdict | workspace_id, card_id, verdict, evidence_json, closed_at |
| `event` | Append-only transition log | workspace_id, entity, from_state, to_state, at, actor |

### 4.4 Lanes as configuration

```yaml
# apps/<workspace>.yaml (sketch)
workspace: { id: demo, name: Demo, timezone: UTC }
secrets: { scope: workspace }            # resolved by the secret manager, never stored here
sources:
  revenuecat: { scopes: [read], price: free }
  posthog:    { scopes: [read], price: free }
lanes:
  - id: reels
    goal_metric: installs_from_reels
    numbers: [installs, trials, paid]
    templates: [reels.daily]
    executor: lanes.reels:Executor
    gates: { show_first: true, min_sample: 30 }
    cadence: daily
caps:
  claude_monthly_usd: 60
  per_card_usd: 1.00
  posts_per_platform_per_day: 3
```

### 4.5 Deployment tiers

| Tier | Who | Where it runs | Notes |
|---|---|---|---|
| 1. Operator | The founder | Their Mac, release folder with launchd | Current state. Keep it working. |
| 2. Team | 2-10 people | One small server (container), SQL database, SSO | Needs Phase 2 (tenancy and auth) |
| 3. Hosted | Many workspaces | Managed containers, managed Postgres, secret manager, queue | Needs Phase 3 (isolation, billing, support) |

Each tier uses the same code. Only the adapters for storage, secrets and scheduling change.

### 4.6 Autonomy levels and monitoring

The system is autonomous inside a card and supervised between cards. Raise the level per lane, never globally, and only after the lane has earned it.

| Level | What runs without a yes | Earned by |
|---|---|---|
| 0. Observe | Collect numbers, reconcile, report | Default for a new workspace |
| 1. Propose | Draft cards and dry runs | Sources connected and reconciled |
| 2. Run on yes | Every step on an approved card | One full card with a verified result |
| 3. Standing yes | Repeat an approved card on a schedule, inside the same limits | 10 results in the lane with no failed check and no cap breach |
| 4. Self-tuning | Promote winning patterns and prune losing ones | A control group in the lane and a measured lift |

Spending money, publishing to a new channel, sending to people, store submissions and prompt or rule changes always need a yes, at every level.

The operator's monitoring view needs six things on one screen: each lane's level, spend against cap, the last result and its verdict, failed checks, stalled jobs with the source's last successful sync, and the stop switch. An alert goes out when a heartbeat is missed, a cap reaches 80%, a check fails twice, or a source has not synced for a day.

### 4.7 Model routing and distillation

The teacher-student idea (a large model produces examples, a small tuned model takes over a narrow step) fits this system, with one condition: it pays only at volume. PLAN.md sets the Claude cap at $60 a month. The common rule of thumb is to leave a step on prompting until it is stable, has a few hundred good examples, and costs real money (about $500 a month) or is too slow. No step here is near that today, so build the groundwork and not the training.

Build now, because each item also improves quality at any volume:

1. **Trace log.** Every model call stores its prompt key, version, redacted input, output, cost and latency, and later the outcome (owner's answer, check results, verdict). Part of this exists: `cc/llm.py` already traces each call (`trace_generation`) and saves examples (`_save_example`). What is missing is the link from each saved example to its later outcome, and capture of failed attempts (finding I4). `prompt_call` in 4.3 holds it.
2. **Evaluation set per role.** 20-50 held-out cases with the expected result (finding I5). This is the test any replacement model must pass.
3. **Router interface.** `role → model` is already a map in `llm.py`. Keep it the only place a model is chosen, with a fallback to the larger model when the small one fails validation.
4. **Model trial as a card.** PLAN.md revision 4 already defines `models.trial`: replay stored examples through a candidate, score against stored outcomes, and raise a decision card. No role changes model without a yes.

Candidates, in the order they will reach volume first:

| Step | Why it suits a small model | Trigger to start a trial |
|---|---|---|
| Hook and tag labelling, intent and lead scoring | Narrow output, easy to grade | 500 graded examples |
| Check graders (claims, label, tone) | Runs on every output | 500 graded examples and grader cost above the planner's |
| Extraction from store pages, reviews, transcripts into JSON | Fixed schema | 500 validated examples |
| Script and caption drafting in a fixed format | Stable style | 1,000 accepted drafts and a stable template for 30 days |

Keep on the large model: planning, the critic's quality score, anything that changes weekly, and anything low volume.

Two limits apply. A tuned model inherits the teacher's mistakes, so train only on outputs that passed their checks and had a good outcome. And a customer's data may be used to train a model only for that customer's workspace, with their consent recorded.

---

## 5. Growth path

Each phase ends with exit checks. Do not start a phase before the last one's checks pass.

**Phase 0 · Harden the operator build (now).** Exit checks: no secret in logs or receipts (test); reconciliation between two sources runs nightly (test); the dead-man heartbeat fires when the tick stops (test); one full card runs in dry run in CI (test).

**Phase 1 · Remove single-tenant assumptions.** Move the 30 coupled modules to config and prompt keys. Add `workspace_id` and a tenant-isolation test suite. Add the lint rule. Exit check: a second workspace (Outreach) runs a dry-run card without any code change.

**Phase 2 · Team use.** Accounts, roles, passkey or OIDC login, per-workspace secrets, containerised engine, a Postgres adapter behind the repository layer, and phone approval. Exit check: two users in one workspace with different roles; approvals from a phone; one restore drill passes on the Postgres copy.

**Phase 3 · Customers.** Guided onboarding, usage-based billing with visible caps, audit export, support runbook, status page, data-deletion and export on request, consent handling for outreach. Exit check: three paying customers outside the founder's own business, each with a result card they accepted.

**Phase 4 · Growth.** Lane marketplace (templates a customer can install), partner integrations, a self-serve evaluation set per lane, and a monthly report on how often cards produce a measured result.

Growth-specific metrics to track from Phase 2: activation (first approved card within 24 hours of sign-up), result rate (share of cards that reach a measured verdict), yes rate and tweak rate by card type, cost per verdict, and retention of workspaces after 30 days.

---

## 6. Reusable build prompt

Paste this into a Claude Code session in this repo when starting a piece of work. Replace the bracketed parts.

```text
You are working in ~/Documents/command-center. Read docs/product-architecture.md first, then PLAN.md, docs/workflow.md and docs/operations.md.

Goal: [one sentence, for example "Phase 1: move the Demo-specific prompt constants in cc/studio.py to prompt keys"].

Rules (non-negotiable):
1. Models propose, code disposes. Do not give any model call a tool that acts.
2. No workspace names, app IDs, absolute paths or brand words in cc/, ui/ or ops/. Put them in apps/<workspace>.yaml, config.yaml or the database. Run: grep -rn "demo" cc ui/app ui/components ui/lib (exclude tests and migrations) and report the count before and after.
3. Every new table or query carries workspace_id. Add a test that another workspace cannot read the rows.
4. Every outside write has an idempotency key and a receipt check. Add a test that replays the write.
5. Never run cc tick, cc worker, cc import or cc init-db against the live data/ folder. Use cc tick --dry-run, cc status and pytest.
6. Migrations are numbered, backward compatible, and never edited after they run.
7. Secrets never appear in code, logs, prompts or receipts.

Process:
- Write the plan as a task list. Make the smallest change that passes the tests.
- Run pytest and the UI tests (cd ui && npm test) and report the results, including any failures.
- Do not commit, push or deploy unless I ask. Show me the diff summary and the test output.

Done means: the goal is met, the tests pass, the grep count dropped (or stayed at zero), and you have listed anything you did not verify.
```

---

## 7. Decisions the owner must make

1. **Who is the first outside customer?** A solo app developer, a small studio, or an agency. This decides whether Phase 2 or Phase 3 comes first.
2. **Hosted or on-premise?** Customers who need their data in their own country (India's DPDP Act is one reason) may need a local or regional deployment.
3. **Which model providers may a customer's data touch?** This affects the model router and the terms you can offer.
4. **Pricing unit.** Per workspace, per card, or per verdict with model cost passed through.
5. **Outreach scope.** Keep it inside the workspace only (drafts, never sent by the product), or allow sends with consent logging. This decides Phase 3 compliance work.
6. **The "one channel at a time" rule** in PLAN.md conflicts with several lanes running under one yes. Choose which wins.

---

## 8. Risks

- **Overbuilding before a customer exists.** Phases 2 and 3 cost real time. Start the customer interviews in parallel with Phase 0, not after Phase 1.
- **Platform dependence.** Store, ads and social APIs change their rules. Each adapter needs an owner and a test that runs weekly against a sandbox or a read-only call.
- **Model dependence.** A single provider change can alter card quality. The evaluation set in I5 is the early warning.
- **Trust.** A product that posts or spends on someone's behalf is judged on its worst mistake. Keep the stop switch, the caps and the high-stakes flag visible.
- **Findings here are a synthesis.** They come from the repo's own documents and common engineering practice, not from a new external study. Validate the priorities with real users before committing to a phase.
