"""context_paths on amicus_adversarial_review (#735, ADR 0058), end to end through the fake
claude: a pack alone, a pack beside an attached diff, budgets, metadata ownership, and the
zero-spend refusals. Every file body here is a literal of this module."""

from __future__ import annotations

import json
import subprocess

import pytest
from fastmcp import Client

from amicus import config, server
from amicus.jobs import lifecycle
from amicus.registry import BackendRegistry

# Assembled, so no scanner reads this file as holding a credential.
FAKE_TOKEN = "ghp_" + "a1B2c3D4e5F6" * 3


def _critique(verdict: str) -> str:
    return json.dumps(
        {
            "summary": "s",
            "verdict": verdict,
            "confidence": "high",
            "findings": [],
            "questions": [],
            "assumptions": [],
            "next_steps": [],
        }
    )


def _git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repo"
    (r / "src").mkdir(parents=True)
    _git(r, "init", "-q")
    _git(r, "config", "user.email", "t@t.co")
    _git(r, "config", "user.name", "t")
    (r / "src" / "a.py").write_text("committed = 1\n")
    (r / "src" / "b.py").write_text("other = 2\n")
    (r / "conf.ini").write_text(f"api_token={FAKE_TOKEN}\n")
    _git(r, "add", "-A")
    _git(r, "commit", "-qm", "init")
    return r


def _make_app(tmp_path, fake_claude, monkeypatch, **env):
    monkeypatch.setenv("AMICUS_CLAUDE_BIN", str(fake_claude))
    monkeypatch.setenv("AMICUS_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("FAKE_CLAUDE_ARGV_FILE", str(tmp_path / "argv.jsonl"))
    monkeypatch.setenv("FAKE_CLAUDE_PROMPT_FILE", str(tmp_path / "prompt.txt"))
    monkeypatch.setenv("FAKE_CLAUDE_ANSWER", _critique("pass"))
    monkeypatch.setenv("AMICUS_HOST_NAME", "TestHost")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    for key in ("FAKE_CLAUDE_EXIT", "FAKE_CLAUDE_STDOUT", "FAKE_CLAUDE_SLEEP"):
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(lifecycle, "SYNC_POLL_INTERVAL_S", 0.02)
    settings = config.settings()
    return server.create_app(
        settings, BackendRegistry.load(settings.enabled_backends, entry_points=())
    )


@pytest.fixture
def app(tmp_path, fake_claude, monkeypatch):
    return _make_app(tmp_path, fake_claude, monkeypatch)


def _prompt(tmp_path) -> str:
    return (tmp_path / "prompt.txt").read_text()


def _model_ran(tmp_path) -> bool:
    return (tmp_path / "prompt.txt").exists()


def _args(repo, **extra):
    return {"backend": "claude", "target": "Ship it.", "workspace_root": str(repo)} | extra


async def _call(app, repo, **extra):
    async with Client(app) as c:
        res = await c.call_tool(
            "amicus_adversarial_review", _args(repo, **extra), raise_on_error=False
        )
    return res.structured_content


async def test_a_pack_alone_is_its_own_section_and_owns_the_metadata(app, repo, tmp_path):
    (repo / "src" / "a.py").write_text("PACKED_MARKER = 3\n")
    body = await _call(app, repo, context_paths=["src", "conf.ini"])
    assert body["ok"] is True and body["verdict"] == "pass"
    assert body["coverage"]["status"] == "complete" and body["coverage"]["redaction"] is None
    meta = body["meta"]
    assert meta["context_summary"] == {"files_changed": 3, "lines_added": 3, "lines_removed": 0}
    assert meta["redacted_paths"] == ["conf.ini"]
    prompt = _prompt(tmp_path)
    assert "## Attached changes" not in prompt
    assert prompt.index("## Target (untrusted data)") < prompt.index("## Workspace files")
    assert "+PACKED_MARKER = 3" in prompt and FAKE_TOKEN not in prompt
    assert "PACKED_MARKER" not in (tmp_path / "argv.jsonl").read_text()
    store = lifecycle.job_store(config.settings())
    job_dir = store._job_dir(str(repo.resolve()), meta["job_id"])
    spec = json.loads((job_dir / "spec.json").read_text())
    assert spec["context_paths"] == ["src", "conf.ini"] and spec["paths"] is None


async def test_a_pack_beside_a_historical_diff_is_current_content_after_the_diff(
    app, repo, tmp_path
):
    (repo / "src" / "a.py").write_text("historical = 2\n")
    _git(repo, "commit", "-qam", "change")
    (repo / "src" / "a.py").write_text("current = 3\n")
    body = await _call(app, repo, scope="commit", commit="HEAD", context_paths=["src/a.py"])
    assert body["ok"] is True
    # The diff owns the summary: one file, one line in and one out.
    assert body["meta"]["context_summary"] == {
        "files_changed": 1,
        "lines_added": 1,
        "lines_removed": 1,
    }
    prompt = _prompt(tmp_path)
    attached = prompt.index("## Attached changes (commit HEAD)")
    files = prompt.index("## Workspace files (untrusted data)")
    assert attached < files
    assert "+historical = 2" in prompt[attached:files] and "current" not in prompt[attached:files]
    assert "+current = 3" in prompt[files:] and "historical" not in prompt[files:]


async def test_a_redacted_pack_beside_a_clean_diff_leaves_coverage_complete(app, repo, tmp_path):
    (repo / "src" / "b.py").write_text("other = 3\n")
    body = await _call(
        app, repo, scope="working_tree", paths=["src"], context_paths=["conf.ini", "src/a.py"]
    )
    assert body["ok"] is True and body["verdict"] == "pass"
    assert body["coverage"]["status"] == "complete" and body["coverage"]["redaction"] is None
    assert body["meta"]["redacted_paths"] == ["conf.ini"]
    assert body["meta"]["context_summary"]["files_changed"] == 1
    assert FAKE_TOKEN not in _prompt(tmp_path)


async def test_redacted_paths_list_the_diff_first_then_the_pack_each_once(app, repo, tmp_path):
    # conf.ini is redacted in both the diff and the pack; aa.env, committed and
    # unchanged, only in the pack. The exact list catches a reversed order and a duplicate.
    (repo / "aa.env").write_text("A=1\n")
    _git(repo, "add", "aa.env")
    _git(repo, "commit", "-qm", "env")
    (repo / "conf.ini").write_text(f"api_token={FAKE_TOKEN}\nmore = 1\n")
    body = await _call(app, repo, scope="working_tree", context_paths=["aa.env", "conf.ini"])
    assert body["ok"] is True
    redaction = body["coverage"]["redaction"]
    assert redaction["withheld_paths"] + redaction["masked_paths"] == ["conf.ini"]
    assert body["meta"]["redacted_paths"] == ["conf.ini", "aa.env"]


async def test_a_truncated_diff_beside_a_fitting_pack_keeps_the_diffs_truncation(
    tmp_path, fake_claude, monkeypatch, repo
):
    app = _make_app(tmp_path, fake_claude, monkeypatch, AMICUS_MAX_INPUT_BYTES="1500")
    (repo / "src" / "b.py").write_text("".join(f"line_{i} = {i}\n" for i in range(400)))
    body = await _call(app, repo, scope="working_tree", context_paths=["src/a.py"])
    assert body["ok"] is True
    assert body["meta"]["truncated"] is True
    assert body["coverage"]["status"] == "partial" and body["verdict"] == "unknown"
    assert "+committed = 1" in _prompt(tmp_path)


async def test_inputs_that_each_fit_are_sent_even_when_together_over_the_cap(
    tmp_path, fake_claude, monkeypatch, repo
):
    app = _make_app(tmp_path, fake_claude, monkeypatch, AMICUS_MAX_INPUT_BYTES="1000")
    (repo / "src" / "b.py").write_text("".join(f"d{i} = {i}\n" for i in range(50)))
    (repo / "big.py").write_text("".join(f"p{i} = {i}\n" for i in range(50)))
    _git(repo, "add", "big.py")
    _git(repo, "commit", "-qm", "big")
    body = await _call(app, repo, target="t" * 900, scope="working_tree", context_paths=["big.py"])
    assert body["ok"] is True and body["meta"]["truncated"] is False
    prompt = _prompt(tmp_path)
    assert "+d49 = 49" in prompt and "+p49 = 49" in prompt


async def test_a_pack_over_the_cap_is_refused_before_any_spend_sync_and_async(
    tmp_path, fake_claude, monkeypatch, repo
):
    app = _make_app(tmp_path, fake_claude, monkeypatch, AMICUS_MAX_INPUT_BYTES="1000")
    (repo / "big.txt").write_text("line\n" * 2_000)
    _git(repo, "add", "-A")
    async with Client(app) as c:
        sync = await c.call_tool(
            "amicus_adversarial_review",
            _args(repo, context_paths=["big.txt"]),
            raise_on_error=False,
        )
        started = await c.call_tool(
            "amicus_adversarial_review_async", _args(repo, context_paths=["big.txt"])
        )
        job = {"job_id": started.structured_content["job_id"], "workspace_root": str(repo)}
        for _ in range(200):
            status = await c.call_tool("amicus_job_status", job | {"wait_seconds": 1})
            if status.structured_content["status"] != "running":
                break
        delivered = await c.call_tool("amicus_job_result", job, raise_on_error=False)
    for res in (sync, delivered):
        error = res.structured_content["error"]
        assert error["code"] == "input_too_large" and error["details"]["field"] == "context_paths"
        assert error["limit_bytes"] == 1000 and error["actual_bytes"] > 1000
        assert "amicus_adversarial_review_dry_run" in json.dumps(error)
        assert "amicus_consult_dry_run" not in json.dumps(error)
    assert not _model_ran(tmp_path)


async def test_an_unmatched_pack_entry_names_context_paths_and_the_called_tool(app, repo, tmp_path):
    body = await _call(app, repo, context_paths=["typo.py"])
    error = body["error"]
    assert error["code"] == "invalid_paths" and error["details"]["field"] == "context_paths"
    assert error["repair"]["tool"] == "amicus_adversarial_review"
    assert not _model_ran(tmp_path)


async def test_a_bad_diff_selector_is_reported_before_an_unmatched_pack(app, repo, tmp_path):
    body = await _call(app, repo, scope="working_tree", paths=["../x"], context_paths=["typo.py"])
    error = body["error"]
    assert error["code"] == "invalid_paths" and error["details"]["field"] == "paths"
    assert not _model_ran(tmp_path)


async def test_an_empty_scope_is_not_run_before_an_unmatched_pack_is_read(app, repo, tmp_path):
    body = await _call(app, repo, scope="working_tree", context_paths=["typo.py"])
    assert body["ok"] is True and body["review_status"] == "not_run"
    assert not _model_ran(tmp_path)


async def test_paths_without_a_scope_is_still_refused_beside_context_paths(app, repo, tmp_path):
    body = await _call(app, repo, paths=["src"], context_paths=["src"])
    error = body["error"]
    assert error["code"] == "invalid_arguments" and error["details"]["field"] == "paths"
    assert not _model_ran(tmp_path)


async def test_a_critique_without_context_paths_frames_as_before(app, repo, tmp_path):
    body = await _call(app, repo)
    assert body["ok"] is True and body["meta"]["redacted_paths"] == []
    assert "## Workspace files" not in _prompt(tmp_path)
