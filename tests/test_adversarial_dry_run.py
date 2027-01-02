"""End-to-end tests for amicus_adversarial_review_dry_run (ADR 0062): all four attachment
combinations (text-only, pack-only, diff-only, diff+pack), not_run short-circuit precedence,
redaction ownership, non-git workspaces, pre-spend backend refusals, and zero side effects."""

from __future__ import annotations

import json
import subprocess

import pytest
from fastmcp import Client
from jsonschema import Draft202012Validator

from amicus import config, server
from amicus.registry import BackendRegistry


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
    (r / "b.py").write_text("y = 2\n")
    _git(r, "add", "-A")
    _git(r, "commit", "-qm", "init")
    return r


@pytest.fixture
def app(tmp_path, fake_claude, monkeypatch):
    monkeypatch.setenv("AMICUS_BACKENDS", "claude")
    monkeypatch.setenv("AMICUS_CLAUDE_BIN", str(fake_claude))
    monkeypatch.setenv("AMICUS_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("FAKE_CLAUDE_ARGV_FILE", str(tmp_path / "argv.jsonl"))
    monkeypatch.setenv("AMICUS_HOST_NAME", "TestHost")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    settings = config.settings()
    registry = BackendRegistry.load(settings.enabled_backends, entry_points=())
    return server.create_app(settings, registry)


def _spawned(tmp_path) -> list[dict]:
    p = tmp_path / "argv.jsonl"
    if not p.exists():
        return []
    return [json.loads(line) for line in p.read_text().splitlines() if "-p" in line]


async def test_text_only_and_focused_preview_outside_git_repo(app, tmp_path):
    non_git = tmp_path / "plain"
    non_git.mkdir()
    async with Client(app) as c:
        tool = next(
            t for t in await c.list_tools() if t.name == "amicus_adversarial_review_dry_run"
        )
        plain = (
            await c.call_tool(
                "amicus_adversarial_review_dry_run",
                {
                    "backend": "claude",
                    "target": "Ship without retries.",
                    "evidence": "Queue is at-most-once.",
                    "workspace_root": str(non_git),
                },
            )
        ).structured_content
        focused = (
            await c.call_tool(
                "amicus_adversarial_review_dry_run",
                {
                    "backend": "claude",
                    "target": "Ship without retries.",
                    "focus": "idempotency",
                    "workspace_root": str(non_git),
                },
            )
        ).structured_content
    Draft202012Validator(tool.output_schema).validate(plain)
    Draft202012Validator(tool.output_schema).validate(focused)
    assert plain["ok"] is True and plain["would_call_model"] is True
    assert plain["scope"] is None and plain["context_paths"] is None
    assert plain["context_bytes"] is None and plain["context_summary"] is None
    assert plain["redaction"] is None and plain["prompt_bytes"] > 0
    assert plain["coverage"]["status"] == "complete"
    assert plain["coverage"]["omission_reasons"] == []
    assert plain["backend_options"]["config_mode"] == "safe"
    assert plain["backend_options"]["access"] == "toolless"
    assert focused["coverage"]["status"] == "partial"
    assert focused["coverage"]["omission_reasons"] == ["focused"]
    assert _spawned(tmp_path) == []


async def test_pack_only_diff_only_and_combined_previews(app, tmp_path, repo):
    (repo / "a.py").write_text("x = 2\n")
    (repo / "secret.py").write_text("token = 'ghp_123456789012345678901234567890123456'\n")
    _git(repo, "add", "secret.py")
    _git(repo, "commit", "-qm", "add secret file")
    (repo / "a.py").write_text("x = 3\n")

    async with Client(app) as c:
        tool = next(
            t for t in await c.list_tools() if t.name == "amicus_adversarial_review_dry_run"
        )
        pack_only = (
            await c.call_tool(
                "amicus_adversarial_review_dry_run",
                {
                    "backend": "claude",
                    "target": "Audit secret handling.",
                    "context_paths": ["secret.py", "b.py"],
                    "workspace_root": str(repo),
                },
            )
        ).structured_content
        diff_only = (
            await c.call_tool(
                "amicus_adversarial_review_dry_run",
                {
                    "backend": "claude",
                    "target": "Audit diff.",
                    "scope": "working_tree",
                    "workspace_root": str(repo),
                },
            )
        ).structured_content
        combined = (
            await c.call_tool(
                "amicus_adversarial_review_dry_run",
                {
                    "backend": "claude",
                    "target": "Audit diff.",
                    "scope": "working_tree",
                    "context_paths": ["secret.py", "b.py"],
                    "workspace_root": str(repo),
                },
            )
        ).structured_content

    for body in (pack_only, diff_only, combined):
        Draft202012Validator(tool.output_schema).validate(body)
        assert body["ok"] is True and body["would_call_model"] is True

    # Pack-only: context_summary and redaction come from the pack; coverage stays complete.
    assert pack_only["scope"] is None and pack_only["context_paths"] == ["secret.py", "b.py"]
    assert pack_only["context_bytes"] > 0
    assert pack_only["context_summary"]["files_changed"] == 2
    assert pack_only["redaction"] is not None
    assert pack_only["coverage"]["status"] == "complete"
    assert "secret.py" in pack_only["meta"]["redacted_paths"]

    # Diff-only: coverage and context_summary come from the diff; pack fields are null.
    assert diff_only["scope"] == "working_tree" and diff_only["context_paths"] is None
    assert diff_only["context_bytes"] is None and diff_only["redaction"] is None
    assert diff_only["context_summary"]["files_changed"] == 1

    # Combined: diff owns context_summary and coverage; pack owns context_bytes and redaction.
    assert combined["scope"] == "working_tree"
    assert combined["context_paths"] == ["secret.py", "b.py"]
    assert combined["context_summary"] == diff_only["context_summary"]
    assert combined["context_summary"]["files_changed"] == 1
    assert combined["context_bytes"] == pack_only["context_bytes"]
    assert combined["redaction"] is not None
    assert combined["coverage"]["status"] == "complete"
    assert "secret.py" in combined["meta"]["redacted_paths"]
    assert combined["prompt_bytes"] > diff_only["prompt_bytes"]
    assert _spawned(tmp_path) == []


async def test_empty_scope_short_circuits_before_pack_and_backend_refusal(app, tmp_path, repo):
    async with Client(app) as c:
        res = (
            await c.call_tool(
                "amicus_adversarial_review_dry_run",
                {
                    "backend": "claude",
                    "target": "Audit clean tree.",
                    "scope": "working_tree",
                    "context_paths": ["nonexistent.py"],
                    "backend_options": {"config_mode": "bare"},
                    "workspace_root": str(repo),
                },
            )
        ).structured_content
    assert res["ok"] is True and res["would_call_model"] is False
    assert res["prompt_bytes"] == 0
    assert res["context_bytes"] is None and res["redaction"] is None
    assert res["context_paths"] == ["nonexistent.py"]
    assert res["warnings"]
    assert _spawned(tmp_path) == []


async def test_pre_spend_refusals_and_over_cap_pack_hint(app, tmp_path, repo, monkeypatch):
    async with Client(app) as c:
        blank = await c.call_tool(
            "amicus_adversarial_review_dry_run",
            {"backend": "claude", "target": "   ", "workspace_root": str(repo)},
            raise_on_error=False,
        )
        bare_no_key = await c.call_tool(
            "amicus_adversarial_review_dry_run",
            {
                "backend": "claude",
                "target": "Critique this.",
                "backend_options": {"config_mode": "bare"},
                "workspace_root": str(repo),
            },
            raise_on_error=False,
        )
        bad_effort = await c.call_tool(
            "amicus_adversarial_review_dry_run",
            {
                "backend": "claude",
                "target": "Critique this.",
                "reasoning_effort": "bogus",
                "workspace_root": str(repo),
            },
            raise_on_error=False,
        )
    assert blank.is_error and blank.structured_content["error"]["code"] == "invalid_arguments"
    assert bare_no_key.is_error
    assert bare_no_key.structured_content["error"]["code"] == "api_key_missing"
    assert bad_effort.is_error
    assert bad_effort.structured_content["error"]["code"] == "invalid_reasoning_effort"

    # Over-cap pack repair names amicus_adversarial_review_dry_run, not amicus_consult_dry_run.
    (repo / "big.txt").write_text("a" * 20_000)
    _git(repo, "add", "big.txt")
    _git(repo, "commit", "-qm", "add big file")
    monkeypatch.setenv("AMICUS_MAX_INPUT_BYTES", "5000")
    capped_settings = config.settings()
    capped_app = server.create_app(
        capped_settings, BackendRegistry.load(capped_settings.enabled_backends, entry_points=())
    )
    async with Client(capped_app) as c:
        over = await c.call_tool(
            "amicus_adversarial_review_dry_run",
            {
                "backend": "claude",
                "target": "Critique big file.",
                "context_paths": ["big.txt"],
                "workspace_root": str(repo),
            },
            raise_on_error=False,
        )
    assert over.is_error
    err = over.structured_content["error"]
    assert err["code"] == "input_too_large"
    assert "amicus_adversarial_review_dry_run" in err["repair"]["alternative"]
    assert "amicus_consult_dry_run" not in err["repair"]["alternative"]
    assert _spawned(tmp_path) == []
