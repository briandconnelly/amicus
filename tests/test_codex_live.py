"""Live tests against the real codex CLI: paid, opt in with

    uv run pytest -m integration --no-cov tests/test_codex_live.py

AMICUS_REQUIRE_LIVE=1 makes a missing or logged-out codex a failure (the publish gate)."""

from __future__ import annotations

import subprocess

import pytest
from fastmcp import Client
from tests.support.livegate import assert_codex_version_was_checked

from amicus import config, server
from amicus.registry import BackendRegistry

pytestmark = pytest.mark.integration


def _app():
    settings = config.settings()
    return server.create_app(settings, BackendRegistry.load(("codex",), entry_points=()))


def _git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def _repo(path):
    _git(path, "init", "-q")
    _git(path, "config", "user.email", "t@t.co")
    _git(path, "config", "user.name", "t")
    (path / "m.py").write_text("def f(xs):\n    return xs[0]\n")
    _git(path, "add", "-A")
    _git(path, "commit", "-qm", "init")


async def test_backends_reports_codex_ready_live(live_codex):
    async with Client(_app()) as c:
        body = (await c.call_tool("amicus_backends", {"backend": "codex"})).structured_content
    entry = body["backends"][0]
    assert entry["available"] is True and entry["status"]["installed"] is True
    assert entry["status"]["authenticated"] is True, entry["status"]
    assert entry["status"]["version"].startswith("codex-cli")
    # Rule-20 evidence must not vouch for a codex minor amicus never checked (#113). Any
    # minor in the built-in SUPPORTED_VERSIONS will do
    # instead, at the cost of blocking evidence on every CLI upgrade.
    assert_codex_version_was_checked(entry["status"])


async def test_consult_live(live_codex, tmp_path):
    async with Client(_app()) as c:
        res = await c.call_tool(
            "amicus_consult",
            {
                "backend": "codex",
                "question": "Reply in one sentence: what does DRY mean?",
                "workspace_root": str(tmp_path),
                "timeout_seconds": 150,
            },
            raise_on_error=False,
        )
    body = res.structured_content
    assert body["ok"] is True, body.get("error", {}).get("code")
    assert body["summary"] and body["meta"]["session_id"] and body["meta"]["job_id"]
    assert body["meta"]["usage"]["input_tokens"] > 0


async def test_review_changes_live(live_codex, tmp_path):
    _repo(tmp_path)
    (tmp_path / "m.py").write_text(
        "def f(xs):\n"
        "    out = []\n"
        "    for i in range(len(xs) + 1):\n"
        "        out.append(xs[i])\n"
        "    return out\n"
    )
    async with Client(_app()) as c:
        res = await c.call_tool(
            "amicus_review_changes",
            {"backend": "codex", "workspace_root": str(tmp_path), "timeout_seconds": 150},
            raise_on_error=False,
        )
    body = res.structured_content
    assert body["ok"] is True, body.get("error", {}).get("code")
    assert body["review_status"] == "completed"
    assert body["verdict"] in ("concerns", "fail", "pass", "unknown")
    assert body["meta"]["context_summary"]["files_changed"] == 1


async def test_adversarial_review_live(live_codex, tmp_path):
    async with Client(_app()) as c:
        res = await c.call_tool(
            "amicus_adversarial_review",
            {
                "backend": "codex",
                "target": "Drop all retries on a flaky external payment webhook.",
                "evidence": (
                    "The webhook provider documents at-least-once delivery with transient 503s."
                ),
                "workspace_root": str(tmp_path),
                "timeout_seconds": 150,
            },
            raise_on_error=False,
        )
    body = res.structured_content
    assert body["ok"] is True, body.get("error", {}).get("code")
    assert body["tool"] == "amicus_adversarial_review"
    assert body["review_status"] == "completed"
    assert body["verdict"] in ("concerns", "fail", "pass", "unknown")
    assert body["meta"]["usage"]["input_tokens"] > 0


async def test_delegate_live(live_codex, tmp_path):
    _repo(tmp_path)
    before = (tmp_path / "m.py").read_text()
    async with Client(_app()) as c:
        res = await c.call_tool(
            "amicus_delegate",
            {
                "backend": "codex",
                "task": "Add a function g(xs) returning xs[-1] to m.py.",
                "workspace_root": str(tmp_path),
                "timeout_seconds": 180,
            },
            raise_on_error=False,
        )
    body = res.structured_content
    assert body["ok"] is True, body.get("error", {}).get("code")
    assert body["diff"] and (tmp_path / "m.py").read_text() == before
    listed = subprocess.run(
        ["git", "worktree", "list"], cwd=tmp_path, capture_output=True, text=True, check=True
    ).stdout
    assert listed.strip().count("\n") == 0


async def test_unknown_model_is_an_envelope_not_an_exception_live(live_codex, tmp_path):
    async with Client(_app()) as c:
        res = await c.call_tool(
            "amicus_consult",
            {
                "backend": "codex",
                "question": "hi",
                "workspace_root": str(tmp_path),
                "model": "totally-made-up-model-9000",
                "timeout_seconds": 60,
            },
            raise_on_error=False,
        )
    body = res.structured_content
    assert body["ok"] is False
    assert body["error"]["code"] in ("nonzero_exit", "cli_contract_changed", "invalid_model")
