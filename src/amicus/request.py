"""RunSpec: the one serializable description of a paid run, split into a PUBLIC half
(spec.json in the job record) and an INPUT half that only ever travels over the worker's
stdin, so amicus itself never persists a prompt input. The backend's answer, which can quote
one, is kept whole on the record as result.json (ADR 0035). The keyed-dedup identity (ADR
0008) is the public half minus per-connection fields plus a digest of the input half."""

from __future__ import annotations

import dataclasses
import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

from amicus.jobs import idempotency
from amicus.schemas import instructions
from amicus.schemas.envelope import Meta

INPUT_FIELDS: tuple[str, ...] = (
    "question",
    "task",
    "extra_context",
    "instructions_append",
    "focus",
    "target",
    "evidence",
)
# Public fields that describe HOW a call was resolved, not WHAT it asks for: the index is
# already keyed by tool and workspace, and the rest is per-connection (a reconnect must
# replay, not conflict). `background`, `job_max_seconds` and `keyed` are excluded too: the
# tool name already tells a sync call from its _async twin, the job deadline is server
# config, a key is how the call was made rather than what it asks for, and keeping all three
# out leaves every existing record's arg_hash as it was before they existed.
# Public fields a later release added that are left out of `public()` while None, so a
# spec that does not use one serializes, and hashes, exactly as it did before the field.
_OMIT_WHEN_NONE: frozenset[str] = frozenset({"context_paths"})

IDENTITY_EXCLUDE: frozenset[str] = frozenset(
    {
        "cwd",
        "workspace_source",
        "roots_source",
        "host_name",
        "kind",
        "tool",
        "background",
        "job_max_seconds",
        "keyed",
        "deadline_epoch",
        "require_model_flag",
    }
)


@dataclass(frozen=True)
class RunSpec:
    backend: str
    kind: str
    tool: str
    cwd: str
    workspace_source: str | None
    roots_source: str
    host_name: str
    timeout_seconds: int
    model: str | None = None
    reasoning_effort: str | None = None
    options: dict[str, Any] = field(default_factory=dict)
    scope: str | None = None
    base: str | None = None
    commit: str | None = None
    paths: list[str] | None = None
    untracked: str = "explicit_only"
    # The tracked files an adversarial review packs into its prompt (#735, ADR 0058). A
    # consult carries its own list in `paths`, which a review's diff filter also uses, so a
    # packed consult's record keeps its keyed identity; an adversarial review needs `paths`
    # for its diff filter, so its pack rides here. A selector, not a prompt input: the file
    # bytes are read in the worker. Omitted from `public()` while None, so a record without a
    # pack keeps the `arg_hash` it had before this field existed.
    context_paths: list[str] | None = None
    git_timeout: int = 60
    max_input_bytes: int = 200_000
    max_diff_bytes: int = 200_000
    max_output_bytes: int = 10 * 1024 * 1024
    # True when the run is a background job (an _async tool or a keyed sync call), whose
    # subprocess deadline is AMICUS_JOB_MAX_SECONDS rather than the caller's wait. Not a
    # prompt input; a record written before it existed loads as False (`from_parts`).
    background: bool = False
    # The server's job deadline (AMICUS_JOB_MAX_SECONDS) when the run was prepared: a sync
    # timeout names the _async twin only when this exceeds the deadline that passed (ADR
    # 0039). Not a prompt input; a record written before it existed loads as None.
    job_max_seconds: int | None = None
    # True when the call passed an idempotency_key: the same call then replays this run's
    # stored outcome, so a failure that says "retry the same call" must say to change the key
    # (ADR 0039). Not a prompt input; a record written before it existed loads as False.
    keyed: bool = False
    # A background run's wall-clock job deadline as of when the call was prepared, which is
    # no later than the job store's own: a delegate stops its backend a reserve short of it,
    # so the worker can still capture the worktree's partial diff (#508). Not a prompt input,
    # nor part of a keyed identity; a record written before it existed loads as None.
    deadline_epoch: float | None = None
    # True when AMICUS_DENY_MODELS has rules for this backend: the checked model selector
    # must reach the CLI, never be dropped by a help gate (#547). Not a prompt input, nor
    # part of a keyed identity; a record written before it existed loads as False.
    require_model_flag: bool = False
    # --- inputs: never persisted, never on argv ---
    question: str | None = None
    task: str | None = None
    extra_context: str | None = None
    instructions_append: str | None = None
    focus: str | None = None
    target: str | None = None
    evidence: str | None = None

    def public(self) -> dict[str, Any]:
        return {
            f.name: getattr(self, f.name)
            for f in dataclasses.fields(self)
            if f.name not in INPUT_FIELDS
            and not (f.name in _OMIT_WHEN_NONE and getattr(self, f.name) is None)
        }

    def inputs(self) -> dict[str, Any]:
        return {name: getattr(self, name) for name in INPUT_FIELDS}

    def inputs_json(self) -> str:
        return json.dumps(self.inputs())

    def identity(self) -> dict[str, Any]:
        """The effective run inputs a keyed start is deduplicated on. Prompt text never
        enters it; only a sha256 of the canonical inputs JSON does."""
        ident = {k: v for k, v in self.public().items() if k not in IDENTITY_EXCLUDE}
        digest = hashlib.sha256(idempotency.canonical_json(self.inputs()).encode("utf-8"))
        ident["inputs_digest"] = digest.hexdigest()
        return ident

    def arg_hash(self) -> str:
        return idempotency.arg_hash(self.identity())

    @classmethod
    def from_parts(cls, public: dict[str, Any], inputs: dict[str, Any]) -> RunSpec:
        """Rebuild from a persisted public half plus the streamed inputs; keys a later
        release added default, so an older record still parses."""
        known = {f.name for f in dataclasses.fields(cls)}
        merged = {k: v for k, v in public.items() if k in known and k not in INPUT_FIELDS}
        merged.update({k: inputs.get(k) for k in INPUT_FIELDS})
        return cls(**merged)


def meta_for(spec: RunSpec) -> Meta:
    """The envelope Meta a run starts from; the loop stamps elapsed/exit/usage later."""
    from amicus.orchestration.workspace import workspace_warning_for  # noqa: PLC0415

    fp = None
    if spec.instructions_append is not None:
        text = instructions.normalize(spec.instructions_append)
        if text is not None:
            fp = instructions.fingerprint(text)
    return Meta(
        backend=spec.backend,
        cwd=spec.cwd,
        workspace_source=spec.workspace_source,  # ty: ignore[invalid-argument-type]
        workspace_warning=workspace_warning_for(spec.workspace_source, spec.cwd),
        roots_source=spec.roots_source,  # ty: ignore[invalid-argument-type]
        model=spec.model,
        reasoning_effort=spec.reasoning_effort,
        timeout_seconds=spec.timeout_seconds,
        instructions_append=fp,
        backend_details=dict(spec.options) or None,
    )
