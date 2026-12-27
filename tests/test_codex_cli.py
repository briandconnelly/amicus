"""codex argv build, probes, and failure classification (ported from tests/test_codex.py)."""

from __future__ import annotations

import json
import tomllib

import pytest

from amicus.backends.codex import cli, contract
from amicus.backends.codex import config as cc
from amicus.schemas import instructions as ins
from amicus.sdk.conventions.preflight import FlagSupport
from amicus.sdk.core import pathalias
from amicus.sdk.core.runtime import BINARY_NOT_FOUND, TIMED_OUT, CommandRun

_ALL_FLAGS = FlagSupport(
    supported=frozenset(contract.ALWAYS_SEND_FLAGS | set(contract.HELP_GATED_FLAGS)),
    help_parsed=True,
)
_NO_MODEL = FlagSupport(supported=frozenset(contract.ALWAYS_SEND_FLAGS), help_parsed=True)
_EFFORT_KEY = contract.MODEL_REASONING_EFFORT_CONFIG_KEY
# A codex whose help declares `--effort` (0.180), one whose help only mentions it in another
# option's description, and a help probe that failed.
_DECLARES_EFFORT = FlagSupport(
    supported=_ALL_FLAGS.supported | {contract.EFFORT_FLAG},
    help_parsed=True,
    declared=_ALL_FLAGS.supported | {contract.EFFORT_FLAG},
)
_MENTIONS_EFFORT = FlagSupport(
    supported=_ALL_FLAGS.supported | {contract.EFFORT_FLAG},
    help_parsed=True,
    declared=_ALL_FLAGS.supported,
)
_UNKNOWN_HELP = FlagSupport(supported=frozenset(), help_parsed=False)


def _build(**kw):
    base = dict(
        codex_bin="/CODEX",
        cwd="/repo",
        sandbox="read-only",
        isolation="inherit",
        output_last_message_path="/TMP/last.txt",
        flag_support=_ALL_FLAGS,
    )
    base.update(kw)
    return cli.build_exec_command(**base)


def _disabled(cmd):
    return [cmd[i + 1] for i, t in enumerate(cmd) if t == contract.DISABLE_FEATURE_FLAG]


def test_build_core_and_ordering():
    cmd, dropped = _build(model="gpt-5.4")
    assert cmd[0] == "/CODEX" and cmd[1] == "exec" and "--json" in cmd
    assert cmd[cmd.index("--sandbox") + 1] == "read-only"
    assert cmd[cmd.index("--cd") + 1] == "/repo"
    assert cmd[cmd.index("--output-last-message") + 1] == "/TMP/last.txt"
    assert "--ephemeral" in cmd and cmd[cmd.index("--model") + 1] == "gpt-5.4"
    assert cmd[-1] == contract.STDIN_PROMPT and dropped == []
    assert _disabled(cmd) == ["remote_plugin", "sleep_tool", "goals", "memories", "memory_tool"]
    # The approval pin (#650) rides every model-bearing run, so even a default consult is
    # strict, and it precedes any operator token.
    pin = f"{contract.APPROVAL_POLICY_CONFIG_KEY}={contract.APPROVAL_POLICY_PINNED_VALUE}"
    assert cmd[cmd.index(pin) - 1] == "-c" and cmd.count(pin) == 1
    assert pin == 'approval_policy="never"'
    assert cmd.count(contract.STRICT_CONFIG_FLAG) == 1


@pytest.mark.parametrize("isolation", cc.VALID_ISOLATIONS)
@pytest.mark.parametrize("sandbox", contract.VALID_SANDBOXES)
def test_workspace_write_pins_exactly(sandbox, isolation):
    cmd, _ = _build(sandbox=sandbox, isolation=isolation)
    for pin in (
        "sandbox_workspace_write.network_access=false",
        "sandbox_workspace_write.writable_roots=[]",
    ):
        pairs = [i for i in range(len(cmd) - 1) if cmd[i] == "-c" and cmd[i + 1] == pin]
        assert len(pairs) == (1 if sandbox == "workspace-write" else 0)
    assert cmd.count(contract.STRICT_CONFIG_FLAG) == 1  # the approval pin arms it always
    assert 'approval_policy="never"' in cmd
    assert _disabled(cmd) == ["remote_plugin", "sleep_tool", "goals", "memories", "memory_tool"]
    if isolation == "ignore-rules":
        assert "--ignore-user-config" in cmd and "--ignore-rules" in cmd


def test_help_gating_drops_model_but_never_effort():
    cmd, dropped = _build(model="gpt-5.4", reasoning_effort="xhigh", flag_support=_NO_MODEL)
    assert "--model" not in cmd and "gpt-5.4" not in cmd and dropped == ["--model"]
    assert f'{_EFFORT_KEY}="xhigh"' in cmd


@pytest.mark.parametrize(
    ("value", "token"),
    [
        ("high", f'{_EFFORT_KEY}="high"'),
        ("", f'{_EFFORT_KEY}=""'),
        ("true", f'{_EFFORT_KEY}="true"'),
        ('"high"', f'{_EFFORT_KEY}="\\"high\\""'),
        ("high\U0001f600", f'{_EFFORT_KEY}="high\U0001f600"'),
    ],
)
def test_effort_is_toml_string_encoded_and_round_trips(value, token):
    cmd, _ = _build(reasoning_effort=value)
    assert cmd[cmd.index(token) - 1] == "-c"
    assert tomllib.loads(f"v = {token.partition('=')[2]}")["v"] == value
    assert contract.STRICT_CONFIG_FLAG in cmd


def test_developer_instructions_are_composed_once_and_encoded():
    cmd, _ = _build(developer_instructions="Focus on locking.")
    token = next(t for t in cmd if t.startswith(f"{contract.DEVELOPER_INSTRUCTIONS_CONFIG_KEY}="))
    assert cmd[cmd.index(token) - 1] == "-c"
    assert tomllib.loads(f"v = {token.partition('=')[2]}")["v"] == ins.compose("Focus on locking.")
    cmd, _ = _build(developer_instructions=None)
    assert not any(contract.DEVELOPER_INSTRUCTIONS_CONFIG_KEY in t for t in cmd)


def test_extra_args_ride_after_plugin_tokens_and_arm_strict_config():
    cmd, _ = _build(extra_args=("-c", "model_provider=x"), reasoning_effort="low")
    assert cmd.index(f'{_EFFORT_KEY}="low"') < cmd.index("model_provider=x") < cmd.index("-")
    assert all(i < cmd.index("model_provider=x") for i, t in enumerate(cmd) if t == "--disable")
    assert cmd.count(contract.STRICT_CONFIG_FLAG) == 1
    assert cmd.index('approval_policy="never"') < cmd.index("model_provider=x")


@pytest.mark.parametrize("isolation", cc.VALID_ISOLATIONS)
def test_an_operator_profile_cannot_displace_the_approval_pin(isolation):
    # The pin is a plugin token, so it precedes the operator's profile and rides whatever
    # isolation the call chose (#650).
    cmd, _ = _build(extra_args=("-p", "work"), isolation=isolation)
    assert cmd.index('approval_policy="never"') < cmd.index("-p")
    assert cmd.count(contract.STRICT_CONFIG_FLAG) == 1


def test_schema_and_skip_git_repo_check():
    cmd, _ = _build(output_schema_path="/TMP/s.json", skip_git_repo_check=True)
    assert cmd[cmd.index("--output-schema") + 1] == "/TMP/s.json" and "--skip-git-repo-check" in cmd


def test_plugin_config_keys_for_mirrors_the_builder():
    assert cli.plugin_config_keys_for(
        sandbox="read-only", reasoning_effort=None, developer_instructions=None
    ) == frozenset({contract.APPROVAL_POLICY_CONFIG_KEY, contract.WEB_SEARCH_CONFIG_KEY})
    keys = cli.plugin_config_keys_for(
        sandbox="workspace-write", reasoning_effort="high", developer_instructions="x"
    )
    assert keys == contract.PLUGIN_OWNED_CONFIG_KEYS


# --- probes -------------------------------------------------------------------------------------


def test_codex_version_and_login_status(monkeypatch):
    monkeypatch.setattr(
        cli.runtime,
        "run_sync_capture",
        lambda cmd, timeout_seconds, **k: CommandRun("codex-cli 0.153.4\n", "", 0, 1, False),
    )
    assert cli.codex_version("/CODEX") == "codex-cli 0.153.4"
    monkeypatch.setattr(
        cli.runtime,
        "run_sync_capture",
        lambda cmd, timeout_seconds, **k: CommandRun("Logged in using ChatGPT", "", 0, 1, False),
    )
    assert cli.login_status("/CODEX") == (True, "Codex reports an authenticated session (ChatGPT).")
    monkeypatch.setattr(
        cli.runtime,
        "run_sync_capture",
        lambda cmd, timeout_seconds, **k: CommandRun("", "Not logged in", 1, 1, False),
    )
    assert cli.login_status("/CODEX")[0] is False
    monkeypatch.setattr(
        cli.runtime,
        "run_sync_capture",
        lambda cmd, timeout_seconds, **k: CommandRun(
            "",
            "Error loading configuration: No such file or directory (os error 2)\nignored",
            1,
            1,
            False,
        ),
    )
    assert cli.login_status("/CODEX") == (
        None,
        "Codex login status probe failed: Error loading configuration: No such file or "
        "directory (os error 2)",
    )
    monkeypatch.setattr(
        cli.runtime,
        "run_sync_capture",
        lambda cmd, timeout_seconds, **k: CommandRun("", "", 1, 1, False),
    )
    assert cli.login_status("/CODEX") == (
        None,
        "Codex login status probe failed without diagnostic output.",
    )
    monkeypatch.setattr(
        cli.runtime,
        "run_sync_capture",
        lambda cmd, timeout_seconds, **k: CommandRun("", BINARY_NOT_FOUND, 127, 1, False),
    )
    assert cli.codex_version("/CODEX") is None and cli.login_status("/CODEX") == (None, None)


def test_version_display_bounds_and_sanitizes():
    assert cli.version_display("codex-cli 0.153.4") == "codex-cli 0.153.4"
    assert cli.version_display("0.\x07153.0") == "0.153.0"
    assert cli.version_display("\x07\x1b") is None and cli.version_display(None) is None
    long = "v" * 500
    shown = cli.version_display(long) or ""
    assert len(shown) == 200 and shown.endswith("…[truncated]")


# --- classify_failure ----------------------------------------------------------------------------


def _effort_carriers(cmd):
    by_flag = [t for t in cmd if t == contract.EFFORT_FLAG or t.startswith("--effort=")]
    by_key = [
        t for i, t in enumerate(cmd) if t.startswith(f"{_EFFORT_KEY}=") and cmd[i - 1] == "-c"
    ]
    return by_flag, by_key


def test_effort_rides_the_flag_only_where_the_help_declares_it():
    """#803: `--effort` where the installed codex declares it, and the `-c` key, which every
    supported minor reads, wherever that cannot be shown."""
    cmd, dropped = _build(reasoning_effort="high", flag_support=_DECLARES_EFFORT)
    assert _effort_carriers(cmd) == (["--effort=high"], []) and dropped == []
    # One token, ahead of any operator argument and of the stdin marker.
    cmd, _ = _build(
        reasoning_effort="high", flag_support=_DECLARES_EFFORT, extra_args=("-p", "work")
    )
    assert cmd.index("--effort=high") < cmd.index("-p") < cmd.index(contract.STDIN_PROMPT)
    for flags in (_ALL_FLAGS, _MENTIONS_EFFORT, _UNKNOWN_HELP):
        cmd, dropped = _build(reasoning_effort="high", flag_support=flags)
        assert _effort_carriers(cmd) == ([], ['model_reasoning_effort="high"']), flags
        assert dropped == []
    # No effort, no carrier.
    for flags in (_DECLARES_EFFORT, _ALL_FLAGS):
        assert _effort_carriers(_build(flag_support=flags)[0]) == ([], [])


@pytest.mark.parametrize("effort", ["--model", "-x", "a b", "--", "-c", 'q"uote', "é🙂", " "])
def test_an_effort_by_flag_is_one_token_whatever_its_value(effort):
    """clap refuses a separate value that starts with a hyphen, and the help gate reads
    tokens, so the value is attached: it can neither be read as a flag by codex nor make the
    gate drop a neighbour."""
    declares_no_model = FlagSupport(
        supported=_NO_MODEL.supported | {contract.EFFORT_FLAG},
        help_parsed=True,
        declared=_NO_MODEL.supported | {contract.EFFORT_FLAG},
    )
    cmd, dropped = _build(reasoning_effort=effort, flag_support=_DECLARES_EFFORT)
    assert _effort_carriers(cmd) == ([f"--effort={effort}"], []) and dropped == []
    # With `--model` help-gated away, the gate must not mistake an effort of `--model` for it.
    cmd, dropped = _build(reasoning_effort=effort, model="m", flag_support=declares_no_model)
    assert f"--effort={effort}" in cmd and dropped == [contract.MODEL_FLAG]
    assert cmd[-1] == contract.STDIN_PROMPT and contract.STRICT_CONFIG_FLAG in cmd
    # The key form still TOML-encodes the same value.
    cmd, _ = _build(reasoning_effort=effort, flag_support=_ALL_FLAGS)
    (token,) = _effort_carriers(cmd)[1]
    assert tomllib.loads(token)[_EFFORT_KEY] == effort


_WEB_KEY_PIN = 'web_search="disabled"'
_DECLARES_WEB_SEARCH = FlagSupport(
    supported=_ALL_FLAGS.supported | {contract.WEB_SEARCH_FLAG},
    help_parsed=True,
    declared=_ALL_FLAGS.supported | {contract.WEB_SEARCH_FLAG},
)


@pytest.mark.parametrize("isolation", cc.VALID_ISOLATIONS)
@pytest.mark.parametrize("sandbox", contract.VALID_SANDBOXES)
def test_web_search_is_pinned_off_on_every_run_by_one_carrier(sandbox, isolation):
    """#805: by `--web-search=disabled` where the help declares the flag, else by the `-c`
    key, and always ahead of anything an operator added."""
    extra = ("--enable", "web_search_request", "-p", "work")
    for flags in (_ALL_FLAGS, _NO_MODEL, _UNKNOWN_HELP, _DECLARES_EFFORT):
        cmd, dropped = _build(
            sandbox=sandbox, isolation=isolation, flag_support=flags, extra_args=extra
        )
        assert cmd.count(_WEB_KEY_PIN) == 1 and cmd[cmd.index(_WEB_KEY_PIN) - 1] == "-c"
        assert not [t for t in cmd if t.startswith(contract.WEB_SEARCH_FLAG)]
        assert cmd.index(_WEB_KEY_PIN) < cmd.index("--enable")
        assert contract.WEB_SEARCH_FLAG not in dropped
    cmd, dropped = _build(
        sandbox=sandbox, isolation=isolation, flag_support=_DECLARES_WEB_SEARCH, extra_args=extra
    )
    assert cmd.count("--web-search=disabled") == 1 and _WEB_KEY_PIN not in cmd
    assert cmd.index("--web-search=disabled") < cmd.index("--enable") and dropped == []


def test_a_retired_web_search_value_is_amicus_drift_only_when_it_is_the_pinned_one():
    def retired(value: str) -> CommandRun:
        text = f"Error: web_search = {value} is no longer supported; remove this setting\n"
        return CommandRun("", text, 1, 1, False)

    keys = cli.plugin_config_keys_for(
        sandbox="read-only", reasoning_effort=None, developer_instructions=None
    )
    assert contract.WEB_SEARCH_CONFIG_KEY in keys
    assert _classify(retired("disabled"), plugin_config_keys=keys).code == "cli_contract_changed"
    assert _classify(retired('"disabled"'), plugin_config_keys=keys).code == (
        "cli_contract_changed"
    )
    theirs = _classify(retired("live"), plugin_config_keys=keys)
    assert theirs.code == "user_config_rejected"


def test_the_effort_key_is_plugin_owned_under_either_carrier():
    keys = cli.plugin_config_keys_for(
        sandbox="read-only", reasoning_effort="high", developer_instructions=None
    )
    assert _EFFORT_KEY in keys and _EFFORT_KEY in contract.PLUGIN_OWNED_CONFIG_KEYS
    assert _EFFORT_KEY not in cli.plugin_config_keys_for(
        sandbox="read-only", reasoning_effort=None, developer_instructions=None
    )


def _classify(run, **kw):
    base = dict(
        events=None,
        extra_args=cc.ExtraArgs(),
        reasoning_effort=None,
        sanitize=None,
        # Every real run owns the approval pin (#650).
        plugin_config_keys=frozenset({contract.APPROVAL_POLICY_CONFIG_KEY}),
    )
    base.update(kw)
    return cli.classify_failure(run, **base)


def test_classify_binary_missing_and_timeout():
    assert _classify(CommandRun("", BINARY_NOT_FOUND, 127, 1, False)).code == "codex_not_found"
    out = _classify(CommandRun("", TIMED_OUT, -9, 1, True))
    assert out.code == "timeout" and out.repair is None and out.retryable is None
    out = _classify(CommandRun("", TIMED_OUT, -9, 1, True, capture_failed=True))
    assert out.code == "timeout" and out.repair is not None and "capture" in out.detail
    # Its hint says to retry the same call once, so it says temporary too (#245), and it
    # says what that retry costs.
    assert out.retryable is True
    assert out.repair.alternative.endswith("Each retry is a new paid run.")


def test_classify_auth_drift_rate_limit_and_ordering():
    assert _classify(CommandRun("", "not logged in", 1, 1, False)).code == "codex_auth_required"
    assert (
        _classify(CommandRun("", "error: unexpected argument '--zap' found", 2, 1, False)).code
        == "cli_contract_changed"
    )
    out = _classify(CommandRun("", "429 Too Many Requests, Retry-After: 5", 1, 1, False))
    assert out.code == "codex_rate_limited" and out.retry_after_ms == 5000
    out = _classify(CommandRun("", "rate limit reached", 1, 1, False))
    assert out.retry_after_ms == contract.RATE_LIMIT_DEFAULT_BACKOFF_MS
    assert (
        _classify(CommandRun("", "unauthorized; rate limit", 1, 1, False)).code
        == "codex_auth_required"
    )
    assert (
        _classify(CommandRun("", "invalid value; rate limit", 1, 1, False)).code
        == "cli_contract_changed"
    )
    assert (
        _classify(
            CommandRun("", "", 1, 1, False), events='{"type":"error","message":"401 unauthorized"}'
        ).code
        == "codex_auth_required"
    )


@pytest.mark.parametrize(
    ("stderr", "code"),
    [
        # Issue #620. These are codex-cli 0.174.0's ChatGPT-account routing messages, read from
        # the binary with `strings`: "workspace" is a ChatGPT workspace, not a checkout. Only
        # the 401 variant names a cause the caller can fix, and the auth matcher already sees
        # it; the bare message names none, so it keeps the generic fallback (ADR 0007).
        ("workspace routing discovery unauthorized (401)", "codex_auth_required"),
        ("workspace routing discovery failed", "nonzero_exit"),
        ("workspace routing discovery timed out", "nonzero_exit"),
    ],
)
def test_classify_codex_account_routing_messages(stderr, code):
    out = _classify(CommandRun("", stderr, 1, 1, False))
    assert out.code == code
    if code == "nonzero_exit":
        assert out.detail == f"codex exited 1: {stderr}"


def test_classify_usage_limit_with_401_digits_is_rate_limited_not_auth():
    # Issue #160. The event stream is codex-cli 0.154.0's, captured at a usage limit.
    message = (
        "You've hit your usage limit. Upgrade to Pro (https://chatgpt.com/explore/pro), visit "
        "https://chatgpt.com/codex/settings/usage to purchase more credits or try again at "
        "Sep 19th, 2026 8:37 AM."
    )
    events = "\n".join(
        [
            '{"type":"thread.started","thread_id":"01a0afc1-52ea-7432-babf-d6e9eeb0b7d8"}',
            '{"type":"turn.started"}',
            json.dumps({"type": "error", "message": message}),
            json.dumps({"type": "turn.failed", "error": {"message": message}}),
        ]
    )
    assert _classify(CommandRun(events, "", 1, 1, False), events=events).code == (
        "codex_rate_limited"
    )
    json_401 = '{"type":"turn.failed","error":{"status":401}}'
    assert _classify(CommandRun(json_401, "", 1, 1, False), events=json_401).code == (
        "codex_auth_required"
    )
    noisy = events + '\n{"usage":{"input_tokens":14012}}'
    assert _classify(CommandRun(noisy, "", 1, 1, False), events=noisy).code == (
        "codex_rate_limited"
    )


# #821: the reset time is best-effort. A reset phrase the grammar does not read costs the
# echo only; the code, the repair step and the absence of a delay are the ones a read phrase
# gets, so a new codex release's wording is not reconciled against the grammar.
@pytest.mark.parametrize(
    "phrase",
    [
        "try again at 2026-09-19T08:37:00Z.",
        "try again at 8 AM on Sep 19th.",
        "try again on Sep 19th, 2026.",
        "Your limit resets Saturday morning.",
        "try again at noon.",
        "",
    ],
)
@pytest.mark.parametrize("source", ["stderr", "event"])
def test_a_usage_limit_whose_reset_phrase_is_not_read_keeps_its_code_and_repair(phrase, source):
    message = f"You've hit your usage limit. {phrase}".strip()
    assert contract.parse_usage_limit_reset(message) is None, "control: the phrase is unread"
    events = json.dumps({"type": "turn.failed", "error": {"message": message}})
    run = (
        CommandRun("", message, 1, 1, False)
        if source == "stderr"
        else CommandRun(events, "", 1, 1, False)
    )
    out = _classify(run, events=None if source == "stderr" else events)
    read = _classify(CommandRun("", "usage limit; try again at 12:39 PM.", 1, 1, False))
    assert read.details == {"reason": "codex reported the limit lifts at 12:39 PM"}, "control"
    assert out.code == read.code == "codex_rate_limited"
    assert out.retry_after_ms is None and read.retry_after_ms is None
    assert out.repair is not None and read.repair is not None
    assert out.repair.next_step == read.repair.next_step == "inspect_and_retry"
    assert out.details is None
    assert "the retry delay is unknown" in out.detail
    assert "Do not automatically retry on a short timer" in (out.repair.alternative or "")


def test_classify_nonzero_generic_sanitizes_before_truncating():
    secret = "sk-" + "c" * 32
    out = _classify(CommandRun("", "x" * 290 + f" token={secret}", 1, 1, False))
    assert (
        out.code == "nonzero_exit" and secret not in out.detail and "codex exited 1" in out.detail
    )
    out = _classify(CommandRun("", "boom\x1b[31m", 1, 1, False, capture_failed=True))
    assert "\x1b" not in out.detail and "capture failed" in out.detail


@pytest.mark.parametrize("explicit_events", [False, True])
@pytest.mark.parametrize("marker", ["error", "turn.failed", None])
@pytest.mark.parametrize("prose", ["Unauthorized", "invalid value", "quota", "Retry-After: 123"])
@pytest.mark.parametrize(
    ("diagnostic", "expected", "retry_after"),
    [
        ("connection closed", "nonzero_exit", None),
        ("usage limit; Retry-After: 9", "codex_rate_limited", 9000),
        ("usage limit", "codex_rate_limited", None),
        ("unexpected argument '--zap' found", "cli_contract_changed", None),
        ("not authenticated", "codex_auth_required", None),
    ],
)
def test_classify_ignores_model_and_tool_text(
    explicit_events, marker, prose, diagnostic, expected, retry_after
):
    items = [
        {"type": "item.completed", "item": {"type": "agent_message", "text": prose}},
        {
            "type": "item.completed",
            "item": {"type": "command_execution", "aggregated_output": prose},
        },
        {"type": "item.failed", "message": prose},
    ]
    if marker:
        items.append({"type": marker, "error": {"message": diagnostic}})
    stream = "\n".join(json.dumps(item) for item in items)
    out = _classify(
        CommandRun(stream, "" if marker else diagnostic, 1, 1, False),
        events=stream if explicit_events else None,
    )
    assert out.code == expected
    assert out.retry_after_ms == retry_after


def test_classify_preserves_effort_and_extra_arg_attribution_from_error_events():
    message = "unexpected argument '--profile' found"
    stream = json.dumps({"type": "error", "message": message})
    out = _classify(
        CommandRun(stream, "", 1, 1, False),
        extra_args=cc.parse_extra_args("--profile work"),
    )
    assert out.code == "extra_args_rejected"
    nested = json.dumps(
        {
            "error": {
                "message": (
                    "[reasoning.effort] [ReasoningEffortParam] [invalid_enum_value] invalid value"
                )
            }
        }
    )
    stream = json.dumps({"type": "turn.failed", "error": {"message": nested}})
    out = _classify(CommandRun(stream, "", 1, 1, False), reasoning_effort="high")
    assert out.code == "invalid_reasoning_effort"


@pytest.mark.parametrize("explicit_events", [False, True])
@pytest.mark.parametrize("item_type", ["agent_message", "command_execution"])
def test_classify_does_not_fall_back_to_model_text_without_a_diagnostic(explicit_events, item_type):
    item = {"type": item_type}
    item["text" if item_type == "agent_message" else "aggregated_output"] = "quota discussion"
    stream = json.dumps({"type": "item.completed", "item": item})
    captured = []

    def sanitize(text):
        captured.append(text)
        return text

    out = _classify(
        CommandRun(stream, "", 1, 1, False),
        events=stream if explicit_events else None,
        sanitize=sanitize,
    )
    assert out.code == "nonzero_exit"
    assert "quota discussion" not in out.detail
    assert "item.completed" not in out.detail
    assert captured == [""]


@pytest.mark.parametrize(
    "diagnostic",
    ["connection closed", '{"type":"turn.failed","error":{"status":500}}'],
)
def test_generic_failure_retains_backend_diagnostics(diagnostic):
    out = _classify(CommandRun(diagnostic, "", 1, 1, False))
    assert out.code == "nonzero_exit"
    detail = out.detail.removeprefix("codex exited 1: ")
    if diagnostic.startswith("{"):
        assert json.loads(detail) == json.loads(diagnostic)
    else:
        assert detail == diagnostic


@pytest.mark.parametrize(
    ("stdout", "expected"),
    [
        ("not logged in", "codex_auth_required"),
        ("usage limit", "codex_rate_limited"),
        ("unexpected argument '--zap' found", "cli_contract_changed"),
        ('{"type":"turn.failed","error":{"status":401}}', "codex_auth_required"),
        ('{"type":"error","message":"HTTP/2 401"}', "codex_auth_required"),
    ],
)
def test_classify_preserves_backend_diagnostics(stdout, expected):
    assert _classify(CommandRun(stdout, "", 1, 1, False)).code == expected


def test_classify_sanitize_relativizes_worktree_paths(tmp_path):
    wt = str(tmp_path / "amicus-wt-x" / "tree")
    aliases = pathalias.path_aliases(wt)
    out = _classify(
        CommandRun("", f"fatal: cannot open {wt}/f.py", 1, 1, False),
        sanitize=lambda t: pathalias.sanitize_echo_prose(t, aliases) or "",
    )
    assert wt not in out.detail and "./f.py" in out.detail


def test_classify_effort_rejection_only_when_effort_sent():
    stderr = "[ReasoningEffortParam] [reasoning.effort] [invalid_enum_value] Invalid value: 'zz'"
    out = _classify(CommandRun("", stderr, 1, 1, False), reasoning_effort="zz")
    assert out.code == "invalid_reasoning_effort" and out.details == {"field": "reasoning_effort"}
    assert _classify(CommandRun("", stderr, 1, 1, False)).code == "cli_contract_changed"


def test_classify_attributes_drift_to_operator_extra_args_when_named():
    ea = cc.parse_extra_args("--profile work")
    out = _classify(
        CommandRun("", "error: unexpected argument '--profile' found", 2, 1, False), extra_args=ea
    )
    assert (
        out.code == "extra_args_rejected" and out.repair is not None and "--profile" in out.detail
    )
    out = _classify(
        CommandRun("", "error: unexpected argument '--sandbox' found", 2, 1, False), extra_args=ea
    )
    assert out.code == "cli_contract_changed"
    # A bare `-c` rejection stays drift when the plugin itself emitted a -c pair.
    ea = cc.parse_extra_args("-c model_provider=x")
    out = _classify(
        CommandRun("", "error: unexpected argument '-c' found", 2, 1, False),
        extra_args=ea,
        reasoning_effort="high",
    )
    assert out.code == "cli_contract_changed"
    # amicus sends `-c` on every run (#650), so codex rejecting `-c` itself is amicus's drift
    # even beside an operator `-c`; only a run that owned no `-c` could blame the operator.
    out = _classify(
        CommandRun("", "error: unexpected argument '-c' found", 2, 1, False), extra_args=ea
    )
    assert out.code == "cli_contract_changed"
    out = _classify(
        CommandRun("", "error: unexpected argument '-c' found", 2, 1, False),
        extra_args=ea,
        plugin_config_keys=frozenset(),
    )
    assert out.code == "extra_args_rejected"


def test_strict_config_attribution():
    override = (
        "Error loading config.toml: unknown configuration field `model_reasoning_effort` "
        "in -c/--config override\n"
    )
    assert _classify(CommandRun("", override, 1, 1, False)).code == "cli_contract_changed"
    op = (
        "Error loading config.toml: unknown configuration field `model_provider` "
        "in -c/--config override\n"
    )
    assert (
        _classify(
            CommandRun("", op, 1, 1, False), extra_args=cc.parse_extra_args("-c model_provider=x")
        ).code
        == "extra_args_rejected"
    )
    assert _classify(CommandRun("", op, 1, 1, False)).code == "cli_contract_changed"
    in_file = (
        "Error loading config.toml:\n/h/.codex/config.toml:3:1: unknown configuration field `zzz`\n"
    )
    out = _classify(CommandRun("", in_file + "\n401", 1, 1, False))  # beats the auth matcher
    assert (
        out.code == "user_config_rejected"
        and "zzz" in out.detail
        and "/h/.codex/config.toml:3" in out.detail
    )
    profile = (
        "Error loading config.toml:\n"
        "/h/.codex/work.config.toml:3:1: unknown configuration field `zzz`\n"
    )
    assert (
        _classify(
            CommandRun("", profile, 1, 1, False), extra_args=cc.parse_extra_args("-p work")
        ).code
        == "extra_args_rejected"
    )


def test_strict_config_attribution_0_177_wording():
    def override(key: str) -> str:
        return (
            f"Error: unknown configuration field `{key}` for -c/--config. "
            "Use a dedicated flag or set the key in config.toml.\n"
        )

    ours = override("model_reasoning_effort")
    assert _classify(CommandRun("", ours, 1, 1, False)).code == "cli_contract_changed"
    op = override("model_provider")
    ea = cc.parse_extra_args("-c model_provider=x")
    assert _classify(CommandRun("", op, 1, 1, False), extra_args=ea).code == "extra_args_rejected"


def test_strict_config_attributes_a_truncated_dotted_override_key():
    # codex names only the first unknown segment of a dotted -c key (#722).
    # Observed on 0.174.0 (first wording) and 0.177.4 (second).
    wordings = (
        "Error loading config.toml: unknown configuration field `{}` in -c/--config override\n",
        "Error: unknown configuration field `{}` for -c/--config. "
        "Use a dedicated flag or set the key in config.toml.\n",
    )
    ea = cc.parse_extra_args("-c amicus_unknown.child=1 -c tui.bogus.x=1")
    assert ea.valid
    for wording in wordings:

        def rejected(key: str, wording: str = wording) -> CommandRun:
            return CommandRun("", wording.format(key), 1, 1, False)

        for key in ("amicus_unknown", "tui.bogus", "tui"):
            assert _classify(rejected(key), extra_args=ea).code == "extra_args_rejected"
            assert _classify(rejected(key)).code == "cli_contract_changed"
        # An ancestor of a key amicus pins blames amicus even when it is also an ancestor of
        # an operator key; parse_extra_args refuses that namespace, so build one directly.
        sharing = cc.ExtraArgs(configured=True, config_keys=("sandbox_workspace_write.bogus.x",))
        assert sharing.owns_config_key("sandbox_workspace_write", ancestors=True)
        assert _classify(rejected("sandbox_workspace_write"), extra_args=sharing).code == (
            "cli_contract_changed"
        )
        # Plugin precedence is case-sensitive, as codex's key matching is.
        upper = cc.parse_extra_args("-c MODEL_REASONING_EFFORT.child=1")
        assert upper.valid
        assert _classify(rejected("MODEL_REASONING_EFFORT"), extra_args=upper).code == (
            "extra_args_rejected"
        )
        # A sibling that is not on a dot boundary is not the operator's.
        assert _classify(rejected("amicus_unknow"), extra_args=ea).code == "cli_contract_changed"


def test_retired_and_invalid_value_attribution():
    retired = "Error: approval_policy = untrusted is no longer supported; remove this setting\n"
    out = _classify(CommandRun("", retired, 1, 1, False))
    assert out.code == "user_config_rejected" and "untrusted" in out.detail
    ea = cc.parse_extra_args("-c model_provider=x -p work")
    out = _classify(
        CommandRun(
            "",
            "Error: model_provider = zz is no longer supported; remove this setting\n",
            1,
            1,
            False,
        ),
        extra_args=ea,
    )
    assert out.code == "extra_args_rejected"
    out = _classify(CommandRun("", retired, 1, 1, False), extra_args=ea)
    assert (
        out.code == "user_config_rejected" and "work" in out.detail
    )  # profile ambiguity disclosed
    invalid = (
        'Error loading config.toml: invalid type: string "yes", expected a boolean\n'
        "in `sandbox_workspace_write.network_access`\n\n"
    )
    assert _classify(CommandRun("", invalid, 1, 1, False)).code == "user_config_rejected"
    assert (
        _classify(
            CommandRun("", invalid, 1, 1, False),
            plugin_config_keys=frozenset({"sandbox_workspace_write.network_access"}),
        ).code
        == "cli_contract_changed"
    )
    assert "yes" not in _classify(CommandRun("", invalid, 1, 1, False)).detail


def test_invalid_value_attribution_holds_behind_the_0_180_effort_deprecation_warning():
    # codex 0.180 warns that `-c model_reasoning_effort` is deprecated, on stderr and ahead of
    # the config error, on every run that carries amicus's effort pin.
    warning = (
        "Warning: -c/--config for model_reasoning_effort is deprecated. Use --effort <LEVEL>.\n"
    )
    invalid = (
        "Error loading config.toml: unknown variant `loud`, expected one of `low`, `medium`, "
        "`high`\nin `model_verbosity`\n\n"
    )
    ea = cc.parse_extra_args('-c model_verbosity="loud"')
    for stderr in (invalid, warning + invalid):  # the first is the control
        run = CommandRun("", stderr, 1, 1, False)
        assert _classify(run, extra_args=ea, reasoning_effort="low").code == (
            "extra_args_rejected"
        ), stderr
        assert _classify(run, reasoning_effort="low").code == "user_config_rejected", stderr


# What codex-cli 0.152.0 and 0.179.0 print, exit 2, for the flag 0.180 added (logged out,
# 2026-12-25): what a run would meet if a help read from 0.180 outlived a downgrade.
_EFFORT_FLAG_UNKNOWN = (
    "error: unexpected argument '--effort' found\n\n"
    "  tip: to pass '--effort' as a value, use '-- --effort'\n\n"
    "Usage: codex exec [OPTIONS] [PROMPT]\n"
    "       codex exec [OPTIONS] <COMMAND> [ARGS]\n\n"
    "For more information, try '--help'.\n"
)
# What 0.180.0 prints, exit 2, for `--effort=` (the same day).
_EFFORT_FLAG_EMPTY = (
    "error: invalid value '' for '--effort <LEVEL>': reasoning_effort must not be empty\n\n"
    "For more information, try '--help'.\n"
)


def test_a_codex_that_lacks_the_effort_flag_is_contract_drift_not_the_operators():
    run = CommandRun("", _EFFORT_FLAG_UNKNOWN, 2, 1, False)
    keys = cli.plugin_config_keys_for(
        sandbox="read-only", reasoning_effort="high", developer_instructions=None
    )
    assert _classify(run, reasoning_effort="high", plugin_config_keys=keys).code == (
        "cli_contract_changed"
    )
    # An operator's own arguments do not attract the blame: codex named amicus's flag.
    ea = cc.parse_extra_args("-c model_provider=x -p work --enable some_feature")
    out = _classify(run, reasoning_effort="high", plugin_config_keys=keys, extra_args=ea)
    assert out.code == "cli_contract_changed"


def test_claps_refusal_of_an_effort_value_is_the_callers_value():
    run = CommandRun("", _EFFORT_FLAG_EMPTY, 2, 1, False)
    out = _classify(run, reasoning_effort="")
    assert out.code == "invalid_reasoning_effort"
    assert out.details == {"field": "reasoning_effort"}
    # Control: the same wording for another flag, or with no effort requested, is drift.
    other = _EFFORT_FLAG_EMPTY.replace("--effort <LEVEL>", "--verbosity <VERBOSITY>")
    assert _classify(CommandRun("", other, 2, 1, False), reasoning_effort="x").code == (
        "cli_contract_changed"
    )
    assert _classify(run).code == "cli_contract_changed"
    # clap quotes the value, which must not be read as some other failure's marker.
    for value in ("unauthorized", "not logged in", "401", "rate limit"):
        quoted_value = _EFFORT_FLAG_EMPTY.replace("''", f"'{value}'", 1)
        out = _classify(CommandRun("", quoted_value, 2, 1, False), reasoning_effort=value)
        assert out.code == "invalid_reasoning_effort", value
    auth = "Error: Not logged in. Run `codex login` or set CODEX_API_KEY.\n"
    assert _classify(CommandRun("", auth, 1, 1, False), reasoning_effort="x").code == (
        "codex_auth_required"
    )
    # stderr alone, and only as its first line: model text cannot impersonate it.
    quoted = CommandRun(
        _EFFORT_FLAG_EMPTY, "error: unknown option\n" + _EFFORT_FLAG_EMPTY, 2, 1, False
    )
    assert _classify(quoted, reasoning_effort="x").code == "cli_contract_changed"


def test_a_retired_effort_value_is_amicus_drift_only_when_it_is_the_one_requested():
    """Whichever carrier took the effort, a retired value codex names that this run did not
    ask for sits in the user's own config (#803)."""

    def retired(value: str) -> CommandRun:
        text = (
            f"Error: model_reasoning_effort = {value} is no longer supported; remove this setting\n"
        )
        return CommandRun("", text, 1, 1, False)

    keys = cli.plugin_config_keys_for(
        sandbox="read-only", reasoning_effort="high", developer_instructions=None
    )
    ours = _classify(retired("high"), reasoning_effort="high", plugin_config_keys=keys)
    assert ours.code == "cli_contract_changed"
    quoted = _classify(retired('"high"'), reasoning_effort="high", plugin_config_keys=keys)
    assert quoted.code == "cli_contract_changed"
    theirs = _classify(retired("minimal"), reasoning_effort="high", plugin_config_keys=keys)
    assert theirs.code == "user_config_rejected" and "minimal" in theirs.detail
    # With no effort requested the key was never amicus's.
    assert _classify(retired("minimal")).code == "user_config_rejected"


# codex's stderr for an invalid value in a config FILE, as 0.152.0, 0.179.0 and 0.180.0 print
# it under `--strict-config` (#804): the file, line and column, and never the key.
def _file_value(path: str) -> str:
    return (
        "Error loading config.toml:\n"
        f"{path}:3:16: unknown variant `yolo`, expected one of `read-only`, "
        "`workspace-write`, `danger-full-access`\n"
        "  |\n"
        '3 | sandbox_mode = "yolo"\n'
        "  |                ^^^^^^\n"
    )


def test_an_invalid_value_in_the_users_config_file_is_user_config_rejected():
    stderr = _file_value("/h/.codex/config.toml")
    out = _classify(CommandRun("", stderr, 1, 1, False))
    assert out.code == "user_config_rejected"
    assert "/h/.codex/config.toml:3" in out.detail
    assert "`read-only`, `workspace-write`, `danger-full-access`" in out.detail
    assert out.detail.endswith("No model call was made.")
    assert out.repair is not None and out.repair.next_step == "correct_config"
    # The value is free-form user text: it reaches neither the detail nor the repair.
    assert "yolo" not in out.detail and "yolo" not in (out.repair.alternative or "")
    typed = (
        "Error loading config.toml:\n"
        '/h/.codex/config.toml:4:18: invalid type: string "hunter2", expected a boolean\n'
        "  |\n"
        '4 | network_access = "hunter2"\n'
        "  |                  ^^^^^^^^^\n"
    )
    out = _classify(CommandRun("", typed, 1, 1, False))
    assert out.code == "user_config_rejected"
    assert "/h/.codex/config.toml:4" in out.detail and "a boolean" in out.detail
    assert "hunter2" not in out.detail
    # Control: the same message without its excerpt is a rendering nobody has observed, and
    # stays the generic failure it was before.
    bare = "\n".join(stderr.splitlines()[:2]) + "\n"
    assert _classify(CommandRun("", bare, 1, 1, False)).code == "nonzero_exit"


def test_an_invalid_value_in_an_operator_profile_file_is_extra_args_rejected():
    stderr = _file_value("/h/.codex/work.config.toml")
    ea = cc.parse_extra_args("-p work")
    out = _classify(CommandRun("", stderr, 1, 1, False), extra_args=ea)
    assert out.code == "extra_args_rejected"
    assert "work" in out.detail and "/h/.codex/work.config.toml:3" in out.detail
    assert "yolo" not in out.detail and "yolo" not in (out.repair.alternative or "")
    # A profile nobody selected is not the operator's: without the entry, and with another
    # profile selected, the file is the user's.
    assert _classify(CommandRun("", stderr, 1, 1, False)).code == "user_config_rejected"
    other = cc.parse_extra_args("-p home")
    assert _classify(CommandRun("", stderr, 1, 1, False), extra_args=other).code == (
        "user_config_rejected"
    )
    # The user's own config.toml stays the user's while a profile is selected.
    own = _file_value("/h/.codex/config.toml")
    assert _classify(CommandRun("", own, 1, 1, False), extra_args=ea).code == (
        "user_config_rejected"
    )


def test_file_value_attribution_holds_behind_the_0_180_effort_deprecation_warning():
    warning = (
        "Warning: -c/--config for model_reasoning_effort is deprecated. Use --effort <LEVEL>.\n"
    )
    stderr = _file_value("/h/.codex/config.toml")
    for text in (stderr, warning + stderr):  # the first is the control
        run = CommandRun("", text, 1, 1, False)
        assert _classify(run, reasoning_effort="low").code == "user_config_rejected", text


def test_a_diagnostic_looking_comment_in_the_excerpt_is_not_read_as_a_diagnostic():
    """The unknown-key grammar searches every line, and the file-value message ends in a line
    of the user's own file, so the anchored grammar must be tried first: otherwise a comment
    shaped like a diagnostic names the wrong problem and echoes the source line as a path."""
    stderr = (
        "Error loading config.toml:\n"
        "/home/u/.codex/config.toml:3:16: unknown variant `yolo-SECRET`, expected one of "
        "`read-only`, `workspace-write`, `danger-full-access`\n"
        "  |\n"
        '3 | sandbox_mode = "yolo-SECRET" # x:1:1: unknown configuration field `k`\n'
        "  |                ^^^^^^^^^^^^^\n"
    )
    # Control: on its own, the older grammar does take the comment for a diagnostic.
    lured = contract.parse_strict_config_rejection(stderr)
    assert lured is not None and lured.key == "k" and "SECRET" in (lured.source_path or "")
    out = _classify(CommandRun("", stderr, 1, 1, False))
    assert out.code == "user_config_rejected"
    assert "/home/u/.codex/config.toml:3" in out.detail
    told = out.detail + (out.repair.alternative if out.repair else "") + str(out.details)
    assert "SECRET" not in told and "sandbox_mode" not in told and "`k`" not in told


# What real binaries printed for amicus's own argv carrying an operator's setting flag, logged
# out in a scratch CODEX_HOME (2026-12-25). 0.152.0 and 0.179.0, exit 2, identically:
_SERVICE_TIER_UNKNOWN = (
    "error: unexpected argument '--service-tier' found\n\n"
    "  tip: to pass '--service-tier' as a value, use '-- --service-tier'\n\n"
    "Usage: codex exec [OPTIONS] [PROMPT]\n"
    "       codex exec [OPTIONS] <COMMAND> [ARGS]\n\n"
    "For more information, try '--help'.\n"
)
_VERBOSITY_UNKNOWN = (
    "error: unexpected argument '--verbosity' found\n\n"
    "  tip: a similar argument exists: '--version'\n\n"
    "Usage: codex exec [OPTIONS] [PROMPT]\n"
    "       codex exec [OPTIONS] <COMMAND> [ARGS]\n\n"
    "For more information, try '--help'.\n"
)
# 0.180.0, exit 2:
_VERBOSITY_BAD_VALUE = (
    "error: invalid value 'bogus-zzz' for '--verbosity <VERBOSITY>'\n"
    "  [possible values: low, medium, high]\n\n"
    "For more information, try '--help'.\n"
)


@pytest.mark.parametrize(
    ("raw", "stderr", "flag"),
    [
        ("--service-tier fast", _SERVICE_TIER_UNKNOWN, "--service-tier"),
        ("--verbosity=low --service-tier fast", _VERBOSITY_UNKNOWN, "--verbosity"),
        ("--verbosity bogus-zzz", _VERBOSITY_BAD_VALUE, "--verbosity"),
    ],
    ids=["flag-unknown-to-an-older-codex", "first-of-two-unknown", "value-not-listed"],
)
def test_a_rejected_setting_flag_is_the_operators_and_names_the_version(raw, stderr, flag):
    """#806: a flag only codex 0.180+ has is passed as the operator wrote it, and its
    rejection names the flag and says where the flag exists. It is never dropped."""
    ea = cc.parse_extra_args(raw)
    cmd, _ = _build(extra_args=ea.tokens)
    assert flag in cmd and cmd.index(flag) < cmd.index(contract.STDIN_PROMPT)
    out = _classify(CommandRun("", stderr, 2, 1, False), extra_args=ea)
    assert out.code == "extra_args_rejected"
    assert f"({flag})" in out.detail and "bogus-zzz" not in out.detail
    assert out.repair is not None
    assert f"{flag} is a codex 0.180+ flag" in out.repair.alternative
    assert "bogus-zzz" not in out.repair.alternative
    # Control: the same stderr with no operator arguments is amicus's own contract drift, and
    # with only a `-c` key the version hint is absent.
    assert _classify(CommandRun("", stderr, 2, 1, False)).code == "cli_contract_changed"
    other = cc.parse_extra_args("-c model_provider=x --enable some_feature")
    drift = CommandRun("", "error: unexpected argument '--enable' found\n", 2, 1, False)
    named = _classify(drift, extra_args=other)
    assert named.code == "extra_args_rejected" and named.repair is not None
    assert "0.180" not in named.repair.alternative


def test_a_setting_flag_clap_only_suggests_is_not_blamed():
    """clap names flags it merely suggests. Only the line saying what it refused counts."""
    stderr = (
        "error: unexpected argument '--version' found\n\n"
        "  tip: a similar argument exists: '--verbosity'\n\n"
        "Usage: codex exec [OPTIONS] [PROMPT]\n"
    )
    ea = cc.parse_extra_args("--verbosity low")
    assert _classify(CommandRun("", stderr, 2, 1, False), extra_args=ea).code == (
        "cli_contract_changed"
    )
    # Control: the observed refusal of that same flag is the operator's.
    out = _classify(CommandRun("", _VERBOSITY_UNKNOWN, 2, 1, False), extra_args=ea)
    assert out.code == "extra_args_rejected"
    # A flag named by a later line, or by stdout, is not a refusal of it either.
    later = (
        "error: unexpected argument '--frobnicate' found\n"
        "error: unexpected argument '--verbosity' found\n"
    )
    assert _classify(CommandRun("", later, 2, 1, False), extra_args=ea).code == (
        "cli_contract_changed"
    )


@pytest.mark.parametrize(
    "tail",
    [": verbosity must be one of low, medium, high", " \r", ": unauthorized \t"],
    ids=["value-parser-reason", "trailing-whitespace", "reason-that-spells-another-failure"],
)
def test_a_refused_setting_value_is_the_operators_whatever_follows_it_on_the_line(tail):
    """No codex was seen to print these for a flag the variable admits; 0.180.0 prints the
    first shape for an empty `--effort`. The reason is never read or repeated."""
    first, rest = _VERBOSITY_BAD_VALUE.split("\n", 1)
    ea = cc.parse_extra_args("--verbosity bogus-zzz")
    out = _classify(CommandRun("", f"{first}{tail}\n{rest}", 2, 1, False), extra_args=ea)
    assert out.code == "extra_args_rejected" and "(--verbosity)" in out.detail
    told = out.detail + (out.repair.alternative if out.repair else "")
    assert "bogus-zzz" not in told and "unauthorized" not in told and "must be one" not in told
    # A reason that names another configured flag does not move the blame onto it.
    both = cc.parse_extra_args("--verbosity bogus-zzz --service-tier fast")
    named = f"{first}: invalid for '--service-tier <TIER>': incompatible setting"
    out = _classify(CommandRun("", f"{named}\n{rest}", 2, 1, False), extra_args=both)
    assert out.code == "extra_args_rejected"
    assert "(--verbosity)" in out.detail and "--service-tier" not in out.detail
    # A VALUE that spells a second refusal, before a reason, leaves the line saying two
    # things: neither flag is blamed, whichever way round the value puts them.
    for line in (
        first.replace("bogus-zzz", "x' for '--service-tier <TIER>") + ": some reason",
        first.replace("bogus-zzz", "x' for '--service-tier <TIER>': y") + ": some reason",
    ):
        vague = _classify(CommandRun("", f"{line}\n{rest}", 2, 1, False), extra_args=both)
        assert vague.code != "extra_args_rejected", line
    # Nor is either blamed where a REASON ends as a refusal of the other would: the line
    # reads as that flag's refusal with no reason just as well, whatever trails it.
    for trail in ("", " ", " \t\r"):
        line = f"{first}: invalid value 'x' for '--service-tier <TIER>'{trail}"
        vague = _classify(CommandRun("", f"{line}\n{rest}", 2, 1, False), extra_args=both)
        assert vague.code != "extra_args_rejected", repr(trail)
    # Control: a value that spells another flag, with no reason anywhere, still ends at the
    # flag clap refused, and that one is blamed.
    line = first.replace("bogus-zzz", "x' for '--service-tier <TIER>")
    plain = _classify(CommandRun("", f"{line}\n{rest}", 2, 1, False), extra_args=both)
    assert plain.code == "extra_args_rejected"
    assert "(--verbosity)" in plain.detail and "--service-tier" not in plain.detail
    # Control: text after the closing quote that is not a reason is not this refusal.
    odd = CommandRun("", f"{first} and more\n{rest}", 2, 1, False)
    assert _classify(odd, extra_args=ea).code != "extra_args_rejected"


@pytest.mark.parametrize("value", ["unauthorized", "not-logged-in", "401", "rate_limit"])
def test_a_refused_setting_value_is_never_read_as_another_failure(value):
    """clap quotes the operator's value, which can spell an auth or rate-limit marker."""
    stderr = _VERBOSITY_BAD_VALUE.replace("bogus-zzz", value)
    ea = cc.parse_extra_args(f"--verbosity {value}")
    out = _classify(CommandRun("", stderr, 2, 1, False), extra_args=ea)
    assert out.code == "extra_args_rejected" and "--verbosity" in out.detail
    told = out.detail + (out.repair.alternative if out.repair else "")
    assert value not in told
    # Control: a real auth failure with the same operator setting is still one.
    auth = CommandRun(
        "", "Error: Not logged in. Run `codex login` or set CODEX_API_KEY.\n", 1, 1, False
    )
    assert _classify(auth, extra_args=ea).code == "codex_auth_required"


def test_an_unrecognised_diagnostic_does_not_repeat_a_setting_value():
    """No released codex was seen to print this; the fallback passes stderr on, so the
    operator's values are masked in it whatever codex says."""
    ea = cc.parse_extra_args("--service-tier marker123 --verbosity=low -c model_provider=x")
    assert ea.setting_values() == ("marker123", "low")
    run = CommandRun(
        "", "error: unsupported service tier marker123 (not marker1234)\n", 1, 1, False
    )
    out = _classify(run, extra_args=ea)
    assert out.code == "nonzero_exit"
    assert "marker123 " not in out.detail and "<value>" in out.detail
    assert "marker1234" in out.detail, "only the whole value is masked"
    # Through a delegate's sanitizer too, and with nothing to mask the text is untouched.
    assert "marker123 " not in _classify(run, extra_args=ea, sanitize=lambda t: t).detail
    assert "marker123 (" in _classify(run).detail
    assert cc.ExtraArgs().setting_values() == ()
    # A value that ends in a space, quoted at the end of the text, where a trim would have
    # taken the space before the mask looked for it; and quoted without it.
    spaced = cc.parse_extra_args("--service-tier 'marker123 '")
    assert spaced.setting_values() == ("marker123 ", "marker123")
    for text in ("error: unsupported service tier marker123 \n", "error: tier marker123\n"):
        out = _classify(CommandRun("", text, 1, 1, False), extra_args=spaced)
        assert out.code == "nonzero_exit" and "marker123" not in out.detail, text


def test_a_rejected_approval_pin_is_amicus_drift_but_a_retired_user_value_is_not():
    # #650: approval_policy is plugin-owned on every run, but amicus only ever sends "never".
    pinned = cli.plugin_config_keys_for(
        sandbox="read-only", reasoning_effort=None, developer_instructions=None
    )
    retired = "Error: approval_policy = untrusted is no longer supported; remove this setting\n"
    out = _classify(CommandRun("", retired, 1, 1, False), plugin_config_keys=pinned)
    assert out.code == "user_config_rejected" and "untrusted" in out.detail
    ours = "Error: approval_policy = never is no longer supported; remove this setting\n"
    out = _classify(CommandRun("", ours, 1, 1, False), plugin_config_keys=pinned)
    assert out.code == "cli_contract_changed"
    invalid = (
        "Error loading config.toml: unknown variant `never`, expected one of `a`, `b`\n"
        "in `approval_policy`\n\n"
    )
    out = _classify(CommandRun("", invalid, 1, 1, False), plugin_config_keys=pinned)
    assert out.code == "cli_contract_changed"


def test_a_policy_checked_model_is_never_dropped_by_the_help_gate():
    """#547: with deny rules active the worker must send the checked selector even when its
    own help probe says --model is absent, so the CLI fails rather than runs its default."""
    cmd, dropped = _build(model="gpt-5.4", flag_support=_NO_MODEL, require_model_flag=True)
    assert cmd[cmd.index(contract.MODEL_FLAG) + 1] == "gpt-5.4" and dropped == []
    cmd, _ = _build(flag_support=_NO_MODEL, require_model_flag=True)
    assert contract.MODEL_FLAG not in cmd
