"""scripts/measure_skill_reading.py (#819): the routes it measures stay tied to the skill.

The script's routes are a hand reading of SKILL.md's Required reading, so nothing derives
them from the text. These tests are what stops them drifting from it: a reference no route
accounts for, a route naming a reference Required reading does not, or a plain-consult
figure that disagrees with the skill contract's own measure each fail here. The script is
loaded by path, as tests/test_check_sentence_per_line.py loads its own."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parent.parent
_SCRIPT = _REPO_ROOT / "scripts" / "measure_skill_reading.py"
_SKILL = _REPO_ROOT / "skills" / "collaborating-with-amicus"


def _load_script():
    spec = importlib.util.spec_from_file_location("measure_skill_reading", _SCRIPT)
    module = importlib.util.module_from_spec(spec)
    # Registered before execution: a dataclass resolves its annotations through sys.modules.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


msr = _load_script()


# Each route's reading, written out a second time on purpose. A subset check alone passes
# when a route drops a reference another route still names, or moves one from before the
# call to before the result, and either changes a published figure (review of #819).
_EXPECTED: dict[str, tuple[set[str], set[str]]] = {
    "discovery only": (set(), set()),
    "plain consult": ({"active-workflows.md"}, {"reading-results.md"}),
    "_async consult": ({"active-workflows.md", "sync-vs-async.md"}, {"reading-results.md"}),
    "review": ({"active-workflows.md"}, {"reading-results.md"}),
    "delegate": (
        {"active-workflows.md", "sync-vs-async.md", "choosing-a-backend.md"},
        {"reviewing-a-returned-diff.md", "reading-results.md"},
    ),
    "consult, backend reads files": (
        {"active-workflows.md", "choosing-a-backend.md"},
        {"reading-results.md"},
    ),
    "keyed sync consult": (
        {"active-workflows.md", "options-and-errors.md", "sync-vs-async.md"},
        {"reading-results.md"},
    ),
    "pi consult": (
        {"active-workflows.md", "choosing-a-backend.md", "pi-routes-and-models.md"},
        {"reading-results.md"},
    ),
    "pi delegate": (
        {
            "active-workflows.md",
            "sync-vs-async.md",
            "choosing-a-backend.md",
            "pi-routes-and-models.md",
        },
        {"reviewing-a-returned-diff.md", "reading-results.md"},
    ),
}


def test_each_route_reads_exactly_what_is_expected_at_each_moment():
    assert [route.name for route in msr.ROUTES] == list(_EXPECTED)
    for route in msr.ROUTES:
        before_call, before_result = _EXPECTED[route.name]
        assert set(route.before_call) == before_call, route.name
        assert set(route.before_result) == before_result, route.name


@pytest.mark.parametrize("name", ["delegate", "pi delegate"])
def test_a_delegate_reads_choosing_a_backend_before_the_call(name):
    # Its backend reads the worktree itself, and Required reading names that condition.
    assert "needs the backend to read files itself" in " ".join(msr.required_reading().split())
    [route] = [r for r in msr.ROUTES if r.name == name]
    assert msr.CHOOSING in route.before_call


def test_required_reading_is_the_text_the_routes_were_read_against():
    digest = hashlib.sha256(msr.required_reading().encode("utf-8")).hexdigest()
    assert digest == msr.REQUIRED_READING_SHA256, (
        "SKILL.md's Required reading changed. Re-read every route in "
        "scripts/measure_skill_reading.py's ROUTES against it, re-run the script, update "
        f"docs/SKILL-READING.md if a figure moved, then set REQUIRED_READING_SHA256 to {digest}"
    )


def test_every_reference_is_on_a_route_or_declared_off_route():
    on_route = {name for route in msr.ROUTES for name in route.before_call + route.before_result}
    references = {path.name for path in (_SKILL / "references").glob("*.md")}
    assert on_route | msr.OFF_ROUTE == references
    assert not on_route & msr.OFF_ROUTE


def test_a_route_reads_only_references_required_reading_names():
    named = set(re.findall(r"\(references/([a-z-]+\.md)\)", msr.required_reading()))
    for route in msr.ROUTES:
        assert set(route.before_call + route.before_result) <= named, route.name


def test_every_measured_reference_has_a_rules_block():
    for route in msr.ROUTES:
        for name in route.before_call + route.before_result:
            text = (_SKILL / "references" / name).read_text(encoding="utf-8")
            assert msr.rules_block(text), name


def test_the_five_routes_the_issue_names_are_measured():
    names = [route.name for route in msr.ROUTES]
    assert names[:5] == ["discovery only", "plain consult", "_async consult", "review", "delegate"]


def test_the_plain_consult_agrees_with_the_skill_contracts_measure():
    # tests/test_skill_contract.py holds the same sum under _PLAIN_CONSULT_CEILING: the body
    # plus the two references every paid call reads, as whole files.
    rows = {row["route"]: row for row in msr.measure()}
    expected = sum(
        len(path.read_bytes())
        for path in (
            _SKILL / "SKILL.md",
            _SKILL / "references" / "active-workflows.md",
            _SKILL / "references" / "reading-results.md",
        )
    )
    assert rows["plain consult"]["through_result_files"] == expected


def test_measure_counts_a_reference_once_and_blocks_never_exceed_files(tmp_path):
    (tmp_path / "references").mkdir()
    (tmp_path / "SKILL.md").write_text("b" * 100, encoding="utf-8")
    for name in {n for r in msr.ROUTES for n in r.before_call + r.before_result}:
        (tmp_path / "references" / name).write_text(
            "# T\n\n## Rules\n" + "r" * 10 + "\n## Other\n" + "o" * 50, encoding="utf-8"
        )
    rows = {row["route"]: row for row in msr.measure(tmp_path)}
    discovery = rows["discovery only"]
    assert discovery["before_call_files"] == discovery["through_result_blocks"] == 100
    whole = len(("# T\n\n## Rules\n" + "r" * 10 + "\n## Other\n" + "o" * 50).encode())
    plain = rows["plain consult"]
    assert plain["before_call_files"] == 100 + whole
    assert plain["through_result_files"] == 100 + 2 * whole
    assert plain["before_call_blocks"] == 100 + len("r" * 10)
    # With no line stated for a reference, the ranged count is the whole file.
    assert plain["through_result_ranged"] == plain["through_result_files"]
    for row in rows.values():
        assert row["before_call_blocks"] <= row["before_call_files"]
        assert row["through_result_blocks"] <= row["through_result_files"]
        assert row["before_call_files"] <= row["through_result_files"]
        assert len(row["through_result_references"]) == len(set(row["through_result_references"]))


def test_a_reference_named_twice_on_a_route_is_counted_once(monkeypatch):
    # No real route repeats a reference, so only a synthetic one exercises the dedup.
    once = msr.Route("once", "s", (msr.ACTIVE, msr.ASYNC), (msr.RESULTS,))
    twice = msr.Route(
        "twice", "s", (msr.ACTIVE, msr.ASYNC, msr.ACTIVE), (msr.RESULTS, msr.ASYNC, msr.RESULTS)
    )
    monkeypatch.setattr(msr, "ROUTES", (once, twice))
    a, b = msr.measure()
    assert b["before_call_references"] == a["before_call_references"]
    assert b["through_result_references"] == a["through_result_references"]
    for key in (
        "before_call_files",
        "before_call_ranged",
        "before_call_blocks",
        "through_result_files",
        "through_result_ranged",
        "through_result_blocks",
    ):
        assert a[key] == b[key], key


# #820: the ranged counting is what a host loads when it stops where SKILL.md says it may.
def test_the_ranged_count_reads_each_reference_through_its_stated_line(tmp_path):
    (tmp_path / "references").mkdir()
    reference = "# T\n\n## Rules\nrule\n\n## Other\n" + "o" * 50 + "\n"
    for name in {n for r in msr.ROUTES for n in r.before_call + r.before_result}:
        (tmp_path / "references" / name).write_text(reference, encoding="utf-8")
    body = (
        "b\n### Where a reference's rules end\n\nBy file; `all` means its rules need the "
        "whole file: active-workflows 4,\nreading-results all.\n\n### Next\n"
    )
    (tmp_path / "SKILL.md").write_text(body, encoding="utf-8")
    assert msr.read_through(tmp_path) == {"active-workflows.md": 4, "reading-results.md": None}
    plain = {row["route"]: row for row in msr.measure(tmp_path)}["plain consult"]
    base = len(body.encode())
    # Through line 4, the block's last; then a file the skill says is read whole.
    assert plain["before_call_ranged"] == base + len(b"# T\n\n## Rules\nrule\n")
    assert plain["through_result_ranged"] == plain["before_call_ranged"] + len(reference.encode())
    # A reference SKILL.md states no line for is counted whole, never as nothing.
    delegate = {row["route"]: row for row in msr.measure(tmp_path)}["delegate"]
    assert delegate["through_result_ranged"] == (
        base + len(b"# T\n\n## Rules\nrule\n") + 4 * len(reference.encode())
    )


def test_every_reference_has_a_stated_line_and_ranged_lies_between_blocks_and_files():
    stated = msr.read_through()
    assert stated.keys() == {path.name for path in (_SKILL / "references").glob("*.md")}
    for row in msr.measure():
        for moment in ("before_call", "through_result"):
            blocks, ranged, files = (row[f"{moment}_{k}"] for k in ("blocks", "ranged", "files"))
            assert blocks <= ranged <= files, (row["route"], moment)
    rows = {row["route"]: row for row in msr.measure()}
    # Control: the counting can differ from both of its neighbours on a real route.
    plain = rows["plain consult"]
    assert plain["through_result_blocks"] < plain["through_result_ranged"]
    assert plain["through_result_ranged"] < plain["through_result_files"]


def test_leading_lines_keeps_whole_lines_and_none_means_all():
    assert msr.leading_lines("a\nb\nc\n", 2) == "a\nb\n"
    assert msr.leading_lines("a\nb", None) == "a\nb"
    assert msr.leading_lines("a\nb", 9) == "a\nb"


def test_main_prints_a_table_or_json(capsys):
    assert msr.main([]) == 0
    table = capsys.readouterr().out
    assert table.startswith("| Route |") and "| plain consult |" in table
    assert msr.main(["--json"]) == 0
    assert json.loads(capsys.readouterr().out)[0]["route"] == "discovery only"
