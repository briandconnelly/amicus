"""The backend plugin API: what a backend package hands amicus (pure data + protocols).

A plugin bundles the SDK's frozen contract and adapter with the amicus-side facts the
server needs: option specs, a status probe, a model-catalog reader, a binary resolver,
a help probe, the error vocabulary, an env namespace and the annotation effects. Outcome
inspection is an SDK capability on `backend` itself (OutcomeInspector), so the
plugin carries nothing extra for it. Third-party backends register an entry point in
the `amicus.backends` group whose value is a BackendPlugin or a zero-argument factory.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal, Protocol, runtime_checkable

if TYPE_CHECKING:  # pragma: no cover
    from collections.abc import Callable, Mapping

    from amicus.config.envspec import EnvNamespace
    from amicus.sdk.backend.contract import BackendContract
    from amicus.sdk.backend.protocol import AgentBackend
    from amicus.sdk.conventions.annotations import AnnotationEffects
    from amicus.sdk.conventions.envelope import BackendErrorVocabulary, RepairRule
    from amicus.sdk.conventions.preflight import HelpProbe

PLUGIN_API_VERSION = 2
ENTRY_POINT_GROUP = "amicus.backends"


@dataclass(frozen=True)
class OptionSpec:
    """One backend option: its `backend_options` key, the RunRequest field it maps to,
    the verbs it applies to, and the backend's default. The SCHEMA lives in
    amicus.schemas.options; this carries defaults and applicability only (ADR 0002).
    Repeated names must have disjoint applies_to sets and the same maps_to field.
    Consumers resolving a call must filter by verb before indexing by name."""

    name: str
    maps_to: str
    applies_to: frozenset[str]
    default: Any = None


@dataclass(frozen=True)
class StatusReport:
    installed: bool
    version: str | None = None
    authenticated: bool | None = None
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class PricingTier:
    """The rates that replace the base ones for a whole request once its input exceeds
    `input_tokens_above`; the highest threshold a request exceeds is the one that applies.
    pi counts cache reads and cache writes in that input (`calculateCost` in pi-ai 1.6.0)."""

    input_tokens_above: int
    input: float
    output: float
    cache_read: float
    cache_write: float


@dataclass(frozen=True)
class ModelPricing:
    """What the backend's own catalog says a model costs, in USD per million tokens. A
    snapshot of that catalog, not a quote, and never a statement that a model is free: a
    reader leaves `ModelEntry.pricing` None where its source cannot tell free from unpriced."""

    input: float
    output: float
    cache_read: float
    cache_write: float
    tiers: tuple[PricingTier, ...] = ()


@dataclass(frozen=True)
class ModelEntry:
    slug: str
    display_name: str | None = None
    default_reasoning_effort: str | None = None
    supported_reasoning_efforts: tuple[str, ...] | None = None
    # The token limits the backend advertises for the model, None where it advertises none or
    # the reader could not tell. A reader says in its own module how exact its source is.
    context_tokens: int | None = None
    max_output_tokens: int | None = None
    pricing: ModelPricing | None = None
    # The levels the backend's own catalog says the model maps, advisory only: never what a
    # request is checked against (that is `supported_reasoning_efforts`). None is unknown and
    # () is none.
    advertised_reasoning_efforts: tuple[str, ...] | None = None


@dataclass(frozen=True)
class ModelListing:
    models: tuple[ModelEntry, ...]
    source: Literal["cache", "static", "live", "none"]
    fetched_at: str | None = None
    # True when the source held more entries than the reader's bound and `models` stops at
    # it (#414): a model past the cut exists, so absence from `models` proves nothing.
    truncated: bool = False
    # The number of leading rows a plain listing shows; None means all of them. A reader may
    # hold more rows than it shows so that a query can examine past the display cut (#560).
    display_limit: int | None = None


@runtime_checkable
class StatusProbe(Protocol):
    def probe(self) -> StatusReport: ...


@runtime_checkable
class ModelCatalogReader(Protocol):
    def read(self) -> ModelListing: ...


@runtime_checkable
class BinaryResolver(Protocol):
    def resolve(self) -> str | None: ...


@runtime_checkable
class FramingHook(Protocol):
    def frame(self, verb: str, framing: str, host_name: str) -> str: ...


@dataclass(frozen=True)
class BackendPlugin:
    contract: BackendContract
    backend: AgentBackend
    options: tuple[OptionSpec, ...]
    status: StatusProbe
    models: ModelCatalogReader
    binary: BinaryResolver
    help_probe: HelpProbe
    vocabulary: BackendErrorVocabulary
    env: EnvNamespace
    effects: AnnotationEffects
    repair_overrides: Mapping[str, RepairRule] = field(default_factory=dict)
    framing: FramingHook | None = None
    local_codes: Mapping[str, RepairRule] = field(default_factory=dict)
    # Agent-facing disclosures the contract does not carry: what a paid call sends where,
    # and which carriers (argv, handshake file) hold the prompt on this backend.
    egress: str = ""
    carriers: str = ""
    api_version: int = PLUGIN_API_VERSION
    # Appended after api_version so positional construction keeps its meaning.
    # amicus's own effort when neither the call nor the backend's REASONING_EFFORT sets one,
    # given the resolved model (None when the harness picks it); None from the hook, or no
    # hook, sends no effort and leaves it to the harness (#654).
    default_effort: Callable[[str | None], str | None] | None = None

    @property
    def backend_id(self) -> str:
        return self.contract.backend_id
