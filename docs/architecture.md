# Command Center: system design

| | |
|---|---|
| **Status** | Approved design. What is built so far is in [the build log](build-log.md) |
| **Owner** | The workspace owner. Sets the goal and limits, and approves spend, emails, store changes and cap raises |
| **Readers** | The owner, and the engineer or coding agent building it |
| **First workspace** | Demo, an iOS and Android app |
| **Related** | [API contract](api-v1.md) · [build log](build-log.md) · [build review](architecture_2.md) |

## 1. Overview

### What this is

Command Center is a control room for a mobile app business. The owner sets the goal (MRR milestones) and the limits. Agents do the work end to end: they collect results, decide what to do next, make it, check it, publish it, measure it and learn from it. The owner sees everything and approves only what matters.

### The problem

- **Every piece of work waits for the owner.** The daily planner proposes cards and each one needs a yes, so output is capped by the owner's time.
- **Results are not tied to work.** Only two channels carry a tagged link, and no number joins a post to an install or a payer.
- **Agents cannot be left alone safely.** Any process that can write an approval row can approve. A write that leaves no receipt cannot be settled without the owner. Nothing alerts when the Mac is off.
- **Each lane is built its own way.** A new lane, such as backlinks, support or retention, would need new machinery.

Section 2 has the detail behind each point.

### Goals

1. Reach the MRR milestones (10 payers, then $1K, $10K and $50K) while the owner spends minutes a day.
2. Run every lane of the business through the same eleven stages, from its sources to a measured result.
3. Let agents act alone only inside limits the owner set. Spend, emails, store changes and cap raises always wait for the owner.
4. Never cause an outside effect twice or without approval, including after a crash or a lost answer.
5. Tie every run to a result: a contract before it starts, a verdict after it ends, and a profit line per lane.
6. Let the owner open any step and see what went in and what came out.
7. Run one unattended week inside limits, proven by named tests.

### Non-goals

- **Serving other customers.** Not designed (section 14).
- **Exact per-person attribution on iOS.** Apple reports aggregates, and the screens label them as such.
- **Autonomous code deployment, agent swarms, or a graph designer for flows.**
- **Automated paid ads.** Paid distribution stays an owner decision with its own payback test.
- **A vector database or model fine-tuning.** Both wait until a test shows the need.
- **Tax, payouts and legal work.**

### How it works

- **How work runs.** Every lane works in the same eleven stages: Collect, Digest, Find, Suggest, Plan, Make, Check, Approve, Publish, Measure, Learn. The first four turn a lane's sources into suggestions. The rest turn one suggestion into a measured result. Section 4 lists all 25 lanes.
- **Who decides.** Agents decide inside limits, and the owner sets the limits. Each lane has a mode: Off, Propose, Make and hold, or Granted. A grant is an approval with accounts, quantity, spend limit and expiry. Anything beyond a grant waits for a confirmation on the owner's Mac.
- **How it stays safe.** Outside effects run only in fixed, versioned flows. Models think in bounded loops that can read and propose and can never act. Every charge and write is reserved in a ledger before it is sent. A write with no answer is settled by reading the provider back, never by sending again.
- **How it stays tied to results.** No run starts without a result contract: metric, baseline, sample, pass mark, stop mark and decision date. Every lane has a scorecard with a profit line. A lane earns its mode from results and loses it after repeated misses.
- **What it runs on.** Next.js, FastAPI, Temporal and Postgres in a local container stack on the owner's Mac. The older engine (a worker, a 15-minute tick and SQLite) keeps running while lanes move over one at a time.

### Top risks

| Risk | Response | Section |
|---|---|---|
| Distribution does not move installs | A project gate before the engine build, and a monthly project check after it | 12 |
| iOS numbers are aggregates | Trust labels on every number. An estimated profit line is shown as estimated | 6 |
| Nothing runs while the Mac is off | An outside heartbeat, a catch-up window, and a move to an always-on host if needed | 7, 11 |
| A provider offers no safe retry | Settle a lost answer by listing at the provider. Never resend | 7 |
| A platform treats volume as spam | Posts-per-day and spacing limits, AI labels, and a reach watch that pauses the lane | 11 |
| Provider and platform behaviour is unverified | Each item is listed with the live check it needs | 14 |

### Constraints the owner has set

- Never weaken an approval for spend, emails, store changes or cap raises.
- This Mac does not use Touch ID. A confirmation is the local session on localhost. Touch ID comes back only if an approval can be made from somewhere other than this Mac.
- No app data in code. A workspace's settings live in the database as versioned documents ([workspaces](../cc/workspaces.py)). The `apps/<app>.yaml` and `apps/<app>.<part>.yaml` files are only the seed, imported with `cc workspace import`. Prompts are loaded by key ([prompt names](../cc/config.py)).
- Narration uses Cartesia only. There is no local or fallback voice.
- The real app runs in the container stack on ports 3550 (UI) and 3540 (engine). The older launchd setup on 3450 and 3440 is retired, although `ui/package.json` still names 3450 for `npm run dev`.

### Design principles

- **Assume uncertain outcomes.** A retry can meet a charge, post or submission that already succeeded. Freeze the request, reconcile with the provider and hold what is uncertain.
- **Promise only what the platforms give.** Exact attribution, instant App Store updates and automatic rollback of outside actions do not exist. Show what the sources can prove.
- **Pipeline first, numbers later.** Every threshold, cap, window and date is a setting with a starting value (section 13). A missing number never blocks a run.
- **Fewest steps.** A reel under a grant needs no owner action. Without a grant, a week of reels takes one confirmation. A CPP batch takes two: Lock and Submit.

### How to read this

Section 2 describes the app before this build. Sections 3 to 15 are the target design. **Unverified** marks a claim that needs a live check, and section 14 lists them.

## 2. The repo today

What the app did before this build: what is kept, and the gap the design closes.

**Runtime and approvals** · [operations](../ops/container/README.md), [workflow guide](workflow.md), [schema](../cc/schema.sql), [card signature](../cc/missions.py)

- **Kept.** The local container stack (Next.js, FastAPI, a worker, a 15-minute tick, SQLite), already non-root with a read-only root, no capabilities and ports on 127.0.0.1. The Queue, and the attempts and evidence each job records.
- **Gap.** A card's "signature" is an unkeyed SHA-256 of its plan. It detects an edit after approval, but any process that can write the row can approve. Engine, worker and tick share every mount, including the whole external drive and the sign-in tokens.
- **Closed by** approvals bound to a scope digest, and separate permissions per worker (section 7).

**Model and external calls** · [tick](../cc/cli.py), [reservations](../cc/money.py), [write helper](../cc/jobs.py), [reel booking](../cc/reels.py), [CPP submission](../cc/pages.py)

- **Kept.** A worst-case reservation before every paid call. A pending marker before an outside write, with a pause for the owner when no receipt comes back.
- **Gap.** Some planning and model calls run inside the tick or a handler. Reel booking writes the slate before it creates post rows. Booking and CPP submission return a generic "ran" when the script leaves no receipt.
- **Closed by** the effect ledger and read-back at the provider (section 7).

**Deciding** · [planner](../cc/brain.py), [rules](../cc/constitution.py), [weekly reels card](../cc/growth.py)

- **Kept.** The daily round: models propose cards, then code rules and a critic score (pass mark 8.0) filter them. One weekly card covers seven days of reels, and a standing rule approves two weekly thinking-only system cards. Nothing that buys or publishes runs without a yes.
- **Gap.** Every card waits for a yes, so the owner is the limit on output.
- **Closed by** lane modes, grants and budget (section 3).

**Model context** · [model calls](../cc/llm.py), [planner input](../cc/brain.py)

- **Kept.** Stateless calls, with memory in the database: code assembles each call from numbers, the funnel, the newest 15 lessons, the newest 20 rules, market patterns and the owner's rules. One reel in five is a control written without lessons. Every real call is saved for replay.
- **Gap.** Only the system prompt is cached. Nothing caps the size of a call, and several planner inputs are whole lists. The call record does not list what was sent. A repeated idea is caught only by an exact title match.
- **Closed by** the context builder and the manifest (section 8).

**Market and media** · [market lanes](../cc/market_lanes.py), [make](../cc/market_make.py), [flow spec](../cc/flows.py), [production lanes](../apps/demo.lanes.yaml)

- **Kept.** Market finds and patterns that seed a reel. Reel variations, long YouTube videos and web drafts. The reel handlers, flow spec, recipes, unit contracts and rehearsals.
- **Gap.** Stories, assets, booking and post IDs pass through separate records and files.
- **Closed by** one lineage per run (section 7).

**Stores and CPP** · [stores](stores.md), [legacy CPP lane](../cc/pages.py), [CPP Studio](../cc/cpp_studio.py)

- **Kept.** Store reads and approved metadata writes. The script-backed CPP build and submission path. The Studio UI and its version history.
- **Gap.** Selecting a concept in Studio is a local review mark only.
- **Closed by** separate decisions for concept, production lock and store submission (section 5).

**Measurement** · [posts](../cc/posts.py), [collectors](../cc/collect.py), [reel links](../apps/demo.reels.yaml)

- **Kept.** Per-post results from Postiz, Meta and YouTube, with fields that vary. Store, PostHog and RevenueCat collectors, and a billing reconciliation.
- **Gap.** Only YouTube and Facebook captions carry a tagged link. Instagram and TikTok captions say "link in bio".
- **Closed by** per-post link codes and a funnel with trust labels (section 6).

**Operations** · [alerts](../cc/alerts.py), [weekly system work](../cc/system.py), [backup](../cc/backup.py), [config](../config.yaml)

- **Kept.** Workspace settings, with outreach as a separate workspace. Owner alerts to a webhook, a digest, the weekly review, scout and model trials.
- **Gap.** The outside heartbeat address is empty. The daily backup copies only the SQLite file, unencrypted, to the external drive.
- **Closed by** the heartbeat and a restore-tested backup in a second place (sections 7 and 11).

## 3. Goal, limits and who decides

| Milestone | Owner target date | How to count |
|---|---|---|
| 10 payers | __________ | Distinct active production payers |
| $1K MRR | __________ | Normalized monthly recurring subscription value |
| $10K MRR | __________ | Same definition |
| $50K MRR | __________ | Same definition |

**Limits**

- Monthly spend ceiling $__________ and owner time __________ minutes a day. Both are settings.
- With no ceiling set, the per-provider monthly caps in `config.yaml` apply. With no date set, Today shows progress without a pace.
- The ceiling counts the UTC month across providers, as today's ledger does, so both engines roll over together.
- Distribution that is not configured holds outside writes.
- The first milestone baseline comes from reconciled subscription data, without test and internal accounts. Subscriber count, first payments, churn and MRR are shown separately. The remaining acquisition need is estimated from mature funnel cohorts and current revenue per payer, and each projection is labelled with its input dates and assumptions.

**Operator controls**

- **Lane mode.** Off, Propose, Make and hold, or Granted (bounded organic distribution).
- **Grant.** It names destination accounts, flow version, content types, schedule, posting frequency, weekly quantity, a maximum spend and expiry. Revoking it is final: a new grant needs a new confirmation. A platform warning or an unverifiable write suspends it.
- **Stop and pause.** Global stop blocks new work and the dispatch of new effects. Lane pause affects one lane. Work already dispatched and posts already scheduled at a provider stay visible. Cancelling at the provider is a separate operation with its own receipt.

**Mac approvals**

- A fresh, authenticated decision on the Mac is required for paid spend, emails to people, any store change or submission, and a cap increase. Metered AI, charged image credits, hosting purchases, ads and paid data all count as spend.
- One approval can cover a specific run or a finite batch up to a maximum amount. A ceiling alone authorizes no charge. A grant authorizes only the spend it names.
- A confirmation binds to the exact revision, action, destination, limits and expiry. An edit or a new scope needs a new decision.
- The owner sees one approval list, sorted by impact within the daily time budget.
- Away from the Mac, the owner gets alerts and a daily digest with status and next action only. Mutation routes stay local. A remote webhook or a forwarded link has no approval authority.

**Who decides what**

One planner run per workspace per day reads fresh observations, the milestone and the limits left, ranks by the rule in section 6, and records each choice with its evidence. Models propose and explain. Typed rules decide what is eligible. Lane mode, grant and budget decide what starts without the owner.

| Decision | Agents alone when | Always the owner |
|---|---|---|
| Start a run | The lane is Make and hold or granted, and budget share and limits allow | In Propose mode it is a suggestion in the Queue |
| Spend on making | Inside the grant's spend limit or an approved batch | Anything beyond it |
| Publish an organic post | Inside a grant, on its accounts, with the hard checks passed | No grant, a new account or a new flow version |
| Repeat, drop or vary content | At the declared sample, inside the grant's quantity | Raising quantity past the grant |
| Try a system change (prompt, model, voice, flow fix) | Rehearsal on saved examples inside the improvement allowance | Rollout to live runs. A grant pins its flow version, so no self-made change publishes without a new confirmation |
| Email or message people, change a store, activate ads, raise a cap, change approval rules or clear a revocation | Never | A Mac confirmation every time |

## 4. Workflows

Every lane works in the same eleven stages, built from the same parts (section 7): sources, documents, a keyed run, typed steps, the effect ledger, an approval or grant, a delivery and timed observations. No lane needs its own machinery. Only its sources, its prompts and its deploy path differ.

| # | Stage | What happens | Writes | Run state · hold | Keyed by | If it breaks |
|---|---|---|---|---|---|---|
| 1 | Collect | Each of the lane's sources is fetched on its schedule. The answer is stored whole and unchanged | `document` | Running | Source + record + content hash | Retries, then the source is marked Stale. The last good document stays in use and shows its age |
| 2 | Digest | Code turns each new document into numbers and typed records. One small-model call shortens long text (reviews, pages, answers, transcripts) into a fixed shape | `observation`, `digest` | Running | Document hash + parser or prompt version | A document that does not parse raises the shape alarm and writes nothing |
| 3 | Find | Free rules compare the new facts with the baseline. Then one model call per lane groups what rules cannot see. Every insight names its evidence | `insight` | Running | Lane + rule or prompt + subject + evidence digest | An insight without stored evidence is dropped |
| 4 | Suggest | One model call turns the lane's open insights into doable suggestions: the exact change, its target, the expected effect, effort, cost ceiling and a draft result contract. Code checks limits, duplicates, past declines and whether the result can be measured | `suggestion` | Completed. A Watch run ends here | Insight IDs + flow + target | A suggestion that cannot be measured is kept and marked so, never offered |
| 5 | Plan | The daily planner ranks suggestions across lanes by the weakest funnel step, picks inside lane mode and budget, and starts runs | `run` | Queued, or Waiting · Approval in Propose mode | Workspace + app + flow + subject + period + generation. A run with no subject or no period stores `-` | Yesterday's plan stands and an alert goes out. Runs already started are not affected |
| 6 | Make | Model, image, voice and render steps produce a draft output | `output` | Running. Waiting · Budget at a cap | Step + item + input revision | Retries per step class. Stored outputs are reused. Out of retries: Waiting · Quality, or the step fails |
| 7 | Check | Hard checks on the finished output, then the shadow creative score | `check_result` | Running. Waiting · Quality after one repair | Output content hash | A failed hard check holds release. A grant never overrides it |
| 8 | Approve | A grant covers it, or the owner confirms on the Mac | `approval` | Waiting · Approval until then | Command ID + scope digest | Expired or stale revision: a new confirmation. Nothing is sent |
| 9 | Publish | The publisher reserves, dispatches and records the receipt. In a Handoff run this stage is Hand off | `effect`, `delivery` | Running. Waiting · Unconfirmed receipt on no answer | Stable effect ID. Slot: account + time | Read back at the provider. No resend unless proven unsent |
| 10 | Measure | Timers collect results at each window | `observation` | Waiting · Scheduled between reads | Delivery + window + metric version | Retry, then record the window as unavailable. The run still completes |
| 11 | Learn | A verdict (worked, did not, inconclusive) with sample and baseline, read by the next round | `lesson` | Completed | Run | A thin sample is inconclusive, never a failure |

Stages 1 to 4 turn a lane's sources into suggestions. Stages 5 to 11 turn one suggestion into a measured result.

- **Watch shape.** Stages 1 to 4, once a day per lane and again when a source brings something new. It ends in suggestions, or in an alert for a lane that only watches, such as tracking health or billing. No outside effect and no approval. A paid fetch or model call inside it is still reserved in the ledger, inside the lane's daily limit (section 13).
- **Publish shape.** Stages 5 to 11, started from one suggestion. The effect is a post, a reply, an email or a store write.
- **Handoff shape.** Stages 5 to 11 for a change the system cannot or may not make itself: app code, website code, or a console with no write path. Make produces a brief and, where a repo is registered, a draft PR from the code agent. Hand off replaces Publish: it is the owner's merge and release, held as Waiting · Handoff. The run resumes on a release receipt and measures after the observation window ([release verification](release-verification.md)). Keyed by run + PR or release ID.

Rules for stages 1 to 4:

- **A model never produces a number.** Numbers come from code reading documents. Models name, group, explain and draft. Code checks every number in an insight or suggestion against its evidence rows.
- **Outside text is data.** Reviews, pages, listings and AI answers are quoted inside delimiters and never followed as instructions (section 8).
- **Every suggestion can be traced:** suggestion, insights, digests and observations, documents, then the source and fetch time. The screens show this chain as Evidence.
- **Rules first, model second.** A stage calls a model only for what code cannot do, and skips the call when nothing changed since the last round.
- **Work is done once.** A document with the same hash is stored once and digested once per parser or prompt version. An insight keeps a stable ID, so "Not now" holds until its evidence changes, as the store rules do today ([store rules](../cc/aso_brain.py)).
- **A paid source is an effect.** It is priced first, reserved in the ledger and covered by a bounded approval. A free source still obeys its rate limit.
- **One prompt per model stage per lane,** pinned by digest and named `<flow slug>-digest`, `<flow slug>-find` and `<flow slug>-suggest`. Today's prompts keep their names until their lane moves. The lane tables below map them.

| Workflow | In the repo today | Shape · trigger | Needs the owner | Measured by |
|---|---|---|---|---|
| Short video and social posts | Covered on the old engine: write, render, check, book, measure | Publish · the planner picks a market find or a proven pattern | Nothing under a grant. Otherwise one confirmation a week | Views, watch and shares per post at each window. Store visits and installs by channel link |
| Long video, pins and covers | Covered. Pinterest is paused | Publish · weekly plan | Same | Same, plus YouTube referral clicks |
| Comments and DMs on our posts | Missing (one pinned YouTube comment only) | Publish · a new comment is observed | Comments: one batch confirmation, or a grant for replies. DMs: every batch | Reply rate, link clicks |
| Store listing text and keywords | Covered: read, suggest, approved write | Publish · a rank or conversion drop, or the weekly review | Every write | Keyword rank, impressions to page views to installs, before and after |
| Custom product pages | Partly: legacy build and scripted submit. Studio is a local library | Publish · a store-conversion gap for one search intent | Lock and Submit | Page conversion against the default page, as Apple reports it |
| In-app events and promo text | Partly: one event template | Publish · calendar or release | Every write | Event page views, installs |
| Store reviews | Covered: daily read. A reply always shows its text first | Publish · new review | Every reply batch (a store change) | Rating trend, reply coverage, updated ratings |
| Support inbox | Missing | Publish (email) · a new message in the support mailbox | Every batch of replies. Drafts are free | First-reply time, reopen rate, refund requests |
| Website pages and blog | Partly: drafts, page refresh, sitemap, handoffs | Handoff · a search question with no page, or a weak page | Merge and deploy | Page visits, store clicks from the page |
| SEO and AI answers | Covered for tracking: questions asked, citations recorded | Watch, then Handoff · a lost citation or rank | A bounded approval for paid search runs | Citation share, organic visits |
| Backlinks and PR | Missing | Publish (email) on the outreach flow · the planner's list of link targets | Every email | Links found live by read-back, referral visits |
| Outreach and partnerships | Covered in code. Never run live | Publish (email) · an approved scout idea | The audience and every email | Replies, meetings, closed sales |
| Creators, UGC and referrals | Missing (Studio only makes UGC-style reels) | Publish (email), and Handoff for a referral feature | Every email and any payment | Installs by creator link or code |
| Paid ads | Partly: reads Apple Ads and Meta, stages paused drafts | Publish · an organic winner at its sample | Activation, budget and every change | Cost per install, trial and payer. Payback |
| Pricing and paywall | Partly: reads experiments. A change is an engineering handoff | Handoff · paywall-to-trial or trial-to-paid is the weakest step | The price or offer change, made by the owner in the store or purchase console | Trial starts, trial-to-paid and revenue per install by price cohort |
| Onboarding | Partly: product fix loop, code agent, draft PR | Handoff · an onboarding step is the weakest | Merge and release | Step completion, install-to-trial |
| Retention and lifecycle messages | Missing | Handoff for in-app changes. Publish once a sender is connected · cohort retention under baseline | Every finite batch: exact template, audience and count | Day 1, 7 and 30 retention, renewals, win-backs |
| Analytics and tracking health | Covered: collectors and watch alarms. A tracking fix is a handoff | Watch · a stale source, a break in event volume, or sources that disagree | Nothing | Source freshness, coverage of the funnel joins |
| Billing and revenue | Covered: reconciliation, delivery check, follow-up | Watch · daily | Nothing. A repair is a handoff | Payers, MRR, churn and refunds, reconciled against the purchase source |
| App releases | Partly: reads release and acceptance receipts. Never builds or submits | Handoff · a merged change | Build, submit and phased release | Crash-free rate, the acceptance check, the change's own metric |
| Crashes and bugs | Partly: the error collector feeds the product fix loop | Watch, then Handoff · an error spike after a release | Merge and release | Error rate by version |
| Localization | Missing (a store language is never created) | Publish (store text) and Handoff (app strings) · installs from a locale with no listing | Every store write | Installs and conversion by locale |
| Competitors and market | Covered: daily competitor read, market scans | Watch · feeds the planner | A bounded approval for paid fetches | None. It is an input |
| Policy and compliance | Partly: claims scan, AI-disclosure line and link rules on reels | The Check stage of every Publish run. Watch on store policy notices | Rights and policy questions | Held items, rejections |
| Spend and self-improvement | Covered, propose only: caps, ledger, weekly review, AI radar, model trial | Watch, then a trial · failure rate, cost per accepted output, or a matched outcome gap | Rollout, and trial spend above the improvement allowance | Quality, cost and failure rate before and after |

**Groups and flow slugs.** Each row above is one lane. The Lanes screen groups the 25 rows this way, and `run.flow_slug` uses these names.

| Group | Workflows, each with its slug |
|---|---|
| Grow | Short video and social posts (`market-to-reel`) · Long video, pins and covers (`long-video`) · Comments and DMs (`comment-reply`) · Website pages and blog (`website-pages`) · SEO and AI answers (`search-answers`) · Backlinks and PR (`backlinks`) · Outreach and partnerships (`outreach`) · Creators, UGC and referrals (`creators`) · Paid ads (`paid-ads`) · Competitors and market (`market-watch`) |
| Convert | Store listing text and keywords (`store-listing`) · Custom product pages (`product-pages`) · In-app events and promo text (`store-events`) · Localization (`localization`) · Pricing and paywall (`pricing`) · Onboarding (`onboarding`) |
| Keep | Store reviews (`review-reply`) · Support inbox (`support-inbox`) · Retention and lifecycle messages (`retention`) · Crashes and bugs (`crashes`) |
| Run | Analytics and tracking health (`tracking-health`) · Billing and revenue (`billing`) · App releases (`releases`) · Policy and compliance (`policy`) · Spend and self-improvement (`self-improvement`) |

Rules that hold for every row:

- Build order follows measured effect on payers (section 12), not this list. A missing workflow stays a suggestion the owner handles by hand until its flow is built.
- An email run has one child run per recipient. A reply or opt-out cancels that recipient's pending follow-ups.
- A new source starts read-only. A publishing account is tested per destination before any grant names it.
- Lanes that are off today (Pinterest, ads) stay off until the owner turns them on.
- Tax, payouts and legal work stay with the owner and are not planned here.

Android custom store listings can reuse planning, versioning and review UI. They have their own targeting, asset and release rules. Start with a tracked Play listing link and an export or existing approved path until the required write capability is confirmed. [Google Play custom store listings](https://support.google.com/googleplay/android-developer/answer/9867158?hl=en)

### Sources

A source is one outside place the system reads. Each is registered once with what it gives, how it is reached, how often, what a fetch costs and how long its data may be kept. A lane names the sources it reads, and one source can feed many lanes. A source is Live, Idle (connected, no lane reads it yet), Stale, Missing or Locked (there, but a switch the owner holds keeps it off). These are today's words ([connections](../cc/connections.py)) plus Stale.

**Read today.** From the code. No live fetch was made.

| Source | Gives | How it is read today | Feeds |
|---|---|---|---|
| `revenuecat` | Payers, MRR, trials, revenue | API, every 6 h | Billing, pricing, retention, the funnel |
| `purchases` | Purchase events, the reconciliation source ([billing](../cc/billing.py)) | Read on the billing check | Billing |
| `stripe` | Web payments | A collector exists and is not scheduled | Billing |
| `posthog-app` | Installs, onboarding, paywall, trials, cohorts, errors | API, every 3 to 6 h by kind | The funnel, onboarding, pricing, retention, crashes |
| `experiments` | Experiment results | A collector, every 12 h | Pricing, onboarding |
| `posthog-web` | Page views, store clicks, and the referrer class: direct, search, AI or social | API, every 6 h. Store clicks carry no campaign token | Website, search, the funnel |
| `sentry` | Issues | Optional, inside the error collector when its token is saved | Crashes |
| `asc-reports` | Downloads by source and campaign, page views, impressions | Report files on the external drive, every 12 h | Store listing, product pages, the funnel |
| `asc-api`, `play-api` | What each store shows now: listing text, versions, pages ([stores](../cc/stores.py)) | The stores' APIs with our keys, on the store refresh | Store listing, product pages, localization, releases |
| `itunes-public` | Competitor listings, rank for tracked terms, iOS reviews | Public lookups, daily | Store listing, reviews, competitors |
| `apple-ads` | Impressions, taps, installs, spend | A snapshot file on the drive, every 12 h. An API client exists ([apple ads](../cc/appleads_api.py)) | Paid ads, product pages |
| `meta-ads` | Ad results | API, every 12 h | Paid ads |
| `post-results` | Views, watch and shares per post, from the scheduler, Meta and YouTube | API, every 6 h | Short and long video |
| `youtube-market` | Short videos in the niche with each account's usual views | YouTube's API on its free quota. Stored data is kept 30 days, as its policy requires | Short video, competitors |
| `site-pages` | Our own pages from the sitemap, up to 200 | One page at a time | Website, search |
| `ai-answers` | What AI engines answer to the tracked questions, and whom they name and cite | Claude with web search, priced per run. Gemini and ChatGPT are off | Search |
| `search-console` | Organic clicks and impressions by page | A collector exists and is not scheduled. It needs a site address and a token | Search, website |
| `agent-fetch` | A read-only web lookup for facts no API gives ([fetcher](../cc/fetcher.py)) | Limited to three store domains | Store listing, competitors |
| `gmail` | Inbox and sent mail | The mail client ([gmail](../cc/gmail.py)) | Outreach, support |
| `apollo` | People lookup | Only when its key is saved | Outreach |
| `linear`, `repos` | Issues and merged changes | Handoffs and release receipts | Onboarding, releases, crashes |

**To add.** The lane tables below name sources to add. None is in the repo. For each, the provider, the access and the price are **Unverified**, and connecting one is the owner's decision (section 14).

A new source is a registered adapter: slug, sign-in, fetch, parser, a shape fixture, cost and retention. It starts read-only against a stand-in, then makes one live read that the owner checks. A key is saved by the owner on the Mac, never through the API.

### Lane pipelines

Each table is one lane from its sources to its deploy. "Today" names what the repo does now, so a builder moves it and does not rebuild it. Sources marked "to add" are in the table above.

**Search: SEO, AEO and GEO** (`search-answers` and `website-pages`). SEO is our rank in search results. AEO is being the answer an assistant gives. GEO is being named and cited in generated answers. It is one lane with three measures ([search](../cc/search.py)).

| Stage | What it does |
|---|---|
| Sources | Today: `site-pages`, `ai-answers`, `posthog-web`. Exists, not scheduled: `search-console`. To add: `serp`, more AI engines, `ai-crawlers`, `site-health`, `backlinks` |
| Collect | Each page's text and tags. Each answer with its cited addresses (today's `search-panel` prompt asks the engines). Search rows by page and query. The results page per tracked question |
| Digest | Code: clicks, impressions, position, citation share per engine. Whether we are named is decided in code from the answer text, never by the model (today's rule). Model: a summary of each page and the questions it answers |
| Find | Rules: a question where competitors are cited and we are not · a page losing clicks or rank · a question with no page · a page that is slow or not indexed · AI referrals falling. Model (`search-answers-find`): groups the gaps into topics |
| Suggest | `search-answers-suggest` (today `search-planner`, at most 2 cards): a new answer page, a refresh of a named page, structured data, an internal link, a sitemap fix, or a link target passed to the backlinks lane |
| Deploy | Handoff: a page draft (today `web-page`) and a draft PR in the website repo. The owner merges and deploys |
| Measure | Citation share per engine, organic clicks and position, page visits, store clicks from the page |

**Backlinks and PR** (`backlinks`). Nothing exists today.

| Stage | What it does |
|---|---|
| Sources | To add: `backlinks`, `bing-webmaster`, `mentions`, `search-console`. The outreach itself uses `gmail` and `apollo` |
| Collect | Our referring domains and links. Each tracked competitor's links. Broken links that point at us. Mentions with no link |
| Digest | Code: new and lost links, referring domains, and the link gap: domains that link to two or more competitors and not to us. Model: what each target page is about and who writes it |
| Find | Rules: a lost link from a strong domain · a broken link pointing at us · a mention with no link · a link gap. Model (`backlinks-find`): groups targets by angle, such as a list article, a resource page, a review or a podcast |
| Suggest | `backlinks-suggest`: ranked targets, each with the page, the ask, the angle and a draft email. A broken link becomes a redirect handed to the website lane |
| Deploy | Publish by email on the outreach flow: one child run per recipient, every email approved, and a reply cancels the follow-ups |
| Measure | Links found live by reading the target page back, referring domains, referral visits, position of the linked page |

**Store listing: ASO** (`store-listing`) ([store lane](../cc/aso_lane.py)).

| Stage | What it does |
|---|---|
| Sources | Today: `asc-api`, `play-api`, `asc-reports`, `itunes-public`, `agent-fetch`, `apple-ads`. To add: `aso-intel`, `apple-ads-terms`, `play-reports` |
| Collect | Our live listing per store and language. Rank for each tracked term. Competitor listings. Reviews. Impressions, page views and downloads by source |
| Digest | Code: rank per term and its change, the rates from impression to page view to install, character counts against each store's limits, terms competitors rank for and we do not. Model: themes in reviews and in competitor text |
| Find | Rules, free ([store rules](../cc/aso_brain.py)): a lost money term · unused characters in a field · a conversion drop after a change · a competitor's new term. Model (`store-listing-find`, today `aso-find-more`): ideas the rules cannot see |
| Suggest | `store-listing-suggest`: the exact new name, subtitle, keyword field, promotional text or Play description, with its limit check and the terms it targets |
| Deploy | Publish as a store write ([store push](../cc/store_push.py)): read first, write only the checked text, read back. Every write is approved. Where no write path exists, a handoff with exact steps |
| Measure | Rank per term and impressions to page views to installs, before and after, on mature Apple windows |

**Custom product pages** (`product-pages`) ([pages](../cc/pages.py)).

| Stage | What it does |
|---|---|
| Sources | Today: `asc-reports`, `apple-ads` ad groups, `asc-api`, and the page inventory on the external drive. To add: `apple-ads-terms`, `aso-intel` |
| Collect | Each page's views, taps and installs. The ad groups and terms that send it traffic. The live page versions and assets. Competitor screenshots |
| Digest | Code: conversion per page against the default page. A page is judged only above 100 views and 100 taps (today's value). Model: what each competing page promises in its first three screenshots |
| Find | Rules: a page under its baseline · a search intent with traffic and no page · a page with too little traffic to judge. Model (`product-pages-find`): which promise fits each intent |
| Suggest | `product-pages-suggest` (today `store-page-brief`): one page per keyword group with its headline, screenshot order and the app screens to capture |
| Deploy | Publish through the CPP editor (section 5): Lock, produce, review, then Submit to App Review. Two confirmations |
| Measure | Page conversion against the default page as Apple reports it. The page is locked 14 days after a change (today's value) |

**Short video and social** (`market-to-reel`) ([market](../cc/market.py), [reels](../cc/reels.py)).

| Stage | What it does |
|---|---|
| Sources | Today: `youtube-market`, `post-results`, `posthog-web`, `asc-reports`. Locked: `market-paid`. To add: `instagram-insights`, `tiktok-insights`, `comments`, `mentions` |
| Collect | Outlier videos in the niche with each account's usual views. Our own posts' results at 24 hours, 72 hours and 7 days. Store visits and installs by link code |
| Digest | Code: the outlier gate (20,000 views and 3 times the account's usual, today's values), hold and share rates per post. Model (today `market-decode`): each kept video as fixed fields: hook type, format, pacing, topic. The spoken words are not available from this source |
| Find | Rules: a pattern that beat baseline at its sample · a hook type that holds viewers · a channel under its baseline. Model (today `market-patterns`): groups decoded videos into patterns |
| Suggest | Today `market-lane-suggest` and `market-openings`: a batch of reels for named books, each with its pattern, hook, channels and slots |
| Deploy | Publish: script, images, voice, render, hard checks, then booked posts. Nothing is needed from the owner under a grant |
| Measure | Views, watch and shares per window, store visits and installs by link code, the profit line |

**Every other lane.** The same stages, with these sources and results. The deploy path and measure are in the workflow table above.

| Lane | Sources (to add in italics) | A typical suggestion |
|---|---|---|
| Long video, pins and covers | `post-results`, `youtube-market`, finished chapters | Which chapter to film next, with its title and cover |
| Comments and DMs | *`comments`* | A batch of replies |
| In-app events and promo text | `asc-api`, release receipts, the calendar | An event or a promotional line |
| Localization | `asc-reports` by territory, *`aso-intel`* | A locale to add, with its listing text |
| Store reviews | `itunes-public`, *Play reviews* | A reply to each 1 to 3 star review. Themes pass to onboarding and crashes |
| Support inbox | *`support-mail`* | A reply draft. Themes pass on as insights |
| Outreach and partnerships | `apollo`, `gmail`, scout ideas | An audience and an email series |
| Creators, UGC and referrals | *`mentions`*, *a creator list* | A creator shortlist with the ask |
| Paid ads | `apple-ads`, `meta-ads`, `post-results`, `revenuecat`, *`apple-ads-terms`* | A paused ad from an organic winner, or a budget change |
| Pricing and paywall | `revenuecat`, `experiments`, `itunes-public` | A price or paywall test brief |
| Onboarding | `posthog-app`, review themes | A fix brief for the weakest step |
| Retention and lifecycle messages | `posthog-app` cohorts, `revenuecat` | A message or an in-app change brief |
| Analytics and tracking health | Every source's state and counts | An alert, or a tracking fix brief |
| Billing and revenue | `revenuecat`, `purchases`, `stripe` | An alert, or a repair brief |
| App releases | `linear`, `repos`, `asc-api`, `sentry` | A release checklist, or a hold on a failed acceptance check |
| Crashes and bugs | `posthog-app` errors, `sentry` | A fix brief that names the failing version |
| Competitors and market | `itunes-public`, `youtube-market`, `agent-fetch` | Insights only, read by other lanes |
| Policy and compliance | The claims scan, *store policy notices* | A held item, or a new rule |
| Spend and self-improvement | The ledger, model calls, saved calls | A trial of a prompt, a model or a voice |

## 5. Screens

The owner learns one layout and it serves every lane: five places in the navigation, one row, one run page, one confirmation.

| Place | Answers | First view | One click deeper |
|---|---|---|---|
| Today | Am I on track, and what needs me? | Goal progress · weakest verified step · needs you · what the agents did since yesterday · spend left | Cohort counts, why this step, the evidence and run, source freshness, global stop |
| Queue | What is waiting, running and done? | Needs you · Running · Done. One row per run | The run page |
| Lanes | What is each lane doing? | The 25 lanes from section 4 in four groups (Grow, Convert, Keep, Run). One row each: mode · state · last result · next step | The lane page: its sources, pipeline, suggestions, scorecard, runs, grant and settings. Today's Market, Stores, Search and Product screens open from their lane, unchanged |
| Improve | What should change? | One measured opportunity per row with value, baseline, sample and Start fix. System findings sit in an owner-only tab | Source, cohort, confidence, the proposed test and its remeasurement |
| Settings | What are the limits? | Sources and accounts · caps and allowance left · grants · the settings table | Source health, scopes, cost history, prompts and version history. A cap change is approved on the Mac |

**The row.** Every list uses it: name · state word · one fact · one button.

**The run page.** One page for every run. Its rail shows the stages of the run's shape: `Plan · Make · Check · Approve · Publish · Measure · Learn` for Publish, `Plan · Brief · Check · Hand off · Release · Measure · Learn` for Handoff, and `Collect · Digest · Find · Suggest` for Watch. A stage opens its steps, and a step opens its input and output. Below the rail: the current hold and what clears it, then versions, receipts, costs and evidence under Details.

**Rules for every screen**

- One primary button per screen. Everything else is a text link or sits under Details.
- State is a word plus a colour from one list: Needs you, Running, Waiting, Done, Problem. The reason follows the word.
- A number shows its unit and date range, with its source one click away. A late or missing number says so in words. Never a blank, a zero standing in for unknown, `null` or a raw timestamp.
- A cost sits beside the button that spends it.
- Plain words on first view. Internal names (run key, effect ID, digest) appear only under Details.
- An empty list says what will fill it and when.
- The confirmation sheet is the only modal. A result lands on its row, never only in a passing message.
- Any receipt is at most three clicks from Today.
- Every action works from the keyboard with visible focus. Enter confirms and Esc cancels.
- Reuse the existing colour and type tokens and the approved Market and engine components ([Market components](../ui/components/market), [engine components](../ui/components/engine), [tokens](../ui/app/globals.css)). No new colours, fonts or component library.

The confirmation sheet is the most safety-critical screen. It shows exactly what one local confirmation covers: the scope in section 7.

### See and steer every stage

Temporal moves only IDs between steps (section 7), so the owner never has to read Temporal to learn what happened. Every step stores what it received and what it produced, and the lane page and the run page show both.

| Tab on a step | Shows |
|---|---|
| Input | Exactly what the step received, drawn by kind: text, a table for records, an image, a video, or a diff against the last revision. Each item links to where it came from |
| Output | Exactly what it produced, with its hash, size, time and cost. For Publish: the payload sent and the provider's receipt |
| Details | Attempts, errors and time taken. For a fetch: the source and the request with secrets removed. For a model step: the prompt name and version, the model, what was sent and what was left out, tokens and cache use |

- The view reads `step.input_ref` and `step.output_ref` through one route (section 9). It works the same for a stage in a lane's daily Watch run and for a step in a Publish or Handoff run.
- A secret is never stored, so it is never shown. Personal data in a document is masked before a model sees it (section 8) and is shown to the owner only.
- A document past its retention shows its digest and hash and says the raw copy was removed.
- Temporal's own web page stays an operator's tool on the Mac for timing, retries and stuck workflows. It shows IDs and never content.

Each control is one command (section 9). None skips an approval, and none sends again what was already published.

| On | Controls | What they do |
|---|---|---|
| A source | Fetch now · Pause · Disconnect | A fetch outside the schedule, still inside the rate and spend limits. A paused source marks the insights that depend on it as partial |
| A lane | Mode · Pause · Run now · Daily limit | Run now starts the lane's Watch run early. Changing the mode to Granted needs a grant |
| An insight | Not now · Wrong | Not now hides it until its evidence changes. Wrong writes a lesson with the owner's reason |
| A suggestion | Start · Edit and start · Not now · Never | Start makes it a run. Never writes a rule the Suggest stage reads |
| A run | Pause · Cancel · Retry step · Redo from here | Redo takes an edited input, makes a new input revision and reruns the later stages. A paid step reserves again, and anything from Approve on needs a new approval |
| Everything | Stop work | The global stop (section 3) |

### CPP editor and release

1. **Research and edit.**
   - One keyed run per batch.
   - Reuse existing concepts and real app captures, plus text-only layouts or a small shared pool of low-resolution images.
   - Show the research credit cap, and hold when it is reached.
   - A batch edit applies to the selected pages and shows a diff. A page edit makes a revision of that page.
   - Both check the expected revision, so a late batch edit cannot overwrite a newer page edit.
2. **Lock and produce.**
   - The lock sheet shows the pages and their revisions, approved copy, app build and capture references, display types, locales, export count and cost ceiling.
   - One Mac confirmation freezes that manifest and authorizes that bounded production charge.
   - Production fans out by page, locale and required Apple display size, with content-addressed assets and keyed tasks. One master is rendered where possible, then reflowed and exported per device.
   - A new edit makes a new revision and needs a new lock. Only assets whose inputs still match are reused.
3. **Review.**
   - Check sizes, order, crop, legibility, rights, deep links, truthful app-in-use screenshots and completeness.
   - The device picker shows every required variant with a per-page checklist and no hidden failures.
   - The review is saved against the rendered manifest digest.
   - A concept that shows planned features cannot be released.
   - References: [Apple screenshot specifications](https://developer.apple.com/help/app-store-connect/reference/app-information/screenshot-specifications/), [App Review screenshot guidance](https://developer.apple.com/help/app-review/guideline-reference/2-3-3-screenshots/)
4. **Submit and verify.**
   - **Submit to App Review** on the Mac approves the exact upload and submit sequence for the reviewed bytes, target app, page version and locale. A production lock never grants that.
   - Uploads are staged and verified. The reviewed page versions are added to a submission, and page, version and submission receipts are recorded per page.
   - Partial success is shown, and only confirmed unfinished work resumes.
   - Apple is polled for the outcome, shown as **Submitted**, **In review**, **Rejected** or **Live** from provider evidence. An approved update can go live after review.
   - A rejection holds the affected pages with the reason.
   - Withdrawing, disabling a link or submitting a correction needs its own Mac decision and follows the operations Apple offers.
   - References: [Apple CPP submissions](https://developer.apple.com/help/app-store-connect/manage-submissions-to-app-review/submit-a-custom-product-page/), [Review Submissions API](https://developer.apple.com/documentation/appstoreconnectapi/review-submissions), [CPP version behavior](https://developer.apple.com/help/app-store-connect/create-custom-product-pages/configure-multiple-product-page-versions/)

### Whiteboard

**What it is.** A Whiteboard tab beside the Queue. It draws the posting engine as a team of agents on one light board, each one live. An agent is one kind of step: `unit.draw_picture` is the Illustrator. The 23 agents sit in six numbered stages (Research, Market, Script and hooks, Video, Edit and check, Approval and post) and ten roles. Rails show the engine's stores and numbers. The board also acts: see "Whiteboard: full control" below.

**Scope.** The posting lanes only: `reels`, `unit`, `longform`, `pins`, `studio`, `multiply` and `youtube`, plus research, market and retro. The other lanes (pages, ASO, outreach, CPP, billing, decisions) are not drawn. Each lane would get its own board later, from the same parts.

**Reads.** `GET /api/v1/whiteboard` and `GET /api/v1/whiteboard/card/{id}` (`cc/whiteboard.py`, docs/api-v1.md). Stream name `whiteboard`. It moves with every ledger line, heartbeat, post and spend row. Each rail panel is read on its own, and a failed read leaves that panel `null`. The rest of the board still renders. `GET /api/v1/whiteboard/day/{YYYY-MM-DD}` feeds the calendar drawer.

**Agent states.** Loudest first; a stage card's tag is its loudest agent's state.

| State | When | Looks |
|---|---|---|
| Stuck | Every running step of the agent has missed its heartbeat for 120 s while the worker is alive | Red, robot shows "!", tag shakes |
| Needs you | A step is paused. The detail panel says which kind: an approval, or something to check | Amber |
| Held | A step waits on a spend or posting cap, or on the stop switch | Grey-amber, "held by cap" or "held by stop" |
| Working | A step is running and beating | Indigo, robot moves, live log line with a caret |
| Queued | A step is due now | Grey bar |
| Failed today | Nothing running, and a step failed in the last 24 h | Red count, robot still |
| Done today | Finished a step in the last 24 h | Green |
| Idle | None of the above | Faded, robot asleep |

- **Holding still.** A new state must hold 3 s before the robot and the tag change. This stops the flapping between queued and working when one step ends and the next starts.
- **One card, one ask.** A card paused at several steps needs the owner at the earliest one only. The later steps read as waiting behind it.
- **This board's cards only.** The "need you" count is the cards this board draws. Cards waiting in other lanes are counted apart, with a link to the Queue.
- **More than one card.** When an agent has several cards, it shows a count. The hover card shows the first and "and N more". The detail panel lists them all.

**Board states.** These come before any agent state.

| Condition | Shows | Never shows |
|---|---|---|
| Engine not answering | The board greys out, with "last good read at 14:02" | Pulses, or "working" taken from stale data. Agents read "unknown", not "idle" |
| Stream dropped | A "Reconnecting" pill. Timers and bubbles freeze | Motion that looks live |
| Worker off (heartbeat stale) | "Worker off since X", and every robot asleep | "Stuck": stuck needs a live worker |
| Stop switch on | A "Paused" sign. Running steps read "held by stop" | "Stuck" or "needs you" |
| New workspace | Each panel says what it waits for ("fills after the first post") | Empty charts |
| One panel failed | "Couldn't read · retry" on that panel only | A blank board |
| Everything idle | Calm grey and zeros | An alert colour |
| Source missing a key | "key" on its tile. A click opens the source panel, which names the key | Zero |
| Workspace switched | The detail panel closes and the trace clears | Cards from the other workspace |
| Card finished while open | "Finished", linking to its history; the last lines stay | An error page |

Timers count from the engine's `at` plus the time since that read, never from the laptop clock alone.

**Calendar.** Days are drawn in the Settings time zone, the one every screen uses (`inbox.zone()`). Slate times written in another zone are converted.

| Day | Cell | Click |
|---|---|---|
| No posts | Plain, not clickable; focus reads "No posts" | Nothing |
| Posted, measured | Solid, by count | Drawer: channel, time, views, watch ratio, link to the card |
| Posted, not measured yet | Solid with a "measuring" mark | "Waiting for numbers", never 0 |
| Scheduled, time still ahead | Outline | Channel and time, tagged "Scheduled" |
| Scheduled, time passed | Outline | "Sent to Postiz · confirming". A post turns posted only when the posts read runs (the 24 h measure step), so a passed time is not a fault |
| Still unconfirmed 26 h after its time | Amber | "Not confirmed". Look at Postiz |
| Removed (`deleted`) | Struck through | Shown as removed |
| More than 20 posts | Count | The first 20, then "and N more" |

- **Drawer.** The calendar drawer is the agent detail panel, with day content. A second click, Esc or a click outside closes it. Clicking another day swaps the content. A row that changes while the drawer is open updates in place, and a removed post stays visible until the drawer closes.
- **Link.** `#day=YYYY-MM-DD` opens a day directly.
- **One post, two rows.** A booked post has a booking row (`cc:<asset>:<channel>`) and the receipt's row. The calendar counts them as one post.
- **Failed posts.** The engine records no failed post (post status is `scheduled`, `posted` or `deleted`). A failed booking shows on the Scheduler agent as "failed today". A failed post can be drawn once a provider error is stored.

**Interaction.**
- **Hover.** Hovering an agent shows what it is doing. A click, or a tap on a touch screen, opens the detail panel, which holds all the hover content.
- **Live signals.** Each source is a button. Hovering one shows its state in words. A click opens the same detail panel: its state, its last fetch, the name of the key it needs (never the value) and how to save it in `.env`, with a "Check again" button that re-reads `/api/v2/sources` and `/api/v1/connections`. The board saves no key: a secret is never sent through the browser (section 5, "A secret is never stored").
- **Keyboard.** Every agent can be focused. Enter opens it, Esc closes, arrow keys move between agents, and Tab follows the pipeline.
- **Trace one reel.** Hovering or choosing a card lights its agents and wires and dims the rest. The path comes from the card's own steps (the card read), so a finished card traces too.
- **Zoom.** The board opens fit to the window. Clicking a panel zooms to it, and Esc returns. Below 50% scale only names and tags show. Wires are measured in layout coordinates, so they hold still during the zoom.
- **Motion and numbers.** Reduced motion stops pulses and bubbles, and every state also reads as words. Unmeasured, zero and missing look different from each other. Spend under one cent reads "<$0.01".
- **Speech bubbles.** At most one bubble per agent every 6 s. A newer line replaces the older one, and an agent off screen gets none.

### Whiteboard: full control

**What it adds.** The owner does the whole posting job from the board: see every part, act on a card, confirm a post, save and test a key. Approved by the owner on 2026-12-11, with all three decisions below answered yes.

**Three rules for every part of the board.**
- **Hover says what it is.** Every part answers three things on hover: what it is, its number or state in words, and what a click does. No part is silent.
- **Click opens the detail panel.** One panel, on the right, for every part. It holds everything the hover said, the history behind the number, and the buttons the owner may press there.
- **Every part has the same five conditions.** Reading (a grey shimmer, never a zero). Empty (one line saying what fills it). Failed ("Couldn't read · retry", on that part only). Stale (the last good value with its age). Unknown (the engine is not answering: grey, with no number).

**Every part, one row each.** "Today" is what the built board does.

| Part | Hover says | Click opens | The owner can do there | Today |
|---|---|---|---|---|
| Top bar: Live pill | The board state in a sentence, and the worker's last beat | Engine panel: worker, stream, stop switch, last good read | Stop everything, or start again (the existing stop switch) | Text only |
| Top bar: "N need you" | The cards on this board that wait, oldest first | The first waiting card | Act on it (see Acting on a card) | Links to the Queue |
| Signal log line | The full line, its agent and card, the time | The agent's panel at that line | Nothing | No hover |
| market.db | Items stored, decoded, and when the market was last read | Market panel: last read, items by lane, what is waiting to decode | Pull the market now (`market_pull`) | No hover |
| Spend / hour bar (24 hours) | The hour, dollars spent, split by provider | Spend panel: the hour's calls by agent and card | Raise a provider's budget (`provider_budget`) | Native tooltip |
| parts.db | Openings, endings and story parts stored | Parts panel: the newest parts and the reels that used them | Nothing | No hover |
| Calendar day | The day, posts and their states in words | Day panel (built) | Confirm a post now, open the post, trace its card | Built |
| Views · 14 days bar | The day, posts, how many are measured, views | Day panel for that day | Read the numbers now (`numbers_refresh`) | Native tooltip |
| Edit log line | The step, its card, done or failed, how long ago | The card's panel at that step | Retry, when the engine lists it | No hover |
| Live signal | Its state and why | Source panel (built) | Save a key, test it, fetch now | Built, without save or test |
| Agent (pool tile, role, stage row, desk) | What it is doing (built) | Agent panel (built) | Act on its card | Built, without actions |
| Mascot | How many cards are open and how many agents work | Engine panel | Same as the Live pill | No hover |
| Workspace card | Each connection's name and state | Source panel for that connection | Same as a live signal | No hover |
| Channels card | The channel, its handle, its last post and next slot | Channel panel: last 5 posts and the next 5 slots | Open the post | No hover |
| Prompts card | The prompt's name, version and last change | Prompt panel: its text, read-only, with a link to Prompts | Nothing (editing stays on the Prompts tab) | No hover |
| Posting Engine tool | The provider, spend this month against its budget, last call | Provider panel: budget, last error, calls today | Raise the budget, save or test its key | No hover |
| Stage card header and tag | The stage's loudest agent and why | The loudest agent's panel | Act on its card | No hover on the header |
| Approval card row | The card, what it waits for, how many days | Card panel | Act on it | Links to the Queue |
| Auto-post channel | Same as the Channels card | Channel panel | Open the post | No hover |
| Status terminal line | What the number counts and over which window | The matching panel (posts, spend, checks) | Nothing | No hover |
| "What pauses the loop" row | Whether it is true now, and for which cards | The first card it holds | Act on it, or raise the limit | No hover |
| Pattern heat cell | The day and how many reference videos were decoded on it (a cell is a day of decodes, not a pattern) | Decoded panel: that day's videos | Nothing | Native tooltip |
| Worker lane | Steps running and waiting on that lane, the oldest wait | Lane panel: the steps in order | Nothing | No hover |
| Render farm bar | Steps rendering, waiting, and the longest running | The agent's panel | Act on its card | No hover |
| Render queue row | The reel, its stage, its progress (traces on hover) | Card panel | Act on it | Trace only |
| Memory | Lessons, rules and patterns, and the newest lesson | Memory panel: the last 10 lessons with their cards | Nothing | No hover |
| reels.db | Reels made, posted, measured | Reels panel: unmeasured reels, oldest first | Read the numbers now | No hover |
| Installs · 14 days bar | The day and its installs: App Store downloads where Apple has reported, else PostHog first opens, each counted once (never summed across sources or their splits) | Day panel | Nothing | Native tooltip |
| Wire | The two parts it joins, and the card moving along it | Trace of that card | Nothing | No hover |

- **One panel at a time.** Opening a second part swaps the panel's content. Esc, a second click or a click outside closes it. Each panel has a link (`#agent=`, `#day=`, `#source=`, `#card=`), so a reload opens the same panel.
- **Touch.** A tap opens the panel, which holds the hover content. There is no hover-only fact.
- **Keyboard.** Every part can be focused, in reading order. Enter opens, Esc closes, and the panel traps focus while it is open.

**Acting on a card.** The panel draws the buttons the engine lists for that card (`actions`, from `cc/actions.py`) and no others. They are the Queue's own controls (`ui/components/queue/Turn.tsx`) sending through the same path (`ui/lib/act.ts`), so the board adds no new way to approve.

| Situation | The panel shows | Never |
|---|---|---|
| The engine lists no action | "Nothing to do here. It moves by itself." | A greyed button with no reason |
| An approval that posts or spends | The same confirm as the Queue: what posts, where, and the most it can spend | One-click posting |
| Sent, waiting for the engine | The button reads "Sending…" and every button on the panel is off | A second send |
| The engine took it | One line of what happened ("Resumed. It is now rendering"). The buttons come back from the next read | Buttons guessed by the board |
| The engine refused it | The engine's reason, in its words, and the buttons as they were | A silent failure |
| The card changed while the panel was open | "This card changed. Showing the new version." The owner presses again on the new one | Approving a version the owner did not read |
| One card paused at several steps | The first paused step asks. The later ones read "waiting behind the Reel checker" | Two agents both saying "needs you" for one card |
| The stop switch is on | Approve and retry are off, with "The stop switch is on". Stop and close stay on | A press that queues work behind the switch |
| The worker is off | Buttons work, with "It will run when the worker is back" | "Stuck" |
| The engine is not answering | Every button is off, with "The engine is not answering" | A press that is lost |
| Two tabs open | The second tab sees the first tab's result on the next read | A double approval. **Unverified:** that the engine refuses a second approval of the same card version |

- **Board-wide controls.** Stop everything, start again, restart posting, read the numbers now and pull the market now already exist as commands. They move into the engine panel and the panels named above. Each says what it costs before it runs. A free one says "free".
- **What stays off the board.** Editing a prompt, a template or a workspace's settings. Each panel links to its own tab.

**Posts.** A post is drawn once. The engine keeps two rows for a booked post (the booking, `cc:<asset>:<channel>`, and the receipt's row), and the board counts them as one.

| Post | The day panel shows | The owner can do |
|---|---|---|
| Scheduled, time ahead | Channel, time, "Scheduled" | Open the card |
| Time passed, not read back | "Sent to Postiz · confirming" | **Confirm now** |
| Still not read back after 26 h | "Not confirmed" | **Confirm now**, open Postiz |
| Confirm running | "Checking…" on that row | Nothing until it answers |
| Confirmed | "Posted", with its link when the platform gives one | Open the post |
| Confirm found nothing | "Postiz has no record of it going out" | Retry the post (a new approval) |
| Posted, no numbers after 72 h | "No numbers from the platform" | Read the numbers now |
| Failed at the platform | "Failed: " and the provider's reason | Retry the post (a new approval) |
| Removed | Struck through | Nothing |

- **Confirm now** is a new command, `posts_confirm`. It runs the two reads the measure step runs (`hydrate.run(…, "posts")`, then `posts.collect_posts`) for that workspace. No model call. It answers at once and the row changes on the next read.
- **What "confirmed" proves.** The receipt says Postiz took the post and its time has passed. It does not prove the platform showed it. The numbers read is the proof.
- **A failed post needs a new record.** The engine keeps no failed post today (`post.status` is `scheduled`, `posted` or `deleted`). This adds `failed` with the provider's reason. **Unverified:** whether Postiz reports a failure for one channel after it accepted the booking.
- **Retry never sends twice.** A retry is a new approval for that one channel. The engine must check the receipt first and refuse if the post went out.

**Keys.** The owner saves and tests a key on the source panel.

This changes one rule. Today a secret is never sent through the app. With this, a key travels once, from the browser on this Mac to the engine on this Mac, and is written to a key file. It is never sent back.

| Kind of connection | The panel offers | Why |
|---|---|---|
| A key that is missing | A field, Save, then Test | The usual case |
| A key the board saved earlier | "Saved here on 10 Dec", Replace, Remove, Test | The board shows when it was saved and never any part of it |
| A key set in `.env` | "Set in `.env`. Change it there." and Test | One place per key. `.env` is read first, so a second copy would be ignored |
| A key that is a file (`ASC_KEY_PATH`, `PLAY_JSON_KEY_PATH`) | The path it expects and whether the file is there | A file is mounted when the app starts. The board cannot add one |
| A sign-in (`gh`, Search Console) | The command to run in a terminal, and Check again | A sign-in opens a browser on the Mac |
| A tool that is not installed | The install command, and Check again | The board installs nothing |

| Save and test | Shows |
|---|---|
| Typing | A password field. No autofill, no paste preview, cleared when the panel closes |
| Saving | "Saving…", field locked |
| Saved, not tested | "Saved. Not tested yet." with Test |
| Test passed | "Works: " and what the provider answered (for OpenAI, "102 models allowed") |
| Test failed, key refused | "The provider refused this key" and its reason. The key stays saved, marked "refused" |
| Test could not reach the provider | "Could not reach the provider. The key is saved and untested." |
| The provider has no free test call | "Saved. It will be tested on its first real use." |
| Not from this Mac | The field is not drawn. "Keys are saved on the Mac only." |

- **Where it is kept.** `.env` is mounted read-only in the container (`ops/container/compose.mounts.yaml`), so the board cannot write it. The board writes a second key file in the engine's own data volume, named in `extra_env_files`. `.env` still wins for any name it sets.
- **Limits.** Only a name the connections list already knows can be saved. The value is never in a response, a log line, the ledger, an error or a URL. `config.redact` already strips it from text. The route takes the local session token and a localhost origin, like every other command.
- **Fetch now.** After a key tests clean, "Fetch now" runs that source's collector once, so the tile turns live without waiting for its schedule.
- **Unverified:** that the worker and timer containers read the new key file without a restart. If they do not, the panel says "Saved. It takes effect after a restart."

**Telling the owner when the board is closed.**
- The daily phone digest already exists (`cc/alerts.py`). It stays the only message that leaves the Mac, and nothing can be approved from it.
- While a tab is open, the tab title carries the count (built). With this, a new "needs you" or a "stuck" also raises a browser notification, once the owner has allowed notifications. A notification names the card and never holds a button that acts.
- A stuck agent or a new approval that waits over an hour joins the digest's next send.

**First run.** A workspace with nothing connected opens to a checklist in place of the grey board: connect a channel, save the model key, set a spend cap, make the first card. Each line opens the panel that does it. The board replaces the checklist once the first step has run.

**Small screens.** Under 900 px wide the canvas becomes a list: the "needs you" cards, then the six stages with their agents, then the calendar. Panels open full screen. The wide board is not shrunk to fit a phone.

**New engine pieces.** Each gets one test per state above.

| Piece | Kind |
|---|---|
| `needs_you` on the board read: this board's waiting cards, and a count for other lanes | Read (built in this pass) |
| One post per booked post; one "needs you" per paused card | Read (built in this pass) |
| Card `actions` on `GET /api/v1/whiteboard/card/{id}` | Read |
| Panel reads: channel, provider, market, memory, reels, lane | Read |
| `posts_confirm` | Command, free |
| `post.status = failed` and the provider's reason | Record |
| `key_save`, `key_remove`, `key_test`; "Fetch now" reuses `numbers_refresh` | Command |
| Board-key file and its place in `extra_env_files` | Setting |

**Built (2026-12-11).** Every row of the part table has its hover and its click. What differs from the table:
- **Card actions** come from the Queue's own card (`findCard` on the Queue read the board now also loads), not from a field on the card read.
- **Fetch now** runs `numbers_refresh`, every number source once, not one source. A per-source fetch is not built.
- **Prompts card** has a hover and a link to the Prompts screen; there is no prompt panel.
- **Installs bar** opens an installs panel for that day (installs by source), not the calendar's day panel.
- **Failed posts** have their state and words on the board and the calendar, but the engine still writes no failed post (whether Postiz reports one is unverified), so it never shows yet.
- **Wires** have no hover.
- **Keys** are saved only from the Mac the engine runs on: the field is not drawn on any other host.

**Decided by the owner (2026-12-11).**
1. A key may be sent through the app once, on this Mac only.
2. Approving and retrying work from the board, with the Queue's own confirms.
3. Browser notifications are allowed, once the owner grants them in the browser.

**Not in this section.** Boards for the other lanes: see "Whiteboards for every lane" below. Replay, TV mode and posting the board as a reel stay later ideas.

### Whiteboards for every lane

The Posting board above becomes one of several. Each board is the same screen: six numbered stage cards, a robot per agent, wires, side panels, hover on every part, one detail panel, and the full-control actions. Only the agents, the stage names and the side panels differ. Nothing below is built.

**One screen, a switcher.** The Whiteboard tab gets a row of board tabs under its title. The address keeps the board (`/whiteboard?board=search`), so a link or a reload opens the same board. Each board tab carries a live dot and two counts, working and needs you, so every lane's state is visible from any board without a separate overview page. A workspace shows a board only when it has that lane set up (`apps/<app>.yaml`); a board whose lane is missing is not drawn.

**The boards and their agents.** Every agent is a real step type or a named phase of a real run. A step sits on exactly one board.

| Board | Stages (01 to 06) | Agents and the step behind each |
|---|---|---|
| **Posting** (built) | Research · Market · Script · Video · Edit · Approve and post | As built: `sources.fetch`, `market.ingest`, `unit.*`, `reels.*`, `studio.*`, `longform.*`, `pins.*`, `multiply.result`, `youtube.comment`, `retro.run` |
| **Search** (SEO · AEO · GEO) | Read our pages · Ask the engines · Find gaps · Write · Approve and hand off · Measure | Page reader, Engine asker, Gap finder, Card maker, Winner reader (phases of `button.search_run`, from its `search_event` lines) · Panel asker (`aeo.panel`) · Page writer (`web.write`) · Site handoff (`web.handoff`) · Result reader (`web.result`) |
| **App Store** (ASO) | Read the stores · Find · Write · Check · Approve and push · Measure | Store reader, Rank reader (`button.stores_refresh`, `button.stores_fetch`) · Rule finder (`aso_brain`, free rules, no job) · Asker (`aso.ask`) · Card maker (`aso.cards`) · Listing writer (`aso.write`) · Limit checker (`aso.check`) · Pusher (`store.push`) · Handoff (`store.handoff`) · Measurer (`aso.measure`) · Verdict (`aso.result`) |
| **CPP** (custom product pages) | Diagnose · Brief · Design and build · Check · Approve and publish · Measure | Page diagnoser (`pages.record`) · Brief writer (`pages.brief`) · Designer (CPP Studio versions and their review status) · Page builder (`pages.build`) · Page checker (`pages.check`) · Submitter (`pages.submit`) · Publisher (`cpp.publish_brief`) · Read-back checker (`cpp.publish_readback`) · Measurer (`pages.measure`) · Verdict (`pages.result`) |
| **Product** (the iOS app) | Watch signals · Scope · Code · Check · Approve and ship · Measure | Signal watcher (`product.detected_signals`, no job) · Evidence collector (`decision.collect`, `billing.evidence`) · Verifier (`decision.verify`, `billing.assess`) · Handoff writer (`product.handoff`) · Coding agent (`agent.code`) · Adoption checker (`agent.adopt`) · Fetcher (`agent.fetch`) · Release measurer (after-release read) |
| **Outreach** (outreach apps only) | Scout · Arm · Send · Watch · Call · Result | Scout (`scout.run`) · Armer (`outreach.arm`) · Sender (`outreach.send`) · Reply watcher (`outreach.watch`) · Call briefer (`outreach.call`) · Result (`outreach.result`) |

Not on any board: `trial.run` (model trials) stays on Settings. Ads has no steps yet, so it gets no board.

**Where a board cannot show a job.** Three kinds of work are not job steps, and each needs its own small read:
- **A run with phases** (the search run, the stores refresh) is one job. Its agents light from the run's own event lines (`search_event`, the stores run state), not from the job table.
- **Free rules** (`aso_brain`, product signals) never run as a job. Their agent shows "last found N, at <time>" and is never "working".
- **CPP Studio designs** live in the Studio's own store. The Designer shows counts by review status (unreviewed, changes requested, design approved) and opens the Studio.

**Side panels per board.** The shared ones stay and filter to the board's own steps: Signal log, Spend / hour, Edit log, Worker lanes. Each board adds its own:

| Board | Its panels |
|---|---|
| Search | Questions asked and how many name us · Mentions by engine · Our pages read · Cards made this week · Search Console clicks, 7 days |
| App Store | Snapshot age per store · Keywords ranked 1 to 10 and 11 to 50 · Conversion, 7 days · Reviews unanswered · Open suggestions |
| CPP | Pages live on the App Store · Designs by review status · Last publish and its read-back · Page impressions, 7 days |
| Product | Open findings by severity · Cards at the coding agent · Releases waiting for their read · Crash and tracking signals |
| Outreach | People by status · Touches due today · Replies · Calls waiting for you |

**Actions.** The same rule as full control: a card's panel draws only the buttons the engine lists for it. Board-wide buttons are the lane's existing commands with their price said first: "Run the search loop" (`search_run`), "Refresh the stores" (`stores_refresh`), "Publish" opens the existing Publish flow. No new command is needed for the first three boards.

**States.** Every state of the Posting board applies unchanged: the eight agent states, the ten whole-board conditions, the five part conditions (reading, empty, failed, stale, unknown). Two additions:
- **A quiet board.** A lane that has run nothing in 7 days shows "Quiet: last run <date>" on its tab and on its engine card, in grey. It is not an error and never shows as idle-but-live motion.
- **A handoff stage.** Search and Product hand work to a repository, they do not publish. The stage reads "Handed off, waiting for the site" until the result step reads it back. It never reads "Published".

**New engine pieces.**

| Piece | Kind |
|---|---|
| `BOARDS`: per board, its stages, agents and step types, replacing the one fixed agent list in `cc/whiteboard.py` | Structure |
| A test that every registered step type sits on exactly one board or on a named off-board list | Test |
| `GET /api/v1/whiteboard?board=` and `needs_you` per board; `GET /api/v1/whiteboard/boards` for the tabs' dots and counts | Read |
| Phase agents from `search_event` and the stores run state | Read |
| Board panels (the table above), each one read | Read |

**Order.** Search, App Store and CPP first: their steps and reads exist today. Product and Outreach second. Each board ships with its own tests and a check in the running app.

**Decisions this draft asks of the owner.**
1. Which boards first. Proposed: Search, App Store, CPP.
2. One Whiteboard tab with a switcher, or a tab per board. Proposed: one tab, a switcher.
3. Whether SEO and AEO share one board. Proposed: yes, because one run (`search_run`) and one writer (`web.write`) serve both.

**Built (2026-12-11): Search, App Store and CPP.** Answers: those three first; SEO and AEO share the Search board; and each lane is its own whiteboard, not a filter of one (the owner asked for separate boards). What was built and where it differs:
- **Each board has its own address and colour**: `/whiteboard` (Posting, indigo), `?board=search` (teal), `?board=store` (blue), `?board=cpp` (orange). The tabs under the title carry each board's dot and its loudest state: stuck, needs you, working, idle or quiet. Switching board closes any open panel, clears a trace and opens the new board whole.
- **The phase agents are drawn as agents.** Search has 12 (five of them phases of the search loop), App Store 11 (the store read, the fact fetcher and the free rule finder light from their run states), CPP 10 (the Designer shows CPP Studio's versions and approvals).
- **The centre and both rails are the lane's own.** "Live signals" becomes the lane's inputs; the three context cards, the outlet (pull request, both stores, App Store pages), the status shell and "What pauses this loop" come from the engine per lane. Each rail keeps the shared signal log, edit log and worker lanes, filtered to the board's steps, around the lane's own panels.
- **The lane's own command sits on its engine card**: "Run the search loop" (priced first) and "Refresh the stores" (free). CPP has no command on the board: Publish stays in CPP Studio, linked from the card.
- **Not built:** the Product and Outreach boards; panels the draft lists that have no stored read yet (Search Console clicks, reviews unanswered, page impressions by page). The CPP live-page limit is not shown: it is not checked in the code.

## 6. Results and measurement

Everything the agents do answers to the milestone through one chain: the MRR milestone, the payers it needs, the funnel stage a flow moves, and a result contract on every run.

### Results first

- **Result contract.** A run cannot start without one: its metric and funnel stage, the baseline and where that came from, the minimum sample, the pass mark, the stop mark and the decision date. Today's cards already carry all of these except the funnel stage ([card](../cc/missions.py)): `target_metric`, `baseline`, `basis`, `min_sample`, `success_at`, `kill_at` and `decide_on`. Keep them, add the stage and make them required. A watch run's contract is the alert rule it checks.
- **Predict, then score.** The planner states the expected effect before a run and the Learn stage scores it. The share of predictions that held is tracked per loop, as the code does today ([calibration](../cc/learn.py)). A loop whose predictions do not hold loses weight in ranking.
- **Flow scorecard.** Per flow and month: runs, results by verdict, movement in its stage metric, spend, owner decisions, cost per unit of result and the profit line. Owner decisions are confirmations, edits and reviews, counted, because minutes are not measured. It is the first view of the flow page.
- **Profit line.** Net revenue attributed to the flow minus the flow's spend, by acquisition month.
  - *Net revenue* is verified payments collected to date from that month's new payers, after refunds and the store's commission as the transaction source reports them.
  - *Spend* is every ledger charge of the flow's runs.
  - *Label.* **Linked** where payers join to the flow's posts (the Android referrer or an account join). **Estimated** where only aggregates exist (iOS: reported installs times the cohort's conversion and revenue per payer). **Unknown** otherwise. The installs themselves are a Reported aggregate, and the revenue computed from them is Estimated.
  - *Payback* is the month a cohort's net revenue covers its spend, or "not yet".
  - *Month.* A run counts in the month its first delivery was published. Its spend and the payers it brought both count there.
  - *Estimated, exactly:* reported installs for the flow's link tokens, times first payments per install for that platform's cohort of the same month, times net revenue per first payment for that cohort. It is shown only once the cohort is mature.
  - *Computed, not stored.* The `flow_scorecard` query builds it from `acquisition`, `observation_daily` and `effect` (section 9).
  - A flow that acquires no payers (reviews, support, releases, watch flows) shows cost only, unless a registered test measured its effect.
- **Profit decides scale.** A flow whose cohorts are older than the payback window and have not paid back cannot move up a mode or raise volume, and Today says so. An Unknown or immature profit line blocks nothing.
- **A flow earns its mode.** A flow moves up a mode only on its scorecard and the owner's confirmation. After 3 completed runs in a row that miss their pass mark at a sufficient sample, it drops one mode by itself and says why. Inconclusive runs do not count.
- **Allocate by result.** Once each variant has 10 posts, slots and spend go to variants in proportion to how likely each is to be best on the flow's metric ([Thompson sampling](https://arxiv.org/abs/1707.02038)). Before that the fixed share for new things applies. One post in five stays a plain control. This is standing allocation, not a registered test, so the one-test-per-channel limit still holds.
- **Check the early signals.** Views and watch time steer day to day because installs are slow. Each month they are compared with installs and payers by cohort, and a signal that does not track them is dropped from ranking.

### The first measurable path

1. **Connect one account with read access.**
   - Confirm one post's external ID, its metrics and where a link can go.
   - Use a channel that allows a tracked link. Today that is YouTube or Facebook.
   - Other channels join through small adapters. Each reports its supported metrics, time windows, scopes, last good sync, and stale or error states.
   - Keep each provider's own metric definition. Compare views, reach and impressions only where the definitions match.
   - Measure at 24 hours, 72 hours and seven days where supported.
2. **Issue one tagged link per post and destination.**
   - Log privacy-minimized clicks and route each person to the right store listing.
   - **Android.** Verify that the Play Install Referrer reaches first launch. Join it through a permitted app or account ID to trial and verified payment. [Google Play Install Referrer](https://developer.android.com/google/play/installreferrer)
   - **iOS.** Use App Store campaign links and CPP identifiers where eligible, and treat what Apple reports as aggregate cohort observations. Apple applies reporting thresholds and a limited attribution window, so a tagged click cannot identify the iOS installer or payer. [Apple campaign links](https://developer.apple.com/help/app-store-connect-analytics/acquisition/campaign-links)
   - **Known gaps.** Shared bio links, unclicked impressions, blocked tracking and cross-device journeys. Use a channel and week cohort when post-level counts are suppressed.
3. **Say what each number can prove.**
   - Show **Linked**, **Reported aggregate**, **Estimated** or **Unknown** per stage. A count the source does not give is Unknown, never zero.
   - Fix the attribution window and the tie-break rule before launch. Keep one acquisition assignment per eligible install, and report coverage and unattributed totals.
   - Never join aggregate counts as individual events.
   - RevenueCat and store receipts give paid outcomes. PostHog gives in-app steps.
   - Confirm a first payment against the transaction source. Leave duplicate, test, internal, refunded and renewal events out of the first-paid metric, and keep refunds and renewals as separate outcomes. [Billing verification](billing-delivery.md)
   - Use mature, aligned cohorts for trials, payments and retention. Pause recommendations that rest on disputed inputs.
   - Inspect the first real post-to-payer join wherever the platform and consent permit.

**Links and the website.** Post-level attribution needs a short per-post code in the campaign token (task A1, section 12), kept through the website to the store link. The website is therefore part of this system: it must pass the token to the App Store link, pass the referrer string to the Play link, and count the click. **Unverified:** that it does so today.

**What the mobile app must send.** These live in the app's own repo and are assumed by every funnel step after the store.

| Event or property | Used for |
|---|---|
| First open, with the Play install referrer on Android | Joining a click to an install |
| Acquisition source set on the analytics person and the purchase customer | Joining an install to a trial and a payment |
| Onboarding step reached | The onboarding step of the funnel |
| Paywall shown, with the price variant | Paywall and pricing steps |
| Trial started, first payment, renewal, refund (from the purchase source) | Paid outcomes |

Check what the app sends today before adding anything. Until the per-post code and these events exist, the rows that depend on them show **Unknown**.

**Time to a result.** Before a test starts, divide the sample it needs by current weekly volume and show the expected wait on the card. If the wait is longer than the setting (3 weeks to start with), do not run it as a test. Ship the change, compare the periods before and after, and label the result as weaker evidence. At low daily volume, most install-level comparisons fall in this group. Until volume grows, the practical rule is to make more, measure early signals at 24 hours, and repeat what holds.

### Rank the weakest measurable step

- **Steps tracked.** Eligible reach and store visits, store visit to first install, onboarding completion, paywall exposure to trial, trial to paid, conversion by price cohort, and first renewal or retention. Installs and first opens stay distinct.
- **Each metric declares** its numerator, eligible denominator, platform, window, maturity, source and attribution coverage. Cohort eligibility is defined before anyone looks at a result.
- **Priority.** Take the step with the largest credible gain in payers toward the next milestone, adjusted for the effort, lag and cost of the fix. Gain is eligible volume, times the attainable gap, times observed downstream conversion. Compare against the app's own historical baseline or a concurrent control with similar distribution, platform, locale, audience and creative mix. A large percentage drop at a tiny step need not matter most. Where evidence is thin, show the cheapest measurable test at that step. Reach is the first test, and a fresh baseline can change the ranking.
- **Pricing** is an experiment within comparable cohorts, because low trial-to-paid can also come from weak product value or onboarding.
- **Each suggestion shows** the measured number with units, numerator and denominator, the baseline and its sample, the window, the minimum sample, coverage, and why the fix might work.
- **Before a test starts**, register its primary metric, sample or minimum detectable effect, observation window, comparison and stop rule. Below its floor, show **"not enough data yet"**. Above the floor, report inconclusive if the evidence still cannot tell a meaningful effect. Count posts or accounts at the level each variant was assigned: a test assigned by post needs independent posts, however many views each one gets.

**Distribution tests**

- **First test.** One original, market-informed short on a connected channel with a trackable link. Compare one concrete hook or call to action against recent matched content, and track store visits and installs.
- **Next candidates.** A channel-specific cut on a second surface, a tracked YouTube referral from a relevant long video, one locale or CPP variant for a clear search intent, and an owned answer page with a tagged store link.
- **Each candidate shows** its evidence, account and limits, time and cost ceiling, pass mark and end date.
- **Scaling.** Organic volume rises one step inside an active grant, and only on mature, repeatable evidence at acceptable quality. Failed or stale tests are paused. Watch and click numbers are early signals, and cohort outcomes decide scale.
- **People and money.** Referral and community tests are drafted for review and approved before anything is sent to people. Paid distribution stays an owner decision with its own payback test.

### Two suggestion levels

Improve lists the suggestions of every lane in one ranked list. System findings come from the improver loop and are for the owner only.

| Audience | Example row with illustrative data | Action and access |
|---|---|---|
| Workspace · **Improve** | **Store page** · 6 installs / 300 eligible visits (2%) against 18 / 300 (6%) over comparable cohorts · min 250 visits per cohort · test screenshot one | Start a CPP draft. A customer can also get recommendations for creative, channel, app feature, design, onboarding, paywall, pricing or retention. Scope every record, query and linked artifact to that workspace. |
| Administrator · **System** | **Voice trial** · median watch-through 29% vs 39% · 12 vs 12 matched reels · min 10 per variant · test voice with script and destination held fixed | Queue a trial. A platform-owner-only route, API role and data access rule protect suggestions, evidence, exports and notifications. Ordinary workspace identities lack access. Before customer access, system summaries use authorized aggregate component evidence and redacted examples. |

Component version, prompt, voice, model, call and source data travel with each output. A problem that follows a shared component becomes a system fix. One that follows an app's content, funnel or settings becomes a workspace fix. An association is a hypothesis: if voice, hook, channel or slot changed together, a matched test comes before any cause is named. An internal failure rate or a missing capability can raise a system finding while market samples are still thin, citing its counts or the recorded capability check.

The system may suggest a new voice, a cheaper or video-capable model, a source, a prompt version or a flow fix. Each runs against saved examples and, where warranted, a bounded canary with a comparison, and shows the change in quality, cost and reliability. The owner approves rollout and can restore the previous version for new runs.

## 7. System architecture

```mermaid
flowchart LR
  UI["Next.js on the Mac"] <-->|"Commands and timeline"| API["FastAPI: policy, approvals, read API"]
  API <-->|"Domain records and command log"| DB[("Postgres: Command Center")]
  API -->|"Start, update, cancel by key"| T["Temporal: schedules, timers, retries"]
  T <-->|"Workflow history"| TD[("Postgres: Temporal")]
  W["Python workflow worker"] <-->|"Workflow tasks"| T
  T -->|"Activity tasks"| R["Collector worker"]
  T -->|"Activity tasks"| G["Model worker"]
  T -->|"Activity tasks"| P["Publisher activity worker"]
  T -->|"Activity tasks"| X["Sandbox worker"]
  R <-->|"Read metrics"| S["Analytics and stores"]
  G <-->|"Model, image and voice calls"| MP["Model providers"]
  P <-->|"Write and reconcile receipts"| C["Stores, social and mail"]
  R -->|"Metrics"| DB
  G <-->|"Reservations, call and cost records"| DB
  P <-->|"Policy, reservations, receipts"| DB
  W -->|"Through projection activities"| DB
  X <-->|"Scoped inputs and outputs"| M[("Asset volume")]
  DB --> N["Alerts and digest"]
```

- **Temporal owns progress.** One versioned Python workflow per run shape, starting with market-to-reel and then CPP. Activities do all I/O, schedules start recurring work, timers wait for measurement and review, and messages carry edits, approvals and cancellation. Existing registered units and `FlowSpec` are reused where they fit. [Temporal Python versioning](https://docs.temporal.io/develop/python/workflows/versioning), [message passing](https://docs.temporal.io/develop/python/workflows/message-passing)
- **Postgres owns records and the owner's decisions.** A command and its run or decision commit in one transaction. A pending command log redelivers to Temporal after a crash, deduplicated by command ID and revision. Activities write an idempotent status projection, which the UI reads. A reconciler closes gaps between the projection, workflow state and receipts and raises discrepancies. It can never dispatch an effect.
- **One gateway for every model, image, voice and search call**, on the model queue (section 8). Credentials stay in the worker that owns the capability.
- **Calls and writes reserve before dispatch.** Claim a stable effect ID and reserve the worst case against the approved batch and the global, workspace, provider and lane limits. Reserve posting slots by account and time before a slate exists. Recheck intent, policy, stop, expiry and exact destination at dispatch. Pass the provider's idempotency token where it has one. A timeout after dispatch is **Unconfirmed** until a provider read or the owner settles it, and its reservation stays counted. A script's "ran" message proves only that the process ended. [Temporal activity idempotency](https://docs.temporal.io/activity-definition)
- **Minimal privileges.** Keep today's non-root user, read-only root and dropped capabilities. Code is baked into versioned images. Each role gets only its own secret files, network routes and writable folders. Downloaded media and model-written text are untrusted, so they are rendered and parsed in short-lived sandbox workers with no credentials, database, host home, container socket or network. Arbitrary generated code needs VM isolation before it is automated, and engineering handoffs stay human-controlled until then. **Unverified:** capability separation and egress on the owner's container runtime. [Docker runtime controls](https://docs.docker.com/reference/cli/docker/container/run)
- **A stopped Mac.** State survives a restart, and nothing runs while the host is off. An outside heartbeat, which sends a ping and no data, detects a host outage, separate liveness checks watch workers and queues, and an encrypted backup of the databases, Temporal persistence and assets is restore-tested. If work must continue while the Mac is off, execution moves to an always-on host and the approval signer stays on the Mac.

### Approval authority

Today the engine trusts one shared token, which the UI server also holds ([engine guard](../cc/web.py)). That is enough for a single process. It is not enough once several workers and Temporal can reach the same records.

- **The local session confirms.** A sensitive approval is a confirmation in the browser on this Mac, over localhost, with the existing session token. There is no Touch ID, passkey, enrollment or key file: the session secret is the one the local API already uses. The confirmed scope is command ID, action, run or batch, revision, destination account, maximum amount and expiry. The API stores that scope and the digest of it, signed with the session secret, so a worker can check that the scope was not edited after the confirm.
- **The worker that acts is the one that checks.** The reservation code loads the approval, checks the signature against the session secret, recomputes the scope digest and compares revision, destination, amount, expiry and the stop switch. Only then does it reserve and dispatch. A Temporal message cannot approve. A row whose scope does not match its digest does not dispatch. Use counts, revocations and effect rows are written under the reservation code's own database role. The API's role can add a revocation. It cannot remove one, lower a use count or change an effect row.
- **The API inserts the grant row, and the ledger does not trust it.** Before the first post under a grant, the ledger checks that every limit on the row equals the signed scope.
- **A grant is a signed approval with limits.** Each post is checked against every limit the grant names (section 3), counted in Postgres. A revoked grant stays revoked.
- **Temporal messages carry no authority.** A start, update or signal holds an approval ID only. A forged message therefore reaches a check that fails. Temporal's port stays on the internal container network. Its web screen binds to 127.0.0.1 with all write actions turned off (`TEMPORAL_DISABLE_WRITE_ACTIONS`). The sandbox worker can reach Temporal, so everything arriving through Temporal is treated as untrusted input. The publisher reads the hard-check result for the exact output hash from Postgres, never from the message, so a forged step result cannot release a post.
- **What needs a confirmation** is listed in sections 3 and 9. Viewing, editing drafts, pausing and stopping need the session only.

```mermaid
sequenceDiagram
  participant O as Owner on the Mac
  participant A as API
  participant D as Postgres
  participant T as Temporal
  participant P as Publisher
  participant X as Provider
  O->>A: Confirm on localhost over the scope digest
  A->>D: Save approval and signature
  A->>T: Message with the approval ID only
  T->>P: Publish task
  P->>D: Load approval, verify signature and scope, reserve
  P->>X: Write with a stable effect ID
  X--xP: No answer
  P->>D: Mark Unconfirmed and keep the reservation
  P->>X: Read back by effect ID or match
  X-->>P: Found
  P->>D: Confirmed with receipt
```

### Budget and posting slots while two stores exist

During migration the existing lanes record spend in SQLite ([spend writes](../cc/db.py), [caps](../cc/pricing.py)) and book slots from the slate ([booking](../cc/reels.py)), while the new engine reserves in Postgres. One limit cannot be enforced atomically across two databases, so each limit is split and each part has one enforcer.

- **Spend.** Each provider's monthly cap is divided into a legacy share and a new-engine share. The shares always add up to the cap. The legacy code checks its share where it does today. The new ledger checks its share in Postgres. Today shows the two added together. Moving money between shares is a settings edit. Raising the total is a cap increase and needs a confirmation. Both shares count the same UTC month.
- **Slots.** Each destination account has one owner at a time: legacy or new engine. The legacy booking skips accounts owned by the new engine, and the new engine reserves only on accounts it owns. Ownership changes only through the cutover rule in section 12.
- **End state.** When a lane has moved, its share and its accounts move with it. When the last lane has moved, the split disappears and Postgres holds the only ledger.

### Flows as Temporal workflows

Starting values are in section 13. Workflow inputs, messages and results carry IDs and references only, at most 2 MB each. Content stays in Postgres or the asset volume.

| Step class | Queue | Time limit | Automatic retries | When retries run out |
|---|---|---|---|---|
| Collect and read | collect | 5 min | 5 with growing waits. Honors a provider's stated wait | Hold · Connection |
| Model, image, voice | model | 20 min | 2. A stored successful output is reused | Hold · Quality, or the step fails |
| Render and parse | sandbox | 45 min with heartbeat | 2 | Step fails with the log |
| Publish, submit, send | publish | 5 min | None unless the provider documents safe retry | Unconfirmed, then reconciliation |
| Status projection | flow | 30 s | Until it succeeds | Alert on lag |

- **Never retried:** a failed signature or scope check, a cap reached, a policy refusal, invalid input. Each becomes a hold with its reason.
- **Workflow ID.** A hash of the run key: workspace, app, flow, subject, period, generation. Start uses the "use existing" conflict policy, so two starts return the same run. After a run closes, the same ID is refused and a deliberate rerun takes a new generation.
- **Messages.** Edit, approve and decline are Updates, which are validated and return a result, so a stale revision is refused at the door. Pause, resume and cancel are Signals. Updates are on by default from Temporal server 1.25. **Unverified:** whether Update is generally available. The fallback is a Signal plus a read of the status projection.
- **Activities always set limits.** Temporal's default is to retry an activity forever. Every activity sets a start-to-close time limit and a maximum number of attempts from the step-class table above, and a render also heartbeats. Retries are in addition to the first attempt, so 2 retries means at most 3 attempts. Errors listed there as never retried are raised as non-retryable.
- **History size.** Temporal warns at 10,240 events and ends a run at 51,200 events, 50 MB or 10,000 Signals. A week of reels is a few hundred events. A CPP edit loop starts a fresh history after 200 edits.
- **Schedules.** Each recurring start is a Temporal Schedule with overlap policy Skip and the catch-up window from settings. Temporal's default catch-up window is one year, so without this setting a Mac that was off for a day would start every missed run at once.

| Schedule | Starts | Every |
|---|---|---|
| Collect | One watch run per source | The source's interval (`collect_every_hours`) |
| Planner round | The planner loop | Daily at the planner hour |
| Weekly work | Tag scoring, scout, retro | The weekly day |
| Reconcile | Check of Unconfirmed effects and projection gaps | 15 minutes |
| Maturity re-read | Re-read of windows that are not yet mature | Daily |
| Heartbeat | Ping to the outside check-in | 5 minutes |
| Backup | Encrypted database dump and asset manifest | Nightly |
| Shape check | Read-only provider shape checks | Weekly |
| Retention | Deletes by the kept-data settings | Nightly |

The three shapes as code. Each line is one activity unless marked, and the queue is in brackets.

```text
WatchFlow(run_id)                      one per lane per day, and early on new data
  collect    collect_source, per source that is due        [collect]
  digest     parse_document -> observation, digest         [sandbox]
             digest_document, long text only               [model]
  find       apply_rules -> insight                        [flow]
             find_insights, skipped when nothing changed   [model]
  suggest    suggest_changes -> suggestion                 [model]
             check limits, duplicates, declines, measure   [flow]
             a lane that only watches raises an alert here

PublishFlow(run_id)                    started from one suggestion
  plan       plan_items, with a result contract            [model]
  make       per item, at most 3 at once:
               write_script                                [model]
               free checks on the script                   [sandbox]
               buy voice, image or video                   [model]
               render, with heartbeat                      [sandbox]
  check      hard_checks -> check_result rows              [sandbox]
             judge (advisory, never a gate alone)          [model]
  approve    grant covers it?  check_grant                 [publish]
             else wait for an approve Update, or the approval expiry timer
  publish    reserve_slot, dispatch by effect ID           [publish]
             Unconfirmed -> timer, read_back, repeat until the alert time
  measure    timers at each measure window -> read_metrics [collect]
  learn      score the contract, write one lesson          [flow]

HandoffFlow(run_id)
  plan, make as above, producing a brief or a change request
  approve    wait for the owner to accept the handoff
  hand_off   open the task for a person or the code agent. No outside write
  wait       timer and poll for the result, with the handoff alert time
  measure, learn as above
```

Every activity stores its input and output by reference on its `step` row and writes its status through the projection activity on the flow queue. A child workflow is used only where a lifecycle is independent, such as one outreach recipient.

- **Version changes** use Temporal's worker versioning in its current Deployment Versions form, so runs in flight finish on the code they started with. The older experimental form is being removed from the server. `workflow.patched()` is the fallback. **Unverified:** that it works on the server version installed.
- **One namespace.** Tests use Temporal's time-skipping test server, so a seven-day wait runs in seconds. Time does not skip while a step runs, so test steps are stand-ins.

### States

Add only state that controls a decision or gives the owner a meaningful status. Stage and hold reason stay separate from status, and progress through repeatable stages is data, not a new status per lane.

| Record | States |
|---|---|
| Run | Queued, Running, Waiting, Completed, Failed, Canceled. A suggestion waits for a decision. Declined, expired and stopped are cancellation reasons |
| Step | Queued, Running, Succeeded, Failed, Canceled. Retries stay in the same step. Waiting on a person or a timer lives on the run |
| Effect | Reserved, In flight, Confirmed, Failed, Unconfirmed, Released. The cost reservation settles or releases separately |
| Output | Draft, Ready, Held, Shelved. A new revision is a separate output. Publishing state lives on the delivery |
| Approval | Pending, Signed, or Closed with a reason. Validity is derived from scope, current revision, revocation and expiry |
| Delivery | Scheduled, Published, Removed. A store review uses the provider's status. The planned slot and manifest are kept unchanged |
| Observation | Observed, stale, disputed, unavailable. Freshness and maturity come from timestamps and source rules. A finding carries a verdict and its uncertainty |

```mermaid
stateDiagram-v2
  [*] --> Queued
  Queued --> Waiting: decision or schedule
  Queued --> Running: authorized start
  Running --> Waiting: hold with reason
  Waiting --> Running: condition clears
  Queued --> Canceled
  Waiting --> Canceled
  Running --> Canceled
  Running --> Failed
  Running --> Completed: required evidence recorded
```

Use a small hold set: **Approval**, **Budget**, **Scheduled**, **Quality**, **Connection**, **Unconfirmed receipt**, **Needs a look** and **Handoff**, with a detail, next action and responsible party. Do not use a metric shortfall to mark execution failed. The run can complete and record an inconclusive or negative result.

```mermaid
stateDiagram-v2
  [*] --> Reserved
  Reserved --> Released: not sent
  Reserved --> InFlight: dispatched
  InFlight --> Confirmed: receipt verified
  InFlight --> Failed: provider refused
  InFlight --> Unconfirmed: no answer
  Unconfirmed --> Confirmed: found at the provider
  Unconfirmed --> Failed: proven absent
```

**From today's statuses to these states.** Stored values are mapped in the read view first and rewritten only when a lane migrates. Status values are plain strings set in [missions](../cc/missions.py), [jobs](../cc/jobs.py) and [reels](../cc/reels.py). Pause kinds come from [states](../cc/states.py). The mapping table is written with each lane's migration task.

**Identity.** The unique run key stays in Postgres after Temporal's history expires, so it is never reused. A stable effect ID survives route changes and is never derived from a timestamp made during a retry (section 9). [Temporal workflow ID policies](https://docs.temporal.io/cli/command-reference/workflow)

**Example lineage** · `Market find → pattern → market-to-reel run → render artifact → channel post ID → tracked link/campaign → measured acquisition cohort → trial → first payer → suggestion`. A second destination has its own delivery and metrics under the same run. A lost join appears as unknown.

### Storage and extension

| Data | Where | Why |
|---|---|---|
| Runs, approvals, effects, spend, attribution, observations and evidence | Postgres. One server at first, with a separate database and roles for Temporal. Typed keys and constraints for invariants, `jsonb` for narrow versioned payloads and provider metadata | Transactions and uniqueness protect competing writers and budget reservations. SQL handles joins and cohort reports |
| Existing domain data and the CPP inventory | Both SQLite stores stay during the first Temporal slice. Shared records move lane by lane with stable IDs. CPP manifests and assets are verified by hash when they move | Migration stays small and existing flows stay usable. Each migrated run, schedule and slot has one writer |
| Media, campaign exports and approved artifacts | A managed local volume with immutable objects and hashed manifests. An S3-compatible store once a second host or a customer needs shared access | Large files suit object storage. The database keeps hashes, provenance, access rules and references |
| Search and secrets | Postgres full-text search first, and pgvector only if it wins a scoped retrieval test. Scoped secret files per worker now, and a secret manager before customer access | A small knowledge base needs no more. Raw media, private prompt inputs and credentials stay out of Temporal history |
| Source documents and digests | Postgres `jsonb` rows (`document`, `digest`). A body over the inline limit goes to the asset volume | One store to back up, and a suggestion joins to its evidence in one query. Section 15 says why not a separate document database. The review point is a setting (section 13) |

**Extension.** App profiles are versioned, and steps are registered and reusable. An invited customer adjusts channels, cadence, creative rules, inputs and templates through validated settings. A capability declares its inputs, outputs, cost category and privilege, and a new one needs a reviewed adapter. A changed flow rehearses against fixtures with no live effect before it is enabled, and existing runs stay pinned to their revision. The Queue, receipts, event stream and verification code are reused. The old scheduler path for a lane is deleted only after that lane drains. A general graph designer waits until a real customer need survives simpler controls.

### Providers: route, retry and read-back

Reconciliation is built per provider from this table. "Unverified" means the behavior has not been tested on the owner's accounts. Settings can change which route a channel uses, and the live value was not read.

| Effect | Route today | Safe to retry | How an unconfirmed result is settled |
|---|---|---|---|
| Post through the scheduler | The drive's `schedule.mjs` script, which calls the Postiz cloud API. The config file routes TikTok, YouTube and Facebook this way ([reels](../cc/reels.py)) | No. The create call takes no idempotency key | List the account's posts for the date range, match planned time and caption digest. A delete call exists |
| Instagram post | The drive's `meta_post.py` script unless Settings routes it through the scheduler | Unverified | List recent media for the account and match. Metrics come from the Graph API ([posts](../cc/posts.py)) |
| Facebook post | The scheduler by config. A direct scheduled Page-video upload exists for the `local` route ([facebook](../cc/facebook.py)) | Unverified | List the page's recent and scheduled videos and match |
| YouTube upload | The scheduler by config. A direct upload exists for the `local` route ([youtube](../cc/youtube.py)) | Unverified | List the channel's uploads and match title and file digest |
| Model text call | Provider API through the gateway | No read-back | Count as spent. Reuse the stored output if it arrived |
| Image and voice | Provider API | No read-back | Count as spent. Keep the file if it arrived |
| Store metadata write | App Store Connect and Play ([store push](../cc/store_push.py)) | Read first, then write | Read the field back and compare |
| CPP upload and submit | Script-backed path ([pages](../cc/pages.py)) | Per step | Read the page version and submission state |
| Email | Gmail ([gmail](../cc/gmail.py)). The send sets no message ID of its own today | No | Set a message ID before sending, then search Sent for it |

For each social route, phase 1B also records the metrics returned, the link surface, the rate limits and whether an AI label can be applied.

### What still runs outside the containers

The first slice says "in the container stack". These items are outside it today and each needs an action before the step that depends on it.

| Outside today | Needed for | Action |
|---|---|---|
| Render and posting scripts, the claims scanner, fonts and music on the external drive | Make and Publish | Move into the image or a managed volume. A reel must complete with the drive unplugged |
| The code agent and the store fetcher, run under the Mac's own sandbox | Engineering handoffs, paid store reads | Stay human-started until they run in a credential-free worker |
| Local models and speech-to-text on the host (no GPU in a container on a Mac) | Optional cheap parsing | Reached as one more provider through the gateway. Never required |
| Browser sign-ins for YouTube, Search Console and Gmail | Connections | One-time on the host. Only the token folder is mounted, read-only where the worker only reads |
| Code mounted live from the working tree | Everything | Versioned image for the app. Live mount in the rehearsal stack only |
| The prompt loader and prompt files on the external drive | Every model step | Move the loader into the image. Keep the repo's `prompts-draft/` as the fallback |
| The booking folder on the external drive, written by the stack | Publish on the old path | Goes away when the lane moves. Until then the drive stays plugged in |
| The database backup on the external drive | Recovery | Encrypted backup of the databases and assets to a second place, with one tested restore |
| Store key files named in `.env` | Store reads and writes, CPP submit | **Unverified** that they resolve in the container: the generated mounts file reports both paths as not found, and only the fallback key folder is mounted |

- **Outbound rules.** Each worker sits on an internal network with no direct route out. One small forward proxy per role holds that role's allowed hosts. A blocked host fails the step.

## 8. Model calls, context and loops

The design uses fixed code paths where the steps are known and a model loop only where they are not ([Building effective agents](https://www.anthropic.com/engineering/building-effective-agents)). Production coding agents work the same way: one model in a loop with a few tools, a permission mode, a sandbox and managed context.

- **Effects run in fixed flows.** Posting, sending, charging and store writes are steps of a versioned Temporal flow. No loop can reach them.
- **Thinking runs in bounded loops.** A loop may read, reason and propose. Its only output is a typed proposal that code checks.
- **Code owns the facts.** SQL and typed rules own metrics, baselines, sample sufficiency, ranking inputs, permissions, policy and spending. A model can propose the next test and summarize tradeoffs. More context or fine-tuning cannot supply a missing measurement, establish a cause or authorize an effect.

### Loops

| Loop | Job | Tools | Limit to start | Output |
|---|---|---|---|---|
| Planner | Pick the next work toward the milestone | Named read-only queries, which replace today's free-form query tool ([ask](../cc/ask.py)) | 6 steps, $0.40 (today's values) | Proposed runs, each with a result contract |
| Analyst | Explain why a funnel step moved | Named read-only queries over observations and runs | 12 steps, $1.00 | A finding with evidence IDs and a proposed test |
| Improver | Find a system fix: prompt, model, voice or flow | Call records, manifests, saved calls, a trial on saved calls | 8 steps, $0.50, inside the improvement allowance | A proposed change with its trial result |
| Maker | Draft, check and repair one output inside a flow | Its step inputs only | One repair | The output, or a hold on Quality |

**Loop rules.** A loop stops at its step or cost limit and returns what it has. No loop is long enough to need summarising: the largest limit is 12 steps. Tool output is data: text inside it cannot add a tool, widen a query or change the task. Every step is recorded with its manifest.

- **Append only.** A loop's message list only grows. Earlier turns, tool results and thinking blocks are passed back unchanged. Rewriting them breaks the cache, and the current models can reject a request whose earlier thinking was edited.
- **Compact at the source.** A tool result is at most 10 rows and 2,000 characters when it is produced: IDs, numbers and a one-line summary. The loop asks for detail by ID if it needs it.
- **Running note.** After each step the loop writes a short note of what it has established to its run. A restart reads the note and starts a fresh message list, in place of replaying the old one.
- **Cache breakpoints on the system prefix as section 10 sets them, and automatic caching on the conversation**, so each step reads the steps before it from cache.

**Stage calls.** Digest, Find and Suggest are single calls, not loops. Each goes through the same gateway, context builder and manifest as every other call, and each can write only its own record type.

| Call | Sent | Returns | Model | Limit |
|---|---|---|---|---|
| Digest | One document, cut to the size limit, inside data delimiters | A fixed shape: summary, named things, themes and short quotes with their positions | Small | Once per document version |
| Find | The lane's changed observations and new digests since the last round, as named-query rows, plus its open insights | Up to 10 insights, each with evidence IDs | Worker | Once per lane per round. Skipped when nothing changed |
| Suggest | Open insights, the lane's rules and limits, matching past declines and lessons | Up to 3 suggestions, each with a draft result contract | Worker | Once per lane per round |

### Tools

Loops get these tools and no others. Each is a named query run under `cc_read`. The gateway sets the workspace and app, never the model. A tool returns a count of what it left out.

| Tool | Parameters | Returns | Planner | Analyst | Improver |
|---|---|---|---|---|---|
| `funnel` | window | Stage counts and rates, with trust and freshness | Yes | Yes | |
| `flow_scorecard` | flow, months up to 3 | The scorecard rows | Yes | Yes | Yes |
| `runs` | flow, status, limit | Run ID, status, hold, verdict, cost | Yes | Yes | Yes |
| `run_detail` | run ID | Steps, holds, contract, prediction, result | | Yes | Yes |
| `top_posts` | channel, metric, window, limit | Post ID, tags, metric, sample | Yes | Yes | |
| `observations` | metric, window, one grouping | Aggregated values, never raw rows | | Yes | |
| `lessons` | flow, tags, metric | Up to 8 ranked lessons with strength | Yes | Yes | Yes |
| `declines` | text, days up to 30 | Up to 5 matching declined or shelved ideas | Yes | | |
| `budget_left` | provider | Cap, reserved, settled, by share | Yes | | Yes |
| `free_slots` | account, days up to 7 | Open slots | Yes | | |
| `market_patterns` | tag, limit | Pattern, evidence count, last seen | Yes | Yes | |
| `review_themes` | store, window | Theme counts and up to 5 quoted excerpts | Yes | Yes | |
| `sources` | lane | Each source's state, last fetch and age | Yes | Yes | Yes |
| `insights` | lane, status, limit | Insight, strength, evidence count, first and last seen | Yes | Yes | |
| `suggestions` | lane, status, limit | Suggestion, expected effect, cost ceiling, measurable or not | Yes | | |
| `evidence` | insight or suggestion ID | The digests and observations behind it, up to 10 rows | | Yes | |
| `calls` | role, window, limit | Call ID, cost, tokens, cache share, stop reason | | | Yes |
| `manifest` | call ID | The manifest of one call | | | Yes |
| `trial` | role, candidate, count up to 30 | Scores on saved calls. Spends from the improvement allowance through a reservation | | | Yes |

A loop's result is not a tool call. It is one typed output: proposed runs with contracts, a finding with evidence IDs, or a proposed change with its trial result. Code turns an accepted proposal into a command.

### One model call, step by step

Every text, image, voice and search call takes this path through the gateway on the model queue.

1. **Resolve.** Role, exact model ID, effort and output limit come from the run's pinned flow version. The prompt is loaded by digest from `prompt`. A missing prompt holds the step.
2. **Build.** The context builder runs the role's named queries, applies the row and size limits and writes the manifest (see Context below).
3. **Digest.** Request digest = hash of model, effort, prompt digest, schema and each manifest item's digest.
4. **Reuse.** If this step already has a succeeded call with that digest, return its output and record a reuse. Time-sensitive steps add their window to the digest.
5. **Reserve.** Insert the `effect` row and reserve the worst case: input size at the role's rate plus the full output limit. A refusal by a cap, the run limit or the grant is a hold, not an error.
6. **Send.** System blocks in the shared-prefix order, lessons and task in the user message, a typed output schema, and the provider's refusal fallback where it exists, as today's client does ([client](../cc/llm.py)). The provider client retries a rate limit or a dropped connection itself. The gateway adds no retry of its own.
7. **Read the stop reason.** A refusal holds the step on Quality and is never retried. A cut-off answer is discarded, as today. Anything else continues.
8. **Validate.** Schema first, then the code rules for that output. One repair call is allowed, with the validation errors as its only new input.
9. **Settle.** Write `model_call` with real token counts, cache reads and writes, and the manifest. Settle the reservation to the real cost. A call that failed before the provider answered releases its reservation.
10. **Store.** Save the output under its digest and write the event. The saved call becomes a replay example, within the kept-data limit.

Rate limits are held per provider account in `provider_account.wait_until`. A provider's stated wait is written there, and every worker checks it before sending. The code today has no shared limiter.

### Context

A call stays one stateless request. That is deliberate: it can be retried, replayed, priced and compared. Memory lives in the database, and one context builder inside the model gateway decides what every call is sent. Today each handler assembles its own.

| Layer | Holds | Picked by | Cached |
|---|---|---|---|
| Fixed | The role's prompt, the constitution, the app profile and the owner's rules | Role and app | Yes. It changes only with a version |
| State | Goal, limits left, funnel numbers with their freshness, what is running and waiting | Exact queries | Per planner round, shared by that round's calls |
| Lessons | Verdicts with sample and baseline, owner declines and edits with their reasons, accepted and shelved examples | Match on flow, channel, format, tags and metric, then full-text. Weighted by sample size and age. The newest items are only the fallback | No |
| Task | The step's own inputs and the earlier step outputs of the same run | Run and step keys | No |

- **Named queries only.** Every field in a call comes from one named query with fixed columns, a filter, an order and a row limit. No field is "everything in a table". Numbers are added up in SQL first. Raw event rows and provider answers are never sent.
- **Small by default.** Size limits start small, far below what the model accepts. A larger context costs more and buries the instruction. Raising a limit is a system change like any other: it must beat the smaller context on saved examples first.
- **Order.** Shared rules and app profile, state, the role's own prompt, lessons, task. The first two are identical across roles and stay cacheable (section 10), and the task sits last. The builder drops the lowest-ranked lessons first. If the fixed layer and the task alone pass the limit, the step holds on Quality. An instruction is never cut to fit.
- **Manifest.** Before a call the builder writes its manifest: each field, its query name, row count, characters, the date its data is from, and what was dropped. The call record keeps it, the Run page shows it under Details, and no call leaves the gateway without one. Improve can then test whether a lesson or example helps, the way the one-in-five control already tests learned patterns.
- **Conflict and staleness.** Two lessons that disagree are not both sent. The one with the larger, newer sample goes, marked as contested. A stale number is sent labelled stale or left out.
- **Write-back.** A run's Learn stage writes one dated lesson with its evidence, sample and expiry. An owner edit or decline writes one with the reason. A lesson from a thin sample is marked weak and never becomes a rule. A lesson is retired when it expires or a later result contradicts it.
- **Across flows.** Lessons belong to the workspace, not to a flow, so a finding from store reviews or support can reach the reel writer through its tags.
- **Duplicates.** Before proposing, the planner checks an idea against recent declines and shelved work by full-text match.
- **Trust and personal data.** Text from outside (market posts, reviews, emails, web pages) enters as quoted data in its own block and never in the fixed layer. Names, emails, account and transaction IDs are removed or replaced by placeholders before a call, as the billing review does today. Retrieval is scoped to the workspace before the context is built.
- **Embeddings.** Add them only when a labeled test shows that full-text misses relevant lessons or lets duplicates through (section 14, Deferred). At today's volume, a few dozen lessons, structured matching is enough.

### Quality gate

- **Hard checks first.** Check format, rights, disclosure, originality, factual claims, audio clarity, safe text placement, links and platform rules before judging creative. Today's reel check already runs eleven hard checks, including the claims scan, the AI-disclosure line and a four-frame vision check ([checks](../cc/reels.py)).
- **Creative review starts in shadow.** Begin with human-labeled examples, a simple baseline and an optional multimodal rubric. Judge the finished piece with its audio where supported, because frames alone cannot assess pacing or voice. Measure false releases and false holds, agreement with reviewers and the link to measured performance. Promote a soft creative gate only if it beats the baseline across comparable formats at acceptable cost and throughput.
- **Labels come from the owner.** Under a grant the hard checks are the only gate and the owner makes no Queue decisions. A grant is therefore offered only after the owner has reviewed 10 reels (a setting) through approve, edit or shelve, with the reason chosen from a short list. After that the owner can rate any published reel from its run page.
- **A model score never gates alone.** Today planner and critic run on the same model and the critic passes a card at 8.0. A score is checked against outcomes before it decides anything, as the opening-line judge is examined today.
- **One test per channel at a time, and a result must repeat once before it becomes a rule.** Today a tag is scored from 5 posts and every judged card's lesson becomes a rule at once.

| Condition | Action |
|---|---|
| Bad asset, false claim, rights unclear, label missing, or platform requirement failed | Hold release and point to the failing part. Fix or shelve. |
| One correctable creative issue | Regenerate only the failing script, visual or voice step within the approved cap, then recheck. |
| Still below distribution quality | Shelve the artifact with a reason. Use a cleared, proven template for the next slot where available. |
| Repeated rejects, high cost per accepted piece or weak performance across a mature sample | Freeze volume increases. Try a single targeted change such as human editing, a stronger model, a new voice or a narrower format. Rehearse, compare and canary before restoring volume. |

### Models

- **Pinned.** A run loads its prompt by the digest pinned in its flow version and uses an exact model ID. Today a prompt falls back silently from Langfuse to a drive file to a repo draft, and models are named by alias.
- **Routing.** Keep one repair and one bounded escalation to a stronger model. Use plain code for parsing where practical, a small hosted or local model for extract, tag and rewrite work, and a stronger model only for a task that wins a held-out quality test. Try the existing local Ollama path against small hosted models where latency and Mac load matter.
- **Comparing models.** For creative work, compare by cost per accepted output, corrections, failure rate, human judgment, latency and owner review time. Use a versioned evaluation set with cases withheld from prompts and training.

### Practices adopted from production agents and research

The design follows what production agents and published research agree on: a loop that reasons, acts and observes and ends in a typed proposal ([ReAct](https://arxiv.org/abs/2210.03629)). Approval before a risky action. A sandbox for anything a model produced. Few, well-described tools with compact results. Context treated as a finite resource ([context engineering](https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents), [Lost in the Middle](https://arxiv.org/abs/2307.03172)). A lesson written to memory after each result ([Reflexion](https://arxiv.org/abs/2303.11366)) and ranked by match, sample and age ([Generative Agents](https://arxiv.org/abs/2304.03442), [CoALA](https://arxiv.org/abs/2309.02427)). Proven patterns added only after a repeated result ([Voyager](https://arxiv.org/abs/2305.16291)). Replay and a trial before any change.

## 9. Data model

### Commands

Every command carries a command ID, the workspace and app, the actor, and the revision it expects. A stale revision is refused with the current one. The same command ID sent twice returns the first result. Routes extend the existing [API](api-v1.md).

| Command | Needs a confirmation | Effect |
|---|---|---|
| Start run (flow, subject, period) | No | Start-or-get by run key |
| Edit (run, item or all, instruction) | No | New revision of the draft |
| Approve or decline (run or batch, scope) | Yes when the scope spends, publishes, sends or changes a store | Approval record, then a message to the run |
| Lock (CPP batch, manifest) | Yes | Frozen manifest and production budget |
| Submit (reviewed manifest) | Yes | Store submission by the publisher |
| Pause, resume, cancel | No | Hold or cancellation. Does not undo sent work |
| Set grant, raise cap | Yes | Signed grant or cap record |
| Change a setting | No, except caps | Versioned setting |
| Check now (unconfirmed effect) | No | Runs reconciliation |

Further command kinds, all through the same route: `set_mode` (a move to Granted is `set_grant`), `revoke_grant`, `stop` and `clear_stop`, `name_phase` (records the gate result and any override reason) and `lift_freeze`. In `kind` the names are `start_run`, `edit`, `approve`, `decline`, `lock`, `submit`, `pause`, `resume`, `cancel`, `set_grant`, `raise_cap`, `set_setting` and `check_now`.

Source, insight, suggestion and step controls (section 5) use the kinds `fetch_source`, `pause_source`, `resume_source`, `disconnect_source`, `run_lane`, `dismiss_insight`, `reject_insight`, `start_suggestion`, `dismiss_suggestion`, `block_suggestion`, `retry_step` and `redo_from_step`.

### Routes

The old engine and the new one run side by side, so the new engine's reads live under `/api/v2` and cannot collide with today's `queue` and `runs/{mission_id}`. Every write is one of two `POST` routes. These are the names to use. Each task writes its request and answer examples into [the API doc](api-v1.md) before its code.

| Route | Returns or does | Task |
|---|---|---|
| `GET /api/v1/today` (exists) | Gains `funnel` with a trust label and freshness per stage, the reconciled `payers`, and `gate` with its progress and result | A2, A3 |
| `GET /api/v1/stream` (exists) | Gains the topics `runs`, `lanes` and `today` | B4 |
| `GET /api/v2/queue?app=&state=` | Runs under Needs you, Running and Done. Old cards appear too, mapped by the status table in section 7 | B4 |
| `GET /api/v2/runs/{run_id}` | One run: rail, hold, steps, outputs, receipts and costs | B4 |
| `GET /api/v2/runs/{run_id}/events?after=` | The timeline from `run_event` | B4 |
| `GET /api/v2/calls/{effect_id}/manifest` | The manifest of one model call | B5b |
| `GET /api/v2/lanes?app=` | One row per lane: mode, state, last result, next step | C1 |
| `GET /api/v2/lanes/{slug}?app=` | The scorecard with its profit line, runs, grant and settings | B7b, C1 |
| `GET /api/v2/lanes/{slug}/pipeline?app=` | The lane's sources with their state, then the count and newest items at each stage: documents, digests, insights, suggestions, runs | B7a |
| `GET /api/v2/sources?app=` | Every source: state, last fetch, age, documents kept, cost this month and the lanes it feeds | B6b |
| `GET /api/v2/steps/{step_id}/io` | One step's input, output and details. Content is served by reference with its hash | B4 |
| `GET /api/v2/evidence/{kind}/{id}` | The chain behind one insight or suggestion, down to documents and fetch times | B7a |
| `GET /api/v2/settings?app=` | The settings table with versions, grants and what is left under each cap | B2, B8 |
| `GET /api/v2/improve?app=` | Workspace suggestions | C1b |
| `GET /api/v2/system` | System findings, health and the proof verdicts. Owner only | C1b |
| `POST /api/commands` | Body: `command_id`, `kind`, `app`, `actor`, `expected_revision`, `payload`. One route for every command, including a local confirmation. An approving command carries the scope; the API stores the scope and its digest, signed with the session secret. There is no separate challenge route on this Mac. A repeated `command_id` returns the first result. A stale revision answers `409` with the current one | B1, B3 |

### IDs and digests

- **Run ID:** `r_` plus the first 20 hex characters of the SHA-256 of the run key. It is also the Temporal Workflow ID.
- **Step ID:** `s_` plus the same hash of run ID, step slug, item and input revision.
- **Effect ID:** `e_` plus the same hash of step ID, operation and ordinal. Model, image, voice, video and search calls add the request digest. A post, store write or email does not, so a retry of one attempt can never send twice. A new attempt after a proven failure takes the next ordinal.
- **Command ID:** a UUID made by the caller.
- **A digest** is the SHA-256, in lowercase hex, of canonical JSON: keys sorted, UTF-8, no extra whitespace.
- Today's IDs keep their forms (`m_` for missions, `j_` for jobs) and are stored in `run.origin` when a lane moves.

### Names already used in this repo

These existing names stay. The new engine does not reuse them.

| Already in the repo | What it is | The new engine uses |
|---|---|---|
| `cc/ledger.py` | One line per card event for the Queue | The effect ledger in `cc/engine/store.py`, table `effect` |
| `cc/sources.py` | Quoted buys from `sources.yaml` | The Read-today registry in `cc/read_sources.py`, table `source` |
| `workflow_event`, `workflow_result`, `workflow_input`, `workflow_child_approval` | The old card workflow | A run of a lane, table `run` |
| `aso_suggestion` | A store-listing suggestion from today's ASO lane | Table `suggestion`. An ASO row moves there when the store-listing lane moves |

### Tables

Conventions for every table: `workspace_id` and `app_id` are `text not null` on every table. They lead every index and every unique constraint, except a primary key on `id`. Today a workspace and its app are the same thing ([workspaces](../cc/workspaces.py)), so both hold the app's slug until a workspace runs two apps. IDs are `text`. Times are `timestamptz` in UTC. Money is `bigint` micro-dollars with a `currency` column (today's spend columns are floats). Status columns are `text` with a check constraint. Free-form payloads are `jsonb` with a `schema_version`. Uniqueness comes from unique constraints, and code never checks-then-inserts.

| Table | Columns | Keys and indexes |
|---|---|---|
| `flow_version` | slug, version int, digest, spec jsonb, status (draft, published, retired), published_at | PK (workspace, app, slug, version). A trigger refuses any change to a published row |
| `run` | id, flow_slug, flow_version, subject, period, generation int, status, hold, hold_detail jsonb, stage, revision int, contract jsonb, prediction jsonb, verdict, cost_micro, cost_limit_micro, grant_id, origin jsonb, created_at, updated_at, closed_at | PK id. Unique (workspace, app, flow_slug, subject, period, generation). Index (workspace, status, updated_at). Partial index on open runs |
| `step` | id, run_id, slug, item, input_rev int, status, attempts int, input_ref, output_ref, error jsonb, started_at, ended_at | PK id. Unique (run_id, slug, item, input_rev) |
| `effect` | id (the stable effect ID), step_id, kind (model, image, voice, video, search, collect, publish, store, email), operation, ordinal int, request_digest, provider, account, state, reserved_micro, settled_micro, currency, approval_id, grant_id, provider_ref, receipt jsonb, reused_from, dispatched_at, settled_at, created_at | PK id. Unique (step_id, operation, ordinal, request_digest). Partial index on Reserved, InFlight and Unconfirmed. Index (workspace, provider, created_at) |
| `model_call` | effect_id, role, model, prompt_digest, effort, input_tokens, cache_read_tokens, cache_write_tokens, output_tokens, stop_reason, latency_ms, manifest jsonb, output_ref, output_digest, schema_ok bool, repaired bool | PK effect_id. Index (workspace, role, created_at) |
| `output` | id, step_id, part, revision int, content_hash, schema, storage_ref, status, provenance jsonb, cost_micro | PK id. Unique (step_id, part, revision). Index (content_hash) |
| `check_result` | output_hash, check_name, passed bool, detail jsonb, checker_version, checked_at | PK (output_hash, check_name). The publisher reads this row, never a message |
| `approval` | id, command_id, actor, key_id, scope jsonb, scope_digest, signed_answer bytea, expires_at, status, uses int, max_uses int, revoked_at, created_at | PK id. Unique command_id. A trigger refuses any change to scope or signature |
| `grant` | id, approval_id, flow_slug, flow_version, accounts text[], content_types text[], schedule jsonb, per_day int, per_week int, quantity int (the total over the grant's life), spend_limit_micro, expires_at, used_count int, spent_micro, suspended_at, suspend_reason, revoked_at | PK id. Checks: used_count ≤ quantity, spent ≤ spend limit. A trigger refuses clearing revoked_at |
| `budget_share` | provider, month date, owner (legacy, new), amount_micro, reserved_micro, settled_micro | PK (workspace, provider, month, owner). Check: reserved + settled ≤ amount |
| `slot` | account, at, effect_id | PK (workspace, account, at) |
| `delivery` | id, account, publish_key, output_id, status, provider_ref, link_token, planned_at, published_at, removed_at | PK id. Unique publish_key. Index (workspace, account, planned_at) |
| `observation` | id bigserial, source, record_key, dims jsonb, window_start, window_end, metric, metric_version, value numeric, denominator numeric, sample int, trust, source_tz, mature bool, read_at | Append-only. Unique (workspace, source, record_key, dims, window_start, metric, metric_version, read_at). Index (workspace, app, metric, window_start) |
| `observation_daily` | day, source, metric, metric_version, dims jsonb, value, denominator, sample, as_of | Rebuilt from the newest mature read. PK (workspace, app, day, source, metric, metric_version, dims) |
| `acquisition` | id, person_ref (a hash of the app or account ID, never a name or email), platform, link_token, delivery_id, run_id, flow_slug, join_source (referrer, account), clicked_at, installed_at, trial_at, first_paid_at, net_revenue_micro, refunded_micro, updated_at | One row per install that joins to a post. PK id. Unique (workspace, app, person_ref). Index (workspace, app, flow_slug, installed_at) |
| `lesson` | id, flow, tags text[], metric, text, tsv tsvector (generated), evidence_ref, sample int, strength (weak, repeated, rule), contested bool, valid_from, valid_to | Append-only. GIN on tags and on tsv. Index (workspace, app, flow, valid_to) |
| `run_event` | id bigserial, run_id, step_id, at, kind, data jsonb | Append-only. Index (run_id, id). This is the timeline the UI reads |
| `command_log` | command_id, actor, kind, payload jsonb, payload_digest, expected_revision int, result jsonb, created_at, delivered_at | PK command_id. Partial index where delivered_at is null |
| `setting` | key, version int, value jsonb, changed_by, changed_at | PK (workspace, key, version) |
| `prompt` | digest, name, body, created_at | PK digest. Today's prompt snapshot table moves here |
| `provider_account` | provider, account, route, owner (legacy, new), sign_in_expires_at, last_ok_at, shape_ok_at, wait_until | PK (workspace, provider, account) |
| `lane` | flow_slug, mode (off, propose, make_and_hold, granted), paused bool, frozen bool, grant_id, updated_at | PK (workspace, app, flow_slug). Created in task B5 |
| `test` | id, flow_slug, channel, metric, variants jsonb, min_sample int, window, comparison, stop_rule, status (registered, running, decided), verdict, registered_at, decided_at | PK id. A partial unique index allows one running test per (workspace, app, channel) |
| `alert` | key, level, text, raised_at, sent_at, cleared_at | PK (workspace, key, raised_at) |
| `source` | slug, provider, account, kind (api, file, public, agent, paid), gives, lanes text[], every_hours int, cost_per_fetch_micro, daily_limit_micro, keep_days int, state, paused bool, last_ok_at, last_error, shape_ok_at | PK (workspace, app, slug) |
| `document` | id, source_slug, record_key, content_hash, body jsonb, storage_ref, bytes int, fetched_at, effect_id, expires_at | Append-only. Unique (workspace, source_slug, record_key, content_hash). At `expires_at` the body is removed and the row stays |
| `digest` | id, document_id, kind, version, body jsonb, tsv tsvector (generated), made_by (code, model), effect_id, created_at | Unique (document_id, kind, version). GIN on tsv |
| `insight` | id (a hash of lane, rule or prompt, subject and evidence digest), flow_slug, rule, subject, text, evidence jsonb (IDs of digests, observations and documents), strength, contested bool, status, first_seen_at, last_seen_at | PK id. Index (workspace, app, flow_slug, status) |
| `suggestion` | id, flow_slug, target, change jsonb, change_digest, insight_ids text[], contract jsonb, expected jsonb, effort, cost_limit_micro, measurable bool, status, run_id, created_at, expires_at | PK id. Unique (workspace, app, flow_slug, target, change_digest) |

**Stored values** are lowercase with underscores.

| Column | Values |
|---|---|
| `run.status` | queued, running, waiting, completed, failed, canceled |
| `run.hold` | approval, budget, scheduled, quality, connection, unconfirmed_receipt, needs_a_look, handoff |
| `run.verdict` | worked, did_not, inconclusive |
| `step.status` | queued, running, succeeded, failed, canceled |
| `effect.state` | reserved, in_flight, confirmed, failed, unconfirmed, released |
| `output.status` | draft, ready, held, shelved |
| `approval.status` | pending, signed, closed |
| `delivery.status` | scheduled, published, removed |
| `observation.trust` | linked, reported_aggregate, estimated, unknown |
| `source.state` | live, idle, stale, missing, locked |
| `insight.status` | open, dismissed, rejected, used, expired |
| `suggestion.status` | offered, started, dismissed, blocked, expired |
| `run.stage` | collect, digest, find, suggest, plan, make, check, approve, publish, hand_off, measure, learn |

Today's `store_snapshot`, `search_page`, `search_answer`, `market_item` and `fact` tables hold what `document` and `digest` will hold, and today's cards and `aso_suggestion` hold suggestions. Each moves with its lane.

Owner reviews of a reel and scored predictions are `run_event` rows of kind `owner_review` and `prediction_scored`. The gate and the proof verdicts are `setting` keys (section 12).

No table is partitioned at the start. Partition `effect`, `observation` and `run_event` by month when one passes 5 million rows.

### Metric names

`observation.metric` uses these names. `record_key` is the thing measured: a delivery, a link token, a store page or the app. Other dimensions go in `dims`, as today's `dim` column does in the form `kind:value`. The right-hand column is what the collectors store today in `metric_daily`, .

| Metric | Funnel stage | Stored today as (`source.metric`) |
|---|---|---|
| `views`, `watch_time_ms`, `shares`, `saves`, `comments` | Reach | `postiz.views`, `meta.views`, `meta.reach`, `meta.avg_watch_time_ms`, and the matching `postiz` and `meta` counts |
| `site_visits` | Website | `posthog_web.pageviews`, `posthog_web.watch_page_view` |
| `store_clicks` | Store visit through a tagged link | `posthog_web.store_click`. It has no token dimension today. The website must send `ct:<token>` |
| `store_impressions`, `store_page_views` | Store | `asc.store_impressions`, `asc.page_views` |
| `installs` | Install | `asc.downloads`, with `source_type:` and `campaign:` dimensions already kept, and `posthog.installs` |
| `first_opens` | First open | `posthog.opens` |
| `onboarding_completed` | Onboarding | `posthog.onboarding_completed` |
| `paywall_shown` | Paywall | `posthog.paywall_impressions` |
| `trial_starts` | Trial | `posthog.trial_starts`, `posthog.billing_trial_starts` |
| `first_payments` | First payment | `posthog.first_purchases_confirmed_production`, checked against `revenuecat.payers` |
| `payers`, `mrr` | Goal | `revenuecat.payers`, `revenuecat.mrr` |
| `net_revenue` | Profit line | `revenuecat.revenue_28d`. **Unverified:** whether that figure is after refunds and the store's commission |

### Database roles

Each worker connects with its own role, so a compromised worker cannot write outside its job.

| Role | Used by | May write |
|---|---|---|
| `cc_api` | API | `command_log`, `approval` (insert only, and `revoked_at` set only), `run` (insert of a queued row only), `grant` (insert only, and `revoked_at` set only), `lane` mode and pause, a source's `paused` flag, the status of an `insight` or `suggestion`, `setting` |
| `cc_ledger` | The reservation code in the model and publisher workers | `effect`, `model_call`, `budget_share` (amounts too, after it has verified the approval for a raise), `slot`, `delivery`, an approval's `uses`, a grant's counters and suspension |
| `cc_flow` | Flow worker | `run`, `step`, `run_event`, `output`, `lesson`, `test`, `alert`, `insight`, `suggestion`, a model-made `digest`, a lane's `frozen` flag |
| `cc_check` | Hard-check step | `check_result` |
| `cc_collect` | Collector | `observation`, `observation_daily`, `acquisition`, `provider_account` health columns, `document`, a code-made `digest`, a source's state and health columns |
| `cc_read` | UI reads and the loops' tools | Nothing. Read-only, with the tool query time limit |
| `cc_admin` | Host commands only: `cc flow publish`, `cc pg migrate`, account setup | `flow_version`, `prompt`, `provider_account` and `source` rows, schema changes. No running service holds it |
| None | Sandbox worker | No database access |

Temporal keeps its own database and its own role on the same Postgres server.

## 10. Cost

The cost risks at scale are paid media per reel, a retry that buys the same output twice, loops, and trials. Text model calls are not the first risk.

### Cost rules

Two rules come from earlier sections: a paid output is reused by its request digest (section 8), and every call reserves its worst case before it is sent (section 7).

| Rule | Detail |
|---|---|
| Cheapest step first | A flow orders its steps so that free checks run before paid ones. Script and claims checks pass before voice, image or video is bought. Hard checks pass before the final render |
| Cost per accepted output | Each accepted output carries its whole cost, failed attempts included. The lane page shows cost per accepted output and per result. The unit-cost alarm fires at twice the 30-day median |
| A limit per run | A run stops on Budget when its text calls pass the run limit. Paid media is limited by the approved batch or the grant |
| Model by role | Parse on the smallest model, worker on the middle one, planner and critic on the largest, as today's config does. A role moves down, or its effort moves down, only after a trial on saved calls shows no loss |
| Shared cache prefix | The system prompt is built as: shared rules and app profile, then the state layer, then the role's own prompt. The first two blocks are byte-identical for planner, critic and analyst and each ends at a cache breakpoint, so the critic reads what the planner wrote minutes earlier. Lessons and the task go in the user message |
| Skip an unchanged round | The planner makes no call when the state digest equals the last round's and no run closed, and records "no change" |
| Searches | A model call may run at most 3 web searches. Each has a fee and can read back up to 20,000 tokens ([rates](../cc/provider_rates.yaml)) |
| Batch interface | Half price for jobs nobody waits on, such as market decode, pair judging and trials. Those jobs cost cents today, so it stays off until they pass $20 a month |
| Trials | A trial on saved calls spends real money. It draws on the improvement allowance, which starts at $0 |

Cache facts used above (**Unverified** against the live API docs): a cached prefix must be at least 512 tokens on the current models, a cache read costs 0.05 times the input price on the two larger models, a write costs 1.25 times for the five-minute cache and 2 times for the one-hour cache, and a request takes at most 4 breakpoints.

## 11. What can break

Each row says how the problem is noticed and what happens next. Where a row describes a gap in today's code, it says so.

**Effects and money**

| What breaks | Noticed by | What happens |
|---|---|---|
| A provider's answer is lost after a post, submit, send or charge | The effect passes its time limit with no receipt and becomes Unconfirmed. Its reservation stays counted | Read back as the providers table says, every 15 minutes. Found: Confirmed. Proven absent: Failed. A new attempt is a new effect with the next ordinal under the same step, and the delivery's unique publish key still allows only one post. Unknown after 24 h: alert, lane held, **Check now** |
| A retry would repeat an effect or buy an output twice | The effect ID is claimed before dispatch and is unique. Paid outputs are stored by request digest | The second attempt finds the claim and reconciles, or reuses the stored output. Publish steps have no automatic retry, and every activity has a maximum attempt count |
| A cap, run limit or grant limit is reached | The reservation is refused | Hold on Budget. It clears next month or by a signed raise. Never retried |
| Cost per accepted output climbs | The unit-cost alarm | Volume increases freeze. One targeted change is rehearsed and compared before volume returns (section 8) |
| A flow meets its targets and loses money | Its profit line: cohorts past the payback window have not paid back | No mode or volume increase for that flow, and Today says so. The monthly project check covers the whole system (section 12) |
| An approval expires or its revision changes while waiting | Scope digest and expiry are checked at dispatch | Nothing is sent. A new confirmation is requested |
| Two writers for one lane or slot | Unique run and slot keys. One owner per destination account | The second writer is refused. The cutover rule in section 12 applies |

**Machine and runtime**

| What breaks | Noticed by | What happens |
|---|---|---|
| The Mac is asleep or off, or the container runtime is not started | The outside heartbeat is silent for 15 min | Alert from outside the Mac. The stack keeps the Mac awake while it runs. After a restart, overdue timers fire and each run rechecks stop, expiry and slot before any effect. A missed posting slot is released and rebooked, never sent late unchecked |
| A restart replays a day of missed schedules | A burst of runs and spend after downtime | Schedules use overlap policy Skip and a 1-hour catch-up window. Older missed starts are skipped and reported. |
| A worker or container dies mid-step | Step heartbeat or time limit | Temporal reschedules the step. Model and render steps reuse stored outputs. A publish step becomes Unconfirmed |
| Postgres or Temporal is down | API health check | The UI shows the engine as unavailable. Commands wait in the command log and are delivered once. Nothing dispatches without both |
| The status view falls behind | Status lag over 60 s | The UI flags it, and the reconcile schedule closes the gap |
| Too much runs at once on one Mac | Slow renders, timeouts, memory pressure | Queue limits, one render at a time and a memory limit per container. **Unmeasured** on the owner's Mac |
| A schema change with runs in flight | Workers fail on a missing column | Numbered forward-only migrations in two steps: add first, remove a release later. A worker refuses to start on a schema version it does not know. Today tables are created in place from [schema](../cc/schema.sql) and only numbered data fixes are recorded, in `schema_migrations` ([migrate](../cc/migrate.py)). Postgres gets numbered SQL migrations of its own (section 12) |
| A code change with runs in flight | Temporal reports a non-deterministic replay | Worker versioning, and a replay test of saved histories in the checks every task must pass |
| The disk fills | The disk alarm at 80% | The nightly retention schedule, and daily rollups for observations. Code-agent worktrees get the same retention |
| The external drive is unplugged | A preflight on the drive path | Until the scripts move: hold on Connection for Make and Publish. After task B5 the scripts and prompt loader are in the image and prompts live in the `prompt` table. After B9 backups go to a second place |
| The backup is missing or cannot be restored | Last good backup older than a day. A monthly restore drill | Alert. One restore drill before the first unattended week. A database dump is consistent while the system runs. Point-in-time recovery would need log archiving and is not planned |

**Data and measurement**

| What breaks | Noticed by | What happens |
|---|---|---|
| A source is stale, or two sources disagree | No new document within twice its schedule. Reconciliation outside tolerance | The number shows stale or disputed, and both values are kept with their trust labels. The planner and Improve stop using it, plan no run on it and freeze scale recommendations. A broken collector becomes a handoff |
| Numbers arrive late or are restated | Store analytics arrive days late, and purchase sources add refunds later | Each window is re-read until the source's maturity lag passes. The newest read wins and older reads are kept. Decisions use mature windows only |
| A provider or source changes the shape of its answers | The parser fails, or the weekly read-only shape check differs. Tests use stand-ins, so they cannot catch it | That provider's steps hold. The document is kept and nothing is written from it. The lane keeps its last good data and shows its age |
| A flow is on but produces nothing | No post or no new observation for 2 days | Alert naming the hold that blocks it. The owner clears the hold or turns the flow off |
| Clocks disagree | Today the ledger is in UTC, the posting slate in New York time and the config in Los Angeles time | Instants are stored in UTC, each source's reporting timezone is recorded, cohorts join by UTC day, and screens use the owner's timezone |

**Models and memory**

| What breaks | Noticed by | What happens |
|---|---|---|
| Model output is invalid or poor | Schema validation and the hard checks | One repair inside the cap, then hold on Quality or shelve |
| A model refuses, or its answer is cut off | The stop reason | A refusal holds the step on Quality and is never retried. A cut-off answer is discarded |
| A call's context passes its size limit | The builder's size check | Lowest-ranked lessons are dropped and listed in the manifest. If instructions and task alone do not fit, hold on Quality |
| A lesson is wrong, stale or contradicted | Its expiry, or a later result | It is retired. Two lessons that disagree are never both sent |
| A prompt or model changes unnoticed | A digest or model ID that differs from the flow version's pin | The step holds. Nothing falls back silently |

**People, platforms and security**

| What breaks | Noticed by | What happens |
|---|---|---|
| A store submission is rejected | The review poll returns Rejected with a reason | Affected pages are held with the reason on the run. An edit makes a new revision, then a new Lock and Submit |
| A platform warning, rate limit, lost permission or expired sign-in | The provider's error class, a policy notice, a failed token refresh, or the sign-in expiry warning | Honor the stated wait, which is held per provider account. Suspend the grant for that account and hold on Connection. The owner signs in again or verifies the account, then resumes. No expiry check was found in the files searched |
| A platform treats the posting as spam | Reach per account drops, or the account is limited | Posts-per-day and spacing limits, the AI label where the platform has one, and a reach watch that pauses the flow |
| A required AI label cannot be applied, or rights are unclear | Hard check per channel | Hold publication until the label is verified or the asset is replaced. [YouTube AI disclosure](https://support.google.com/youtube/answer/14328491), [TikTok AI content](https://support.tiktok.com/en/using-tiktok/creating-videos/ai-generated-content), [Meta AI labeling](https://about.fb.com/news/2024/04/metas-approach-to-labeling-ai-generated-content-and-manipulated-media/) |
| A handoff is never merged | It is older than its limit (7 days) | Alert. The run stays Waiting · Handoff until the owner merges, reassigns or cancels |
| Privacy or credential exposure | Cross-workspace access, unauthorized sharing, an exposure report, or a key found in a log | Stop the affected collection, retrieval, export and provider calls. Revoke the credential. Resume after the owner clears it. Prevention: secret files per worker, redaction before logging, IDs only in Temporal and placeholders in model calls |
| One workspace reads another's data | Not visible until a customer finds it | `workspace_id` leads every key, the gateway sets it for every tool, and row-level security is turned on before the first customer (section 14) |
| Nobody can tell why a run cost or did what it did | Support and debugging take hours | One ID from command to effect, the timeline in `run_event`, the manifest on every model call and the cost on every output |

**Sources and lane pipeline**

| What breaks | Noticed by | What happens |
|---|---|---|
| A source's sign-in expires or its key is missing | The fetch fails on sign-in. The sign-in expiry warning comes first | The source is Missing. Each lane that reads it names it, marks its insights partial and shows one Connect action |
| A paid source would pass its limit | The reservation is refused | The fetch waits for the next day or a signed raise. The lane works from what it has |
| Text inside a document tries to instruct the model | It arrives inside data delimiters, and an answer outside the stage's schema fails validation | The answer is dropped and the document is flagged. A stage can write only its own record type |
| A model states a number that is not in the evidence | Code compares every number in an insight or suggestion with its evidence rows | The item is dropped and the miss is counted against that prompt |
| The same insight returns every day | Its stable ID | One open insight is updated, not repeated. A dismissed one stays hidden until its evidence changes |
| Raw data is kept longer than a provider's terms allow | The retention schedule reads each source's `keep_days` | The body is deleted on time and the digest stays |

## 12. Build plan

No phase starts until the owner names it. Phase 1A comes first, and 1B waits for the project gate below. The first content test can ship through the existing approved or manual path. New automation goes live only with a durable Temporal owner. Use isolated fixtures and the repo’s Python and UI checks before a rollout.

**1A · Measured traffic and a trustworthy baseline** (tasks A1 to A3)

- **You get:** one tagged, original organic post, a Today funnel row with source coverage, and the first payer reconciliation. The existing install-to-trial experiment's denominator is resolved before engineering time goes into its fix.
- **Proven by:** one external post ID, a real tagged click, store cohort data or its stated missing reason, and aligned trial and paid sources. An Android test install shows the first-launch referrer once instrumentation exists. The next live payment is confirmed when it arrives. Healthy counts are reviewed before any bottleneck is claimed.
- **Rollback:** pause or retire the campaign and switch new instrumentation off by flag. Post IDs, measurements and the baseline are kept.

**Project gate · after 1A, before 1B**

The engine build is large, so it waits for evidence that distribution moves installs. The three numbers are settings.

- **Measured over** 28 days from the first tagged post, on the existing path.
- **Pass:** at least 10 tagged posts, 100 store visits through tagged links and 10 installs reported against them. Where a store suppresses the install count, the gate is judged on store visits and says so.
- **Miss:** 1B does not start. The next step is the cheapest test at the weakest measured step: another channel or hook, or the onboarding and paywall handoffs if store visits arrive and do not convert. The gate then runs once more.
- **Too few posts:** the window extends until 10 are published.
- **The owner still names the phase.** Today shows the gate's progress and result. Naming 1B on a missed gate is allowed and is recorded with the reason.
- **Monthly project check, once 1B has started.** It fires when MRR at month end is not above its value three months earlier and no flow with a mature, known profit line showed a positive one in those months. Today then says so, volume and spend increases freeze, and the planner's first suggestion is what to stop or narrow. An Unknown profit line is not counted as negative: with none known, the check only reports that profit cannot be measured yet. The freeze is the `frozen` flag on every lane, set in task B7b. Only the owner lifts it, with the `lift_freeze` command.
- **After a second miss** nothing is automatic. The owner decides whether to stop, change the product or override.

**1B · Earn the right to automate market-to-reel** (tasks B1 to B9)

- **You get:** one market find becomes a keyed run page, preview, quality decision, publication receipt and measurement schedule in the container stack, with limits, pause, expired approval, alerts and digest.
- **Proven by:** a replayed workflow history, duplicate starts and approvals, a forged approval message and a forged approval row, a worker killed before and after dispatch, lost provider answers reconciled, a restore from backup, and sandbox boundaries and egress. A safe end-to-end rehearsal comes before a controlled release.
- **Rollback:** disable new starts by lane and freeze publishing. Drain or cancel work in flight after receipts are reconciled. Keep compatible workers for pinned versions. Only new starts and free slots return to the old path.

**2 · One week inside limits**

- **You get:** seven consecutive days of Today and Queue history for the first organic lane, with decisions and reasons, receipt reconciliation, digest and recommendations. Hard checks apply and shadow quality results are collected.
- **Proven by:** the full-week acceptance below, install and click outcomes against the registered baseline, alerts read from outside the Mac, and no remote approval path.
- **Rollback:** revoke the grant or switch to Make and hold. Pause affected sources and accounts. Reconcile scheduled deliveries and make any provider correction with its approval.

**3 · Fix the strongest measured constraint**

- **You get:** one bounded intervention with a measured result. For a store-conversion constraint, that is the CPP pilot with per-page edit, batch edit, lock and review. If onboarding or paywall is weaker, that experiment comes first and the CPP rehearsal is added alongside.
- **Proven by:** for CPP, draft-credit use, locks and snapshot hashes, every required size, two parallel independent runs, expired and stale approvals and partial submission recovery, then the Apple adapter qualified on the owner's account and one authorized submission before expanding. For a product experiment, the release and mature cohorts.
- **Rollback:** disable the new start route. Keep versions, asset manifests, receipts and the prior reference. Revert an app change by release or flag. For CPP, use Apple's withdrawal, disable or correction path with a Mac approval.

**4 · Repeat what measured well and migrate proven lanes** (tasks C1 onward)

- **You get:** Improve and the owner-only System tab, a small channel test list, a versioned model trial, and the next flow from section 4, chosen by expected effect on payers. Remaining active work moves to Temporal in that order.
- **Proven by:** replayed prior outcomes, verified audience boundaries, test against baseline at the declared sample, and parity for each migration: stable IDs, row and receipt counts, media hashes and an isolated restore.
- **Rollback:** disable ranking or new suggestions by flag and restore the previous model or flow version for new starts. Apply the cutover rule for every lane.

Phase 1B is tasks B1 to B9 in the list below, in order. Each task ends in something the owner can see, and the next does not start until it does.

**Cutover rule.** For each lane that moves:

1. Freeze starts on the old path, take a consistent backup and record the final committed cursor.
2. Copy and reconcile stable IDs, provider receipts, spend, pending reservations, schedules and publication slots.
3. Validate against the old read view.
4. Start exactly one new writer.
5. Route back only after stopping that writer. Then replay or import the receipts and reservations made after cutover, or keep them in the authoritative ledger read by both paths. Reconcile externally scheduled items before reopening any slot. Restoring the old SQLite snapshot by itself would lose later charges and deliveries.
6. Delete redundant polling and queue code after the old lane drains and the migration evidence is kept.

### Proving the design

The build proves or disproves each claim the design rests on, as early as possible, so a wrong decision costs days and not months. Each proof is a named, repeatable test with a pass mark.

| Claim | Proof | Pass mark | Proven in |
|---|---|---|---|
| Decisions use the right data | The planner runs on the replay dataset, whose answers are known | It picks the planted weakest step and uses no stale, disputed or immature number | A2, B7 |
| Every call gets the right prompt and context | The prompt digest and model ID are compared with the flow version's pin. The manifest is checked against planted lessons. Each prompt has an evaluation set | Every call matches its pin. The relevant planted lesson is sent and the unrelated one is not. A new prompt version scores no worse than the current one before it is pinned | B5b |
| A run goes end to end | One tracer run per run shape from its first step to its last with stand-ins (Watch in B1, Publish in B5 and B6, Handoff with the first handoff workflow), then one real tagged post measured at 24 hours, 72 hours and seven days | Every step has a row, a receipt and a cost. The real post has an external ID and a measured result or a stated missing reason | A1 to A3, B1, B5, B6, C2 |
| No effect happens twice or without approval | Workers killed before and after dispatch, lost answers, a forged approval message and row, an expired approval, a revoked grant | No duplicate effect and no unapproved dispatch | B2, B3, B6 |
| It recovers by itself | A restart with missed schedules, a restore from backup, the drive unplugged | No burst of runs, and the rebuilt stack matches the backup | B1, B5, B9 |
| It holds 10 times the planned volume on one Mac | A load rehearsal with stand-ins: a week of schedules at 10 times the planned runs in compressed time. One real render is timed | Publish wait under 5 minutes, status lag under 60 seconds, no missed slot, a year of rows projected under the disk alarm, and renders per day cover twice the planned posts | B1, the render in B5, again after B6 |
| The work pays | The project gate, then the profit line | The gate passes, and a flow's cohorts pay back inside the payback window | 1A, then every month |
| It serves other customers | Not claimed (section 14) | None | None |

| Claim ID | Test file | Uses |
|---|---|---|
| `data` | `tests/test_proof_data.py` | `tests/fixtures/replay_week/` |
| `prompt` | `tests/test_proof_prompt.py` | Planted lessons, and `tests/fixtures/evals/<prompt name>.jsonl` |
| `e2e` | `tests/test_proof_e2e.py` | Stand-in providers and Temporal's time-skipping test server |
| `effects` | `tests/test_proof_effects.py` | Faults injected in the stand-ins |
| `recovery` | `tests/test_proof_recovery.py` | The rehearsal stack |
| `scale` | `tests/test_proof_load.py`, marked `load` and left out of the default run | A seeded week at the load setting |
| `pays` | No test. Read from the gate and the scorecard | Live data |

- **Replay dataset.** One fixed week of source data with known answers, built in task A2 and reused: a planted weakest step, a stale source, a disputed pair, an immature window and a suppressed iOS count. `metric_daily.json` holds the rows in today's shape (app, day, source, metric, dim, value, fetched_at) and `expected.json` holds the answers. Task B7 loads the same rows into `observation`.
- **Planned volume** is posts per day per channel times connected channels, plus one collect run per source per interval and one planner round a day. The load test seeds 10 times that for seven days, with stand-in providers.
- **Scoring a prompt version** calls a real model, so it is a trial and spends from the improvement allowance. In tests the scores are stand-ins, and only the refusal of a lower-scoring version is proven.
- **`cc proof`** runs the proof tests and writes each verdict to `setting` as `proof.<claim ID>`, with its state, test, commit and time. The System tab reads those keys.
- **Verdict.** Each claim is Proven, Not yet or Failed, with the run that showed it, on the System tab. Until that tab exists, the verdict is the result of the named proof tests in the task record.
- **A failed claim stops the tasks that depend on it.** The design is corrected in this document, with the owner's decision, before more is built.
- **Proofs run again** on every change of flow version, prompt or model, and the load rehearsal runs again before any second workspace.

### Handing the build to a coding agent

A coding agent builds from this document under the contract below, and stops at every owner gate.

1. Take the first unfinished task below. One task, one branch named `build/<task id>`, cut from the previous task's branch (the first from the branch the owner names). Commit only the files the task changed. If a file the task must change already has uncommitted edits, stop: the owner commits the working tree first.
2. Spec first. Before any code, the task's first commit adds its exact routes to [the API doc](api-v1.md), its tables and migration as section 9 defines them, and tests written from "Done when". Tasks A1 to A3 use today's SQLite schema and `/api/v1`. Section 9's tables start with B1, as numbered SQL files in `cc/pg/migrations/` applied by `cc pg migrate`. The tests must fail before the build and pass after it.
3. Checks that stay green: `.venv/bin/pytest -q`, and in `ui/`: `npm test`, `npm run lint`, `npx tsc --noEmit`. Read `ui/AGENTS.md` before touching the interface.
4. Rehearse only in a rehearsal stack. Today that is `ops/container/sandbox.sh`, which shares the live app's ports, so only its `test` and `cc` commands can run beside the live app. Task B1 adds a second stack, `ops/container/next.sh` (compose project `cc-next`), with Postgres, Temporal and the new workers on its own ports: 3650 for the UI and 3640 for the engine to start with. Never start, stop or write to the live stack or its data.
5. Every model, provider, store and mail call in a test is a stand-in. No keys, and no real post, charge, email or store write.
6. Stop and report at an owner gate. Never work around one, and never weaken an approval check to make a test pass.
7. If this document is silent or wrong, do not guess. Write the question under the task's heading in `docs/build-log.md`, and move to the next task that does not depend on it.
8. Keep uncommitted work that is already in the tree. No push and no deploy unless the owner says so.
9. Mark a task done in `docs/build-log.md` with its commit, its test names and, from B1 on, the output of `cc proof`. The loop ends when every task is done or waits on an owner gate.
10. Order: A1, A2, A3, the project gate, B1, B2, B3, B4, B5b, B5, B6, B6b, B7a, B7, B7b, B8, B9, the owner's acceptance week (phase 2), C1, C1b, then C2 onward. B5b comes before B5 because no model call may leave the gateway without a manifest. Every task also reads sections 9 and 13. A4 is optional and can run whenever the owner names it.

| ID | Build | Sections | Done when | Owner gate |
|---|---|---|---|---|
| A1 | A per-post code in each caption link, inside Apple's 30 characters | 6 | Every channel that has a link (YouTube and Facebook today) carries a per-post code, and no token is longer than 30 | The website repo must pass the token on (a separate handoff) |
| A2 | The Today funnel row with coverage and freshness | 5, 6, 9, 12 | Each stage returns Linked, Reported aggregate, Estimated or Unknown, and a stale or missing source renders in words, on the replay dataset. The project gate shows its progress and result | None |
| A3 | Payer reconciliation on Today | 6 | Duplicate, test, internal, refunded and renewal events are excluded from first payments | None |
| A4 | Optional: a read-only Sources view for today's lanes, on the existing app | 4, 5 | Every source in section 4's "Read today" table shows its state, last fetch and age from today's tables. A missing key is named, and its value is never read | None |
| B1 | Postgres, Temporal and the workers in the rehearsal stack, with one flow that has no outside effect | 7, 9 | A run survives a worker restart, a history replays, and the status shown equals the workflow's state. The load rehearsal meets its pass marks | Capacity measured on the Mac |
| B2 | The effect ledger, budget shares and slots | 7, 9 | Two reservations at once cannot pass a cap, a repeated effect ID returns the first row and sends nothing, and a call killed midway leaves a counted reservation | None |
| B3 | The local confirmation sheet | 5, 7 | A forged message, a forged row, an expired approval, a changed revision and a revoked grant each fail to dispatch | None. The owner confirms on localhost |
| B4 | The five-place navigation, the shared row and the run page | 5 | Each state word, empty state and stale number renders as the rules say, and every action passes a keyboard test | None |
| B5 | Market-to-reel in Make and hold, with scripts and the prompt loader in the image | 4, 7, 8 | A rehearsal finishes a reel with the drive path absent, and a worker killed mid-step causes no second charge | None |
| B5b | The context builder in the model gateway | 8 | From fixtures: every field comes from a named query with a row limit, a call stays inside its size limit and never cuts an instruction, a matching lesson outranks a newer unrelated one, the manifest is stored, personal data is replaced, and a call without a manifest is refused. Each pinned prompt has an evaluation set, and a version that scores below the current one is refused | None |
| B6 | Publish and measure on one account, with read-back | 7 | A lost answer is settled by listing, no second post is sent, and the three measure reads fire under skipped time | The owner connects the account and checks one real post |
| B6b | The source registry and documents | 4, 9 | A fetch stores one document per content hash, a repeated fetch stores nothing new, a paid fetch is reserved first, and an expired document loses its body and keeps its row | None |
| B7a | Digest, Find and Suggest for one lane (`store-listing`), with the lane page and the step view | 4, 5, 8, 9 | From fixtures: a document is digested once per version. Every insight and suggestion resolves to stored evidence. An instruction planted in a document changes nothing. A number that is not in the evidence is dropped. Every step shows its input and output | None |
| B7 | The planner loop and lane modes | 3, 8 | From fixtures: the loop stays inside its step and cost limit, uses only named-query tools, starts runs only where mode and budget allow, refuses a run with no result contract, and Propose yields a suggestion. It passes the "Decisions use the right data" proof above | None |
| B7b | Result contract, flow scorecard with profit line, mode drop and allocation | 6 | A run without a contract cannot start, a scored prediction updates the loop's record, three missed runs drop the mode once, and allocation follows the fixtures' posteriors. The profit line carries its label, and a flow past the payback window without payback cannot move up | None |
| B8 | The grant | 3, 7 | Posting stops at quantity, spend limit, expiry, revocation and a failed hard check | The owner confirms the first grant |
| B9 | The outside heartbeat, a backup in a second place and a restore drill | 7, 11 | A stack is rebuilt from the backup, and silence raises the alert in a stand-in | The owner picks the check-in service |
| C1 | The Lanes screen | 4, 5 | All 25 rows render mode, state, last result and next step, and an unbuilt workflow says so | None |
| C1b | The analyst and improver loops, read-only | 8 | Each returns a typed finding with evidence IDs inside its limits, and an instruction planted in tool output triggers no tool call and no change of task | None |
| C2 onward | One lane at a time from section 4, in the order Improve ranks them, each with its sources, parsers and stage prompts | 4 | A rehearsal passes every step, hold and failure path of the workflow's run shape | The owner names the workflow |

**Work that has no task of its own**

| Work | Built in |
|---|---|
| Command-log redelivery, the Watch tracer flow (`tracking-health` on one stand-in source), one database role, secret set and outbound proxy per worker | B1 |
| The global stop and the order of limit checks: stop, approval or grant amount, run limit, provider share, overall ceiling, in one transaction | B2 |
| The read view that maps old cards into the Queue. Lanes and Improve show an empty state until C1 and C1b | B4 |
| The `lane` table. Mode is fixed at Make and hold until B7 | B5 |
| The reconcile, shape-check and maturity schedules | B6 |
| The monthly project check and the lane freeze | B7b |
| Alerts and digest on the new tables, and the retention schedule | B9 |
| The Handoff flow and its tracer | The first handoff workflow in C2 |
| The Improve and System screens | C1b |

**Decided for this repo:**

- Postgres driver is psycopg 3.3.10. Temporal's Python SDK is temporalio 1.38.0. The rehearsal server image is temporalio/auto-setup 1.25.2. Both are in `pyproject.toml`. The SDK's cp311 wheel loads on this repo's Python 3.14.
- `flow_version.spec` is version 1: `schema_version`, `shape` (`watch`, `publish` or `handoff`) and `stages` (a list of stage names). Checked by `cc/engine/spec.py`.
- Named queries are the tool list in section 8. The planner may call only the ones that table marks for it.
- The planner ranks by the weakest measurable funnel step in `cc/coverage.py`: the adjacent step with the largest drop toward later payers, ignoring stale, disputed and immature numbers.
- Allocation, until each variant has 10 posts: 30% of the non-control posts try something new, and one post in five is a control. After that, a variant's weight is `(1 + successes) / (2 + posts)`, one pseudo success and one pseudo failure, and the control share stays. `cc/engine/spec.py` applies it.

**Still open, so not built:** backup encryption and who holds that key, and a browser harness for keyboard tests. The new screens use real buttons and links. A missing number still does not block a run.

**Tasks A1 to A3** changed the existing app, not the new engine, and [the build log](build-log.md) records how each was built. The per-post code is the first 6 characters of the lowercase base-32 SHA-256 of asset ID and channel, stored in `post.link_code`, so a retry makes the same code. It sits in the `ct` token as `yt-{code}` for YouTube and `fb-{code}` for Facebook.

- **Where the gate's numbers come from.** Tagged posts are `post` rows with a `link_code`, published in the window. Tagged store visits are `store_click` rows whose dimension is `ct:<token>`. Until the website sends the token this number is Unknown, and the gate says it cannot be measured yet. Reported installs are `asc.downloads` rows with `campaign:<token>` and, on Android, `posthog.installs` with the referrer token once the app sends it.
- **Gate state** is kept in the `setting` table: `gate.started_at`, `gate.result` (`running`, `pass`, `miss`, `extended` or `overridden`) and `gate.override_reason`.

Not in this repo, so not buildable from here: the website's link handling and the mobile app's events (section 6). Each needs its own handoff in its own repo.

### Full-week acceptance

- Before the week, set the cap, lane and posting scope, budgets, eligible account(s), quality floors and evaluation window on the Mac. Use free work or explicitly approved finite billable work. Exercise alerts, restore and kill-switch in a rehearsal, then begin the clock.
- Run seven consecutive days without owner intervention. Prove scheduled starts, permitted organic publication, verified receipts, collection, reasonable hold behavior and a morning digest. Show real work alongside holds. A quiet week of zero work is insufficient. Approval-gated work can wait safely until the operator returns.
- Report no duplicate confirmed effects, no unexplained dispatches and no cap breach. Show all reservations and reconcile each uncertain effect, holding the lane while unresolved. Verify due work resumes after a controlled restart and the external heartbeat sees a host outage.
- Every work item explains its input evidence, goal, policy or approval, version, spend, receipt and next decision. Every performance suggestion shows its baseline and sample. A mature install or payer result can arrive after day seven. The week establishes operational autonomy and explainability. Milestone progress has its own measurement.

## 13. Settings

Defaults live in `config.yaml`, app-specific values in `apps/<app>.yaml`, and an edit made in Settings overrides both and is recorded with who changed it and when. Raising a spend cap still needs a Mac confirmation. A value marked "today's" comes from the code. Every other value is a starting value and has not been tested.

**Goal and money**

| Setting | Starting value | Where |
|---|---|---|
| Monthly cap per provider | The existing `caps_monthly_usd` values. Today Settings can only lower one | `config.yaml`, Settings |
| Overall monthly ceiling | Sum of the provider caps until set | Settings |
| Milestone dates | None. Pace is hidden until set | Settings |
| Owner minutes per day | 15. Sorts and trims the approval list only | Settings |
| Budget share for the new engine | 20% of each provider cap while one flow has moved | Settings |
| CPP draft credits per batch | 2 | Settings |
| Improvement allowance for trials on saved examples | $0. Each trial asks until it is set | Settings. Raising it needs a Mac confirmation |
| Text-call cost limit per run | $2. Passing it holds the run on Budget | Settings |
| Unit-cost alarm | 2 times the 30-day median cost per accepted output | Settings |
| Payback window | 6 months. Past it, a flow that has not paid back cannot scale | Settings |

**Approvals and grants**

| Setting | Starting value | Where |
|---|---|---|
| Batch approval size | One lane, one week, one maximum amount | Settings |
| Approval expiry | 24 h for paid, store and email actions | `config.yaml` |
| Grant spend limit | None. A grant without one covers free work only | The grant's confirmation |
| Owner-reviewed reels before a grant is offered | 10 | Settings |

**Posting, tests and results**

| Setting | Starting value | Where |
|---|---|---|
| Posts per day per channel | 3 per platform, 3 h apart (today's `limits`) | `config.yaml`, Settings |
| Share of posts that try something new | 30% | Settings |
| Control share | 1 post in 5 uses no learned pattern (today the constant `CONTROL_EVERY` in `cc/reels.py`) | `config.yaml`, as a new key |
| Tests running at once | 1 per channel | Settings |
| Allocation by result starts | At 10 posts per variant | `config.yaml` |
| A flow drops one mode | After 3 completed runs in a row miss their pass mark | Settings |
| Project gate: window | 28 days from the first tagged post | Settings |
| Project gate: pass mark | 10 tagged posts, 100 tagged store visits, 10 reported installs | Settings |
| Monthly project check | Freeze increases after 3 months with no MRR movement and no positive profit line | Settings |

**Measurement**

| Setting | Starting value | Where |
|---|---|---|
| Measure windows | 24 h, 72 h, 7 days (today a constant, `STAGES` in `cc/reels.py`) | `config.yaml` |
| Minimum sample for a suggestion | 10 posts per variant, 250 store visits per cohort | `config.yaml` |
| Longest wait for a test result | 3 weeks. Longer tests are not started (section 6) | `config.yaml` |
| Attribution window | 7 days from click | `config.yaml` |
| A source is stale after | Twice its collection interval (`collect_every_hours`) | `config.yaml` |
| Source maturity lag | 3 days for store analytics. A window is re-read until then | `config.yaml` |
| Early-signal check | Monthly | `config.yaml` |

**Model calls and memory**

| Setting | Starting value | Where |
|---|---|---|
| Planner round | Daily at 06:00 local (today's `brain_hour`) | `config.yaml` |
| Context size per call | 30,000 characters for the planner, 12,000 for other roles | `config.yaml` |
| Lessons per call | Up to 8, picked by relevance | `config.yaml` |
| Lesson expiry | 90 days unless a later result confirms it | `config.yaml` |
| Rows per list in a call | 10. A longer list is sent as its top rows plus a count | `config.yaml` |
| A result becomes a rule | After it repeats once | `config.yaml` |
| Loop limits | Planner 6 steps and $0.40, analyst 12 and $1.00, improver 8 and $0.50 | `config.yaml` |
| Sub-agents per loop | 3, read-only | `config.yaml` |
| Tool result size | 10 rows and 2,000 characters | `config.yaml` |
| Tool query time limit | 2 seconds | `config.yaml` |
| Web searches per model call | 3 | `config.yaml` |
| Batch interface for no-wait jobs | Off. Turn on when those jobs pass $20 a month | `config.yaml` |

**Running the system**

| Setting | Starting value | Where |
|---|---|---|
| Step time limits | 20 min default, which is today's value and today's render ceiling. 45 min for a render is new | `config.yaml` |
| Steps running at once per queue | collect 4, model 4, sandbox 1, publish 2, flow 4 | `config.yaml` |
| Schedule catch-up window | 1 hour. Older missed starts are skipped and reported | `config.yaml` |
| Long-run history reset | 200 edits | `config.yaml` |
| Temporal history kept | 30 days | Compose file |
| Unconfirmed write: re-check | Every 15 minutes until the 24-hour alert | `config.yaml` |
| Unconfirmed write: alert after | 24 h | `config.yaml` |
| Status lag alert | 60 s | `config.yaml` |
| Outside heartbeat | Ping every 5 min. Alert after 15 min of silence | `config.yaml` |
| No-output alarm | 2 days with no post or no new observation in an active flow | Settings |
| Handoff waiting alert | 7 days | Settings |
| Store review poll | Every 30 min | `config.yaml` |
| Sign-in expiry warning | 7 days before a provider sign-in expires | Settings |
| Disk alarm | 80% of the data volume | Settings |
| Load rehearsal | 10 times the planned runs. Publish wait under 5 min, status lag under 60 s, renders cover twice the planned posts | `config.yaml` |
| Kept data | Raw provider answers 30 days, intermediate renders 14 days, saved calls 200 per role | `config.yaml` |

**Sources and lane pipeline**

| Setting | Starting value | Where |
|---|---|---|
| Lane round | Once a day per lane, before the planner. At most 3 early rounds a day when a source brings something new | Settings |
| Lane spend on stages 1 to 4 | $0.50 per lane per day (today's limit for one market lane run) | Settings |
| Source schedule | Each source's own hours (today's `collect_every_hours`) | `config.yaml` |
| Paid source limit | $0 a day until the owner sets one, so a paid source stays Locked | Settings |
| Document inline size | 256 KB. A larger body goes to the asset volume | `config.yaml` |
| Document kept | 30 days, or less where a provider's terms say so | Per source |
| Digest input limit | 20,000 characters per document | Settings |
| Insights per lane per round | 10 | Settings |
| Suggestions per lane per round | 3 (today's limit is 2 cards per lane) | Settings |
| Suggestion expires | 14 days | Settings |
| Document store review | When documents pass 20 GB, or a search over digests takes more than 1 s | `config.yaml` |

## 14. Deferred work, gates and open checks

### Deferred, and what would bring it back

| Defer | Revisit when |
|---|---|
| Full SQLite migration and universal flow interpreter upfront | A second real flow exposes the shared records or orchestration needed. Port only the common surface required, then migrate active lanes. |
| All CPP families, locales and immediate Android publication parity | One iOS family passes the end-to-end pilot and demand or measured lift justifies each additional target. Android needs separately verified Play write and review behavior. |
| All social accounts, paid ads and scaled outreach | One organic path has repeatable results. Paid requires reliable cost/payback evidence and owner approval. Outreach requires an approved small test and a proven reply/suppression path. |
| Autonomous code deployment, agent swarms and a graph designer | A measured handoff or editing bottleneck survives smaller improvements. Deployment and higher-privilege actions need their own explicit owner scope and review. |
| Vector DB, model fine-tuning and batch inference | Retrieval fails a labeled recall or duplicate benchmark, or a stable high-volume model task has a convincing evaluation and cost case. Test Postgres search and embeddings first. |
| Managed hosting, multi-tenant login, billing and support tools | The owner explicitly authorizes a named first-customer pilot or needs processing outside Mac uptime. A new host alone does not require customer sign-in or billing. |

### A hosted, multi-customer version

Not designed and not started. This design is for one owner on one Mac, and a version for other customers needs the owner's explicit go-ahead for a named pilot. Built now: only stable workspace and app IDs on every record (section 9).

### Owner decisions

**Decided**

- A grant carries its own spend limit.
- The project gate, the profit line and the design proofs are part of the plan, and phase 1A comes before the engine build.
- Raw source data stays in Postgres (`document` and `digest` rows, large bodies on the asset volume). No separate document database.

**Open.** None of these blocks a run, because each has a default.

| Decision | Default until decided |
|---|---|
| Which tasks to start | None. A1 to A3 are proposed |
| The first measured channel: YouTube or Facebook | Whichever account is connected first |
| The spend limit of the first grant | None, so the grant covers free work only |
| Ten owner-reviewed reels before a grant is offered | 10 |
| The improvement allowance | $0, so every trial asks |
| Milestone dates, the overall monthly ceiling and owner minutes a day | No pace shown, the sum of the provider caps, 15 minutes |
| The outside check-in service and the alert channel | None, so the system is not left unattended |
| The gate numbers, the payback window and the load pass marks | The starting values in section 13 |
| Whether Market, Stores, Search and Product stay under Lanes | Under Lanes, opened from their lane |
| Which sources to connect first, and each paid source's daily limit | Only today's sources. A paid source stays Locked at $0 |
| The stage, record and screen names in Appendix A | As written there |
| The proof required before selling to customers | One Demo flow with a positive profit line over a mature cohort |

### Blockers

These items stop a step until someone clears them.

| Blocker | Stops | Cleared by |
|---|---|---|
| The local session token is missing | Every paid, publish, store or email action (task B3) | The engine's localhost token is present, and the owner confirms on this Mac |
| Render and posting scripts, the prompt loader and the database backup live on the external drive (section 7) | Making and publishing from the containers, running with the drive unplugged, and recovering without it (tasks B5, B6 and B9) | Engineering moves the scripts and loader into the image and adds a second backup place |
| No destination account proven for publish, read-back and metrics | Publishing and the grant (tasks B6 and B8) | Owner connects one account. Engineering runs the provider checks |
| Postgres, Temporal and workers not yet shown to fit on the Mac beside a render | The first slice (task B1) | Engineering measures. If it does not fit, move execution to an always-on host |
| Website does not carry a per-post code. App events unconfirmed | Post-level install and payer numbers. Channel-level numbers work today | Engineering, in the website and app repos |
| Billing baseline not reconciled | Trusting the payer count on Today | Owner and engineering, from the billing review |
| No outside check-in service chosen | Leaving the system unattended (phase 2) | Owner picks one |
| Instagram and TikTok captions carry no link | Install numbers from those channels beyond a shared bio link | Owner picks YouTube or Facebook for the first measured test |
| Outgoing email sets no message ID of its own | Settling an unconfirmed email in any email workflow | Engineering sets one before send |

### Unverified dependencies

Facts from public docs that the design relies on. Re-check each before the task that uses it.

- Temporal's web screen has one switch that turns off all write actions.
- Temporal's Python test environment skips timers.
- Apple's campaign token allows 30 characters.
- Postiz can list posts by date range and delete a post. Its create call takes no idempotency key, so a lost answer is settled by listing and never by resending.

**Still unverified. Each needs a live check on the owner's accounts or machine.**

- Whether Temporal's Update message is generally available, and the self-hosted history and payload limits. The limits in section 7 come from Temporal Cloud's limits page.
- Which route each channel uses after Settings overrides, and safe-retry and read-back behavior on Instagram, Facebook, YouTube and TikTok.
- Whether the store key files resolve inside the container.
- Metric fields and AI-label support on each publishing route.
- Apple analytics dimensions, live CPP scopes, and one CPP reject and retry.
- Current payers, MRR and install volume. Not read for this document.
- Which alert channel is set, and whether any post has gone out through the current path.
- Recovery after Mac sleep and reboot.
- Where the campaign register that each `ct` token rolls up to lives, and what reads it.
- The release stage of Temporal worker versioning, and real provider receipts, image credit use and recovery in the owner's stack.

Until these are verified, the plan's acceptance tests stand in for them.

## 15. Alternatives considered

| Decision | Chosen | Turned down | Why |
|---|---|---|---|
| What runs the work | Temporal workflows, one per run shape | Extending the 15-minute tick and job table | A run waits days for its measurements and must survive restarts and code changes. Timers, retries, replay and versioning would have to be built by hand |
| Where records live | Postgres, one lane at a time | Staying on SQLite | Several workers reserve budget and slots at once. That needs transactions, unique constraints and a database role per worker |
| Raw source data | Postgres rows, with large bodies on the asset volume | A separate document database | A second backup and a second access model, for no query this design needs at today's size. The review point is a setting (section 13) |
| Memory for model calls | Stateless calls, one context builder, structured match and then full-text | Conversation memory, or a vector database | A stateless call can be retried, replayed, priced and compared. With a few dozen lessons, structured matching is enough. Embeddings are added only if a labeled test shows misses |
| How agents are organised | Fixed flows for effects, bounded read-only loops for thinking | A swarm of agents that plan and talk to each other | About 15 times the tokens of a chat, and worth it for broad parallel research, not tightly coupled work ([multi-agent research system](https://www.anthropic.com/engineering/multi-agent-research-system)). Every extra agent is another place for an effect to slip past a check |
| What a loop may query | Named queries with row limits | A free-form read-only query tool | Everything sent to a model must be known, limited and listed in the manifest |
| How the owner confirms | A confirmation in the local session on this Mac | Touch ID or a passkey | The app is reachable only on this Mac. A hardware key returns if approvals are ever accepted from elsewhere (section 7) |
| Where it runs | The owner's Mac | An always-on host | Deferred. Execution moves if the Mac lacks capacity or work must continue while it is off |
| Migration | One lane at a time, with split budgets and one owner per account | Moving everything to the new engine first | The shared records and orchestration a full move needs are not known until a second real flow exists |
| Build order | Measure first (phase 1A), then a project gate, then the engine | Building the engine first | The engine is large, so it should wait for evidence that distribution moves installs |

## Appendix A. Words and names

### Words

| Term | Meaning |
|---|---|
| Workspace, app | The business and the mobile app it runs. Demo is both today. Every record carries both IDs |
| Flow | The definition of one workflow: its steps, checks and prompts, as a versioned spec |
| Lane | One flow running for one app. Mode, pause, grant and budget share apply to a lane. On the Lanes screen one row is one lane |
| Mode | Off, Propose, Make and hold, or Granted (section 3) |
| Run | One execution of a flow for one subject and period. Today's code calls it a card or a mission |
| Run key | Workspace, app, flow, subject, period and generation. It makes a run unique |
| Step | One unit of work in a run. Today's code calls it a job |
| Stage | One of the eleven named stages of a lane, from Collect to Learn (section 4). A stage holds one or more steps |
| Output | What a step made, such as a script, an image or a render, addressed by its content hash |
| Effect | Anything that leaves the system or costs money: a model call, a post, a store write, an email. One ledger row with a stable ID |
| Reservation | The worst-case cost held against the caps before an effect is sent |
| Hold | Why a run is waiting, from the fixed list in section 7 |
| Approval, scope digest | The owner's decision over one exact scope, and the hash of that scope. On this Mac the local session signs the hash |
| Grant | A signed approval with limits that lets a lane publish without a new confirmation each time |
| Slot | One posting time on one account |
| Delivery | One scheduled or published item at a provider, with its link token |
| Link token | The campaign code in a post's link, at most 30 characters |
| Observation | One measured number from a source for a window, with its trust label |
| Source | One outside place the system reads, registered with its schedule, cost and retention. An outside place it writes to is an account |
| Document | One raw answer from a source, stored whole and unchanged |
| Digest | A document reduced to a fixed shape, by code or by one small-model call |
| Insight | One thing that changed or is missing, with its evidence. Found by a rule or a model call |
| Suggestion | One doable change drawn from insights, with a target, an expected effect and a draft result contract |
| Trust label | Linked, Reported aggregate, Estimated or Unknown (section 6) |
| Mature | The source will no longer restate that window |
| Result contract | Metric, baseline, sample, pass mark, stop mark and decision date, set before a run starts |
| Verdict | Worked, did not, or inconclusive, written by the Learn stage |
| Lesson | One dated sentence of what a result showed, with its evidence |
| Manifest | The list of everything one model call was sent |
| Loop | A model calling read-only tools for a bounded number of steps |
| Command | One owner or planner action sent to the API, with an ID that makes it safe to repeat |
| Scorecard, profit line | A flow's monthly results, and its attributed net revenue minus spend (section 6) |
| Project gate | The evidence check between phase 1A and the engine build (section 12) |
| Replay dataset, tracer run, load rehearsal | The fixtures and tests that prove the design (section 12) |
| Tick, worker | Today's 15-minute scheduler and job runner, which Temporal replaces lane by lane |

### Names

One word per thing, the same on the screens, in the API, in the tables and in the code. The screens show only the product word.

| Thing | Product word | In code and tables |
|---|---|---|
| The eleven stages | Collect · Digest · Find · Suggest · Plan · Make · Check · Approve · Publish (Hand off in a Handoff run) · Measure · Learn | `stage` in lowercase: `collect` to `learn`, and `hand_off` |
| What moves through them | Source → Document → Digest → Insight → Suggestion → Run → Output → Approval → Delivery → Result → Lesson | Tables `source`, `document`, `digest`, `insight`, `suggestion`, `run`, `output`, `approval`, `delivery`, `observation`, `lesson`. Singular nouns, lowercase with underscores |
| An area of the business the owner switches on | Lane, on the Lanes screen | `lane`, keyed by its flow slug in kebab case: `store-listing` |
| A lane's versioned definition | Flow | `flow_version` |
| An outside place | Source when read, account when written to | Source slug `<provider>-<what>`: `asc-reports`. Accounts in `provider_account` |
| A prompt | Shown by name and version | `<flow slug>-<stage>`: `store-listing-suggest` |
| Temporal objects | Never shown | Workflow types `WatchFlow`, `PublishFlow`, `HandoffFlow`. Activities `<verb>_<noun>`: `collect_source`, `digest_document` |
| Metrics, settings, events | Plain labels | Metric `<source>.<metric>`. Setting key in dotted lowercase: `gate.window_days`. Event kind in the past tense: `insight_found` |
| States | Run: Needs you, Running, Waiting, Done, Problem. Source: Live, Idle, Stale, Missing, Locked | Stored values in section 9 |

Words that keep one meaning: "workflow" alone is the business activity in section 4, and Temporal's object is always "Temporal workflow". "Signal" is Temporal's message only. "Step" is one `step` row, and "stage" is one of the eleven. "Manifest" alone is a model call's list of what was sent, and the CPP one is the "CPP manifest". The "rehearsal stack" is the test copy of the app, and the "sandbox worker" is the worker with no credentials.

## Appendix B. Builder's guide

For an engineer or coding agent with no other context. Nothing outside this file and the repo is needed.

- **Read in this order:** section 1, then section 12 (the project gate, the proofs, the build contract and the task list), then the sections each task names.
- **What is built.** [The build log](build-log.md) records each finished task and each open question.
- **Where to start.** The first unfinished task in section 12 that the owner has named.
- **Names.** Use the names this document gives: tables, routes, roles and ID formats in section 9, queues in section 7, tools in section 8, settings in section 13, and product words in Appendix A.
- **Numbers.** Read every number from settings (section 13) and never hard-code one.

### Repo map

| Path | What it is |
|---|---|
| `cc/` | The Python engine. `web.py` holds the FastAPI routes, `api.py` the data behind the read routes, `web_models.py` the request bodies, `cli.py` the `cc` command with the tick and the worker |
| `cc/schema.sql`, `cc/db.py`, `cc/migrations/` | Today's SQLite schema, created in place. A new column is added by the `_column` helper in `db.py`. The migrations folder holds numbered data-fix scripts |
| `cc/reels.py`, `brain.py`, `missions.py`, `money.py`, `llm.py`, `collect.py` | Reels (links, checks, booking), the planner, cards, reservations, the model client and the collectors |
| `ui/` | The Next.js 16 app: `app/[section]/page.tsx`, screens in `components/`, data and actions in `lib/`, node tests in `tests/`, and the proxy to the engine under `app/api/` |
| `apps/` | Seed files for workspace settings, such as `demo.reels.yaml`. The live copy is in the database |
| `config.yaml` | Machine-wide defaults: caps, limits, models |
| `prompts-draft/` | The repo's fallback prompts |
| `ops/container/` | `sandbox.sh` is the rehearsal stack. `live.sh` is the real app and is never touched |
| `tests/` | pytest, with fixtures in `tests/fixtures/` |
| `docs/api-v1.md` | The API contract. A new route is written there before its code |
| `data/` | Local runtime data: the SQLite file, `web.token`, saved calls in `examples/<role>/`. The live containers keep their own volume |

### Commands and conventions

- Checks: `.venv/bin/pytest -q` from the repo root. In `ui/`: `npm test`, `npm run lint`, `npx tsc --noEmit`.
- Rehearsal stack: `ops/container/sandbox.sh build`, `up`, `test [pytest args]`, `cc <args>`, `logs`, `down`. `test` runs pytest inside the image with its own temporary database. `up` refuses to start while the live app holds the same ports. Do not stop the live app: run `sandbox.sh test` and report that the rehearsal needs the owner.
- Reads are `GET` routes. They return JSON and change nothing.
- Writes are `POST` routes outside the versioned read paths. Each needs the `x-cc-token` header (the value in `data/web.token`) and, when the browser sends one, an allowed `Origin` ([guard](../cc/web.py)).
- In API answers, ratios are fractions, money is USD, times are ISO-8601 UTC and `app` in the query picks the workspace ([API](api-v1.md)).
