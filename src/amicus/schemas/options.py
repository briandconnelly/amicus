"""`backend_options`: one closed superset object with per-backend applicability (ADR 0002)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from amicus.schemas.envelope import InvalidArgument

MAX_BUDGET_BOUNDS: tuple[float, float] = (0.01, 5.0)

# option -> backend -> allowed values (None: a numeric option bounded by the schema).
# The backends absent for an option do not accept it.
OPTION_ALLOWED_VALUES: dict[str, dict[str, tuple[str, ...] | None]] = {
    "isolation": {
        "codex": ("inherit", "ignore-config", "ignore-rules"),
    },
    "config_mode": {"claude": ("inherit", "scoped", "safe", "bare")},
    "access": {"claude": ("toolless", "readonly")},
    "max_budget_usd": {"claude": None, "pi": None},
    "budget_basis": {"pi": ("provider", "estimate")},
}


# option -> verbs where the option is NOT accepted (even on a backend that accepts it elsewhere).
OPTION_EXCLUDED_VERBS: dict[str, frozenset[str]] = {
    "access": frozenset({"delegate"}),
}


class BackendOptions(BaseModel):
    # The union of every backend's options; applicability is validated pre-spend. A comment,
    # not a docstring: pydantic publishes a docstring as the object's description, which
    # repeated the `backend_options` parameter description on every tool that takes one.

    model_config = ConfigDict(extra="forbid")
    isolation: Literal["inherit", "ignore-config", "ignore-rules"] | None = Field(
        default=None,
        description=(
            "codex: inherit|ignore-config|ignore-rules. Omit for the backend default (inherit)."
        ),
    )
    config_mode: Literal["inherit", "scoped", "safe", "bare"] | None = Field(
        default=None,
        description="claude only: inherit|scoped|safe|bare. Omit for the server default.",
    )
    access: Literal["toolless", "readonly"] | None = Field(
        default=None,
        description=(
            "claude read-only verbs only: toolless|readonly (rejected on delegate). "
            "Omit for the server default."
        ),
    )
    max_budget_usd: float | None = Field(
        default=None,
        ge=MAX_BUDGET_BOUNDS[0],
        le=MAX_BUDGET_BOUNDS[1],
        description=(
            "claude, pi: per-call USD stop threshold, 0.01–5.00, checked between model "  # noqa: RUF001
            "calls, so cost can exceed it. Omit for the AMICUS_<BACKEND>_MAX_BUDGET_USD "
            "default (claude 1.00, pi none)."
        ),
    )
    budget_basis: Literal["provider", "estimate"] | None = Field(
        default=None,
        description=(
            "pi only: provider|estimate (falls back to pi's price table, weaker), what "
            "max_budget_usd counts. Omit for provider."
        ),
    )


def _set_items(options: BackendOptions | None) -> list[tuple[str, Any]]:
    if options is None:
        return []
    return [(k, v) for k, v in options.model_dump().items() if v is not None]


def option_violations(
    backend: str, options: BackendOptions | None, *, verb: str | None = None
) -> list[InvalidArgument]:
    """Every key the selected backend or verb does not accept, or whose value it does not
    accept, as `invalid_arguments` entries naming `backend_options.<key>`."""
    out: list[InvalidArgument] = []
    for key, value in _set_items(options):
        accepted = OPTION_ALLOWED_VALUES[key]
        if backend not in accepted:
            out.append(
                InvalidArgument(
                    field=f"backend_options.{key}",
                    reason=(
                        f"{key} is not accepted by backend {backend!r}; it applies to "
                        f"{', '.join(sorted(accepted))}; remove it"
                    ),
                )
            )
            continue
        if verb is not None and verb in OPTION_EXCLUDED_VERBS.get(key, frozenset()):
            out.append(
                InvalidArgument(
                    field=f"backend_options.{key}",
                    reason=(f"{key} is not accepted for {verb} on backend {backend!r}; remove it"),
                )
            )
            continue
        allowed = accepted[backend]
        if allowed is not None and value not in allowed:
            out.append(
                InvalidArgument(
                    field=f"backend_options.{key}",
                    reason=f"{key} must be one of the allowed values for backend {backend!r}",
                    allowed_values=list(allowed),
                )
            )
    return out


def resolved_options(backend: str, options: BackendOptions | None) -> dict[str, Any]:
    """The set keys, for echoing in previews. Assumes `option_violations` was empty."""
    return {k: v for k, v in _set_items(options) if backend in OPTION_ALLOWED_VALUES[k]}
