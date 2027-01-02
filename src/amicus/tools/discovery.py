"""amicus_backends, amicus_models, amicus_capabilities (free discovery)."""

from __future__ import annotations

import asyncio
import functools
from typing import TYPE_CHECKING, Any

from amicus import SERVER_NAME, __version__, surface
from amicus.backends import KNOWN_DISPLAY_NAMES, KNOWN_EFFECTS, backend_deprecation
from amicus.errors import error_envelope
from amicus.jobs.taskmap import MAX_ENTRIES
from amicus.schemas.codes import BACKEND_IDS, ERROR_CODES, VERB_BACKENDS
from amicus.schemas.envelope import ERROR_ENVELOPE_SCHEMA, RESULT_META_SCHEMA, Meta
from amicus.schemas.options import OPTION_ALLOWED_VALUES
from amicus.schemas.params import (
    WORKSPACE_PREREQUISITE,
    BackendParam,
    BackendsDetailParam,
    CapabilitiesDetailParam,
    IncludeInstructionsParam,
    IncludeSchemasParam,
    IncludeToolDetailsParam,
    ModelQuery,
    ModelQueryParam,
    OptionalBackendParam,
    expected_params,
    expected_required,
    params_resource_body,
)
from amicus.schemas.results import (
    BACKEND_DISCLOSURE_FIELDS,
    BACKENDS_SCHEMA,
    CAPABILITIES_RESULT_SCHEMA,
    CAPABILITIES_SCHEMA,
    MODEL_CATALOG_SCHEMA,
    PAID_TOOLS,
    BackendEntry,
    BackendOptionInfo,
    BackendsResult,
    BackendStatus,
    CapabilitiesResult,
    EffectsInfo,
    ModelCatalogResult,
    ModelInfo,
    ModelPolicyInfo,
    ModelPricingInfo,
    ModelPricingTier,
    TaskSupport,
    ToolCapability,
    UnavailableEntry,
)
from amicus.sdk.core.redaction import exc_summary
from amicus.tools import ACTIVE_TOOLS, FREE_TOOLS, JOB_TOOLS, TOOL_ORDER
from amicus.tools._guard import guard
from amicus.tools._meta import (
    annotations_for,
    base_meta,
    deprecation_marker,
    destructive_causes,
    effects_for,
    lifecycle_meta,
    server_stability,
    tool_deprecation,
    tool_stability,
)
from amicus.tools._resolve import FIRST_USE, FREE_MARKER
from amicus.tools.model_query import select

if TYPE_CHECKING:  # pragma: no cover
    from collections.abc import Sequence

    from fastmcp import FastMCP

    from amicus.appstate import AppState
    from amicus.config import Settings
    from amicus.plugin import BackendPlugin, ModelPricing
    from amicus.registry import BackendRegistry

# What a tool_details row carries on detail=summary; results.TOOL_DETAIL_FULL_FIELDS is
# the rest. The row count never changes with detail (include_tool_details selects rows).
_SUMMARY_FIELDS = ("name", "cost", "stability", "deprecation", "backends")

# Per-tool inventory facts tools/list does not carry. required/key params are derived
# from the matrix for the paid tools so this table cannot disagree with the schemas.
# The operator's AMICUS_DENY_MODELS, checked in prepare_run before any job or backend (#547).
_MODEL_POLICY_CODES = ["model_denied", "model_policy_invalid"]
_COMMON_PAID_CODES = [
    "backend_unavailable",
    "feature_unsupported",
    "invalid_arguments",
    "invalid_workspace_root",
    "workspace_outside_roots",
    "unexpanded_env_placeholder",
    "input_too_large",
    "invalid_reasoning_effort",
    "timeout",
    "nonzero_exit",
    "backend_not_found",
    "backend_auth_required",
    "backend_rate_limited",
    "cli_contract_changed",
    "extra_args_rejected",
    "user_config_rejected",
    "approval_pin_overridden",
    "feature_pin_overridden",
    "budget_exceeded",
    "claude_permission_error",
    "api_key_invalid",
    "api_key_missing",
    "job_cap_reached",
    "internal_error",
    *_MODEL_POLICY_CODES,
]
# Pi's inspector reports a zero-exit run with no answer as empty_response on every
# verb it runs.
_EMPTY_RESPONSE_CODES = ["empty_response"]
# A backend that declares model_validation (pi) refuses a model it cannot vouch for: pi
# before spending. Listed by tool role, on each paid tool whose verb
# accepts one of them (#440).
_MODEL_VALIDATION_CODES = ["invalid_model"]
# The backend answered and amicus could not read the answer whole: an answer FILE (codex's
# last message) its bounded reader refused (#162), or an answer on
# the output stream (claude's envelope, pi's final message) its capture cut or
# lost (#198), or one pi reports the model cut off at its output-token limit (#425). Every
# backend can produce it, so every paid tool lists it.
_ANSWER_UNAVAILABLE_CODES = ["answer_unavailable"]
_REVIEW_CODES = [
    "invalid_scope",
    "invalid_base",
    "invalid_commit",
    "invalid_paths",
    "not_a_git_repo",
    "git_unavailable",
    # Only an empty answer: one that is not a readable object is delivered as
    # review_status unstructured (#139), so schema_violation is no longer a review outcome.
    "invalid_json",
    # context_too_large is not here: no review path emits it (the diff path truncates and
    # sets meta.truncated instead), so it is classified in RESERVED_CODES below.
]
# Lifecycle codes a sync tool's amicus_job_result-shaped envelope can carry once
# lifecycle.run_sync reaches jobs/delivery.py's STATE_TO_ERROR.
_SYNC_LIFECYCLE_CODES = [
    "job_failed",
    "job_cancelled",
    "job_timeout",
    "job_result_incompatible",
]
_IDEMPOTENCY_CODES = [
    "idempotency_conflict",
    "idempotency_in_progress",
    "idempotency_result_unavailable",
]
# What a dry run's pre-spend validation (validate_request, then validate_request_async)
# can refuse with (#439), beyond the
# invalid_arguments and invalid_reasoning_effort the rows already list: pi's model and auth
# checks, a refused CODEX_HOME or PI_CODING_AGENT_DIR, an invalid AMICUS_CODEX_EXTRA_ARGS
# (#811), and codex's managed-requirements
# check of its approval (#672) and feature (#812, #815) pins, whose feature-state read also
# meets a feature flag the installed codex no longer knows. backend_not_found is not among
# them: the paid call checks the binary after validating, and binary readiness is what
# amicus_backends reports.
_PREVIEW_VALIDATION_CODES = [
    "invalid_model",
    "backend_auth_required",
    "extra_args_rejected",
    "user_config_rejected",
    "approval_pin_overridden",
    "feature_pin_overridden",
    "cli_contract_changed",
]
# What packing context_paths can refuse with before any spend (#711).
_CONTEXT_PACK_CODES = ["invalid_paths", "not_a_git_repo", "git_unavailable"]
TOOL_DETAILS: dict[str, dict[str, Any]] = {
    "amicus_consult": {
        "cost": "active",
        "backends": list(BACKEND_IDS),
        "use_when": (
            "A second opinion or Q&A from another model, including on a diff pasted inline "
            "or on tracked files named in context_paths. Runs read-only (codex's sandbox; "
            "claude and pi get no write tools), which does not bound a CLI's own configured "
            "tools, hooks or startup: pi may rename the workspace's .pi/commands/."
        ),
        "returns": "summary, findings, questions, next_steps, raw_response (detail=full) and meta.",
        "error_codes": (
            _COMMON_PAID_CODES
            + _CONTEXT_PACK_CODES
            + _MODEL_VALIDATION_CODES
            + _EMPTY_RESPONSE_CODES
            + _ANSWER_UNAVAILABLE_CODES
            + ["worktree_error"]
            + _SYNC_LIFECYCLE_CODES
            + _IDEMPOTENCY_CODES
        ),
    },
    "amicus_consult_async": {
        "cost": "active",
        "backends": list(BACKEND_IDS),
        "use_when": (
            "A second opinion or Q&A in the background, when it may exceed the sync "
            "deadline; returns a job handle."
        ),
        "returns": (
            "job_id, status, poll_after_ms, expires_at, follow_up; result via amicus_job_result."
        ),
        "error_codes": _COMMON_PAID_CODES
        + _CONTEXT_PACK_CODES
        + _MODEL_VALIDATION_CODES
        + _EMPTY_RESPONSE_CODES
        + _ANSWER_UNAVAILABLE_CODES
        + ["worktree_error"]
        + _IDEMPOTENCY_CODES,
    },
    "amicus_review_changes": {
        "cost": "active",
        "backends": list(BACKEND_IDS),
        "use_when": "A structured review of changes that live in git.",
        "returns": (
            "verdict, confidence, findings, review_status, coverage, context_summary, "
            "raw_response (detail=full, or at either detail the whole answer when review_status "
            "is unstructured) and meta."
        ),
        "error_codes": (
            _COMMON_PAID_CODES
            + _MODEL_VALIDATION_CODES
            + _EMPTY_RESPONSE_CODES
            + _ANSWER_UNAVAILABLE_CODES
            + _REVIEW_CODES
            + ["worktree_error"]
            + _SYNC_LIFECYCLE_CODES
            + _IDEMPOTENCY_CODES
        ),
    },
    "amicus_review_changes_async": {
        "cost": "active",
        "backends": list(BACKEND_IDS),
        "use_when": (
            "A structured review of changes in git, in the background: a multi-file or "
            "whole-branch review that may exceed the sync deadline."
        ),
        "returns": "a job handle; result via amicus_job_result.",
        "error_codes": _COMMON_PAID_CODES
        + _MODEL_VALIDATION_CODES
        + _EMPTY_RESPONSE_CODES
        + _ANSWER_UNAVAILABLE_CODES
        + _REVIEW_CODES
        + ["worktree_error"]
        + _IDEMPOTENCY_CODES,
    },
    "amicus_delegate": {
        "cost": "active",
        "backends": list(VERB_BACKENDS["delegate"]),
        "use_when": (
            "A coding task implemented in a throwaway worktree, returned as a diff you "
            "apply yourself."
        ),
        "returns": "diff, diffstat, baseline, summary and meta.",
        "error_codes": [
            *_COMMON_PAID_CODES,
            *_MODEL_VALIDATION_CODES,
            *_EMPTY_RESPONSE_CODES,
            *_ANSWER_UNAVAILABLE_CODES,
            "not_a_git_repo",
            "git_unavailable",
            "worktree_error",
            "invalid_json",
            *_SYNC_LIFECYCLE_CODES,
            *_IDEMPOTENCY_CODES,
        ],
    },
    "amicus_delegate_async": {
        "cost": "active",
        "backends": list(VERB_BACKENDS["delegate"]),
        "use_when": (
            "A coding task implemented in a throwaway worktree, in the background: all but "
            "a small task may exceed the sync deadline."
        ),
        "returns": "a job handle; result via amicus_job_result.",
        "error_codes": [
            *_COMMON_PAID_CODES,
            *_MODEL_VALIDATION_CODES,
            *_EMPTY_RESPONSE_CODES,
            *_ANSWER_UNAVAILABLE_CODES,
            "not_a_git_repo",
            "git_unavailable",
            "worktree_error",
            "invalid_json",
            *_IDEMPOTENCY_CODES,
        ],
    },
    "amicus_adversarial_review": {
        "cost": "active",
        "backends": list(VERB_BACKENDS["adversarial_review"]),
        "use_when": (
            "A fixed critic attacking a plan, claim or decision before you commit to it, with "
            "evidence pasted or on tracked files named in context_paths."
        ),
        "returns": (
            "verdict, confidence, findings, review_status, coverage, raw_response (detail=full, "
            "or at either detail the whole answer when review_status is unstructured) and meta."
        ),
        "error_codes": _COMMON_PAID_CODES
        + _MODEL_VALIDATION_CODES
        + _EMPTY_RESPONSE_CODES
        + _ANSWER_UNAVAILABLE_CODES
        + _REVIEW_CODES
        + ["worktree_error"]
        + _SYNC_LIFECYCLE_CODES
        + _IDEMPOTENCY_CODES,
    },
    "amicus_adversarial_review_async": {
        "cost": "active",
        "backends": list(VERB_BACKENDS["adversarial_review"]),
        "use_when": (
            "A fixed critic attacking a plan, claim or decision, in the background, when "
            "it may exceed the sync deadline."
        ),
        "returns": "a job handle; result via amicus_job_result.",
        "error_codes": _COMMON_PAID_CODES
        + _MODEL_VALIDATION_CODES
        + _EMPTY_RESPONSE_CODES
        + _ANSWER_UNAVAILABLE_CODES
        + _REVIEW_CODES
        + ["worktree_error"]
        + _IDEMPOTENCY_CODES,
    },
    "amicus_consult_dry_run": {
        "cost": "free",
        "backends": list(BACKEND_IDS),
        "use_when": (
            "Preview a consult's prompt size, and what context_paths would pack, before spending."
        ),
        "returns": (
            "would_call_model, prompt_bytes, context_bytes, max_input_bytes, context_summary, "
            "redaction, resolved backend_options."
        ),
        "error_codes": [
            "backend_unavailable",
            "invalid_arguments",
            "invalid_workspace_root",
            "workspace_outside_roots",
            "unexpanded_env_placeholder",
            "input_too_large",
            "invalid_reasoning_effort",
            *_CONTEXT_PACK_CODES,
            *_PREVIEW_VALIDATION_CODES,
            *_MODEL_POLICY_CODES,
            "api_key_missing",  # claude's bare mode without a key
        ],
    },
    "amicus_review_changes_dry_run": {
        "cost": "free",
        "backends": list(BACKEND_IDS),
        "use_when": "Preview a review's scope, size and resolved options before spending.",
        "returns": (
            "would_call_model, scope, prompt_bytes, coverage, max_input_bytes, "
            "context_summary, resolved backend_options."
        ),
        "error_codes": [
            "backend_unavailable",
            "invalid_arguments",
            "invalid_workspace_root",
            "workspace_outside_roots",
            "unexpanded_env_placeholder",
            "input_too_large",
            "invalid_reasoning_effort",
            *_REVIEW_CODES[:6],
            *_PREVIEW_VALIDATION_CODES,
            *_MODEL_POLICY_CODES,
            "api_key_missing",  # claude's bare mode without a key
        ],
    },
    "amicus_delegate_dry_run": {
        "cost": "free",
        "backends": list(VERB_BACKENDS["delegate"]),
        "use_when": "Preview a delegate's worktree baseline before spending.",
        "returns": "worktree plan, task_bytes, resolved backend_options.",
        "error_codes": [
            "backend_unavailable",
            "feature_unsupported",
            "invalid_arguments",
            "invalid_workspace_root",
            "workspace_outside_roots",
            "unexpanded_env_placeholder",
            "input_too_large",
            "invalid_reasoning_effort",
            "not_a_git_repo",
            "git_unavailable",
            "worktree_error",
            *_PREVIEW_VALIDATION_CODES,
            *_MODEL_POLICY_CODES,
            "api_key_missing",  # claude's bare mode without a key
        ],
    },
    "amicus_adversarial_review_dry_run": {
        "cost": "free",
        "backends": list(VERB_BACKENDS["adversarial_review"]),
        "use_when": (
            "Preview an adversarial critique's prompt size, optional diff scope/coverage, "
            "and what context_paths would pack before spending."
        ),
        "returns": (
            "would_call_model, scope, context_paths, prompt_bytes, context_bytes, coverage, "
            "max_input_bytes, context_summary, redaction, resolved backend_options."
        ),
        "error_codes": [
            "backend_unavailable",
            "feature_unsupported",
            "invalid_arguments",
            "invalid_workspace_root",
            "workspace_outside_roots",
            "unexpanded_env_placeholder",
            "input_too_large",
            "invalid_reasoning_effort",
            *_REVIEW_CODES[:6],
            *_PREVIEW_VALIDATION_CODES,
            *_MODEL_POLICY_CODES,
            "api_key_missing",  # claude's bare mode without a key
        ],
    },
    "amicus_backends": {
        "cost": "free",
        "backends": list(BACKEND_IDS),
        "use_when": (
            "Before the first paid call: which backends are enabled, installed, "
            "authenticated, and what each supports."
        ),
        "returns": "per-backend entries, unavailable reasons, env warnings, config errors.",
        "error_codes": ["invalid_arguments"],
    },
    "amicus_models": {
        "cost": "free",
        "backends": list(BACKEND_IDS),
        "use_when": (
            "Choosing a model on a harness, before overriding model or reasoning_effort; "
            "with `query`, to narrow a large "
            "catalog by slug prefix, price or context."
        ),
        "returns": (
            "advisory model slugs with accepted effort sets, pi's advertised levels, token "
            "limits where the backend "
            "advertises them, pi's catalog prices, the catalog source, and with a query "
            "the selection's exclusion counts."
        ),
        "error_codes": ["invalid_arguments", "backend_unavailable"],
    },
    "amicus_capabilities": {
        "cost": "free",
        "backends": list(BACKEND_IDS),
        "use_when": (
            "Inspecting the server contract and compatibility: the full inventory, "
            "fingerprint, surface_digest, result_format and error catalog. Backend "
            "readiness is amicus_backends."
        ),
        "returns": "this payload.",
        "error_codes": ["invalid_arguments"],
    },
    "amicus_job_status": {
        "cost": "free",
        "backends": list(BACKEND_IDS),
        "use_when": "Poll or wait on a job without fetching its result.",
        "returns": "status, result_available, result_ok, poll_after_ms.",
        "error_codes": [
            "job_not_found",
            "invalid_workspace_root",
            "workspace_outside_roots",
        ],
    },
    "amicus_job_result": {
        "cost": "free",
        "backends": list(BACKEND_IDS),
        "use_when": "Fetch a finished job's envelope.",
        "returns": "the originating tool's envelope.",
        "error_codes": [
            "job_not_found",
            "job_running",
            "job_failed",
            "job_cancelled",
            "job_timeout",
            "job_result_incompatible",
            "invalid_workspace_root",
            "workspace_outside_roots",
        ],
    },
    "amicus_job_consume_result": {
        "cost": "free",
        "backends": list(BACKEND_IDS),
        "use_when": "Fetch a finished job's envelope or terminal error and delete its record.",
        "returns": "the originating tool's envelope for a done job whose stored result reads "
        "back; meta.consume.discard_outcome is what the store did, with a follow_up after "
        "state_changed or delete_failed. A failed, cancelled or timed-out job returns its "
        "terminal error, and meta.consume reports its discard too. A corrupt or "
        "incompatible record is kept.",
        "error_codes": [
            "job_not_found",
            "job_running",
            "job_failed",
            "job_cancelled",
            "job_timeout",
            "job_result_incompatible",
            "invalid_workspace_root",
            "workspace_outside_roots",
        ],
    },
    "amicus_job_export_diff": {
        "cost": "free",
        "backends": list(VERB_BACKENDS["delegate"]),
        "use_when": (
            "Put a finished delegate job's diff in a new file to review and apply, instead "
            "of fetching it into context."
        ),
        "returns": "the delegate's envelope or stored error with its diff null and "
        "meta.diff_export naming the file, its bytes and SHA-256; a successful export of "
        "a stopped run's partial diff still returns that run's error, so read "
        "meta.diff_export before following error.repair; a delegate with no diff is "
        "returned unchanged and nothing is written.",
        "error_codes": [
            "job_not_found",
            "job_running",
            "job_failed",
            "job_cancelled",
            "job_timeout",
            "job_result_incompatible",
            "invalid_workspace_root",
            "workspace_outside_roots",
            "export_failed",
        ],
    },
    "amicus_job_cancel": {
        "cost": "free",
        "backends": list(BACKEND_IDS),
        "use_when": "Stop a running job.",
        "returns": "the job's status after cancellation.",
        "error_codes": [
            "job_not_found",
            "invalid_workspace_root",
            "workspace_outside_roots",
        ],
    },
    "amicus_job_list": {
        "cost": "free",
        "backends": list(BACKEND_IDS),
        "use_when": "Recover job_ids, including the job behind a task_id.",
        "returns": "job summaries, truncated flag.",
        "error_codes": ["invalid_workspace_root", "workspace_outside_roots"],
    },
}


def _add_codes(row: dict[str, Any], codes: Sequence[str]) -> None:
    row["error_codes"] = list(dict.fromkeys([*row["error_codes"], *codes]))


# Every tool is wrapped by the guard (internal_error on an unexpected exception) and behind
# the call-boundary validation middleware (invalid_arguments), so every row lists both (#440).
GUARD_AND_BOUNDARY_CODES = ("invalid_arguments", "internal_error")
# amicus_job_result and amicus_job_consume_result deliver the originating paid tool's stored
# envelope, error included, so they can return whatever a paid tool can, beside their own
# lifecycle codes (#440).
JOB_READ_TOOLS = ("amicus_job_result", "amicus_job_consume_result")
PAID_ROWS = tuple(name for name, row in TOOL_DETAILS.items() if row["cost"] == "active")
for _row in TOOL_DETAILS.values():
    _add_codes(_row, GUARD_AND_BOUNDARY_CODES)
for _name in JOB_READ_TOOLS:
    for _paid in PAID_ROWS:
        _add_codes(TOOL_DETAILS[_name], TOOL_DETAILS[_paid]["error_codes"])
# amicus_job_export_diff delivers only a delegate's stored envelope, error included (#556).
for _paid in ("amicus_delegate", "amicus_delegate_async"):
    _add_codes(TOOL_DETAILS["amicus_job_export_diff"], TOOL_DETAILS[_paid]["error_codes"])

# The catalog codes on no tool row, each with why (#440, D2). A code is on a row, or here,
# never both and never neither; tests/test_discovery.py holds the partition.
RESOURCE_ONLY_CODES: dict[str, str] = {
    "resource_not_found": (
        "Only a resource read returns it, as JSON-RPC error.data.machine_code; no tool does."
    ),
}
# Cataloged, so the closed enum stays stable, and emitted by no in-tree tool path today.
# Removing one would narrow a published enum, a separate compatibility decision.
RESERVED_CODES: dict[str, str] = {
    "backend_auth_indeterminate": (
        "SDK taxonomy for an auth probe that could not answer; no in-tree backend reports "
        "it (pi lets an unanswered auth probe through and its catalog check decides)."
    ),
    "context_too_large": (
        "SDK taxonomy for a context over the backend's limit; no in-tree path reports it: a "
        "review truncates its diff and sets meta.truncated, and an oversized input is "
        "refused pre-spend as input_too_large."
    ),
    "schema_violation": (
        "A parser classification (schemas/structured.py), never an envelope: a review "
        "delivers such an answer as review_status unstructured, a consult as prose, and a "
        "delegate parses none."
    ),
    "unsupported_detail": (
        "SDK taxonomy; `detail` is a closed enum the call boundary refuses as invalid_arguments."
    ),
    "unsupported_isolation": (
        "SDK taxonomy; backend_options.isolation is a closed enum refused as invalid_arguments."
    ),
    "unsupported_sandbox": (
        "SDK taxonomy; amicus has no sandbox parameter, and backend_options.access is a "
        "closed enum refused as invalid_arguments."
    ),
    "unsupported_tier": "SDK taxonomy; amicus has no tier parameter.",
}


def unaccounted_codes(catalog: Sequence[str]) -> list[str]:
    """The codes of `catalog` on no tool row and in neither classification: each is either
    undocumented on the tools that return it or an unexplained catalog entry (#440)."""
    on_rows = {code for row in TOOL_DETAILS.values() for code in row["error_codes"]}
    classified = set(RESOURCE_ONLY_CODES) | set(RESERVED_CODES)
    return sorted(set(catalog) - on_rows - classified)


_REVIEW_PREVIEW_PARAMS: tuple[list[str], list[str]] = (
    ["backend"],
    [
        "scope",
        "base",
        "commit",
        "paths",
        "model",
        "reasoning_effort",
        "workspace_root",
        "backend_options",
    ],
)
_JOB_PARAMS: dict[str, tuple[list[str], list[str]]] = {
    "amicus_consult_dry_run": (
        ["backend", "question"],
        [
            "context_paths",
            "extra_context",
            "instructions_append",
            "model",
            "reasoning_effort",
            "workspace_root",
            "backend_options",
        ],
    ),
    "amicus_review_changes_dry_run": _REVIEW_PREVIEW_PARAMS,
    "amicus_delegate_dry_run": (
        ["backend", "task"],
        ["model", "reasoning_effort", "workspace_root", "backend_options"],
    ),
    "amicus_adversarial_review_dry_run": (
        ["backend", "target"],
        [
            "evidence",
            "scope",
            "base",
            "commit",
            "paths",
            "untracked",
            "context_paths",
            "focus",
            "workspace_root",
            "extra_context",
            "model",
            "reasoning_effort",
            "backend_options",
        ],
    ),
    "amicus_backends": ([], ["backend", "detail"]),
    "amicus_models": (["backend"], ["query"]),
    "amicus_capabilities": (
        [],
        ["detail", "include_instructions", "include_schemas", "include_tool_details"],
    ),
    "amicus_job_status": (["job_id"], ["workspace_root", "wait_seconds"]),
    "amicus_job_result": (["job_id"], ["workspace_root", "detail", "wait_seconds"]),
    "amicus_job_consume_result": (["job_id"], ["workspace_root", "detail"]),
    "amicus_job_export_diff": (["job_id", "path"], ["workspace_root", "wait_seconds"]),
    "amicus_job_cancel": (["job_id"], ["workspace_root"]),
    "amicus_job_list": ([], ["workspace_root", "limit", "cursor", "status", "backend", "task_id"]),
}


def _params_for(name: str) -> tuple[list[str], list[str]]:
    if name in _JOB_PARAMS:
        return _JOB_PARAMS[name]
    required = sorted(expected_required(name))
    optional = sorted(expected_params(name) - set(required))
    return required, optional


def _status_of(plugin: BackendPlugin) -> BackendStatus:
    try:
        rep = plugin.status.probe()
    except Exception as exc:
        return BackendStatus(installed=False, warnings=[f"status probe failed: {exc_summary(exc)}"])
    return BackendStatus(
        installed=rep.installed,
        version=rep.version,
        authenticated=rep.authenticated,
        warnings=list(rep.warnings),
    )


def _options_for(backend_id: str, plugin: BackendPlugin | None) -> list[BackendOptionInfo]:
    defaults: dict[str, dict[str, Any]] = {}
    if plugin:
        for option in plugin.options:
            defaults.setdefault(option.name, {}).update(
                {verb: option.default for verb in sorted(option.applies_to)}
            )
    out: list[BackendOptionInfo] = []
    for name, per_backend in OPTION_ALLOWED_VALUES.items():
        if backend_id in per_backend:
            allowed = per_backend[backend_id]
            by_verb = defaults.get(name, {})
            common = next(iter(by_verb.values()), None)
            varies = any(value != common for value in by_verb.values())
            out.append(
                BackendOptionInfo(
                    name=name,
                    allowed_values=list(allowed) if allowed else None,
                    default=None if varies else common,
                    default_by_verb=by_verb if varies else None,
                )
            )
    return out


def backends_payload(
    settings: Settings,
    registry: BackendRegistry,
    config_errors: list[str],
    backend: str | None = None,
    *,
    detail: str,
) -> dict[str, Any]:
    """`detail` is keyword-required so the tool and the amicus://backends/{backend}
    resource each choose a projection on purpose; neither can inherit the other's."""
    ids = list(dict.fromkeys([*BACKEND_IDS, *settings.enabled_backends]))
    entries: list[BackendEntry] = []
    for backend_id in ids:
        if backend is not None and backend_id != backend:
            continue
        plugin = registry.get(backend_id)
        contract = plugin.contract if plugin else None
        effects = plugin.effects if plugin else KNOWN_EFFECTS.get(backend_id)
        entries.append(
            BackendEntry(
                id=backend_id,
                display_name=contract.display_name
                if contract
                else KNOWN_DISPLAY_NAMES.get(backend_id, backend_id),
                enabled=backend_id in settings.enabled_backends,
                available=plugin is not None,
                status=_status_of(plugin) if plugin else None,
                features=sorted(contract.supported_features) if contract else [],
                effects=EffectsInfo(
                    paid_calls_destructive=effects.paid_calls_destructive if effects else True,
                    job_reads_read_only=True,
                ),
                options=_options_for(backend_id, plugin),
                egress=(plugin.egress or None) if plugin else None,
                carriers=(plugin.carriers or None) if plugin else None,
                readonly_honesty=contract.readonly_honesty_statement if contract else None,
                implicit_context=contract.implicit_context_disclosure if contract else None,
                deprecation=backend_deprecation(backend_id),
                model_policy=_model_policy_for(settings, backend_id, plugin),
            )
        )
    unavailable = [
        UnavailableEntry(id=u.backend_id, reason=u.reason, detail=u.detail)
        for u in registry.unavailable.values()
        if backend is None or u.backend_id == backend
    ]
    omitted = list(BACKEND_DISCLOSURE_FIELDS) if detail == "summary" else []
    return BackendsResult(
        backends=entries,
        unavailable=unavailable,
        env_warnings=[
            *settings.env_warnings,
            *(f"{p} is an unexpanded ${{...}} placeholder" for p in settings.placeholders),
        ],
        config_errors=list(config_errors),
        omitted_fields=omitted,
    ).model_dump(mode="json", exclude={"backends": {"__all__": set(omitted)}})


def _model_policy_for(
    settings: Settings, backend_id: str, plugin: BackendPlugin | None
) -> ModelPolicyInfo:
    if policy_blocked(settings):
        return ModelPolicyInfo(state="invalid", deny_patterns=[])
    patterns = settings.model_policy.patterns_for(backend_id)
    if not patterns:
        return ModelPolicyInfo(state="inactive", deny_patterns=[])
    default = _configured_default_model(plugin)
    return ModelPolicyInfo(
        state="active",
        deny_patterns=list(patterns),
        default_denied=None
        if default is None
        else settings.model_policy.denied_by(backend_id, default) is not None,
    )


def policy_blocked(settings: Settings) -> bool:
    """True when AMICUS_DENY_MODELS is malformed or an unexpanded placeholder: either way
    every paid tool and dry run refuses (model_policy_invalid or unexpanded_env_placeholder)."""
    return settings.model_policy_error is not None or "AMICUS_DENY_MODELS" in settings.placeholders


def _configured_default_model(plugin: BackendPlugin | None) -> str | None:
    """The backend's AMICUS_*_MODEL default as prepare_run would resolve it, or None."""
    if plugin is None:
        return None
    default = next((o.default for o in plugin.options if o.name == "model"), None)
    return default if isinstance(default, str) and default.strip() else None


def _pricing_info(pricing: ModelPricing | None) -> ModelPricingInfo | None:
    if pricing is None:
        return None
    return ModelPricingInfo(
        input=pricing.input,
        output=pricing.output,
        cache_read=pricing.cache_read,
        cache_write=pricing.cache_write,
        tiers=[
            ModelPricingTier(
                input_tokens_above=tier.input_tokens_above,
                input=tier.input,
                output=tier.output,
                cache_read=tier.cache_read,
                cache_write=tier.cache_write,
            )
            for tier in pricing.tiers
        ],
    )


def models_payload(
    registry: BackendRegistry,
    backend: str,
    settings: Settings,
    *,
    query: ModelQuery | None = None,
) -> dict[str, Any]:
    """The `amicus_models` payload. Without a query it is the plain listing, the first
    `display_limit` rows, which amicus://models/{backend} also serves. With one, model policy
    runs over the whole scan and `select` over what it allows (ADR 0053)."""
    policy = settings.model_policy
    state = (
        "invalid"
        if policy_blocked(settings)
        else ("active" if policy.patterns_for(backend) else "inactive")
    )
    plugin = registry.get(backend)
    if plugin is None:
        return ModelCatalogResult(
            backend=backend, available=False, models=[], source="none", model_policy=state
        ).model_dump(mode="json")
    listing = plugin.models.read()
    selection = None
    if query is None:
        rows = listing.models[: listing.display_limit]
        truncated = listing.truncated or len(rows) < len(listing.models)
        allowed = [m for m in rows if policy.denied_by(backend, m.slug) is None]
        shown = allowed
        hint = _truncation_hint(backend, len(rows), len(allowed)) if truncated else None
    else:
        rows = listing.models
        truncated = listing.truncated
        allowed = [m for m in rows if policy.denied_by(backend, m.slug) is None]
        shown, selection = select(allowed, query)
        hint = _truncation_hint(backend, len(rows), queried=True) if truncated else None
    return ModelCatalogResult(
        backend=backend,
        available=True,
        models=[
            ModelInfo(
                slug=m.slug,
                display_name=m.display_name,
                default_reasoning_effort=m.default_reasoning_effort,
                supported_reasoning_efforts=list(m.supported_reasoning_efforts)
                if m.supported_reasoning_efforts is not None
                else None,
                context_tokens=m.context_tokens,
                max_output_tokens=m.max_output_tokens,
                pricing=_pricing_info(m.pricing),
                advertised_reasoning_efforts=list(m.advertised_reasoning_efforts)
                if m.advertised_reasoning_efforts is not None
                else None,
            )
            for m in shown
        ],
        source=listing.source,
        fetched_at=listing.fetched_at,
        truncated=truncated,
        truncation_hint=hint,
        hidden_by_policy=len(rows) - len(allowed),
        model_policy=state,
        selection=selection,
    ).model_dump(mode="json")


# What a cut listing changes for the next call depends on what the backend checks (#443).
# pi looks the exact model up on its own (PiModels.lookup) and checks the effort against that
# row before spending, so only the listing is short; that lookup has a bound of its own, and
# pi refuses what it cannot resolve, so the hint never promises acceptance. Other
# backends do not promise validation past a truncated listing's cut.
_PAST_THE_CUT_CHECKED = frozenset({"pi"})


def _truncation_hint(
    backend: str, count: int, shown: int | None = None, *, queried: bool = False
) -> str:
    if queried:
        head = (
            f"the catalog scan was cut at amicus's entry bound after {count} models from its "
            "start, and the query compared only those: rows past the scan were never "
            "compared, so a short or empty result says nothing about them"
        )
    else:
        head = (
            f"the catalog was cut at amicus's entry bound and these {count} models come from "
            "its start"
            if shown is None or shown == count
            else (
                f"the catalog was cut at amicus's entry bound after {count} models from its "
                f"start, of which these {shown} are not denied by AMICUS_DENY_MODELS"
            )
        )
    if backend in _PAST_THE_CUT_CHECKED:
        return (
            f"{head}; only this listing was cut: pass an exact provider/id past it as `model` "
            "and pi still checks it and its reasoning_effort before any spend, refusing a "
            "model it cannot resolve"
        )
    return (
        f"{head}; a slug past the cut may still be valid as `model`, but amicus cannot check "
        "a reasoning_effort against what that model declares"
    )


async def capabilities_payload(
    app: FastMCP,
    settings: Settings,
    registry: BackendRegistry,  # noqa: ARG001 - accepted for a future per-backend capabilities pass
    config_errors: list[str],  # noqa: ARG001 - accepted; not yet surfaced in CapabilitiesResult
    tasks_active: bool,
    detail: str = "summary",
    include_schemas: Sequence[str] | None = None,
    include_tool_details: bool = True,
    include_instructions: bool = False,
) -> dict[str, Any]:
    effects = effects_for(settings)
    details = [
        ToolCapability(
            name=name,
            cost=TOOL_DETAILS[name]["cost"],
            stability=tool_stability(name),
            deprecation=tool_deprecation(name),
            backends=TOOL_DETAILS[name]["backends"],
            use_when=TOOL_DETAILS[name]["use_when"],
            required_params=_params_for(name)[0],
            key_optional_params=_params_for(name)[1],
            returns=TOOL_DETAILS[name]["returns"],
            error_codes=TOOL_DETAILS[name]["error_codes"],
        )
        for name in TOOL_ORDER
    ]
    schemas: dict[str, Any] | None = None
    if include_schemas:
        bodies = {
            "error-envelope": ERROR_ENVELOPE_SCHEMA,
            "result-meta": RESULT_META_SCHEMA,
            "capabilities-result": CAPABILITIES_RESULT_SCHEMA,
            "parameter-contracts": params_resource_body(),
        }
        schemas = {k: bodies[k] for k in include_schemas}
    caps = CapabilitiesResult(
        name=SERVER_NAME,
        version=__version__,
        surface_digest=await surface.surface_digest(app),
        transport="stdio",
        stability=server_stability(),
        enabled_backends=list(settings.enabled_backends),
        active_tools=list(ACTIVE_TOOLS),
        free_tools=list(FREE_TOOLS),
        job_tools=list(JOB_TOOLS),
        tool_details=details,
        error_codes=list(ERROR_CODES),
        scope=[
            "Second opinions, git-change reviews, adversarial critiques and delegated diffs "
            "from Codex, Claude Code or Pi, selected per call.",
            "Durable background jobs for every paid verb, plus the tasks extension when enabled.",
        ],
        negative_scope=[
            "Never applies a diff to your working tree.",
            "Never bypasses a backend's sandbox or approvals.",
            "Does not bound what a backend CLI reads: the workspace selects where it works, "
            "not what it can read.",
            "No session transfer in v1.",
        ],
        prerequisites=[
            "At least one backend CLI installed and authenticated (amicus_backends reports which).",
            FIRST_USE,
            WORKSPACE_PREREQUISITE,
        ],
        deprecation_policy=(
            "A deprecated tool, parameter, code or backend stays discoverable for two minor "
            "releases with a deprecation marker naming the replacement: a tool's in its "
            "lifecycle _meta, a backend's on its amicus_backends entry and as meta.deprecation "
            "on every envelope it produces."
        ),
        tool_error_carrier=(
            "tool result with isError: true; the error envelope is in structuredContent, and "
            "content[0].text mirrors it as JSON. error.request_id carries the same value as "
            "meta.request_id (mirrored)."
        ),
        resource_error_carrier=(
            "JSON-RPC error; the envelope (machine_code/human_message/backend/temporary/"
            "retry_after_ms/repair/resource_uri/request_id) is in error.data. Classify by "
            "error.data.machine_code: the numeric is era-bound (-32002 on a 2025-11-25 "
            "connection, -32602 on 2026-07-28; -32603 for a read failure on both)."
        ),
        annotations_reading=(
            "Annotations describe the worst ENABLED backend, not the backend selected per "
            f"call: paid tools are destructiveHint {str(effects.paid_calls_destructive).lower()} "
            "for this profile because "
            + (
                ", and ".join(destructive_causes(settings))
                if effects.paid_calls_destructive
                else "every enabled backend confines writes to a throwaway worktree"
            )
            + ". "
            + "A paid call never deletes a tracked result amicus has not yet returned to make "
            "room for its own job record: the per-workspace cap (AMICUS_JOB_MAX_COUNT) evicts "
            "only expired records, terminal errors, results already returned once and records "
            "written before delivery was tracked, whatever release wrote them; when only "
            "running jobs and tracked, unreturned results remain it refuses the call pre-spend "
            "with job_cap_reached. Returned once means amicus handed the result back, not that "
            "the client received it. "
            + "readOnlyHint tracks whether a call changes observable state that outlives the "
            "response (a job record, committed spend), so paid tools are readOnlyHint false "
            "even when the run writes nothing, and job reads stay readOnlyHint true under the "
            "observable-scope reading, although amicus_job_result records each result it "
            "returns, which makes that result evictable by the cap. amicus_job_export_diff is "
            "readOnlyHint false and destructiveHint false: it creates one new file the caller "
            "names, never overwriting one. amicus_job_consume_result "
            "and amicus_job_cancel are destructiveHint true in every profile: consume deletes "
            "a retained result and cancel kills the worker and removes its worktree, so "
            "neither update is additive. Per-backend effects are published on amicus_backends."
        ),
        tasks=TaskSupport(
            enabled=tasks_active,
            task_tools=list(PAID_TOOLS) if tasks_active else [],
            fallback=(
                "A `completed` task is a delivery statement, not a success statement: inspect "
                "the delivered result's ok field (isError is set on it too). Only a modern-era "
                "client that declares the extension gets a task; a handshake-era client gets "
                "the plain result. A task result is readable through tasks/get for 15 minutes "
                "after completion; the job behind it is retained separately for AMICUS_JOB_TTL "
                "(default 24h, operator-configurable down to 60s, so it can expire before or "
                "after the task result), amicus_job_list(task_id=...) recovers it while "
                f"retained and while its task_id is among the {MAX_ENTRIES:,} distinct task ids "
                "most recently first recorded on this server's state directory (every tasked "
                "call in every workspace counts, finished or not, and recording a task id again "
                "does not refresh it; omit task_id to list the workspace's retained "
                "jobs once it is evicted), cancelling the task cancels the job unless the "
                "call carried an "
                "idempotency_key (a keyed job is shared and survives; replay the key or use "
                "amicus_job_list), and every host can use the amicus_job_* tools instead."
            ),
        ),
        meta_fields=list(Meta.model_fields),
        schemas=schemas,
        # The text the app serves, not a second copy of it: the one a cut host showed part of.
        instructions=app.instructions if include_instructions else None,
    ).model_dump(mode="json", exclude_none=True)
    for entry in caps["tool_details"]:
        # Re-stamped from the lifecycle source rather than left to the exclude_none dump,
        # which would drop a marker's null `replaced_by` and an absent marker's key.
        entry["deprecation"] = deprecation_marker(entry["name"])
    if not include_tool_details:
        caps["tool_details"] = []
    elif detail == "summary":
        caps["tool_details"] = [
            {k: d.get(k) for k in _SUMMARY_FIELDS} for d in caps["tool_details"]
        ]
    return caps


def register(
    app: FastMCP, settings: Settings, registry: BackendRegistry, state: AppState
) -> tuple[str, ...]:
    @app.tool(
        name="amicus_backends",
        annotations=annotations_for("free", settings),
        output_schema=BACKENDS_SCHEMA,
        title="List backends and their readiness (free)",
        meta=lifecycle_meta("amicus_backends"),
        description=(
            f"{FREE_MARKER} Choose a harness. Use detail=full before the first paid call to "
            "see each backend's egress, prompt carriers, read-only honesty and implicit "
            "context; summary (default) names these in omitted_fields and is enough for a "
            "readiness re-check. Lists every known backend with enabled/available state, an "
            "installed/authenticated probe for the available ones, declared features, the "
            "backend_options each accepts with allowed values and annotation effects; plus "
            "why an enabled backend is unavailable, env warnings and config errors."
        ),
    )
    @guard("amicus_backends")
    async def amicus_backends(
        backend: OptionalBackendParam = None, detail: BackendsDetailParam = "summary"
    ) -> dict[str, Any]:
        """List backends."""
        return await asyncio.to_thread(
            backends_payload, settings, registry, state.config_errors, backend, detail=detail
        )

    @app.tool(
        name="amicus_models",
        annotations=annotations_for("free", settings),
        output_schema=MODEL_CATALOG_SCHEMA,
        title="List a backend's models (free)",
        meta=lifecycle_meta("amicus_models"),
        description=(
            f"{FREE_MARKER} Choose a model for a harness: advisory model slugs for `backend` "
            "(pass as `model`) with each "
            "model's accepted reasoning efforts and, for pi, the levels its catalog "
            "advertises; the backend validates the real values. "
            "pi lists exact provider/id rows of providers it holds credentials for. "
            "`query` filters, sorts and limits: a row whose price or context is unknown "
            "never passes a bound on it, `selection` counts what was excluded, `truncated` "
            "says the scan was cut short and `omitted_by_limit` that `limit` was. "
            "A short result is no evidence a model is unavailable. The listing can change "
            "without the fingerprint moving; without `query`, it is the payload of "
            "amicus://models/{backend}."
        ),
    )
    @guard("amicus_models")
    async def amicus_models(backend: BackendParam, query: ModelQueryParam = None) -> dict[str, Any]:
        """List a backend's models. Reports `backend_unavailable`, like every paid tool,
        when the backend has no loaded plugin (see `resolve_paid_call`'s same shape)."""
        plugin = registry.get(backend)
        if plugin is None:
            why = registry.unavailable_for(backend)
            detail = f"{why.reason}: {why.detail}" if why else "not enabled in AMICUS_BACKENDS"
            return error_envelope(
                "backend_unavailable",
                f"backend {backend!r} is unavailable ({detail})",
                base_meta(backend=backend),
                backend=backend,
            )
        return await asyncio.to_thread(
            functools.partial(models_payload, registry, backend, settings, query=query)
        )

    @app.tool(
        name="amicus_capabilities",
        annotations=annotations_for("free", settings),
        output_schema=CAPABILITIES_SCHEMA,
        title="List server capabilities (free)",
        meta=lifecycle_meta("amicus_capabilities"),
        description=(
            f"{FREE_MARKER} Inspect the server contract and compatibility; for backend "
            "readiness use amicus_backends. "
            "The tool inventory, fingerprint and surface_digest (cache by them), "
            "result_format (the stored job-result version this release reads), "
            "the full error-code catalog, the annotation policy, the tasks/jobs contract, and "
            "meta's field list. detail sets how much each tool_details row carries (summary, "
            "the default, or full); include_tool_details=false drops the rows for a cheap "
            "digest re-check; include_schemas embeds error-envelope, result-meta, "
            "capabilities-result and/or parameter-contracts for resource-blind clients; "
            "include_instructions=true adds the server instructions text in full."
        ),
    )
    @guard("amicus_capabilities")
    async def amicus_capabilities(
        detail: CapabilitiesDetailParam = "summary",
        include_schemas: IncludeSchemasParam = None,
        include_tool_details: IncludeToolDetailsParam = True,
        include_instructions: IncludeInstructionsParam = False,
    ) -> dict[str, Any]:
        """List capabilities. An unknown `include_schemas` name is rejected at the call
        boundary (ValidationEnvelopeMiddleware) since the parameter is a Literal list."""
        return await capabilities_payload(
            app,
            settings,
            registry,
            state.config_errors,
            state.tasks_active,
            detail,
            include_schemas,
            include_tool_details,
            include_instructions,
        )

    return ("amicus_backends", "amicus_models", "amicus_capabilities")
