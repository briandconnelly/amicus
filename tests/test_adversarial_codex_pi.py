"""End-to-end unit tests for amicus_adversarial_review(_async) on codex and pi using
the fake CLI executables."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from fastmcp import Client

from amicus import config, server
from amicus.jobs import lifecycle
from amicus.orchestration import isolation
from amicus.registry import BackendRegistry

PI_MODEL = "openrouter/moonshotai/kimi-k3"

STRUCTURED_CRITIQUE = json.dumps(
    {
        "summary": "The plan omits rollback handling.",
        "verdict": "concerns",
        "confidence": "high",
        "findings": [
            {
                "title": "Missing rollback path",
                "severity": "high",
                "file": "a.py",
                "line": 1,
                "evidence": "target proposes irreversible migration",
                "suggestion": "add a reversible migration step",
            }
        ],
        "questions": ["Is downtime acceptable?"],
        "assumptions": ["Traffic continues during deploy."],
        "next_steps": ["Write a rollback script."],
    }
)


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


@pytest.fixture
def codex_app(tmp_path, fake_codex, monkeypatch):
    monkeypatch.setenv("AMICUS_CODEX_BIN", str(fake_codex))
    monkeypatch.setenv("AMICUS_STATE_DIR", str(tmp_path / "state-codex"))
    monkeypatch.setenv("FAKE_CODEX_ARGV_FILE", str(tmp_path / "codex-argv.jsonl"))
    monkeypatch.setenv("FAKE_CODEX_STDIN_FILE", str(tmp_path / "codex-stdin.txt"))
    monkeypatch.setenv("AMICUS_HOST_NAME", "TestHost")
    for key in (
        "FAKE_CODEX_EXIT",
        "FAKE_CODEX_STDERR",
        "FAKE_CODEX_ANSWER",
        "FAKE_CODEX_WRITE",
        "FAKE_CODEX_WRITE_CONTENT",
        "FAKE_CODEX_EVENTS",
        "FAKE_CODEX_ANSWER_MODE",
        "FAKE_CODEX_ANSWER_BYTES",
        "FAKE_CODEX_WAIT_FOR",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(lifecycle, "SYNC_POLL_INTERVAL_S", 0.02)
    settings = config.settings()
    return server.create_app(
        settings, BackendRegistry.load(settings.enabled_backends, entry_points=())
    )


@pytest.fixture
def pi_app(tmp_path, fake_pi, monkeypatch):
    monkeypatch.setenv("AMICUS_PI_BIN", str(fake_pi))
    monkeypatch.setenv("AMICUS_PI_MODEL", PI_MODEL)
    monkeypatch.setenv("AMICUS_STATE_DIR", str(tmp_path / "state-pi"))
    monkeypatch.setenv("FAKE_PI_ARGV_FILE", str(tmp_path / "pi-argv.jsonl"))
    monkeypatch.setenv("FAKE_PI_STDIN_FILE", str(tmp_path / "pi-stdin.txt"))
    monkeypatch.setenv("AMICUS_HOST_NAME", "TestHost")
    for key in (
        "FAKE_PI_EXIT",
        "FAKE_PI_STDERR",
        "FAKE_PI_ANSWER",
        "FAKE_PI_WRITE",
        "FAKE_PI_EVENTS",
        "FAKE_PI_AUTH",
        "FAKE_PI_MODELS",
        "FAKE_PI_VERSION",
        "FAKE_PI_HELP_FILE",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(lifecycle, "SYNC_POLL_INTERVAL_S", 0.02)
    settings = config.settings()
    return server.create_app(
        settings, BackendRegistry.load(settings.enabled_backends, entry_points=())
    )


def _codex_runs(tmp_path):
    path = tmp_path / "codex-argv.jsonl"
    if not path.exists():
        return []
    return [
        json.loads(line) for line in path.read_text().splitlines() if "exec" in json.loads(line)
    ]


def _pi_runs(tmp_path):
    path = tmp_path / "pi-argv.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if "-p" in json.loads(line)]


# --- Codex adversarial review ------------------------------------------------------------


async def test_codex_adversarial_review_full_payload_and_posture(
    codex_app, tmp_path, repo, monkeypatch
):
    (repo / "a.py").write_text("x = 2\n")
    monkeypatch.setenv("FAKE_CODEX_ANSWER", STRUCTURED_CRITIQUE)
    async with Client(codex_app) as c:
        res = await c.call_tool(
            "amicus_adversarial_review",
            {
                "backend": "codex",
                "target": "Drop rollback scripts to ship faster.",
                "evidence": "Migrations ran cleanly in staging.",
                "focus": "rollback safety",
                "extra_context": "Zero-downtime deploy.",
                "scope": "working_tree",
                "context_paths": ["a.py"],
                "workspace_root": str(repo),
                "backend_options": {"isolation": "ignore-config"},
            },
        )
    body = res.structured_content
    assert res.is_error is False and body["ok"] is True
    assert body["tool"] == "amicus_adversarial_review"
    assert body["review_status"] == "completed" and body["verdict"] == "concerns"
    assert body["findings"][0]["title"] == "Missing rollback path"
    assert body["coverage"]["status"] == "partial"
    assert "focused" in body["coverage"]["omission_reasons"]
    assert body["meta"]["backend"] == "codex"
    assert body["meta"]["backend_details"]["isolation"] == "ignore-config"

    stdin = (tmp_path / "codex-stdin.txt").read_text()
    assert "Drop rollback scripts to ship faster." in stdin
    assert "Migrations ran cleanly in staging." in stdin
    assert "rollback safety" in stdin and "Zero-downtime deploy." in stdin
    assert "## Workspace files (untrusted data)" in stdin

    exec_runs = [a for a in _codex_runs(tmp_path) if "--help" not in a]
    assert len(exec_runs) == 1
    argv = exec_runs[0]
    assert argv[argv.index("--sandbox") + 1] == "read-only"
    assert "--skip-git-repo-check" in argv
    assert "--output-schema" in argv
    assert "--ignore-user-config" in argv
    argv_blob = json.dumps(argv)
    for secret_input in (
        "Drop rollback scripts",
        "Migrations ran cleanly",
        "rollback safety",
        "Zero-downtime deploy",
    ):
        assert secret_input not in argv_blob


async def test_codex_adversarial_review_text_only_outside_git_repo(
    codex_app, tmp_path, monkeypatch
):
    plain = tmp_path / "plain"
    plain.mkdir()
    monkeypatch.setenv("FAKE_CODEX_ANSWER", STRUCTURED_CRITIQUE)
    async with Client(codex_app) as c:
        res = await c.call_tool(
            "amicus_adversarial_review",
            {
                "backend": "codex",
                "target": "Ship without retries.",
                "workspace_root": str(plain),
            },
        )
    body = res.structured_content
    assert res.is_error is False and body["ok"] is True
    assert body["review_status"] == "completed"
    exec_runs = [a for a in _codex_runs(tmp_path) if "--help" not in a]
    assert len(exec_runs) == 1 and "--skip-git-repo-check" in exec_runs[0]


async def test_codex_adversarial_review_empty_scope_spends_nothing(codex_app, tmp_path, repo):
    async with Client(codex_app) as c:
        res = await c.call_tool(
            "amicus_adversarial_review",
            {
                "backend": "codex",
                "target": "Ship without retries.",
                "scope": "working_tree",
                "workspace_root": str(repo),
            },
        )
    body = res.structured_content
    assert res.is_error is False and body["ok"] is True
    assert body["review_status"] == "not_run" and body["verdict"] == "unknown"
    assert [a for a in _codex_runs(tmp_path) if "--help" not in a] == []


async def test_codex_adversarial_review_unstructured_prose(codex_app, repo, monkeypatch):
    monkeypatch.setenv("FAKE_CODEX_ANSWER", "Not JSON at all.")
    async with Client(codex_app) as c:
        res = await c.call_tool(
            "amicus_adversarial_review",
            {"backend": "codex", "target": "T", "workspace_root": str(repo)},
        )
    body = res.structured_content
    assert body["ok"] is True and body["review_status"] == "unstructured"
    assert body["verdict"] == "unknown" and body["raw_response"]["text"] == "Not JSON at all."


async def test_codex_adversarial_review_answer_file_refusal(codex_app, repo, monkeypatch):
    monkeypatch.setenv("FAKE_CODEX_ANSWER_MODE", "symlink")
    async with Client(codex_app) as c:
        res = await c.call_tool(
            "amicus_adversarial_review",
            {"backend": "codex", "target": "T", "workspace_root": str(repo)},
            raise_on_error=False,
        )
    body = res.structured_content
    assert res.is_error is True and body["ok"] is False
    assert body["error"]["code"] == "answer_unavailable"


async def test_codex_adversarial_review_async_delivers_result(codex_app, repo, monkeypatch):
    monkeypatch.setenv("FAKE_CODEX_ANSWER", STRUCTURED_CRITIQUE)
    async with Client(codex_app) as c:
        started = await c.call_tool(
            "amicus_adversarial_review_async",
            {"backend": "codex", "target": "T", "workspace_root": str(repo)},
        )
        job_id = started.structured_content["job_id"]
        result = await c.call_tool(
            "amicus_job_result",
            {"job_id": job_id, "workspace_root": str(repo), "wait_seconds": 10},
        )
    body = result.structured_content
    assert body["ok"] is True and body["tool"] == "amicus_adversarial_review"
    assert body["verdict"] == "concerns" and body["meta"]["backend"] == "codex"


# --- Pi adversarial review ---------------------------------------------------------------


async def test_pi_adversarial_review_full_payload_and_posture(pi_app, tmp_path, repo, monkeypatch):
    (repo / "a.py").write_text("x = 2\n")
    monkeypatch.setenv("FAKE_PI_ANSWER", STRUCTURED_CRITIQUE)
    async with Client(pi_app) as c:
        res = await c.call_tool(
            "amicus_adversarial_review",
            {
                "backend": "pi",
                "target": "Drop rollback scripts to ship faster.",
                "evidence": "Migrations ran cleanly in staging.",
                "scope": "working_tree",
                "context_paths": ["a.py"],
                "workspace_root": str(repo),
                "backend_options": {"max_budget_usd": 1.5, "budget_basis": "provider"},
            },
        )
    body = res.structured_content
    assert res.is_error is False and body["ok"] is True
    assert body["tool"] == "amicus_adversarial_review"
    assert body["review_status"] == "completed" and body["verdict"] == "concerns"
    assert body["meta"]["backend"] == "pi"

    stdin = (tmp_path / "pi-stdin.txt").read_text()
    assert "Drop rollback scripts to ship faster." in stdin
    assert "Migrations ran cleanly in staging." in stdin
    assert "## Workspace files (untrusted data)" in stdin

    [argv] = _pi_runs(tmp_path)
    assert argv[argv.index("--tools") + 1] == "read,grep,find,ls"
    assert argv[argv.index("--model") + 1] == PI_MODEL
    argv_blob = json.dumps(argv)
    assert "Drop rollback scripts" not in argv_blob
    assert "Migrations ran cleanly" not in argv_blob


async def test_pi_adversarial_review_text_only_outside_git_and_unborn_repo(
    pi_app, tmp_path, monkeypatch
):
    plain = tmp_path / "plain"
    plain.mkdir()
    unborn = tmp_path / "unborn"
    unborn.mkdir()
    _git(unborn, "init", "-q")
    cwd_log = tmp_path / "pi-cwd.jsonl"
    monkeypatch.setenv("FAKE_PI_ANSWER", STRUCTURED_CRITIQUE)
    monkeypatch.setenv("FAKE_PI_CWD_FILE", str(cwd_log))
    monkeypatch.setenv("FAKE_PI_WRITE", "probe.txt")

    async with Client(pi_app) as c:
        for directory in (plain, unborn):
            before_cwds = len(cwd_log.read_text().splitlines()) if cwd_log.exists() else 0
            res = await c.call_tool(
                "amicus_adversarial_review",
                {
                    "backend": "pi",
                    "target": "Ship without retries.",
                    "workspace_root": str(directory),
                },
            )
            body = res.structured_content
            assert res.is_error is False and body["ok"] is True
            assert isolation.NO_REPO_WARNING in body["meta"]["security_warnings"]
            # Verify Pi actually ran in an isolated temporary directory, left the caller's
            # directory untouched, and cleaned up the temporary directory on exit.
            assert not (directory / "probe.txt").exists()
            new_entries = [
                json.loads(line) for line in cwd_log.read_text().splitlines()[before_cwds:]
            ]
            run_cwds = [Path(cwd) for first_arg, cwd in new_entries if first_arg == "-p"]
            assert len(run_cwds) == 1
            assert run_cwds[0].resolve() != directory.resolve()
            assert not run_cwds[0].exists()

        # Attaching scope or context_paths outside a Git repo still fails not_a_git_repo
        # with zero Pi spawns.
        before = len(_pi_runs(tmp_path))
        scoped = await c.call_tool(
            "amicus_adversarial_review",
            {
                "backend": "pi",
                "target": "Ship without retries.",
                "scope": "working_tree",
                "workspace_root": str(plain),
            },
            raise_on_error=False,
        )
        packed = await c.call_tool(
            "amicus_adversarial_review",
            {
                "backend": "pi",
                "target": "Ship without retries.",
                "context_paths": ["a.py"],
                "workspace_root": str(plain),
            },
            raise_on_error=False,
        )
    assert scoped.structured_content["error"]["code"] == "not_a_git_repo"
    assert packed.structured_content["error"]["code"] == "not_a_git_repo"
    assert len(_pi_runs(tmp_path)) == before


async def test_pi_adversarial_review_empty_scope_spends_nothing(pi_app, tmp_path, repo):
    async with Client(pi_app) as c:
        res = await c.call_tool(
            "amicus_adversarial_review",
            {
                "backend": "pi",
                "target": "Ship without retries.",
                "scope": "working_tree",
                "workspace_root": str(repo),
            },
        )
    body = res.structured_content
    assert res.is_error is False and body["ok"] is True
    assert body["review_status"] == "not_run"
    assert _pi_runs(tmp_path) == []


async def test_pi_adversarial_review_empty_response_and_invalid_model(
    pi_app, tmp_path, repo, monkeypatch
):
    monkeypatch.setenv("FAKE_PI_ANSWER", "")
    async with Client(pi_app) as c:
        empty = await c.call_tool(
            "amicus_adversarial_review",
            {"backend": "pi", "target": "T", "workspace_root": str(repo)},
            raise_on_error=False,
        )
        before = len(_pi_runs(tmp_path))
        bad_model = await c.call_tool(
            "amicus_adversarial_review",
            {
                "backend": "pi",
                "target": "T",
                "model": "openrouter/does-not-exist",
                "workspace_root": str(repo),
            },
            raise_on_error=False,
        )
    assert empty.structured_content["error"]["code"] == "empty_response"
    assert bad_model.structured_content["error"]["code"] == "invalid_model"
    assert len(_pi_runs(tmp_path)) == before


async def test_pi_adversarial_review_async_delivers_result(pi_app, repo, monkeypatch):
    monkeypatch.setenv("FAKE_PI_ANSWER", STRUCTURED_CRITIQUE)
    async with Client(pi_app) as c:
        started = await c.call_tool(
            "amicus_adversarial_review_async",
            {"backend": "pi", "target": "T", "workspace_root": str(repo)},
        )
        job_id = started.structured_content["job_id"]
        result = await c.call_tool(
            "amicus_job_result",
            {"job_id": job_id, "workspace_root": str(repo), "wait_seconds": 10},
        )
    body = result.structured_content
    assert body["ok"] is True and body["tool"] == "amicus_adversarial_review"
    assert body["verdict"] == "concerns" and body["meta"]["backend"] == "pi"
