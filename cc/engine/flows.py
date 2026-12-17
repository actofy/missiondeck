"""Temporal workflows. Activities do the I/O. The workflow only moves ids and waits.

temporalio 1.38 is the SDK. The spec left the version unnamed; it is recorded in docs/build-log.md.
Tests use Temporal's time-skipping server, so a seven-day wait finishes in seconds.
"""
from datetime import timedelta

from temporalio import activity, workflow
from temporalio.common import RetryPolicy

COLLECT = RetryPolicy(maximum_attempts=6)
MODEL = RetryPolicy(maximum_attempts=3)
NONE = RetryPolicy(maximum_attempts=1)


def _engine():
    from cc.engine.store import current
    return current()


@activity.defn
async def collect_source(run_id: str) -> str:
    _engine().mark_stage(run_id, "collect")
    return "collect"


@activity.defn
async def digest_document(run_id: str) -> str:
    _engine().mark_stage(run_id, "digest")
    return "digest"


@activity.defn
async def find_insights(run_id: str) -> str:
    _engine().mark_stage(run_id, "find")
    return "find"


@activity.defn
async def suggest_changes(run_id: str) -> str:
    _engine().mark_stage(run_id, "suggest")
    return "suggest"


@activity.defn
async def plan_items(run_id: str) -> str:
    _engine().mark_stage(run_id, "plan")
    return "plan"


@activity.defn
async def make_output(run_id: str) -> str:
    _engine().mark_stage(run_id, "make")
    return "make"


@activity.defn
async def hard_checks(run_id: str) -> str:
    _engine().mark_stage(run_id, "check")
    return "check"


@activity.defn
async def check_grant(run_id: str) -> str:
    engine = _engine()
    run = engine.runs.get(run_id) or {}
    if run.get("hold") == "approval":
        engine.mark_stage(run_id, "approve")
        return "waiting"
    engine.mark_stage(run_id, "approve")
    return "approved"


@activity.defn
async def dispatch_post(run_id: str) -> str:
    engine = _engine()
    effect = run_id + ":publish"

    def send():
        if engine.listings.pop("__lose__", None):
            engine.listings[effect] = {"id": effect, "external_id": "ext-1"}
            raise TimeoutError("no answer")
        return {"id": effect, "external_id": "ext-1"}

    def listed(effect_id: str):
        return engine.listings.get(effect_id)

    row = engine.publish(effect, send, listed)
    engine.mark_stage(run_id, "publish")
    return row["state"]


@activity.defn
async def read_metrics(window: str) -> str:
    return _engine().measure(window)


@activity.defn
async def project_status(payload: dict) -> str:
    run = _engine().runs.setdefault(payload["run_id"], {"id": payload["run_id"], "stages": []})
    run["status"] = payload["status"]
    return payload["status"]


@activity.defn
async def write_lesson(run_id: str) -> str:
    _engine().mark_stage(run_id, "learn")
    _engine().finish(run_id)
    return "learn"


@activity.defn
async def hand_off(run_id: str) -> str:
    _engine().mark_stage(run_id, "hand_off")
    return "hand_off"


@workflow.defn
class WatchFlow:
    """Collect, digest, find, suggest. No outside effect."""

    @workflow.run
    async def run(self, run_id: str) -> str:
        for name in ("collect_source", "digest_document", "find_insights", "suggest_changes"):
            await workflow.execute_activity(name, run_id, start_to_close_timeout=timedelta(minutes=5), retry_policy=COLLECT)
        await workflow.execute_activity("project_status", {"run_id": run_id, "status": "completed"}, start_to_close_timeout=timedelta(seconds=30), retry_policy=COLLECT)
        return "completed"


@workflow.defn
class PublishFlow:
    """Make and hold through measure. Windows come from the input so the workflow stays deterministic."""

    @workflow.run
    async def run(self, payload: dict) -> str:
        run_id = payload["run_id"]
        await workflow.execute_activity("plan_items", run_id, start_to_close_timeout=timedelta(minutes=20), retry_policy=MODEL)
        await workflow.execute_activity("make_output", run_id, start_to_close_timeout=timedelta(minutes=20), retry_policy=MODEL)
        await workflow.execute_activity("hard_checks", run_id, start_to_close_timeout=timedelta(minutes=20), retry_policy=MODEL)
        approved = await workflow.execute_activity("check_grant", run_id, start_to_close_timeout=timedelta(minutes=5), retry_policy=NONE)
        if approved != "approved":
            return "waiting"
        await workflow.execute_activity("dispatch_post", run_id, start_to_close_timeout=timedelta(minutes=5), retry_policy=NONE)
        start = workflow.now()
        for hours, name in payload.get("windows") or ((24, "24h"), (72, "72h"), (168, "7d")):
            wait = start + timedelta(hours=hours) - workflow.now()
            if wait.total_seconds() > 0:
                await workflow.sleep(wait)
            await workflow.execute_activity("read_metrics", name, start_to_close_timeout=timedelta(minutes=5), retry_policy=COLLECT)
        await workflow.execute_activity("write_lesson", run_id, start_to_close_timeout=timedelta(minutes=5), retry_policy=COLLECT)
        return "completed"


@workflow.defn
class HandoffFlow:
    """A brief for a person. No outside write."""

    @workflow.run
    async def run(self, run_id: str) -> str:
        await workflow.execute_activity("plan_items", run_id, start_to_close_timeout=timedelta(minutes=20), retry_policy=MODEL)
        await workflow.execute_activity("make_output", run_id, start_to_close_timeout=timedelta(minutes=20), retry_policy=MODEL)
        await workflow.execute_activity("hand_off", run_id, start_to_close_timeout=timedelta(minutes=5), retry_policy=NONE)
        await workflow.execute_activity("write_lesson", run_id, start_to_close_timeout=timedelta(minutes=5), retry_policy=COLLECT)
        return "completed"


WATCH_ACTIVITIES = [collect_source, digest_document, find_insights, suggest_changes, project_status]
PUBLISH_ACTIVITIES = [plan_items, make_output, hard_checks, check_grant, dispatch_post, read_metrics, write_lesson]
HANDOFF_ACTIVITIES = [plan_items, make_output, hand_off, write_lesson]
