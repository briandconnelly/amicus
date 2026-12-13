"""Read pi's `--mode json` JSONL event stream tolerantly.
The answer is the text of the last assistant `message_end`; `turn_end` and `agent_end` repeat
messages and are never counted. An event-schema change degrades metadata rather than breaking
a run. The stream echoes the system prompt and user message, so it is held in memory only."""

from __future__ import annotations

import json
import math

from amicus.backends.pi import budget
from amicus.schemas.structured import classify_structured
from amicus.sdk.backend.protocol import Usage
from amicus.sdk.core import streamcap


def _event(raw_line: str) -> dict | None:
    line = raw_line.strip()
    if not line.startswith("{"):
        return None
    try:
        event = json.loads(line)
    except (json.JSONDecodeError, ValueError, RecursionError):
        return None
    return event if isinstance(event, dict) else None


def _records(events: str) -> list[str]:
    """The stream's records. The only separator is "\n": `str.splitlines()` also breaks on
    U+2028, U+2029 and U+0085, which pi writes raw inside a JSON string, and a record cut
    there no longer parses, so an earlier message would be read as the final one."""
    return events.split("\n")


def _events(events: str):
    for raw_line in _records(events):
        event = _event(raw_line)
        if event is not None:
            yield event


def _assistant_message(event: dict) -> dict | None:
    if event.get("type") != "message_end":
        return None
    message = event.get("message")
    if isinstance(message, dict) and message.get("role") == "assistant":
        return message
    return None


def _assistant_messages(events: str):
    for event in _events(events):
        message = _assistant_message(event)
        if message is not None:
            yield message


def final_assistant(events: str) -> dict | None:
    """The `message` of the last assistant `message_end`, or None."""
    found: dict | None = None
    for message in _assistant_messages(events):
        found = message
    return found


def extract_final_message(events: str) -> str | None:
    """The final assistant message's `text` parts joined; None when it has none."""
    message = final_assistant(events)
    if message is None:
        return None
    content = message.get("content")
    if not isinstance(content, list):
        return None
    texts = [
        part["text"]
        for part in content
        if isinstance(part, dict)
        and part.get("type") == "text"
        and isinstance(part.get("text"), str)
    ]
    joined = "\n".join(texts).strip()
    return joined or None


FAILED_STOP_REASONS = frozenset({"error", "aborted"})


def failed_stop(events: str) -> str | None:
    """The final assistant message's `stopReason` when it marks a failure ("error" or
    "aborted"), whether or not an `errorMessage` came with it; else None. The stop reason,
    not the message, is pi's failure signal."""
    message = final_assistant(events)
    reason = message.get("stopReason") if message else None
    return reason if isinstance(reason, str) and reason in FAILED_STOP_REASONS else None


def stopped_at_length(events: str) -> bool:
    """Whether the final assistant message's `stopReason` is "length": the provider cut the
    response off at its output-token limit, so the text, even text that parses as complete
    JSON, is not the whole answer. It is not a failure code: the run itself succeeded."""
    message = final_assistant(events)
    return message is not None and message.get("stopReason") == "length"


def final_error(events: str) -> str | None:
    """The final assistant message's `errorMessage` when its `stopReason` is "error"."""
    message = final_assistant(events)
    if message is None or message.get("stopReason") != "error":
        return None
    error = message.get("errorMessage")
    return error.strip() if isinstance(error, str) and error.strip() else None


def thinking_level(events: str) -> str | None:
    message = final_assistant(events)
    level = message.get("thinkingLevel") if message else None
    return level if isinstance(level, str) and level else None


def lost_after_final_message(events: str) -> bool:
    """Whether a capture loss marker sits after the last assistant `message_end`, or anywhere
    when there is none (#198): the final message may then be the one that was evicted."""
    lost = False
    for raw_line in _records(events):
        if streamcap.is_loss_marker(raw_line):
            lost = True
        elif (event := _event(raw_line)) is not None and _assistant_message(event) is not None:
            lost = False
    return lost


def _int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def parse_event_metadata(events: str) -> tuple[Usage | None, str | None]:
    """(usage, session_id), either None when the stream did not carry it. Never raises."""
    session_id: str | None = None
    for event in _events(events):
        if event.get("type") == "session":
            found = event.get("id")
            if isinstance(found, str) and found:
                session_id = session_id or found
    return _usage(events), session_id


_CALL_NEEDLES = ('"message_end"', '"compaction_end"')


def _usage_blobs(events: str):
    """Each model call's (kind, message, usage): every assistant message's, and every
    finished compaction's, whose summary calls produce no message of their own (#454
    review). A call whose usage is absent or not an object carries None, so the caller can
    tell its totals are partial. A capture-loss marker yields ("lost", None, None): the
    evicted line may have been a call, so no whole-run figure can be trusted (#710); so
    does a line naming a call event that will not parse."""
    for raw_line in _records(events):
        if streamcap.is_loss_marker(raw_line):
            yield "lost", None, None
            continue
        event = _event(raw_line)
        if event is None:
            if any(needle in raw_line for needle in _CALL_NEEDLES):
                # A call event that will not parse may have carried spend (#710 review).
                yield "lost", None, None
            continue
        message = _assistant_message(event)
        if message is not None:
            kind, blob = "message", message.get("usage")
        elif event.get("type") == "compaction_end" and isinstance(event.get("result"), dict):
            kind, blob = "compaction", event["result"].get("usage")
        else:
            continue
        yield kind, message, blob if isinstance(blob, dict) else None


def _tool_requests(message: dict) -> int:
    content = message.get("content")
    if not isinstance(content, list):
        return 0
    return sum(
        1 for block in content if isinstance(block, dict) and block.get("type") == "toolCall"
    )


def _usage(events: str) -> Usage | None:
    """Usage summed over every model call. input_tokens is every prompt token (ADR 0056):
    pi's `input` excludes the cache, so each call adds `input + cacheRead + cacheWrite`, and
    the sum is None unless every call states all three. A call's `totalTokens` is
    authoritative when positive; pi-ai itself treats zero as unknown (`utils/estimate.js`),
    so a missing or zero total is derived from the four components, and the run's total is
    None when any call can be neither read nor derived. A call with no readable usage, or a
    capture loss anywhere in the stream, makes every whole-run figure None; a run where no
    call reports usage gives None (#618 review).

    Cost (#710) is the sum of each call's provider-reported cost, cost_source "provider";
    a call pi priced itself contributes its own figure and makes the whole sum an
    "estimate"; a call with neither (pi's zero, or no figure) leaves cost unknown. pi's own
    price is used rather than re-pricing from the catalog because pi prices per call, tier
    and one-hour cache writes included, which a run-level re-pricing cannot reproduce.
    The loop shape counts assistant messages, compactions, the tool calls the messages
    requested, and the largest single message's prompt; compaction prompts are left out
    of the peak because pi reports a compaction's summary calls as one combined usage."""
    counted = 0
    sums = {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0}
    seen = dict.fromkeys(sums, False)
    prompt: int | None = 0
    total: int | None = 0
    cost: float | None = 0.0
    estimated = False
    messages = compactions = tools = 0
    peak: int | None = 0
    unreadable = False
    for kind, message, blob in _usage_blobs(events):
        if kind == "lost" or blob is None:
            unreadable = True
            continue
        counted += 1
        if message is not None:
            messages += 1
            tools += _tool_requests(message)
        else:
            compactions += 1
        values = {key: _int(blob.get(key)) for key in sums}
        for key, value in values.items():
            if value is not None:
                sums[key] += value
                seen[key] = True
        buckets = (values["input"], values["cacheRead"], values["cacheWrite"])
        call_prompt = None if None in buckets else sum(v for v in buckets if v is not None)
        if call_prompt is not None and call_prompt < 0:
            call_prompt = None
        prompt = None if prompt is None or call_prompt is None else prompt + call_prompt
        if message is not None:
            peak = None if peak is None or call_prompt is None else max(peak, call_prompt)
        call_total = _int(blob.get("totalTokens"))
        if call_total is None or call_total <= 0:
            out = values["output"]
            call_total = None if call_prompt is None or out is None else call_prompt + out
        total = None if total is None or call_total is None else total + call_total
        call_cost = budget.provider_cost(blob)
        if call_cost is None and (call_cost := budget.estimated_cost(blob)) is not None:
            estimated = True
        cost = None if cost is None or call_cost is None else cost + call_cost
    if counted == 0 and not unreadable:
        return None
    if unreadable:
        return Usage() if counted else None
    if cost is not None and not math.isfinite(cost):
        cost = None

    def _sum(key: str) -> int | None:
        return sums[key] if seen[key] else None

    return Usage(
        input_tokens=prompt,
        output_tokens=_sum("output"),
        total_tokens=total,
        cost_usd=cost,
        cached_input_tokens=_sum("cacheRead"),
        cache_creation_input_tokens=_sum("cacheWrite"),
        cost_source=None if cost is None else ("estimate" if estimated else "provider"),
        model_calls=messages,
        compactions=compactions,
        tool_calls=tools,
        peak_input_tokens=peak if messages else None,
    )


def parse_structured(text: str | None) -> dict | None:
    """The answer as a JSON object (code fence tolerated), else None (prose)."""
    status, parsed = classify_structured(text)
    return parsed if status == "ok" else None
