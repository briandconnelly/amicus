"""run_request: THE loop. Gather (review; a critique with an attached scope) → frame (through
the plugin's framing hook) → site → RunRequest → validate → binary →
prepare → run → orphan sweep → inspect (every completed process) → classify or finalize →
delegate diff → the kind's envelope. Both the sync tools (via the worker) and the M2 async
jobs run exactly this."""

from __future__ import annotations

import dataclasses
import errno
import os
import subprocess
import time
from pathlib import Path
from stat import S_ISREG
from typing import TYPE_CHECKING, Any, NamedTuple

from amicus.errors import error_envelope, generalize_code, render_failure
from amicus.orchestration import finalize, prompts, review
from amicus.orchestration import workspace as ws
from amicus.orchestration.isolation import SiteError, select_site
from amicus.orchestration.worktree import Capture
from amicus.request import meta_for
from amicus.schemas.envelope import DelegateBaseline, ErrorDetail
from amicus.sdk.backend.protocol import (
    RunOutcome,
    RunRequest,
    inspect_outcome,
    validate_request_async,
)
from amicus.sdk.core import runtime

if TYPE_CHECKING:  # pragma: no cover
    from collections.abc import Callable

    from amicus.orchestration.gitdiff import DiffResult
    from amicus.plugin import BackendPlugin
    from amicus.request import RunSpec
    from amicus.schemas.envelope import Meta
    from amicus.schemas.results import Coverage
    from amicus.sdk.backend.protocol import PreparedRun

MAX_ARTIFACT_BYTES = 1_000_000


# Why amicus declined an artifact that WAS there (#162). An absent file is not here: the
# backend wrote nothing, which is a different fact from amicus refusing what it wrote.
REFUSED_OVERSIZE = "oversize"
REFUSED_NOT_REGULAR = "not_regular_file"
REFUSED_UNREADABLE = "unreadable"


class Refusal(NamedTuple):
    reason: str
    size: int | None = None  # known only where fstat said so
    # The identical call may succeed later: the cause was resource exhaustion, which passes,
    # rather than the file. Decided from the errno, which itself never reaches the wire.
    transient: bool = False


# Exhaustion of descriptors or memory, and an interrupted call. A permission or I/O error
# is about the file and will meet the next identical call too.
_TRANSIENT_ERRNOS = frozenset({errno.EMFILE, errno.ENFILE, errno.ENOMEM, errno.EINTR, errno.EAGAIN})


def _unreadable(exc: OSError) -> Refusal:
    return Refusal(REFUSED_UNREADABLE, transient=exc.errno in _TRANSIENT_ERRNOS)


# What a refusal looks like on the wire: a fixed token and fixed prose, never the path, an
# errno or the exception text. `artifact_not_regular` stays apart from `artifact_unreadable`:
# one is a security invariant holding (ADR 0009), the other an operational read failure.
_REFUSAL_WIRE: dict[str, tuple[str, str, str | None]] = {
    REFUSED_OVERSIZE: (
        "artifact_oversize",
        "the backend answered, but its answer file exceeded amicus's "
        f"{MAX_ARTIFACT_BYTES:,}-byte read limit, so amicus did not read it.",
        None,
    ),
    REFUSED_NOT_REGULAR: (
        "artifact_not_regular",
        "the backend answered, but its answer file was not a regular file (a symlink, FIFO "
        "or device), so amicus refused to read it.",
        "inspect_and_retry",
    ),
    REFUSED_UNREADABLE: (
        "artifact_unreadable",
        "the backend answered, but amicus could not read its answer file.",
        "inspect_and_retry",
    ),
}
ANSWER_REFUSED_WARNING = (
    "amicus refused to read the backend's answer file (see ADR 0009). Nothing delivered comes "
    "from that file: it comes from the backend's other output, or, for a delegate with no "
    "readable summary, from the diff captured in the worktree."
)
DELEGATE_SUMMARY_UNAVAILABLE = (
    "The backend's summary could not be read: amicus refused its answer file. The diff was "
    "captured from the worktree, not from that file, and is still delivered."
)

# Why a backend's answer read from its output stream was not delivered (#198), in the shape
# of _REFUSAL_WIRE plus `temporary`. Keyed by ExecResult.answer_loss.
_LOSS_WIRE: dict[str, tuple[str, str, str, bool, str]] = {
    "truncated": (
        "stream_truncated",
        "the backend answered, but its output passed amicus's capture limit "
        "(AMICUS_MAX_OUTPUT_BYTES) and the part that carried the final answer was dropped, "
        "so amicus did not deliver an earlier message in its place.",
        "reduce_input",
        False,
        "Narrow the task or ask for a shorter answer, or raise AMICUS_MAX_OUTPUT_BYTES. The "
        "run itself finished, so a retry is a new paid run.",
    ),
    "capture_failed": (
        "stream_capture_failed",
        "the backend answered, but amicus's capture of its output failed before the end, so "
        "amicus did not deliver what it had read.",
        "retry_then_report",
        True,
        "The server log records why the capture failed. The run itself finished, so a retry "
        "is a new paid run.",
    ),
    "model_output_limit": (
        "model_output_limit",
        "the backend answered, but the model stopped at its own output-token limit, so its "
        "answer is cut off and amicus did not deliver it as though it were whole.",
        "reduce_input",
        False,
        "Narrow the task or ask for a shorter answer, or choose a model with a larger output "
        "limit. amicus's own capture limit was not the cause, so raising it will not help. "
        "The run itself finished, so a retry is a new paid run.",
    ),
}
DELEGATE_SUMMARY_LOST = (
    "The backend's summary could not be read whole: amicus's capture of its output lost the "
    "end of it. The diff was captured from the worktree, not from that output, and is still "
    "delivered."
)
DELEGATE_SUMMARY_OUTPUT_LIMIT = (
    "The backend's summary is not delivered: the model stopped at its own output-token limit, "
    "so the summary was cut off. The diff was captured from the worktree, not from that "
    "output, and is still delivered."
)
# A clean exit an inspector diagnosed as one of these is explained by a lost stream answer:
# pi finds no message in a stream whose every message was dropped, and claude finds no
# JSON in an envelope that was cut. Any other clean-exit failure is its own fact.
_LOSS_EXPLAINS = frozenset({"empty_response", "invalid_json"})


def _read_bounded(path: str) -> tuple[str, Refusal | None]:
    """(text, refusal): an artifact's text, or "" with why amicus would not read it. A
    delegate's answer file is written by a full-tool agent, so its path is model-controlled
    at read time: O_NOFOLLOW rejects a substituted symlink, O_NONBLOCK keeps a FIFO from
    blocking before fstat can reject it, and the cap bounds memory (ADR 0009)."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return "", None
    except OSError as exc:
        # ELOOP is what O_NOFOLLOW raises for a symlink at the final component.
        return "", Refusal(REFUSED_NOT_REGULAR) if exc.errno == errno.ELOOP else _unreadable(exc)
    try:
        st = os.fstat(fd)
        if not S_ISREG(st.st_mode):
            return "", Refusal(REFUSED_NOT_REGULAR)
        if st.st_size > MAX_ARTIFACT_BYTES:
            return "", Refusal(REFUSED_OVERSIZE, st.st_size)
        # `os.read` may return short, and the file can grow after fstat, so the size check
        # above is an early exit and this loop is the bound: one byte past the cap is
        # enough to know, and never more than that is held.
        chunks: list[bytes] = []
        remaining = MAX_ARTIFACT_BYTES + 1
        while remaining > 0 and (chunk := os.read(fd, remaining)):
            chunks.append(chunk)
            remaining -= len(chunk)
    except OSError as exc:
        return "", _unreadable(exc)
    finally:
        os.close(fd)
    if remaining <= 0:
        return "", Refusal(REFUSED_OVERSIZE)  # it grew after fstat; its size is not known
    return b"".join(chunks).decode("utf-8", "replace"), None


def _read_artifacts(prepared: PreparedRun) -> tuple[dict[str, str], dict[str, Refusal]]:
    """(texts, refused): the artifacts that had text, and the ones amicus declined, by name."""
    texts: dict[str, str] = {}
    refused: dict[str, Refusal] = {}
    for name, path in prepared.artifact_paths.items():
        text, refusal = _read_bounded(path)
        if refusal is not None:
            refused[name] = refusal
        elif text:
            texts[name] = text
    return texts, refused


def _answer_refusal(prepared: PreparedRun, refused: dict[str, Refusal]) -> Refusal | None:
    """The refusal that matters: of an artifact the backend declared as carrying its ANSWER.
    Codex stages its input schema beside the answer, and refusing that says nothing about
    whether the backend answered."""
    return next((refused[name] for name in prepared.answer_artifacts if name in refused), None)


def _answer_unavailable(refusal: Refusal, meta: Any, plugin: BackendPlugin) -> dict[str, Any]:
    reason, message, next_step = _REFUSAL_WIRE[refusal.reason]
    oversize = refusal.reason == REFUSED_OVERSIZE
    alternative = None
    if refusal.transient:
        next_step = "retry_after_delay"
        alternative = (
            "amicus could not read the backend's answer file because this machine was short "
            "of a resource, which passes. The run itself finished, so a retry is a new paid run."
        )
    elif not oversize:
        alternative = "amicus refused the backend's answer file; check the run before repeating it."
    return error_envelope(
        "answer_unavailable",
        message,
        meta,
        plugin=plugin,
        temporary=refusal.transient,
        details=ErrorDetail(reason=reason),
        repair_next_step=next_step,
        repair_alternative=alternative,
        limit_bytes=MAX_ARTIFACT_BYTES if oversize else None,
        actual_bytes=refusal.size if oversize else None,
    )


def _delegate_summary(refusal: Refusal | None, loss: str | None) -> str:
    """amicus's own summary for a delegate whose diff is delivered without the backend's."""
    if refusal is not None:
        return DELEGATE_SUMMARY_UNAVAILABLE
    if loss == "model_output_limit":
        return DELEGATE_SUMMARY_OUTPUT_LIMIT
    return DELEGATE_SUMMARY_LOST


def _lost_answer(loss: str, meta: Any, plugin: BackendPlugin) -> dict[str, Any]:
    reason, message, next_step, temporary, alternative = _LOSS_WIRE[loss]
    return error_envelope(
        "answer_unavailable",
        message,
        meta,
        plugin=plugin,
        temporary=temporary,
        details=ErrorDetail(reason=reason),
        repair_next_step=next_step,
        repair_alternative=alternative,
    )


def _site_error(exc: SiteError, meta: Any, plugin: BackendPlugin) -> dict[str, Any]:
    reason = ws.vanished_reason(meta.workspace_source) if exc.vanished else None
    return error_envelope(
        exc.code,
        exc.detail,
        meta,
        plugin=plugin,
        details=ErrorDetail(field=exc.field, reason=reason) if exc.field else None,
        repair_alternative=exc.repair_alternative,
    )


def _stamp_spawn(
    meta: Meta, run: runtime.CommandRun, prepared: PreparedRun, workspace: str
) -> None:
    """Stamp the process facts, then refuse a spawn that failed because the workspace is gone.
    The runtime reports every spawn OSError as a missing binary, an unusable cwd included
    (#259). A workspace that resolved and was gone when the backend spawned in it is the
    workspace's fault, as it is for git (#248); a spawn in an isolated site's own directory
    says nothing about the workspace."""
    finalize.stamp_run(meta, run, prepared.dropped_flags)
    if run.binary_missing and prepared.cwd == workspace and not Path(workspace).is_dir():
        raise SiteError(
            "invalid_workspace_root",
            "the workspace directory no longer exists",
            field="workspace_root",
            vanished=True,
        )


@dataclasses.dataclass(frozen=True)
class ComposedRun:
    """Gathered attachments and framed prompt/schema shared by paid runs and dry-run previews."""

    prompt: str
    schema: dict[str, Any] | None
    coverage: Coverage
    diff: DiffResult | None
    packed: DiffResult | None


def compose(spec: RunSpec, meta: Meta, plugin: BackendPlugin) -> ComposedRun | dict[str, Any]:
    """Gather (when the kind attaches a diff or packed files) and frame. Returns a
    `ComposedRun`, or a ready envelope when gathering ended the run before any spend. Only
    the review kinds read the coverage; consult and delegate get an unused `complete` one."""
    diff: DiffResult | None = None
    attaches_diff = spec.kind == "review_changes" or (
        spec.kind == "adversarial_review" and spec.scope is not None
    )
    if attaches_diff:
        gathered = review.gather(spec, meta, plugin)
        if isinstance(gathered, dict):
            return gathered
        diff = gathered
    packed: DiffResult | None = None
    if packs_files(spec):
        gathered = review.gather_context(spec, meta, plugin, diff=diff)
        if isinstance(gathered, dict):
            return gathered
        packed = gathered
    # A focused pass is never a full review (per the `focus` parameter contract), so the
    # coverage records it and apply_coverage downgrades a model `pass` over it.
    coverage = review.build_coverage(
        spec.scope or "working_tree",
        diff,
        focused=spec.kind in ("review_changes", "adversarial_review") and review.is_focused(spec),
    )
    prompt, schema = frame(
        spec,
        diff.text if diff is not None else None,
        plugin,
        files_text=packed.text if packed is not None else None,
    )
    return ComposedRun(
        prompt=prompt,
        schema=schema,
        coverage=coverage,
        diff=diff,
        packed=packed,
    )


def _compose(
    spec: RunSpec, meta: Meta, plugin: BackendPlugin
) -> tuple[str, dict[str, Any] | None, Coverage] | dict[str, Any]:
    composed = compose(spec, meta, plugin)
    if isinstance(composed, dict):
        return composed
    return composed.prompt, composed.schema, composed.coverage


def packs_files(spec: RunSpec) -> bool:
    """Whether the run packs `context_paths` into its prompt: a consult (#711) or an
    adversarial review (#735) that named some. See `review.pack_paths` for where each kind's
    spec carries them."""
    return review.pack_paths(spec) is not None


def frame(
    spec: RunSpec,
    gathered_text: str | None,
    plugin: BackendPlugin,
    *,
    files_text: str | None = None,
) -> tuple[str, dict[str, Any] | None]:
    """(prompt, output schema) for the kind, through the plugin's framing hook. The dry runs
    frame through this too, so what they validate is what the paid call would send.

    `gathered_text` is a review's diff, and `files_text` the packed `context_paths`; the two
    are separate inputs because an adversarial review can carry both (#735)."""
    scope_label = prompts.review_label(spec.scope or "working_tree", spec.base, spec.commit)
    schema: dict[str, Any] | None
    if spec.kind == "review_changes":
        prompt = prompts.review_prompt(
            spec.host_name,
            gathered_text or "",
            scope_label,
            prompts.review_caller_text(spec.focus, spec.extra_context),
            plugin=plugin,
        )
        schema = prompts.REVIEW_OUTPUT_SCHEMA
    elif spec.kind == "adversarial_review":
        prompt = prompts.adversarial_prompt(
            spec.host_name,
            spec.target or "",
            spec.evidence,
            gathered_text,
            scope_label if gathered_text is not None else "",
            prompts.review_caller_text(spec.focus, spec.extra_context, noun="critique"),
            plugin=plugin,
            files_text=files_text,
        )
        schema = prompts.REVIEW_OUTPUT_SCHEMA
    elif spec.kind == "consult":
        prompt = prompts.consult_prompt(
            spec.host_name,
            spec.question or "",
            spec.extra_context,
            plugin=plugin,
            files_text=files_text,
        )
        schema = prompts.CONSULT_OUTPUT_SCHEMA
    else:
        prompt = prompts.delegate_prompt(spec.host_name, spec.task or "", plugin=plugin)
        schema = None
    return prompt, schema


def build_request(
    spec: RunSpec,
    prompt: str,
    schema: dict[str, Any] | None,
    *,
    cwd: str,
    aliases: tuple[str, ...] = (),
) -> RunRequest:
    """The RunRequest a backend validates and runs. One builder for the paid run (the
    selected site's cwd and aliases) and the dry runs (the workspace, no aliases), so the
    request a preview validates cannot drift from the one the paid call would (#439)."""
    return RunRequest(
        kind=spec.kind,
        prompt=prompt,
        cwd=cwd,
        timeout_seconds=spec.timeout_seconds,
        schema=schema,
        model=spec.model,
        reasoning_effort=spec.reasoning_effort,
        budget_usd=spec.options.get("max_budget_usd"),
        config_mode=spec.options.get("config_mode"),
        access=spec.options.get("access"),
        isolation=spec.options.get("isolation"),
        sanitize_aliases=aliases,
        instructions_append=spec.instructions_append,
        require_model_flag=spec.require_model_flag,
        budget_basis=spec.options.get("budget_basis"),
    )


# How far short of the job deadline a background delegate stops its backend, so the worker
# can still capture the worktree's diff and write its result before the job store's own
# deadline stops it and discards the worktree (#508): a tenth of the deadline, at least
# MIN and at most MAX seconds.
DEADLINE_RESERVE_MIN_SECONDS = 15
DEADLINE_RESERVE_MAX_SECONDS = 120


def deadline_reserve_seconds(job_seconds: int) -> int:
    return min(DEADLINE_RESERVE_MAX_SECONDS, max(DEADLINE_RESERVE_MIN_SECONDS, job_seconds // 10))


def backend_timeout(spec: RunSpec, now: float | None = None) -> int:
    """The backend subprocess's timeout. A background delegate's is the time left before its
    job deadline, less the reserve, so its own timeout, not the store's kill, ends the run and
    the partial diff survives (#508); every other run's is the spec's. Never below 1s: a
    deadline already spent still fails as a timeout through the backend's own path."""
    if spec.kind != "delegate" or spec.deadline_epoch is None:
        return spec.timeout_seconds
    left = spec.deadline_epoch - (time.time() if now is None else now)
    budget = int(left) - deadline_reserve_seconds(spec.timeout_seconds)
    return max(1, min(spec.timeout_seconds, budget))


def _merge_site_warnings(meta: Any, site: Any) -> None:
    """Copy warnings the site raised during capture (#622) onto ``meta``, once each. ``meta``
    is a ``Meta`` or an envelope's dumped ``meta`` dict."""
    if meta is None:
        return
    warnings = (
        meta.setdefault("security_warnings", [])
        if isinstance(meta, dict)
        else meta.security_warnings
    )
    for warning in site.security_warnings:
        if warning not in warnings:
            warnings.append(warning)


def _delegate_baseline(site: Any) -> DelegateBaseline:
    """A delegate always runs in a WorktreeSite (`select_site`), which records what its
    worktree started from (#616)."""
    baseline = site.baseline
    assert baseline is not None
    return baseline


def _capture_delegate_diff(site: Any, meta: Meta) -> Capture | None:
    captured = site.capture_diff()
    _merge_site_warnings(meta, site)
    return captured


def _with_partial(
    envelope: dict[str, Any], spec: RunSpec, site: Any, *, stopped: bool
) -> dict[str, Any]:
    """A delegate's failure after a timeout (#508) or a spend stop (#454, including a
    backend's native `budget_exceeded` stop), with the worktree's diff attached as `partial`
    when it can be captured. A capture failure never replaces the failure it would accompany."""
    if spec.kind != "delegate" or not stopped:
        return envelope
    baseline = site.baseline
    if baseline is None:
        return envelope
    try:
        captured = site.capture_diff()
    except (SiteError, OSError, subprocess.SubprocessError, UnicodeError):
        return envelope
    _merge_site_warnings(envelope.get("meta"), site)
    return finalize.with_partial_work(
        envelope, captured or Capture(diff=""), spec.max_diff_bytes, baseline=baseline
    )


async def run_request(
    spec: RunSpec,
    plugin: BackendPlugin,
    *,
    on_event: Callable[[str], None] | None = None,
    on_worktree_parent: Callable[[str], None] | None = None,
    capture_root: str | None = None,
) -> dict[str, Any]:
    meta = meta_for(spec)
    composed = _compose(spec, meta, plugin)
    if isinstance(composed, dict):
        return composed
    prompt, schema, coverage = composed

    try:
        with select_site(spec, plugin, on_worktree_parent, capture_root) as site:
            if site.security_warnings:
                meta.security_warnings = list(site.security_warnings)
            request = build_request(spec, prompt, schema, cwd=site.cwd, aliases=site.aliases)
            # The async half is awaited so a job cancel reaches a probe's subprocess (#713).
            invalid = plugin.backend.validate_request(request) or await validate_request_async(
                plugin.backend, request
            )
            if invalid is not None:
                return render_failure(
                    plugin,
                    invalid,
                    meta,
                    kind=spec.kind,
                    background=spec.background,
                    job_max_seconds=spec.job_max_seconds,
                    deadline_seconds=spec.timeout_seconds,
                    tool=spec.tool,
                )
            if plugin.binary.resolve() is None:
                missing = RunOutcome(
                    run=runtime.CommandRun("", runtime.BINARY_NOT_FOUND, 127, 0, False)
                )
                finalize.stamp_run(meta, missing.run, ())
                return render_failure(
                    plugin,
                    plugin.backend.classify_failure(missing, request),
                    meta,
                    kind=spec.kind,
                    background=spec.background,
                    job_max_seconds=spec.job_max_seconds,
                    deadline_seconds=spec.timeout_seconds,
                    tool=spec.tool,
                )
            async with plugin.backend.prepare(request) as prepared:
                run = await runtime.run_async(
                    list(prepared.argv),
                    cwd=prepared.cwd,
                    timeout_seconds=backend_timeout(spec),
                    stdin_text=prepared.stdin_text,
                    env=prepared.env,
                    on_stdout_line=on_event,
                    max_output_bytes=spec.max_output_bytes,
                    orphan_marker=prepared.orphan_marker,
                    stop_on_line=prepared.stop_on_line,
                )
                # Inside the context on purpose: staging is torn down on exit.
                artifact_texts, refused = _read_artifacts(prepared)
            if plugin.contract.needs_orphan_sweep and prepared.orphan_marker:
                runtime.sweep_orphans(prepared.orphan_marker)
            outcome = RunOutcome(run=run, events=run.stdout, artifact_texts=artifact_texts)
            _stamp_spawn(meta, run, prepared, spec.cwd)
            # Parse usage/session_id from the process output BEFORE classifying: a run
            # can fail (or, like pi's empty_response, be reclassified from an exit-0
            # outcome) after the model already reported a session id or token count, and
            # that accounting belongs on the error envelope's meta too. Every backend's
            # `finalize` tolerates an empty or malformed answer, so calling it unconditionally
            # is safe.
            result = plugin.backend.finalize(outcome, request)
            # The staged files are gone, but their paths are still here, and neither an
            # answer nor a failure that cites one may reach the result or the job record (#140).
            refs = finalize.artifact_refs(prepared.artifacts, prepared.staging_dir)
            finalize.apply_exec(meta, result)
            failure = inspect_outcome(plugin.backend, outcome, request)
            # A stop the backend's probe asked for is the backend's to judge: its inspector
            # has already said whether the run failed (#454: post-answer work cut off).
            if failure is None and (
                run.timed_out
                or run.binary_missing
                or (run.exit_code != 0 and run.stop_reason is None)
            ):
                failure = plugin.backend.classify_failure(outcome, request)
            # An answer file amicus refused is not the backend saying nothing (#162). Every
            # failure is the more accurate account and wins, with one exception: a clean
            # exit an inspector diagnosed as EMPTY, since the refusal is why it looked empty.
            # Anything else an inspector reports on exit 0 (auth, a rate limit, a budget
            # stop) is its own fact, which a refusal must never hide.
            refusal = _answer_refusal(prepared, refused)
            # An answer the backend read from a stream amicus did not capture whole (#198).
            loss = result.answer_loss
            clean_exit = run.exit_code == 0 and not run.binary_missing and not run.timed_out
            code = generalize_code(failure.code, plugin.backend_id) if failure else None
            explained = clean_exit and (
                (refusal is not None and code == "empty_response")
                or (loss is not None and code in _LOSS_EXPLAINS)
            )
            if failure is not None and not explained:
                return _with_partial(
                    render_failure(
                        plugin,
                        finalize.scrub_failure(failure, refs),
                        meta,
                        kind=spec.kind,
                        background=spec.background,
                        job_max_seconds=spec.job_max_seconds,
                        deadline_seconds=spec.timeout_seconds,
                        tool=spec.tool,
                    ),
                    spec,
                    site,
                    stopped=(
                        run.timed_out or run.stop_reason is not None or code == "budget_exceeded"
                    ),
                )
            captured = _capture_delegate_diff(site, meta) if spec.kind == "delegate" else None
            aliases = site.aliases
            summary_override = None
            if refusal is not None or loss is not None:
                # The other channel (the output stream) is a substitute for a refused file only
                # if the backend found it whole: a damaged capture can lose the true final
                # message while an earlier one still parses.
                if (result.answer or "").strip() and loss is None:
                    meta.security_warnings.append(ANSWER_REFUSED_WARNING)
                elif spec.kind == "delegate" and captured is not None and captured.changed:
                    # The diff comes from the worktree, not from the file or the stream, so
                    # it is still the honest primary result. The summary is amicus's own, so
                    # it rides beside the (now empty) backend answer rather than in its place.
                    if refusal is not None:
                        meta.security_warnings.append(ANSWER_REFUSED_WARNING)
                    result = dataclasses.replace(result, answer="")
                    summary_override = _delegate_summary(refusal, loss)
                elif refusal is not None:
                    return _answer_unavailable(refusal, meta, plugin)
                elif loss is not None:
                    return _lost_answer(loss, meta, plugin)
    except SiteError as exc:
        return _site_error(exc, meta, plugin)

    if spec.kind == "review_changes":
        return finalize.review_result(result, meta, coverage, plugin, refs)
    if spec.kind == "adversarial_review":
        return finalize.adversarial_result(result, meta, coverage, plugin, refs)
    if spec.kind == "consult":
        return finalize.consult_result(result, meta, refs)
    return finalize.delegate_result(
        result,
        meta,
        captured=captured or Capture(diff=""),
        aliases=aliases,
        max_diff_bytes=spec.max_diff_bytes,
        baseline=_delegate_baseline(site),
        refs=refs,
        summary_override=summary_override,
    )
