"""Tolerant reading of pi's `--mode json` event stream (synthetic, in the #423 probe's shape)."""

from __future__ import annotations

import json

import pytest

from amicus.backends.pi import normalize


def _line(obj: dict) -> str:
    return json.dumps(obj) + "\n"


def _usage(inp=10, out=5, cr=0, cw=0, total=None, cost=0.001, from_provider=True) -> dict:
    return {
        "input": inp,
        "output": out,
        "cacheRead": cr,
        "cacheWrite": cw,
        "reasoning": 0,
        "totalTokens": inp + out + cr + cw if total is None else total,
        "cost": {"total": cost, "totalFromProvider": from_provider},
    }


def _assistant(content, usage=None, **extra) -> dict:
    message = {"role": "assistant", "content": content, "thinkingLevel": "medium"}
    message["stopReason"] = "stop"
    if usage is not None:
        message["usage"] = usage
    message.update(extra)
    return message


def _text(text: str) -> list[dict]:
    return [{"type": "text", "text": text}]


def _end(message: dict) -> str:
    return _line({"type": "message_end", "message": message})


SESSION = _line({"type": "session", "id": "sess-1", "version": 3, "cwd": "/w"})
SYSTEM = _end({"role": "system", "content": _text("sys")})
USER = _end({"role": "user", "content": _text("hi")})

TOOL_TURN = _assistant(
    [{"type": "text", "text": "looking"}, {"type": "toolCall", "id": "t1", "name": "read"}],
    _usage(123, 45, total=168),
    stopReason="toolUse",
)
FINAL_TURN = _assistant(_text("the answer"), _usage(200, 60, total=260))
STREAM = (
    SESSION
    + SYSTEM
    + USER
    + _line({"type": "agent_start"})
    + _end(TOOL_TURN)
    + _line({"type": "turn_end", "message": TOOL_TURN})
    + _end({"role": "toolResult", "content": _text("file")})
    + _end(FINAL_TURN)
    + _line({"type": "turn_end", "message": FINAL_TURN})
    + _line({"type": "agent_end", "messages": [TOOL_TURN, FINAL_TURN], "willRetry": False})
    + _line({"type": "agent_settled", "aborted": False})
)

ERROR_TURN = _assistant([], None, stopReason="error", errorMessage="Connection error.")
RETRIED_ERROR_STREAM = (
    SESSION
    + USER
    + _end(ERROR_TURN)
    + _line({"type": "auto_retry_start"})
    + _end(ERROR_TURN)
    + _line({"type": "auto_retry_start"})
    + _end(ERROR_TURN)
    + _line({"type": "agent_settled", "aborted": False})
)


def test_answer_is_last_assistant_text_after_tool_turns():
    assert normalize.extract_final_message(STREAM) == "the answer"
    assert normalize.final_assistant(STREAM) == FINAL_TURN


def test_text_parts_only_form_the_answer():
    parts = [
        {"type": "text", "text": "one"},
        {"type": "toolCall", "id": "x"},
        {"type": "text", "text": "two"},
    ]
    assert normalize.extract_final_message(_end(_assistant(parts))) == "one\ntwo"


def test_no_assistant_text_returns_none():
    assert normalize.extract_final_message(SESSION + USER) is None
    assert normalize.final_assistant(SESSION + USER) is None
    assert normalize.extract_final_message(RETRIED_ERROR_STREAM) is None
    assert normalize.extract_final_message("") is None


def test_usage_counts_each_response_once():
    usage, _ = normalize.parse_event_metadata(STREAM)
    assert usage is not None
    assert (usage.input_tokens, usage.output_tokens) == (123 + 200, 45 + 60)
    assert usage.total_tokens == 168 + 260


def test_total_falls_back_to_input_plus_output():
    message = _assistant(_text("x"), _usage(7, 3))
    del message["usage"]["totalTokens"]
    usage, _ = normalize.parse_event_metadata(_end(message))
    assert usage is not None and usage.total_tokens == 10


def test_cost_from_provider_is_provider_sourced():
    paid = _end(_assistant(_text("a"), _usage(cost=0.5, from_provider=True)))
    paid2 = _end(_assistant(_text("b"), _usage(cost=0.25, from_provider=True)))
    usage, _ = normalize.parse_event_metadata(paid + paid2)
    assert usage is not None and usage.cost_usd == 0.75
    assert usage.cost_source == "provider"


def test_a_self_priced_call_makes_the_cost_an_estimate():
    """#710: pi's own per-call price stands in for a cost the provider did not report."""
    paid = _end(_assistant(_text("a"), _usage(cost=0.5, from_provider=True)))
    own = _end(_assistant(_text("c"), _usage(cost=0.25, from_provider=False)))
    for stream in (paid + own, own + own):
        usage, _ = normalize.parse_event_metadata(stream)
        assert usage is not None and usage.cost_source == "estimate", stream
    usage, _ = normalize.parse_event_metadata(paid + own)
    assert usage is not None and usage.cost_usd == 0.75
    missing = _usage(cost=0.25, from_provider=False)
    del missing["cost"]["totalFromProvider"]
    usage, _ = normalize.parse_event_metadata(_end(_assistant(_text("d"), missing)))
    assert usage is not None and usage.cost_usd == 0.25 and usage.cost_source == "estimate"


@pytest.mark.parametrize("bad", [0, 0.0, -1.0, float("inf"), "0.1", True, None, 10**400])
def test_an_unusable_self_price_leaves_cost_unknown(bad):
    """pi spells unpriced, and its synthetic abort usage, as zero: a zero is not free."""
    paid = _end(_assistant(_text("a"), _usage(cost=0.5, from_provider=True)))
    own = _end(_assistant(_text("b"), _usage(cost=bad, from_provider=False)))
    usage, _ = normalize.parse_event_metadata(paid + own)
    assert usage is not None and usage.cost_usd is None and usage.cost_source is None
    assert usage.output_tokens == 10, "token sums are unaffected"


def test_a_provider_zero_is_a_measured_cost():
    usage, _ = normalize.parse_event_metadata(_end(_assistant(_text("a"), _usage(cost=0))))
    assert usage is not None and usage.cost_usd == 0.0 and usage.cost_source == "provider"


def test_an_overflowing_cost_sum_is_unknown():
    big = _end(_assistant(_text("a"), _usage(cost=1.7e308, from_provider=True)))
    usage, _ = normalize.parse_event_metadata(big + big)
    assert usage is not None and usage.cost_usd is None and usage.cost_source is None


def test_an_unparseable_call_event_makes_every_run_figure_unknown():
    good = _end(_assistant(_text("a"), _usage(cost=0.5)))
    broken = '{"type": "message_end", "message": {"usage": {"input": ' + "9" * 5000 + "}}}\n"
    usage, _ = normalize.parse_event_metadata(good + broken)
    assert usage == normalize.Usage()
    garbage = '{"type": "message_update", "x": ' + "9" * 5000 + "}\n"
    usage, _ = normalize.parse_event_metadata(good + garbage)
    assert usage is not None and usage.cost_usd == 0.5, "unrelated garbage is tolerated"


def test_loop_shape_counts_messages_tools_and_peak():
    usage, _ = normalize.parse_event_metadata(STREAM)
    assert usage is not None
    assert (usage.model_calls, usage.compactions, usage.tool_calls) == (2, 0, 1)
    assert usage.peak_input_tokens == 200


def test_parallel_tool_calls_count_each_request():
    calls = [{"type": "toolCall", "id": f"t{i}", "name": "read"} for i in range(3)]
    stream = _end(_assistant(calls, _usage(50, 5, cr=900), stopReason="toolUse")) + _end(
        _assistant(_text("done"), _usage(70, 5, cr=950))
    )
    usage, _ = normalize.parse_event_metadata(stream)
    assert usage is not None
    assert usage.tool_calls == 3 and usage.model_calls == 2
    assert usage.peak_input_tokens == 1020
    assert usage.input_tokens == 950 + 1020


def test_a_compaction_counts_apart_and_stays_out_of_the_peak():
    """pi reports a compaction's summary calls as one usage, so its prompt is no one call's."""
    compaction = _line({"type": "compaction_end", "result": {"usage": _usage(5000, 100, cost=0.2)}})
    stream = _end(_assistant(_text("a"), _usage(300, 5))) + compaction
    usage, _ = normalize.parse_event_metadata(stream)
    assert usage is not None
    assert (usage.model_calls, usage.compactions) == (1, 1)
    assert usage.peak_input_tokens == 300
    assert usage.input_tokens == 5300


def test_a_capture_loss_makes_every_run_figure_unknown():
    """#710 review: an evicted line may have been a call, even before a surviving answer."""
    stream = "[output truncated]\n" + _end(_assistant(_text("a"), _usage(cost=0.5)))
    usage, _ = normalize.parse_event_metadata(stream)
    assert usage == normalize.Usage()


def test_cache_tokens_map_to_cached_input_and_cache_creation():
    stream = _end(_assistant(_text("a"), _usage(cr=30, cw=4))) + _end(
        _assistant(_text("b"), _usage(cr=20, cw=1))
    )
    usage, _ = normalize.parse_event_metadata(stream)
    assert usage is not None
    assert usage.cached_input_tokens == 50
    assert usage.cache_creation_input_tokens == 5


def test_no_usage_gives_none():
    usage, session_id = normalize.parse_event_metadata(SESSION + _end(_assistant(_text("a"))))
    assert usage is None
    assert session_id == "sess-1"


def test_error_stop_reason_exposes_message():
    assert normalize.final_error(RETRIED_ERROR_STREAM) == "Connection error."
    assert normalize.final_error(STREAM) is None, "control: a successful run has no error"


def test_session_id_from_session_event():
    _, session_id = normalize.parse_event_metadata(STREAM)
    assert session_id == "sess-1"


def test_thinking_level_is_the_final_assistants():
    stream = _end(_assistant(_text("a"), thinkingLevel="low")) + _end(
        _assistant(_text("b"), thinkingLevel="high")
    )
    assert normalize.thinking_level(stream) == "high"
    assert normalize.thinking_level(SESSION) is None


def test_garbage_lines_degrade_metadata_not_the_answer():
    stream = "{not json\n[1,2]\nplain\n" + STREAM + '{"type":"message_end","message":7}\n'
    stream += '{"type":"message_end","message":{"role":"assistant","content":"str"}}\n'
    assert normalize.extract_final_message(STREAM + "{not json\n") == "the answer"
    usage, _ = normalize.parse_event_metadata("{bad\n" + STREAM)
    assert usage is not None and usage.input_tokens == 323
    # A malformed trailing assistant entry is not text parts: no answer, no crash.
    assert normalize.extract_final_message(stream) is None


def test_unknown_event_types_are_ignored():
    stream = _line({"type": "entry_appended", "entry": {}}) + STREAM + _line({"type": "novel"})
    assert normalize.extract_final_message(stream) == "the answer"


def test_parse_structured():
    assert normalize.parse_structured('{"a": 1}') == {"a": 1}
    assert normalize.parse_structured("prose") is None
    assert normalize.parse_structured(None) is None


LOST = "[output truncated]\n"


def test_a_loss_before_the_final_message_leaves_it_trusted():
    stream = _end(_assistant(_text("early"))) + LOST + _end(_assistant(_text("final")))
    assert normalize.extract_final_message(stream) == "final"
    assert not normalize.lost_after_final_message(stream)


def test_a_loss_after_the_final_message_is_flagged():
    stream = _end(_assistant(_text("early"))) + LOST + _line({"type": "agent_settled"})
    assert normalize.extract_final_message(stream) == "early", "control: an answer still parses"
    assert normalize.lost_after_final_message(stream)


def test_a_loss_with_no_message_is_a_loss():
    assert normalize.lost_after_final_message(SESSION + LOST)
    assert not normalize.lost_after_final_message(SESSION), "control: nothing lost"


@pytest.mark.parametrize("stop", [["error"], {"error": 1}, 1, True, None])
def test_failed_stop_ignores_a_stop_reason_that_is_not_a_string(stop):
    """#438: an unhashable stopReason raised TypeError on the set membership test."""
    events = SESSION + _end(_assistant(_text("partial"), stopReason=stop))
    assert normalize.failed_stop(events) is None
    for reason in ("error", "aborted"):
        control = SESSION + _end(_assistant(_text("partial"), stopReason=reason))
        assert normalize.failed_stop(control) == reason


def test_failed_stop_keys_on_the_stop_reason_not_the_message():
    def stream(stop: str, **extra) -> str:
        return SESSION + _end(_assistant(_text("partial"), stopReason=stop, **extra))

    assert normalize.failed_stop(stream("error")) == "error"
    assert normalize.failed_stop(stream("error", errorMessage="  ")) == "error"
    assert normalize.failed_stop(stream("aborted")) == "aborted"
    assert normalize.failed_stop(stream("stop")) is None
    assert normalize.failed_stop(STREAM) is None, "control: a successful run did not fail"
    assert normalize.failed_stop("") is None
    assert normalize.final_error(stream("error", errorMessage="  ")) is None


# Node's JSON.stringify writes these three raw inside a string, and str.splitlines() treats
# each as a line boundary; the stream's only record separator is "\n".
_RAW_SEPARATORS = pytest.mark.parametrize("sep", ["\u2028", "\u2029", "\u0085"])


def _raw_line(obj: dict) -> str:
    return json.dumps(obj, ensure_ascii=False) + "\n"


@_RAW_SEPARATORS
def test_a_raw_unicode_line_separator_does_not_split_the_final_message(sep):
    final = f"final{sep}answer"
    events = _line({"type": "message_end", "message": _assistant(_text("intermediate"))})
    events += _raw_line({"type": "message_end", "message": _assistant(_text(final))})
    assert sep in events
    assert normalize.extract_final_message(events) == final


@_RAW_SEPARATORS
def test_a_loss_before_a_final_message_holding_a_raw_separator_leaves_it_trusted(sep):
    events = "[output truncated]\n"
    events += _raw_line({"type": "message_end", "message": _assistant(_text(f"a{sep}b"))})
    assert normalize.lost_after_final_message(events) is False


def test_input_tokens_include_cache_reads_and_writes():
    """#614: input_tokens is every prompt token, so the cache counters are subsets of it."""
    stream = _end(_assistant(_text("a"), _usage(10, 5, cr=30, cw=4))) + _end(
        _assistant(_text("b"), _usage(7, 2, cr=20, cw=1))
    )
    usage, _ = normalize.parse_event_metadata(stream)
    assert usage is not None
    assert usage.input_tokens == 10 + 30 + 4 + 7 + 20 + 1
    assert usage.cached_input_tokens == 50 and usage.cache_creation_input_tokens == 5
    assert usage.total_tokens == usage.input_tokens + usage.output_tokens


def test_derived_total_counts_cache_and_zero_total_is_absent():
    """pi-ai treats a zero totalTokens as unknown (utils/estimate.js), so amicus derives it."""
    missing = _assistant(_text("x"), _usage(7, 3, cr=40, cw=2))
    del missing["usage"]["totalTokens"]
    zero = _assistant(_text("y"), _usage(7, 3, cr=40, cw=2, total=0))
    for message in (missing, zero):
        usage, _ = normalize.parse_event_metadata(_end(message))
        assert usage is not None and usage.total_tokens == 52


def test_explicit_total_wins_over_the_component_sum():
    usage, _ = normalize.parse_event_metadata(
        _end(_assistant(_text("x"), _usage(7, 3, cr=40, total=999)))
    )
    assert usage is not None and usage.total_tokens == 999


def test_a_call_missing_an_input_bucket_makes_input_and_total_unknown():
    sparse = _assistant(_text("a"), _usage(7, 3, cr=40))
    del sparse["usage"]["cacheWrite"]
    del sparse["usage"]["totalTokens"]
    full = _assistant(_text("b"), _usage(1, 1))
    usage, _ = normalize.parse_event_metadata(_end(full) + _end(sparse))
    assert usage is not None
    assert usage.input_tokens is None and usage.total_tokens is None
    assert usage.output_tokens == 4 and usage.cached_input_tokens == 40


@pytest.mark.parametrize("bad", [None, "nope", 3])
def test_a_call_without_readable_usage_makes_every_run_figure_unknown(bad):
    """#618 review: an assistant call whose usage is absent or not an object is unaccounted,
    so the run's sums would be partial."""
    counted = _assistant(_text("a"), _usage(10, 5, cr=30, cw=4))
    blind = _assistant(_text("b"))
    if bad is None:
        blind.pop("usage", None)
    else:
        blind["usage"] = bad
    for stream in (_end(counted) + _end(blind), _end(blind) + _end(counted)):
        usage, _ = normalize.parse_event_metadata(stream)
        assert usage == normalize.Usage(), stream
    # Control: the counted call alone is fully reported.
    alone, _ = normalize.parse_event_metadata(_end(counted))
    assert alone is not None and alone.input_tokens == 44 and alone.total_tokens == 49
