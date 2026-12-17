# Command Center API v1

Read only. Every route is `GET`, returns JSON and changes nothing: no post, booking, upload, spend or model call (`mix/preview` reads the prompt files to
price a model call but makes none). The engine listens on 127.0.0.1 only; a front end reaches it through its own proxy, so there is no CORS change.
The writes that belong to these screens (`POST /api/mix`, `/api/product/quick-fix`, and the three `/api/market/...` posts) are at the end of this file; they are not part of `/api/v1` and need the engine's token.

Conventions
- `app` (query, optional) picks the app; the first app is the default; an unknown app is `404`. `status` is machine-wide and ignores it.
- Ratios are fractions: `0.083` is 8.3%. Money is USD. Times are ISO-8601 UTC (`2026-12-05T14:00:00Z`); `flow.next_up.timezone` and
  `settings.timezone` name the clock the posting slots use. Days are `YYYY-MM-DD`.
- The examples below were read from `data/cc.sqlite` on 2026-12-04 through a read-only connection. Long lists are cut to their first item.
- Code: `cc/api.py` (data), routes in `cc/web.py`, tests in `tests/test_api.py`.

## GET /api/v1/status

The strip across the top of every screen. `timer.installed` is whether `ops/launchd/install.sh` has put the tick job in
`~/Library/LaunchAgents`; `timer.last_tick` is when `cc tick` last rewrote `data/today.md` (it does so on every run, also with the stop switch on),
or `null`. `spend` sums estimated AI usage recorded by Command Center during the UTC month and the independent provider budgets. Unused budget cannot transfer between providers. `spend_by_provider` contains each provider's name, spend and effective cap. A zero cap blocks new paid calls even if another provider has room. OpenAI's optional `models_allowed` count comes from cached project discovery. A null value means the count is unavailable. Reading the totals makes no provider request. `missions.running` counts every app.

```json
{
  "stop": false,
  "timer": {
    "installed": false,
    "last_tick": "2026-12-04T11:34:59Z"
  },
  "spend": {
    "month": "2026-12",
    "spent_usd": 2.0598,
    "cap_usd": 200
  },
  "spend_by_provider": {
    "anthropic": {"name": "Anthropic", "month_usd": 2.0598, "cap_usd": 100},
    "openai": {"name": "OpenAI", "month_usd": 0, "cap_usd": 100, "models_allowed": null}
  },
  "missions": {
    "running": 1,
    "limit": 3
  },
  "worker": {
    "on": true,
    "heartbeat_s": 1,
    "job_id": null
  }
}
```

`worker` is the always-on `cc worker` process. `on` means it beat in the last 30 seconds; `heartbeat_s` is the age of its last beat (`null` when it never ran or has stopped cleanly); `job_id` is the job it is running now, or `null`. While it is on, `cc tick` leaves jobs to it; when it is off, the 15-minute tick runs them.

## GET /api/v1/flow

Everything the Content flow screen shows.

- `next_up`: the next scheduled post that is not in the past, or `null`.
- `stages`: six, in order. `count` and `unit` make the big number and its label; `fact` is one plain sentence; `detail` has the numbers behind them.
  `make` is books with a finished film and a 3:4 poster (`lanes.planner_view`), `reels_per_day` is books divided by the same-book gap, `books_needed`
  is the posts-per-platform-per-day limit times the gap. `check` counts assets written or rendered but not yet checked. `measure.count` is posts that
  have a views number, `unit` carries the total, `no_results` is `checks.results_missing`. `learn.count` is posts on the judged channel with a watch
  ratio; `lessons` counts finished non-system missions that have a lesson. `ad_candidate.count` is staged ad drafts; `detail.gate_open` is the paid-ads gate.
- `pass_line`: the default reels card's lines (`reels.watch_lines` over `reels.watch_sample`): `median`, `pass` (top quarter), `stop` (median times
  `kill_x`), the outside `target` with its `source`, `basis` in words. `own_history` is false when fewer than 8 posts exist and the default baseline applies.
- `best`: the top three on the judged channel by watch ratio with at least `min_views` views, and the median watch ratio of those posts under and from `short_s` seconds.
- `waiting`: `decisions` (yes/no questions) against their limit, other `cards`, stored `ideas`, and the free `slots` (`Room.view`).
- `blockers`: plain facts that hold the flow back, computed; an empty list when none apply. Keys: `stop_switch`, `few_books`, `timer_off`, `no_results`.
- `platforms.channels`: per channel in the reels config, best median first; `watch_known` is true when any post has watch time. `lanes_off` says why a lane is off.
- `openings`: per hook type on the judged channel, mean watch ratio; `enough` is false under `min_posts` (`scoring.tag_min_posts`).

```json
{
  "app": "demo",
  "next_up": {
    "post_id": "s1205-s1r-09:youtube",
    "title": "Meditations | Expect Rude People, in 30 seconds.",
    "channel": "youtube",
    "channel_name": "YouTube",
    "at": "2026-12-05T14:00:00Z",
    "timezone": "America/New_York",
    "length_s": 31,
    "url": "https://www.youtube.com/watch?v=vs0NgyABy8s"
  },
  "stages": [
    {
      "key": "make",
      "count": 4,
      "unit": "books ready to cut",
      "detail": {
        "same_book_gap_days": 4,
        "reels_per_day": 1.0,
        "per_day_goal": 3,
        "books_needed": 12
      },
      "fact": "About 1 reel a day under the 4-day same-book rule"
    },
    {
      "key": "check",
      "count": 0,
      "unit": "waiting for a check",
      "detail": {
        "checked": 0,
        "held": 0
      },
      "fact": "0 passed and ready to book, 0 held for a fix"
    },
    {
      "key": "post",
      "count": 1,
      "unit": "scheduled",
      "detail": {
        "scheduled": 1,
        "posted": 440,
        "next_channel": "youtube"
      },
      "fact": "YouTube is next. 440 posted so far"
    },
    {
      "key": "measure",
      "count": 317,
      "unit": "of 441 posts have views",
      "detail": {
        "posts": 441,
        "with_views": 317,
        "no_results": 89
      },
      "fact": "89 posts return nothing"
    },
    {
      "key": "learn",
      "count": 46,
      "unit": "Instagram posts scored",
      "detail": {
        "finished_missions": 0,
        "lessons": 0
      },
      "fact": "No lesson yet: no mission has finished"
    },
    {
      "key": "ad_candidate",
      "count": 0,
      "unit": "winners marked",
      "detail": {
        "gate_open": false,
        "have": 6.0,
        "need": 50
      },
      "fact": "Paid stages are locked until 50 trial starts (6 so far)"
    }
  ],
  "pass_line": {
    "channel": "instagram",
    "channel_name": "Instagram",
    "min_s": 10,
    "max_s": 90,
    "any_length": false,
    "own_history": true,
    "posts": 25,
    "first_day": "2026-10-21",
    "last_day": "2026-11-19",
    "median": 0.083,
    "pass": 0.168,
    "stop": 0.058,
    "target": {
      "value": 0.45,
      "source": "quso.ai video retention benchmarks: median YouTube Short about 45% average view-through (about 508,000 posts, updated 2026-06-29); matches UpGrow 40-50% for 30-60 s. Vendor estimate, not official. Read 2026-12-04.",
      "max_s": 60
    },
    "basis": "own results: 25 Instagram posts of 10–90 s, 2026-10-21 to 2026-11-19, median 0.083, top quarter 0.168"
  },
  "best": {
    "min_views": 20,
    "short_s": 45,
    "top": [
      {
        "post_id": "s1112-s1r-04:instagram",
        "hook": "Atomic Habits | Never Miss Twice, in 30 seconds.",
        "book": "001",
        "length_s": 26.1,
        "views": 130,
        "watch_ratio": 0.2892,
        "url": "https://www.instagram.com/reel/DfmpkGhCJCx/"
      },
      {
        "post_id": "w44-tue-0900-007-trailer-hs:instagram",
        "hook": "Writing wasn't invented for stories.",
        "book": "007",
        "length_s": 30,
        "views": 146,
        "watch_ratio": 0.2572,
        "url": "https://www.instagram.com/reel/De_6xNkDkYw/"
      },
      {
        "post_id": "s1113-s1r-05:instagram",
        "hook": "The 5 AM Club | The Victory Hour, in 30 seconds.",
        "book": "002",
        "length_s": 27.4,
        "views": 224,
        "watch_ratio": 0.2056,
        "url": "https://www.instagram.com/reel/DfpOWnVGaPH/"
      }
    ],
    "median_watch_ratio": {
      "under_short": 0.1317,
      "from_short": 0.0639
    }
  },
  "waiting": {
    "decisions": {
      "waiting": 4,
      "limit": 3,
      "free": 0
    },
    "cards": 2,
    "ideas": 10,
    "slots": {
      "cards_free_by_lane": {
        "reels": 2,
        "youtube": 2,
        "web": 2,
        "product": 1,
        "seo": 1
      },
      "cards_free_any_other_lane": 2,
      "cards_free_total": 6,
      "cards_max_new_this_round": 4,
      "decisions_free": 0
    }
  },
  "blockers": [
    {
      "key": "few_books",
      "text": "Only 4 books in the pool, so about 1 reel a day. 3 a day needs about 12."
    },
    {
      "key": "timer_off",
      "text": "The timer is off, so nothing runs without you."
    },
    {
      "key": "no_results",
      "text": "89 older posts return no results."
    }
  ],
  "platforms": {
    "channels": [
      {
        "channel": "tiktok",
        "name": "TikTok",
        "posts": 122,
        "with_views": 90,
        "median_views": 181.5,
        "watch_known": false
      },
      {
        "channel": "instagram",
        "name": "Instagram",
        "posts": 92,
        "with_views": 77,
        "median_views": 23,
        "watch_known": true
      },
      {
        "channel": "youtube",
        "name": "YouTube",
        "posts": 108,
        "with_views": 78,
        "median_views": 19,
        "watch_known": false
      },
      {
        "channel": "facebook",
        "name": "Facebook",
        "posts": 86,
        "with_views": 48,
        "median_views": 1,
        "watch_known": true
      }
    ],
    "lanes_off": {
      "pins": "Pinterest is paused"
    }
  },
  "openings": {
    "channel": "instagram",
    "channel_name": "Instagram",
    "min_posts": 5,
    "rows": [
      {
        "hook_type": "question",
        "posts": 28,
        "mean_watch_ratio": 0.0797,
        "enough": true
      },
      {
        "hook_type": "scene",
        "posts": 6,
        "mean_watch_ratio": 0.0875,
        "enough": true
      },
      {
        "hook_type": "promise",
        "posts": 4,
        "mean_watch_ratio": 0.1772,
        "enough": false
      },
      {
        "hook_type": "contrast",
        "posts": 4,
        "mean_watch_ratio": 0.094,
        "enough": false
      },
      {
        "hook_type": "tension",
        "posts": 4,
        "mean_watch_ratio": 0.076,
        "enough": false
      }
    ]
  }
}
```

## GET /api/v1/queue

Cards waiting for an answer, running, and paused, oldest first (paused newest first). `signature` is what the existing
`POST /api/missions/{id}/decide` takes as `sig`. `lines` are the card's baseline, `pass` and `stop`; `costs.buys` are the quoted purchases,
`spent_usd` what the mission bought so far and `model_usd` its Claude cost. `later` is true while the card sleeps after a "Later". `question` is set on decision cards.

```json
{
  "app": "demo",
  "waiting": [
    {
      "id": "m_5d24c319c7",
      "lane": "decision",
      "title": "Decide what to do about the locked gate: Paid ads unlock",
      "status": "waiting",
      "theme": "paid_ads",
      "result": "Decide what to do about the locked gate: Paid ads unlock",
      "why": "Paid ads unlock: have 6.0 of 50 needed; at the current pace it opens in about 411 days.",
      "question": "Paid ads unlock has 6.0 of 50 and will not open for about 411 days. Should we lower the sample needed or set a small fixed measurement budget so it can open sooner? Recommended: yes, and the CEO agent will propose both options as separate cards.",
      "cites": [],
      "days": 1,
      "day": null,
      "lines": {
        "metric": null,
        "baseline": null,
        "pass": null,
        "stop": null,
        "min_sample": null,
        "decide_on": null
      },
      "basis": null,
      "target": null,
      "costs": {
        "buys": [],
        "max_usd": 0,
        "spent_usd": 0,
        "model_usd": 0
      },
      "steps": [],
      "publishes": [],
      "checks": [],
      "critic": {
        "by": "code",
        "score": null,
        "reasons": []
      },
      "pause_reason": null,
      "later": false,
      "signature": "144aa298e672f945a0ac4e26a401954dbf0a4229adb88ff063aad26290a865c6",
      "created_at": "2026-12-04T07:34:26Z",
      "updated_at": "2026-12-04T07:34:26Z"
    }
  ],
  "running": [
    {
      "id": "m_7434ced65e",
      "lane": "decision",
      "title": "Decide whether to fix install source tagging before choosing which channel to gr",
      "status": "running",
      "theme": "money",
      "result": "Decide whether to fix install source tagging before choosing which channel to grow",
      "why": "Install source is 'unknown' for 32 of 53 installs in the funnel split. With installs_per_day at 1.86 as the binding number, we cannot yet tell whether the website, ChatGPT, Google Play or the App Store search brings people. Every growth card after this one will be judged on noise until that is fixed. My recommendation is yes: make tagged links and source capture a priority before spending effort on more channels. Fixing it needs engineering work outside the current templates, so this is a question for the owner, not a plan.",
      "question": "Should fixing install source attribution (32 of 53 recent installs show as 'unknown') be done before we add more growth channels? I recommend yes.",
      "cites": [
        "installs_per_day",
        "installs",
        "downloads"
      ],
      "days": 1,
      "day": 0,
      "lines": {
        "metric": null,
        "baseline": null,
        "pass": null,
        "stop": null,
        "min_sample": null,
        "decide_on": null
      },
      "basis": null,
      "target": null,
      "costs": {
        "buys": [],
        "max_usd": 0,
        "spent_usd": 0,
        "model_usd": 0
      },
      "steps": [],
      "publishes": [],
      "checks": [],
      "critic": {
        "by": "model",
        "score": 8.0,
        "reasons": [
          "Strongest evidence of the three: 32 of 53 installs in the source split are 'unknown', so no growth card aimed at installs_per_day (1.86/day) can be credited to a channel.",
          "It improves how every later card on the binding number is judged. It is a decision card, so it costs nothing and runs nothing."
        ]
      },
      "pause_reason": null,
      "later": false,
      "signature": "003d6145c57890b0894ebdafecda566a49d1dcc9aa62d0af4039aee65960a723",
      "created_at": "2026-12-04T07:52:26Z",
      "updated_at": "2026-12-04T21:38:36Z"
    }
  ],
  "paused": []
}
```

Two keys of every card carry the new detail of a reels card. `sheet` (reels cards only, else `null`) keeps `script`, `shots`, `voice`, `music` and `price`, and for a card with a fixed plan (a mixer card or a card made from a pattern) adds:

```json
{
  "ours": {"book": "The Autobiography of Benjamin Franklin", "chapter": 1, "chapter_title": "A Quaker's son", "format": "text_hook", "seconds": "10 to 45",
           "opening": "Franklin fixed one habit a week", "closing": "Start free with a preview",
           "beats": [{"at": "0 to 3 s", "what": "The book's poster fills the screen for the first 2.5 s, with your opening line in large type over it until about 3 s."},
                     {"at": "2.5 s to the end", "what": "One excerpt from chapter 1 of the film plays with its own sound, 18 s or a little more …"},
                     {"at": "last 2.6 to 0.4 s", "what": "Your closing line is drawn near the bottom."}, {"at": "throughout", "what": "The book's own music bed plays quietly under it …"}]},
  "made": {"route": "own_film", "how": "Cut from our own finished film of chapter 1, with the opening and closing lines drawn on screen. Nothing is bought.", "note": null},
  "posting": {"channels": ["instagram", "tiktok", "youtube"], "when": "2026-12-06T14:00:00Z", "note": "The exact time is booked after the checks pass."},
  "source": {"pattern": {"id": "mp_81c0d2e4aa", "template": "…", "why": "…", "hook_type": "promise", "format": "text on footage", "reels": 9, "accounts": 6, "median_outlier": 5.2, "score": 7.4},
             "reels": [{"id": "mi_3f9a1c2b7d", "title": "…", "account": "…", "url": "…", "thumb": "…", "outlier": 12.4, "views": 1840000, "opening": "…"}]}
}
```

- `ours.seconds` is the format's length range from `apps/<app>.reels.yaml`. `beats` follow what the render code does for the format (`text_hook`, `promo`, `glimpse`); times are ranges where the code uses ranges (whole caption lines make an excerpt a little longer).
  What is drawn over the film depends on whether the book's film has a clean master; when it has not, the beats say nothing is drawn over its own captions. The music is the book's own bed, never matched to the source reel.
- `made.note` is a sentence only when the source reels' market format is not one of ours and another format was used, else `null`. `posting.when` is the next free slot the lane would give the first video, only for a card that is `waiting`
  (else `null`; also `null`, with the reason in `note`, when no slot can be found). `source` is `null` unless the plan's opening came from a market pattern that still exists; `reels` are at most 4, best outlier first.

- `critic` of every card now also has `pass_mark` (the planner's bar, 8) and `asked_by_owner`: true for a card the owner asked for (an idea made into a card, "Make a card" on a pattern, the mixer, the gap grid, a search card). Such a card is never held back by its score; the score and reasons sit at the top of the card for the owner to weigh. Cards the planner proposes itself still need 8 of 10.
  The answers of the pattern card, mixer (`POST /api/mix`), gap (`POST /api/editing/gap`) and idea promote routes now also carry `"critic": {"score", "pass_mark"}`.
- When the plan has more than one video (a mixer card, a pattern card), `sheet.ours.videos` is `[{"n", "book", "chapter", "chapter_title", "opening", "when"}]` (`when` is the planned time while the card waits, else `null`); `ours.book` then names every book, comma separated, and `ours.chapter` / `ours.chapter_title` are `null`.
  A plan entry may carry its own `book` (the slug); the writer, renderer and booking read each reel's own book.

`pipeline` is `null` for a card that has not started (waiting, rejected, an idea). Otherwise it is the card's own steps and reels, so the Queue shows how far it has got:

```json
{
  "steps": [{"type": "reels.write", "state": "done", "at": "2026-12-06T14:03:11Z", "note": "day 1 of 2, 1 written"},
            {"type": "reels.render", "state": "running", "at": "2026-12-06T14:04:00Z", "note": "day 1 of 2"},
            {"type": "reels.measure", "state": "todo", "at": null, "note": null}],
  "reels": [{"id": "m_5d24c319c7-d1-0", "hook": "Franklin fixed one habit a week", "book": "014", "format": "text_hook", "stage": "checked", "poster": true,
             "checks": [{"name": "Length", "value": "22.4 s", "ok": true, "note": "10 to 45 s for text_hook"}],
             "booked": [{"channel": "instagram", "when": "2026-12-09T13:00:00Z"}],
             "posts": [{"channel": "instagram", "url": "https://www.instagram.com/reel/…", "views": 1200, "watch_ratio": 0.41}]}]
}
```

- `steps`: the card's own steps in order. `state` is `running` if any of the step's jobs runs, else `failed` if one failed, else `waiting` if one is queued or paused (a note says "waiting for preview" when so), else `done` if they are done, else `todo`
  (no job yet). `at` is the last change. `note` is "day 2 of 3" on a multi-day card, a short count from what the step stored ("1 written"), or, for a failed step, the reason in a few plain words (never a stack trace).
- `reels`: the card's reel videos. `stage` is `written`, `made`, `checked`, `held`, `booked` or `posted`; `poster` says whether `/media/{id}/poster` answers; `checks` are the measured checks as the Editing tab shows them (empty before the check ran);
  `booked` the scheduled posts, `posts` the posts that went out with their latest numbers. Other lanes' cards have `"reels": []`.
- The `queue` entry of the stream now also moves when a job, an asset or a post changes.

### New in each queue card (additive)

Every card in `waiting`, `running`, `paused` and `results` also has: `phase` (`idea | you | ready | running | stalled | blocked | results | done`), `need` (when `phase` is `you`:
`yes | answer | preview | handoff | review | look | retry | go | limit`, else `null`), `phase_why` (one plain sentence), `step` (the job type running or next, or `null`), `heartbeat_s`
(seconds since the running job's last beat, or `null`), `handoff_path` (set when `need` is `handoff`), `pr_url` (the agent worker's draft pull request, set when `need` is `review`, else `null`), `now` (the newest run line as `{kind, text, at}`, or `null`) and
`spent_usd` (everything spent on this card, Claude included). The response also has a top-level `worker` with the same shape as in `status`.
A running job beats every 5 seconds; with no beat for 120 seconds the card is `stalled`, and the engine counts a try and runs the step again, or pauses the card after the last try.
A decision card closes the moment it is answered (status `done`, result "Answered yes").

```json
{"phase": "running", "need": null, "phase_why": "Working on reels.render.", "step": "reels.render", "heartbeat_s": 3, "handoff_path": null,
 "now": {"kind": "stage", "text": "Started reels.render", "at": "2026-12-06T09:00:02Z"}, "spent_usd": 0.0412}
```

### New in each queue card: the plan, the quote and the preflight (additive)

- `template`: the card's template id (for example `seo.page`), or `null` for a card made without one. Use it instead of guessing the template from the steps. `GET /api/v1/runs/{id}` has the same `template`.
- `template_version`: the version of its template's settings the card was made from (`0` = the defaults), or `null` for a card made before settings existed or a question.
- `template_note`: `null`, or why `template_key` is `null`: "imported record, made before templates" (no steps) or "idea, gets a template when made into a card". Template keys of old cards are worked out in this order: the card names one; a decision lane or a card with a `question` is `decision` (inferred); an idea has none; a card with no steps has none; the one template whose steps equal the card's exactly (inferred); else none.
- `template_key`, `template_name`, `template_inferred`: the card's template, read from the `mission.template` column so old cards have one too. `template_key` is the template id (`reels.daily`) or `null` when none fits; `template_name` its short plain name ("Reels, daily"); `template_inferred` is `true` when the key was worked out from the card's steps and not named by the card. A card is bound to its template when it is made: its steps come from the template's build code and `template_version` is stamped on it. Editing a template never changes a card already made. (`GET /api/v1/runs/{id}` has the same four fields, with `template_version`.)
- `run`: how the card runs, `{show_me_first, ask_before, retries, claude_max_usd, models, agent}` (see `GET /api/v1/templates`). A card made before settings existed shows the template's defaults as they are now, with `template_version` `null`. `null` for a question. A yes covers `template_version` and `run` (they are part of `signature`).
- `quote`: `{claude_max_usd, buys_max_usd, total_max_usd, typical_usd, typical_n}`. `typical_usd` is the average Claude spend of finished cards of the same template (`null` when there are none, then `typical_n` is 0).
  Say it as: "At most $X. It stops and asks before passing it. Recent cards of this kind spent about $Y." A question quotes 0.
- `preflight`: only on a card waiting for its yes, else `null`. `{ok, items: [{name, ok, fix}]}`; `fix` is a plain sentence when `ok` is false, else `""`. The items, in order: the stop switch, each thing the template needs (a tool, a key, a sign-in, a model; "A or B" when either will do),
  Claude money left this month (only for a template that calls a model), room to run another card. The last item, `Room to run`, is information only: it is always `ok: true` and has an `info` line ("2 of 3 running slots in use."); a full limit never refuses a yes. A card approved while the limit is full is paused with reason "already N missions running" and shows `phase: "ready"`, `phase_why: "Waits for a running slot: N of N in use."`; the worker (or the tick when the worker is off) starts such cards by itself, oldest first, as soon as there is room, with a `resume` line "A running slot freed up.". It never touches the network. A waiting card that fails preflight has `phase: "blocked"` with the first failed item as `phase_why` ("ffmpeg: Install it: brew install ffmpeg."), and `POST /api/missions/{id}/decide` with `yes` answers `409` ("It cannot run yet. ...").
  A question card has `{ok: true, items: []}`.
- A card can stop before a step it was told to ask about: paused with reason `ask: <step>`, `phase: "you"`, `need: "go"` (once the steps before it are done; until then it shows as running or ready). `POST /api/missions/{id}/resume` carries on from that step. A card that has spent its Claude maximum is paused with a reason that starts "Claude limit:" and has `need: "limit"`; your resume gives it its allowance again. The monthly cap is separate and is never raised by either.

## GET /api/v1/runs/{mission_id}?after=

One card's run. `404` for an unknown mission. `events` are the run lines with id above `after` (default 0), oldest first, at most 300; ask again with the last id to get only new lines.
Line kinds: `lease, stage, model, tool, note, check, done, error, pause, stall, you, start, resume, wait, result`. `steps` follow the card's steps; a step with several jobs
(one per day, or a read) is listed once per job, in order. Step `state`: `todo | queued | running | stalled | done | failed | paused | canceled`. `max_usd` is the card's purchase maximum.

```json
{
  "mission_id": "m_5d24c319c7", "title": "...", "lane": "reels", "template": "reels.daily",
  "phase": "running", "need": null, "phase_why": "Working on reels.render.", "heartbeat_s": 3,
  "worker": {"on": true, "heartbeat_s": 1, "job_id": "j_1a2b3c4d5e6f"},
  "steps": [{"type": "reels.render", "label": "Reels render", "state": "running", "attempts": 0, "started_at": "2026-12-06T09:00:02Z", "finished_at": null, "run_after": "2026-12-06T09:00:00Z", "note": null}],
  "events": [{"id": 41, "at": "2026-12-06T09:00:02Z", "kind": "stage", "step": "reels.render", "text": "Started reels.render", "cost_usd": 0, "data": null}],
  "spent_usd": 0.0412, "max_usd": 5.0
}
```


## GET /api/v1/learn/{mission_id}

The data behind a card's Learn tab. Read-only, a few queries, no network and no model calls. `404` for an unknown mission. Everything is real data; where there is none the list is empty or the field is `null`.

```json
{
  "mission_id": "m_5d24c319c7", "lane": "reels", "template": "reels.daily",
  "rules": [{"text": "...", "source": "your rulebook, rule 3", "at": "2026-12-04T10:00:00Z", "kind": "rule"}],
  "results": [{"mission_id": "m_...", "title": "...", "verdict": "pass", "summary": "...", "at": "2026-12-01T09:00:00Z", "spent_usd": 0.42}],
  "models": [{"model": "claude-sonnet-5-5", "role": "worker", "calls": 12, "spent_usd": 0.31, "last_at": "2026-12-05T08:00:00Z"}],
  "rotation": {"books": [{"book": "014", "last_post_at": "2026-12-01T13:00:00Z", "days_since": 5, "rests_until": null}],
               "openings": [{"type": "tension", "uses_14d": 3}], "endings": [{"text": "Start free with a preview", "uses_14d": 6}]},
  "judge": {"state": "off", "correct_pct": 53, "needed_pct": 60, "steady_pct": 89, "pairs": 150, "note": "right 53% of the time when steady (89% of 150 pairs), needs 60%"},
  "cadence": ["Your yes", "Run", "Deliver", "Read at 24 h", "Read at 72 h", "Read at 7 d", "Verdict", "Memory"]
}
```

- `template` is `null` for a card made without one; then `results` and `models` use the lane's cards that also have no template.
- `rules[].kind`: `rule` is an active row of the app's rulebook that applies to the card (reels cards get `reels` rules, store page cards `pages` rules); `fact` is a recorded fact (`benchmark:*` outside standards for reels, and the fact a card's `on_yes` recorded); `owner` is a fixed rule that binds the template (show me first while no live run has finished, merging and releasing are yours, no price in store art, stored endings post without asking, same book once in N days). `at` is `null` for `owner`.
- `results`: the newest 8 other cards of the same template with status `done`, `declined`, `killed` or `rejected`. `verdict` is the card's verdict, or its status when it has none. `spent_usd` is the sum of its `spend` rows.
- `models`: its `spend` rows from the last 30 days for cards of the same template, grouped by model and role (a purchase without a model shows its provider and label).
- `rotation` and `judge` are `null` unless the card is a reels card (`reels.daily`, `reels.pull`, `studio.reel`, `multiply.chapter`, or a reels-lane card with no template). `rotation.books` are books with a posted reel, newest first; `rests_until` is the last post plus `same_book_gap_days`, or `null` when the rest is over. `openings` are hook types used by posts in the last 14 days. `endings` are closing lines used by posts in the last 14 days (empty when none is stored). `judge` is the stored exam of the configured judge (`null` when it was never examined).
- `cadence`: reels read at the `STAGES` (24 h, 72 h, 7 d); other templates read after the `after_hours` of the card's end steps.

## GET /api/v1/ideas

Stored ideas (older than `idea_days` are not listed) grouped by lane with each lane's free slots; `free_total` is what the planner may still add.

```json
{
  "app": "demo",
  "stored": 10,
  "free_total": 10,
  "per_lane_limit": 3,
  "total_limit": 20,
  "lanes": [
    {
      "lane": "reels",
      "free": 0,
      "ideas": [
        {
          "id": "m_333e39fbe4",
          "title": "Thinking, Fast and Slow reels on decision habits",
          "why": "With installs_per_day at 1.86 and paid_ads locked, rotating a second mind book into reels after the Mindset run keeps free reach going without repeating hooks.",
          "theme": "mind",
          "created_at": "2026-12-04T23:04:22Z",
          "expires_at": "2026-12-11T23:04:22Z"
        }
      ]
    },
    {
      "lane": "youtube",
      "free": 0,
      "ideas": [
        {
          "id": "m_34a64128aa",
          "title": "Mindset chapter 1 on YouTube for New Year",
          "why": "installs_per_day is 1.86 and Mindset has been idle since 2026-11-03, so a long-form chapter video could keep drawing search views through the New Year season.",
          "theme": "mind",
          "created_at": "2026-12-04T23:04:22Z",
          "expires_at": "2026-12-11T23:04:22Z"
        }
      ]
    },
    {
      "lane": "web",
      "free": 1,
      "ideas": [
        {
          "id": "m_b3167d8845",
          "title": "/learn guide: Benjamin Franklin's 13 virtues as a New Year habit plan",
          "why": "installs_per_day is 1.86 and 'google' shows only 1 of 51 installs, so a search answer page on a seasonal question is a free way to test organic search.",
          "theme": "stoic",
          "created_at": "2026-12-04T23:04:22Z",
          "expires_at": "2026-12-11T23:04:22Z"
        }
      ]
    }
  ]
}
```

## GET /api/v1/posts?weeks=&channel=

Rows of the `post_result` view, newest first (`posted_at`, else `scheduled_at`). `weeks` (1 to 520) and `channel` filter; `total` is the number that match,
`cap` the most rows returned. Row keys: `post_id`, `channel`, `book`, `format`, `length_s`, `hook`, `hook_type`, `series`, `control`, `mission_id`,
`posted_at`, `scheduled_at`, `views`, `watch_ratio`, `likes`, `comments`, `shares`, `saves` (null where the platform gave nothing).

```json
{
  "app": "demo",
  "total": 23,
  "cap": 500,
  "posts": [
    {
      "post_id": "s1119-001-reel:instagram",
      "channel": "instagram",
      "book": "020",
      "format": "reel",
      "length_s": 44.8,
      "hook": "He'd made skis for twenty-two years.",
      "hook_type": "scene",
      "series": null,
      "control": false,
      "mission_id": null,
      "posted_at": "2026-11-19T14:02:04Z",
      "scheduled_at": "2026-11-19T14:00:00Z",
      "views": 2,
      "watch_ratio": 0.11265625,
      "likes": 0,
      "comments": 0,
      "shares": 0,
      "saves": 0
    },
    {
      "post_id": "s1118-001-trailer:instagram",
      "channel": "instagram",
      "book": "020",
      "format": "trailer",
      "length_s": 72,
      "hook": "Ten days to get out of bed, or his mother's bees are sold.",
      "hook_type": "tension",
      "series": null,
      "control": false,
      "mission_id": null,
      "posted_at": "2026-11-18T19:25:46Z",
      "scheduled_at": "2026-11-18T14:00:00Z",
      "views": 10,
      "watch_ratio": 0.08156944444444444,
      "likes": 0,
      "comments": 0,
      "shares": 0,
      "saves": 0
    }
  ]
}
```

## GET /api/v1/parts?kind=&book=&channel=

Stored reel parts (an opening, a story, an ending) with the results of the posted reels that used each, on one channel: the judged channel by default. `kind` is
`opening`, `story` or `ending`; `book` is a three-digit book code; `channel` picks another channel. A part is an `asset` row of kind `part`; a reel lists the parts
it used in its own tags (`parts`); the view `part_result` joins them to `post_result`. `counts` is over all stored parts, whatever the filters. `enough` is false
under `min_posts` (`scoring.tag_min_posts`) posts with views. `median_views`, `mean_watch_ratio` and `shares_saves_per_view` are null when no post has the number.
`length_s`, `chapter` and `clean_master` are set on stories made from a chapter film; `hook_type` on openings. `pass_line` is the default reels card's lines, for context.
Filled by `cc parts import`; until that has run the list is empty. The example below is from a test database, not the live one.

```json
{
  "app": "demo",
  "channel": "instagram",
  "channel_name": "Instagram",
  "min_posts": 5,
  "counts": {"opening": 2, "story": 1, "ending": 1},
  "books": [{"code": "001", "name": "Atomic Habits"}],
  "parts": [
    {
      "id": "part_8f2a91c03b",
      "kind": "opening",
      "text": "Missed a day?",
      "book": "001",
      "hook_type": "question",
      "chapter": null,
      "length_s": null,
      "clean_master": null,
      "source": "posted reel + ad library",
      "posts": 6,
      "posts_with_views": 6,
      "median_views": 100,
      "mean_watch_ratio": 0.35,
      "shares_saves_per_view": 0.02,
      "last_used": "2026-11-19T14:02:04Z",
      "enough": true
    }
  ],
  "pass_line": {"median": 0.083, "pass": 0.168, "stop": 0.058, "own_history": true}
}
```

## GET /api/v1/whiteboard

The posting engine drawn as a team of agents (`cc/whiteboard.py`), for the Whiteboard screen. The board acts through the routes below and the Queue's own card actions.
An agent is one kind of step: `unit.draw_picture` is the Illustrator. `agents` lists all 23 in pipeline order, each with `id`, `name`, `stage`, `role`,
`steps` (the step types it runs), `state`, loudest first: `stuck` (every running step has missed its heartbeat for `STALL_AFTER` seconds), `needs_you` (a step
is paused for an approval or something to check), `held` (a step waits on a spend or posting cap, or the stop switch), `working`, `queued`, `failed` (its newest
step in the last `window_h` hours failed), `done` (it finished something in that window), else `idle`. `paused` counts the steps that need the owner and
`held_n` the held ones. A card paused at several steps counts as `paused` at its earliest paused step only; its later paused steps count in `later`, and
their entry in `cards` has `state: "behind"`. `why` is the step's own reason, then the card's. `working` (each running step: `mission_id`, `title`,
`step`, `job_id`, `started_at`, `heartbeat_s`, `stalled`, and `line`, the step's latest ledger line `{kind, text, at}`), `queued` (due now), `later` (waiting
for its time), `paused`, `held` (the first paused step with `kind`: `approval`, `check`, `cap` or `stop`, and `why`), `done_24h`, `failed_24h`, `spent_24h_usd`, `last` (the newest finished step) and `cards`
(the cards waiting or running at this agent, at most 6, the rest counted in `more_cards`).

`stages` (six) and `roles` (ten) name their agents by id. `needs_you` is the owner's inbox split for this board: `count` and `items` (the waiting cards with a
step that is one of its agents: `id`, `title`, `need`, `verb`, `why`, `days_waiting`, `step`) and `other_lanes` (how many wait in lanes it does not draw). `sources` is every read source with `state` (`missing` when its key is not set) and `age_hours`. `channels` are the
reels channels and their posting route. `today` counts scripts written, pictures drawn and reels checked in the window, posts out and measured, and this
month's spend and cap. `panels` holds the side panels; each is null when its read failed (the failure is in the engine log), so one bad read leaves the rest:
`signal_log` and `edit_log` (the latest ledger lines and step changes), `tokens` (spend per hour by provider, 24 hours), `calendar` (`timezone`, the Settings zone the days are
drawn in; `today`; `unconfirmed_after_h`; `days`: 27 days back to 7 ahead, each with `posts` and its parts `posted`, `measured`, `scheduled` (time ahead),
`confirming` (time passed, not read back yet), `unconfirmed` (still not after `unconfirmed_after_h` hours), `failed` (a post the provider failed) and `removed`, which `posts` leaves out; a booked post's two rows, the booking `cc:<asset>:<channel>` and the receipt's `<asset>:<channel>`, count as one post),
`views` (posts, measured posts and views by the Settings day they went out; `views` is null for a day with no number yet, never 0; 14 days), `installs` (14 days; per day `downloads` from App Store Connect and `first_opens` from PostHog, total rows only, never their splits; `installs` is the downloads where Apple has reported, else the first opens, and `source` says which), `reels` (`reels` made, `posted` reels that went out, `posts` they became, one per channel, `measured` posts with numbers), `market` (items, decoded, decodes per day, patterns by status), `parts`,
`reels`, `render_queue` (reels not posted yet, with `stage` and `progress`), `memory` (lessons, active rules, live patterns), `lanes` (running steps per
worker lane, worker and tick state) and `render_farm` (running, queued and done counts for clips, pictures and stitching).
Changes with the `whiteboard` name on the stream, which moves with every ledger line and heartbeat.

## GET /api/v1/whiteboard?board=search|store|cpp

One lane's own whiteboard (`board`, default `posting`): the same shape as above for `agents`, `stages`, `roles`, `needs_you` (only the cards with a step on
this board), `running_cards`, `worker`, `stop`, and `panels` with `signal_log`, `edit_log` and `lanes` (the logs keep this board's steps only). It adds:
`board` (`id`, `title`, `sub`, `engine`, `check`); `boards`, one line per board this workspace has (`id`, `title`, `sub`, `working`, `needs_you`, `stuck`,
`last_at`, `quiet`: nothing open and nothing run in 7 days); `inputs` (the lane's sources: `id`, `label`, `state` live, locked, off or idle, `note`); `tools`;
`engine_line`; `context` (three cards of `items`: `label`, `value`, `tip`); `outlet` (where the lane's work leaves: `title`, `lines`); `status` (`cmd`, `rows`);
`pauses` (`text`, `on`, `small`); `actions` (`op`, `label`, `cost`: the lane's own command, priced first); `link`; and `rails.left` / `rails.right`, side
panels of `kind` `rows`, `log` or `stats`. An agent with no step type is a phase (`phase: true`, with a `note`): a step of the search loop, the free store
rules, or CPP Studio's designs; it is `working` only while its phase runs. The Posting board also carries `boards`. A board the workspace has not set up
(no `apps/<app>.search.yaml`, no `aso:` block, not CPP Studio's app) or an unknown name answers 404. Read only, from stored tables and files.

## GET /api/v1/whiteboard/day/{YYYY-MM-DD}

One Settings day of posts for the Whiteboard's calendar drawer: `timezone`, `total`, `more` and `posts` (at most 20, by time), each with `post_id`, `channel`,
`at`, `state` (as in the calendar), `url`, `views` and `watch_ratio` (null until measured), `mission_id` and `title`. 422 for anything but a calendar day.

## GET /api/v1/whiteboard/card/{mission_id}

One card for the Whiteboard's detail panel: `title`, `status`, `pause_reason`, `steps` (each step with its `agent` and `status`) and `lines`, its newest 40
ledger lines with their `agent`. 404 when the card is not in this workspace.

## GET /api/v1/whiteboard/part/{kind}?key=

One part of the Whiteboard for its detail panel, in one shape: `kind`, `key`, `title`, `sub`, `stats` (`label`, `value`), `sections` (`title`, `empty`,
`rows`: `text`, `meta`, and when they apply `mission_id`, `url`, `agent`, `state`), `actions` (`op`, `label`, `cost`, drawn as buttons by the panel) and `note`.
Kinds: `engine`, `market`, `decoded` (key: a day), `spend` (no key: this month by provider; key: an hour, `YYYY-MM-DDTHH`), `provider` (key: a pricing
provider, or a tool with its own key: `cartesia`, `postiz`, `elevenlabs`; also `cap_usd`, null for a tool, and `key_info`, where its key comes from), `parts`, `channel` (key: a reels channel; a booked post counts once), `memory`, `reels`,
`lane` (key: `short` or `long`) and `installs` (key: a day). 404 for a kind or key the board does not have, 422 for a key that is not shaped right.

## GET /api/v1/whiteboard/source/{slug}

One read source: `state`, `words`, `age_hours`, `last_fetch`, `newest_day`, `missing_key` and `key` (`boardkeys.origin`: `name`, `kind` `key` or `file`, `what`,
`origin` `env`, `board` or `none`, `saved_at`, `can_save`, `testable`). Never a key's value. 404 for a slug that is not a source.

## POST /api/whiteboard/posts/confirm (outside `/api/v1`; token and origin as every POST)

Body `{app}`. "Confirm now": queues `button.posts_confirm`, the two reads `reels.measure` makes (receipts onto the post rows, then the platforms' numbers),
for every post of the workspace. Free, no model. One at a time: a second press while one is queued or running answers `{"state": "running"}` and adds nothing.

## POST /api/keys/{name}, /api/keys/{name}/remove, /api/keys/{name}/test (outside `/api/v1`; token and origin as every POST)

Keys typed on the Whiteboard (`cc/boardkeys.py`). Save, body `{value}` (8 to 600 printable characters, no spaces or quotes): written to `board-keys.env` beside
the database (mode 600), read after `.env` by `config._env_pairs`. Refused (`ok: false`, `reason`) for a name the connections list does not know, a key
that is a file (`*_PATH`), or a name `.env` already sets (it is changed there). The answer is `boardkeys.origin`, never the value. Remove takes the
board's copy away. Test makes one free call where the provider has one (OpenAI and Anthropic list models) and answers `state`: `ok`, `refused`,
`unreachable`, `no_test` (tested on first real use) or `missing`, with a `note` that never holds the key. The stream's `whiteboard` and `connections`
names move when the key file changes.

## GET /api/v1/board

Where every video is, in seven columns, from what the database already records (asset status, check result, post status, results). Each column has its
`total` and its newest `items` (at most `cap`, 12). Nothing is guessed: a video sits in the one column its stored state puts it in.

| Column | What it holds | Counts |
|---|---|---|
| `written` | spec written, not rendered (asset status `written`, no post) | videos |
| `stitched` | rendered, not checked (`rendered`, no post) | videos |
| `checked` | passed and not yet booked (`checked`), and held ones (`held`) with the check's reasons | videos |
| `complete` | passed and booked: has a post still `scheduled` (or is `booked` with no post row yet) | videos; one item lists all its channels and times |
| `posted` | posts with status `posted` | posts (each channel has its own time and numbers) |
| `measured` | posted posts that have views, so a part of `posted` | posts |
| `ad_candidate` | `ad_draft` assets staged as paused drafts, plus whether the paid-ads gate is open | drafts |

A video item has `id`, `line` (its opening line), `book` and `book_name`, `format`, `length_s` (the real length once rendered, the writer's estimate before),
and `parts`: the stored parts it used by name (`id`, `kind`, `text`), from the reel's own `tags.parts`. Column extras: `held` and `reason` on the first
three columns and `complete` (`reason` is the check's reasons for a held video, or the pause reason of its card, `Waiting for you to look at it and resume
the card` for a preview; null when nothing is stuck); `channels` (`channel`, `channel_name`, `at`) and `at` (the first) on `complete`; on `posted` and
`measured` the post's `post_id`, `channel`, `channel_name`, `at`, `url`, `views` and `watch_ratio` (null when the post has no number). `parts` at the top
is the count of stored parts per kind. `timezone` names the clock for `at` times. `ad_candidate.gate` is `{have, need}` trial starts for the paid-ads gate.
Changes with the `board` name on the stream. The example is the live database on 2026-12-04, each column cut to its first item.

```json
{
  "app": "demo",
  "cap": 12,
  "parts": {
    "opening": 159,
    "story": 35,
    "ending": 4
  },
  "timezone": "America/New_York",
  "written": {
    "total": 0,
    "items": []
  },
  "stitched": {
    "total": 0,
    "items": []
  },
  "checked": {
    "total": 0,
    "items": []
  },
  "complete": {
    "total": 1,
    "items": [
      {
        "id": "a_s1205-s1r-09",
        "line": "Meditations | Expect Rude People, in 30 seconds.",
        "book": "011",
        "book_name": "Meditations",
        "format": "short",
        "length_s": 31,
        "parts": [],
        "held": false,
        "reason": null,
        "channels": [
          {
            "channel": "youtube",
            "channel_name": "YouTube",
            "at": "2026-12-05T14:00:00Z"
          }
        ],
        "at": "2026-12-05T14:00:00Z"
      }
    ]
  },
  "posted": {
    "total": 440,
    "items": [
      {
        "id": "a_s1119-001-reel",
        "line": "He'd made skis for twenty-two years.",
        "book": "020",
        "book_name": "Ikigai",
        "format": "reel",
        "length_s": 44.8,
        "parts": [
          {
            "id": "part_849e32f507",
            "kind": "opening",
            "text": "He'd made skis for twenty-two years."
          }
        ],
        "post_id": "s1119-001-reel:facebook",
        "channel": "facebook",
        "channel_name": "Facebook",
        "at": "2026-11-19T14:02:04Z",
        "url": null,
        "views": 1,
        "watch_ratio": 0.0442
      }
    ]
  },
  "measured": {
    "total": 317,
    "items": [
      {
        "id": "a_s1119-001-reel",
        "line": "He'd made skis for twenty-two years.",
        "book": "020",
        "book_name": "Ikigai",
        "format": "reel",
        "length_s": 44.8,
        "parts": [
          {
            "id": "part_849e32f507",
            "kind": "opening",
            "text": "He'd made skis for twenty-two years."
          }
        ],
        "post_id": "s1119-001-reel:facebook",
        "channel": "facebook",
        "channel_name": "Facebook",
        "at": "2026-11-19T14:02:04Z",
        "url": null,
        "views": 1,
        "watch_ratio": 0.0442
      }
    ]
  },
  "ad_candidate": {
    "total": 0,
    "gate_open": false,
    "gate": {
      "have": 6.0,
      "need": 50
    },
    "items": []
  }
}
```

## GET /api/v1/product

The Product screen in one read, from stored rows only: no model call, no Linear call, no network, nothing written. `missions` holds the missions in lanes `product` and `pipeline`
by state: `waiting`, `running` (running and paused), `ideas` and `done` (the ten newest). Each has `id`, `lane`, `title`, `status`, `why`, `result`, `created_at`; the full card for a
waiting one is in `/queue`. `signals` are the problems found in the stored numbers (`severity`, `kind`, `title`, `why`, `source_label`, `repo`, `cites`). `health` has collected
`errors` and low-rated `reviews`; `experiments` has PostHog flags and RevenueCat offerings; `shipped` has each shipped fix with its baseline, current number and verdict. `linear`
is `ready` (a key is set; the key itself is never returned), `project` and `state`. `cards` are the engineering cards waiting or running; `repos` and `kinds` describe where fixes
go and what may be proposed (a repo's folder path is left out).

```json
{
  "app": "demo",
  "signals": [{"id": "sig_funnel_paywall_impressions_trial_starts", "severity": "high", "kind": "experiment", "title": "Reduce 89% drop from Saw the paywall to Started a trial",
               "why": "Only 3 of 27 users moved from Saw the paywall to Started a trial over 28 days (11.1% conversion).", "source_label": "28d Funnel Drop", "repo": "app", "cites": ["paywall_impressions", "trial_starts"]}],
  "health": {"errors": [], "reviews": []},
  "experiments": {"posthog": [{"id": "experiment:flag:1091322", "name": "Read visually chapter chips and reading sheet", "flag_key": "read_visually_chapter_reading_enabled", "status": "active", "rollout_pct": 100}], "revenuecat": []},
  "shipped": [],
  "linear": {"ready": true, "project": "Demo", "state": "In Progress"},
  "repos": [{"id": "app", "label": "App repo", "exists": true, "default_branch": "main"}],
  "kinds": [],
  "cards": [],
  "missions": {"waiting": [{"id": "m_1085d56715", "lane": "product", "title": "Reduce 89% drop from Saw the paywall to Started a trial", "status": "waiting", "why": "...", "result": "...", "created_at": "2026-12-04T07:34:26Z"}],
               "running": [], "ideas": [], "done": []}
}
```

## GET /api/v1/ai-usage

Read-only task attribution for the current UTC month. `totals` contains the USD amount and receipt count per budgeted provider across all workspaces. `tasks` groups those same receipts by provider and linked Queue task, or by operation label when no task can be identified. Each row includes its model breakdown. A session that used multiple models keeps its combined cost. A missing model stays unknown.

The `app` query selects the workspace whose task names and IDs may be shown. Other workspaces contribute only aggregate totals. Receipts without a workspace appear separately. `queue` lists active cards with model assignments from their saved plans. `default_models` and the optional `chatgpt_search` switch describe current routing. Opening the report never calls a provider.

`reliability.groups` covers Claude runs carrying outcome metadata for the selected workspace this month. It groups by label, model, role, effort and run type. Each API run counts once on its last settled receipt. A CLI session counts once even when it stops early. `outcomes` counts each stop or failure reason. Divide by `runs` for its share. `cost_per_completion` divides the cost of all attempts by completed runs and is null without completions. A completion measures a model answer, before downstream checks or approvals.

`percentiles` gives the nearest-rank P50, P95 and P99 of API steps or CLI turns. `samples` excludes missing counts, including a killed CLI process that never reported turns. `reliability.review` compares the planning critic's ranking with the original proposal order after deterministic checks, and counts cards held below the pass mark, including missing scores. Historical receipts without these measurements still contribute to provider totals.

## GET /api/v1/settings

What the engine runs on, read only: the limits, monthly caps, active lanes and the lanes that are off, channels with their slots and route
(`postiz` or `local`), formats with their length ranges, scoring settings, the current outside targets and `mix`: what a mix may use (`max_picks` openings
or endings, `within_days` 14, `formats` that draw the opening line, and the reels pool's `books` with their finished `chapters`, read from the drive). Nothing here is a secret.

```json
{
  "app": "demo",
  "limits": {
    "cards_per_lane": 2,
    "cards_total": 8,
    "cards_per_round": 4,
    "decisions_waiting": 3,
    "ideas_per_lane": 3,
    "ideas_total": 20,
    "idea_days": 7,
    "running_missions": 3,
    "posts_per_platform_per_day": 3,
    "min_hours_between_posts": 3,
    "same_book_gap_days": 4,
    "job_max_attempts": 3,
    "stale_lock_minutes": 30
  },
  "caps_monthly_usd": {
    "anthropic": 100
  },
  "timezone": "America/New_York",
  "lanes": {
    "active": [
      "reels",
      "youtube",
      "web"
    ],
    "off": {
      "pins": "Pinterest is paused"
    }
  },
  "channels": {
    "instagram": {
      "slots": [
        "09:00",
        "13:00",
        "19:00"
      ],
      "route": "postiz"
    },
    "tiktok": {
      "slots": [
        "09:00",
        "13:00",
        "19:00"
      ],
      "route": "postiz"
    },
    "youtube": {
      "slots": [
        "09:00",
        "13:00"
      ],
      "route": "postiz"
    },
    "facebook": {
      "slots": [
        "09:00",
        "13:00",
        "19:00"
      ],
      "route": "postiz"
    }
  },
  "judged_channel": "instagram",
  "default_channels": [
    "instagram",
    "tiktok",
    "youtube"
  ],
  "formats": {
    "clip": {
      "min_s": 20,
      "max_s": 90,
      "needs_buy": null
    },
    "promo": {
      "min_s": 15,
      "max_s": 60,
      "needs_buy": null
    },
    "text_hook": {
      "min_s": 10,
      "max_s": 45,
      "needs_buy": null
    },
    "motion": {
      "min_s": 10,
      "max_s": 60,
      "needs_buy": "cartesia"
    }
  },
  "default_formats": [
    "clip",
    "promo",
    "text_hook"
  ],
  "scoring": {
    "min_views": 300,
    "tag_min_posts": 5,
    "tag_min_views": 500,
    "winner_floor": 0.45,
    "shrink": 3,
    "default_baseline": 0.35,
    "success_x": 1.15,
    "kill_x": 0.7,
    "decide_after_days": 8
  },
  "targets": [
    {
      "metric": "watch_ratio",
      "max_s": 30,
      "value": 0.7,
      "source": "UpGrow, Instagram Reels statistics 2026: completion rate by Reel length (no dataset stated; vendor estimate of a related measure, not official). Read 2026-12-04.",
      "since": "2026-12-04T23:03:45Z"
    },
    {
      "metric": "watch_ratio",
      "max_s": 60,
      "value": 0.45,
      "source": "quso.ai video retention benchmarks: median YouTube Short about 45% average view-through (about 508,000 posts, updated 2026-06-29); matches UpGrow 40-50% for 30-60 s. Vendor estimate, not official. Read 2026-12-04.",
      "since": "2026-12-04T23:03:45Z"
    },
    {
      "metric": "watch_ratio",
      "max_s": 90,
      "value": 0.28,
      "source": "UpGrow, Instagram Reels statistics 2026: completion rate by Reel length (no dataset stated; vendor estimate of a related measure, not official). Read 2026-12-04.",
      "since": "2026-12-04T23:03:45Z"
    },
    {
      "metric": "watch_ratio",
      "max_s": 180,
      "value": 0.25,
      "source": "UpGrow, Instagram Reels statistics 2026: completion rate by Reel length (no dataset stated; vendor estimate of a related measure, not official). Read 2026-12-04.",
      "since": "2026-12-04T23:03:45Z"
    }
  ]
}
```

## GET /api/v1/mix/preview?book=&chapter=&openings=&endings=&format=&channels=

What a mix would be, and what making its card would cost. A read: it creates nothing, books nothing and calls no model. A mix is one chapter of one
reels-pool book, one or more openings and one or more endings (stored parts) and a format; the plan is every opening with every ending, so the videos differ
by one part. `book` is the folder name (`014-autobiography-of-benjamin-franklin`), `chapter` a number, `openings` and `endings` comma-separated part ids (1 to
`settings.mix.max_picks` each, different), `format` one of `settings.mix.formats` (the formats that draw the opening line, so a part shows in the video; clip
and motion do not), `channels` optional (the app's default channels). Anything else is `422`; a choice the engine cannot plan (a book outside the pool, a
chapter without a film, a part of the wrong kind, a mix over `max_videos`) is `409` with the reason in `detail`.

- `videos`: the planned videos in order (opening outer, ending inner), each with its `parts` (opening, the chapter's story part when stored, ending) and `when`.
- `schedule`: computed with the lane's own booking rules (`reels.pick_slot` against everything already booked: same-book gap, posts per channel per day, hours
  between posts, the channels chosen), one card day per calendar day. `last` is the last video's time; `reason` says why it takes that long. The lane books at most 15
  days ahead, so a card whose slots run past that pauses (`pauses_after` is the number of videos booked before it does, else null) and needs a Resume; times after
  that point assume you resume. `fits_in_14_days` counts the videos posting within 14 days; `suggestion` is the largest openings x endings, within your choice, that
  fits (null when the whole mix fits).
- `card`: the card's title, days and videos per day, `review` (the Constitution's reasons it would be turned down now, empty when it would pass) and `no_free_slot`
  (the queue limit that would stop it, or null).
- `cost.worst_case_usd`: the worst case of the critic call that scores the card (the only model call making the card needs). Writing, stitching and checking the videos
  happens after the owner's Yes and is not in this number.

Example: Franklin chapter 1, three openings, two endings, the shortest format, default channels, on the live database on 2026-12-04 (videos cut to the first two).
`review` was not empty then because the app-store source check was failing.

```json
{
  "app": "demo",
  "book": "014-autobiography-of-benjamin-franklin",
  "book_name": "The Autobiography of Benjamin Franklin",
  "chapter": 1,
  "chapter_title": "Work hard where people can see",
  "format": "text_hook",
  "channels": [
    "instagram",
    "tiktok",
    "youtube"
  ],
  "formats": [
    "promo",
    "text_hook"
  ],
  "max_videos": 28,
  "openings": 3,
  "endings": 2,
  "videos": [
    {
      "n": 1,
      "opening": {
        "id": "part_8f8fb8c0a9",
        "text": "Nobody is watching, so why work this late?"
      },
      "ending": {
        "id": "part_01e40efa75",
        "text": "Start free with a preview"
      },
      "parts": [
        "part_8f8fb8c0a9",
        "part_eb1f5e2181",
        "part_01e40efa75"
      ],
      "when": "2026-12-05T18:00:00Z"
    },
    {
      "n": 2,
      "opening": {
        "id": "part_8f8fb8c0a9",
        "text": "Nobody is watching, so why work this late?"
      },
      "ending": {
        "id": "part_6988921660",
        "text": "Start free with a preview \u00b7 AI-generated label \u00b7 Atomic Habits credit"
      },
      "parts": [
        "part_8f8fb8c0a9",
        "part_eb1f5e2181",
        "part_6988921660"
      ],
      "when": "2026-12-09T18:00:00Z"
    }
  ],
  "schedule": {
    "first": "2026-12-05T18:00:00Z",
    "last": "2026-12-25T18:00:00Z",
    "span_days": 20,
    "reason": "The Autobiography of Benjamin Franklin may post once every 4 days on a channel (at most 3 posts a day, 3 hours apart), so 6 videos from one chapter are spread over 20 days. The lane books at most 15 days ahead, so the card pauses after video 5 and needs a Resume to book the rest.",
    "pauses_after": 5,
    "fits_in_14_days": 4,
    "within_14_days": false,
    "suggestion": {
      "openings": 2,
      "endings": 2,
      "videos": 4
    }
  },
  "card": {
    "title": "6 mixed video(s) from one chapter on instagram, tiktok, youtube, measured on instagram",
    "days": 6,
    "per_day": 1,
    "review": [
      "the app's numbers are too old or a health check is failing (App Store Connect), so only repair cards and decisions pass until that is fixed"
    ],
    "no_free_slot": null
  },
  "cost": {
    "worst_case_usd": 0.3754,
    "what": "the critic's call that scores the card; writing, stitching and checking the videos costs more later, after your Yes"
  }
}
```

## GET /api/v1/market

One call feeds the whole Market screen: the evidence map, the "inside the reel" panel, the workflow graph with its live trace, and the leaderboard. Reel engine v2 (`cc/market.py`; views in `cc/api.py`). The example below is an example, not yet from live data; the sweep has not run live.

```json
{
  "app": "demo",
  "totals": {
    "captured": 863, "kept": 120, "decoded": 96, "accounts": 245, "patterns": 14, "approved": 0,
    "median_age_days": 17, "gate_x": 3.0, "last_sweep": "2026-12-05T04:10:00Z"
  },
  "decoding": {"done": 96, "of": 120, "running": false},
  "run": {"state": "idle", "started_at": null, "spent_usd": 0.41, "max_usd": 5.0},
  "sources": [
    {"id": "youtube", "label": "YouTube Shorts", "state": "live", "items": 863, "note": null},
    {"id": "own_results", "label": "Our own reels", "state": "live", "items": 164, "note": null},
    {"id": "instagram", "label": "Instagram Reels", "state": "locked", "items": 0, "note": "Needs an Apify key and a priced card"},
    {"id": "tiktok", "label": "TikTok", "state": "locked", "items": 0, "note": "Needs an Apify key and a priced card"},
    {"id": "ad_library", "label": "Meta Ad Library", "state": "locked", "items": 0, "note": "Needs an Apify key and a priced card"}
  ],
  "items": [
    {
      "id": "mi_3f9a1c2b7d", "platform": "youtube", "kind": "organic",
      "url": "https://www.youtube.com/shorts/abc123", "account": "Some Channel", "title": "I read 100 books so you don't have to",
      "thumb": "https://i.ytimg.com/vi/abc123/hqdefault.jpg", "query": "book summary",
      "views": 2400000, "likes": 91000, "comments": 1200, "posted_at": "2026-11-02T15:00:00Z",
      "age_days": 32, "length_s": 41, "views_per_day": 75000, "outlier": 12.4,
      "rank": 3, "of": 100, "top_pct": 0.03,
      "kept": true, "verdict": "strong", "pattern_id": "mp_81c0d2e4aa",
      "dna": {
        "opening": "I read 100 books so you don't have to", "opening_from": "title",
        "on_screen": "100 BOOKS IN 60 SECONDS", "visual": "Hands flipping a stack of books, text over it",
        "hook_type": "promise", "template": "I {did a large effort} so you don't have to",
        "format": "text on footage", "beats": ["claim", "three book ideas, one line each", "ask to follow"],
        "proof": "number of books read", "ask": "Follow for one book a day", "ask_type": "follow",
        "why": "A large effort on the viewer's behalf, with a number.", "basis": ["title", "description", "picture"]
      }
    }
  ],
  "accounts": [
    {
      "account": "Some Channel", "platform": "youtube", "url": "https://www.youtube.com/channel/UC…", "subs": 410000,
      "items": 9, "kept": 4, "median_outlier": 3.8, "top_share": 0.44, "median_views_per_day": 21000,
      "thumbs": ["https://i.ytimg.com/vi/abc123/hqdefault.jpg"]
    }
  ],
  "graph": {
    "state": "idle",
    "nodes": [
      {"id": "youtube", "kind": "source", "title": "YouTube Shorts", "sub": "Official API", "state": "live", "stat": "863 records", "tool": "YouTube Data API"}
    ],
    "links": [{"from": "youtube", "to": "collector", "label": "searched shorts"}]
  },
  "trace": [{"at": "2026-12-05T04:10:00Z", "title": "Pattern library refreshed", "text": "14 patterns linked to their source reels"}]
}
```

Field notes
- `items`: every kept item, plus up to 600 others (most viewed first) so the chart has its background. `kind` is `organic` or `ad`.
  `age_days` is days since posting (for an ad, days live). `outlier` is views ÷ the account's usual views; `null` when that is not known.
  `rank` and `of`: place by views inside its own search, 1 is the most viewed. `top_pct` = rank ÷ of.
  `verdict`: `strong` (kept and decoded into a pattern seen in 3 or more accounts), `study` (kept), `ordinary` (not kept).
  `title` is `""` once the 30-day refresh window has passed (the API fields are blanked; the numbers become `null`). `dna` is `null` until the item is decoded. `dna.basis` says what the decode could see; `transcript` is in it only when the words spoken were available.
  `dna.template` never repeats the source's wording: it is a pattern with blanks in braces (`null` when the model's template copied 6 or more words of the source).
  `dna.hook_type` is one of `question`, `tension`, `contrast`, `promise`, `scene` (the words `cc posts --label-hooks` uses for our own hooks); `dna.opening_from` one of `title`,
  `description`, `picture`; `dna.ask_type` one of `follow`, `save`, `comment`, `share`, `download`, `other`; `dna.format` one of the words in `apps/<app>.market.yaml` `formats`.
- `accounts`: sorted by `kept` then `median_outlier`, at most 40. `top_share` is the share of the account's captured items in the top 10% by outlier.
- `run.state`: `idle`, `running` or `stopped`. `run.started_at` and `run.spent_usd` describe the latest run (null / 0 before the first). `sources[].state` is `idle` (not
  `locked`) for an Apify source whose key exists, because the sweep does not read it yet. `decoding.running` is true while the decode step of a run is going.
- `graph.nodes[].kind`: `source`, `rule`, `agent`, `store` or `person`. `state`: `live` (a source that can be read), `running`, `done`, `idle`,
  `locked` (needs something from the owner; `sub` or `stat` says what) or `off` (built but switched off, such as the judge before it passes its exam; it is `live` once it has passed, with the exam numbers as `stat`, e.g. "right 63% of the time when steady (80% of 150 pairs)", or "right 42% of the time when steady (80% of 150 pairs), needs 60%" while off, or "changes its answer with the order too often (63% steady, needs 70%)" when the steadiness fails).
  `graph.state`: `idle`, `running` or `complete`. The node ids, in pipeline order: sources `own_results`, `youtube`, `instagram`, `tiktok`,
  `ad_library`; then `collector`, `gate`, `vision`, `extractor`, `library`, `scorer`, `approval`, `writer`, `judge`, `maker`, `queue`.
- `trace`: newest first, at most 12. One row per finished step of a run ("Sources checked", "Reels collected and deduplicated",
  "Outlier gate applied", "Pictures and titles read", "Signals extracted", "Pattern library refreshed", "Your pick is needed").
- YouTube is `live` when `GOOGLE_API_KEY` exists or the app's YouTube sign-in token file does (the sweep falls back to the sign-in when the key is refused); its `note` otherwise names both. Data: `market_item`, `market_pattern`, `market_event` (`cc/schema.sql`). The Instagram, TikTok and Meta Ad Library sources are listed and locked; only YouTube is read. `own_results` is a count of our own posted reels and is never copied into `market_item`.
  YouTube's developer policy: stored API data is refreshed or deleted after 30 days, so `cc/market.py expire` blanks title, description, picture link and numbers of older items and keeps our own `dna` and `pattern_id`.

## GET /api/v1/patterns

The Patterns screen: the pattern library with the owner's ticks. The example is an example, not yet from live data.

```json
{
  "app": "demo",
  "judge": {"model": "local:gemma4:31b", "state": "off",
            "exam": {"at": "2026-12-05T10:00:00Z", "model": "local:gemma4:31b", "pairs": 150, "consistent": 0.8, "correct": 0.42, "baseline_shorter": 0.52, "pass_at": 0.6, "passed": false}},
  "counts": {"new": 12, "approved": 1, "held": 0, "rejected": 1},
  "books": [{"code": "014", "slug": "014-autobiography-of-benjamin-franklin", "title": "The Autobiography of Benjamin Franklin"}],
  "patterns": [
    {
      "id": "mp_81c0d2e4aa", "hook_type": "promise", "format": "text on footage",
      "template": "I {did a large effort} so you don't have to", "why": "A large effort on the viewer's behalf, with a number.",
      "reels": 9, "accounts": 6, "median_outlier": 5.2, "score": 7.4, "ours": null,
      "status": "new", "decided_at": null,
      "examples": [{"id": "mi_3f9a1c2b7d", "title": "I read 100 books so you don't have to", "account": "Some Channel",
                    "thumb": "https://i.ytimg.com/vi/abc123/hqdefault.jpg", "url": "https://www.youtube.com/shorts/abc123", "outlier": 12.4, "views": 1840000,
                    "opening": "I read 100 books so you don't have to"}],
      "openings": [{"id": "part_0a1b2c3d4e", "text": "Franklin fixed one habit a week so you don't have to guess where to start", "book": "014"}],
      "card_format": "text_hook",
      "cards": [{"id": "m_5d24c319c7", "title": "The Autobiography of Benjamin Franklin: a reel on the pattern “I {did a large effort} so you don't have to”", "status": "waiting"}]
    }
  ],
  "card": {"usd": 0.36, "what": "The most one click can cost in model calls: one call writing opening lines for each of the 4 books (only for a book with too few stored lines) and the critic scoring the card. Worked out from the size of the prompts; nothing was called to find it."}
}
```

- `card`: the most one "Make a card" click can cost in model calls (the writer plus the critic), so the button can show a price first. No model is called to work it out: it is the
  worst case read from the prompts' sizes, as the mixer's preview does; if that cannot be read, the largest each of the two calls has cost before (`what` says which); `usd` is `null` when neither is known.
  The answer is remembered for ten minutes. Making a card also writes opening lines only when no stored one is left for that pattern and book, so the real price is often the critic's alone.
- `card.blocked`, `card.stale`, `card.refresh` (never remembered, unlike the price): `blocked` is a plain sentence saying why no card can be made now, else `null`. It is set when the app's numbers are more than 2 days old or a health check fails
  (the Constitution's review would turn every card down); `stale` lists the number sources that are too old by plain name ("Apple Ads", "App Store Connect", "RevenueCat", "PostHog", "the website's PostHog"), the only ones a refresh can fix.
  `refresh` is the state of the last free refresh, `{"state": "running" | "idle", "started_at", "finished_at", "errors": [{"source", "reason"}]}`, or `null` when it never ran.
- `card_format`: our format a card from this pattern would use (the Editing map's matching of the pattern's market format, else `text_hook`), `null` when none of our formats can draw an opening line.
  `cards`: the cards already made from this pattern that are waiting, approved, running or paused.

- `patterns`: sorted by `score`, highest first. `score` rises with `median_outlier` and with the number of different `accounts`; a pattern seen in
  one account only is listed last however large its reel was. `ours` is `{"posts": n, "watch_ratio": x}` once our own reels have used the pattern.
- `judge`: the two-at-a-time judge for opening lines (`cc/judge.py`). `state` is `on` only when the stored exam of `model` passed, else `off`; `exam` is `null` until it was run
  (`cc judge exam`). The exam judges pairs of scouted openings (a clear outlier against an ordinary reel, same search, English) in both orders; `correct` is the share of pairs
  where both orders picked the real outlier (a coin flip scores 0.25), `consistent` the share where both gave the same pick, `baseline_shorter` the share where the shorter line was
  the winner. `passed` = `correct` at `pass_at` or more and at least `min_pairs` pairs judged (150 asked; the numbers above are an example, not from live data). While `state` is `off` the writer's own order stands.
  Patterns are grouped by the model (`patterns.role` in `apps/<app>.market.yaml`, at most `patterns.max_usd` a run): reels whose templates are worded differently but make the same move share a pattern; its `template` is the canonical wording.
- `status`: `new`, `approved`, `held` or `rejected`. `examples`: at most 4, best outlier first. `openings`: the lines written for our books from
  this pattern (empty until the writer has run); each is a stored opening in the parts store, so the mixer can use it.
- `score` = `median_outlier` x log2(`accounts`): one account scores 0 (listed last), 2 accounts x1, 4 x2, 8 x3. Ties go to the pattern with more reels.

## GET /api/v1/studio

The Studio form: the video engines with their price and whether their keys exist, the angles, the channels and the studio cards still open. Read only (`api.studio_view`; routes in
`cc/web.py`). Key names only, never a value. The example is an example, not yet from live data.

```json
{
  "app": "demo",
  "engines": [
    {"id": "hybrid_local", "label": "Hybrid Studio", "what": "Fastest & cheapest modular Hook × Body × CTA testing using your real Demo book films",
     "price": "About $0.05–$0.08 a reel", "usd_per_reel": 0.05, "ready": true, "missing_keys": []},
    {"id": "arcads_ugc", "label": "Arcads UGC", "what": "Handheld talking-head creator UGC built specifically to scale 100s of Meta/FB ads",
     "price": "About $2.00 a reel", "usd_per_reel": 2.0, "ready": false, "missing_keys": ["ARCADS_API_KEY"]}
  ],
  "archetypes": [{"id": "auto", "label": "Auto — Brain picks highest-converting angle"}],
  "channels": [{"id": "instagram", "label": "Instagram"}],
  "cards": [{"id": "m_ab12cd34", "title": "UGC Reel (Hybrid Studio): …", "status": "waiting", "created_at": "2026-12-05T10:00:00Z"}],
  "propose": {"max_count": 3}
}
```

- `engines` come from `studio.engine_catalog()`: every engine in order (`hybrid_local`, `veo_hybrid`, `arcads_ugc`, `heygen_ugc`, `creatify_ugc`). `ready` is false while a key is missing, and
  `missing_keys` names the env variables (an "A or B" entry means either works). `usd_per_reel` is the first number of the engine's price label.
- `cards`: studio cards (`template` `studio.reel`) that are `waiting`, `running` or `paused`, newest first.
- `propose.max_count`: the most reel blueprints one propose call can ask for (a larger `count` is cut to it).

## GET /api/v1/search

The Search tab: SEO, AEO and GEO in one loop. Our own pages as read from the live sitemap, a fixed list of 25 questions asked to an AI engine with web search a few times each, who the answers
name and cite, the gaps, and the page cards made from them (`search.view`; routes in `cc/web.py`; config `apps/<app>.search.yaml`). Read only: stored rows, nothing fetched, asked or written.
The example is an example, not yet from live data.

```json
{
  "app": "demo",
  "totals": {"questions": 25, "answers": 50, "named_share": 0.08, "pages": 46, "cited_domains": 61, "cards_waiting": 1, "last_run": "2026-12-05T10:00:00Z"},
  "steps": [{"n": 1, "title": "Reads our own pages", "stat": "46 pages", "state": "done"}],
  "run": {"state": "idle", "started_at": null, "spent_usd": 0.0, "max_usd": 1.5, "note": null},
  "sources": [
    {"id": "site", "label": "Our own pages", "state": "live", "note": null},
    {"id": "claude", "label": "Claude with web search", "state": "live", "note": "2 answers a question"},
    {"id": "visits", "label": "Site visits by source", "state": "live", "note": null},
    {"id": "search_console", "label": "Google Search Console", "state": "locked", "note": "Needs its API switched on and one sign-in"},
    {"id": "gemini", "label": "Gemini with Google Search", "state": "locked", "note": "Needs a yes to use the Google key"},
    {"id": "chatgpt", "label": "ChatGPT with search", "state": "locked", "note": "Needs an OpenAI key with a monthly limit"},
    {"id": "ai_overviews", "label": "Google AI Overviews", "state": "locked", "note": "Needs a paid results service"}
  ],
  "questions": [
    {"id": "q_3f9a1c2b7d", "text": "What are the best apps for video book summaries?", "query": "video book summaries", "group": "book summary apps",
     "demand": null, "google_position": null, "visibility": 0.0, "verdict": "absent",
     "our_page": {"url": "https://www.example.com/learn/…", "title": "…"},
     "engines": [{"engine": "claude", "asked": 2, "named": 0, "best_position": null, "competitors": ["Headway", "Blinkist"],
                  "cited": [{"domain": "makeheadway.com", "url": "https://…", "title": "…"}],
                  "answer": "The latest answer, cut to 1,200 characters…", "at": "2026-12-05T10:00:00Z"}],
     "top_domains": ["makeheadway.com", "apps.apple.com"], "card_id": null}
  ],
  "matrix": {
    "rows": ["book summary apps", "alternatives", "visual learning", "single books", "learning questions", "brand"],
    "cols": [{"id": "google", "label": "Google", "state": "locked"}, {"id": "ai_overviews", "label": "AI Overviews", "state": "locked"},
             {"id": "claude", "label": "Claude", "state": "live"}, {"id": "gemini", "label": "Gemini", "state": "locked"}, {"id": "chatgpt", "label": "ChatGPT", "state": "locked"}],
    "cells": [{"group": "alternatives", "surface": "claude", "questions": 3, "ours": 0.0, "theirs": [{"domain": "g2.com", "share": 0.67}], "gap": true}]
  },
  "domains": [{"domain": "makeheadway.com", "kind": "competitor", "answers": 14, "share": 0.28, "questions": 9, "examples": ["https://…"]}],
  "pages": [{"url": "https://www.example.com/learn/…", "title": "…", "words": 1240, "answer_first": true, "statistics": 3, "quotes": 1, "sources": 4,
             "schema": ["Article", "FAQPage"], "updated": "2026-11-20", "clicks": null, "issues": ["No statistics with a source"]}],
  "visits": {"days": 28, "search": 12, "ai": 1, "social": 40, "direct": 55},
  "latest": [],
  "graph": {"state": "idle", "nodes": [{"id": "site", "kind": "source", "title": "Our own pages", "sub": "Sitemap, one page at a time", "state": "done", "stat": "46 pages", "tool": "Command Center"}], "links": [{"from": "site", "to": "collector", "label": "our pages"}]},
  "trace": [{"at": "2026-12-05T10:00:00Z", "title": "Engines asked", "text": "50 answers kept of 50 asked (4 name us) for $0.62"}]
}
```

- `questions`: in the order of the config (`demand` and `google_position` stay `null` until Search Console is connected). Question ids are `q_` and 10 hex characters of the question text. The answers read
  are, for each question, those of the newest run that asked it (after one full run, that is the run's answers; a run of five questions by hand leaves the other twenty as they were). `visibility` is the share of
  those answers over all live engines that name us (the app, the brand or one of our domains), decided in code from the answer text, the names and the cited addresses, never taken from the model.
  `verdict`: `named` (in at least half), `sometimes`, `cited only` (a link to us, name absent) or `absent` (also for a question never asked: `engines` is then empty). `engines[].best_position` is our best place among the
  names in an answer, 1 is first. `answer` is the newest stored answer. `top_domains` leaves ours out. `our_page` is our page whose title or address shares the most words with the question's `query`, at least half of them, else `null`.
  `card_id` is the waiting, approved, running or paused web-lane card made for this question (its page address is the query as a slug), else `null`.
- `matrix.cells`: one per group × live surface; `ours` is the share of that cell's answers naming us; `theirs` the three most cited other domains with their share of answers; `gap` when the cell has answers, `ours` is under 0.2 and some
  other domain is at 0.4 or more. Locked surfaces have no cells; their column shows as locked.
- `domains`: every domain cited (or named as an address) in those answers, most answers first, at most 40; `totals.cited_domains` counts all. `kind`: `ours`, `competitor`, `store`, `publisher`, `forum` or `other`, from `domain_kinds` in the config.
- `pages`: our own pages from the live sitemap, at most `max_pages` (200). `answer_first` is a direct answer of 40 to 320 characters before the first sub-heading. `issues`: plain sentences, at most 3 a page. `clicks` is `null` until Search Console is connected.
- `visits`: people by source class over the last 28 days from `posthog_web`'s page views; `null` where nothing was collected.
- `steps`: the eight steps; `state` is `done`, `idle`, `running`, `locked` or `off` (reading the pages that win is not built, so `off`; measuring after 28 days needs Search Console, so `locked`).
- `run.state` is `idle`, `running` or `stopped`; `max_usd` is the panel's maximum for one run. `named_share` and `last_run` are `null` before any answer. `latest` is always `[]` for now.
- Graph node ids, in order: `site`, `search_console`, `visits`, `claude`, `gemini`, `chatgpt`, `collector`, `gap_finder`, `page_reader`, `planner`, `approval`, `writer`, `checks`, `publish`, `measure`.

## GET /api/v1/stores

The Stores page (Search tab, "Web · Stores"): what the App Store and Google Play show about the app, read and kept in the `store_snapshot` table (`cc/stores.py`; routes in `cc/web.py`).
**Answers from the table in a few queries: no store, model or network is touched on a request.** The reads happen in the schedule (`stores.refresh`, daily, on, free, GET only) or on `POST /api/stores/refresh`.
Every item carries `source` (`api` a store's own API with our key, `public` a page or API anyone can read, `agent` the read-only agent fetcher, `model`, `drive`) and `at` (when it was read). A source that cannot be read says why in `sources`, in words; nothing is made up.

```json
{
  "app": "demo", "ready": true, "refreshed_at": "2026-12-06T18:00:00Z",
  "run": {"refresh": {"state": "done", "at": "...", "note": "..."}, "fetch": {}},      // state: running | done | stopped
  "sources": [{"id": "asc", "store": "ios", "what": "Listing text per language, ...", "source": "api", "state": "ok",
               "reason": "", "counts": {"languages": 10, "pages": 14}, "at": "...",
               "offer": null}],                                                       // offer: {"action": "fetch", "what": "Ask the agent to ..."} when state is not ok
  "ios": {
    "summary": {"rating": 5, "rating_count": 1, "live_version": "1.6.9", "editable_version": {"id": "..", "version": "1.7.0", "state": "PREPARE_FOR_SUBMISSION", "created": "2026-12-01"} | null,
                "read_at": "...", "source": "public"},
    "lookups": [{"country": "us", "name": "...", "version": "1.6.9", "rating": 5, "rating_count": 1, "source": "public", "at": "..."}],
    "listing": [{"locale": "en-US", "state": "live" | "editable", "version": "1.6.9", "source": "api", "at": "...",
                 "fields": {"name": {"text": "...", "chars": 28, "bytes": 28, "limit": 30, "left": 2}, "subtitle": {}, "keywords": {"limit": 100, "left": 2}, "promotional_text": {}, "description": {}, "whats_new": {}}}],
    "keyword_field": {"text": "...", "chars": 98, "bytes": 98, "limit": 100, "left": 2} | null,
    "ranks": [{"keyword": "book summary", "country": "us", "position": 14 | null, "previous": 18 | null, "results": 200, "source": "public", "at": "..."}],
    "funnel": {"days": 28, "impressions": 0, "page_views": 0, "downloads": 0, "tap_rate": 0.0, "conversion": 0.0, "source": "api", "at": "...", "note": null},
    "pages": [{"id": "..", "name": "CPP-MONEY · Money", "visible": true, "versions": [{"id": "..", "state": "APPROVED", "version": "1"}], "promotional_text": "...", "keywords": {"en-US": ["growth"]}, "source": "api", "at": "..."}],
    "events": [{"id": "..", "name": "New Year", "state": "PUBLISHED", "badge": "...", "start": "2026-12-15", "end": "2027-01-15", "source": "api", "at": "..."}],
    "reviews": [{"id": "..", "rating": 1, "title": "...", "body": "...", "territory": "USA", "at": "2026-12-01", "replied": false, "reply": null, "source": "api"}]   // unanswered first
  },
  "android": {
    "summary": {"rating": 4.3, "rating_count": null, "installs_band": "50+", "read_at": "...", "source": "public"},
    "listing": [{"locale": "en-US", "state": "live", "version": null, "fields": {"title": {}, "short_description": {}, "full_description": {}}, "source": "api", "at": "..."}],
    "reviews": [{"id": "..", "rating": 2, "body": "...", "replied": false, "reply": null, "version": "1.6.9", "source": "api"}],     // Play's API returns about a week of reviews
    "stats": {"file": "...", "days": [], "source": "api", "at": "..."} | null,                                                      // only with the stats bucket (config stores.play_bucket)
    "keyword_listings": [{"key": "habits-focus", "live": false, "source": "drive"}]                                                  // saved on the drive; "live" is what the app's file says
  },
  "tags": {"topic": "tags", "data": {"tags": ["..."]}, "urls": ["https://..."], "opened": [], "note": "", "cost_usd": 0.05, "source": "agent", "at": "..."} | null,
  "ai_answers": {"questions": [{"id": "q_..", "text": "...", "answers": [{"engine": "claude", "named": false, "cited_us": false, "names": [], "at": "..."}]}], "asked": 5, "named": 1, "source": "agent" | null},
  "agent_facts": [{"topic": "tags", "question": "...", "data": {}, "urls": [], "note": "", "source": "agent", "at": "..."}],
  "agent": {"max_usd": 0.25, "room_usd": 0.25, "model": "claude-sonnet-5-5", "reads_only": true, "topics": [{"id": "tags", "what": "...", "store": "ios"}]}
}
```
`sources[].state`: `ok`, `missing` (a key or setting is not there; `reason` names it), `denied` (the store answered 401 or 403: the key cannot read this), `error`, `never` (not read yet). Source ids: `itunes`, `ranks`, `asc`, `play_api`, `play_public`, `play_bucket`.

## GET /api/v1/stores/suggestions

What to do next, from the numbers (`cc/aso_brain.py`): rules only, free, no model. Most useful first. A suggestion set aside with "Not now" is left out and counted in `dismissed`.

```json
{"app": "demo", "refreshed_at": "...", "dismissed": 0,
 "suggestions": [{"id": "s_1a2b3c4d5e", "rule": "rank_11_50", "store": "ios" | "android" | "both", "title": "6 keywords rank 11 to 50: close enough to move up", "why": "...",
                  "evidence": [{"metric": "keywords at 11 to 50", "value": "book summary (US 14); ...", "source": "public", "at": "..."}],
                  "impact": "high" | "medium" | "low", "template": "ios.metadata", "params": {"rule": "rank_11_50", "keywords": []}, "quote_usd": 1.0,
                  "source": "rules" | "model", "status": "open" | "card", "card": null | {"mission_id": "m_..", "status": "waiting"}}]}
```
Rules: unused keyword bytes, a word repeated across name, subtitle and keywords, keywords at 11 to 50, languages with the English text, custom pages with no keywords, unanswered 1 to 3 star reviews, saved Play keyword listings not live, page conversion below our own median, AI answers that do not name the app.
`template` is one of `ios.metadata`, `ios.cpp_keywords`, `play.listing`, `play.keyword_listing`, `reviews.reply`, `ai.app_visibility`. `quote_usd` is the most a card of it may spend on Claude (the template's maximum).

## POST /api/stores/... (outside `/api/v1`; token and origin as every POST)

- `POST /api/stores/refresh` `{app}`: reads every source now (free, GET only), as a worker job (`button.stores_refresh`). `{"ok": true, "state": "running", "job"}`, or `{"ok": false, "reason"}` (one is already running; no stores setup). The page follows `stores` on the stream.
- `POST /api/stores/fetch` `{app, topic, accept_usd}`: the read-only agent, one topic (`tags`, `play_stats`, `competitors`). Quoted first: below the quote it answers `{"ok": false, "needs": "accept", "quote": {...}, "reason": "One fetch costs up to $0.25. Accept that to run it."}` and runs nothing. Accepted: `{"ok": true, "state": "running", "topic", "job"}`; the run is a worker job (`button.stores_fetch`). The answer is stored as a fact (`agent_facts`, `tags`) with its pages and date.
- `POST /api/stores/suggestions/{id}/card` `{app}`: a waiting card in the Queue through the suggestion's template (no model call). `{"ok": true, "id": "m_..", "title", "template"}` or `{"ok": false, "reason"}` (already a card, no free slot, the review turned it down).
- `POST /api/stores/suggestions/{id}/dismiss` `{app}`: "Not now". `{"ok": true, "id"}`.
- `POST /api/stores/suggestions/more` `{app, accept_usd}`: "Find more", the only model pass. Without the accepted quote it answers `{"ok": false, "needs": "accept", "quote": {"max_usd", "model"}}`; accepted: `{"ok": true, "kept": n, "cost_usd"}`; each idea becomes a suggestion with `source: "model"`.

Stream topic `stores` moves with the snapshot table, a refresh or fetch run, and a suggestion set aside or made into a card.

## GET /api/v1/cpp/state?app=

Demo's local CPP Studio (`cc/cpp_studio.py`). **No store credential, store API or model call.** `app` is required. For any app other than the configured studio app (Demo) the body is `{ready:false, versions:[], mascot_library:null}` and a message naming Demo. When the database has not been imported, Demo gets the same empty shape with a different message. A ready body is the design library: versions V1–V7 as stored, reviews, scoped opener feedback, current-design choices, mascot originals and append-only history. `publish_eligible` is false. `store_writes` is false. Image URLs are same-origin `/api/cpp/...` paths. "Design approved" and a current design are local review marks, not publication.

## GET /api/v1/cpp/asset/{sha256}?app=&download=

A registered PNG or JPEG, streamed. `download=1` sets `Content-Disposition: attachment`. Hashed bytes use `Cache-Control: private, max-age=31536000, immutable`. An unknown hash, a symlink or another app is 404. The UI exposes this as `GET /api/cpp/asset/{sha256}` and forwards `Content-Disposition`.

## GET /api/v1/cpp/mascot/{pose}.png?app= and GET /api/v1/cpp/mascots.zip?app=

One of the six original mascot PNGs (`reading`, `explaining`, `thinking`, `celebrating`, `stepping`, `practicing`), or a ZIP of exactly those six images plus `mapping.json` and `prompt-reference.json`. Filenames are `demo-mascot-<pose>.png` and `demo-mascot-library.zip`.

## POST /api/cpp/... (token and origin as every POST)

- `POST /api/cpp/review` `{app, version_id, family, status, notes, revision}`: saves one family/version note. `status` is `unreviewed`, `changes-requested` or `design-approved`. A stale `revision` is 409 and nothing is written. Notes are at most 10,000 characters.
- `POST /api/cpp/current-design` `{app, family, version_id, revision}`: sets that family's current design. `version_id: null` demotes it. A stale revision is 409. This does not change review approval and does not publish.
- `POST /api/cpp/refresh` `{app}` only. Extra fields are rejected. Re-reads registered concept manifests. Unchanged manifests add no versions or events. The request cannot name a directory.

These routes are not on the stores stream and do not start a store read, a model call or a store write.

## GET /api/v1/cpp/publish?app= and POST /api/cpp/publish

Publish (`cc/cpp_publish.py`, docs/stores.md "Publish"). The GET is code only, from the design library and the last store read: `{plan: {pages, skipped, notes, fingerprint}, last}`. Each page is `{page_id, name, family, design: {version_id, label, review, current}, store: {version, state}, action, sets: {APP_IPHONE_67: [{id, md5, label, size}], APP_IPAD_PRO_3GEN_129: [...]}, kept}`; `skipped` is `{name, family, why}`; `last` is the newest `store_pages.publish` card `{id, status, waits_for, handoff, pages: [{name, result, detail}]}` or null.
`POST /api/cpp/publish` `{app, fingerprint}` makes one waiting card for exactly that plan: `{"ok": true, "id", "title"}`, or `{"ok": false, "reason"}` when the plan changed, a publish card is already open, there is no free slot or the review turned it down. Nothing is written to App Store Connect by either route.

## GET /api/v1/editing

The Editing tab: our own reels, the gap against the market, making, the second check, the rulebook, posting. Code: `cc/editing.py`. `graph`, `trace`, `steps` and `run` have the shapes of the Market screen (`graph.state` is `idle`, `running` or `complete`; `trace` newest first, at most 12; `run` is `{state, started_at, spent_usd, max_usd, note}`).

```json
{
  "app": "demo",
  "totals": {"posts": 441, "measured": 96, "above_line": 21, "median_hold": 0.31, "rules": 3, "gaps": 4, "last_pull": "2026-12-05T04:10:00Z"},
  "pass_line": {"value": 0.42, "kill": 0.25, "kind": "own top quarter", "channel": "instagram"},
  "steps": [],
  "items": [
    {"id": "s1205-s1r-09:instagram", "asset_id": null, "channel": "instagram", "book": "011", "book_title": "Meditations", "format": "short", "length_s": 31,
     "hook": "Expect rude people, in 30 seconds.", "hook_type": "promise", "series": "One Rule, 30 Seconds", "posted_at": "2026-11-20T14:00:00Z", "age_days": 14,
     "views": 1840, "hold": 0.47, "likes": 31, "shares": 4, "saves": 9, "above_line": true, "url": "https://www.instagram.com/reel/…",
     "thumb": "/api/v1/poster/011", "pattern_id": null, "parts": {"opening": "…", "story": "…", "ending": "…"}, "comments": 0}
  ],
  "matrix": {
    "rows": ["question", "tension", "contrast", "promise", "scene"],
    "cols": ["clip", "promo", "text_hook", "glimpse", "list", "motion", "short", "other"],
    "cells": [
      {"hook_type": "promise", "format": "list",
       "ours": {"posts": 0, "median_hold": null, "best_hold": null},
       "market": {"reels": 16, "accounts": 10, "median_outlier": 7.97, "pattern_ids": ["mp_…"]},
       "gap": true, "why": "The market's outliers use this in 10 accounts; we have posted none."}
    ]
  },
  "making": {"done": 0, "of": 0, "tools": [{"step": "write", "tool": "Claude"}, {"step": "cut", "tool": "promo_cut and ffmpeg"}, {"step": "voice", "tool": "Cartesia"}],
             "items": [{"asset_id": "a_…", "title": "…", "book": "017", "format": "glimpse", "status": "rendered", "step": "check", "thumb": "/api/v1/poster/017"}]},
  "inspector": [
    {"asset_id": "a_…", "title": "…", "verdict": "ship", "checked_at": "…",
     "checks": [{"name": "Length", "value": "10.9 s", "ok": true, "note": "8 to 14 s for glimpse"},
                {"name": "Loudness", "value": "-14.1 LUFS", "ok": true, "note": "measured, not a gate"},
                {"name": "Captions", "value": "inside the safe area", "ok": true, "note": "measured, not a gate"}]}
  ],
  "rules": [
    {"id": "rule_0a1b2c3d4e", "n": 48, "text": "Keep the music at least 12 LU under the voice.", "applies_to": "reels", "check": "sound",
     "active": true, "created_at": "…", "source": {"asset_id": "a_…", "post_id": null, "at_s": 7.4, "comment": "music too loud"}}
  ],
  "posting": {
    "slots": [{"channel": "instagram", "when": "2026-12-05T14:00:00Z", "title": "…", "status": "booked", "route": "postiz"}],
    "limits": {"per_platform_per_day": 3, "min_hours_between": 3, "same_book_gap_days": 4},
    "reads": [{"label": "24 hours", "due": 0, "done": 12}, {"label": "72 hours", "due": 0, "done": 12}, {"label": "7 days", "due": 2, "done": 10}]
  },
  "graph": {}, "trace": [], "run": {}
}
```

- `items`: every post of ours with a posting or booking date, newest first, at most 500. `hold` is the watch ratio (watch time ÷ length), `parts` is `null` for a post whose reel has no stored part ids, `comments` counts the comments stored for it. `hold`, `null` when the
  platform gave none. `above_line` is `hold ≥ pass_line.value`. `thumb` is a path on the engine (see the poster route) or `null`.
- `matrix`: every cell of rows × cols that has either our posts or market evidence; a missing cell is empty. `ours.median_hold` needs at least 3 measured
  posts. `gap` is true when the market side has at least 3 accounts and ours has fewer than 3 posts; `why` says it in one plain sentence.
  Market formats are mapped to ours by a small table in the engine (`text on footage` → `text_hook` and `glimpse`, `list` → `list`, `talking head` → `other`, …); the view names the mapping in `matrix.note`. `pass_line.kind` is `own top quarter`, or `default baseline` while fewer than 8 posts have a watch ratio.
- `making`: assets of running missions that are written, rendered, checked or held, oldest first. `inspector`: the latest 12 checked or held assets with every check and its measured value; `verdict` is `ship` or `held`. A measure marked "not a gate" (loudness in LUFS, caption boxes inside the safe area from `safe_area` in the reels config) is shown but does not hold a reel. `making.done` counts the reels already checked or booked, `making.of` all reels of running cards. `posting.reads` counts posts old enough for each read: `done` have a read taken at or after that age, `due` do not yet.
- `rules`: newest first; `n` is the rule's number, counted up from 1. `applies_to` is `reels` or `pages`; `check` is `words`, `picture`, `sound`, `captions` or `other`.
- Graph node ids, in order: `results`, `parts`, `market`, `gaps`, `writer`, `sheet`, `maker`, `checker`, `rulebook`, `booker`, `poster`, `measure`, `ad_candidate`.

`GET /api/v1/poster/{book}`: the book's 3:4 poster as an image (read from the stories folder, 404 when there is none). `book` is three digits.

`GET /api/v1/poster/{book}`: the book's newest 3:4 poster as `image/png` with `Cache-Control: public, max-age=86400`; `book` is three digits; any other value or a book without a poster is `404`.

## GET /api/v1/schedules

Every recurring job in one list, for the Settings screen (`cc/schedule.py`; route in `cc/web.py`; tests `tests/test_schedule.py`). Read only. Each job says what it does, which models it calls, how often it runs, what a run
costs, when it ran last and when it is next due; the owner switches a job and changes how often it runs with `POST /api/schedules/{id}`. Defaults come from `config.yaml`; a change is stored in the database
(`setting` rows `schedule.<id>`, and a log of the newest 30), and `config.yaml` is never rewritten. The example is an example, not yet from live data.

```json
{
  "app": "demo",
  "timer": {"installed": false, "every_minutes": 15, "last_tick": "2026-12-04T11:34:59Z"},
  "timezone": "America/Los_Angeles",
  "month": {"spent_usd": 2.47, "cap_usd": 100, "scheduled_usd": 6.4},
  "jobs": [
    {
      "id": "brain.morning", "group": "decisions", "title": "Morning planning round",
      "what": "The planner reads the numbers and writes mission cards; the critic scores each one before it reaches the Queue.",
      "calls": [{"role": "ceo", "model": "claude-opus-5-5"}, {"role": "critic", "model": "claude-opus-5-5"}],
      "uses_model": true, "est_usd": 0.25, "est_note": "about 25 cents a run, from the last 5 runs",
      "enabled": true,
      "every": {"kind": "daily", "hour": 6},
      "default": {"enabled": true, "every": {"kind": "daily", "hour": 6}},
      "choices": ["hours", "daily", "weekly", "monthly"],
      "last_run": "2026-12-04T14:02:11Z", "last_result": "3 cards proposed, 2 waiting for you, 1 turned down.",
      "next_due": "2026-12-05T14:00:00Z", "changed_at": null
    }
  ],
  "changes": [{"at": "2026-12-05T06:10:00Z", "id": "search.run", "from": "off", "to": "weekly, Monday 05:00", "by": "owner"}]
}
```

- `jobs`: every recurring thing the tick can start, grouped in this order: `decisions` (`brain.morning` the planning round, `brain.judge` verdicts on finished missions, `retro.weekly` the weekly review, `scout.weekly` the weekly AI radar),
  `reels` (`market.run` the sweep, decode and grouping; `judge.exam` the judge's exam; `reels.score_tags`; `ads.stage_winners`), `search` (`search.run` our pages and the engines; `search.propose` the planner's pick of page cards), `stores` (`stores.refresh` reads the stores, on by default, free; `stores.agent_fetch` the read-only agent, **off by default**, each fetch capped),
  `numbers` (`collect.<source>`, one per source in `collect_every_hours`: what it pulls). `market.run`, `judge.exam`, `search.run` and `search.propose` are **off by default**: the owner switches them on.
- `calls`: the model roles a job uses with the model each role maps to today; empty when it calls no model. `uses_model` is `calls` being non-empty. The judge's exam shows `{"role": "judge", "model": "local:…"}`: a local model, which costs nothing.
- `est_usd`: what one run usually costs: the mean of the last five days with `spend` rows under the job's labels, else the job's own configured maximum, else `0`; `est_note` says which. `month.scheduled_usd`: the enabled jobs' estimates times their
  runs in a 30-day month (hours: 720 ÷ hours, daily 30, weekly 30 ÷ 7, monthly 1). `month.spent_usd` and `cap_usd` are the model spend and the monthly cap.
- `every`: one of `{"kind": "hours", "hours": 6}`, `{"kind": "daily", "hour": 6}`, `{"kind": "weekly", "day": "mon", "hour": 7}`, `{"kind": "monthly", "day_of_month": 1, "hour": 7}`. Hours are whole hours in `timezone`.
  `choices` lists the kinds the job may use (a numbers job: only `hours`). A job runs once per period (day, ISO week, month); a job that was missed (the Mac was off) starts at the next tick after its time.
- `default`: what `config.yaml` says (or the build's own choice for the four new jobs). `changed_at` is when the owner last changed the job, `null` when it is as the default. `changes` is the log, newest first, at most 30; `from` and `to` are plain wording.
- `last_run` and `last_result`: when the job last started and one plain line about what it did; `null` when not known (a job that has never run, or one with no readable result).
- `next_due` is `null` when the job is off; otherwise the time it would next start (the present time when the next tick would start it). With the timer not installed nothing starts by itself, which `timer.installed` says (read as in `status`).
- A job that is off is skipped by the tick; it can still be run by hand from its own screen or command. Switching a job on, or changing its time, never starts it at once: a run that would start because of the change waits for the next time.

## GET /api/v1/templates

A bare JSON list, one item per template (every kind of card the planner can make), in registry order.

```json
{"id": "studio.reel", "what": "…", "covers": "what a yes covers",
 "version": 0, "settings": {"show_me_first": true, "ask_before": [], "retries": 3, "claude_max_usd": 1.0, "models": {}},
 "defaults": {"show_me_first": true, "ask_before": [], "retries": 3, "claude_max_usd": 1.0, "models": {}},
 "locked": true, "locked_why": "No card of this kind has finished a live run yet, so you always see the first one before it posts.",
 "steps": ["studio.render", "studio.check", "studio.book", "reels.measure", "reels.result"], "askable": ["studio.render", "studio.check", "studio.book"],
 "roles": [{"role": "worker", "default": "claude-sonnet-5-5"}], "model_choices": ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5", "local:gemma4:31b"],
 "connections": [{"id": "ffmpeg", "name": "ffmpeg", "state": "live", "note": "ready", "any_of": false}],
 "history": [{"version": 1, "at": "2026-12-06T09:00:00Z", "note": "fewer tries", "changes": ["retries 3 → 2"]}], "cards": 4,
 "key": "studio.reel", "name": "Studio reel",
 "flow": [{"order": 1, "type": "studio.render", "label": "Studio render", "what": "Renders the approved Studio reel to video.",
           "code": {"file": "cc/studio.py", "line": 577, "function": "render"}, "gated": true, "publishes": false, "when": "each day of the card",
           "roles": ["worker"], "connections": ["ffmpeg", "CARTESIA_API_KEY"], "stops_for_you": null}],
 "counts": {"waiting": 1, "ready": 0, "running": 1, "blocked": 0, "results": 1, "done": 1},
 "recent": [{"mission_id": "m_5d24c319c7", "title": "…", "phase": "running", "at": "2026-12-06T09:00:02Z"}]}
```

- `key` is the template id; `name` its short plain name. Every card carries the key (`template_key` in the queue and runs).
- `flow`: the steps a card of this template makes, in run order, read from the job registry and the template profile (never typed in per template). `what` is a plain line (the handler's docstring when there is no plain line); `code` is where the handler lives (`file` relative to the repo, `line` of its `def`, `function`), or `null` with `what` saying so when the step has no handler; `gated` is the registry's flag (a gated step needs a valid approval); `publishes` is true for a step that posts or submits; `when` is in words ("each day of the card", "once, 169 h after the last post", "at 24 h, 72 h and 7 days after the last post", "once, when the card runs"); `roles` the model roles the step calls; `connections` what the step needs (a group of alternatives reads "A or B"); `stops_for_you`: `"show me first"` (the first publishing step, while the first run is shown first), `"ask before"` (a step in the settings' `ask_before`), `"needs a Claude session"` (a handoff step) or `null`. `stops_for_you` follows the settings now in force, so it can change when a version is saved; a card made earlier keeps its own `run`.
- `counts`: the template's cards by `phase` (`you` counts as `waiting`, `stalled` as `running`; `idea` cards are not counted). `recent`: the newest 10 cards by last change, `{mission_id, title, phase, at}`. `cards` is the sum of `counts`. One query serves every template.

- `settings` is what new cards get (version `version`; `0` is the defaults). Cards already made keep the version they were made from. `defaults` is what version 0 means now: `claude_max_usd` is the higher of $1.00 and twice the most any finished card of the template has spent on Claude.
- `show_me_first`: the owner's choice. While `locked` is true (no card of the template has finished a live run: a card of it that ended `done` with one of its publishing steps run for real, or any step for a template that publishes nothing) the first run is shown first whatever this says; the editor shows it on and fixed, with `locked_why`.
- `ask_before`: step types from `askable`; the card stops before each (reason `ask: <step>`) every day it runs. `steps` also lists the read-out steps (`….measure`, `….result`), which are queued by time and cannot be asked about. A decision template has no steps.
- `retries` 1 to 5 (tries per job; replaces `limits.job_max_attempts` for that card). `claude_max_usd` 0 to 20 (a card stops and asks once its own Claude spend reaches it; 0 means no Claude spend at all). `models`: `{role: model}` for the roles in `roles` only; a value is one of `model_choices` (the models in config.yaml, and `local:<tag>` for each Ollama model installed). A role left out uses config.yaml. Giving a role the model config.yaml already names removes the override. Local models also need `local.enabled` in config.yaml (yours to switch on): a card that uses one while it is off fails preflight.
- `connections`: what the template needs, with each one's state as in `GET /api/v1/connections`; `any_of` is true for members of a group where one is enough (two voice providers).
- `history`: newest first. `changes` are plain sentences.

## GET /api/v1/connections

A bare JSON list: what the app uses and whether it is there. Only names are shown; a key's value is never read out. Cheap and offline (a key is looked for by name in the env files, a tool on the PATH, an Ollama model in `ollama list` kept 60 seconds, a sign-in by its token file).

```json
{"id": "yt-dlp", "name": "yt-dlp", "kind": "tool", "check": "yt-dlp on the PATH", "state": "missing", "note": "not installed, free", "fix": "Install it: brew install yt-dlp.", "used_by": []}
```

`kind`: `model | local model | tool | key | sign-in`. `state`: `live` (there, and a template needs it), `idle` (there, no template needs it yet), `missing` (not there; `note` says why, e.g. "no APIFY_TOKEN saved", "Ollama is not running", "not signed in: run `cc youtube auth`"), `locked` (there, but a switch the owner holds keeps it off: local models while `local.enabled` is false in config.yaml). `fix` is a plain sentence when `state` is `missing`, else `""`. `used_by` lists template ids. Ids: the model name, the env name (`POSTIZ_API_KEY`; `APPLE_ADS_*` means any name that starts `APPLE_ADS_`), the tool name, `local:<ollama tag>`, `signin:youtube`, `signin:search`.

## GET /api/v1/stream

Server-sent events (`text/event-stream`). Every 3 seconds the server reads a small fingerprint per endpoint (latest mission and job `updated_at`,
posts by status, asset counts by status, newest data pull, stop switch, tick time, newest fact and spend row, the config files' modified times) on a short
connection that is closed again, so no database lock is held between checks. It sends nothing for a quiet period, one `changed` event when a fingerprint
moved, and a comment line every 25 seconds so a proxy keeps the connection open. The stream starts with a comment; the client loads the
endpoints once, then reloads only the ones named. Names are the endpoint names above (`status`, `flow`, `queue`, `ideas`, `product`, `posts`, `parts`, `board`, `settings`, `market`, `patterns`, `studio`, `editing`, `search`, `stores`, `schedules`, `runs`, `templates`, `connections`). `templates` moves when a template's settings are saved; `connections` when the env file or a token file changes or the worker goes on or off. `runs` moves on every new run line and every job heartbeat; `queue` also moves on a new run line and when the worker goes on or off; `status` moves when the worker goes on or off or changes job.

```
: connected

: heartbeat

event: changed
data: {"endpoints": ["flow", "queue", "ideas"]}
```

## POST /api/templates/{id} (outside `/api/v1`)

Needs the engine's token. Body `{"settings": {…}, "note": "why"}`: any of `show_me_first`, `ask_before`, `retries`, `claude_max_usd`, `models`, `agent`, laid over the version now in force, saved as the next version. `note` is optional (300 characters).
`200 {"ok": true, "version": 2, "template": {…the item as in GET /api/v1/templates…}}`. `422` with `detail` in plain words when a setting is wrong ("retries must be a whole number from 1 to 5"), when a setting is unknown (only the six exist; `agent` must be true or false, and true only for a template with `agent_capable`) or when nothing changed ("Nothing changed."); `404` for an unknown template; `403` without the token.
New cards use the new version; cards already made keep theirs.

## POST /api/missions/{id}/plan (outside `/api/v1`)

Needs the engine's token. Changes how one waiting card runs. Body `{"run": {…}}` with any of the same six settings, checked the same way, laid over the card's own settings (`ask_before` is checked against that card's template).
`200 {"ok": true, "card": {…the card as the Queue shows it, with its new signature, quote and preflight…}}`. The card's `signature` changes, so a yes given before this one no longer counts (`decide` answers `409` "card changed since it was shown"); send the new `signature`.
A run line is written for you: "You changed the plan: retries 3 → 2". Nothing changed is `200` with the card as it was. `409` when the card is not waiting for its yes or is a question, or a setting is wrong (`detail` in plain words); `404` for an unknown card.

## The agent worker (`agent.code`)

A template that writes code (`product.fix`, `product.feature`, `pipeline.fix`, `product.experiment`, `web.sitemap`, `seo.page`, `aeo.page`, `refresh.page`) has `agent_capable: true` in `GET /api/v1/templates`
and the setting `agent` (true by default for them). With it on, the card has the step `agent.code` right after its handoff step; the handoff step then only writes the brief. `flow` shows the
agent step with `stops_for_you: "review the draft PR"` and the `worker` role (the model the agent runs on). The agent works in its own copy of the repo (`data/worktrees/<mission id>`),
runs Claude Code headless, runs the repo's checks (one fix round) and opens a draft pull request. It never merges, never pushes the default branch and never forces. Its lines in the run are kind `agent`
(one per tool use). When the draft PR is open the run gets a `done` line with `data` `{pr_url, branch, files, cost_usd}` and the card pauses.
The card stops in one of these ways (`need`, `phase_why`; the Queue card also has `pr_url`):
- `review`: the draft PR is open (`pr_url`). Resume means "I merged it" (the step ends, no second run); Stop closes the card.
- `look` covers an unchanged repository, failed checks after the fix round, a timeout, or the stop switch. `phase_why` gives the reason. If the run has an `investigation`, a bare Resume returns 409. Other retryable stops can resume in the same worktree.
- `limit`: "Claude limit: …". The agent is killed before it passes the card's Claude maximum (less everything the card has spent in its life). **Resume gives no new allowance**: it returns 409 ("Resume does not refill it") while the card is over its maximum. The owner raises that card's limit on purpose with `POST /api/missions/{id}/raise_limit`.
A card's first run of this kind stops at `preview` before the agent starts, with no exemption.
The agent is off by default for all eight code templates (`settings.agent` is false), and `agent.code` pauses with `look: the agent sandbox has not passed its check yet` until the setting `agent.sandbox_verified` is `1`. Only the CEO session sets it, after a supervised check.
When it runs, Claude Code is `--restricted --bare` (file tools and `git diff` / `git status` only; no shell, no web), in `sandbox-exec` that writes only to its worktree, with a throwaway HOME and no ssh agent, gh login or key but `ANTHROPIC_API_KEY`. The repo's checks are run by the worker in a second sandbox with no network. It pushes only `cc/*` branches, never forced.

### POST /api/missions/{id}/retry-finding

Send the selected `app`, the current investigation's `job_id` and `recorded_at`, and up to 1000 characters of new `evidence`. The endpoint requires the engine token. It rechecks the original approval before queuing the same coding step and returns 409 for a stale finding or unchanged evidence. The existing budget stays in force. The worker receives both the previous finding and the new evidence.

### POST /api/missions/{id}/raise_limit

Needs the engine's token. Body `{"to_usd": 8}` (above the card's current maximum, above what it has spent, at most $20, two decimals). Only for a card paused at "Claude limit". The new maximum is written into the card, which is signed again by this act; a ledger line ("You raised this card's Claude limit from $5.00 to $8.00") and a recorded owner decision (`mission:<id>` / `owner.raise_limit`) are kept; then the card resumes. `200 {"ok": true, "id", "from_usd", "to_usd", "spent_usd"}`; `409` with `detail` for any other card or an unusable figure; `422` for a bad body; `404`; `403` without the token. The Queue shows it as a field with an in-page confirm.

## POST /api/missions/{id}/agent (outside `/api/v1`)

Needs the engine's token. No body. For a card paused on a handoff (`need` `handoff`, "needs a Claude session"): makes the agent version of it, the same card with `agent.code` added and a Claude maximum of at least $5.00,
as a new waiting card (the old card closes as replaced, its locks are released). The owner gives the new card a fresh yes with its quote.
`200 {"ok": true, "mission_id": "m_..."}` (the new card). `409` with `detail` when the card is not paused on a handoff, is already an agent card, or its template has no code for an agent ("… has no code for the agent to write."); `404` for an unknown card; `403` without the token.

## POST /api/mix (outside `/api/v1`)

Makes the card for a mix. It needs the engine's token (`X-CC-Token`) and a local host and origin, like every other POST. Body: `app`, `book`, `chapter`,
`openings`, `endings`, `format` and optional `channels`, as in the preview. It builds the plan into a `reels.daily` card (`Draft.plan`: the same steps, checks,
limits, preview rule and judging as any reels card), then does what promoting an idea does: a free slot is needed first, then the Constitution's review, then the
critic (a model call). The reply has promote's shape: `200 {"ok": true, "status": "waiting", "id": "m_..."}` (a card for the owner's Yes in the Queue), or `409` with
`detail` ("No free slot, so no card was made: ..." or "The review turned it down: ..." or "The critic scored it N of 10, below the 8 pass mark: ..."; a card the review
or the critic turned down is stored as `rejected` with the reasons), or `503` when the model could not be reached. Nothing is written, rendered or posted until the
owner says Yes to the card.

## POST /api/product/quick-fix (outside `/api/v1`)

Makes a waiting engineering card from one detected problem, from stored data with no model call (`product.quick_fix` with a `signal_id`). Needs the engine's token like
every other POST. Body: `app` and `signal_id` (an `id` from `/api/v1/product` `signals`). The reply is `200 {"ok": true, "id": "m_...", "title", "kind", "repo"}`, or
`200 {"ok": false, "reason": "...", "id": null}` when no card was made (for instance the problem is no longer found). The new interface turns the second into a refusal.

## POST /api/market/patterns/{id}/decide (outside `/api/v1`)

Body `{"app": "demo", "action": "approve" | "hold" | "reject" | "reset"}`. Needs the engine's token (`X-CC-Token`) like every other POST. Answers `{"ok": true, "status": "approved"}`, or
`{"ok": false, "reason": "…"}` in plain words. It only records the owner's tick; nothing is written, made or posted by it.

## POST /api/market/run (outside `/api/v1`)

Needs the engine's token. Body `{"app": "demo"}`. Starts one run of the loop in the background: check sources, collect, gate, decode, refresh patterns. Only free
sources are read. The decode step calls Claude through `cc/llm.py` and stops at the run's maximum (`run.max_usd`). Answers
`{"ok": true, "state": "running"}`; `{"ok": false, "reason": "A run is already going."}` if one is; refused while the stop switch is on.

## POST /api/market/patterns/{id}/write (outside `/api/v1`)

Needs the engine's token. Body `{"app": "demo", "book": "014"}`. Only for an approved pattern. Writes opening lines for that book from the pattern (one Claude call
through `cc/llm.py`), checks them (claims scan, no source wording), stores the survivors as openings in the parts store marked as coming from
the market, and answers `{"ok": true, "openings": [{"id": "part_…", "text": "…"}], "usd": 0.01, "judged": false}` (`judged` is true when the judge ranked the lines before the best were kept). It makes no card and posts nothing.
When the model cannot be reached, or the monthly budget or stop switch blocks it, the reply is still `200` with `{"ok": false, "reason": "..."}` in plain words, as for the product routes; so is a pattern that is not approved, an unknown book, or no line passing the checks.

## POST /api/market/patterns/{id}/card (outside `/api/v1`)

Needs the engine's token. Body `{"app": "demo"}` (a `book` in the body is ignored). One click on a pattern makes ONE reels card of seven videos, one a day, spread over every book in the reels pool. The click is the owner's tick: a new or held pattern becomes approved.
The books are taken in turn, the one posted longest ago first (b1 b2 b3 b4 b1 b2 b3), so a book comes back only after the others; with fewer books than the same-book gap in days, each book is used once. Each video has its own opening, written from the pattern for its own book
(stored lines no card uses are reused first; one writer call per book that lacks them; a book with no line passing the checks is left out); the ending is the one best stored ending for all seven; each book's chapter is its least-used one.
The card is built, reviewed and scored as any other card. **The critic's score never holds it back**: the card waits with the score and reasons on it and the owner decides (`critic.asked_by_owner` is true); the review's hard rules (queue room, locks, fresh numbers, claims) still decline.
Answers `{"ok": true, "id": "m_…", "title": "Seven reels on the pattern “…”", "videos": 7, "openings": ["…", …], "usd": 0.04, "critic": {"score": 4.5, "pass_mark": 8.0}}`, `usd` being what the model calls of this click cost.
Anything that stops it is `200` with `{"ok": false, "reason": "…", "usd": 0.0}` in plain words: no such pattern, rejected, none of our formats fits, a card from this pattern already waits, runs or is paused, fewer than two readable books, no ending stored, old numbers (`card.blocked`),
fewer than two books with a usable opening (`usd` then says what the writing cost), no queue room, model trouble. Nothing is posted.

## POST /api/numbers/refresh (outside `/api/v1`)

Needs the engine's token. Body `{"app": "demo"}`. Pulls the five number sources (RevenueCat, PostHog, the website's PostHog, Apple Ads, App Store Connect) once, which is free, in the background, and answers at once
`{"ok": true, "state": "running"}`; a second call while one runs starts nothing and answers the same. Its state is `card.refresh` of the patterns view (setting `collect.refresh`); a run that started over ten minutes ago and never finished counts as idle.
The `patterns` entry of the stream moves when a source is pulled and when the refresh state changes. `POST /api/market/patterns/{id}/card` now declines first, with `card.blocked`'s sentence and `usd` 0, when the numbers are old.

## POST /api/editing/comment (outside `/api/v1`)

Needs the engine's token. Body `{"app", "asset_id" | "post_id", "at_s": 7.4, "text": "music too loud"}`. Turns the comment into one active rule with one small Claude call
(`parse`, prompt `rule-from-comment.md`) and stores the comment inside the rule's `source`. Answers `{"ok": true, "rule": {…as in `rules`…}, "usd": 0.001}` or `{"ok": false, "reason": "…"}` (model trouble, an unknown post or reel, an empty comment); nothing is stored then. Always `200`.

## POST /api/editing/rules/{id} (outside `/api/v1`)

Needs the engine's token. Body `{"app", "active": false}` or `{"app", "text": "…"}`. Switches a rule on or off, or rewords it. Answers `{"ok": true, "rule": {…}}` or `{"ok": false, "reason": "…"}`.
Active reel rules whose check is `words` go into the writer's brief as `owner_rules`; every active reel rule goes into the picture check, which reports a broken rule by number and so holds the reel.

## POST /api/editing/gap (outside `/api/v1`)

Needs the engine's token. Body `{"app", "hook_type", "format"}`. Makes one reels card for that cell of the map, for one free book, through the same Constitution review, critic call and queue limits as any card, asking the writer for that hook type and citing the market patterns behind the cell in the card's `why`.
Answers `{"ok": true, "id": "m_…", "title": "…"}` or `{"ok": false, "reason": "…"}` (the lane is full, no book is free, the format cannot be made yet, the critic scored it too low, the model cannot be reached). Always `200`.

## POST /api/studio/propose (outside `/api/v1`)

Asks the Creative Strategist for reel blueprints and makes waiting cards from them. Needs the engine's token (`X-CC-Token`) like every other POST. Two steps: `confirm: false` is a
quote (no model call, nothing made); `confirm: true` calls Claude and makes the cards. Always `200`.

Body (all but `app` optional): `{"app": "demo", "channels": ["instagram"], "engine": "hybrid_local", "archetype": "auto", "count": 2, "focus": "", "confirm": false}`.
`engine` is an `engines[].id`, `archetype` an `archetypes[].id`, `channels` ids from `channels` (unknown ones are dropped; none left means `["instagram"]`), `count` 1 to `propose.max_count`.

Quote (`confirm: false`):
```json
{"ok": true, "confirm": false, "worst_case_usd": 0.0612, "cards": [], "prompt_source": "draft", "prompt_version": null,
 "reason": "Brainstorming 2 full reel blueprint(s) costs at most $0.06 (Claude). Press again to confirm."}
```
Made (`confirm: true`): the cards are waiting for the owner's Yes in the Queue; nothing renders, books or posts before that.
```json
{"ok": true, "confirm": true, "cards": [{"id": "m_ab12cd34", "title": "UGC Reel (Hybrid Studio): …"}], "cost_usd": 0.0187, "prompt_source": "draft", "prompt_version": null, "reason": null}
```
Refusals keep the same keys without the numbers: `{"ok": false, "confirm": false, "cards": [], "reason": "..."}` for an unknown engine ("Unknown video engine 'x'."), an engine whose keys are missing
("Arcads UGC needs ARCADS_API_KEY in your env file first. Pick Hybrid Studio or Google Veo Hybrid to generate today, or add ARCADS_API_KEY."), a concept the review turned down
(`confirm` true, the first reason), or model trouble ("The monthly model budget is used up, so no reel concepts was made."). `prompt_source` is `langfuse`, `draft` or `custom`.

## POST /api/search/run (outside `/api/v1`)

Needs the engine's token. Body `{"app": "demo"}`. Starts one run in the background: read our own pages (sitemap, at most 200, one at a time), ask the live engines every question twice with web search,
find the gaps. The asking calls Claude through `cc/llm.py` and stops before the run's maximum (`run.max_usd`) would be passed. Planning cards is not part of a run (see `propose`). Site visits are not
refreshed by it: they come from the daily collection. Answers `{"ok": true, "state": "running"}`; `{"ok": false, "reason": "A run is already going."}` if one is; refused while the stop switch is on.

## POST /api/search/questions/{id}/card (outside `/api/v1`)

Needs the engine's token. Body `{"app": "demo", "kind": "page" | "refresh" | "compare"}`. Makes one web-lane card for that question through the existing page templates: `page` the question-and-answer page
(`aeo.page`), `compare` the search page (`seo.page`) with a comparison topic. Its keywords are the question's query and close variants, its reason is built from the stored answers (who is named instead of us, which
domains are cited). The Constitution's review, the critic (a model call) and the queue limits apply as for any card; a coding session then opens the pull request and the owner merges. Answers
`{"ok": true, "id": "m_…", "title": "…"}` or `{"ok": false, "reason": "…"}` in plain words, always `200`: no such question, nothing asked yet, a card already waiting or running for it, a page at that address
already exists, the web lane is off or full, the review or the critic turned it down, or model trouble. `refresh` (template `refresh.page`, the search lane) makes a card whose result is a pull request that
rewrites our existing page for that question: its brief carries the page's address and title, the question and its variants, the page's stored faults and numbers, and who the stored answers name and cite instead of us, and tells the session
to keep the address, add a direct answer, two statistics with linked sources, one named quotation and the missing markup, update the date modified and change nothing else (no model call writes it; nothing invented). It is refused, in plain words, when there is no page of ours near the question or when a card for that page (or question) is already waiting, approved, running or paused.

## POST /api/search/propose (outside `/api/v1`)

Needs the engine's token. Body `{"app": "demo"}`. One model call reads the gap table and our pages' issues and picks at most two cards from the biggest gaps; each pick (`page`, `compare` or `refresh`) goes through the same route as above. The weekly scheduled job treats "no gap" as a normal result: its last result reads "No gap worth a card this week".
Answers `{"ok": true, "cards": [{"id", "title"}], "held": [{"title", "reason"}], "usd": 0.02}` (`usd` is the pick and the critic's scores), or `{"ok": false, "reason": "…"}` when there is no gap to plan from or on model trouble.

## POST /api/schedules/{id} (outside `/api/v1`)

Needs the engine's token. Body `{"app": "demo", "enabled": false}` and/or `{"app": "demo", "every": {…one of the shapes above…}}`, or `{"app": "demo", "reset": true}` to go back to the default (on its own).
Bounds: `hours` 1 to 168; `hour` 0 to 23; `day` one of `mon`…`sun`; `day_of_month` 1 to 28; the kind must be in the job's `choices`. Answers `{"ok": true, "job": {…as in jobs…}}` or `{"ok": false, "reason": "…"}` in plain words (always `200`;
an unknown app is `404`). It changes when a job runs and nothing else: no cap, limit or model is changed here. The same change from a terminal: `cc schedule set <id> [--on|--off] [--every hours:6|daily:6|weekly:mon:7|monthly:1:7] [--reset]`; `cc schedule list` prints the table.


## OpenAI (read-only effects of the engine)

Role models and template `model_choices` may include `openai:<model>`: only models the key's project allows and the shared rate catalog prices, while the effective OpenAI monthly budget is above zero. Connections gain `openai:models` (name "OpenAI models allowed: N", state `locked` at 0 with the dashboard fix in its `note`) and one `openai:<model>` row per usable model. The Search tab's ChatGPT source is `locked` with its reason in `note` until a model is usable.

## Task and prompt inspection

The operator UI supplies the selected workspace in the `app` query parameter. These are read-only endpoints under `/api/v1`.

| Endpoint | Returned information |
| --- | --- |
| `GET /history?app=A&q=term&offset=0` | Total matching tasks and up to 25 records, including declined, imported and closed work. Search matches title, ID or status. |
| `GET /runs/{mission_id}?app=A&after=0` | Steps including jobs added during execution, job IDs, events after the cursor, outcome and the latest 50 named prompt receipts. Another workspace's ID returns 404 when scoped. Continue with the last event ID to read more. |
| `GET /prompts?app=A` | Known prompt names, purposes, areas, related templates and schedules, plus the configured Langfuse console address. |
| `GET /prompts/preview?app=A&name=N` | Redacted current instructions, source and published version when available. A known Langfuse version includes a console link when the project is configured. Unknown or out-of-scope names return 404. |
| `GET /prompts/uses?app=A&before=ID` | Newest recorded uses first. The UI displays 25 and uses the 26th row to detect another page. |
| `GET /prompts/uses/{id}?app=A` | A completed named call's redacted system instructions, model, cost and recorded trace and task references. Another app's receipt returns 404. |

Set `langfuse_ui_url` and `langfuse_project_id` for console links. These settings do not grant access or affect worker credentials. Reading a prompt does not run the model. Historical calls, failures and unnamed calls have no local prompt receipt. Current instructions are never substituted for a missing historical record.

## Approving execution and recording evidence

Use `GET /api/v1/decision-work/{mission_id}?app=A&template=T` to read the available template choices, exact plan, source and plan signatures, readiness checks, and any existing linked task. Omitting the template returns the suggested workflow. This read does not start a job or invoke a model.

Send `POST /api/missions/{mission_id}/decision-work` with the workspace, `template_id`, `source_signature` and `plan_signature` from that preview. The server checks both signatures and readiness, then creates jobs in the same transaction. Use the returned `tracking_id` for the live run. Repeating an accepted execution request returns the same task. A historical answer stays intact and links to its follow-up. Explicitly selecting `answer` records a factual answer without starting jobs.

Manual review uses `POST /api/missions/{mission_id}/review-evidence` with `app`, `summary` and `reference`. The worker must process the verification job before completion. Engineering uses `POST /api/missions/{mission_id}/shipped` with `app`, a deployed `version`, optional `pr_url` and `checks` when passing checks have not already been recorded. A release receipt records the operator's attestation and does not perform a deployment. Both endpoints require the engine's action token.

A manual web change uses the same review-evidence endpoint once its result step is ready. The reference must identify its HTTPS pull request, and the summary must describe the work and its checks. Its search measurement starts from delivery. Opening a pull request does not establish a production deployment or revenue lift.

## Production acceptance

After release, `POST /api/missions/{mission_id}/acceptance` accepts `app`, `version`, a boolean `passed`, a description of the production scenario and result in `summary`, and a direct HTTPS artifact URL in `reference`. The token, workspace, release and approved task must match. This action records evidence. Scheduled checks determine when the task can close. The run API includes the release, production acceptance, source, observation deadline, metric and any CI receipt error under `verification`. See [Production verification](release-verification.md) for the CI receipt format and timing.

### Queue card briefs

Every card in the queue exposes a version 1 `brief`. The board displays its title. Open **Task brief** in the drawer for the remaining sections.

| Section | Authoring convention |
| --- | --- |
| Title | Use an action and its subject, up to 80 characters. Keep the full original request separately. |
| Description | Use one or two sentences explaining the trigger and why it matters. The summary fits 280 characters. The full rationale remains available. |
| Source | Record the originating area, the selected record ID when available, and the facts used to propose the work. ASO suggestions use Search · Stores. |
| Requested work | Preserve the original request, expected deliverable, and any decision question. |
| Inputs and evidence | Supply the relevant queries, observations, source references, or repository and the card's citations. Unknown values remain empty. |
| Execution and scope | Name the template, recorded settings version, ordered steps, duration, channel limits, and recorded spending ceilings. A question with no steps is marked as a decision. |
| Acceptance | List the card's checks and the evidence its completion policy requires. |

A producer can use `Draft.from_source(...)` before building a template or `Card.from_source(...)` on a directly created card. Intake can include a short `title` and `description` alongside the full request. Handlers read `ctx.task_brief` for the saved inputs and plan, including step arguments, settings and specialist fields. Their execution arguments and approval checks come from the signed steps.

Queue and History show the same reviewed title and source. A template inferred from the saved lane, question or steps is marked as matched. Missing source information stays unknown. Reviewed corrections to an unsigned waiting card change its signature so an old approval preview expires. For an approved card, the correction is stored in `mission_display` against its exact revision. That annotation can change how the card reads in Queue and History. Workers continue to use the original signed plan.


### AI pricing and budgets

`cc/pricing.py` computes costs, estimates, effective monthly budgets and totals for the integrated AI clients. Maintain model rates, tool charges, rate tiers, provider names and pricing documentation links in `cc/provider_rates.yaml`. Restart the API and worker after editing the rate catalog. The ledger keeps the dollar amount recorded for each past call. The UI can show the catalog even when a provider is offline.

`GET /api/v1/settings?app=A` includes `provider_pricing` and the effective `caps_monthly_usd` in every workspace. Text rows contain input, cached input and output prices per million tokens. Image rows contain text input, image input and output prices per million tokens. `key_saved` means a local credential is present. It does not verify the provider account or its balance.

The owner can send `POST /api/pricing/{provider}/budget` with `{"cap_usd": 25.50}` through the existing protected action route. The change applies to subsequent budget checks across all workspaces and survives a restart. The figure in `config.yaml` (`caps_monthly_usd`; Claude is $60, the owner's, 2026-12-03, confirmed 2026-12-07) is also the ceiling: this route may only **lower** a cap (a higher figure returns 409 and says so), and a stored figure above config is ignored. Raising a cap is the owner's edit of `config.yaml`. Saving a budget never changes provider account settings, existing task approvals or historical spend.


## Engine reads (`/api/v2`)

These reads sit beside `/api/v1` and change nothing. `app` picks the workspace, as on v1.

| Route | Returns |
|---|---|
| `GET /api/v2/lanes?app=` | The 25 lanes: group, mode, whether the flow is built, and the next step. An unbuilt lane says it stays with the owner |
| `GET /api/v2/queue?app=` | Runs under `needs_you`, `running` and `done`, with the screen word |
| `GET /api/v2/runs/{run_id}` | One run, its steps and measure reads. Unknown id is 404 |
| `GET /api/v2/improve?app=` | Suggestions from Watch runs. Empty until a lane writes one |
| `GET /api/v2/system` | Owner only on this Mac. Proof verdicts, whether stop work is on, the monthly project check, and findings from the analyst and improver loops. A finding has `kind` (`finding` or `change`), `task`, `evidence_ids` and, for a change, `trial`. `trial.ran` is false and `trial.asked` is true while the improvement allowance is $0. An instruction inside tool output is not a tool call and does not change `task` |

Commands that spend, publish, change a store or send mail are not on these routes.

## Today funnel, gate and payers (tasks A1 to A3)

`GET /api/v1/today` keeps its existing fields and adds three.

`funnel.stages` is one object per stage, in funnel order: Reach, Website, Store visits, Installs, First open, Onboarding, Paywall, Trial, First payment. Each has `key`, `label`, `trust` (`linked`, `reported_aggregate`, `estimated` or `unknown`), `count` (a number, or `null` when the source does not give one — never a stand-in zero), `for_decision`, `disputed`, `freshness` (`fresh`, `stale` or `missing`) and `words`. A stale source, a disputed pair and store days newer than `measurement.store_maturity_lag_days` are named in `words` and are not used to choose the step. `funnel.weakest` is `{from, to, label, gain, words}` for the adjacent step with the largest remaining drop, or `null` when no step is usable. The replay week in `tests/fixtures/replay_week/` is the known answer: the weakest step is store visits to installs, Meta views are stale, the trial pair disagrees, the immature App Store day is left out, and a suppressed iOS count is not treated as zero.

`gate` is the project gate. `result` is `running`, `pass`, `miss`, `extended` or `overridden`. `posts`, `store_visits` and `installs` each have `have` and `need`. `have` is `null` while tagged store visits or campaign installs have not been sent. The needs and the window are `gate.posts`, `gate.store_visits`, `gate.installs` and `gate.window_days` in `config.yaml`. A stored `gate.result` of `overridden` (with `gate.override_reason`) is the owner's named decision and is not recomputed. This route does not write those settings.

`payers` holds `payers`, `first_payments`, `churn` and `mrr`. Each has `value`, `source`, `day`, `trust` and `words`. First payments are the stored `posthog.first_purchases_confirmed_production` reading: duplicate, test, internal, refunded and renewal events are excluded (`cc/billing.py`). Churn is `unknown` until a source stores it.

Tagged posts are `post` rows with `link_code` set. The code is six lowercase base-32 characters. YouTube and Facebook captions put it in `ct` as `yt-{code}` or `fb-{code}`, which stays inside 30 characters. `utm_campaign` is unchanged.

## The growth emergency on Today (stream P4)
- `GET /api/v1/status` gains `posting: {can_post, why}`: false when the planner rounds are off and no card that posts is waiting, approved, running or booked. The status strip stops saying "Timer on" in green then.
- `GET /api/v1/today` gains `alarms`, `held`, `posting` and `restart`:
  - `alarms`: `[{key, severity ("critical" | "warn" | "info"), title, text, action: {label, href} or {label, op: "restart_posting"}, app}]`, worst first. It is `cc.watch.checks(conn)`, read only, and the alert path may send the same list. Keys: `impressions_down` (7-day impressions a day under 60% of the 28 days before), `search_downloads_zero` (no first-time download from App Store search for 7 days), `no_post` (no post for 48 hours: critical on every platform, warn on some), `system_idle` (nothing can post), `critic_held` (cards the critic held this week).
  - `held`: `[{id, title, lane, template, score, pass_mark, reasons[], at}]`, cards scored under the pass mark in the last 7 days and still `rejected`. Code rejections are not listed.
  - `restart`: `{label, title}` for the restart-posting button.
- `POST /api/today/held/{id}/send` `{app}`: "Send it to me anyway". Moves a card the critic held to `waiting`, keeps its score and reasons, adds a ledger line. It still needs his yes. No model, no spend. `{"ok": true, "id", "status": "waiting", "score", "pass_mark"}` or `{"ok": false, "reason"}` (not held by the critic, no free slot). 404 for an unknown id.
- `POST /api/today/restart-posting` `{app, accept_usd?}`: one `reels.daily` card, 1 reel a day for 7 days on every channel. Without `accept_usd` at least the quote: `{"ok": true, "quoted": true, title, max_usd, days, per_day, channels, what, cost_note}` (no model call, nothing written). With it: the card is made as `mix.settle` does (room, review, critic score kept) and waits for his yes: `{"ok": true, "quoted": false, "id", "status": "waiting", "critic"}`. `{"ok": false, "reason"}` when it cannot be built, there is no free slot or the review turns it down.
- Store suggestions gain the rules `impressions_falling` (impressions down 25% on the 28 days before), `page_impressions_zero` ("Restore the <page> page's keywords") and `lost_terms` (a money term that once ranked in the top 15 and is now below 50 or unranked). `apps/<app>.yaml` `aso.money_terms` (term: best rank on record) is tracked first, then `aso.targets`, ahead of the keyword-field words.

## Button runs are worker jobs (runner safety, 2026-12-07)

`POST /api/search/run`, `/api/market/run`, `/api/numbers/refresh`, `/api/stores/refresh` and `/api/stores/fetch` no longer start a thread in the web process. Each claims its single flight as before, adds a job (`button.search_run`, `button.market_run`, `button.numbers_refresh`, `button.stores_refresh`, `button.stores_fetch`) and answers at once with `{"ok": true, "state": "running", "job": "j_..."}`. The worker runs it under the watchdog, its ceiling and the stop switch, so a web restart no longer leaves a run "running". A second click while one runs answers as before. Paid runs (search, market, fetch) pause with `look: stopped mid-step; check before retrying` if a restart cuts them off; the owner presses the button again.

Settings written by the runner (read by Today and the alarms): `worker.last_beat`, `tick.last_at`, `heartbeat.tick.at`, `heartbeat.worker.at`, `heartbeat.error`, `alarm.sent.<key>`. Config: `job_ceilings_min` (a map of step type to minutes, with `default`), `worker_grace_s`, `heartbeat_url`.

### Coding tasks that made no change

A paused queue card can include a `coding` object. Its mode is `handoff` when a coding session is needed and `finding` when a session reported no change. Both modes identify the reviewed attempt with `job_id` and `recorded_at`. A finding includes the reason, the redacted report, whether the report was truncated, and checks when the worker recorded them. Older excerpts remain readable.

Web, store-page and product coding briefs ask the session to start a no-change report with `SCOPE_CONFLICT`, `ALREADY_SATISFIED` or `MISSING_EVIDENCE`, followed by a colon and a reason. Free-form reports remain unclassified. Ordinary runner errors keep their normal backoff. For an automated coding handler, raise `cc.coding_findings.NoCodeChange(report)` on a verified no-change outcome and include `ctx.retry_context` in the next attempt's prompt.

Both queue interfaces use the authenticated mission actions below. Each request supplies the card's `app` and the reviewed attempt's `job_id` and `recorded_at`.

| Action | Additional field | Effect |
| --- | --- | --- |
| `POST /api/missions/{id}/coding-finding` | `report` | Records why a manual coding handoff produced no edit. Pauses the task for review. |
| `POST /api/missions/{id}/retry-finding` | `evidence` | Retries the same approved step with new evidence (1–1,000 characters). A worker receives the previous report and evidence. A manual handoff waits for the owner with the updated prompt. |

Plain Resume refuses a no-change finding. Retry checks the current finding, the signed card and its original step, the stop switch and existing spend limits. It preserves prior spend and does not approve a scope change. If the goal changes, use a separately approved card. A repeated request for an old attempt receives HTTP 409.
