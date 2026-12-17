import json
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from test_cli import NOW, WEEKLY_WORK, calls, tick, tick_log  # noqa: F401  (calls is a fixture: every stage of the tick replaced by a recorder)

from cc import brain, cli, config, db, judge, market, schedule, search

APP = "demo"
LA = ZoneInfo("America/Los_Angeles")
NEW_JOBS = ("market.run", "judge.exam", "search.run", "search.propose", "stores.agent_fetch", "outreach.scout")
IDS = ["brain.morning", "brain.judge", "retro.weekly", "scout.weekly", "market.run", "judge.exam", "reels.score_tags", "ads.stage_winners", "search.run", "search.propose", "stores.refresh", "stores.agent_fetch", "backup.daily", "cleanup.weekly", "outreach.scout"]


def la(y, m, d, h=0, mi=0):
    return datetime(y, m, d, h, mi, tzinfo=LA)


def put(conn, id_, **change):
    """An owner's change, stored the way `schedule.set` stores it (without the validation, so a test can pick the exact shape)."""
    db.set_setting(conn, f"schedule.{id_}", json.dumps(change))


def sources():
    return list(config.cfg()["collect_every_hours"])


# ---- defaults ---------------------------------------------------------------------------------------------------------

def test_the_list_is_every_recurring_job_in_group_order_with_one_numbers_job_per_source(conn):
    v = schedule.view(conn, APP)
    assert [j["id"] for j in v["jobs"]] == [j for j in IDS if j != "outreach.scout"] + [f"collect.{s}" for s in sources()]
    assert [j["group"] for j in v["jobs"]] == ["decisions"] * 4 + ["reels"] * 4 + ["search"] * 2 + ["stores"] * 2 + ["numbers"] * (len(sources()) + 2)
    assert all(j["what"].endswith(".") and j["title"] for j in v["jobs"])


def test_defaults_are_what_config_yaml_says_and_the_three_new_jobs_and_the_exam_are_off(conn):
    c = config.cfg()
    for id_ in ("brain.morning", "brain.judge"):
        assert schedule.get(conn, id_)["every"] == {"kind": "daily", "hour": c["brain_hour"]}
    for id_ in schedule.WEEKLY_JOBS:
        assert schedule.get(conn, id_)["every"] == {"kind": "weekly", "day": c["weekly_day"], "hour": c["weekly_hour"]}
    for s, hours in c["collect_every_hours"].items():
        assert schedule.get(conn, f"collect.{s}")["every"] == {"kind": "hours", "hours": hours}
    assert {j: schedule.get(conn, j)["enabled"] for j in IDS} == {j: j not in NEW_JOBS for j in IDS}
    assert schedule.get(conn, "market.run")["every"] == {"kind": "weekly", "day": "mon", "hour": 5}
    assert schedule.get(conn, "judge.exam")["every"] == {"kind": "monthly", "day_of_month": 1, "hour": 5}
    assert schedule.get(conn, "search.run")["every"] == {"kind": "weekly", "day": "mon", "hour": 5}
    assert schedule.get(conn, "search.propose")["every"] == {"kind": "weekly", "day": "mon", "hour": 6}


def test_a_changed_config_value_is_the_default_and_a_new_source_is_a_new_job(conn, monkeypatch):
    monkeypatch.setitem(config.cfg(), "brain_hour", 9)
    monkeypatch.setitem(config.cfg(), "collect_every_hours", {**config.cfg()["collect_every_hours"], "newsource": 5})
    assert schedule.get(conn, "brain.morning")["every"]["hour"] == 9
    assert schedule.get(conn, "collect.newsource")["every"] == {"kind": "hours", "hours": 5}
    assert schedule.view(conn, APP)["jobs"][-1]["what"] == "Pulls the newsource numbers."


def test_with_no_change_stored_the_old_timing_holds(conn):
    assert not schedule.due(conn, "brain.morning", la(2026, 12, 3, 5, 59)) and schedule.due(conn, "brain.morning", la(2026, 12, 3, 6))
    db.set_setting(conn, "brain.last_morning", "2026-12-03")                      # what the tick wrote before schedules existed
    assert not schedule.due(conn, "brain.morning", la(2026, 12, 3, 9)) and not schedule.due(conn, "brain.judge", la(2026, 12, 3, 9))
    assert schedule.due(conn, "brain.morning", la(2026, 12, 4, 6))
    db.set_setting(conn, "weekly.last_week", "2026-W49")
    assert not any(schedule.due(conn, j, la(2026, 12, 3, 9)) for j in schedule.WEEKLY_JOBS)
    assert all(schedule.due(conn, j, la(2026, 12, 7, 7)) for j in schedule.WEEKLY_JOBS)
    assert not any(schedule.due(conn, j, la(2026, 12, 7, 7)) for j in NEW_JOBS)  # off


# ---- due and next_due -------------------------------------------------------------------------------------------------

def test_hours_are_due_once_the_interval_has_passed_since_the_last_start(conn):
    put(conn, "search.run", enabled=True, every={"kind": "hours", "hours": 72})
    assert schedule.due(conn, "search.run", NOW) and schedule.next_due(conn, "search.run", NOW) == NOW.astimezone(LA)   # never started
    schedule.mark(conn, "search.run", NOW)
    assert not schedule.due(conn, "search.run", NOW + timedelta(hours=71, minutes=59)) and schedule.due(conn, "search.run", NOW + timedelta(hours=72))
    assert schedule.next_due(conn, "search.run", NOW + timedelta(hours=1)) == (NOW + timedelta(hours=72)).astimezone(LA)
    assert schedule.next_due(conn, "search.run", NOW + timedelta(hours=100)) == (NOW + timedelta(hours=100)).astimezone(LA)   # overdue: at the next tick


def test_daily_is_due_from_its_hour_once_a_local_day(conn):
    put(conn, "market.run", enabled=True, every={"kind": "daily", "hour": 23})
    assert not schedule.due(conn, "market.run", la(2026, 12, 3, 22, 59)) and schedule.due(conn, "market.run", la(2026, 12, 3, 23))
    assert schedule.next_due(conn, "market.run", la(2026, 12, 3, 12)) == la(2026, 12, 3, 23)
    assert schedule.next_due(conn, "market.run", la(2026, 12, 3, 23, 30)) == la(2026, 12, 3, 23, 30)   # due: the next tick starts it
    schedule.mark(conn, "market.run", la(2026, 12, 3, 23, 5))
    assert not schedule.due(conn, "market.run", la(2026, 12, 3, 23, 50)) and schedule.next_due(conn, "market.run", la(2026, 12, 3, 23, 50)) == la(2026, 12, 4, 23)
    assert schedule.due(conn, "market.run", la(2026, 12, 4, 23)) and not schedule.due(conn, "market.run", la(2026, 12, 4, 0, 30))   # the day rolls over at local midnight


def test_the_day_follows_the_time_zone_not_utc(conn, monkeypatch):
    put(conn, "market.run", enabled=True, every={"kind": "daily", "hour": 6})
    schedule.mark(conn, "market.run", datetime(2026, 12, 3, 14, 5, tzinfo=timezone.utc))        # 06:05 on the 3rd in Los Angeles
    assert not schedule.due(conn, "market.run", datetime(2026, 12, 4, 7, 0, tzinfo=timezone.utc))    # still the 3rd (23:00) there
    assert schedule.due(conn, "market.run", datetime(2026, 12, 4, 14, 0, tzinfo=timezone.utc))
    monkeypatch.setitem(config.cfg(), "timezone", "Asia/Kolkata")                               # +5:30: 14:00Z is already 19:30 on the 4th... and the 3rd's mark is a different day
    assert schedule.due(conn, "market.run", datetime(2026, 12, 4, 0, 30, tzinfo=timezone.utc))      # 06:00 on the 4th in Kolkata


def test_weekly_is_due_from_its_day_and_hour_once_an_iso_week_and_catches_up(conn):
    put(conn, "market.run", enabled=True, every={"kind": "weekly", "day": "wed", "hour": 5})
    assert not schedule.due(conn, "market.run", la(2026, 12, 2, 4, 59)) and schedule.due(conn, "market.run", la(2026, 12, 2, 5))
    assert schedule.due(conn, "market.run", la(2026, 12, 6, 20))                                  # Sunday: a machine that slept still catches up
    assert schedule.next_due(conn, "market.run", la(2026, 12, 1, 12)) == la(2026, 12, 2, 5)
    schedule.mark(conn, "market.run", la(2026, 12, 2, 5, 10))
    assert not schedule.due(conn, "market.run", la(2026, 12, 6, 20)) and schedule.next_due(conn, "market.run", la(2026, 12, 3)) == la(2026, 12, 9, 5)
    assert not schedule.due(conn, "market.run", la(2026, 12, 7, 12))                              # next week, before Wednesday
    assert schedule.due(conn, "market.run", la(2026, 12, 9, 5))


def test_weekly_across_a_year_boundary_uses_the_iso_week(conn):
    put(conn, "market.run", enabled=True, every={"kind": "weekly", "day": "mon", "hour": 5})
    schedule.mark(conn, "market.run", la(2026, 12, 28, 5, 1))                                     # 2026-W53
    assert not schedule.due(conn, "market.run", la(2027, 1, 3, 9)) and schedule.due(conn, "market.run", la(2027, 1, 4, 5))   # Monday 2027-W01
    assert schedule.next_due(conn, "market.run", la(2027, 1, 1)) == la(2027, 1, 4, 5)


def test_monthly_is_due_from_its_day_and_hour_once_a_month_and_rolls_over_the_year(conn):
    put(conn, "judge.exam", enabled=True, every={"kind": "monthly", "day_of_month": 1, "hour": 5})
    assert schedule.due(conn, "judge.exam", la(2026, 11, 20))                                     # never run: this month's day has passed
    schedule.mark(conn, "judge.exam", la(2026, 11, 1, 5, 2))
    assert not schedule.due(conn, "judge.exam", la(2026, 11, 30, 23)) and not schedule.due(conn, "judge.exam", la(2026, 12, 1, 4, 59))
    assert schedule.due(conn, "judge.exam", la(2026, 12, 1, 5))
    assert schedule.next_due(conn, "judge.exam", la(2026, 11, 30)) == la(2026, 12, 1, 5)
    schedule.mark(conn, "judge.exam", la(2026, 12, 1, 5, 2))
    assert schedule.next_due(conn, "judge.exam", la(2026, 12, 15)) == la(2027, 1, 1, 5)
    put(conn, "judge.exam", enabled=True, every={"kind": "monthly", "day_of_month": 28, "hour": 23})
    schedule.mark(conn, "judge.exam", la(2026, 11, 28, 23, 1))
    assert not schedule.due(conn, "judge.exam", la(2026, 12, 28, 22)) and schedule.due(conn, "judge.exam", la(2026, 12, 28, 23))


def test_an_off_job_is_never_due_and_has_no_next_time(conn):
    for every in ({"kind": "hours", "hours": 1}, {"kind": "daily", "hour": 0}, {"kind": "weekly", "day": "mon", "hour": 0}, {"kind": "monthly", "day_of_month": 1, "hour": 0}):
        put(conn, "market.run", enabled=False, every=every)
        assert not schedule.due(conn, "market.run", la(2026, 12, 3, 12)) and schedule.next_due(conn, "market.run", la(2026, 12, 3, 12)) is None
    put(conn, "collect.asc", enabled=False)
    assert cli.due_sources(conn, NOW) == {s: 3 for s in sources() if s != "asc"}                  # a source that is off is not pulled


def test_the_numbers_record_their_own_pull_and_are_not_marked(conn):
    schedule.mark(conn, "collect.asc", NOW)
    assert db.get_setting(conn, "schedule.collect.asc.last") is None and schedule.due(conn, "collect.asc", NOW)
    db.set_setting(conn, "collect.asc.last_ok", db.iso(NOW - timedelta(hours=11)))
    assert not schedule.due(conn, "collect.asc", NOW) and schedule.next_due(conn, "collect.asc", NOW) == (NOW + timedelta(hours=1)).astimezone(LA)


# ---- changing it ------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("id_, kw, words", [
    ("nope", {"enabled": True}, "no such schedule"),
    ("market.run", {}, "Nothing was changed"),
    ("market.run", {"reset": True, "enabled": True}, "on its own"),
    ("market.run", {"enabled": "yes"}, "yes or no"),
    ("market.run", {"every": "daily"}, "not a frequency"),
    ("market.run", {"every": {"kind": "yearly"}}, "must be hours, daily, weekly or monthly"),
    ("collect.asc", {"every": {"kind": "daily", "hour": 6}}, "can only run: hours"),
    ("market.run", {"every": {"kind": "hours", "hours": 0}}, "1 to 168"),
    ("market.run", {"every": {"kind": "hours", "hours": 169}}, "1 to 168"),
    ("market.run", {"every": {"kind": "hours", "hours": 2.5}}, "1 to 168"),
    ("market.run", {"every": {"kind": "hours", "hours": True}}, "1 to 168"),
    ("market.run", {"every": {"kind": "daily", "hour": 24}}, "0 to 23"),
    ("market.run", {"every": {"kind": "daily"}}, "0 to 23"),
    ("market.run", {"every": {"kind": "weekly", "day": "monday", "hour": 5}}, "Monday to Sunday"),
    ("market.run", {"every": {"kind": "monthly", "day_of_month": 29, "hour": 5}}, "1 to 28"),
    ("market.run", {"every": {"kind": "monthly", "day_of_month": 0, "hour": 5}}, "1 to 28"),
    ("market.run", {"every": {"kind": "daily", "hour": 5, "day": "mon"}}, "no day"),
])
def test_a_change_outside_the_bounds_or_the_jobs_kinds_is_refused_and_nothing_is_stored(conn, id_, kw, words):
    before = conn.execute("SELECT key, value FROM setting ORDER BY key").fetchall()
    with pytest.raises(ValueError, match=words):
        schedule.set(conn, APP, id_, **kw)
    assert [tuple(r) for r in conn.execute("SELECT key, value FROM setting ORDER BY key")] == [tuple(r) for r in before]


def test_a_change_is_stored_merged_logged_and_reset_goes_back(conn):
    job = schedule.set(conn, APP, "brain.morning", every={"kind": "daily", "hour": 9})
    assert job["every"] == {"kind": "daily", "hour": 9} and job["enabled"] is True and job["default"]["every"] == {"kind": "daily", "hour": 6} and job["changed_at"]
    assert schedule.get(conn, "brain.morning")["every"]["hour"] == 9 and json.loads(db.get_setting(conn, "schedule.brain.morning"))["every"] == {"kind": "daily", "hour": 9}
    schedule.set(conn, APP, "brain.morning", enabled=False)
    assert schedule.get(conn, "brain.morning")["every"]["hour"] == 9 and not schedule.get(conn, "brain.morning")["enabled"]    # the two changes add up
    job = schedule.set(conn, APP, "brain.morning", reset=True)
    assert job["every"] == {"kind": "daily", "hour": 6} and job["enabled"] and job["changed_at"] is None and db.get_setting(conn, "schedule.brain.morning") is None
    log = schedule.view(conn, APP)["changes"]
    assert [(c["id"], c["from"], c["to"], c["by"]) for c in log] == [("brain.morning", "off", "daily at 06:00", "owner"), ("brain.morning", "daily at 09:00", "off", "owner"),
                                                                  ("brain.morning", "daily at 06:00", "daily at 09:00", "owner")]
    assert all(c["at"].endswith("Z") for c in log)


def test_a_change_that_changes_nothing_is_not_logged_and_a_value_equal_to_the_default_is_dropped(conn):
    schedule.set(conn, APP, "brain.morning", enabled=True)
    schedule.set(conn, APP, "brain.morning", every={"kind": "daily", "hour": 6})
    assert schedule.view(conn, APP)["changes"] == [] and db.get_setting(conn, "schedule.brain.morning") is None
    schedule.set(conn, APP, "brain.morning", every={"kind": "daily", "hour": 8})
    schedule.set(conn, APP, "brain.morning", every={"kind": "daily", "hour": 6})                # back to the default by hand
    assert db.get_setting(conn, "schedule.brain.morning") is None and schedule.get(conn, "brain.morning")["changed_at"] is None and len(schedule.view(conn, APP)["changes"]) == 2


def test_the_change_log_keeps_the_newest_thirty_and_words_each_kind(conn):
    for n in range(1, 36):
        schedule.set(conn, APP, "collect.asc", every={"kind": "hours", "hours": 12 + n})
    log = schedule.view(conn, APP)["changes"]
    assert len(log) == 30 and log[0]["to"] == "every 47 hours" and log[-1]["to"] == "every 18 hours" and log[0]["from"] == "every 46 hours"
    assert [schedule.phrase(True, e) for e in ({"kind": "hours", "hours": 1}, {"kind": "hours", "hours": 24}, {"kind": "hours", "hours": 72}, {"kind": "weekly", "day": "mon", "hour": 7},
                                              {"kind": "monthly", "day_of_month": 1, "hour": 5})] == ["every hour", "every day", "every 3 days", "weekly, Monday 07:00", "monthly, day 1 at 05:00"]


def test_switching_a_job_on_never_starts_it_at_once(conn):
    now = db.utcnow()
    schedule.set(conn, APP, "market.run", enabled=True, every={"kind": "hours", "hours": 1})
    assert schedule.get(conn, "market.run")["enabled"] and not schedule.due(conn, "market.run", now) and schedule.due(conn, "market.run", now + timedelta(hours=1))
    assert db.get_setting(conn, "schedule.market.run.ran") is None                                # a hold, not a run
    schedule.set(conn, APP, "judge.exam", enabled=True)
    assert not schedule.due(conn, "judge.exam", now)                                              # this month's day has passed: it waits for the next
    assert schedule.next_due(conn, "judge.exam", now) > now.astimezone(LA)


def test_parse_every_reads_the_cli_shapes():
    assert [schedule.parse_every(t) for t in ("hours:6", "daily:6", "weekly:mon:7", "monthly:1:7")] == [
        {"kind": "hours", "hours": 6}, {"kind": "daily", "hour": 6}, {"kind": "weekly", "day": "mon", "hour": 7}, {"kind": "monthly", "day_of_month": 1, "hour": 7}]
    for bad in ("daily", "daily:x", "weekly:7", "yearly:1", "hours:6:7"):
        with pytest.raises(ValueError):
            schedule.parse_every(bad)


# ---- what a run costs -------------------------------------------------------------------------------------------------

def spend(conn, label, usd, day):
    conn.execute("INSERT INTO spend(at,provider,app,label,usd) VALUES(?,?,?,?,?)", (f"{day}T14:00:00Z", "anthropic", APP, label, usd))


def job(conn, id_):
    return next(j for j in schedule.view(conn, APP)["jobs"] if j["id"] == id_)


def test_an_estimate_is_the_mean_of_the_last_runs_spend_by_label(conn):
    for day, a, b in (("2026-11-28", 0.20, 0.05), ("2026-11-29", 0.30, 0.05), ("2026-11-30", 0.10, 0.10)):
        spend(conn, brain.CEO, a, day)
        spend(conn, brain.CRITIC, b, day)
    spend(conn, "other label", 9, "2026-11-30")
    j = job(conn, "brain.morning")
    assert j["est_usd"] == 0.2667 and j["est_note"] == "about 27 cents a run, from the last 3 runs" and j["uses_model"]
    assert j["calls"] == [{"role": "ceo", "model": "claude-opus-5-5"}, {"role": "critic", "model": "claude-opus-5-5"}]
    for n in range(1, 9):
        spend(conn, brain.CEO, 1.0, f"2026-12-0{n}")                                              # only the last five days with spend count
    assert job(conn, "brain.morning")["est_usd"] == 1.0 and "last 5 runs" in job(conn, "brain.morning")["est_note"]


def test_with_no_spend_yet_the_estimate_is_the_configured_maximum_or_zero_with_the_reason(conn):
    m = job(conn, "market.run")
    assert m["est_usd"] == 5.5 and "no run on record yet" in m["est_note"] and [c["role"] for c in m["calls"]] == ["parse", "worker"]
    assert [c["model"] for c in m["calls"]] == ["claude-haiku-5-5", "claude-sonnet-5-5"]
    assert job(conn, "search.run")["est_usd"] == 1.5 and job(conn, "search.run")["calls"] == [{"role": "parse", "model": "claude-haiku-5-5"}]
    exam = job(conn, "judge.exam")
    assert exam["est_usd"] == 0 and "local model" in exam["est_note"] and exam["calls"] == [{"role": "judge", "model": "local:gemma4:31b"}]
    assert job(conn, "brain.morning")["est_usd"] == 0 and "no estimate" in job(conn, "brain.morning")["est_note"]
    for id_ in ("reels.score_tags", "ads.stage_winners", "collect.asc"):
        j = job(conn, id_)
        assert j["est_usd"] == 0 and j["calls"] == [] and not j["uses_model"] and "No model" in j["est_note"]
    assert [c["role"] for c in job(conn, "search.propose")["calls"]] == ["worker", "critic"]
    spend(conn, "market decode", 0.4, "2026-12-01")
    assert job(conn, "market.run")["est_usd"] == 0.4


def test_the_month_total_is_the_enabled_jobs_times_their_runs_in_thirty_days(conn):
    base = schedule.view(conn, APP)["month"]["scheduled_usd"]
    assert base == 0                                                                              # nothing on has a cost on record yet
    spend(conn, brain.CEO, 0.25, "2026-12-01")
    assert schedule.view(conn, APP)["month"]["scheduled_usd"] == 7.5                              # daily: 30 runs
    put(conn, "market.run", enabled=True, every={"kind": "weekly", "day": "mon", "hour": 5})
    assert schedule.view(conn, APP)["month"]["scheduled_usd"] == round(7.5 + 5.5 * 30 / 7, 2)
    put(conn, "market.run", enabled=True, every={"kind": "hours", "hours": 240})
    assert schedule.view(conn, APP)["month"]["scheduled_usd"] == round(7.5 + 5.5 * 3, 2)
    put(conn, "market.run", enabled=True, every={"kind": "monthly", "day_of_month": 3, "hour": 5})
    assert schedule.view(conn, APP)["month"]["scheduled_usd"] == 13.0
    put(conn, "market.run", enabled=False)
    assert schedule.view(conn, APP)["month"]["scheduled_usd"] == 7.5


# ---- the view ---------------------------------------------------------------------------------------------------------

def strings(x):
    if isinstance(x, str):
        yield x
    elif isinstance(x, dict):
        for v in x.values():
            yield from strings(v)
    elif isinstance(x, list):
        for v in x:
            yield from strings(v)


def test_the_view_with_no_change_follows_the_contract_and_holds_no_none_text(conn, monkeypatch):
    v = schedule.view(conn, APP, NOW)
    assert list(v) == ["app", "timer", "timezone", "month", "jobs", "changes"] and v["app"] == APP and v["timezone"] == "America/Los_Angeles" and v["changes"] == []
    assert v["timer"] == {"installed": False, "last_tick": None, "every_minutes": 15}
    assert v["month"] == {"spent_usd": 0.0, "cap_usd": 60, "scheduled_usd": 0.0}
    assert all(list(j) == ["id", "group", "title", "what", "calls", "uses_model", "est_usd", "est_note", "enabled", "every", "default", "choices", "last_run", "last_result", "next_due", "changed_at"] for j in v["jobs"])
    assert all(j["default"] == {"enabled": j["enabled"], "every": j["every"]} and j["changed_at"] is None for j in v["jobs"])
    assert all("None" not in s and "null" not in s for s in strings(v))
    by = {j["id"]: j for j in v["jobs"]}
    assert by["brain.morning"]["choices"] == ["hours", "daily", "weekly", "monthly"] and by["collect.asc"]["choices"] == ["hours"]
    assert by["brain.morning"]["next_due"] == "2026-12-03T16:00:00Z" and by["market.run"]["next_due"] is None   # due at the next tick; the off job has no time
    assert by["collect.asc"]["last_run"] is None and by["brain.morning"]["last_run"] is None


def test_last_run_and_last_result_are_read_from_what_the_job_left(conn):
    db.set_setting(conn, "schedule.brain.morning.ran", "2026-12-03T14:00:10Z")
    for status, n in (("waiting", 2), ("rejected", 1)):
        for i in range(n):
            conn.execute("INSERT INTO mission(id,app,lane,title,status,card,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                         (f"m_{status}{i}", APP, "reels", "T", status, "{}", "2026-12-03T14:01:00Z", "2026-12-03T14:01:00Z"))
    j = job(conn, "brain.morning")
    assert j["last_run"] == "2026-12-03T14:00:10Z" and j["last_result"] == "3 cards proposed, 2 waiting for you, 1 turned down."
    db.set_setting(conn, "collect.asc.last_ok", "2026-12-03T10:00:00Z")
    assert job(conn, "collect.asc")["last_run"] == "2026-12-03T10:00:00Z"
    db.set_setting(conn, market.RUN_KEY, json.dumps({"demo": {"state": "stopped", "started_at": "2026-12-01T13:00:00Z", "note": "The stop switch was turned on.", "spent_usd": 0.5}}))
    assert job(conn, "market.run")["last_result"] == "Stopped: The stop switch was turned on." and job(conn, "market.run")["last_run"] == "2026-12-01T13:00:00Z"
    db.set_setting(conn, search.RUN_KEY, json.dumps({"demo": {"state": "idle", "started_at": "2026-12-01T13:00:00Z", "spent_usd": 0.42, "note": None}}))
    assert job(conn, "search.run")["last_result"] == "Finished; the model calls cost 42 cents."
    db.set_setting(conn, judge.EXAM_KEY + "local:gemma4:31b", json.dumps({"at": "2026-12-01T05:00:00Z", "passed": False, "pairs": 100, "correct": 0.5}))
    assert job(conn, "judge.exam")["last_run"] == "2026-12-01T05:00:00Z" and job(conn, "judge.exam")["last_result"].startswith("Did not pass: 100 pairs")


# ---- the tick ---------------------------------------------------------------------------------------------------------

@pytest.fixture
def runs(conn, calls, monkeypatch):
    """The four jobs the owner can switch on, each replaced by a recorder; what each saw of its marker is kept."""
    log = []

    def fake(name):
        def run(*a, **k):
            log.append((name, db.get_setting(conn, f"schedule.{name}.last")))
        return run
    monkeypatch.setattr(market, "run", fake("market.run"))
    monkeypatch.setattr(judge, "exam", fake("judge.exam"))
    monkeypatch.setattr(search, "run", fake("search.run"))
    monkeypatch.setattr(search, "propose", fake("search.propose"))
    return log


def on(conn, *ids):
    for i in ids:
        schedule.set(conn, APP, i, enabled=True)
        conn.execute("DELETE FROM setting WHERE key=?", (f"schedule.{i}.last",))                 # as if the hold had not been put: the job is due now


def test_a_job_that_is_off_is_never_started_by_the_tick(conn, runs):
    tick()
    tick()
    assert runs == []


def test_a_job_that_is_on_and_due_starts_once_marked_before_it_runs(conn, runs, monkeypatch):
    monkeypatch.setattr('cc.growth.market_parked', lambda conn, app: None)  # R94 parking is tested in test_growth
    on(conn, "market.run", "search.run", "search.propose", "judge.exam")
    tick()
    assert runs == [("market.run", "2026-W49"), ("judge.exam", "2026-12"), ("search.run", "2026-W49"), ("search.propose", "2026-W49")]   # the marker was written before each call
    tick()
    assert len(runs) == 4                                                                         # once per period
    assert db.get_setting(conn, "schedule.market.run.ran") == db.iso(NOW)


def test_a_failing_job_does_not_stop_the_next_and_is_logged_plainly(conn, runs, monkeypatch):
    monkeypatch.setattr('cc.growth.market_parked', lambda conn, app: None)
    from cc import llm
    on(conn, "market.run", "search.run", "search.propose")
    monkeypatch.setattr(market, "run", lambda app: (_ for _ in ()).throw(RuntimeError("sweep broke")))
    monkeypatch.setattr(search, "run", lambda app: (_ for _ in ()).throw(llm.CapExceeded()))
    tick()
    assert [r[0] for r in runs] == ["search.propose"]
    log = tick_log()
    assert "[market.run demo] RuntimeError: sweep broke" in log and "[search.run demo] the monthly model budget is used up" in log


def test_a_week_with_no_gap_is_a_normal_result_not_an_error(conn, runs, monkeypatch):
    on(conn, "search.propose")
    monkeypatch.setattr(search, "propose", lambda conn, app: (_ for _ in ()).throw(search.Declined("There is no gap to plan from: x")))
    tick()
    assert "search.propose" not in tick_log() and job(conn, "search.propose")["last_result"] == "No gap worth a card this week"
    on(conn, "search.propose")
    monkeypatch.setattr(search, "propose", lambda conn, app: {"cards": [], "held": [], "usd": 0.0})
    tick()
    assert job(conn, "search.propose")["last_result"] is None


def test_the_stop_switch_starts_nothing_and_the_dry_run_lists_each_job(conn, runs, capsys):
    on(conn, "market.run")
    db.set_setting(conn, "stop", "1")
    tick()
    assert runs == []
    db.set_setting(conn, "stop", "0")
    tick(dry_run=True)
    out = capsys.readouterr().out
    rows = {cells[0]: cells for line in out.splitlines() if line.startswith("  ") and "." in (cells := re.split(r"\s{2,}", line.strip()))[0]}
    assert rows["market.run"] == ["market.run", "weekly, Monday 05:00", "now", "$5.50"]               # on and due: the next tick would start it
    assert rows["judge.exam"][:3] == ["judge.exam", "off", "off"] and rows["search.run"][1:3] == ["off", "off"]
    assert rows["brain.morning"][1:3] == ["daily at 06:00", "now"] and rows["collect.revenuecat"] == ["collect.revenuecat", "every 6 hours", "Thu Dec 03 14:00", "no model"]
    assert runs == [] and db.get_setting(conn, "schedule.market.run.ran") is None


def test_the_tick_starts_only_the_weekly_pieces_that_are_due(conn, calls, monkeypatch):
    seen = []
    monkeypatch.setattr(cli, "_weekly_work", lambda c, app, ids=None: seen.append(list(ids)))
    schedule.set(conn, APP, "scout.weekly", enabled=False)
    schedule.set(conn, APP, "reels.score_tags", every={"kind": "weekly", "day": "fri", "hour": 7})
    tick()
    assert seen == [["ads.stage_winners", "retro.weekly"]]
    assert db.get_setting(conn, "weekly.last_week") == "2026-W49"


def test_the_morning_round_and_the_verdicts_can_have_their_own_times(conn, calls):
    schedule.set(conn, APP, "brain.judge", enabled=False)
    tick()
    assert [c[0] for c in calls if c[0] in ("morning", "judge")] == ["morning"]


def test_the_weekly_pieces_run_for_real_when_due(conn, calls, monkeypatch):
    from cc import ads, reels
    seen = []
    monkeypatch.setattr(cli, "_weekly_work", WEEKLY_WORK)
    monkeypatch.setattr(reels, "score_tags", lambda c, app: seen.append("score_tags") or {})
    monkeypatch.setattr(ads, "stage_winners", lambda c, app: seen.append("stage_winners") or [])
    monkeypatch.setattr(cli, "_start_system_mission", lambda c, app, template, title, why: seen.append(template))
    cli._weekly_work(conn, APP, ["scout.weekly", "reels.score_tags"])
    assert seen == ["score_tags", "scout.weekly"]


# ---- the command ------------------------------------------------------------------------------------------------------

def test_the_schedule_command_lists_sets_and_refuses(conn, capsys):
    assert cli.main(["schedule", "list"]) == 0
    out = capsys.readouterr().out
    assert out.splitlines()[0].split() == ["job", "runs", "next", "start", "a", "run", "costs"] and "brain.morning" in out and "market.run" in out and "off" in out
    assert cli.main(["schedule", "set", "market.run", "--on", "--every", "daily:9"]) == 0
    assert capsys.readouterr().out == "market.run: daily at 09:00\n"
    assert cli.main(["schedule", "set", "market.run", "--off"]) == 0 and capsys.readouterr().out == "market.run: off\n"
    assert cli.main(["schedule", "set", "market.run", "--reset"]) == 0 and capsys.readouterr().out == "market.run: off\n"   # the default is off
    for argv, words in ((["schedule", "set"], "needs the job's id"), (["schedule", "set", "market.run"], "Nothing was changed"), (["schedule", "set", "market.run", "--every", "daily:25"], "0 to 23"),
                        (["schedule", "set", "market.run", "--every", "soon"], "looks like"), (["schedule", "set", "nope", "--on"], "no such schedule")):
        with pytest.raises(SystemExit, match=words):
            cli.main(argv)
    with pytest.raises(SystemExit):
        cli.main(["schedule", "set", "market.run", "--on", "--off"])
