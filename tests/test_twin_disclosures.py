"""A paid tool and its `_async` twin run the same backend path, so what one discloses about
that path the other must too (#697). The sync consult said pi may rename the workspace's
`.pi/commands/`; its twin did not, and a caller reading only the twin never saw it. Both
review tools said an empty scope spends nothing; their twins, which start a job that
delivers the same not_run, did not.

Each description is built from named parts (`tools._resolve.describe`). This file compares
the twins part by part and holds the complete list of intended differences. A part added to
one twin alone, or worded differently on the two, fails here until it is on both or is
listed below with its reason, so a new sentence cannot go unclassified.

A listed part is approved as the text it had when it was listed, not as a name: APPROVED
pins a digest of each one, so a sentence appended to a part that is already allowed to
differ fails too, until whoever adds it has looked at the twin and moved the digest."""

from __future__ import annotations

import asyncio
import hashlib

import pytest

from amicus import manifest
from amicus.schemas.params import TOOL_VERB
from amicus.tools import _resolve, consult, delegate, review

PARTS: dict[str, dict[str, str]] = {
    **consult.DESCRIPTION_PARTS,
    **review.DESCRIPTION_PARTS,
    **delegate.DESCRIPTION_PARTS,
}
TWINS: dict[str, str] = {
    sync: twin
    for sync, (verb, sync_is_async) in TOOL_VERB.items()
    if not sync_is_async
    for twin, (twin_verb, twin_is_async) in TOOL_VERB.items()
    if twin_is_async and twin_verb == verb
}

# A part only the sync tool has, and why its twin does not need it.
SYNC_ONLY: dict[tuple[str, str], str] = {
    ("amicus_consult", "job"): "the twin's `what` says it returns a job handle",
    ("amicus_consult", "prefer_async"): "advice to use the twin",
    ("amicus_review_changes", "job"): "the twin's `what` says it returns a job handle",
    ("amicus_review_changes", "prefer_async"): "advice to use the twin",
    ("amicus_adversarial_review", "job"): "the twin's `what` says it returns a job handle",
    ("amicus_adversarial_review", "prefer_async"): "advice to use the twin",
    ("amicus_delegate", "job"): "the twin's `what` says it returns a job handle",
    ("amicus_delegate", "prefer_async"): "advice to use the twin",
}
# A part only the `_async` twin has: each is about the job the twin starts. An unkeyed sync
# call's deadline is its timeout_seconds parameter. A keyed one gets the job deadline too,
# and the idempotency_key parameter's description is where both twins' callers read that.
_SYNC_DEADLINE = "timeout_seconds for an unkeyed sync call; idempotency_key covers a keyed one"
ASYNC_ONLY: dict[tuple[str, str], str] = {
    ("amicus_consult_async", "spend"): "a handle comes back before any answer does",
    ("amicus_consult_async", "deadline"): _SYNC_DEADLINE,
    ("amicus_review_changes_async", "spend"): "a handle comes back before any answer does",
    ("amicus_review_changes_async", "deadline"): _SYNC_DEADLINE,
    ("amicus_adversarial_review_async", "spend"): "a handle comes back before any answer does",
    ("amicus_adversarial_review_async", "deadline"): _SYNC_DEADLINE,
    ("amicus_delegate_async", "spend"): "a handle comes back before any answer does",
    ("amicus_delegate_async", "deadline"): _SYNC_DEADLINE,
    ("amicus_delegate_async", "task_scope"): "advice that follows from the job deadline",
}
# A part both have under one name and word differently, keyed by the sync tool. `egress`
# and `feature_gate` are not here: a twin used to say "Same egress." and "Same egress and
# feature gate.", which disclosed nothing to a reader shown the twin alone, so each pair
# now carries both word for word (`test_no_twin_refers_to_its_siblings_egress`).
REWORDED: dict[tuple[str, str], str] = {
    ("amicus_consult", "what"): "each says what it is",
    ("amicus_review_changes", "what"): "each says what it is",
    ("amicus_adversarial_review", "what"): "each says what it is",
    ("amicus_delegate", "what"): "each says what it is",
}
# The text each differing part was approved as, by tool and part: the first 12 hex digits
# of its SHA-256. A failure here means a part that is allowed to differ from its twin has
# changed. Read the twin's description, decide whether it needs the change as well, then
# update the digest (the failure message prints the new one).
APPROVED: dict[tuple[str, str], str] = {
    ("amicus_consult", "what"): "0c9ab74f353a",
    ("amicus_consult", "job"): "03a0fb949052",
    ("amicus_consult", "prefer_async"): "943864a04340",
    ("amicus_consult_async", "what"): "a67203c22974",
    ("amicus_consult_async", "spend"): "93a5244eccce",
    ("amicus_consult_async", "deadline"): "de303b96dfc9",
    ("amicus_review_changes", "what"): "12f97cc93739",
    ("amicus_review_changes", "job"): "03a0fb949052",
    ("amicus_review_changes", "prefer_async"): "14f9ca8cd34f",
    ("amicus_review_changes_async", "what"): "7a2497e99aba",
    ("amicus_review_changes_async", "spend"): "93a5244eccce",
    ("amicus_review_changes_async", "deadline"): "de303b96dfc9",
    ("amicus_adversarial_review", "what"): "68a7690f713f",
    ("amicus_adversarial_review", "job"): "03a0fb949052",
    ("amicus_adversarial_review", "prefer_async"): "dae06f4986d5",
    ("amicus_adversarial_review_async", "what"): "8bf9215044f5",
    ("amicus_adversarial_review_async", "spend"): "93a5244eccce",
    ("amicus_adversarial_review_async", "deadline"): "de303b96dfc9",
    ("amicus_delegate", "what"): "2d7b6f23aecc",
    ("amicus_delegate", "job"): "03a0fb949052",
    ("amicus_delegate", "prefer_async"): "01f6ee7bd6f6",
    ("amicus_delegate_async", "what"): "1b78305216b6",
    ("amicus_delegate_async", "spend"): "93a5244eccce",
    ("amicus_delegate_async", "deadline"): "6ed36527e9ca",
    ("amicus_delegate_async", "task_scope"): "df971a2654b8",
}
# What a paid tool must say whatever else changes: removing one from both twins at once
# would pass every comparison below.
REQUIRED = ("what", "egress", "retention")


@pytest.fixture(scope="module")
def registered() -> dict[str, str]:
    wire = asyncio.run(manifest.build_manifest(manifest.app_for_profile("all")))
    return {t["name"]: t["description"] for t in wire["tools"]}


def _one_sided(sync: str) -> tuple[set[tuple[str, str]], set[tuple[str, str]]]:
    twin = TWINS[sync]
    sync_only = {(sync, name) for name in PARTS[sync].keys() - PARTS[twin].keys()}
    async_only = {(twin, name) for name in PARTS[twin].keys() - PARTS[sync].keys()}
    return sync_only, async_only


def _reworded(sync: str) -> set[tuple[str, str]]:
    twin = TWINS[sync]
    shared = PARTS[sync].keys() & PARTS[twin].keys()
    return {(sync, name) for name in shared if PARTS[sync][name] != PARTS[twin][name]}


def test_every_paid_tool_has_a_twin_and_named_parts():
    assert set(PARTS) == set(TOOL_VERB)
    assert set(TWINS) | set(TWINS.values()) == set(TOOL_VERB) and len(TWINS) == 4


@pytest.mark.parametrize("tool", sorted(TOOL_VERB))
def test_the_registered_description_is_exactly_its_parts(registered, tool):
    """Nothing reaches the wire outside the parts, so nothing escapes the comparison."""
    assert registered[tool] == _resolve.describe(PARTS[tool])
    assert registered[tool].startswith(_resolve.PAID_MARKER + " ")
    assert all(PARTS[tool].get(name) for name in REQUIRED), tool


@pytest.mark.parametrize("sync", sorted(TWINS))
def test_a_part_on_one_twin_only_is_listed_as_intended(sync):
    sync_only, async_only = _one_sided(sync)
    assert sync_only == {key for key in SYNC_ONLY if key[0] == sync}
    assert async_only == {key for key in ASYNC_ONLY if key[0] == TWINS[sync]}


@pytest.mark.parametrize("sync", sorted(TWINS))
def test_a_part_the_twins_word_differently_is_listed_as_intended(sync):
    assert _reworded(sync) == {key for key in REWORDED if key[0] == sync}


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:12]


def _differing() -> set[tuple[str, str]]:
    """Every (tool, part) that is not word for word on both twins."""
    out: set[tuple[str, str]] = set()
    for sync, twin in TWINS.items():
        sync_only, async_only = _one_sided(sync)
        out |= sync_only | async_only
        out |= {key for _, name in _reworded(sync) for key in ((sync, name), (twin, name))}
    return out


def _unapproved() -> dict[tuple[str, str], str]:
    """Differing parts whose text is not the text that was approved, with its digest."""
    current = {key: _digest(PARTS[key[0]][key[1]]) for key in _differing()}
    return {key: digest for key, digest in current.items() if APPROVED.get(key) != digest}


def test_every_differing_part_still_reads_as_it_did_when_it_was_approved():
    assert _unapproved() == {}
    assert APPROVED.keys() == _differing()  # and nothing is pinned that no longer differs


def test_every_listed_difference_names_a_paid_tool_and_gives_a_reason():
    for table in (SYNC_ONLY, ASYNC_ONLY, REWORDED):
        for (tool, name), reason in table.items():
            assert tool in PARTS and name and reason.strip(), (tool, name)


def test_both_twins_say_an_empty_scope_spends_nothing():
    """True of the job a twin starts as of a sync call (the gather decides before any
    backend runs; tests/test_async_tools.py runs it), so neither side may drop it."""
    for sync in ("amicus_review_changes", "amicus_adversarial_review"):
        assert PARTS[sync]["empty_scope"] is PARTS[TWINS[sync]]["empty_scope"]
        assert "review_status=not_run with no spend" in PARTS[sync]["empty_scope"]


def test_no_twin_refers_to_its_siblings_egress(registered):
    """A host can show one tool's description alone, at an approval prompt. "Same egress."
    told that reader nothing, so each twin states its egress and its feature gate in full,
    from the constant its sync tool uses, and every paid tool whose backend can read files
    says that those reads are outside what amicus gathered and redacted."""
    for sync, twin in TWINS.items():
        assert PARTS[sync]["egress"] is PARTS[twin]["egress"], sync
        assert PARTS[sync].get("feature_gate") is PARTS[twin].get("feature_gate"), sync
    for tool in PARTS:
        description = registered[tool]
        assert "Same egress" not in description, tool
        assert "Egress: sends " in description, tool
        assert "unredacted" in description or "outside the workspace" in description, tool
    for tool in ("amicus_review_changes", "amicus_adversarial_review"):
        assert _resolve.BACKEND_READS in registered[tool], tool
        assert " focus" in PARTS[tool]["egress"], tool


def test_every_sync_paid_tool_names_its_async_twin():
    """Only the consult said a long call belongs on its twin; a delegate, the verb most
    likely to outlast the sync deadline, did not."""
    for sync, twin in TWINS.items():
        assert PARTS[sync]["prefer_async"].startswith(f"Prefer {twin} "), sync
        assert "deadline" in PARTS[sync]["prefer_async"], sync


def test_every_async_twin_states_its_deadline_and_that_starting_spends():
    for twin in TWINS.values():
        assert "AMICUS_JOB_MAX_SECONDS (default 1800s)" in PARTS[twin]["deadline"], twin
        assert PARTS[twin]["spend"] == "Starting a job commits to spend.", twin


def test_every_tool_that_runs_pi_in_the_workspace_discloses_its_rename(registered):
    """#697 itself, widened. pi's contract says a consult or a review in a repository with
    `.pi/commands/` changes it, and only the consult tools said so. A delegate runs pi in
    its own worktree and the adversarial review is claude-only, so neither carries it.
    Whichever tools carry it, both twins do, and from the one constant."""
    carriers = {tool for tool, parts in PARTS.items() if "pi_rename" in parts}
    assert carriers == {
        "amicus_consult",
        "amicus_consult_async",
        "amicus_review_changes",
        "amicus_review_changes_async",
    }
    for tool in carriers:
        assert PARTS[tool]["pi_rename"] is _resolve.PI_COMMANDS_RENAME
        assert ".pi/commands/ to .pi/prompts/" in registered[tool]


def test_a_sentence_added_to_one_twin_alone_fails_the_comparison(monkeypatch):
    """The control: the instrument can fail, three ways. An unlisted part on one twin is
    caught; so is a shared part reworded on one side; and so is a sentence appended to a
    part that is already listed as differing, which the names alone would let through."""
    monkeypatch.setitem(PARTS, "amicus_consult", {**PARTS["amicus_consult"], "new": "A caveat."})
    sync_only, _ = _one_sided("amicus_consult")
    assert ("amicus_consult", "new") in sync_only - SYNC_ONLY.keys()
    monkeypatch.setitem(
        PARTS,
        "amicus_consult_async",
        {**PARTS["amicus_consult_async"], "retention": "Kept for a while."},
    )
    assert ("amicus_consult", "retention") in _reworded("amicus_consult") - REWORDED.keys()
    listed = ("amicus_delegate", "what")
    assert listed in REWORDED and listed not in _unapproved()
    monkeypatch.setitem(
        PARTS,
        "amicus_delegate",
        {**PARTS["amicus_delegate"], "what": PARTS["amicus_delegate"]["what"] + " A caveat."},
    )
    assert _reworded("amicus_delegate") == {k for k in REWORDED if k[0] == "amicus_delegate"}
    assert listed in _unapproved()
