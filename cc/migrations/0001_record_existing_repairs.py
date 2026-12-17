"""The repairs `db.init_db` used to run at every start (`backfill_templates`, `_close_answered_questions`) have already run on every database that
exists. This records them as applied, and does not run them again."""
NAME = "record the old start-up repairs as applied"


def run(conn):
    return ["recorded as already applied: backfill_templates, close_answered_questions (nothing was run)"]
