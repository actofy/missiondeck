#!/usr/bin/env bash
# The everyday check, about 10 seconds: settings, workspaces, blocks and the block drafter. Stops at the first failure.
# The full suite (`.venv/bin/pytest -q`, about 7 minutes) runs before a commit or a deploy, not after every change.
set -euo pipefail
cd "$(dirname "$0")/.."
exec .venv/bin/pytest -q -x \
  tests/test_config.py \
  tests/test_workspaces.py \
  tests/test_blocks.py \
  tests/test_block_draft.py \
  "$@"
