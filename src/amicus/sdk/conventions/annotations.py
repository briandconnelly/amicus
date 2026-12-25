"""MCP tool-annotation builders, parameterized by each bridge's declared effects.

The backends declare different annotation values deliberately:

* claude marks paid tools ``destructiveHint: true`` because its config modes may
  execute arbitrary workspace hooks.
* codex marks paid tools ``destructiveHint: false`` because its sandbox bounds writes.
* pi marks paid tools ``destructiveHint: true`` because its delegate runs
  unsandboxed shell commands.

All in-tree backends advertise job reads as read-only.

A universal constant dict would silently change someone's wire. These builders
make the POLICY explicit instead: a bridge declares its observable effects once
(:class:`AnnotationEffects`, normally derived from its BackendContract) and
derives every annotation set from that declaration, which a conformance check
can then compare against what the server actually registered.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class AnnotationEffects:
    """One bridge's declared observable effects, from which annotations follow.

    ``paid_calls_destructive``: True when a paid call can trigger side effects
    outside the bridge's own state (e.g. workspace hooks running arbitrary
    commands); False when writes are confined to a throwaway worktree.

    ``job_reads_read_only``: True to advertise job status/result/list as
    read-only even though a job read updates the bridge's own job state: polling
    performs lazy maintenance (deadline kill, TTL deletion), and a bridge may
    record that a result was returned (amicus stamps a ``done`` record on the
    first ``amicus_job_result``, which lets its per-workspace cap evict that
    record for a later paid call; ADR 0038). False to advertise those updates as
    a mutation. Both positions are defensible — the point is that each bridge
    PINS one, discloses what its reads change, and the conformance check holds
    it to its declaration.
    """

    paid_calls_destructive: bool
    job_reads_read_only: bool


def free_read() -> dict[str, bool]:
    """Free, local-only inspection tools (status, capabilities, models, dry runs)."""
    return {"readOnlyHint": True, "openWorldHint": False}


def active(effects: AnnotationEffects) -> dict[str, bool]:
    """Paid model-bearing tools — sync and async starts alike. Every call spends
    and reaches an external service, so never read-only, always open-world, and
    non-idempotent."""
    return {
        "readOnlyHint": False,
        "openWorldHint": True,
        "destructiveHint": effects.paid_calls_destructive,
        "idempotentHint": False,
    }


def job_read(effects: AnnotationEffects) -> dict[str, bool]:
    """Job status/result/list. Closed-world always (they touch only this server's
    job state); read-only per the bridge's declared position on lazy maintenance."""
    if effects.job_reads_read_only:
        return {"readOnlyHint": True, "openWorldHint": False}
    return {
        "readOnlyHint": False,
        "openWorldHint": False,
        "destructiveHint": False,
        "idempotentHint": True,
    }


def job_mutate(*, idempotent: bool) -> dict[str, bool]:
    """Job consume/cancel: closed-world state mutations, and destructive ones —
    neither is additive. ``consume`` deletes the retained record, so a result the
    caller may still need is gone; ``cancel`` kills the worker and removes its
    worktree, discarding in-flight work.

    ``idempotentHint`` is judged by effect, as MCP defines it, and each value is
    chosen for what it tells a host about retrying after a lost response. A repeat
    ``consume`` removes nothing further, so by effect alone it could be called
    idempotent; it is advertised non-idempotent anyway, because that retry cannot
    recover the result the first call already deleted, and returns not-found
    instead. ``cancel`` re-validates concurrent completion and returns a terminal
    job unchanged, so a retry after a lost response has no additional effect and
    still returns the job."""
    return {
        "readOnlyHint": False,
        "openWorldHint": False,
        "destructiveHint": True,
        "idempotentHint": idempotent,
    }


def free_write() -> dict[str, bool]:
    """Free tools with a persistent local side effect (e.g. session transfer
    creating a backend thread): no model call, no network egress, additive only,
    and a new artifact per call."""
    return {
        "readOnlyHint": False,
        "openWorldHint": False,
        "destructiveHint": False,
        "idempotentHint": False,
    }
