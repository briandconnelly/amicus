"""The managed-requirements check of codex's approval (#672) and memories (#812) pins,
spend-free: the parser, the probe against the fake codex, the legacy-version waiver, and an
MCP call that is refused before exec."""

from __future__ import annotations

import json
import os

import pytest
from fastmcp import Client

from amicus import config, server
from amicus.backends import codex as codex_backend
from amicus.backends.codex import cli, contract
from amicus.registry import BackendRegistry

_ALLOWS_ONLY_ON_REQUEST = json.dumps(
    {
        "appServerVersion": "0.177.4",
        "configRequirements": {
            "requirements": {
                "allowedApprovalPolicies": ["on-request"],
                "featureRequirements": None,
            }
        },
    }
)
_ALLOWS_NEVER = json.dumps(
    {
        "appServerVersion": "0.177.4",
        "configRequirements": {
            "requirements": {
                "allowedApprovalPolicies": ["on-request", "never"],
                "featureRequirements": None,
            }
        },
    }
)


def _pinned(features: object, approvals: object = None) -> str:
    """The shape codex 0.170.0, 0.171.0, 0.179.0 and 0.180.0 printed for a root-owned
    /etc/codex/requirements.toml (#812), reduced to the keys amicus reads and one it ignores."""
    return json.dumps(
        {
            "appServerVersion": "0.180.0",
            "configRequirements": {
                "requirements": {
                    "allowedApprovalPolicies": approvals,
                    "allowedWebSearchModes": ["live", "disabled"],
                    "featureRequirements": features,
                }
            },
        }
    )


_FORCES_MEMORIES = _pinned({"memories": True})


# --- the parser ------------------------------------------------------------------------------


def _reqs(approvals=None, memories=False):
    return contract.ManagedRequirements(
        allowed_approval_policies=approvals, forces_memories=memories
    )


@pytest.mark.parametrize(
    ("stdout", "expected"),
    [
        ('{"configRequirements": {"requirements": null}}', _reqs()),
        (_pinned(None), _reqs()),
        (_ALLOWS_ONLY_ON_REQUEST, _reqs(["on-request"])),
        (_ALLOWS_NEVER, _reqs(["on-request", "never"])),
        # Memories, as observed: either name forces the feature, and where both are pinned
        # codex takes `memory_tool`, whichever way it points.
        (_pinned({}), _reqs()),
        (_pinned({"memories": True}), _reqs(memories=True)),
        (_pinned({"memory_tool": True}), _reqs(memories=True)),
        (_pinned({"memories": False}), _reqs()),
        (_pinned({"memories": True, "memory_tool": False}), _reqs()),
        (_pinned({"memories": False, "memory_tool": True}), _reqs(memories=True)),
        # Another feature's pin is not this check's business, whatever its shape.
        (_pinned({"goals": True, "other": "x"}), _reqs()),
        # A key that is missing is not the same as a key that is null.
        ("{}", None),
        ('{"configRequirements": {}}', None),
        ('{"configRequirements": {"requirements": {}}}', None),
        ('{"configRequirements": {"requirements": {"allowedApprovalPolicies": null}}}', None),
        ('{"configRequirements": {"requirements": {"featureRequirements": null}}}', None),
        (_pinned(None, approvals="never"), None),
        (_pinned(["memories"]), None),
        (_pinned({"memories": "true"}), None),
        (_pinned({"memories": 1}), None),
        (_pinned({"memories": None, "memory_tool": False}), None),
        ('{"error": {"message": "cloud policy unavailable"}}', None),
        ("not json", None),
        ("[]", None),
        # Deeply nested, yet well inside the capture bound: RecursionError, not a crash.
        ("[" * 100_000 + "]" * 100_000, None),
    ],
)
def test_parse_managed_requirements(stdout, expected):
    assert contract.parse_managed_requirements(stdout) == expected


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


async def _check(fake_codex, tmp_path):
    return await cli.check_managed_requirements(
        str(fake_codex), cwd=str(tmp_path), env=dict(os.environ)
    )


async def test_no_requirements_pass(fake_codex, tmp_path, probe_env):
    assert await _check(fake_codex, tmp_path) is None
    (line,) = (tmp_path / "probe.jsonl").read_text().splitlines()
    probe = json.loads(line)
    assert probe["argv"] == list(contract.requirements_probe_args())
    # The probe reads requirements relative to its cwd, so it runs in the run's cwd.
    assert probe["cwd"] == str(tmp_path.resolve())


async def test_an_allowlist_with_never_passes(fake_codex, tmp_path, probe_env):
    probe_env.setenv("FAKE_CODEX_STARTUP_CONFIG", _ALLOWS_NEVER)
    assert await _check(fake_codex, tmp_path) is None


async def test_an_allowlist_without_never_is_refused(fake_codex, tmp_path, probe_env):
    probe_env.setenv("FAKE_CODEX_STARTUP_CONFIG", _ALLOWS_ONLY_ON_REQUEST)
    failure = await _check(fake_codex, tmp_path)
    assert failure is not None
    assert failure.code == "approval_pin_overridden"
    assert failure.details == {"reason": "disallowed"}
    assert '"on-request"' in failure.detail
    assert "No model call was made." in failure.detail


@pytest.mark.parametrize("key", ["memories", "memory_tool"])
async def test_requirements_that_force_memories_are_refused(fake_codex, tmp_path, probe_env, key):
    """#812: codex applies the requirement over `--disable memories --disable memory_tool`."""
    probe_env.setenv("FAKE_CODEX_STARTUP_CONFIG", _pinned({key: True}, approvals=["never"]))
    failure = await _check(fake_codex, tmp_path)
    assert failure is not None
    assert failure.code == "feature_pin_overridden"
    assert failure.details == {"reason": "memories_required"}
    assert "memories" in failure.detail and "No model call was made." in failure.detail


async def test_requirements_that_leave_the_pins_alone_pass(fake_codex, tmp_path, probe_env):
    # Live search in the allowlist does not matter: codex always allows `disabled` too.
    probe_env.setenv("FAKE_CODEX_STARTUP_CONFIG", _pinned({"memories": False, "goals": True}))
    assert await _check(fake_codex, tmp_path) is None


async def test_the_approval_conflict_is_reported_first(fake_codex, tmp_path, probe_env):
    probe_env.setenv(
        "FAKE_CODEX_STARTUP_CONFIG", _pinned({"memories": True}, approvals=["on-request"])
    )
    failure = await _check(fake_codex, tmp_path)
    assert failure is not None and failure.code == "approval_pin_overridden"
    assert failure.details == {"reason": "disallowed"}


@pytest.mark.parametrize(
    ("env", "reason"),
    [
        ({"FAKE_CODEX_STARTUP_EXIT": "1"}, "probe_failed"),
        ({"FAKE_CODEX_STARTUP_CONFIG": "garbage"}, "probe_malformed"),
        ({"FAKE_CODEX_STARTUP_CONFIG": "{}"}, "probe_malformed"),
    ],
)
async def test_a_probe_that_cannot_answer_fails_closed(
    fake_codex, tmp_path, probe_env, env, reason
):
    for key, value in env.items():
        probe_env.setenv(key, value)
    failure = await _check(fake_codex, tmp_path)
    assert failure is not None
    assert failure.code == "approval_pin_overridden"
    assert failure.details == {"reason": reason}


# What `app-server --print-startup-config` printed on stdout, exit 1, on codex-cli 0.171.0,
# 0.179.0 and 0.180.0 with `sandbox_mode = "yolo"` in a scratch config.toml (2026-12-25);
# stderr was `Error: startup configuration unavailable`. `detail` and `message` quote the
# offending value.
def _config_load_failure(path: str = "/h/.codex/config.toml", **data) -> str:
    located = f"{path}:3:16: unknown variant `hunter2`, expected one of `read-only`"
    payload = {
        "reason": "configLoad",
        "filePath": path,
        "line": 3,
        "column": 16,
        "detail": located,
    } | data
    return json.dumps(
        {
            "error": {
                "code": -32600,
                "data": payload,
                "message": f"failed to load configuration: {located}",
            }
        }
    )


def test_parse_startup_config_load_failure_reads_the_location_and_nothing_else():
    got = contract.parse_startup_config_load_failure(_config_load_failure())
    assert got == contract.StartupConfigLoadFailure(source_path="/h/.codex/config.toml", line=3)
    assert "hunter2" not in repr(got)


@pytest.mark.parametrize(
    "stdout",
    [
        "",
        "not json",
        "[]",
        "{}",
        '{"error": null}',
        '{"error": {"message": "cloud policy unavailable"}}',
        '{"error": {"data": "configLoad"}}',
        _config_load_failure(reason="cloudRequirements"),
        _config_load_failure(filePath=None),
        _config_load_failure(filePath=""),
        _config_load_failure(filePath="/h/a\nb.toml"),
        _config_load_failure(filePath="x" * (contract.STRICT_CONFIG_PATH_MAX_CHARS + 1)),
        _config_load_failure(line=None),
        _config_load_failure(line="3"),
        _config_load_failure(line=True),
        _config_load_failure(line=0),
        _config_load_failure(line=10**9),
        "[" * 100_000 + "]" * 100_000,
    ],
)
def test_parse_startup_config_load_failure_rejects_every_other_shape(stdout):
    assert contract.parse_startup_config_load_failure(stdout) is None


async def test_a_probe_that_cannot_load_the_config_names_the_file_and_line(
    fake_codex, tmp_path, probe_env
):
    """#804: on codex 0.170 and later the probe meets a broken config.toml before exec does."""
    probe_env.setenv("FAKE_CODEX_STARTUP_CONFIG", _config_load_failure())
    probe_env.setenv("FAKE_CODEX_STARTUP_EXIT", "1")
    failure = await _check(fake_codex, tmp_path)
    assert failure is not None
    assert failure.code == "user_config_rejected"
    assert "/h/.codex/config.toml:3" in failure.detail
    assert failure.detail.endswith("No model call was made.")
    assert failure.repair is not None and failure.repair.next_step == "correct_config"
    # codex's own message quotes the value, so none of it is passed on.
    assert "hunter2" not in failure.detail and "hunter2" not in failure.repair.alternative
    # The probe reads the file whatever the isolation, so the repair must not offer it.
    assert "does not help" in failure.repair.alternative


@pytest.mark.parametrize(
    ("stdout", "exit_code", "code"),
    [
        # A config-load report from a probe that exited 0 is not a failure the probe had.
        (_config_load_failure(), "0", "approval_pin_overridden"),
        # Any other failing shape still fails closed as before.
        (_config_load_failure(reason="cloudRequirements"), "1", "approval_pin_overridden"),
        ('{"error": {"message": "x"}}', "1", "approval_pin_overridden"),
    ],
)
async def test_only_a_failed_probe_reporting_a_config_load_is_reclassified(
    fake_codex, tmp_path, probe_env, stdout, exit_code, code
):
    probe_env.setenv("FAKE_CODEX_STARTUP_CONFIG", stdout)
    probe_env.setenv("FAKE_CODEX_STARTUP_EXIT", exit_code)
    failure = await _check(fake_codex, tmp_path)
    assert failure is not None and failure.code == code


async def test_a_probe_that_times_out_fails_closed(fake_codex, tmp_path, probe_env):
    probe_env.setenv("FAKE_CODEX_STARTUP_SLEEP", "5")
    probe_env.setattr(contract, "REQUIREMENTS_PROBE_TIMEOUT_SECONDS", 1)
    failure = await _check(fake_codex, tmp_path)
    assert failure is not None
    assert failure.details == {"reason": "probe_timeout"}


async def test_a_probe_that_cannot_start_fails_closed(tmp_path):
    # The run resolves its binary again, so a probe that could not start is never success.
    missing = tmp_path / "no-such-codex"
    failure = await cli.check_managed_requirements(str(missing), cwd=str(tmp_path), env={})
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


async def test_a_failed_spawn_of_a_real_binary_fails_closed(fake_codex, tmp_path, monkeypatch):
    # The spawn sentinel covers every OSError; for an executable that exists, the failure
    # may be transient, and the paid spawn after it must not run unchecked.
    from amicus.sdk.core import runtime

    async def spawn_failed(*_a, **_k):
        return runtime.CommandRun("", runtime.BINARY_NOT_FOUND, 127, 0, False)

    monkeypatch.setattr(runtime, "run_async", spawn_failed)
    failure = await cli.check_managed_requirements(str(fake_codex), cwd=str(tmp_path), env={})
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


async def test_forced_memories_are_refused_before_exec(make_app, tmp_path, probe_env):
    from amicus.tools.discovery import TOOL_DETAILS

    probe_env.setenv("FAKE_CODEX_STARTUP_CONFIG", _FORCES_MEMORIES)
    app = make_app()
    result = await _consult(app, tmp_path)
    async with Client(app) as c:
        preview = await c.call_tool(
            "amicus_consult_dry_run",
            {"backend": "codex", "question": "why?", "workspace_root": str(tmp_path)},
            raise_on_error=False,
        )
        started = await c.call_tool(
            "amicus_consult_async",
            {"backend": "codex", "question": "why?", "workspace_root": str(tmp_path)},
        )
        stored = await c.call_tool(
            "amicus_job_result",
            {
                "job_id": started.structured_content["job_id"],
                "workspace_root": str(tmp_path),
                "wait_seconds": 30,
            },
            raise_on_error=False,
        )
    for tool, got in (
        ("amicus_consult", result),
        ("amicus_consult_dry_run", preview),
        ("amicus_job_result", stored),
    ):
        assert got.is_error, tool
        error = got.structured_content["error"]
        assert error["code"] == "feature_pin_overridden", tool
        assert error["details"]["reason"] == "memories_required"
        assert error["repair"]["next_step"] == "correct_config"
        assert error["code"] in TOOL_DETAILS[tool]["error_codes"], tool
    assert _exec_lines(tmp_path) == []
    assert not (tmp_path / "prompt.txt").exists()


async def test_a_config_the_probe_cannot_load_is_refused_before_exec(make_app, tmp_path, probe_env):
    probe_env.setenv("FAKE_CODEX_STARTUP_CONFIG", _config_load_failure())
    probe_env.setenv("FAKE_CODEX_STARTUP_EXIT", "1")
    result = await _consult(make_app(), tmp_path)
    assert result.is_error
    error = result.structured_content["error"]
    assert error["code"] == "user_config_rejected"
    assert error["backend"] == "codex"
    assert "/h/.codex/config.toml:3" in error["message"]
    assert "hunter2" not in json.dumps(result.structured_content)
    assert error["repair"]["next_step"] == "correct_config"
    assert _exec_lines(tmp_path) == []
    assert not (tmp_path / "prompt.txt").exists()


async def test_an_allowed_pin_runs(make_app, tmp_path, probe_env):
    probe_env.setenv("FAKE_CODEX_STARTUP_CONFIG", _ALLOWS_NEVER)
    result = await _consult(make_app(), tmp_path)
    assert not result.is_error
    assert len(_exec_lines(tmp_path)) == 1
    assert (tmp_path / "probe.jsonl").exists()


async def test_a_cli_older_than_the_probe_runs_unchecked(make_app, tmp_path, probe_env):
    # codex 0.152-0.169 has no --print-startup-config, so its requirements are not read (the
    # disclosure names that gap) and that probe is not spawned.
    probe_env.setenv("FAKE_CODEX_VERSION", "0.169.0")
    probe_env.setenv("FAKE_CODEX_STARTUP_CONFIG", _ALLOWS_ONLY_ON_REQUEST)
    result = await _consult(make_app(), tmp_path)
    assert not result.is_error
    assert len(_exec_lines(tmp_path)) == 1
    assert not (tmp_path / "probe.jsonl").exists()


def test_the_disclosure_names_the_check_and_every_gap():
    fact = contract.APPROVAL_POLICY_FACT
    assert "amicus does not detect that." not in fact.split("Two gaps remain")[0]
    assert contract.REQUIREMENTS_PROBE_CONFIG_GAP in fact
    assert "0.170" in fact and "0.152 through 0.169" in fact and "managed_config.toml" in fact
    assert fact in contract.CONTRACT.readonly_honesty_statement
    assert "approval_pin_overridden" in codex_backend.LOCAL_CODES
    assert "feature_pin_overridden" in codex_backend.LOCAL_CODES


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


async def test_a_dry_run_reports_the_probe_refusal(make_app, tmp_path, probe_env):
    import subprocess

    probe_env.setenv("FAKE_CODEX_STARTUP_CONFIG", _ALLOWS_ONLY_ON_REQUEST)
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
    subprocess.run([*git, "init", "-q", str(tmp_path)], check=True)
    subprocess.run(
        [*git, "-C", str(tmp_path), "commit", "-q", "--allow-empty", "-m", "x"], check=True
    )
    async with Client(make_app()) as c:
        result = await c.call_tool(
            "amicus_delegate_dry_run",
            {"backend": "codex", "task": "do it", "workspace_root": str(tmp_path)},
            raise_on_error=False,
        )
    assert result.is_error
    assert result.structured_content["error"]["code"] == "approval_pin_overridden"
    assert _exec_lines(tmp_path) == []


async def test_invalid_extra_args_reach_no_codex_process(make_app, tmp_path, probe_env):
    """#811, end to end: refused by the paid call and its dry run, before the probe or exec."""
    from amicus.tools.discovery import TOOL_DETAILS

    probe_env.setenv("AMICUS_CODEX_EXTRA_ARGS", "--sandbox danger-full-access -p work")
    app = make_app()
    result = await _consult(app, tmp_path)
    async with Client(app) as c:
        preview = await c.call_tool(
            "amicus_consult_dry_run",
            {"backend": "codex", "question": "why?", "workspace_root": str(tmp_path)},
            raise_on_error=False,
        )
    for tool, got in (("amicus_consult", result), ("amicus_consult_dry_run", preview)):
        assert got.is_error, tool
        error = got.structured_content["error"]
        assert error["code"] == "extra_args_rejected"
        assert error["backend"] == "codex"
        assert "--sandbox" in error["message"]
        assert error["code"] in TOOL_DETAILS[tool]["error_codes"]
    assert _exec_lines(tmp_path) == []
    assert not (tmp_path / "probe.jsonl").exists()
    assert not (tmp_path / "prompt.txt").exists()


def test_sync_validation_spawns_no_probe(tmp_path, fake_codex, probe_env):
    # The probe moved to validate_request_async (#713): the sync half is local-only, so
    # a caller on the event loop can never block on a subprocess there.
    probe_env.setenv("AMICUS_CODEX_BIN", str(fake_codex))
    plugin = BackendRegistry.load(("codex",), entry_points=()).get("codex")
    from amicus.sdk.backend.protocol import AsyncRequestValidator

    assert isinstance(plugin.backend, AsyncRequestValidator)
    request = _request(tmp_path)
    assert plugin.backend.validate_request(request) is None
    assert not (tmp_path / "probe.jsonl").exists()


def _request(tmp_path):
    from amicus.sdk.backend.protocol import RunRequest

    return RunRequest(kind="consult", prompt="p", cwd=str(tmp_path), timeout_seconds=60)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    # A zombie still answers kill(0); only a reaped or exited process counts as gone here,
    # and the worker reaps its child on the cancel path.
    return True


async def _wait_for_pid(path, deadline_s: float = 15.0) -> int:
    import asyncio
    import time

    deadline = time.monotonic() + deadline_s
    while time.monotonic() < deadline:
        if path.exists() and (lines := path.read_text().splitlines()):
            return json.loads(lines[-1])["pid"]
        await asyncio.sleep(0.05)
    raise AssertionError(f"no probe recorded in {path}")


@pytest.mark.parametrize("stall", ["startup_config", "version"])
async def test_a_cancelled_job_kills_a_stalled_probe(make_app, tmp_path, probe_env, stall):
    """#713: cancelling a job while its pre-spend probe stalls kills the probe rather than
    orphaning it, and no model run starts."""
    import asyncio
    import time

    app = make_app()  # the registry's own load-time probes run before the stall is set
    if stall == "version":
        marker = tmp_path / "version.jsonl"
        probe_env.setenv("FAKE_CODEX_VERSION_FILE", str(marker))
        probe_env.setenv("FAKE_CODEX_VERSION_SLEEP", "60")
    else:
        marker = tmp_path / "probe.jsonl"
        probe_env.setenv("FAKE_CODEX_STARTUP_SLEEP", "60")
    ws = {"workspace_root": str(tmp_path)}
    pid = None
    try:
        async with Client(app) as c:
            started = await c.call_tool(
                "amicus_consult_async", {"backend": "codex", "question": "why?", **ws}
            )
            job_id = started.structured_content["job_id"]
            pid = await _wait_for_pid(marker)
            cancelled = (
                await c.call_tool("amicus_job_cancel", {"job_id": job_id, **ws})
            ).structured_content
            assert cancelled["status"] == "cancelled"
            t0 = time.monotonic()
            while _alive(pid) and time.monotonic() - t0 < 3:
                await asyncio.sleep(0.05)
            assert not _alive(pid), "the stalled probe outlived its cancelled job"
        assert _exec_lines(tmp_path) == []
        assert not (tmp_path / "prompt.txt").exists()
    finally:
        if pid is not None and _alive(pid):
            os.kill(pid, 9)


async def test_a_partial_version_capture_is_unknown_not_legacy(monkeypatch, tmp_path):
    # A captured prefix that reads as a legacy release must not waive the probe.
    from amicus.sdk.core import runtime

    async def lossy(*_a, **_k):
        return runtime.CommandRun("codex-cli 0.160.0", "", 0, 0, False, stdout_capture_failed=True)

    monkeypatch.setattr(runtime, "run_async", lossy)
    assert await cli.codex_version_async("codex", cwd=str(tmp_path)) is None


# --- the resolved-feature probe (#812, #815) ---------------------------------------------------

_ROWS = (
    "goals                                    stable             false\n"
    "memories                                 stable             false\n"
    "remote_plugin                            stable             false\n"
    "shell_tool                               under development  true\n"
    "sleep_tool                               stable             false\n"
)


def _rows(**on):
    out = _ROWS
    for name in on:
        out = out.replace(f"{name:<40} stable             false", f"{name:<40} stable   true")
    return out


@pytest.mark.parametrize(
    ("stdout", "expected"),
    [
        (
            _ROWS,
            {"goals": False, "memories": False, "remote_plugin": False, "sleep_tool": False},
        ),
        (
            _rows(remote_plugin=True, goals=True),
            {"goals": True, "memories": False, "remote_plugin": True, "sleep_tool": False},
        ),
        ("", None),
        ("garbage", None),
        # A row amicus reads is missing, appears twice, or ends in something else.
        (_ROWS.replace("remote_plugin", "remote_plugins"), None),
        # The two rows amicus only discloses are required as well (#815): a listing without
        # one is a shape nobody has observed, and the run is refused rather than guessed at.
        *(
            ("".join(line for line in _ROWS.splitlines(True) if not line.startswith(name)), None)
            for name in ("sleep_tool", "goals", "memories")
        ),
        (_ROWS + "memories   stable   true\n", None),
        (
            _ROWS.replace(
                "sleep_tool                               stable             false",
                "sleep_tool stable on",
            ),
            None,
        ),
        (
            _ROWS.replace(
                "goals                                    stable             false", "goals false"
            ),
            None,
        ),
    ],
)
def test_parse_resolved_features(stdout, expected):
    assert contract.parse_resolved_features(stdout) == expected


def test_the_alias_has_no_row_to_read():
    assert contract.RESOLVED_FEATURES == ("remote_plugin", "sleep_tool", "goals", "memories")
    assert set(contract.REFUSED_WHEN_ENABLED) == {"remote_plugin", "memories"}


def test_features_probe_argv_is_the_runs_disables_then_operator_overrides():
    extra = ("-c", 'model_provider="openai"', "--profile", "work", "--enable", "foo")
    assert contract.features_probe_args(extra) == (
        "--disable",
        "remote_plugin",
        "--disable",
        "sleep_tool",
        "--disable",
        "goals",
        "--disable",
        "memories",
        "--disable",
        "memory_tool",
        "-c",
        'model_provider="openai"',
        "--enable",
        "foo",
        "features",
        "list",
    )


def test_features_probe_sends_every_disable_a_run_sends(tmp_path):
    from amicus.sdk.conventions.preflight import FlagSupport

    argv, _ = cli.build_exec_command(
        codex_bin="codex",
        cwd=str(tmp_path),
        sandbox=contract.SANDBOX_READ_ONLY,
        isolation="inherit",
        output_last_message_path=str(tmp_path / "m"),
        flag_support=FlagSupport(supported=frozenset(), help_parsed=False),
    )
    sent = [argv[i + 1] for i, tok in enumerate(argv) if tok == contract.DISABLE_FEATURE_FLAG]
    probe = contract.features_probe_args()
    assert [probe[i + 1] for i, tok in enumerate(probe) if tok == "--disable"] == sent


@pytest.fixture
def features_env(probe_env, tmp_path):
    for key in (
        "FAKE_CODEX_FEATURES",
        "FAKE_CODEX_FEATURES_STDOUT",
        "FAKE_CODEX_FEATURES_PAD_BYTES",
        "FAKE_CODEX_FEATURES_STDERR",
        "FAKE_CODEX_FEATURES_EXIT",
        "FAKE_CODEX_FEATURES_SLEEP",
    ):
        probe_env.delenv(key, raising=False)
    probe_env.setenv("FAKE_CODEX_FEATURES_FILE", str(tmp_path / "features.jsonl"))
    return probe_env


async def _features(fake_codex, tmp_path, extra_args=()):
    return await cli.check_resolved_features(
        str(fake_codex), cwd=str(tmp_path), env=dict(os.environ), extra_args=extra_args
    )


async def test_features_that_resolve_off_pass(fake_codex, tmp_path, features_env):
    assert await _features(fake_codex, tmp_path) is None
    (line,) = (tmp_path / "features.jsonl").read_text().splitlines()
    probe = json.loads(line)
    assert probe["argv"] == list(contract.features_probe_args())
    assert probe["cwd"] == str(tmp_path.resolve())


@pytest.mark.parametrize(
    ("feature", "reason", "risk"),
    [
        ("remote_plugin", "remote_plugin_enabled", "connectors"),
        ("memories", "memories_enabled", "saved memories"),
    ],
)
async def test_a_refused_feature_that_resolves_on_is_refused(
    fake_codex, tmp_path, features_env, feature, reason, risk
):
    features_env.setenv("FAKE_CODEX_FEATURES", json.dumps({feature: True}))
    failure = await _features(fake_codex, tmp_path)
    assert failure is not None
    assert failure.code == "feature_pin_overridden"
    assert failure.details == {"reason": reason}
    assert feature in failure.detail and risk in failure.detail
    assert failure.detail.endswith("No model call was made.")


async def test_sleep_tool_and_goals_resolving_on_are_not_refused(
    fake_codex, tmp_path, features_env
):
    """#815: disclosed, not refused."""
    features_env.setenv("FAKE_CODEX_FEATURES", json.dumps({"sleep_tool": True, "goals": True}))
    assert await _features(fake_codex, tmp_path) is None


@pytest.mark.parametrize(
    ("env", "reason"),
    [
        ({"FAKE_CODEX_FEATURES_EXIT": "1"}, "probe_failed"),
        ({"FAKE_CODEX_FEATURES_EXIT": "1", "FAKE_CODEX_FEATURES_STDERR": "boom"}, "probe_failed"),
        ({"FAKE_CODEX_FEATURES_STDOUT": "garbage"}, "probe_malformed"),
        ({"FAKE_CODEX_FEATURES_STDOUT": ""}, "probe_malformed"),
        ({"FAKE_CODEX_FEATURES_STDOUT": _ROWS.replace("memories", "memoriez")}, "probe_malformed"),
        # More than the probe's capture keeps, with a well-formed listing after it.
        ({"FAKE_CODEX_FEATURES_PAD_BYTES": "300000"}, "probe_malformed"),
    ],
)
async def test_a_features_probe_that_cannot_answer_fails_closed(
    fake_codex, tmp_path, features_env, env, reason
):
    for key, value in env.items():
        features_env.setenv(key, value)
    failure = await _features(fake_codex, tmp_path)
    assert failure is not None
    assert failure.code == "feature_pin_overridden"
    assert failure.details == {"reason": reason}
    assert "No model call was made." in failure.detail


async def test_a_features_probe_that_times_out_fails_closed(fake_codex, tmp_path, features_env):
    features_env.setenv("FAKE_CODEX_FEATURES_SLEEP", "5")
    features_env.setattr(contract, "REQUIREMENTS_PROBE_TIMEOUT_SECONDS", 1)
    failure = await _features(fake_codex, tmp_path)
    assert failure is not None
    assert failure.code == "feature_pin_overridden"
    assert failure.details == {"reason": "probe_timeout"}


async def test_a_features_probe_that_cannot_start_fails_closed(tmp_path):
    failure = await cli.check_resolved_features(str(tmp_path / "none"), cwd=str(tmp_path), env={})
    assert failure is not None
    assert failure.details == {"reason": "probe_failed"}


# What `features list` printed on stderr, exit 1, on codex-cli 0.152.0 and 0.180.0 with
# `sandbox_mode = "yolo"` in config.toml; the value stands in for anything a file can hold.
# The first line is what they print ahead of it when CODEX_HOME cannot be written to.
_PATH_ALIASES_WARNING = (
    "WARNING: proceeding, even though we could not create PATH aliases: "
    "Permission denied (os error 13)\n"
)
_BOOTSTRAP_FAILURE = (
    _PATH_ALIASES_WARNING + "Error: failed to load bootstrap configuration\n\nCaused by:\n"
    "    unknown variant `hunter2`, expected one of `read-only`, `workspace-write`\n"
    "    in `sandbox_mode`\n"
)


async def test_a_config_the_features_probe_cannot_load_is_the_users_to_fix(
    fake_codex, tmp_path, features_env
):
    features_env.setenv("FAKE_CODEX_FEATURES_EXIT", "1")
    features_env.setenv("FAKE_CODEX_FEATURES_STDERR", _BOOTSTRAP_FAILURE)
    failure = await _features(fake_codex, tmp_path)
    assert failure is not None
    assert failure.code == "user_config_rejected"
    assert failure.repair is not None and failure.repair.next_step == "correct_config"
    assert "does not help" in failure.repair.alternative
    assert "hunter2" not in failure.detail + failure.repair.alternative


@pytest.mark.parametrize(
    ("name", "extra", "code"),
    [
        # A feature amicus disables that this codex no longer knows: the contract drifted.
        ("goals", (), "cli_contract_changed"),
        ("goals", ("--enable", "goals"), "cli_contract_changed"),
        # A name only the operator sent is the operator's to fix.
        ("typo_zzz", ("--enable", "typo_zzz"), "extra_args_rejected"),
        # A name nobody sent blames amicus, never the operator.
        ("mystery", ("--enable", "other"), "cli_contract_changed"),
        # A token that is not a feature the operator toggled is not theirs to be shown,
        # whatever codex's message says: a `-c` value can hold anything.
        ("k=hunter2", ("-c", "k=hunter2"), "cli_contract_changed"),
        ("--enable", ("--enable", "other"), "cli_contract_changed"),
    ],
)
async def test_an_unknown_feature_flag_is_classified_as_the_run_would_be(
    fake_codex, tmp_path, features_env, name, extra, code
):
    features_env.setenv("FAKE_CODEX_FEATURES_EXIT", "1")
    features_env.setenv("FAKE_CODEX_FEATURES_STDERR", f"Error: Unknown feature flag: {name}\n")
    failure = await _features(fake_codex, tmp_path, extra)
    assert failure is not None and failure.code == code
    shown = failure.detail + (failure.repair.alternative or "" if failure.repair else "")
    assert "hunter2" not in shown


def test_only_a_toggled_feature_name_is_the_operators():
    extra = ("-c", "goals", "--enable", "foo", "--profile", "bar", "--disable", "baz")
    assert contract.operator_feature_names(extra) == {"foo", "baz"}


async def test_a_dry_run_reports_a_feature_flag_codex_no_longer_knows(
    make_app, tmp_path, features_env
):
    import subprocess

    from amicus.tools.discovery import TOOL_DETAILS

    # A repository with a reviewable change, so that the review and delegate previews reach
    # the backend's validation rather than stopping at a git error.
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
    subprocess.run([*git, "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "a.txt").write_text("one\n")
    subprocess.run([*git, "-C", str(tmp_path), "add", "a.txt"], check=True)
    subprocess.run([*git, "-C", str(tmp_path), "commit", "-q", "-m", "x"], check=True)
    (tmp_path / "a.txt").write_text("two\n")
    features_env.setenv("FAKE_CODEX_FEATURES_EXIT", "1")
    features_env.setenv("FAKE_CODEX_FEATURES_STDERR", "Error: Unknown feature flag: goals\n")
    async with Client(make_app()) as c:
        for tool, args in (
            ("amicus_consult_dry_run", {"question": "why?"}),
            ("amicus_review_changes_dry_run", {"paths": ["a.txt"]}),
            ("amicus_delegate_dry_run", {"task": "do it"}),
            ("amicus_adversarial_review_dry_run", {"target": "critique this"}),
        ):
            got = await c.call_tool(
                tool,
                {"backend": "codex", "workspace_root": str(tmp_path), **args},
                raise_on_error=False,
            )
            assert got.is_error, tool
            assert got.structured_content["error"]["code"] == "cli_contract_changed", tool
            assert "cli_contract_changed" in TOOL_DETAILS[tool]["error_codes"], tool
    assert _exec_lines(tmp_path) == []


async def test_a_quoted_config_line_cannot_pass_for_a_feature_flag_error(
    fake_codex, tmp_path, features_env
):
    """The config-load message quotes the file, and a line there can spell anything."""
    features_env.setenv("FAKE_CODEX_FEATURES_EXIT", "1")
    features_env.setenv(
        "FAKE_CODEX_FEATURES_STDERR",
        _BOOTSTRAP_FAILURE + "    Error: Unknown feature flag: goals\n",
    )
    failure = await _features(fake_codex, tmp_path, ("--enable", "goals"))
    assert failure is not None and failure.code == "user_config_rejected"


def test_the_cloud_policy_gap_names_every_isolation_that_skips_the_user_config():
    from amicus.backends.codex import config as codex_config

    gap = contract.REQUIREMENTS_PROBE_CONFIG_GAP
    for isolation in ("ignore-config", "ignore-rules"):
        assert "--ignore-user-config" in codex_config.isolation_flags(isolation)
        assert isolation in gap
    assert gap in contract.MEMORIES_FACT and gap in contract.APPROVAL_POLICY_FACT


def _features_lines(tmp_path):
    p = tmp_path / "features.jsonl"
    return p.read_text().splitlines() if p.exists() else []


@pytest.mark.parametrize(
    ("feature", "reason"),
    [("remote_plugin", "remote_plugin_enabled"), ("memories", "memories_enabled")],
)
async def test_a_feature_resolved_on_is_refused_before_exec(
    make_app, tmp_path, features_env, feature, reason
):
    from amicus.tools.discovery import TOOL_DETAILS

    features_env.setenv("FAKE_CODEX_FEATURES", json.dumps({feature: True}))
    app = make_app()
    result = await _consult(app, tmp_path)
    async with Client(app) as c:
        preview = await c.call_tool(
            "amicus_consult_dry_run",
            {"backend": "codex", "question": "why?", "workspace_root": str(tmp_path)},
            raise_on_error=False,
        )
    for tool, got in (("amicus_consult", result), ("amicus_consult_dry_run", preview)):
        assert got.is_error, tool
        error = got.structured_content["error"]
        assert error["code"] == "feature_pin_overridden", tool
        assert error["details"]["reason"] == reason
        assert error["repair"]["next_step"] == "correct_config"
        assert error["code"] in TOOL_DETAILS[tool]["error_codes"], tool
    assert _exec_lines(tmp_path) == []
    assert not (tmp_path / "prompt.txt").exists()


async def test_a_cli_older_than_the_requirements_probe_still_has_its_features_read(
    make_app, tmp_path, features_env
):
    """codex 0.152-0.169 cannot report its requirements, but `features list` exists there."""
    features_env.setenv("FAKE_CODEX_VERSION", "0.169.0")
    features_env.setenv("FAKE_CODEX_FEATURES", json.dumps({"remote_plugin": True}))
    result = await _consult(make_app(), tmp_path)
    assert result.is_error
    assert result.structured_content["error"]["details"]["reason"] == "remote_plugin_enabled"
    assert not (tmp_path / "probe.jsonl").exists()
    assert len(_features_lines(tmp_path)) == 1
    assert _exec_lines(tmp_path) == []


async def test_the_requirements_refusal_comes_first_and_spares_the_features_probe(
    make_app, tmp_path, features_env
):
    features_env.setenv("FAKE_CODEX_STARTUP_CONFIG", _FORCES_MEMORIES)
    features_env.setenv("FAKE_CODEX_FEATURES", json.dumps({"memories": True}))
    result = await _consult(make_app(), tmp_path)
    assert result.structured_content["error"]["details"]["reason"] == "memories_required"
    assert _features_lines(tmp_path) == []


async def test_a_run_reads_its_features_once_and_then_runs(make_app, tmp_path, features_env):
    features_env.setenv("FAKE_CODEX_FEATURES", json.dumps({"sleep_tool": True, "goals": True}))
    result = await _consult(make_app(), tmp_path)
    assert not result.is_error
    assert len(_features_lines(tmp_path)) == 1
    assert len(_exec_lines(tmp_path)) == 1


def test_the_disclosures_name_the_resolved_feature_check():
    memories, others = contract.MEMORIES_FACT, contract.DISABLED_FEATURES_FACT
    assert "managed_config.toml" in memories and "refuses" in memories
    assert "does not detect" not in memories
    assert contract.REQUIREMENTS_PROBE_CONFIG_GAP in memories
    assert "remote_plugin" in others and "refuses" in others
    assert "does not refuse for sleep_tool or goals" in others
    assert others in contract.CONTRACT.readonly_honesty_statement
    assert "managed_config.toml" in contract.APPROVAL_POLICY_FACT
    assert "does not detect" not in contract.APPROVAL_POLICY_FACT
    # Web search from the legacy layer is still undetected (#812).
    assert "does not detect" in contract.WEB_SEARCH_FACT


# --- an override codex refuses, met by a probe before exec -----------------------------------
# What codex printed on 2026-12-26, with the refused value standing in for anything an
# operator's entry can hold. `features list`, stderr, exit 1, on 0.152.0, 0.171.0 and 0.180.0:
_FEATURES_REFUSED_VARIANT = (
    "Error: failed to load bootstrap configuration\n\nCaused by:\n"
    "    unknown variant `hunter2`, expected one of `low`, `medium`, `high`\n"
    "    in `model_verbosity`\n    \n"
)
_FEATURES_REFUSED_TYPE = (
    "Error: failed to load bootstrap configuration\n\nCaused by:\n"
    "    invalid type: integer `5`, expected a boolean\n"
    "    in `tui.animations`\n    \n"
)
# From 0.175.0 on; older releases accept an unknown key here and leave it to exec. The
# startup-config probe carries the same sentence from 0.178.0 on.
_UNKNOWN_KEY_SENTENCE = (
    "unknown configuration field `bogus_key_zz` for -c/--config. "
    "Use a dedicated flag or set the key in config.toml."
)
_FEATURES_UNKNOWN_KEY = f"Error: {_UNKNOWN_KEY_SENTENCE}\n"
_STARTUP_REFUSED_VARIANT_DETAIL = (
    "unknown variant `hunter2`, expected one of `low`, `medium`, `high`\nin `model_verbosity`\n"
)


def _override_load_failure(detail: str = _STARTUP_REFUSED_VARIANT_DETAIL, **data) -> str:
    """`app-server --print-startup-config`, stdout, exit 1, on 0.171.0 and 0.180.0."""
    fields = {"filePath": None, "line": None, "column": None, "detail": detail} | data
    return _config_load_failure(**fields)


@pytest.mark.parametrize(
    ("stderr", "key"),
    [
        (_FEATURES_REFUSED_VARIANT, "model_verbosity"),
        (_FEATURES_REFUSED_TYPE, "tui.animations"),
        (_FEATURES_UNKNOWN_KEY, "bogus_key_zz"),
        # Behind codex's PATH-aliases warning, which ends in the OS error (observed on
        # 0.152.0, 0.171.0 and 0.180.0 with a read-only CODEX_HOME).
        (_PATH_ALIASES_WARNING + _FEATURES_REFUSED_VARIANT, "model_verbosity"),
        (_PATH_ALIASES_WARNING + _FEATURES_UNKNOWN_KEY, "bogus_key_zz"),
        # The warning without its error is no line codex prints, and it is read once.
        (contract.PATH_ALIASES_WARNING_LINE + "\n" + _FEATURES_REFUSED_VARIANT, None),
        (_PATH_ALIASES_WARNING * 2 + _FEATURES_REFUSED_VARIANT, None),
        (_FEATURES_REFUSED_VARIANT.replace("\n", "\r\n"), "model_verbosity"),
        ("", None),
        # Anything but the whole observed message: text before it, after it, or inside it.
        ("warning: something else\n" + _FEATURES_REFUSED_VARIANT, None),
        (_FEATURES_REFUSED_VARIANT + "Error: Unknown feature flag: goals\n", None),
        (_FEATURES_UNKNOWN_KEY + "and more\n", None),
        (_FEATURES_REFUSED_VARIANT.replace("Caused by:", "Caused by: a file"), None),
        (_FEATURES_REFUSED_VARIANT.replace("    in `model_verbosity`\n", ""), None),
        # The file form, which names a location and no key.
        (
            "Error: failed to load bootstrap configuration\n\nCaused by:\n"
            "    /h/.codex/config.toml:1:19: unknown variant `hunter2`, expected one of `low`\n",
            None,
        ),
        # A quoted line of the user's file that spells the override sentence.
        (
            "Error: failed to load bootstrap configuration\n\nCaused by:\n"
            f"    Error: {_UNKNOWN_KEY_SENTENCE}\n",
            None,
        ),
    ],
)
def test_parse_features_probe_override_rejection(stderr, key):
    assert contract.parse_features_probe_override_rejection(stderr) == key


@pytest.mark.parametrize(
    ("stdout", "key"),
    [
        (_override_load_failure(), "model_verbosity"),
        (_override_load_failure(_UNKNOWN_KEY_SENTENCE), "bogus_key_zz"),
        (
            _override_load_failure(
                "invalid type: integer `5`, expected a boolean\nin `tui.animations`\n"
            ),
            "tui.animations",
        ),
        ("", None),
        ("not json", None),
        ("[" * 100_000 + "]" * 100_000, None),
        # A location, or a part of one, is the file form's, or no shape anyone has observed.
        (_config_load_failure(detail=_STARTUP_REFUSED_VARIANT_DETAIL), None),
        (_override_load_failure(filePath="/h/.codex/config.toml"), None),
        (_override_load_failure(line=3), None),
        (_override_load_failure(column=16), None),
        (_override_load_failure(reason="cloudRequirements"), None),
        (_override_load_failure(detail=None), None),
        (_override_load_failure(detail=["in `model_verbosity`"]), None),
        (_override_load_failure("something else\n" + _STARTUP_REFUSED_VARIANT_DETAIL), None),
        (_override_load_failure(_STARTUP_REFUSED_VARIANT_DETAIL + "and more\n"), None),
        (_override_load_failure("Error: " + _UNKNOWN_KEY_SENTENCE), None),
    ],
)
def test_parse_startup_probe_override_rejection(stdout, key):
    assert contract.parse_startup_probe_override_rejection(stdout) == key


def test_a_location_field_that_is_missing_is_not_one_that_is_null():
    doc = json.loads(_override_load_failure())
    for name in ("filePath", "line", "column"):
        data = {k: v for k, v in doc["error"]["data"].items() if k != name}
        stdout = json.dumps({"error": {"data": data}})
        assert contract.parse_startup_probe_override_rejection(stdout) is None, name


def test_only_a_config_key_is_the_operators_and_never_its_value():
    extra = ("-c", "a.b=hunter2=x", "--config", ' "K" =1', "--enable", "c=d", "--profile", "e=f")
    assert contract.operator_config_keys(extra) == {"a.b", '"K"'}


_THEIRS = ("-c", "model_verbosity=hunter2")


@pytest.mark.parametrize(
    ("extra", "code"),
    [
        (_THEIRS, "extra_args_rejected"),
        (("--config", "model_verbosity=hunter2"), "extra_args_rejected"),
        # A key below the one codex names: codex 0.152.0 and 0.171.0 refuse
        # `-c model_verbosity.sub=1` as a value of `model_verbosity`.
        (("-c", "model_verbosity.x=hunter2"), "extra_args_rejected"),
        (("-c", "model_verbosity.x.y=hunter2"), "extra_args_rejected"),
        # Nobody's override, another key's, one that only starts the same, another spelling:
        # the config codex could not load is then the user's own, as before.
        ((), "user_config_rejected"),
        (("-c", "model_provider=hunter2"), "user_config_rejected"),
        (("-c", "model_verbosity_x.y=hunter2"), "user_config_rejected"),
        (("-c", "model=hunter2"), "user_config_rejected"),
        (("-c", "Model_Verbosity.x=hunter2"), "user_config_rejected"),
        (("-c", "Model_Verbosity=hunter2"), "user_config_rejected"),
        (("-c", '"model_verbosity"=hunter2'), "user_config_rejected"),
        # A feature of that name is not a config key.
        (("--enable", "model_verbosity"), "user_config_rejected"),
    ],
)
async def test_a_value_the_features_probe_refuses_is_the_operators_only_for_their_key(
    fake_codex, tmp_path, features_env, extra, code
):
    features_env.setenv("FAKE_CODEX_FEATURES_EXIT", "1")
    features_env.setenv("FAKE_CODEX_FEATURES_STDERR", _FEATURES_REFUSED_VARIANT)
    failure = await _features(fake_codex, tmp_path, extra)
    assert failure is not None and failure.code == code
    assert failure.repair is not None and failure.repair.next_step == "correct_config"
    shown = failure.detail + (failure.repair.alternative or "")
    assert "hunter2" not in shown
    assert ("(model_verbosity)" in failure.detail) is (code == "extra_args_rejected")


async def test_a_refusal_below_the_operators_key_is_not_theirs(fake_codex, tmp_path, features_env):
    """codex merges an override into the table a config file wrote: with `network_access = 5`
    under `[sandbox_workspace_write]` in config.toml and an override of the table, 0.152.0,
    0.171.0 and 0.180.0 named the file's member. So a key under the operator's is not read
    as theirs, and the config codex could not load stays the user's own."""
    features_env.setenv("FAKE_CODEX_FEATURES_EXIT", "1")
    features_env.setenv("FAKE_CODEX_FEATURES_STDERR", _FEATURES_REFUSED_TYPE)
    for theirs in ("tui={show_tooltips=true}", "tui={animations=5}"):
        failure = await _features(fake_codex, tmp_path, ("-c", theirs))
        assert failure is not None and failure.code == "user_config_rejected", theirs
    # Control: the key itself, and one below it, are theirs.
    for theirs in ("tui.animations=5", "tui.animations.x=5"):
        failure = await _features(fake_codex, tmp_path, ("-c", theirs))
        assert failure is not None and failure.code == "extra_args_rejected", theirs
        assert "(tui.animations)" in failure.detail


@pytest.mark.parametrize("written", ["bogus_key_zz", "bogus_key_zz.sub", "bogus_key_zz.a.b"])
async def test_an_unknown_key_the_features_probe_refuses_is_the_operators(
    fake_codex, tmp_path, features_env, written
):
    """codex names a dotted key only up to its first unknown segment: `-c bogus_key_zz.sub=1`
    as `bogus_key_zz` on 0.175.0 to 0.180.0. The key codex named is the one reported."""
    features_env.setenv("FAKE_CODEX_FEATURES_EXIT", "1")
    features_env.setenv("FAKE_CODEX_FEATURES_STDERR", _FEATURES_UNKNOWN_KEY)
    failure = await _features(fake_codex, tmp_path, ("-c", f"{written}=hunter2"))
    assert failure is not None and failure.code == "extra_args_rejected"
    assert "(bogus_key_zz)" in failure.detail and "hunter2" not in failure.detail
    # Control: the same message with no such override is still a probe that failed.
    other = await _features(fake_codex, tmp_path, ("-c", "model_provider=x"))
    assert other is not None and other.code == "feature_pin_overridden"
    assert other.details == {"reason": "probe_failed"}


async def _check_with(fake_codex, tmp_path, extra_args):
    return await cli.check_managed_requirements(
        str(fake_codex), cwd=str(tmp_path), env=dict(os.environ), extra_args=extra_args
    )


@pytest.mark.parametrize(
    ("stdout", "extra", "code"),
    [
        (_override_load_failure(), _THEIRS, "extra_args_rejected"),
        (
            _override_load_failure(_UNKNOWN_KEY_SENTENCE),
            ("-c", "bogus_key_zz=hunter2"),
            "extra_args_rejected",
        ),
        # codex names only the first unknown segment of a dotted key (0.178.0 to 0.180.0).
        (
            _override_load_failure(_UNKNOWN_KEY_SENTENCE),
            ("-c", "bogus_key_zz.sub=hunter2"),
            "extra_args_rejected",
        ),
        (_override_load_failure(), ("-c", "model_verbosity.sub=hunter2"), "extra_args_rejected"),
        # An ancestor of a key amicus pins is amicus's first, whoever else sits under it.
        (
            _override_load_failure(
                _UNKNOWN_KEY_SENTENCE.replace("bogus_key_zz", "sandbox_workspace_write")
            ),
            ("-c", "sandbox_workspace_write.hunter2=1"),
            "approval_pin_overridden",
        ),
        # No override of that key: the pin still cannot be confirmed, as before.
        (_override_load_failure(), (), "approval_pin_overridden"),
        (_override_load_failure(), ("-c", "model_provider=hunter2"), "approval_pin_overridden"),
        # A key amicus pins is never the operator's, whatever the variable is made to hold.
        (
            _override_load_failure(
                "unknown variant `hunter2`, expected one of `never`\nin `approval_policy`\n"
            ),
            ("-c", "approval_policy=hunter2"),
            "approval_pin_overridden",
        ),
        # A file codex names is the user's to fix even beside an override of some key.
        (_config_load_failure(), _THEIRS, "user_config_rejected"),
    ],
)
async def test_an_override_the_requirements_probe_refuses_is_the_operators_only_for_their_key(
    fake_codex, tmp_path, probe_env, stdout, extra, code
):
    probe_env.setenv("FAKE_CODEX_STARTUP_CONFIG", stdout)
    probe_env.setenv("FAKE_CODEX_STARTUP_EXIT", "1")
    failure = await _check_with(fake_codex, tmp_path, extra)
    assert failure is not None and failure.code == code
    shown = failure.detail + (failure.repair.alternative or "" if failure.repair else "")
    assert "hunter2" not in shown
    if code == "approval_pin_overridden":
        assert failure.details == {"reason": "probe_failed"}


@pytest.mark.parametrize("version", ["0.174.0", "0.160.0"], ids=["requirements", "features"])
async def test_a_refused_override_is_reported_by_the_call_and_its_dry_run_before_exec(
    make_app, tmp_path, features_env, version
):
    """Whichever probe meets the override first: the requirements probe where codex has it,
    the feature listing on a release that predates it."""
    from amicus.tools.discovery import TOOL_DETAILS

    features_env.setenv("FAKE_CODEX_VERSION", version)
    features_env.setenv("AMICUS_CODEX_EXTRA_ARGS", '-c model_verbosity="hunter2"')
    features_env.setenv("FAKE_CODEX_STARTUP_CONFIG", _override_load_failure())
    features_env.setenv("FAKE_CODEX_STARTUP_EXIT", "1")
    features_env.setenv("FAKE_CODEX_FEATURES_EXIT", "1")
    features_env.setenv("FAKE_CODEX_FEATURES_STDERR", _FEATURES_REFUSED_VARIANT)
    app = make_app()
    result = await _consult(app, tmp_path)
    async with Client(app) as c:
        preview = await c.call_tool(
            "amicus_consult_dry_run",
            {"backend": "codex", "question": "why?", "workspace_root": str(tmp_path)},
            raise_on_error=False,
        )
    for tool, got in (("amicus_consult", result), ("amicus_consult_dry_run", preview)):
        assert got.is_error, tool
        error = got.structured_content["error"]
        assert error["code"] == "extra_args_rejected", tool
        assert error["backend"] == "codex"
        assert "model_verbosity" in error["message"]
        assert "hunter2" not in json.dumps(got.structured_content), tool
        assert error["code"] in TOOL_DETAILS[tool]["error_codes"]
    assert _exec_lines(tmp_path) == []
    assert not (tmp_path / "prompt.txt").exists()
