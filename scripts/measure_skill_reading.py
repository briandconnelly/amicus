"""Measure what a route of the collaborating-with-amicus skill makes a host read (#819).

``SKILL.md`` → Binding rules → Required reading names, for each kind of call, the reference
whose ``Rules`` block must have been read and the moment by which. This script turns that
into bytes for a set of named routes, at two moments:

- ``before the call``: what must be read before the route's first paid call (for the
  discovery-only route, before its free lookup);
- ``through the result``: that, plus what must be read before the result is interpreted,
  acted on or reported.

Each is counted three ways, because a ``Rules`` block is a section of a file:

- ``files``: ``SKILL.md`` plus every named reference, whole. This is what a host that opens
  a reference to read its block actually loads, and it is the convention of the plain-consult
  ceiling in ``tests/test_skill_contract.py`` and of ADR 0048's 46.4 KB.
- ``blocks``: ``SKILL.md`` whole plus only the ``## Rules`` block of each named reference.
  No host loads exactly this; it is the lower bound, and the gap to ``files`` is an upper
  bound on what a separately retrievable block could save, not the saving itself: a rule can
  bind a host to text outside its block, as reviewing-a-returned-diff.md's do to the four
  checks and the response contract below it.
- ``ranged`` (#820): ``SKILL.md`` whole plus each named reference up to the line ``SKILL.md``
  → Semantics → Where a reference's rules end gives for it, or whole where that says ``all``.
  This is what a host that can read a line range loads when it stops where the skill says it
  may. A host that cannot reads ``files``.

A reference is counted once per route however many rules send a host to it. The routes are a
reading of Required reading for one concrete situation each, stated in ``ROUTES``; they are
not derived from the skill's text, so a change to Required reading means revisiting them.
``tests/test_measure_skill_reading.py`` holds them to the skill: every reference must be on a
route or in ``OFF_ROUTE``, and the plain consult must agree with the skill contract's own
measure.

Usage::

    uv run python scripts/measure_skill_reading.py            # a Markdown table
    uv run python scripts/measure_skill_reading.py --json     # the same figures as JSON

It reads only this repository's ``skills/collaborating-with-amicus/`` files. It sends
nothing and calls no model.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent.parent / "skills" / "collaborating-with-amicus"

ACTIVE = "active-workflows.md"
RESULTS = "reading-results.md"
OPTIONS = "options-and-errors.md"
ASYNC = "sync-vs-async.md"
CHOOSING = "choosing-a-backend.md"
PI = "pi-routes-and-models.md"
RETURNED_DIFF = "reviewing-a-returned-diff.md"


@dataclass(frozen=True)
class Route:
    """One concrete situation, and the references Required reading names for it."""

    name: str
    situation: str
    before_call: tuple[str, ...]
    before_result: tuple[str, ...] = ()


# The five routes #819 names come first; the rest are the conditions that add a reference
# to one of them. Every route assumes a call that succeeds: a failure, a host denial or a
# malformed response adds options-and-errors.md to whichever route met it.
ROUTES: tuple[Route, ...] = (
    Route(
        "discovery only",
        "a free lookup (amicus_backends, amicus_models, amicus_capabilities) and no paid call",
        (),
    ),
    Route(
        "plain consult",
        "sync, unkeyed, one named ready harness, evidence supplied inline",
        (ACTIVE,),
        (RESULTS,),
    ),
    Route(
        "_async consult",
        "the plain consult through amicus_consult_async and the job tools",
        (ACTIVE, ASYNC),
        (RESULTS,),
    ),
    Route(
        "review",
        "sync, unkeyed amicus_review_changes on one named ready harness",
        (ACTIVE,),
        (RESULTS,),
    ),
    # A delegate's backend always reads its worktree itself, which is one of the conditions
    # that send a host to choosing-a-backend.md, so no delegate route is without it.
    Route(
        "delegate",
        "amicus_delegate_async on codex; its result is taken with amicus_job_export_diff",
        (ACTIVE, ASYNC, CHOOSING),
        (RETURNED_DIFF, RESULTS),
    ),
    Route(
        "consult, backend reads files",
        "the plain consult where the backend must read the repository itself, sets "
        "backend_options, or more than one route is left to choose among",
        (ACTIVE, CHOOSING),
        (RESULTS,),
    ),
    Route(
        "keyed sync consult",
        "the plain consult passing an idempotency_key",
        (ACTIVE, OPTIONS, ASYNC),
        (RESULTS,),
    ),
    Route(
        "pi consult",
        "the plain consult on pi with a model the host weighs and proposes",
        (ACTIVE, CHOOSING, PI),
        (RESULTS,),
    ),
    Route(
        "pi delegate",
        "amicus_delegate_async on pi with a model the host weighs and proposes",
        (ACTIVE, ASYNC, CHOOSING, PI),
        (RETURNED_DIFF, RESULTS),
    ),
)

# References no route above reads: each is read only once its own workflow or fallback is
# selected, on top of the route that workflow's calls take.
OFF_ROUTE: frozenset[str] = frozenset(
    {
        "blind-comparison.md",
        "independent-attempt.md",
        "review-revise.md",
        "server-down-fallback.md",
    }
)


# The sha256 of SKILL.md's Required reading section as it stood when ROUTES was last read
# against it. ROUTES is a hand reading, so nothing else notices that section changing: the
# test that compares this fails on any edit to it. Re-read every route against the new
# wording, then set this to the value the failure prints.
REQUIRED_READING_SHA256 = "1c6e4c6aabbde4069238fb6702224c5749fad73ef4ac940252ea3e1e553ce8bc"


def required_reading(skill_dir: Path = SKILL_DIR) -> str:
    """SKILL.md's Required reading section, heading excluded."""
    skill = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
    return skill.partition("\n### Required reading\n")[2].split("\n### ", 1)[0]


def rules_block(text: str) -> str:
    """A reference's ``## Rules`` block, cut as ``tests/test_skill_contract.py`` cuts it."""
    return text.partition("\n## Rules\n")[2].split("\n## ", 1)[0]


READ_THROUGH_HEADING = "\n### Where a reference's rules end\n"


def read_through(skill_dir: Path = SKILL_DIR) -> dict[str, int | None]:
    """The line each reference may be read through, by file name, as SKILL.md states it;
    None where it says ``all``. Empty when SKILL.md has no such section."""
    skill = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
    section = skill.partition(READ_THROUGH_HEADING)[2].split("\n### ", 1)[0]
    listed = section.partition("whole file:")[2]
    return {
        f"{name}.md": None if value == "all" else int(value)
        for name, value in re.findall(r"([a-z][a-z-]*) (all|\d+)[,.]", listed)
    }


def leading_lines(text: str, count: int | None) -> str:
    """The first ``count`` lines of ``text``, newlines included; all of it for None."""
    return text if count is None else "".join(text.splitlines(keepends=True)[:count])


def _size(text: str) -> int:
    return len(text.encode("utf-8"))


def measure(skill_dir: Path = SKILL_DIR) -> list[dict[str, object]]:
    """One row per route: the files read and the six byte counts."""
    body = _size((skill_dir / "SKILL.md").read_text(encoding="utf-8"))
    texts = {
        path.name: path.read_text(encoding="utf-8")
        for path in sorted((skill_dir / "references").glob("*.md"))
    }
    whole = {name: _size(text) for name, text in texts.items()}
    block = {name: _size(rules_block(text)) for name, text in texts.items()}
    stated = read_through(skill_dir)
    ranged = {name: _size(leading_lines(text, stated.get(name))) for name, text in texts.items()}
    rows: list[dict[str, object]] = []
    for route in ROUTES:
        before = list(dict.fromkeys(route.before_call))
        through = list(dict.fromkeys(route.before_call + route.before_result))
        rows.append(
            {
                "route": route.name,
                "situation": route.situation,
                "before_call_references": before,
                "through_result_references": through,
                "before_call_files": body + sum(whole[name] for name in before),
                "before_call_ranged": body + sum(ranged[name] for name in before),
                "before_call_blocks": body + sum(block[name] for name in before),
                "through_result_files": body + sum(whole[name] for name in through),
                "through_result_ranged": body + sum(ranged[name] for name in through),
                "through_result_blocks": body + sum(block[name] for name in through),
            }
        )
    return rows


def _kb(size: object) -> str:
    assert isinstance(size, int)
    return f"{size:,} ({size / 1000:.1f} KB)"


def render_markdown(rows: list[dict[str, object]]) -> str:
    lines = [
        "| Route | Before the call: files | Before the call: ranged | Before the call: blocks "
        "| Through the result: files | Through the result: ranged "
        "| Through the result: blocks |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    lines.extend(
        f"| {row['route']} | {_kb(row['before_call_files'])} | {_kb(row['before_call_ranged'])} "
        f"| {_kb(row['before_call_blocks'])} | {_kb(row['through_result_files'])} "
        f"| {_kb(row['through_result_ranged'])} | {_kb(row['through_result_blocks'])} |"
        for row in rows
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--json", action="store_true", help="print the figures as JSON")
    args = parser.parse_args(argv)
    rows = measure()
    print(json.dumps(rows, indent=2) if args.json else render_markdown(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
