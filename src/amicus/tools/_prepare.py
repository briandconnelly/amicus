"""The pre-spend preparation every paid sync tool and dry run shares, in the cheapest-first
order: options/availability/feature → placeholders → defaults → roots and host → workspace
(ADR 0003) → effort shape → instructions_append rules → input budget → delegate repo
preflight. Returns a `Prepared` (spec + meta + plugin) or a ready error envelope."""

from __future__ import annotations

import asyncio
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from amicus.errors import error_envelope
from amicus.orchestration import prompts, worktree
from amicus.orchestration import workspace as ws
from amicus.request import RunSpec, meta_for
from amicus.schemas import instructions
from amicus.schemas.envelope import ErrorDetail, InvalidArgument, Meta
from amicus.schemas.options import OPTION_ALLOWED_VALUES
from amicus.schemas.params import (
    MAX_TIMEOUT_SECONDS,
    MIN_TIMEOUT_SECONDS,
    reasoning_effort_shape_error,
)
from amicus.sdk.conventions import preflight
from amicus.sdk.core import redaction
from amicus.tools import _resolve

if TYPE_CHECKING:  # pragma: no cover
    from amicus.config import Settings
    from amicus.plugin import BackendPlugin
    from amicus.registry import BackendRegistry
    from amicus.schemas.options import BackendOptions

DEADLINE_ADVISORY_PROMPT_BYTES = 100_000
MODEL_FLAG = "--model"
_HIGH_EFFORTS = frozenset({"high", "xhigh"})


@dataclass
class Prepared:
    spec: RunSpec
    meta: Meta
    plugin: BackendPlugin
    # How long a sync tool waits for the run: the caller's timeout_seconds, clamped. Equal
    # to spec.timeout_seconds for an unkeyed sync call; a keyed sync call is prepared with
    # `background=True`, so its run gets the job deadline and only the wait is this (#66).
    wait_seconds: int


def clamp_timeout(value: int) -> int:
    return max(MIN_TIMEOUT_SECONDS, min(MAX_TIMEOUT_SECONDS, value))


def deadline_advisory(
    would_call_model: bool,
    prompt_bytes: int,
    effort: str | None,
    timeout_seconds: int,
    async_tool: str,
) -> str | None:
    if not would_call_model:
        return None
    if prompt_bytes <= DEADLINE_ADVISORY_PROMPT_BYTES and effort not in _HIGH_EFFORTS:
        return None
    return (
        f"This previewed call's prompt size or reasoning effort may exceed the "
        f"{timeout_seconds}s synchronous deadline; narrow the input, raise "
        f"timeout_seconds, or call {async_tool}: a background job is polled instead of "
        "terminated and runs to its own deadline (AMICUS_JOB_MAX_SECONDS)."
    )


def _placeholder_error(
    settings: Settings, plugin: BackendPlugin, meta: Meta
) -> dict[str, Any] | None:
    names = [*settings.placeholders, *plugin.env.report().placeholders]
    if not names:
        return None
    return error_envelope(
        "unexpanded_env_placeholder",
        redaction.sanitize_echo_prose(f"Unexpanded ${{...}} env placeholders: {', '.join(names)}."),
        meta,
        plugin=plugin,
        repair_alternative=(
            "These env vars are literal ${...}; your MCP host is not expanding env "
            "substitutions. Use an env_vars passthrough list, or set literal values."
        ),
    )


def model_flag_dropped(plugin: BackendPlugin) -> bool:
    """True when the backend help-gates --model and the installed CLI does not offer it, so
    the adapter would drop a selector silently. Runs the cached help probe (blocking)."""
    if MODEL_FLAG not in plugin.contract.help_gated_flags:
        return False
    return not preflight.is_supported(MODEL_FLAG, plugin.help_probe.flag_support())


async def _model_policy_error(
    settings: Settings, plugin: BackendPlugin, model: str | None, meta: Meta, tool_name: str
) -> dict[str, Any] | None:
    """AMICUS_DENY_MODELS, enforced pre-spend on the selector amicus would send (#547)."""
    if settings.model_policy_error is not None:
        return error_envelope(
            "model_policy_invalid",
            f"{settings.model_policy_error}; no paid call or dry run runs until it is fixed.",
            meta,
            plugin=plugin,
            failing_tool=tool_name,
        )
    backend = plugin.backend_id
    if not settings.model_policy.patterns_for(backend):
        return None
    if model is None or not model.strip():
        reason = (
            f"AMICUS_DENY_MODELS has rules for {backend} and this call names no model, so the "
            "CLI's own default cannot be checked; pass `model`, or have the operator set the "
            "backend's AMICUS_*_MODEL default."
        )
    elif (pattern := settings.model_policy.denied_by(backend, model)) is not None:
        reason = f"the model is denied for {backend} by AMICUS_DENY_MODELS pattern {pattern!r}."
    elif await asyncio.to_thread(model_flag_dropped, plugin):
        return error_envelope(
            "model_denied",
            f"AMICUS_DENY_MODELS has rules for {backend} and the installed CLI does not "
            "advertise --model, so the checked model could not be sent. No model call was made.",
            meta,
            plugin=plugin,
            failing_tool=tool_name,
            details=ErrorDetail(field="model", reason="model_flag_unsupported"),
            repair_next_step="install_backend",
            repair_tool="amicus_backends",
            repair_alternative=(
                "No model on this backend can pass while its CLI lacks --model: update the "
                "backend CLI, or pick another backend that supports this verb."
            ),
        )
    else:
        return None
    return error_envelope(
        "model_denied",
        redaction.sanitize_echo_prose(f"{reason} No model call was made."),
        meta,
        plugin=plugin,
        failing_tool=tool_name,
        details=ErrorDetail(field="model"),
    )


def _worktree_hint(workspace_root: str, roots: list[str]) -> str:
    """The recovery a linked worktree of a rooted checkout has (#267), or "". It names
    scope=commit alone: branch and working_tree scopes read the rooted checkout's own HEAD
    and working tree, not the worktree's. It first says the refusal is about the roots, so
    a caller does not learn that worktrees are unsupported (#406)."""
    checkout = ws.linked_worktree_checkout(workspace_root, roots)
    if checkout is None:
        return ""
    return (
        f"; it is in a linked git worktree of {checkout}, which is inside them and shares "
        "its commits. The refusal is about the client's roots, not about worktrees: a "
        "worktree inside the roots is accepted as workspace_root directly. From this client, "
        f"to review a worktree commit, pass workspace_root={checkout} with "
        "scope=commit and that commit's sha. From there the backend reads that checkout's "
        "files, and scope=branch and working_tree read its own HEAD and working tree, so the "
        "worktree's uncommitted changes are not reachable"
    )


async def _fill_default_effort(
    plugin: BackendPlugin, effort: str | None, model: str | None, meta: Meta
) -> tuple[str | None, bool]:
    """`effort`, or amicus's own default when neither the caller nor the backend's
    REASONING_EFFORT set one (#654), with whether the default chose it; meta records it.
    Asked only once the free local checks pass, since a backend may probe its catalog to
    answer; None leaves the effort to the harness."""
    if effort is not None or plugin.default_effort is None:
        return effort, False
    chosen = await asyncio.to_thread(plugin.default_effort, model)
    if chosen is None:
        return None, False
    meta.reasoning_effort = chosen
    return chosen, True


async def prepare_run(
    *,
    registry: BackendRegistry,
    settings: Settings,
    tool_name: str,
    verb: str,
    backend: str,
    backend_options: BackendOptions | None,
    ctx: Any,
    workspace_root: str | None,
    model: str | None,
    reasoning_effort: str | None,
    timeout_seconds: int | None,
    background: bool = False,
    keyed: bool = False,
    instructions_append: str | None = None,
    extra_context: str | None = None,
    question: str | None = None,
    task: str | None = None,
    focus: str | None = None,
    target: str | None = None,
    evidence: str | None = None,
    scope: str | None = None,
    base: str | None = None,
    commit: str | None = None,
    paths: list[str] | None = None,
    untracked: str = "explicit_only",
) -> Prepared | dict[str, Any]:
    resolved = _resolve.resolve_paid_call(
        registry=registry,
        tool_name=tool_name,
        verb=verb,
        backend=backend,
        backend_options=backend_options,
    )
    if isinstance(resolved, dict):
        return resolved
    plugin, options = resolved
    defaults = {o.name: o.default for o in plugin.options if verb in o.applies_to}
    for name, default in defaults.items():
        if name in OPTION_ALLOWED_VALUES and name not in options and default is not None:
            options[name] = default
    model_v = model or defaults.get("model")
    effort_from_config = reasoning_effort is None
    effort = reasoning_effort if reasoning_effort is not None else defaults.get("reasoning_effort")
    wait = clamp_timeout(
        timeout_seconds if timeout_seconds is not None else settings.timeout_seconds
    )
    timeout = settings.job_max_seconds if background else wait

    roots, roots_source = await ws.roots_from_ctx(ctx)
    host_name = prompts.host_display_name(ws.client_name_from_ctx(ctx), settings.host_name)
    resolution = ws.resolve(workspace_root, roots, allow_cwd=settings.allow_cwd_workspace)
    meta = Meta(
        backend=backend,
        cwd=resolution.path,
        workspace_source=resolution.source,  # ty: ignore[invalid-argument-type]
        workspace_warning=ws.workspace_warning_for(resolution.source, resolution.path),
        roots_source=roots_source,
        model=model_v,
        reasoning_effort=effort,
        timeout_seconds=timeout,
        backend_details=dict(options) or None,
    )
    placeholder = _placeholder_error(settings, plugin, meta)
    if placeholder is not None:
        return placeholder
    denied = await _model_policy_error(settings, plugin, model_v, meta, tool_name)
    if denied is not None:
        return denied
    if resolution.error_code is not None:
        detail = resolution.error_detail
        if resolution.error_code == "workspace_outside_roots" and workspace_root is not None:
            detail = f"{detail}{_worktree_hint(workspace_root, roots)}"
        return error_envelope(
            resolution.error_code,
            redaction.sanitize_echo_prose(detail) or "invalid workspace",
            meta,
            plugin=plugin,
            failing_tool=tool_name,
            details=ErrorDetail(field="workspace_root", reason=resolution.reason),
            candidate_roots=list(roots)
            if resolution.error_code == "workspace_outside_roots" and roots
            else None,
        )
    assert resolution.path is not None
    if effort is not None and (reason := reasoning_effort_shape_error(effort)) is not None:
        meta.reasoning_effort = None
        return error_envelope(
            "invalid_reasoning_effort",
            f"the requested reasoning_effort {reason}.",
            meta,
            plugin=plugin,
            failing_tool=tool_name,
            details=ErrorDetail(field="reasoning_effort"),
            repair_next_step="correct_config" if effort_from_config else "correct_arguments",
            repair_tool=None,
            repair_alternative=(
                "Fix the per-call reasoning_effort or the backend's REASONING_EFFORT default "
                "(no control or surrogate characters, bounded length), or omit the override. "
                "The value never reached the backend (zero spend)."
            ),
        )
    text = instructions.normalize(instructions_append)
    if text is not None and (boundary := instructions.boundary_error(text)) is not None:
        reason, repair = boundary
        return error_envelope(
            "invalid_arguments",
            f"{tool_name}: 1 invalid argument(s): instructions_append — {reason}",
            meta,
            plugin=plugin,
            failing_tool=tool_name,
            repair_alternative=repair,
            invalid_arguments=[InvalidArgument(field="instructions_append", reason=reason)],
        )
    if verb == "adversarial_review" and scope is None:
        offending = next(
            (
                name
                for name, value in (("paths", paths), ("base", base), ("commit", commit))
                if value
            ),
            None,
        )
        if offending is None and untracked != "explicit_only":
            offending = "untracked"
        if offending is not None:
            reason = (
                f"{offending} requires scope on {tool_name}: attach a diff with scope, or drop "
                f"{offending} to critique the target alone."
            )
            return error_envelope(
                "invalid_arguments",
                f"{tool_name}: 1 invalid argument(s): {offending} — {reason}",
                meta,
                plugin=plugin,
                failing_tool=tool_name,
                invalid_arguments=[InvalidArgument(field=offending, reason=reason)],
            )
    sized = [
        (n, v)
        for n, v in (
            ("question", question),
            ("task", task),
            ("extra_context", extra_context),
            ("instructions_append", text),
            ("focus", focus),
            ("target", target),
            ("evidence", evidence),
        )
        if v
    ]
    total = sum(len(v.encode("utf-8")) for _, v in sized)
    if total > settings.max_input_bytes:
        fields = [n for n, _ in sized]
        return error_envelope(
            "input_too_large",
            f"{' + '.join(fields)} exceeds {settings.max_input_bytes} bytes.",
            meta,
            plugin=plugin,
            failing_tool=tool_name,
            details=ErrorDetail(fields=fields) if len(fields) > 1 else ErrorDetail(field=fields[0]),
            limit_bytes=settings.max_input_bytes,
            actual_bytes=total,
        )
    if verb == "delegate":
        try:
            await asyncio.to_thread(
                worktree.ensure_repo_with_head,
                resolution.path,
                timeout=settings.git_timeout_seconds,
            )
        except worktree.NotAGitRepoError as exc:
            return error_envelope(
                "not_a_git_repo",
                redaction.sanitize_echo_prose(str(exc)),
                meta,
                plugin=plugin,
                failing_tool=tool_name,
                details=ErrorDetail(field="workspace_root"),
            )
        except (worktree.NoCommitsError, worktree.WorktreeError) as exc:
            return error_envelope(
                "worktree_error",
                redaction.sanitize_echo_prose(str(exc))[:300],
                meta,
                plugin=plugin,
                failing_tool=tool_name,
            )
        except (FileNotFoundError, NotADirectoryError) as exc:
            if not Path(resolution.path).is_dir():
                # The directory passed resolution and vanished before git ran (#248).
                return error_envelope(
                    "invalid_workspace_root",
                    "the workspace directory no longer exists",
                    meta,
                    plugin=plugin,
                    failing_tool=tool_name,
                    details=ErrorDetail(
                        field="workspace_root", reason=ws.vanished_reason(resolution.source)
                    ),
                )
            return error_envelope(
                "git_unavailable",
                redaction.sanitize_echo_prose(str(exc))[:300],
                meta,
                plugin=plugin,
                failing_tool=tool_name,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return error_envelope(
                "worktree_error",
                redaction.sanitize_echo_prose(str(exc))[:300],
                meta,
                plugin=plugin,
                failing_tool=tool_name,
            )
    effort, effort_implicit = await _fill_default_effort(plugin, effort, model_v, meta)
    spec = RunSpec(
        backend=backend,
        kind=verb,
        tool=tool_name,
        cwd=resolution.path,
        workspace_source=resolution.source,
        roots_source=roots_source,
        host_name=host_name,
        timeout_seconds=timeout,
        model=model_v,
        reasoning_effort=effort,
        options=options,
        scope=scope,
        base=base,
        commit=commit,
        paths=paths,
        untracked=untracked,
        git_timeout=settings.git_timeout_seconds,
        max_input_bytes=settings.max_input_bytes,
        max_diff_bytes=settings.max_delegate_diff_bytes,
        max_output_bytes=settings.max_output_bytes,
        background=background,
        job_max_seconds=settings.job_max_seconds,
        deadline_epoch=time.time() + settings.job_max_seconds if background else None,
        keyed=keyed,
        question=question,
        task=task,
        extra_context=extra_context,
        instructions_append=text,
        focus=focus,
        target=target,
        evidence=evidence,
        require_model_flag=bool(settings.model_policy.patterns_for(backend)),
        reasoning_effort_implicit=effort_implicit,
    )
    return Prepared(spec=spec, meta=meta_for(spec), plugin=plugin, wait_seconds=wait)
