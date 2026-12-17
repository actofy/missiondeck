"""Product & Engineering Fix Loop: turns telemetry drops, tracking bugs, crashes, and user reviews into scoped
Engineering Blueprints with expandable, ready-to-paste Cursor / coding-agent prompts, 1-click Linear handoff
(under the Demo project, moved straight to In Progress), and post-release metric verification.

Models propose specs only; code enforces limits, writes handoff briefs, syncs Linear idempotently, and verifies impact."""
from __future__ import annotations

import json
import re
from datetime import date, timedelta
from pathlib import Path

from cc import coding_findings, config, constitution, db, jobs, links, merge_watch, missions, state, states, templates, tplset
from cc.missions import Card, Step
from cc.templates import Draft, Template

PROMPT_NAME = "projects/demo/command-center/product-eng.md"
PROMPT_SETTING = "product.prompt.{app}"
KINDS: dict[str, dict] = {
    "product_fix": {"id": "product_fix", "label": "App Bug / Funnel Fix", "template": "product.fix", "lane": "product",
                    "branch_prefix": "fix", "desc": "Fix a crash, UX friction, onboarding drop-off, or paywall conversion issue in the app."},
    "product_feature": {"id": "product_feature", "label": "Feature / UX Improvement", "template": "product.feature", "lane": "product",
                        "branch_prefix": "feat", "desc": "Build a scoped improvement backed by user reviews, retention data, or growth goals."},
    "pipeline_fix": {"id": "pipeline_fix", "label": "Analytics / Billing Pipeline Fix", "template": "pipeline.fix", "lane": "pipeline",
                     "branch_prefix": "fix", "desc": "Repair missing events, RevenueCat/PostHog attribution mismatches, or broken collectors."},
    "experiment": {"id": "experiment", "label": "In-App / Paywall Experiment", "template": "product.experiment", "lane": "product",
                   "branch_prefix": "exp", "desc": "Ship a gated PostHog feature flag or RevenueCat paywall/onboarding A/B test."},
}




# ---- config & prompt ------------------------------------------------------------------------------------------------

def pcfg(app: str) -> dict:
    return (config.apps().get(app) or {}).get("product") or {}


def repos_for(app: str) -> list[dict]:
    raw = pcfg(app).get("repos") or {}
    out = []
    for key, r in raw.items():
        path = str(r.get("path") or "")
        exists = bool(path) and Path(path).exists()
        out.append({
            "id": key,
            "label": r.get("label") or key,
            "path": path,
            "test_cmd": r.get("test_cmd") or "pytest -q",
            "default_branch": r.get("default_branch") or "main",
            "exists": exists,
        })
    return out


def repo_info(app: str, repo_id: str | None = None) -> dict:
    repos = repos_for(app)
    if repo_id:
        for r in repos:
            if r["id"] == repo_id:
                return r
    raise ValueError(f"No repository {repo_id or '(unspecified)'} is configured for {app}. Choose a configured repository.")


def linear_status(app: str) -> dict:
    lcfg = pcfg(app).get("linear") or {}
    return {
        "ready": bool(config.secret_or_none("LINEAR_API_KEY")),
        "env": "LINEAR_API_KEY",
        "project": lcfg.get("project") or (config.apps().get(app, {}).get("name") or app.capitalize()),
        "state": lcfg.get("state") or "In Progress",
    }





# ---- prompt builder & handoff brief ---------------------------------------------------------------------------------

def _slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", (text or "fix").lower()).strip("-")
    return (s[:42].rstrip("-")) or "fix"


def render_agent_prompt(*, app: str, title: str, kind: str, repo: dict, root_cause: str, evidence: list[str],
                        files: list[str], plan: list[str], tests: list[str], verify_metric: str,
                        success_note: str, rollback: str) -> str:
    """Build a complete, ready-to-paste Cursor / Claude Code prompt that fixes, verifies, and pushes cleanly."""
    kmeta = KINDS.get(kind, KINDS["product_fix"])
    branch = f"{kmeta['branch_prefix']}/{app}-{_slug(title)}"
    ev_lines = "\n".join(f"- {e}" for e in evidence) if evidence else "- Triggered from Command Center product telemetry"
    file_lines = "\n".join(f"- `{f}`" for f in files) if files else "- Locate the relevant screen, controller, and analytics handler"
    plan_lines = "\n".join(f"{i}. {step}" for i, step in enumerate(plan, 1))
    test_lines = "\n".join(f"- `{t}`" for t in tests) if tests else f"- `{repo['test_cmd']}`"
    return (
        f"You are working in `{repo['path']}` ({repo['label']}).\n\n"
        f"## Task\n{title}\n\n"
        f"## Context & Evidence\n{ev_lines}\n\n"
        f"## Root Cause / Hypothesis\n{root_cause}\n\n"
        f"## Files / Areas to Inspect First\n{file_lines}\n\n"
        f"## Implementation Steps\n{plan_lines}\n\n"
        f"## Verification & Tests\n"
        f"Run these checks and ensure everything passes with zero regressions:\n{test_lines}\n"
        f"- Confirm no secrets or credentials are printed, logged, or committed.\n\n"
        f"## Git & PR Workflow\n"
        f"1. Create a clean branch from `{repo['default_branch']}`: `git checkout -b {branch}`\n"
        f"2. Keep the diff focused and scoped strictly to this task.\n"
        f"3. Run all verification checks above and fix any failures.\n"
        f"4. Commit with a clear message, push the branch (`git push -u origin {branch}`), and open a **Draft PR** summarizing the root cause, fix, and test output. Do not merge to `{repo['default_branch']}` or trigger a store release.\n\n"
        f"## Post-Release Verification\n"
        f"- Target metric in Command Center: `{verify_metric}`\n"
        f"- Expected outcome: {success_note}\n"
        f"- Rollback / safety note: {rollback}\n"
    )


def build_handoff_markdown(mission_id: str, title: str, card: dict) -> str:
    from cc.card_brief import for_card
    brief = for_card(card, title)
    origin = brief["source"]
    source = json.dumps(origin, ensure_ascii=False) if origin["area"] else "Source not recorded"
    eng = card.get("engineering") or {}
    prompt = eng.get("agent_prompt") or ""
    files = "\n".join(f"- `{f}`" for f in eng.get("files") or [])
    plan = "\n".join(f"{i}. {s}" for i, s in enumerate(eng.get("plan") or [], 1))
    tests = "\n".join(f"- `{t}`" for t in eng.get("tests") or [])
    evidence = "\n".join(f"- {e}" for e in eng.get("evidence") or card.get("cites") or [])
    return (
        f"# {title}\n\n"
        f"- **Mission ID:** `{mission_id}`\n"
        f"- **Type:** {eng.get('kind_label') or card.get('lane', 'product')}\n"
        f"- **Repo:** `{eng.get('repo_path') or 'see prompt'}`\n"
        f"- **Severity:** {eng.get('severity', 'high')}\n"
        f"- **Verify metric:** `{eng.get('verify_metric') or card.get('target_metric') or 'install_to_trial'}`\n\n"
        f"## Requested work\n{brief['request']}\n\nSource record (context for this task only)\n{source}\n\n"
        f"## Why & Evidence\n{card.get('why', '')}\n\n{evidence}\n\n"
        f"## Root Cause / Hypothesis\n{eng.get('root_cause', '')}\n\n"
        f"## Files to Inspect\n{files or '- See prompt below'}\n\n"
        f"## Implementation Plan\n{plan or '1. Follow prompt below'}\n\n"
        f"## Tests & Checks\n{tests or '- Run repo test suite'}\n\n"
        f"## Ready-to-Paste Cursor / Coding Agent Prompt\n\n"
        f"```text\n{prompt}\n\n{coding_findings.REPORT_INSTRUCTIONS}\n```\n"
    )



# ---- telemetry views: errors, reviews, experiments, detected signals -----------------------------------------------

def _fact_dict(raw) -> dict | None:
    """Decode one stored fact. Skip a row that is not a JSON object so one bad collector write cannot 500 the page."""
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, TypeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _num(v, default: float | None = 0.0) -> float | None:
    if v is None or v == "":
        return default
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _low_rating(row: dict) -> bool:
    raw = row.get("rating")
    # A missing or zero rating is not a 1–3★ complaint. A non-numeric rating is ignored rather than crashing the page.
    rating = 5.0 if raw in (None, "", 0) else _num(raw, 5)
    return rating is not None and rating <= 3


def _review_sample(row: dict) -> str:
    title = row.get("title")
    if isinstance(title, str) and title.strip():
        return title
    body = row.get("body") or ""
    if not isinstance(body, str):
        body = str(body)
    return body[:90]


def health_signals_view(conn, app: str) -> dict:
    """Collected errors/crashes, screen drop-offs, and clustered 1-3 star user reviews from fact + metric_daily."""
    errors: list[dict] = []
    for r in conn.execute(
        "SELECT subject, value, valid_from FROM fact WHERE app=? AND valid_to IS NULL AND subject LIKE 'error:%' AND predicate='summary' ORDER BY valid_from DESC LIMIT 15",
        (app,),
    ):
        data = _fact_dict(r["value"])
        if data is None:
            continue
        for key in ("users", "count"):
            if key in data and not isinstance(data[key], (int, float)):
                coerced = _num(data[key], None)
                if coerced is not None:
                    data[key] = coerced
        errors.append({"id": r["subject"], **data, "seen_at": r["valid_from"]})
    errors.sort(key=lambda e: -(_num(e.get("users")) or _num(e.get("count")) or 0))

    reviews: list[dict] = []
    clusters: dict[str, dict] = {}
    for r in conn.execute(
        "SELECT subject, value, valid_from FROM fact WHERE app=? AND valid_to IS NULL AND subject LIKE 'review:%' AND predicate='entry' ORDER BY valid_from DESC LIMIT 40",
        (app,),
    ):
        data = _fact_dict(r["value"])
        if data is None:
            continue
        reviews.append({"id": r["subject"], **data})
        if _low_rating(data):
            theme = data.get("theme") or "other"
            c = clusters.setdefault(theme, {"theme": theme, "count": 0, "samples": []})
            c["count"] += 1
            if len(c["samples"]) < 2:
                c["samples"].append(_review_sample(data))

    screen_drops: list[dict] = []
    for r in conn.execute(
        "SELECT subject, value FROM fact WHERE app=? AND valid_to IS NULL AND subject LIKE 'screen_drop:%' AND predicate='summary'",
        (app,),
    ):
        data = _fact_dict(r["value"])
        if data is None:
            continue
        screen_drops.append(data)
    screen_drops.sort(key=lambda s: -(_num(s.get("drop_pct")) or 0))

    return {
        "errors": errors[:10],
        "reviews": reviews[:12],
        "negative_reviews": [x for x in reviews if _low_rating(x)][:8],
        "review_clusters": sorted(clusters.values(), key=lambda c: -c["count"]),
        "screen_drops": screen_drops[:8],
    }


def experiments_view(conn, app: str) -> dict:
    """In-app PostHog feature flags/experiments and RevenueCat offerings/paywalls collected into fact."""
    posthog_exps: list[dict] = []
    rc_offerings: list[dict] = []
    for r in conn.execute(
        "SELECT subject, value, valid_from FROM fact WHERE app=? AND valid_to IS NULL AND (subject LIKE 'experiment:%' OR subject LIKE 'offering:%') AND predicate='summary' ORDER BY subject",
        (app,),
    ):
        data = _fact_dict(r["value"])
        if data is None:
            continue
        if r["subject"].startswith("offering:"):
            rc_offerings.append({"id": r["subject"], **data, "updated_at": r["valid_from"]})
        else:
            posthog_exps.append({"id": r["subject"], **data, "updated_at": r["valid_from"]})
    return {"posthog": posthog_exps, "revenuecat": rc_offerings, "total": len(posthog_exps) + len(rc_offerings)}


def detected_signals(conn, app: str) -> list[dict]:
    """Pure-code scan of stored metrics, health checks, errors, and reviews to surface actionable app fixes."""
    sb = state.scoreboard(conn, app)
    funnel = state.funnel(conn, app, days=28)
    signals_data = health_signals_view(conn, app)
    out: list[dict] = []

    billing = next((h for h in sb["health"] if h["key"] == "reconcile"), {})
    payers = next((n["value"] for n in sb["numbers"] if n["key"] == "payers"), None)
    if billing.get("status") in {"review", "missing"} and payers and payers > 0:
        out.append({
            "id": "sig_purchase_tracking", "severity": "high", "kind": "billing.reconcile", "repo": None,
            "title": "Reconcile RevenueCat subscribers and PostHog purchase tracking",
            "why": billing["detail"] + " Check the RevenueCat subscription, Supabase account link and PostHog event coverage before assigning a fix.",
            "cites": ["payers", "first_purchases"], "source_label": "Purchase tracking review",
        })

    # 2. Biggest in-app funnel drop-off
    steps = funnel.get("steps") or []
    worst_ratio, worst_pair = 1.0, None
    for i in range(1, len(steps)):
        prev, cur = steps[i - 1], steps[i]
        if not isinstance(prev, dict) or not isinstance(cur, dict):
            continue
        prev_n, cur_n = _num(prev.get("count")), _num(cur.get("count"))
        if prev_n >= 5 and cur_n / prev_n < worst_ratio:
            worst_ratio, worst_pair = cur_n / prev_n, (prev, cur)
    if worst_pair and worst_ratio < 0.65:
        a, b = worst_pair
        a_label, b_label = a.get("label") or a.get("key") or "step", b.get("label") or b.get("key") or "step"
        a_key, b_key = str(a.get("key") or "step"), str(b.get("key") or "step")
        a_n, b_n = _num(a.get("count")), _num(b.get("count"))
        drop_pct = (1 - worst_ratio) * 100
        is_paywall = "paywall" in a_key or "trial" in b_key
        out.append({
            "id": f"sig_funnel_{a_key}_{b_key}",
            "severity": "high",
            "kind": "experiment" if is_paywall else "product_fix",
            "repo": "app",
            "title": f"Reduce {drop_pct:.0f}% drop from {a_label} to {b_label}",
            "why": f"Only {int(b_n)} of {int(a_n)} users moved from {a_label} to {b_label} over 28 days ({worst_ratio*100:.1f}% conversion).",
            "root_cause": f"Users experience friction or unclear value between `{a_key}` and `{b_key}` in the mobile flow.",
            "files": (["lib/features/paywall/", "lib/services/revenuecat/"] if is_paywall
                      else ["lib/features/onboarding/", "lib/features/onboarding/onboarding_variant_catalog.dart"]),
            "plan": [
                f"Audit every screen and event fired between `{a_key}` and `{b_key}` to pinpoint the exact exit screen.",
                "Simplify the friction step (shorter copy, faster visual proof, clear primary CTA) behind a PostHog feature flag.",
                "Add step-level PostHog funnel properties (`step_index`, `variant`) and unit/widget tests.",
            ],
            "verify_metric": "install_to_trial" if is_paywall else "day2_return",
            "cites": [a_key, b_key],
            "source_label": "28d Funnel Drop",
        })

    # 3. Top collected app errors / crashes
    for idx, err in enumerate(signals_data["errors"][:3]):
        msg = err.get("message") or err.get("type") or "Unhandled app exception"
        if not isinstance(msg, str):
            msg = str(msg)
        out.append({
            "id": f"sig_err_{idx}_{_slug(msg)[:16]}",
            "severity": "critical" if (_num(err.get("users")) or 0) >= 5 else "high",
            "kind": "product_fix",
            "repo": "web" if err.get("platform") == "web" else "app",
            "title": f"Fix crash/error: {msg[:54]}",
            "why": f"{err.get('count', 1)} occurrences affecting {err.get('users', 1)} user(s) ({err.get('source', 'telemetry')}).",
            "root_cause": f"Unhandled exception `{err.get('type') or 'Error'}`: {msg}" + (f" on screen `{err['screen']}`." if err.get("screen") else "."),
            "files": [err["file"]] if err.get("file") else ["lib/", "test/"],
            "plan": [
                f"Reproduce or trace `{err.get('type') or 'Error'}`: `{msg[:120]}`.",
                "Add defensive null/state handling and graceful fallback UI so the error cannot interrupt the user session.",
                "Add a regression test covering the failing input/state.",
            ],
            "verify_metric": "day2_return",
            "cites": ["day2_return"],
            "source_label": "Error Tracking",
        })

    # 4. Clustered 1-3 star user reviews
    for cl in signals_data["review_clusters"][:2]:
        theme = cl.get("theme") or "other"
        if not isinstance(theme, str):
            theme = str(theme)
        samples = "; ".join(f'"{s}"' for s in cl["samples"] if s)
        out.append({
            "id": f"sig_review_{_slug(theme)}",
            "severity": "high" if cl["count"] >= 2 else "medium",
            "kind": "product_fix" if theme in ("crash", "bug", "audio", "paywall") else "product_feature",
            "repo": "app",
            "title": f"Address user review complaints about {theme}",
            "why": f"{cl['count']} low-rating store review(s) mention {theme}" + (f": {samples}" if samples else "."),
            "root_cause": f"Store reviewers flagged recurring friction around `{theme}`, hurting store rating and conversion.",
            "files": ["lib/features/", "lib/services/"],
            "plan": [
                f"Review the reported `{theme}` user complaints and inspect the corresponding app flow.",
                "Implement a clean UX or reliability fix addressing the top reported friction.",
                "Add widget/unit test coverage and verify on simulator/device.",
            ],
            "verify_metric": "install_to_trial",
            "cites": ["install_to_trial"],
            "source_label": "Store Reviews",
        })

    return out


# ---- card builder, quick-fix, and 2-step Claude propose -------------------------------------------------------------

def _metric_baseline(conn, app: str, metric_key: str) -> tuple[str, float, int, float, float]:
    sb = state.scoreboard(conn, app)
    by_key = {n["key"]: n for n in sb["numbers"]}
    if metric_key in by_key and by_key[metric_key]["value"] is not None:
        base = float(by_key[metric_key]["value"])
        target = by_key[metric_key].get("target")
        success = round(max(base * 1.15, float(target) if target else base + 1.0), 2)
        kill = round(max(0.0, base * 0.85), 2)
        return metric_key, round(base, 2), 30, success, kill
    return "install_to_trial", 0.0, 30, 5.0, 0.0


def build_engineering_card(conn, app: str, *, kind: str, repo_id: str, title: str, why: str, root_cause: str,
                           files: list[str], plan: list[str], tests: list[str] | None = None,
                           verify_metric: str = "install_to_trial", success_note: str = "", rollback: str = "",
                           severity: str = "high", cites: list[str] | None = None,
                           agent_prompt: str | None = None) -> Card:
    kmeta = KINDS.get(kind, KINDS["product_fix"])
    repo = repo_info(app, repo_id)
    tests = tests or [repo["test_cmd"]]
    known = state.metric_ids(conn, app)
    valid_cites = [c for c in (cites or []) if c in known]
    if not valid_cites:
        for fallback in ("install_to_trial", "day2_return", "installs_per_day", "payers"):
            if fallback in known:
                valid_cites = [fallback]
                break
    target_metric, baseline, min_sample, success_at, kill_at = _metric_baseline(conn, app, verify_metric)
    success_note = success_note or f"{target_metric} improves from {baseline} toward {success_at} over 14 days post-release."
    rollback = rollback or f"Revert the PR branch or disable the feature flag if {target_metric} drops below {kill_at}."
    prompt_text = (agent_prompt or "").strip() or render_agent_prompt(
        app=app, title=title, kind=kind, repo=repo, root_cause=root_cause,
        evidence=[why, *(f"Metric: {c}" for c in valid_cites)], files=files, plan=plan, tests=tests,
        verify_metric=target_metric, success_note=success_note, rollback=rollback,
    )
    decide_on = (db.utcnow().date() + timedelta(days=14)).isoformat()
    lock_key = f"product:{repo['id']}:{_slug(title)[:24]}"
    engineering = {
        "kind": kmeta["id"],
        "kind_label": kmeta["label"],
        "severity": severity,
        "repo": repo["id"],
        "repo_label": repo["label"],
        "repo_path": repo["path"],
        "repo_exists": repo["exists"],
        "root_cause": root_cause,
        "evidence": [why],
        "files": files,
        "plan": plan,
        "tests": tests,
        "verify_metric": target_metric,
        "baseline": baseline,
        "success_note": success_note,
        "rollback": rollback,
        "agent_prompt": prompt_text,
    }
    return Card(
        result=title, completion={"release":True},
        lane=kmeta["lane"],
        theme=repo["id"],
        why=why,
        cites=valid_cites,
        steps=[Step(type="product.handoff", input={"repo": repo["id"], "kind": kmeta["id"]})],
        buys=[],
        publishes=[],
        days=1,
        checks=[
            f"Repo checks pass: {tests[0]}",
            "Draft PR opened on a feature/fix branch (never auto-merged or auto-released)",
            f"Post-release verification tracked on {target_metric} for 14 days",
        ],
        target_metric=None if kmeta["lane"] == "pipeline" else target_metric,
        baseline=None if kmeta["lane"] == "pipeline" else baseline,
        min_sample=None if kmeta["lane"] == "pipeline" else min_sample,
        success_at=None if kmeta["lane"] == "pipeline" else success_at,
        kill_at=None if kmeta["lane"] == "pipeline" else kill_at,
        decide_on=None if kmeta["lane"] == "pipeline" else decide_on,
        lock_keys=[lock_key],
        cooldown_days=7,
        template=kmeta["template"],
        engineering=engineering,
    )


def quick_fix(conn, app: str, *, signal_id: str | None = None, title: str = "", kind: str = "product_fix",
              repo: str = "app", why: str = "", root_cause: str = "", files: list[str] | None = None,
              plan: list[str] | None = None, verify_metric: str = "install_to_trial",
              severity: str = "high") -> dict:
    """Create a waiting Engineering Blueprint card with zero LLM cost (from a detected signal or manual input)."""
    sig = None
    if signal_id:
        sig = next((s for s in detected_signals(conn, app) if s["id"] == signal_id), None)
    if sig and sig["kind"] == "billing.reconcile":
        from cc import billing_review
        if not billing_review.available(app):
            raise ValueError("Billing reconciliation is unavailable for this workspace.")
        if open_ := conn.execute("SELECT id,status FROM mission WHERE app=? AND template=? AND theme=? "
                                 "AND status IN ('waiting','approved','running','paused') ORDER BY created_at LIMIT 1",
                                 (app, billing_review.TEMPLATE, signal_id)).fetchone():
            raise ValueError(f"A card made from this signal is already {open_['status']} ({open_['id']}).")
        card = templates.build_card(conn, app, Draft(template=billing_review.TEMPLATE, title=sig["title"], why=sig["why"],
                                                     cites=sig["cites"])).model_copy(update={"theme":signal_id})
        from cc import billing_scope
        if scope := billing_scope.offer(conn,app):
            card = Card.model_validate(billing_scope.include(card.model_dump(),scope))
        mid = missions.propose(conn, app=app, card=card.from_source("Product", signal_id), critic={"by":"product", "reasons":[]})
        return {"ok":True, "id":mid, "title":card.result, "kind":billing_review.TEMPLATE, "repo":None}
    if sig:
        if open_ := conn.execute("SELECT id, status FROM mission WHERE app=? AND status IN ('waiting','approved','running','paused') AND json_extract(card,'$.engineering.signal_id')=? ORDER BY created_at LIMIT 1", (app, signal_id)).fetchone():
            raise ValueError(f"A card made from this signal is already {open_['status']} ({open_['id']}).")
        card = build_engineering_card(
            conn, app, kind=sig["kind"], repo_id=sig["repo"], title=sig["title"], why=sig["why"],
            root_cause=sig["root_cause"], files=sig["files"], plan=sig["plan"],
            verify_metric=sig["verify_metric"], severity=sig["severity"], cites=sig.get("cites"),
        )
        card.engineering["signal_id"] = signal_id
    else:
        clean_title = (title or "").strip()
        if not clean_title:
            raise ValueError("Give the fix or feature a short title.")
        card = build_engineering_card(
            conn, app, kind=kind, repo_id=repo, title=clean_title,
            why=(why or clean_title).strip(),
            root_cause=(root_cause or f"Owner-requested {KINDS.get(kind, KINDS['product_fix'])['label'].lower()}: {clean_title}").strip(),
            files=files or (["lib/", "test/"] if repo == "app" else ["src/"]),
            plan=plan or [
                "Inspect the affected files and reproduce the current behavior.",
                f"Implement the scoped change for: {clean_title}.",
                "Add automated test coverage and verify locally.",
            ],
            verify_metric=verify_metric,
            severity=severity,
        )
    from cc import inbox
    with db.tx(conn):  # R22: the duplicate and room checks and the insert are one transaction
        inbox.refuse_unless_room(conn, app, card, card.result)
        mid = missions.propose(conn, app=app, card=templates.stamp_card(conn, card).from_source("Product", signal_id, repository=card.engineering["repo"]), critic={"by": "product", "reasons": []})
    return {"ok": True, "id": mid, "title": card.result, "kind": card.engineering["kind"], "repo": card.engineering["repo"]}



# ---- gated job handler (writes handoff brief on Yes) ----------------------------------------------------------------

@jobs.handler("product.handoff", gated=True, requires_release=True)
def handoff_job(ctx: jobs.Ctx) -> dict:
    mid = ctx.job["mission_id"]
    m = ctx.conn.execute("SELECT * FROM mission WHERE id=?", (mid,)).fetchone()
    card = json.loads(m["card"])
    out_dir = config.handoffs_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{mid}.md"
    if not ctx.dry_run:
        from cc import workflow
        path.write_text(build_handoff_markdown(mid, m["title"], card) + workflow.handoff_context(ctx,card))
        if tplset.AGENT_STEP in [s.get("type") for s in card.get("steps") or []]:  # the agent worker takes the brief from here: no pause
            return {"handoff_path": str(path), "summary": "Brief written for the agent worker"}
        missions.pause(ctx.conn, mid, states.make("handoff", str(path)))
    return {"handoff_path": str(path), "dry_run": ctx.dry_run}


# ---- Linear integration (Demo project -> In Progress) ------------------------------------------------------------






# ---- mark shipped & post-release impact verification ----------------------------------------------------------------

RELEASE_WINDOW_DAYS = 14


def requires_release(card: dict) -> bool:
    return bool((card.get("completion") or {}).get("release")) or any(jobs.requires_release(s.get("type")) for s in card.get("steps", []))


def release_for(conn, app: str, mid: str) -> dict | None:
    return db.fact_at(conn, app, f"shipped:{mid}", "release")


def post_release_measure(conn, app: str, metric: str, released_at: str) -> tuple[float | None, int]:
    """Use complete days after the recorded release. Never reuse pre-release or partial-day data."""
    spec = state.NUMBERS.get(metric)
    if not spec:
        return None, 0
    first = date.fromisoformat(released_at[:10]) + timedelta(days=1)
    last = first + timedelta(days=RELEASE_WINDOW_DAYS - 1)
    if db.utcnow().date() <= last:
        return None, 0
    def values(ref):
        source, key = ref.split(".", 1)
        return dict(conn.execute("SELECT day,value FROM metric_daily WHERE app=? AND source=? AND metric=? AND dim='' AND day BETWEEN ? AND ?",
                                 (app,source,key,first.isoformat(),last.isoformat())))
    observations = values(spec[1])
    if spec[0] == "snap":
        return (observations[last.isoformat()], 1) if last.isoformat() in observations else (None, 0)
    if len(observations) != RELEASE_WINDOW_DAYS:
        return None, 0
    if spec[0] == "avg":
        return sum(observations.values()) / RELEASE_WINDOW_DAYS, int(sum(observations.values()))
    denominators = values(spec[2])
    if denominators.keys() != observations.keys():
        return None, 0
    sample = sum(denominators.values())
    return (round(sum(observations.values()) * 100 / sample, 4), int(sample)) if sample else (None, 0)


def store_check(conn, app: str, version: str) -> str:
    """REVIEW R30: is this typed version the one the store snapshot (read only, never a store call) says is live? "confirmed" or "unconfirmed".
    The snapshot carries no release date (only the version's created date), so either way the window keeps the owner's click date."""
    row = conn.execute("SELECT value FROM store_snapshot WHERE app=? AND store='ios' AND kind='versions' AND key='all'", (app,)).fetchone()
    try:
        live = (json.loads(row[0]).get("live") or {}).get("version") if row else None
    except (ValueError, AttributeError):
        live = None
    return "confirmed" if live and live == version else "unconfirmed"


def mark_shipped(conn, mission_id: str, *, version: str = "", pr_url: str = "", checks: str = "", _ci: dict | None = None) -> dict:
    """Record an operator-confirmed release and its check evidence. Never changes the approved plan."""
    with db.tx(conn):
        m = conn.execute("SELECT * FROM mission WHERE id=?", (mission_id,)).fetchone()
        if m is None:
            raise KeyError(mission_id)
        app, card = m["app"], json.loads(m["card"])
        if not requires_release(card):
            raise ValueError("This task has no engineering release to record.")
        if previous := release_for(conn, app, mission_id):
            if (version or "").strip() != previous.get("version"):
                raise ValueError("A different release is already recorded for this task.")
            if previous.get("pr_url") or previous.get("commit") or not pr_url:
                return {"ok": True, **previous}
        manual = m["status"] == "paused" and (m["pause_reason"] or "").startswith(missions.HANDOFF_PAUSE)
        if not (m["status"] == "running" or manual) or not m["approved_sig"] or m["approved_sig"] != missions.card_sig(card):
            raise ValueError("The task must have an active, unchanged approval before recording its release.")
        if not missions.work_delivered(conn, mission_id, card):
            raise ValueError("Finish the implementation steps and the pull request review before recording a release.")
        version, pr_url, checks = (version or "").strip(), (pr_url or "").strip(), (checks or "").strip()
        if not version or len(version) > 160 or any(ord(c) < 32 for c in version):
            raise ValueError("Enter a deployed version, build number or deployment ID of up to 160 characters.")
        if pr_url:
            try:
                links.https_ref(pr_url)
            except ValueError:
                raise ValueError("Use an HTTPS pull request link without credentials.") from None
        if len(checks) > 2000:
            raise ValueError("Keep check evidence to 2000 characters.")
        proof = merge_watch.proof(conn, mission_id)  # the agent's pull request, or one adopted for this card
        if not checks and not proof.get("checks_passed"):
            raise ValueError("Record which implementation checks passed before release.")
        if proof.get("pr_url") and pr_url and pr_url != proof["pr_url"]:
            raise ValueError("The release must reference the pull request that was reviewed on this task.")
        pr_url = pr_url or proof.get("pr_url") or ""
        commit = proof.get("commit") or (version if re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", version) else None)
        if not (pr_url or commit):
            raise ValueError("Link the implemented pull request or use the deployed full commit SHA as the version.")
        rec = {"mission_id": mission_id, "title": m["title"], "version": version, "pr_url": pr_url, "commit": commit,
               "source": "local_ci" if _ci else "owner", "shipped_at": (previous or _ci or {}).get("shipped_at") or db.iso(),
               "store_check": store_check(conn, app, version),  # REVIEW R30: "unconfirmed" until the store snapshot shows this version live
               "verify_metric": card.get("target_metric"),
               "baseline": card.get("baseline"), "target": card.get("success_at"),
               "checks": config.redact(checks or proof.get("check_command") or "Configured repository checks passed")}
        db.set_fact(conn, app, f"shipped:{mission_id}", "release", rec, db.iso(), rec["source"])
        from cc import ledger
        ledger.emit(conn, mission_id, "note", f"Release {version} recorded. Awaiting its production acceptance check.", data=rec)
        if manual:
            conn.execute("UPDATE mission SET status='running', pause_reason=NULL, updated_at=? WHERE id=?", (db.iso(), mission_id))
        return {"ok": True, **rec}


def verification_for(conn, app: str, mid: str) -> dict | None:
    from cc import release_checks
    return release_checks.status(conn, app, mid)


def record_acceptance(conn, mid: str, *, version: str, passed: bool, summary: str, reference: str) -> dict:
    from cc import release_checks
    return release_checks.record(conn, mid, version=version, passed=passed, summary=summary, reference=reference)


def shipped_report(conn, app: str) -> list[dict]:
    """Compare pre-ship baseline vs current metric for every shipped engineering fix/feature."""
    sb = state.scoreboard(conn, app)
    by_key = {n["key"]: n for n in sb["numbers"]}
    today = db.utcnow().date()
    out = []
    for r in conn.execute(
        "SELECT subject, value FROM fact WHERE app=? AND valid_to IS NULL AND subject LIKE 'shipped:%' AND predicate='release' ORDER BY valid_from DESC",
        (app,),
    ):
        rec = _fact_dict(r["value"])
        if rec is None:
            continue
        try:
            shipped_day = date.fromisoformat(str(rec.get("shipped_at") or "")[:10])
        except ValueError:
            continue
        days_since = max(0, (today - shipped_day).days)
        mission = conn.execute("SELECT card FROM mission WHERE app=? AND id=?", (app,rec.get("mission_id"))).fetchone()
        approved = json.loads(mission[0]) if mission else {}
        metric = approved.get("target_metric")
        cur_num = by_key.get(metric) or {}
        current, sample = post_release_measure(conn, app, metric, rec["shipped_at"])
        base = _num(rec.get("baseline"), None)
        verification = verification_for(conn, app, rec.get("mission_id")) or {}
        if verification.get("state") == "failed":
            verdict = "Production acceptance check failed"
        elif verification.get("state") == "awaiting_acceptance":
            verdict = "Waiting for production acceptance evidence"
        elif not metric:
            verdict = "Production acceptance verified" if verification.get("state") == "verified" else "Release recorded without an impact target"
        elif days_since <= RELEASE_WINDOW_DAYS:
            verdict = f"Watching · {min(days_since, RELEASE_WINDOW_DAYS)} of {RELEASE_WINDOW_DAYS} days"
        elif current is None:
            verdict = "Waiting for complete post-release data"
        elif base is None or sample < (approved.get("min_sample") or 0):
            verdict = "Inconclusive · insufficient baseline or sample"
        elif current > base:
            verdict = "Above baseline"
        elif current < base:
            verdict = "Below baseline"
        else:
            verdict = "Flat"
        out.append({
            **rec,
            "days_since": days_since,
            "current": current,
            "unit": cur_num.get("unit", ""),
            "metric_label": cur_num.get("label") or metric,
            "verdict": verdict,
        })
    return out


# ---- register mission templates so CEO & command bar can propose app fixes/features ---------------------------------

def _template_builder(kind_id: str):
    def _build(conn, app: str, d: Draft) -> Card:
        repo_id = d.theme or "app"
        return build_engineering_card(
            conn, app, kind=kind_id, repo_id=repo_id, title=d.title, why=d.why,
            root_cause=d.why, files=["lib/", "test/"] if repo_id == "app" else ["src/"],
            plan=[
                "Inspect the affected module, events, and logs in the repository.",
                f"Implement the scoped change for: {d.title}.",
                "Run automated tests and open a Draft PR for owner review.",
            ],
            verify_metric=d.target_metric or "install_to_trial",
            cites=d.cites,
        )
    return _build


for _kid, _km in KINDS.items():
    templates.register(Template(
        _km["template"],
        f"{_km['label']}: {_km['desc']} Produces an Engineering Blueprint + ready-to-paste Cursor prompt + optional Linear task.",
        "Writes a scoped engineering brief. With the coding agent enabled, it takes a worktree, runs repository checks and opens a draft pull request. The owner controls merge and release.",
        ("theme", "target_metric"),
        _template_builder(_kid),
    ))
