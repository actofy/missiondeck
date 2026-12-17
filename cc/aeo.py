"""Whether AI answers name the configured product. One web search per configured question. The card needs a yes: search costs money.

Importing this module registers the aeo.panel template and its gated job."""
import json

from pydantic import BaseModel

from cc import config, db, jobs, llm
from cc.missions import Card, Step
from cc.templates import Draft, Template

PROMPT = "core/command-center/aeo-panel.md"


def prompt_for(app):
    return config.apps().get(app,{}).get("aeo_prompt") or PROMPT

SEARCHES = 3


class Answer(BaseModel):
    question: str
    named: bool
    position: int
    sources: list[str]


def _card(conn, app: str, d: Draft) -> Card:
    questions = config.apps()[app].get("aeo_questions") or []
    if not questions:
        raise ValueError("no questions are configured for the AI-answer panel")
    name = config.apps()[app].get("name") or app
    cost = len(questions) * SEARCHES * llm.WEB_SEARCH_USD
    return Card(
        result=d.title or f"See whether AI answers name {name}", lane="system", theme=d.theme, why=(
            f"{d.why} One web search for each of {len(questions)} questions. Worst case about ${cost:.2f} on top of the tokens, inside the monthly cap.").strip(),
        completion={"checks":[{"kind":"output","step":0,"field":"questions","equals":len(questions),"label":"Answers recorded for every approved question"}]},
        cites=d.cites, steps=[Step(type="aeo.panel", input={"questions": list(questions),"product_name":name,"prompt_name":prompt_for(app)})], lock_keys=["system:aeo"], cooldown_days=6).from_source("AEO", questions="\n".join(questions))


templates_registered = Template(
    "aeo.panel", "Asks a short list of questions with web search and records whether the answers name the configured product.",
    "Web searches (a few per question) inside the monthly model cap, and rows in the numbers. Nothing is published.",
    ("theme",), _card)


def _register() -> None:
    from cc import templates
    templates.register(templates_registered)


_register()


@jobs.handler("aeo.panel", gated=True)
def panel(ctx: jobs.Ctx) -> dict:
    app, questions = ctx.job["app"], list(ctx.input.get("questions") or [])
    if ctx.dry_run:
        return {"dry_run": True, "questions": len(questions), "worst_case_searches": len(questions) * SEARCHES}
    named = 0
    for question in questions:
        prompt=ctx.input.get("prompt_name") or prompt_for(app)
        content=json.dumps({"product":ctx.input.get("product_name") or config.apps().get(app,{}).get("name") or app,
                            "question":question}) if prompt==PROMPT else question
        answer = llm.call("worker", user_content=content, prompt_name=prompt, schema=Answer, app=app, mission_id=ctx.job["mission_id"],
                          job_id=ctx.job["id"], label="aeo", conn=ctx.conn, web_search={"max_uses": SEARCHES}, max_tokens=4000).parsed
        dim = question[:120]
        db.upsert_metric(ctx.conn, app, db.iso()[:10], "aeo", "named", 1.0 if answer.named else 0.0, dim)
        db.upsert_metric(ctx.conn, app, db.iso()[:10], "aeo", "position", float(answer.position), dim)
        named += int(answer.named)
    if questions:
        db.upsert_metric(ctx.conn, app, db.iso()[:10], "aeo", "mention_rate", named / len(questions))
    return {"questions": len(questions), "named": named}
