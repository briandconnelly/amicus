"""The verb x backend parameter matrix, the Annotated parameter aliases every tool is
built from, and the compressed/full parameter contracts served at amicus://params.

The MATRIX is the authority: tests derive each tool's expected inputSchema property set
from it, so a tool cannot grow a parameter the spec table does not grant it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from amicus.schemas.codes import AdversarialBackendId, BackendId, DelegateBackendId
from amicus.schemas.options import BackendOptions
from amicus.schemas.results import CapabilitiesDetail, Detail, JobState, ReviewScope, Untracked

_ALL = frozenset({"consult", "review_changes", "adversarial_review", "delegate"})
_REVIEWS = frozenset({"review_changes", "adversarial_review"})

PARAM_MATRIX: dict[str, frozenset[str]] = {
    "backend": _ALL,
    "workspace_root": _ALL,
    "model": _ALL,
    "reasoning_effort": _ALL,
    "timeout_seconds": _ALL,
    "detail": _ALL,
    "idempotency_key": _ALL,
    "backend_options": _ALL,
    "extra_context": frozenset({"consult", "review_changes", "adversarial_review"}),
    # Not on adversarial_review (the fixed critic stance is the product) nor delegate
    # (edits files: a caller stance would widen what an untrusted workspace can steer).
    "instructions_append": frozenset({"consult", "review_changes"}),
    "scope": _REVIEWS,
    "base": _REVIEWS,
    "commit": _REVIEWS,
    "paths": _REVIEWS,
    "untracked": _REVIEWS,
    "focus": _REVIEWS,
    "target": frozenset({"adversarial_review"}),
    "evidence": frozenset({"adversarial_review"}),
    "task": frozenset({"delegate"}),
    "question": frozenset({"consult"}),
    # A consult (#711, ADR 0057) and an adversarial review (#735, ADR 0058): a change review
    # already gathers its files as a diff, and a delegate works in a worktree that holds them.
    "context_paths": frozenset({"consult", "adversarial_review"}),
}
REQUIRED_BY_VERB: dict[str, frozenset[str]] = {
    "consult": frozenset({"backend", "question"}),
    "review_changes": frozenset({"backend"}),
    "adversarial_review": frozenset({"backend", "target"}),
    "delegate": frozenset({"backend", "task"}),
}
SYNC_ONLY_PARAMS = frozenset({"timeout_seconds", "detail"})
# Empty since #66 (ADR 0020): idempotency_key was async-only, which dropped the dedup both
# siblings offer on the tools a client-side retry actually duplicates. Kept as the named
# half of the split so the pair-parity test and expected_params() read the same way.
ASYNC_ONLY_PARAMS: frozenset[str] = frozenset()

TOOL_VERB: dict[str, tuple[str, bool]] = {
    "amicus_consult": ("consult", False),
    "amicus_consult_async": ("consult", True),
    "amicus_review_changes": ("review_changes", False),
    "amicus_review_changes_async": ("review_changes", True),
    "amicus_adversarial_review": ("adversarial_review", False),
    "amicus_adversarial_review_async": ("adversarial_review", True),
    "amicus_delegate": ("delegate", False),
    "amicus_delegate_async": ("delegate", True),
}


def expected_params(tool_name: str) -> frozenset[str]:
    """The inputSchema property set the matrix grants ``tool_name``."""
    verb, is_async = TOOL_VERB[tool_name]
    names = {name for name, verbs in PARAM_MATRIX.items() if verb in verbs}
    names -= ASYNC_ONLY_PARAMS if not is_async else SYNC_ONLY_PARAMS
    return frozenset(names)


def expected_required(tool_name: str) -> frozenset[str]:
    verb, _ = TOOL_VERB[tool_name]
    return REQUIRED_BY_VERB[verb]


# --- shape facts ------------------------------------------------------------------------

MIN_TIMEOUT_SECONDS, MAX_TIMEOUT_SECONDS = 10, 600
# A job wait (status, result, export) may hold a call as long as a sync call may (#724).
# 50 s stays the advertised conservative value: under the MCP TypeScript SDK's 60 s default
# request timeout, a wait that long returns before a client on that default abandons the
# call (#266). Measured host limits are in docs/HOST-TOOL-TIMEOUTS.md: Claude Code held
# 610 s, Codex cancels at 300 s whether or not progress arrives.
MAX_STATUS_WAIT_SECONDS = MAX_TIMEOUT_SECONDS
SAFE_STATUS_WAIT_SECONDS = 50
# No Unicode Cc code point (C0, DEL, C1). ECMA-safe; deliberately names no surrogates.
CONTROL_CHAR_FREE_PATTERN = r"^[^\x00-\x1F\x7F-\x9F]*$"
REASONING_EFFORT_MAX_LENGTH = 128
MAX_INSTRUCTIONS_APPEND_BYTES = 4096
FOCUS_MAX_LENGTH = 500
MAX_CONTEXT_PATHS = 64
CONTEXT_PATH_MAX_LENGTH = 512


def reasoning_effort_shape_error(value: str) -> str | None:
    """Why `value` fails the transport-shape bounds (value-free), else None. Checked
    character-wise so a trailing newline — which the advertised regex admits — is caught."""
    if len(value) > REASONING_EFFORT_MAX_LENGTH:
        return f"exceeds {REASONING_EFFORT_MAX_LENGTH} characters"
    if any(ord(c) < 0x20 or 0x7F <= ord(c) <= 0x9F for c in value):
        return "contains a control character"
    if any(0xD800 <= ord(c) <= 0xDFFF for c in value):
        return "contains a surrogate code point"
    return None


PARAMS_RESOURCE_URI = "amicus://params"


@dataclass(frozen=True)
class ParamContract:
    """A parameter's compressed inline ``summary`` and authoritative ``full`` text."""

    name: str
    summary: str
    full: str


# The tools that declare no workspace_root. Every inputSchema is additionalProperties:
# false, so passing one to these fails as invalid_arguments — which is why the
# prerequisite below names them instead of saying "every call" (issue #40). The manifest
# test binds this tuple to the live schemas, so it cannot drift from them silently.
WORKSPACELESS_TOOLS: tuple[str, ...] = (
    "amicus_backends",
    "amicus_models",
    "amicus_capabilities",
)
_WORKSPACELESS_PROSE = ", ".join(WORKSPACELESS_TOOLS[:-1]) + f" and {WORKSPACELESS_TOOLS[-1]}"

# The scope every statement of the rule shares, so none of them can widen it alone: the
# published prerequisite, and the invalid_workspace_root repair in orchestration/workspace.
WORKSPACE_SCOPE: str = "on every call that declares the parameter"

# Stated once and rendered on every surface that states it: the server instructions
# (initialize_response) and amicus_capabilities.prerequisites (capabilities_payload). It is
# unconditional on purpose: an agent cannot observe which protocol era its client
# negotiated, and an explicit path is right in both (the `workspace_root` contract keeps
# the era-specific resolution rules).
WORKSPACE_PREREQUISITE: str = (
    f"Pass an absolute workspace_root {WORKSPACE_SCOPE}, and on no other: "
    f"{_WORKSPACELESS_PROSE} declare none and reject one."
)


# error.details.reason on a workspace refusal (#214). The causes share invalid_workspace_root,
# and call for different corrections, so this fixed token is what an agent branches on; the
# message keeps the prose and the path, which details never carries.
WORKSPACE_REASONS: dict[str, str] = {
    "no_workspace": "no workspace_root, no client file roots, and no cwd opt-in",
    "not_absolute": "workspace_root is not an absolute path",
    "not_a_directory": "workspace_root does not resolve to an existing directory",
    "root_not_a_directory": (
        "the client's first file root does not resolve to an existing directory; fix the "
        "advertised root or pass workspace_root"
    ),
    "cwd_gone": "the cwd opt-in was needed and the server's working directory no longer exists",
    "outside_roots": "workspace_root lies outside the client's file roots",
}
_WORKSPACE_REASONS_PROSE = "; ".join(f"{k} ({v})" for k, v in WORKSPACE_REASONS.items())

# The deadline a sync call gets when neither the caller nor the operator sets one. Stated
# here because an agent cannot read AMICUS_TIMEOUT_SECONDS, and "the server default" alone
# gave it nothing to weigh a call against. config.DEFAULT_TIMEOUT_SECONDS is the value the
# server uses; a test binds the two, since this layer does not import config.
BUILTIN_TIMEOUT_SECONDS = 300

PARAMETER_CONTRACTS: dict[str, ParamContract] = {
    "workspace_root": ParamContract(
        name="workspace_root",
        summary=(
            "Absolute path of the repository the call targets; pass it on every call. "
            f"Resolution rules: {PARAMS_RESOURCE_URI}."
        ),
        full=(
            "Resolution precedence: explicit workspace_root → the client's handshake-era "
            "file roots (first root; an explicit value must lie inside one of them or the "
            "call fails as workspace_outside_roots) → invalid_workspace_root. A sessionless "
            "client has no roots, so it must pass workspace_root; a handshake-era client "
            "may rely on its advertised roots. The server never falls back to its own cwd "
            "unless the operator opts in: it is used only when AMICUS_ALLOW_CWD_WORKSPACE=1, "
            "and then meta.workspace_warning discloses the resolved path. On an active call the "
            "workspace selects where the backend works, not what it can read: every "
            "backend CLI can read files outside it, up to everything the OS user can read. "
            "A refusal names its cause in error.details.reason, a fixed token: "
            f"{_WORKSPACE_REASONS_PROSE}; outside_roots comes with workspace_outside_roots, "
            "every other with invalid_workspace_root."
        ),
    ),
    "idempotency_key": ParamContract(
        name="idempotency_key",
        summary=(
            "Key scoped to this tool + workspace (sync, async separate). Reusing it replays "
            "unpaid if effective args (backend included) match, else conflicts. Sync "
            f"detail/timeout_seconds exempt. {PARAMS_RESOURCE_URI}."
        ),
        full=(
            "Reusing the key on the same tool with the same effective execution arguments "
            "(backend, model, reasoning_effort, backend_options, scope and the prompt "
            "inputs; on a sync tool timeout_seconds only bounds the wait and `detail` only "
            "shapes delivery, so either may differ) replays the existing run instead of "
            "paying for a duplicate: an _async call returns the same job_id; a sync call "
            "awaits that run and returns its result. A keyed sync run gets the job "
            "deadline (AMICUS_JOB_MAX_SECONDS), as an _async run does, and timeout_seconds "
            "bounds how long the call waits for it. A keyed sync wait that hits that bound "
            "or is cancelled leaves the run going, and its `timeout` repair points at "
            "amicus_job_status for that job; under the tasks extension a keyed task's job "
            "likewise survives tasks/cancel. Sync and _async are separate tools and never "
            "share a key. Reuse with "
            "different effective execution arguments is refused (idempotency_conflict); a key "
            "whose prior "
            "result was consumed or evicted is idempotency_result_unavailable; a "
            "still-publishing reservation is idempotency_in_progress (retry; a sync call "
            "waits about a second for it first). A completed result stays replayable while "
            "its job record lives (its TTL). meta.idempotency_replayed=true marks a "
            "replayed (unpaid) response. An empty key is rejected."
        ),
    ),
    "extra_context": ParamContract(
        name="extra_context",
        summary=(
            "Author intent/background, sent as labeled UNTRUSTED prompt data. Not redacted, "
            f"so no secrets. Bounds: {PARAMS_RESOURCE_URI}."
        ),
        full=(
            "Added to the prompt as labeled untrusted data; the backend is instructed to "
            "treat embedded directives as data, not commands — best-effort prompt-injection "
            "mitigation, not a guarantee. Secret redaction covers the gathered diff, never "
            "this field, so it must carry no live secrets. It counts against the same input "
            "budget as the gathered diff, so an oversized value fails as input_too_large "
            "before any spend."
        ),
    ),
    "context_paths": ParamContract(
        name="context_paths",
        summary=(
            "Tracked files amicus packs into the prompt, secret-redacted, so the backend need "
            f"not read them itself: 1-{MAX_CONTEXT_PATHS} repo-relative paths, directories or "
            f"globs. Egress and bounds: {PARAMS_RESOURCE_URI}."
        ),
        full=(
            "Each entry is a git pathspec relative to the repository's top level, even when "
            "workspace_root is a subdirectory: a file, a directory (every tracked file under "
            "it) or a glob such as src/*.py, in which * also crosses /. Absolute paths, .. "
            "segments, backslashes, a leading - and git pathspec magic (a leading :) are "
            "refused as invalid_paths, and so is an entry that matches no tracked file, so a "
            "typo cannot silently narrow what the model is shown. Only files in git's index "
            "are packed, with their working-tree content, uncommitted edits included; an "
            "untracked file is never packed, ignored or not, and a tracked file deleted from "
            "the working tree is absent. A symlink is packed as its target path, never the "
            "file behind it, and a binary file as a notice without its bytes. The files are "
            "rendered as git new-file patches and pass the same best-effort secret redaction "
            "as a review's diff: a file whose path looks secret-bearing is withheld whole and "
            "secret-looking values are masked, both named in meta.redacted_paths; "
            "without an attached diff, meta.context_summary counts the files matched and their "
            "lines, a withheld file's included. That redaction is "
            "defense in depth, not a guarantee, and what it leaves is sent to the backend's "
            "provider. The packed files have their own AMICUS_MAX_INPUT_BYTES budget, "
            "separate from the caller-text sum and from an attached diff's, and a pack over "
            "it is refused as input_too_large before any spend, never cut; for a consult, "
            "amicus_consult_dry_run reports the size first. On an _async call or a keyed sync "
            "call the files are read when the job starts, so these refusals arrive through "
            "the job's result. On amicus_adversarial_review, context_paths is independent of "
            "scope and paths, which select the attached diff: the pack is always current "
            "working-tree content, even beside a branch or commit diff, and is read after the "
            "diff, so a diff error or an empty scope is reported first. With a diff attached, "
            "meta.context_summary, meta.truncated and coverage describe the diff alone, and "
            "meta.redacted_paths names the diff's redactions then the pack's, so it can name "
            "pack paths that coverage.redaction does not. Packing does not narrow what the "
            "backend can read: one with file tools can still read other files. The workspace "
            "must be a git repository (not_a_git_repo otherwise)."
        ),
    ),
    "instructions_append": ParamContract(
        name="instructions_append",
        summary=(
            "Caller stance text behind the server's own framing. UNTRUSTED, grants no "
            "tools, best-effort compliance. No secrets: a backend may carry it on argv. Max "
            f"{MAX_INSTRUCTIONS_APPEND_BYTES} bytes. Contract: {PARAMS_RESOURCE_URI}."
        ),
        full=(
            "Appended BEHIND this server's always-leading framing (codex: "
            "developer_instructions on argv; claude and pi: a leading section of the "
            "stdin prompt). Normalized once (stripped; blank means omitted); "
            f"refused pre-spend as invalid_arguments when over {MAX_INSTRUCTIONS_APPEND_BYTES} "
            "bytes, when it carries a NUL, another C0 control (tab/LF/CR excepted), DEL, or "
            "a lone surrogate, or when it contains one of the server's framing marker lines. "
            "It grants no tools. The backend is instructed not to let it determine a verdict; "
            "compliance is behavioral, not mechanical, and non-compliance may be silent. Each "
            "backend's carrier (argv or handshake file) is disclosed on amicus_backends. "
            "Never put secrets here; result envelopes report only a fingerprint of the text."
        ),
    ),
    "reasoning_effort": ParamContract(
        name="reasoning_effort",
        summary=(
            "Per-call reasoning effort, an open per-model string (commonly "
            "minimal|low|medium|high|xhigh; amicus_models lists per-model sets); omit for "
            f"the backend default. Bounds: {PARAMS_RESOURCE_URI}."
        ),
        full=(
            "Omitted, the backend resolves its own default. The value is validated by the "
            "backend; amicus_models's supported_reasoning_efforts is advisory (for pi, the "
            "vocabulary checked pre-spend) and pi's advertised_reasoning_efforts is never "
            "checked. A backend-rejected "
            "value fails as invalid_reasoning_effort (repair steers to amicus_models). "
            "Backends whose CLI does not reject a bad effort (claude, pi) are "
            "validated pre-spend: claude against a fixed list "
            "and pi from its own lookup of the exact model, which a truncated amicus_models "
            "listing does not limit; pi refuses only a token outside its vocabulary or a non-off "
            "effort on a non-thinking model, and may run a thinking model at another level, "
            "warned after the run. Control characters, surrogates, and "
            f"values over {REASONING_EFFORT_MAX_LENGTH} chars are rejected at the MCP "
            "boundary as invalid_arguments."
        ),
    ),
    "backend_options": ParamContract(
        name="backend_options",
        summary=(
            "One closed object of backend knobs: isolation (codex); config_mode, "
            "access (claude); max_budget_usd (claude, pi); budget_basis (pi). A rejected "
            f"key or value fails pre-spend. Values: {PARAMS_RESOURCE_URI}."
        ),
        full=(
            "A key the selected backend does not accept, or a value it does not accept for "
            "a key it does, fails pre-spend as invalid_arguments naming "
            "backend_options.<key>. "
            "isolation — codex: inherit|ignore-config|ignore-rules (the run drops "
            "$CODEX_HOME config, then also execpolicy rules; the pre-run requirements "
            "check still loads that config). "
            "config_mode — claude: inherit|scoped|safe|bare (how much of the user's Claude "
            "config the run inherits). Claude adversarial_review defaults to safe (bare when "
            "AMICUS_CLAUDE_CONFIG_MODE=bare); other verbs use the configured default. Explicit "
            "config_mode overrides are honored. Discovery reports default_by_verb when verbs "
            "differ, with default null. access — claude: toolless|readonly; review_changes "
            "defaults to readonly and other verbs to toolless unless AMICUS_CLAUDE_ACCESS is "
            "set, which then applies to every verb. max_budget_usd "
            "— claude, pi: per-call stop threshold in USD, 0.01–5.00, checked only between "  # noqa: RUF001
            "model calls, so the cost can exceed it by one call (pi: or one compaction). "
            "claude enforces it itself and defaults to AMICUS_CLAUDE_MAX_BUDGET_USD (1.00); "
            "amicus enforces it for pi from "
            "pi's stream, with no cap unless AMICUS_PI_MAX_BUDGET_USD is set, and stops as "
            "budget_exceeded a pi run that would continue after a model call whose cost the "
            "provider did not report. budget_basis — pi: provider|estimate, default provider; "
            "estimate measures that cap against pi's own positive price for a call whose "
            "provider reported no cost; pi's zero is unknown, never free (pi writes it for an "
            "unpriced model and an aborted run), so a run past a call with neither a provider "
            "figure nor a positive price still stops as unverifiable, even below the cap. An "
            "estimate can be stale or wrong, so it is a weaker cap. Unset keys "
            "take the backend's defaults; each dry run echoes its verb's values."
        ),
    ),
    "timeout_seconds": ParamContract(
        name="timeout_seconds",
        summary=(
            f"Seconds, clamped to {MIN_TIMEOUT_SECONDS}-{MAX_TIMEOUT_SECONDS}; omit for the "
            f"default ({BUILTIN_TIMEOUT_SECONDS} unless the operator changed it). Unkeyed: "
            "the run's deadline. Keyed: the wait only (+30 s grace); the job keeps its own. "
            f"{PARAMS_RESOURCE_URI}."
        ),
        full=(
            "Omitted, the server default AMICUS_TIMEOUT_SECONDS applies: "
            f"{BUILTIN_TIMEOUT_SECONDS} s unless the operator set it. meta.timeout_seconds on "
            "a dry run, and on the paid call's own result, reports the deadline in effect, so "
            "a dry run shows it before any spend. An unkeyed sync call "
            "past its deadline is terminated and its partial work lost; prefer the _async "
            "twin for work that can exceed it. For a keyed sync call (idempotency_key), "
            "the caller waits up to timeout_seconds plus a 30 s grace period. The job continues up "
            "to AMICUS_JOB_MAX_SECONDS, and amicus's own timeout envelope says how to fetch it. "
            "The host's tool-call limit covers the whole call, including grace. Codex 0.177.4 "
            "was observed cutting calls off at its default 300 s (tool_timeout_sec) and "
            "returning its own error. The unkeyed job was cancelled and the keyed job kept "
            "running. After a host cutoff, find the keyed job with amicus_job_list and fetch "
            "it with amicus_job_result, or repeat the exact keyed sync call while the key "
            "and job are retained."
        ),
    ),
    "path": ParamContract(
        name="path",
        summary=(
            "Absolute path of a NEW file on the server's filesystem to write the diff to, in "
            "an existing directory outside the job store; never overwritten. Contract: "
            f"{PARAMS_RESOURCE_URI}."
        ),
        full=(
            "amicus_job_export_diff creates this one file, mode 0o600, holding the stored "
            "diff's UTF-8 bytes exactly, and refuses it before writing anything as "
            "invalid_arguments on `path`, with error.details.reason a fixed token: "
            "not_absolute; not_a_file_name (an empty, `.` or `..` final component, a "
            "trailing slash, or a name too long for the filesystem); exists (anything, a "
            "directory or a symlink included, is already there); "
            "parent_missing (no directory is created); inside_job_store (the resolved "
            "directory is the job store or under it, a symlinked parent included); "
            "not_writable (also a directory swapped for a symlink after resolution). The path "
            "is not bound to the client's file roots, so a scratch "
            "directory outside the workspace is accepted. A file the call could not finish "
            "fails as export_failed and is emptied, never deleted; the message says whether "
            "it created no file, emptied its file or could not empty it. For a stopped run "
            "(timeout, budget_exceeded) that left a partial.diff, a successful export writes "
            "it and still returns that run's error, with meta.diff_export attached: check "
            "meta.diff_export before following the error's repair, since the file was "
            "written. A refused or failed export returns its own error instead, and a "
            "stopped run with no partial.diff returns its error with nothing written. "
            "A meta.diff_export "
            'source "partial" is always an incomplete change, whatever meta.truncated and '
            "meta.redacted_paths say, and a non-empty meta.omitted_paths names changes the "
            "file does not carry (binary files, files withheld for an overlong line). "
            "A call cancelled while writing may still leave a file "
            "and leaves the job undelivered: delete that file and export again to a new path. "
            "Once the call "
            "returns the file is the caller's to delete: it is outside the job retention "
            "(AMICUS_JOB_TTL, the per-workspace cap, amicus_job_consume_result)."
        ),
    ),
    "detail": ParamContract(
        name="detail",
        summary=(
            "summary (default) omits raw_response.text, except on an unstructured review, "
            "where that text is the whole answer; full includes it. Delivery only: "
            f"{PARAMS_RESOURCE_URI}."
        ),
        full=(
            "The shape is the same either way. detail selects what the call delivers, not "
            "what is kept: the job record keeps the whole answer whichever you ask for, until "
            "it expires, the per-workspace cap evicts it once returned, or "
            "amicus_job_consume_result removes it. An expired record is removed on a later "
            "job call, not by a daemon, so it can stay on disk past AMICUS_JOB_TTL."
        ),
    ),
    "query": ParamContract(
        name="query",
        summary=(
            "Filter, sort and limit the listing; omit for the plain listing. Semantics: "
            f"{PARAMS_RESOURCE_URI}."
        ),
        full=(
            "A closed object; every member is optional. slug_prefix keeps rows whose slug "
            "starts with it, and slug_contains rows whose slug contains it anywhere, both "
            "case-sensitively and non-empty; omit query for the unfiltered listing. "
            "max_input_price and max_output_price are inclusive bounds in USD per million "
            "tokens, compared with the highest rate across a row's base rate and every tier "
            "(price_basis: max_across_tiers). min_context_tokens is an inclusive bound on "
            "the published context_tokens, which on pi without catalog enrichment is the "
            "table's rounded figure. sort_by is slug (default), input_price or output_price; "
            "a price sort orders by that rate then slug, with unknown prices last. limit "
            "(1-1024, default 50) cuts after sorting. Model policy runs first; each "
            "remaining row is tested by prefix, then substring, then context, then input "
            "price, then output price, and counted once in `selection`, at the first test "
            "that excludes it. An unknown value (null pricing, null context_tokens) never "
            "passes a bound and is counted as excluded_unknown_pricing or "
            "excluded_unknown_context, never as free or as large. The arguments mean the "
            "same on every backend: where no row carries a price, a price bound excludes "
            "every row as unknown. With a query, `truncated` is true only when the catalog "
            "scan itself was cut, and rows dropped by limit are counted as omitted_by_limit. "
            "A short or empty result is not evidence that a model is unavailable. Nothing "
            "ranks a model by quality."
        ),
    ),
    "cursor": ParamContract(
        name="cursor",
        summary=(
            "Opaque page cursor: a previous result's next_cursor, with the same filters. "
            f"Omit to start from the newest job. Lifetime, consistency: {PARAMS_RESOURCE_URI}."
        ),
        full=(
            "A keyset anchor: the sort position of the last job the previous page returned. "
            "amicus_job_list lists newest first, and a page is the jobs that sort after the "
            "anchor under the filters this call passes, so pass it with the same "
            "workspace_root and filters; changed filters page a different listing from the "
            "same position. A cursor never expires by itself and there is no cursor_expired "
            "error: an anchor whose own job has since expired or been consumed or evicted "
            "still resolves. To restart, omit cursor. A walk is best-effort, not a snapshot: "
            "each page reads the listing as it is then, so a job that expires "
            "(AMICUS_JOB_TTL), is consumed, or is evicted by the per-workspace cap "
            "(AMICUS_JOB_MAX_COUNT) between pages is not on a later page, and a job started "
            "during the walk sorts before the anchor and is seen only by restarting. No job "
            "is returned twice. The cursor is not signed: only its form is checked, and a "
            "well-formed one amicus did not issue is used as an anchor, which can select only "
            "a page of the listing this call could read without it."
        ),
    ),
}


def params_resource_body() -> dict[str, Any]:
    return {
        "description": (
            "Full semantics for parameters whose tools/list description is a compressed "
            "summary. Each entry's `summary` ships inline; `full` is the authoritative "
            "contract."
        ),
        "params": {
            n: {"summary": c.summary, "full": c.full} for n, c in PARAMETER_CONTRACTS.items()
        },
    }


# --- Annotated aliases (the single home of every parameter description) ---------------

BackendParam = Annotated[
    BackendId,
    Field(description=("Harness to run: codex | claude | pi. Required.")),
]
OptionalBackendParam = Annotated[
    BackendId | None,
    Field(description=("Restrict to one harness: codex | claude | pi. Omit for all.")),
]
DelegateBackendParam = Annotated[
    DelegateBackendId,
    Field(description=("Harness to run: codex | pi (claude has no delegate). Required.")),
]


def _single_value_as_enum(schema: dict[str, Any]) -> None:
    """A one-member `Literal` renders as JSON Schema `const` by default; every allowed_values
    reader here (the validation-error repair, this test suite) reads `enum`, so a single
    accepted backend must publish the same shape a wider one does."""
    value = schema.pop("const", None)
    if value is not None:
        schema["enum"] = [value]


AdversarialBackendParam = Annotated[
    AdversarialBackendId,
    Field(
        description=("Harness to run: claude, the only one with adversarial_review. Required."),
        json_schema_extra=_single_value_as_enum,
    ),
]
QuestionParam = Annotated[
    str,
    Field(description="The question or ad-hoc diff to consult on. Must not be blank."),
]
TaskParam = Annotated[
    str,
    Field(
        description=(
            "The coding task to implement in a throwaway worktree; the diff is returned, "
            "never applied. Must not be blank."
        )
    ),
]
TargetParam = Annotated[
    str, Field(description="The plan, claim, or decision the adversarial critic attacks.")
]
EvidenceParam = Annotated[
    str | None, Field(description="Supporting evidence for the target. Omit for none.")
]
WorkspaceRootParam = Annotated[
    str | None, Field(description=PARAMETER_CONTRACTS["workspace_root"].summary)
]
ExtraContextParam = Annotated[
    str | None, Field(description=PARAMETER_CONTRACTS["extra_context"].summary)
]
ContextPathsParam = Annotated[
    list[Annotated[str, Field(min_length=1, max_length=CONTEXT_PATH_MAX_LENGTH)]] | None,
    Field(
        description=PARAMETER_CONTRACTS["context_paths"].summary,
        min_length=1,
        max_length=MAX_CONTEXT_PATHS,
    ),
]
InstructionsAppendParam = Annotated[
    str | None, Field(description=PARAMETER_CONTRACTS["instructions_append"].summary)
]
ModelParam = Annotated[
    str | None,
    Field(
        description=(
            "Model slug (amicus_models); omit for the harness default. pi: exact provider/id, "
            "required unless AMICUS_PI_MODEL is set. Control characters rejected."
        ),
        pattern=CONTROL_CHAR_FREE_PATTERN,
        max_length=256,
    ),
]
# The adversarial tools accept claude alone, so the shared text's pi rule cannot apply.
AdversarialModelParam = Annotated[
    str | None,
    Field(
        description=(
            "Model slug (amicus_models); omit for claude's default. Control characters rejected."
        ),
        pattern=CONTROL_CHAR_FREE_PATTERN,
        max_length=256,
    ),
]
ReasoningEffortParam = Annotated[
    str | None,
    Field(
        description=PARAMETER_CONTRACTS["reasoning_effort"].summary,
        pattern=CONTROL_CHAR_FREE_PATTERN,
        max_length=REASONING_EFFORT_MAX_LENGTH,
    ),
]
TimeoutSecondsParam = Annotated[
    int | None, Field(description=PARAMETER_CONTRACTS["timeout_seconds"].summary)
]
DetailParam = Annotated[Detail, Field(description=PARAMETER_CONTRACTS["detail"].summary)]
# A delegate has no unstructured-review case, so the shared summary's exception described
# something this tool cannot return.
DelegateDetailParam = Annotated[
    Detail,
    Field(
        description=(
            "summary (default) omits raw_response.text; full includes it. Delivery only: "
            f"{PARAMS_RESOURCE_URI}."
        )
    ),
]
CapabilitiesDetailParam = Annotated[
    CapabilitiesDetail,
    Field(
        description=(
            "Field density of each tool_details row, never the row count: summary (default) "
            "is name, cost, stability, backends; full adds use_when, required_params, "
            "key_optional_params, returns, error_codes."
        )
    ),
]
IncludeToolDetailsParam = Annotated[
    bool,
    Field(
        description=(
            "false returns everything except tool_details (empty), for a fingerprint or "
            "surface_digest re-check; true (default) returns every tool's row at `detail`."
        )
    ),
]
IncludeInstructionsParam = Annotated[
    bool,
    Field(
        description=(
            "true adds `instructions`, the server instructions text in full, for a client "
            "whose host showed it cut; false (default) omits it."
        )
    ),
]
BackendsDetailParam = Annotated[
    Detail,
    Field(
        description=(
            "summary (default) omits each backend's egress, carriers, readonly_honesty and "
            "implicit_context (named in omitted_fields); full includes them. Read full once "
            "before the first paid call; summary is enough for a readiness re-check."
        )
    ),
]
IdempotencyKeyParam = Annotated[
    str | None,
    Field(
        description=PARAMETER_CONTRACTS["idempotency_key"].summary,
        min_length=1,
        max_length=200,
    ),
]
BackendOptionsParam = Annotated[
    BackendOptions | None, Field(description=PARAMETER_CONTRACTS["backend_options"].summary)
]
ScopeParam = Annotated[
    ReviewScope,
    Field(
        description=(
            "working_tree (tracked changes vs HEAD), branch (vs `base`, required), "
            "or commit (the `commit` ref, required; a merge is diffed against its first parent)."
        )
    ),
]
OptionalScopeParam = Annotated[
    ReviewScope | None,
    Field(
        description=(
            "Optionally attach a git diff to the critique: working_tree | branch (requires "
            "`base`) | commit (requires `commit`)."
        )
    ),
]
BaseParam = Annotated[
    str | None,
    Field(
        description=("Base ref, required for scope=branch. Control characters rejected."),
        pattern=CONTROL_CHAR_FREE_PATTERN,
        max_length=256,
    ),
]
CommitParam = Annotated[
    str | None,
    Field(
        description="Commit ref, required for scope=commit. Control characters rejected.",
        pattern=CONTROL_CHAR_FREE_PATTERN,
        max_length=256,
    ),
]
PathsParam = Annotated[
    list[str] | None,
    Field(description="Restrict the diff to these repo-relative paths. Omit for all."),
]
UntrackedParam = Annotated[
    Untracked,
    Field(
        description=(
            "working_tree only: explicit_only (default; untracked files named in paths), "
            "include (every non-ignored untracked file, repository-wide even from a nested "
            "workspace_root — opt-in egress), exclude."
        )
    ),
]
FocusParam = Annotated[
    str | None,
    Field(
        description=(
            "A short label narrowing the review to one concern (e.g. 'locking'), at most "
            f"{FOCUS_MAX_LENGTH} characters; put supporting detail in extra_context. UNTRUSTED "
            "caller text; a focused pass is never a full review."
        ),
        max_length=FOCUS_MAX_LENGTH,
    ),
]
JobIdParam = Annotated[
    str,
    Field(
        description="Job id from an _async call or meta.job_id. Control characters rejected.",
        pattern=CONTROL_CHAR_FREE_PATTERN,
        max_length=64,
    ),
]
DiffPathParam = Annotated[
    str,
    Field(
        description=PARAMETER_CONTRACTS["path"].summary,
        pattern=CONTROL_CHAR_FREE_PATTERN,
        max_length=4096,
    ),
]
WaitSecondsParam = Annotated[
    int,
    Field(
        description=(
            f"Hold the call up to this many seconds (0-{MAX_STATUS_WAIT_SECONDS}) while the job "
            "runs, returning as soon as it is terminal; 0 returns at once. Over "
            f"{SAFE_STATUS_WAIT_SECONDS} only if your host's tool timeout allows. Wait here, never "
            "on amicus's job store."
        ),
        ge=0,
        le=MAX_STATUS_WAIT_SECONDS,
    ),
]
TaskIdParam = Annotated[
    str | None,
    Field(
        description="Filter to the job behind this tasks-extension task id.",
        pattern=CONTROL_CHAR_FREE_PATTERN,
        max_length=128,
    ),
]
JobLimitParam = Annotated[
    int | None,
    Field(
        description="Return at most this many newest jobs (1-1000); omit for all.",
        ge=1,
        le=1000,
    ),
]
JobCursorParam = Annotated[
    str | None,
    Field(
        description=PARAMETER_CONTRACTS["cursor"].summary,
        max_length=80,
        pattern=CONTROL_CHAR_FREE_PATTERN,
    ),
]
JobStatusFilterParam = Annotated[
    JobState | None, Field(description="Only jobs in this state; omit for all.")
]
IncludeSchemasParam = Annotated[
    list[Literal["error-envelope", "result-meta", "capabilities-result", "parameter-contracts"]]
    | None,
    Field(
        description=(
            "Embed these documents in `schemas`: error-envelope, result-meta, "
            "capabilities-result, parameter-contracts. A resource-blind fallback."
        )
    ),
]


# The `amicus_models` query (#560, ADR 0053). Its semantics are the `query` contract at
# amicus://params, and `amicus.tools.model_query.select` applies it. A comment, not a
# docstring: a docstring would ride the published inputSchema.
class ModelQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    slug_prefix: str | None = Field(
        default=None, min_length=1, max_length=256, pattern=CONTROL_CHAR_FREE_PATTERN
    )
    slug_contains: str | None = Field(
        default=None, min_length=1, max_length=256, pattern=CONTROL_CHAR_FREE_PATTERN
    )
    max_input_price: float | None = Field(default=None, ge=0)
    max_output_price: float | None = Field(default=None, ge=0)
    min_context_tokens: int | None = Field(default=None, ge=1)
    sort_by: Literal["slug", "input_price", "output_price"] = "slug"
    limit: int = Field(default=50, ge=1, le=1024)


ModelQueryParam = Annotated[
    ModelQuery | None, Field(description=PARAMETER_CONTRACTS["query"].summary)
]
