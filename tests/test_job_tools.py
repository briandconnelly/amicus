"""The five amicus_job_* tools end to end through the fake codex: status, result, consume,
cancel, list, the filters, the task-id echo, and the workspace and not-found envelopes."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import tempfile
import textwrap
import time
from pathlib import Path

import pytest
from fastmcp import Client, Context
from jsonschema import Draft202012Validator

from amicus import config, errors, server
from amicus.jobs import delivery, lifecycle, lookup
from amicus.jobs import store as job_store_mod
from amicus.jobs.store import DiscardOutcome, JobStore, ResultUnreadable
from amicus.registry import BackendRegistry
from amicus.schemas.fingerprint import RESULT_FORMAT
from amicus.schemas.params import MAX_STATUS_WAIT_SECONDS

# Linux's MAX_ARG_STRLEN: one argv element or environment string longer than this fails
# the spawn with E2BIG there, while macOS limits only the total, so a test can pass on one
# and fail on the other. Every worker spawn in this file is held to the Linux limit.
_MAX_ARG_STRLEN = 131_072


@pytest.fixture(autouse=True)
def _spawn_strings_fit_linux(monkeypatch):
    real_popen = job_store_mod.subprocess.Popen

    def checked(args, *rest, **kwargs):
        env = kwargs.get("env") or os.environ
        strings = [*map(str, args), *(f"{k}={v}" for k, v in env.items())]
        too_long = [s[:40] for s in strings if len(s.encode()) + 1 > _MAX_ARG_STRLEN]
        assert not too_long, f"a spawn string exceeds Linux's limit: {too_long}"
        return real_popen(args, *rest, **kwargs)

    monkeypatch.setattr(job_store_mod.subprocess, "Popen", checked)


def _make_app(tmp_path, fake_codex, monkeypatch, **env: str):
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("AMICUS_CODEX_BIN", str(fake_codex))
    monkeypatch.setenv("AMICUS_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("FAKE_CODEX_ARGV_FILE", str(tmp_path / "argv.jsonl"))
    monkeypatch.setenv("AMICUS_HOST_NAME", "TestHost")
    for key in (
        "FAKE_CODEX_EXIT",
        "FAKE_CODEX_STDERR",
        "FAKE_CODEX_ANSWER",
        "FAKE_CODEX_WRITE",
        "FAKE_CODEX_WRITE_CONTENT",
        "FAKE_CODEX_WRITE_CONTENT_FILE",
        "FAKE_CODEX_EVENTS",
        "FAKE_CODEX_SLEEP",
        "FAKE_CODEX_WAIT_FOR",
    ):
        monkeypatch.delenv(key, raising=False)
    settings = config.settings()
    return server.create_app(
        settings, BackendRegistry.load(settings.enabled_backends, entry_points=())
    )


@pytest.fixture
def app(tmp_path, fake_codex, monkeypatch):
    return _make_app(tmp_path, fake_codex, monkeypatch)


@pytest.fixture
def cwd_app(tmp_path, fake_codex, monkeypatch):
    """The same server with the operator opt-in that makes the process cwd a workspace."""
    return _make_app(tmp_path, fake_codex, monkeypatch, AMICUS_ALLOW_CWD_WORKSPACE="1")


@pytest.fixture
def gone_cwd(tmp_path, monkeypatch):
    """Issue #170: the server process's cwd is a directory that no longer exists, as
    after the Claude Code worktree it was started in is removed. Requested AFTER `app`
    so every other fixture is built from a live cwd; `tempfile`'s cached tempdir is
    cleared so the first temp-dir use inside the test recomputes it under the gone cwd."""
    saved = Path.cwd()
    doomed = tmp_path / "doomed"
    doomed.mkdir()
    os.chdir(doomed)
    try:
        # Everything after the chdir is inside the finally, so a failure here cannot
        # leave the rest of the session in a deleted directory.
        doomed.rmdir()
        with pytest.raises(FileNotFoundError):
            Path.cwd()
        monkeypatch.setattr(tempfile, "tempdir", None)
        yield
    finally:
        os.chdir(saved)


@pytest.fixture
def settings(app):
    return server.state_of(app).settings


@pytest.fixture
def store(settings):
    return lifecycle.job_store(settings)


async def _schemas(c):
    return {t.name: Draft202012Validator(t.output_schema) for t in await c.list_tools()}


async def _start(c, tmp_path, **extra):
    body = (
        await c.call_tool(
            "amicus_consult_async",
            {"backend": "codex", "question": "why?", "workspace_root": str(tmp_path), **extra},
        )
    ).structured_content
    assert body["ok"] is True
    return body["job_id"]


async def _wait_done(store, cwd, job_id, timeout=15.0):
    deadline = time.monotonic() + timeout
    while store.status(str(cwd), job_id)["status"] == "running":
        assert time.monotonic() < deadline
        await asyncio.sleep(0.05)


async def test_status_result_and_consume_lifecycle(app, store, tmp_path):
    ws = {"workspace_root": str(tmp_path)}
    async with Client(app) as c:
        schemas = await _schemas(c)
        job_id = await _start(c, tmp_path)
        status = (
            await c.call_tool("amicus_job_status", {"job_id": job_id, **ws})
        ).structured_content
        schemas["amicus_job_status"].validate(status)
        assert status["ok"] is True and status["backend"] == "codex" and status["kind"] == "consult"
        assert [k for k, v in status["meta"].items() if v is None] == []  # #47
        assert status["status"] in ("running", "done") and status["task_id"] is None
        assert (
            status["workspace"]["cwd"] == str(tmp_path)
            and status["workspace"]["workspace_source"] == "param"
        )
        early = await c.call_tool(
            "amicus_job_result", {"job_id": job_id, **ws}, raise_on_error=False
        )
        if early.is_error:  # the fake finishes in milliseconds; either branch is legitimate
            err = early.structured_content["error"]
            assert err["code"] == "job_running" and err["retry_after_ms"] >= 1000
            assert err["repair"]["arguments"] == {"job_id": job_id, "workspace_root": str(tmp_path)}
            assert early.structured_content["meta"]["job_kind"] == "consult"
        await _wait_done(store, tmp_path, job_id)
        done = (await c.call_tool("amicus_job_status", {"job_id": job_id, **ws})).structured_content
        assert (
            done["status"] == "done"
            and done["result_available"] is True
            and done["result_ok"] is True
        )
        assert done["poll_after_ms"] is None and done["expires_at"]
        res = await c.call_tool("amicus_job_result", {"job_id": job_id, **ws})
        body = res.structured_content
        schemas["amicus_job_result"].validate(body)
        assert res.is_error is False and body["ok"] is True and body["tool"] == "amicus_consult"
        assert body["summary"] == "Looks fine" and body["raw_response"]["text"] is None
        assert body["meta"]["job_id"] == job_id and "idempotency_replayed" not in body["meta"]
        assert "consume" not in body["meta"], "only a consume reports a disposition"
        full = (
            await c.call_tool("amicus_job_result", {"job_id": job_id, "detail": "full", **ws})
        ).structured_content
        assert full["raw_response"]["text"]
        again = (
            await c.call_tool("amicus_job_result", {"job_id": job_id, **ws})
        ).structured_content
        assert again["ok"] is True, "a plain read retains the record"
        consumed = (
            await c.call_tool("amicus_job_consume_result", {"job_id": job_id, **ws})
        ).structured_content
        assert consumed["ok"] is True and consumed["summary"] == "Looks fine"
        assert consumed["meta"]["consume"] == {"discard_outcome": "removed"}
        gone = await c.call_tool(
            "amicus_job_result", {"job_id": job_id, **ws}, raise_on_error=False
        )
        assert gone.is_error and gone.structured_content["error"]["code"] == "job_not_found"
        assert gone.structured_content["error"]["repair"]["arguments"] == ws
        twice = await c.call_tool(
            "amicus_job_consume_result", {"job_id": job_id, **ws}, raise_on_error=False
        )
        assert twice.structured_content["error"]["code"] == "job_not_found"


async def test_consume_keeps_a_record_it_could_not_deliver(app, store, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_CODEX_EXIT", "7")
    monkeypatch.setenv("FAKE_CODEX_STDERR", "boom")
    ws = {"workspace_root": str(tmp_path)}
    async with Client(app) as c:
        job_id = await _start(c, tmp_path)
        await _wait_done(store, tmp_path, job_id)
        status = (
            await c.call_tool("amicus_job_status", {"job_id": job_id, **ws})
        ).structured_content
        assert status["result_available"] is True and status["result_ok"] is False
        stored = await c.call_tool(
            "amicus_job_consume_result", {"job_id": job_id, **ws}, raise_on_error=False
        )
        assert stored.is_error and stored.structured_content["ok"] is False
        assert stored.structured_content["meta"]["job_id"] == job_id
        assert stored.structured_content["meta"]["consume"] == {"discard_outcome": "removed"}
        assert store.status(str(tmp_path), job_id) is None, "a delivered stored error is consumed"
        # A corrupt payload is described, not delivered, so it survives a consume.
        job2 = await _start(c, tmp_path)
        await _wait_done(store, tmp_path, job2)
        (store._job_dir(str(tmp_path), job2) / "result.json").write_text(
            '{"ok": true, "tool": "x"}'
        )
        corrupt = await c.call_tool(
            "amicus_job_consume_result", {"job_id": job2, **ws}, raise_on_error=False
        )
        assert corrupt.structured_content["error"]["code"] == "internal_error"
        assert store.status(str(tmp_path), job2) is not None


async def test_consume_reports_a_record_already_gone_as_missing(app, store, tmp_path, monkeypatch):
    """MISSING is a record the store dropped before this call's discard (a racing consume,
    or expiry): a repeat call returns job_not_found, as consume promises, but this call did
    not delete it, so the outcome says missing rather than removed. Delivery still
    happens (#44)."""
    real_discard = JobStore.discard

    def raced(self, cwd, job_id, **kw):
        assert real_discard(self, cwd, job_id, **kw) is DiscardOutcome.REMOVED
        return real_discard(self, cwd, job_id, **kw)

    monkeypatch.setattr(JobStore, "discard", raced)
    ws = {"workspace_root": str(tmp_path)}
    async with Client(app) as c:
        job_id = await _start(c, tmp_path)
        await _wait_done(store, tmp_path, job_id)
        consumed = (
            await c.call_tool("amicus_job_consume_result", {"job_id": job_id, **ws})
        ).structured_content
        assert consumed["ok"] is True and consumed["summary"] == "Looks fine"
        assert consumed["meta"]["consume"] == {"discard_outcome": "missing"}
        again = await c.call_tool(
            "amicus_job_consume_result", {"job_id": job_id, **ws}, raise_on_error=False
        )
        assert again.structured_content["error"]["code"] == "job_not_found"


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


async def test_consume_at_summary_returns_an_unstructured_reviews_answer(
    app, store, repo, monkeypatch
):
    """#306: the default-detail consume of an unstructured review used to null the only
    copy of the answer and then delete the record."""
    answer = "Just prose, no JSON object. The lock looks wrong."
    monkeypatch.setenv("FAKE_CODEX_ANSWER", answer)
    (repo / "a.py").write_text("x = 2\n")
    ws = {"workspace_root": str(repo)}
    async with Client(app) as c:
        started = (
            await c.call_tool("amicus_review_changes_async", {"backend": "codex", **ws})
        ).structured_content
        job_id = started["job_id"]
        await _wait_done(store, repo, job_id)
        consumed = (
            await c.call_tool("amicus_job_consume_result", {"job_id": job_id, **ws})
        ).structured_content
    assert consumed["ok"] is True and consumed["review_status"] == "unstructured"
    assert consumed["raw_response"]["text"] == answer
    assert "amicus_job_result" not in consumed["summary"], "the summary no longer promises a fetch"
    assert consumed["meta"]["consume"] == {"discard_outcome": "removed"}


@pytest.mark.parametrize("outcome", [DiscardOutcome.DELETE_FAILED, DiscardOutcome.STATE_CHANGED])
async def test_consume_reports_a_retained_record_and_a_follow_up_that_resolves_it(
    app, store, tmp_path, monkeypatch, outcome
):
    """An outcome that leaves the record still delivers, and meta.consume says so with a
    follow_up whose own call shows the record; a record still `done` is then deleted by a
    retried consume, as the follow_up's alternative says (#44)."""
    real_discard = JobStore.discard
    calls: list[str] = []

    def first_call_keeps_it(self, cwd, job_id, **kw):
        calls.append(job_id)
        return outcome if len(calls) == 1 else real_discard(self, cwd, job_id, **kw)

    monkeypatch.setattr(JobStore, "discard", first_call_keeps_it)
    ws = {"workspace_root": str(tmp_path)}
    async with Client(app) as c:
        job_id = await _start(c, tmp_path)
        await _wait_done(store, tmp_path, job_id)
        consumed = (
            await c.call_tool("amicus_job_consume_result", {"job_id": job_id, **ws})
        ).structured_content
        assert consumed["ok"] is True and consumed["summary"] == "Looks fine"
        follow_up = {
            "next_step": "inspect_and_retry",
            "tool": "amicus_job_status",
            "arguments": {"job_id": job_id, **ws},
            "alternative": delivery.CONSUME_FOLLOW_UP,
        }
        assert consumed["meta"]["consume"] == {
            "discard_outcome": outcome.value,
            "follow_up": follow_up,
        }
        checked = (await c.call_tool(follow_up["tool"], follow_up["arguments"])).structured_content
        assert checked["status"] == "done", "the record was retained"
        retried = (
            await c.call_tool("amicus_job_consume_result", {"job_id": job_id, **ws})
        ).structured_content
        assert retried["meta"]["consume"] == {"discard_outcome": "removed"}
        gone = await c.call_tool(
            "amicus_job_status", {"job_id": job_id, **ws}, raise_on_error=False
        )
        assert gone.structured_content["error"]["code"] == "job_not_found"


async def test_a_real_failed_delete_is_reported_and_leaves_the_record_consumable(
    app, store, tmp_path, monkeypatch
):
    """A real failure, not a faked outcome: the job directory's rmdir is refused. The store
    restores the whole record, so the follow_up's own call shows it still done, and a
    consume retried once the failure clears delivers it again and deletes it, as the
    follow_up's alternative says (#44, #124)."""
    ws = {"workspace_root": str(tmp_path)}
    async with Client(app) as c:
        job_id = await _start(c, tmp_path)
        await _wait_done(store, tmp_path, job_id)
        target = store._job_dir(str(tmp_path), job_id)
        refused: list[Path] = []
        real_rmdir = Path.rmdir

        def refuse_the_job_dir(self):
            if self == target:
                refused.append(self)
                raise OSError("rmdir refused")
            return real_rmdir(self)

        monkeypatch.setattr(Path, "rmdir", refuse_the_job_dir)
        consumed = (
            await c.call_tool("amicus_job_consume_result", {"job_id": job_id, **ws})
        ).structured_content
        assert refused, "control: the failure was injected"
        assert consumed["ok"] is True and consumed["summary"] == "Looks fine"
        disposition = consumed["meta"]["consume"]
        assert disposition["discard_outcome"] == "delete_failed"
        follow_up = disposition["follow_up"]
        checked = (await c.call_tool(follow_up["tool"], follow_up["arguments"])).structured_content
        assert checked["status"] == "done" and checked["result_available"] is True
        monkeypatch.undo()
        again = (
            await c.call_tool("amicus_job_consume_result", {"job_id": job_id, **ws})
        ).structured_content
        assert again["ok"] is True and again["summary"] == "Looks fine"
        assert again["meta"]["consume"] == {"discard_outcome": "removed"}
        assert not target.exists()


async def _terminal_error_job(c, store, tmp_path, monkeypatch, state):
    """A job left in `state` the way the store derives it: `cancelled` by a real cancel,
    `timeout` by a deadline already past at the next read, and `failed` as a finished record
    with no result.json and no terminal stamp, as a worker that exited without one leaves."""
    cwd = str(tmp_path)
    if state == "failed":
        job_id = await _start(c, tmp_path)
        await _wait_done(store, tmp_path, job_id)
        jd = store._job_dir(cwd, job_id)
        (jd / "result.json").unlink()
        meta = json.loads((jd / "meta.json").read_text(encoding="utf-8"))
        meta["terminal_status"] = None
        (jd / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    else:
        monkeypatch.setenv("FAKE_CODEX_SLEEP", "30")
        job_id = await _start(c, tmp_path)
        jd = store._job_dir(cwd, job_id)
        deadline = time.monotonic() + 10
        while not (jd / "worker.lock").exists() and time.monotonic() < deadline:
            await asyncio.sleep(0.05)
        assert (jd / "worker.lock").exists()
        if state == "cancelled":
            await c.call_tool("amicus_job_cancel", {"job_id": job_id, "workspace_root": cwd})
        else:
            meta = json.loads((jd / "meta.json").read_text(encoding="utf-8"))
            meta["deadline_epoch"] = 0
            (jd / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    assert store.status(cwd, job_id)["status"] == state, "control: the state was built"
    return job_id


@pytest.mark.parametrize(
    ("state", "code"),
    [("failed", "job_failed"), ("cancelled", "job_cancelled"), ("timeout", "job_timeout")],
)
async def test_consume_on_a_terminal_error_job_returns_the_error_and_deletes_it(
    app, store, tmp_path, monkeypatch, state, code
):
    """A failed, cancelled or timed-out job has no stored envelope, so a consume returns its
    terminal error, discards the record in the state it read, and reports that in
    meta.consume; a repeat call is job_not_found (#126). Before #126 it deleted nothing (#94),
    because the store had no delete safe for a `failed` record."""
    discards: list[tuple[str, str]] = []
    real_discard = JobStore.discard

    def counted(self, cwd, job_id, *, expected="done"):
        discards.append((job_id, expected))
        return real_discard(self, cwd, job_id, expected=expected)

    monkeypatch.setattr(JobStore, "discard", counted)
    ws = {"workspace_root": str(tmp_path)}
    async with Client(app) as c:
        schemas = await _schemas(c)
        job_id = await _terminal_error_job(c, store, tmp_path, monkeypatch, state)
        res = await c.call_tool(
            "amicus_job_consume_result", {"job_id": job_id, **ws}, raise_on_error=False
        )
        body = res.structured_content
        schemas["amicus_job_consume_result"].validate(body)
        assert res.is_error and body["error"]["code"] == code
        assert body["meta"]["consume"] == {"discard_outcome": "removed"}
        assert discards == [(job_id, state)]
        assert store.status(str(tmp_path), job_id) is None
        again = await c.call_tool(
            "amicus_job_consume_result", {"job_id": job_id, **ws}, raise_on_error=False
        )
        assert again.structured_content["error"]["code"] == "job_not_found"


async def test_consume_keeps_a_failed_record_whose_result_appears_before_the_discard(
    app, store, tmp_path, monkeypatch
):
    """The race #126 exists for: `failed` is derived on every read, never stamped, so a
    result.json that appears between the consume's read and its discard turns the record
    done. The discard must keep it and say state_changed, and the follow_up leads to a
    retried consume that delivers the result it would otherwise have destroyed."""
    real_discard = JobStore.discard
    stored: dict[str, bytes] = {}

    def result_appears_first(self, cwd, job_id, **kw):
        if stored:
            (self._job_dir(cwd, job_id) / "result.json").write_bytes(stored.pop("result"))
        return real_discard(self, cwd, job_id, **kw)

    ws = {"workspace_root": str(tmp_path)}
    async with Client(app) as c:
        job_id = await _start(c, tmp_path)
        await _wait_done(store, tmp_path, job_id)
        jd = store._job_dir(str(tmp_path), job_id)
        stored["result"] = (jd / "result.json").read_bytes()
        (jd / "result.json").unlink()
        meta = json.loads((jd / "meta.json").read_text(encoding="utf-8"))
        meta["terminal_status"] = None
        (jd / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
        assert store.status(str(tmp_path), job_id)["status"] == "failed", "control"
        monkeypatch.setattr(JobStore, "discard", result_appears_first)
        res = await c.call_tool(
            "amicus_job_consume_result", {"job_id": job_id, **ws}, raise_on_error=False
        )
        body = res.structured_content
        assert res.is_error and body["error"]["code"] == "job_failed"
        assert not stored, "control: the result appeared before the discard"
        disposition = body["meta"]["consume"]
        assert disposition["discard_outcome"] == "state_changed"
        follow_up = disposition["follow_up"]
        checked = (await c.call_tool(follow_up["tool"], follow_up["arguments"])).structured_content
        assert checked["status"] == "done" and checked["result_available"] is True
        retried = (
            await c.call_tool("amicus_job_consume_result", {"job_id": job_id, **ws})
        ).structured_content
        assert retried["ok"] is True and retried["summary"] == "Looks fine"
        assert retried["meta"]["consume"] == {"discard_outcome": "removed"}


async def test_cancel_running_then_terminal_is_idempotent(app, store, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_CODEX_SLEEP", "30")
    ws = {"workspace_root": str(tmp_path)}
    async with Client(app) as c:
        schemas = await _schemas(c)
        job_id = await _start(c, tmp_path)
        # The worker takes worker.lock before it reads the spec; wait for that, not for
        # backend events (the fake codex prints its events only after its sleep).
        lock = store._job_dir(str(tmp_path), job_id) / "worker.lock"
        deadline = time.monotonic() + 10
        while not lock.exists() and time.monotonic() < deadline:
            await asyncio.sleep(0.05)
        assert lock.exists()
        t0 = time.monotonic()
        cancelled = (
            await c.call_tool("amicus_job_cancel", {"job_id": job_id, **ws})
        ).structured_content
        schemas["amicus_job_cancel"].validate(cancelled)
        assert cancelled["ok"] is True and cancelled["status"] == "cancelled"
        assert cancelled["result_available"] is False and cancelled["cleanup_warnings"] == []
        assert time.monotonic() - t0 < 10
        again = (
            await c.call_tool("amicus_job_cancel", {"job_id": job_id, **ws})
        ).structured_content
        assert again["status"] == "cancelled" and again["elapsed_ms"] == cancelled["elapsed_ms"]
        res = await c.call_tool("amicus_job_result", {"job_id": job_id, **ws}, raise_on_error=False)
        assert res.structured_content["error"]["code"] == "job_cancelled"
        missing = await c.call_tool(
            "amicus_job_cancel", {"job_id": "f" * 32, **ws}, raise_on_error=False
        )
        assert missing.structured_content["error"]["code"] == "job_not_found"


async def test_a_filtered_list_reports_an_unreadable_task_index(
    app, store, settings, tmp_path, monkeypatch
):
    """#678: a task_id lookup that cannot read the index is a retryable error, never an
    empty page; unfiltered discovery still finds the job, and the repair then recovers it."""
    ws = {"workspace_root": str(tmp_path)}
    async with Client(app) as c:
        job_id = await _start(c, tmp_path)
        await _wait_done(store, tmp_path, job_id)
        task_map = lookup.task_map(settings)
        task_map.record("task-io", job_id)
        map_path = task_map._path
        real_read_text = Path.read_text

        def _eio(self, *args, **kwargs):
            if self == map_path:
                raise OSError(5, "Input/output error")
            return real_read_text(self, *args, **kwargs)

        monkeypatch.setattr(Path, "read_text", _eio)
        args = {"task_id": "task-io", "limit": 5, **ws}
        res = await c.call_tool("amicus_job_list", args, raise_on_error=False)
        assert res.is_error
        err = res.structured_content["error"]
        assert err["code"] == "internal_error" and err["temporary"] is True
        assert err["retry_after_ms"] > 0 and "do not start a new job" in err["message"]
        assert err["repair"]["tool"] == "amicus_job_list"
        assert err["repair"]["arguments"] == args
        unfiltered = (await c.call_tool("amicus_job_list", ws)).structured_content
        assert [j["job_id"] for j in unfiltered["jobs"]] == [job_id]
        assert unfiltered["jobs"][0]["task_id"] is None, "annotation lost, job still listed"
        monkeypatch.setattr(Path, "read_text", real_read_text)
        again = (
            await c.call_tool("amicus_job_list", err["repair"]["arguments"])
        ).structured_content
        assert [j["job_id"] for j in again["jobs"]] == [job_id]


async def test_list_filters_and_the_task_id_lookup(app, store, settings, tmp_path):
    ws = {"workspace_root": str(tmp_path)}
    async with Client(app) as c:
        schemas = await _schemas(c)
        first = await _start(c, tmp_path)
        await _wait_done(store, tmp_path, first)
        second = await _start(c, tmp_path)
        await _wait_done(store, tmp_path, second)
        lookup.task_map(settings).record("task-xyz", first)
        listed = (await c.call_tool("amicus_job_list", ws)).structured_content
        schemas["amicus_job_list"].validate(listed)
        # #47: a job-lifecycle success is as sparse as a delivered paid one.
        assert [k for k, v in listed["meta"].items() if v is None] == []
        assert [j["job_id"] for j in listed["jobs"]] == [second, first]
        assert listed["truncated"] is False and listed["truncation_hint"] is None
        assert listed["has_more"] is False
        assert listed["jobs"][1]["task_id"] == "task-xyz" and listed["jobs"][0]["task_id"] is None
        assert listed["jobs"][0]["backend"] == "codex" and listed["jobs"][0]["result_ok"] is True
        limited = (await c.call_tool("amicus_job_list", {"limit": 1, **ws})).structured_content
        assert [j["job_id"] for j in limited["jobs"]] == [second] and limited["truncated"] is True
        assert "cursor" in limited["truncation_hint"] and limited["next_cursor"]
        by_task = (
            await c.call_tool("amicus_job_list", {"task_id": "task-xyz", **ws})
        ).structured_content
        assert [j["job_id"] for j in by_task["jobs"]] == [first]
        no_task = (
            await c.call_tool("amicus_job_list", {"task_id": "nope", **ws})
        ).structured_content
        assert no_task["ok"] is True and no_task["jobs"] == [] and no_task["truncated"] is False
        by_status = (
            await c.call_tool("amicus_job_list", {"status": "running", **ws})
        ).structured_content
        assert by_status["jobs"] == []
        by_backend = (
            await c.call_tool("amicus_job_list", {"backend": "pi", **ws})
        ).structured_content
        assert by_backend["jobs"] == []
        status = (
            await c.call_tool("amicus_job_status", {"job_id": first, **ws})
        ).structured_content
        assert status["task_id"] == "task-xyz"
        result = (
            await c.call_tool("amicus_job_result", {"job_id": first, **ws})
        ).structured_content
        assert result["meta"]["task_id"] == "task-xyz"


async def test_foreign_and_malformed_records_are_not_found(app, store, tmp_path):
    ws = {"workspace_root": str(tmp_path)}
    async with Client(app) as c:
        job_id = await _start(c, tmp_path)
        await _wait_done(store, tmp_path, job_id)
        meta_path = store._job_dir(str(tmp_path), job_id) / "meta.json"
        meta = meta_path.read_text().replace('"backend": "codex"', '"backend": "Not Ours"')
        meta_path.write_text(meta)
        for tool in (
            "amicus_job_status",
            "amicus_job_result",
            "amicus_job_consume_result",
            "amicus_job_cancel",
        ):
            res = await c.call_tool(tool, {"job_id": job_id, **ws}, raise_on_error=False)
            assert res.structured_content["error"]["code"] == "job_not_found", tool
        listed = (await c.call_tool("amicus_job_list", ws)).structured_content
        assert listed["jobs"] == []
        assert store.status(str(tmp_path), job_id) is not None, "never deleted, only hidden"


async def test_workspace_rules_apply_to_every_job_tool(app, tmp_path):
    async with Client(app) as c:
        for tool, args in (
            ("amicus_job_status", {"job_id": "a" * 32}),
            ("amicus_job_result", {"job_id": "a" * 32}),
            ("amicus_job_consume_result", {"job_id": "a" * 32}),
            ("amicus_job_export_diff", {"job_id": "a" * 32, "path": str(tmp_path / "x")}),
            ("amicus_job_cancel", {"job_id": "a" * 32}),
            ("amicus_job_list", {}),
        ):
            res = await c.call_tool(tool, args, raise_on_error=False)
            err = res.structured_content["error"]
            assert (
                err["code"] == "invalid_workspace_root"
                and err["details"]["field"] == "workspace_root"
            ), tool
            assert res.structured_content["meta"]["roots_source"] in ("not_negotiated", "client")
            res = await c.call_tool(
                tool, {**args, "workspace_root": str(tmp_path)}, raise_on_error=False
            )
            if tool == "amicus_job_list":
                assert res.structured_content["ok"] is True and res.structured_content["jobs"] == []
            else:
                assert res.structured_content["error"]["code"] == "job_not_found", tool


async def test_two_tasks_on_one_job_report_the_first_task_on_every_surface(
    app, store, settings, tmp_path
):
    """A keyed sync replay from another task records a further forward association (#66,
    ADR 0020). The job's task_id is the FIRST association on status, result and list
    alike (not a claim about which task created it), and a list filtered by either task
    finds the job."""
    ws = {"workspace_root": str(tmp_path)}
    async with Client(app) as c:
        job = await _start(c, tmp_path)
        await _wait_done(store, tmp_path, job)
        task_map = lookup.task_map(settings)
        task_map.record("task-first", job)
        task_map.record("task-second", job)
        listed = (await c.call_tool("amicus_job_list", ws)).structured_content
        by_second = (
            await c.call_tool("amicus_job_list", {"task_id": "task-second", **ws})
        ).structured_content
        status = (await c.call_tool("amicus_job_status", {"job_id": job, **ws})).structured_content
        result = (await c.call_tool("amicus_job_result", {"job_id": job, **ws})).structured_content
    assert [j["task_id"] for j in listed["jobs"]] == ["task-first"]
    assert [(j["job_id"], j["task_id"]) for j in by_second["jobs"]] == [(job, "task-first")]
    assert status["task_id"] == "task-first" and result["meta"]["task_id"] == "task-first"


async def test_a_failed_expiry_cleanup_during_consume_is_delete_failed(
    app, store, tmp_path, monkeypatch
):
    """Codex's review of #44: a record that expires between the read and the discard is
    cleaned up inside the discard. When that cleanup fails, the files remain, so the
    outcome is delete_failed, not missing (#125). The follow_up's call answers
    job_not_found, the branch of its alternative that says the store no longer serves the
    record, because an expired record is dropped on every read; a repeat consume agrees."""
    ws = {"workspace_root": str(tmp_path)}
    async with Client(app) as c:
        job_id = await _start(c, tmp_path)
        await _wait_done(store, tmp_path, job_id)
        target = store._job_dir(str(tmp_path), job_id)
        expired = [False]
        refused: list[Path] = []
        real_discard = JobStore.discard
        real_rmdir = Path.rmdir

        def expire_then_discard(self, cwd, jid, **kw):
            expired[0] = True
            return real_discard(self, cwd, jid, **kw)

        def refuse_the_job_dir(self):
            if self == target:
                refused.append(self)
                raise OSError("rmdir refused")
            return real_rmdir(self)

        monkeypatch.setattr(JobStore, "_expired", lambda self, meta: expired[0])
        monkeypatch.setattr(JobStore, "discard", expire_then_discard)
        monkeypatch.setattr(Path, "rmdir", refuse_the_job_dir)
        consumed = (
            await c.call_tool("amicus_job_consume_result", {"job_id": job_id, **ws})
        ).structured_content
        assert refused, "control: the expiry cleanup ran and failed"
        assert consumed["ok"] is True and consumed["summary"] == "Looks fine"
        disposition = consumed["meta"]["consume"]
        assert disposition["discard_outcome"] == "delete_failed"
        assert target.exists(), "files the failed cleanup left remain"
        follow_up = disposition["follow_up"]
        checked = await c.call_tool(follow_up["tool"], follow_up["arguments"], raise_on_error=False)
        assert checked.structured_content["error"]["code"] == "job_not_found"
        again = await c.call_tool(
            "amicus_job_consume_result", {"job_id": job_id, **ws}, raise_on_error=False
        )
        assert again.structured_content["error"]["code"] == "job_not_found"


async def test_an_explicit_root_survives_a_deleted_server_cwd(app, store, tmp_path, gone_cwd):
    """Issue #170: with the process cwd gone, every job tool and a paid call that named
    its workspace still work; before the fix each raised FileNotFoundError into the
    guard's retryable internal_error, which sent the caller into a retry loop."""
    ws = {"workspace_root": str(tmp_path)}
    async with Client(app) as c:
        listed = (await c.call_tool("amicus_job_list", ws)).structured_content
        assert listed["ok"] is True and listed["jobs"] == []
        missing = await c.call_tool(
            "amicus_job_status", {"job_id": "a" * 32, **ws}, raise_on_error=False
        )
        assert missing.structured_content["error"]["code"] == "job_not_found"
        job_id = await _start(c, tmp_path)
        await _wait_done(store, tmp_path, job_id)
        result = (
            await c.call_tool("amicus_job_result", {"job_id": job_id, **ws})
        ).structured_content
        assert result["ok"] is True and result["tool"] == "amicus_consult"
        # A synchronous paid call prepares the backend in the server process itself, so
        # its temp files and the spawn happen under the deleted cwd.
        sync = (
            await c.call_tool("amicus_consult", {"backend": "codex", "question": "why?", **ws})
        ).structured_content
        assert sync["ok"] is True and sync["meta"]["cwd"] == str(tmp_path)


async def test_a_needed_but_deleted_cwd_is_a_workspace_error_not_internal(
    cwd_app, tmp_path, gone_cwd
):
    """Issue #170: under AMICUS_ALLOW_CWD_WORKSPACE=1 with no root named, the deleted cwd
    is the workspace the call would use. That is reported as a non-temporary
    invalid_workspace_root with no repair (no call can mint the directory) on both the
    job path and the paid path, and no backend runs."""
    async with Client(cwd_app) as c:
        for tool, args in (
            ("amicus_job_list", {}),
            ("amicus_consult", {"backend": "codex", "question": "why?"}),
        ):
            res = await c.call_tool(tool, args, raise_on_error=False)
            assert res.is_error, tool
            err = res.structured_content["error"]
            assert err["code"] == "invalid_workspace_root", tool
            assert err["temporary"] is False and "repair" not in err, tool
            assert err["details"]["field"] == "workspace_root", tool
            assert "no longer exists" in err["message"] and "restart" in err["message"], tool
            assert err["details"]["reason"] == "cwd_gone", tool
    assert not (tmp_path / "argv.jsonl").exists(), "the fake codex was spawned"


async def test_a_live_cwd_still_resolves_under_the_opt_in(cwd_app, tmp_path, monkeypatch):
    """Positive control for the test above: the same server and call, from a cwd that
    exists, resolves the workspace from it and says so."""
    live = tmp_path / "live"
    live.mkdir()
    monkeypatch.chdir(live)
    async with Client(cwd_app) as c:
        listed = (await c.call_tool("amicus_job_list", {})).structured_content
    assert listed["ok"] is True and listed["meta"]["workspace_source"] == "cwd"
    assert listed["meta"]["cwd"] == str(live.resolve()) and listed["meta"]["workspace_warning"]


async def test_a_full_cap_refuses_a_paid_call_until_the_result_is_fetched(
    tmp_path, fake_codex, monkeypatch
):
    """Issue #244 end to end: with AMICUS_JOB_MAX_COUNT=1, a finished result nobody has
    fetched is never evicted to make room. A new paid call is refused pre-spend with
    job_cap_reached until amicus_job_result returns the result once; a status read or a
    list does not count as returning it."""
    app = _make_app(tmp_path, fake_codex, monkeypatch, AMICUS_JOB_MAX_COUNT="1")
    store = lifecycle.job_store(server.state_of(app).settings)
    ws = {"workspace_root": str(tmp_path)}
    async with Client(app) as c:
        first = await _start(c, tmp_path)
        await _wait_done(store, tmp_path, first)
        await c.call_tool("amicus_job_status", {"job_id": first, **ws})
        await c.call_tool("amicus_job_list", ws)
        argv_file = tmp_path / "argv.jsonl"
        runs_before = argv_file.read_text().count("\n")
        refused = await c.call_tool(
            "amicus_consult_async",
            {"backend": "codex", "question": "again?", **ws},
            raise_on_error=False,
        )
        assert refused.is_error is True
        err = refused.structured_content["error"]
        assert err["code"] == "job_cap_reached" and err["temporary"] is True
        assert err["repair"]["tool"] == "amicus_job_list" and err["repair"]["arguments"] == ws
        assert argv_file.read_text().count("\n") == runs_before  # nothing was spent
        body = (await c.call_tool("amicus_job_result", {"job_id": first, **ws})).structured_content
        assert body["ok"] is True
        second = await _start(c, tmp_path)
        await _wait_done(store, tmp_path, second)
        listed = (await c.call_tool("amicus_job_list", ws)).structured_content
        assert [j["job_id"] for j in listed["jobs"]] == [second]


async def test_an_unreadable_result_holds_its_cap_slot_and_both_repairs_say_so(
    tmp_path, fake_codex, monkeypatch
):
    """#277: a current-format result that fails validation is never delivered, so a consume
    keeps it and the cap never evicts it. Its non-temporary internal_error and the
    job_cap_reached that refuses the new job it prescribes both say it only expires."""
    app = _make_app(tmp_path, fake_codex, monkeypatch, AMICUS_JOB_MAX_COUNT="1")
    store = lifecycle.job_store(server.state_of(app).settings)
    ws = {"workspace_root": str(tmp_path)}
    async with Client(app) as c:
        first = await _start(c, tmp_path)
        await _wait_done(store, tmp_path, first)
        result = store._job_dir(str(tmp_path), first) / "result.json"
        result.write_text(json.dumps({"ok": True, "tool": "amicus_consult"}))
        consumed = await c.call_tool(
            "amicus_job_consume_result", {"job_id": first, **ws}, raise_on_error=False
        )
        err = consumed.structured_content["error"]
        assert err["code"] == "internal_error" and err["temporary"] is False
        assert err["repair"]["next_step"] == "start_new_job"
        assert "AMICUS_JOB_TTL" in err["repair"]["alternative"]
        assert result.exists()
        refused = await c.call_tool(
            "amicus_consult_async",
            {"backend": "codex", "question": "again?", **ws},
            raise_on_error=False,
        )
        err = refused.structured_content["error"]
        assert err["code"] == "job_cap_reached"
        assert "internal_error here" in err["repair"]["alternative"]


async def test_an_unreadable_result_under_a_replayed_key(tmp_path, fake_codex, monkeypatch):
    """#277, as its repair states it: a same-key sync replay re-reads the record and returns
    the non-temporary internal_error, and a same-key _async replay hands back the finished
    job, whose result returns it. Neither spends again."""
    app = _make_app(tmp_path, fake_codex, monkeypatch)
    store = lifecycle.job_store(server.state_of(app).settings)
    ws = {"workspace_root": str(tmp_path)}
    args = {"backend": "codex", "question": "why?", "idempotency_key": "k", **ws}

    def corrupt(job_id: str) -> None:
        result = store._job_dir(str(tmp_path), job_id) / "result.json"
        result.write_text(json.dumps({"ok": True, "tool": "amicus_consult"}))

    async with Client(app) as c:
        first = (await c.call_tool("amicus_consult", args)).structured_content
        corrupt(first["meta"]["job_id"])
        again = await c.call_tool("amicus_consult", args, raise_on_error=False)
        err = again.structured_content["error"]
        assert err["code"] == "internal_error" and err["temporary"] is False

        job_id = await _start(c, tmp_path, idempotency_key="k")
        await _wait_done(store, tmp_path, job_id)
        corrupt(job_id)
        handle = (await c.call_tool("amicus_consult_async", args)).structured_content
        assert handle["job_id"] == job_id and handle["status"] == "done"
        fetched = await c.call_tool(
            "amicus_job_result", {"job_id": job_id, **ws}, raise_on_error=False
        )
        err = fetched.structured_content["error"]
        assert err["code"] == "internal_error" and err["temporary"] is False
    assert (tmp_path / "argv.jsonl").read_text().count("\n") == 2


async def test_list_pages_by_cursor_and_survives_a_consumed_anchor(app, store, tmp_path):
    """#249: limit=1 walks three jobs in three pages; the second page still resolves after
    its anchor (the first page's last job) was consumed, because the cursor is the anchor's
    (started_epoch, job_id) rather than a position; the last page carries no cursor."""
    ws = {"workspace_root": str(tmp_path)}
    async with Client(app) as c:
        schemas = await _schemas(c)
        ids = []
        for _ in range(3):
            job_id = await _start(c, tmp_path)
            await _wait_done(store, tmp_path, job_id)
            ids.append(job_id)
        first = (await c.call_tool("amicus_job_list", {"limit": 1, **ws})).structured_content
        schemas["amicus_job_list"].validate(first)
        assert [j["job_id"] for j in first["jobs"]] == [ids[2]]
        assert first["truncated"] is True and first["next_cursor"]
        # has_more is the pagination signal; truncated is its 0.6.0 alias on this tool.
        assert first["has_more"] is True
        assert "cursor" in first["truncation_hint"]
        await c.call_tool("amicus_job_consume_result", {"job_id": ids[2], **ws})
        second = (
            await c.call_tool("amicus_job_list", {"limit": 1, "cursor": first["next_cursor"], **ws})
        ).structured_content
        assert [j["job_id"] for j in second["jobs"]] == [ids[1]] and second["truncated"] is True
        third = (
            await c.call_tool(
                "amicus_job_list", {"limit": 1, "cursor": second["next_cursor"], **ws}
            )
        ).structured_content
        assert [j["job_id"] for j in third["jobs"]] == [ids[0]]
        assert third["truncated"] is False and third["next_cursor"] is None
        assert third["has_more"] is False
        assert third["truncation_hint"] is None
        # A cursor with a filter keeps the filter; omitting limit after a cursor returns the rest.
        rest = (
            await c.call_tool("amicus_job_list", {"cursor": first["next_cursor"], **ws})
        ).structured_content
        assert [j["job_id"] for j in rest["jobs"]] == [ids[1], ids[0]]
        filtered = (
            await c.call_tool(
                "amicus_job_list", {"cursor": first["next_cursor"], "status": "running", **ws}
            )
        ).structured_content
        assert filtered["jobs"] == [] and filtered["next_cursor"] is None


async def test_list_rejects_a_malformed_cursor(app, tmp_path):
    """Only the shape is checked: a well-formed cursor is an anchor, issued or not. A
    non-finite epoch is malformed, since `nan` compares false to every row and would return
    an empty page instead of an error."""
    ws = {"workspace_root": str(tmp_path)}
    hex32 = "a" * 32
    async with Client(app) as c:
        for bad in (
            "nope",
            "1.5:short",
            "x:" + hex32,
            ":" + hex32,
            "nan:" + hex32,
            "inf:" + hex32,
            "-inf:" + hex32,
        ):
            res = await c.call_tool("amicus_job_list", {"cursor": bad, **ws}, raise_on_error=False)
            err = res.structured_content["error"]
            assert err["code"] == "invalid_arguments", bad
            assert (
                err["details"]["field"] == "cursor" and err["repair"]["tool"] == "amicus_job_list"
            )
            assert "cursor" in err["repair"]["alternative"]


async def test_list_pages_through_equal_start_times_without_skipping(app, store, tmp_path):
    """#249: every job shares one started_epoch, so the page boundary falls inside the tie.
    The anchor compares (started_epoch, job_id), not the epoch alone, or every job tied with
    the anchor would be skipped; limit=1 must still walk all three, in job_id order."""
    ws = {"workspace_root": str(tmp_path)}
    cwd = str(tmp_path)
    async with Client(app) as c:
        ids = []
        for _ in range(3):
            job_id = await _start(c, tmp_path)
            await _wait_done(store, tmp_path, job_id)
            ids.append(job_id)
        for jd in store._job_dirs(store._ws_dir(cwd)):
            meta = store._read_meta(jd)
            assert meta is not None
            meta["started_epoch"] = 1_700_000_000.0
            store._write_meta(jd, meta)
        walked: list[str] = []
        cursor = None
        for _ in range(4):
            args = {"limit": 1, **ws, **({"cursor": cursor} if cursor else {})}
            page = (await c.call_tool("amicus_job_list", args)).structured_content
            walked += [j["job_id"] for j in page["jobs"]]
            cursor = page["next_cursor"]
            if cursor is None:
                break
    assert walked == sorted(ids, reverse=True)


# Issue #266: with no way to block on a job, agents polled ~/.cache/amicus directly from a
# background shell loop. wait_seconds holds the status call until the job leaves running.


async def test_status_wait_returns_when_the_job_finishes(app, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_CODEX_SLEEP", "1")
    ws = {"workspace_root": str(tmp_path)}
    async with Client(app) as c:
        job_id = await _start(c, tmp_path)
        began = time.monotonic()
        status = (
            await c.call_tool("amicus_job_status", {"job_id": job_id, "wait_seconds": 20, **ws})
        ).structured_content
        waited = time.monotonic() - began
    assert status["status"] == "done" and status["result_available"] is True
    assert waited < 15, "the wait ends when the job does, not when wait_seconds runs out"


async def test_status_wait_ends_at_wait_seconds_while_running(app, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_CODEX_SLEEP", "10")
    ws = {"workspace_root": str(tmp_path)}
    async with Client(app) as c:
        job_id = await _start(c, tmp_path)
        began = time.monotonic()
        status = (
            await c.call_tool("amicus_job_status", {"job_id": job_id, "wait_seconds": 1, **ws})
        ).structured_content
        waited = time.monotonic() - began
        await c.call_tool("amicus_job_cancel", {"job_id": job_id, **ws})
    assert status["status"] == "running" and status["poll_after_ms"] >= 1000
    assert 0.9 <= waited < 5, "a running job holds the call for wait_seconds, then returns"


@pytest.mark.parametrize("tool", ["amicus_job_result"])
async def test_a_result_read_waits_for_the_job_then_delivers(app, tmp_path, monkeypatch, tool):
    """#724: one call waits for the job and fetches it."""
    monkeypatch.setenv("FAKE_CODEX_SLEEP", "1")
    ws = {"workspace_root": str(tmp_path)}
    async with Client(app) as c:
        job_id = await _start(c, tmp_path)
        began = time.monotonic()
        body = (
            await c.call_tool(tool, {"job_id": job_id, "wait_seconds": 20, **ws})
        ).structured_content
        waited = time.monotonic() - began
    assert body["ok"] is True and body["tool"] == "amicus_consult"
    assert waited < 15, "the wait ends when the job does"


@pytest.mark.parametrize("tool", ["amicus_job_result", "amicus_job_export_diff"])
async def test_a_result_read_wait_that_runs_out_is_job_running(app, tmp_path, monkeypatch, tool):
    monkeypatch.setenv("FAKE_CODEX_SLEEP", "10")
    ws = {"workspace_root": str(tmp_path)}
    args: dict = {"path": str(tmp_path / "out.patch")} if tool == "amicus_job_export_diff" else {}
    async with Client(app) as c:
        job_id = await _start(c, tmp_path)
        began = time.monotonic()
        res = await c.call_tool(
            tool, {"job_id": job_id, "wait_seconds": 1, **ws, **args}, raise_on_error=False
        )
        waited = time.monotonic() - began
        await c.call_tool("amicus_job_cancel", {"job_id": job_id, **ws})
    assert res.structured_content["error"]["code"] == "job_running"
    assert 0.9 <= waited < 5
    assert not (tmp_path / "out.patch").exists()


async def test_a_status_wait_reports_progress(app, tmp_path, monkeypatch):
    """#724: a long hold sends progress, so a host that resets its timeout on it survives."""
    monkeypatch.setenv("FAKE_CODEX_SLEEP", "10")
    ws = {"workspace_root": str(tmp_path)}
    seen: list[tuple[float, float | None]] = []

    async def on_progress(progress, total, message):
        seen.append((progress, total))

    async with Client(app) as c:
        job_id = await _start(c, tmp_path)
        await c.call_tool(
            "amicus_job_status",
            {"job_id": job_id, "wait_seconds": 3, **ws},
            progress_handler=on_progress,
        )
        await c.call_tool("amicus_job_cancel", {"job_id": job_id, **ws})
    assert seen and all(total == 3.0 and 0 < done <= 3.0 for done, total in seen)


async def test_a_stalled_progress_report_does_not_extend_the_wait(app, tmp_path, monkeypatch):
    """#724 review: the wait deadline still applies when a progress report hangs."""
    # Never released: the job stays running until it is cancelled below.
    monkeypatch.setenv("FAKE_CODEX_WAIT_FOR", str(tmp_path / "never"))
    monkeypatch.setattr(lifecycle, "SYNC_PROGRESS_THROTTLE_S", 0.05)
    # Past the watchdog, so a wait the stalled report holds open fails rather than passes.
    monkeypatch.setattr(lifecycle, "SYNC_PROGRESS_REPORT_TIMEOUT_S", 60.0)
    ws = {"workspace_root": str(tmp_path)}
    entered = asyncio.Event()

    async def stall(self, *args, **kwargs):
        entered.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(Context, "report_progress", stall)
    async with Client(app) as c:
        job_id = await _start(c, tmp_path)
        try:
            began = time.monotonic()
            res = await asyncio.wait_for(
                c.call_tool("amicus_job_status", {"job_id": job_id, "wait_seconds": 2, **ws}),
                timeout=10,
            )
            waited = time.monotonic() - began
        finally:
            await c.call_tool("amicus_job_cancel", {"job_id": job_id, **ws})
    assert entered.is_set(), "no progress report was in flight, so nothing was tested"
    assert res.structured_content["status"] == "running"
    assert 1.5 <= waited < 3.5, "the wait did not end at wait_seconds with the job running"


async def test_status_wait_notices_job_completion_during_stalled_progress(
    app, tmp_path, monkeypatch
):
    """The job finishes only once a progress report has begun and stalled, and the wait
    returns without waiting for that report, cancelling it on the way out."""
    gate = tmp_path / "release-job"
    monkeypatch.setenv("FAKE_CODEX_WAIT_FOR", str(gate))
    monkeypatch.setattr(lifecycle, "SYNC_PROGRESS_THROTTLE_S", 0.05)
    # Past the watchdog, so a wait that waits for the stalled report cannot pass in time.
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
        job_id = await _start(c, tmp_path)
        try:
            res = await asyncio.wait_for(
                c.call_tool(
                    "amicus_job_status",
                    {"job_id": job_id, "wait_seconds": 20, "workspace_root": str(tmp_path)},
                ),
                timeout=10,
            )
        finally:
            await c.call_tool(
                "amicus_job_cancel", {"job_id": job_id, "workspace_root": str(tmp_path)}
            )
        assert reports == 1 and cancelled.is_set()
    assert res.structured_content["status"] == "done"


@pytest.mark.parametrize(
    "tool",
    [
        "amicus_job_status",
        "amicus_job_result",
        "amicus_job_export_diff",
    ],
)
@pytest.mark.parametrize("wait", [51, MAX_STATUS_WAIT_SECONDS])
async def test_every_job_read_accepts_a_wait_past_the_old_ceiling(app, tmp_path, tool, wait):
    args: dict = {"path": str(tmp_path / "x.patch")} if tool == "amicus_job_export_diff" else {}
    async with Client(app) as c:
        res = await c.call_tool(
            tool,
            {"job_id": "0" * 32, "wait_seconds": wait, "workspace_root": str(tmp_path), **args},
            raise_on_error=False,
        )
    assert res.structured_content["error"]["code"] == "job_not_found"


async def test_status_wait_does_not_hold_a_missing_job(app, tmp_path):
    began = time.monotonic()
    async with Client(app) as c:
        res = await c.call_tool(
            "amicus_job_status",
            {"job_id": "0" * 32, "wait_seconds": 5, "workspace_root": str(tmp_path)},
            raise_on_error=False,
        )
    assert res.structured_content["error"]["code"] == "job_not_found"
    assert time.monotonic() - began < 3


async def test_status_wait_does_not_hold_a_foreign_running_record(
    app, store, tmp_path, monkeypatch
):
    monkeypatch.setenv("FAKE_CODEX_SLEEP", "10")
    ws = {"workspace_root": str(tmp_path)}
    async with Client(app) as c:
        job_id = await _start(c, tmp_path)
        meta_path = store._job_dir(str(tmp_path), job_id) / "meta.json"
        ours = meta_path.read_text()
        meta_path.write_text(ours.replace('"backend": "codex"', '"backend": "Not Ours"'))
        began = time.monotonic()
        res = await c.call_tool(
            "amicus_job_status", {"job_id": job_id, "wait_seconds": 5, **ws}, raise_on_error=False
        )
        waited = time.monotonic() - began
        meta_path.write_text(ours)
        await c.call_tool("amicus_job_cancel", {"job_id": job_id, **ws})
    assert res.structured_content["error"]["code"] == "job_not_found"
    assert waited < 3, "a record amicus does not own is reported at once, never waited on"


@pytest.mark.parametrize("wait", [-1, MAX_STATUS_WAIT_SECONDS + 1])
async def test_status_wait_out_of_range_is_invalid(app, tmp_path, wait):
    async with Client(app) as c:
        res = await c.call_tool(
            "amicus_job_status",
            {"job_id": "0" * 32, "wait_seconds": wait, "workspace_root": str(tmp_path)},
            raise_on_error=False,
        )
    err = res.structured_content["error"]
    assert err["code"] == "invalid_arguments" and err["details"]["field"] == "wait_seconds"


# --- #280: a stored result that exists but cannot be read ------------------------------


def _deny_result_read(monkeypatch, jd):
    """result.json is present but cannot be opened. Returns a restore callable, used instead
    of monkeypatch.undo() so the app fixture's environment patches stay in place."""
    real_read_text = Path.read_text

    def denied(self, *args, **kwargs):
        if self == jd / "result.json":
            raise PermissionError("result read denied")
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", denied)
    return lambda: monkeypatch.setattr(Path, "read_text", real_read_text)


async def _unobserved(store, cwd, job_id, monkeypatch):
    """Let the worker finish while every read of its result is denied, so no read has
    stamped the record done: the first-observation case. Returns (job_dir, restore)."""
    jd = store._job_dir(cwd, job_id)
    restore = _deny_result_read(monkeypatch, jd)
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        try:
            st = store.status(cwd, job_id)
        except ResultUnreadable:
            return jd, restore
        assert st["status"] == "running"
        await asyncio.sleep(0.02)
    raise AssertionError("worker did not finish in time")


def _assert_unreadable(body, *, repair_tool, job_id, ws, detail=None, record=False):
    err = body["error"]
    assert body["ok"] is False and err["code"] == "internal_error"
    assert err["temporary"] is True and err["retry_after_ms"] == delivery.RESULT_READ_RETRY_MS
    assert err["repair"]["tool"] == repair_tool
    expected = {"job_id": job_id, **ws} | ({"detail": detail} if detail else {})
    assert err["repair"]["arguments"] == expected
    assert body["meta"]["job_id"] == job_id
    state = "could not be determined" if record else "not failed"
    assert state in err["message"] and "do not start a new job" in err["message"]
    assert ws["workspace_root"] not in err["message"]


async def test_job_tools_report_an_unreadable_result_as_temporary(
    app, store, tmp_path, monkeypatch
):
    """Every job tool meets the record #280 is about and reports the read error, never a
    state: not failed (whose repair pays again), not done (whose result it cannot hand
    over). A consume deletes nothing, and the result is delivered once the file reads back."""
    cwd = str(tmp_path)
    ws = {"workspace_root": cwd}
    async with Client(app) as c:
        schemas = await _schemas(c)
        job_id = await _start(c, tmp_path)
        jd, restore = await _unobserved(store, cwd, job_id, monkeypatch)
        repairs = {
            "amicus_job_status": "amicus_job_status",
            "amicus_job_result": "amicus_job_result",
            "amicus_job_consume_result": "amicus_job_consume_result",
            "amicus_job_cancel": "amicus_job_status",
        }
        for tool, repair_tool in repairs.items():
            res = await c.call_tool(tool, {"job_id": job_id, **ws}, raise_on_error=False)
            assert res.is_error, tool
            body = res.structured_content
            schemas[tool].validate(body)
            detail = "summary" if "result" in tool else None
            _assert_unreadable(body, repair_tool=repair_tool, job_id=job_id, ws=ws, detail=detail)
            assert "its stored result exists" in body["error"]["message"]
            assert "could not be determined" not in body["error"]["message"]
            assert ("no further cancel" in body["error"]["message"]) is (
                tool == "amicus_job_cancel"
            )
        listed = await c.call_tool(
            "amicus_job_list", {**ws, "limit": 5, "status": "done"}, raise_on_error=False
        )
        assert listed.is_error
        body = listed.structured_content
        schemas["amicus_job_list"].validate(body)
        err = body["error"]
        assert err["code"] == "internal_error" and err["temporary"] is True
        assert err["repair"]["next_step"] == "list_jobs"
        assert err["repair"]["tool"] == "amicus_job_list"
        assert err["repair"]["arguments"] == {**ws, "limit": 5, "status": "done"}
        assert "job_id" not in body["meta"]
        assert (jd / "result.json").exists(), "a consume deleted nothing"
        meta = json.loads((jd / "meta.json").read_text(encoding="utf-8"))
        assert meta["terminal_status"] is None and meta["completed_epoch"] is None
        restore()
        res = (await c.call_tool("amicus_job_result", {"job_id": job_id, **ws})).structured_content
        assert res["ok"] is True and res["summary"] == "Looks fine"
        assert [
            j["status"]
            for j in (await c.call_tool("amicus_job_list", ws)).structured_content["jobs"]
        ] == ["done"]


async def test_keyed_async_replay_of_an_unreadable_result_is_temporary(
    app, store, tmp_path, monkeypatch
):
    """A replayed key hands back the existing job; when its result cannot be read, the
    _async replay reports the read error against that job and spawns nothing."""
    cwd = str(tmp_path)
    ws = {"workspace_root": cwd}
    call = {"backend": "codex", "question": "why?", **ws, "idempotency_key": "k-280"}
    async with Client(app) as c:
        job_id = await _start(c, tmp_path, idempotency_key="k-280")
        _jd, restore = await _unobserved(store, cwd, job_id, monkeypatch)
        res = await c.call_tool("amicus_consult_async", call, raise_on_error=False)
        assert res.is_error
        _assert_unreadable(
            res.structured_content, repair_tool="amicus_job_result", job_id=job_id, ws=ws
        )
        assert len(store._job_dirs(store._ws_dir(cwd))) == 1, "nothing new was spawned"
        restore()
        again = (await c.call_tool("amicus_consult_async", call)).structured_content
        assert again["ok"] is True and again["job_id"] == job_id and again["status"] == "done"


async def test_keyed_sync_replay_of_an_unreadable_result_is_temporary(
    app, store, tmp_path, monkeypatch
):
    """The sync replay's snapshot read (keys are scoped per tool, so this needs a job the
    sync tool created). The first call stamps the record done; a record finalized by an
    older release carries no stamp, which is simulated by clearing it, and then its
    result stops reading back: the replay reports that, and the key spawns nothing."""
    cwd = str(tmp_path)
    ws = {"workspace_root": cwd}
    call = {"backend": "codex", "question": "why?", **ws, "idempotency_key": "k-280-sync"}
    async with Client(app) as c:
        first = (await c.call_tool("amicus_consult", call)).structured_content
        assert first["ok"] is True
        job_id = first["meta"]["job_id"]
        jd = store._job_dir(cwd, job_id)
        meta = json.loads((jd / "meta.json").read_text(encoding="utf-8"))
        assert meta["terminal_status"] == "done", "control: the sync delivery stamped it"
        meta["terminal_status"] = None
        (jd / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
        restore = _deny_result_read(monkeypatch, jd)
        res = await c.call_tool("amicus_consult", call, raise_on_error=False)
        assert res.is_error
        _assert_unreadable(
            res.structured_content, repair_tool="amicus_job_result", job_id=job_id, ws=ws
        )
        assert len(store._job_dirs(store._ws_dir(cwd))) == 1, "nothing new was spawned"
        restore()
        again = (await c.call_tool("amicus_consult", call)).structured_content
        assert again["ok"] is True and again["meta"]["idempotency_replayed"] is True
        assert (
            json.loads((jd / "meta.json").read_text(encoding="utf-8"))["terminal_status"] == "done"
        )


async def test_unreadable_consume_repair_keeps_the_requested_detail(
    app, store, tmp_path, monkeypatch
):
    """Review finding: followed at the default detail, the repair of a full-detail consume
    would deliver the summary and then delete the record, losing the text the caller
    asked for. The repair carries the detail, so following it verbatim delivers it."""
    cwd = str(tmp_path)
    ws = {"workspace_root": cwd}
    async with Client(app) as c:
        job_id = await _start(c, tmp_path)
        _jd, restore = await _unobserved(store, cwd, job_id, monkeypatch)
        res = await c.call_tool(
            "amicus_job_consume_result",
            {"job_id": job_id, "detail": "full", **ws},
            raise_on_error=False,
        )
        _assert_unreadable(
            res.structured_content,
            repair_tool="amicus_job_consume_result",
            job_id=job_id,
            ws=ws,
            detail="full",
        )
        restore()
        repair = res.structured_content["error"]["repair"]
        again = (await c.call_tool(repair["tool"], repair["arguments"])).structured_content
        assert again["ok"] is True and again["raw_response"]["text"]
        assert again["meta"]["consume"] == {"discard_outcome": "removed"}


async def _published_codes(c, tool):
    body = (await c.call_tool("amicus_capabilities", {"detail": "full"})).structured_content
    [row] = [r for r in body["tool_details"] if r["name"] == tool]
    return row["error_codes"]


async def test_each_job_tool_failure_is_on_that_tools_published_row(
    app, store, tmp_path, monkeypatch
):
    """#440 witnesses: a code a job tool returns is on the row amicus_capabilities
    publishes for it. The rows used to omit the boundary's invalid_arguments and the guard's
    internal_error, and the job reads omitted the paid codes they deliver."""
    ws = {"workspace_root": str(tmp_path)}
    async with Client(app) as c:
        seen = []
        status = await c.call_tool(
            "amicus_job_status",
            {"job_id": "a" * 32, "wait_seconds": 999, **ws},
            raise_on_error=False,
        )
        seen.append(("amicus_job_status", status.structured_content["error"]["code"]))
        listed = await c.call_tool(
            "amicus_job_list", {"cursor": "not-a-cursor", **ws}, raise_on_error=False
        )
        seen.append(("amicus_job_list", listed.structured_content["error"]["code"]))
        # A stored result that does not read back.
        unreadable = await _start(c, tmp_path)
        await _wait_done(store, tmp_path, unreadable)
        (store._job_dir(str(tmp_path), unreadable) / "result.json").write_text(
            json.dumps({"ok": True, "tool": "amicus_consult"})
        )
        fetched = await c.call_tool(
            "amicus_job_result", {"job_id": unreadable, **ws}, raise_on_error=False
        )
        seen.append(("amicus_job_result", fetched.structured_content["error"]["code"]))
        # A paid failure the worker stored, delivered by the job read.
        monkeypatch.setenv("FAKE_CODEX_EXIT", "3")
        failed = await _start(c, tmp_path)
        await _wait_done(store, tmp_path, failed)
        delivered = await c.call_tool(
            "amicus_job_result", {"job_id": failed, **ws}, raise_on_error=False
        )
        seen.append(("amicus_job_result", delivered.structured_content["error"]["code"]))
        rows = {tool: await _published_codes(c, tool) for tool, _ in seen}
    assert [code for _, code in seen] == [
        "invalid_arguments",
        "invalid_arguments",
        "internal_error",
        "nonzero_exit",
    ]
    for tool, code in seen:
        assert code in rows[tool], (tool, code)


async def test_no_deadline_is_reported_where_none_applies(app, store, tmp_path, monkeypatch):
    """#447: timeout_seconds is a run's deadline, so an envelope of a call that runs nothing
    omits it: a discovery tool's error, a boundary refusal, every job tool's own envelope,
    and an early refusal on a paid tool or a dry run. A dry run keeps the deadline the paid
    call would get, and a paid result keeps its own when a job read delivers it."""
    ws = {"workspace_root": str(tmp_path)}
    async with Client(app) as c:
        job_id = await _start(c, tmp_path)
        await _wait_done(store, tmp_path, job_id)
        bodies = {
            "boundary": await c.call_tool(
                "amicus_models", {"backend": "gemini"}, raise_on_error=False
            ),
            "status": await c.call_tool("amicus_job_status", {"job_id": job_id, **ws}),
            "list": await c.call_tool("amicus_job_list", ws),
            "cancel": await c.call_tool("amicus_job_cancel", {"job_id": job_id, **ws}),
            "not_found": await c.call_tool(
                "amicus_job_status", {"job_id": "a" * 32, **ws}, raise_on_error=False
            ),
            "paid_early": await c.call_tool(
                "amicus_consult", {"backend": "codex", "question": "  ", **ws}, raise_on_error=False
            ),
            "dry_early": await c.call_tool(
                "amicus_delegate_dry_run",
                {"backend": "codex", "task": "  ", **ws},
                raise_on_error=False,
            ),
        }
        fetched = await c.call_tool("amicus_job_result", {"job_id": job_id, **ws})
        dry = await c.call_tool(
            "amicus_review_changes_dry_run", {"backend": "codex", **ws}, raise_on_error=False
        )
    for name, res in bodies.items():
        body = res.structured_content
        meta = body.get("meta") or {}
        assert "timeout_seconds" not in meta, name
        assert "timeout_seconds" not in json.loads(res.content[0].text).get("meta", {}), name
    assert bodies["paid_early"].structured_content["error"]["code"] == "invalid_arguments"
    assert bodies["dry_early"].structured_content["error"]["code"] == "invalid_arguments"
    settings = server.state_of(app).settings
    # The _async run's own deadline is the job deadline, and the fetched result keeps it.
    assert fetched.structured_content["meta"]["timeout_seconds"] == settings.job_max_seconds
    # A dry run reports the deadline the paid call would get (its failure here is git's).
    dry_meta = dry.structured_content["meta"]
    assert dry_meta["timeout_seconds"] == settings.timeout_seconds


async def test_amicus_models_backend_unavailable_has_no_deadline(tmp_path, monkeypatch):
    monkeypatch.setenv("AMICUS_STATE_DIR", str(tmp_path / "state"))
    app = server.create_app(config.settings({}), BackendRegistry({}, {}))
    async with Client(app) as c:
        res = await c.call_tool("amicus_models", {"backend": "codex"}, raise_on_error=False)
    body = res.structured_content
    assert body["error"]["code"] == "backend_unavailable"
    assert "timeout_seconds" not in body["meta"]


async def test_a_job_status_reports_age_on_top_and_no_run_in_meta(app, store, tmp_path):
    """#447: meta.elapsed_ms is what the command runtime measured for this envelope's run,
    and a status read runs nothing; the job's age is the top-level elapsed_ms."""
    ws = {"workspace_root": str(tmp_path)}
    async with Client(app) as c:
        job_id = await _start(c, tmp_path)
        await _wait_done(store, tmp_path, job_id)
        # The finished run took real milliseconds, so the record's age is non-zero
        # without a sleep here.
        status = await c.call_tool("amicus_job_status", {"job_id": job_id, **ws})
    assert status.structured_content["elapsed_ms"] > 0
    assert status.structured_content["meta"]["elapsed_ms"] == 0


async def test_error_backend_null_and_the_details_projection_stay(app, tmp_path):
    """#447 declines, pinned: `error.backend` is a required-nullable wire field the server
    instructions tell agents to read, so it is null when no backend applies, not omitted;
    and an invalid_arguments envelope's `details` stays the projection of its first
    invalid_arguments entry."""
    async with Client(app) as c:
        res = await c.call_tool(
            "amicus_job_status",
            {"job_id": "a" * 32, "workspace_root": str(tmp_path), "wait_seconds": 999},
            raise_on_error=False,
        )
    err = res.structured_content["error"]
    assert "backend" in err and err["backend"] is None
    first = err["invalid_arguments"][0]
    assert err["details"] == {k: first[k] for k in err["details"]}
    assert err["details"]["field"] == first["field"] == "wait_seconds"


async def test_a_stored_kimi_result_is_still_fetchable(app, store, tmp_path):
    async with Client(app) as c:
        job_id = await _start(c, tmp_path)
        await _wait_done(store, tmp_path, job_id)
        jd = store._job_dir(str(tmp_path), job_id)
        payload = json.loads((jd / "result.json").read_text())
        payload["meta"]["backend"] = "kimi"
        (jd / "result.json").write_text(json.dumps(payload))
        record = json.loads((jd / "meta.json").read_text())
        record["extra"].update(backend="kimi", result_format=RESULT_FORMAT)
        (jd / "meta.json").write_text(json.dumps(record))
        result = (
            await c.call_tool(
                "amicus_job_result", {"job_id": job_id, "workspace_root": str(tmp_path)}
            )
        ).structured_content
    assert result["ok"] is True
    assert result["meta"]["backend"] == "kimi"
    assert result["summary"] == "Looks fine"


@pytest.mark.parametrize(
    ("tool", "arguments", "expected_tool", "expected_arguments"),
    [
        ("amicus_models", {"backend": "kimi"}, None, None),
        ("amicus_backends", {"backend": "kimi"}, "amicus_backends", {}),
        ("amicus_consult_async", {"backend": "kimi", "question": "q"}, None, None),
        ("amicus_models", {"backend": "pi"}, "amicus_models", {"backend": "pi"}),
    ],
)
async def test_a_stored_error_repair_naming_a_removed_backend_is_made_callable(
    app, store, tmp_path, tool, arguments, expected_tool, expected_arguments
):
    """#423: a format-10 error stored by a kimi run can carry a repair naming kimi, which
    this server's enums now reject; delivery reconciles it and leaves the record alone."""
    async with Client(app) as c:
        job_id = await _start(c, tmp_path)
        await _wait_done(store, tmp_path, job_id)
        jd = store._job_dir(str(tmp_path), job_id)
        meta = json.loads((jd / "result.json").read_text())["meta"]
        meta["backend"] = "kimi"
        stored = {
            "ok": False,
            "error": {
                "code": "invalid_model",
                "message": "unknown model",
                "backend": "kimi",
                "temporary": False,
                "retry_after_ms": None,
                "repair": {"next_step": "use_allowed_value", "tool": tool, "arguments": arguments},
            },
            "meta": meta,
        }
        (jd / "result.json").write_text(json.dumps(stored))
        record = json.loads((jd / "meta.json").read_text())
        record["extra"].update(backend="kimi", result_format=RESULT_FORMAT)
        (jd / "meta.json").write_text(json.dumps(record))
        res = await c.call_tool(
            "amicus_job_result",
            {"job_id": job_id, "workspace_root": str(tmp_path)},
            raise_on_error=False,
        )
    repair = res.structured_content["error"]["repair"]
    assert repair.get("tool") == expected_tool
    assert repair.get("arguments") == expected_arguments
    assert repair["next_step"] == "use_allowed_value"
    assert json.loads((jd / "result.json").read_text())["error"]["repair"]["tool"] == tool


async def test_cancel_whose_meta_read_fails_before_signalling_says_so(
    app, store, tmp_path, monkeypatch
):
    """#530: a cancel whose first read of meta.json fails has signalled nothing, so the
    envelope never claims the worker is stopped and its free repair is the cancel again."""
    monkeypatch.setenv("FAKE_CODEX_SLEEP", "30")
    cwd = str(tmp_path)
    ws = {"workspace_root": cwd}
    signals: list = []
    monkeypatch.setattr(job_store_mod, "_terminate_pid_tree", lambda *a, **k: signals.append(a))
    async with Client(app) as c:
        schemas = await _schemas(c)
        job_id = await _start(c, tmp_path)
        jd = store._job_dir(cwd, job_id)
        real_read_text = Path.read_text

        def denied(self, *args, **kwargs):
            if self == jd / "meta.json":
                raise PermissionError("meta read denied")
            return real_read_text(self, *args, **kwargs)

        monkeypatch.setattr(Path, "read_text", denied)
        res = await c.call_tool("amicus_job_cancel", {"job_id": job_id, **ws}, raise_on_error=False)
        monkeypatch.setattr(Path, "read_text", real_read_text)
        assert res.is_error
        body = res.structured_content
        schemas["amicus_job_cancel"].validate(body)
        _assert_unreadable(body, repair_tool="amicus_job_cancel", job_id=job_id, ws=ws, record=True)
        msg = body["error"]["message"]
        assert "no further cancel" not in msg and "not signalled" in msg
        assert "job record" in msg and "stored result" not in msg
        assert signals == []
        assert store.status(cwd, job_id)["status"] == "running"
        monkeypatch.undo()
        store.cancel(cwd, job_id)


async def test_a_listing_with_an_unreadable_job_record_is_temporary(
    app, store, tmp_path, monkeypatch
):
    """#530: the listing is refused, not served without the row, as for an unreadable
    result; the message never asserts the job is not failed, and it recovers on re-read."""
    cwd = str(tmp_path)
    ws = {"workspace_root": cwd}
    async with Client(app) as c:
        job_id = await _start(c, tmp_path)
        jd = store._job_dir(cwd, job_id)
        _wait = time.monotonic() + 15
        while store.status(cwd, job_id)["status"] == "running" and time.monotonic() < _wait:
            await asyncio.sleep(0.02)
        real_read_text = Path.read_text

        def denied(self, *args, **kwargs):
            if self == jd / "meta.json":
                raise PermissionError("meta read denied")
            return real_read_text(self, *args, **kwargs)

        monkeypatch.setattr(Path, "read_text", denied)
        listed = await c.call_tool("amicus_job_list", ws, raise_on_error=False)
        status = await c.call_tool(
            "amicus_job_status", {"job_id": job_id, **ws}, raise_on_error=False
        )
        monkeypatch.setattr(Path, "read_text", real_read_text)
        assert listed.is_error
        err = listed.structured_content["error"]
        assert err["code"] == "internal_error" and err["temporary"] is True
        assert err["repair"]["tool"] == "amicus_job_list"
        for msg in (err["message"], status.structured_content["error"]["message"]):
            assert "job record exists" in msg and "not failed" not in msg
            assert "could not be determined" in msg and "do not start a new job" in msg
        assert (jd / "meta.json").exists()
        jobs = (await c.call_tool("amicus_job_list", ws)).structured_content["jobs"]
        assert [j["job_id"] for j in jobs] == [job_id]


async def test_job_tools_report_a_corrupt_job_record_as_permanent(app, store, tmp_path):
    """#695: every job tool that reads one job reports a record that was read and is not
    one as that, with nothing to retry: never not-found (the record is there), never
    failed or the result-corruption error (whose repairs pay again), never the temporary
    read error (whose repair repeats a read that cannot change). The listing still serves
    every other job, and nothing is deleted, a consume included."""
    cwd = str(tmp_path)
    ws = {"workspace_root": cwd}
    async with Client(app) as c:
        schemas = await _schemas(c)
        healthy = await _start(c, tmp_path)
        job_id = await _start(c, tmp_path)
        await _wait_done(store, tmp_path, healthy)
        await _wait_done(store, tmp_path, job_id)
        jd = store._job_dir(cwd, job_id)
        (jd / "meta.json").write_bytes(b"[]")
        calls = {
            "amicus_job_status": {"job_id": job_id, **ws},
            "amicus_job_result": {"job_id": job_id, **ws},
            "amicus_job_consume_result": {"job_id": job_id, **ws},
            "amicus_job_cancel": {"job_id": job_id, **ws},
            "amicus_job_export_diff": {"job_id": job_id, "path": str(tmp_path / "out.diff"), **ws},
        }
        for tool, arguments in calls.items():
            res = await c.call_tool(tool, arguments, raise_on_error=False)
            assert res.is_error, tool
            body = res.structured_content
            schemas[tool].validate(body)
            err = body["error"]
            assert err["code"] == "internal_error", tool
            assert err["temporary"] is False and err.get("retry_after_ms") is None, tool
            assert err["repair"].get("tool") is None, tool
            assert "its job record exists but is corrupt" in err["message"], tool
            assert "do not start a new job" not in err["message"], tool  # not the transient text
            assert "not a transient read failure" in err["repair"]["alternative"], tool
            assert cwd not in err["message"] and "[]" not in err["message"], tool
            assert body["meta"]["job_id"] == job_id, tool
        cancel = (
            await c.call_tool("amicus_job_cancel", calls["amicus_job_cancel"], raise_on_error=False)
        ).structured_content["error"]["message"]
        # No claim about a signal: the read before a cancel can have stopped an overrun.
        assert "cannot cancel" in cancel and "signalled" not in cancel
        listed = (await c.call_tool("amicus_job_list", ws)).structured_content
        assert [j["job_id"] for j in listed["jobs"]] == [healthy]
        assert (jd / "meta.json").read_bytes() == b"[]"
        assert (jd / "result.json").exists() and not (tmp_path / "out.diff").exists()


@pytest.mark.parametrize("tool", ["amicus_consult_async", "amicus_consult"])
async def test_a_replayed_key_whose_job_record_is_corrupt_spawns_nothing(
    app, store, tmp_path, tool
):
    """#695: a key whose backing record is corrupt keeps naming that job. The replay
    reports the corruption against it, non-temporary, and never reclaims the key for a
    new paid run; repaired, the same key replays the result it always named."""
    cwd = str(tmp_path)
    call = {"backend": "codex", "question": "why?", "workspace_root": cwd, "idempotency_key": "k"}
    async with Client(app) as c:
        first = (await c.call_tool(tool, call)).structured_content
        job_id = first["job_id"] if tool.endswith("_async") else first["meta"]["job_id"]
        await _wait_done(store, tmp_path, job_id)
        jd = store._job_dir(cwd, job_id)
        good = (jd / "meta.json").read_bytes()
        (jd / "meta.json").write_bytes(b"[]")
        for _ in range(2):
            res = await c.call_tool(tool, call, raise_on_error=False)
            assert res.is_error
            err = res.structured_content["error"]
            assert err["code"] == "internal_error" and err["temporary"] is False
            assert "its job record exists but is corrupt" in err["message"]
            assert res.structured_content["meta"]["job_id"] == job_id
        assert len(store._job_dirs(store._ws_dir(cwd))) == 1, "nothing new was spawned"
        (jd / "meta.json").write_bytes(good)
        again = (await c.call_tool(tool, call)).structured_content
        assert again["ok"] is True
        assert (again.get("job_id") or again["meta"]["job_id"]) == job_id


async def test_a_cap_refusal_counts_the_corrupt_records_holding_it(
    tmp_path, fake_codex, monkeypatch
):
    """#695: a corrupt record holds a slot that the listing in the refusal's repair does
    not show, so the refusal says how many there are and its repair says what frees one:
    the table's fetch-or-cancel advice is incomplete when some slots are corrupt and
    impossible when all are. With none, the refusal is what it was."""
    app = _make_app(tmp_path, fake_codex, monkeypatch, AMICUS_JOB_MAX_COUNT="2")
    store = lifecycle.job_store(server.state_of(app).settings)
    cwd = str(tmp_path)
    start = {"backend": "codex", "question": "why?", "workspace_root": cwd}

    async def refused(c, tool="amicus_consult_async"):
        res = await c.call_tool(tool, start, raise_on_error=False)
        err = res.structured_content["error"]
        assert err["code"] == "job_cap_reached", tool
        assert err["repair"]["tool"] == "amicus_job_list", tool
        return err

    async with Client(app) as c:
        first = await _start(c, tmp_path)
        second = await _start(c, tmp_path)
        await _wait_done(store, tmp_path, first)
        await _wait_done(store, tmp_path, second)
        plain = await refused(c)
        table = errors.repair_table()["job_cap_reached"].alternative
        assert "corrupt" not in plain["message"] and plain["repair"]["alternative"] == table

        (store._job_dir(cwd, first) / "meta.json").write_bytes(b"{}")
        for tool in ("amicus_consult_async", "amicus_consult"):
            mixed = await refused(c, tool)
            assert (
                "1 of these is a corrupt job record that amicus_job_list does not show"
                in (mixed["message"])
            ), tool
            alternative = mixed["repair"]["alternative"]
            assert "Fetch a finished result" in alternative, tool
            assert "frees only the slots amicus_job_list shows" in alternative, tool

        (store._job_dir(cwd, second) / "meta.json").write_bytes(b"[]")
        every = await refused(c)
        assert "2 of these are corrupt job records" in every["message"]
        alternative = every["repair"]["alternative"]
        assert "Every record holding this workspace's cap is corrupt" in alternative
        assert "Fetch a finished result" not in alternative
        assert "AMICUS_STATE_DIR" in alternative and "AMICUS_JOB_MAX_COUNT" in alternative
        listed = (await c.call_tool("amicus_job_list", {"workspace_root": cwd})).structured_content
        assert listed["jobs"] == []
        assert (store._job_dir(cwd, first) / "meta.json").read_bytes() == b"{}"
        assert (store._job_dir(cwd, second) / "meta.json").read_bytes() == b"[]"


# --- amicus_job_export_diff (#556, ADR 0054) ---------------------------------------------


def _delivered(store, cwd, job_id):
    jd = store._job_dir(str(cwd), job_id)
    return json.loads((jd / "meta.json").read_text()).get("delivered_epoch")


async def _delegate_job(c, store, repo, monkeypatch, *, write=True):
    if write:
        monkeypatch.setenv("FAKE_CODEX_WRITE", "b.py")
        monkeypatch.setenv("FAKE_CODEX_WRITE_CONTENT", "export me\n")
    else:
        monkeypatch.delenv("FAKE_CODEX_WRITE", raising=False)
    body = (
        await c.call_tool(
            "amicus_delegate_async",
            {"backend": "codex", "task": "add b", "workspace_root": str(repo)},
        )
    ).structured_content
    assert body["ok"] is True
    await _wait_done(store, repo, body["job_id"])
    monkeypatch.delenv("FAKE_CODEX_WRITE", raising=False)
    return body["job_id"]


def _as_partial_error(store, repo, job_id, code="timeout"):
    """Turn a stored delegate success into a stopped run's error carrying `partial.diff`,
    as tests/test_run.py builds one, keeping the record's kind and format stamp."""
    jd = store._job_dir(str(repo), job_id)
    success = json.loads((jd / "result.json").read_text())
    stored = {
        "ok": False,
        "error": {
            "code": code,
            "message": "stopped",
            "backend": "codex",
            "temporary": False,
            "retry_after_ms": None,
            "repair": {"next_step": "start_new_job"},
        },
        "meta": success["meta"],
        "partial": {
            "incomplete": True,
            "baseline": success["baseline"],
            "diff": success["diff"],
            "diffstat": success["diffstat"],
        },
    }
    (jd / "result.json").write_text(json.dumps(stored))
    return success["diff"]


def _export_args(job_id, repo, path):
    return {"job_id": job_id, "workspace_root": str(repo), "path": str(path)}


async def _published(c, uri):
    contents = await c.read_resource(uri)
    return Draft202012Validator(json.loads(contents[0].text))


@pytest.fixture
def scratch(tmp_path):
    d = tmp_path / "scratch"
    d.mkdir()
    return d


async def test_export_writes_the_diff_and_marks_the_job_delivered(
    app, store, repo, scratch, monkeypatch, caplog
):
    caplog.set_level("DEBUG")
    target = scratch / "out.patch"
    async with Client(app) as c:
        schemas = await _schemas(c)
        job_id = await _delegate_job(c, store, repo, monkeypatch)
        jd = store._job_dir(str(repo), job_id)
        stored_bytes = (jd / "result.json").read_bytes()
        stored = json.loads(stored_bytes)
        assert stored["diff"] and _delivered(store, repo, job_id) is None
        res = await c.call_tool("amicus_job_export_diff", _export_args(job_id, repo, target))
        body = res.structured_content
        meta_schema = await _published(c, "amicus://result-meta")
    data = stored["diff"].encode("utf-8")
    import hashlib

    assert target.read_bytes() == data
    assert body["ok"] is True and body["tool"] == "amicus_delegate"
    assert body["diff"] is None and body["diffstat"] == stored["diffstat"]
    assert body["meta"]["diff_export"] == {
        "path": str(target),
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "source": "diff",
    }
    assert body["meta"]["truncated"] == stored["meta"]["truncated"]
    assert body["meta"].get("redacted_paths", []) == stored["meta"]["redacted_paths"]
    schemas["amicus_job_export_diff"].validate(body)
    meta_schema.validate(body["meta"])
    assert _delivered(store, repo, job_id) is not None
    assert (jd / "result.json").read_bytes() == stored_bytes
    patch_lines = [ln for ln in stored["diff"].splitlines() if ln.startswith(("+", "-"))]
    text = res.content[0].text
    for line in patch_lines:
        assert line not in json.dumps(body) and line not in text
    for record in caplog.records:
        message = record.getMessage()
        assert str(target) not in message and "export me" not in message


async def test_a_second_export_and_a_consume_still_see_the_whole_diff(
    app, store, repo, scratch, monkeypatch
):
    async with Client(app) as c:
        job_id = await _delegate_job(c, store, repo, monkeypatch)
        await c.call_tool("amicus_job_export_diff", _export_args(job_id, repo, scratch / "a"))
        await c.call_tool("amicus_job_export_diff", _export_args(job_id, repo, scratch / "b"))
        consumed = (
            await c.call_tool(
                "amicus_job_consume_result", {"job_id": job_id, "workspace_root": str(repo)}
            )
        ).structured_content
    assert (scratch / "a").read_bytes() == (scratch / "b").read_bytes()
    assert consumed["diff"].encode("utf-8") == (scratch / "a").read_bytes()
    assert consumed["meta"]["consume"]["discard_outcome"] == "removed"
    assert "diff_export" not in consumed["meta"]
    assert store.status(str(repo), job_id) is None


@pytest.mark.parametrize("code", ["timeout", "budget_exceeded"])
async def test_export_of_a_stopped_runs_partial_diff(app, store, repo, scratch, monkeypatch, code):
    target = scratch / "partial.patch"
    async with Client(app) as c:
        job_id = await _delegate_job(c, store, repo, monkeypatch)
        diff = _as_partial_error(store, repo, job_id, code)
        res = await c.call_tool(
            "amicus_job_export_diff", _export_args(job_id, repo, target), raise_on_error=False
        )
        error_schema = await _published(c, "amicus://error-envelope")
    body = res.structured_content
    assert res.is_error is True and body["ok"] is False and body["error"]["code"] == code
    assert body["partial"]["incomplete"] is True and body["partial"]["diff"] is None
    assert (
        body["partial"]["baseline"]
        == json.loads((store._job_dir(str(repo), job_id) / "result.json").read_text())["partial"][
            "baseline"
        ]
    )  # the export nulls the diff and keeps the baseline (#616)
    assert body["meta"]["diff_export"]["source"] == "partial"
    assert target.read_bytes() == diff.encode("utf-8")
    error_schema.validate(body)
    assert _delivered(store, repo, job_id) is not None


async def test_export_of_a_delegate_with_no_diff_writes_nothing(
    app, store, repo, scratch, monkeypatch
):
    target = scratch / "none.patch"
    async with Client(app) as c:
        job_id = await _delegate_job(c, store, repo, monkeypatch, write=False)
        body = (
            await c.call_tool("amicus_job_export_diff", _export_args(job_id, repo, target))
        ).structured_content
        plain = (
            await c.call_tool("amicus_job_result", {"job_id": job_id, "workspace_root": str(repo)})
        ).structured_content
    assert body["ok"] is True and body["diff"] is None
    assert "diff_export" not in body["meta"]
    assert not target.exists()
    assert _delivered(store, repo, job_id) is not None
    body["meta"].pop("request_id")
    plain["meta"].pop("request_id")
    assert body == plain


async def test_export_of_a_job_that_is_not_a_delegate_is_refused(
    app, store, repo, scratch, monkeypatch
):
    target = scratch / "consult.patch"
    async with Client(app) as c:
        job_id = await _start(c, repo)
        await _wait_done(store, repo, job_id)
        res = await c.call_tool(
            "amicus_job_export_diff", _export_args(job_id, repo, target), raise_on_error=False
        )
    err = res.structured_content["error"]
    assert err["code"] == "invalid_arguments" and err["details"]["field"] == "job_id"
    assert not target.exists()
    assert _delivered(store, repo, job_id) is None


async def _refused_export(c, store, repo, monkeypatch, path):
    job_id = await _delegate_job(c, store, repo, monkeypatch)
    res = await c.call_tool(
        "amicus_job_export_diff", _export_args(job_id, repo, path), raise_on_error=False
    )
    # Read before any other call: a refusal must not have marked the job delivered.
    delivered = _delivered(store, repo, job_id)
    after = (
        await c.call_tool("amicus_job_result", {"job_id": job_id, "workspace_root": str(repo)})
    ).structured_content
    return res, delivered, after


async def test_an_existing_path_is_refused_and_the_job_stays_undelivered(
    app, store, repo, scratch, monkeypatch
):
    target = scratch / "taken.patch"
    target.write_bytes(b"keep")
    async with Client(app) as c:
        res, delivered, after = await _refused_export(c, store, repo, monkeypatch, target)
    err = res.structured_content["error"]
    assert err["code"] == "invalid_arguments" and err["details"]["field"] == "path"
    assert err["details"]["reason"] == "exists"
    assert err["repair"]["tool"] == "amicus_job_export_diff"
    assert str(target) not in json.dumps(err["repair"])
    assert str(target) not in res.content[0].text
    assert target.read_bytes() == b"keep"
    assert delivered is None
    assert after["ok"] is True and "export me" in after["diff"]


async def test_a_symlinked_final_component_is_refused(app, store, repo, scratch, monkeypatch):
    victim = scratch / "victim"
    victim.write_bytes(b"keep")
    link = scratch / "link.patch"
    link.symlink_to(victim)
    async with Client(app) as c:
        res, delivered, _after = await _refused_export(c, store, repo, monkeypatch, link)
    assert res.structured_content["error"]["details"]["reason"] == "exists"
    assert victim.read_bytes() == b"keep" and delivered is None


async def test_a_parent_symlinked_into_the_job_store_is_refused(
    app, store, settings, repo, scratch, monkeypatch
):
    Path(settings.state_dir).mkdir(parents=True, exist_ok=True)
    link = scratch / "into-store"
    link.symlink_to(settings.state_dir, target_is_directory=True)
    async with Client(app) as c:
        res, delivered, after = await _refused_export(
            c, store, repo, monkeypatch, link / "out.patch"
        )
    assert res.structured_content["error"]["details"]["reason"] == "inside_job_store"
    assert not (Path(settings.state_dir) / "out.patch").exists()
    assert delivered is None and "export me" in after["diff"]


def _without_request_ids(body):
    body = json.loads(json.dumps(body))
    body.get("meta", {}).pop("request_id", None)
    if isinstance(body.get("error"), dict):
        body["error"].pop("request_id", None)
    return body


async def test_lookup_failures_match_amicus_job_result_and_write_nothing(
    app, store, repo, scratch, monkeypatch
):
    target = scratch / "never.patch"
    async with Client(app) as c:
        cases = []
        # A missing job and a missing workspace.
        cases.append({"job_id": "a" * 32, "workspace_root": str(repo)})
        cases.append({"job_id": "a" * 32})
        # A foreign record.
        foreign = await _delegate_job(c, store, repo, monkeypatch)
        meta_path = store._job_dir(str(repo), foreign) / "meta.json"
        meta_path.write_text(
            meta_path.read_text().replace('"backend": "codex"', '"backend": "Not Ours"')
        )
        cases.append({"job_id": foreign, "workspace_root": str(repo)})
        # An incompatible record.
        old = await _delegate_job(c, store, repo, monkeypatch)
        old_meta = store._job_dir(str(repo), old) / "meta.json"
        record = json.loads(old_meta.read_text())
        record["extra"]["result_format"] = 1
        old_meta.write_text(json.dumps(record))
        cases.append({"job_id": old, "workspace_root": str(repo)})
        # A running job.
        monkeypatch.setenv("FAKE_CODEX_SLEEP", "30")
        running = (
            await c.call_tool(
                "amicus_delegate_async",
                {"backend": "codex", "task": "t", "workspace_root": str(repo)},
            )
        ).structured_content["job_id"]
        cases.append({"job_id": running, "workspace_root": str(repo)})
        try:
            with monkeypatch.context() as aged:
                # The hint follows a running job's age, which each call reads afresh (#830).
                # Pin the age above the 1000 ms floor, so equality checks a derived hint.
                aged.setattr(JobStore, "_elapsed_ms", staticmethod(lambda _meta: 5000))
                for args in cases:
                    exported = await c.call_tool(
                        "amicus_job_export_diff",
                        {**args, "path": str(target)},
                        raise_on_error=False,
                    )
                    fetched = await c.call_tool("amicus_job_result", args, raise_on_error=False)
                    assert exported.structured_content["ok"] is False, args
                    got = _without_request_ids(exported.structured_content)
                    want = _without_request_ids(fetched.structured_content)
                    if args["job_id"] == running:
                        assert got["error"]["retry_after_ms"] == 5000
                        # Only the prose differs: it finishes with the export, not an inline
                        # fetch.
                        alternative = got["error"]["repair"].pop("alternative")
                        want["error"]["repair"].pop("alternative")
                        assert "amicus_job_export_diff" in alternative
                    assert got == want, args
        finally:
            await c.call_tool("amicus_job_cancel", {"job_id": running, "workspace_root": str(repo)})
    assert not target.exists()
    assert _delivered(store, repo, old) is None


def _recipe_blocks():
    ref = (
        Path(__file__).parent.parent
        / "skills"
        / "collaborating-with-amicus"
        / "references"
        / "reviewing-a-returned-diff.md"
    ).read_text(encoding="utf-8")
    blocks = [b.split("```", 1)[0] for b in ref.split("```sh")[1:]]
    return [textwrap.dedent(b) for b in blocks]


async def test_the_review_recipe_runs_end_to_end_on_a_large_exported_diff(
    app, store, repo, scratch, monkeypatch, tmp_path
):
    """#556: the skill's recipe, run as written: export a near-cap delegate diff over a dirty
    tracked baseline, check its digest, and apply it in a scratch worktree with the hardened
    commands. The patch is generated from this test's own literals."""
    import hashlib

    (repo / "a.py").write_text("x = 2\n")  # the dirty tracked baseline amicus replays
    content = "".join(f"line {i:06d} of a generated file for the export\n" for i in range(4000))
    monkeypatch.setenv("FAKE_CODEX_WRITE", "big.txt")
    # Through a file: Linux refuses any one environment string over 128 KiB (E2BIG).
    content_file = tmp_path / "big-content.txt"
    content_file.write_text(content, encoding="utf-8")
    monkeypatch.setenv("FAKE_CODEX_WRITE_CONTENT_FILE", str(content_file))
    # A backslash in the name: `echo` would turn `\n` into a newline under some shells.
    target = scratch / "dele\\ngate.patch"
    async with Client(app) as c:
        started = (
            await c.call_tool(
                "amicus_delegate_async",
                {"backend": "codex", "task": "add big", "workspace_root": str(repo)},
            )
        ).structured_content
        await _wait_done(store, repo, started["job_id"])
        body = (
            await c.call_tool(
                "amicus_job_export_diff", _export_args(started["job_id"], repo, target)
            )
        ).structured_content
    export = body["meta"]["diff_export"]
    assert body["meta"]["truncated"] is False and export["source"] == "diff"
    assert 180_000 < export["bytes"] <= 200_000, export
    assert hashlib.sha256(target.read_bytes()).hexdigest() == export["sha256"]
    baseline = body["baseline"]  # kept by the export, which nulls only the diff (#616)
    assert baseline["seed"] == "seeded"
    [first] = _recipe_blocks()
    env = {
        **os.environ,
        "SCRATCH": str(scratch / "wt"),
        "RETURNED_DIFF": str(target),
        "EXPECTED_SHA256": "0" * 64,
        "SOURCE_COMMIT": baseline["source_commit"],
        "SEED": baseline["seed"],
        "BASELINE_TREE": baseline["tree"],
    }
    # Negative control: a wrong digest stops the block before anything is built.
    # Every run uses `-c`, not `-ec`: the block's own `&&` chain must stop it (#616 review).
    bad = subprocess.run(["bash", "-c", first], check=False, cwd=repo, env=env, capture_output=True)
    # It stops as a mismatch, not as the missing-tool branch, which says so on stderr.
    assert bad.returncode != 0 and b"no sha256 tool" not in bad.stderr
    assert not (scratch / "wt").exists()
    env["EXPECTED_SHA256"] = export["sha256"]
    # Negative control: a tracked edit since the delegate started, to a file the diff does
    # not touch, still lets the diff apply, and the tree check stops the block before it is.
    (repo / "a.py").write_text("x = 9\n")
    moved = subprocess.run(
        ["bash", "-c", first], check=False, cwd=repo, env=env, capture_output=True
    )
    assert moved.returncode != 0
    assert (scratch / "wt").exists() and not (scratch / "wt" / "big.txt").exists()
    (repo / "a.py").write_text("x = 2\n")
    _git(repo, "worktree", "remove", "--force", str(scratch / "wt"))
    # Negative control: a filter attribute stops the block before anything is built. A
    # driver configured globally (git-lfs's, say) on a repository that uses none does not.
    _git(repo, "config", "filter.demo.smudge", "cat")
    (repo / ".git" / "info" / "attributes").write_text("a.py filter=demo\n")
    filtered = subprocess.run(
        ["bash", "-c", first], check=False, cwd=repo, env=env, capture_output=True
    )
    assert filtered.returncode != 0 and not (scratch / "wt" / "a.py").exists()  # no checkout
    _git(repo, "worktree", "remove", "--force", str(scratch / "wt"))
    (repo / ".git" / "info" / "attributes").unlink()
    # A replace ref made after the delegate started swaps a.py's source blob for other content
    # on a plain checkout; every command in the block turns replace refs off, so the run below
    # still rebuilds the recorded baseline and its `a.py` assertion still holds.
    source_blob = subprocess.run(
        ["git", "rev-parse", f"{baseline['source_commit']}:a.py"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    swapped = subprocess.run(
        ["git", "hash-object", "-w", "--stdin"],
        cwd=repo,
        input="x = 666\n",
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    _git(repo, "replace", source_blob, swapped)
    for shell in ("bash", "sh"):
        if Path(env["SCRATCH"]).exists():
            _git(repo, "worktree", "remove", "--force", env["SCRATCH"])
        subprocess.run([shell, "-c", first], cwd=repo, env=env, check=True, capture_output=True)
    assert (scratch / "wt" / "big.txt").read_text() == content
    assert (scratch / "wt" / "a.py").read_text() == "x = 2\n"
    assert not (repo / "big.txt").exists()


async def test_an_unreadable_result_reached_through_the_export_repeats_the_export(
    app, store, repo, scratch, monkeypatch
):
    """Fix round 1: following amicus_job_result's repair would return the diff inline, so
    the export's repair is the export itself, a complete call; the fetch tools keep theirs."""
    ws = {"workspace_root": str(repo)}
    target = scratch / "u.patch"
    async with Client(app) as c:
        job_id = await _delegate_job(c, store, repo, monkeypatch)
        restore = _deny_result_read(monkeypatch, store._job_dir(str(repo), job_id))
        exported = await c.call_tool(
            "amicus_job_export_diff", _export_args(job_id, repo, target), raise_on_error=False
        )
        fetched = await c.call_tool(
            "amicus_job_result", {"job_id": job_id, **ws}, raise_on_error=False
        )
        consumed = await c.call_tool(
            "amicus_job_consume_result", {"job_id": job_id, **ws}, raise_on_error=False
        )
        restore()
    repair = exported.structured_content["error"]["repair"]
    assert repair["tool"] == "amicus_job_export_diff"
    assert repair["arguments"] == {"job_id": job_id, **ws, "path": str(target)}
    _assert_unreadable(
        fetched.structured_content,
        repair_tool="amicus_job_result",
        job_id=job_id,
        ws=ws,
        detail="summary",
    )
    _assert_unreadable(
        consumed.structured_content,
        repair_tool="amicus_job_consume_result",
        job_id=job_id,
        ws=ws,
        detail="summary",
    )
    assert not target.exists()
    assert _delivered(store, repo, job_id) is None


async def test_a_path_with_a_lone_surrogate_is_invalid_arguments(
    app, store, repo, scratch, monkeypatch
):
    async with Client(app) as c:
        job_id = await _delegate_job(c, store, repo, monkeypatch)
        res = await c.call_tool(
            "amicus_job_export_diff",
            {"job_id": job_id, "workspace_root": str(repo), "path": str(scratch) + "/\ud800"},
            raise_on_error=False,
        )
    assert _delivered(store, repo, job_id) is None
    err = res.structured_content["error"]
    assert err["code"] == "invalid_arguments" and err["details"]["field"] == "path"


def _inject_export_failure(monkeypatch, left):
    import errno
    import os

    from amicus.jobs import export

    real_open = os.open

    def create_fails(path, flags, *args, **kwargs):
        if path == "failed.patch" and flags & os.O_CREAT:
            raise OSError(errno.EIO, "I/O error")
        return real_open(path, flags, *args, **kwargs)

    def full(fd, data):
        raise OSError(errno.ENOSPC, "No space left on device")

    def no_truncate(fd, length):
        raise OSError(errno.EIO, "I/O error")

    if left == "nothing":
        monkeypatch.setattr(export.os, "open", create_fails)
    else:
        monkeypatch.setattr(export.os, "write", full)
    if left == "partial_file":
        monkeypatch.setattr(export.os, "ftruncate", no_truncate)


_EXPECTED_EXPORT_REPAIR = {
    "nothing": "created no file",
    "empty_file": "only if it is an empty file",
    "partial_file": "only if it is this call's partial file",
}


@pytest.mark.parametrize("left", ["nothing", "empty_file", "partial_file"])
async def test_a_failed_export_says_what_it_left_and_stays_undelivered(
    app, store, repo, scratch, monkeypatch, left
):
    from amicus.tools.jobs import _EXPORT_FAILED_REPAIR

    target = scratch / "failed.patch"
    async with Client(app) as c:
        job_id = await _delegate_job(c, store, repo, monkeypatch)
        _inject_export_failure(monkeypatch, left)
        res = await c.call_tool(
            "amicus_job_export_diff", _export_args(job_id, repo, target), raise_on_error=False
        )
        monkeypatch.undo()
        delivered = _delivered(store, repo, job_id)
        after = (
            await c.call_tool("amicus_job_result", {"job_id": job_id, "workspace_root": str(repo)})
        ).structured_content
        published = await _published_codes(c, "amicus_job_export_diff")
    err = res.structured_content["error"]
    assert err["code"] == "export_failed" and err["temporary"] is True
    assert {"export_failed", "invalid_arguments", "timeout"} <= set(published)
    assert err["repair"]["tool"] == "amicus_job_export_diff"
    assert err["repair"]["alternative"] == _EXPORT_FAILED_REPAIR[left]
    assert _EXPECTED_EXPORT_REPAIR[left] in err["repair"]["alternative"]
    assert len(set(_EXPORT_FAILED_REPAIR.values())) == 3
    if left == "empty_file":
        text = err["repair"]["alternative"]
        assert "moved or removed" in text and "not this export" in text
        assert "a retry to the same path is refused as exists" not in text
        assert "once nothing is there" in text
    assert str(target) not in res.content[0].text
    assert "export me" not in res.content[0].text
    if left == "nothing":
        assert not target.exists()
    elif left == "empty_file":
        assert target.read_bytes() == b""
    assert delivered is None and "export me" in after["diff"]


async def test_the_export_description_does_not_call_a_partial_diff_whole(app):
    async with Client(app) as c:
        tools = {t.name: t for t in await c.list_tools()}
    description = tools["amicus_job_export_diff"].description or ""
    assert "say if it is whole" not in description
    assert "partial" in description and "incomplete" in description
    assert "meta.truncated" in description and "meta.redacted_paths" in description


def test_the_review_recipe_reads_filter_attributes_from_the_source_commit(repo, scratch):
    """#616 review: an attribute `source_commit` carries but the checkout has since removed
    must still stop the recipe, before any file is written. Built from this test's literals."""
    import hashlib

    _git(repo, "config", "filter.demo.smudge", "cat")
    (repo / ".gitattributes").write_text("a.py filter=demo\n")
    _git(repo, "add", ".gitattributes")
    _git(repo, "commit", "-qm", "add a filter attribute")
    rev = lambda ref: subprocess.run(  # noqa: E731
        ["git", "rev-parse", ref], cwd=repo, capture_output=True, text=True, check=True
    ).stdout.strip()
    source = rev("HEAD")
    _git(repo, "rm", "-q", ".gitattributes")
    _git(repo, "commit", "-qm", "drop it")
    patch = scratch / "p.patch"
    body = (
        b"diff --git a/n.txt b/n.txt\nnew file mode 100644\n"
        b"--- /dev/null\n+++ b/n.txt\n@@ -0,0 +1 @@\n+n\n"
    )
    patch.write_bytes(body)
    [block] = _recipe_blocks()
    env = {
        **os.environ,
        "SCRATCH": str(scratch / "wt"),
        "RETURNED_DIFF": str(patch),
        "EXPECTED_SHA256": hashlib.sha256(body).hexdigest(),
        "SOURCE_COMMIT": source,
        "SEED": "clean",
        "BASELINE_TREE": rev(f"{source}^{{tree}}"),
    }
    out = subprocess.run(["sh", "-c", block], cwd=repo, env=env, capture_output=True, check=False)
    assert out.returncode != 0
    assert not (scratch / "wt" / "a.py").exists()  # stopped before checkout-index
    # Control: the same run against the checkout's own commit, which carries no attribute,
    # gets past the guard and writes the files.
    _git(repo, "worktree", "remove", "--force", str(scratch / "wt"))
    env |= {"SOURCE_COMMIT": rev("HEAD"), "BASELINE_TREE": rev("HEAD^{tree}")}
    subprocess.run(["sh", "-c", block], cwd=repo, env=env, capture_output=True, check=True)
    assert (scratch / "wt" / "a.py").exists() and (scratch / "wt" / "n.txt").read_text() == "n\n"


async def test_consume_takes_no_wait(app, tmp_path):
    """#724: a consume that outlived its client would delete a result nobody received."""
    async with Client(app) as c:
        res = await c.call_tool(
            "amicus_job_consume_result",
            {"job_id": "0" * 32, "wait_seconds": 5, "workspace_root": str(tmp_path)},
            raise_on_error=False,
        )
    assert res.structured_content["error"]["code"] == "invalid_arguments"


async def test_export_with_a_wait_writes_a_delegates_diff(app, store, repo, scratch, monkeypatch):
    target = scratch / "waited.patch"
    monkeypatch.setenv("FAKE_CODEX_WRITE", "b.py")
    monkeypatch.setenv("FAKE_CODEX_WRITE_CONTENT", "export me\n")
    monkeypatch.setenv("FAKE_CODEX_SLEEP", "1")
    async with Client(app) as c:
        started = (
            await c.call_tool(
                "amicus_delegate_async",
                {"backend": "codex", "task": "add b", "workspace_root": str(repo)},
            )
        ).structured_content
        job_id = started["job_id"]
        assert store.status(str(repo), job_id)["status"] == "running"
        body = (
            await c.call_tool(
                "amicus_job_export_diff", {**_export_args(job_id, repo, target), "wait_seconds": 20}
            )
        ).structured_content
    assert body["ok"] is True and target.read_text()
    assert _delivered(store, repo, job_id) is not None


async def test_export_running_repair_names_the_wait(app, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_CODEX_SLEEP", "10")
    ws = {"workspace_root": str(tmp_path)}
    async with Client(app) as c:
        job_id = await _start(c, tmp_path)
        res = await c.call_tool(
            "amicus_job_export_diff",
            {"job_id": job_id, "path": str(tmp_path / "o.patch"), **ws},
            raise_on_error=False,
        )
        await c.call_tool("amicus_job_cancel", {"job_id": job_id, **ws})
    alternative = res.structured_content["error"]["repair"]["alternative"]
    assert "repeat this export at once with a positive wait_seconds" in alternative
