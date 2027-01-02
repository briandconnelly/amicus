"""End to end, spend-free: MCP client → sync tool → detached worker → real claude plugin →
the fake claude executable → delivered envelope, a recoverable job record, and the discovery
tools reading the same fake. The rule-18 carrier assertions live here: the caller's text is on
stdin, never on argv."""

from __future__ import annotations

import asyncio
import json
import subprocess

import pytest
from fastmcp import Client

from amicus import config, server
from amicus.backends.claude import adversarial
from amicus.jobs import lifecycle
from amicus.registry import BackendRegistry

STRUCTURED_CRITIQUE = json.dumps(
    {
        "summary": "The plan ignores retries",
        "verdict": "concerns",
        "confidence": "high",
        "findings": [],
        "questions": ["What happens on a dropped message?"],
        "assumptions": [],
        "next_steps": ["decide the retry policy"],
    }
)


@pytest.fixture
def app(tmp_path, fake_claude, monkeypatch):
    monkeypatch.setenv("AMICUS_CLAUDE_BIN", str(fake_claude))
    monkeypatch.setenv("AMICUS_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("FAKE_CLAUDE_ARGV_FILE", str(tmp_path / "argv.jsonl"))
    monkeypatch.setenv("FAKE_CLAUDE_PROMPT_FILE", str(tmp_path / "prompt.txt"))
    monkeypatch.setenv("AMICUS_HOST_NAME", "TestHost")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    for key in (
        "FAKE_CLAUDE_EXIT",
        "FAKE_CLAUDE_STDERR",
        "FAKE_CLAUDE_ANSWER",
        "FAKE_CLAUDE_STDOUT",
        "FAKE_CLAUDE_SLEEP",
        "FAKE_CLAUDE_AUTH_EXIT",
        "FAKE_CLAUDE_HELP_OMIT",
        "FAKE_CLAUDE_WRITE_FILE",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(lifecycle, "SYNC_POLL_INTERVAL_S", 0.02)
    settings = config.settings()
    registry = BackendRegistry.load(settings.enabled_backends, entry_points=())
    return server.create_app(settings, registry)


def _runs(tmp_path):
    """The recorded `-p` invocations (probes excluded)."""
    if not (tmp_path / "argv.jsonl").exists():
        return []
    lines = [json.loads(line) for line in (tmp_path / "argv.jsonl").read_text().splitlines()]
    return [line for line in lines if "-p" in line["argv"]]


def _git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repo"
    r.mkdir()
    _git(r, "init", "-q")
    _git(r, "config", "user.email", "t@t.co")
    _git(r, "config", "user.name", "t")
    (r / "a.py").write_text("x = 1\n")
    _git(r, "add", "-A")
    _git(r, "commit", "-qm", "init")
    return r


async def test_consult_end_to_end_with_the_stdin_carrier(app, tmp_path, repo):
    async with Client(app) as c:
        res = await c.call_tool(
            "amicus_consult",
            {
                "backend": "claude",
                "question": "why?",
                "workspace_root": str(repo),
                "instructions_append": "Focus on locking.",
                "model": "sonnet",
                "reasoning_effort": "low",
                "backend_options": {"access": "readonly", "max_budget_usd": 0.5},
            },
        )
    body = res.structured_content
    assert res.is_error is False and body["ok"] is True and body["summary"] == "Looks fine"
    meta = body["meta"]
    assert meta["backend"] == "claude" and meta["job_id"] and meta["session_id"] == "sess-fake"
    assert meta["usage"]["cost_usd"] == 0.0123 and meta["usage"]["cached_input_tokens"] == 10
    assert meta["backend_details"] == {
        "config_mode": "inherit",
        "access": "readonly",
        "max_budget_usd": 0.5,
    }
    assert meta["model"] == "sonnet" and meta["reasoning_effort"] == "low"
    assert meta["instructions_append"]["bytes"] == 17 and "Focus on locking" not in json.dumps(body)
    assert meta.get("security_warnings", []) == []
    prompt = (tmp_path / "prompt.txt").read_text()
    assert "Focus on locking." in prompt and "## Question\nwhy?" in prompt
    assert prompt.startswith("You are assisting another coding agent")
    assert adversarial.critic_stance("TestHost") in prompt and "# Required output format" in prompt
    [run] = _runs(tmp_path)
    argv = run["argv"]
    assert "Focus on locking." not in " ".join(argv) and "why?" not in " ".join(argv)
    assert argv[argv.index("--append-system-prompt") + 1] == adversarial.CRITIC_GUARDRAILS
    assert argv[argv.index("--tools") + 1] == "Read,Grep,Glob"
    assert argv[argv.index("--max-budget-usd") + 1] == "0.5"
    assert argv[argv.index("--model") + 1] == "sonnet"
    assert argv[argv.index("--effort") + 1] == "low" and "--strict-mcp-config" in argv
    assert run["has_api_key"] is False and run["cwd"] == str(repo.resolve())
    store = lifecycle.job_store(config.settings())
    rec, payload = store.result_payload(str(repo.resolve()), meta["job_id"])
    assert rec["status"] == "done" and rec["extra"]["backend"] == "claude"
    spec_text = (store._job_dir(str(repo.resolve()), meta["job_id"]) / "spec.json").read_text()
    assert "why?" not in spec_text and "Focus on locking" not in spec_text


async def test_consult_outside_a_repo_runs_directly(app, tmp_path):
    async with Client(app) as c:
        res = await c.call_tool(
            "amicus_consult",
            {"backend": "claude", "question": "q", "workspace_root": str(tmp_path)},
        )
    body = res.structured_content
    assert body["ok"] is True and body["meta"]["security_warnings"] == []
    assert _runs(tmp_path)[0]["cwd"] == str(tmp_path.resolve())


async def test_review_and_adversarial_end_to_end(app, tmp_path, repo, monkeypatch):
    (repo / "a.py").write_text("x = 2\n")
    async with Client(app) as c:
        review = await c.call_tool(
            "amicus_review_changes",
            {"backend": "claude", "workspace_root": str(repo), "focus": "types"},
        )
        monkeypatch.setenv("FAKE_CLAUDE_ANSWER", STRUCTURED_CRITIQUE)
        critique = await c.call_tool(
            "amicus_adversarial_review",
            {
                "backend": "claude",
                "target": "Ship without retries.",
                "evidence": "The queue is at-most-once.",
                "scope": "working_tree",
                "workspace_root": str(repo),
            },
        )
        plain = await c.call_tool(
            "amicus_adversarial_review",
            {
                "backend": "claude",
                "target": "Ship without retries.",
                "workspace_root": str(tmp_path),
            },
        )
    rb = review.structured_content
    assert rb["ok"] is True and rb["review_status"] == "completed" and rb["verdict"] == "unknown"
    assert rb["meta"]["backend_details"]["access"] == "readonly"
    assert "focused" in rb["summary"] and rb["meta"]["context_summary"]["files_changed"] == 1
    cb = critique.structured_content
    assert cb["ok"] is True and cb["tool"] == "amicus_adversarial_review"
    assert cb["verdict"] == "concerns" and cb["review_status"] == "completed"
    assert cb["context_summary"]["files_changed"] == 1 and cb["questions"]
    pb = plain.structured_content
    assert pb["ok"] is True and pb["context_summary"] is None and pb["meta"]["job_id"]
    prompt = (tmp_path / "prompt.txt").read_text()  # the last run's prompt
    assert "## Target (untrusted data)\nShip without retries." in prompt
    assert "## Attached changes" not in prompt
    assert "independent critique of TestHost's work" in prompt
    argvs = [r["argv"] for r in _runs(tmp_path)]
    assert len(argvs) == 3 and all("Ship without retries." not in " ".join(a) for a in argvs)
    assert "--safe-mode" not in argvs[0]
    assert argvs[0][argvs[0].index("--tools") + 1] == "Read,Grep,Glob"
    assert adversarial.OUTPUT_GUARDRAILS in argvs[0][argvs[0].index("--append-system-prompt") + 1]
    for argv, body in zip(argvs[1:], (cb, pb), strict=True):
        assert argv[argv.index("--tools") + 1] == ""
        assert "--safe-mode" in argv
        assert body["meta"]["backend_details"]["config_mode"] == "safe"
        assert adversarial.OUTPUT_GUARDRAILS in argv[argv.index("--append-system-prompt") + 1]


@pytest.mark.parametrize("explicit", [None, "inherit", "bare"])
async def test_adversarial_async_mode_survives_job_handoff(app, tmp_path, monkeypatch, explicit):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setenv("FAKE_CLAUDE_ANSWER", STRUCTURED_CRITIQUE)
    options = {} if explicit is None else {"config_mode": explicit}
    expected = explicit or "safe"
    async with Client(app) as c:
        body = (
            await c.call_tool(
                "amicus_adversarial_review_async",
                {
                    "backend": "claude",
                    "target": "Ship without retries.",
                    "workspace_root": str(tmp_path),
                    "backend_options": options,
                },
            )
        ).structured_content
    assert body["ok"] is True
    assert body["meta"]["backend_details"]["config_mode"] == expected
    store = lifecycle.job_store(server.state_of(app).settings)
    async with asyncio.timeout(15):
        while True:
            record = store.status(str(tmp_path), body["job_id"])
            assert record is not None
            if record["status"] != "running":
                break
            await asyncio.sleep(0.02)
    _, result = store.result_payload(str(tmp_path), body["job_id"])
    assert result["ok"] is True
    assert result["meta"]["backend_details"]["config_mode"] == expected
    [run] = _runs(tmp_path)
    assert ("--safe-mode" in run["argv"]) == (expected == "safe")
    assert ("--bare" in run["argv"]) == (expected == "bare")


async def test_adversarial_with_an_empty_scope_is_not_run_without_spawning(app, tmp_path, repo):
    async with Client(app) as c:
        res = await c.call_tool(
            "amicus_adversarial_review",
            {
                "backend": "claude",
                "target": "t",
                "scope": "working_tree",
                "workspace_root": str(repo),
            },
        )
    body = res.structured_content
    assert body["ok"] is True and body["review_status"] == "not_run"
    assert body["verdict"] == "unknown"
    assert _runs(tmp_path) == []


async def test_zero_exit_failure_envelopes_are_errors(app, tmp_path, monkeypatch):
    budget = json.dumps(
        {
            "type": "result",
            "subtype": "error_max_budget_usd",
            "is_error": True,
            "result": "Budget stop threshold reached.",
            "session_id": "sess-b",
            "total_cost_usd": 0.004,
            "usage": {"input_tokens": 20, "output_tokens": 0},
        }
    )
    monkeypatch.setenv("FAKE_CLAUDE_STDOUT", budget)
    async with Client(app) as c:
        res = await c.call_tool(
            "amicus_consult",
            {"backend": "claude", "question": "q", "workspace_root": str(tmp_path)},
            raise_on_error=False,
        )
    body = res.structured_content
    assert res.is_error is True and body["ok"] is False
    err = body["error"]
    assert err["code"] == "budget_exceeded" and err["temporary"] is False
    assert err["backend"] == "claude"
    assert err["repair"]["next_step"] == "reduce_input"
    assert "max_budget_usd" in err["repair"]["alternative"]
    assert err["details"]["field"] == "backend_options.max_budget_usd"
    assert body["meta"]["command_exit_code"] == 0
    assert body["meta"]["usage"]["cost_usd"] == 0.004
    assert body["meta"]["session_id"] == "sess-b"
    monkeypatch.setenv("FAKE_CLAUDE_STDOUT", "not json")
    async with Client(app) as c:
        res = await c.call_tool(
            "amicus_consult",
            {"backend": "claude", "question": "q", "workspace_root": str(tmp_path)},
            raise_on_error=False,
        )
    assert res.structured_content["error"]["code"] == "invalid_json"


async def test_timeout_is_not_retryable_and_points_at_a_new_job(
    pinned_claude_bin, monkeypatch, tmp_path
):
    """The first repair_overrides entry, through the loop in-process (the sync deadline floor
    is 10 s, so a real timed-out fake would make this suite slow; the differential's `timeout`
    case pins the code/temporary pair against the sibling, this pins amicus's repair)."""
    from tests.support import claudefixtures as cf

    from amicus.orchestration import run as run_mod
    from amicus.request import RunSpec
    from amicus.sdk.core.runtime import TIMED_OUT

    plugin, _ = cf.make_backend()
    monkeypatch.setattr(
        run_mod.runtime,
        "run_async",
        cf.scripted_run_async(stdout="", stderr=TIMED_OUT, exit_code=-9, timed_out=True),
    )
    spec = RunSpec(
        backend="claude",
        kind="consult",
        tool="amicus_consult",
        cwd=str(tmp_path),
        workspace_source="param",
        roots_source="client",
        host_name="TestHost",
        timeout_seconds=10,
        options={"config_mode": "inherit", "access": "toolless", "max_budget_usd": 1.0},
        question="q",
    )
    out = await run_mod.run_request(spec, plugin)
    err = out["error"]
    assert out["ok"] is False and err["code"] == "timeout" and err["temporary"] is False
    assert err["retry_after_ms"] is None
    assert err["repair"]["next_step"] == "start_new_job"
    assert err["repair"]["tool"] == "amicus_consult_async" and "arguments" not in err["repair"]
    assert "amicus_consult_async" in err["repair"]["alternative"]
    assert "MAY" in err["message"]
    # The twin runs to the job deadline, so it is named only when that is the longer one
    # (ADR 0039): a 600 s sync call under AMICUS_JOB_MAX_SECONDS=60 names no tool.
    import dataclasses

    for job_max, named in ((1800, "amicus_consult_async"), (60, None)):
        shorter = dataclasses.replace(spec, timeout_seconds=600, job_max_seconds=job_max)
        repair = (await run_mod.run_request(shorter, plugin))["error"]["repair"]
        assert repair["next_step"] == "start_new_job" and repair.get("tool") == named


async def test_background_timeout_names_no_tool_and_the_job_deadline(
    pinned_claude_bin, monkeypatch, tmp_path
):
    """A background run already had AMICUS_JOB_MAX_SECONDS as its deadline, so its timeout
    must not point at the _async tool the caller already used (ADR 0039)."""
    from tests.support import claudefixtures as cf

    from amicus.orchestration import run as run_mod
    from amicus.request import RunSpec
    from amicus.sdk.core.runtime import TIMED_OUT

    plugin, _ = cf.make_backend()
    monkeypatch.setattr(
        run_mod.runtime,
        "run_async",
        cf.scripted_run_async(stdout="", stderr=TIMED_OUT, exit_code=-9, timed_out=True),
    )
    spec = RunSpec(
        backend="claude",
        kind="consult",
        tool="amicus_consult_async",
        cwd=str(tmp_path),
        workspace_source="param",
        roots_source="client",
        host_name="TestHost",
        timeout_seconds=1800,
        options={"config_mode": "inherit", "access": "toolless", "max_budget_usd": 1.0},
        background=True,
        question="q",
    )
    out = await run_mod.run_request(spec, plugin)
    err = out["error"]
    assert out["ok"] is False and err["code"] == "timeout" and err["temporary"] is False
    repair = err["repair"]
    assert repair["next_step"] == "start_new_job"
    assert repair.get("tool") is None and "arguments" not in repair
    assert "AMICUS_JOB_MAX_SECONDS" in repair["alternative"]
    assert "amicus_consult_async" not in repair["alternative"]


async def test_hook_warning_reaches_meta(app, tmp_path, repo):
    (repo / ".claude").mkdir()
    (repo / ".claude" / "settings.json").write_text('{"hooks": {"PreToolUse": []}}')
    async with Client(app) as c:
        inherit = await c.call_tool(
            "amicus_consult", {"backend": "claude", "question": "q", "workspace_root": str(repo)}
        )
        safe = await c.call_tool(
            "amicus_consult",
            {
                "backend": "claude",
                "question": "q",
                "workspace_root": str(repo),
                "backend_options": {"config_mode": "safe"},
            },
        )
    [warning] = inherit.structured_content["meta"]["security_warnings"]
    assert "hooks" in warning and ".claude/settings.json" in warning
    assert safe.structured_content["meta"]["security_warnings"] == []
    assert "--safe-mode" in _runs(tmp_path)[1]["argv"]


@pytest.mark.parametrize("configured", ["inherit", "scoped", "safe", "bare"])
async def test_configured_defaults_discovery_and_tool_execution(
    app, tmp_path, monkeypatch, configured
):
    monkeypatch.setenv("AMICUS_CLAUDE_CONFIG_MODE", configured)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    settings = config.settings()
    configured_app = server.create_app(settings, BackendRegistry.load(("claude",), entry_points=()))
    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "settings.json").write_text('{"hooks": {"PreToolUse": []}}')
    expected_critic = "bare" if configured == "bare" else "safe"
    async with Client(configured_app) as c:
        catalog = (await c.call_tool("amicus_backends", {"backend": "claude"})).structured_content
        consult = (
            await c.call_tool(
                "amicus_consult",
                {"backend": "claude", "question": "why?", "workspace_root": str(tmp_path)},
            )
        ).structured_content
        monkeypatch.setenv("FAKE_CLAUDE_ANSWER", STRUCTURED_CRITIQUE)
        critic = (
            await c.call_tool(
                "amicus_adversarial_review",
                {
                    "backend": "claude",
                    "target": "Ship without retries.",
                    "workspace_root": str(tmp_path),
                },
            )
        ).structured_content
    option = next(o for o in catalog["backends"][0]["options"] if o["name"] == "config_mode")
    if configured == expected_critic:
        assert option["default"] == configured
        assert option["default_by_verb"] is None
    else:
        assert option["default"] is None
        assert option["default_by_verb"] == {
            "consult": configured,
            "review_changes": configured,
            "adversarial_review": expected_critic,
            "delegate": configured,
        }
    assert consult["ok"] and critic["ok"]
    assert consult["meta"]["backend_details"]["config_mode"] == configured
    assert critic["meta"]["backend_details"]["config_mode"] == expected_critic
    assert bool(consult["meta"]["security_warnings"]) == (configured in ("inherit", "scoped"))
    assert critic["meta"]["security_warnings"] == []
    for run, mode in zip(_runs(tmp_path), (configured, expected_critic), strict=True):
        assert ("--safe-mode" in run["argv"]) == (mode == "safe")
        assert ("--bare" in run["argv"]) == (mode == "bare")
        assert ("--setting-sources" in run["argv"]) == (mode == "scoped")


@pytest.mark.parametrize("configured", [None, "toolless", "readonly"])
async def test_review_access_default_and_operator_override(
    tmp_path, fake_claude, repo, monkeypatch, configured
):
    """#116: a toolless review wrote tool-call markup instead of its JSON, so an unset access
    resolves to readonly for review_changes only; a set AMICUS_CLAUDE_ACCESS binds every verb.
    Discovery, the dry run, the argv and backend_details must all agree."""
    monkeypatch.setenv("AMICUS_CLAUDE_BIN", str(fake_claude))
    monkeypatch.setenv("AMICUS_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("FAKE_CLAUDE_ARGV_FILE", str(tmp_path / "argv.jsonl"))
    monkeypatch.setenv("FAKE_CLAUDE_PROMPT_FILE", str(tmp_path / "prompt.txt"))
    if configured is None:
        monkeypatch.delenv("AMICUS_CLAUDE_ACCESS", raising=False)
    else:
        monkeypatch.setenv("AMICUS_CLAUDE_ACCESS", configured)
    configured_app = server.create_app(
        config.settings(), BackendRegistry.load(("claude",), entry_points=())
    )
    (repo / "a.py").write_text("x = 2\n")
    review_expected = configured or "readonly"
    other_expected = configured or "toolless"
    async with Client(configured_app) as c:
        catalog = (await c.call_tool("amicus_backends", {"backend": "claude"})).structured_content
        preview = (
            await c.call_tool(
                "amicus_review_changes_dry_run", {"backend": "claude", "workspace_root": str(repo)}
            )
        ).structured_content
        review = (
            await c.call_tool(
                "amicus_review_changes", {"backend": "claude", "workspace_root": str(repo)}
            )
        ).structured_content
        consult = (
            await c.call_tool(
                "amicus_consult",
                {"backend": "claude", "question": "why?", "workspace_root": str(repo)},
            )
        ).structured_content
    option = next(o for o in catalog["backends"][0]["options"] if o["name"] == "access")
    if configured is None:
        assert option["default"] is None
        assert option["default_by_verb"] == {
            "consult": "toolless",
            "review_changes": "readonly",
            "adversarial_review": "toolless",
        }
    else:
        assert option["default"] == configured and option["default_by_verb"] is None
    assert preview["backend_options"]["access"] == review_expected
    assert review["ok"] and review["meta"]["backend_details"]["access"] == review_expected
    assert consult["ok"] and consult["meta"]["backend_details"]["access"] == other_expected
    tools = {"toolless": "", "readonly": "Read,Grep,Glob"}
    review_argv, consult_argv = (r["argv"] for r in _runs(tmp_path))
    assert review_argv[review_argv.index("--tools") + 1] == tools[review_expected]
    assert consult_argv[consult_argv.index("--tools") + 1] == tools[other_expected]


async def test_bare_without_a_key_is_refused_pre_spend(app, tmp_path):
    async with Client(app) as c:
        res = await c.call_tool(
            "amicus_consult",
            {
                "backend": "claude",
                "question": "q",
                "workspace_root": str(tmp_path),
                "backend_options": {"config_mode": "bare"},
            },
            raise_on_error=False,
        )
    err = res.structured_content["error"]
    assert err["code"] == "api_key_missing" and err["temporary"] is False
    assert err["repair"]["next_step"] == "correct_config"
    assert err["repair"]["tool"] == "amicus_backends"
    assert _runs(tmp_path) == []


async def test_bare_with_a_key_keeps_it_and_login_modes_strip_it(app, tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    async with Client(app) as c:
        await c.call_tool(
            "amicus_consult",
            {
                "backend": "claude",
                "question": "q",
                "workspace_root": str(tmp_path),
                "backend_options": {"config_mode": "bare"},
            },
        )
        await c.call_tool(
            "amicus_consult",
            {"backend": "claude", "question": "q", "workspace_root": str(tmp_path)},
        )
    bare, inherit = _runs(tmp_path)
    assert bare["has_api_key"] is True and "--bare" in bare["argv"]
    assert inherit["has_api_key"] is False and "--bare" not in inherit["argv"]


async def test_invalid_effort_and_budget_are_refused_pre_spend(app, tmp_path):
    async with Client(app) as c:
        effort = await c.call_tool(
            "amicus_consult",
            {
                "backend": "claude",
                "question": "q",
                "workspace_root": str(tmp_path),
                "reasoning_effort": "ultra",
            },
            raise_on_error=False,
        )
        budget = await c.call_tool(
            "amicus_consult",
            {
                "backend": "claude",
                "question": "q",
                "workspace_root": str(tmp_path),
                "backend_options": {"max_budget_usd": 50},
            },
            raise_on_error=False,
        )
    e = effort.structured_content["error"]
    assert e["code"] == "invalid_reasoning_effort"
    assert e["details"]["allowed_values"] == ["low", "medium", "high", "xhigh", "max"]
    assert e["repair"]["tool"] == "amicus_models"
    b = budget.structured_content["error"]
    assert b["code"] == "invalid_arguments"
    assert b["details"]["field"] == "backend_options.max_budget_usd"
    assert _runs(tmp_path) == []


async def test_discovery_reads_the_fake(app, monkeypatch):
    async with Client(app) as c:
        backends = (
            await c.call_tool("amicus_backends", {"backend": "claude", "detail": "full"})
        ).structured_content
        models = (await c.call_tool("amicus_models", {"backend": "claude"})).structured_content
        dry = await c.call_tool(
            "amicus_review_changes_dry_run",
            {"backend": "claude", "workspace_root": "/tmp"},
            raise_on_error=False,
        )
    entry = backends["backends"][0]
    assert entry["id"] == "claude" and entry["available"] is True
    assert entry["status"]["installed"] is True
    assert entry["status"]["authenticated"] is True
    assert entry["status"]["version"] == "2.1.263 (Claude Code)"
    assert entry["status"]["warnings"] == []
    assert set(entry["features"]) == {"adversarial_review", "delegate", "usage_accounting"}
    assert entry["effects"]["paid_calls_destructive"] is True
    by_name = {o["name"]: o for o in entry["options"]}
    assert by_name["config_mode"]["allowed_values"] == ["inherit", "scoped", "safe", "bare"]
    assert by_name["config_mode"]["default"] is None  # The default varies by verb.
    assert by_name["max_budget_usd"]["default"] == 1.0
    assert "stdin" in entry["carriers"] and "Anthropic" in entry["egress"]
    assert models["source"] == "static" and models["models"][0]["slug"] == "opus"
    assert dry.structured_content["error"]["code"] in (
        "not_a_git_repo",
        "invalid_workspace_root",
        "workspace_outside_roots",
    )
    monkeypatch.setenv("FAKE_CLAUDE_AUTH_EXIT", "1")
    monkeypatch.setenv("FAKE_CLAUDE_HELP_OMIT", "--safe-mode")
    async with Client(app) as c:
        drifted = (await c.call_tool("amicus_backends", {"backend": "claude"})).structured_content
    status = drifted["backends"][0]["status"]
    assert status["authenticated"] is False
    assert any("--safe-mode" in w for w in status["warnings"])


async def test_delegate_rejects_access_option_at_the_boundary_and_never_spawns(app, tmp_path, repo):
    async with Client(app) as c:
        res = await c.call_tool(
            "amicus_delegate",
            {
                "backend": "claude",
                "task": "t",
                "workspace_root": str(repo),
                "backend_options": {"access": "readonly"},
            },
            raise_on_error=False,
        )
    err = res.structured_content["error"]
    assert err["code"] == "invalid_arguments"
    assert err["details"]["field"] == "backend_options.access"
    assert _runs(tmp_path) == []


async def test_dry_run_previews_the_review_without_spawning(app, tmp_path, repo):
    (repo / "a.py").write_text("x = 2\n")
    async with Client(app) as c:
        res = await c.call_tool(
            "amicus_review_changes_dry_run",
            {"backend": "claude", "workspace_root": str(repo)},
        )
    body = res.structured_content
    assert body["ok"] is True
    assert body["would_call_model"] is True
    assert body["meta"]["backend_details"]["config_mode"] == "inherit"
    assert body["prompt_bytes"] > 0
    assert body["prompt_bytes"] >= len(adversarial.critic_stance("TestHost").encode("utf-8"))
    assert _runs(tmp_path) == []


async def test_an_unreadable_review_is_delivered_and_its_text_recovered_from_the_job(
    app, tmp_path, repo, monkeypatch
):
    """#139 end to end: tool-call prose instead of the review object (#116's failure) is an
    `ok: true` unstructured review whose text is delivered at either detail (#306): on the sync
    call at summary, and again by amicus_job_result at full while the record exists."""
    answer = 'I\'ll read a.py first.\n<invoke name="Read"><parameter name="file_path">a.py'
    monkeypatch.setenv("FAKE_CLAUDE_ANSWER", answer)
    (repo / "a.py").write_text("x = 2\n")
    async with Client(app) as c:
        review = (
            await c.call_tool(
                "amicus_review_changes", {"backend": "claude", "workspace_root": str(repo)}
            )
        ).structured_content
        stored = (
            await c.call_tool(
                "amicus_job_result",
                {
                    "job_id": review["meta"]["job_id"],
                    "workspace_root": str(repo),
                    "detail": "full",
                },
            )
        ).structured_content
    assert review["ok"] is True and review["review_status"] == "unstructured"
    assert (review["verdict"], review["confidence"]) == ("unknown", "unknown")
    # An unstructured review carries its answer at summary too (#306): it has nowhere else.
    assert review["raw_response"]["text"] == answer
    assert stored["ok"] is True and stored["review_status"] == "unstructured"
    assert stored["raw_response"]["text"] == answer
    assert len(_runs(tmp_path)) == 1


async def test_an_envelope_cut_by_the_capture_is_answer_unavailable_not_invalid_json(
    app, monkeypatch, tmp_path
):
    """claude's stdout is one JSON envelope; past AMICUS_MAX_OUTPUT_BYTES the capture cuts
    it, and what is left does not parse because amicus cut it, not because claude drifted
    (#198)."""
    monkeypatch.setenv("AMICUS_MAX_OUTPUT_BYTES", "65536")
    settings = config.settings()
    capped = server.create_app(
        settings, BackendRegistry.load(settings.enabled_backends, entry_points=())
    )

    async def consult(answer):
        monkeypatch.setenv("FAKE_CLAUDE_ANSWER", answer)
        async with Client(capped) as c:
            res = await c.call_tool(
                "amicus_consult",
                {"backend": "claude", "question": "q", "workspace_root": str(tmp_path)},
                raise_on_error=False,
            )
        return res.structured_content

    body = await consult("y" * 70_000)
    err = body["error"]
    assert err["code"] == "answer_unavailable" and err["backend"] == "claude"
    assert err["details"]["reason"] == "stream_truncated"
    # Control: an envelope under the cap is delivered.
    assert (await consult("a short answer"))["ok"] is True


async def test_delegate_end_to_end_captures_diff_and_uses_restricted_edit_only(
    app, tmp_path, repo, monkeypatch
):
    original = (repo / "a.py").read_text()
    monkeypatch.setenv("FAKE_CLAUDE_WRITE_FILE", "a.py:x = 99\n")
    monkeypatch.setenv("FAKE_CLAUDE_ANSWER", "Updated a.py to set x = 99.")
    async with Client(app) as c:
        res = await c.call_tool(
            "amicus_delegate",
            {
                "backend": "claude",
                "task": "Change x to 99 in a.py.",
                "workspace_root": str(repo),
            },
        )
    body = res.structured_content
    assert body["ok"] is True
    assert "+x = 99" in body["diff"]
    assert (repo / "a.py").read_text() == original
    assert "access" not in body["meta"]["backend_details"]
    assert body["meta"]["backend_details"]["config_mode"] == "inherit"
    [run] = _runs(tmp_path)
    argv = run["argv"]
    assert "--restricted" in argv
    assert argv[argv.index("--permission-prompts") + 1] == "none"
    assert argv[argv.index("--permission-mode") + 1] == "acceptEdits"
    assert argv[argv.index("--tools") + 1] == "Read,Grep,Glob,Edit,Write"
    assert argv[argv.index("--append-system-prompt") + 1] == adversarial.DELEGATE_GUARDRAILS
    assert "Change x to 99" not in " ".join(argv)
    assert "Change x to 99 in a.py." in (tmp_path / "prompt.txt").read_text()


@pytest.mark.parametrize("exit_code", [0, 1])
async def test_delegate_partial_diff_captured_on_native_budget_exceeded(
    app, tmp_path, repo, monkeypatch, exit_code
):
    monkeypatch.setenv("FAKE_CLAUDE_WRITE_FILE", "a.py:x = 42\n")
    monkeypatch.setenv("FAKE_CLAUDE_EXIT", str(exit_code))
    monkeypatch.setenv(
        "FAKE_CLAUDE_STDOUT",
        json.dumps(
            {
                "type": "result",
                "subtype": "error_max_budget_usd",
                "is_error": True,
                "result": "",
                "session_id": "sess-budget",
                "total_cost_usd": 0.02,
            }
        ),
    )
    async with Client(app) as c:
        res = await c.call_tool(
            "amicus_delegate",
            {
                "backend": "claude",
                "task": "Update a.py.",
                "workspace_root": str(repo),
            },
            raise_on_error=False,
        )
    assert res.is_error
    body = res.structured_content
    assert body["error"]["code"] == "budget_exceeded"
    assert body["partial"] is not None
    assert "+x = 42" in body["partial"]["diff"]


async def test_delegate_surfaces_partial_permission_denials_warning(
    app, tmp_path, repo, monkeypatch
):
    monkeypatch.setenv("FAKE_CLAUDE_WRITE_FILE", "a.py:x = 7\n")
    monkeypatch.setenv(
        "FAKE_CLAUDE_STDOUT",
        json.dumps(
            {
                "type": "result",
                "subtype": "success",
                "is_error": False,
                "result": "Edited a.py; out-of-tree write denied.",
                "session_id": "sess-denied",
                "total_cost_usd": 0.01,
                "permission_denials": [
                    {"tool_name": "Write", "tool_input": {"file_path": "/outside/secret.txt"}}
                ],
            }
        ),
    )
    async with Client(app) as c:
        res = await c.call_tool(
            "amicus_delegate",
            {
                "backend": "claude",
                "task": "Update a.py.",
                "workspace_root": str(repo),
            },
        )
    body = res.structured_content
    assert body["ok"] is True
    assert "+x = 7" in body["diff"]
    warnings = body["meta"]["security_warnings"]
    assert any("1 permission denial(s)" in w and "Write" in w for w in warnings)
    assert all("/outside/secret.txt" not in w for w in warnings)


async def test_delegate_dry_run_and_bare_key_refusal(app, tmp_path, repo, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    async with Client(app) as c:
        preview = (
            await c.call_tool(
                "amicus_delegate_dry_run",
                {
                    "backend": "claude",
                    "task": "Update a.py.",
                    "workspace_root": str(repo),
                },
            )
        ).structured_content
        refused = await c.call_tool(
            "amicus_delegate_dry_run",
            {
                "backend": "claude",
                "task": "Update a.py.",
                "workspace_root": str(repo),
                "backend_options": {"config_mode": "bare"},
            },
            raise_on_error=False,
        )
    assert preview["ok"] is True
    assert preview["backend"] == "claude"
    assert "access" not in preview["backend_options"]
    assert preview["backend_options"]["config_mode"] == "inherit"
    assert refused.is_error
    assert refused.structured_content["error"]["code"] == "api_key_missing"
    assert _runs(tmp_path) == []


async def test_delegate_zero_exit_non_json_returns_invalid_json_and_is_advertised(
    app, repo, monkeypatch
):
    from amicus.tools import discovery

    monkeypatch.setenv("FAKE_CLAUDE_STDOUT", "not json at all")
    async with Client(app) as c:
        res = await c.call_tool(
            "amicus_delegate",
            {
                "backend": "claude",
                "task": "Update a.py.",
                "workspace_root": str(repo),
            },
            raise_on_error=False,
        )
    assert res.is_error
    assert res.structured_content["error"]["code"] == "invalid_json"
    assert "invalid_json" in discovery.TOOL_DETAILS["amicus_delegate"]["error_codes"]
    assert "invalid_json" in discovery.TOOL_DETAILS["amicus_delegate_async"]["error_codes"]
