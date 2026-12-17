# The agent worker

`agent.code` (`cc/agent.py`) makes a code change for a card, then stops for the owner to review it.

## What it does
1. Fetches the repo's default branch (`apps/<app>.yaml`, `product.repos`) and adds a git worktree at `data/worktrees/<card id>` on its own branch `cc/<card id>-<slug>`. A retry reuses that worktree.
2. Runs Claude Code headless (`claude -p`, stream-json) there with the card's brief and worker model. Both the coding worker and research fetcher use `effort.worker` from `config.yaml`.
3. Writes each tool use to the run as an `agent` line and the spend to the ledger (anthropic, label `agent`). Settings → Automation, models & limits → Claude reliability shows completed runs, stops, reported turns and costs.
4. Runs the repo's own test command. If it fails, one fix round with the failure output.
5. No change, or checks still failing: the card pauses `look: <why>` and the worktree stays.
6. Otherwise commits, pushes its `cc/` branch, opens a DRAFT pull request, and pauses `review: <pr url>`.

## Limits it keeps
- Kills the agent before it passes the card's Claude maximum (less what the card spent), before the month's Claude cap, at 30 minutes (`agent.minutes` in config.yaml), or when the stop switch goes on.
- Claude Code can read, edit, write, glob, grep and run `git diff` or `git status`. The worker runs the repository checks separately.
- The CLI receives `ANTHROPIC_API_KEY` to authenticate. Command Center sets [Claude Code's subprocess credential filter](https://code.claude.com/docs/en/env-vars) with `CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1`. The CLI process itself still has the key.

## What it never does
- Merge a pull request, release a build or submit to a store. Those stay the owner's.
- Push the default branch, or any branch not named `cc/...`. Never `--force`.
- Commit `.env` files, keys or databases (it stops and says so).
- Touch anything outside its worktree (`data/worktrees/`).
- Use the web, `gh` or `git push` from inside the agent. The worker pushes and opens the PR itself.
- Run without the owner's yes on the card (its quote shows the Claude maximum), or while the stop switch is on.

## The owner's side
`review:` Open the PR; "I merged it" resumes (the step ends); Stop closes the card.
`look:` Open the finding in the queue. A coding run with no changes records its reason, the checks that ran, and any evidence the agent inspected. The worker distinguishes a scope conflict, an already satisfied request, and missing evidence. Older reports retain their original wording.

A generic Resume cannot replay a no-change run. If new evidence makes the original brief actionable, use **Retry with new evidence** on that finding. The worker receives the prior report and the new evidence in the same worktree under the existing budget and approval. A different deliverable needs its own reviewed plan. A no-change finding never counts as delivery of a PR.

A no-change run saves its redacted final response (up to 16,384 characters), repo, model, checks, tool count, time and cost. The Queue distinguishes the agent's findings from independently checked results. Legacy runs only have the excerpt the old worker kept. A paused coding job can expose its existing brief and Git worktree for a manual Cursor handoff. Opening it does not run Cursor or start another attempt.

After a checked change ships, the release and its production acceptance evidence follow the [verification workflow](release-verification.md).

**Check edits and prepare draft PR** submits uncommitted edits from a paused task's registered worktree. The guarded endpoint is `POST /api/missions/{id}/cursor-edits` with the selected `app`. The worker runs the repository checks against the current changes. An empty diff, failed check, changed branch, or edit made during the checks leaves the task open. Passing checks allow the already-approved draft PR workflow to run for the tested commit. No additional Claude invocation is made. The existing review, release and production acceptance steps still apply.

For repositories configured with `.venv/bin/pytest`, the worker uses the registered checkout's installed Python via `python -B -m pytest`. The process runs in the task worktree with imports rooted in that worktree and its `src` directory. It does not copy or link the owner's virtual environment into the task files.
