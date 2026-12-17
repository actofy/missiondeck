"""The two-at-a-time judge and its exam (reel engine v2, step B). A judge compares two opening lines and says which would stop more people
scrolling. It is examined before it is used: the scouted market gives pairs where one video was a clear outlier and the other an ordinary
reel, and a judge is switched on only when it picks the real outlier clearly more often than chance. `market.write_openings` ranks lines
with it only when the configured judge's stored exam passed.

A local model (`local:<name>`) is called directly on config.yaml `local.url`, even while `local.enabled` is false: the exam is the model
trial the plan requires before a role may use a local model. Local calls cost nothing and write no spend row. A role name such as `parse`
goes through `cc/llm.py`, billed and capped as usual."""
import json
import random
import re
import time
from collections import Counter
from contextlib import contextmanager

import httpx

from cc import config, db, llm

PROMPT = "projects/demo/command-center/judge-pair.md"
MAX_USES = 3             # no item appears in more than this many pairs
ASK_TOKENS = 400         # room for "A" or "B" and one line of reason from a billed model
LOCAL_TOKENS = 1000      # a local model's limit covers its thinking as well as its answer (gemma4 used about 220 in a trial)
MIN_CONSISTENT = 0.7     # a judge that changes its pick with the order in more than 3 pairs of 10 is not trusted, whatever it gets right
EXAM_KEY = "judge.exam."
EMOJI = re.compile("[\U0001F000-\U0001FAFF☀-➿⬀-⯿️‍]")
HASHTAG = re.compile(r"#\w+")


def _market():
    from cc import market  # market imports this module to rank lines, so it is read late
    return market


def clean(title: str) -> str:
    """A title as the judge sees it: no hashtags, no emoji, one space between words."""
    return " ".join(EMOJI.sub("", HASHTAG.sub("", title)).split()).strip(" |-:")


def _text(r) -> str:
    d = json.loads(r["dna"]) if r["dna"] else {}
    return (d.get("opening") or "").strip() or clean(r["title"] or "")


def pairs(conn, app: str, n: int, seed: int = 0) -> list[dict]:
    """Up to n pairs of openings from the same search phrase: a clear winner (outlier at `win_x` or more) against an ordinary reel (at `lose_x` or
    less), English titles only, no item in more than 3 pairs; the same seed gives the same pairs. The text shown is the decoded opening when
    there is one, else the cleaned title.

    What the exam can show: whether a judge can tell a reel that beat its own account's usual views by a wide margin from one that did not,
    from the words alone. What it cannot show: outlier is relative to the account's usual views, so a small channel's hit and a large
    channel's hit count the same; the judge sees text only, not the picture, voice or pacing that also made a reel win; and an ordinary reel
    may be ordinary for reasons the words do not show. A pass is evidence the judge is better than chance on this, not that it knows the best line."""
    jc = _market().mcfg(app)["judge"]
    rng = random.Random(seed)
    by: dict[str, dict[str, list]] = {}
    for r in conn.execute("SELECT id, title, dna, query, outlier FROM market_item WHERE app=? AND outlier IS NOT NULL AND query IS NOT NULL ORDER BY id", (app,)):
        text = _text(r)
        if not text or not _market()._latin(text):
            continue
        side = "win" if r["outlier"] >= jc["win_x"] else "lose" if r["outlier"] <= jc["lose_x"] else None
        if side:
            by.setdefault(r["query"], {"win": [], "lose": []})[side].append({"id": r["id"], "text": text, "outlier": r["outlier"]})
    queues = {}
    for q in sorted(by):
        rng.shuffle(by[q]["win"])
        rng.shuffle(by[q]["lose"])
        queues[q] = {"win": by[q]["win"], "lose": by[q]["lose"], "w": 0, "l": 0}
    used, seen, out = Counter(), set(), []
    progress = True
    while len(out) < n and progress:
        progress = False
        for q in sorted(queues):
            if len(out) >= n:
                break
            Q = queues[q]
            ws = [x for x in Q["win"] if used[x["id"]] < MAX_USES]
            ls = [x for x in Q["lose"] if used[x["id"]] < MAX_USES]
            if not ws or not ls:
                continue
            w = ws[Q["w"] % len(ws)]
            Q["w"] += 1
            pick = next((l for l in (ls[(Q["l"] + k) % len(ls)] for k in range(len(ls))) if (w["id"], l["id"]) not in seen), None)
            if pick is None:
                continue
            Q["l"] += 1
            seen.add((w["id"], pick["id"]))
            used[w["id"]] += 1
            used[pick["id"]] += 1
            out.append({"query": q, "winner": w, "loser": pick})
            progress = True
    return out


def parse(text: str | None) -> tuple[str | None, str | None]:
    """(pick, reason) from a judge's reply, tolerant of 'A', 'Answer: B - ...', '**A**', '(B)' and JSON. (None, None) when unreadable."""
    t = (text or "").strip().lstrip("*#>\"' ")
    if not t:
        return None, None
    try:
        j = json.loads(t)
        if isinstance(j, dict) and str(j.get("pick") or j.get("answer") or "").strip().upper() in ("A", "B"):
            return str(j.get("pick") or j.get("answer")).strip().upper(), str(j.get("reason") or "")[:200] or None
    except ValueError:
        pass
    m = re.match(r"(?:(answer|pick|winner|choice)\s*[:\-]?\s*)?[\"'(*]*([AB])(?=$|\s*[-:.,)*\u2014\u2013\n])[)*\"']*\s*[-:.,\u2014\u2013]*\s*(.*)$", t, re.S | re.I)
    if m and (m.group(1) or m.group(2).isupper()):  # a bare lower-case "a" is more likely the word than the answer
        return m.group(2).upper(), " ".join(m.group(3).split())[:200] or None
    letters = set(re.findall(r"\b(?:option|line|opening)\s+([AB])\b", t, re.I))
    return (letters.pop().upper(), None) if len(letters) == 1 else (None, None)


@contextmanager
def _local_http(http):
    if http is not None:
        yield http
        return
    with httpx.Client(timeout=(config.cfg().get("local") or {}).get("timeout_s", 120)) as c:
        yield c


def ask(model: str, a: str, b: str, http=None, client=None, conn=None, *, app=None) -> dict:
    """Which of two openings will stop more people scrolling. Returns {"pick": "A"|"B"|None, "reason", "usd"}; pick is None when the reply
    is unreadable. Temperature 0 and a short answer. Raises RuntimeError when a local endpoint cannot be reached."""
    user = json.dumps({"A": a, "B": b})
    if model.startswith("local:"):
        lc = config.cfg().get("local") or {}
        system, _ = llm.prompt_text(PROMPT)
        # A local model that thinks before it answers spends its tokens on the thinking first: with a small limit the answer comes back empty.
        body = {"model": model.removeprefix("local:"), "temperature": 0, "max_tokens": LOCAL_TOKENS,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}  # the request shape of llm._local
        try:
            with _local_http(http) as c:
                r = c.post(lc["url"].rstrip("/") + "/chat/completions", json=body)
                r.raise_for_status()
                text = r.json()["choices"][0]["message"]["content"]
        except (httpx.HTTPError, KeyError, ValueError, IndexError) as e:
            raise RuntimeError(config.redact(f"local call failed: {type(e).__name__}: {e}")) from None
        usd = 0.0
    else:
        try:
            res = llm.call(model, user_content=user, prompt_name=PROMPT, max_tokens=ASK_TOKENS, label="judge pair", client=client, conn=conn, app=app)
        except (llm.Truncated, llm.Refused):  # an answer that ran on or was refused is unreadable, not a reason to end an exam
            return {"pick": None, "reason": "", "usd": 0.0}
        text, usd = res.text, res.cost_usd
    pick, reason = parse(text)
    return {"pick": pick, "reason": reason, "usd": usd}


def _worst(model: str, a: str, b: str, conn) -> float:
    """What one asking could cost at most (0 for a local model); checks the stop switch and the monthly cap like any call."""
    return 0.0 if model.startswith("local:") else llm.call(model, user_content=json.dumps({"A": a, "B": b}), prompt_name=PROMPT, max_tokens=ASK_TOKENS, dry_run=True, conn=conn).cost_usd


def _both(model: str, x: str, y: str, conn, http, client, app) -> tuple[str | None, float, int]:
    """Judge x against y in both orders. Returns (the line picked in both, or None when the orders disagree or one was unreadable; usd; unreadable answers)."""
    one, two = ask(model, x, y, http, client, conn, app=app), ask(model, y, x, http, client, conn, app=app)
    picks = [x if one["pick"] == "A" else y if one["pick"] == "B" else None, y if two["pick"] == "A" else x if two["pick"] == "B" else None]
    return (picks[0] if picks[0] is not None and picks[0] == picks[1] else None), one["usd"] + two["usd"], sum(p is None for p in picks)


def exam_result(conn, model: str) -> dict | None:
    return json.loads(db.get_setting(conn, EXAM_KEY + model) or "null")


def passed(conn, app: str) -> dict | None:
    """The stored exam of the configured judge when it passed, else None."""
    e = exam_result(conn, _market().mcfg(app)["judge"]["model"])
    return e if e and e["passed"] else None


def exam(conn, app: str, model: str | None = None, n: int = 150, max_usd: float = 0.5, http=None, client=None, seed: int = 0) -> dict:
    """Judge every pair in both orders. `consistent` is the share of pairs where both orders gave the same pick; `correct` is, among
    those, the share where the pick was the real winner (a coin flip scores 50%); `correct_all` counts the same wins over all pairs (a coin
    flip scores 25%). passed = correct at `pass_at` or more, consistent at `min_consistent` or more, and at least `min_pairs` pairs judged.
    Stops before a billed call that could pass `max_usd` or when the stop switch or the cap says so; what was judged still counts."""
    jc = _market().mcfg(app)["judge"]
    model = model or jc["model"]
    started, usd, unreadable, stopped = time.monotonic(), 0.0, 0, None
    judged = consistent = correct = shorter = 0
    for p in pairs(conn, app, n, seed):
        w, l = p["winner"]["text"], p["loser"]["text"]
        try:
            if usd + 2 * max(_worst(model, w, l, conn), _worst(model, l, w, conn)) > max_usd:
                stopped = f"The maximum of ${max_usd:.2f} would be passed by the next pair."
                break
            first, u1, bad1 = _both_orders(model, w, l, conn, http, client, app)
        except llm.Stopped:
            stopped = "The stop switch is on."
            break
        except llm.CapExceeded:
            stopped = "The monthly model budget is used up."
            break
        except RuntimeError as e:
            stopped = str(e)
            break
        usd += u1
        unreadable += bad1
        judged += 1
        consistent += first["consistent"]
        correct += first["correct"]
        shorter += 1 if len(w) < len(l) else 0.5 if len(w) == len(l) else 0
    frac = lambda x: round(x / judged, 4) if judged else 0.0  # noqa: E731
    steady = float(jc.get("min_consistent", MIN_CONSISTENT))
    result = {"at": db.iso(), "model": model, "pairs": judged, "consistent": frac(consistent), "correct": round(correct / consistent, 4) if consistent else 0.0,
              "correct_all": frac(correct), "baseline_shorter": frac(shorter), "unreadable": unreadable,
              "seconds": round(time.monotonic() - started, 1), "usd": round(usd, 4), "pass_at": jc["pass_at"], "min_consistent": steady, "min_pairs": jc["min_pairs"], "stopped": stopped}
    result["passed"] = bool(result["correct"] >= jc["pass_at"] and result["consistent"] >= steady and judged >= jc["min_pairs"])
    db.set_setting(conn, EXAM_KEY + model, json.dumps(result))
    _market().event(conn, app, "Judge examined", f"{model} gave the same answer both ways round in {round(result['consistent'] * 100)}% of {judged} pairs and picked the real outlier in "
                 f"{round(result['correct'] * 100)}% of those (needs {round(jc['pass_at'] * 100)}%), so it "
                 + ("is switched on" if result["passed"] else "stays off") + (f"; only {judged} pairs, {jc['min_pairs']} needed" if judged < jc["min_pairs"] else "") + (f". {stopped}" if stopped else ""))
    return result


def _both_orders(model: str, w: str, l: str, conn, http, client, app) -> tuple[dict, float, int]:
    """One exam pair, winner first then loser first: what each order picked, whether the two agree, whether both found the real winner."""
    one, two = ask(model, w, l, http, client, conn, app=app), ask(model, l, w, http, client, conn, app=app)
    won1 = None if one["pick"] is None else one["pick"] == "A"   # the order's pick was the real winner
    won2 = None if two["pick"] is None else two["pick"] == "B"
    both = won1 is not None and won2 is not None
    return {"consistent": both and won1 == won2, "correct": won1 is True and won2 is True}, one["usd"] + two["usd"], (one["pick"] is None) + (two["pick"] is None)


def rank(lines: list[str], model: str, conn=None, http=None, client=None, *, app=None) -> tuple[list[str], float]:
    """A knockout over opening lines, best first. Each pair is judged in both orders; when the two orders disagree (or one is unreadable) the
    earlier line stays. The champion comes first, then the lines by the round they went out in, ties in the order given. Returns (lines, usd)."""
    alive, out_round, usd, rnd = list(range(len(lines))), {}, 0.0, 0
    while len(alive) > 1:
        rnd += 1
        nxt = []
        for k in range(0, len(alive) - 1, 2):
            i, j = alive[k], alive[k + 1]
            pick, u, _ = _both(model, lines[i], lines[j], conn, http, client, app)
            usd += u
            win, lose = (j, i) if pick == lines[j] and pick != lines[i] else (i, j)
            out_round[lose] = rnd
            nxt.append(win)
        if len(alive) % 2:
            nxt.append(alive[-1])
        alive = nxt
    rank_key = {i: (1, 0) for i in alive}
    rank_key.update({i: (0, r) for i, r in out_round.items()})
    return [lines[i] for i in sorted(range(len(lines)), key=lambda i: (-rank_key[i][0], -rank_key[i][1], i))], usd


def status(conn, app: str) -> dict:
    """The configured judge, whether it is on, and its stored exam."""
    jc = _market().mcfg(app)["judge"]
    e = exam_result(conn, jc["model"])
    return {"model": jc["model"], "state": "on" if e and e["passed"] else "off", "exam": e}
