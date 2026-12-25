"""The verb x backend parameter matrix from the spec, written before any schema."""

from __future__ import annotations

import pytest

from amicus.schemas import params as p

ALL = frozenset({"consult", "review_changes", "adversarial_review", "delegate"})


def test_matrix_matches_the_spec_table():
    assert p.PARAM_MATRIX["backend"] == ALL
    for name in ("workspace_root", "model", "reasoning_effort", "backend_options"):
        assert p.PARAM_MATRIX[name] == ALL, name
    assert p.PARAM_MATRIX["timeout_seconds"] == ALL
    assert p.PARAM_MATRIX["detail"] == ALL
    assert p.PARAM_MATRIX["idempotency_key"] == ALL
    assert p.PARAM_MATRIX["extra_context"] == {"consult", "review_changes", "adversarial_review"}
    assert p.PARAM_MATRIX["instructions_append"] == {"consult", "review_changes"}
    for name in ("scope", "base", "commit", "paths", "untracked", "focus"):
        assert p.PARAM_MATRIX[name] == {"review_changes", "adversarial_review"}, name
    assert p.PARAM_MATRIX["target"] == {"adversarial_review"}
    assert p.PARAM_MATRIX["evidence"] == {"adversarial_review"}
    assert p.PARAM_MATRIX["task"] == {"delegate"}
    assert p.PARAM_MATRIX["question"] == {"consult"}
    assert p.PARAM_MATRIX["context_paths"] == {"consult", "adversarial_review"}
    assert set(p.PARAM_MATRIX) == {
        "backend",
        "workspace_root",
        "model",
        "reasoning_effort",
        "timeout_seconds",
        "detail",
        "idempotency_key",
        "extra_context",
        "instructions_append",
        "scope",
        "base",
        "commit",
        "paths",
        "untracked",
        "focus",
        "target",
        "evidence",
        "task",
        "question",
        "context_paths",
        "backend_options",
    }


def test_sync_and_async_splits():
    assert {"timeout_seconds", "detail"} == p.SYNC_ONLY_PARAMS
    # Every parameter the matrix grants a verb is on both members of its pair except the
    # two sync-only wait controls; idempotency_key left this set in #66 (ADR 0020).
    assert frozenset() == p.ASYNC_ONLY_PARAMS
    assert p.expected_params("amicus_consult") == {
        "backend",
        "question",
        "workspace_root",
        "extra_context",
        "context_paths",
        "instructions_append",
        "model",
        "reasoning_effort",
        "timeout_seconds",
        "detail",
        "idempotency_key",
        "backend_options",
    }
    assert p.expected_params("amicus_consult_async") == {
        "backend",
        "question",
        "workspace_root",
        "extra_context",
        "context_paths",
        "instructions_append",
        "model",
        "reasoning_effort",
        "idempotency_key",
        "backend_options",
    }
    assert p.expected_params("amicus_delegate_async") == {
        "backend",
        "task",
        "workspace_root",
        "model",
        "reasoning_effort",
        "idempotency_key",
        "backend_options",
    }
    assert "instructions_append" not in p.expected_params("amicus_adversarial_review")
    assert "instructions_append" not in p.expected_params("amicus_delegate")


def test_required_sets():
    assert p.expected_required("amicus_consult") == {"backend", "question"}
    assert p.expected_required("amicus_review_changes") == {"backend"}
    assert p.expected_required("amicus_adversarial_review") == {"backend", "target"}
    assert p.expected_required("amicus_delegate_async") == {"backend", "task"}


def test_tool_verb_covers_the_eight_paid_tools():
    assert set(p.TOOL_VERB) == {
        "amicus_consult",
        "amicus_consult_async",
        "amicus_review_changes",
        "amicus_review_changes_async",
        "amicus_adversarial_review",
        "amicus_adversarial_review_async",
        "amicus_delegate",
        "amicus_delegate_async",
    }
    assert p.TOOL_VERB["amicus_review_changes_async"] == ("review_changes", True)


def test_unknown_tool_raises():
    with pytest.raises(KeyError):
        p.expected_params("amicus_nope")


def test_parameter_contracts_have_summary_and_full_and_point_at_the_resource():
    assert set(p.PARAMETER_CONTRACTS) == {
        "idempotency_key",
        "extra_context",
        "context_paths",
        "instructions_append",
        "reasoning_effort",
        "backend_options",
        "workspace_root",
        "timeout_seconds",
        "detail",
        "query",
        "path",
        "cursor",
    }
    for c in p.PARAMETER_CONTRACTS.values():
        assert c.summary and c.full
        assert p.PARAMS_RESOURCE_URI in c.summary
        assert len(c.summary) < len(c.full)
    body = p.params_resource_body()
    assert set(body["params"]) == set(p.PARAMETER_CONTRACTS)


# The inline copy of a contract is paid once per tool that declares the parameter (up
# to fifteen times per tools/list), so it is a one-line summary plus the pointer; the
# rest lives at amicus://params (issue #41). The ceiling is a ratchet, not a target.
SUMMARY_CEILING_BYTES = 200

# What an agent needs at SELECTION time, before it has read amicus://params: a safety or
# applicability fact that must stay inline whether or not the full text also carries it,
# because dropping it from the summary drops it from the wire. Pinned as substrings so a
# rewording that keeps the fact passes and one that loses it fails.
SELECTION_TIME_FACTS: dict[str, tuple[str, ...]] = {
    # Unconditional: an agent cannot observe its client's protocol era, so "a sessionless
    # client must pass it" named a condition it could not check.
    "workspace_root": ("Absolute path", "pass it on every call"),
    # Both ways to pay twice with a key in hand (the sync and _async tools never share
    # one; a keyed run outlives the sync wait, which is timeout_seconds' fact below), and
    # the two arguments that may differ on a replay, so "different args" is not read as
    # forbidding a longer wait.
    "idempotency_key": (
        "reusing",
        # Not "different args": arguments are compared as resolved, so an omitted model
        # and the configured default named outright are the same call.
        "effective args",
        "else conflicts",
        "sync, async separate",
        "detail/timeout_seconds exempt",
    ),
    "extra_context": ("UNTRUSTED", "secrets"),
    # What is sent and what is not: only tracked files, and redacted before they go (#711).
    "context_paths": ("Tracked files", "secret-redacted", "repo-relative"),
    "instructions_append": ("UNTRUSTED", "grants no tools", "secrets", "4096"),
    "reasoning_effort": ("amicus_models",),
    "backend_options": ("key or value", "pre-spend"),
    # The number, not "the server default" alone: an agent cannot read the server's env.
    # And which deadline it is: the run's when unkeyed, only the wait's when keyed.
    "timeout_seconds": ("10-600", "Unkeyed", "Keyed: the wait only", "keeps its own", "300"),
    "detail": ("raw_response", "Delivery only"),
    "query": ("filter", "omit for the plain listing"),
    "path": ("Absolute", "NEW file", "never overwritten"),
    # How to use one and how to restart, which is all a caller needs before paging.
    "cursor": ("next_cursor", "same filters", "Omit to start"),
}


@pytest.mark.parametrize("name", sorted(SELECTION_TIME_FACTS))
def test_parameter_summary_is_one_line_and_keeps_its_selection_time_facts(name):
    summary = p.PARAMETER_CONTRACTS[name].summary
    assert len(summary.encode("utf-8")) <= SUMMARY_CEILING_BYTES, (name, len(summary))
    for fact in SELECTION_TIME_FACTS[name]:
        assert fact.lower() in summary.lower(), (name, fact)


def test_the_query_contract_states_the_rules_a_caller_relies_on():
    """#560, ADR 0053: the schema carries one line, so amicus://params carries the rest."""
    full = p.PARAMETER_CONTRACTS["query"].full
    for fact in (
        "never passes a bound",
        "highest rate across",
        "max_across_tiers",
        "first test that excludes it",
        "same on every backend",
        "omitted_by_limit",
        "not evidence that a model is unavailable",
        "Model policy runs first",
    ):
        assert fact in full, fact


def test_selection_time_facts_cover_every_contract():
    assert set(SELECTION_TIME_FACTS) == set(p.PARAMETER_CONTRACTS)


def test_timeout_bounds_and_pattern():
    assert (p.MIN_TIMEOUT_SECONDS, p.MAX_TIMEOUT_SECONDS) == (10, 600)
    assert p.CONTROL_CHAR_FREE_PATTERN == r"^[^\x00-\x1F\x7F-\x9F]*$"


def test_the_idempotency_summary_scopes_the_key_as_the_code_does():
    """#178. The summary said "this tool + backend + workspace", which reads as though the
    same key on another backend were a separate identity. `key_digest` hashes (tool, key)
    only, under the workspace's state dir; `backend` is one of the effective arguments, so
    the same key on another backend is an idempotency_conflict."""
    import inspect

    from amicus.jobs import idempotency

    assert list(inspect.signature(idempotency.key_digest).parameters) == ["tool", "key"]
    # ...and backend really is one of the arguments compared, not merely absent from the key.
    import dataclasses

    from amicus.request import IDENTITY_EXCLUDE, RunSpec

    assert "backend" in {f.name for f in dataclasses.fields(RunSpec)}
    assert "backend" not in IDENTITY_EXCLUDE
    contract = p.PARAMETER_CONTRACTS["idempotency_key"]
    summary = " ".join(contract.summary.split())
    assert "scoped to this tool + workspace" in summary
    assert "tool + backend" not in summary
    # Backend is still named, as one of the arguments that must match, in both texts.
    assert "backend included" in summary
    assert "(backend, model, reasoning_effort" in " ".join(contract.full.split())


def test_the_sync_only_parameters_have_contracts_and_short_inline_summaries():
    """#247 item 3: timeout_seconds and detail ride four and six tools; their inline text is
    one line plus the amicus://params pointer, and the elaboration lives in `full`."""
    for name in ("timeout_seconds", "detail"):
        contract = p.PARAMETER_CONTRACTS[name]
        assert contract.name == name
        assert p.PARAMS_RESOURCE_URI in contract.summary and "\n" not in contract.summary
        assert len(contract.summary) < len(contract.full)
    assert "keyed" in p.PARAMETER_CONTRACTS["timeout_seconds"].full
    assert "job record keeps" in p.PARAMETER_CONTRACTS["detail"].full
    assert "10-600" in p.PARAMETER_CONTRACTS["timeout_seconds"].summary
    assert "raw_response" in p.PARAMETER_CONTRACTS["detail"].summary


def test_the_base_descriptions_promise_no_default_the_code_does_not_resolve(tmp_path):
    # #478: both descriptions said an omitted `base` meant "the upstream", while a branch
    # diff refuses an omitted base and nothing resolves an upstream ref.
    import subprocess

    from amicus.orchestration import gitdiff

    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    with pytest.raises(gitdiff.InvalidBaseError, match="omitted"):
        gitdiff.gather_diff(str(tmp_path), "branch", base=None, timeout=30, max_bytes=1000)
    for annotated in (p.BaseParam, p.ScopeParam):
        [field] = [m for m in annotated.__metadata__ if hasattr(m, "description")]
        assert "upstream" not in field.description, field.description
        assert "required" in field.description, field.description


def test_the_path_contract_says_how_to_read_a_partial_export():
    """Fix round 3 on #565: a stopped run's export returns an error envelope although the
    file was written, and `partial` is never the whole change."""
    full = " ".join(p.PARAMETER_CONTRACTS["path"].full.split())
    assert "check meta.diff_export before following" in full
    assert 'source "partial" is always an incomplete change' in full
    assert "whatever meta.truncated and meta.redacted_paths say" in full
    assert "is emptied, never deleted" in full and "a partial file remains" not in full
    assert "says whether it created no file" in full
    assert "cancelled" in full and "export again to a new path" in full
    assert "too long" in full


def test_the_stated_sync_default_is_the_one_the_server_uses():
    """The `timeout_seconds` contract states the built-in default, which lives in config;
    this layer does not import config, so the two are bound here. The full text also says
    where the deadline in effect is reported, since an operator can change it."""
    from amicus import config

    assert p.BUILTIN_TIMEOUT_SECONDS == config.DEFAULT_TIMEOUT_SECONDS
    contract = p.PARAMETER_CONTRACTS["timeout_seconds"]
    assert f"({p.BUILTIN_TIMEOUT_SECONDS} unless the operator changed it)" in contract.summary
    assert "meta.timeout_seconds on a dry run" in contract.full


def test_a_tool_does_not_describe_a_case_it_cannot_reach():
    """Shared parameter text described an unstructured review on the delegate tools and pi's
    model rule on the claude-only adversarial tools."""
    import asyncio

    from amicus import manifest

    wire = asyncio.run(manifest.build_manifest(manifest.app_for_profile("all")))
    props = {t["name"]: t["inputSchema"]["properties"] for t in wire["tools"]}
    detail = props["amicus_delegate"]["detail"]["description"]
    assert "unstructured review" not in detail and "Delivery only" in detail
    assert "unstructured review" in props["amicus_review_changes"]["detail"]["description"]
    for tool in ("amicus_adversarial_review", "amicus_adversarial_review_async"):
        model = props[tool]["model"]["description"]
        assert "pi" not in model.split() and "provider/id" not in model, tool
    assert "provider/id" in props["amicus_consult"]["model"]["description"]


def test_the_cursor_contract_declares_lifetime_consistency_and_its_unsigned_form():
    """`[8.cursor-lifetime]`: how long a cursor stays valid, how to restart, and whether a
    walk is a snapshot. ADR 0042 chose an unsigned keyset anchor; the contract says so
    where a caller can read it, not only in the ADR."""
    full = " ".join(p.PARAMETER_CONTRACTS["cursor"].full.split())
    for fact in (
        "never expires",
        "no cursor_expired",
        "omit cursor",
        "best-effort",
        "not a snapshot",
        "AMICUS_JOB_TTL",
        "AMICUS_JOB_MAX_COUNT",
        "No job is returned twice",
        "not signed",
        "same workspace_root and filters",
    ):
        assert fact in full, fact
