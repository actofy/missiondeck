"""One tracer run of each shape on Temporal's time-skipping server. Providers are stand-ins."""
import asyncio
import uuid

import pytest

pytest.importorskip("temporalio")

from temporalio.testing import WorkflowEnvironment
from temporalio.worker import Replayer, Worker

from cc.engine.flows import HANDOFF_ACTIVITIES, PUBLISH_ACTIVITIES, WATCH_ACTIVITIES, HandoffFlow, PublishFlow, WatchFlow
from cc.engine.store import Engine, set_current


@pytest.fixture
def eng():
    engine = Engine()
    set_current(engine)
    return engine


def test_a_watch_run_survives_replay_and_matches_its_projection(eng):
    run_id = "r_" + uuid.uuid4().hex[:16]

    async def go():
        async with await WorkflowEnvironment.start_time_skipping() as env:
            async with Worker(env.client, task_queue="cc-watch", workflows=[WatchFlow], activities=WATCH_ACTIVITIES):
                result = await env.client.execute_workflow(WatchFlow.run, run_id, id=run_id, task_queue="cc-watch")
            history = await env.client.get_workflow_handle(run_id).fetch_history()
            await Replayer(workflows=[WatchFlow]).replay_workflow(history)
            return result

    assert asyncio.run(go()) == "completed"
    assert eng.runs[run_id]["status"] == "completed"
    assert eng.runs[run_id]["stages"] == ["collect", "digest", "find", "suggest"]


def test_publish_measures_at_three_windows_and_a_lost_answer_is_not_sent_twice(eng):
    eng.listings["__lose__"] = True
    payload = {"run_id": "r_pub", "windows": [[24, "24h"], [72, "72h"], [168, "7d"]]}

    async def go():
        async with await WorkflowEnvironment.start_time_skipping() as env:
            async with Worker(env.client, task_queue="cc-pub", workflows=[PublishFlow], activities=PUBLISH_ACTIVITIES):
                return await env.client.execute_workflow(PublishFlow.run, payload, id="r_pub", task_queue="cc-pub")

    assert asyncio.run(go()) == "completed"
    assert eng.measures == ["24h", "72h", "7d"]
    assert eng.sent == ["r_pub:publish"]
    assert eng.effects["r_pub:publish"]["state"] == "confirmed"


def test_a_handoff_writes_no_outside_effect(eng):
    async def go():
        async with await WorkflowEnvironment.start_time_skipping() as env:
            async with Worker(env.client, task_queue="cc-hand", workflows=[HandoffFlow], activities=HANDOFF_ACTIVITIES):
                return await env.client.execute_workflow(HandoffFlow.run, "r_hand", id="r_hand", task_queue="cc-hand")

    assert asyncio.run(go()) == "completed"
    assert eng.sent == []
    assert "hand_off" in eng.runs["r_hand"]["stages"]
