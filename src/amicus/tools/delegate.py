"""amicus_delegate and amicus_delegate_async."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastmcp import Context

from amicus.jobs import lifecycle, lookup
from amicus.schemas.params import (
    BackendOptionsParam,
    BackendParam,
    DelegateDetailParam,
    IdempotencyKeyParam,
    ModelParam,
    ReasoningEffortParam,
    TaskParam,
    TimeoutSecondsParam,
    WorkspaceRootParam,
)
from amicus.schemas.results import DELEGATE_RESULT_SCHEMA, JOB_STARTED_SCHEMA
from amicus.tools import _resolve
from amicus.tools._guard import guard
from amicus.tools._meta import annotations_for, lifecycle_meta
from amicus.tools._prepare import prepare_run

if TYPE_CHECKING:  # pragma: no cover
    from fastmcp import FastMCP

    from amicus.config import Settings
    from amicus.registry import BackendRegistry

# One egress statement and one feature gate for the pair: a host may show the twin's
# description alone, so "Same egress and feature gate." disclosed nothing there. A delegate
# backend always reads: the worktree is what it works on.
_FEATURE_GATE = (
    "codex, claude, pi (feature delegate); claude runs edit-only (--restricted, no shell); "
    "pi has no OS sandbox or network block."
)
_EGRESS = (
    "Egress: sends task raw to the backend's provider, and the backend reads the worktree "
    "and can read files beyond it, unredacted; a backend sandbox may also write the OS temp "
    "roots, which are neither in the diff nor cleaned up."
)
# One task sentence for the pair, so the twin says what it is for and not only how to poll.
_WHAT = (
    "`backend` implements a coding `task` in a throwaway git worktree seeded from tracked "
    "state; the result is a diff, which amicus does not apply."
)
# Each description as named parts (see `_resolve.describe`), so the twins can be compared.
DESCRIPTION_PARTS: dict[str, dict[str, str]] = {
    "amicus_delegate": {
        "what": _WHAT,
        "feature_gate": _FEATURE_GATE,
        "first_use": _resolve.FIRST_USE,
        "annotations": _resolve.ANNOTATIONS_SCOPE,
        "egress": _EGRESS,
        "job": "Recorded as a job (meta.job_id).",
        "retention": _resolve.RECORD_RETENTION,
        "prefer_async": (
            "Prefer amicus_delegate_async for all but a small task: implementation work can "
            "exceed the deadline."
        ),
    },
    "amicus_delegate_async": {
        "what": _WHAT,
        "handle": (
            "Runs in the background and returns a job handle: poll amicus_job_status "
            "while status is running, then read it with amicus_job_export_diff (the diff to "
            "a new file) or amicus_job_result; either takes a wait_seconds to wait and read "
            "in one call."
        ),
        "feature_gate": _FEATURE_GATE,
        "first_use": _resolve.FIRST_USE,
        "annotations": _resolve.ANNOTATIONS_SCOPE,
        "egress": _EGRESS,
        "spend": "Starting a job commits to spend.",
        "retention": _resolve.RECORD_RETENTION,
        "deadline": (
            "Deadline: AMICUS_JOB_MAX_SECONDS (default 1800s); the backend stops a short "
            "reserve before it and the timeout error carries its incomplete diff as "
            "`partial`."
        ),
        "task_scope": "Keep slow verification such as a full test suite out of the task.",
    },
}
_DESC = _resolve.describe(DESCRIPTION_PARTS["amicus_delegate"])
_ASYNC_DESC = _resolve.describe(DESCRIPTION_PARTS["amicus_delegate_async"])


def register(
    app: FastMCP, settings: Settings, registry: BackendRegistry, tasks_active: bool
) -> tuple[str, ...]:
    @app.tool(
        name="amicus_delegate",
        annotations=annotations_for("active", settings),
        output_schema=DELEGATE_RESULT_SCHEMA,
        title="Delegate a coding task for a reviewable diff (paid)",
        meta=lifecycle_meta("amicus_delegate"),
        description=_resolve.with_task_return(_DESC, tasks_active),
        task=tasks_active,
    )
    @guard("amicus_delegate")
    async def amicus_delegate(
        backend: BackendParam,
        task: TaskParam,
        ctx: Context | None = None,
        workspace_root: WorkspaceRootParam = None,
        model: ModelParam = None,
        reasoning_effort: ReasoningEffortParam = None,
        timeout_seconds: TimeoutSecondsParam = None,
        detail: DelegateDetailParam = "summary",
        idempotency_key: IdempotencyKeyParam = None,
        backend_options: BackendOptionsParam = None,
    ) -> dict[str, Any]:
        """Delegate a task to the selected backend in a throwaway worktree."""
        err = _resolve.blank_input_error(task, "task", "amicus_delegate", backend)
        if err is not None:
            return err
        prep = await prepare_run(
            registry=registry,
            settings=settings,
            tool_name="amicus_delegate",
            verb="delegate",
            backend=backend,
            backend_options=backend_options,
            ctx=ctx,
            workspace_root=workspace_root,
            model=model,
            reasoning_effort=reasoning_effort,
            timeout_seconds=timeout_seconds,
            background=idempotency_key is not None,
            keyed=idempotency_key is not None,
            task=task,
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
        name="amicus_delegate_async",
        annotations=annotations_for("active", settings),
        output_schema=JOB_STARTED_SCHEMA,
        title="Start a background delegate (paid)",
        meta=lifecycle_meta("amicus_delegate_async"),
        description=_ASYNC_DESC,
    )
    @guard("amicus_delegate_async")
    async def amicus_delegate_async(
        backend: BackendParam,
        task: TaskParam,
        ctx: Context | None = None,
        workspace_root: WorkspaceRootParam = None,
        model: ModelParam = None,
        reasoning_effort: ReasoningEffortParam = None,
        idempotency_key: IdempotencyKeyParam = None,
        backend_options: BackendOptionsParam = None,
    ) -> dict[str, Any]:
        """Start a background delegate on the selected backend."""
        err = _resolve.blank_input_error(task, "task", "amicus_delegate_async", backend)
        if err is not None:
            return err
        prep = await prepare_run(
            registry=registry,
            settings=settings,
            tool_name="amicus_delegate_async",
            verb="delegate",
            backend=backend,
            backend_options=backend_options,
            ctx=ctx,
            workspace_root=workspace_root,
            model=model,
            reasoning_effort=reasoning_effort,
            timeout_seconds=None,
            background=True,
            keyed=idempotency_key is not None,
            task=task,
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

    return ("amicus_delegate", "amicus_delegate_async")
