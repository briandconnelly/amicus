"""Tolerant JSONL/last-message parsing (ported from codex-in-claude tests/test_normalize.py)."""

from __future__ import annotations

import json

from amicus.backends.codex import normalize


def test_parse_event_metadata_usage_session_and_cached_tokens():
    events = "\n".join(
        [
            '{"type":"session.created","session_id":"sess-123"}',
            '{"type":"token_count","usage":{"input_tokens":100,"output_tokens":20,"cached_input_tokens":80}}',
            "not json",
            "",
        ]
    )
    usage, session_id = normalize.parse_event_metadata(events)
    assert session_id == "sess-123"
    assert usage is not None
    assert (usage.input_tokens, usage.output_tokens, usage.cached_input_tokens) == (100, 20, 80)
    assert usage.total_tokens == 120  # derived: input + output, cached is a subset of input


def test_explicit_total_wins_and_partial_usage_has_no_total():
    usage, _ = normalize.parse_event_metadata(
        '{"type":"token_count","usage":{"input_tokens":100,"output_tokens":20,"total_tokens":999}}'
    )
    assert usage is not None and usage.total_tokens == 999
    usage, _ = normalize.parse_event_metadata('{"type":"token_count","usage":{"input_tokens":100}}')
    assert usage is not None and usage.total_tokens is None


def test_nested_session_and_empty_stream():
    assert normalize.parse_event_metadata('{"type":"x","msg":{"thread_id":"t-9"}}')[1] == "t-9"
    assert normalize.parse_event_metadata("") == (None, None)


def test_replacement_bearing_session_ids_are_rejected_not_published():
    lossy = '{"thread_id":"01a05a8d-x�y"}'
    assert normalize.parse_event_metadata(lossy)[1] is None
    assert normalize.parse_event_metadata('{"msg":{"thread_id":"a�b"}}')[1] is None
    later = lossy + '\n{"thread_id":"01a05a8d-e1d9-75f2-99b8-d2549f463b71"}'
    assert normalize.parse_event_metadata(later)[1] == "01a05a8d-e1d9-75f2-99b8-d2549f463b71"


def test_parse_and_classify_structured():
    assert normalize.parse_structured('{"summary":"ok"}') == {"summary": "ok"}
    assert normalize.parse_structured('```json\n{"summary":"ok"}\n```') == {"summary": "ok"}
    assert normalize.parse_structured('"just a string"') is None
    assert normalize.parse_structured(None) is None
    assert normalize.classify_structured('{"summary":"ok"}') == ("ok", {"summary": "ok"})
    assert normalize.classify_structured("") == ("invalid_json", None)
    assert normalize.classify_structured("prose") == ("invalid_json", None)
    for scalar in ("[1]", "42", "null", "true"):
        assert normalize.classify_structured(scalar) == ("schema_violation", None)


def test_extract_error_message_unwraps_nested_json():
    assert (
        normalize.extract_error_message('{"type":"turn.failed","error":{"message":"boom"}}')
        == "boom"
    )
    inner = json.dumps({"error": {"message": "bad schema"}})
    assert (
        normalize.extract_error_message('{"type":"error","message":' + json.dumps(inner) + "}")
        == "bad schema"
    )
    assert normalize.extract_error_message('{"type":"turn.completed"}') is None


def test_failure_diagnostics_filters_non_errors_and_partial_lines():
    failure = {"type": "turn.failed", "error": {"status": 401}}
    stream = "\n".join(
        [
            '{"type":"item.completed","item":{"text":"Unauthorized"}}',
            '{"type":"item.failed","message":"quota"}',
            '{"type":null,"message":"not authenticated"}',
            '{"type":"error","message":"connection closed"}',
            json.dumps(failure),
            '{"type":"item.completed","item":{"text":"not logged in',
            "invalid value",
        ]
    )
    diagnostics = normalize.failure_diagnostics(stream)
    assert [json.loads(line) for line in diagnostics.splitlines()] == [
        {"type": "error", "message": "connection closed"},
        failure,
    ]
    assert normalize.extract_error_message(stream) == "connection closed"


def test_failure_diagnostics_does_not_fall_back_when_events_have_no_error():
    assert normalize.failure_diagnostics('{"type":"future.event","text":"quota"}') == ""
    assert normalize.failure_diagnostics("not authenticated") == "not authenticated"


def test_parse_structured_refuses_a_repeated_key_instead_of_keeping_the_last():
    # #51: ExecResult.structured feeds consult_result directly, so the codex parser must
    # refuse the object the shared classifier refuses rather than deliver the collapsed one.
    text = '{"summary":"s","findings":[{"title":"t"}],"findings":[]}'
    assert normalize.parse_structured(text) is None
    assert normalize.classify_structured(text) == ("invalid_json", None)


def test_a_raw_unicode_line_separator_inside_an_event_does_not_split_it():
    # serde_json writes U+2028, U+2029 and U+0085 raw inside a string, and str.splitlines()
    # treats each as a line boundary; the stream's only record separator is "\n".
    for sep in ("\u2028", "\u2029", "\u0085"):
        event = {"type": "session.created", "session_id": "sess-123", "note": f"a{sep}b"}
        events = json.dumps(event, ensure_ascii=False) + "\n"
        assert sep in events
        assert normalize.parse_event_metadata(events)[1] == "sess-123"


def test_a_labelled_warning_item_is_never_a_failure():
    """codex 0.178 labels a warning `severity: "warning"` on the `error` item type it already
    used. The item text is codex-cli 0.179.0's, read from a run against a loopback fake."""
    warning = (
        '{"type":"item.completed","item":{"id":"item_0","type":"error","message":"Model metadata '
        "for `gpt-reserve` not found. Defaulting to fallback metadata; this can degrade "
        'performance and cause issues.","severity":"warning"}}'
    )
    failed = '{"type":"turn.failed","error":{"message":"probe failure"}}'
    assert normalize.extract_error_message(warning) is None
    assert normalize.failure_diagnostics(warning) == ""
    assert normalize.extract_error_message(f"{failed}\n{warning}") == "probe failure"
    assert "Model metadata" not in normalize.failure_diagnostics(f"{warning}\n{failed}")
