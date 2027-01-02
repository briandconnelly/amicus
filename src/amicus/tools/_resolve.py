"""Pre-spend resolution shared by every paid tool: blank input, backend_options
applicability, backend availability, feature gating. Zero spend; cheapest check first."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from amicus.errors import error_envelope
from amicus.schemas.envelope import InvalidArgument
from amicus.schemas.options import BackendOptions, option_violations, resolved_options
from amicus.tools._meta import base_meta

if TYPE_CHECKING:  # pragma: no cover
    from collections.abc import Mapping

    from amicus.plugin import BackendPlugin
    from amicus.registry import BackendRegistry

PAID_MARKER = "PAID — spends the selected backend's quota on every new call."
FREE_MARKER = "Free — no model call."
# On every paid tool, sync and async, so the retention of a backend's answer is disclosed
# where the spend is: the record keeps the answer whatever `detail` delivered it, and an
# answer can quote the caller's inputs (ADR 0035).
RECORD_RETENTION = (
    "The job record keeps the whole answer (best-effort secret-redacted; it can quote your "
    "inputs) whatever `detail` delivered, until it expires (AMICUS_JOB_TTL, default 24h; "
    "removed on a later job call, not by a daemon), the per-workspace cap evicts it once "
    "returned, or amicus_job_consume_result removes it."
)
# What a tool's egress list cannot enumerate: a backend that has a read tool reads files on
# its own, and what it reads is not what amicus gathered, so amicus's redaction never saw
# it. On every paid tool whose backend can have read access, from this one constant, so the
# list of what amicus sends cannot read as the whole of what leaves the machine.
BACKEND_READS = (
    "A backend with read access can also read files itself, unredacted, in and beyond the "
    "workspace."
)
# The first-use step, on every paid tool from this one constant: a host can show one tool's
# definition alone, without the server instructions that carry the rule, so an agent could
# reach a paid call never having been told where the per-backend disclosures are.
FIRST_USE = "Before the first paid call, read amicus_backends(detail=full)."
# Whose effects a paid tool's annotations describe (ADR 0001, `[3.ap-mode-annotations]`):
# static per profile, for the worst enabled backend, while `backend` is chosen per call. On
# every paid tool from this one constant, because a host can show one definition alone and
# amicus_capabilities.annotations_reading, which names the backends and their reasons, is a
# call the agent may never make.
ANNOTATIONS_SCOPE = "Annotations describe the worst enabled backend, not the one `backend` selects."
# When a sync paid tool answers with a task instead of its result (`[7.declare-duration]`):
# task creation is server-directed, so the agent cannot know to expect one unless the tool
# says so. Appended at registration, only where the tool is registered for tasks, which is
# the sync tools once the tasks extension has loaded (`with_task_return`); the twins are
# never tasked.
TASK_RETURN = (
    "A client that declares the io.modelcontextprotocol/tasks extension gets resultType: "
    "task in place of this result; read the delivered result's `ok`, since `completed` "
    "states delivery, not success."
)
# What every `_async` twin does with the work its `what` names. The `what` itself is the
# sync tool's, word for word, so a twin found alone says what it is for before how to poll.
ASYNC_HANDLE = (
    "Runs in the background and returns a job handle: poll amicus_job_status while status "
    "is running, then read amicus_job_result, or give amicus_job_result a wait_seconds to "
    "wait and read in one call."
)
# pi's startup side effect on the workspace it runs in. One constant, so a tool that runs
# pi there cannot disclose it on one twin and not the other (#697).
PI_COMMANDS_RENAME = "pi may rename the workspace's .pi/commands/ to .pi/prompts/ at startup."


def describe(parts: Mapping[str, str]) -> str:
    """A paid tool's description, from its named parts in order.

    The parts are named so that a tool and its `_async` twin can be compared part by part
    (`tests/test_twin_disclosures.py`): a part one twin has and the other lacks, or that
    the two word differently, must be listed there as intended. A sentence added to one
    twin alone therefore fails the gate until it is on both or is given a reason, which is
    how the sync consult came to disclose pi's rename while its twin did not (#697). Every
    description opens with the paid marker, which is not a part."""
    return " ".join((PAID_MARKER, *parts.values()))


def with_task_return(description: str, tasks_active: bool) -> str:
    """A sync paid tool's description as registered: with TASK_RETURN exactly when the
    server registers the tool for task-augmented calls. That is `AppState.tasks_active`,
    the extension having loaded, not the AMICUS_TASKS setting: with the flag set and the
    fastmcp[tasks] extra missing the server advertises no extension and delivers no task."""
    return f"{description} {TASK_RETURN}" if tasks_active else description


FEATURE_FOR_VERB: dict[str, str] = {
    "delegate": "delegate",
    "adversarial_review": "adversarial_review",
}


def blank_input_error(
    value: str, field: str, tool_name: str, backend: str
) -> dict[str, Any] | None:
    if value.strip():
        return None
    reason = f"{field} must not be empty or whitespace-only."
    return error_envelope(
        "invalid_arguments",
        f"{tool_name}: 1 invalid argument(s): {field} — {reason}",
        base_meta(backend=backend),
        backend=backend,
        failing_tool=tool_name,
        repair_alternative=f"Supply a {field} with actual content, then retry.",
        invalid_arguments=[InvalidArgument(field=field, reason=reason)],
    )


def resolve_paid_call(
    *,
    registry: BackendRegistry,
    tool_name: str,
    verb: str,
    backend: str,
    backend_options: BackendOptions | None,
) -> tuple[BackendPlugin, dict[str, Any]] | dict[str, Any]:
    """The plugin and resolved options for a paid call, or a ready error envelope."""
    meta = base_meta(backend=backend)
    violations = option_violations(backend, backend_options, verb=verb)
    if violations:
        first = violations[0]
        return error_envelope(
            "invalid_arguments",
            f"{tool_name}: {len(violations)} invalid argument(s): {first.field} — {first.reason}",
            meta,
            backend=backend,
            failing_tool=tool_name,
            invalid_arguments=violations,
        )
    plugin = registry.get(backend)
    if plugin is None:
        why = registry.unavailable_for(backend)
        detail = f"{why.reason}: {why.detail}" if why else "not enabled in AMICUS_BACKENDS"
        return error_envelope(
            "backend_unavailable",
            f"backend {backend!r} is unavailable ({detail})",
            meta,
            backend=backend,
            failing_tool=tool_name,
        )
    feature = FEATURE_FOR_VERB.get(verb)
    if feature is not None and feature not in plugin.contract.supported_features:
        # A defensive check, unreachable today (#246): each tool's enum admits only backends
        # that declare its verb, and no other id can be enabled or named in a call. Should a
        # declared feature set ever lag an enum, the call lands here. The lookup is unfiltered
        # so it lists every candidate rather than the backend that just failed; the corrected
        # call cannot be named because it would echo the prompt input (ADR 0021).
        return error_envelope(
            "feature_unsupported",
            f"backend {backend!r} does not support {feature}",
            meta,
            plugin=plugin,
            repair_arguments={},
            failing_tool=tool_name,
        )
    return plugin, resolved_options(backend, backend_options)
