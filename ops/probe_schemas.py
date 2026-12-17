"""Live check that the API accepts every structured-output schema in cc/. One tiny call each on the cheapest role.

    .venv/bin/python ops/probe_schemas.py [Name ...]
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cc import brain, llm, pages, reels, sources, system  # noqa: E402

SCHEMAS = [brain.Proposals, brain.Verdicts, brain.Lesson, reels.ReelBatch, pages.PageBrief, sources.Patterns, system.Retro, system.Scout]


def main(names: list[str]) -> int:
    bad = 0
    for model in SCHEMAS:
        if names and model.__name__ not in names:
            continue
        try:
            llm.call("parse", prompt_text="Return a minimal valid object for the schema.", user_content="{}", schema=model,
                     max_tokens=600, label="schema-probe")
            print(f"OK {model.__name__}")
        except Exception as e:
            bad += 1
            print(f"FAIL {model.__name__}: {type(e).__name__}: {str(e)[:300]}")
    return bad


if __name__ == "__main__":
    sys.exit(1 if main(sys.argv[1:]) else 0)
