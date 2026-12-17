"""Import check for a release folder (ops/deploy.sh step 1): `python ops/import_check.py <release folder>`.
The code must come from that folder (not the working tree), the entry points must import, and every optional module in cc.registry must load."""
import sys
from pathlib import Path

root = str(Path(sys.argv[1]).resolve())
import cc  # noqa: E402
import cc.cli, cc.registry, cc.web, cc.worker  # noqa: E402,F401,E401

where = str(Path(cc.__file__).resolve())
if not where.startswith(root):
    sys.exit(f"import check failed: cc comes from {where}, not {root}")
bad = cc.registry.load()
if bad:
    sys.exit("import check failed: " + "; ".join(bad.values()))
print("import check ok: entry points and all optional modules load from", root)
