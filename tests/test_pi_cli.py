"""pi argv, child environment, free probes and the failure classifier."""

from __future__ import annotations

import json

import pytest

from amicus.backends.pi import cli, contract
from amicus.sdk.core.runtime import BINARY_NOT_FOUND, CommandRun


def _argv(**kw):
    base = dict(pi_bin="/PI", read_only=True, model="openrouter/m", thinking=None)
    base.update(kw)
    return cli.build_exec_command(**base)


def test_read_only_argv():
    argv = _argv()
    assert argv[0] == "/PI"
    assert argv[1 : 1 + len(contract.RUN_FLAGS)] == list(contract.RUN_FLAGS)
    assert argv[argv.index("--tools") + 1] == "read,grep,find,ls"
    assert argv[argv.index("--system-prompt") + 1] == contract.PI_SYSTEM_PROMPT
    assert argv[argv.index("--append-system-prompt") + 1] == ""
    assert argv[argv.index("--model") + 1] == "openrouter/m"
    assert "--thinking" not in argv and "--no-session" in argv and "--no-approve" in argv


def test_write_argv_has_bash_and_thinking():
    argv = _argv(read_only=False, thinking="high")
    assert argv[argv.index("--tools") + 1] == "read,bash,edit,write,grep,find,ls"
    assert argv[argv.index("--thinking") + 1] == "high"


def test_run_env_sets_and_drops():
    base = {"PI_CODING_AGENT_SESSION_DIR": "/x", "OPENROUTER_API_KEY": "k"}
    env = cli.build_run_env(base)
    assert env["PI_TELEMETRY"] == "0" and env["PI_SKIP_VERSION_CHECK"] == "1"
    assert "PI_CODING_AGENT_SESSION_DIR" not in env
    assert env["OPENROUTER_API_KEY"] == "k"
    assert "PI_TELEMETRY" not in base and "PI_CODING_AGENT_SESSION_DIR" in base


def _probe(monkeypatch, *, stdout="", stderr="", exit_code=0, timed_out=False, missing=False):
    calls: list[list[str]] = []

    def fake(cmd, **kw):
        calls.append(list(cmd))
        if missing:
            return CommandRun("", BINARY_NOT_FOUND, 127, 1, False)
        return CommandRun(stdout, stderr, exit_code, 1, timed_out)

    monkeypatch.setattr(cli.runtime, "run_sync_capture", fake)
    return calls


def test_version_probe(monkeypatch):
    _probe(monkeypatch, stdout="1.5.0\n")
    assert cli.pi_version("/PI") == "1.5.0"
    _probe(monkeypatch, missing=True)
    assert cli.pi_version("/PI") is None
    _probe(monkeypatch, stdout="1.5.0", exit_code=1)
    assert cli.pi_version("/PI") is None
    assert cli.version_display("1.5.0\x1b[0m") == "1.5.0"
    assert cli.version_display(None) is None


_R = '{"status":"ready","provider":"openrouter","authType":"oauth"}'
_NR = '{"status":"not_ready","provider":"anthropic","reason":"credentials_not_configured"}'
_UNRES = '{"status":"invalid","provider":"nosuch/zzz-model","reason":"invalid_state"}'
_INV = '{"status":"invalid","provider":"openrouter","reason":"invalid_state"}'


@pytest.mark.parametrize(
    ("kw", "expected"),
    [
        (dict(stdout=_R), "ready"),
        (dict(stdout=_NR, exit_code=1), "not_ready"),
        (dict(stdout=_UNRES, exit_code=2), "unresolved"),
        (dict(stdout=_INV, exit_code=2), "not_ready"),
        (dict(stdout='{"status":"weird"}'), "unknown"),
        (dict(stdout="[1]"), "unknown"),
        (dict(stderr="kaboom", exit_code=1), "unknown"),
        (dict(stdout="garbage", exit_code=0), "unknown"),
        (dict(timed_out=True, exit_code=-1), "unknown"),
        (dict(missing=True), "missing"),
    ],
)
def test_auth_status_maps_every_outcome(monkeypatch, kw, expected):
    calls = _probe(monkeypatch, **kw)
    assert cli.auth_status("/PI", "nosuch/zzz-model") == expected
    argv = calls[0]
    assert argv == ["/PI", *contract.AUTH_CHECK_ARGS, "--model", "nosuch/zzz-model"]
    assert "--credentials" not in argv


@pytest.mark.parametrize("model", [None, ""])
def test_auth_status_without_model_spawns_nothing(monkeypatch, model):
    calls = _probe(monkeypatch, stdout='{"status":"ready"}')
    assert cli.auth_status("/PI", model) == "unknown"
    assert calls == []


# --- classification ------------------------------------------------------------------------


def _run(stdout="", stderr="", exit_code=1, timed_out=False, missing=False):
    if missing:
        return CommandRun("", BINARY_NOT_FOUND, 127, 1, False)
    return CommandRun(stdout, stderr, exit_code, 12, timed_out)


def _classify(run, **kw):
    base = dict(error_message=None, sanitize=None)
    base.update(kw)
    return cli.classify_failure(run, **base)


def test_classifier_reads_the_exit_zero_error_message():
    f = _classify(_run(exit_code=0), error_message="401 Unauthorized")
    assert f.code == "pi_auth_required"


def test_binary_missing_and_timeout():
    assert _classify(_run(missing=True)).code == "pi_not_found"
    assert _classify(_run(timed_out=True, exit_code=-1)).code == "timeout"


@pytest.mark.parametrize("stop", ["error", "aborted"])
def test_an_exit_zero_stop_is_worded_as_the_stop_reason(stop):
    """An exit-0 failure is pi's stop reason, not an exit status: "pi exited 0" next to a
    failure reads as a contradiction."""
    bare = _classify(_run(exit_code=0), stop_reason=stop)
    assert bare.code == "nonzero_exit"
    assert bare.detail == (
        f"pi stopped with reason {stop!r} and wrote no error message and nothing to stderr."
    )
    said = _classify(_run(exit_code=0), stop_reason=stop, error_message="upstream exploded")
    assert said.detail == f"pi stopped with reason {stop!r}: upstream exploded"


def test_a_nonzero_exit_keeps_the_exit_status_wording():
    f = _classify(_run(exit_code=2), stop_reason="error", error_message="upstream exploded")
    assert f.detail == "pi exited 2: upstream exploded"


def test_drift_beats_auth():
    f = _classify(_run(stderr="Error: Unknown option: --x 401 unauthorized"))
    assert f.code == "cli_contract_changed"


def test_rate_limit_uses_parsed_and_default_backoff():
    f = _classify(_run(exit_code=0), error_message="429 retry-after: 2s")
    assert f.code == "pi_rate_limited" and f.retry_after_ms == 2000
    g = _classify(_run(exit_code=0), error_message="429 Too Many Requests")
    assert g.retry_after_ms == contract.RATE_LIMIT_DEFAULT_BACKOFF_MS


def test_invalid_model():
    f = _classify(_run(exit_code=0), error_message='Model "x/y" not found')
    assert f.code == "invalid_model" and f.details == {"field": "model"}
    assert f.repair is not None and f.repair.tool == "amicus_models"


_RESERVATION_402 = (
    '402: {"message":"This request requires more credits, or fewer max_tokens. You requested '
    "up to 942104 tokens, but can only afford 454814. To increase, visit "
    'https://openrouter.ai/settings/credits and add more credits","code":402}'
)


def test_an_output_reservation_402_is_not_retryable_and_names_both_remedies():
    """#542: pi reserves the model's whole output limit, and OpenRouter refuses a request
    whose worst case exceeds the balance; an identical retry can never succeed."""
    f = _classify(_run(exit_code=0), stop_reason="error", error_message=_RESERVATION_402)
    assert f.code == "nonzero_exit" and f.retryable is False
    assert "942104" in f.detail and "454814" in f.detail
    assert f.details == {
        "field": "model",
        "reason": "requested up to 942104 output tokens; the balance covers 454814",
    }
    assert f.repair is not None and f.repair.next_step == "correct_config"
    assert "models.json" in (f.repair.alternative or "")
    assert "maxTokens" in (f.repair.alternative or "")


def test_an_output_reservation_402_without_figures_still_classifies():
    f = _classify(
        _run(exit_code=0),
        stop_reason="error",
        error_message="402: This request requires more credits, or fewer max_tokens.",
    )
    assert f.retryable is False and f.details == {"field": "model"}


@pytest.mark.parametrize("affordable", ["429", "401", "1429"])
def test_an_output_reservation_402_beats_the_generic_signatures(affordable):
    """Copilot review of #543: the figures can hold a rate-limit or auth status."""
    message = _RESERVATION_402.replace("454814", affordable)
    f = _classify(_run(exit_code=0), stop_reason="error", error_message=message)
    assert f.code == "nonzero_exit" and f.retryable is False and f.retry_after_ms is None
    assert f.details is not None and f.details["reason"].endswith(f"covers {affordable}")


def test_an_output_reservation_402_detail_is_still_sanitized():
    secret = "sk-" + "c" * 32
    f = _classify(_run(stderr=f"{_RESERVATION_402} token={secret}", exit_code=1))
    assert f.retryable is False and secret not in f.detail and "pi exited 1" in f.detail


def test_the_reservation_repair_names_the_agent_dir_override():
    f = _classify(_run(exit_code=0), stop_reason="error", error_message=_RESERVATION_402)
    assert f.repair is not None and "$PI_CODING_AGENT_DIR" in (f.repair.alternative or "")


def test_another_402_stays_generic():
    f = _classify(_run(exit_code=0), stop_reason="error", error_message="402 Payment Required")
    assert f.code == "nonzero_exit" and f.retryable is None and f.repair is None


_BODILESS_404 = "404 status code (no body)"
_REGION_MISSING = "Region is missing"


def test_a_bodiless_provider_404_is_not_retryable_and_names_the_remedies():
    f = _classify(_run(exit_code=0), stop_reason="error", error_message=_BODILESS_404)
    assert f.code == "nonzero_exit" and f.retryable is False
    assert f.details == {"reason": "the provider answered 404 with no body"}
    assert f.repair is not None and f.repair.next_step == "correct_config"
    assert "amicus_models" in (f.repair.alternative or "")
    assert "models.json" in (f.repair.alternative or "")


def test_a_missing_provider_region_is_not_retryable_and_names_the_setting():
    f = _classify(_run(stderr=_REGION_MISSING, exit_code=1))
    assert f.code == "nonzero_exit" and f.retryable is False
    assert f.details == {"reason": "the provider client has no region configured"}
    assert f.repair is not None and f.repair.next_step == "correct_config"
    assert "AWS_REGION" in (f.repair.alternative or "")


@pytest.mark.parametrize("text", [f"Error: {_BODILESS_404}", f"Error: {_REGION_MISSING}."])
def test_a_provider_config_signature_with_an_error_prefix_still_classifies(text):
    f = _classify(_run(stderr=text, exit_code=1))
    assert f.code == "nonzero_exit" and f.retryable is False
    assert f.repair is not None and f.repair.next_step == "correct_config"


@pytest.mark.parametrize(
    "text",
    [
        "503 upstream unavailable: cached error was 404 status code (no body)",
        "validation failed: Region is missing from the response payload",
    ],
)
def test_a_provider_config_signature_inside_other_text_stays_generic(text):
    f = _classify(_run(stderr=text, exit_code=1))
    assert f.code == "nonzero_exit" and f.retryable is None and f.repair is None


def test_a_404_with_a_body_stays_generic():
    f = _classify(_run(stderr="404 Not Found: no such route", exit_code=1))
    assert f.code == "nonzero_exit" and f.retryable is None and f.repair is None


@pytest.mark.parametrize(
    ("extra", "code"),
    [("429 Too Many Requests", "pi_rate_limited"), ("401 Unauthorized", "pi_auth_required")],
)
def test_an_existing_signature_beats_the_bodiless_404(extra, code):
    assert _classify(_run(stderr=f"{extra}\n{_BODILESS_404}", exit_code=1)).code == code


@pytest.mark.parametrize("text", [_BODILESS_404, _REGION_MISSING])
def test_provider_config_text_on_stdout_is_never_read(text):
    f = _classify(_run(stdout=_echo_stream(text), stderr="boom", exit_code=1))
    assert f.code == "nonzero_exit" and f.retryable is None and f.repair is None
    assert text not in f.detail


@pytest.mark.parametrize("text", [_BODILESS_404, _REGION_MISSING])
def test_a_provider_config_detail_is_still_sanitized(text):
    secret = "sk-" + "c" * 32
    f = _classify(_run(stderr=f"{text}\ntoken={secret}", exit_code=1))
    assert f.retryable is False and secret not in f.detail and "pi exited 1" in f.detail


@pytest.mark.parametrize(
    ("text", "key", "value"),
    [
        (_BODILESS_404, "reason", "the provider answered 404 with no body"),
        (_REGION_MISSING, "reason", "the provider client has no region configured"),
    ],
)
def test_a_provider_config_failure_renders_as_a_non_temporary_envelope(text, key, value):
    from tests.support import fakeplugin

    from amicus import errors
    from amicus.schemas.envelope import Meta

    failure = _classify(_run(exit_code=0), stop_reason="error", error_message=text)
    err = errors.render_failure(fakeplugin.make_plugin("pi"), failure, Meta())["error"]
    assert err["code"] == "nonzero_exit" and err["temporary"] is False
    assert err["repair"]["next_step"] == "correct_config"
    assert err["details"][key] == value


def test_generic_detail_is_sanitized_before_the_cut():
    secret = "sk-" + "c" * 32
    f = _classify(_run(stderr=f"boom token={secret}", exit_code=3))
    assert f.code == "nonzero_exit" and secret not in f.detail and "pi exited 3" in f.detail
    straddling = "x" * 280 + f" token={secret}"
    g = _classify(_run(stderr=straddling, exit_code=2))
    assert "sk-cccc" not in g.detail and secret not in g.detail and len(g.detail) <= 320
    h = _classify(
        _run(stderr="failed at /wt/abc/src/a.py", exit_code=2),
        sanitize=lambda t: t.replace("/wt/abc/", "./"),
    )
    assert "/wt/abc" not in h.detail and "./src/a.py" in h.detail
    assert _classify(_run(stderr="\x1b[31mred\x1b[0m", exit_code=2)).detail.endswith("red")
    assert _classify(_run(exit_code=2), error_message="oops").detail.endswith("oops")


def _echo_stream(user_text: str) -> str:
    """A `--mode json` stdout whose user message echoes `user_text`, as pi's stream does."""
    user = {"role": "user", "content": [{"type": "text", "text": user_text}]}
    return '{"type":"session","id":"s"}\n' + json.dumps({"type": "message_end", "message": user})


@pytest.mark.parametrize(
    "prompt",
    [
        "SENTINEL: why does this return 401 Unauthorized?",
        "SENTINEL: we got 429 Too Many Requests, rate limit hit",
        'SENTINEL: pi said Model "a/b" not found',
        "SENTINEL: error: unknown option --x",
        "SENTINEL: This request requires more credits, or fewer max_tokens.",
    ],
)
def test_the_echoed_stream_is_never_read(prompt):
    """stdout is the event stream, which echoes the prompt: it must neither drive the
    classification nor reach the detail (rule 18)."""
    f = _classify(_run(stdout=_echo_stream(prompt), exit_code=1))
    assert f.code == "nonzero_exit" and "SENTINEL" not in f.detail
    assert f.detail.startswith("pi exited 1: ") and f.retryable is None


def test_drift_on_stderr_is_still_contract_drift():
    run = _run(stdout=_echo_stream("SENTINEL"), stderr="Error: Unknown option: --tools")
    assert _classify(run).code == "cli_contract_changed"


def test_auth_on_stderr_is_still_auth_required():
    run = _run(stdout=_echo_stream("SENTINEL"), stderr="401 Unauthorized")
    assert _classify(run).code == "pi_auth_required"


def test_an_output_reservation_402_renders_as_a_non_temporary_envelope():
    """The wire, not just the classifier: `retryable=False` must reach `temporary`."""
    from tests.support import fakeplugin

    from amicus import errors
    from amicus.schemas.envelope import Meta

    failure = _classify(_run(exit_code=0), stop_reason="error", error_message=_RESERVATION_402)
    err = errors.render_failure(fakeplugin.make_plugin("pi"), failure, Meta())["error"]
    assert err["code"] == "nonzero_exit" and err["temporary"] is False
    assert err["repair"]["next_step"] == "correct_config"
    assert "maxTokens" in err["repair"]["alternative"]
    assert err["details"]["field"] == "model"


# --- a provider's model-not-found (#613) ---------------------------------------------------

_LITELLM_404 = (
    '404: {"message":"litellm.NotFoundError: NotFoundError: Hosted_vllmException - \\n\\n'
    "LiteLLM: model group 'org/some-model' failed with the error above. No fallback was "
    'attempted.","type":"invalid_request_error","param":null,"code":"404"}'
)
_OPENAI_404 = (
    '404 {"error":{"message":"The model `gpt-gone` does not exist or you do not have access '
    'to it.","type":"invalid_request_error","param":null,"code":"model_not_found"}}'
)


@pytest.mark.parametrize(
    "text",
    [
        _LITELLM_404,
        _OPENAI_404,
        "Error: 404 litellm.NotFoundError: x. model group 'a/b' failed",
        _LITELLM_404.replace("org/some-model", "org/model-401-429"),
    ],
)
def test_a_provider_model_not_found_is_invalid_model(text):
    f = _classify(_run(exit_code=0), stop_reason="error", error_message=text)
    assert f.code == "invalid_model"
    assert f.details == {"field": "model", "reason": cli.PROVIDER_MODEL_NOT_FOUND_REASON}
    assert f.repair is not None and f.repair.tool == "amicus_models"
    assert f.detail.startswith("pi stopped with reason 'error': ")


@pytest.mark.parametrize(
    "text",
    [
        # LiteLLM's router suffix rides on any routed failure, not only a missing model.
        '500: {"message":"litellm.InternalServerError: boom\\n\\nLiteLLM: model group '
        '\'org/m\' failed with the error above.","code":"500"}',
        # A 404 that names no model.
        "404 Not Found: no such route",
        '404: {"message":"litellm.NotFoundError: route /v2/x not found","code":"404"}',
        # The suffix without the leading 404.
        "litellm.NotFoundError: x. model group 'a/b' failed",
    ],
)
def test_other_404s_and_router_failures_stay_generic(text):
    assert _classify(_run(stderr=text, exit_code=1)).code == "nonzero_exit"


def test_a_route_404_with_the_router_suffix_stays_generic():
    text = (
        '404: {"message":"litellm.NotFoundError: route /v2/x not found. LiteLLM: model group '
        '\'org/m\' failed with the error above.","code":"404"}'
    )
    assert _classify(_run(stderr=text, exit_code=1)).code == "nonzero_exit"


def test_a_404_and_a_router_suffix_from_different_inputs_do_not_combine():
    stderr = '404: {"message":"litellm.NotFoundError: route /v2/x not found","code":"404"}'
    stream = (
        '500: {"message":"litellm.InternalServerError: boom\\n\\nLiteLLM: model group '
        '\'org/m\' failed with the error above.","code":"500"}'
    )
    f = _classify(_run(stderr=stderr, exit_code=0), stop_reason="error", error_message=stream)
    assert f.code == "nonzero_exit"


def test_the_bodiless_404_keeps_its_provider_config_repair():
    f = _classify(_run(stderr=_BODILESS_404, exit_code=1))
    assert f.code == "nonzero_exit" and f.repair is not None
    assert f.repair.next_step == "correct_config"


@pytest.mark.parametrize("text", [_LITELLM_404, _OPENAI_404])
def test_a_provider_model_not_found_on_stdout_is_never_read(text):
    f = _classify(_run(stdout=_echo_stream(f"SENTINEL {text}"), stderr="boom", exit_code=1))
    assert f.code == "nonzero_exit" and "SENTINEL" not in f.detail


def test_genuine_auth_and_rate_limit_still_win_without_a_model_body():
    assert _classify(_run(stderr="401 Unauthorized", exit_code=1)).code == "pi_auth_required"
    assert _classify(_run(stderr="429 Too Many Requests", exit_code=1)).code == "pi_rate_limited"


def test_a_provider_model_not_found_renders_as_a_non_temporary_envelope():
    from tests.support import fakeplugin

    from amicus import errors
    from amicus.schemas.envelope import Meta

    failure = _classify(_run(exit_code=0), stop_reason="error", error_message=_LITELLM_404)
    err = errors.render_failure(fakeplugin.make_plugin("pi"), failure, Meta())["error"]
    assert err["code"] == "invalid_model" and err["temporary"] is False
    assert err["repair"]["tool"] == "amicus_models"
    assert err["details"]["reason"] == cli.PROVIDER_MODEL_NOT_FOUND_REASON


# Sanitized shape of the Gemini spend-cap error observed in #759.
_GEMINI_SPEND_CAP_429 = (
    '429: {"error": {"code": 429, "message": "Your project has exceeded its monthly spending '
    'cap. Please go to AI Studio to manage your project spend cap.", '
    '"status": "RESOURCE_EXHAUSTED"}}'
)


def test_a_spending_cap_429_is_not_a_temporary_rate_limit():
    """#759: a spent provider budget arrives as a 429, but no backoff resets it."""
    f = _classify(_run(exit_code=0), stop_reason="error", error_message=_GEMINI_SPEND_CAP_429)
    assert f.code == "nonzero_exit" and f.retryable is False
    assert f.retry_after_ms is None
    assert "monthly spending cap" in f.detail
    assert f.details == {"field": "model", "reason": cli.SPEND_EXHAUSTED_REASON}
    assert f.repair is not None and f.repair.next_step == "correct_config"
    assert "do not retry automatically" in (f.repair.alternative or "")


@pytest.mark.parametrize(
    "message",
    [
        '429: {"error": {"code": "insufficient_quota", "message": "You exceeded your quota."}}',
        "400: Your credit balance is too low to access the API.",
        "402: Insufficient credits on this account.",
        "429: billing_hard_limit_reached",
        "429: Your spending cap has been reached.",
        "429: Too many requests. Your project has exceeded its monthly spending cap.",
    ],
)
def test_other_spent_budget_wordings_are_not_retryable(message):
    f = _classify(_run(exit_code=0), stop_reason="error", error_message=message)
    assert f.code == "nonzero_exit" and f.retryable is False and f.retry_after_ms is None


@pytest.mark.parametrize(
    "message",
    [
        "429: Quota exceeded for metric: generate_content_requests per minute. "
        '"status": "RESOURCE_EXHAUSTED"',
        "429 Too Many Requests",
        "429 Too Many Requests. Retry after: 30s. Your spending cap has not been reached.",
        "429: Too many requests. Manage your project spend cap in AI Studio.",
        "429 Too Many Requests. You have not exceeded your monthly spending cap.",
        "429 Too Many Requests. No spending cap has been reached.",
        "429 Too Many Requests. You haven't exceeded your monthly spending cap.",
        "429 Too Many Requests. You have not yet exceeded your monthly spending cap.",
        "429 Too Many Requests. No monthly spending cap has been reached.",
    ],
)
def test_short_term_throttling_stays_a_rate_limit(message):
    """#759: RESOURCE_EXHAUSTED and "quota exceeded" alone still mean throttling."""
    f = _classify(_run(exit_code=0), stop_reason="error", error_message=message)
    assert f.code == "pi_rate_limited" and f.retry_after_ms is not None


@pytest.mark.parametrize(
    "tail",
    [
        "Your spending cap has not been reached.",
        "You haven't exceeded your monthly spending cap.",
        "You have not yet exceeded your monthly spending cap.",
        "No monthly spending cap has been reached.",
    ],
)
def test_a_throttle_that_mentions_a_cap_keeps_its_stated_backoff(tail):
    f = _classify(
        _run(exit_code=0),
        stop_reason="error",
        error_message=f"429 Too Many Requests. Retry after: 30s. {tail}",
    )
    assert f.code == "pi_rate_limited" and f.retry_after_ms == 30_000
