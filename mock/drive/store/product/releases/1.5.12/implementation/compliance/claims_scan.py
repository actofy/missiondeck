#!/usr/bin/env python3
"""Mock claims scanner for the committed mock drive. Writes an empty hit list."""
import json
import sys
from pathlib import Path

out_dir = Path(".")
args = sys.argv[1:]
if "--out" in args:
    out_dir = Path(args[args.index("--out") + 1])
out_dir.mkdir(parents=True, exist_ok=True)
report = out_dir / "claims.json"
report.write_text(json.dumps({"hits": []}))
print(f"-> {report}")
