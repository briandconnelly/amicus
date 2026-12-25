"""Result models: discriminators, published schemas, and the opaque job-result union."""

from __future__ import annotations

import json

import pytest
from jsonschema import Draft202012Validator

from amicus.schemas import publish
from amicus.schemas import results as r
from amicus.schemas.envelope import (
    ContextSummary,
    DelegateBaseline,
    Meta,
    Repair,
    dump_success,
)
from amicus.schemas.fingerprint import JSON_SCHEMA_DIALECT

ALL_SCHEMAS = {
    "CONSULT_RESULT_SCHEMA": r.CONSULT_RESULT_SCHEMA,
    "REVIEW_RESULT_SCHEMA": r.REVIEW_RESULT_SCHEMA,
    "ADVERSARIAL_RESULT_SCHEMA": r.ADVERSARIAL_RESULT_SCHEMA,
    "DELEGATE_RESULT_SCHEMA": r.DELEGATE_RESULT_SCHEMA,
    "JOB_STARTED_SCHEMA": r.JOB_STARTED_SCHEMA,
    "JOB_STATUS_SCHEMA": r.JOB_STATUS_SCHEMA,
    "JOB_RESULT_SCHEMA": r.JOB_RESULT_SCHEMA,
    "JOB_LIST_SCHEMA": r.JOB_LIST_SCHEMA,
    "DRY_RUN_SCHEMA": r.DRY_RUN_SCHEMA,
    "DELEGATE_DRY_RUN_SCHEMA": r.DELEGATE_DRY_RUN_SCHEMA,
    "BACKENDS_SCHEMA": r.BACKENDS_SCHEMA,
    "MODEL_CATALOG_SCHEMA": r.MODEL_CATALOG_SCHEMA,
    "CAPABILITIES_SCHEMA": r.CAPABILITIES_SCHEMA,
}

_BASELINE = DelegateBaseline(source_commit="1" * 40, tree="2" * 40, seed="seeded")


@pytest.mark.parametrize("name", sorted(ALL_SCHEMAS))
def test_every_published_schema_is_valid_and_carries_the_dialect(name):
    s = ALL_SCHEMAS[name]
    Draft202012Validator.check_schema(s)
    assert s["$schema"] == JSON_SCHEMA_DIALECT
    assert s["anyOf"][-1]["properties"]["ok"] == {"const": False}


@pytest.mark.parametrize("name", sorted(ALL_SCHEMAS))
def test_error_catalog_is_not_inlined_per_tool(name):
    assert "backend_auth_required" not in json.dumps(ALL_SCHEMAS[name])


def test_paid_tool_discriminators():
    assert r.PAID_TOOLS == (
        "amicus_consult",
        "amicus_review_changes",
        "amicus_adversarial_review",
        "amicus_delegate",
    )
    assert r.ConsultResult(summary="s", meta=Meta()).tool == "amicus_consult"
    assert (
        r.DelegateResult(summary="s", diff=None, baseline=_BASELINE, meta=Meta()).tool
        == "amicus_delegate"
    )
    review = r.ReviewResult(
        summary="s",
        verdict="pass",
        confidence="high",
        coverage=r.Coverage(status="complete"),
        meta=Meta(),
    )
    assert review.review_status == "completed"


def test_coverage_rejects_an_internally_inconsistent_disclosure():
    """#65: no construction path may publish a `complete` that omitted something, or counts
    that do not add up, because a client branches on these fields."""
    everything = r.Coverage(
        status="partial",
        untracked_files_detected=3,
        untracked_files_included=1,
        untracked_files_omitted=2,
        omission_reasons=[
            "untracked_omitted",
            "tree_changed_during_gather",
            "truncated",
            "redacted",
            "focused",
        ],
        redaction=r.RedactionSummary(
            withheld_paths=[".env"], masked_paths=["a.py"], inline_masks=2
        ),
    )
    assert everything.redaction is not None and everything.untracked_files_omitted == 2
    counts = {"untracked_files_detected": 0, "untracked_files_included": 0}
    for bad in (
        {"status": "complete", "omission_reasons": ["truncated"]},
        {"status": "partial"},
        {"status": "partial", "omission_reasons": ["not_a_reason"]},
        {"status": "partial", "omission_reasons": ["truncated", "truncated"]},
        {"status": "partial", "omission_reasons": ["redacted", "truncated"]},
        {"status": "complete", "untracked_files_detected": 1},
        {
            "status": "partial",
            "untracked_files_detected": 2,
            "untracked_files_included": 0,
            "untracked_files_omitted": 1,
            "omission_reasons": ["untracked_omitted"],
        },
        {
            "status": "complete",
            "untracked_files_detected": 0,
            "untracked_files_included": 1,
            "untracked_files_omitted": -1,
        },
        {
            **counts,
            "status": "partial",
            "untracked_files_omitted": 0,
            "omission_reasons": ["untracked_omitted"],
        },
        {
            "status": "complete",
            "untracked_files_detected": 1,
            "untracked_files_included": 0,
            "untracked_files_omitted": 1,
        },
        {"status": "partial", "omission_reasons": ["untracked_omitted"]},
        {"status": "partial", "omission_reasons": ["tree_changed_during_gather"]},
        {"status": "complete", "redaction": {"withheld_paths": [".env"]}},
    ):
        with pytest.raises(ValueError):
            r.Coverage(**bad)
    for bad in (
        {},
        {"withheld_paths": ["a.py"], "masked_paths": ["a.py"], "inline_masks": 1},
        {"masked_paths": ["a.py"], "inline_masks": 0},
        {"withheld_paths": [".env"], "inline_masks": 1},
    ):
        with pytest.raises(ValueError):
            r.RedactionSummary(**bad)


def test_job_started_follow_up_is_narrowed_to_the_one_action_it_carries():
    """A handle's follow_up is one of two narrowed actions, poll or fetch, and the schema
    says only those, instead of inlining the whole RepairStep enum on four tools (#41).
    `Repair` itself, which the error envelope uses, still spans the enum."""
    schema = r.JOB_STARTED_SCHEMA
    # Two correlated variants, never two independently widened literals: a running handle
    # polls, a terminal one fetches (#103), and no mismatched step/tool pair is admitted.
    variants = schema["anyOf"][0]["properties"]["follow_up"]["anyOf"]
    assert variants == [{"$ref": "#/$defs/JobFollowUp"}, {"$ref": "#/$defs/JobResultFollowUp"}]
    pairs = {}
    for name in ("JobFollowUp", "JobResultFollowUp"):
        props = schema["$defs"][name]["properties"]
        assert "enum" not in props["next_step"] and "enum" not in props["tool"]
        pairs[props["next_step"]["const"]] = props["tool"]["const"]
        # Required on the wire, not defaulted: the advertised handle must not admit a
        # follow_up with no action or tool.
        assert {"next_step", "tool", "arguments"} <= set(schema["$defs"][name]["required"])
    assert pairs == {
        "poll_job_status": "amicus_job_status",
        "fetch_job_result": "amicus_job_result",
    }
    with pytest.raises(ValueError):
        r.JobFollowUp(arguments={})  # ty: ignore[missing-argument]
    with pytest.raises(ValueError):
        r.JobFollowUp(next_step="retry_after_delay", tool="amicus_job_status", arguments={})  # ty: ignore[invalid-argument-type]
    for mismatched in (
        {"next_step": "poll_job_status", "tool": "amicus_job_result"},
        {"next_step": "fetch_job_result", "tool": "amicus_job_status"},
    ):
        for model in (r.JobFollowUp, r.JobResultFollowUp):
            with pytest.raises(ValueError):
                model(arguments={}, **mismatched)
    assert Repair(next_step="retry_after_delay").next_step == "retry_after_delay"
    assert Repair(next_step="fetch_job_result").next_step == "fetch_job_result"


def test_job_started_poll_hint_is_required_but_nullable():
    """A replayed keyed start can hand back a finished job, whose hint is null as it is on
    amicus_job_status (#101). Required, so every handle carries the key; nullable, so a
    terminal handle can say there is nothing left to wait for."""
    assert r.JobStarted.model_fields["poll_after_ms"].is_required()
    branch = r.JOB_STARTED_SCHEMA["anyOf"][0]
    assert "poll_after_ms" in branch["required"]
    prop = branch["properties"]["poll_after_ms"]
    validator = Draft202012Validator(prop)
    assert validator.is_valid(None) and validator.is_valid(1000)
    assert not validator.is_valid("1000")
    # The null's meaning is published, and is the one amicus_job_status publishes.
    assert "null on any terminal status" in prop["description"]
    status_prop = r.JOB_STATUS_SCHEMA["anyOf"][0]["properties"]["poll_after_ms"]
    assert status_prop["description"] == prop["description"]


def test_job_result_schema_is_an_opaque_union_over_the_paid_tools():
    branch = r.JOB_RESULT_SCHEMA["anyOf"][0]
    assert set(branch["properties"]["tool"]["enum"]) == set(r.PAID_TOOLS)
    assert r.JOB_RESULT_SCHEMA["$defs"] == {}
    # Every success envelope carries meta (SuccessBase), so the opaque branch requires it
    # and points at its schema, as every paid tool's own success branch does.
    assert branch["required"] == ["ok", "tool", "meta"]
    assert branch["properties"]["meta"] == publish.OPAQUE_META
    validator = Draft202012Validator(r.JOB_RESULT_SCHEMA)
    delivered = dump_success(r.ConsultResult(summary="s", meta=Meta(backend="codex")))
    assert validator.is_valid(delivered)
    assert not validator.is_valid({k: v for k, v in delivered.items() if k != "meta"})


def test_success_payloads_validate_against_their_schemas():
    meta = Meta(backend="codex")
    cases = [
        (r.CONSULT_RESULT_SCHEMA, r.ConsultResult(summary="s", meta=meta)),
        (
            r.REVIEW_RESULT_SCHEMA,
            r.ReviewResult(
                summary="s",
                verdict="concerns",
                confidence="low",
                coverage=r.Coverage(status="complete"),
                meta=meta,
            ),
        ),
        (
            r.ADVERSARIAL_RESULT_SCHEMA,
            r.AdversarialReviewResult(
                summary="s",
                verdict="fail",
                confidence="high",
                coverage=r.Coverage(status="complete"),
                meta=meta,
            ),
        ),
        (
            r.DELEGATE_RESULT_SCHEMA,
            r.DelegateResult(summary="s", diff="d", baseline=_BASELINE, meta=meta),
        ),
        (
            r.JOB_STARTED_SCHEMA,
            r.JobStarted(
                job_id="a" * 32,
                backend="codex",
                kind="amicus_consult",
                started_at="2026-09-04T00:00:00Z",
                deadline_seconds=1800,
                poll_after_ms=1000,
                expires_at=None,
                follow_up=r.JobFollowUp(
                    next_step="poll_job_status",
                    tool="amicus_job_status",
                    arguments={"job_id": "a" * 32},
                ),
                meta=meta,
            ),
        ),
    ]
    adv = r.AdversarialReviewResult(
        summary="s",
        verdict="fail",
        confidence="high",
        coverage=r.Coverage(status="complete"),
        meta=meta,
    )
    assert adv.review_status == "completed" and adv.context_summary is None
    not_run = r.AdversarialReviewResult(
        summary="s",
        verdict="unknown",
        confidence="unknown",
        review_status="not_run",
        context_summary=ContextSummary(files_changed=0),
        coverage=r.Coverage(status="complete"),
        meta=meta,
    )
    assert not_run.review_status == "not_run"
    # Both adversarial shapes (completed, and the zero-spend not_run with a context summary)
    # must validate against the advertised schema, not only the default one above.
    cases.append((r.ADVERSARIAL_RESULT_SCHEMA, not_run))
    for schema, model in cases:
        Draft202012Validator(schema).validate(model.model_dump(mode="json"))


def test_capabilities_schema_opaques_tool_details_and_keeps_error_codes_required():
    props = r.CAPABILITIES_SCHEMA["anyOf"][0]["properties"]
    assert props["tool_details"]["type"] == "array"
    assert "capabilities-result" in props["tool_details"]["description"]
    assert "error_codes" in r.CAPABILITIES_SCHEMA["anyOf"][0]["required"]
    assert "ToolCapability" in r.CAPABILITIES_RESULT_SCHEMA["$defs"]


def test_backends_result_shape():
    entry = r.BackendEntry(
        id="codex",
        display_name="Codex",
        enabled=True,
        available=False,
        features=[],
        effects=r.EffectsInfo(paid_calls_destructive=False, job_reads_read_only=True),
        options=[],
    )
    res = r.BackendsResult(
        backends=[entry], unavailable=[], env_warnings=[], config_errors=[], omitted_fields=[]
    )
    assert res.ok is True and res.backends[0].status is None
