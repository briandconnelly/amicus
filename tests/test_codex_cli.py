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
    assert _disabled(cmd) == ["remote_plugin", "sleep_tool", "goals"]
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
    assert _disabled(cmd) == ["remote_plugin", "sleep_tool", "goals"]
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
    ) == frozenset({contract.APPROVAL_POLICY_CONFIG_KEY})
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
