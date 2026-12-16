#!/usr/bin/env python
"""Render .github/copilot-instructions.md from REVIEW.md.

REVIEW.md is the one source of review guidance for every reviewer, human or agent.
Claude code review reads it directly; GitHub Copilot code review reads only
.github/copilot-instructions.md, so that file is a generated copy behind a header naming
its source. `--write` rewrites the copy, `--check` exits 1 when the committed copy differs,
and tests/test_copilot_instructions.py runs the check in the gate so the two cannot drift.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "REVIEW.md"
COPY = ROOT / ".github" / "copilot-instructions.md"

HEADER = (
    "<!-- Generated from REVIEW.md by scripts/render_copilot_instructions.py; do not edit.\n"
    "     Edit REVIEW.md, then run\n"
    "     `uv run python scripts/render_copilot_instructions.py --write`. -->\n"
    "\n"
)


def render() -> str:
    return HEADER + SOURCE.read_text(encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="exit 1 if the copy is stale")
    mode.add_argument("--write", action="store_true", help="rewrite the Copilot copy")
    args = parser.parse_args(argv)
    rendered = render()
    if args.write:
        COPY.write_text(rendered, encoding="utf-8")
        print(f"wrote {COPY}")
        return 0
    current = COPY.read_text(encoding="utf-8") if COPY.exists() else ""
    if current == rendered:
        return 0
    print(f"{COPY} is stale; run with --write", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
