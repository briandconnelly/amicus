"""amicus_consult_dry_run, amicus_review_changes_dry_run, amicus_delegate_dry_run and
amicus_adversarial_review_dry_run: free previews of each paid verb's scope, size and
resolved options, failing pre-spend exactly where the paid call would."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any

from fastmcp import Context

from amicus.errors import error_envelope, render_failure
from amicus.orchestration import gitdiff, review, worktree
from amicus.orchestration import run as run_mod
from amicus.orchestration import workspace as ws
from amicus.orchestration.isolation import WORKTREE_PREFIX
from amicus.schemas.envelope import ErrorDetail, Workspace, dump_success
from amicus.schemas.params import (
    BackendOptionsParam,
    BackendParam,
    BaseParam,
    CommitParam,
    ContextPathsParam,
    EvidenceParam,
    ExtraContextParam,
    FocusParam,
    InstructionsAppendParam,
    ModelParam,
    OptionalScopeParam,
    PathsParam,
    QuestionParam,
    ReasoningEffortParam,
    ScopeParam,
    TargetParam,
    TaskParam,
    UntrackedParam,
    WorkspaceRootParam,
)
from amicus.schemas.results import (
    ADVERSARIAL_DRY_RUN_SCHEMA,
    CONSULT_DRY_RUN_SCHEMA,
    DELEGATE_DRY_RUN_SCHEMA,
    DRY_RUN_SCHEMA,
    AdversarialDryRunResult,
    ConsultDryRunResult,
    Coverage,
    DelegateDryRunResult,
    DryRunResult,
    RedactionSummary,
    WorktreePlan,
)
from amicus.sdk.backend.protocol import validate_request_async
from amicus.sdk.core import redaction
from amicus.tools._guard import guard
from amicus.tools._meta import annotations_for, lifecycle_meta
from amicus.tools._prepare import deadline_advisory, prepare_run
from amicus.tools._resolve import FREE_MARKER, blank_input_error

if TYPE_CHECKING:  # pragma: no cover
    from fastmcp import FastMCP

    from amicus.config import Settings
    from amicus.registry import BackendRegistry
    from amicus.tools._prepare import Prepared

_PREVIEW_FACT = (
    "A dry run reports metadata on the input amicus would assemble and runs the backend's free "
    "pre-spend checks; it neither enumerates nor bounds what files the model reads during the "
    "paid call."
)
_CONSULT_DRY_RUN_DESC = (
    f"{FREE_MARKER} Preview an amicus_consult call: the prompt's byte size, the size, file and "
    "line counts and redaction of the tracked files context_paths would pack, the byte cap, "
    "and the resolved model, effort and backend_options. It refuses where the paid call would "
    f"before spending, an over-cap pack included. {_PREVIEW_FACT}"
)
_DRY_RUN_DESC = (
    f"{FREE_MARKER} Preview an amicus_review_changes call: the diff scope, its byte size and "
    "summary, the `coverage` the paid call would report (what it would leave out, and why), "
    "the byte cap, the resolved model, effort and backend_options, and whether the paid "
    f"call would run the model at all. {_PREVIEW_FACT}"
)
_DELEGATE_DRY_RUN_DESC = (
    f"{FREE_MARKER} Preview an amicus_delegate call: the worktree baseline and prefix, task "
    f"bytes, and the resolved model, effort and backend_options. {_PREVIEW_FACT}"
)
_ADVERSARIAL_DRY_RUN_DESC = (
    f"{FREE_MARKER} Preview an amicus_adversarial_review call: the prompt's byte size, any "
    "attached diff's scope and `coverage`, the byte size and redaction of any tracked files "
    "context_paths would pack (plus file and line counts when no scope is attached), the byte "
    "cap, the resolved model, effort and backend_options, and whether the paid call would run "
    f"the model at all. {_PREVIEW_FACT}"
)


def _pack_redaction(packed: Any, warnings: list[str]) -> RedactionSummary | None:
    if packed is None or not (packed.withheld_paths or packed.masked_paths):
        return None
    warnings.append(
        f"{len(packed.redacted_paths)} packed path(s) had secrets redacted: "
        f"{', '.join(packed.redacted_paths)}"
    )
    return RedactionSummary(
        withheld_paths=list(packed.withheld_paths),
        masked_paths=list(packed.masked_paths),
        inline_masks=packed.inline_masks,
    )


def _workspace(prep: Prepared) -> Workspace:
    return Workspace(
        cwd=prep.spec.cwd,
        workspace_source=prep.spec.workspace_source,  # ty: ignore[invalid-argument-type]
        workspace_warning=prep.meta.workspace_warning,
    )


async def _refusal(
    prep: Prepared, prompt: str, schema: dict[str, Any] | None
) -> dict[str, Any] | None:
    """The backend's own pre-spend check (#439), on the request the paid call would build,
    rendered exactly as the paid tool renders it; None when it passes. It may run the
    backend's free probes (pi's auth check and model lookup), never the model. The paid
    call validates again: this is a preview, not a reservation."""
    spec = prep.spec
    request = run_mod.build_request(spec, prompt, schema, cwd=spec.cwd)
    invalid = await asyncio.to_thread(prep.plugin.backend.validate_request, request)
    if invalid is None:
        invalid = await validate_request_async(prep.plugin.backend, request)
    if invalid is None:
        return None
    return render_failure(
        prep.plugin,
        invalid,
        prep.meta,
        kind=spec.kind,
        background=spec.background,
        job_max_seconds=spec.job_max_seconds,
        deadline_seconds=spec.timeout_seconds,
        tool=spec.tool,
    )


def _register_consult_preview(
    app: FastMCP,
    settings: Settings,
    registry: BackendRegistry,
) -> None:
    name = "amicus_consult_dry_run"

    @app.tool(
        name=name,
        annotations=annotations_for("free", settings),
        output_schema=CONSULT_DRY_RUN_SCHEMA,
        title="Preview a consult (free)",
        meta=lifecycle_meta(name),
        description=_CONSULT_DRY_RUN_DESC,
    )
    @guard(name)
    async def consult_preview(
        backend: BackendParam,
        question: QuestionParam,
        ctx: Context | None = None,
        workspace_root: WorkspaceRootParam = None,
        extra_context: ExtraContextParam = None,
        context_paths: ContextPathsParam = None,
        instructions_append: InstructionsAppendParam = None,
        model: ModelParam = None,
        reasoning_effort: ReasoningEffortParam = None,
        backend_options: BackendOptionsParam = None,
    ) -> dict[str, Any]:
        """Preview a consult call without spending."""
        err = blank_input_error(question, "question", name, backend)
        if err is not None:
            return err
        prep = await prepare_run(
            registry=registry,
            settings=settings,
            tool_name=name,
            verb="consult",
            backend=backend,
            backend_options=backend_options,
            ctx=ctx,
            workspace_root=workspace_root,
            model=model,
            reasoning_effort=reasoning_effort,
            timeout_seconds=None,
            instructions_append=instructions_append,
            extra_context=extra_context,
            question=question,
            paths=context_paths,
        )
        if isinstance(prep, dict):
            return prep
        spec, meta = prep.spec, prep.meta
        packed = None
        if run_mod.packs_files(spec):
            packed = await asyncio.to_thread(review.gather_context, spec, meta, prep.plugin)
            if isinstance(packed, dict):
                return packed
        prompt, schema = run_mod.frame(
            spec, None, prep.plugin, files_text=packed.text if packed else None
        )
        refused = await _refusal(prep, prompt, schema)
        if refused is not None:
            return refused
        # "replace", as the pack's own accounting and the backend's stdin writer use: a
        # tracked file that is not UTF-8 reaches here as lone surrogates.
        prompt_bytes = len(prompt.encode("utf-8", "replace"))
        warnings: list[str] = []
        redaction_summary = _pack_redaction(packed, warnings)
        advisory = deadline_advisory(
            True, prompt_bytes, spec.reasoning_effort, spec.timeout_seconds, "amicus_consult_async"
        )
        if advisory:
            warnings.append(advisory)
        return dump_success(
            ConsultDryRunResult(
                backend=backend,
                would_call_model=True,
                context_paths=context_paths,
                prompt_bytes=prompt_bytes,
                context_bytes=packed.diff_bytes if packed is not None else None,
                max_input_bytes=spec.max_input_bytes,
                context_summary=meta.context_summary,
                redaction=redaction_summary,
                model=spec.model,
                reasoning_effort=spec.reasoning_effort,
                backend_options=spec.options,
                workspace=_workspace(prep),
                warnings=warnings,
                meta=meta,
            )
        )


def _register_review_preview(
    app: FastMCP,
    settings: Settings,
    registry: BackendRegistry,
) -> None:
    name = "amicus_review_changes_dry_run"

    @app.tool(
        name=name,
        annotations=annotations_for("free", settings),
        output_schema=DRY_RUN_SCHEMA,
        title="Preview a review (free)",
        meta=lifecycle_meta(name),
        description=_DRY_RUN_DESC,
    )
    @guard(name)
    async def review_preview(
        backend: BackendParam,
        ctx: Context | None = None,
        scope: ScopeParam = "working_tree",
        base: BaseParam = None,
        commit: CommitParam = None,
        paths: PathsParam = None,
        untracked: UntrackedParam = "explicit_only",
        workspace_root: WorkspaceRootParam = None,
        extra_context: ExtraContextParam = None,
        focus: FocusParam = None,
        instructions_append: InstructionsAppendParam = None,
        model: ModelParam = None,
        reasoning_effort: ReasoningEffortParam = None,
        backend_options: BackendOptionsParam = None,
    ) -> dict[str, Any]:
        """Preview a review call without spending."""
        prep = await prepare_run(
            registry=registry,
            settings=settings,
            tool_name=name,
            verb="review_changes",
            backend=backend,
            backend_options=backend_options,
            ctx=ctx,
            workspace_root=workspace_root,
            model=model,
            reasoning_effort=reasoning_effort,
            timeout_seconds=None,
            instructions_append=instructions_append,
            extra_context=extra_context,
            scope=scope,
            base=base,
            commit=commit,
            paths=paths,
            untracked=untracked,
            focus=focus,
        )
        if isinstance(prep, dict):
            return prep
        spec, meta = prep.spec, prep.meta
        gathered = await asyncio.to_thread(review.gather, spec, meta, prep.plugin)
        warnings: list[str] = []
        if isinstance(gathered, dict):
            if gathered.get("ok") is not True:
                return gathered
            would_call_model, prompt_bytes = False, 0
            warnings.append(gathered["summary"])
            # The not_run envelope already carries the coverage the paid call would report.
            coverage = Coverage.model_validate(gathered["coverage"])
        else:
            # Only a call that would run the model is validated: the paid review returns
            # the not_run envelope above before its backend ever sees the request.
            prompt, schema = run_mod.frame(spec, gathered.text, prep.plugin)
            refused = await _refusal(prep, prompt, schema)
            if refused is not None:
                return refused
            coverage = review.build_coverage(scope, gathered, focused=review.is_focused(spec))
            would_call_model, prompt_bytes = True, len(prompt.encode("utf-8"))
            if gathered.truncated and gathered.truncation_hint:
                warnings.append(gathered.truncation_hint)
            if gathered.redacted_paths:
                warnings.append(
                    f"{len(gathered.redacted_paths)} path(s) had secrets redacted: "
                    f"{', '.join(gathered.redacted_paths)}"
                )
        advisory = deadline_advisory(
            would_call_model,
            prompt_bytes,
            spec.reasoning_effort,
            spec.timeout_seconds,
            "amicus_review_changes_async",
        )
        if advisory:
            warnings.append(advisory)
        return dump_success(
            DryRunResult(
                backend=backend,
                would_call_model=would_call_model,
                scope=scope,
                base=base,
                commit=commit,
                paths=paths,
                prompt_bytes=prompt_bytes,
                coverage=coverage,
                max_input_bytes=spec.max_input_bytes,
                context_summary=meta.context_summary,
                model=spec.model,
                reasoning_effort=spec.reasoning_effort,
                backend_options=spec.options,
                workspace=_workspace(prep),
                warnings=warnings,
                meta=meta,
            )
        )


def _register_adversarial_preview(
    app: FastMCP,
    settings: Settings,
    registry: BackendRegistry,
) -> None:
    name = "amicus_adversarial_review_dry_run"

    @app.tool(
        name=name,
        annotations=annotations_for("free", settings),
        output_schema=ADVERSARIAL_DRY_RUN_SCHEMA,
        title="Preview an adversarial critique (free)",
        meta=lifecycle_meta(name),
        description=_ADVERSARIAL_DRY_RUN_DESC,
    )
    @guard(name)
    async def adversarial_preview(
        backend: BackendParam,
        target: TargetParam,
        ctx: Context | None = None,
        evidence: EvidenceParam = None,
        scope: OptionalScopeParam = None,
        base: BaseParam = None,
        commit: CommitParam = None,
        paths: PathsParam = None,
        untracked: UntrackedParam = "explicit_only",
        context_paths: ContextPathsParam = None,
        focus: FocusParam = None,
        workspace_root: WorkspaceRootParam = None,
        extra_context: ExtraContextParam = None,
        model: ModelParam = None,
        reasoning_effort: ReasoningEffortParam = None,
        backend_options: BackendOptionsParam = None,
    ) -> dict[str, Any]:
        """Preview an adversarial review call without spending."""
        err = blank_input_error(target, "target", name, backend)
        if err is not None:
            return err
        prep = await prepare_run(
            registry=registry,
            settings=settings,
            tool_name=name,
            verb="adversarial_review",
            backend=backend,
            backend_options=backend_options,
            ctx=ctx,
            workspace_root=workspace_root,
            model=model,
            reasoning_effort=reasoning_effort,
            timeout_seconds=None,
            extra_context=extra_context,
            focus=focus,
            scope=scope,
            base=base,
            commit=commit,
            paths=paths,
            untracked=untracked,
            target=target,
            evidence=evidence,
            context_paths=context_paths,
        )
        if isinstance(prep, dict):
            return prep
        spec, meta = prep.spec, prep.meta
        composed = await asyncio.to_thread(run_mod.compose, spec, meta, prep.plugin)
        warnings: list[str] = []
        redaction_summary: RedactionSummary | None = None
        if isinstance(composed, dict):
            if composed.get("ok") is not True:
                return composed
            would_call_model = False
            prompt_bytes = 0
            context_bytes = None
            warnings.append(composed["summary"])
            coverage = Coverage.model_validate(composed["coverage"])
        else:
            refused = await _refusal(prep, composed.prompt, composed.schema)
            if refused is not None:
                return refused
            would_call_model = True
            prompt_bytes = len(composed.prompt.encode("utf-8", "replace"))
            context_bytes = composed.packed.diff_bytes if composed.packed is not None else None
            coverage = composed.coverage
            if composed.diff is not None:
                if composed.diff.truncated and composed.diff.truncation_hint:
                    warnings.append(composed.diff.truncation_hint)
                if composed.diff.redacted_paths:
                    warnings.append(
                        f"{len(composed.diff.redacted_paths)} path(s) had secrets redacted: "
                        f"{', '.join(composed.diff.redacted_paths)}"
                    )
            redaction_summary = _pack_redaction(composed.packed, warnings)
        advisory = deadline_advisory(
            would_call_model,
            prompt_bytes,
            spec.reasoning_effort,
            spec.timeout_seconds,
            "amicus_adversarial_review_async",
        )
        if advisory:
            warnings.append(advisory)
        return dump_success(
            AdversarialDryRunResult(
                backend=backend,
                would_call_model=would_call_model,
                scope=scope,
                base=base,
                commit=commit,
                paths=paths,
                context_paths=context_paths,
                prompt_bytes=prompt_bytes,
                context_bytes=context_bytes,
                coverage=coverage,
                max_input_bytes=spec.max_input_bytes,
                context_summary=meta.context_summary,
                redaction=redaction_summary,
                model=spec.model,
                reasoning_effort=spec.reasoning_effort,
                backend_options=spec.options,
                workspace=_workspace(prep),
                warnings=warnings,
                meta=meta,
            )
        )


def register(app: FastMCP, settings: Settings, registry: BackendRegistry) -> tuple[str, ...]:
    _register_consult_preview(app, settings, registry)
    _register_review_preview(app, settings, registry)

    @app.tool(
        name="amicus_delegate_dry_run",
        annotations=annotations_for("free", settings),
        output_schema=DELEGATE_DRY_RUN_SCHEMA,
        title="Preview a delegate (free)",
        meta=lifecycle_meta("amicus_delegate_dry_run"),
        description=_DELEGATE_DRY_RUN_DESC,
    )
    @guard("amicus_delegate_dry_run")
    async def amicus_delegate_dry_run(
        backend: BackendParam,
        task: TaskParam,
        ctx: Context | None = None,
        workspace_root: WorkspaceRootParam = None,
        model: ModelParam = None,
        reasoning_effort: ReasoningEffortParam = None,
        backend_options: BackendOptionsParam = None,
    ) -> dict[str, Any]:
        """Preview a delegate call without spending."""
        err = blank_input_error(task, "task", "amicus_delegate_dry_run", backend)
        if err is not None:
            return err
        prep = await prepare_run(
            registry=registry,
            settings=settings,
            tool_name="amicus_delegate_dry_run",
            verb="delegate",
            backend=backend,
            backend_options=backend_options,
            ctx=ctx,
            workspace_root=workspace_root,
            model=model,
            reasoning_effort=reasoning_effort,
            timeout_seconds=None,
            task=task,
        )
        if isinstance(prep, dict):
            return prep
        spec, meta = prep.spec, prep.meta
        try:
            plan = await asyncio.to_thread(worktree.plan, spec.cwd, timeout=spec.git_timeout)
        except worktree.NotAGitRepoError as exc:
            return error_envelope(
                "not_a_git_repo",
                redaction.sanitize_echo_prose(str(exc)),
                meta,
                plugin=prep.plugin,
                details=ErrorDetail(field="workspace_root"),
            )
        except gitdiff.WorkspaceMissingError:
            # The directory passed resolution and vanished before plan() ran (#248).
            return error_envelope(
                "invalid_workspace_root",
                "the workspace directory no longer exists",
                meta,
                plugin=prep.plugin,
                details=ErrorDetail(
                    field="workspace_root", reason=ws.vanished_reason(meta.workspace_source)
                ),
            )
        except (worktree.NoCommitsError, worktree.WorktreeError) as exc:
            return error_envelope(
                "worktree_error",
                redaction.sanitize_echo_prose(str(exc))[:300],
                meta,
                plugin=prep.plugin,
            )
        prompt, schema = run_mod.frame(spec, None, prep.plugin)
        refused = await _refusal(prep, prompt, schema)
        if refused is not None:
            return refused
        task_bytes = len(task.encode("utf-8"))
        prompt_bytes = len(prompt.encode("utf-8"))
        warnings: list[str] = []
        advisory = deadline_advisory(
            True, prompt_bytes, spec.reasoning_effort, spec.timeout_seconds, "amicus_delegate_async"
        )
        if advisory:
            warnings.append(advisory)
        if plan.uncommitted_tracked_files:
            warnings.append(
                f"{plan.uncommitted_tracked_files} uncommitted tracked change(s) would be "
                f"replayed into the worktree; untracked files ({plan.untracked_files}) are "
                "never copied."
            )
        return dump_success(
            DelegateDryRunResult(
                backend=backend,
                task_bytes=task_bytes,
                worktree=WorktreePlan(baseline_ref=plan.head_commit, prefix=WORKTREE_PREFIX),
                model=spec.model,
                reasoning_effort=spec.reasoning_effort,
                backend_options=spec.options,
                workspace=_workspace(prep),
                warnings=warnings,
                meta=meta,
            )
        )

    _register_adversarial_preview(app, settings, registry)

    return (
        "amicus_consult_dry_run",
        "amicus_review_changes_dry_run",
        "amicus_delegate_dry_run",
        "amicus_adversarial_review_dry_run",
    )
