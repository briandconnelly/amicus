"""Sync-through-detached-job: a real JobStore, a fake worker, the await loop."""

from __future__ import annotations

import asyncio
import builtins
import dataclasses
import errno
import gc
import json
import logging
import os
import sys
import threading
import time
import weakref
from pathlib import Path

import pytest
from tests.support import fakeplugin

from amicus import config
from amicus.jobs import lifecycle, lookup
from amicus.jobs import store as job_store
from amicus.jobs.taskmap import TaskJobMap
from amicus.request import RunSpec, meta_for
from amicus.schemas.envelope import Meta, dump_success
from amicus.schemas.fingerprint import RESULT_FORMAT
from amicus.schemas.results import ConsultResult, RawResponse


def _spec(cwd, **kw):
    base = dict(
        backend="fake",
        kind="consult",
        tool="amicus_consult",
        cwd=cwd,
        workspace_source="param",
        roots_source="client",
        host_name="H",
        timeout_seconds=10,
        question="why?",
    )
    base.update(kw)
    return RunSpec(**base)


def _settings(tmp_path):
    return config.settings({"AMICUS_STATE_DIR": str(tmp_path / "state")})


def _success(cwd, raw="RAW"):
    return dump_success(
        ConsultResult(
            summary="Looks fine",
            raw_response=RawResponse(text=raw),
            meta=Meta(backend="fake", cwd=cwd),
        )
    )


def _fake_worker_cmd(envelope: dict):
    payload = json.dumps(envelope)

    def factory(job_dir):
        code = (
            "import os,sys,pathlib;d=pathlib.Path(sys.argv[1]);t=d/'result.json.tmp';"
            "t.write_text(sys.argv[2]);os.replace(str(t),str(d/'result.json'))"
        )
        return [sys.executable, "-c", code, str(job_dir), payload]

    return factory


def _sleeping_worker_cmd(seconds=60.0):
    def factory(job_dir):
        return [
            sys.executable,
            "-c",
            "import time,sys;time.sleep(float(sys.argv[1]))",
            str(seconds),
        ]

    return factory


def test_job_store_is_wired_to_settings_and_the_worktree_prefix(tmp_path):
    store = lifecycle.job_store(_settings(tmp_path))
    assert store.root == tmp_path / "state" and store.cleanup_prefix == "amicus-wt-"
    capture = lifecycle.capture_root(_settings(tmp_path).state_dir)
    assert capture == tmp_path / "state-capture"
    assert store.extra_cleanup_areas == ((capture, "amicus-cap-"),)
    assert store.ttl_seconds == 86_400 and store.max_seconds == 1_800 and store.max_count == 50
    assert lifecycle.worker_cmd("/jd") == [sys.executable, "-m", "amicus._worker", "/jd"]


async def test_run_sync_delivers_and_records_the_job(tmp_path, monkeypatch):
    store = lifecycle.job_store(_settings(tmp_path))
    monkeypatch.setattr(lifecycle, "worker_cmd", _fake_worker_cmd(_success(str(tmp_path))))
    spec = _spec(str(tmp_path))
    out = await lifecycle.run_sync(
        store,
        spec,
        meta_for(spec),
        fakeplugin.make_plugin(),
        timeout=10,
        detail="summary",
        ctx=None,
    )
    assert (
        out["ok"] is True and out["summary"] == "Looks fine" and out["raw_response"]["text"] is None
    )
    job_id = out["meta"]["job_id"]
    rec, payload = store.result_payload(str(tmp_path), job_id)
    assert rec is not None and rec["status"] == "done" and payload["raw_response"]["text"] == "RAW"
    assert (
        rec["kind"] == "consult"
        and rec["extra"]["backend"] == "fake"
        and rec["extra"]["tool"] == "amicus_consult"
    )
    spec_on_disk = json.loads((store._job_dir(str(tmp_path), job_id) / "spec.json").read_text())
    assert "question" not in spec_on_disk and spec_on_disk["kind"] == "consult"


async def test_full_detail_keeps_raw_text(tmp_path, monkeypatch):
    store = lifecycle.job_store(_settings(tmp_path))
    monkeypatch.setattr(lifecycle, "worker_cmd", _fake_worker_cmd(_success(str(tmp_path))))
    spec = _spec(str(tmp_path))
    out = await lifecycle.run_sync(
        store, spec, meta_for(spec), fakeplugin.make_plugin(), timeout=10, detail="full", ctx=None
    )
    assert out["raw_response"]["text"] == "RAW"


async def test_spawn_failure_is_an_internal_error_with_no_record(tmp_path, monkeypatch):
    store = lifecycle.job_store(_settings(tmp_path))
    marker = "PROMPTMARKER56"

    def fail_start(*args, **kwargs):
        raise OSError(f"cannot spawn for {marker}")

    monkeypatch.setattr(store, "start", fail_start)
    spec = _spec(str(tmp_path))
    out = await lifecycle.run_sync(
        store,
        spec,
        meta_for(spec),
        fakeplugin.make_plugin(),
        timeout=10,
        detail="summary",
        ctx=None,
    )
    assert (
        out["ok"] is False
        and out["error"]["code"] == "internal_error"
        and out["error"]["message"] == "failed to start background job: OSError"
    )
    assert marker not in json.dumps(out)
    assert store.list_jobs(str(tmp_path)) == []


async def _spawn_fails_with(tmp_path, monkeypatch, exc):
    store = lifecycle.job_store(_settings(tmp_path))

    def fail_start(*args, **kwargs):
        raise exc

    monkeypatch.setattr(store, "start", fail_start)
    spec = _spec(str(tmp_path))
    return await lifecycle.run_sync(
        store,
        spec,
        meta_for(spec),
        fakeplugin.make_plugin(),
        timeout=10,
        detail="summary",
        ctx=None,
    )


async def test_spawn_failure_with_a_vanished_interpreter_says_restart(tmp_path, monkeypatch):
    """#501: ENOENT with the server's own interpreter gone is not a state-dir problem and
    a retry cannot fix it."""
    monkeypatch.setattr(lifecycle.sys, "executable", str(tmp_path / "gone" / "python"))
    out = await _spawn_fails_with(
        tmp_path, monkeypatch, FileNotFoundError(errno.ENOENT, "No such file", "x")
    )
    err = out["error"]
    assert err["code"] == "internal_error" and err["temporary"] is False
    assert "interpreter no longer exists" in err["message"]
    assert "Restart the MCP server" in err["repair"]["alternative"]
    assert "AMICUS_STATE_DIR" not in err["repair"]["alternative"]


async def test_spawn_failure_with_the_interpreter_present_names_errno(tmp_path, monkeypatch):
    out = await _spawn_fails_with(
        tmp_path, monkeypatch, FileNotFoundError(errno.ENOENT, "No such file", "x")
    )
    err = out["error"]
    assert err["message"] == "failed to start background job: FileNotFoundError (ENOENT)"
    assert "AMICUS_STATE_DIR" not in err["repair"]["alternative"]


async def test_an_unstattable_interpreter_is_not_reported_gone(tmp_path, monkeypatch):
    """A stat that fails for any reason but absence is not proof the interpreter is gone."""
    real_stat = os.stat

    def denied(path, *args, **kwargs):
        if os.fspath(path) == lifecycle.sys.executable:
            raise PermissionError(errno.EACCES, "denied")
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", denied)
    out = await _spawn_fails_with(
        tmp_path, monkeypatch, FileNotFoundError(errno.ENOENT, "No such file", "x")
    )
    err = out["error"]
    assert err["message"] == "failed to start background job: FileNotFoundError (ENOENT)"
    assert err["temporary"] is True


async def test_spawn_permission_failure_points_at_the_state_dir(tmp_path, monkeypatch):
    out = await _spawn_fails_with(
        tmp_path, monkeypatch, PermissionError(errno.EACCES, "denied", "x")
    )
    err = out["error"]
    assert err["message"] == "failed to start background job: PermissionError (EACCES)"
    assert "AMICUS_STATE_DIR" in err["repair"]["alternative"]


def _set_from_thread(loop: asyncio.AbstractEventLoop, event: asyncio.Event) -> None:
    """Set an asyncio.Event from a worker thread. The tests below wait on asyncio events,
    never on a threading.Event through `asyncio.to_thread`: that wait would take a thread
    of the default executor, the one `store.start` and the cleanup's `store.cancel` need."""
    loop.call_soon_threadsafe(event.set)


def _block_start(store, monkeypatch) -> tuple[asyncio.Event, threading.Event]:
    """Make ``store.start`` report that its thread entered it, then hold there until
    released: the window in which a cancellation orphans the spawn. A hold that is never
    released fails the start, so a test that gave up cannot go on to spawn a worker."""
    loop = asyncio.get_running_loop()
    entered = asyncio.Event()
    release = threading.Event()
    real_start = store.start

    def blocking_start(worker_cmd_factory, cwd, **kw):
        _set_from_thread(loop, entered)
        if not release.wait(30):
            raise TimeoutError("the test never released store.start")
        return real_start(worker_cmd_factory, cwd, **kw)

    monkeypatch.setattr(store, "start", blocking_start)
    return entered, release


async def _cancel_during_start(store, tmp_path, entered: asyncio.Event) -> None:
    spec = _spec(str(tmp_path))
    task = asyncio.create_task(
        lifecycle.start_job(store, spec, meta_for(spec), fakeplugin.make_plugin(), deadline=10)
    )
    await asyncio.wait_for(entered.wait(), 10)  # store.start is running in its thread
    assert not task.done()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


async def test_orphaned_start_cleanup_cancels_the_spawned_job(tmp_path, monkeypatch):
    """A cancellation racing the spawn (store.start already running in its thread) must
    not orphan the paid job: the done-callback registered under `asyncio.shield` cancels
    it once the spawn actually completes."""
    store = lifecycle.job_store(_settings(tmp_path))
    monkeypatch.setattr(lifecycle, "worker_cmd", _sleeping_worker_cmd())
    entered, release = _block_start(store, monkeypatch)
    loop = asyncio.get_running_loop()
    cancel_returned = asyncio.Event()
    real_cancel = store.cancel

    def recording_cancel(cwd, job_id):
        try:
            return real_cancel(cwd, job_id)
        finally:
            _set_from_thread(loop, cancel_returned)

    monkeypatch.setattr(store, "cancel", recording_cancel)
    try:
        await _cancel_during_start(store, tmp_path, entered)
    finally:
        release.set()
    # Read the store only once the cleanup's own cancel has returned. While that cancel
    # holds the job's termination claim a read reports "running", so a read before it
    # returns could see the job mid-cancel rather than the state the cancel leaves.
    await asyncio.wait_for(cancel_returned.wait(), 30)
    jobs = store.list_jobs(str(tmp_path))
    assert jobs
    status = store.status(str(tmp_path), jobs[0]["job_id"])
    assert status is not None and status["status"] == "cancelled"


async def test_orphaned_start_cleanup_swallows_a_raising_cancel(tmp_path, monkeypatch):
    """`_swallow` must retrieve a raised exception from the cleanup's cancel future. One
    left unretrieved reaches the loop's exception handler when the future is collected,
    so the test installs a handler, proves the future was collected, and asserts the
    handler was never called (#696): the default handler only logs, which no assertion
    sees."""
    store = lifecycle.job_store(_settings(tmp_path))
    monkeypatch.setattr(lifecycle, "worker_cmd", _sleeping_worker_cmd())
    entered, release = _block_start(store, monkeypatch)
    cancel_calls: list[str] = []
    real_cancel = store.cancel

    def raising_cancel(cwd, job_id):
        cancel_calls.append(job_id)
        raise RuntimeError("boom")

    monkeypatch.setattr(store, "cancel", raising_cancel)
    # Wrap, never replace: the callback under test still runs, and the wrapper says when
    # it has, keeping only a weak reference to the future it was handed.
    swallowed = asyncio.Event()
    futures: list[weakref.ref] = []
    real_swallow = lifecycle._swallow

    def observed_swallow(fut):
        futures.append(weakref.ref(fut))
        try:
            real_swallow(fut)
        finally:
            swallowed.set()

    monkeypatch.setattr(lifecycle, "_swallow", observed_swallow)
    loop = asyncio.get_running_loop()
    # The message only: the context holds the future, and keeping it would resurrect the
    # future from its own finalizer, which is where this handler is called from.
    unhandled: list[str] = []
    previous_handler = loop.get_exception_handler()
    loop.set_exception_handler(lambda _loop, context: unhandled.append(context["message"]))
    try:
        try:
            await _cancel_during_start(store, tmp_path, entered)
        finally:
            release.set()
        await asyncio.wait_for(swallowed.wait(), 30)
        assert cancel_calls  # store.cancel was invoked for the orphaned job
        # An unretrieved exception is reported only when its future is collected, so an
        # empty handler log means nothing until the future is known to be gone.
        for _ in range(100):
            await asyncio.sleep(0)  # let the loop drop the callback's handle on the future
            gc.collect()
            if futures[0]() is None:
                break
        assert futures[0]() is None, "the cancel future was never collected"
        assert unhandled == []
    finally:
        loop.set_exception_handler(previous_handler)
        # The worker is still running, since the cancel that would have stopped it raised.
        for job_id in cancel_calls:
            real_cancel(str(tmp_path), job_id)


async def test_grace_exhausted_cancels_and_times_out(tmp_path, monkeypatch):
    store = lifecycle.job_store(_settings(tmp_path))
    monkeypatch.setattr(lifecycle, "SYNC_AWAIT_GRACE_S", 0.05)
    monkeypatch.setattr(lifecycle, "SYNC_POLL_INTERVAL_S", 0.01)
    monkeypatch.setattr(lifecycle, "worker_cmd", _sleeping_worker_cmd())
    spec = _spec(str(tmp_path), timeout_seconds=1)
    out = await lifecycle.run_sync(
        store, spec, meta_for(spec), fakeplugin.make_plugin(), timeout=1, detail="summary", ctx=None
    )
    assert out["error"]["code"] == "timeout" and "cancelled" in out["error"]["message"]
    status = store.status(str(tmp_path), out["meta"]["job_id"])
    assert status is not None and status["status"] == "cancelled"
    # #245: the deadline timeout is not temporary and steers to the _async twin of the
    # verb, through the default table (this fake plugin overrides nothing).
    assert out["error"]["temporary"] is False and out["error"]["retry_after_ms"] is None
    assert out["error"]["repair"]["next_step"] == "start_new_job"
    assert out["error"]["repair"]["tool"] == "amicus_" + spec.kind + "_async"


@pytest.mark.parametrize("returned", ["running", "cancelled", None])
async def test_grace_exhausted_says_cancelled_only_when_cancel_did_not_return_running(
    tmp_path, monkeypatch, returned
):
    store = lifecycle.job_store(_settings(tmp_path))
    monkeypatch.setattr(lifecycle, "SYNC_AWAIT_GRACE_S", 0.05)
    monkeypatch.setattr(lifecycle, "SYNC_POLL_INTERVAL_S", 0.01)
    monkeypatch.setattr(lifecycle, "worker_cmd", _sleeping_worker_cmd())
    real_cancel = store.cancel

    def cancel(cwd, job_id):
        rec = real_cancel(cwd, job_id)  # really stop the worker, then report as given
        return None if returned is None else {**rec, "status": returned}

    monkeypatch.setattr(store, "cancel", cancel)
    spec = _spec(str(tmp_path), timeout_seconds=1)
    out = await lifecycle.run_sync(
        store, spec, meta_for(spec), fakeplugin.make_plugin(), timeout=1, detail="summary", ctx=None
    )
    assert out["error"]["code"] == "timeout"
    message = out["error"]["message"]
    if returned == "running":
        assert "job cancelled" not in message
        assert "amicus_job_status" in message
    else:
        assert "job cancelled" in message


async def test_grace_exhausted_names_no_twin_when_the_job_deadline_is_no_longer(
    tmp_path, monkeypatch
):
    """ADR 0039 (Copilot on PR #253): the _async twin runs to AMICUS_JOB_MAX_SECONDS, so on
    an unkeyed wait at least that long it would not outlast the deadline that just passed
    and is not named. The wait's own deadline is shortened through the grace so the test
    does not sleep; the job store's deadline (max_seconds) is far away and never reaps."""
    store = lifecycle.job_store(_settings(tmp_path))
    timeout = store.max_seconds
    monkeypatch.setattr(lifecycle, "SYNC_AWAIT_GRACE_S", 0.05 - timeout)
    monkeypatch.setattr(lifecycle, "SYNC_POLL_INTERVAL_S", 0.01)
    monkeypatch.setattr(lifecycle, "worker_cmd", _sleeping_worker_cmd())
    spec = _spec(str(tmp_path), timeout_seconds=timeout)
    out = await lifecycle.run_sync(
        store,
        spec,
        meta_for(spec),
        fakeplugin.make_plugin(),
        timeout=timeout,
        detail="summary",
        ctx=None,
    )
    assert out["error"]["code"] == "timeout" and "cancelled" in out["error"]["message"]
    assert out["error"]["temporary"] is False
    assert out["error"]["repair"]["next_step"] == "start_new_job"
    assert out["error"]["repair"].get("tool") is None
    assert "AMICUS_JOB_MAX_SECONDS" in out["error"]["repair"]["alternative"]


async def test_cancellation_cancels_the_job_and_progress_report(tmp_path, monkeypatch):
    store = lifecycle.job_store(_settings(tmp_path))
    monkeypatch.setattr(lifecycle, "SYNC_POLL_INTERVAL_S", 0.01)
    reporting = asyncio.Event()
    stopped = asyncio.Event()

    class HangingCtx:
        async def report_progress(self, progress, total=None, message=None):
            reporting.set()
            try:
                await asyncio.sleep(30)
            finally:
                stopped.set()

    job_id, _ = store.start(
        _sleeping_worker_cmd(), str(tmp_path), kind="consult", extra={"result_format": 1}
    )
    task = asyncio.create_task(
        lifecycle.await_job_result(
            store,
            str(tmp_path),
            job_id,
            "consult",
            Meta(),
            "summary",
            60,
            HangingCtx(),
            fakeplugin.make_plugin(),
        )
    )
    await asyncio.wait_for(reporting.wait(), timeout=2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert stopped.is_set()
    assert store.status(str(tmp_path), job_id)["status"] == "cancelled"


async def test_cancellation_runs_store_cancel_off_the_event_loop(tmp_path, monkeypatch):
    store = lifecycle.job_store(_settings(tmp_path))
    monkeypatch.setattr(lifecycle, "SYNC_POLL_INTERVAL_S", 0.01)
    job_id, _ = store.start(
        _sleeping_worker_cmd(), str(tmp_path), kind="consult", extra={"result_format": 1}
    )
    event_loop_thread = threading.get_ident()
    recorded: list[int] = []
    real_cancel = store.cancel

    def spy_cancel(cwd, jid):
        recorded.append(threading.get_ident())
        return real_cancel(cwd, jid)

    monkeypatch.setattr(store, "cancel", spy_cancel)
    task = asyncio.create_task(
        lifecycle.await_job_result(
            store,
            str(tmp_path),
            job_id,
            "consult",
            Meta(),
            "summary",
            60,
            None,
            fakeplugin.make_plugin(),
        )
    )
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert recorded and recorded[0] != event_loop_thread


async def test_vanished_record_and_missing_payload_are_internal_errors(tmp_path, monkeypatch):
    store = lifecycle.job_store(_settings(tmp_path))
    out = await lifecycle.await_job_result(
        store,
        str(tmp_path),
        "a" * 32,
        "consult",
        Meta(),
        "summary",
        1,
        None,
        fakeplugin.make_plugin(),
    )
    assert out["error"]["code"] == "internal_error" and "disappeared" in out["error"]["message"]


async def test_missing_stored_payload_after_done_is_an_internal_error(tmp_path, monkeypatch):
    """rec exists and is done, but result_payload comes back empty (record expired
    between the status check and the read) -> covers lifecycle.py's other guard."""
    store = lifecycle.job_store(_settings(tmp_path))
    monkeypatch.setattr(lifecycle, "SYNC_POLL_INTERVAL_S", 0.01)
    monkeypatch.setattr(store, "result_payload", lambda cwd, jid: (None, None))
    job_id, _ = store.start(
        _fake_worker_cmd(_success(str(tmp_path))), str(tmp_path), kind="consult", extra={}
    )
    out = await lifecycle.await_job_result(
        store,
        str(tmp_path),
        job_id,
        "consult",
        Meta(),
        "summary",
        10,
        None,
        fakeplugin.make_plugin(),
    )
    assert (
        out["error"]["code"] == "internal_error"
        and "expired before its result was read" in out["error"]["message"]
    )


async def test_progress_is_reported_throttled_while_running(tmp_path, monkeypatch):
    store = lifecycle.job_store(_settings(tmp_path))
    monkeypatch.setattr(lifecycle, "SYNC_POLL_INTERVAL_S", 0.01)
    monkeypatch.setattr(lifecycle, "SYNC_PROGRESS_THROTTLE_S", 0.0)
    reports: list = []

    class Ctx:
        async def report_progress(self, progress, total=None, message=None):
            reports.append((progress, total, message))

    def worker(job_dir):
        code = (
            "import json,sys,time,pathlib;d=pathlib.Path(sys.argv[1]);"
            "(d/'activity.json').write_text(json.dumps({'events_seen':3,'last_event_epoch':time.time()}));time.sleep(0.2);"
            "(d/'result.json').write_text(sys.argv[2])"
        )
        return [sys.executable, "-c", code, str(job_dir), json.dumps(_success(str(tmp_path)))]

    monkeypatch.setattr(lifecycle, "worker_cmd", worker)
    spec = _spec(str(tmp_path))
    out = await lifecycle.run_sync(
        store,
        spec,
        meta_for(spec),
        fakeplugin.make_plugin(),
        timeout=10,
        detail="summary",
        ctx=Ctx(),
    )
    assert out["ok"] is True
    assert reports, "no progress was reported"
    for progress, total, message in reports:
        # #250: elapsed seconds against the deadline, so a host can show a fraction; the
        # backend event count rides the message, and there is no phase to report. Unkeyed:
        # the job record's own deadline is always the store's max_seconds, so this must
        # report against the caller's own timeout (10s here), not that record.
        assert total == 10.0 and 0.0 <= progress <= total
        assert message and "deadline" in message and "events" in message


async def test_keyed_progress_is_reported_against_the_shared_jobs_own_deadline(
    tmp_path, monkeypatch
):
    store = lifecycle.job_store(_settings(tmp_path))
    monkeypatch.setattr(lifecycle, "SYNC_POLL_INTERVAL_S", 0.01)
    monkeypatch.setattr(lifecycle, "SYNC_PROGRESS_THROTTLE_S", 0.0)
    reports: list = []

    class Ctx:
        async def report_progress(self, progress, total=None, message=None):
            reports.append((progress, total, message))

    def worker(job_dir):
        code = (
            "import json,sys,time,pathlib;d=pathlib.Path(sys.argv[1]);"
            "(d/'activity.json').write_text(json.dumps({'events_seen':3,'last_event_epoch':time.time()}));time.sleep(0.2);"
            "(d/'result.json').write_text(sys.argv[2])"
        )
        return [sys.executable, "-c", code, str(job_dir), json.dumps(_success(str(tmp_path)))]

    monkeypatch.setattr(lifecycle, "worker_cmd", worker)
    spec = _spec(str(tmp_path))
    out = await lifecycle.run_sync(
        store,
        spec,
        meta_for(spec),
        fakeplugin.make_plugin(),
        timeout=10,
        detail="summary",
        ctx=Ctx(),
        idempotency_key="k-progress",
    )
    assert out["ok"] is True
    assert reports, "no progress was reported"
    job_id = out["meta"]["job_id"]
    job_deadline_seconds = store.status(str(tmp_path), job_id)["deadline_seconds"]
    assert job_deadline_seconds != 10  # the store's max_seconds, not this waiter's timeout
    for progress, total, message in reports:
        # A keyed run is the shared job (ADR 0020): it runs to its own deadline rather than
        # to this waiter's timeout, so progress must report against that stored deadline.
        assert total == float(job_deadline_seconds) and 0.0 <= progress <= total
        assert message and "deadline" in message and "events" in message


async def test_a_hanging_report_progress_does_not_stall_the_poll_loop(tmp_path, monkeypatch):
    store = lifecycle.job_store(_settings(tmp_path))
    monkeypatch.setattr(lifecycle, "SYNC_POLL_INTERVAL_S", 0.01)
    monkeypatch.setattr(lifecycle, "SYNC_PROGRESS_THROTTLE_S", 0.0)
    monkeypatch.setattr(lifecycle, "SYNC_PROGRESS_REPORT_TIMEOUT_S", 0.05)

    class HangingCtx:
        async def report_progress(self, progress, total=None, message=None):
            await asyncio.Event().wait()  # never sets: a report_progress call that hangs

    def worker(job_dir):
        code = (
            "import json,sys,time,pathlib;d=pathlib.Path(sys.argv[1]);"
            "(d/'activity.json').write_text(json.dumps({'events_seen':3,'last_event_epoch':time.time()}));time.sleep(0.2);"
            "(d/'result.json').write_text(sys.argv[2])"
        )
        return [sys.executable, "-c", code, str(job_dir), json.dumps(_success(str(tmp_path)))]

    monkeypatch.setattr(lifecycle, "worker_cmd", worker)
    spec = _spec(str(tmp_path))
    out = await asyncio.wait_for(
        lifecycle.run_sync(
            store,
            spec,
            meta_for(spec),
            fakeplugin.make_plugin(),
            timeout=10,
            detail="summary",
            ctx=HangingCtx(),
        ),
        timeout=10,
    )
    assert out["ok"] is True


async def _start(store, spec, key, **kw):
    return await lifecycle.start_async(
        store,
        spec,
        meta_for(spec),
        fakeplugin.make_plugin(),
        deadline=1800,
        idempotency_key=key,
        **kw,
    )


async def test_unkeyed_async_start_returns_a_running_handle(tmp_path, monkeypatch):
    store = lifecycle.job_store(_settings(tmp_path))
    monkeypatch.setattr(lifecycle, "worker_cmd", _sleeping_worker_cmd(30))
    spec = _spec(str(tmp_path), tool="amicus_consult_async", timeout_seconds=1800)
    out = await _start(store, spec, None)
    assert out["ok"] is True and out["status"] == "running" and out["deadline_seconds"] == 1800
    assert out["backend"] == "fake" and out["kind"] == "consult" and out["task_id"] is None
    assert out["poll_after_ms"] == 1000 and out["expires_at"] is None
    assert out["follow_up"]["tool"] == "amicus_job_status"
    assert out["follow_up"]["arguments"] == {
        "job_id": out["job_id"],
        "workspace_root": str(tmp_path),
    }
    # A handle is a plain model dump (nulls kept; only delivered paid results are slimmed).
    assert out["meta"]["job_id"] == out["job_id"] and out["meta"]["idempotency_replayed"] is None
    store.cancel(str(tmp_path), out["job_id"])


async def test_keyed_start_creates_then_replays_the_real_handle(tmp_path, monkeypatch):
    store = lifecycle.job_store(_settings(tmp_path))
    monkeypatch.setattr(lifecycle, "worker_cmd", _fake_worker_cmd(_success(str(tmp_path))))
    spec = _spec(str(tmp_path), tool="amicus_consult_async", timeout_seconds=1800)
    first = await _start(store, spec, "k1")
    assert first["ok"] is True and first["meta"]["idempotency_replayed"] is None
    deadline = time.monotonic() + 10
    while store.status(str(tmp_path), first["job_id"])["status"] == "running":
        assert time.monotonic() < deadline
        await asyncio.sleep(0.05)
    again = await _start(store, spec, "k1")
    assert again["ok"] is True and again["job_id"] == first["job_id"]
    assert again["meta"]["idempotency_replayed"] is True
    assert again["status"] == "done" and again["expires_at"] is not None
    # A terminal replay reports no hint, exactly as amicus_job_status does for this job (#101).
    assert again["poll_after_ms"] is None
    status = lookup.status_model(
        store.status(str(tmp_path), first["job_id"]),
        lookup.workspace_of(str(tmp_path), "param"),
        None,
        lookup.job_meta(str(tmp_path), "param", "client", backend="fake", kind="consult"),
    )
    assert status["status"] == "done" and status["poll_after_ms"] is None
    # A finished job is fetched, not polled (#103): same arguments, the other tool.
    assert again["follow_up"]["next_step"] == "fetch_job_result"
    assert again["follow_up"]["tool"] == "amicus_job_result"
    assert again["follow_up"]["arguments"] == first["follow_up"]["arguments"]
    assert first["follow_up"]["next_step"] == "poll_job_status", "a running handle still polls"
    assert again["started_at"] == first["started_at"]
    assert len(store.list_jobs(str(tmp_path))) == 1
    spec_on_disk = json.loads(
        (store._job_dir(str(tmp_path), first["job_id"]) / "spec.json").read_text()
    )
    assert "why?" not in json.dumps(spec_on_disk)


async def test_keyed_start_with_different_inputs_is_a_conflict(tmp_path, monkeypatch):
    store = lifecycle.job_store(_settings(tmp_path))
    monkeypatch.setattr(lifecycle, "worker_cmd", _fake_worker_cmd(_success(str(tmp_path))))
    spec = _spec(str(tmp_path), tool="amicus_consult_async", timeout_seconds=1800)
    first = await _start(store, spec, "k2")
    other_spec = _spec(
        str(tmp_path), tool="amicus_consult_async", timeout_seconds=1800, question="else?"
    )
    other = await _start(store, other_spec, "k2")
    assert other["ok"] is False and other["error"]["code"] == "idempotency_conflict"
    assert other["error"]["temporary"] is False
    assert other["error"]["repair"]["next_step"] == "use_new_idempotency_key"
    assert other["error"]["repair"]["tool"] == "amicus_consult_async"
    assert other["meta"]["backend"] == "fake" and "job_id" not in other["meta"]
    assert len(store.list_jobs(str(tmp_path))) == 1 and first["ok"] is True


async def test_keyed_start_after_the_record_is_gone_is_unavailable(tmp_path, monkeypatch):
    store = lifecycle.job_store(_settings(tmp_path))
    monkeypatch.setattr(lifecycle, "worker_cmd", _fake_worker_cmd(_success(str(tmp_path))))
    spec = _spec(str(tmp_path), tool="amicus_consult_async", timeout_seconds=1800)
    first = await _start(store, spec, "k3")
    deadline = time.monotonic() + 10
    while store.status(str(tmp_path), first["job_id"])["status"] == "running":
        assert time.monotonic() < deadline
        await asyncio.sleep(0.05)
    assert store.discard(str(tmp_path), first["job_id"]) is job_store.DiscardOutcome.REMOVED
    gone = await _start(store, spec, "k3")
    assert gone["ok"] is False and gone["error"]["code"] == "idempotency_result_unavailable"
    assert gone["error"]["repair"]["next_step"] == "use_new_idempotency_key"


@pytest.mark.parametrize(
    ("outcome", "code", "retry"),
    [
        ({"kind": "in_progress"}, "idempotency_in_progress", 250),
        ({"kind": "io_error"}, "internal_error", 1000),
        ({"kind": "something_new"}, "idempotency_in_progress", 250),
    ],
)
async def test_transient_keyed_outcomes_are_retryable_envelopes(
    tmp_path, monkeypatch, outcome, code, retry
):
    store = lifecycle.job_store(_settings(tmp_path))
    monkeypatch.setattr(store, "start_idempotent", lambda *a, **kw: outcome)
    spec = _spec(str(tmp_path), tool="amicus_consult_async", timeout_seconds=1800)
    out = await _start(store, spec, "k4")
    assert out["ok"] is False and out["error"]["code"] == code
    assert out["error"]["temporary"] is True and out["error"]["retry_after_ms"] == retry
    assert "idempotency_key" in out["error"]["repair"]["alternative"]


async def test_keyed_replay_whose_record_vanished_is_unavailable(tmp_path, monkeypatch):
    store = lifecycle.job_store(_settings(tmp_path))
    monkeypatch.setattr(
        store, "start_idempotent", lambda *a, **kw: {"kind": "replay", "job_id": "0" * 32}
    )
    spec = _spec(str(tmp_path), tool="amicus_consult_async", timeout_seconds=1800)
    out = await _start(store, spec, "k5")
    assert out["ok"] is False and out["error"]["code"] == "idempotency_result_unavailable"


async def test_keyed_spawn_failure_is_an_internal_error(tmp_path, monkeypatch):
    store = lifecycle.job_store(_settings(tmp_path))
    monkeypatch.setattr(lifecycle, "worker_cmd", lambda jd: ["/nonexistent-binary-xyz"])
    spec = _spec(str(tmp_path), tool="amicus_consult_async", timeout_seconds=1800)
    out = await _start(store, spec, "k6")
    assert out["ok"] is False and out["error"]["code"] == "internal_error"
    assert "failed to start background job" in out["error"]["message"]
    assert store.list_jobs(str(tmp_path)) == []


async def test_keyed_start_runs_off_the_event_loop(tmp_path, monkeypatch):
    store = lifecycle.job_store(_settings(tmp_path))
    seen: dict = {}

    def blocking(cmd_factory, cwd, **kw):
        seen["thread"] = threading.current_thread().name
        seen["kw"] = kw
        return {"kind": "conflict"}

    monkeypatch.setattr(store, "start_idempotent", blocking)
    spec = _spec(str(tmp_path), tool="amicus_consult_async", timeout_seconds=1800)
    await _start(store, spec, "k7")
    assert seen["thread"] != threading.main_thread().name
    assert seen["kw"]["key"] == "k7" and seen["kw"]["tool"] == "amicus_consult_async"
    assert seen["kw"]["arg_hash"] == spec.arg_hash() and seen["kw"]["kind"] == "consult"
    assert seen["kw"]["lock_timeout"] == lifecycle.IDEM_LOCK_ACQUIRE_TIMEOUT_S
    assert seen["kw"]["write_spec"] == spec.public()
    assert seen["kw"]["stdin_text"] == spec.inputs_json()
    assert seen["kw"]["extra"] == {
        "result_format": RESULT_FORMAT,
        "backend": "fake",
        "tool": "amicus_consult_async",
    }


async def test_keyed_start_cancellation_leaves_the_job_running_and_replayable(
    tmp_path, monkeypatch
):
    """Cancelling the awaiting task while the thread is inside store.start_idempotent
    must not orphan the job: the reservation and the worker are already committed by the
    time the thread finishes, so a same-key replay recovers the real job (ADR 0008;
    F1)."""
    store = lifecycle.job_store(_settings(tmp_path))
    monkeypatch.setattr(lifecycle, "worker_cmd", _fake_worker_cmd(_success(str(tmp_path))))
    entered = threading.Event()
    finished = threading.Event()
    real_start_idempotent = store.start_idempotent

    def slow_start_idempotent(*args, **kwargs):
        entered.set()
        time.sleep(0.3)
        try:
            return real_start_idempotent(*args, **kwargs)
        finally:
            finished.set()

    monkeypatch.setattr(store, "start_idempotent", slow_start_idempotent)
    spec = _spec(str(tmp_path), tool="amicus_consult_async", timeout_seconds=1800)

    task = asyncio.create_task(_start(store, spec, "k-cancel"))
    while not entered.is_set():
        await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    deadline = time.monotonic() + 5
    while not finished.is_set():
        assert time.monotonic() < deadline
        await asyncio.sleep(0.01)

    replayed = await _start(store, spec, "k-cancel")
    assert replayed["ok"] is True and replayed["meta"]["idempotency_replayed"] is True
    assert len(store.list_jobs(str(tmp_path))) == 1


def test_mark_replayed_stamps_meta_only_when_present():
    replayed = lifecycle.mark_replayed({"ok": True, "meta": {"job_id": "x"}})
    assert replayed["meta"]["idempotency_replayed"] is True
    assert lifecycle.mark_replayed({"ok": False}) == {"ok": False}


def test_current_task_id_is_none_outside_a_task_and_without_the_extension(monkeypatch):
    assert lifecycle.current_task_id() is None
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name.startswith("fastmcp_tasks"):
            raise ImportError("no fastmcp_tasks")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    assert lifecycle.current_task_id() is None


def test_current_task_id_ignores_a_blank_task_context(monkeypatch):
    import fastmcp_tasks.context as task_context

    class _Info:
        task_id = ""

    monkeypatch.setattr(task_context, "get_task_context", lambda: _Info())  # noqa: PLW0108
    assert lifecycle.current_task_id() is None
    monkeypatch.setattr(task_context, "get_task_context", lambda: None)
    assert lifecycle.current_task_id() is None


async def test_run_sync_records_the_task_id_when_inside_a_task(tmp_path, monkeypatch):
    store = lifecycle.job_store(_settings(tmp_path))
    monkeypatch.setattr(lifecycle, "worker_cmd", _fake_worker_cmd(_success(str(tmp_path))))
    monkeypatch.setattr(lifecycle, "current_task_id", lambda: "task-abc")
    task_map = TaskJobMap(tmp_path / "tasks.json")
    spec = _spec(str(tmp_path))
    out = await lifecycle.run_sync(
        store,
        spec,
        meta_for(spec),
        fakeplugin.make_plugin(),
        timeout=10,
        detail="summary",
        ctx=None,
        task_map=task_map,
    )
    assert out["ok"] is True and out["meta"]["task_id"] == "task-abc"
    assert task_map.job_for("task-abc") == out["meta"]["job_id"]


async def test_run_sync_outside_a_task_records_nothing(tmp_path, monkeypatch):
    store = lifecycle.job_store(_settings(tmp_path))
    monkeypatch.setattr(lifecycle, "worker_cmd", _fake_worker_cmd(_success(str(tmp_path))))
    task_map = TaskJobMap(tmp_path / "tasks.json")
    spec = _spec(str(tmp_path))
    out = await lifecycle.run_sync(
        store,
        spec,
        meta_for(spec),
        fakeplugin.make_plugin(),
        timeout=10,
        detail="summary",
        ctx=None,
        task_map=task_map,
    )
    assert out["ok"] is True and "task_id" not in out["meta"]
    assert task_map.entries() == {}


async def test_run_sync_survives_a_task_map_write_failure(tmp_path, monkeypatch, caplog):
    store = lifecycle.job_store(_settings(tmp_path))
    monkeypatch.setattr(lifecycle, "worker_cmd", _fake_worker_cmd(_success(str(tmp_path))))
    monkeypatch.setattr(lifecycle, "current_task_id", lambda: "task-abc")

    class _BrokenMap:
        def record(self, task_id, job_id):
            raise OSError("disk full")

    spec = _spec(str(tmp_path))
    with caplog.at_level(logging.WARNING, logger="amicus.jobs.lifecycle"):
        out = await lifecycle.run_sync(
            store,
            spec,
            meta_for(spec),
            fakeplugin.make_plugin(),
            timeout=10,
            detail="summary",
            ctx=None,
            task_map=_BrokenMap(),
        )
    assert out["ok"] is True and out["meta"]["task_id"] == "task-abc"
    assert any("task map" in r.getMessage() for r in caplog.records)


async def test_run_sync_spawn_failure_still_carries_the_task_id(tmp_path, monkeypatch):
    monkeypatch.setattr(lifecycle, "current_task_id", lambda: "task-abc")
    store = lifecycle.job_store(_settings(tmp_path))
    monkeypatch.setattr(lifecycle, "worker_cmd", lambda job_dir: ["/nonexistent-binary-xyz"])
    spec = _spec(str(tmp_path))
    out = await lifecycle.run_sync(
        store,
        spec,
        meta_for(spec),
        fakeplugin.make_plugin(),
        timeout=10,
        detail="summary",
        ctx=None,
        task_map=TaskJobMap(tmp_path / "tasks.json"),
    )
    assert out["ok"] is False and out["meta"]["task_id"] == "task-abc"
    assert TaskJobMap(tmp_path / "tasks.json").entries() == {}


async def test_cancellation_during_task_map_record_still_cancels_the_job(tmp_path, monkeypatch):
    """A cancellation landing between start_job returning and await_job_result being
    entered (i.e. while the task-map record is in flight) must still cancel the already
    -spawned job, not orphan it (finding 2, fix round 1)."""
    store = lifecycle.job_store(_settings(tmp_path))
    monkeypatch.setattr(lifecycle, "worker_cmd", _sleeping_worker_cmd())
    monkeypatch.setattr(lifecycle, "current_task_id", lambda: "task-abc")
    entered = threading.Event()
    release = threading.Event()

    class _BlockingMap:
        def record(self, task_id, job_id):
            entered.set()
            release.wait(5)

    spec = _spec(str(tmp_path))
    task = asyncio.create_task(
        lifecycle.run_sync(
            store,
            spec,
            meta_for(spec),
            fakeplugin.make_plugin(),
            timeout=10,
            detail="summary",
            ctx=None,
            task_map=_BlockingMap(),
        )
    )
    deadline = time.monotonic() + 5
    while not entered.is_set():
        assert time.monotonic() < deadline
        await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    release.set()

    jobs = store.list_jobs(str(tmp_path))
    assert jobs
    job_id = jobs[0]["job_id"]
    deadline = time.monotonic() + 5
    while store.status(str(tmp_path), job_id)["status"] != "cancelled":
        assert time.monotonic() < deadline
        await asyncio.sleep(0.05)
    assert store.status(str(tmp_path), job_id)["status"] == "cancelled"


# --- keyed sync (issue #66) ----------------------------------------------------------------


async def _run_keyed(store, spec, key, **kw):
    return await lifecycle.run_sync(
        store,
        spec,
        meta_for(spec),
        fakeplugin.make_plugin(),
        timeout=kw.pop("timeout", 10),
        detail="summary",
        ctx=None,
        idempotency_key=key,
        **kw,
    )


async def test_keyed_run_sync_creates_then_replays_the_stored_result(tmp_path, monkeypatch):
    store = lifecycle.job_store(_settings(tmp_path))
    monkeypatch.setattr(lifecycle, "SYNC_POLL_INTERVAL_S", 0.01)
    monkeypatch.setattr(lifecycle, "worker_cmd", _fake_worker_cmd(_success(str(tmp_path))))
    spec = _spec(str(tmp_path))
    first = await _run_keyed(store, spec, "s1")
    assert first["ok"] is True and first["summary"] == "Looks fine"
    assert "idempotency_replayed" not in first["meta"]  # a delivered result is slimmed
    again = await _run_keyed(store, spec, "s1")
    assert again["ok"] is True and again["summary"] == "Looks fine"
    assert again["meta"]["idempotency_replayed"] is True
    assert again["meta"]["job_id"] == first["meta"]["job_id"]
    assert len(store.list_jobs(str(tmp_path))) == 1
    spec_on_disk = json.loads(
        (store._job_dir(str(tmp_path), first["meta"]["job_id"]) / "spec.json").read_text()
    )
    assert "why?" not in json.dumps(spec_on_disk)


async def test_keyed_run_sync_with_different_inputs_is_a_conflict(tmp_path, monkeypatch):
    store = lifecycle.job_store(_settings(tmp_path))
    monkeypatch.setattr(lifecycle, "SYNC_POLL_INTERVAL_S", 0.01)
    monkeypatch.setattr(lifecycle, "worker_cmd", _fake_worker_cmd(_success(str(tmp_path))))
    spec = _spec(str(tmp_path))
    assert (await _run_keyed(store, spec, "s2"))["ok"] is True
    other = await _run_keyed(store, _spec(str(tmp_path), question="why not?"), "s2")
    assert other["ok"] is False and other["error"]["code"] == "idempotency_conflict"
    assert other["error"]["repair"]["next_step"] == "use_new_idempotency_key"
    assert other["error"]["repair"]["tool"] == "amicus_consult"
    assert len(store.list_jobs(str(tmp_path))) == 1


async def test_keyed_run_sync_after_the_record_is_gone_is_unavailable(tmp_path, monkeypatch):
    store = lifecycle.job_store(_settings(tmp_path))
    monkeypatch.setattr(lifecycle, "SYNC_POLL_INTERVAL_S", 0.01)
    monkeypatch.setattr(lifecycle, "worker_cmd", _fake_worker_cmd(_success(str(tmp_path))))
    spec = _spec(str(tmp_path))
    first = await _run_keyed(store, spec, "s3")
    assert store.discard(str(tmp_path), first["meta"]["job_id"]) is job_store.DiscardOutcome.REMOVED
    gone = await _run_keyed(store, spec, "s3")
    assert gone["ok"] is False and gone["error"]["code"] == "idempotency_result_unavailable"
    assert gone["error"]["repair"]["next_step"] == "use_new_idempotency_key"


@pytest.mark.parametrize(
    ("outcome", "code", "retry"),
    [
        ({"kind": "in_progress"}, "idempotency_in_progress", 250),
        ({"kind": "io_error"}, "internal_error", 1000),
        ({"kind": "something_new"}, "idempotency_in_progress", 250),
    ],
)
async def test_keyed_run_sync_surfaces_a_persistent_transient_outcome(
    tmp_path, monkeypatch, outcome, code, retry
):
    """A sync waiter waits briefly for a transient keyed outcome to resolve, then surfaces
    it as the same retryable envelope the _async twin returns at once."""
    store = lifecycle.job_store(_settings(tmp_path))
    monkeypatch.setattr(lifecycle, "IDEM_SYNC_INPROGRESS_WAIT_S", 0.1)
    monkeypatch.setattr(lifecycle, "IDEM_SYNC_INPROGRESS_POLL_S", 0.01)
    calls: list[int] = []

    def transient(*a, **kw):
        calls.append(1)
        return outcome

    monkeypatch.setattr(store, "start_idempotent", transient)
    out = await _run_keyed(store, _spec(str(tmp_path)), "s4")
    assert out["ok"] is False and out["error"]["code"] == code
    assert out["error"]["temporary"] is True and out["error"]["retry_after_ms"] == retry
    assert out["error"]["repair"]["tool"] == "amicus_consult"
    assert "idempotency_key" in out["error"]["repair"]["alternative"]
    assert len(calls) > 1  # it did wait and re-ask, not bounce on the first answer


async def test_keyed_run_sync_transient_outcome_that_resolves_is_awaited(tmp_path, monkeypatch):
    store = lifecycle.job_store(_settings(tmp_path))
    monkeypatch.setattr(lifecycle, "SYNC_POLL_INTERVAL_S", 0.01)
    monkeypatch.setattr(lifecycle, "IDEM_SYNC_INPROGRESS_POLL_S", 0.01)
    monkeypatch.setattr(lifecycle, "worker_cmd", _fake_worker_cmd(_success(str(tmp_path))))
    real = store.start_idempotent
    answers = iter([{"kind": "in_progress"}, {"kind": "io_error"}])

    def flaky(*a, **kw):
        try:
            return next(answers)
        except StopIteration:
            return real(*a, **kw)

    monkeypatch.setattr(store, "start_idempotent", flaky)
    out = await _run_keyed(store, _spec(str(tmp_path)), "s5")
    assert out["ok"] is True and out["summary"] == "Looks fine"
    assert len(store.list_jobs(str(tmp_path))) == 1


async def test_keyed_run_sync_replay_whose_record_vanished_is_unavailable(tmp_path, monkeypatch):
    store = lifecycle.job_store(_settings(tmp_path))
    monkeypatch.setattr(
        store, "start_idempotent", lambda *a, **kw: {"kind": "replay", "job_id": "0" * 32}
    )
    out = await _run_keyed(store, _spec(str(tmp_path)), "s6")
    assert out["ok"] is False and out["error"]["code"] == "idempotency_result_unavailable"
    assert out["meta"]["idempotency_replayed"] is True


async def test_keyed_run_sync_spawn_failure_is_an_internal_error(tmp_path, monkeypatch):
    store = lifecycle.job_store(_settings(tmp_path))
    monkeypatch.setattr(lifecycle, "worker_cmd", lambda jd: ["/nonexistent-binary-xyz"])
    out = await _run_keyed(store, _spec(str(tmp_path)), "s7")
    assert out["ok"] is False and out["error"]["code"] == "internal_error"
    assert "failed to start background job" in out["error"]["message"]
    assert store.list_jobs(str(tmp_path)) == []


async def test_keyed_run_sync_reserves_off_the_event_loop_with_the_sync_tool_identity(
    tmp_path, monkeypatch
):
    store = lifecycle.job_store(_settings(tmp_path))
    seen: dict = {}

    def blocking(cmd_factory, cwd, **kw):
        seen["thread"] = threading.current_thread().name
        seen["kw"] = kw
        return {"kind": "conflict"}

    monkeypatch.setattr(store, "start_idempotent", blocking)
    spec = _spec(str(tmp_path))
    await _run_keyed(store, spec, "s8")
    assert seen["thread"] != threading.main_thread().name
    assert seen["kw"]["key"] == "s8" and seen["kw"]["tool"] == "amicus_consult"
    assert seen["kw"]["arg_hash"] == spec.arg_hash() and seen["kw"]["kind"] == "consult"
    assert seen["kw"]["lock_timeout"] == lifecycle.IDEM_LOCK_ACQUIRE_TIMEOUT_S
    assert seen["kw"]["write_spec"] == spec.public()
    assert seen["kw"]["stdin_text"] == spec.inputs_json()
    assert seen["kw"]["extra"]["tool"] == "amicus_consult"


async def test_keyed_await_timeout_leaves_the_shared_job_running(tmp_path, monkeypatch):
    """A keyed sync waiter that exhausts its local grace must NOT cancel the job: another
    idempotent caller may be awaiting the same run. The envelope keeps code `timeout` but
    steers to amicus_job_status for THIS job, because switching to the async twin or
    dropping the key would start a second paid run under a different dedup identity."""
    store = lifecycle.job_store(_settings(tmp_path))
    monkeypatch.setattr(lifecycle, "SYNC_AWAIT_GRACE_S", 0.05)
    monkeypatch.setattr(lifecycle, "SYNC_POLL_INTERVAL_S", 0.01)
    monkeypatch.setattr(lifecycle, "worker_cmd", _sleeping_worker_cmd())
    spec = _spec(str(tmp_path), timeout_seconds=1)
    out = await _run_keyed(store, spec, "s9", timeout=1)
    job_id = out["meta"]["job_id"]
    try:
        assert out["ok"] is False and out["error"]["code"] == "timeout"
        assert "continues" in out["error"]["message"] and "cancelled" not in out["error"]["message"]
        repair = out["error"]["repair"]
        assert repair["next_step"] == "poll_job_status" and repair["tool"] == "amicus_job_status"
        assert repair["arguments"] == {"job_id": job_id, "workspace_root": str(tmp_path)}
        assert "async" in repair["alternative"] and "idempotency_key" in repair["alternative"]
        assert out["error"]["retry_after_ms"] is not None
        assert store.status(str(tmp_path), job_id)["status"] == "running"
    finally:
        store.cancel(str(tmp_path), job_id)


def _aged(store, elapsed_ms):
    """store.status with the job's age moved: the real snapshot, with a stale hint pinned
    over it, so a site that echoes the record instead of recomputing the hint is caught."""
    real = store.status

    def status(cwd, job_id):
        snap = real(cwd, job_id)
        return {**snap, "elapsed_ms": elapsed_ms, "poll_after_ms": 10000}

    return status


async def test_keyed_timeout_retry_follows_the_grown_poll_hint(tmp_path, monkeypatch):
    # The keyed wait's backoff must match amicus_job_status's own hint (#95).
    store = lifecycle.job_store(_settings(tmp_path))
    monkeypatch.setattr(lifecycle, "worker_cmd", _sleeping_worker_cmd(30))
    spec = _spec(str(tmp_path), tool="amicus_consult_async", timeout_seconds=1800)
    job_id = (await _start(store, spec, None))["job_id"]
    try:
        rec = _aged(store, 240_000)(str(tmp_path), job_id)
        out = lifecycle._keyed_timeout(
            rec, str(tmp_path), job_id, 1, meta_for(spec), fakeplugin.make_plugin()
        )
        assert out["error"]["code"] == "timeout" and out["error"]["retry_after_ms"] == 30000
    finally:
        store.cancel(str(tmp_path), job_id)


async def test_a_replayed_running_handle_carries_the_grown_poll_hint(tmp_path, monkeypatch):
    store = lifecycle.job_store(_settings(tmp_path))
    monkeypatch.setattr(lifecycle, "worker_cmd", _sleeping_worker_cmd(30))
    spec = _spec(str(tmp_path), tool="amicus_consult_async", timeout_seconds=1800)
    first = await _start(store, spec, "p95")
    try:
        monkeypatch.setattr(store, "status", _aged(store, 240_000))
        again = await _start(store, spec, "p95")
        assert again["job_id"] == first["job_id"] and again["meta"]["idempotency_replayed"]
        assert again["status"] == "running" and again["poll_after_ms"] == 30000
    finally:
        store.cancel(str(tmp_path), first["job_id"])


async def test_unkeyed_await_timeout_still_cancels(tmp_path, monkeypatch):
    """The control for the test above: the same wait, unkeyed, cancels and says so."""
    store = lifecycle.job_store(_settings(tmp_path))
    monkeypatch.setattr(lifecycle, "SYNC_AWAIT_GRACE_S", 0.05)
    monkeypatch.setattr(lifecycle, "SYNC_POLL_INTERVAL_S", 0.01)
    monkeypatch.setattr(lifecycle, "worker_cmd", _sleeping_worker_cmd())
    spec = _spec(str(tmp_path), timeout_seconds=1)
    out = await _run_keyed(store, spec, None, timeout=1)
    assert out["error"]["code"] == "timeout" and "cancelled" in out["error"]["message"]
    assert out["error"]["repair"]["next_step"] != "poll_job_status"
    assert store.status(str(tmp_path), out["meta"]["job_id"])["status"] == "cancelled"


async def test_keyed_cancellation_leaves_the_job_running(tmp_path, monkeypatch):
    store = lifecycle.job_store(_settings(tmp_path))
    monkeypatch.setattr(lifecycle, "SYNC_POLL_INTERVAL_S", 0.01)
    job_id, _ = store.start(
        _sleeping_worker_cmd(), str(tmp_path), kind="consult", extra={"result_format": 1}
    )
    try:
        task = asyncio.create_task(
            lifecycle.await_job_result(
                store,
                str(tmp_path),
                job_id,
                "consult",
                Meta(),
                "summary",
                60,
                None,
                fakeplugin.make_plugin(),
                keyed=True,
            )
        )
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.sleep(0.05)
        assert store.status(str(tmp_path), job_id)["status"] == "running"
    finally:
        store.cancel(str(tmp_path), job_id)


async def test_keyed_cancellation_during_task_map_record_leaves_the_job_running(
    tmp_path, monkeypatch
):
    """The keyed twin of test_cancellation_during_task_map_record_still_cancels_the_job: a
    tasked KEYED call's job survives tasks/cancel and stays recoverable (ADR 0020)."""
    store = lifecycle.job_store(_settings(tmp_path))
    monkeypatch.setattr(lifecycle, "worker_cmd", _sleeping_worker_cmd())
    monkeypatch.setattr(lifecycle, "current_task_id", lambda: "task-keyed")
    entered = threading.Event()
    release = threading.Event()
    recorded: list[tuple[str, str]] = []

    class _BlockingMap:
        def record(self, task_id, job_id):
            recorded.append((task_id, job_id))
            entered.set()
            release.wait(5)

    spec = _spec(str(tmp_path))
    task = asyncio.create_task(_run_keyed(store, spec, "s10", task_map=_BlockingMap()))
    deadline = time.monotonic() + 5
    while not entered.is_set():
        assert time.monotonic() < deadline
        await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    release.set()
    jobs = store.list_jobs(str(tmp_path))
    assert len(jobs) == 1
    job_id = jobs[0]["job_id"]
    try:
        await asyncio.sleep(0.1)
        assert store.status(str(tmp_path), job_id)["status"] == "running"
        assert recorded == [("task-keyed", job_id)]
    finally:
        store.cancel(str(tmp_path), job_id)


async def test_keyed_run_sync_records_the_task_id_on_a_replay_too(tmp_path, monkeypatch):
    """A second tasked waiter replaying the key is a new task naming the same job; the
    map records it so amicus_job_list(task_id=...) recovers the job from either task."""
    store = lifecycle.job_store(_settings(tmp_path))
    monkeypatch.setattr(lifecycle, "SYNC_POLL_INTERVAL_S", 0.01)
    monkeypatch.setattr(lifecycle, "worker_cmd", _fake_worker_cmd(_success(str(tmp_path))))
    task_map = TaskJobMap(tmp_path / "tasks.json")
    spec = _spec(str(tmp_path))
    monkeypatch.setattr(lifecycle, "current_task_id", lambda: "task-1")
    first = await _run_keyed(store, spec, "s11", task_map=task_map)
    monkeypatch.setattr(lifecycle, "current_task_id", lambda: "task-2")
    again = await _run_keyed(store, spec, "s11", task_map=task_map)
    job_id = first["meta"]["job_id"]
    assert again["meta"]["idempotency_replayed"] is True and again["meta"]["task_id"] == "task-2"
    assert task_map.entries() == {"task-1": job_id, "task-2": job_id}


@pytest.mark.parametrize("lose_at", ["status", "result_payload"])
async def test_replayed_job_whose_record_vanishes_is_unavailable_not_internal(
    tmp_path, monkeypatch, lose_at
):
    """A replay accepted by the index can still race consumption or eviction while it is
    awaited. That is the same fact start_async reports for an already-evicted key, so it
    carries the same code, not a generic internal_error."""
    store = lifecycle.job_store(_settings(tmp_path))
    monkeypatch.setattr(lifecycle, "SYNC_POLL_INTERVAL_S", 0.01)
    monkeypatch.setattr(lifecycle, "worker_cmd", _fake_worker_cmd(_success(str(tmp_path))))
    spec = _spec(str(tmp_path))
    first = await _run_keyed(store, spec, "s12")
    job_id = first["meta"]["job_id"]
    monkeypatch.setattr(
        store, "start_idempotent", lambda *a, **kw: {"kind": "replay", "job_id": job_id}
    )
    if lose_at == "status":
        # The replay's own status read (the snapshot) still sees the record; the awaited
        # read that follows does not.
        real_status = store.status
        reads: list[int] = []

        def racing_status(cwd, jid):
            reads.append(1)
            return real_status(cwd, jid) if len(reads) == 1 else None

        monkeypatch.setattr(store, "status", racing_status)
    else:
        monkeypatch.setattr(store, "result_payload", lambda cwd, jid: (None, None))
    out = await _run_keyed(store, spec, "s12")
    assert out["ok"] is False and out["error"]["code"] == "idempotency_result_unavailable"
    assert out["error"]["repair"]["next_step"] == "use_new_idempotency_key"
    assert out["error"]["repair"]["tool"] == "amicus_consult"
    assert out["meta"]["idempotency_replayed"] is True  # unpaid, whichever read lost the race


async def test_created_keyed_job_whose_record_vanishes_stays_an_internal_error(
    tmp_path, monkeypatch
):
    """The control: a job THIS call spawned that vanishes is a lifecycle fault, not a
    dedup outcome."""
    store = lifecycle.job_store(_settings(tmp_path))
    monkeypatch.setattr(lifecycle, "SYNC_POLL_INTERVAL_S", 0.01)
    monkeypatch.setattr(lifecycle, "worker_cmd", _fake_worker_cmd(_success(str(tmp_path))))
    real_start_idempotent = store.start_idempotent

    def create_then_lose(*a, **kw):
        outcome = real_start_idempotent(*a, **kw)
        monkeypatch.setattr(store, "status", lambda cwd, jid: None)
        return outcome

    monkeypatch.setattr(store, "start_idempotent", create_then_lose)
    out = await _run_keyed(store, _spec(str(tmp_path)), "s13")
    assert out["ok"] is False and out["error"]["code"] == "internal_error"
    assert "disappeared" in out["error"]["message"]


async def test_keyed_timeout_is_temporary_even_when_the_backend_says_timeout_is_not(
    tmp_path, monkeypatch
):
    """Claude's own `timeout` rule is non-temporary, and make_error drops retry_after_ms on a
    non-temporary error. The keyed wait's timeout is about a run that is still going, so it
    is temporary whatever the backend's rule says, and the poll hint survives."""
    from amicus.sdk.conventions.envelope import RepairRule

    plugin = fakeplugin.make_plugin(
        repair_overrides={"timeout": RepairRule("start_new_job", None, False, "gone")}
    )
    store = lifecycle.job_store(_settings(tmp_path))
    monkeypatch.setattr(lifecycle, "SYNC_AWAIT_GRACE_S", 0.05)
    monkeypatch.setattr(lifecycle, "SYNC_POLL_INTERVAL_S", 0.01)
    monkeypatch.setattr(lifecycle, "worker_cmd", _sleeping_worker_cmd())
    spec = _spec(str(tmp_path), timeout_seconds=1)
    out = await lifecycle.run_sync(
        store,
        spec,
        meta_for(spec),
        plugin,
        timeout=1,
        detail="summary",
        ctx=None,
        idempotency_key="s14",
    )
    try:
        assert out["error"]["code"] == "timeout" and out["error"]["temporary"] is True
        assert out["error"]["retry_after_ms"] is not None
        assert out["error"]["repair"]["next_step"] == "poll_job_status"
        # The control: the same plugin's unkeyed timeout follows its own rule.
        unkeyed = await lifecycle.run_sync(
            store,
            _spec(str(tmp_path), timeout_seconds=1),
            meta_for(spec),
            plugin,
            timeout=1,
            detail="summary",
            ctx=None,
        )
        assert unkeyed["error"]["code"] == "timeout" and unkeyed["error"]["temporary"] is False
        assert unkeyed["error"]["repair"]["next_step"] == "start_new_job"
    finally:
        store.cancel(str(tmp_path), out["meta"]["job_id"])


async def test_keyed_timeout_is_temporary_under_the_default_table(tmp_path, monkeypatch):
    """Same as above, with the default table (no repair_overrides): the keyed wait's timeout
    is temporary because the run is still going, whatever the default rule says about an
    unkeyed timeout."""
    plugin = fakeplugin.make_plugin()
    store = lifecycle.job_store(_settings(tmp_path))
    monkeypatch.setattr(lifecycle, "SYNC_AWAIT_GRACE_S", 0.05)
    monkeypatch.setattr(lifecycle, "SYNC_POLL_INTERVAL_S", 0.01)
    monkeypatch.setattr(lifecycle, "worker_cmd", _sleeping_worker_cmd())
    spec = _spec(str(tmp_path), timeout_seconds=1)
    out = await lifecycle.run_sync(
        store,
        spec,
        meta_for(spec),
        plugin,
        timeout=1,
        detail="summary",
        ctx=None,
        idempotency_key="s14b",
    )
    try:
        assert out["error"]["code"] == "timeout" and out["error"]["temporary"] is True
        assert out["error"]["retry_after_ms"] is not None
        assert out["error"]["repair"]["next_step"] == "poll_job_status"
        # The control: the same plugin's unkeyed timeout follows its own rule.
        unkeyed = await lifecycle.run_sync(
            store,
            _spec(str(tmp_path), timeout_seconds=1),
            meta_for(spec),
            plugin,
            timeout=1,
            detail="summary",
            ctx=None,
        )
        assert unkeyed["error"]["code"] == "timeout" and unkeyed["error"]["temporary"] is False
        assert unkeyed["error"]["repair"]["next_step"] == "start_new_job"
    finally:
        store.cancel(str(tmp_path), out["meta"]["job_id"])


async def test_keyed_start_cancelled_mid_thread_still_records_its_task(tmp_path, monkeypatch):
    """A cancellation that lands while start_idempotent is still in its thread cannot stop
    the thread from publishing the job. The job is left running (it is keyed), and the
    task id is recorded once the thread reports the job, so amicus_job_list(task_id=...)
    still recovers it (ADR 0020)."""
    store = lifecycle.job_store(_settings(tmp_path))
    monkeypatch.setattr(lifecycle, "worker_cmd", _sleeping_worker_cmd())
    monkeypatch.setattr(lifecycle, "current_task_id", lambda: "task-late")
    task_map = TaskJobMap(tmp_path / "tasks.json")
    entered = threading.Event()
    finished = threading.Event()
    real_start_idempotent = store.start_idempotent

    def slow_start_idempotent(*args, **kwargs):
        entered.set()
        time.sleep(0.3)
        try:
            return real_start_idempotent(*args, **kwargs)
        finally:
            finished.set()

    monkeypatch.setattr(store, "start_idempotent", slow_start_idempotent)
    spec = _spec(str(tmp_path))
    task = asyncio.create_task(_run_keyed(store, spec, "s15", task_map=task_map))
    while not entered.is_set():
        await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    deadline = time.monotonic() + 5
    while not finished.is_set():
        assert time.monotonic() < deadline
        await asyncio.sleep(0.01)
    jobs = store.list_jobs(str(tmp_path))
    assert len(jobs) == 1
    job_id = jobs[0]["job_id"]
    try:
        deadline = time.monotonic() + 5
        while task_map.job_for("task-late") != job_id:
            assert time.monotonic() < deadline
            await asyncio.sleep(0.02)
        assert store.status(str(tmp_path), job_id)["status"] == "running"
    finally:
        store.cancel(str(tmp_path), job_id)


async def test_keyed_start_cancelled_mid_thread_records_nothing_without_a_task(
    tmp_path, monkeypatch
):
    """The control for the test above: outside a task there is no id to record, and a
    failing thread records nothing either."""
    store = lifecycle.job_store(_settings(tmp_path))
    monkeypatch.setattr(lifecycle, "current_task_id", lambda: "task-none")
    task_map = TaskJobMap(tmp_path / "tasks.json")
    entered = threading.Event()

    def failing_start(*args, **kwargs):
        entered.set()
        time.sleep(0.2)
        raise OSError("spawn failed")

    monkeypatch.setattr(store, "start_idempotent", failing_start)
    task = asyncio.create_task(_run_keyed(store, _spec(str(tmp_path)), "s16", task_map=task_map))
    while not entered.is_set():
        await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.sleep(0.4)
    assert task_map.entries() == {}


@pytest.mark.parametrize("status", ["done", "failed", "cancelled", "timeout"])
def test_every_terminal_status_is_fetched_and_only_running_is_polled(status):
    """`amicus_job_result` returns the stored result for `done` and the terminal error for
    the other three, so fetching is right for all four (#103). The replay test above
    reaches only `done`; this pins the rest, and that the set is complete."""
    from typing import get_args

    from amicus.schemas.results import JobStarted

    statuses = set(get_args(JobStarted.model_fields["status"].annotation))
    assert statuses == {"running", "done", "failed", "cancelled", "timeout"}, (
        "a new handle status needs a follow_up decision"
    )
    args = {"job_id": "j", "workspace_root": "/w"}
    terminal = lifecycle._follow_up(status, args)
    assert (terminal.next_step, terminal.tool) == ("fetch_job_result", "amicus_job_result")
    assert terminal.arguments == args
    running = lifecycle._follow_up("running", args)
    assert (running.next_step, running.tool) == ("poll_job_status", "amicus_job_status")


def test_the_fetch_instruction_never_tells_a_caller_to_poll():
    text = lifecycle.FETCH_FOLLOW_UP
    assert "amicus_job_result" in text and "do not poll" in text
    assert "amicus_job_status" not in text and "result_available" not in text


# --- the per-workspace cap (#244) -----------------------------------------------------


def _capped_store(tmp_path, max_count=1):
    return dataclasses.replace(lifecycle.job_store(_settings(tmp_path)), max_count=max_count)


def _fill_with_an_unreturned_result(store, cwd):
    job_id, _ = store.start(
        _fake_worker_cmd(_success(cwd)),
        cwd,
        kind="consult",
        extra={"result_format": RESULT_FORMAT},
    )
    deadline = time.monotonic() + 5
    while store.status(cwd, job_id)["status"] == "running":
        assert time.monotonic() < deadline
        time.sleep(0.02)
    return job_id


def _assert_cap_reached(out, cwd):
    assert out["ok"] is False and out["error"]["code"] == "job_cap_reached"
    assert out["error"]["temporary"] is True and out["error"]["retry_after_ms"] is None
    assert out["error"]["repair"]["next_step"] == "list_jobs"
    assert out["error"]["repair"]["tool"] == "amicus_job_list"
    assert out["error"]["repair"]["arguments"] == {"workspace_root": cwd}
    assert "AMICUS_JOB_MAX_COUNT is 1" in out["error"]["message"]


@pytest.mark.parametrize("key", [None, "cap-key"])
async def test_a_full_cap_refuses_a_sync_call_before_spawning(tmp_path, monkeypatch, key):
    store = _capped_store(tmp_path)
    cwd = str(tmp_path)
    held = _fill_with_an_unreturned_result(store, cwd)
    spawned = []
    monkeypatch.setattr(lifecycle, "worker_cmd", lambda jd: spawned.append(jd) or ["false"])
    out = await _run_keyed(store, _spec(cwd), key)
    _assert_cap_reached(out, cwd)
    assert spawned == []
    assert [j["job_id"] for j in store.list_jobs(cwd)] == [held]


@pytest.mark.parametrize("key", [None, "cap-key"])
async def test_a_full_cap_refuses_an_async_start_before_spawning(tmp_path, monkeypatch, key):
    store = _capped_store(tmp_path)
    cwd = str(tmp_path)
    held = _fill_with_an_unreturned_result(store, cwd)
    spawned = []
    monkeypatch.setattr(lifecycle, "worker_cmd", lambda jd: spawned.append(jd) or ["false"])
    out = await _start(store, _spec(cwd, tool="amicus_consult_async", timeout_seconds=1800), key)
    _assert_cap_reached(out, cwd)
    assert spawned == []
    assert [j["job_id"] for j in store.list_jobs(cwd)] == [held]


async def test_a_sync_call_returns_its_result_once_so_the_cap_can_evict_it(tmp_path, monkeypatch):
    store = _capped_store(tmp_path)
    cwd = str(tmp_path)
    monkeypatch.setattr(lifecycle, "worker_cmd", _fake_worker_cmd(_success(cwd)))
    first = await _run_keyed(store, _spec(cwd), None)
    assert first["ok"] is True
    meta = store._read_meta(store._job_dir(cwd, first["meta"]["job_id"]))
    assert isinstance(meta["delivered_epoch"], float)
    second = await _run_keyed(store, _spec(cwd), None)
    assert second["ok"] is True
    assert store.status(cwd, first["meta"]["job_id"]) is None


async def test_a_stored_result_that_does_not_validate_is_not_marked_returned(tmp_path, monkeypatch):
    # Only a validated delivery stamps the record: a done result amicus could not hand
    # back stays protected from the cap, so a fixed server can still deliver it.
    store = lifecycle.job_store(_settings(tmp_path))
    cwd = str(tmp_path)
    monkeypatch.setattr(lifecycle, "worker_cmd", _fake_worker_cmd({"ok": True, "bogus": 1}))
    out = await _run_keyed(store, _spec(cwd), None)
    assert out["ok"] is False
    job_id = out["meta"]["job_id"]
    assert store.status(cwd, job_id)["status"] == "done"
    assert store._read_meta(store._job_dir(cwd, job_id))["delivered_epoch"] is None


async def test_a_failed_delivery_stamp_does_not_fail_the_delivery(tmp_path, monkeypatch):
    store = lifecycle.job_store(_settings(tmp_path))
    cwd = str(tmp_path)
    monkeypatch.setattr(lifecycle, "worker_cmd", _fake_worker_cmd(_success(cwd)))

    def fail(*_a, **_k):
        raise OSError("disk full")

    monkeypatch.setattr(store, "mark_delivered", fail)
    out = await _run_keyed(store, _spec(cwd), None)
    assert out["ok"] is True and out["summary"] == "Looks fine"


def _deny_result_read(monkeypatch, jd):
    """#280: result.json is present but cannot be opened. Returns a restore callable,
    used instead of monkeypatch.undo() so no other patch is reverted with it."""
    real_read_text = Path.read_text

    def denied(self, *args, **kwargs):
        if self == jd / "result.json":
            raise PermissionError("result read denied")
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", denied)
    return lambda: monkeypatch.setattr(Path, "read_text", real_read_text)


async def test_unreadable_result_is_a_temporary_error_naming_the_job(tmp_path, monkeypatch):
    """#280: the sync wait meets a finished worker whose result it cannot read. It must not
    say failed (whose repair pays again): the job is left as it is and the envelope names
    the free fetch, which delivers the result once the file reads back."""
    store = lifecycle.job_store(_settings(tmp_path))
    monkeypatch.setattr(lifecycle, "SYNC_POLL_INTERVAL_S", 0.01)
    cwd = str(tmp_path)
    job_id, _ = store.start(
        _fake_worker_cmd(_success(cwd)), cwd, kind="consult", extra={"result_format": RESULT_FORMAT}
    )
    restore = _deny_result_read(monkeypatch, store._job_dir(cwd, job_id))
    args = (store, cwd, job_id, "consult", Meta(), "summary", 10, None, fakeplugin.make_plugin())
    out = await lifecycle.await_job_result(*args)
    err = out["error"]
    assert out["ok"] is False and err["code"] == "internal_error"
    assert err["temporary"] is True and err["retry_after_ms"] == 1000
    assert err["repair"]["next_step"] == "fetch_job_result"
    assert err["repair"]["tool"] == "amicus_job_result"
    assert err["repair"]["arguments"] == {
        "job_id": job_id,
        "workspace_root": cwd,
        "detail": "summary",
    }
    assert out["meta"]["job_id"] == job_id
    assert "not failed" in err["message"] and "do not start a new job" in err["message"]
    assert cwd not in err["message"], "the path never leaves the store (rule 18)"
    meta = json.loads((store._job_dir(cwd, job_id) / "meta.json").read_text())
    assert meta["terminal_status"] is None and meta["completed_epoch"] is None
    restore()
    again = await lifecycle.await_job_result(*args)
    assert again["ok"] is True and again["summary"] == "Looks fine"


def test_a_job_dir_names_the_capture_root_its_store_reaps(tmp_path):
    # The worker derives the capture root from its job dir (<root>/<ws>/<id>); that must
    # be the area the store's cleanup guard allows.
    settings = _settings(tmp_path)
    store = lifecycle.job_store(settings)
    jd = store._job_dir(str(tmp_path / "ws"), "0" * 32)
    assert lifecycle.capture_root(jd.parent.parent) == store.extra_cleanup_areas[0][0]


async def test_a_closed_progress_reporter_starts_no_report():
    sent: list[float] = []

    class Ctx:
        async def report_progress(self, progress, total=None, message=None):
            sent.append(progress)

    reporter = lifecycle.ProgressReporter(Ctx())
    await reporter.close()
    reporter.report(progress=1.0, total=2.0, message="late")
    await asyncio.sleep(0)
    await reporter.close()
    assert sent == []
