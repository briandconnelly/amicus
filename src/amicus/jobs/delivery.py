"""The single delivery chokepoint every reader of a stored result shares (the sync await
now, the M2 amicus_job_result/consume paths later), so their wire shapes cannot diverge.
Ported from codex-in-claude `_finished_job_envelope` and friends."""

from __future__ import annotations

import unicodedata
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ValidationError

from amicus.backends import backend_deprecation
from amicus.errors import complete_lookup, error_envelope, serialize_error
from amicus.jobs.polling import job_status_arguments, poll_hint_ms
from amicus.orchestration.finalize import sanitize_finding, sanitize_prose_value
from amicus.schemas.codes import BACKEND_IDS
from amicus.schemas.envelope import (
    ConsumeDisposition,
    DiffExportInfo,
    ErrorResult,
    Repair,
    slim_meta,
)
from amicus.schemas.fingerprint import FINGERPRINT, RESULT_FORMAT
from amicus.schemas.results import (
    AdversarialReviewResult,
    ConsultResult,
    DelegateResult,
    ReviewResult,
)
from amicus.sdk.core import redaction

if TYPE_CHECKING:  # pragma: no cover
    from amicus.jobs.export import DiffExport
    from amicus.plugin import BackendPlugin
    from amicus.schemas.envelope import Meta

JOB_RESULT_MODELS: dict[str, type[BaseModel]] = {
    "consult": ConsultResult,
    "review_changes": ReviewResult,
    "adversarial_review": AdversarialReviewResult,
    "delegate": DelegateResult,
}
STATE_TO_ERROR: dict[str, tuple[str, str]] = {
    "running": ("job_running", "The job is still running."),
    "cancelled": ("job_cancelled", "The job was cancelled."),
    "timeout": ("job_timeout", "The job exceeded its wall-clock deadline and was stopped."),
    "failed": ("job_failed", "The job failed without producing a result."),
}
_STORED_PRESENTATION_KEYS = ("summary", "findings", "questions", "next_steps", "assumptions")


def apply_detail(envelope: dict[str, Any], detail: str) -> dict[str, Any]:
    """summary nulls raw_response.text; full keeps it; errors pass through. An unstructured
    review keeps it at either detail: its summary is fixed text that describes nothing, so
    the raw text is the whole result and nulling it would deliver an empty success and, on
    a consume, delete the only copy (#306). Mutates."""
    if detail == "full" or envelope.get("ok") is not True:
        return envelope
    if envelope.get("review_status") == "unstructured":
        return envelope
    raw = envelope.get("raw_response")
    if isinstance(raw, dict):
        raw["text"] = None
    return envelope


def _has_control_char(text: str) -> bool:
    return any(unicodedata.category(c) == "Cc" for c in text)


def _tree_has_control_char(value: object) -> bool:
    if isinstance(value, str):
        return _has_control_char(value)
    if isinstance(value, list):
        return any(_tree_has_control_char(v) for v in value)
    if isinstance(value, dict):
        return any(_tree_has_control_char(v) for v in value.values())
    return False


def _sanitize_stored_presentation(payload: dict[str, Any]) -> dict[str, Any]:
    for key in _STORED_PRESENTATION_KEYS:
        value = payload.get(key)
        if value is not None and _tree_has_control_char(value):
            payload[key] = (
                [sanitize_finding(f) for f in value]
                if key == "findings" and isinstance(value, list)
                else sanitize_prose_value(value)
            )
    return payload


def _stored_result_format(rec: dict[str, Any]) -> int | None:
    extra = rec.get("extra")
    value = extra.get("result_format") if isinstance(extra, dict) else None
    return value if type(value) is int and value >= 1 else None


def _corrupt(detail: str, meta: Meta) -> dict[str, Any]:
    # Never temporary (#277): result.json and meta.json are each written atomically and
    # this one parsed, so a re-read, including the one a same-key sync replay makes, reads
    # the same record and this release fails it the same way. A same-key _async replay
    # hands back the finished job, whose result then fails again. A transient read never
    # reaches here: `_read_envelope` returns None for it.
    return error_envelope(
        "internal_error",
        f"job result could not be returned: {redaction.sanitize_echo_prose(detail)}"[:300],
        meta,
        temporary=False,
        repair_next_step="start_new_job",
        repair_alternative=(
            "Reading this job's result again returns this same error, and so does repeating "
            "a sync call under the same idempotency_key; repeating an _async call under it "
            "hands back this finished job, whose result fails the same way. Start a new job, "
            "with a new idempotency_key if the call passed one; if this persists, run "
            "amicus_backends and check the server logs. A consume keeps this record, and until "
            "AMICUS_JOB_TTL expires it, it holds a slot of the per-workspace job cap that no "
            "fetch or consume frees."
        ),
    )


def _corrupt_record(
    subject: str,
    meta: Meta,
    *,
    plugin: BackendPlugin | None,
    signalled: bool,
    unsent_cancel: bool,
) -> dict[str, Any]:
    """The envelope for ``MetaCorrupt`` (#695): a job record that was read and is not
    one. Never temporary and with no call to repeat, since meta.json is published
    atomically and this one was read whole, so every read returns this until the file is
    repaired or the record expires (``JobStore._corrupt_expired``). Not ``_corrupt``
    either: that reports a result amicus could not return and says to start a new job,
    which this must not, because the result may be intact beside a record amicus cannot
    interpret. Says nothing about what the file holds, and, for a cancel that reached no
    worker, nothing about whether one was signalled: the read before the cancel can itself
    have stopped an overrun whose record then read corrupt."""
    worker = (
        " The worker was stopped before the record was found corrupt."
        if signalled
        else (
            " The worker's state is unknown: amicus cannot cancel a job whose record it "
            "cannot interpret."
            if unsent_cancel
            else ""
        )
    )
    return error_envelope(
        "internal_error",
        f"{subject}: its job record exists but is corrupt (it was read and is not a valid "
        f"job record). Its state could not be determined and the record is kept.{worker}",
        meta,
        plugin=plugin,
        temporary=False,
        repair_tool=None,
        repair_alternative=(
            "Repeating this call returns this same error until the record is repaired or "
            "expires: it is not a transient read failure. Nothing was deleted, and a result "
            "the job produced may still be on disk beside the record, so this is not evidence that "
            "the job failed. The cap never evicts the record, which holds one of the "
            "per-workspace job cap's slots until amicus removes it: AMICUS_JOB_TTL after "
            "its files last changed if the job published a result, and a job's maximum "
            "run time later still if it did not. An operator can repair it, or remove its "
            "directory under AMICUS_STATE_DIR, sooner. If amicus wrote that record, report "
            "a bug."
        ),
    )


# How soon a reader may retry after a stored result could not be read (#280): the causes
# amicus can name (EMFILE, EIO, a permission blip) clear in moments or not at all, so a
# short fixed delay beats echoing a terminal record's poll hint, which assumes a running job.
RESULT_READ_RETRY_MS = 1000


def unreadable_result_envelope(
    meta: Meta,
    *,
    tool: str,
    next_step: str,
    arguments: dict[str, Any],
    job_id: str | None,
    errno: int | None,
    plugin: BackendPlugin | None = None,
    signalled: bool = False,
    record: bool = False,
    unsent_cancel: bool = False,
    corrupt: bool = False,
) -> dict[str, Any]:
    """The envelope for ``ResultUnreadable`` (#280): a stored result exists but could not
    be read just now. Temporary, with a repair naming the FREE read to repeat (``tool``
    with ``arguments``), because the one thing a caller must not do is what ``job_failed``'s
    repair tells it: start a new paid job for a result that is still there. Never
    ``_corrupt`` (#277): that one parsed and fails the same way on every re-read; this one
    did not parse because it could not be opened, and the identical read can succeed.
    ``signalled`` is for a cancel whose worker was stopped before the read failed; it
    promises no outcome, because an unreadable file may still parse as no result.
    ``record`` is for a job record (meta.json) that could not be read (#530): there may be
    no result yet, the reaper skips the record until it reads back, and, for a cancel that
    was not ``signalled`` (``unsent_cancel``), the worker's state is unknown and nothing
    was sent to it, so the repair is the cancel itself.
    ``corrupt`` is for a job record that was read and is not one (#695): the same in what
    it preserves, and the opposite in what it advises, because no re-read helps."""
    if job_id is not None:
        meta.job_id = job_id
    subject = f"job {job_id}" if job_id is not None else "a job record in this workspace"
    if corrupt:
        return _corrupt_record(
            subject, meta, plugin=plugin, signalled=signalled, unsent_cancel=unsent_cancel
        )
    cause = (
        f"a transient storage error, errno {errno}"
        if errno is not None
        else ("a transient storage error")
    )
    stopped = (
        " The worker is stopped, so no further cancel is needed; its outcome is read once "
        "the file reads back."
        if signalled
        else (
            " The worker's state is unknown and it was not signalled; retry the cancel."
            if unsent_cancel
            else ""
        )
    )
    what = "its job record" if record else "its stored result"
    retention = (
        "The record is kept and holds a slot of the per-workspace job cap while it cannot "
        "be read; its expiry under AMICUS_JOB_TTL is evaluated once it reads back."
        if record
        else "The record stays until AMICUS_JOB_TTL expires it and holds a slot of the "
        "per-workspace job cap meanwhile; a consume keeps it."
    )
    state = "Its state could not be determined" if record else "The job is not failed"
    return error_envelope(
        "internal_error",
        f"{subject}: {what} exists but could not be read ({cause}). {state} "
        f"and the record is kept; do not start a new job.{stopped}",
        meta,
        plugin=plugin,
        temporary=True,
        retry_after_ms=RESULT_READ_RETRY_MS,
        repair_next_step=next_step,
        repair_tool=tool,
        repair_arguments=arguments,
        repair_alternative=(
            f"Retry {tool} with these arguments after retry_after_ms; it is free and reads "
            "the same record. If this persists, the file is unreadable to this server "
            "(permissions, a full descriptor table, a failing disk): fix that, then retry. "
            + retention
        ),
    )


def _unreadable(
    detail: str, rec: dict[str, Any], payload: dict[str, Any], meta: Meta
) -> dict[str, Any]:
    fmt = _stored_result_format(rec)
    if fmt == RESULT_FORMAT:
        return _corrupt(detail, meta)
    stored_meta = payload.get("meta")
    version = stored_meta.get("server_version") if isinstance(stored_meta, dict) else None
    recorded = f"result_format {fmt}" if fmt is not None else "no recorded result_format"
    provenance = f"{recorded}; this release reads {RESULT_FORMAT}"
    if isinstance(version, str) and version:
        provenance += f", producer server_version {version}"
    message = (
        f"stored job result was written under a different result format ({provenance}): {detail}"
    )
    return error_envelope(
        "job_result_incompatible", redaction.sanitize_echo_prose(message)[:500], meta
    )


def _validate_success(
    payload: dict[str, Any], kind: str, rec: dict[str, Any], meta: Meta
) -> dict[str, Any]:
    model = JOB_RESULT_MODELS.get(kind)
    if model is None:
        return _unreadable(f"unknown job kind {kind!r}", rec, payload, meta)
    try:
        # Strict mode: lax validation would coerce e.g. meta.elapsed_ms: "1" and the
        # original string-valued payload would then be delivered in violation of the
        # published wire schema. The stored payload is a dump_success JSON dump, so
        # strict mode accepts every genuine record.
        model.model_validate(payload, strict=True)
    except ValidationError as exc:
        return _unreadable(
            f"stored {kind} result did not match its schema: {exc}", rec, payload, meta
        )
    return payload


# discard outcomes after which the record is gone and a repeat call is job_not_found.
_RECORD_GONE = frozenset({"removed", "missing"})
# The terminal states with no stored envelope: a consume returns their terminal error and
# deletes the record (#126).
TERMINAL_ERROR_STATES = frozenset({"failed", "cancelled", "timeout"})
CONSUME_FOLLOW_UP = (
    "The record may remain. amicus_job_status on this job shows what is left: job_not_found "
    "means the store no longer serves it; done, failed, cancelled or timeout means a retried "
    "consume returns what the record now holds and deletes it only if it can. It keeps a done "
    "result that does not read back, and a failed job it cannot prove final, which keeps "
    "returning state_changed, so stop retrying either: it stays until a later job call finds "
    "it expired, and the per-workspace cap may evict it sooner."
)


def consumable_state(state: str, delivered: bool) -> str | None:
    """The state a consume may delete the record in, or None when it must keep it: a done
    record only once its stored envelope was delivered, since a corrupt or incompatible one
    is kept, and a terminal-error record, whose error needs no stored envelope (#126)."""
    if delivered:
        return "done"
    return state if state in TERMINAL_ERROR_STATES else None


def attach_consume_disposition(
    envelope: dict[str, Any], outcome: str, job_id: str, workspace_root: str | None
) -> dict[str, Any]:
    """Set `meta.consume` on a consumed envelope from the store's discard outcome, so a
    failed delete is reported rather than hidden behind plain success (#44). Mutates."""
    disposition: dict[str, Any] = {"discard_outcome": str(outcome)}
    if str(outcome) not in _RECORD_GONE:
        disposition["follow_up"] = {
            "next_step": "inspect_and_retry",
            "tool": "amicus_job_status",
            "arguments": job_status_arguments(job_id, workspace_root),
            "alternative": CONSUME_FOLLOW_UP,
        }
    envelope["meta"]["consume"] = ConsumeDisposition.model_validate(disposition).model_dump(
        mode="json", exclude_none=True
    )
    return envelope


ExportSource = Literal["diff", "partial"]


def exportable_diff(envelope: dict[str, Any]) -> tuple[str, ExportSource] | None:
    """The diff a delivered delegate envelope carries, and where: a success's `diff`, or a
    stopped run's `partial.diff` on its error (#556). None when it carries no diff."""
    if envelope.get("ok") is True:
        diff = envelope.get("diff")
        return (diff, "diff") if isinstance(diff, str) and diff else None
    partial = envelope.get("partial")
    diff = partial.get("diff") if isinstance(partial, dict) else None
    return (diff, "partial") if isinstance(diff, str) and diff else None


def attach_diff_export(
    envelope: dict[str, Any], export: DiffExport, source: ExportSource
) -> dict[str, Any]:
    """Null the exported diff on a delivered envelope and set `meta.diff_export` to the file
    that now holds it (#556, ADR 0054). Delivery-only, like `consume`: `Meta` excludes the
    field from every dump, so it is never stored. `diffstat`, `meta.truncated` and
    `meta.redacted_paths` are kept as stored. Mutates."""
    if source == "diff":
        envelope["diff"] = None
    else:
        envelope["partial"]["diff"] = None
    envelope["meta"]["diff_export"] = DiffExportInfo(
        path=export.path, bytes=export.bytes, sha256=export.sha256, source=source
    ).model_dump(mode="json")
    return envelope


def attach_backend_deprecation(envelope: dict[str, Any]) -> dict[str, Any]:
    """Set `meta.deprecation` on a delivered envelope, success or error, from its
    `meta.backend` (#423), and drop any value that is not this server's own. Delivery-only,
    like `consume`: `Meta` excludes the field from every dump, so it is never stored, and
    the marker states the deprecation as the server DELIVERING the result sees it, not the
    one that stored it. Every tool result passes through here at the guard
    (`tools._guard.as_tool_result`), and a stored result again at `finished_job_envelope`;
    a second pass sets the same value. Mutates."""
    meta = envelope.get("meta")
    if not isinstance(meta, dict):
        return envelope
    meta.pop("deprecation", None)
    backend = meta.get("backend")
    marker = backend_deprecation(backend) if isinstance(backend, str) else None
    if marker is not None:
        # All four fields, a null `replaced_by` included, as the amicus_backends entry has.
        meta["deprecation"] = marker.model_dump(mode="json")
    return envelope


def _reconcile_stored_repair(repair: Repair, backend: str | None) -> None:
    """Make a stored error's repair callable on THIS server (#423). A record written before
    a backend was removed can name it in its repair arguments, and that call would now fail
    as invalid_arguments. A lookup repair is completed by the same policy a live error uses
    (`complete_lookup`); any other repair naming a backend outside the enum loses its call
    and stays symbolic. Delivery-only: the stored record is unchanged. Mutates."""
    tool, arguments = complete_lookup(repair.tool, repair.arguments, backend)
    named = (arguments or {}).get("backend")
    if named is not None and named not in BACKEND_IDS:
        tool, arguments = None, None
    repair.tool, repair.arguments = tool, arguments


def finished_job_envelope(
    rec: dict[str, Any],
    payload: dict[str, Any] | None,
    job_id: str,
    kind: str,
    meta: Meta,
    detail: str,
    workspace_root: str | None,
) -> tuple[dict[str, Any], bool]:
    """(envelope, delivered), with `meta.deprecation` attached for a deprecated backend; see
    `_finished_job_envelope`."""
    envelope, delivered = _finished_job_envelope(
        rec, payload, job_id, kind, meta, detail, workspace_root
    )
    return attach_backend_deprecation(envelope), delivered


def _finished_job_envelope(
    rec: dict[str, Any],
    payload: dict[str, Any] | None,
    job_id: str,
    kind: str,
    meta: Meta,
    detail: str,
    workspace_root: str | None,
) -> tuple[dict[str, Any], bool]:
    """(envelope, delivered): delivered is True only for a validated stored success or
    error, so a consume never destroys a done record it merely described; a terminal-error
    record has no stored envelope, and `consumable_state` decides it separately (#126)."""
    meta.job_id = job_id
    state = rec["status"]
    if state == "done" and payload is not None:
        # BEFORE validation, not after it. A record written under another format can still
        # satisfy this release's models, because a field added since then validates from
        # its own default -- and that default would answer, on the producing run's behalf,
        # a question that run never asked (issue #38). Validation cannot catch that; only
        # the stamp can.
        if _stored_result_format(rec) != RESULT_FORMAT:
            return _unreadable("stored under another result format", rec, payload, meta), False
        stored_meta = payload.get("meta")
        stored_version = (
            stored_meta.get("server_version") if isinstance(stored_meta, dict) else None
        )
        if payload.get("ok") is True:
            validated = _validate_success(payload, kind, rec, meta)
            delivered = validated.get("ok") is True
            if delivered and isinstance(validated.get("meta"), dict):
                # Strict validation returns the stored dict itself, so a `consume` it
                # carries would reach a plain read; only a consume may report one (#44).
                validated["meta"].pop("consume", None)
                validated["meta"].pop("diff_export", None)
                validated["meta"]["job_id"] = job_id
                validated["meta"]["fingerprint"] = FINGERPRINT
                validated = _sanitize_stored_presentation(validated)
            return slim_meta(apply_detail(validated, detail)), delivered
        try:
            error = ErrorResult.model_validate(payload)
        except ValidationError as exc:
            return _unreadable(
                f"stored error result was malformed: {exc}", rec, payload, meta
            ), False
        error.meta.job_id = job_id
        error.meta.fingerprint = FINGERPRINT
        error.meta.server_version = stored_version
        if error.error.code == "internal_error" or _has_control_char(error.error.message or ""):
            error.error.message = redaction.sanitize_echo_prose(error.error.message)
        if error.error.repair is not None and _has_control_char(
            error.error.repair.alternative or ""
        ):
            error.error.repair.alternative = redaction.sanitize_echo_prose(
                error.error.repair.alternative
            )
        if error.error.repair is not None:
            _reconcile_stored_repair(error.error.repair, error.error.backend)
        return serialize_error(error), True
    if state == "done":
        # done but payload is None: result.json was gone by the payload read. The record
        # lock keeps a delete from another server process out of that read (#237), so only
        # an older release sharing the state root, which does not take it, leaves this
        # behind; distinct from STATE_TO_ERROR's "failed"
        # (the job ran and produced no result). A result that is there but cannot be opened
        # never reaches here: the store raises ResultUnreadable for it (#280).
        code, message = "job_failed", "The job finished but its stored result could not be read."
    else:
        code, message = STATE_TO_ERROR.get(state, ("job_failed", "The job did not complete."))
    running = state == "running"
    return (
        error_envelope(
            code,
            message,
            meta,
            repair_arguments=job_status_arguments(job_id, workspace_root) if running else None,
            retry_after_ms=poll_hint_ms(rec),
        ),
        False,
    )
