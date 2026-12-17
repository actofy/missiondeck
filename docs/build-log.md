# Build log

The architecture in [[architecture]] is the spec. This file records what a task finished, and the questions the spec does not answer.

## A1 · Per-post link code

Done in the working tree. YouTube and Facebook link templates in `apps/demo.reels.yaml` use `ct=yt-{code}` and `ct=fb-{code}`. `utm_campaign` is unchanged. The code is the first 6 lowercase base-32 characters of the SHA-256 of the asset id, a newline, and the channel. It is stored on `post.link_code`. A saved reels document that still has the old channel token is updated by migration `0006`, which does not run until `cc migrate`.

Tests: `tests/test_reels.py`, `tests/test_checks.py`, `tests/test_units.py`, `tests/test_coverage.py`.

Owner gate: the website repo has to pass `ct` through to the store link. This repo cannot do that.

## A2 · Today funnel and the project gate

Done in the working tree. `GET /api/v1/today` returns `funnel.stages`, `funnel.weakest` and `gate`. The replay week is `tests/fixtures/replay_week/`. A count the sources do not give is `null`, and the screen says Unknown.

Question, because the spec does not define it: two readings of the same stage count as disputed when both are fresh and the totals are not equal. No tolerance is specified, so any difference disputes the stage. Trial starts are the planted pair (`posthog.trial_starts` and `posthog.billing_trial_starts`). App Store downloads and PostHog installs are different stages, so they are not compared.

Question: Meta, Postiz and YouTube view rows are written by the posts collector, whose interval is `collect_every_hours.posts`. A source with no interval is not called stale.

## A3 · Payer reconciliation

Done in the working tree. `billing.first_payments` drops duplicate, test, internal, refunded and renewal events. Today shows payers, first payments, churn and MRR, each with its source and day. Churn has no stored series, so it is Unknown rather than zero. First payments on Today are the latest `posthog.first_purchases_confirmed_production` day, which the collector already limits to production first purchases outside the internal cohort.

## Owner named the rest of the build

On December 9, 2026 the owner asked to build the whole architecture. The project gate has not passed. The architecture allows naming phase 1B on a missed gate when the reason is recorded. Reason: that request.

Versions the spec left unnamed, chosen so the code can run on Python 3.14:

- Postgres driver: psycopg 3.3.10
- Temporal SDK: temporalio 1.38.0. The server image in `ops/container/compose.next.yaml` is temporalio/auto-setup 1.25.2
- Local confirmation, decided the same day: no Touch ID. The session secret signs the scope digest. A missing, forged, expired or revoked approval does not dispatch

Still open, so not invented here: the allocation prior, backup encryption and key custody, and a browser harness for keyboard tests. The new screens use real buttons and links.

## B1 to C1 · Engine in this tree

Done in the working tree, with stand-ins:

- `cc pg migrate` lists `cc/pg/migrations/0001_init.sql` and applies it when `CC_PG_DSN` is set
- Effect ledger: two reservations cannot pass a cap, a repeated effect id returns the first row, a killed call keeps its reservation
- Approvals and grants: forged scope, forged signature, expiry, revocation, quantity, spend and a failed hard check do not dispatch. The stop switch is checked first
- Watch, Publish and Handoff workflows on Temporal's time-skipping server. A lost publish answer is settled by listing and is not sent again. Measure reads fire at 24h, 72h and 7d
- Context builder, prompt score refusal, planner limits, replay-week weakest step, result contract, mode drop after three misses, profit-line scale block
- Documents stored once per hash, paid fetch reserved first, expired body removed and the row kept
- Digest ignores a planted instruction. A suggestion number that is not in the evidence is dropped
- `/api/v2/lanes`, `/queue`, `/runs/{id}`, `/improve`, `/system`
- Lanes and Improve screens. Unbuilt lanes say so. The rehearsal compose file is `ops/container/compose.next.yaml` (ports 3641 and 3642). It was not started

Tests: `tests/test_engine.py`, `tests/test_engine_flow.py`.

## C1b · Analyst and improver, and the monthly check

Done in the working tree. The analyst and improver loops return a finding or a change with evidence ids. A tool they do not have is refused. Text inside a tool result cannot add a tool or change the task. A trial reserves against the improvement allowance, which starts at $0, so the trial waits. The monthly check freezes volume and spend when MRR did not rise and no mature profit line is positive. Unknown profit does not freeze. `lift_freeze` is the only way to clear it. Silence of more than 15 minutes raises a stand-in alert that carries no business data.

The Lanes and Improve screens were calling `/api/engine/v2/...`, and the read proxy always prefixed `/api/v1`. A v2 path now stays on `/api/v2`.

Tests: `tests/test_engine.py`, `ui/tests/engine-read.test.ts`.

Question: backup encryption and who holds that key are still unnamed, so there is no second encrypted copy and no restore drill. The outside check-in service is also unnamed. The stand-in records silence only. It does not ping anyone.

## Still outside this repo, or waiting on the owner

- The website passing `ct` to the store link, and the mobile app's install and purchase events.
- Connecting a publish account, and the owner checking one real post.
- Measuring Postgres and Temporal beside a render on this Mac. The rehearsal compose file was not started.
- An encrypted backup, the check-in service, and a browser harness for keyboard tests.
- The paid sources marked "to add". Each waits until the owner connects it.
- Twenty-two of the twenty-five lanes. The next lane waits until the owner names it (task C2).
- Phase 2, the unattended week. It waits on the grant, the heartbeat service and the backup.

No approval for spend, email, store changes or cap raises was removed. The live stack was not started, stopped or written.
