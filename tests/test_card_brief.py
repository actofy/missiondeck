import json

from cc import card_brief, ideas, jobs, missions, templates


def test_draft_to_signed_card_to_worker_uses_one_brief(conn):
    request = "Review checkout attribution " + "across all the configured sources " * 5
    why = "Compare the observed checkout and receipt counts. " * 10
    draft = templates.Draft(template="decision", title=request, why=why, question="Which source is reliable?",
                            cites=["payments"]).from_source("Product", "signal-1", repository="app")
    card = templates.build_card(conn, "demo", draft)
    mid = missions.propose(conn, app="demo", card=card)
    raw = json.loads(missions._get(conn, mid)["card"])
    assert raw["intake"] == draft.intake.model_dump() and missions.card_sig(raw) == missions.card_sig(card.model_dump())
    assert ideas.seen(conn, "demo", request)
    b = card_brief.for_card(raw)
    assert b["request"] == request and b["rationale"] == why
    assert b["title"].endswith("…") and len(b["title"]) <= 80
    assert len(b["description"]) <= 280 and b["description"].endswith("…")
    assert b["source"] == {"area":"Product", "reference":"signal-1", "facts":{"repository":"app"}}
    assert b["evidence"] == ["payments"] and b["question"] == "Which source is reliable?"
    ctx = jobs.Ctx(conn, {"app":"demo","mission_id":mid}, {}, True, {})
    assert ctx.task_brief == {**b, "app":"demo", "mission_id":mid, "plan": raw}
    assert "plan" not in card_brief.writer_context(ctx.task_brief)
    assert card_brief.stored(conn, "another-app", mid) is None


def test_unmodified_legacy_card_and_limits(conn):
    request = "A full request that was previously shortened for display"
    raw = {"lane":"system","result":request,"why":"Inspect the records.","steps":[{"type":"read","input":{"ids":[1,2]}}],
           "checks":["Record the receipt"], "buys":[{"max_usd":2}], "run":{"claude_max_usd":1.5}}
    mid = missions.create(conn, app="demo", lane="system", title=request[:22], card=raw)
    b = card_brief.stored(conn, "demo", mid)
    assert b["request"] == request and b["source"]["area"] is None
    assert b["steps"] == ["read"] and b["plan"]["steps"][0]["input"] == {"ids":[1,2]}
    assert b["limits"] == {"days":1,"purchase_usd":2,"model_usd":1.5,"publishes":[]}
    assert b["acceptance"] == ["Record the receipt"]
    assert missions._get(conn, mid)["card_sig"] == missions.card_sig(raw) and json.loads(missions._get(conn, mid)["card"]) == raw


def test_jobs_without_a_saved_card_have_no_brief(conn):
    conn.execute("INSERT INTO mission(id,app,status) VALUES('legacy','demo','running')")
    for mid in (None, "legacy"):
        assert card_brief.stored(conn, "demo", mid) is None


def test_reviewed_card_corrections_are_scoped_idempotent_and_preserve_approvals(conn):
    import pytest
    from cc import api
    from cc.queue_maintenance import Correction, apply_manifest, normalize
    card = {"result":"Review attrib", "lane":"decision", "why":"Original snapshot.", "steps":[], "question":"Which source counted installs?"}
    sig = missions.card_sig(card)
    def create(status):
        return missions.create(conn, app="demo", lane="decision", title=card["result"], card=card, status=status)
    waiting, done = create("waiting"), create("done")
    conn.execute("UPDATE mission SET approved_sig=?,approved_at='yesterday',template='decision',template_inferred=1 WHERE id=?", (sig,done))
    frozen = dict(missions._get(conn, done))
    intake = card_brief.Intake(area="Planner", reference="original trace", title="Review install attribution",
                               description="Compare the two recorded sources.", request="Review install attribution across both sources.")
    changed = {**card, "intake":intake.model_dump(), "result":intake.request}
    edit = Correction(id=waiting, app="demo", signature=sig, mode="waiting", intake=intake, text={"result":intake.request},
                      after_signature=missions.card_sig(changed))
    annotation = Correction(id=done, app="demo", signature=sig, mode="display", intake=intake)
    assert normalize(conn,[edit,annotation]) == {"waiting":1, "display":1,"unchanged":0}
    assert missions._get(conn,waiting)["card_sig"] == sig
    with pytest.raises(ValueError):
        apply_manifest(conn,[edit,annotation.model_copy(update={"signature":"stale"})])
    assert missions._get(conn,waiting)["card_sig"] == sig
    apply_manifest(conn,[edit,annotation])
    assert dict(missions._get(conn,done)) == frozen
    assert apply_manifest(conn,[edit,annotation]) == {"waiting":0, "display":0, "unchanged":2}
    assert json.loads(missions._get(conn,waiting)["card"]) == changed
    assert card_brief.stored(conn,"demo",waiting)["source"]["reference"] == "original trace"
    assert card_brief.stored(conn,"demo",done)["source"]["reference"] is None
    b = api.runs(conn,done)["brief"]
    assert b["title"] == intake.title and b["template"] == "decision" and b["template_inferred"]
    assert api.queue(conn,"demo")["results"][0]["brief"] == b
    # A different revision cannot inherit a display note and a different workspace cannot repair the record.
    conn.execute("UPDATE mission SET card_sig='different' WHERE id=?", (done,))
    assert api.runs(conn,done)["brief"]["source"]["reference"] is None
    with pytest.raises(ValueError):
        apply_manifest(conn,[edit.model_copy(update={"app":"another-app"})])
