"""AMICUS_CODEX_* namespace, extra-args allowlist, and the codex argv policy helpers."""

from __future__ import annotations

import pytest

from amicus.backends.codex import config as cc
from amicus.backends.codex import contract


def test_load_config_defaults(clean_env):
    cfg = cc.load_config({})
    assert cfg.bin_override is None
    assert cfg.model is None and cfg.reasoning_effort is None
    assert cfg.isolation == "inherit"
    assert cfg.extra_args.configured is False and cfg.extra_args.valid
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
    } <= cfg.supported_versions
    assert cfg.warnings == () and cfg.errors == ()


def test_load_config_reports_a_retired_name_and_never_reads_it(clean_env):
    """#176: the CODEX_IN_CLAUDE_* names are tombstones since 0.4.0."""
    names = {v.name: v for v in cc.ENV.vars}
    assert all(v.legacy == () for v in names.values())
    assert names["AMICUS_CODEX_BIN"].removed == ("CODEX_IN_CLAUDE_CODEX_BIN",)
    assert names["AMICUS_CODEX_EXTRA_ARGS"].removed == ("CODEX_IN_CLAUDE_EXTRA_ARGS",)
    cfg = cc.load_config(
        {"CODEX_IN_CLAUDE_MODEL": "gpt-5.5", "AMICUS_CODEX_ISOLATION": "ignore-rules"}
    )
    assert cfg.model is None and cfg.isolation == "ignore-rules"
    assert any(
        "CODEX_IN_CLAUDE_MODEL is set but not read" in w and "AMICUS_CODEX_MODEL" in w
        for w in cfg.warnings
    )
    # A disagreeing pair is not a conflict: the retired value is never compared.
    pair = cc.load_config({"AMICUS_CODEX_MODEL": "a", "CODEX_IN_CLAUDE_MODEL": "b"})
    assert pair.model == "a" and pair.errors == ()
    assert any("CODEX_IN_CLAUDE_MODEL" in w for w in pair.warnings)


def test_invalid_isolation_default_falls_back_with_a_warning(clean_env):
    cfg = cc.load_config({"AMICUS_CODEX_ISOLATION": "nope"})
    assert cfg.isolation == "inherit"
    assert any("AMICUS_CODEX_ISOLATION" in w for w in cfg.warnings)


def test_supported_versions_override_and_fallback(clean_env):
    assert cc.load_config({"AMICUS_CODEX_SUPPORTED_VERSIONS": "0.150, 1.2"}).supported_versions == {
        (0, 150),
        (1, 2),
    }
    assert (
        cc.load_config({"AMICUS_CODEX_SUPPORTED_VERSIONS": "x.y"}).supported_versions
        == cc.contract.SUPPORTED_VERSIONS
    )


def test_version_parsing_and_support():
    cfg = cc.load_config({})
    assert cc.parse_version("codex-cli 0.153.4") == (0, 153)
    assert cc.parse_version(None) is None and cc.parse_version("garbage") is None
    assert cc.version_supported("codex-cli 0.153.4", cfg) is True
    assert cc.version_supported("codex-cli 0.154.0", cfg) is True
    assert cc.version_supported("codex-cli 0.155.1", cfg) is True
    assert cc.version_supported("codex-cli 0.156.1", cfg) is True
    assert cc.version_supported("codex-cli 0.157.0", cfg) is True
    assert cc.version_supported("codex-cli 0.160.0", cfg) is True
    assert cc.version_supported("codex-cli 0.161.0", cfg) is True
    assert cc.version_supported("codex-cli 0.162.1", cfg) is True
    assert cc.version_supported("codex-cli 0.163.0", cfg) is True
    assert cc.version_supported("codex-cli 0.164.0", cfg) is True
    assert cc.version_supported("codex-cli 0.165.0", cfg) is True
    assert cc.version_supported("codex-cli 0.166.0", cfg) is True
    assert cc.version_supported("codex-cli 0.167.0", cfg) is True
    assert cc.version_supported("codex-cli 0.169.0", cfg) is True
    assert cc.version_supported("codex-cli 0.171.0", cfg) is True
    assert cc.version_supported("codex-cli 0.172.0", cfg) is True
    assert cc.version_supported("codex-cli 0.174.0", cfg) is True
    assert cc.version_supported("codex-cli 0.177.4", cfg) is True
    assert cc.version_supported("codex-cli 0.179.0", cfg) is True
    assert cc.version_supported("codex-cli 0.180.0", cfg) is True
    assert cc.version_supported("codex-cli 0.176.0", cfg) is False
    assert cc.version_supported("codex-cli 0.178.0", cfg) is False
    assert cc.version_supported("codex-cli 0.168.0", cfg) is False
    assert cc.version_supported("codex-cli 0.170.0", cfg) is False
    assert cc.version_supported("codex-cli 0.100.0", cfg) is False
    assert cc.version_supported("?", cfg) is None


def test_sandbox_for_kind_and_isolation_flags():
    assert cc.sandbox_for_kind("consult") == "read-only"
    assert cc.sandbox_for_kind("review_changes") == "read-only"
    assert cc.sandbox_for_kind("delegate") == "workspace-write"
    assert cc.isolation_flags("inherit") == []
    assert cc.isolation_flags("ignore-config") == ["--ignore-user-config"]
    assert cc.isolation_flags("ignore-rules") == ["--ignore-user-config", "--ignore-rules"]
    with pytest.raises(ValueError):
        cc.isolation_flags("bogus")


@pytest.mark.parametrize("value", ["high", "", "xhigh", "medium-ish", "h" * 128])
def test_reasoning_effort_shape_accepts(value):
    assert cc.reasoning_effort_shape_error(value) is None


@pytest.mark.parametrize(
    ("value", "fragment"),
    [("h" * 129, "exceeds"), ("hi\x00", "control"), ("hi\n", "control"), ("\ud800", "surrogate")],
)
def test_reasoning_effort_shape_rejects(value, fragment):
    reason = cc.reasoning_effort_shape_error(value)
    assert reason is not None and fragment in reason


def test_extra_args_allowlist_and_descriptors():
    ea = cc.parse_extra_args('-c model_provider=azure --profile work --enable "feature_x"')
    assert ea.valid and ea.configured and ea.option_count == 3
    assert ea.tokens == ("-c", "model_provider=azure", "--profile", "work", "--enable", "feature_x")
    assert ea.config_keys == ("model_provider",) and ea.profile_names == ("work",)
    assert ea.owns_config_key("model_provider") and ea.owns_config_key("Model_Provider.child")
    assert not ea.owns_config_key("model_providerx")
    dotted = cc.parse_extra_args("-c a.b.c=1")
    assert not dotted.owns_config_key("a") and not dotted.owns_config_key("a.b")
    assert dotted.owns_config_key("a", ancestors=True)
    assert dotted.owns_config_key("A.b", ancestors=True)
    assert not dotted.owns_config_key("a.bx", ancestors=True)
    assert ea.owns_profile_file("/home/u/.codex/work.config.toml")
    assert not ea.owns_profile_file("/home/u/.codex/config.toml")
    attached = cc.parse_extra_args("--config=model_provider=x")
    assert attached.tokens == ("--config", "model_provider=x")


@pytest.mark.parametrize(
    ("raw", "fragment"),
    [
        ("--bogus 1", "unsupported argument"),
        ("model_provider=x", "unsupported argument"),
        ("-c", "requires a value"),
        ("-c model_provider", "expects KEY=VALUE"),
        ("-c --sneaky", "looks like a flag"),
        ("-cmodel_provider=x", "unsupported argument"),
        ("-c sandbox_mode=x", "refused"),
        ("-c 'approval_policy'=x", "refused"),
        ("-c shell_environment_policy.inherit=all", "refused"),
        ("-c features.remote_plugin=true", "remote_plugin"),
        ("-c features={remote_plugin=true}", "features table"),
        ("--enable sleep_tool", "sleep_tool"),
        ("--enable goals", "goals"),
        ("--disable goals", "goals"),
        ("--enable=goals", "goals"),
        ("-c features.goals=true", "goals"),
        ("-c 'features.\"goals\"'=true", "goals"),
        ("-c features.goals.mode=x", "goals"),
        ("-c features={goals=true}", "features table"),
        ("--disable remote_plugin", "remote_plugin"),
        ("--enable memories", "saved memories"),
        ("--disable memories", "saved memories"),
        ("--enable=Memories", "saved memories"),
        ("--enable memory_tool", "legacy name"),
        ("--disable memory_tool", "legacy name"),
        ("-c features.memory_tool=true", "legacy name"),
        ("-c 'features.\"memory_tool\"'=true", "legacy name"),
        ("-c features.memories=true", "saved memories"),
        ("-c features={memories=true}", "features table"),
        ("-c web_search=live", "built-in web search"),
        ("-c 'Web_Search'=\"live\"", "built-in web search"),
        ("--config=web_search=disabled", "built-in web search"),
        ("-c web_search.mode=live", "built-in web search"),
        ("-c model=gpt-5.5", "reserved"),
        ("-c model_reasoning_effort=high", "reserved"),
        ("-c developer_instructions=x", "instructions_append"),
        ("-c model_instructions_file=/x", "replace or redefine"),
        ('-c "unbalanced', "tokenize"),
        ("--effort high", "reserved"),
        ("--effort=high", "AMICUS_CODEX_REASONING_EFFORT"),
        ("--model gpt-5.5", "reserved"),
        ("-m gpt-5.5", "AMICUS_CODEX_MODEL"),
        ("-m=gpt-5.5", "-m is reserved"),
        ("-m=", "AMICUS_CODEX_MODEL"),
        ("--web-search live", "unsupported argument: --web-search"),
        ("--read-memories x", "unsupported argument"),
        ("--no-read-memories", "unsupported argument"),
        ("--subagents", "unsupported argument"),
        ("--approvals-reviewer user", "unsupported argument"),
        ("--service-tier", "requires a value"),
        ("--service-tier=", "non-empty"),
        ("--verbosity ' '", "non-empty"),
        ("--verbosity --service-tier", "looks like a flag"),
        ("--verbosity=-x", "looks like a flag"),
        ("--verbosity 'unauthorized\nmarker'", "control character"),
        ("--service-tier 'a\tb'", "control character"),
        ("--reasoning-summary='x\x1b[0m'", "control character"),
        ("--verbosity low --verbosity high", "more than once"),
        ("--verbosity=low --verbosity low", "more than once"),
        ("--verbosity low -c model_verbosity=high", "keep one"),
        ("-c 'Model_Verbosity'=high --verbosity=low", "keep one"),
        ("-c service_tier=fast --service-tier fast", "'service_tier'"),
        ("--reasoning-summary none -c model_reasoning_summary=auto", "keep one"),
    ],
)
def test_extra_args_refusals(raw, fragment):
    ea = cc.parse_extra_args(raw)
    assert not ea.valid and ea.configured
    assert fragment in (ea.error or "")


def test_extra_args_refusal_never_echoes_a_secret_value():
    secret = "sk-" + "z" * 40
    ea = cc.parse_extra_args(f"-c sandbox_mode={secret}")
    assert secret not in (ea.error or "")
    # An attached value of an argument amicus does not admit is the operator's too (#806).
    for raw in (f"--api-key={secret}", f"api_key={secret}", f"--effort={secret}"):
        ea = cc.parse_extra_args(raw)
        assert not ea.valid and "sk-" not in (ea.error or ""), raw
    assert cc.parse_extra_args("--api-key=x").error == "unsupported argument: --api-key"
    # A value an unquoted space cut loose, or attached to a short flag (#811).
    # `hunter2` has no shape the redactor knows, so only the parser can withhold it.
    for value in (secret, "hunter2"):
        for raw in (f"-c model_provider=x {value}", f"-k{value}", f"-p work {value}=1"):
            ea = cc.parse_extra_args(raw)
            assert not ea.valid and value not in str(ea.error), raw
    assert cc.parse_extra_args("-kx").error == "unsupported argument: -k"
    # Nothing of a stray word is shown, not even its first characters.
    assert cc.parse_extra_args("-p work hunter2").error == (
        "unsupported argument that is not a flag (withheld; check the quoting)"
    )


def test_extra_args_admit_the_flags_that_replace_deprecated_keys():
    """#806: the three 0.180 flags whose `-c` keys are deprecated, in either form, as
    flag/value pairs; the flag is the descriptor and its value never is."""
    ea = cc.parse_extra_args("--service-tier fast --verbosity=low --reasoning-summary none")
    assert ea.valid and ea.option_count == 3
    assert ea.tokens == (
        "--service-tier",
        "fast",
        "--verbosity",
        "low",
        "--reasoning-summary",
        "none",
    )
    assert ea.setting_flags == ("--service-tier", "--verbosity", "--reasoning-summary")
    assert ea.descriptors == ea.setting_flags
    assert ea.config_keys == () and ea.profile_names == ()
    # A value is passed as written: amicus keeps no list of tiers or levels.
    assert cc.parse_extra_args("--service-tier bogus-zzz").valid
    # Beside the other kinds, and beside a key that is not the one a flag replaces.
    mixed = cc.parse_extra_args("-c model_provider=x --verbosity high -p work -c service_tierx=1")
    assert mixed.valid and mixed.setting_flags == ("--verbosity",)
    assert mixed.tokens[2:4] == ("--verbosity", "high")
    assert len(mixed.tokens) % 2 == 0
    assert cc.ExtraArgs().setting_flags == ()


def test_setting_flags_are_not_forwarded_to_the_requirements_probe():
    """`app-server` was not shown to take them, and they cannot bear on approval policy."""
    ea = cc.parse_extra_args("--verbosity low -c model_provider=x --service-tier fast")
    args = contract.requirements_probe_args(ea.tokens)
    assert "--verbosity" not in args and "--service-tier" not in args
    assert "model_provider=x" in args


@pytest.mark.parametrize(
    "raw",
    [
        "-c features.sleep_toolbox.mode=x",
        "-c features.goals_extra=true",
        "--enable goalsx",
        "-c features.other=true",
        "-c features.memories_extra=true",
        "-c features.memory_toolbox=true",
        "-c web_searchx=1",
        "-c tools.web_search=true",
        "--enable web_search_request",
        "-c model_verbosity=high",
    ],
)
def test_extra_args_allows_near_misses(raw):
    assert cc.parse_extra_args(raw).valid


def test_ownership_is_false_when_unconfigured_or_invalid():
    assert not cc.ExtraArgs().owns_config_key("anything")
    bad = cc.parse_extra_args("--bogus 1")
    assert not bad.owns_config_key("model_provider") and not bad.owns_profile_file(
        "/x/work.config.toml"
    )
