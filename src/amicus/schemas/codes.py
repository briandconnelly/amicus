"""Closed value sets: backend ids, verbs, the error-code catalog, repair steps.

The catalog is DERIVED from the SDK's shared taxonomy so it cannot drift from it:
universal codes, the four per-backend codes generalized to ``backend_*`` (the concrete
backend rides ``error.backend``), the feature codes some v1 backend declares, and the
amicus-local codes. A backend-LOCAL code (codex's ``user_config_rejected``; Claude's
``budget_exceeded``, ``claude_permission_error``, ``api_key_invalid``, ``api_key_missing``)
joins this catalog when its backend is ported, as a deliberate fingerprint bump.
"""

from __future__ import annotations

from typing import Literal, get_args

from amicus.sdk.conventions import envelope as _pe

BACKEND_IDS: tuple[str, ...] = ("codex", "claude", "pi")
BackendId = Literal["codex", "claude", "pi"]

VERBS: tuple[str, ...] = ("consult", "review_changes", "adversarial_review", "delegate")
Verb = Literal["consult", "review_changes", "adversarial_review", "delegate"]

# The backends each paid verb accepts (#246, ADR 0040): the `backend` enum a tool publishes
# is exactly this set, so a schema-driven caller is never offered a backend the verb
# rejects. `tools.discovery.TOOL_DETAILS[...]["backends"]` reads these; a test keeps them
# equal to the published enums.
DelegateBackendId = Literal["codex", "pi"]
AdversarialBackendId = Literal["claude"]
VERB_BACKENDS: dict[str, tuple[str, ...]] = {
    "consult": BACKEND_IDS,
    "review_changes": BACKEND_IDS,
    "delegate": get_args(DelegateBackendId),
    "adversarial_review": get_args(AdversarialBackendId),
}

# The four codes the SDK mints per backend, generalized so the catalog stays closed.
_MINTED_SUFFIXES = ("_not_found", "_auth_required", "_auth_indeterminate", "_rate_limited")
GENERALIZED_BACKEND_CODES = frozenset(f"backend{s}" for s in _MINTED_SUFFIXES)

# Feature codes for the features the v1 backends declare (pi: model_validation and
# empty_response_detection). Codex's `transfer` is deferred, so its codes are not minted.
_FEATURE_CODES = _pe.feature_codes(frozenset({"model_validation", "empty_response_detection"}))

LOCAL_CODES = frozenset(
    {
        # amicus's own orchestration refused to read the file a backend answered in (#162),
        # or its capture of the output stream a backend answered on cut the answer (#198).
        "answer_unavailable",
        # The per-workspace job cap is full of records it may not evict (running jobs and
        # results not yet returned once), so a new paid start was refused pre-spend (#244).
        "job_cap_reached",
        # The registry recorded the backend as unavailable (import, conformance, config).
        "backend_unavailable",
        # The backend does not declare the feature this verb needs: a defensive check, since
        # each tool's backend enum already rejects such a pairing as invalid_arguments (#246).
        "feature_unsupported",
        # Codex-local (M1): the user's own CLI config carries a key or value the installed
        # CLI refuses at startup; zero spend. Preserved verbatim, never generalized.
        "user_config_rejected",
        # Codex-local (#672): codex's managed requirements disallow the approval_policy=never
        # pin, or could not be read to confirm it; refused pre-spend.
        "approval_pin_overridden",
        # Codex-local (#812, #815): a layer codex ranks above the command line, its managed
        # requirements or a legacy managed_config.toml, leaves on a feature amicus disables
        # (memories or remote_plugin), or codex's feature state could not be read to confirm
        # the disables; refused pre-spend.
        "feature_pin_overridden",
        # Claude-local (M4), all preserved verbatim: the best-effort spend threshold stopped
        # the run (a failure envelope on either exit code; MAY have spent, past the threshold) ...
        "budget_exceeded",
        # ... a tool call was denied under the access allowlist and nothing usable came back ...
        "claude_permission_error",
        # ... ANTHROPIC_API_KEY was rejected by the provider ...
        "api_key_invalid",
        # ... config_mode=bare was requested without ANTHROPIC_API_KEY; refused pre-spend.
        "api_key_missing",
        # The operator's AMICUS_DENY_MODELS refused the model selector pre-spend (#547) ...
        "model_denied",
        # ... or is malformed, so every paid tool and dry run fails closed.
        "model_policy_invalid",
        # amicus_job_export_diff created the export file and could not finish it, so it
        # removed the file; the record is kept undelivered (#556, ADR 0054).
        "export_failed",
    }
)

ERROR_CODES: tuple[str, ...] = tuple(
    sorted(_pe.UNIVERSAL_CODES | GENERALIZED_BACKEND_CODES | _FEATURE_CODES | LOCAL_CODES)
)
ErrorCode = Literal[
    "answer_unavailable",
    "api_key_invalid",
    "approval_pin_overridden",
    "api_key_missing",
    "backend_auth_indeterminate",
    "backend_auth_required",
    "backend_not_found",
    "backend_rate_limited",
    "backend_unavailable",
    "budget_exceeded",
    "claude_permission_error",
    "cli_contract_changed",
    "context_too_large",
    "empty_response",
    "export_failed",
    "extra_args_rejected",
    "feature_pin_overridden",
    "feature_unsupported",
    "git_unavailable",
    "idempotency_conflict",
    "idempotency_in_progress",
    "idempotency_result_unavailable",
    "input_too_large",
    "internal_error",
    "invalid_arguments",
    "invalid_base",
    "invalid_commit",
    "invalid_json",
    "invalid_model",
    "invalid_paths",
    "invalid_reasoning_effort",
    "invalid_scope",
    "invalid_workspace_root",
    "job_cancelled",
    "job_cap_reached",
    "job_failed",
    "job_not_found",
    "job_result_incompatible",
    "job_running",
    "job_timeout",
    "model_denied",
    "model_policy_invalid",
    "nonzero_exit",
    "not_a_git_repo",
    "resource_not_found",
    "schema_violation",
    "timeout",
    "unexpanded_env_placeholder",
    "unsupported_detail",
    "unsupported_isolation",
    "unsupported_sandbox",
    "unsupported_tier",
    "user_config_rejected",
    "workspace_outside_roots",
    "worktree_error",
]

REPAIR_STEPS: tuple[str, ...] = tuple(sorted(_pe.REPAIR_STEPS))
RepairStep = Literal[
    "authenticate",
    "correct_arguments",
    "correct_config",
    "fetch_job_result",
    "init_git_repo",
    "inspect_and_retry",
    "install_backend",
    "install_git",
    "list_jobs",
    "list_resources",
    "poll_job_status",
    "reduce_input",
    "retry_after_delay",
    "retry_then_report",
    "start_new_job",
    "update_plugin",
    "use_allowed_value",
    "use_new_idempotency_key",
    "use_workspace_in_roots",
]


def generalize_code(code: str, backend_id: str) -> str:
    """Rewrite ``<backend_id><suffix>`` to ``backend<suffix>`` for the four minted codes.

    Every other code — universal, feature, or backend-local — is returned verbatim."""
    for suffix in _MINTED_SUFFIXES:
        if code == f"{backend_id}{suffix}":
            return f"backend{suffix}"
    return code
