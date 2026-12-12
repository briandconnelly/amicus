"""Canonical snapshot of the DELIVERED (wire) success-envelope surface (ported from
codex-in-claude #334/#400). Rendered by driving the REAL chokepoint,
`jobs.delivery.finished_job_envelope`, so the fixture stays blind to nothing the wiring does.
Representative metas populate their producible optionals (a null optional is already absent
on the wire, so a regression deleting a populated key must have somewhere to show); the
no-changes delegate stays sparse so the omission itself remains visible."""

from __future__ import annotations

import json
from typing import Any

from amicus import backends
from amicus.errors import make_error, serialize_error
from amicus.jobs import lifecycle, lookup
from amicus.jobs.delivery import (
    attach_consume_disposition,
    attach_diff_export,
    finished_job_envelope,
)
from amicus.jobs.export import DiffExport
from amicus.jobs.store import DiscardOutcome
from amicus.orchestration.workspace import workspace_warning_for
from amicus.request import RunSpec
from amicus.schemas.envelope import (
    ContextSummary,
    DelegateBaseline,
    ErrorResult,
    InstructionsFingerprint,
    Meta,
    PartialWork,
    ToolDeprecation,
    Usage,
    dump_success,
    slim_meta,
)
from amicus.schemas.fingerprint import FINGERPRINT, RESULT_FORMAT
from amicus.schemas.results import (
    AdversarialReviewResult,
    ConsultResult,
    Coverage,
    DelegateResult,
    FindingsDiagnostics,
    JobListResult,
    ListDiagnostics,
    ListsDiagnostics,
    RawResponse,
    ReviewResult,
)

_FINGERPRINT_SENTINEL = "<fingerprint>"
_VERSION_SENTINEL = "0.0.0"
_REQUEST_ID_SENTINEL = "0" * 32
_JOB_ID_SENTINEL = "0" * 32


# A fixed delegate baseline (#616): literals, so the snapshot never depends on a real repo.
_BASELINE = DelegateBaseline(source_commit="1" * 40, tree="2" * 40, seed="seeded")


def _meta(*, backend: str = "codex", **optional: Any) -> Meta:
    meta = Meta(backend=backend, cwd="/repo", timeout_seconds=1, elapsed_ms=1, **optional)
    meta.fingerprint = _FINGERPRINT_SENTINEL
    meta.server_version = _VERSION_SENTINEL
    meta.request_id = _REQUEST_ID_SENTINEL
    return meta


def _pinned(meta: Meta) -> Meta:
    """A real builder's meta with the release variables pinned as `_meta` pins them."""
    meta.fingerprint = _FINGERPRINT_SENTINEL
    meta.server_version = _VERSION_SENTINEL
    meta.request_id = _REQUEST_ID_SENTINEL
    return meta


def _populated(**extra: Any) -> Meta:
    fields: dict[str, Any] = {
        "workspace_source": "param",
        "roots_source": "client",
        "model": "a-model",
        "reasoning_effort": "high",
        "instructions_append": InstructionsFingerprint(sha256="a" * 64, bytes=5),
        "command_exit_code": 0,  # a POPULATED FALSY optional: slimming keys on `is None`
        "session_id": "sess-1",
        "usage": Usage(input_tokens=4, output_tokens=2, total_tokens=6, cached_input_tokens=3),
        "backend_details": {"isolation": "inherit"},
    }
    fields.update(extra)
    return _meta(**fields)


def _raw() -> RawResponse:
    return RawResponse(text="RAW MODEL TEXT", session_id="sess-1", model="a-model")


def _stored_envelopes() -> dict[str, dict[str, Any]]:
    return {
        "consult": dump_success(ConsultResult(summary="s", raw_response=_raw(), meta=_populated())),
        "review": dump_success(
            ReviewResult(
                summary="s",
                verdict="pass",
                confidence="high",
                review_status="completed",
                context_summary=ContextSummary(files_changed=1, lines_added=2, lines_removed=3),
                coverage=Coverage(
                    status="complete",
                    untracked_files_detected=0,
                    untracked_files_included=0,
                    untracked_files_omitted=0,
                ),
                raw_response=_raw(),
                meta=_populated(
                    context_summary=ContextSummary(files_changed=1, lines_added=2, lines_removed=3)
                ),
            )
        ),
        "adversarial": dump_success(
            AdversarialReviewResult(
                summary="s",
                verdict="concerns",
                confidence="medium",
                review_status="completed",
                context_summary=ContextSummary(files_changed=1, lines_added=2, lines_removed=3),
                coverage=Coverage(
                    status="complete",
                    untracked_files_detected=0,
                    untracked_files_included=0,
                    untracked_files_omitted=0,
                ),
                raw_response=_raw(),
                meta=_populated(
                    context_summary=ContextSummary(files_changed=1, lines_added=2, lines_removed=3),
                    backend_details={
                        "config_mode": "inherit",
                        "access": "toolless",
                        "max_budget_usd": 1.0,
                    },
                ),
            )
        ),
        # A review whose answer could not be read (#139): nothing parsed, both diagnostics
        # non-null, and the answer itself only in raw_response.text.
        "review_unstructured": dump_success(
            ReviewResult(
                summary="s",
                verdict="unknown",
                confidence="unknown",
                review_status="unstructured",
                coverage=Coverage(status="complete"),
                findings_diagnostics=FindingsDiagnostics(reasons=["missing_findings"]),
                lists_diagnostics=ListsDiagnostics(
                    questions=ListDiagnostics(reasons=["missing_member"]),
                    assumptions=ListDiagnostics(reasons=["missing_member"]),
                    next_steps=ListDiagnostics(reasons=["missing_member"]),
                ),
                raw_response=_raw(),
                meta=_populated(),
            )
        ),
        # The states the branch review cannot hold at once: a cwd-resolved workspace and a
        # truncated diff, so every producible optional is populated SOMEWHERE.
        "review_commit_truncated": dump_success(
            ReviewResult(
                summary="s",
                verdict="unknown",
                confidence="low",
                review_status="completed",
                coverage=Coverage(status="partial", omission_reasons=["truncated", "redacted"]),
                raw_response=_raw(),
                meta=_populated(
                    workspace_source="cwd",
                    workspace_warning=workspace_warning_for("cwd", "/repo"),
                    truncated=True,
                    truncation_hint="diff exceeded the byte cap; narrow the scope with paths",
                    redacted_paths=[".env"],
                    security_warnings=["baseline warning"],
                    compat_warnings=["--model"],
                    # A deprecated backend's run (#423): the chokepoint attaches the
                    # delivery-only `deprecation`, so it is populated on the wire too. No
                    # shipped backend is deprecated, so build_snapshot registers this one.
                    backend=_DEPRECATED_EXAMPLE,
                ),
            )
        ),
        "delegate_no_changes": dump_success(
            DelegateResult(
                summary="s", diff=None, baseline=_BASELINE, raw_response=_raw(), meta=_meta()
            )
        ),
        # A delegate whose only change is binary (#683): the diff is null, and the omission
        # rides meta, so `omitted_paths` is populated on the wire.
        "delegate_binary_omitted": dump_success(
            DelegateResult(
                summary="s",
                diff=None,
                diffstat="1 file changed, 0 insertions(+), 0 deletions(-)",
                baseline=_BASELINE,
                raw_response=_raw(),
                meta=_populated(
                    truncated=True,
                    truncation_hint="the patch is incomplete: 1 binary change cannot be carried",
                    omitted_paths=["logo.png"],
                ),
            )
        ),
    }


_KIND_BY_NAME = {
    "consult": "consult",
    "review": "review_changes",
    "adversarial": "adversarial_review",
    "review_unstructured": "review_changes",
    "review_commit_truncated": "review_changes",
    "delegate_no_changes": "delegate",
    "delegate_binary_omitted": "delegate",
}


def _deliver(stored: dict[str, Any], name: str, detail: str) -> dict[str, Any]:
    rec = {"status": "done", "extra": {"result_format": RESULT_FORMAT}}
    envelope, delivered = finished_job_envelope(
        rec,
        json.loads(json.dumps(stored)),
        _JOB_ID_SENTINEL,
        _KIND_BY_NAME[name],
        _meta(),
        detail,
        None,
    )
    if not delivered:
        raise AssertionError(f"{name}: the chokepoint refused to deliver the payload")
    if envelope["meta"].get("fingerprint") != FINGERPRINT:
        raise AssertionError(f"{name}: the chokepoint did not stamp meta.fingerprint")
    envelope["meta"]["fingerprint"] = _FINGERPRINT_SENTINEL
    return envelope


# A four-minute-old running record. It carries a stale 10000 hint, the value the store
# wrote for such a job before #118 raised its ceiling; the pinned job_running
# retry_after_ms is recomputed from elapsed_ms, so it is 30000 either way (#95).
_LONG_RUNNING_ELAPSED_MS = 240_000
# result_format the chokepoint reads today; a stored record claiming a DIFFERENT value
# (never None, never the current one) is what makes `_unreadable` report
# job_result_incompatible instead of internal_error.
_INCOMPATIBLE_RESULT_FORMAT = RESULT_FORMAT + 1


def _lifecycle_envelope(
    rec: dict[str, Any],
    payload: dict[str, Any] | None,
    kind: str,
    workspace_root: str | None = None,
) -> dict[str, Any]:
    # The meta the job tools themselves build for a lifecycle-generated envelope (#447).
    meta = _pinned(lookup.job_meta("/repo", "param", "client", backend="codex", kind=kind))
    envelope, _delivered = finished_job_envelope(
        rec, payload, _JOB_ID_SENTINEL, kind, meta, "summary", workspace_root
    )
    if envelope["meta"].get("fingerprint") == FINGERPRINT:
        envelope["meta"]["fingerprint"] = _FINGERPRINT_SENTINEL
    return envelope


def _lifecycle_envelopes() -> dict[str, dict[str, Any]]:
    """The non-`done`-success outcomes `finished_job_envelope` produces: the four
    still-in-flight/terminal-without-a-result states, a `done` record whose stored
    payload IS an error envelope (passthrough), and a `done` record whose payload
    fails its kind's schema under a result_format the chokepoint no longer reads."""
    running = _lifecycle_envelope(
        {"status": "running", "elapsed_ms": _LONG_RUNNING_ELAPSED_MS, "poll_after_ms": 10000},
        None,
        "consult",
        workspace_root="/repo",
    )
    cancelled = _lifecycle_envelope({"status": "cancelled"}, None, "consult")
    timeout = _lifecycle_envelope({"status": "timeout"}, None, "consult")
    failed = _lifecycle_envelope({"status": "failed"}, None, "consult")

    stored_error = serialize_error(
        ErrorResult(
            error=make_error("nonzero_exit", "the backend command exited nonzero", backend="codex"),
            meta=_meta(),
        )
    )
    done_error = _lifecycle_envelope(
        {"status": "done", "extra": {"result_format": RESULT_FORMAT}},
        json.loads(json.dumps(stored_error)),
        "consult",
    )

    mismatched_payload = dump_success(ConsultResult(summary="s", raw_response=_raw(), meta=_meta()))
    done_incompatible = _lifecycle_envelope(
        {"status": "done", "extra": {"result_format": _INCOMPATIBLE_RESULT_FORMAT}},
        json.loads(json.dumps(mismatched_payload)),
        "review_changes",
    )

    return {
        "running": running,
        "cancelled": cancelled,
        "timeout": timeout,
        "failed": failed,
        "done_error": done_error,
        "done_incompatible": done_incompatible,
    }


def _consumed() -> dict[str, Any]:
    """The `meta.consume` amicus_job_consume_result adds to a delivered envelope, one per
    discard outcome, built by the helper the tool itself calls (#44)."""
    delivered = _deliver(_stored_envelopes()["consult"], "consult", "summary")
    return {
        outcome.value: attach_consume_disposition(
            json.loads(json.dumps(delivered)), outcome, _JOB_ID_SENTINEL, "/repo"
        )["meta"]["consume"]
        for outcome in DiscardOutcome
    }


_EXPORT_DIFF = "diff --git a/b.py b/b.py\n+x = 1\n"
_EXPORT_SENTINEL = DiffExport(path="/scratch/delegate.patch", bytes=32, sha256="0" * 64)


def _exported() -> dict[str, Any]:
    """What amicus_job_export_diff returns (#556): a delegate success and a stopped run's
    `partial`, each delivered by the chokepoint and then given `meta.diff_export` by the
    helper the tool itself calls, with the exported diff nulled."""
    done = {"status": "done", "extra": {"result_format": RESULT_FORMAT}}
    success = dump_success(
        DelegateResult(
            summary="s",
            diff=_EXPORT_DIFF,
            diffstat="1 file changed, 1 insertion(+)",
            baseline=_BASELINE,
            raw_response=_raw(),
            meta=_populated(),
        )
    )
    partial = serialize_error(
        ErrorResult(
            error=make_error("timeout", "the run passed its deadline", backend="codex"),
            meta=_meta(),
            partial=PartialWork(
                baseline=_BASELINE,
                diff=_EXPORT_DIFF,
                diffstat="1 file changed, 1 insertion(+)",
            ),
        )
    )
    return {
        "diff": attach_diff_export(
            _lifecycle_envelope(done, json.loads(json.dumps(success)), "delegate"),
            _EXPORT_SENTINEL,
            "diff",
        ),
        "partial": attach_diff_export(
            _lifecycle_envelope(done, json.loads(json.dumps(partial)), "delegate"),
            _EXPORT_SENTINEL,
            "partial",
        ),
    }


_STARTED_AT = "1970-01-01T00:00:00+00:00"
_EXPIRES_AT = "1970-01-02T00:00:00+00:00"


def _spec() -> RunSpec:
    return RunSpec(
        backend="codex",
        kind="consult",
        tool="amicus_consult_async",
        cwd="/repo",
        workspace_source="param",
        roots_source="client",
        host_name="Host",
        timeout_seconds=1800,
    )


def _row(**overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "job_id": _JOB_ID_SENTINEL,
        "kind": "consult",
        "status": "running",
        "started_at": _STARTED_AT,
        "elapsed_ms": 1,
        "deadline_seconds": 1800,
        "expires_at": None,
        "result_available": False,
        "result_ok": None,
        "poll_after_ms": 1000,
        "cleanup_warnings": [],
        "extra": {
            "result_format": RESULT_FORMAT,
            "backend": "codex",
            "tool": "amicus_consult_async",
        },
    }
    row.update(overrides)
    return row


def _handle_meta() -> Meta:
    # `_meta` fixes timeout_seconds=1 itself (a duplicate keyword would raise); the
    # handle's deadline rides JobStarted.deadline_seconds, not the meta.
    return _meta(workspace_source="param", roots_source="client")


def _job_meta() -> Meta:
    # amicus_job_status's own builder, so the golden cannot keep a field it dropped (#447).
    return _pinned(lookup.job_meta("/repo", "param", "client", backend="codex", kind="consult"))


def _handles() -> dict[str, Any]:
    ws = lookup.workspace_of("/repo", "param")
    started = lifecycle.job_started_handle(
        _JOB_ID_SENTINEL,
        spec=_spec(),
        status="running",
        started_at=_STARTED_AT,
        deadline=1800,
        expires_at=None,
        meta=_handle_meta(),
    )
    replayed = lifecycle.mark_replayed(
        lifecycle.job_started_handle(
            _JOB_ID_SENTINEL,
            spec=_spec(),
            status="done",
            started_at=_STARTED_AT,
            deadline=1800,
            expires_at=_EXPIRES_AT,
            meta=_handle_meta(),
            poll_after_ms=None,
            task_id="task-0",
        )
    )
    running = lookup.status_model(_row(), ws, None, _job_meta())
    cancelled = lookup.status_model(
        _row(
            status="cancelled",
            cleanup_warnings=["/tmp/amicus-wt-leftover"],
            expires_at=_EXPIRES_AT,
        ),
        ws,
        "task-0",
        _job_meta(),
    )
    listed = JobListResult(
        jobs=[
            lookup.summary_model(
                _row(status="done", result_available=True, result_ok=True, expires_at=_EXPIRES_AT),
                "task-0",
            ),
            lookup.summary_model(_row(), None),
        ],
        workspace=ws,
        has_more=True,
        next_cursor=f"1700000000.0:{_JOB_ID_SENTINEL}",
        truncated=True,
        truncation_hint=(
            "showing the 2 newest of more matching jobs; pass next_cursor as `cursor` with the "
            "same filters for the next page, or narrow with `status`, `backend` or `task_id`"
        ),
        meta=_handle_meta(),
    ).model_dump(mode="json")
    # The builders dump the full model; on the wire the guard (`tools._guard.as_tool_result`)
    # slims every success envelope's meta, so the snapshot applies the same function (#47).
    return {
        name: slim_meta(env)
        for name, env in {
            "job_started": started,
            "job_started_replayed": replayed,
            "job_status_running": running,
            "job_status_cancelled": cancelled,
            "job_list": listed,
        }.items()
    }


# A synthetic backend inside its deprecation window, registered only while the snapshot is
# built, so `meta.deprecation` stays populated now that no shipped backend is deprecated.
_DEPRECATED_EXAMPLE = "retired"
_DEPRECATED_EXAMPLE_MARKER = ToolDeprecation(
    since="0.0.0",
    removal_at_or_after="0.0.1",
    replaced_by="pi",
    migration='Pass backend: "pi".',
)


def build_snapshot() -> dict[str, Any]:
    table = backends.DEPRECATED_BACKENDS
    table[_DEPRECATED_EXAMPLE] = _DEPRECATED_EXAMPLE_MARKER
    try:
        return _build_snapshot()
    finally:
        del table[_DEPRECATED_EXAMPLE]


def _build_snapshot() -> dict[str, Any]:
    stored = _stored_envelopes()
    return {
        "delivered": {
            detail: {name: _deliver(env, name, detail) for name, env in stored.items()}
            for detail in ("summary", "full")
        },
        "omitted_meta_keys": {
            name: sorted(set(env["meta"]) - set(_deliver(env, name, "summary")["meta"]))
            for name, env in stored.items()
        },
        "lifecycle": _lifecycle_envelopes(),
        "consumed": _consumed(),
        "exported": _exported(),
        "handles": _handles(),
    }


def render() -> str:
    return json.dumps(build_snapshot(), indent=2, sort_keys=True, ensure_ascii=False) + "\n"


if __name__ == "__main__":  # pragma: no cover
    import sys

    sys.stdout.write(render())
