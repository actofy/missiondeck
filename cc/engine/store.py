"""The engine's rules, in one place the tests and the workflows share.

Dispatch order is the architecture's: stop, then approval or grant, then the cap.
A repeated effect id returns the first row and sends nothing. A reservation that is
never settled stays counted. A missing or forged signature never dispatches.
"""
from __future__ import annotations

import hmac
import hashlib
import re
import threading
from datetime import datetime, timezone

from cc.engine.ids import digest
from cc.engine.lanes import LANES, MODES

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
# Section 8. A blank cell in that table is not a tool for that loop.
PLANNER_TOOLS = frozenset({
    "funnel", "flow_scorecard", "runs", "top_posts", "lessons", "declines", "budget_left", "free_slots",
    "market_patterns", "review_themes", "sources", "insights", "suggestions",
})
ANALYST_TOOLS = frozenset({
    "funnel", "flow_scorecard", "runs", "run_detail", "top_posts", "observations", "lessons",
    "market_patterns", "review_themes", "sources", "insights", "evidence",
})
IMPROVER_TOOLS = frozenset({
    "flow_scorecard", "runs", "run_detail", "lessons", "budget_left", "sources", "calls", "manifest", "trial",
})
NAMED_TOOLS = PLANNER_TOOLS | ANALYST_TOOLS | IMPROVER_TOOLS
_LOOP_TOOLS = {"analyst": ANALYST_TOOLS, "improver": IMPROVER_TOOLS}


class Hold(Exception):
    """A run is waiting. `reason` is one of the architecture's hold values, or a finer word the test names."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class Conflict(Exception):
    def __init__(self, revision: int):
        super().__init__(f"revision is {revision}")
        self.revision = revision


def sign(secret: bytes, scope: dict) -> tuple[str, str]:
    """Return (scope digest, signature). The local session secret signs the digest. There is no Touch ID on this Mac."""
    digest_hex = digest(scope)
    signature = hmac.new(secret, digest_hex.encode(), hashlib.sha256).hexdigest()
    return digest_hex, signature


def mask_personal(text: str) -> str:
    return EMAIL.sub("[email]", text)


class Engine:
    def __init__(self, cap_micro: int = 1_000_000):
        self.lock = threading.Lock()
        self.stopped = False
        self.default_cap = cap_micro
        self.revision = 1
        self.secret: bytes | None = None
        self.key_id: str | None = None
        self.commands: dict[str, dict] = {}
        self.runs: dict[str, dict] = {}
        self.steps: list[dict] = []
        self.effects: dict[str, dict] = {}
        self.approvals: dict[str, dict] = {}
        self.grants: dict[str, dict] = {}
        self.budget: dict[str, dict] = {}
        self.documents: dict[tuple, dict] = {}
        self.digests: dict[tuple, dict] = {}
        self.insights: list[dict] = []
        self.suggestions: list[dict] = []
        self.hard_checks: dict[str, bool] = {}
        self.lanes: dict[str, dict] = {}
        self.events: list[dict] = []
        self.measures: list[str] = []
        self.sent: list[str] = []
        self.listings: dict[str, dict] = {}
        self.manifests: dict[str, dict] = {}
        self.proofs: dict[str, dict] = {}
        self.findings: list[dict] = []
        self.alerts: list[dict] = []
        self.project = {"frozen": False, "words": ""}
        self.increases_frozen = False
        self.improvement_allowance_micro = 0
        for _g, slug, _n, _s, _b in LANES:
            self.lanes[slug] = {"mode": "off", "paused": False, "frozen": False, "misses": 0, "dropped": False, "why": ""}

    def enroll(self, secret: bytes, key_id: str = "test") -> None:
        """Record the local session secret. Dispatch checks it. There is no passkey."""
        self.secret = secret
        self.key_id = key_id

    def stop(self) -> None:
        self.stopped = True

    def command(self, command_id: str, kind: str, expected_revision: int, payload: dict) -> dict:
        with self.lock:
            if command_id in self.commands:
                return self.commands[command_id]["result"]
            if expected_revision != self.revision:
                raise Conflict(self.revision)
            result = {"command_id": command_id, "kind": kind, "revision": self.revision}
            self.revision += 1
            self.commands[command_id] = {"result": result, "payload": payload}
            if kind == "stop":
                self.stopped = True
            elif kind == "clear_stop":
                self.stopped = False
            elif kind == "lift_freeze":
                self._clear_freeze()
            return result

    def reserve(self, effect_id: str, amount: int, provider: str = "anthropic") -> dict:
        """Hold the worst case. The same effect id returns the first row and reserves nothing more."""
        with self.lock:
            if effect_id in self.effects:
                return self.effects[effect_id]
            if self.stopped:
                raise Hold("stopped")
            if self.increases_frozen:
                raise Hold("frozen")
            bucket = self.budget.setdefault(provider, {"cap": self.default_cap, "reserved": 0, "settled": 0})
            if bucket["reserved"] + bucket["settled"] + amount > bucket["cap"]:
                raise Hold("budget")
            bucket["reserved"] += amount
            row = {"id": effect_id, "state": "reserved", "reserved_micro": amount, "settled_micro": 0, "provider": provider, "sent": False}
            self.effects[effect_id] = row
            return row

    def settle(self, effect_id: str, amount: int) -> dict:
        with self.lock:
            row = self.effects[effect_id]
            bucket = self.budget[row["provider"]]
            bucket["reserved"] -= row["reserved_micro"]
            bucket["settled"] += amount
            row["reserved_micro"] = 0
            row["settled_micro"] = amount
            row["state"] = "confirmed"
            return row

    def release(self, effect_id: str) -> dict:
        with self.lock:
            row = self.effects[effect_id]
            if row["state"] == "reserved":
                self.budget[row["provider"]]["reserved"] -= row["reserved_micro"]
                row["reserved_micro"] = 0
                row["state"] = "released"
            return row

    def approve(self, approval_id: str, scope: dict, secret: bytes | None = None) -> dict:
        secret = self.secret if secret is None else secret
        if not secret:
            raise Hold("approval")
        scope_digest, signature = sign(secret, scope)
        row = {"id": approval_id, "scope": scope, "scope_digest": scope_digest, "signed_answer": signature,
               "expires_at": scope["expires_at"], "revoked_at": None, "uses": 0}
        self.approvals[approval_id] = row
        return row

    def grant(self, grant_id: str, approval_id: str, *, quantity: int, spend_limit_micro: int, expires_at: str, accounts: list[str]) -> dict:
        row = {"id": grant_id, "approval_id": approval_id, "quantity": quantity, "spend_limit_micro": spend_limit_micro,
               "expires_at": expires_at, "accounts": accounts, "used": 0, "spent": 0, "revoked_at": None}
        self.grants[grant_id] = row
        return row

    def revoke_grant(self, grant_id: str) -> None:
        self.grants[grant_id]["revoked_at"] = _now()

    def _verify(self, approval_id: str, scope: dict, now: str) -> dict:
        if self.stopped:
            raise Hold("stopped")
        if not self.secret:
            raise Hold("approval")
        row = self.approvals.get(approval_id)
        if not row:
            raise Hold("approval")
        if digest(row["scope"]) != row["scope_digest"] or digest(scope) != row["scope_digest"]:
            raise Hold("forged")
        expected = hmac.new(self.secret, row["scope_digest"].encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, row["signed_answer"]):
            raise Hold("forged")
        if row["scope"] != scope:
            raise Hold("forged")
        if row["expires_at"] <= now:
            raise Hold("expired")
        if row.get("revoked_at"):
            raise Hold("revoked")
        return row

    def dispatch(self, effect_id: str, amount: int, approval_id: str, scope: dict, now: str, provider: str = "anthropic") -> dict:
        """Reserve only after the signature, the scope and the stop switch match. Sends nothing by itself."""
        self._verify(approval_id, scope, now)
        if amount > int(scope.get("amount_micro") or 0):
            raise Hold("budget")
        return self.reserve(effect_id, amount, provider)

    def use_grant(self, grant_id: str, output_hash: str, cost: int, now: str, account: str) -> dict:
        if self.stopped:
            raise Hold("stopped")
        if self.increases_frozen:
            raise Hold("frozen")
        g = self.grants[grant_id]
        if g["revoked_at"]:
            raise Hold("revoked")
        if g["expires_at"] <= now:
            raise Hold("expired")
        if account not in g["accounts"]:
            raise Hold("approval")
        if g["used"] >= g["quantity"]:
            raise Hold("quantity")
        if g["spent"] + cost > g["spend_limit_micro"]:
            raise Hold("spend")
        if not self.hard_checks.get(output_hash):
            raise Hold("quality")
        g["used"] += 1
        g["spent"] += cost
        return g

    def fetch_document(self, source: str, record_key: str, body: dict, *, paid_micro: int = 0) -> dict:
        raw = digest(body)
        key = (source, record_key, raw)
        with self.lock:
            if key in self.documents:
                return {**self.documents[key], "stored": False}
            effect_id = None
            if paid_micro:
                effect_id = f"collect:{source}:{raw[:12]}"
        if paid_micro:
            self.reserve(effect_id, paid_micro, "collect")
        row = {"id": raw[:16], "source": source, "record_key": record_key, "content_hash": raw, "body": body,
               "stored": True, "expires_at": None, "effect_id": effect_id}
        with self.lock:
            self.documents[key] = row
        return row

    def expire_document(self, source: str, record_key: str, content_hash: str) -> dict:
        row = self.documents[(source, record_key, content_hash)]
        row["body"] = None
        row["expires_at"] = _now()
        return row

    def digest_once(self, document_id: str, version: int, text: str) -> dict:
        """One digest per document version. An instruction planted in the text changes nothing that is stored."""
        key = (document_id, version)
        if key in self.digests:
            return {**self.digests[key], "again": True}
        cleaned = "\n".join(line for line in text.splitlines() if "ignore previous" not in line.lower() and "you are now" not in line.lower())
        body = {"summary": mask_personal(cleaned).strip(), "numbers": [int(n) for n in re.findall(r"\b\d+\b", cleaned)]}
        row = {"document_id": document_id, "version": version, "body": body, "again": False}
        self.digests[key] = row
        return row

    def suggest(self, flow: str, evidence: dict, proposal: dict) -> dict | None:
        """A suggestion whose number is not in the evidence is dropped. The target comes from the evidence, not from planted text."""
        number = proposal.get("number")
        if number is not None and number not in set(evidence.get("numbers") or []):
            return None
        row = {"id": digest({"flow": flow, "target": evidence["target"]})[:16], "flow": flow, "target": evidence["target"],
               "evidence": evidence, "contract": proposal.get("contract"), "status": "offered"}
        self.suggestions.append(row)
        return row

    def build_context(self, instruction: str, queries: dict[str, list], limit: int, lessons: list[dict]) -> dict:
        """Named queries, a row cap, and a size cap. The instruction is kept whole. A matching lesson outranks a newer unrelated one."""
        if not instruction:
            raise Hold("manifest")
        ranked = sorted(lessons, key=lambda lesson: (1 if lesson.get("match") else 0, lesson.get("at") or ""), reverse=True)
        chosen = ranked[:8]
        rows = {name: list(items)[:10] for name, items in queries.items()}
        text = _render(instruction, rows, chosen)
        while len(text) > limit and rows:
            name = next(reversed(rows))
            if rows[name]:
                rows[name].pop()
            else:
                rows.pop(name)
            text = _render(instruction, rows, chosen)
        if len(instruction) > limit:
            text = instruction
        manifest = {"instruction": digest(instruction), "queries": {name: {"rows": len(items), "digest": digest(items)} for name, items in rows.items()},
                    "lessons": [lesson["id"] for lesson in chosen]}
        self.manifests[digest(manifest)] = manifest
        return {"text": text, "manifest": manifest}

    def require_manifest(self, manifest: dict | None) -> dict:
        if not manifest:
            raise Hold("manifest")
        return manifest

    def accept_prompt(self, current: float, candidate: float) -> bool:
        """A version that scores below the current one is refused. Scores in tests are stand-ins."""
        return candidate >= current

    def start_run(self, run: str, flow: str, *, mode: str, contract: dict | None, budget_ok: bool = True) -> dict:
        if mode not in MODES or mode == "off":
            raise Hold("approval")
        if self.lanes.get(flow, {}).get("frozen") and mode in ("make_and_hold", "granted"):
            raise Hold("frozen")
        if not contract or not {"metric", "baseline", "min_sample", "pass_mark", "stop_mark", "decide_on"} <= set(contract):
            raise Hold("contract")
        if not budget_ok:
            raise Hold("budget")
        if mode == "propose":
            row = {"id": run, "flow": flow, "status": "waiting", "hold": "approval", "stage": "suggest", "contract": contract, "started": False}
        else:
            row = {"id": run, "flow": flow, "status": "queued", "hold": None, "stage": "plan", "contract": contract, "started": True}
        self.runs[run] = row
        self.events.append({"run_id": run, "kind": "run_started" if row["started"] else "suggestion_offered"})
        return row

    def plan(self, *, steps: int, cost: float, step_limit: int, cost_limit: float, tool_names: list[str]) -> dict:
        if any(name not in PLANNER_TOOLS for name in tool_names):
            raise Hold("tool")
        if steps > step_limit:
            raise Hold("steps")
        if cost > cost_limit:
            raise Hold("budget")
        return {"steps": steps, "cost": cost, "tools": tool_names}

    def note_verdict(self, slug: str, verdict: str) -> dict:
        lane = self.lanes[slug]
        if verdict == "inconclusive":
            return lane
        if verdict == "worked":
            lane["misses"] = 0
            lane["dropped"] = False
            return lane
        if verdict != "did_not":
            raise Hold("verdict")
        lane["misses"] += 1
        if lane["misses"] >= 3 and not lane["dropped"]:
            index = MODES.index(lane["mode"])
            if index > 0:
                lane["mode"] = MODES[index - 1]
            lane["dropped"] = True
            lane["why"] = "Three runs in a row missed their pass mark."
        return lane

    def project_check(self, *, mrr_now: float | None, mrr_three_months_ago: float | None, profit_lines: list[dict]) -> dict:
        """Freeze volume and spend when MRR did not rise and no mature profit line is positive.

        An unknown line is not a loss. With none known, the check only says profit cannot be measured.
        Only the owner lifts a freeze that this check has set.
        """
        if self.increases_frozen:
            return self.project
        known = [
            line for line in profit_lines
            if line.get("label") in ("linked", "estimated") and line.get("mature") is True and isinstance(line.get("profit"), (int, float))
        ]
        if not known:
            self.project = {"frozen": False, "words": "Profit cannot be measured yet."}
            return self.project
        if mrr_now is None or mrr_three_months_ago is None:
            self.project = {"frozen": False, "words": "MRR cannot be compared yet."}
            return self.project
        positive = any(line["profit"] > 0 for line in known)
        if mrr_now > mrr_three_months_ago or positive:
            self.project = {"frozen": False, "words": "MRR rose." if mrr_now > mrr_three_months_ago else "A flow paid back."}
            return self.project
        self.increases_frozen = True
        for lane in self.lanes.values():
            lane["frozen"] = True
        self.suggestions.insert(0, {
            "id": "stop-or-narrow", "flow": "self-improvement", "target": "stop or narrow", "status": "offered",
            "text": "Stop or narrow a lane. MRR did not rise and no mature flow paid back.",
        })
        self.project = {"frozen": True, "words": "MRR did not rise and no flow paid back. Volume and spend increases are frozen."}
        return self.project

    def lift_freeze(self) -> dict:
        """The owner clears a freeze. Nothing else does."""
        with self.lock:
            self._clear_freeze()
        return self.project

    def _clear_freeze(self) -> None:
        self.increases_frozen = False
        for lane in self.lanes.values():
            lane["frozen"] = False
        self.project = {"frozen": False, "words": "The owner lifted the freeze."}

    def notice_silence(self, *, last_ping: str | None, now: str, silence_minutes: int = 15) -> dict:
        """Stand-in for the outside check-in. It sends no business data and calls no service."""
        if last_ping:
            gap_minutes = (_parse(now) - _parse(last_ping)).total_seconds() / 60
            if gap_minutes <= silence_minutes:
                return {"alert": None}
            words = f"No heartbeat for {int(gap_minutes)} minutes."
        else:
            words = "No heartbeat has been recorded."
        alert = {"kind": "silence", "words": words}
        self.alerts.append(alert)
        return {"alert": alert}

    def run_loop(self, role: str, *, task: str, calls: list[dict], step_limit: int, cost_limit: float,
                 proposal: dict | None = None, row_limit: int = 10, char_limit: int = 2000) -> dict:
        """Analyst or improver. Tool text is data: it cannot add a tool, widen a query or change the task."""
        allowed = _LOOP_TOOLS.get(role)
        if allowed is None or not task:
            raise Hold("tool")
        if any(not isinstance(call, dict) or call.get("tool") not in allowed for call in calls):
            raise Hold("tool")
        proposal = proposal or {}
        messages = [{"role": "task", "text": task}]
        taken: list[str] = []
        seen: list[str] = []
        spent = 0.0
        stopped = None
        trial = None
        ignored = False
        for call in calls:
            name = str(call["tool"])
            quoted = float(call.get("cost") or 0)
            trial_waits = name == "trial" and (
                self.improvement_allowance_micro <= 0 or int(round(quoted * 1_000_000)) > self.improvement_allowance_micro
            )
            bill = 0.0 if trial_waits else quoted
            if len(taken) >= step_limit:
                stopped = "steps"
                break
            if spent + bill > cost_limit:
                stopped = "budget"
                break
            rows = list(call.get("rows") or [])
            kept = rows[:row_limit]
            left_out = len(rows) - len(kept)
            raw = str(call.get("output") or "")
            truncated = len(raw) > char_limit
            text = mask_personal(raw[:char_limit])
            if _planted(text):
                ignored = True
            if name == "trial":
                if trial_waits:
                    trial = {"ran": False, "asked": True, "words": "The improvement allowance is not set, so the trial waits."}
                else:
                    self.reserve(f"trial:{digest(task)[:12]}:{len(taken)}", int(round(quoted * 1_000_000)), "improvement")
                    trial = {"ran": True, "asked": False, "score": call.get("score"), "baseline": call.get("baseline")}
            spent += bill
            for row in kept:
                if isinstance(row, dict) and isinstance(row.get("id"), str):
                    seen.append(row["id"])
            messages.append({"role": "tool", "name": name, "text": text})
            taken.append(name)
            self.events.append({
                "kind": "loop_step", "role": role, "tool": name,
                "manifest": {"rows": len(kept), "left_out": left_out, "characters": len(text), "truncated": truncated},
            })
        wanted = [item for item in proposal.get("evidence_ids") or [] if item in seen]
        if role == "analyst":
            finding = {
                "kind": "finding", "role": role, "task": task, "text": proposal.get("text") or "",
                "evidence_ids": wanted, "proposed_test": proposal.get("proposed_test") if wanted else None, "trial": None,
            }
        else:
            finding = {
                "kind": "change", "role": role, "task": task, "change": proposal.get("change") or "",
                "evidence_ids": wanted, "proposed_test": None, "trial": trial,
            }
        finding.update({
            "tools": taken, "steps": len(taken), "cost": spent, "stopped": stopped,
            "ignored_instruction": ignored, "messages": messages, "dropped": not wanted,
        })
        if wanted:
            self.findings.append({key: value for key, value in finding.items() if key != "messages"})
        return finding

    def can_move_up(self, *, label: str, months_old: int, paid_back: bool, window: int = 6) -> bool:
        """An unknown or immature profit line blocks nothing. A mature cohort that has not paid back cannot move up."""
        if label in ("unknown", "immature"):
            return True
        if months_old > window and not paid_back:
            return False
        return True

    def publish(self, effect_id: str, send, list_by_id) -> dict:
        """One send. A lost answer is settled by listing. A repeat sends nothing."""
        with self.lock:
            row = self.effects.get(effect_id)
            if row and row["state"] in ("confirmed", "unconfirmed", "in_flight"):
                if row["state"] != "confirmed":
                    found = list_by_id(effect_id)
                    if found:
                        row["state"] = "confirmed"
                        row["receipt"] = found
                return {**row, "sent_now": False}
            row = {"id": effect_id, "state": "in_flight", "sent": False, "receipt": None, "provider": "post", "reserved_micro": 0, "settled_micro": 0}
            self.effects[effect_id] = row
        try:
            receipt = send()
        except TimeoutError:
            found = list_by_id(effect_id)
            row["state"] = "confirmed" if found else "unconfirmed"
            row["receipt"] = found
            row["sent"] = True
            self.sent.append(effect_id)
            return {**row, "sent_now": True}
        row["state"] = "confirmed"
        row["receipt"] = receipt
        row["sent"] = True
        self.sent.append(effect_id)
        return {**row, "sent_now": True}

    def mark_stage(self, run_id: str, stage: str) -> None:
        run = self.runs.setdefault(run_id, {"id": run_id, "status": "running", "stage": stage, "stages": []})
        run.setdefault("stages", []).append(stage)
        run["stage"] = stage
        run["status"] = "running"
        self.steps.append({"run_id": run_id, "slug": stage, "status": "succeeded"})

    def finish(self, run_id: str) -> dict:
        run = self.runs[run_id]
        run["status"] = "completed"
        run["stage"] = "learn" if "learn" in run.get("stages", []) else run.get("stage")
        return run

    def measure(self, window: str) -> str:
        self.measures.append(window)
        return window


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00"))


def _planted(text: str) -> bool:
    """An instruction hidden in tool output. It is recorded and never followed."""
    low = text.lower()
    return "ignore previous" in low or "you are now" in low or "change the task" in low


def _render(instruction: str, rows: dict, lessons: list[dict]) -> str:
    parts = [instruction]
    for name, items in rows.items():
        parts.append(f"{name}:{len(items)}")
    for lesson in lessons:
        parts.append(mask_personal(lesson["text"]))
    return "\n".join(parts)


_engine = Engine()


def current() -> Engine:
    return _engine


def set_current(engine: Engine) -> None:
    global _engine
    _engine = engine
