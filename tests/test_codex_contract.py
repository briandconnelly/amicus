"""The Codex CLI contract: grammars, signatures and the pontonier contract object.

Ported from codex-in-claude `tests/test_cli_contract.py` behaviour; every stderr sample
below is the sibling's captured phrasing."""

from __future__ import annotations

import pytest

from amicus.backends.codex import contract as c
from amicus.sdk.testing import conformance


def test_contract_passes_pontonier_checks_and_names_the_amicus_namespace():
    assert conformance.check_contract(c.CONTRACT) == []
    assert c.CONTRACT.backend_id == "codex"
    assert c.CONTRACT.env_prefix == "AMICUS_CODEX_"
    assert c.CONTRACT.supported_features == frozenset(
        {"adversarial_review", "delegate", "usage_accounting"}
    )
    assert c.CONTRACT.effort_validation == "shape_only"
    assert c.CONTRACT.exec_argv_prefix == ("exec",)
    assert "--sandbox" in c.CONTRACT.always_send_flags
    assert c.CONTRACT.help_gated_flags == ("--model",)


def test_forbidden_phrases_exclude_sibling_names_but_ban_the_mechanisms_amicus_lacks():
    assert "applies the diff to your working tree" in c.FORBIDDEN_SURFACE_PHRASES
    assert "--dangerously-bypass" in c.FORBIDDEN_SURFACE_PHRASES
    for text in (c.CONTRACT.readonly_honesty_statement, c.CONTRACT.implicit_context_disclosure):
        assert "codex exec" not in text  # amicus's own union ban (tests/test_surface_honesty.py)


def test_disabled_features_are_ordered_and_always_send():
    assert c.MODEL_RUN_DISABLED_FEATURES == (
        "remote_plugin",
        "sleep_tool",
        "goals",
        "memories",
        "memory_tool",
    )
    assert c.DISABLE_FEATURE_FLAG in c.ALWAYS_SEND_FLAGS
    assert c.STRICT_CONFIG_FLAG in c.ALWAYS_SEND_FLAGS
    assert not set(c.ALWAYS_SEND_FLAGS) & set(c.HELP_GATED_FLAGS)


def test_memories_and_web_search_are_disclosed_as_pinned_off():
    """#805: the pins are stated where the implicit context and the egress are disclosed."""
    from amicus.backends import codex as codex_plugin

    assert c.MEMORIES_FACT in c.IMPLICIT_CONTEXT_DISCLOSURE
    assert c.CONTRACT.implicit_context_disclosure.endswith(c.MEMORIES_FACT)
    assert c.WEB_SEARCH_FACT in codex_plugin.EGRESS
    assert c.MEMORIES_FEATURE in c.MODEL_RUN_DISABLED_FEATURES
    assert c.WEB_SEARCH_CONFIG_KEY in c.PLUGIN_OWNED_CONFIG_KEYS
    # codex's own name for the key's replacement flag, as 0.180.0 printed it.
    assert c.OVERRIDE_DEPRECATION_WARNING_FLAGS[c.WEB_SEARCH_CONFIG_KEY].startswith(
        c.WEB_SEARCH_FLAG
    )


def test_plugin_owned_config_keys_are_the_six_pins():
    assert (
        frozenset(
            {
                "approval_policy",
                "model_reasoning_effort",
                "web_search",
                "sandbox_workspace_write.network_access",
                "sandbox_workspace_write.writable_roots",
                "developer_instructions",
            }
        )
        == c.PLUGIN_OWNED_CONFIG_KEYS
    )


def test_strict_config_override_grammar():
    text = (
        "Error loading config.toml: unknown configuration field `model_reasoning_effort` "
        "in -c/--config override\n"
    )
    got = c.parse_strict_config_rejection(text)
    assert got == c.StrictConfigRejection(origin="override", key="model_reasoning_effort")


def test_strict_config_override_grammar_0_177():
    text = (
        "Error: unknown configuration field `model_reasoning_effort` for -c/--config. "
        "Use a dedicated flag or set the key in config.toml.\n"
    )
    got = c.parse_strict_config_rejection(text)
    assert got == c.StrictConfigRejection(origin="override", key="model_reasoning_effort")


def test_strict_config_file_grammar():
    text = (
        "Error loading config.toml:\n"
        "/home/u/.codex/config.toml:12:3: unknown configuration field `sandbox_mode_x`\n"
    )
    got = c.parse_strict_config_rejection(text)
    assert got is not None
    assert (got.origin, got.key, got.source_path, got.line) == (
        "file",
        "sandbox_mode_x",
        "/home/u/.codex/config.toml",
        12,
    )


@pytest.mark.parametrize(
    "text",
    [
        None,
        "",
        "Error: something else",
        (
            "quoted: 'Error loading config.toml: unknown configuration field `k` "
            "in -c/--config override' trailing"
        ),
        (
            "quoted: 'Error: unknown configuration field `k` for -c/--config. "
            "Use a dedicated flag or set the key in config.toml.' trailing"
        ),
        # A hybrid of the two wordings is neither.
        "Error loading config.toml: unknown configuration field `k` for -c/--config.\n",
        "Error: unknown configuration field `k` in -c/--config override\n",
    ],
)
def test_strict_config_grammar_rejects_non_matches(text):
    assert c.parse_strict_config_rejection(text) is None


def test_retired_setting_grammar_is_exact():
    text = "Error: approval_policy = untrusted is no longer supported; remove this setting\n"
    assert c.parse_unsupported_config_setting(text) == c.UnsupportedConfigSetting(
        key="approval_policy", value="untrusted"
    )
    # A prefix match must not steal the classification.
    assert (
        c.parse_unsupported_config_setting(
            'Error: token = "401 unauthorized is no longer supported" please login\n'
        )
        is None
    )


def test_invalid_value_grammar_both_forms():
    variant = (
        "Error loading config.toml: unknown variant `yolo`, expected one of `a`, `b`\n"
        "in `approval_policy`\n\n"
    )
    got = c.parse_invalid_config_value(variant)
    assert got == c.InvalidConfigValue(
        key="approval_policy", kind="unknown_variant", expected="`a`, `b`"
    )
    typed = (
        'Error loading config.toml: invalid type: string "yes", expected a boolean\n'
        "in `sandbox_workspace_write.network_access`\n\n"
    )
    got = c.parse_invalid_config_value(typed)
    assert got == c.InvalidConfigValue(
        key="sandbox_workspace_write.network_access", kind="invalid_type", expected="a boolean"
    )
    assert c.parse_invalid_config_value("prefix " + typed) is None


# What codex-cli 0.180.0 printed, one stderr line per key, when each migrating key arrived as
# `-c` (logged out, 2026-12-25). `model` is registered upstream with no flag and prints none.
_OVERRIDE_DEPRECATION_WARNINGS_0_180 = (
    "Warning: -c/--config for web_search is deprecated. Use --web-search <MODE>.\n",
    "Warning: -c/--config for approvals_reviewer is deprecated. "
    "Use --approvals-reviewer <VALUE>.\n",
    "Warning: -c/--config for agents.enabled is deprecated. Use --subagents or --no-subagents.\n",
    "Warning: -c/--config for model_verbosity is deprecated. Use --verbosity <VALUE>.\n",
    "Warning: -c/--config for model_reasoning_summary is deprecated. "
    "Use --reasoning-summary <VALUE>.\n",
    "Warning: -c/--config for service_tier is deprecated. Use --service-tier <TIER>.\n",
    "Warning: -c/--config for model_reasoning_effort is deprecated. Use --effort <LEVEL>.\n",
    "Warning: -c/--config for memories.use_memories is deprecated. "
    "Use --read-memories or --no-read-memories.\n",
)


def test_override_deprecation_warnings_are_stripped_only_from_the_head():
    error = "Error: Not logged in. Run `codex login` or set CODEX_API_KEY.\n"
    for warning in _OVERRIDE_DEPRECATION_WARNINGS_0_180:
        assert c.strip_override_deprecation_warnings(warning + error) == error, warning
    stacked = "".join(_OVERRIDE_DEPRECATION_WARNINGS_0_180)
    assert c.strip_override_deprecation_warnings(stacked + error) == error
    assert c.strip_override_deprecation_warnings(stacked) == ""
    # Control: text with no such line comes back untouched, as does None.
    assert c.strip_override_deprecation_warnings(error) == error
    assert c.strip_override_deprecation_warnings(None) is None
    effort = _OVERRIDE_DEPRECATION_WARNINGS_0_180[6]
    # Only whole lines at the head: a warning after other text, or another warning, stays.
    assert c.strip_override_deprecation_warnings(error + effort) == error + effort
    for other in (
        "warning: x\n",
        "Warning: something else is deprecated. Use --effort <LEVEL>.\n",
        "Warning: -c/--config for model_reasoning_effort is deprecated.\n",
        " " + effort,
        # Only the eight observed lines: a reworded flag, a key that never printed one, and
        # one key's line carrying another's flag are all a wording nobody has seen.
        "Warning: -c/--config for model_reasoning_effort is deprecated. Use --new-effort <V>.\n",
        "Warning: -c/--config for model_reasoning_effort is deprecated. Use --verbosity <VALUE>.\n",
        "Warning: -c/--config for model is deprecated. Use --model <MODEL>.\n",
        "Warning: -c/--config for some_new_key is deprecated. Use --some-new-flag.\n",
    ):
        assert c.strip_override_deprecation_warnings(other + error) == other + error, other
    # An observed line ahead of an unseen one: the observed one goes and the rest stays.
    unseen = (
        "Warning: -c/--config for model_reasoning_effort is deprecated. Use --new-effort <V>.\n"
    )
    assert c.strip_override_deprecation_warnings(effort + unseen + error) == unseen + error


def test_invalid_value_grammar_reads_past_the_0_180_override_deprecation_warnings():
    # codex 0.180 prints the warning ahead of the config error, so the two-line message is no
    # longer the whole of stderr on a run that carries the effort pin.
    invalid = (
        "Error loading config.toml: unknown variant `yolo`, expected one of `read-only`, "
        "`workspace-write`, `danger-full-access`\nin `sandbox_mode`\n\n"
    )
    expected = c.parse_invalid_config_value(invalid)
    assert expected is not None and expected.key == "sandbox_mode"  # the control
    effort, verbosity = (
        _OVERRIDE_DEPRECATION_WARNINGS_0_180[6],
        _OVERRIDE_DEPRECATION_WARNINGS_0_180[3],
    )
    assert c.parse_invalid_config_value(effort + invalid) == expected
    assert c.parse_invalid_config_value(verbosity + effort + invalid) == expected
    # The message must still be everything else on stderr.
    assert c.parse_invalid_config_value("warning: x\n" + invalid) is None
    assert c.parse_invalid_config_value(effort + "prefix " + invalid) is None
    assert c.parse_invalid_config_value(effort + invalid + effort) is None


# What codex-cli 0.152.0, 0.179.0 and 0.180.0 each printed, exit 1, under `--strict-config` with
# the setting in a scratch config.toml (logged out, 2026-12-25). The file form names the
# file, line and column and never the key (#804).
_FILE_VARIANT = (
    "Error loading config.toml:\n"
    "/h/.codex/config.toml:1:16: unknown variant `yolo`, expected one of `read-only`, "
    "`workspace-write`, `danger-full-access`\n"
    "  |\n"
    '1 | sandbox_mode = "yolo"\n'
    "  |                ^^^^^^\n"
)
_FILE_TYPED = (
    "Error loading config.toml:\n"
    '/h/.codex/config.toml:4:18: invalid type: string "yes", expected a boolean\n'
    "  |\n"
    '4 | network_access = "yes"\n'
    "  |                  ^^^^^\n"
)
_FILE_UNIT = (
    "Error loading config.toml:\n"
    "/h/.codex/work.config.toml:1:16: invalid type: unit variant, expected string only\n"
    "  |\n"
    "1 | sandbox_mode = 5\n"
    "  |                ^\n"
)


def test_invalid_file_value_grammar_reads_every_observed_form():
    assert c.parse_invalid_config_file_value(_FILE_VARIANT) == c.InvalidConfigFileValue(
        source_path="/h/.codex/config.toml",
        line=1,
        kind="unknown_variant",
        expected="`read-only`, `workspace-write`, `danger-full-access`",
    )
    assert c.parse_invalid_config_file_value(_FILE_TYPED) == c.InvalidConfigFileValue(
        source_path="/h/.codex/config.toml", line=4, kind="invalid_type", expected="a boolean"
    )
    assert c.parse_invalid_config_file_value(_FILE_UNIT) == c.InvalidConfigFileValue(
        source_path="/h/.codex/work.config.toml",
        line=1,
        kind="invalid_type",
        expected="string only",
    )
    # The offending value is consumed and never captured, on either line that carries it.
    for text in (_FILE_VARIANT, _FILE_TYPED):
        got = c.parse_invalid_config_file_value(text)
        assert got is not None
        assert "yolo" not in repr(got) and "yes" not in repr(got)


def test_invalid_file_value_grammar_does_not_capture_a_value_that_imitates_the_message():
    # A value holding codex's own separator cannot move the capture onto user text.
    sneaky = (
        "Error loading config.toml:\n"
        '/h/.codex/config.toml:1:10: invalid type: string "a, expected SECRET", '
        "expected a boolean\n"
        "  |\n"
        '1 | flag = "a, expected SECRET"\n'
        "  |        ^^^^^^^^^^^^^^^^^^^^\n"
    )
    got = c.parse_invalid_config_file_value(sneaky)
    assert got is not None and got.expected == "a boolean"
    assert "SECRET" not in repr(got)


def test_invalid_file_value_grammar_reads_past_the_0_180_override_deprecation_warnings():
    expected = c.parse_invalid_config_file_value(_FILE_VARIANT)
    assert expected is not None  # the control
    effort = _OVERRIDE_DEPRECATION_WARNINGS_0_180[6]
    assert c.parse_invalid_config_file_value(effort + _FILE_VARIANT) == expected
    assert c.parse_invalid_config_file_value("warning: x\n" + _FILE_VARIANT) is None
    assert c.parse_invalid_config_file_value(effort + _FILE_VARIANT + effort) is None


@pytest.mark.parametrize(
    "text",
    [
        None,
        "",
        "prefix " + _FILE_VARIANT,
        _FILE_VARIANT + "trailing\n",
        # The `-c` override form is the other parser's.
        "Error loading config.toml: unknown variant `yolo`, expected one of `a`, `b`\n"
        "in `sandbox_mode`\n",
        # An unknown KEY in a file is parse_strict_config_rejection's.
        "Error loading config.toml:\n/h/.codex/config.toml:1:1: unknown configuration field `k`\n",
        # No excerpt, a different line number in the excerpt, and no caret line: each is a
        # rendering nobody has observed.
        "\n".join(_FILE_VARIANT.splitlines()[:2]) + "\n",
        _FILE_VARIANT.replace("1 | sandbox_mode", "2 | sandbox_mode"),
        "\n".join(_FILE_VARIANT.splitlines()[:4]) + "\n",
        # A message with no location is not the file form.
        _FILE_VARIANT.replace("/h/.codex/config.toml:1:16: ", ""),
    ],
)
def test_invalid_file_value_grammar_rejects_non_matches(text):
    assert c.parse_invalid_config_file_value(text) is None


def test_the_invalid_value_grammars_do_not_overlap():
    override = (
        "Error loading config.toml: unknown variant `yolo`, expected one of `a`, `b`\n"
        "in `sandbox_mode`\n"
    )
    assert c.parse_invalid_config_value(override) is not None  # the control
    assert c.parse_invalid_config_value(_FILE_VARIANT) is None
    assert c.parse_strict_config_rejection(_FILE_VARIANT) is None
    assert c.parse_strict_config_rejection(_FILE_TYPED) is None


def test_signature_predicates():
    assert c.is_contract_drift("error: unexpected argument '--zap' found")
    assert c.is_contract_drift("Error: Unknown feature flag: remote_plugin")
    assert not c.is_contract_drift("all good")
    assert c.is_auth_failure("HTTP 401 Unauthorized")
    assert c.is_rate_limited("Too Many Requests") and c.is_rate_limited("status 429")
    assert not c.is_rate_limited("file429.py")
    # codex-cli's own capacity and overload texts (#302), and a tokio runtime error from the
    # same binary that a bare "at capacity" would have misread as one.
    assert c.is_rate_limited("Selected model is at capacity. Please try a different model.")
    assert c.is_rate_limited("Server overloaded; retry later.")
    assert not c.is_rate_limited("timer is at capacity and cannot create a new entry")
    assert c.is_model_at_capacity("selected model is at capacity")
    assert not c.is_model_at_capacity("Server overloaded; retry later.")
    assert c.is_reasoning_effort_rejection("[reasoning.effort] [ReasoningEffortParam] bad")
    assert not c.is_reasoning_effort_rejection("reasoning.effort ReasoningEffortParam")


# Issue #160: the digits 401 inside a token count or an id must not read as "not
# authenticated"; only an HTTP-status 401 or codex's own auth phrasings may.
_USAGE_LIMIT_MESSAGE = (
    "You've hit your usage limit. Upgrade to Pro (https://chatgpt.com/explore/pro), visit "
    "https://chatgpt.com/codex/settings/usage to purchase more credits or try again at "
    "Sep 19th, 2026 8:37 AM."
)


@pytest.mark.parametrize(
    "text",
    [
        '{"usage":{"input_tokens":14012}}',
        "request_id=a401bc",
        "You have hit your usage limit (14010 tokens)",
        "trace 7f-401-9c",
        "src/app.py:401: warning",
        '{"input_tokens":401}',
        '{"status":4012}',
        "status401; usage limit",
        "http401",
        "run codex loginhelper; usage limit",
        _USAGE_LIMIT_MESSAGE,
    ],
)
def test_auth_failure_ignores_401_digits_outside_an_http_status(text):
    assert not c.is_auth_failure(text)


@pytest.mark.parametrize(
    "text",
    [
        "HTTP 401 Unauthorized",
        "unexpected status 401: {}",
        "unexpected status 401 Unauthorized: token expired",
        "http/1.1 401",
        "status code: 401",
        '{"type":"error","message":"401 unauthorized"}',
        '{"status":401}',
        '{"error": {"status_code": 401}}',
        "Not logged in",
        "HTTP/1.1 401",
        "run codex login.",
        "not authenticated; please run `codex login`",
        "Your access token could not be refreshed. Please log out and sign in again.",
        "Your authentication session could not be refreshed automatically. Please log out "
        "and sign in again.",
    ],
)
def test_auth_failure_matches_http_401_and_codex_auth_phrasings(text):
    assert c.is_auth_failure(text)


def test_declared_auth_signatures_agree_with_the_predicate():
    compiled = c.CONTRACT.failure_signatures.compiled()["auth"]
    for text in ("unexpected status 401: {}", "Not logged in", "request_id=a401bc"):
        assert any(p.search(text) for p in compiled) is c.is_auth_failure(text)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Retry-After: 5", 5000),
        ("try again in 12 seconds", 12000),
        ("retry after 0s", 0),
        ("retry after 5 minutes", None),
        ("Retry-After: Wed, 21 Oct 2026 07:28:00 GMT", None),
        ("nothing", None),
    ],
)
def test_parse_retry_after_ms(text, expected):
    assert c.parse_retry_after_ms(text) == expected


def test_static_catalog_and_version_pins():
    # Pinned exactly (the catalog codex-cli 0.177.4 was served on 2026-12-13, priority order) so
    # a removal or reorder fails.
    assert c.KNOWN_MODEL_SLUGS == (
        "gpt-6.3-astra",
        "gpt-6.2-sol",
        "gpt-6.2-astra",
        "gpt-reserve",
        "gpt-6.1-terra",
        "gpt-6.1-sol",
        "gpt-6-astra",
        "gpt-6-sol",
        "gpt-6-luna",
        "gpt-5.6-sol",
        "gpt-5.6-terra",
        "gpt-5.6-luna",
        "codex-auto-review",
    )
    assert all(c.MODEL_SLUG_PATTERN.match(s) for s in c.KNOWN_MODEL_SLUGS)
    assert c.MODEL_SLUG_PATTERN.match("gpt-5.4-mini")
    assert not c.MODEL_SLUG_PATTERN.match("-bad")
    assert {
        (0, 153),
        (0, 154),
        (0, 155),
        (0, 156),
        (0, 157),
        (0, 158),
        (0, 159),
        (0, 160),
        (0, 161),
        (0, 162),
        (0, 163),
        (0, 164),
        (0, 165),
    } <= c.SUPPORTED_VERSIONS
    assert c.RATE_LIMIT_DEFAULT_BACKOFF_MS == 60_000


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # codex-cli 0.154.0's two observed shapes (2026-09-17): date+time and time only.
        (
            "You've hit your usage limit. Upgrade to Pro (https://chatgpt.com/explore/pro), "
            "visit https://chatgpt.com/codex/settings/usage to purchase more credits or try "
            "again at Sep 19th, 2026 8:37 AM.",
            "Sep 19th, 2026 8:37 AM",
        ),
        ("usage limit ... or try again at 12:39 PM.", "12:39 PM"),
        ("usage limit; try again at 12:39 PM", "12:39 PM"),
        ("usage limit; try again at 12:39 PM\nmore", "12:39 PM"),
        # Diagnostics carry the raw JSON event line, so the phrase ends in `."}}`.
        ('{"type":"error","message":"usage limit or try again at 12:39 PM."}', "12:39 PM"),
        (
            '{"error":{"message":"usage limit; try again at Sep 19th, 2026 8:37 AM."}}',
            "Sep 19th, 2026 8:37 AM",
        ),
        # A zone, when codex ever prints one, is kept with the phrase.
        ("usage limit; try again at 12:39 PM UTC.", "12:39 PM UTC"),
        ("usage limit; try again at Sep 19th, 2026 8:37 AM PDT.", "Sep 19th, 2026 8:37 AM PDT"),
        ("usage limit; try again at 08:37 +02:00.", "08:37 +02:00"),
        # Relative delays, plain limits and non-clock wording carry no reset phrase.
        ("usage limit; try again in 5 seconds", None),
        ("usage limit reached", None),
        ("usage limit; try again at noon.", None),
        ("usage limit; try again at tomorrow morning.", None),
        ("usage limit; try again at " + "x" * 500 + ".", None),
        ("rate limit; retry-after 9", None),
        (None, None),
    ],
)
def test_parse_usage_limit_reset(text, expected):
    reset = c.parse_usage_limit_reset(text)
    assert (reset.when if reset else None) == expected
    if reset is not None:
        assert len(reset.when) <= c.USAGE_LIMIT_RESET_MAX_CHARS


@pytest.mark.parametrize(
    ("text", "zone_stated"),
    [
        ("try again at 12:39 PM.", False),
        ("try again at Sep 19th, 2026 8:37 AM.", False),
        ("try again at 12:39 PM UTC.", True),
        ("try again at 12:39 PM GMT", True),
        ("try again at 08:37 +02:00.", True),
    ],
)
def test_parse_usage_limit_reset_reports_whether_a_zone_was_stated(text, zone_stated):
    reset = c.parse_usage_limit_reset(text)
    assert reset is not None and reset.zone_stated is zone_stated


def test_parse_usage_limit_reset_is_sanitized():
    reset = c.parse_usage_limit_reset("try again at 1:00\x1b[31m PM.")
    assert reset is not None and "\x1b" not in reset.when


def _codex_captures():
    from pathlib import Path

    root = Path(__file__).parent.parent / "docs" / "codex-help"
    return sorted(p for p in root.iterdir() if p.is_dir())


def test_every_flag_the_contract_always_sends_is_declared_in_every_committed_capture():
    """The evidence rule kimi and claude already had (#188): a flag amicus sends without
    asking `--help` first must appear in each capture taken of `codex exec --help`. It is
    checked as a declared option, since a flag named only in another option's prose would
    keep a substring match passing after codex dropped it."""
    import re

    captures = _codex_captures()
    assert captures, "no codex help capture is committed; scripts/check_backend_compat.py --write"
    declared_row = re.compile(r"^\s+(?:-\w, )?(--[a-z][\w-]*)", re.MULTILINE)
    for capture in captures:
        text = (capture / "codex-help.txt").read_text()
        declared = set(declared_row.findall(text))
        # Control: the parse finds options at all, and rejects a flag codex never had.
        assert "--sandbox" in declared and "--amicus-no-such-flag" not in declared
        missing = sorted(c.ALWAYS_SEND_FLAGS - declared)
        assert missing == [], f"{capture.name}: {missing}"
        version = (capture / "codex-version.txt").read_text().strip()
        assert version == capture.name
        major, minor, _patch = version.split(".")
        assert (int(major), int(minor)) in c.SUPPORTED_VERSIONS, (
            f"a capture exists for {version}, which the contract does not support"
        )


def test_server_down_fallback_recipe_disables_every_model_run_feature():
    """The skill's direct-CLI fallback says its flags come from MODEL_RUN_DISABLED_FEATURES;
    keep the two from drifting (#222 added goals to one and not, until now, the other)."""
    from pathlib import Path

    recipe = (
        Path(__file__).parent.parent
        / "skills/collaborating-with-amicus/references/server-down-fallback.md"
    ).read_text()
    command = recipe.split("```sh", 1)[1].split("```", 1)[0]
    disabled = [
        line.split()[1] for line in command.splitlines() if line.strip().startswith("--disable ")
    ]
    assert "remote_plugin" in disabled, "control: the parse finds the recipe's disables"
    assert disabled == list(c.MODEL_RUN_DISABLED_FEATURES)


def test_server_down_fallback_recipe_carries_the_approval_pin():
    """#673: the fallback recipe sends the same approval pin, under --strict-config, that
    every paid codex run sends (#650), since from 0.174.0 `codex exec` no longer forces never."""
    import itertools
    import shlex
    from pathlib import Path

    recipe = (
        Path(__file__).parent.parent
        / "skills/collaborating-with-amicus/references/server-down-fallback.md"
    ).read_text()
    command = recipe.split("```sh", 1)[1].split("```", 1)[0]
    tokens = shlex.split(command.replace("\\\n", " "))
    assert "--sandbox" in tokens, "control: the parse finds the recipe's flags"
    pin = f"{c.APPROVAL_POLICY_CONFIG_KEY}={c.APPROVAL_POLICY_PINNED_VALUE}"
    pairs = list(itertools.pairwise(tokens))
    assert ("-c", pin) in pairs
    assert c.STRICT_CONFIG_FLAG in tokens
    assert tokens[-1] == c.STDIN_PROMPT
