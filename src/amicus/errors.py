"""Construction and serialization of the error envelope (ADR 0005).

The SDK's `repair_rules()` are the defaults, minted with a neutral vocabulary so the
four per-backend codes come out as `backend_*`; amicus-local codes and prose overrides
sit on top; a plugin's `local_codes` are added and its `repair_overrides` win per code,
except `timeout`, whose amicus rule no plugin table overrides (ADR 0039).
`render_failure` turns a backend's ClassifiedFailure into the wire envelope, honoring the
0.9.0 machine fields (`retryable`, `details`, `repair`, `usage`)."""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

from amicus.schemas.codes import BACKEND_IDS, ERROR_CODES, generalize_code
from amicus.schemas.envelope import (
    ErrorDetail,
    ErrorInfo,
    ErrorResult,
    InvalidArgument,
    Meta,
    Repair,
    Usage,
)
from amicus.schemas.params import TOOL_VERB
from amicus.sdk.conventions.envelope import BackendErrorVocabulary, RepairRule, repair_rules

if TYPE_CHECKING:  # pragma: no cover
    from amicus.plugin import BackendPlugin
    from amicus.sdk.backend.protocol import ClassifiedFailure

NEUTRAL_VOCABULARY = BackendErrorVocabulary(
    backend_id="backend",
    display_name="the backend",
    install_hint=(
        "Install the CLI of the backend named in error.backend, then rerun amicus_backends."
    ),
    login_hint=(
        "Log in to the CLI of the backend named in error.backend, then rerun amicus_backends."
    ),
    status_tool="amicus_backends",
)
_FEATURES = frozenset({"model_validation", "empty_response_detection"})

# A deadline timeout is never temporary (ADR 0039, #245): the identical synchronous call
# spends again and will likely hit the same deadline, and a backend may already have charged
# the run. One prose text for every backend. The repair's tool is the verb's _async twin,
# set by `async_twin_for` where the verb is known and only when the job deadline is longer
# than the one that passed; its arguments are omitted because they would echo prompt inputs
# (rule 18), and the prose says so.
TIMEOUT_ALTERNATIVE = (
    "The run passed its deadline; the same synchronous call will likely time out again, and "
    "any next attempt is a NEW paid run, not a recovery of this one (the backend may already "
    "have charged this run). To retry, start the matching _async twin (amicus_consult_async / "
    "amicus_review_changes_async / amicus_adversarial_review_async / amicus_delegate_async), "
    "which runs to AMICUS_JOB_MAX_SECONDS (default 1800s), not timeout_seconds, and whose "
    "idempotency_key dedupes retries of that launch; poll amicus_job_status while status is "
    "running, and on any terminal status fetch amicus_job_result. Its arguments are your "
    "original call's, which this repair does not echo. If this repair names no tool, the job "
    "deadline is no longer than this one: narrow the task, or have the operator raise "
    "AMICUS_JOB_MAX_SECONDS."
)
# A background run (an _async job or a keyed sync call) already ran under the job deadline,
# so its timeout names no tool: an _async twin would hit the same deadline (ADR 0039).
JOB_DEADLINE_TIMEOUT_ALTERNATIVE = (
    "The background run reached the job deadline (AMICUS_JOB_MAX_SECONDS, default 1800s; a "
    "delegate's backend is stopped a short reserve before it); the same call, sync or _async, "
    "will likely time out again, and any next attempt is a NEW paid run, not a recovery of "
    "this one (the backend may already have charged this run). A delegate's `partial`, when "
    "present, is the incomplete diff it left: review it before reusing any of it. Split the "
    "task into smaller ones, keep slow verification such as a full test suite out of a "
    "delegate's task and run it yourself, or have the operator raise AMICUS_JOB_MAX_SECONDS."
)

# A keyed run's same call replays its stored outcome (ADR 0020), so no stored error of a
# keyed run is temporary, and the prose puts the new key first (ADR 0039, ADR 0046).
KEYED_REPLAY_NOTE = (
    "This call passed an idempotency_key, and repeating it with the same key replays this "
    "stored error without running again, so any retry below needs a NEW idempotency_key. "
)

_LOCAL_RULES: dict[str, RepairRule] = {
    "timeout": RepairRule("start_new_job", None, False, TIMEOUT_ALTERNATIVE),
    "answer_unavailable": RepairRule(
        "reduce_input",
        None,
        False,
        "The backend answered, but amicus could not deliver the answer whole: it refused the "
        "answer file, its capture of the output stream cut the answer, or the model stopped "
        "at its own output-token limit. Narrow the task or ask for a shorter answer; the "
        "identical call is likely to end the same way.",
    ),
    "backend_unavailable": RepairRule(
        "inspect_and_retry",
        "amicus_backends",
        False,
        "The backend failed to load; amicus_backends reports the reason. Fix it or pick "
        "another backend.",
    ),
    "job_cap_reached": RepairRule(
        "list_jobs",
        "amicus_job_list",
        True,
        "This workspace already holds AMICUS_JOB_MAX_COUNT job records the cap may not "
        "evict: running jobs and finished results not yet returned. Nothing was spent. "
        "Fetch a finished result (amicus_job_result, or amicus_job_consume_result to delete "
        "it) or cancel a running job, then retry. A result stored under another result format "
        "(job_result_incompatible here) is fetched by a release that reads it, or expires "
        "after AMICUS_JOB_TTL; one this release wrote but cannot read back (internal_error "
        "here) is kept by a consume too, and only expires.",
    ),
    "export_failed": RepairRule(
        "retry_after_delay",
        "amicus_job_export_diff",
        True,
        "amicus could not finish the export file; the error message says whether it created "
        "none, emptied it or could not empty it. amicus never deletes it, and the path may "
        "since hold another file: delete what is there only if it is the file this call left, "
        "else pick another path, then retry amicus_job_export_diff with the "
        "same job_id. The job's record is kept and not marked delivered.",
    ),
    "model_denied": RepairRule(
        "use_allowed_value",
        "amicus_models",
        False,
        "The operator's AMICUS_DENY_MODELS refuses this model selector, or a call with no "
        "model, on this backend. Pass an allowed `model`: amicus_models(backend) omits denied "
        "rows. No model call was made.",
    ),
    "model_policy_invalid": RepairRule(
        "correct_config",
        "amicus_backends",
        False,
        "The server's AMICUS_DENY_MODELS is malformed (the message names the entry); every "
        "paid tool and dry run refuses until the operator fixes it and restarts the server. "
        "No model call was made.",
    ),
    "feature_unsupported": RepairRule(
        "use_allowed_value",
        "amicus_backends",
        False,
        "This backend does not support this verb; amicus_backends lists each backend's "
        "features. Pick a backend that declares it.",
    ),
    "user_config_rejected": RepairRule(
        "correct_config",
        None,
        False,
        "The backend CLI refused to start because of a key or value in the user's own CLI "
        "config; fix that setting (the message names it), then retry. No model call was made.",
    ),
    "approval_pin_overridden": RepairRule(
        "correct_config",
        None,
        False,
        "The backend's managed requirements disallow the approval policy amicus pins, or "
        "could not be read to confirm amicus's pins, so the run was refused; details.reason "
        "says which. If disallowed, ask the administrator to allow it; otherwise check the "
        "installed CLI, or use another backend. No model call was made.",
    ),
    "feature_pin_overridden": RepairRule(
        "correct_config",
        None,
        False,
        "The backend's managed policy leaves on a feature amicus disables, or the backend's "
        "feature state could not be read to confirm the disables, so the run was refused; "
        "details.reason says which. For an enabled feature, ask the administrator to remove "
        "that setting; otherwise check the installed CLI. Or use another backend. No model "
        "call was made.",
    ),
    "budget_exceeded": RepairRule(
        "reduce_input",
        None,
        False,
        "The backend stopped at its best-effort spend threshold, which it checks only between "
        "model calls, so the estimated cost can exceed it; raise "
        "backend_options.max_budget_usd or narrow the request, then retry (a retry spends "
        "again).",
    ),
    "claude_permission_error": RepairRule(
        "correct_arguments",
        None,
        False,
        "The backend was denied a tool it requested; use backend_options.access='toolless' or "
        "grant read-only access, then retry.",
    ),
    "api_key_invalid": RepairRule(
        "authenticate",
        "amicus_backends",
        False,
        "The provider rejected the API key; fix it or use a login mode, then rerun "
        "amicus_backends.",
    ),
    "api_key_missing": RepairRule(
        "correct_config",
        "amicus_backends",
        False,
        "This config_mode needs an API key the server process does not have; set it or pick a "
        "login mode. No model call was made.",
    ),
}

# Prose that must name amicus tools rather than a sibling's.
_PROSE_OVERRIDES: dict[str, str] = {
    "invalid_arguments": (
        "Check each tool's inputSchema (tools/list) or amicus_capabilities, then retry."
    ),
    "resource_not_found": (
        "List the available resource URIs via the MCP resources/list method (or "
        "amicus_capabilities), then retry with an exact URI."
    ),
    "job_not_found": "Call amicus_job_list to recover known job_ids in this workspace.",
    "job_running": (
        "Poll amicus_job_status while status is running, honoring poll_after_ms, or pass a "
        "positive wait_seconds, which is itself the wait, and poll again at once. On any "
        "terminal status, call amicus_job_result for the stored result or the terminal error. "
        "A fetch or export with a positive wait_seconds waits first: repeat it at once, "
        "ignoring retry_after_ms."
    ),
}
_TOOL_OVERRIDES: dict[str, str] = {
    "job_not_found": "amicus_job_list",
    "job_running": "amicus_job_status",
    "invalid_reasoning_effort": "amicus_models",
    "invalid_model": "amicus_models",
    "model_denied": "amicus_models",
    "model_policy_invalid": "amicus_backends",
}


# Codes whose correction is a value only the caller holds: no call can mint the intended
# absolute directory, so the envelope names the field and carries no repair at all
# ([6.repair-object]: omit repair when no corrective call exists; issue #42).
NO_CORRECTIVE_CALL: frozenset[str] = frozenset(
    {"invalid_workspace_root", "workspace_outside_roots"}
)


_LOOKUP_TOOLS = frozenset({"amicus_backends", "amicus_models"})


def complete_lookup(
    tool: str | None, arguments: dict[str, Any] | None, backend: str | None
) -> tuple[str | None, dict[str, Any] | None]:
    """The (tool, arguments) of a repair routed to a lookup tool (issue #42). amicus_models
    requires `backend` and amicus_backends takes it as an optional filter; each accepts only
    a backend from its closed enum and no other key. An explicit call (a caller's, or a
    plugin's own RepairHint) is kept when it has that shape; a malformed one is completed
    from the failing call instead. A third-party plugin's id is a valid error.backend but
    outside both enums, so it is never named: amicus_backends falls back to its unfiltered
    call, and amicus_models, which cannot be called at all without one, is dropped so the
    repair stays a symbolic next step. Every other tool passes through unchanged."""
    if tool not in _LOOKUP_TOOLS:
        return tool, arguments
    if arguments is not None:
        named = arguments.get("backend")
        accepted = set(arguments) <= {"backend"} and (named is None or named in BACKEND_IDS)
        if accepted and (tool == "amicus_backends" or named is not None):
            return tool, dict(arguments)
    if backend not in BACKEND_IDS:
        backend = None
    if tool == "amicus_backends":
        return tool, ({"backend": backend} if backend else {})
    return (tool, {"backend": backend}) if backend else (None, None)


# The one repair rule that depends on the call rather than the code (#444, ADR 0021's
# amendment): a failure whose step is SELF_REPAIR_STEP is corrected on the tool that failed,
# so the repair names that tool. Published as `repair_rules.contextual` in the manifest
# (ADR 0044's amendment), so the policy is pinned beside the per-code tables it overrides.
SELF_REPAIR_STEP = "correct_arguments"
CONTEXTUAL_REPAIR_POLICY: dict[str, Any] = {
    "self_repair": {
        "when_next_step": SELF_REPAIR_STEP,
        "tool": "the_failing_tool",
        "arguments": "only_a_unique_echo_safe_corrected_call",
        "no_repair_codes": sorted(NO_CORRECTIVE_CALL),
    },
}


def repair_call(
    next_step: str,
    tool: str | None,
    arguments: dict[str, Any] | None,
    backend: str | None,
    failing_tool: str | None,
) -> tuple[str | None, dict[str, Any] | None]:
    """The (tool, arguments) a rendered repair carries. A `correct_arguments` step on a
    known failing tool is a self-repair: it names that tool, and keeps `arguments` only when
    the builder itself named the failing tool beside them, which only the call boundary does,
    and only with a unique echo-safe correction (ADR 0021). A self-repair is never completed
    or dropped as a lookup, even when the failing tool is amicus_models or amicus_backends.
    Every other repair, whatever its step, goes through `complete_lookup`."""
    if next_step == SELF_REPAIR_STEP and failing_tool is not None:
        kept = dict(arguments) if arguments is not None and tool == failing_tool else None
        return failing_tool, kept
    return complete_lookup(tool, arguments, backend)


def async_twin_for(kind: str | None) -> str | None:
    """The `_async` tool of a paid verb (`kind` is the RunSpec kind, which names the verb),
    or None. The timeout repair names it as the call to make next (ADR 0039)."""
    if kind is None:
        return None
    for name, (verb, is_async) in TOOL_VERB.items():
        if is_async and verb == kind:
            return name
    return None


def repair_table(plugin: BackendPlugin | None = None) -> dict[str, RepairRule]:
    rules = dict(repair_rules(NEUTRAL_VOCABULARY, _FEATURES))
    rules.update(_LOCAL_RULES)
    for code, prose in _PROSE_OVERRIDES.items():
        rules[code] = dataclasses.replace(rules[code], alternative=prose)
    for code, tool in _TOOL_OVERRIDES.items():
        rules[code] = dataclasses.replace(rules[code], tool=tool)
    if plugin is not None:
        rules.update(plugin.local_codes)
        for code, rule in plugin.repair_overrides.items():
            rules[generalize_code(code, plugin.backend_id)] = rule
        # The deadline timeout is one contract for every backend (ADR 0039): a plugin's
        # table cannot make it temporary again. A backend still overrides it per failure,
        # through ClassifiedFailure.retryable or its own repair, in render_failure.
        rules["timeout"] = _LOCAL_RULES["timeout"]
    return rules


def repair_contract(plugin: BackendPlugin | None = None) -> dict[str, dict[str, Any]]:
    """Each code's machine repair fields as `make_error` renders them from the table, with
    no per-call override: `temporary`, and `repair` as {next_step, tool, arguments} or None
    for a NO_CORRECTIVE_CALL code. The manifest pins it per in-tree plugin (`repair_rules`,
    ADR 0044). `alternative` is left out on purpose: it is prose an agent reads, not a field
    it branches on, and pinning it would move the fingerprint on every rewording. What a
    failure changes at render time (`retryable`, a backend's own repair, the timeout's
    _async twin, a keyed replay) is per call, not per code, and is pinned by its tests."""
    backend_id = plugin.backend_id if plugin is not None else None
    contract: dict[str, dict[str, Any]] = {}
    for code, rule in sorted(repair_table(plugin).items()):
        repair: dict[str, Any] | None = None
        if code not in NO_CORRECTIVE_CALL:
            tool, arguments = complete_lookup(rule.tool, None, backend_id)
            repair = {"next_step": rule.next_step, "tool": tool, "arguments": arguments}
        contract[code] = {"temporary": rule.temporary, "repair": repair}
    return contract


class _KeepTableTool:
    __slots__ = ()


KEEP_TABLE_TOOL = _KeepTableTool()


def make_error(
    code: str,
    message: str,
    *,
    backend: str | None = None,
    plugin: BackendPlugin | None = None,
    retry_after_ms: int | None = None,
    temporary: bool | None = None,
    repair_next_step: str | None = None,
    repair_tool: str | _KeepTableTool | None = KEEP_TABLE_TOOL,
    repair_arguments: dict[str, Any] | None = None,
    repair_alternative: str | None = None,
    details: ErrorDetail | None = None,
    invalid_arguments: list[InvalidArgument] | None = None,
    limit_bytes: int | None = None,
    actual_bytes: int | None = None,
    candidate_roots: list[str] | None = None,
    failing_tool: str | None = None,
) -> ErrorInfo:
    """Build the envelope for `code`, deriving the symbolic repair from the table.
    `repair_tool` has three states: omitted keeps the table's tool, a string overrides
    it, explicit None clears it. `failing_tool` is the tool that was called: a
    `correct_arguments` repair names it (`repair_call`, #444). A lookup tool's repair is
    completed by `complete_lookup`, and a NO_CORRECTIVE_CALL code carries no repair. An
    `invalid_arguments` envelope must carry the list and `details` is always derived from
    its first entry."""
    if code == "invalid_arguments":
        if not invalid_arguments:
            raise ValueError(
                "make_error: an invalid_arguments envelope must carry a non-empty "
                "invalid_arguments list"
            )
        if details is not None:
            raise ValueError(
                "make_error: `details` is derived from invalid_arguments[0]; do not supply it"
            )
        first = invalid_arguments[0]
        details = ErrorDetail(
            field=first.field,
            reason=first.reason,
            allowed_values=first.allowed_values,
            field_withheld=first.field_withheld,
        )
    rule = repair_table(plugin)[code]
    next_step = repair_next_step or rule.next_step
    tool = rule.tool if isinstance(repair_tool, _KeepTableTool) else repair_tool
    is_temp = rule.temporary if temporary is None else temporary
    backend_id = backend if backend is not None else (plugin.backend_id if plugin else None)
    tool, repair_arguments = repair_call(
        next_step, tool, repair_arguments, backend_id, failing_tool
    )
    repair = (
        None
        if code in NO_CORRECTIVE_CALL
        else Repair(
            next_step=next_step,  # ty: ignore[invalid-argument-type]
            tool=tool,
            arguments=repair_arguments,
            alternative=repair_alternative or rule.alternative,
        )
    )
    return ErrorInfo(
        code=code,  # ty: ignore[invalid-argument-type]  # validated by pydantic against the catalog
        message=message,
        backend=backend_id,
        temporary=is_temp,
        retry_after_ms=retry_after_ms if is_temp else None,
        repair=repair,
        details=details,
        invalid_arguments=invalid_arguments,
        limit_bytes=limit_bytes,
        actual_bytes=actual_bytes,
        candidate_roots=candidate_roots,
    )


def serialize_error_info(error: ErrorInfo) -> dict[str, Any]:
    """Strip absent optionals but ALWAYS keep `retry_after_ms` and `backend` (§6 wants
    both keys, and `backend` is a required-nullable wire field)."""
    payload = error.model_dump(mode="json", exclude_none=True)
    payload.setdefault("retry_after_ms", None)
    payload.setdefault("backend", None)
    return payload


def serialize_error(result: ErrorResult) -> dict[str, Any]:
    """Serialize the envelope, then mirror `meta.request_id` onto `error.request_id`
    when the error carries none, so both carriers always agree on one request id."""
    payload = result.model_dump(mode="json", exclude_none=True)
    payload["error"] = serialize_error_info(result.error)
    payload["error"].setdefault("request_id", payload["meta"]["request_id"])
    return payload


def error_envelope(code: str, message: str, meta: Meta, **kwargs: Any) -> dict[str, Any]:
    return serialize_error(ErrorResult(error=make_error(code, message, **kwargs), meta=meta))


def _detail_from(raw: dict[str, Any] | None) -> ErrorDetail | None:
    """A backend's `details` as the wire's ErrorDetail. The keys ErrorDetail declares keep
    their machine fields (`field` above all); any other key is folded into `reason` as
    `key=value`, after a reason the backend gave (#450). Only a mapping whose known keys are
    themselves invalid is folded whole."""
    if not raw:
        return None
    known = {k: v for k, v in raw.items() if k in ErrorDetail.model_fields}
    folded = " ".join(f"{k}={v}" for k, v in raw.items() if k not in ErrorDetail.model_fields)
    if folded:
        prior = known.get("reason")
        known["reason"] = (f"{prior} {folded}" if prior else folded)[:300]
    try:
        return ErrorDetail.model_validate(known)
    except ValidationError:
        return ErrorDetail(reason=" ".join(f"{k}={v}" for k, v in raw.items())[:300])


def render_failure(
    plugin: BackendPlugin,
    failure: ClassifiedFailure,
    meta: Meta,
    *,
    kind: str | None = None,
    background: bool = False,
    job_max_seconds: int | None = None,
    deadline_seconds: int | None = None,
    tool: str | None = None,
) -> dict[str, Any]:
    """The wire envelope for a backend's classified failure. `tool` is the tool that was
    called (RunSpec.tool, an _async twin included), which a `correct_arguments` repair names
    (#444), from the table or from a backend's own hint. Minted codes are
    generalized; an uncataloged code is reported as internal_error with the original
    code and detail in the message; `retryable` overrides the rule's `temporary`; a
    backend-supplied repair wins over the table; usage from a failed run is kept. A
    `timeout` whose repair names no tool of its own gets the verb's _async twin, unless the
    run was already a background one (`background`), which gets no tool and the job-deadline
    prose (ADR 0039). A sync run names the twin only when the job deadline
    (`job_max_seconds`) is longer than the one that passed (`deadline_seconds`); when either
    is unknown (a record written before they existed) it is named. A backend that already
    gave its own repair (e.g. codex's capture-failed retry-once hint) keeps it; a keyed run's
    stored error is then made non-temporary by `keyed_stored_error` (ADR 0046)."""
    table = repair_table(plugin)
    code = generalize_code(failure.code, plugin.backend_id)
    message = failure.detail
    if code not in table or code not in ERROR_CODES:
        message = f"{failure.code}: {failure.detail}"
        code = "internal_error"
    rule = table[code]
    temporary = rule.temporary if failure.retryable is None else failure.retryable
    if failure.repair is not None:
        next_step = failure.repair.next_step
        repair_tool, arguments = repair_call(
            next_step, failure.repair.tool, failure.repair.arguments, plugin.backend_id, tool
        )
        alternative = failure.repair.alternative or rule.alternative
    else:
        next_step = rule.next_step
        repair_tool, arguments = repair_call(next_step, rule.tool, None, plugin.backend_id, tool)
        alternative = rule.alternative
    if code == "timeout" and failure.repair is None and repair_tool is None:
        if background:
            alternative = JOB_DEADLINE_TIMEOUT_ALTERNATIVE
        elif (
            job_max_seconds is None
            or deadline_seconds is None
            or (job_max_seconds > deadline_seconds)
        ):
            repair_tool = async_twin_for(kind)
    repair: Repair | None = Repair(
        next_step=next_step,  # ty: ignore[invalid-argument-type]
        tool=repair_tool,
        arguments=arguments,
        alternative=alternative,
    )
    if code in NO_CORRECTIVE_CALL:
        repair = None
    if failure.usage is not None:
        meta = meta.model_copy(update={"usage": Usage(**dataclasses.asdict(failure.usage))})
    info = ErrorInfo(
        code=code,  # ty: ignore[invalid-argument-type]
        message=message,
        backend=plugin.backend_id,
        temporary=temporary,
        retry_after_ms=failure.retry_after_ms if temporary else None,
        repair=repair,
        details=_detail_from(failure.details),
    )
    return serialize_error(ErrorResult(error=info, meta=meta))


def keyed_stored_error(envelope: dict[str, Any], tool: str) -> dict[str, Any]:
    """The error a keyed run stores, made honest for the caller who holds its key.

    The same keyed call replays this stored error without running again (ADR 0020), and
    `temporary` means the identical call may succeed later, so a temporary error is stored
    as `temporary: false`, its prose leads with KEYED_REPLAY_NOTE, a backend-requested delay
    moves from `retry_after_ms` (which the schema allows only on a temporary error) into
    that prose, and a `retry_after_delay` step, which names the same call, becomes
    `use_new_idempotency_key` on `tool`, with no arguments (ADR 0046). Anything else passes
    through unchanged: a success, a non-temporary error, or a payload that is not a valid
    error envelope."""
    if envelope.get("ok") is not False:
        return envelope
    try:
        result = ErrorResult.model_validate(envelope)
    except ValidationError:
        return envelope
    info = result.error
    if not info.temporary:
        return envelope
    prose = KEYED_REPLAY_NOTE
    if info.retry_after_ms is not None:
        prose += (
            f"The backend asked for a wait of {info.retry_after_ms} ms before a retry, which "
            "a new key does not shorten. "
        )
    repair = info.repair
    if repair is not None:
        if repair.next_step == "retry_after_delay":
            repair = repair.model_copy(
                update={"next_step": "use_new_idempotency_key", "tool": tool, "arguments": None}
            )
        repair = repair.model_copy(update={"alternative": prose + (repair.alternative or "")})
    keyed = info.model_copy(update={"temporary": False, "retry_after_ms": None, "repair": repair})
    # model_copy, not a rebuild: a timed-out delegate's partial work must survive (#508).
    return serialize_error(result.model_copy(update={"error": keyed}))
