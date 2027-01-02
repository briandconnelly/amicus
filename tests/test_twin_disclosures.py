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
    ("amicus_consult", "job"): "the twin's `handle` says it returns a job handle",
    ("amicus_consult", "prefer_async"): "advice to use the twin",
    ("amicus_review_changes", "job"): "the twin's `handle` says it returns a job handle",
    ("amicus_review_changes", "prefer_async"): "advice to use the twin",
    ("amicus_adversarial_review", "job"): "the twin's `handle` says it returns a job handle",
    ("amicus_adversarial_review", "prefer_async"): "advice to use the twin",
    ("amicus_delegate", "job"): "the twin's `handle` says it returns a job handle",
    ("amicus_delegate", "prefer_async"): "advice to use the twin",
}
# A part only the `_async` twin has: each is about the job the twin starts. An unkeyed sync
# call's deadline is its timeout_seconds parameter. A keyed one gets the job deadline too,
# and the idempotency_key parameter's description is where both twins' callers read that.
_SYNC_DEADLINE = "timeout_seconds for an unkeyed sync call; idempotency_key covers a keyed one"
_HANDLE = "how the twin delivers: a handle now, the result from the job tools"
ASYNC_ONLY: dict[tuple[str, str], str] = {
    ("amicus_consult_async", "handle"): _HANDLE,
    ("amicus_review_changes_async", "handle"): _HANDLE,
    ("amicus_adversarial_review_async", "handle"): _HANDLE,
    ("amicus_delegate_async", "handle"): _HANDLE,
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
# A part both have under one name and word differently, keyed by the sync tool. None today:
# `what` used to be here, when each twin opened "Async twin of ..." and said how to poll
# before what the work was, so a reader shown the twin alone had to infer its task from the
# name. The pair now shares one `what`, and the twin's delivery is its own `handle` part.
# `egress` and `feature_gate` were never here: a twin used to say "Same egress." and "Same
# egress and feature gate.", which disclosed nothing to a reader shown the twin alone, so
# each pair carries both word for word (`test_no_twin_refers_to_its_siblings_egress`).
REWORDED: dict[tuple[str, str], str] = {}
# The text each differing part was approved as, by tool and part: the first 12 hex digits
# of its SHA-256. A failure here means a part that is allowed to differ from its twin has
# changed. Read the twin's description, decide whether it needs the change as well, then
# update the digest (the failure message prints the new one).
APPROVED: dict[tuple[str, str], str] = {
    ("amicus_adversarial_review_async", "handle"): "a2ba992e1aa2",
    ("amicus_consult_async", "handle"): "a2ba992e1aa2",
    ("amicus_delegate_async", "handle"): "edb7401e72b8",
    ("amicus_review_changes_async", "handle"): "a2ba992e1aa2",
    ("amicus_consult", "job"): "03a0fb949052",
    ("amicus_consult", "prefer_async"): "943864a04340",
    ("amicus_consult_async", "spend"): "93a5244eccce",
    ("amicus_consult_async", "deadline"): "de303b96dfc9",
    ("amicus_review_changes", "job"): "03a0fb949052",
    ("amicus_review_changes", "prefer_async"): "14f9ca8cd34f",
    ("amicus_review_changes_async", "spend"): "93a5244eccce",
    ("amicus_review_changes_async", "deadline"): "de303b96dfc9",
    ("amicus_adversarial_review", "job"): "03a0fb949052",
    ("amicus_adversarial_review", "prefer_async"): "dae06f4986d5",
    ("amicus_adversarial_review_async", "spend"): "93a5244eccce",
    ("amicus_adversarial_review_async", "deadline"): "de303b96dfc9",
    ("amicus_delegate", "job"): "03a0fb949052",
    ("amicus_delegate", "prefer_async"): "01f6ee7bd6f6",
    ("amicus_delegate_async", "spend"): "93a5244eccce",
    ("amicus_delegate_async", "deadline"): "6ed36527e9ca",
    ("amicus_delegate_async", "task_scope"): "df971a2654b8",
}
# What a paid tool must say whatever else changes: removing one from both twins at once
# would pass every comparison below.
REQUIRED = ("what", "first_use", "egress", "retention")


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


def test_a_twin_found_alone_says_what_it_is_for_and_what_to_read_first(registered):
    """A host that loads tools on demand can show one definition with no server
    instructions and no sibling. A twin used to open "Async twin of amicus_consult" and
    say how to poll, so its task had to be inferred from its name; and no paid tool said
    where the per-backend disclosures are, which only the instructions and amicus_backends
    did. Each pair now shares one `what`, which leads, and all eight carry one first-use
    sentence before their egress."""
    for sync, twin in TWINS.items():
        assert PARTS[sync]["what"] is PARTS[twin]["what"], sync
        assert "twin of" not in registered[twin], twin
        assert "job handle" in PARTS[twin]["handle"], twin
        for tool in (sync, twin):
            parts = list(PARTS[tool])
            assert parts[0] == "what", tool
            assert PARTS[tool]["first_use"] is _resolve.FIRST_USE, tool
            assert parts.index("first_use") < parts.index("egress"), tool
    assert "amicus_backends(detail=full)" in _resolve.FIRST_USE
    # And on the wire, in that order: the parts are compared above, the published text
    # here, so a renderer that dropped or moved one would not pass on the parts alone.
    for tool in PARTS:
        text = registered[tool]
        lead = f"{_resolve.PAID_MARKER} {PARTS[tool]['what']}"
        assert text.startswith(lead), tool
        assert text.count(_resolve.FIRST_USE) == 1, tool
        assert text.index(_resolve.FIRST_USE) < text.index("Egress: sends "), tool
    for twin in TWINS.values():
        assert registered[twin].index(PARTS[twin]["handle"]) == len(
            f"{_resolve.PAID_MARKER} {PARTS[twin]['what']} "
        ), twin


def test_the_consult_routes_a_deliberate_challenge_to_the_critic(registered):
    """It redirected a diff in git and gave no cue for the fixed critic, so a request to
    challenge a design had nothing to route it off the ordinary consult."""
    for tool in ("amicus_consult", "amicus_consult_async"):
        assert "amicus_review_changes" in PARTS[tool]["route"], tool
        assert "amicus_adversarial_review " in PARTS[tool]["route"], tool
        assert "(claude only)" not in PARTS[tool]["route"], tool
        assert PARTS[tool]["route"] in registered[tool], tool
        assert registered[tool].index(PARTS[tool]["route"]) < registered[tool].index("Egress"), tool


def test_the_consults_read_only_claim_sits_beside_what_it_does_not_cover(registered):
    """The consult opened "Read-only second opinion" and disclosed pi's rename of the
    workspace's `.pi/commands/` as its last sentence, some 900 characters on. The claim now
    names the control amicus sets on each backend, says what that control does not bound,
    and the rename is the sentence after it. It is not "the model gets no write access":
    codex inherits the user's MCP servers, which run outside its sandbox."""
    for tool in ("amicus_consult", "amicus_consult_async"):
        parts = list(PARTS[tool])
        assert parts.index("pi_rename") == parts.index("access") + 1, tool
        assert not PARTS[tool]["what"].startswith("Read-only"), tool
        access = PARTS[tool]["access"]
        for fact in ("OS sandbox", "without write tools", "does not bound", "hooks"):
            assert fact in access, (tool, fact)
        assert "no write access" not in registered[tool], tool


def test_a_twins_handle_says_to_fetch_after_polling():
    """amicus_job_status reports state and delivers nothing, so "or poll" alone left the
    polling route without its last step."""
    for twin in TWINS.values():
        handle = PARTS[twin]["handle"]
        assert handle.index("poll amicus_job_status") < handle.index("then read"), twin
        assert "wait_seconds" in handle, twin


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
    """#697 itself, widened. pi's contract says a consult, review or critique in a repository
    with `.pi/commands/` changes it. A delegate runs pi in its own worktree, so it does not
    carry it; every other paid verb carries it on both twins, from the one constant."""
    carriers = {tool for tool, parts in PARTS.items() if "pi_rename" in parts}
    assert carriers == {
        "amicus_consult",
        "amicus_consult_async",
        "amicus_review_changes",
        "amicus_review_changes_async",
        "amicus_adversarial_review",
        "amicus_adversarial_review_async",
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
    listed = ("amicus_delegate_async", "handle")
    assert listed in ASYNC_ONLY and listed not in _unapproved()
    twin = PARTS["amicus_delegate_async"]
    monkeypatch.setitem(
        PARTS, "amicus_delegate_async", {**twin, "handle": twin["handle"] + " A caveat."}
    )
    _, async_only = _one_sided("amicus_delegate")
    assert async_only == {k for k in ASYNC_ONLY if k[0] == "amicus_delegate_async"}
    assert listed in _unapproved()
