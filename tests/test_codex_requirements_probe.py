"""The managed-requirements check of codex's approval pin (#672), spend-free: the parser, the
probe against the fake codex, the legacy-version waiver, and an MCP call that is refused
before exec."""

from __future__ import annotations

import json

import pytest
from fastmcp import Client

from amicus import config, server
from amicus.backends import codex as codex_backend
from amicus.backends.codex import cli, contract
from amicus.registry import BackendRegistry

_ALLOWS_ONLY_ON_REQUEST = json.dumps(
    {
        "appServerVersion": "0.177.4",
        "configRequirements": {"requirements": {"allowedApprovalPolicies": ["on-request"]}},
    }
)
_ALLOWS_NEVER = json.dumps(
    {
        "appServerVersion": "0.177.4",
        "configRequirements": {
            "requirements": {"allowedApprovalPolicies": ["on-request", "never"]}
        },
    }
)


# --- the parser ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("stdout", "expected"),
    [
        ('{"configRequirements": {"requirements": null}}', ("ok", None)),
        (
            '{"configRequirements": {"requirements": {"allowedApprovalPolicies": null}}}',
            ("ok", None),
        ),
        (_ALLOWS_ONLY_ON_REQUEST, ("ok", ["on-request"])),
        (_ALLOWS_NEVER, ("ok", ["on-request", "never"])),
        # A key that is missing is not the same as a key that is null.
        ("{}", ("malformed", None)),
        ('{"configRequirements": {}}', ("malformed", None)),
        ('{"configRequirements": {"requirements": {}}}', ("malformed", None)),
        (
            '{"configRequirements": {"requirements": {"allowedApprovalPolicies": "never"}}}',
            ("malformed", None),
        ),
        ('{"error": {"message": "cloud policy unavailable"}}', ("malformed", None)),
        ("not json", ("malformed", None)),
        ("[]", ("malformed", None)),
        # Deeply nested, yet well inside the capture bound: RecursionError, not a crash.
        ("[" * 100_000 + "]" * 100_000, ("malformed", None)),
    ],
)
def test_parse_allowed_approval_policies(stdout, expected):
    assert contract.parse_allowed_approval_policies(stdout) == expected


def test_probe_forwards_operator_config_and_feature_overrides_but_not_profiles():
    extra = ("-c", 'model_provider="openai"', "--profile", "work", "--enable", "foo")
    assert contract.requirements_probe_args(extra) == (
        "-c",
        'approval_policy="never"',
        "-c",
        'model_provider="openai"',
        "--enable",
        "foo",
        "app-server",
        "--print-startup-config",
    )


def test_probe_argv_carries_the_pin_and_no_strict_config():
    args = contract.requirements_probe_args()
    assert args == ("-c", 'approval_policy="never"', "app-server", "--print-startup-config")
    assert contract.STRICT_CONFIG_FLAG not in args


# --- the probe against the fake codex --------------------------------------------------------


@pytest.fixture
def probe_env(monkeypatch, tmp_path):
    for key in (
        "FAKE_CODEX_STARTUP_CONFIG",
        "FAKE_CODEX_STARTUP_EXIT",
        "FAKE_CODEX_STARTUP_SLEEP",
        "FAKE_CODEX_VERSION",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("FAKE_CODEX_PROBE_FILE", str(tmp_path / "probe.jsonl"))
    # A CLI new enough to have the probe; a test that wants an old one overrides it.
    monkeypatch.setenv("FAKE_CODEX_VERSION", "0.174.0")
    return monkeypatch


def _check(fake_codex, tmp_path):
    import os

    return cli.check_approval_requirements(str(fake_codex), cwd=str(tmp_path), env=dict(os.environ))


def test_no_requirements_pass(fake_codex, tmp_path, probe_env):
    assert _check(fake_codex, tmp_path) is None
    (line,) = (tmp_path / "probe.jsonl").read_text().splitlines()
    probe = json.loads(line)
    assert probe["argv"] == list(contract.requirements_probe_args())
    # The probe reads requirements relative to its cwd, so it runs in the run's cwd.
    assert probe["cwd"] == str(tmp_path.resolve())


def test_an_allowlist_with_never_passes(fake_codex, tmp_path, probe_env):
    probe_env.setenv("FAKE_CODEX_STARTUP_CONFIG", _ALLOWS_NEVER)
    assert _check(fake_codex, tmp_path) is None


def test_an_allowlist_without_never_is_refused(fake_codex, tmp_path, probe_env):
    probe_env.setenv("FAKE_CODEX_STARTUP_CONFIG", _ALLOWS_ONLY_ON_REQUEST)
    failure = _check(fake_codex, tmp_path)
    assert failure is not None
    assert failure.code == "approval_pin_overridden"
    assert failure.details == {"reason": "disallowed"}
    assert '"on-request"' in failure.detail
    assert "No model call was made." in failure.detail


@pytest.mark.parametrize(
    ("env", "reason"),
    [
        ({"FAKE_CODEX_STARTUP_EXIT": "1"}, "probe_failed"),
        ({"FAKE_CODEX_STARTUP_CONFIG": "garbage"}, "probe_malformed"),
        ({"FAKE_CODEX_STARTUP_CONFIG": "{}"}, "probe_malformed"),
    ],
)
def test_a_probe_that_cannot_answer_fails_closed(fake_codex, tmp_path, probe_env, env, reason):
    for key, value in env.items():
        probe_env.setenv(key, value)
    failure = _check(fake_codex, tmp_path)
    assert failure is not None
    assert failure.code == "approval_pin_overridden"
    assert failure.details == {"reason": reason}


def test_a_probe_that_times_out_fails_closed(fake_codex, tmp_path, probe_env):
    probe_env.setenv("FAKE_CODEX_STARTUP_SLEEP", "5")
    probe_env.setattr(contract, "REQUIREMENTS_PROBE_TIMEOUT_SECONDS", 1)
    failure = _check(fake_codex, tmp_path)
    assert failure is not None
    assert failure.details == {"reason": "probe_timeout"}


def test_a_probe_that_cannot_start_fails_closed(tmp_path):
    # The run resolves its binary again, so a probe that could not start is never success.
    missing = tmp_path / "no-such-codex"
    failure = cli.check_approval_requirements(str(missing), cwd=str(tmp_path), env={})
    assert failure is not None
    assert failure.details == {"reason": "probe_failed"}


@pytest.mark.parametrize(
    ("output", "waived"),
    [
        ("codex-cli 0.152.0", True),
        ("codex-cli 0.169.1\n", True),
        ("codex-cli 0.170.0", False),
        ("codex-cli 0.174.0", False),
        ("codex-cli 0.151.9", False),
        # A development build declares 0.0.0 yet has the probe.
        ("codex-cli 0.0.0", False),
        # Anything ambiguous is probed rather than waived.
        ("wrapper 0.1.0\ncodex-cli 0.160.0", False),
        ("codex-cli 0.160.0-alpha.1", False),
        ("codex-cli 0." + "1" * 5000 + ".0", False),
        ("garbage", False),
        (None, False),
    ],
)
def test_only_an_unambiguous_legacy_release_is_waived(output, waived):
    assert contract.predates_requirements_probe(output) is waived


def test_a_failed_spawn_of_a_real_binary_fails_closed(fake_codex, tmp_path, monkeypatch):
    # The spawn sentinel covers every OSError; for an executable that exists, the failure
    # may be transient, and the paid spawn after it must not run unchecked.
    from amicus.sdk.core import runtime

    monkeypatch.setattr(
        runtime,
        "run_sync_capture",
        lambda *a, **k: runtime.CommandRun("", runtime.BINARY_NOT_FOUND, 127, 0, False),
    )
    failure = cli.check_approval_requirements(str(fake_codex), cwd=str(tmp_path), env={})
    assert failure is not None
    assert failure.details == {"reason": "probe_failed"}


# --- end to end: refused before exec, and the legacy-version waiver -------------------------


@pytest.fixture
def make_app(tmp_path, fake_codex, probe_env):
    """Build the app only after a test has set the fake's env, so every probe the app
    spawns sees it."""
    probe_env.setenv("AMICUS_CODEX_BIN", str(fake_codex))
    probe_env.setenv("AMICUS_STATE_DIR", str(tmp_path / "state"))
    probe_env.setenv("FAKE_CODEX_ARGV_FILE", str(tmp_path / "argv.jsonl"))
    probe_env.setenv("FAKE_CODEX_STDIN_FILE", str(tmp_path / "prompt.txt"))
    for key in ("FAKE_CODEX_EXIT", "FAKE_CODEX_STDERR", "FAKE_CODEX_ANSWER", "FAKE_CODEX_EVENTS"):
        probe_env.delenv(key, raising=False)

    def build():
        settings = config.settings()
        return server.create_app(
            settings, BackendRegistry.load(settings.enabled_backends, entry_points=())
        )

    return build


def _exec_lines(tmp_path):
    p = tmp_path / "argv.jsonl"
    return p.read_text().splitlines() if p.exists() else []


async def _consult(app, tmp_path):
    async with Client(app) as c:
        return await c.call_tool(
            "amicus_consult",
            {"backend": "codex", "question": "why?", "workspace_root": str(tmp_path)},
            raise_on_error=False,
        )


async def test_a_disallowed_pin_is_refused_before_exec(make_app, tmp_path, probe_env):
    probe_env.setenv("FAKE_CODEX_STARTUP_CONFIG", _ALLOWS_ONLY_ON_REQUEST)
    result = await _consult(make_app(), tmp_path)
    assert result.is_error
    error = result.structured_content["error"]
    assert error["code"] == "approval_pin_overridden"
    assert error["backend"] == "codex"
    assert error["details"]["reason"] == "disallowed"
    assert error["repair"]["next_step"] == "correct_config"
    assert _exec_lines(tmp_path) == []
    # The prompt never reached a codex process.
    assert not (tmp_path / "prompt.txt").exists()


async def test_an_allowed_pin_runs(make_app, tmp_path, probe_env):
    probe_env.setenv("FAKE_CODEX_STARTUP_CONFIG", _ALLOWS_NEVER)
    result = await _consult(make_app(), tmp_path)
    assert not result.is_error
    assert len(_exec_lines(tmp_path)) == 1
    assert (tmp_path / "probe.jsonl").exists()


async def test_a_cli_older_than_the_probe_runs_unchecked(make_app, tmp_path, probe_env):
    # codex 0.152-0.169 has no --print-startup-config, so the run goes ahead as before (the
    # disclosure names that gap) and no probe is spawned.
    probe_env.setenv("FAKE_CODEX_VERSION", "0.169.0")
    probe_env.setenv("FAKE_CODEX_STARTUP_CONFIG", _ALLOWS_ONLY_ON_REQUEST)
    result = await _consult(make_app(), tmp_path)
    assert not result.is_error
    assert len(_exec_lines(tmp_path)) == 1
    assert not (tmp_path / "probe.jsonl").exists()


def test_the_disclosure_names_the_check_and_both_gaps():
    fact = contract.APPROVAL_POLICY_FACT
    assert "amicus does not detect that." not in fact.split("Two gaps remain")[0]
    assert "0.170" in fact and "0.152 through 0.169" in fact and "managed_config.toml" in fact
    assert fact in contract.CONTRACT.readonly_honesty_statement
    assert "approval_pin_overridden" in codex_backend.LOCAL_CODES


async def test_an_unreadable_version_still_probes(make_app, tmp_path, probe_env):
    # A version that does not parse is no evidence of an old CLI, so the probe runs; a CLI
    # that then rejects the flag is refused, never run unchecked.
    probe_env.setenv("FAKE_CODEX_VERSION", "garbage")
    probe_env.setenv("FAKE_CODEX_STARTUP_EXIT", "2")
    result = await _consult(make_app(), tmp_path)
    assert result.is_error
    error = result.structured_content["error"]
    assert error["code"] == "approval_pin_overridden"
    assert error["details"]["reason"] == "probe_failed"
    assert _exec_lines(tmp_path) == []


async def test_an_unreadable_version_with_an_answering_probe_runs(make_app, tmp_path, probe_env):
    probe_env.setenv("FAKE_CODEX_VERSION", "garbage")
    probe_env.setenv("FAKE_CODEX_STARTUP_CONFIG", _ALLOWS_NEVER)
    result = await _consult(make_app(), tmp_path)
    assert not result.is_error
    assert len(_exec_lines(tmp_path)) == 1


async def test_a_run_probes_its_requirements_once(make_app, tmp_path, probe_env):
    app = make_app()
    probe_file = tmp_path / "probe.jsonl"
    before = len(probe_file.read_text().splitlines()) if probe_file.exists() else 0
    result = await _consult(app, tmp_path)
    assert not result.is_error
    assert len(probe_file.read_text().splitlines()) - before == 1
