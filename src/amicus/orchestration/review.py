"""Review-kind gathering (zero spend), the coverage disclosure, and the fold that reads it
(ported from codex-in-claude `orchestration.py`; issue #65 restored the disclosure)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, get_args

from amicus.errors import error_envelope
from amicus.orchestration import gitdiff
from amicus.orchestration import workspace as ws
from amicus.schemas.envelope import ContextSummary, ErrorDetail, InvalidArgument, dump_success
from amicus.schemas.results import (
    AdversarialReviewResult,
    Coverage,
    CoverageReason,
    FindingsDiagnostics,
    RedactionSummary,
    ReviewResult,
    ReviewScope,
    Untracked,
)
from amicus.sdk.core import redaction

if TYPE_CHECKING:  # pragma: no cover
    from amicus.orchestration.gitdiff import DiffResult
    from amicus.plugin import BackendPlugin
    from amicus.request import RunSpec
    from amicus.schemas.envelope import Meta

_GITDIFF_ERRORS: dict[type, tuple[str, str | None]] = {
    gitdiff.InvalidScopeError: ("invalid_scope", "scope"),
    gitdiff.InvalidBaseError: ("invalid_base", "base"),
    gitdiff.InvalidCommitError: ("invalid_commit", "commit"),
    gitdiff.InvalidPathsError: ("invalid_paths", "paths"),
    gitdiff.InvalidUntrackedError: ("invalid_arguments", "untracked"),
    gitdiff.NotAGitRepoError: ("not_a_git_repo", "workspace_root"),
    gitdiff.GitUnavailableError: ("git_unavailable", None),
    gitdiff.WorkspaceMissingError: ("invalid_workspace_root", "workspace_root"),
}
GITDIFF_EXCEPTIONS = (*_GITDIFF_ERRORS.keys(), RuntimeError)


def gitdiff_error(
    exc: Exception,
    meta: Meta,
    plugin: BackendPlugin,
    *,
    tool: str | None = None,
    paths_field: str = "paths",
) -> dict[str, Any]:
    """The envelope for a gather failure. `tool` is the tool that was called, which the
    invalid_* family's `correct_arguments` repair names (#444). `paths_field` is what that
    tool calls its path list: `context_paths` on a consult (#711)."""
    code, offending = _GITDIFF_ERRORS.get(type(exc), ("git_unavailable", None))
    if offending == "paths":
        offending = paths_field
    allowed = list(get_args(ReviewScope)) if code == "invalid_scope" else None
    if code == "invalid_arguments" and offending:
        # The exception text embeds the rejected value; InvalidArgument never echoes one.
        values = list(get_args(Untracked))
        reason = f"{offending} must be one of " + ", ".join(repr(v) for v in sorted(values)) + "."
        return error_envelope(
            code,
            reason[:300],
            meta,
            plugin=plugin,
            failing_tool=tool,
            invalid_arguments=[
                InvalidArgument(field=offending, reason=reason, allowed_values=values)
            ],
        )
    reason = ws.vanished_reason(meta.workspace_source) if code == "invalid_workspace_root" else None
    details = (
        ErrorDetail(field=offending, allowed_values=allowed, reason=reason)
        if (offending or allowed)
        else None
    )
    return error_envelope(
        code,
        redaction.sanitize_echo_prose(str(exc))[:300],
        meta,
        plugin=plugin,
        details=details,
        failing_tool=tool,
    )


def is_focused(spec: RunSpec) -> bool:
    return bool(spec.focus and spec.focus.strip())


def build_coverage(scope: str | None, diff: DiffResult | None, *, focused: bool) -> Coverage:
    """How complete the review was, from the gathered diff and the call's focus (issue #65).

    The one source for both the disclosure and apply_coverage's fold, so the two cannot
    disagree. `diff` is None only for a critique with no attached scope: nothing was
    gathered to omit, so only a focus can make it partial. The untracked counts are null
    outside working_tree, where untracked files are out of scope, and gather_diff reports
    `included <= detected` by construction (one enumeration, or none included)."""
    reasons: list[CoverageReason] = []
    detected: int | None = None
    included: int | None = None
    omitted: int | None = None
    redaction: RedactionSummary | None = None
    if diff is not None:
        if scope == "working_tree":
            detected = diff.untracked_detected or 0
            included = diff.untracked_included
            omitted = detected - included
            if omitted > 0:
                reasons.append("untracked_omitted")
            if diff.tree_changed_during_gather:
                reasons.append("tree_changed_during_gather")
        if diff.truncated:
            reasons.append("truncated")
        # The reason fires on any redaction signal, but the breakdown only from the split
        # fields: redaction that fell wholly past the byte cap leaves them empty while
        # redacted_paths still names the file, and no breakdown is invented for it.
        split = bool(diff.withheld_paths or diff.masked_paths or diff.inline_masks)
        if diff.redacted_paths or split:
            reasons.append("redacted")
        if split:
            redaction = RedactionSummary(
                withheld_paths=list(diff.withheld_paths),
                masked_paths=list(diff.masked_paths),
                inline_masks=diff.inline_masks,
            )
    if focused:
        reasons.append("focused")
    return Coverage(
        status="partial" if reasons else "complete",
        untracked_files_detected=detected,
        untracked_files_included=included,
        untracked_files_omitted=omitted,
        omission_reasons=reasons,
        redaction=redaction,
    )


def apply_coverage(
    verdict: str, confidence: str, summary: str, coverage: Coverage
) -> tuple[str, str, str]:
    """Fold partial coverage into the verdict and the summary (issue #555).

    A model `pass` over partly reviewed code is delivered as unknown/low with a caveat. A
    concrete `concerns` or `fail` keeps its verdict and confidence, because a finding stands
    on its own, and its summary is prefixed with the reasons, so a reader who never looks at
    `coverage` still learns the verdict covers only the reviewed scope. A model `unknown`
    and any verdict over complete coverage pass through unchanged."""
    reasons = coverage.omission_reasons
    if reasons and verdict in ("concerns", "fail"):
        return (
            verdict,
            confidence,
            f"Review coverage was partial ({', '.join(reasons)}). "
            f"This verdict applies to the reviewed scope. {summary}",
        )
    if reasons and verdict == "pass":
        return (
            "unknown",
            "low",
            f"Overall verdict is unknown because coverage is partial ({', '.join(reasons)}); "
            f"the model reported no blocking concerns in the reviewed portion. {summary}",
        )
    return verdict, confidence, summary


# Reasons that mean content was LOST, as opposed to carried in a reshaped form.
_REPRESENTATION_LOSS = frozenset({"invalid_entry", "invalid_container", "missing_findings"})


def apply_findings_loss(
    verdict: str, confidence: str, summary: str, diagnostics: FindingsDiagnostics | None
) -> tuple[str, str, str]:
    """A finding amicus could not carry may not be delivered as silence (issue #38).

    The opposite axis from `apply_coverage`: there the review was not complete, here the
    backend ran over what it was given and amicus could not relay what it said. So this
    fold runs after that one and speaks for itself rather than joining its reasons. A
    `fail` or `concerns` stands, with
    its confidence intact - missing output does not refute a negative the model did
    reach. Anything else cannot be delivered as clean."""
    if diagnostics is None or not (_REPRESENTATION_LOSS & set(diagnostics.reasons)):
        return verdict, confidence, summary
    if verdict in ("fail", "concerns"):
        return verdict, confidence, summary
    lost = (
        f"{diagnostics.dropped} of the backend's findings could not be fully represented"
        if diagnostics.dropped
        else "the backend's findings could not be fully represented"
    )
    return (
        "unknown",
        "low",
        f"Overall verdict is unknown because {lost} "
        f"({', '.join(sorted(_REPRESENTATION_LOSS & set(diagnostics.reasons)))}); this result "
        f"cannot establish a clean review. {summary}",
    )


def _not_run(spec: RunSpec, meta: Meta, diff: DiffResult) -> dict[str, Any]:
    """The zero-spend envelope for a scope that gathered nothing. No backend ran, so there
    is no rating to carry: confidence is `unknown`, the absence of one, never a `low`
    amicus would have to invent (issue #54, ADR 0026). `review_status` is the signal."""
    coverage = build_coverage(spec.scope, diff, focused=is_focused(spec))
    omitted = coverage.untracked_files_omitted or 0
    remedy = (
        'Re-run with untracked="include" to review them.'
        if spec.untracked == "exclude"
        else 'Re-run with untracked="include", or name them in paths, to review them.'
    )
    if omitted > 0:
        summary = (
            f"No reviewable changes were gathered for scope={spec.scope}, but {omitted} "
            f"untracked file(s) were detected and omitted. {remedy}"
        )
    elif diff.summary.files_changed > 0:
        summary = (
            f"The {diff.summary.files_changed} changed file(s) for scope={spec.scope} left no "
            "patch text to review: the diff was cut before its first record or every file was "
            "withheld. See coverage. Narrow with paths, or raise AMICUS_MAX_INPUT_BYTES."
        )
    else:
        summary = f"No changes to review for scope={spec.scope}."
    if spec.kind == "adversarial_review":
        # The critique's tail differs, but the untracked remedy does not: an omitted
        # untracked file is a change the caller can surface with one flag, so saying
        # "attach a scope that has changes" here would be actively misleading.
        critique_summary = (
            f"No reviewable changes were gathered for scope={spec.scope}, but {omitted} "
            "untracked file(s) were detected and omitted, so the critique did not run "
            f"(zero spend). {remedy} Or drop scope to critique without an attached diff."
            if omitted > 0
            else (
                f"No changes were gathered for scope={spec.scope}, so the critique did not run "
                "(zero spend). Drop scope to critique without an attached diff, or attach a "
                "scope that has changes."
            )
        )
        return dump_success(
            AdversarialReviewResult(
                summary=critique_summary,
                verdict="unknown",
                confidence="unknown",
                review_status="not_run",
                context_summary=meta.context_summary,
                coverage=coverage,
                meta=meta,
            )
        )
    return dump_success(
        ReviewResult(
            summary=summary,
            verdict="unknown",
            confidence="unknown",
            review_status="not_run",
            context_summary=meta.context_summary,
            coverage=coverage,
            meta=meta,
        )
    )


def gather(spec: RunSpec, meta: Meta, plugin: BackendPlugin) -> DiffResult | dict[str, Any]:
    """Gather + validate the diff BEFORE any model call. Returns the DiffResult, or a ready
    envelope: a structured error (zero spend) or the `not_run` success for an empty scope.
    The gathered diff has its own max_input_bytes budget (truncated with meta.truncated,
    not rejected), separate from the caller-input sum enforced in tools/_prepare.py; both
    mirror codex-in-claude, which limits each input independently rather than sharing one
    budget."""
    extra_bytes = len((spec.extra_context or "").encode("utf-8"))
    if extra_bytes > spec.max_input_bytes:
        return error_envelope(
            "input_too_large",
            f"extra_context exceeds {spec.max_input_bytes} bytes.",
            meta,
            plugin=plugin,
            details=ErrorDetail(field="extra_context"),
            limit_bytes=spec.max_input_bytes,
            actual_bytes=extra_bytes,
            repair_alternative="Trim extra_context or raise AMICUS_MAX_INPUT_BYTES.",
        )
    try:
        diff = gitdiff.gather_diff(
            spec.cwd,
            spec.scope or "working_tree",
            base=spec.base,
            commit=spec.commit,
            paths=spec.paths,
            untracked=spec.untracked,
            timeout=spec.git_timeout,
            max_bytes=spec.max_input_bytes,
        )
    except GITDIFF_EXCEPTIONS as exc:  # ty: ignore[invalid-exception-caught]
        return gitdiff_error(exc, meta, plugin, tool=spec.tool)
    meta.context_summary = ContextSummary(
        files_changed=diff.summary.files_changed,
        lines_added=diff.summary.lines_added,
        lines_removed=diff.summary.lines_removed,
    )
    meta.redacted_paths = list(diff.redacted_paths)
    meta.truncated = diff.truncated
    meta.truncation_hint = diff.truncation_hint
    if diff.text.strip():
        return diff
    if diff.summary.files_changed == 0:
        return _not_run(spec, meta, diff)
    # #682: the summary counted changes but the patch is empty. A known cause (cut before the
    # first record, or every file withheld by the redaction policy) is a zero-spend not_run whose
    # coverage names it; anything else is a gather that disagrees with itself, refused before
    # spending rather than sent as an empty review.
    if diff.truncated or diff.withheld_paths:
        return _not_run(spec, meta, diff)
    return gitdiff_error(
        RuntimeError(
            "the diff summary reported changes but the gathered patch was empty; no review was run"
        ),
        meta,
        plugin,
        tool=spec.tool,
    )


CONTEXT_PATHS_FIELD = "context_paths"


def pack_paths(spec: RunSpec) -> list[str] | None:
    """The `context_paths` a run packs, or None. A consult carries them in `paths` (#711); an
    adversarial review, whose `paths` filters its diff, in `context_paths` (#735, ADR 0058)."""
    if spec.kind == "consult":
        return spec.paths or None
    if spec.kind == "adversarial_review":
        return spec.context_paths or None
    return None


def gather_context(
    spec: RunSpec, meta: Meta, plugin: BackendPlugin, *, diff: DiffResult | None = None
) -> DiffResult | dict[str, Any]:
    """Pack a run's `context_paths` BEFORE any model call (#711, ADR 0057; #735, ADR 0058).
    Returns the pack, or a ready zero-spend error envelope.

    The pack has its own max_input_bytes budget, as a review's diff does, and differs from
    it in one way: a pack over the budget is refused (`input_too_large`), never cut. A
    review of a truncated diff says so in its `coverage`, but that coverage is the diff's; a
    model asked about a tree would answer from an arbitrary prefix of it.

    `diff` is the diff already gathered for an adversarial review with a `scope`. It owns
    `context_summary`, `truncated` and `truncation_hint`, which the pack then leaves alone;
    `redacted_paths` becomes the diff's followed by the pack's, each path once."""
    paths = pack_paths(spec) or []
    try:
        pack = gitdiff.gather_tree(
            spec.cwd, paths, timeout=spec.git_timeout, max_bytes=spec.max_input_bytes
        )
    except GITDIFF_EXCEPTIONS as exc:  # ty: ignore[invalid-exception-caught]
        return gitdiff_error(exc, meta, plugin, tool=spec.tool, paths_field=CONTEXT_PATHS_FIELD)
    if diff is None:
        meta.context_summary = ContextSummary(
            files_changed=pack.summary.files_changed,
            lines_added=pack.summary.lines_added,
            lines_removed=0,
        )
    if pack.truncated:
        repair = "Name fewer or narrower context_paths, or raise AMICUS_MAX_INPUT_BYTES."
        if spec.kind == "consult":
            repair += " amicus_consult_dry_run reports the packed size without spending."
        elif spec.kind == "adversarial_review":
            repair += " amicus_adversarial_review_dry_run reports the packed size without spending."
        return error_envelope(
            "input_too_large",
            f"the files context_paths names exceed {spec.max_input_bytes} bytes once packed.",
            meta,
            plugin=plugin,
            failing_tool=spec.tool,
            details=ErrorDetail(field=CONTEXT_PATHS_FIELD),
            limit_bytes=spec.max_input_bytes,
            actual_bytes=pack.diff_bytes,
            repair_alternative=repair,
        )
    if not pack.text.strip():
        # Every entry matched the index, and git still rendered nothing: the files are gone
        # from the working tree. Refused rather than sent as a run about no files.
        return gitdiff_error(
            gitdiff.InvalidPathsError(
                "context_paths match tracked files, but none is present in the working tree"
            ),
            meta,
            plugin,
            tool=spec.tool,
            paths_field=CONTEXT_PATHS_FIELD,
        )
    earlier = list(diff.redacted_paths) if diff is not None else []
    meta.redacted_paths = list(dict.fromkeys([*earlier, *pack.redacted_paths]))
    return pack
