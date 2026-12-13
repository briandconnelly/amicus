"""The §6 error envelope, result metadata, and the success-envelope base (ADR 0005)."""

from __future__ import annotations

import copy
from typing import Annotated, Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

from amicus import __version__
from amicus.schemas import publish
from amicus.schemas.codes import (  # noqa: TC001 - pydantic needs these at runtime
    ErrorCode,
    RepairStep,
)
from amicus.schemas.fingerprint import FINGERPRINT, JSON_SCHEMA_DIALECT

WorkspaceSource = Literal["param", "roots", "cwd"]
RootsSource = Literal["client", "not_negotiated", "probe_failed"]
# A backend id on the wire is an open lowercase identifier (the same shape the SDK's
# BackendContract enforces), so a third-party plugin's id fits; the `backend` PARAMETER is
# the v1 enum. Every result field named backend/id uses this alias.
BackendRef = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]*$", max_length=64)]


def server_version_field() -> Any:
    """Release identity beside the contract identity (`fingerprint`). A default_factory
    keeps the literal out of the published schemas, so a release moves no snapshot."""
    return Field(
        default_factory=lambda: __version__,
        description=(
            "amicus package version attributed to this result. A replayed job result "
            "preserves the version of the run that produced it. Omitted when a stored "
            "payload predates this field — never backfilled, never sent as null."
        ),
    )


class Usage(BaseModel):
    """Token and cost accounting for the whole run, as far as the backend reported it; a null
    field is a figure the backend did not report or that amicus could not total (ADR 0056)."""

    model_config = ConfigDict(extra="forbid")
    input_tokens: int | None = Field(
        default=None,
        description=(
            "Every prompt token the run sent, cache reads and cache writes included, on every "
            "backend; cached_input_tokens and cache_creation_input_tokens are parts of it."
        ),
    )
    output_tokens: int | None = None
    total_tokens: int | None = Field(
        default=None,
        description=(
            "The backend's own total when it reports one, which can differ from "
            "input_tokens + output_tokens; otherwise their sum, or null."
        ),
    )
    cost_usd: float | None = Field(
        default=None,
        description=(
            "The run's cost in USD; cost_source says whether the provider billed it or the "
            "harness estimated it from its price table. Null when unknown."
        ),
    )
    cached_input_tokens: int | None = Field(
        default=None, description="The part of input_tokens read from the provider's cache."
    )
    cache_creation_input_tokens: int | None = Field(
        default=None, description="The part of input_tokens written into the provider's cache."
    )
    cost_source: Literal["provider", "estimate"] | None = Field(
        default=None,
        description=(
            "provider: every part of cost_usd was reported by the provider. estimate: some or "
            "all of it was priced by the harness from its own table (claude always; pi when "
            "the provider reports no cost), so it is not a billed figure. Null when cost_usd is."
        ),
    )
    model_calls: int | None = Field(
        default=None,
        description=(
            "pi only: assistant messages the agent loop produced, each one model call "
            "(provider retries pi hides are not counted; compactions are counted apart)."
        ),
    )
    compactions: int | None = Field(
        default=None,
        description="pi only: context compactions, whose summary calls model_calls omits.",
    )
    tool_calls: int | None = Field(
        default=None,
        description="pi only: tool calls the assistant messages requested, run or not.",
    )
    peak_input_tokens: int | None = Field(
        default=None,
        description=(
            "pi only: the largest prompt one assistant message sent, cache included; "
            "input_tokens / model_calls is the mean."
        ),
    )


class ContextSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")
    files_changed: int = 0
    lines_added: int = 0
    lines_removed: int = 0


class Workspace(BaseModel):
    """Compact workspace context for job-lifecycle success responses."""

    model_config = ConfigDict(extra="forbid")
    cwd: str
    workspace_source: WorkspaceSource | None = None
    workspace_warning: str | None = None


class InstructionsFingerprint(BaseModel):
    """What a result discloses about `instructions_append`: a digest and a byte count,
    never the text (the parameter contract promises only a fingerprint is echoed)."""

    model_config = ConfigDict(extra="forbid")
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    bytes: int = Field(ge=1)


DiscardOutcome = Literal["removed", "missing", "state_changed", "delete_failed"]

_DISCARD_OUTCOME_DESC = (
    "What deleting the record did. removed: this call deleted it. missing: the store had "
    "already dropped it (consumed, expired or evicted); files a failed cleanup left may "
    "remain. After either, a repeat call returns job_not_found. state_changed: the record "
    "was not, or not verifiably, still as this call returned it (a failed job's result can "
    "still appear), so nothing was deleted; a failed record the store cannot prove final "
    "stays until it expires or is evicted. delete_failed: deletion failed or could not be "
    "verified, so the record may remain."
)
_CONSUME_DESC = (
    "Set only by amicus_job_consume_result, on the envelope it returns: what deleting "
    "the job record did. Never stored with the result."
)


class ConsumeFollowUpArguments(BaseModel):
    """The amicus_job_status call a consume follow-up names, closed to that call's shape so
    the published schema admits only a callable one. `workspace_root` is omitted, never
    null, when the caller did not supply one."""

    model_config = ConfigDict(extra="forbid")
    job_id: str
    workspace_root: str | None = None


class ConsumeFollowUp(BaseModel):
    """The one follow-up a consume hands back: inspect the record it may have left. The
    same shape as `Repair`, narrowed to that one action as `JobFollowUp` is, and its
    `arguments` narrowed to the call that action names (#44)."""

    model_config = ConfigDict(extra="forbid")
    next_step: Literal["inspect_and_retry"]
    tool: Literal["amicus_job_status"]
    arguments: ConsumeFollowUpArguments
    alternative: str | None = None


class ConsumeDisposition(BaseModel):
    """What amicus_job_consume_result did to the record after returning it (#44, #126)."""

    model_config = ConfigDict(extra="forbid")
    discard_outcome: DiscardOutcome = Field(description=_DISCARD_OUTCOME_DESC)
    follow_up: ConsumeFollowUp | None = None


_DIFF_EXPORT_DESC = (
    "Set only by amicus_job_export_diff, on the envelope it returns: the file it wrote the "
    "diff to, whose `diff` (or `partial.diff`) the envelope then carries as null. Never "
    "stored with the result."
)


class DiffExportInfo(BaseModel):
    """The file amicus_job_export_diff wrote (#556, ADR 0054): its path, its length in
    bytes and the hex SHA-256 of those bytes, and whether they came from a delegate's
    `diff` or from a stopped run's `partial.diff`."""

    model_config = ConfigDict(extra="forbid")
    path: str
    bytes: int
    sha256: str
    source: Literal["diff", "partial"]


class ToolDeprecation(BaseModel):
    """The deprecation marker ([9.deprecation-marker]): present only on a tool or a backend
    inside its deprecation window, beside a tool's stability tier, which it never replaces.
    The name predates backend deprecations and is kept because it is a published $defs
    title."""

    model_config = ConfigDict(extra="forbid")
    since: str
    removal_at_or_after: str
    replaced_by: str | None
    migration: str


_META_DEPRECATION_DESC = (
    "Set when meta.backend is a deprecated backend: the marker its amicus_backends entry "
    "carries (since, removal_at_or_after, replaced_by, migration). Delivery-only: it states "
    "the delivering server's view, never stored with the result."
)
publish.KEPT_DESCRIPTIONS.add(_META_DEPRECATION_DESC)


class Meta(BaseModel):
    """Execution metadata on every envelope. Construction: every field has a default, so
    `Meta()` is valid. Wire: `META_ALWAYS_PRESENT` (the fields whose default is never None,
    minus `server_version`) is the success schema's `required` and is always delivered;
    every other key is delivered only when non-null (`slim_meta`, #47). `server_version`
    is not required because a stored payload can predate it. `cwd` is None when no
    workspace was resolved (argument errors, unimplemented tools). Backend-specific facts
    ride `backend_details`."""

    model_config = ConfigDict(extra="forbid")
    backend: BackendRef | None = None
    cwd: str | None = None
    workspace_source: WorkspaceSource | None = None
    workspace_warning: str | None = None
    roots_source: RootsSource | None = None
    model: str | None = None
    reasoning_effort: str | None = None
    timeout_seconds: int | None = None
    elapsed_ms: int = Field(
        default=0,
        description=(
            "Milliseconds the backend command runtime measured for this envelope's run, an "
            "attempted spawn included; 0 when no run was measured (a discovery or job tool, "
            "an early refusal). Not the MCP call's wall time: amicus_job_status reports a "
            "job's age in its own top-level elapsed_ms."
        ),
    )
    command_exit_code: int | None = None
    session_id: str | None = None
    truncated: bool = False
    truncation_hint: str | None = None
    compat_warnings: list[str] = Field(default_factory=list)
    security_warnings: list[str] = Field(default_factory=list)
    redacted_paths: list[str] = Field(default_factory=list)
    # A delegate's changed paths the returned patch does not carry: binary changes git cannot
    # print as text (#683) and files withheld whole for a line over the record ceiling (#686);
    # a non-empty list also sets `truncated`. A rename reads `old -> new`; a backslash in a path
    # is doubled and a byte that is not UTF-8 is written `\xNN`, so the text is reversible.
    # Stored with the result, so it moved RESULT_FORMAT to 12; null on every other envelope.
    omitted_paths: list[str] | None = None
    usage: Usage | None = None
    context_summary: ContextSummary | None = None
    instructions_append: InstructionsFingerprint | None = None
    job_id: str | None = None
    job_kind: str | None = None
    task_id: str | None = None
    idempotency_replayed: Literal[True] | None = None
    backend_details: dict[str, Any] | None = None
    # Delivery-only, like `consume`: excluded from every dump, so a stored result.json keeps
    # its shape and RESULT_FORMAT does not move. jobs.delivery.attach_backend_deprecation sets
    # it on the delivered dict from meta.backend, so the marker reflects the server
    # delivering the result, not the one that stored it (#423).
    deprecation: ToolDeprecation | None = Field(
        default=None, exclude=True, description=_META_DEPRECATION_DESC
    )
    # Delivery-only: excluded from every dump, so a stored result.json keeps its shape and
    # RESULT_FORMAT does not move; jobs.delivery.attach_consume_disposition sets it on the
    # delivered dict instead (#44).
    consume: ConsumeDisposition | None = Field(
        default=None, exclude=True, description=_CONSUME_DESC
    )
    # Delivery-only, like `consume`: excluded from every dump, so a stored result.json keeps
    # its shape and RESULT_FORMAT does not move; jobs.delivery.attach_diff_export sets it on
    # the delivered dict instead (#556).
    diff_export: DiffExportInfo | None = Field(
        default=None, exclude=True, description=_DIFF_EXPORT_DESC
    )
    request_id: str = Field(default_factory=lambda: uuid4().hex)
    fingerprint: str = FINGERPRINT
    server_version: str | None = server_version_field()


class SuccessBase(BaseModel):
    """Every success envelope: `ok: true`, a `tool` discriminator, and `meta`."""

    model_config = ConfigDict(extra="forbid")
    ok: Literal[True] = True
    meta: Meta


def dump_success(result: SuccessBase) -> dict[str, Any]:
    """Success envelopes retain null optionals (unlike serialize_error's exclude_none);
    the asymmetry is part of the persisted result format (RESULT_FORMAT). This is the
    STORED shape; `slim_meta` is the wire shape."""
    return result.model_dump(mode="json")


def _always_present_meta() -> tuple[str, ...]:
    """The meta keys every wire envelope carries: fields whose default is never None,
    minus `server_version`, which a stored payload can predate and which is then omitted
    rather than backfilled. Derived, so a defaulted field cannot be added without being
    declared. `consume` is excluded from every dump and never listed."""
    return tuple(
        name
        for name, field in Meta.model_fields.items()
        if name != "server_version"
        and not field.exclude
        and (field.default is not None or field.default_factory is not None)
    )


META_ALWAYS_PRESENT: tuple[str, ...] = _always_present_meta()


def slim_meta(envelope: dict[str, Any]) -> dict[str, Any]:
    """Drop meta's null-valued keys from a success envelope on its way to the wire (#47).
    Every tool's success passes through this, paid or free, at the guard; a delivered
    stored result passes through it again at the delivery chokepoint. The persisted
    envelope keeps them (`dump_success`). Keyed on `is None`, never falsiness: 0, False
    and [] are populated values. Only `meta` is touched; a null outside it is that tool's
    own contract. Mutates."""
    if envelope.get("ok") is not True:
        return envelope
    meta = envelope.get("meta")
    if isinstance(meta, dict):
        envelope["meta"] = {k: v for k, v in meta.items() if v is not None}
    return envelope


class InvalidArgument(BaseModel):
    """One field-level argument failure. The rejected VALUE is never echoed."""

    model_config = ConfigDict(extra="forbid")
    field: str
    reason: str
    allowed_values: list[str] | None = None
    field_withheld: bool = False


class Repair(BaseModel):
    """Machine-actionable recovery: a symbolic `next_step`, the single callable
    `tool`/`arguments`, and an optional prose `alternative` ([6.repair-object])."""

    model_config = ConfigDict(extra="forbid")
    next_step: RepairStep
    tool: str | None = None
    arguments: dict[str, Any] | None = None
    alternative: str | None = None


class ErrorDetail(BaseModel):
    """§6 details. `value` is omitted by policy (disclosed on amicus://error-envelope).
    Exactly one of `field`/`fields`, or neither."""

    model_config = ConfigDict(extra="forbid")
    field: str | None = None
    fields: (
        Annotated[list[str], Field(min_length=1, json_schema_extra={"uniqueItems": True})] | None
    ) = None
    reason: str | None = None
    allowed_values: list[str] | None = None
    field_withheld: bool = False

    @model_validator(mode="after")
    def _one_of_field_or_fields(self) -> ErrorDetail:
        if self.field is not None and self.fields is not None:
            raise ValueError("ErrorDetail: set at most one of field/fields, never both")
        if self.fields is not None and len(set(self.fields)) != len(self.fields):
            raise ValueError("ErrorDetail.fields must not contain duplicates")
        return self


class ErrorInfo(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: ErrorCode
    message: str
    backend: BackendRef | None = Field(...)
    temporary: bool = Field(...)
    retry_after_ms: int | None = Field(..., ge=0)
    repair: Repair | None = None
    details: ErrorDetail | None = None
    invalid_arguments: list[InvalidArgument] | None = None
    limit_bytes: int | None = None
    actual_bytes: int | None = None
    candidate_roots: list[str] | None = None
    resource_uri: str | None = None
    request_id: str | None = None

    @model_validator(mode="after")
    def _retry_after_only_when_temporary(self) -> ErrorInfo:
        if not self.temporary and self.retry_after_ms is not None:
            raise ValueError("retry_after_ms must be None when temporary is False")
        return self


# A git object id: SHA-1 (40) or SHA-256 (64) hex, lowercase as git prints it.
_GIT_OID_PATTERN = r"^(?:[0-9a-f]{40}|[0-9a-f]{64})$"

_SEED_DESC = (
    "How the live tree's uncommitted tracked changes reached the worktree: clean (there were "
    "none), seeded (replayed and committed as the baseline) or head_only_fallback (they could "
    "not be replayed, so the worktree started from source_commit alone and "
    "meta.security_warnings says why)."
)


class DelegateBaseline(BaseModel):
    """What a delegate's worktree started from, recorded before its backend launched (#616):
    the commit it was detached at, the tree id it was seeded to, and how it was seeded. A
    host that rebuilds the baseline compares its own `git write-tree` with `tree` before
    applying the diff. A match covers tracked content and modes only; `tree` identifies
    uncommitted state as well as committed, so it is workspace-sensitive metadata."""

    model_config = ConfigDict(extra="forbid")
    source_commit: str = Field(pattern=_GIT_OID_PATTERN)
    tree: str = Field(pattern=_GIT_OID_PATTERN)
    seed: Literal["clean", "seeded", "head_only_fallback"] = Field(description=_SEED_DESC)


class PartialWork(BaseModel):
    """What a delegate left in its worktree when its backend was stopped at a deadline
    (#508) or a spend cap amicus enforces (#454): captured, redacted and bounded exactly as
    a finished delegate's diff, and an unverified, incomplete proposal, never a finished
    one. `diff` and `diffstat` are omitted when the backend had changed nothing;
    meta.truncated reports a bounded diff, as it does on a success."""

    model_config = ConfigDict(extra="forbid")
    incomplete: Literal[True] = True
    baseline: DelegateBaseline
    # Defaulted: a serialized envelope drops a null, and an empty partial must read back.
    diff: str | None = None
    diffstat: str | None = None


class ErrorResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ok: Literal[False] = False
    error: ErrorInfo
    meta: Meta
    # Only on a delegate `timeout` (#508) or amicus-enforced `budget_exceeded` (#454) whose
    # worktree diff could be captured.
    partial: PartialWork | None = None


_OFFENDING_VALUE_POLICY = (
    "details.value is omitted for every caller-supplied input: a string parameter can "
    "receive a mispasted secret and best-effort redaction cannot catch a plain one, so "
    "the caller — who already holds what it sent — repairs from field, reason and "
    "allowed_values. Machine identifiers this server minted (job_id) are refused, never "
    "echoed, when they carry a control character."
)
_REPAIR_POLICY = (
    "repair.arguments, when present, is a complete call. A lookup or poll repair carries "
    "the failing call's backend when the lookup tool accepts it, a job_id this server "
    "minted, or the workspace_root of a call that already resolved it. An invalid_arguments "
    "repair whose every rejected argument is an unknown key carries the call as sent minus "
    "those keys, but only when every remaining value is null, a bool, a number, a member "
    "of the parameter's published enum, or an object built from those. Any other string "
    "could be a secret or a prompt input, so it suppresses the arguments. That call "
    "corrects the failures this envelope reports; a later check can still reject it with "
    "a repair of its own. A repair that names no tool is a symbolic next step, not a call. "
    "A correct_arguments repair names the tool that failed: correct that call and repeat it. "
    "invalid_workspace_root and workspace_outside_roots carry no repair at all: only the "
    "caller holds the directory they need, details names the field, and details.reason is "
    "a fixed token naming the cause, listed in the workspace_root contract at amicus://params."
)


def _harden_error_envelope_schema(schema: dict[str, Any]) -> dict[str, Any]:
    s = copy.deepcopy(schema)
    s["$schema"] = JSON_SCHEMA_DIALECT
    s["description"] = (
        "The full error envelope every ok:false tool result carries in structuredContent; "
        "resource-read failures carry error (with code/message renamed machine_code/"
        f"human_message) in JSON-RPC error.data. {_OFFENDING_VALUE_POLICY} {_REPAIR_POLICY}"
    )
    required = s.setdefault("required", [])
    if "ok" not in required:
        required.append("ok")
    info = s["$defs"]["ErrorInfo"]
    info["if"] = {"properties": {"temporary": {"const": False}}, "required": ["temporary"]}
    info["then"] = {"properties": {"retry_after_ms": {"const": None}}}
    return s


ERROR_ENVELOPE_SCHEMA = _harden_error_envelope_schema(
    TypeAdapter(ErrorResult).json_schema(ref_template="#/$defs/{model}")
)

RESULT_META_SCHEMA: dict[str, Any] = TypeAdapter(Meta).json_schema(ref_template="#/$defs/{model}")
RESULT_META_SCHEMA["$schema"] = JSON_SCHEMA_DIALECT
# The always-present core is the schema's own `required`: a reader may index those keys
# without a presence check, and every other key is present only when it carries a value.
RESULT_META_SCHEMA["required"] = list(META_ALWAYS_PRESENT)
RESULT_META_SCHEMA["description"] = (
    "The full result-metadata contract. Every success envelope's `meta` is advertised "
    "as an opaque pointer to this schema. On the wire every success envelope, paid or "
    "free, drops meta's null-valued keys; absence means exactly what null means (not "
    "applicable / not reported). The keys in `required` are always present. An empty list "
    "there means this envelope reports none, not that a check ran: a job handle, status or "
    "list and a dry run report on the call that produced them, never on the run they name, "
    "whose warnings arrive on its own result. Error envelopes strip absent optionals except "
    "retry_after_ms."
)

# The `ok` discriminator description survives noise stripping on every published schema.
publish.KEPT_DESCRIPTIONS.add("true = success result, false = error result")
