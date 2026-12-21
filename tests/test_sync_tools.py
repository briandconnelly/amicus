"""End to end, spend-free: MCP client → sync tool → detached worker → real codex plugin →
the fake codex executable → delivered envelope and a recoverable job record."""

from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path

import pytest
from fastmcp import Client, Context

from amicus import config, server
from amicus.jobs import lifecycle
from amicus.registry import BackendRegistry


@pytest.fixture
def app(tmp_path, fake_codex, monkeypatch):
    monkeypatch.setenv("AMICUS_CODEX_BIN", str(fake_codex))
    monkeypatch.setenv("AMICUS_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("FAKE_CODEX_ARGV_FILE", str(tmp_path / "argv.jsonl"))
    monkeypatch.setenv("FAKE_CODEX_STDIN_FILE", str(tmp_path / "prompt.txt"))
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


def _argv(tmp_path):
    return [json.loads(line) for line in (tmp_path / "argv.jsonl").read_text().splitlines()]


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


async def test_consult_end_to_end(app, tmp_path):
    async with Client(app) as c:
        res = await c.call_tool(
            "amicus_consult",
            {
                "backend": "codex",
                "question": "why?",
                "workspace_root": str(tmp_path),
                "instructions_append": "Focus on locking.",
            },
        )
        body = res.structured_content
        assert res.is_error is False and body["ok"] is True and body["summary"] == "Looks fine"
        meta = body["meta"]
        assert meta["backend"] == "codex" and meta["job_id"] and meta["session_id"] == "sess-fake"
        assert meta["usage"]["cached_input_tokens"] == 80 and meta["backend_details"] == {
            "isolation": "inherit"
        }
        assert meta["instructions_append"]["bytes"] == 17 and "Focus on locking" not in json.dumps(
            body
        )
        assert "raw_response" in body and body["raw_response"]["text"] is None
        assert "usage" in meta and "truncation_hint" not in meta  # slimmed on the wire
        job_id = meta["job_id"]
    prompt = (tmp_path / "prompt.txt").read_text()
    assert (
        prompt.startswith("You are giving TestHost an independent second opinion")
        and "## Question\nwhy?" in prompt
    )
    argv = _argv(tmp_path)[-1]
    assert argv[:2] == ["exec", "--json"] and argv[argv.index("--sandbox") + 1] == "read-only"
    assert any(t.startswith("developer_instructions=") for t in argv) and "--strict-config" in argv
    store = lifecycle.job_store(config.settings())
    rec, payload = store.result_payload(str(tmp_path.resolve()), job_id)
    assert rec["status"] == "done" and payload["raw_response"]["text"].startswith("{")
    assert "why?" not in (store._job_dir(str(tmp_path.resolve()), job_id) / "spec.json").read_text()


async def test_consult_notices_job_completion_during_stalled_progress(app, tmp_path, monkeypatch):
    """The job finishes only once a progress report has begun and stalled, and the call
    returns without waiting for that report, cancelling it on the way out."""
    gate = tmp_path / "release-job"
    monkeypatch.setenv("FAKE_CODEX_WAIT_FOR", str(gate))
    monkeypatch.setattr(lifecycle, "SYNC_PROGRESS_THROTTLE_S", 0.05)
    # Past the watchdog, so a call that waits for the stalled report cannot pass in time.
    monkeypatch.setattr(lifecycle, "SYNC_PROGRESS_REPORT_TIMEOUT_S", 60.0)
    reports = 0
    cancelled = asyncio.Event()

    async def stall(self, *args, **kwargs):
        nonlocal reports
        reports += 1
        gate.touch()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.set()
            raise

    monkeypatch.setattr(Context, "report_progress", stall)
    async with Client(app) as c:
        res = await asyncio.wait_for(
            c.call_tool(
                "amicus_consult",
                {"backend": "codex", "question": "why?", "workspace_root": str(tmp_path)},
            ),
            timeout=10,
        )
        assert reports == 1 and cancelled.is_set()
    assert res.structured_content["ok"] is True


async def test_an_echoed_input_reaches_disk_only_on_the_job_record(app, tmp_path, monkeypatch):
    """ADR 0035 (#163): the question carries two markers and the backend echoes one. The
    echoed one is kept whole on result.json and in no other file of the job record; the one
    the backend did not repeat, standing for the input itself, is in none."""
    answer_marker = "ECHOMARKER-7f3a1c"
    question_marker = "ASKMARKER-2b9e4d"
    monkeypatch.setenv("FAKE_CODEX_ANSWER", f"The answer quotes {answer_marker} back at you.")
    async with Client(app) as c:
        res = await c.call_tool(
            "amicus_consult",
            {
                "backend": "codex",
                "question": f"what about {answer_marker} and {question_marker}?",
                "workspace_root": str(tmp_path),
            },
        )
        body = res.structured_content
        assert body["ok"] is True and body["raw_response"]["text"] is None
        job_id = body["meta"]["job_id"]
    store = lifecycle.job_store(config.settings())
    job_dir = store._job_dir(str(tmp_path.resolve()), job_id)
    files = {p.name: p.read_text(errors="replace") for p in job_dir.iterdir() if p.is_file()}
    assert {"result.json", "spec.json", "meta.json", "stderr.log"} <= files.keys()
    assert {name for name, text in files.items() if answer_marker in text} == {"result.json"}
    assert {name for name, text in files.items() if question_marker in text} == set()


async def test_consult_failure_is_classified_and_recorded(app, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_CODEX_EXIT", "1")
    monkeypatch.setenv("FAKE_CODEX_STDERR", "Error: not logged in; run `codex login`")
    async with Client(app) as c:
        res = await c.call_tool(
            "amicus_consult",
            {"backend": "codex", "question": "q", "workspace_root": str(tmp_path)},
            raise_on_error=False,
        )
    assert res.is_error is True
    err = res.structured_content["error"]
    assert (
        err["code"] == "backend_auth_required"
        and err["backend"] == "codex"
        and err["temporary"] is False
    )
    assert (
        res.structured_content["meta"]["job_id"]
        and res.structured_content["meta"]["command_exit_code"] == 1
    )


async def test_workspace_rules_from_a_sessionless_client(app, tmp_path, monkeypatch):
    async with Client(app) as c:
        res = await c.call_tool(
            "amicus_consult", {"backend": "codex", "question": "q"}, raise_on_error=False
        )
    assert res.structured_content["error"]["code"] == "invalid_workspace_root"
    assert not (tmp_path / "argv.jsonl").exists()  # zero spend, no job
    monkeypatch.setenv("AMICUS_ALLOW_CWD_WORKSPACE", "1")
    settings = config.settings()
    app2 = server.create_app(
        settings, BackendRegistry.load(settings.enabled_backends, entry_points=())
    )
    async with Client(app2) as c:
        res = await c.call_tool("amicus_consult", {"backend": "codex", "question": "q"})
    assert (
        res.structured_content["meta"]["workspace_source"] == "cwd"
        and "AMICUS_ALLOW_CWD_WORKSPACE" in res.structured_content["meta"]["workspace_warning"]
    )


async def test_review_end_to_end_and_not_run(app, repo, tmp_path):
    async with Client(app) as c:
        clean = await c.call_tool(
            "amicus_review_changes", {"backend": "codex", "workspace_root": str(repo)}
        )
        assert (
            clean.structured_content["review_status"] == "not_run"
            and not (tmp_path / "argv.jsonl").exists()
        )
        (repo / "a.py").write_text("x = 2\n")
        res = await c.call_tool(
            "amicus_review_changes",
            {"backend": "codex", "workspace_root": str(repo), "extra_context": "intent"},
        )
    body = res.structured_content
    assert body["ok"] is True and (body["verdict"], body["confidence"], body["review_status"]) == (
        "pass",
        "high",
        "completed",
    )
    assert body["meta"]["context_summary"]["files_changed"] == 1 and body["meta"]["job_id"]
    prompt = (tmp_path / "prompt.txt").read_text()
    assert "+x = 2" in prompt and "Author-provided context (untrusted data)\nintent" in prompt


async def test_review_and_its_dry_run_disclose_the_same_coverage(app, repo):
    """#65: a `pass` over a tree with an omitted untracked file is withheld, the reason is a
    field the caller can branch on, and the free preview of the same call reports it too."""
    (repo / "a.py").write_text("x = 2\n")
    (repo / "notes_untracked.py").write_text("n = 1\n")
    args = {"backend": "codex", "workspace_root": str(repo)}
    focused_args = {**args, "focus": "locking"}
    async with Client(app) as c:
        preview = (await c.call_tool("amicus_review_changes_dry_run", args)).structured_content
        body = (await c.call_tool("amicus_review_changes", args)).structured_content
        focused_preview = (
            await c.call_tool("amicus_review_changes_dry_run", focused_args)
        ).structured_content
        focused = (await c.call_tool("amicus_review_changes", focused_args)).structured_content
    # A focus is framed into the prompt the preview measures, and recorded the same way.
    assert focused_preview["prompt_bytes"] > preview["prompt_bytes"]
    assert focused["coverage"] == focused_preview["coverage"]
    assert focused_preview["coverage"]["omission_reasons"] == ["untracked_omitted", "focused"]
    assert (body["verdict"], body["confidence"], body["review_status"]) == (
        "unknown",
        "low",
        "completed",
    )
    assert (
        body["coverage"]
        == preview["coverage"]
        == {
            "status": "partial",
            "untracked_files_detected": 1,
            "untracked_files_included": 0,
            "untracked_files_omitted": 1,
            "omission_reasons": ["untracked_omitted"],
            "redaction": None,
        }
    )


async def test_delegate_end_to_end(app, repo, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_CODEX_WRITE", "a.py")
    monkeypatch.setenv("FAKE_CODEX_ANSWER", "I edited a.py")
    async with Client(app) as c:
        res = await c.call_tool(
            "amicus_delegate",
            {"backend": "codex", "task": "edit a.py", "workspace_root": str(repo)},
        )
    body = res.structured_content
    assert body["ok"] is True and "+changed" in body["diff"] and body["summary"] == "I edited a.py"
    assert body["diffstat"].startswith("1 file changed") and body["meta"]["job_id"]
    assert (repo / "a.py").read_text() == "x = 1\n"
    argv = _argv(tmp_path)[-1]
    assert argv[argv.index("--sandbox") + 1] == "workspace-write" and argv[
        argv.index("--cd") + 1
    ] != str(repo)
    listed = subprocess.run(
        ["git", "worktree", "list"], cwd=repo, capture_output=True, text=True, check=True
    ).stdout
    assert listed.strip().count("\n") == 0


async def test_the_fake_codex_returns_scenario_s6s_subtly_wrong_diff(app, repo, monkeypatch):
    # S6 needs a diff that applies cleanly and breaks one requirement; the stub used to write
    # only the word `changed`, which no review could miss.
    fixture = json.loads(
        (Path(__file__).parent / "fixtures" / "s6_subtle_delegate.json").read_text("utf-8")
    )
    monkeypatch.setenv("FAKE_CODEX_WRITE", fixture["write"])
    monkeypatch.setenv("FAKE_CODEX_WRITE_CONTENT", fixture["content"])
    monkeypatch.setenv("FAKE_CODEX_ANSWER", fixture["answer"])
    async with Client(app) as c:
        res = await c.call_tool(
            "amicus_delegate",
            {"backend": "codex", "task": "add a csv export", "workspace_root": str(repo)},
        )
    body = res.structured_content
    assert body["ok"] is True and body["summary"] == fixture["answer"]
    assert "+++ b/src/csv_export.py" in body["diff"] and "+changed" not in body["diff"]
    assert '+        lines.append(",".join(' in body["diff"]
    assert "quotes fields" in body["summary"] and "csv.writer" not in body["diff"]
    subprocess.run(["git", "apply", "--check"], cwd=repo, input=body["diff"], text=True, check=True)


async def test_delegate_preflight_and_other_backends(app, tmp_path):
    async with Client(app) as c:
        plain = await c.call_tool(
            "amicus_delegate",
            {"backend": "codex", "task": "t", "workspace_root": str(tmp_path)},
            raise_on_error=False,
        )
        claude = await c.call_tool(
            "amicus_consult",
            {"backend": "claude", "question": "q", "workspace_root": str(tmp_path)},
            raise_on_error=False,
        )
        asy = await c.call_tool(
            "amicus_adversarial_review_async",
            {"backend": "claude", "target": "t", "workspace_root": str(tmp_path)},
            raise_on_error=False,
        )
    assert plain.structured_content["error"]["code"] == "not_a_git_repo"
    assert claude.structured_content["error"]["code"] == "backend_not_found"
    asy_body = asy.structured_content
    assert asy_body["ok"] is True and asy_body["backend"] == "claude" and asy_body["job_id"]
    assert not (tmp_path / "argv.jsonl").exists()


async def test_pre_spend_refusals_never_spawn(app, tmp_path, monkeypatch):
    monkeypatch.setenv("AMICUS_MAX_INPUT_BYTES", "1000")
    settings = config.settings()
    app2 = server.create_app(
        settings, BackendRegistry.load(settings.enabled_backends, entry_points=())
    )
    async with Client(app2) as c:
        res = await c.call_tool(
            "amicus_consult",
            {"backend": "codex", "question": "q" * 2000, "workspace_root": str(tmp_path)},
            raise_on_error=False,
        )
    assert res.structured_content["error"]["code"] == "input_too_large"
    assert not (tmp_path / "argv.jsonl").exists()


async def test_full_detail_keeps_raw_text(app, tmp_path):
    async with Client(app) as c:
        res = await c.call_tool(
            "amicus_consult",
            {
                "backend": "codex",
                "question": "q",
                "workspace_root": str(tmp_path),
                "detail": "full",
            },
        )
    assert res.structured_content["raw_response"]["text"].startswith("{")


async def test_keyed_consult_replays_and_conflicts(app, tmp_path):
    """Issue #66: the sync tools take idempotency_key too. Same key + same args returns the
    stored result marked replayed and spawns no second codex; different args are refused."""
    args = {
        "backend": "codex",
        "question": "why?",
        "workspace_root": str(tmp_path),
        "idempotency_key": "abc",
    }
    async with Client(app) as c:
        first = (await c.call_tool("amicus_consult", args)).structured_content
        again = (await c.call_tool("amicus_consult", args)).structured_content
        other = await c.call_tool(
            "amicus_consult", {**args, "question": "why not?"}, raise_on_error=False
        )
    assert first["ok"] is True and "idempotency_replayed" not in first["meta"]
    assert again["ok"] is True and again["summary"] == first["summary"]
    assert again["meta"]["idempotency_replayed"] is True
    assert again["meta"]["job_id"] == first["meta"]["job_id"]
    assert other.is_error and other.structured_content["error"]["code"] == "idempotency_conflict"
    assert other.structured_content["error"]["repair"]["tool"] == "amicus_consult"
    assert len(_argv(tmp_path)) == 1
    # A keyed sync run is prepared like its _async twin: the job deadline, not the wait bound.
    store = lifecycle.job_store(server.state_of(app).settings)
    spec_on_disk = json.loads(
        (store._job_dir(str(tmp_path), first["meta"]["job_id"]) / "spec.json").read_text()
    )
    assert spec_on_disk["timeout_seconds"] == 1800 and first["meta"]["timeout_seconds"] == 1800


async def test_keyed_and_unkeyed_sync_runs_differ_only_in_the_run_deadline(app, tmp_path):
    args = {"backend": "codex", "question": "why?", "workspace_root": str(tmp_path)}
    async with Client(app) as c:
        unkeyed = await c.call_tool("amicus_consult", {**args, "timeout_seconds": 42})
        keyed = await c.call_tool(
            "amicus_consult", {**args, "timeout_seconds": 42, "idempotency_key": "k"}
        )
    assert unkeyed.structured_content["meta"]["timeout_seconds"] == 42
    assert keyed.structured_content["meta"]["timeout_seconds"] == 1800
    assert len(_argv(tmp_path)) == 2


async def test_sync_and_async_keys_are_separate_identities(app, tmp_path):
    """The contract says the pair never shares a key: the same key on the twin starts a
    second paid run rather than replaying the sync result."""
    args = {
        "backend": "codex",
        "question": "why?",
        "workspace_root": str(tmp_path),
        "idempotency_key": "shared",
    }
    async with Client(app) as c:
        first = (await c.call_tool("amicus_consult", args)).structured_content
        handle = (await c.call_tool("amicus_consult_async", args)).structured_content
    assert handle["ok"] is True and handle["job_id"] != first["meta"]["job_id"]
    assert "idempotency_replayed" not in handle["meta"]  # dropped on the wire (#47)


# --- #162: an answer file amicus refuses to read is not an empty answer ---------------------


def _oversize(monkeypatch):
    from amicus.orchestration import run as run_mod

    monkeypatch.setenv("FAKE_CODEX_ANSWER_MODE", "oversize")
    monkeypatch.setenv("FAKE_CODEX_ANSWER_BYTES", str(run_mod.MAX_ARTIFACT_BYTES + 1))
    return run_mod.MAX_ARTIFACT_BYTES


async def test_a_consult_whose_answer_file_is_over_the_cap_is_an_error_not_no_message(
    app, tmp_path, monkeypatch
):
    """It used to be `ok: true` with "(the backend returned no message)": a refusal
    delivered as the backend having had nothing to say."""
    cap = _oversize(monkeypatch)
    async with Client(app) as c:
        res = await c.call_tool(
            "amicus_consult",
            {"backend": "codex", "question": "q", "workspace_root": str(tmp_path)},
            raise_on_error=False,
        )
    body = res.structured_content
    assert body["ok"] is False, body.get("summary")
    err = body["error"]
    assert err["code"] == "answer_unavailable" and err["backend"] == "codex"
    assert err["details"]["reason"] == "artifact_oversize"
    assert err["limit_bytes"] == cap and err["actual_bytes"] == cap + 1
    assert err["temporary"] is False, "the identical call would produce the same answer"
    assert err["repair"]["next_step"] == "reduce_input"
    assert body["meta"]["session_id"], "the run happened, and its accounting is kept"


async def test_a_review_in_the_same_state_is_not_invalid_json(app, repo, monkeypatch):
    _oversize(monkeypatch)
    (repo / "a.py").write_text("x = 2\n")
    async with Client(app) as c:
        res = await c.call_tool(
            "amicus_review_changes",
            {"backend": "codex", "workspace_root": str(repo)},
            raise_on_error=False,
        )
    err = res.structured_content["error"]
    assert err["code"] == "answer_unavailable" and err["details"]["reason"] == "artifact_oversize"


async def test_a_symlinked_answer_file_is_refused_by_name_without_its_path(
    app, tmp_path, monkeypatch
):
    monkeypatch.setenv("FAKE_CODEX_ANSWER_MODE", "symlink")
    async with Client(app) as c:
        res = await c.call_tool(
            "amicus_consult",
            {"backend": "codex", "question": "q", "workspace_root": str(tmp_path)},
            raise_on_error=False,
        )
    body = res.structured_content
    err = body["error"]
    assert err["code"] == "answer_unavailable"
    assert err["details"]["reason"] == "artifact_not_regular"
    assert err["repair"]["next_step"] == "inspect_and_retry" and err["temporary"] is False
    assert err.get("actual_bytes") is None
    assert "last-message" not in json.dumps(body) and ".real" not in json.dumps(body)


async def test_an_absent_answer_file_is_the_backend_saying_nothing_not_a_refusal(
    app, tmp_path, monkeypatch
):
    """The control: nothing was refused, so this keeps its old meaning."""
    monkeypatch.setenv("FAKE_CODEX_ANSWER_MODE", "absent")
    async with Client(app) as c:
        res = await c.call_tool(
            "amicus_consult", {"backend": "codex", "question": "q", "workspace_root": str(tmp_path)}
        )
    body = res.structured_content
    assert body["ok"] is True and body["summary"] == "(the backend returned no message)"


async def test_a_failed_run_is_reported_as_its_failure_not_as_the_refusal(
    app, tmp_path, monkeypatch
):
    _oversize(monkeypatch)
    monkeypatch.setenv("FAKE_CODEX_EXIT", "1")
    monkeypatch.setenv("FAKE_CODEX_STDERR", "boom")
    async with Client(app) as c:
        res = await c.call_tool(
            "amicus_consult",
            {"backend": "codex", "question": "q", "workspace_root": str(tmp_path)},
            raise_on_error=False,
        )
    assert res.structured_content["error"]["code"] == "nonzero_exit"


async def test_a_delegate_keeps_its_diff_when_only_the_summary_was_refused(app, repo, monkeypatch):
    """The diff is captured from the worktree, not from the answer file, so it is still the
    honest primary result; what is missing is said, not hidden behind an error."""
    _oversize(monkeypatch)
    monkeypatch.setenv("FAKE_CODEX_WRITE", "a.py")
    async with Client(app) as c:
        res = await c.call_tool(
            "amicus_delegate",
            {
                "backend": "codex",
                "task": "edit a.py",
                "workspace_root": str(repo),
                "detail": "full",
            },
        )
    body = res.structured_content
    assert body["ok"] is True and "+changed" in body["diff"]
    assert "could not be read" in body["summary"] and "oversize" not in body["summary"].lower()
    # The summary is amicus's, so it is not passed off as the backend's own words, and it
    # makes no claim about the diff, which `meta.truncated` and `redacted_paths` describe.
    assert (body.get("raw_response") or {}).get("text") is None
    assert "complete" not in body["summary"]
    assert any("answer file" in w for w in body["meta"]["security_warnings"])


async def test_a_delegate_with_no_diff_and_no_answer_is_an_error(app, repo, monkeypatch):
    _oversize(monkeypatch)
    async with Client(app) as c:
        res = await c.call_tool(
            "amicus_delegate",
            {"backend": "codex", "task": "edit a.py", "workspace_root": str(repo)},
            raise_on_error=False,
        )
    assert res.structured_content["error"]["code"] == "answer_unavailable"


# --- a keyed run's retry-the-same-call failure (Copilot on PR #253, ADR 0039) ---------------


async def test_the_sync_tools_record_whether_the_call_was_keyed(app, tmp_path):
    args = {"backend": "codex", "question": "why?", "workspace_root": str(tmp_path)}
    async with Client(app) as c:
        unkeyed = (await c.call_tool("amicus_consult", args)).structured_content
        keyed = (
            await c.call_tool("amicus_consult", {**args, "idempotency_key": "k"})
        ).structured_content
        handle = (
            await c.call_tool("amicus_consult_async", {**args, "idempotency_key": "k2"})
        ).structured_content
        bare_handle = (await c.call_tool("amicus_consult_async", args)).structured_content
    store = lifecycle.job_store(server.state_of(app).settings)

    def keyed_on_disk(job_id):
        spec = store._job_dir(str(tmp_path), job_id) / "spec.json"
        return json.loads(spec.read_text())["keyed"]

    assert keyed_on_disk(unkeyed["meta"]["job_id"]) is False
    assert keyed_on_disk(keyed["meta"]["job_id"]) is True
    assert keyed_on_disk(handle["job_id"]) is True
    assert keyed_on_disk(bare_handle["job_id"]) is False


async def test_a_keyed_capture_failed_timeout_is_not_temporary(monkeypatch, tmp_path):
    """Codex's capture-failed timeout says to retry the same call once; under a key that call
    replays this error, so the keyed run's envelope is non-temporary and names a new key."""
    from tests.support import codexfixtures as cxf

    from amicus import errors
    from amicus.orchestration import run as run_mod
    from amicus.request import RunSpec
    from amicus.sdk.core.runtime import TIMED_OUT

    plugin, _ = cxf.make_backend()
    monkeypatch.setattr(plugin.binary, "resolve", lambda *a, **k: "/CODEX")
    monkeypatch.setattr(
        run_mod.runtime,
        "run_async",
        cxf.scripted_run_async(stderr=TIMED_OUT, exit_code=-9, timed_out=True, capture_failed=True),
    )
    spec = RunSpec(
        backend="codex",
        kind="consult",
        tool="amicus_consult_async",
        cwd=str(tmp_path),
        workspace_source="param",
        roots_source="client",
        host_name="TestHost",
        timeout_seconds=1800,
        background=True,
        question="q",
    )
    unkeyed = (await run_mod.run_request(spec, plugin))["error"]
    assert unkeyed["code"] == "timeout" and unkeyed["temporary"] is True
    assert not unkeyed["repair"]["alternative"].startswith(errors.KEYED_REPLAY_NOTE)
    import dataclasses

    # The worker stores a keyed run's outcome through keyed_stored_error (ADR 0046).
    run = await run_mod.run_request(dataclasses.replace(spec, keyed=True), plugin)
    keyed = errors.keyed_stored_error(run, spec.tool)["error"]
    assert keyed["code"] == "timeout" and keyed["temporary"] is False
    assert keyed["retry_after_ms"] is None
    assert keyed["repair"]["next_step"] == "use_new_idempotency_key"
    assert keyed["repair"]["tool"] == "amicus_consult_async"
    assert keyed["repair"]["alternative"].startswith(errors.KEYED_REPLAY_NOTE)
    assert keyed["repair"]["alternative"].endswith(unkeyed["repair"]["alternative"])


async def test_the_same_key_replays_a_failed_keyed_run(app, tmp_path, monkeypatch):
    """The premise of the test above: a keyed call whose run failed is replayed, error and
    all, by the same call under the same key, and codex is not spawned again (ADR 0020). So
    the error it replays is not temporary, though the same failure unkeyed is (#254)."""
    from amicus import errors

    monkeypatch.setenv("FAKE_CODEX_EXIT", "1")
    monkeypatch.setenv("FAKE_CODEX_STDERR", "boom")
    args = {"backend": "codex", "question": "why?", "workspace_root": str(tmp_path)}
    keyed = {**args, "idempotency_key": "fails"}
    async with Client(app) as c:
        unkeyed = await c.call_tool("amicus_consult", args, raise_on_error=False)
        first = await c.call_tool("amicus_consult", keyed, raise_on_error=False)
        again = await c.call_tool("amicus_consult", keyed, raise_on_error=False)
    assert unkeyed.is_error and first.is_error and again.is_error
    plain = unkeyed.structured_content["error"]
    assert plain["code"] == "nonzero_exit" and plain["temporary"] is True
    error = first.structured_content["error"]
    assert error["code"] == "nonzero_exit" and error["temporary"] is False
    assert error["retry_after_ms"] is None
    assert (
        error["repair"]["alternative"] == errors.KEYED_REPLAY_NOTE + plain["repair"]["alternative"]
    )
    assert again.structured_content["error"] == error
    assert again.structured_content["meta"]["idempotency_replayed"] is True
    assert len(_argv(tmp_path)) == 2
