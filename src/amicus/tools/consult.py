"""amicus_consult and amicus_consult_async."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastmcp import Context

from amicus.jobs import lifecycle, lookup
from amicus.schemas.params import (
    BackendOptionsParam,
    BackendParam,
    ContextPathsParam,
    DetailParam,
    ExtraContextParam,
    IdempotencyKeyParam,
    InstructionsAppendParam,
    ModelParam,
    QuestionParam,
    ReasoningEffortParam,
    TimeoutSecondsParam,
    WorkspaceRootParam,
)
from amicus.schemas.results import CONSULT_RESULT_SCHEMA, JOB_STARTED_SCHEMA
from amicus.tools import _resolve
from amicus.tools._guard import guard
from amicus.tools._meta import annotations_for, lifecycle_meta
from amicus.tools._prepare import prepare_run

if TYPE_CHECKING:  # pragma: no cover
    from fastmcp import FastMCP

    from amicus.config import Settings
    from amicus.registry import BackendRegistry

_EGRESS = (
    "Egress: sends question, extra_context and instructions_append raw to the backend's "
    "provider, and the tracked files context_paths names, best-effort secret-redacted; the "
    "backend can read files outside the workspace."
)
# One task sentence for the pair, so the twin says what it is for and not only how to poll.
_WHAT = "Get a second opinion or Q&A from `backend` on a question, design or pasted diff."
_ROUTE = (
    "Use amicus_review_changes when the diff is in git, and amicus_adversarial_review "
    "(claude only) to deliberately challenge a plan, claim or decision."
)
# What "read-only" means here, beside what it does not cover (the part after it is pi's
# startup rename). It states the control amicus sets on each backend, not an outcome: codex
# inherits the user's config by default, MCP servers included, and those run outside its
# sandbox; claude's inherit/scoped modes run the workspace's hooks, and every mode runs
# managed plugins' hooks; neither is the model
# writing through a tool amicus gave it, and both can change files.
_ACCESS = (
    "Runs read-only (codex in an OS sandbox; claude and pi without write tools), which "
    "does not bound a CLI's own configured tools and hooks, or its startup:"
)
# Each description as named parts (see `_resolve.describe`), so the twins can be compared.
DESCRIPTION_PARTS: dict[str, dict[str, str]] = {
    "amicus_consult": {
        "what": _WHAT,
        "route": _ROUTE,
        "first_use": _resolve.FIRST_USE,
        "annotations": _resolve.ANNOTATIONS_SCOPE,
        "access": _ACCESS,
        "pi_rename": _resolve.PI_COMMANDS_RENAME,
        "egress": _EGRESS,
        "job": "Recorded as a job (meta.job_id).",
        "retention": _resolve.RECORD_RETENTION,
        "prefer_async": (
            "Prefer amicus_consult_async for a high-effort or broad repo-grounded consult "
            "that can exceed the deadline."
        ),
    },
    "amicus_consult_async": {
        "what": _WHAT,
        "handle": _resolve.ASYNC_HANDLE,
        "route": _ROUTE,
        "first_use": _resolve.FIRST_USE,
        "annotations": _resolve.ANNOTATIONS_SCOPE,
        "access": _ACCESS,
        "pi_rename": _resolve.PI_COMMANDS_RENAME,
        "egress": _EGRESS,
        "spend": "Starting a job commits to spend.",
        "retention": _resolve.RECORD_RETENTION,
        "deadline": "Deadline: AMICUS_JOB_MAX_SECONDS (default 1800s).",
    },
}
_DESC = _resolve.describe(DESCRIPTION_PARTS["amicus_consult"])
_ASYNC_DESC = _resolve.describe(DESCRIPTION_PARTS["amicus_consult_async"])


def register(
    app: FastMCP, settings: Settings, registry: BackendRegistry, tasks_active: bool
) -> tuple[str, ...]:
    @app.tool(
        name="amicus_consult",
        annotations=annotations_for("active", settings),
        output_schema=CONSULT_RESULT_SCHEMA,
        title="Consult a backend model (paid)",
        meta=lifecycle_meta("amicus_consult"),
        description=_resolve.with_task_return(_DESC, tasks_active),
        task=tasks_active,
    )
    @guard("amicus_consult")
    async def amicus_consult(
        backend: BackendParam,
        question: QuestionParam,
        ctx: Context | None = None,
        workspace_root: WorkspaceRootParam = None,
        extra_context: ExtraContextParam = None,
        context_paths: ContextPathsParam = None,
        instructions_append: InstructionsAppendParam = None,
        model: ModelParam = None,
        reasoning_effort: ReasoningEffortParam = None,
        timeout_seconds: TimeoutSecondsParam = None,
        detail: DetailParam = "summary",
        idempotency_key: IdempotencyKeyParam = None,
        backend_options: BackendOptionsParam = None,
    ) -> dict[str, Any]:
        """Consult the selected backend for a read-only second opinion."""
        err = _resolve.blank_input_error(question, "question", "amicus_consult", backend)
        if err is not None:
            return err
        prep = await prepare_run(
            registry=registry,
            settings=settings,
            tool_name="amicus_consult",
            verb="consult",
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
            question=question,
            paths=context_paths,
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
        name="amicus_consult_async",
        annotations=annotations_for("active", settings),
        output_schema=JOB_STARTED_SCHEMA,
        title="Start a background consult (paid)",
        meta=lifecycle_meta("amicus_consult_async"),
        description=_ASYNC_DESC,
    )
    @guard("amicus_consult_async")
    async def amicus_consult_async(
        backend: BackendParam,
        question: QuestionParam,
        ctx: Context | None = None,
        workspace_root: WorkspaceRootParam = None,
        extra_context: ExtraContextParam = None,
        context_paths: ContextPathsParam = None,
        instructions_append: InstructionsAppendParam = None,
        model: ModelParam = None,
        reasoning_effort: ReasoningEffortParam = None,
        idempotency_key: IdempotencyKeyParam = None,
        backend_options: BackendOptionsParam = None,
    ) -> dict[str, Any]:
        """Start a background consult on the selected backend."""
        err = _resolve.blank_input_error(question, "question", "amicus_consult_async", backend)
        if err is not None:
            return err
        prep = await prepare_run(
            registry=registry,
            settings=settings,
            tool_name="amicus_consult_async",
            verb="consult",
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
            question=question,
            paths=context_paths,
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

    return ("amicus_consult", "amicus_consult_async")
