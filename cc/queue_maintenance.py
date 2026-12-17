"""Apply a reviewed, per-revision Queue intake manifest. Preview (the default) performs no writes.

Run from the project root with python -m cc.queue_maintenance MANIFEST [--apply].
Back up the database before applying. Only descriptions of unsigned waiting cards may be edited.
Approved plans receive a separately stored display annotation and can never be re-signed here.
"""
import argparse
import json
import sqlite3
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from cc import card_brief, config, db, missions


class Correction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    app: str
    id: str
    signature: str
    mode: Literal["waiting", "display"]
    intake: card_brief.Intake
    # Only unsigned cards can receive these text edits. Budget, steps, checks and permissions are never editable here.
    text: dict[Literal["result", "why", "question"], str] = Field(default_factory=dict)
    after_signature: str | None = None


def normalize(conn, entries, apply=False):
    counts = {"waiting": 0, "display": 0, "unchanged": 0}
    for edit in entries:
        m = conn.execute("SELECT * FROM mission WHERE id=? AND app=?", (edit.id, edit.app)).fetchone()
        if not m:
            raise ValueError(f"{edit.id}: missing from workspace")
        c = json.loads(m["card"])
        sig = missions.card_sig(c)
        intake = edit.intake.model_dump()
        if m["card_sig"] != sig or not edit.intake.title or not edit.intake.description or not edit.intake.request.strip():
            raise ValueError(f"{edit.id}: invalid signature or incomplete brief")
        if edit.mode == "display":
            if sig != edit.signature or sig != m["approved_sig"] or edit.text:
                raise ValueError(f"{edit.id}: approved revision does not match")
            existing = conn.execute("SELECT app,card_sig,intake FROM mission_display WHERE mission_id=?", (edit.id,)).fetchone()
            if existing:
                if existing["app"] != edit.app or existing["card_sig"] != sig or json.loads(existing["intake"]) != intake:
                    raise ValueError(f"{edit.id}: an existing display correction differs")
                counts["unchanged"] += 1
                continue
            if apply:
                conn.execute("INSERT INTO mission_display(mission_id,app,card_sig,intake) VALUES(?,?,?,?)",
                             (edit.id, edit.app, sig, missions.canonical(intake)))
        else:
            corrected = {**c, **edit.text, "intake": intake}
            new_sig = missions.card_sig(corrected)
            if new_sig != edit.after_signature:
                raise ValueError(f"{edit.id}: corrected signature does not match the reviewed revision")
            if sig == new_sig and m["title"] == edit.intake.title:
                counts["unchanged"] += 1
                continue
            if (m["status"] != "waiting" or m["approved_sig"] or m["approved_at"] or sig != edit.signature
                    or conn.execute("SELECT 1 FROM decision_route WHERE source_id=? OR task_id=?", (edit.id, edit.id)).fetchone()):
                raise ValueError(f"{edit.id}: waiting revision does not match or already has an approval")
            missions.Card.model_validate(corrected)
            if apply:
                conn.execute("UPDATE mission SET title=?,card=?,card_sig=?,updated_at=? WHERE id=? AND app=?",
                             (edit.intake.title, missions.canonical(corrected), new_sig, db.iso(), edit.id, edit.app))
        counts[edit.mode] += 1
    return counts


def apply_manifest(conn, entries):
    with db.tx(conn):
        return normalize(conn, entries, apply=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--database", type=Path, default=config.db_path())
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    entries = [Correction.model_validate(e) for e in json.loads(args.manifest.read_text())]
    conn = sqlite3.connect(f"{args.database.resolve().as_uri()}?mode={'rw' if args.apply else 'ro'}", uri=True, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        counts = apply_manifest(conn, entries) if args.apply else normalize(conn, entries)
        print(json.dumps({"applied":args.apply, **counts}))
    finally:
        conn.close()


if __name__ == "__main__":
    main()
