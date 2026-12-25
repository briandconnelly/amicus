"""amicus_review_changes(_async) and amicus_adversarial_review(_async)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastmcp import Context

from amicus.jobs import lifecycle, lookup
from amicus.schemas.params import (
    AdversarialBackendParam,
    AdversarialModelParam,
    BackendOptionsParam,
    BackendParam,
    BaseParam,
    CommitParam,
    ContextPathsParam,
    DetailParam,
    EvidenceParam,
    ExtraContextParam,
    FocusParam,
    IdempotencyKeyParam,
    InstructionsAppendParam,
    ModelParam,
    OptionalScopeParam,
    PathsParam,
    ReasoningEffortParam,
    ScopeParam,
    TargetParam,
    TimeoutSecondsParam,
    UntrackedParam,
    WorkspaceRootParam,
)
from amicus.schemas.results import (
    ADVERSARIAL_RESULT_SCHEMA,
    JOB_STARTED_SCHEMA,
    REVIEW_RESULT_SCHEMA,
)
from amicus.tools import _resolve
from amicus.tools._guard import guard
from amicus.tools._meta import annotations_for, lifecycle_meta
from amicus.tools._prepare import prepare_run

if TYPE_CHECKING:  # pragma: no cover
    from fastmcp import FastMCP

    from amicus.config import Settings
    from amicus.registry import BackendRegistry

# Each description as named parts (see `_resolve.describe`), so the twins can be compared.
# Decided before any backend runs, so it is as true of the job an `_async` twin starts as of
# a sync call: that job delivers not_run and nothing was spent. One constant per pair.
_REVIEW_EMPTY_SCOPE = "An empty scope returns review_status=not_run with no spend."
_ADV_EMPTY_SCOPE = (
    "An attached scope that gathers nothing returns review_status=not_run with no spend."
)
# One egress statement and one feature gate per pair: a host may show a twin's description
# alone, at an approval prompt, so "Same egress." disclosed nothing there.
_REVIEW_EGRESS = (
    "Egress: sends the bounded, secret-redacted diff plus raw focus, extra_context and "
    f"instructions_append to the backend's provider. {_resolve.BACKEND_READS}"
)
_ADV_EGRESS = (
    "Egress: sends target, evidence, focus and extra_context raw, and the diff and packed "
    f"files secret-redacted (best effort), to the backend's provider. {_resolve.BACKEND_READS}"
)
_ADV_FEATURE_GATE = (
    "Claude only (feature adversarial_review): backend_unavailable unless claude is enabled."
)
# One task sentence per pair, so a twin says what it is for and not only how to poll.
_REVIEW_WHAT = (
    "Structured review by `backend` of changes gathered from git — working_tree, "
    "branch, or commit — with verdict, confidence and findings; use amicus_consult for a "
    "pasted diff."
)
_ADV_WHAT = (
    "A fixed adversarial critic on `backend` attacks `target` (a plan, claim or "
    "decision) using `evidence`, an optionally attached git diff and the tracked "
    "files `context_paths` names; the critic "
    "stance is the product, so there is no instructions_append."
)
DESCRIPTION_PARTS: dict[str, dict[str, str]] = {
    "amicus_review_changes": {
        "what": _REVIEW_WHAT,
        "first_use": _resolve.FIRST_USE,
        "annotations": _resolve.ANNOTATIONS_SCOPE,
        "egress": _REVIEW_EGRESS,
        "empty_scope": _REVIEW_EMPTY_SCOPE,
        "job": "Recorded as a job (meta.job_id).",
        "retention": _resolve.RECORD_RETENTION,
        "prefer_async": (
            "Prefer amicus_review_changes_async for a multi-file or whole-branch review that "
            "can exceed the deadline."
        ),
        "pi_rename": _resolve.PI_COMMANDS_RENAME,
    },
    "amicus_review_changes_async": {
        "what": _REVIEW_WHAT,
        "handle": _resolve.ASYNC_HANDLE,
        "first_use": _resolve.FIRST_USE,
        "annotations": _resolve.ANNOTATIONS_SCOPE,
        "egress": _REVIEW_EGRESS,
        "spend": "Starting a job commits to spend.",
        "empty_scope": _REVIEW_EMPTY_SCOPE,
        "retention": _resolve.RECORD_RETENTION,
        "deadline": "Deadline: AMICUS_JOB_MAX_SECONDS (default 1800s).",
        "pi_rename": _resolve.PI_COMMANDS_RENAME,
    },
    "amicus_adversarial_review": {
        "what": _ADV_WHAT,
        "feature_gate": _ADV_FEATURE_GATE,
        "first_use": _resolve.FIRST_USE,
        "annotations": _resolve.ANNOTATIONS_SCOPE,
        "egress": _ADV_EGRESS,
        "empty_scope": _ADV_EMPTY_SCOPE,
        "job": "Recorded as a job (meta.job_id).",
        "retention": _resolve.RECORD_RETENTION,
        "prefer_async": (
            "Prefer amicus_adversarial_review_async for a high-effort critique that can "
            "exceed the deadline."
        ),
    },
    "amicus_adversarial_review_async": {
        "what": _ADV_WHAT,
        "handle": _resolve.ASYNC_HANDLE,
        "feature_gate": _ADV_FEATURE_GATE,
        "first_use": _resolve.FIRST_USE,
        "annotations": _resolve.ANNOTATIONS_SCOPE,
        "egress": _ADV_EGRESS,
        "spend": "Starting a job commits to spend.",
        "empty_scope": _ADV_EMPTY_SCOPE,
        "retention": _resolve.RECORD_RETENTION,
        "deadline": "Deadline: AMICUS_JOB_MAX_SECONDS (default 1800s).",
    },
}
_REVIEW_DESC = _resolve.describe(DESCRIPTION_PARTS["amicus_review_changes"])
_REVIEW_ASYNC_DESC = _resolve.describe(DESCRIPTION_PARTS["amicus_review_changes_async"])
_ADV_DESC = _resolve.describe(DESCRIPTION_PARTS["amicus_adversarial_review"])
_ADV_ASYNC_DESC = _resolve.describe(DESCRIPTION_PARTS["amicus_adversarial_review_async"])


def register_review_changes(
    app: FastMCP, settings: Settings, registry: BackendRegistry, tasks_active: bool
) -> tuple[str, ...]:
    @app.tool(
        name="amicus_review_changes",
        annotations=annotations_for("active", settings),
        output_schema=REVIEW_RESULT_SCHEMA,
        title="Review git changes (paid)",
        meta=lifecycle_meta("amicus_review_changes"),
        description=_resolve.with_task_return(_REVIEW_DESC, tasks_active),
        task=tasks_active,
    )
    @guard("amicus_review_changes")
    async def amicus_review_changes(
        backend: BackendParam,
        ctx: Context | None = None,
        scope: ScopeParam = "working_tree",
        base: BaseParam = None,
        commit: CommitParam = None,
        paths: PathsParam = None,
        untracked: UntrackedParam = "explicit_only",
        focus: FocusParam = None,
        workspace_root: WorkspaceRootParam = None,
        extra_context: ExtraContextParam = None,
        instructions_append: InstructionsAppendParam = None,
        model: ModelParam = None,
        reasoning_effort: ReasoningEffortParam = None,
        timeout_seconds: TimeoutSecondsParam = None,
        detail: DetailParam = "summary",
        idempotency_key: IdempotencyKeyParam = None,
        backend_options: BackendOptionsParam = None,
    ) -> dict[str, Any]:
        """Review changes from git with the selected backend."""
        prep = await prepare_run(
            registry=registry,
            settings=settings,
            tool_name="amicus_review_changes",
            verb="review_changes",
            backend=backend,
            backend_options=backend_options,
            ctx=ctx,
            workspace_root=workspace_root,
            model=model,
            reasoning_effort=reasoning_effort,
            timeout_seconds=timeout_seconds,
            background=idempotency_key is not None,
            keyed=idempotency_key is not None,
            instructions_append=instructions_append,
            extra_context=extra_context,
            focus=focus,
            scope=scope,
            base=base,
            commit=commit,
            paths=paths,
            untracked=untracked,
        )
        if isinstance(prep, dict):
            return prep
        return await lifecycle.run_sync(
            lifecycle.job_store(settings),
            prep.spec,
            prep.meta,
            prep.plugin,
            timeout=prep.wait_seconds,
            detail=detail,
            ctx=ctx,
            task_map=lookup.task_map(settings),
            idempotency_key=idempotency_key,
        )

    @app.tool(
        name="amicus_review_changes_async",
        annotations=annotations_for("active", settings),
        output_schema=JOB_STARTED_SCHEMA,
        title="Start a background review (paid)",
        meta=lifecycle_meta("amicus_review_changes_async"),
        description=_REVIEW_ASYNC_DESC,
    )
    @guard("amicus_review_changes_async")
    async def amicus_review_changes_async(
        backend: BackendParam,
        ctx: Context | None = None,
        scope: ScopeParam = "working_tree",
        base: BaseParam = None,
        commit: CommitParam = None,
        paths: PathsParam = None,
        untracked: UntrackedParam = "explicit_only",
        focus: FocusParam = None,
        workspace_root: WorkspaceRootParam = None,
        extra_context: ExtraContextParam = None,
        instructions_append: InstructionsAppendParam = None,
        model: ModelParam = None,
        reasoning_effort: ReasoningEffortParam = None,
        idempotency_key: IdempotencyKeyParam = None,
        backend_options: BackendOptionsParam = None,
    ) -> dict[str, Any]:
        """Start a background review with the selected backend."""
        prep = await prepare_run(
            registry=registry,
            settings=settings,
            tool_name="amicus_review_changes_async",
            verb="review_changes",
            backend=backend,
            backend_options=backend_options,
            ctx=ctx,
            workspace_root=workspace_root,
            model=model,
            reasoning_effort=reasoning_effort,
            timeout_seconds=None,
            background=True,
            keyed=idempotency_key is not None,
            instructions_append=instructions_append,
            extra_context=extra_context,
            focus=focus,
            scope=scope,
            base=base,
            commit=commit,
            paths=paths,
            untracked=untracked,
        )
        if isinstance(prep, dict):
            return prep
        return await lifecycle.start_async(
            lifecycle.job_store(settings),
            prep.spec,
            prep.meta,
            prep.plugin,
            deadline=prep.spec.timeout_seconds,
            idempotency_key=idempotency_key,
        )

    return ("amicus_review_changes", "amicus_review_changes_async")


def register_adversarial(
    app: FastMCP, settings: Settings, registry: BackendRegistry, tasks_active: bool
) -> tuple[str, ...]:
    @app.tool(
        name="amicus_adversarial_review",
        annotations=annotations_for("active", settings),
        output_schema=ADVERSARIAL_RESULT_SCHEMA,
        title="Adversarial critique of a plan or claim (paid)",
        meta=lifecycle_meta("amicus_adversarial_review"),
        description=_resolve.with_task_return(_ADV_DESC, tasks_active),
        task=tasks_active,
    )
    @guard("amicus_adversarial_review")
    async def amicus_adversarial_review(
        backend: AdversarialBackendParam,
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
        model: AdversarialModelParam = None,
        reasoning_effort: ReasoningEffortParam = None,
        timeout_seconds: TimeoutSecondsParam = None,
        detail: DetailParam = "summary",
        idempotency_key: IdempotencyKeyParam = None,
        backend_options: BackendOptionsParam = None,
    ) -> dict[str, Any]:
        """Attack a target with a fixed adversarial critic on the selected backend."""
        err = _resolve.blank_input_error(target, "target", "amicus_adversarial_review", backend)
        if err is not None:
            return err
        prep = await prepare_run(
            registry=registry,
            settings=settings,
            tool_name="amicus_adversarial_review",
            verb="adversarial_review",
            backend=backend,
            backend_options=backend_options,
            ctx=ctx,
            workspace_root=workspace_root,
            model=model,
            reasoning_effort=reasoning_effort,
            timeout_seconds=timeout_seconds,
            background=idempotency_key is not None,
            keyed=idempotency_key is not None,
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
        return await lifecycle.run_sync(
            lifecycle.job_store(settings),
            prep.spec,
            prep.meta,
            prep.plugin,
            timeout=prep.wait_seconds,
            detail=detail,
            ctx=ctx,
            task_map=lookup.task_map(settings),
            idempotency_key=idempotency_key,
        )

    @app.tool(
        name="amicus_adversarial_review_async",
        annotations=annotations_for("active", settings),
        output_schema=JOB_STARTED_SCHEMA,
        title="Start a background adversarial critique (paid)",
        meta=lifecycle_meta("amicus_adversarial_review_async"),
        description=_ADV_ASYNC_DESC,
    )
    @guard("amicus_adversarial_review_async")
    async def amicus_adversarial_review_async(
        backend: AdversarialBackendParam,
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
        model: AdversarialModelParam = None,
        reasoning_effort: ReasoningEffortParam = None,
        idempotency_key: IdempotencyKeyParam = None,
        backend_options: BackendOptionsParam = None,
    ) -> dict[str, Any]:
        """Start a background adversarial critique on the selected backend."""
        err = _resolve.blank_input_error(
            target, "target", "amicus_adversarial_review_async", backend
        )
        if err is not None:
            return err
        prep = await prepare_run(
            registry=registry,
            settings=settings,
            tool_name="amicus_adversarial_review_async",
            verb="adversarial_review",
            backend=backend,
            backend_options=backend_options,
            ctx=ctx,
            workspace_root=workspace_root,
            model=model,
            reasoning_effort=reasoning_effort,
            timeout_seconds=None,
            background=True,
            keyed=idempotency_key is not None,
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
        return await lifecycle.start_async(
            lifecycle.job_store(settings),
            prep.spec,
            prep.meta,
            prep.plugin,
            deadline=prep.spec.timeout_seconds,
            idempotency_key=idempotency_key,
        )

    return ("amicus_adversarial_review", "amicus_adversarial_review_async")
