"""AgentBackend: the staged run lifecycle every backend adapter implements.

**FROZEN** at ``CONTRACT_API_VERSION = 1`` (see the package docstring for the
freeze discipline).

The protocol is one staged lifecycle — prepare → (caller runs the process) →
finalize / classify — rather than per-flag argument methods, because the real
invocations could not be represented as independent fragments: Claude's config
mode, access posture, system prompt, and budget flags are coupled; Kimi's
handshake file carries the prompt, the answer pointer, and the generated
read-only agent profile in one atomic staging step.

The library does not run the process itself in v1: the consumer's
orchestration owns spawn/timeout/cancel via :mod:`amicus.sdk.core.runtime` and
feeds the outcome back through ``finalize``/``classify_failure``. That keeps
each bridge's job-worker plumbing untouched while making every
backend-specific decision flow through the adapter.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal, Protocol, runtime_checkable

from amicus.sdk.conventions.envelope import REPAIR_STEPS

if TYPE_CHECKING:
    from collections.abc import Callable
    from contextlib import AbstractAsyncContextManager

    from amicus.sdk.core.runtime import CommandRun


@dataclass(frozen=True)
class RunRequest:
    """Everything a backend needs to stage one model-bearing run.

    ``kind`` is the canonical verb ("consult" | "review_changes" | "delegate").
    ``config_mode``/``access`` are backend-vocabulary strings (e.g. Claude's
    inherit/scoped/safe/bare and toolless/readonly); backends that lack the
    concept ignore them. ``extra_args`` are operator-supplied descriptors
    already vetted against the contract's ExtraArgsPolicy. ``sanitize_aliases``
    are the worktree path aliases used to scrub prose in results and errors.
    ``instructions_append`` is optional caller-supplied instruction text,
    carried verbatim: ``None`` means no caller-supplied text was given, and
    nothing more — a bridge's own instructions or guardrails are its own
    affair. How a bridge normalizes, bounds, frames, and transports the text
    is bridge policy; the library only carries it. It is NOT an
    ``extra_args`` descriptor: that channel is operator-owned. Backends that
    lack the concept ignore it, like ``config_mode``/``access``.
    """

    kind: str
    prompt: str
    cwd: str
    timeout_seconds: int
    schema: dict[str, Any] | None = None
    model: str | None = None
    reasoning_effort: str | None = None
    budget_usd: float | None = None
    config_mode: str | None = None
    access: str | None = None
    isolation: str | None = None
    extra_args: tuple[str, ...] = ()
    sanitize_aliases: tuple[str, ...] = ()
    instructions_append: str | None = None
    # True when the operator's model policy approved ``model`` and it must reach the CLI:
    # a backend that help-gates its model flag sends it anyway rather than dropping it,
    # so an incompatible CLI fails loudly instead of running its own default (amicus #547).
    require_model_flag: bool = False
    # What a backend that enforces ``budget_usd`` itself measures it against (amicus #716):
    # backend vocabulary, ignored by backends that lack the concept.
    budget_basis: str | None = None


@dataclass(frozen=True)
class PreparedRun:
    """A staged invocation: what to spawn and how, plus the artifacts staged for
    it. Yielded by ``prepare``'s context manager; the artifacts are guaranteed
    cleaned up when the context exits, however the run ended."""

    argv: tuple[str, ...]
    env: dict[str, str]
    cwd: str
    stdin_text: str | None = None
    orphan_marker: str | None = None  # passed to runtime.run_async when the contract needs it
    artifacts: tuple[str, ...] = ()  # staged temp paths (handshake, agent file, schema, output)
    # Help-gated flags the preparation DROPPED because the installed CLI does not
    # advertise them. A freeze-window finding from the Codex adapter: production
    # surfaces these as compat warnings and uses them to reconcile reported
    # provenance (a dropped --model means the run used the CLI's default, not the
    # requested slug), so a prepare() that silently discards them cannot carry the
    # real orchestration path. Empty for backends that gate nothing.
    dropped_flags: tuple[str, ...] = ()
    # NAMED staged paths, keyed by the same artifact names `RunOutcome.artifact_texts`
    # uses ("last-message", "answer", "agent", ...). A freeze-window finding from the
    # Kimi adapter: the flat `artifacts` tuple cannot tell the consumer WHICH staged
    # file is the answer channel, and the consumer must read it back inside the
    # prepare() context (staging is torn down on exit) to build `artifact_texts`.
    # When both fields are set they must agree: `artifacts` enumerates exactly the
    # values here (it remains the cleanup/enumeration view).
    artifact_paths: dict[str, str] = field(default_factory=dict)
    # A directory the backend created for THIS run alone and removes on exit, when it has
    # one (Kimi's handshake dir). The consumer treats every path beneath it as run-owned,
    # listed in `artifacts` or not, so a model that cites the directory or a sibling file
    # is handled like one that cites a listed artifact. Never a shared directory: a temp
    # root or a job directory here would make the consumer rewrite paths it does not own.
    staging_dir: str | None = None
    # The names in `artifact_paths` that carry the ANSWER, as opposed to an input staged
    # beside it (Codex lists its output schema there too). A consumer that refuses to read
    # one of these has refused the answer; refusing any other artifact says nothing about it.
    answer_artifacts: tuple[str, ...] = ()
    # A per-run probe the runtime calls on each stdout line as it arrives; a non-None
    # reason stops the run (``runtime.run_async``'s ``stop_on_line``), and the reason comes
    # back as ``CommandRun.stop_reason`` for the backend's own inspector to classify. Made
    # fresh for each run by ``prepare``, since it carries that run's state (pi's spend
    # cap). None, the default, leaves the run exactly as it was.
    stop_on_line: Callable[[str], str | None] | None = None


@dataclass(frozen=True)
class RunOutcome:
    """What actually happened: the raw process result plus the artifacts as the
    process left them.

    ``events`` is the backend's raw event payload (e.g. a JSONL stream), kept
    OPAQUE deliberately: real adapters parse it tolerantly with their own
    normalize layers, where a malformed line must degrade rather than raise
    (0.3.0 finding from the Codex adapter — typed event dicts forced eager
    parsing upstream of the tolerance boundary). A backend whose answer and
    metadata all live in stdout (Claude) or in artifacts may leave both
    ``events`` and ``artifact_texts`` empty — using neither channel is a valid
    shape, not a gap."""

    run: CommandRun
    events: str = ""
    artifact_texts: dict[str, str] = field(default_factory=dict)  # name -> contents read back


@dataclass(frozen=True)
class Usage:
    """Token and cost accounting for the whole run; every field is None when the
    backend did not report that figure or it cannot be totalled.

    ``input_tokens`` is every prompt token, cache reads and writes included (ADR 0056):
    Codex reports it so; Claude and Pi report the uncached remainder, and their plugins
    add both cache counters to it, leaving None when any of the three is missing.
    ``cached_input_tokens`` is the part served from the provider's cache (Codex
    ``cached_input_tokens``; Claude ``cacheReadInputTokens`` summed over ``modelUsage``,
    or the top-level block's ``cache_read_input_tokens`` when ``modelUsage`` has no
    object entry; Pi ``cacheRead`` summed over its model calls, compactions included);
    ``cache_creation_input_tokens`` is the part written into the cache (Claude,
    ``cacheCreationInputTokens`` or ``cache_creation_input_tokens`` by the same rule,
    and Pi, ``cacheWrite`` summed the same way; Codex reports none).
    ``total_tokens`` is the backend's own total when it reports one, which can differ
    from input plus output; otherwise a plugin may derive it, or leave it None.
    ``cost_source`` says what ``cost_usd`` is: "provider" when every call's cost is one the
    provider reported, "estimate" when any part was priced by the harness from its own
    table (Claude's ``total_cost_usd``; Pi's self-priced calls), None when ``cost_usd`` is.
    The loop-shape fields describe an agent loop as the backend's stream shows it (Pi only;
    None elsewhere): ``model_calls`` counts assistant messages, ``compactions`` the context
    compactions run between them, whose summary calls are not in ``model_calls``,
    ``tool_calls`` the tool calls those messages requested, and ``peak_input_tokens`` the
    largest prompt one assistant message sent, cache included.
    The cache and later fields are defaulted and appended, so a positional
    ``Usage(input, output, total, cost)`` call keeps its meaning.
    """

    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None
    cost_usd: float | None = None
    cached_input_tokens: int | None = None
    cache_creation_input_tokens: int | None = None
    cost_source: Literal["provider", "estimate"] | None = None
    model_calls: int | None = None
    compactions: int | None = None
    tool_calls: int | None = None
    peak_input_tokens: int | None = None


# Why a stream answer cannot be delivered; see ExecResult.answer_loss.
AnswerLoss = Literal["truncated", "capture_failed", "model_output_limit"]


def stream_answer_loss(run: CommandRun, *, lost_after_answer: bool) -> AnswerLoss | None:
    """The ``answer_loss`` for an answer read from ``run.stdout``. ``lost_after_answer`` is
    the backend's own finding that a loss marker (``streamcap.is_loss_marker``) sits after
    the record it took its answer from, or anywhere when it found none; only the backend
    knows which record that was. A failed reader loses everything after it died, so that
    is a loss wherever the answer sat."""
    if run.stdout_capture_failed:
        return "capture_failed"
    if run.stdout_truncated and lost_after_answer:
        return "truncated"
    return None


@dataclass(frozen=True)
class ExecResult:
    """The normalized result of a successful run — the protocol's currency.

    ``answer`` is the model's final text. ``structured`` is the parsed
    structured-output object when the request carried a schema and parsing
    succeeded (parse tolerantly; never assume). ``usage`` is None when the
    backend emits no usage events for this mode. ``session_id`` is opportunistic
    metadata, not a resume promise.

    ``answer_loss`` is set by a backend whose answer came from its output stream when that
    capture cannot vouch for it: ``"truncated"`` when output was dropped after the point
    the answer was read from (or, with no answer, anywhere), so a later and truer answer
    may be what was lost, and ``"capture_failed"`` when the stream's reader died. An
    answer read from a file never sets it, since the stream is then only accounting.
    ``"model_output_limit"`` is the one loss that is not amicus's capture: the backend
    reported that the model stopped at its own output-token limit, so the answer is cut off
    however it was captured (#425); a capture loss outranks it. The consumer must not
    deliver an answer that carries any of them (#198).
    """

    answer: str
    structured: dict[str, Any] | None = None
    usage: Usage | None = None
    session_id: str | None = None
    warnings: tuple[str, ...] = ()
    answer_loss: AnswerLoss | None = None


@dataclass(frozen=True)
class RepairHint:
    """One corrective next action, in the shape the bridges' error envelopes already
    use: ``next_step`` is a symbol from ``conventions.envelope.REPAIR_STEPS``,
    ``tool``/``arguments`` name the single callable repair when one exists,
    ``alternative`` is optional prose for a human or agent when the primary call
    does not fit. A consumer serializes it into its own envelope (0.9.0, #24).

    ``next_step`` is validated exactly as ``RepairRule`` validates it, so this
    package owns ONE repair vocabulary and a consumer's serializer maps every
    symbol it can meet. A backend whose native envelope speaks a different step
    vocabulary (claude-in-codex's ``call_tool`` / ``retry_with_changes`` are
    action kinds, not repairs) maps into the shared symbol before building the
    hint; a symbol the shared set lacks is added to ``REPAIR_STEPS``, not
    invented here."""

    next_step: str
    tool: str | None = None
    arguments: dict[str, Any] | None = None
    alternative: str | None = None

    def __post_init__(self) -> None:
        if self.next_step not in REPAIR_STEPS:
            raise ValueError(f"unknown repair step {self.next_step!r}")


@dataclass(frozen=True)
class ClassifiedFailure:
    """A failure mapped into the shared taxonomy (see conventions.envelope).

    ``code`` is a taxonomy code. ``detail`` is sanitized, redacted prose safe
    for the wire. ``retry_after_ms`` is set only for temporary failures that
    declared a delay.

    ``retryable``, ``details`` and ``repair`` (0.9.0, #24) let a backend that
    already computes them hand them to a generic consumer; ``None`` on any of
    them means the backend expressed no opinion and the consumer applies its own
    defaults — it is never a claim. A non-``None`` ``retryable`` overrides the
    ``temporary`` flag of the code's ``RepairRule``: the rule is the default for
    the code, and the backend saw the actual run. For example, the SDK's default
    table (``conventions.envelope.repair_rules``) marks ``timeout`` temporary, while
    amicus's own table makes it non-temporary for every backend (amicus ADR 0039);
    a backend's ``retryable`` still overrides either per failure, as codex's
    capture-failed timeout does with ``True``.
    ``details`` is the envelope's field-detail object (``{field, value, reason}``), redacted
    by the backend before it lands here.

    ``usage`` (0.9.0) carries whatever accounting the backend could still
    extract from a failed run — Claude's zero-exit error envelope reports
    ``total_cost_usd`` beside ``is_error`` — so a consumer that short-circuits
    to its error path keeps the spend it observed. ``None`` means no
    accounting was recoverable, not that the run was free.
    """

    code: str
    detail: str
    retry_after_ms: int | None = None
    retryable: bool | None = None
    details: dict[str, Any] | None = None
    repair: RepairHint | None = None
    usage: Usage | None = None


@runtime_checkable
class AgentBackend(Protocol):
    """The behavior half of a backend adapter (static facts live on the
    BackendContract). Frozen at contract API 1 — see module docstring."""

    def validate_request(self, request: RunRequest) -> ClassifiedFailure | None:
        """Pre-spend local validation. MUST reject what the upstream CLI would
        silently ignore (the contract's ``effort_silently_ignored_upstream``
        flag makes that obligatory for effort). None means "safe to spend", unless the
        backend also implements :class:`AsyncRequestValidator`, whose check must pass too."""
        ...

    def prepare(self, request: RunRequest) -> AbstractAsyncContextManager[PreparedRun]:
        """Stage one invocation: argv, env, stdin, and any file artifacts
        (handshake, agent profile, schema/output temp files). The context
        manager owns artifact cleanup on exit."""
        ...

    def finalize(self, outcome: RunOutcome, request: RunRequest) -> ExecResult:
        """Extract the answer (last-message file / event stream / stdout
        envelope), parse structured output per the contract's strategy, and pull
        usage/session metadata. Raises nothing for model-quality problems —
        callers branch on the ExecResult; raise only for programming errors."""
        ...

    def classify_failure(self, outcome: RunOutcome, request: RunRequest) -> ClassifiedFailure:
        """Map a failed run into the shared taxonomy using the contract's
        signature tables plus any backend-specific evidence (e.g. Claude's
        stdout JSON envelope)."""
        ...

    def list_models(self) -> tuple[str, ...]:
        """Model identifiers per the contract's catalog strategy. May probe
        (free) for live catalogs; must not spend."""
        ...

    def auth_probe(self) -> bool | None:
        """True/False when auth state is known; None when the probe could not
        answer (map to ``{id}_auth_indeterminate``, never to a login hint)."""
        ...

    def scrub_env(self, env: dict[str, str], config_mode: str | None) -> dict[str, str]:
        """The subprocess environment for a run: connector suppression, secret
        scrubbing per config mode, or a pass-through for backends needing
        neither."""
        ...


@runtime_checkable
class OutcomeInspector(Protocol):
    """OPTIONAL capability (0.9.0): a backend whose process can exit 0 and still
    have failed — Claude's CLI reports errors inside a zero-exit JSON envelope —
    implements this so a generic consumer can learn that before ``finalize``.

    The consumer calls :func:`inspect_outcome` on EVERY completed process,
    whatever its exit status, and treats a returned failure exactly like one
    from ``classify_failure``. Implementations must tolerate any stdout (empty,
    not JSON, truncated) and never raise; returning a ``ClassifiedFailure`` for
    an outcome the backend cannot read is fine, and is what the conformance
    kit accepts. ``None`` means the outcome revealed nothing beyond its exit
    status.

    A failure it returns may carry ``usage`` so the consumer keeps the spend
    recorded in the same envelope that reported the error.

    A backend without the capability is unaffected: the base
    ``AgentBackend`` protocol did not grow.
    """

    def inspect_outcome(self, outcome: RunOutcome, request: RunRequest) -> ClassifiedFailure | None:
        """Return a failure the exit status could not reveal, else ``None``."""
        ...


def inspect_outcome(
    backend: object, outcome: RunOutcome, request: RunRequest
) -> ClassifiedFailure | None:
    """Run the backend's :class:`OutcomeInspector` if it has one.

    Returns ``None`` for a backend without the capability. Deliberately does
    not look at the exit status: which processes get inspected is the
    consumer's rule ("every completed one"), not this helper's.

    Dispatch is structural presence only: ``isinstance`` checks that an
    attribute named ``inspect_outcome`` exists, not that it is callable with
    this arity; ``testing.conformance.check_backend`` reports a backend that
    raises here. The helper shares the Protocol method's name on purpose (one
    vocabulary), which sets one trap: inside an adapter's own
    ``inspect_outcome`` method the bare name resolves to THIS function, so an
    adapter must never call ``inspect_outcome(self, ...)`` from that method —
    it recurses.
    """
    if isinstance(backend, OutcomeInspector):
        return backend.inspect_outcome(outcome, request)
    return None


@runtime_checkable
class AsyncRequestValidator(Protocol):
    """OPTIONAL capability: a pre-spend check that spawns a subprocess and so must stay
    cancellable (#713). Codex's managed-requirements probe can take up to its timeout; run
    synchronously on the event loop, it held off a job cancel until the worker was
    force-killed and its probe's process group escaped.

    The consumer awaits :func:`validate_request_async` once, after ``validate_request``
    returned ``None``, and treats a returned failure exactly like one from
    ``validate_request``: a request is safe to spend only when both pass. Cancellation
    propagates; an implementation must clean up any child it started (``runtime.run_async``
    kills the child's process group on cancel) and must not turn it into a refusal.

    A backend without the capability is unaffected: the base ``AgentBackend`` protocol
    did not grow.
    """

    async def validate_request_async(self, request: RunRequest) -> ClassifiedFailure | None:
        """Return a pre-spend refusal that needed a subprocess to find, else ``None``."""
        ...


async def validate_request_async(backend: object, request: RunRequest) -> ClassifiedFailure | None:
    """Await the backend's :class:`AsyncRequestValidator` if it has one, else ``None``.

    The same naming trap as :func:`inspect_outcome`: inside an adapter's own
    ``validate_request_async`` the bare name resolves to THIS function."""
    if isinstance(backend, AsyncRequestValidator):
        return await backend.validate_request_async(request)
    return None
