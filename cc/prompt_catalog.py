"""Named prompts with actual call sites. Draft files without a caller are deliberately excluded."""
from cc import (aeo, aso_brain, aso_lane, ask, billing_review, brain, config, constitution, db, editing, identity, judge, lanes, llm, market, market_lanes,
                outreach, pages, postreport, product, prompt_log, reels, search, sources, studio, system, units)

# Name, workspace area, use, related templates, related schedules. A template can use a prompt at planning time.
REELS = ("reels.daily", "multiply.chapter")
WEB = ("seo.page", "aeo.page", "refresh.page", "multiply.chapter")
ENTRIES = (
    (market.DECODE_PROMPT, "market", "Decode a market reel", (), ("market.run",)),
    (market.PATTERNS_PROMPT, "market", "Group market patterns", (), ("market.run",)),
    (market.WRITE_PROMPT, "market", "Draft openings from a pattern", (), ()),
    (market_lanes.KEY, "market", "Suggest what to build from one market lane", (), ()),
    (judge.PROMPT, "market", "Compare two reels in the judge exam", (), ("judge.exam",)),
    (sources.PATTERNS, "market", "Read source patterns for a reel", REELS, ()),
    (reels.PROMPT, "market", "Write the reel batch", REELS, ()),
    (reels.VISION_PROMPT, "market", "Review reel frames", REELS, ()),
    (studio.PROMPT, "market", "Propose a studio reel", ("studio.reel",), ()),
    (units.SCRIPT_PROMPT, "market", "Write the film as text: scenes, narration and pictures", ("reels.still", "reels.recipe"), ()),
    (units.JUDGE_PROMPT, "market", "Pick the best of a scene's candidate pictures", ("reels.recipe",), ()),
    (postreport.PROMPT, "market", "Label an opening from a published reel", (), ()),
    (editing.PROMPT, "market", "Turn editing feedback into a rule", (), ()),
    (lanes.PROMPTS["long"], "market", "Write a long-form chapter", ("youtube.chapter", "multiply.chapter"), ()),
    (lanes.PROMPTS["pins"], "market", "Write a batch of pins", ("pins.batch", "multiply.chapter"), ()),
    (search.PANEL_PROMPT, "search", "Check answers to search questions", (), ("search.run",)),
    (search.PLANNER_PROMPT, "search", "Propose a page from a search gap", (), ("search.propose",)),
    (aeo.PROMPT, "search", "Measure mentions in an answer panel", ("aeo.panel",), ()),
    (lanes.PROMPTS["web"], "search", "Write the page handoff", WEB, ()),
    (pages.PROMPT, "product", "Brief a store page change", ("store_page.improve",), ()),
    (product.PROMPT_NAME, "product", "Propose engineering work", ("product.fix", "product.feature", "pipeline.fix", "product.experiment"), ()),
    (billing_review.PROMPT, "product", "Reconcile payers and purchase tracking", (billing_review.TEMPLATE,), ()),
    (aso_lane.PROMPT, "product", "Write store text and review replies", aso_lane.KINDS, ()),
    (aso_brain.FIND_PROMPT, "product", "Find more store ideas", (), ()),
    (brain.CEO, "planning", "Draft mission cards", (), ("brain.morning",)),
    (brain.CRITIC, "planning", "Review a proposed card", (), ("brain.morning", "search.propose")),
    (constitution.RULES, "planning", "Rules included in planner and critic instructions", (), ("brain.morning", "search.propose")),
    (brain.LESSON, "planning", "Write the lesson after a verdict", (), ("brain.judge",)),
    (system.RETRO, "planning", "Review the week", ("retro.weekly",), ("retro.weekly",)),
    (system.SCOUT, "planning", "Scout improvements to the system", ("scout.weekly",), ("scout.weekly",)),
    (ask.PROMPT, "planning", "Answer a question about stored data", (), ()),
    (outreach.SCOUT_PROMPT, "scout", "Find evidence for a new market", (), ("outreach.scout",)),
    (outreach.QUALIFY_PROMPT, "scout", "Qualify people and draft their sequence", ("outreach.series",), ()),
)


# Entries whose prompt each workspace names for itself (its apps/<app>.yaml): the entry holds a default or a key, this gives the name.
WORKSPACE = {billing_review.PROMPT: billing_review.prompt_for, aeo.PROMPT: aeo.prompt_for,
             units.SCRIPT_PROMPT: lambda app: units.prompt_of(app, units.SCRIPT_PROMPT),
             units.JUDGE_PROMPT: lambda app: units.prompt_of(app, units.JUDGE_PROMPT),
             market_lanes.KEY: lambda app: config.prompt_name(app, market_lanes.KEY)}


def named(app: str) -> list[tuple]:
    """ENTRIES as this workspace names them."""
    return [(WORKSPACE[name](app) if name in WORKSPACE else name, *rest) for name, *rest in ENTRIES]


def listing(conn, app):
    is_outreach = identity.kind(conn, app) == "outreach"
    return [dict(name=name, area=area, title=title, templates=templates, schedules=schedules)
            for (name, area, title, templates, schedules), (key, *_) in zip(named(app), ENTRIES)
            if (area == "scout") == is_outreach or (is_outreach and key in (brain.CRITIC, constitution.RULES))]


def inspect(conn, app, name):
    if not any(row["name"] == name for row in listing(conn, app)):
        raise KeyError(name)
    key = {studio.PROMPT: f"studio.prompt.{app}", product.PROMPT_NAME: product.PROMPT_SETTING.format(app=app)}.get(name)
    override = db.get_setting(conn, key) if key else None
    body, version, source = (override, None, "Workspace override") if override else llm.resolve_prompt(name)
    return {"name": name, "source": source, "version": version, "body": config.redact(body),
            **prompt_log.console_links(name, source, version)}
