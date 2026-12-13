"""pi's spend cap, enforced by amicus (#454): pi 1.5 has no budget flag of its own.

The probe reads pi's `--mode json` stream as it arrives and sums the cost of every model
call pi reports, as its basis measures it (provider-reported only, or, on the opt-in
`estimate` basis of #716, falling back to pi's own price): each assistant `message_end`,
and each `compaction_end`, whose summarization calls produce no message of their own.
It stops pi only at a point where pi is about to call a model again:

- an assistant `message_end` whose `stopReason` is anything but "stop", "error" or
  "aborted" ("toolUse", "length", which pi may recover from by continuing, or a value a
  later pi adds);
- `auto_retry_start`, pi retrying a failed call (an "error" message is let through, since
  stopping there would race pi's own exit and hide the real provider error);
- `compaction_start`, which precedes the compaction's own model calls;
- `compaction_end` with `willRetry`, after which pi resumes the interrupted request.

A "stop" message is let through, since its spend is already incurred and stopping would
only throw its answer away. A compaction pi runs after the run has settled (after a "stop",
or a threshold compaction after an "error") is still stopped over the cap, but as
`AFTER_FINAL`: the answer stands and the run is not a failure. So, like claude's own cap,
it is a stop threshold checked between model calls, not a ceiling. A run can exceed it by
one model call, or by one whole compaction, which pi runs as up to two summary calls with
its own retries and reports only once they are done.

It fails closed. On the default `provider` basis a cost pi did not get from the provider
(`totalFromProvider` not true: pi priced it from its own table, or not at all) cannot be
measured against the cap, so a run that would continue past such a call is stopped as
`unverifiable`. On the opt-in `estimate` basis (#716) such a call counts at pi's own
positive price instead, and only a call with neither figure (pi's zero, which it writes for
an unpriced model and for the usage of a run it aborted) is unverifiable; so is one with a stream
line cut at the capture cap, since what it held is lost. A total that is not a finite,
non-negative number is no measurement either: NaN would make every later comparison false
and a negative one would refund the cap. A line that names one of these events and does
not parse is treated like a cut one. And a probe that fails on a line stops the run
there, because the runtime never consults a probe again once it has raised."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass

from amicus.sdk.core import streamcap

BUDGET = "budget"
# What the cap measures (#716): `provider`, the default, counts only provider-reported cost;
# `estimate` falls back to pi's own price for a call whose provider reported none.
PROVIDER_BASIS = "provider"
ESTIMATE_BASIS = "estimate"
BASES = (PROVIDER_BASIS, ESTIMATE_BASIS)
UNVERIFIABLE = "budget_unverifiable"
REASONS = frozenset({BUDGET, UNVERIFIABLE})
# A stop of work pi starts after the run has settled: the answer stands (#454 review).
AFTER_FINAL = "budget_after_final"

# Stop reasons after which pi will not call the model again on its own; a retry after
# "error" is announced by `auto_retry_start`, which is a gate below.
_FINAL_STOPS = frozenset({"stop", "error", "aborted"})
# Events that announce another model call.
_GATES = frozenset({"auto_retry_start", "compaction_start"})
# The probe parses only lines naming an event it acts on. The gate is worth keeping: pi
# streams a `message_update` per delta, each repeating the message so far, so parsing every
# line would be quadratic in the answer. Nothing else pins these names: normalize reads
# `message_end` and `compaction_end` but neither gate event, and the stream fixtures are
# written by hand. A pi that renamed a gate would run past the cap unstopped, so the names
# are re-read in pi's source for each supported release (docs/pi-help/<version>/FINDINGS.md),
# and tests/test_pi_live.py holds the `message_end` path against the real CLI.
_NEEDLES = ('"message_end"', '"compaction_end"', *(f'"{g}"' for g in sorted(_GATES)))


def _finite_cost(total: object) -> float | None:
    """A cost figure as a finite, non-negative float, else None."""
    if isinstance(total, bool) or not isinstance(total, int | float):
        return None
    try:
        measured = float(total)
    except OverflowError:
        return None
    return measured if math.isfinite(measured) and measured >= 0 else None


def provider_cost(usage: object) -> float | None:
    """The cost of one model call as the provider reported it, or None when the usage
    carries no such figure: pi priced it itself, or the total is not a finite,
    non-negative number."""
    cost = usage.get("cost") if isinstance(usage, dict) else None
    if not isinstance(cost, dict) or cost.get("totalFromProvider") is not True:
        return None
    return _finite_cost(cost.get("total"))


def estimated_cost(usage: object) -> float | None:
    """The cost pi priced one model call at from its own table (#710), or None when the
    provider reported it, or pi's figure is not a positive finite number. Zero is not a
    price: pi spells both an unpriced model and the empty usage it puts on a run it
    aborted as zero, so a zero is unknown, never free. Measured against the cap only on the
    `estimate` basis."""
    cost = usage.get("cost") if isinstance(usage, dict) else None
    if not isinstance(cost, dict) or cost.get("totalFromProvider") is True:
        return None
    total = _finite_cost(cost.get("total"))
    return total if total else None


def call_cost(usage: object, basis: str) -> float | None:
    """One call's cost as the cap on `basis` measures it, or None when it cannot. A
    provider figure always wins, and a malformed one is never replaced by an estimate."""
    cost = provider_cost(usage)
    if cost is None and basis == ESTIMATE_BASIS:
        return estimated_cost(usage)
    return cost


@dataclass
class SpendProbe:
    """One run's running spend; a fresh instance per run (`PreparedRun.stop_on_line`)."""

    cap_usd: float
    basis: str = PROVIDER_BASIS
    spent_usd: float = 0.0
    unverified: bool = False
    # The stopReason of the latest assistant message, which says whether a compaction
    # that follows continues the request or only tidies up after it.
    last_stop: object = None

    def __call__(self, line: str) -> str | None:
        try:
            return self._judge(line)
        except Exception:
            # Fail closed: the runtime drops a probe that raises, leaving the run uncapped.
            self.unverified = True
            return UNVERIFIABLE

    def _judge(self, line: str) -> str | None:
        if streamcap.is_loss_marker(line):
            # A line cut at the capture cap may have been a message_end, whose cost and stop
            # reason are now unknowable. Cut lines are rare (one line past the whole cap).
            return UNVERIFIABLE
        if not any(needle in line for needle in _NEEDLES):
            return None
        try:
            event = json.loads(line)
        except (ValueError, RecursionError):
            # A line naming a watched event that will not parse (a cost of more digits than
            # Python converts, say) may have carried a spend, which is now unknowable.
            self.unverified = True
            return UNVERIFIABLE
        if not isinstance(event, dict):
            return None
        kind = event.get("type")
        if kind == "compaction_start" and self._settled(event.get("reason")):
            return AFTER_FINAL if self._verdict() is not None else None
        if kind in _GATES:
            return self._verdict()
        if kind == "compaction_end":
            result = event.get("result")
            if isinstance(result, dict):
                # A completed compaction with no usage spent an unknown amount (#716 review);
                # a failed one carries no result and counts nothing.
                self._count(result.get("usage"))
            # pi calls agent.continue() after a compaction that will retry, with no other event
            # first, so this is the last point before that call (#454 review).
            return self._verdict() if event.get("willRetry") is True else None
        if kind != "message_end":
            return None
        message = event.get("message")
        if not isinstance(message, dict) or message.get("role") != "assistant":
            return None
        self._count(message.get("usage"))
        self.last_stop = message.get("stopReason")
        if message.get("stopReason") in _FINAL_STOPS:
            return None
        return self._verdict()

    def _settled(self, reason: object) -> bool:
        """Whether a compaction starting now follows a settled run. After "stop" pi never
        continues; after "error" or "aborted" only an overflow compaction retries."""
        if self.last_stop == "stop":
            return True
        return self.last_stop in ("error", "aborted") and reason != "overflow"

    def _verdict(self) -> str | None:
        """Whether pi may make its next model call."""
        if self.unverified:
            return UNVERIFIABLE
        return BUDGET if self.spent_usd >= self.cap_usd else None

    def _count(self, usage: object) -> None:
        cost = call_cost(usage, self.basis)
        if cost is None:
            self.unverified = True
        else:
            self.spent_usd += cost
