"""Tests for the generic disk-backed JobStore in amicus/jobs/store.py.

These run without kimi/git: the spawned command is a tiny python snippet whose
cwd is its own job dir, so writing ``result.json`` there mirrors what the real
worker does.
"""

from __future__ import annotations

import errno
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from amicus.jobs import idempotency
from amicus.jobs.store import DiscardOutcome, JobCapReached, JobStore, ResultUnreadable

# A snippet (run with cwd=job_dir) that writes the final envelope to result.json.
_WRITE_DONE = "import json; open('result.json','w').write(json.dumps({'ok': True, 'tool': 't'}))"


def _store(tmp_path, **kw) -> JobStore:
    opts = {"ttl_seconds": 3600, "max_seconds": 60, "max_count": 50}
    opts.update(kw)
    return JobStore(root=tmp_path / "jobs", **opts)


def _wait_terminal(store: JobStore, cwd: str, job_id: str, timeout: float = 5.0) -> str:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        st = store.status(cwd, job_id)
        assert st is not None
        if st["status"] != "running":
            return st["status"]
        time.sleep(0.02)
    raise AssertionError("job did not terminate in time")


def _factory(code: str):
    return lambda _jd: [sys.executable, "-c", code]


def _raise_oserror(msg: str):
    def _fn(*_a, **_k):
        raise OSError(msg)

    return _fn


# A snippet (run with cwd=job_dir) that creates a throwaway dir under the cleanup
# root, declares it in cleanup.json, then sleeps — mimicking the real worker
# holding a temp worktree open while the job runs.
_DECLARE_AND_SLEEP = (
    "import json, sys, tempfile, time\n"
    "d = tempfile.mkdtemp(prefix=sys.argv[2], dir=sys.argv[1])\n"
    "open('cleanup.json', 'w').write(json.dumps({'paths': [d]}))\n"
    "open(d + '/marker', 'w').write('x')\n"
    "print(d, flush=True)\n"
    "time.sleep(30)\n"
)


def _declare_factory(root: str, prefix: str = "wt-"):
    return lambda _jd: [sys.executable, "-c", _DECLARE_AND_SLEEP, root, prefix]


def _declared_path(store: JobStore, cwd: str, job_id: str) -> str:
    """The external path a _DECLARE_AND_SLEEP job recorded in its manifest."""

    jd = store._job_dir(cwd, job_id)
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        try:
            return json.loads((jd / "cleanup.json").read_text())["paths"][0]
        except (OSError, ValueError, KeyError):
            time.sleep(0.02)
    raise AssertionError("job did not declare a cleanup path in time")


def test_start_status_result_done(tmp_path):
    store = _store(tmp_path)
    cwd = str(tmp_path)
    job_id, started = store.start(_factory(_WRITE_DONE), cwd, kind="delegate")
    assert job_id and started
    assert _wait_terminal(store, cwd, job_id) == "done"
    rec, payload = store.result_payload(cwd, job_id)
    assert rec["status"] == "done"
    assert payload == {"ok": True, "tool": "t"}
    assert rec["result_available"] is True


def test_failed_when_no_result(tmp_path):
    store = _store(tmp_path)
    cwd = str(tmp_path)
    job_id, _ = store.start(_factory("raise SystemExit(1)"), cwd, kind="k")
    assert _wait_terminal(store, cwd, job_id) == "failed"
    rec, payload = store.result_payload(cwd, job_id)
    assert rec["status"] == "failed"
    assert payload is None


def test_cancel_running(tmp_path):
    store = _store(tmp_path)
    cwd = str(tmp_path)
    job_id, _ = store.start(_factory("import time; time.sleep(30)"), cwd, kind="k")
    st = store.cancel(cwd, job_id)
    assert st["status"] == "cancelled"
    # cancelling again returns the terminal record unchanged
    assert store.cancel(cwd, job_id)["status"] == "cancelled"


def test_cancel_removes_declared_external_paths(tmp_path):
    root = tmp_path / "wtroot"
    root.mkdir()
    store = _store(tmp_path, cleanup_root=root, cleanup_prefix="wt-")
    cwd = str(tmp_path)
    job_id, _ = store.start(_declare_factory(str(root)), cwd, kind="delegate")
    wt = Path(_declared_path(store, cwd, job_id))
    assert wt.is_dir()
    st = store.cancel(cwd, job_id)
    assert st["status"] == "cancelled"
    assert not wt.exists()  # the declared worktree dir is gone
    assert st["cleanup_warnings"] == []


def test_cancel_rereads_late_declared_manifest(tmp_path):
    # The worker may declare its worktree only AFTER cancel begins (e.g. it is still
    # creating it). Cancel must re-read the manifest after termination, or the
    # fallback cleanup misses the late path and the worktree still leaks.
    root = tmp_path / "wtroot"
    root.mkdir()
    code = (
        "import json, signal, sys, tempfile, time\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"  # survive the grace
        "time.sleep(0.5)\n"  # declare only after cancel's first manifest read
        "d = tempfile.mkdtemp(prefix=sys.argv[2], dir=sys.argv[1])\n"
        "open(d + '/marker', 'w').write('x')\n"
        "open('cleanup.json', 'w').write(json.dumps({'paths': [d]}))\n"
        "time.sleep(30)\n"
    )
    store = _store(tmp_path, cleanup_root=root, cleanup_prefix="wt-", terminate_grace_seconds=2.0)
    cwd = str(tmp_path)
    factory = lambda _jd: [sys.executable, "-c", code, str(root), "wt-"]  # noqa: E731
    job_id, _ = store.start(factory, cwd, kind="k")
    time.sleep(0.25)  # let the worker install SIG_IGN before we cancel
    st = store.cancel(cwd, job_id)
    assert st["status"] == "cancelled"
    assert list(root.iterdir()) == []  # the late-declared worktree was still cleaned up


def test_timeout_removes_declared_external_paths(tmp_path):
    root = tmp_path / "wtroot"
    root.mkdir()
    store = _store(tmp_path, max_seconds=1, cleanup_root=root, cleanup_prefix="wt-")
    cwd = str(tmp_path)
    job_id, _ = store.start(_declare_factory(str(root)), cwd, kind="k")
    wt = Path(_declared_path(store, cwd, job_id))
    time.sleep(1.2)
    st = store.status(cwd, job_id)
    assert st["status"] == "timeout"
    assert not wt.exists()
    assert st["cleanup_warnings"] == []


def test_terminate_escalates_to_sigkill(tmp_path):
    # A process that ignores SIGTERM must still be force-killed once the grace ends.
    import subprocess

    code = "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(30)"
    proc = subprocess.Popen([sys.executable, "-c", code], start_new_session=True)
    try:
        assert job_store._is_running(proc.pid)
        job_store._terminate_pid_tree(proc.pid, grace_seconds=0.0)  # grace=0 -> escalate now
        assert not job_store._is_running(proc.pid)  # SIGKILL fallback reaped the survivor
    finally:
        job_store._kill_pid_tree(proc.pid)


def test_terminate_pid_tree_none_is_noop():
    job_store._terminate_pid_tree(None, grace_seconds=1.0)  # must not raise


def test_terminate_pid_tree_dead_pid_is_safe():
    # killpg on a long-dead pid raises ProcessLookupError; terminate must absorb it.
    job_store._terminate_pid_tree(2**30, grace_seconds=0.1)  # must not raise


def test_within_cleanup_root_requires_configured_root(tmp_path):
    store = _store(tmp_path)  # cleanup_root is None
    assert store._within_cleanup_root(str(tmp_path / "anything")) is False


def test_cleanup_refuses_path_outside_root(tmp_path):
    root = tmp_path / "wtroot"
    root.mkdir()
    outside = tmp_path / "precious"
    outside.mkdir()
    (outside / "keep").write_text("x")
    store = _store(tmp_path, cleanup_root=root, cleanup_prefix="wt-")
    warnings = store._cleanup_external_paths([str(outside)])
    assert outside.is_dir()  # never touched
    assert any(str(outside) in w for w in warnings)


def test_cleanup_refuses_path_without_prefix(tmp_path):
    root = tmp_path / "wtroot"
    root.mkdir()
    stray = root / "not-a-worktree"
    stray.mkdir()
    store = _store(tmp_path, cleanup_root=root, cleanup_prefix="wt-")
    warnings = store._cleanup_external_paths([str(stray)])
    assert stray.is_dir()
    assert any(str(stray) in w for w in warnings)


def test_cleanup_warns_when_removal_fails(tmp_path, monkeypatch):
    root = tmp_path / "wtroot"
    root.mkdir()
    target = root / "wt-stuck"
    target.mkdir()
    store = _store(tmp_path, cleanup_root=root, cleanup_prefix="wt-")
    monkeypatch.setattr(job_store.shutil, "rmtree", lambda *a, **k: None)  # removal no-ops
    warnings = store._cleanup_external_paths([str(target)])
    assert target.is_dir()
    assert any(str(target) in w for w in warnings)


def test_cancel_surfaces_cleanup_warning(tmp_path, monkeypatch):
    root = tmp_path / "wtroot"
    root.mkdir()
    store = _store(tmp_path, cleanup_root=root, cleanup_prefix="wt-")
    cwd = str(tmp_path)
    job_id, _ = store.start(_declare_factory(str(root)), cwd, kind="k")
    wt = _declared_path(store, cwd, job_id)
    monkeypatch.setattr(job_store.shutil, "rmtree", lambda *a, **k: None)  # removal fails
    st = store.cancel(cwd, job_id)
    assert st["status"] == "cancelled"
    assert any(wt in w for w in st["cleanup_warnings"])  # leak named in the result


def test_cancel_preserves_result_completed_during_grace(tmp_path, monkeypatch):
    # If the worker finishes on its own during the grace window, cancel must NOT
    # mask the completed result as "cancelled".
    store = _store(tmp_path)
    cwd = str(tmp_path)
    job_id, _ = store.start(_factory("import time; time.sleep(30)"), cwd, kind="k")
    jd = store._job_dir(cwd, job_id)

    def fake_terminate(pid, grace_seconds, **kwargs):
        # Simulate the worker completing (writing result.json) before we kill it.
        (jd / "result.json").write_text('{"ok": true, "tool": "t"}')
        job_store._kill_pid_tree(pid)

    monkeypatch.setattr(job_store, "_terminate_pid_tree", fake_terminate)
    st = store.cancel(cwd, job_id)
    assert st["status"] == "done"  # completed result preserved, not overwritten
    assert st["result_available"] is True


def test_cancel_returns_none_if_record_removed_during_grace(tmp_path, monkeypatch):
    # If the record is consumed/deleted during the grace window, cancel must not
    # crash writing meta into a removed job dir.
    store = _store(tmp_path)
    cwd = str(tmp_path)
    job_id, _ = store.start(_factory("import time; time.sleep(30)"), cwd, kind="k")
    jd = store._job_dir(cwd, job_id)

    def fake_terminate(pid, grace_seconds, **kwargs):
        job_store._kill_pid_tree(pid)
        store._rmtree(jd)  # record removed mid-cancel

    monkeypatch.setattr(job_store, "_terminate_pid_tree", fake_terminate)
    assert store.cancel(cwd, job_id) is None


def test_within_cleanup_root_refuses_on_resolve_error(tmp_path, monkeypatch):
    root = tmp_path / "wtroot"
    root.mkdir()
    store = _store(tmp_path, cleanup_root=root, cleanup_prefix="wt-")

    def boom(self, *a, **k):
        raise OSError("symlink loop")

    monkeypatch.setattr(job_store.Path, "resolve", boom)
    assert store._within_cleanup_root(str(root / "wt-x")) is False  # refuse, do not raise


def test_cleanup_noop_without_cleanup_root(tmp_path):
    target = tmp_path / "wt-orphan"
    target.mkdir()
    store = _store(tmp_path)  # no cleanup_root configured
    warnings = store._cleanup_external_paths([str(target)])
    assert target.is_dir()  # nothing removed
    assert warnings == []


def test_result_payload_is_read_only(tmp_path):
    # #306: reading never deletes — destruction is the separate, explicit discard.
    store = _store(tmp_path)
    cwd = str(tmp_path)
    job_id, _ = store.start(_factory(_WRITE_DONE), cwd, kind="k")
    assert _wait_terminal(store, cwd, job_id) == "done"
    _, payload = store.result_payload(cwd, job_id)
    assert payload == {"ok": True, "tool": "t"}
    assert store.status(cwd, job_id) is not None


def test_discard_deletes_done_record_once(tmp_path):
    store = _store(tmp_path)
    cwd = str(tmp_path)
    job_id, _ = store.start(_factory(_WRITE_DONE), cwd, kind="k")
    assert _wait_terminal(store, cwd, job_id) == "done"
    assert store.discard(cwd, job_id) is DiscardOutcome.REMOVED
    assert store.status(cwd, job_id) is None
    # one-winner: a second discard finds nothing to remove
    assert store.discard(cwd, job_id) is DiscardOutcome.MISSING


def test_discard_nondone_keeps_record(tmp_path):
    store = _store(tmp_path)
    cwd = str(tmp_path)
    job_id, _ = store.start(_factory("import time; time.sleep(30)"), cwd, kind="k")
    store.cancel(cwd, job_id)
    assert store.discard(cwd, job_id) is DiscardOutcome.STATE_CHANGED
    # not deleted (non-done)
    assert store.status(cwd, job_id) is not None


def test_discard_running_keeps_record(tmp_path):
    store = _store(tmp_path)
    cwd = str(tmp_path)
    job_id, _ = store.start(_factory("import time; time.sleep(30)"), cwd, kind="k")
    try:
        assert store.discard(cwd, job_id) is DiscardOutcome.STATE_CHANGED
        assert store.status(cwd, job_id)["status"] == "running"
    finally:
        store.cancel(cwd, job_id)


def _cancelled_job(store: JobStore, cwd: str) -> str:
    job_id, _ = store.start(_factory("import time; time.sleep(30)"), cwd, kind="k")
    assert store.cancel(cwd, job_id)["status"] == "cancelled"
    return job_id


def _timed_out_job(store: JobStore, cwd: str) -> str:
    job_id, _ = store.start(_factory("import time; time.sleep(30)"), cwd, kind="k")
    jd = store._job_dir(cwd, job_id)
    meta = json.loads((jd / "meta.json").read_text())
    meta["deadline_epoch"] = 0
    (jd / "meta.json").write_text(json.dumps(meta))
    assert store.status(cwd, job_id)["status"] == "timeout"
    return job_id


def _failed_job(store: JobStore, cwd: str) -> str:
    job_id, _ = store.start(_factory("raise SystemExit(1)"), cwd, kind="k")
    assert _wait_terminal(store, cwd, job_id) == "failed"
    return job_id


_TERMINAL_ERROR_JOBS = {
    "cancelled": _cancelled_job,
    "timeout": _timed_out_job,
    "failed": _failed_job,
}


@pytest.mark.parametrize("state", sorted(_TERMINAL_ERROR_JOBS))
def test_discard_deletes_a_terminal_error_record_in_the_named_state(tmp_path, state):
    # #126: a failed, cancelled or timed-out record can be deleted, but only by naming the
    # state the caller read, so the store deletes nothing that changed since.
    store = _store(tmp_path)
    cwd = str(tmp_path)
    job_id = _TERMINAL_ERROR_JOBS[state](store, cwd)
    assert store.discard(cwd, job_id) is DiscardOutcome.STATE_CHANGED  # default: done only
    assert store.status(cwd, job_id)["status"] == state
    assert store.discard(cwd, job_id, expected=state) is DiscardOutcome.REMOVED
    assert store.status(cwd, job_id) is None
    assert store.discard(cwd, job_id, expected=state) is DiscardOutcome.MISSING


def test_discard_never_deletes_a_failed_record_that_turned_done(tmp_path):
    # `failed` is derived on every read, never stamped: a result.json that appears later
    # turns the record done. A caller that read `failed` must not delete that result (#126).
    store = _store(tmp_path)
    cwd = str(tmp_path)
    job_id = _failed_job(store, cwd)
    jd = store._job_dir(cwd, job_id)
    (jd / "result.json").write_text(json.dumps({"ok": True, "tool": "t"}))
    assert store.discard(cwd, job_id, expected="failed") is DiscardOutcome.STATE_CHANGED
    _assert_still_done(store, cwd, job_id)


def _disown(store: JobStore, cwd: str, job_id: str) -> Path:
    """Make the record look started by an earlier server process, as after a restart."""
    jd = store._job_dir(cwd, job_id)
    meta = json.loads((jd / "meta.json").read_text())
    meta["owner"] = "an-earlier-process"
    (jd / "meta.json").write_text(json.dumps(meta))
    return jd


def test_discard_keeps_a_failed_record_whose_worker_may_still_run(tmp_path):
    # An unowned record with no worker.lock reads as failed, but its worker cannot be
    # proved gone: it may still write result.json. So `failed` is not final, and the
    # discard keeps it (#126).
    store = _store(tmp_path)
    cwd = str(tmp_path)
    job_id = _failed_job(store, cwd)
    jd = _disown(store, cwd, job_id)
    assert not (jd / "worker.lock").exists(), "control: the lock is indeterminate"
    assert store.status(cwd, job_id)["status"] == "failed"
    assert store.discard(cwd, job_id, expected="failed") is DiscardOutcome.STATE_CHANGED
    assert store.status(cwd, job_id)["status"] == "failed"


def test_discard_deletes_an_unowned_failed_record_whose_worker_is_gone(tmp_path):
    # After a restart the worker is not our child: a free lock and a dead PID prove it gone.
    store = _store(tmp_path)
    cwd = str(tmp_path)
    job_id = _failed_job(store, cwd)
    jd = _disown(store, cwd, job_id)
    (jd / "worker.lock").touch()
    assert store.discard(cwd, job_id, expected="failed") is DiscardOutcome.REMOVED
    assert store.status(cwd, job_id) is None


def test_discard_keeps_an_unowned_failed_record_whose_pid_is_alive(tmp_path):
    # A free lock alone is not proof: a worker that could not take its lock runs without
    # it, reading as failed while it may still write result.json (#126 review).
    store = _store(tmp_path)
    cwd = str(tmp_path)
    job_id = _failed_job(store, cwd)
    jd = _disown(store, cwd, job_id)
    (jd / "worker.lock").touch()
    meta = json.loads((jd / "meta.json").read_text())
    meta["pid"] = os.getpid()  # alive, and never signalled: the record reads as failed
    (jd / "meta.json").write_text(json.dumps(meta))
    assert store.status(cwd, job_id)["status"] == "failed", "control: it reads as failed"
    assert store.discard(cwd, job_id, expected="failed") is DiscardOutcome.STATE_CHANGED
    assert store.status(cwd, job_id)["status"] == "failed"


def test_discard_rereads_a_failed_record_once_its_worker_is_proved_gone(tmp_path, monkeypatch):
    # A worker running without its lock can write result.json and exit after the discard
    # read `failed` but before it proved the worker gone. Only once the worker is gone can no
    # result appear, so the state is read again then, and the result is kept (PR #238 review).
    store = _store(tmp_path)
    cwd = str(tmp_path)
    job_id = _failed_job(store, cwd)
    jd = store._job_dir(cwd, job_id)
    real_gone = JobStore._worker_gone

    def result_lands_while_proving(self, path, meta):
        (path / "result.json").write_text(json.dumps({"ok": True, "tool": "t"}))
        return real_gone(self, path, meta)

    monkeypatch.setattr(JobStore, "_worker_gone", result_lands_while_proving)
    assert store.discard(cwd, job_id, expected="failed") is DiscardOutcome.STATE_CHANGED
    monkeypatch.undo()
    assert (jd / "result.json").exists(), "control: the result landed mid-discard"
    _assert_still_done(store, cwd, job_id)


# Every pid a store read must treat as no pid: not a positive int, or past the C int range
# os.kill and os.waitpid accept (#239).
_INVALID_PIDS = [None, 0, -1, "123", 1.5, True, 2**31, 10**100]


@pytest.mark.parametrize("owned", [True, False])
@pytest.mark.parametrize("pid", _INVALID_PIDS)
def test_discard_keeps_a_failed_record_whose_pid_cannot_be_checked(tmp_path, owned, pid):
    # meta.json is not validated on read, so a pid that is not a positive int proves
    # nothing about the worker and must never count as its exit (PR #238 review).
    store = _store(tmp_path)
    cwd = str(tmp_path)
    job_id = _failed_job(store, cwd)
    jd = _disown(store, cwd, job_id) if not owned else store._job_dir(cwd, job_id)
    (jd / "worker.lock").touch()
    meta = json.loads((jd / "meta.json").read_text())
    meta["pid"] = pid
    (jd / "meta.json").write_text(json.dumps(meta))
    assert store.status(cwd, job_id)["status"] == "failed", "control: it reads as failed"
    assert store.discard(cwd, job_id, expected="failed") is DiscardOutcome.STATE_CHANGED
    assert store.status(cwd, job_id)["status"] == "failed"


@pytest.mark.parametrize("pid", _INVALID_PIDS)
def test_an_owned_record_with_an_invalid_pid_reads_as_no_pid(tmp_path, monkeypatch, pid):
    # An owned record's pid went straight to os.waitpid: "123" and 1.5 raised TypeError,
    # an out-of-range int raised OverflowError, and -1 waited on ANY child of the server,
    # reporting the job running while reaping an unrelated child's exit (#239).
    from amicus.jobs import store as job_store

    store = _store(tmp_path)
    cwd = str(tmp_path)
    job_id = _failed_job(store, cwd)
    jd = store._job_dir(cwd, job_id)
    meta = json.loads((jd / "meta.json").read_text())
    assert store._owned(meta), "control: this process owns the record"
    meta["pid"] = pid
    meta["completed_epoch"] = None
    meta.pop("terminal_status", None)
    (jd / "meta.json").write_text(json.dumps(meta))
    probed: list[object] = []
    wait, kill = os.waitpid, os.kill
    # `job_store.os` is the global module, so a supervisor thread an earlier test left
    # polling its own worker (#658) calls the patched waitpid too; count only this
    # thread's calls, or that worker's pid fails the assertion below (#668).
    me = threading.get_ident()

    def record(pid: object) -> None:
        if threading.get_ident() == me:
            probed.append(pid)

    monkeypatch.setattr(job_store.os, "waitpid", lambda p, o: record(p) or wait(p, o))
    monkeypatch.setattr(job_store.os, "kill", lambda p, s: record(p) or kill(p, s))
    assert store.status(cwd, job_id)["status"] == "failed"
    assert store.result_payload(cwd, job_id) == (store.status(cwd, job_id), None)
    assert [j["job_id"] for j in store.list_jobs(cwd)] == [job_id]
    assert store.cancel(cwd, job_id)["status"] == "failed"
    assert probed == [], "an invalid pid is never handed to the OS"


def test_the_largest_valid_pid_is_probed_without_overflow(tmp_path):
    # The bound is the C int range os.kill and os.waitpid parse: its top value must reach
    # the OS (which reports no such process), and one past it must not (#239).
    from amicus.jobs import store as job_store

    assert job_store._meta_pid({"pid": 2**31 - 1}) == 2**31 - 1
    assert job_store._meta_pid({"pid": 2**31}) is None
    assert job_store._is_running(2**31 - 1) is False
    with pytest.raises(OverflowError):
        os.kill(2**31, 0)


def test_discard_never_holds_the_worker_lock(tmp_path, monkeypatch):
    # A held worker.lock is how every reader, in any process, tells a live worker from a
    # reused PID. A discard that held it would make another server process read a dead,
    # overdue job as running and signal its PID, so it only ever probes the lock (#126).
    from amicus.jobs import store as job_store

    store = _store(tmp_path)
    cwd = str(tmp_path)
    job_id = _failed_job(store, cwd)
    jd = _disown(store, cwd, job_id)
    (jd / "worker.lock").touch()
    seen: list[bool | None] = []
    real_rmtree = JobStore._rmtree

    def observing(path):
        seen.append(job_store._worker_lock_held(path / "worker.lock"))
        real_rmtree(path)

    monkeypatch.setattr(JobStore, "_rmtree", staticmethod(observing))
    assert store.discard(cwd, job_id, expected="failed") is DiscardOutcome.REMOVED
    assert seen == [False]


@pytest.mark.parametrize("expected", ["running", "bogus", ""])
def test_discard_refuses_a_non_terminal_expected_state(tmp_path, expected):
    store = _store(tmp_path)
    with pytest.raises(ValueError, match="terminal"):
        store.discard(str(tmp_path), "0" * 32, expected=expected)


def test_discard_verification_error_reports_failure(tmp_path, monkeypatch):
    # The stat probe can raise (EACCES on 3.11) or, since Python 3.14, exists()
    # would silently return False for the same inaccessible-but-present path.
    # discard must verify via stat and report DELETE_FAILED on any stat error —
    # never claim a removal it could not verify.
    store = _store(tmp_path)
    cwd = str(tmp_path)
    job_id, _ = store.start(_factory(_WRITE_DONE), cwd, kind="k")
    assert _wait_terminal(store, cwd, job_id) == "done"
    monkeypatch.setattr(JobStore, "_rmtree", staticmethod(lambda jd: None))
    real_stat = Path.stat

    def denied(self, *args, **kwargs):
        if self.name == job_id:
            raise PermissionError("stat denied")
        return real_stat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", denied)
    assert store.discard(cwd, job_id) is DiscardOutcome.DELETE_FAILED
    monkeypatch.undo()
    assert store.status(cwd, job_id) is not None


def test_discard_reports_failed_removal(tmp_path, monkeypatch):
    # _rmtree is best-effort; discard must not claim success when the record
    # survived the attempt (REMOVED is what lets the server promise the delete
    # actually happened).
    store = _store(tmp_path)
    cwd = str(tmp_path)
    job_id, _ = store.start(_factory(_WRITE_DONE), cwd, kind="k")
    assert _wait_terminal(store, cwd, job_id) == "done"
    monkeypatch.setattr(JobStore, "_rmtree", staticmethod(lambda jd: None))
    assert store.discard(cwd, job_id) is DiscardOutcome.DELETE_FAILED
    assert store.status(cwd, job_id) is not None


def test_rmtree_partial_failure_keeps_record_readable(tmp_path, monkeypatch):
    # _rmtree unlinks meta.json LAST: a failure on any other entry must leave the
    # record fully readable (status + payload), not an unreadable, unreapable
    # orphan that a status probe cannot tell from a lost race (#306 review).
    store = _store(tmp_path)
    cwd = str(tmp_path)
    job_id, _ = store.start(_factory(_WRITE_DONE), cwd, kind="k")
    assert _wait_terminal(store, cwd, job_id) == "done"
    real_unlink = Path.unlink

    def sticky_result(self, *args, **kwargs):
        if self.name == "result.json":
            raise PermissionError("unlink denied")
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", sticky_result)
    assert store.discard(cwd, job_id) is DiscardOutcome.DELETE_FAILED
    monkeypatch.undo()
    assert store.status(cwd, job_id) is not None  # meta.json survived
    rec, payload = store.result_payload(cwd, job_id)
    assert rec["status"] == "done"
    assert payload == {"ok": True, "tool": "t"}  # result still fetchable


def _done_job(tmp_path) -> tuple[JobStore, str, str, Path]:
    store = _store(tmp_path)
    cwd = str(tmp_path)
    job_id, _ = store.start(_factory(_WRITE_DONE), cwd, kind="k")
    assert _wait_terminal(store, cwd, job_id) == "done"
    return store, cwd, job_id, store._job_dir(cwd, job_id)


def _assert_still_done(store: JobStore, cwd: str, job_id: str) -> None:
    rec, payload = store.result_payload(cwd, job_id)
    assert rec is not None and rec["status"] == "done" and rec["result_available"] is True
    assert payload == {"ok": True, "tool": "t"}


def test_rmtree_failed_rmdir_restores_the_whole_record(tmp_path, monkeypatch):
    # result.json and meta.json must both be gone before rmdir (the dir has to be empty).
    # A refused rmdir restores both, so the leftover is the record as it was: still done,
    # its result still fetchable, and a later discard can finish the job. Restoring only
    # meta.json made a delivered job read as failed (#124).
    store, cwd, job_id, jd = _done_job(tmp_path)
    real_rmdir = Path.rmdir

    def stuck_dir(self, *args, **kwargs):
        if self == jd:
            raise OSError("directory busy")
        return real_rmdir(self, *args, **kwargs)

    monkeypatch.setattr(Path, "rmdir", stuck_dir)
    assert store.discard(cwd, job_id) is DiscardOutcome.DELETE_FAILED
    monkeypatch.undo()
    _assert_still_done(store, cwd, job_id)
    assert sorted(p.name for p in jd.iterdir()) == ["meta.json", "result.json"]
    # Once the transient failure clears, the delete completes.
    assert store.discard(cwd, job_id) is DiscardOutcome.REMOVED


def test_rmtree_failed_marker_unlink_restores_the_result(tmp_path, monkeypatch):
    # result.json goes before meta.json, so a refused unlink of the marker would leave a
    # visible record without its result, which reads as failed (#124).
    store, cwd, job_id, _jd = _done_job(tmp_path)
    real_unlink = Path.unlink

    def sticky_marker(self, *args, **kwargs):
        if self.name == "meta.json":
            raise PermissionError("unlink denied")
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", sticky_marker)
    assert store.discard(cwd, job_id) is DiscardOutcome.DELETE_FAILED
    monkeypatch.undo()
    _assert_still_done(store, cwd, job_id)


def test_rmtree_failure_on_another_entry_never_touches_the_result(tmp_path, monkeypatch):
    # A real failure, not a patched one: unlink refuses a directory. Whatever order iterdir
    # yields, result.json is not unlinked until every other entry is gone, so the record is
    # still done. The patched order puts result.json first, the order that lost it (#124).
    store, cwd, job_id, jd = _done_job(tmp_path)
    (jd / "stuck").mkdir()
    real_iterdir = Path.iterdir

    def result_first(self):
        return iter(sorted(real_iterdir(self), key=lambda p: p.name != "result.json"))

    monkeypatch.setattr(Path, "iterdir", result_first)
    assert store.discard(cwd, job_id) is DiscardOutcome.DELETE_FAILED
    monkeypatch.undo()
    _assert_still_done(store, cwd, job_id)
    (jd / "stuck").rmdir()
    assert store.discard(cwd, job_id) is DiscardOutcome.REMOVED


def test_rmtree_never_restores_a_result_without_its_marker(tmp_path, monkeypatch):
    # If the marker cannot be written back, the result is not restored either: a result.json
    # in a directory without meta.json is invisible to status, list and the reaper, so it
    # would outlive every retention bound the tool surface discloses.
    store, cwd, job_id, jd = _done_job(tmp_path)
    real_rmdir = Path.rmdir
    real_write_bytes = Path.write_bytes

    def stuck_dir(self, *args, **kwargs):
        if self == jd:
            raise OSError("directory busy")
        return real_rmdir(self, *args, **kwargs)

    def full_disk(self, *args, **kwargs):
        if self.name == "meta.json.tmp":
            raise OSError("no space left on device")
        return real_write_bytes(self, *args, **kwargs)

    monkeypatch.setattr(Path, "rmdir", stuck_dir)
    monkeypatch.setattr(Path, "write_bytes", full_disk)
    assert store.discard(cwd, job_id) is DiscardOutcome.DELETE_FAILED
    monkeypatch.undo()
    assert not (jd / "result.json").exists()
    assert store.status(cwd, job_id) is None


def test_rmtree_touches_nothing_when_a_snapshot_cannot_be_taken(tmp_path, monkeypatch):
    # Copilot on #236: an unreadable marker used to be skipped rather than snapshotted, so
    # after a refused rmdir the result came back without it, invisible and unreapable. Any
    # snapshot error other than absence now aborts the delete before either file goes.
    store, cwd, job_id, jd = _done_job(tmp_path)
    real_read_bytes = Path.read_bytes
    real_rmdir = Path.rmdir

    def unreadable_marker(self, *args, **kwargs):
        if self.name == "meta.json":
            raise PermissionError("read denied")
        return real_read_bytes(self, *args, **kwargs)

    def stuck_dir(self, *args, **kwargs):
        if self == jd:
            raise OSError("directory busy")
        return real_rmdir(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_bytes", unreadable_marker)
    monkeypatch.setattr(Path, "rmdir", stuck_dir)
    assert store.discard(cwd, job_id) is DiscardOutcome.DELETE_FAILED
    monkeypatch.undo()
    _assert_still_done(store, cwd, job_id)


def _expire(jd: Path) -> None:
    meta = json.loads((jd / "meta.json").read_text())
    meta["completed_epoch"] = time.time() - 10_000
    (jd / "meta.json").write_text(json.dumps(meta))


def test_discard_reports_a_failed_expiry_cleanup_as_delete_failed(tmp_path, monkeypatch):
    # A record that has expired is cleaned up by the read inside discard. When that cleanup
    # fails, the record is no longer served but its files remain, so discard must say
    # DELETE_FAILED, not MISSING (#125).
    store, cwd, job_id, jd = _done_job(tmp_path)
    _expire(jd)
    real_rmdir = Path.rmdir
    refused: list[Path] = []

    def stuck_dir(self, *args, **kwargs):
        if self == jd:
            refused.append(self)
            raise OSError("directory busy")
        return real_rmdir(self, *args, **kwargs)

    monkeypatch.setattr(Path, "rmdir", stuck_dir)
    assert store.discard(cwd, job_id) is DiscardOutcome.DELETE_FAILED
    assert refused, "control: the expiry cleanup ran and failed"
    assert store.status(cwd, job_id) is None, "an expired record is never served"
    assert jd.exists()
    monkeypatch.undo()
    assert store.discard(cwd, job_id) is DiscardOutcome.MISSING
    assert not jd.exists(), "the retried expiry cleanup removed it"


def test_discard_reports_a_completed_expiry_cleanup_as_missing(tmp_path):
    store, cwd, job_id, jd = _done_job(tmp_path)
    _expire(jd)
    assert store.discard(cwd, job_id) is DiscardOutcome.MISSING
    assert not jd.exists()


def test_missing_job(tmp_path):
    store = _store(tmp_path)
    cwd = str(tmp_path)
    assert store.status(cwd, "deadbeef") is None
    assert store.cancel(cwd, "deadbeef") is None
    rec, payload = store.result_payload(cwd, "deadbeef")
    assert rec is None and payload is None


def test_deadline_timeout(tmp_path):
    store = _store(tmp_path, max_seconds=1)
    cwd = str(tmp_path)
    job_id, _ = store.start(_factory("import time; time.sleep(30)"), cwd, kind="k")
    time.sleep(1.2)
    assert store.status(cwd, job_id)["status"] == "timeout"


def test_extra_roundtrips(tmp_path):
    store = _store(tmp_path)
    cwd = str(tmp_path)
    job_id, _ = store.start(_factory(_WRITE_DONE), cwd, kind="k", extra={"foo": "bar"})
    _wait_terminal(store, cwd, job_id)
    assert store.status(cwd, job_id)["extra"] == {"foo": "bar"}


def test_write_spec_lands_in_job_dir(tmp_path):
    store = _store(tmp_path)
    cwd = str(tmp_path)
    seen = {}

    def factory(jd):
        seen["jd"] = jd
        return [sys.executable, "-c", _WRITE_DONE]

    job_id, _ = store.start(factory, cwd, kind="k", write_spec={"task": "x"})
    _wait_terminal(store, cwd, job_id)

    assert json.loads((seen["jd"] / "spec.json").read_text()) == {"task": "x"}


def test_list_newest_first_and_count_cap(tmp_path):
    store = _store(tmp_path, max_count=2)
    cwd = str(tmp_path)
    ids = []
    for _ in range(3):
        jid, _ = store.start(_factory(_WRITE_DONE), cwd, kind="k")
        _wait_terminal(store, cwd, jid)
        assert store.mark_delivered(cwd, jid) is True
        ids.append(jid)
        time.sleep(0.01)
    listed = store.list_jobs(cwd)
    assert [j["job_id"] for j in listed] == [ids[2], ids[1]]  # oldest delivered evicted
    # newest first
    epochs = [j["started_epoch"] for j in listed]
    assert epochs == sorted(epochs, reverse=True)


def test_ttl_eviction(tmp_path):
    store = _store(tmp_path, ttl_seconds=60)
    cwd = str(tmp_path)
    job_id, _ = store.start(_factory(_WRITE_DONE), cwd, kind="k")
    _wait_terminal(store, cwd, job_id)
    # Force the completion far into the past, then a list() reap should drop it.
    store.list_jobs(cwd)
    jd = store._job_dir(cwd, job_id)

    meta = json.loads((jd / "meta.json").read_text())
    meta["completed_epoch"] = time.time() - 10_000
    (jd / "meta.json").write_text(json.dumps(meta))
    store.list_jobs(cwd)
    assert store.status(cwd, job_id) is None


def test_list_empty_workspace(tmp_path):
    store = _store(tmp_path)
    assert store.list_jobs(str(tmp_path)) == []


def test_start_oserror_cleans_up(tmp_path):
    store = _store(tmp_path)
    cwd = str(tmp_path)
    with pytest.raises(OSError):
        # a non-existent executable path makes Popen raise OSError
        store.start(lambda _jd: ["/nonexistent/bin/zzz-not-real"], cwd, kind="k")


# --- defensive helpers / edge branches ---------------------------------------

from amicus.jobs import store as job_store  # noqa: E402


def test_start_reaps_worker_if_meta_write_fails(tmp_path, monkeypatch):
    # If metadata persistence fails after a successful spawn, the paid worker must be
    # reaped and its job dir removed — no orphaned worker, no untracked record.
    store = _store(tmp_path)
    cwd = str(tmp_path)
    reaped: list[int] = []

    def fake_terminate(pid, grace, **kwargs):
        reaped.append(pid)
        job_store._kill_pid_tree(pid)  # library's portable kill+reap (win-safe, no zombie)

    monkeypatch.setattr(job_store, "_terminate_pid_tree", fake_terminate)
    monkeypatch.setattr(
        JobStore, "_write_meta", lambda self, jd, meta: (_ for _ in ()).throw(OSError("disk full"))
    )

    with pytest.raises(OSError):
        store.start(_factory("import time; time.sleep(30)"), cwd, kind="k")

    assert reaped and reaped[0] > 0
    ws = store._ws_dir(cwd)
    job_dirs = [p for p in ws.iterdir() if p.is_dir()] if ws.exists() else []
    assert job_dirs == []


def test_start_cleans_external_paths_if_meta_write_fails(tmp_path, monkeypatch):
    # The worker registers an external worktree before metadata persistence fails; the
    # transactional unwind must remove that declared path, not just the job dir.
    root = tmp_path / "wt-root"
    root.mkdir()
    store = _store(tmp_path, cleanup_root=root, cleanup_prefix="wt-")
    cwd = str(tmp_path)
    declared: dict = {}

    def failing_write(self, jd, meta):
        # Wait until the worker has registered its external path, then fail persistence —
        # so the unwind runs with a manifest present (the case the fix must handle).
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            paths = self._read_cleanup_manifest(jd)
            if paths:
                declared["path"] = paths[0]
                break
            time.sleep(0.02)
        raise OSError("disk full")

    monkeypatch.setattr(JobStore, "_write_meta", failing_write)

    with pytest.raises(OSError):
        store.start(_declare_factory(str(root)), cwd, kind="delegate")

    assert declared.get("path")
    assert not Path(declared["path"]).exists()  # declared external worktree was cleaned
    ws = store._ws_dir(cwd)
    job_dirs = [p for p in ws.iterdir() if p.is_dir()] if ws.exists() else []
    assert job_dirs == []


def test_pid_alive_none_and_dead():
    assert job_store._pid_alive(None) is False
    # An almost-certainly-unused PID raises ProcessLookupError -> False.
    assert job_store._pid_alive(2**30) is False


def test_pid_alive_self():
    # Our own PID is alive (and not reapable via kill(0)).
    assert job_store._pid_alive(os.getpid()) is True


def test_is_running_none_and_not_our_child():
    assert job_store._is_running(None) is False
    # os.getpid() is alive but not our child: waitpid raises ChildProcessError,
    # then the kill(0) liveness probe reports it alive.
    assert job_store._is_running(os.getpid()) is True
    # A dead PID: waitpid raises ChildProcessError, liveness probe returns False.
    assert job_store._is_running(2**30) is False


def test_kill_pid_tree_none_is_noop():
    job_store._kill_pid_tree(None)  # must not raise


# --- restart / PID-reuse hardening (#55) -------------------------------------
# A store-minted shape (32 lowercase hex): fabricated records must carry an id
# _job_dir's confinement backstop accepts.
_JID = "1234567890abcdef1234567890abcdef"


def _persist_job(store, cwd, job_id, *, pid, owner, **over):
    jd = store._job_dir(cwd, job_id)
    jd.mkdir(parents=True, exist_ok=True)
    meta = {
        "job_id": job_id,
        "kind": "k",
        "pid": pid,
        "owner": owner,
        "started_epoch": time.time(),
        "started_at": "x",
        "deadline_epoch": time.time() + 999,
        "completed_epoch": None,
        "terminal_status": None,
        "extra": {},
    }
    meta.update(over)
    store._write_meta(jd, meta)
    return jd, store._read_meta(jd)


def test_unowned_live_pid_is_not_running(tmp_path):
    # Core #55 fix: after a restart, a persisted PID this server instance did not start
    # (unowned) and that holds no per-job worker lock must NOT be treated as the running
    # worker — even when that PID is alive (here, our own test process). The old kill(0)
    # fallback reported it running, which let cancel/timeout signal an unrelated process.
    store = _store(tmp_path)
    cwd = str(tmp_path)
    jd, meta = _persist_job(store, cwd, _JID, pid=os.getpid(), owner="other-instance")
    assert store._job_running(jd, meta) is False


def test_unowned_live_pid_status_does_not_signal(tmp_path, monkeypatch):
    store = _store(tmp_path)
    cwd = str(tmp_path)
    _persist_job(store, cwd, _JID, pid=os.getpid(), owner="other-instance")
    calls = []
    monkeypatch.setattr(job_store, "_terminate_pid_tree", lambda *a, **k: calls.append(a))
    st = store.status(cwd, _JID)
    assert st["status"] != "running"  # not reported as the running worker
    assert calls == []  # and never signaled


def test_owned_child_no_lock_is_running(tmp_path):
    # A job THIS instance started (owned) is its own child; with no lock file yet the
    # existence probe is trustworthy, so a live owned child is reported running.
    store = _store(tmp_path)
    cwd = str(tmp_path)
    job_id, _ = store.start(_factory("import time; time.sleep(30)"), cwd, kind="k")
    jd = store._job_dir(cwd, job_id)
    meta = store._read_meta(jd)
    try:
        assert meta.get("owner")  # start() stamps the owner token
        assert store._job_running(jd, meta) is True
    finally:
        job_store._kill_pid_tree(meta.get("pid"))


def test_ownership_is_per_process_not_per_store(tmp_path):
    # The server builds a fresh JobStore per tool call, so ownership must be a
    # per-process identity: a job started by one store must still be "owned" (its own
    # child) when read through a different store in the same process — otherwise a
    # just-started, still-running job would be misreported as not running.
    store1 = _store(tmp_path)
    cwd = str(tmp_path)
    job_id, _ = store1.start(_factory("import time; time.sleep(30)"), cwd, kind="k")
    store2 = _store(tmp_path)
    jd = store2._job_dir(cwd, job_id)
    meta = store2._read_meta(jd)
    try:
        assert store2._owned(meta) is True
        assert store2._job_running(jd, meta) is True  # no lock yet, but it's our child
        assert store2.status(cwd, job_id)["status"] == "running"
    finally:
        job_store._kill_pid_tree(meta.get("pid"))


def test_worker_lock_held_states(tmp_path):
    import fcntl

    lock = tmp_path / "worker.lock"
    assert job_store._worker_lock_held(lock) is None  # missing file -> indeterminate
    lock.write_bytes(b"")
    assert job_store._worker_lock_held(lock) is False  # created but unheld -> free
    fd = os.open(str(lock), os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert job_store._worker_lock_held(lock) is True  # held by a live fd -> alive
    finally:
        os.close(fd)
    assert job_store._worker_lock_held(lock) is False  # released after close -> free


def test_terminate_does_not_signal_when_predicate_reports_dead(monkeypatch):
    # The grace/escalation path must stay gated on verified liveness: if the worker
    # is no longer (lock-)alive, neither SIGTERM nor SIGKILL is sent — so a PID reused
    # after the worker exits during the grace window is never signaled.
    calls = []
    monkeypatch.setattr(job_store, "_signal_proc", lambda *a: calls.append(("term", *a)))
    monkeypatch.setattr(job_store, "_kill_pid_tree", lambda *a: calls.append(("kill", *a)))
    job_store._terminate_pid_tree(424242, grace_seconds=0.5, is_alive=lambda: False)
    assert calls == []


def test_timeout_grace_completion_prefers_result(tmp_path, monkeypatch):
    # If the worker completes during the grace window (writes result.json), the
    # deadline path must surface that result as "done", not mask it as "timeout".
    store = _store(tmp_path)
    cwd = str(tmp_path)
    job_id, _ = store.start(_factory("import time; time.sleep(30)"), cwd, kind="k")
    jd = store._job_dir(cwd, job_id)
    meta = store._read_meta(jd)
    pid = meta["pid"]
    try:
        meta["deadline_epoch"] = time.time() - 1  # already overran
        store._write_meta(jd, meta)
        (jd / "result.json").write_text('{"ok": true, "tool": "t"}')
        monkeypatch.setattr(job_store, "_terminate_pid_tree", lambda *a, **k: None)
        st = store.status(cwd, job_id)
        assert st["status"] == "done"  # result preserved, not a timeout
    finally:
        job_store._kill_pid_tree(pid)


def test_lock_held_marks_unowned_job_running(tmp_path):
    # Even unowned (post-restart), a job whose worker still holds the per-job lock is
    # positively verified as alive and IS running/signalable.
    import fcntl

    store = _store(tmp_path)
    cwd = str(tmp_path)
    jd, meta = _persist_job(store, cwd, _JID, pid=os.getpid(), owner="other-instance")
    lock = jd / "worker.lock"
    lock.write_bytes(b"")
    fd = os.open(str(lock), os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert store._job_running(jd, meta) is True
    finally:
        os.close(fd)


def test_read_meta_and_envelope_missing(tmp_path):
    assert JobStore._read_meta(tmp_path / "nope") is None
    assert JobStore._read_envelope(tmp_path / "nope") is None


def test_read_envelope_garbage_and_nonobject(tmp_path):
    (tmp_path / "result.json").write_text("not json {")
    assert JobStore._read_envelope(tmp_path) is None
    (tmp_path / "result.json").write_text("[1, 2, 3]")  # valid JSON, not an object
    assert JobStore._read_envelope(tmp_path) is None
    (tmp_path / "result.json").write_text("   ")  # blank
    assert JobStore._read_envelope(tmp_path) is None


# A second server process sharing the state root: it discards the record, and pauses
# once result.json is gone but meta.json is not, the window #237 is about, until a line
# arrives on its stdin.
_PAUSED_DISCARD = """
import sys
from pathlib import Path
from amicus.jobs.store import JobStore

root, cwd, job_id = sys.argv[1:4]
store = JobStore(root=Path(root), ttl_seconds=3600, max_seconds=60, max_count=50)
real_unlink = Path.unlink

def paused(self, *args, **kwargs):
    real_unlink(self, *args, **kwargs)
    if self.name == "result.json":
        print("mid-delete", flush=True)
        sys.stdin.readline()

Path.unlink = paused
print(store.discard(cwd, job_id).value, flush=True)
"""


@pytest.mark.parametrize(
    ("read", "expected"),
    [
        ("result_payload", (None, None)),
        ("status", None),
        ("discard", DiscardOutcome.MISSING),
        ("list_jobs", []),
    ],
)
def test_a_record_mid_delete_in_another_process_is_never_read_as_failed(tmp_path, read, expected):
    # #237: a reader in another process landed between result.json and meta.json going,
    # and read a finished job as failed (a consume answered job_failed). The record lock
    # makes it wait for the delete, then find nothing.
    store, cwd, job_id, jd = _done_job(tmp_path)
    other = subprocess.Popen(
        [sys.executable, "-c", _PAUSED_DISCARD, str(store.root), cwd, job_id],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert other.stdout.readline() == "mid-delete\n"
        assert (jd / "meta.json").exists() and not (jd / "result.json").exists()
        outcome: list = []
        args = (cwd,) if read == "list_jobs" else (cwd, job_id)
        reader = threading.Thread(target=lambda: outcome.append(getattr(store, read)(*args)))
        reader.start()
        reader.join(0.5)
        assert reader.is_alive(), f"{read} did not wait for the delete: {outcome}"
        other.stdin.write("\n")
        other.stdin.flush()
        assert other.stdout.readline() == "removed\n"
        reader.join(10)
        assert not reader.is_alive()
        assert outcome == [expected]
    finally:
        other.kill()
        other.wait()


# A second server process whose start pauses after its cap check, where it names the
# new record's directory and before it creates it, until a line arrives on its stdin.
_PAUSED_START = """
import sys
from pathlib import Path
from amicus.jobs.store import JobStore

root, cwd = sys.argv[1:3]
store = JobStore(root=Path(root), ttl_seconds=3600, max_seconds=60, max_count=1)
real_job_dir = JobStore._job_dir

def paused(self, cwd, job_id):
    print("checked", flush=True)
    sys.stdin.readline()
    return real_job_dir(self, cwd, job_id)

JobStore._job_dir = paused
code = "import json; open('result.json','w').write(json.dumps({'ok': True, 'tool': 't'}))"
print(store.start(lambda _jd: [sys.executable, "-c", code], cwd, kind="k")[0], flush=True)
"""


def test_two_processes_never_overshoot_the_job_cap(tmp_path):
    # start holds the record lock from its cap check until its record is written, so a
    # second process cannot pass the check in between and overshoot the cap (#237).
    store = _store(tmp_path, max_count=1)
    cwd = str(tmp_path)
    other = subprocess.Popen(
        [sys.executable, "-c", _PAUSED_START, str(store.root), cwd],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert other.stdout.readline() == "checked\n"
        outcome: list = []

        def start():
            try:
                outcome.append(store.start(_factory(_WRITE_DONE), cwd, kind="k"))
            except JobCapReached as exc:
                outcome.append(exc)

        starter = threading.Thread(target=start)
        starter.start()
        starter.join(0.5)
        assert starter.is_alive(), f"start passed the cap check mid-start: {outcome}"
        other.stdin.write("\n")
        other.stdin.flush()
        assert len(other.stdout.readline().strip()) == 32  # its record is written
        starter.join(10)
        assert not starter.is_alive()
        # Past the check, this start either finds the other record held (JobCapReached)
        # or, if it read that record as failed before its result landed, evicts it and
        # starts. Unlocked, its check ran on an empty workspace and both records stayed.
        assert len(outcome) == 1
        assert len(store.list_jobs(cwd)) == 1
    finally:
        other.kill()
        other.wait()


@pytest.mark.parametrize(
    "call", ["status", "result_payload", "mark_delivered", "discard", "cancel"]
)
def test_a_malformed_job_id_touches_nothing_before_the_record_lock(tmp_path, call):
    # Copilot on #336: the lock creates the workspace dir and its lock file, so a malformed
    # id must be refused first, as not-found, without touching the filesystem.
    store = _store(tmp_path)
    expected = {
        "status": None,
        "result_payload": (None, None),
        "mark_delivered": False,
        "discard": DiscardOutcome.MISSING,
        "cancel": None,
    }[call]
    assert getattr(store, call)(str(tmp_path), "../x") == expected
    assert not store.root.exists()


def test_a_nested_record_lock_section_reuses_the_held_lock(tmp_path):
    # A second open file description would block on the flock this process already holds,
    # so a store call made inside a held section must reuse it rather than deadlock.
    store, cwd, job_id, _jd = _done_job(tmp_path)
    outcome: list = []

    def nested():
        with store._record_lock(cwd), store._record_lock(cwd):
            outcome.append(store.status(cwd, job_id)["status"])

    worker = threading.Thread(target=nested, daemon=True)
    worker.start()
    worker.join(10)
    assert outcome == ["done"]


def test_rmtree_missing_is_silent(tmp_path):
    JobStore._rmtree(tmp_path / "does-not-exist")  # must not raise


def test_reap_skips_non_dir_entries(tmp_path):
    store = _store(tmp_path)
    cwd = str(tmp_path)
    # create the workspace dir, then drop a stray file beside job dirs
    job_id, _ = store.start(_factory(_WRITE_DONE), cwd, kind="k")
    _wait_terminal(store, cwd, job_id)
    ws = store._ws_dir(cwd)
    (ws / "stray.txt").write_text("x")
    # list_jobs reaps the workspace and must ignore the stray file
    listed = store.list_jobs(cwd)
    assert any(j["job_id"] == job_id for j in listed)


def test_read_meta_unparseable(tmp_path):
    jd = tmp_path / "jd"
    jd.mkdir()
    (jd / "meta.json").write_text("{bad json")
    # Present and not a record (#695): corrupt, never the None that means absent.
    with pytest.raises(job_store.MetaCorrupt):
        JobStore._read_meta(jd)


def test_write_meta_is_atomic_against_torn_writes(tmp_path, monkeypatch):
    # A concurrent reader (status/list/_make_room in another process) must
    # never observe a torn meta.json, which would read as a corrupt record. Simulate
    # a write interrupted partway through: the original (pre-fix) _write_meta wrote
    # straight to the real file, so an interrupted write corrupts it in place. The
    # fixed stage-and-rename version only ever writes the interrupted data to a
    # separate .tmp file, leaving the real meta.json untouched until the atomic
    # os.replace, which is never reached if the write itself fails.
    jd = tmp_path / "jd"
    jd.mkdir()
    original = {"job_id": "jd", "kind": "k", "started_epoch": 1.0, "extra": {"marker": "original"}}
    (jd / "meta.json").write_text(json.dumps(original))

    real_write_text = Path.write_text

    def torn_write(self, data, *a, **kw):
        real_write_text(self, data[: len(data) // 2])  # partial write only
        raise OSError("simulated torn write")

    monkeypatch.setattr(Path, "write_text", torn_write)
    new_meta = {**original, "extra": {"marker": "should-not-land-torn"}}
    with pytest.raises(OSError):
        JobStore._write_meta(jd, new_meta)

    # The on-disk meta.json must still be the ORIGINAL, fully-parseable content — never
    # a torn write of the new content.
    assert json.loads((jd / "meta.json").read_text()) == original
    assert JobStore._read_meta(jd) == original


def test_count_cap_refuses_rather_than_evict_a_running_job(tmp_path):
    # max_count=1 with one running job: a new start is refused before anything spawns,
    # and the running job is never evicted.
    store = _store(tmp_path, max_count=1)
    cwd = str(tmp_path)
    running_id, _ = store.start(_factory("import time; time.sleep(30)"), cwd, kind="k")
    spawned = []

    def factory(jd):
        spawned.append(jd)
        return [sys.executable, "-c", _WRITE_DONE]

    with pytest.raises(JobCapReached) as info:
        store.start(factory, cwd, kind="k")
    assert (info.value.max_count, info.value.held) == (1, 1)
    assert spawned == []  # refused pre-spend: no command was even built
    assert [j["job_id"] for j in store.list_jobs(cwd)] == [running_id]
    store.cancel(cwd, running_id)


def test_count_cap_never_evicts_an_undelivered_result(tmp_path):
    # Issue #244: a done result nobody has read is what the caller paid for. The cap
    # refuses the new start instead of deleting it.
    store = _store(tmp_path, max_count=1)
    cwd = str(tmp_path)
    first, _ = store.start(_factory(_WRITE_DONE), cwd, kind="k")
    assert _wait_terminal(store, cwd, first) == "done"
    with pytest.raises(JobCapReached):
        store.start(_factory(_WRITE_DONE), cwd, kind="k")
    rec, env = store.result_payload(cwd, first)
    assert rec is not None and rec["status"] == "done" and env == {"ok": True, "tool": "t"}


def test_count_cap_evicts_a_delivered_result_to_make_room(tmp_path):
    store = _store(tmp_path, max_count=1)
    cwd = str(tmp_path)
    first, _ = store.start(_factory(_WRITE_DONE), cwd, kind="k")
    _wait_terminal(store, cwd, first)
    assert store.mark_delivered(cwd, first) is True
    second, _ = store.start(_factory(_WRITE_DONE), cwd, kind="k")
    assert store.status(cwd, first) is None
    assert store.status(cwd, second) is not None


def test_count_cap_evicts_a_failed_record(tmp_path):
    store = _store(tmp_path, max_count=1)
    cwd = str(tmp_path)
    first, _ = store.start(_factory("import sys; sys.exit(3)"), cwd, kind="k")
    assert _wait_terminal(store, cwd, first) == "failed"  # no result.json
    second, _ = store.start(_factory(_WRITE_DONE), cwd, kind="k")
    assert store.status(cwd, first) is None
    assert store.status(cwd, second) is not None


def test_count_cap_evicts_a_cancelled_record(tmp_path):
    store = _store(tmp_path, max_count=1)
    cwd = str(tmp_path)
    first, _ = store.start(_factory("import time; time.sleep(30)"), cwd, kind="k")
    assert store.cancel(cwd, first)["status"] == "cancelled"
    store.start(_factory(_WRITE_DONE), cwd, kind="k")
    assert store.status(cwd, first) is None


def test_count_cap_reaps_expired_records_before_refusing(tmp_path):
    # An undelivered result past its TTL is expired, not protected: the pre-spend check
    # reaps it rather than refusing the new start on its account.
    store = _store(tmp_path, max_count=1, ttl_seconds=60)
    cwd = str(tmp_path)
    first, _ = store.start(_factory(_WRITE_DONE), cwd, kind="k")
    _wait_terminal(store, cwd, first)
    jd = store._job_dir(cwd, first)
    meta = json.loads((jd / "meta.json").read_text())
    meta["completed_epoch"] = time.time() - 10_000
    (jd / "meta.json").write_text(json.dumps(meta))
    store.start(_factory(_WRITE_DONE), cwd, kind="k")
    assert store.status(cwd, first) is None


def test_count_cap_evicts_a_record_that_predates_delivery_tracking(tmp_path):
    # A record written before delivery tracking existed carries no delivered_epoch key and
    # is evicted as before, so an upgrade cannot wedge a full workspace until its TTL.
    store = _store(tmp_path, max_count=1)
    cwd = str(tmp_path)
    first, _ = store.start(_factory(_WRITE_DONE), cwd, kind="k")
    _wait_terminal(store, cwd, first)
    jd = store._job_dir(cwd, first)
    meta = json.loads((jd / "meta.json").read_text())
    del meta["delivered_epoch"]
    (jd / "meta.json").write_text(json.dumps(meta))
    store.start(_factory(_WRITE_DONE), cwd, kind="k")
    assert store.status(cwd, first) is None


@pytest.mark.parametrize("stored", [8, 9, 10, None])
def test_count_cap_keeps_an_unreturned_result_whatever_its_format(tmp_path, stored):
    # A server of the release that wrote a result can still deliver it, whether that
    # release is older or newer than this one, so the store never reads the format: an
    # unreturned result stays until it is returned or expires (#244).
    store = _store(tmp_path, max_count=1)
    cwd = str(tmp_path)
    extra = {} if stored is None else {"result_format": stored}
    first, _ = store.start(_factory(_WRITE_DONE), cwd, kind="k", extra=extra)
    _wait_terminal(store, cwd, first)
    with pytest.raises(JobCapReached):
        store.start(_factory(_WRITE_DONE), cwd, kind="k", extra={"result_format": 9})
    assert store.status(cwd, first) is not None


def test_count_cap_ignores_a_directory_without_a_record(tmp_path):
    # A job dir with no meta.json is invisible to status/list (it may be another
    # process's start mid-spawn): it neither holds a slot nor is deleted.
    store = _store(tmp_path, max_count=1)
    cwd = str(tmp_path)
    stray = store._ws_dir(cwd) / ("a" * 32)
    stray.mkdir(parents=True)
    (stray / "spec.json").write_text("{}")
    store.start(_factory(_WRITE_DONE), cwd, kind="k")
    assert (stray / "spec.json").exists()


def test_count_cap_refusal_leaves_an_idempotency_key_reusable(tmp_path):
    store = _store(tmp_path, max_count=1)
    cwd = str(tmp_path)
    first, _ = store.start(_factory(_WRITE_DONE), cwd, kind="k")
    _wait_terminal(store, cwd, first)
    kw = {"kind": "k", "tool": "t", "key": "K", "arg_hash": "h"}
    with pytest.raises(JobCapReached):
        store.start_idempotent(_factory(_WRITE_DONE), cwd, **kw)
    assert store.mark_delivered(cwd, first) is True
    assert store.start_idempotent(_factory(_WRITE_DONE), cwd, **kw)["kind"] == "created"


def test_mark_delivered_stamps_only_a_tracked_done_record_once(tmp_path):
    store = _store(tmp_path)
    cwd = str(tmp_path)
    assert store.mark_delivered(cwd, "b" * 32) is False  # no such record
    running, _ = store.start(_factory("import time; time.sleep(30)"), cwd, kind="k")
    assert store.mark_delivered(cwd, running) is False  # nothing to deliver yet
    store.cancel(cwd, running)
    assert store.mark_delivered(cwd, running) is False  # cancelled: no result
    done, _ = store.start(_factory(_WRITE_DONE), cwd, kind="k")
    _wait_terminal(store, cwd, done)
    assert store.mark_delivered(cwd, done) is True
    stamp = store._read_meta(store._job_dir(cwd, done))["delivered_epoch"]
    assert isinstance(stamp, float)
    assert store.mark_delivered(cwd, done) is False  # already stamped: unchanged
    assert store._read_meta(store._job_dir(cwd, done))["delivered_epoch"] == stamp


def test_deadline_and_expiry_helpers(tmp_path):
    store = _store(tmp_path)
    # missing started/deadline -> falls back to max_seconds
    assert store._deadline_seconds({}) == store.max_seconds
    # missing completed_epoch -> no expiry, not expired
    assert store._expires_at({}) is None
    assert store._expired({}) is False


def test_poll_backoff_grows_and_is_bounded():
    from amicus.jobs.store import (
        DEFAULT_POLL_AFTER_MS,
        MAX_POLL_AFTER_MS,
        poll_backoff_ms,
    )

    # Floored at the base for a just-started job, then grows with elapsed, then caps.
    assert poll_backoff_ms(0) == DEFAULT_POLL_AFTER_MS
    assert poll_backoff_ms(DEFAULT_POLL_AFTER_MS // 2) == DEFAULT_POLL_AFTER_MS
    assert poll_backoff_ms(5000) == 5000
    assert poll_backoff_ms(10_000_000) == MAX_POLL_AFTER_MS
    # Honors a custom base/cap.
    assert poll_backoff_ms(0, base=2000) == 2000
    assert poll_backoff_ms(9999, base=1, cap=3000) == 3000
    # A cap below the base never drops the result under the base (floor wins).
    assert poll_backoff_ms(0, base=5000, cap=1000) == 5000
    assert poll_backoff_ms(9999, base=5000, cap=1000) == 5000


def test_status_running_poll_after_ms_grows(tmp_path):
    from amicus.jobs.store import DEFAULT_POLL_AFTER_MS, MAX_POLL_AFTER_MS

    store = _store(tmp_path)
    # A running job ~6s in gets a grown poll hint, bounded by the cap.
    running = {"job_id": "j", "started_epoch": time.time() - 6}
    d = store._status_dict(tmp_path, running, "running")
    assert DEFAULT_POLL_AFTER_MS < d["poll_after_ms"] <= MAX_POLL_AFTER_MS
    # A terminal job is not polled, so it keeps the flat base.
    done = {"job_id": "j", "started_epoch": time.time() - 6, "completed_epoch": time.time()}
    assert store._status_dict(tmp_path, done, "done")["poll_after_ms"] == store.poll_after_ms


def test_read_envelope_oserror(tmp_path):
    # result.json is present but cannot be opened (here: it is a directory). That is not
    # an absent result (#280): the reader raises, carrying the errno and never the path.
    (tmp_path / "result.json").mkdir()
    with pytest.raises(ResultUnreadable) as info:
        JobStore._read_envelope(tmp_path)
    assert info.value.errno == errno.EISDIR
    assert str(tmp_path) not in str(info.value)


def test_reap_and_list_skip_unparseable_meta(tmp_path):
    store = _store(tmp_path)
    cwd = str(tmp_path)
    # a healthy done job, plus a job dir with unparseable meta
    good_id, _ = store.start(_factory(_WRITE_DONE), cwd, kind="k")
    _wait_terminal(store, cwd, good_id)
    bad = store._ws_dir(cwd) / "deadbeef"
    bad.mkdir()
    (bad / "meta.json").write_text("{not json")
    listed = store.list_jobs(cwd)  # exercises reap + list skip-None-meta branches
    ids = {j["job_id"] for j in listed}
    assert good_id in ids
    assert "deadbeef" not in ids


# --- ActivityRecorder + activity read ----------------------------------------


def test_activity_recorder_writes_counts_and_timestamp(tmp_path: Path):
    rec = job_store.ActivityRecorder(tmp_path)
    t = time.time()
    rec.record(t)
    rec.flush()
    data = json.loads((tmp_path / "activity.json").read_text())
    assert data["events_seen"] == 1
    assert abs(data["last_event_epoch"] - t) < 1.0


def test_activity_recorder_counts_monotonically_and_never_writes_raw_events(tmp_path: Path):
    rec = job_store.ActivityRecorder(tmp_path)
    for i in range(10):
        rec.record(1000.0 + i)
    rec.flush()
    data = json.loads((tmp_path / "activity.json").read_text())
    assert data["events_seen"] == 10
    assert set(data) == {"events_seen", "last_event_epoch"}  # counters/timestamps only


def test_status_dict_includes_activity_fields(tmp_path: Path):
    store = job_store.JobStore(root=tmp_path, ttl_seconds=60, max_seconds=60, max_count=10)
    jid, _ = store.start(lambda jd: ["true"], cwd=str(tmp_path), kind="consult")
    jd = store._job_dir(str(tmp_path), jid)
    rec = job_store.ActivityRecorder(jd)
    rec.record(time.time())
    rec.flush()
    status = store.status(str(tmp_path), jid)
    assert status is not None
    assert status["events_seen"] == 1
    assert status["last_event_at"] is not None
    assert status["event_age_ms"] is not None and status["event_age_ms"] >= 0


def test_status_dict_activity_defaults_when_no_file(tmp_path: Path):
    store = job_store.JobStore(root=tmp_path, ttl_seconds=60, max_seconds=60, max_count=10)
    jid, _ = store.start(lambda jd: ["true"], cwd=str(tmp_path), kind="consult")
    status = store.status(str(tmp_path), jid)
    assert status is not None
    assert status["events_seen"] == 0
    assert status["last_event_at"] is None
    assert status["event_age_ms"] is None


def test_read_activity_tolerates_corrupt_file(tmp_path: Path):
    (tmp_path / "activity.json").write_text("{not json")
    assert job_store.JobStore._read_activity(tmp_path) == (0, None)


@pytest.mark.parametrize("bad", ["NaN", "Infinity", "-Infinity"])
def test_read_activity_degrades_nonfinite_epoch(tmp_path: Path, bad: str):
    # json.loads accepts NaN/Infinity by default; a non-finite epoch must degrade to
    # None (not crash datetime.fromtimestamp/int downstream). The count stays valid.
    (tmp_path / "activity.json").write_text(f'{{"events_seen": 1, "last_event_epoch": {bad}}}')
    assert job_store.JobStore._read_activity(tmp_path) == (1, None)


def test_read_activity_degrades_negative_count(tmp_path: Path):
    (tmp_path / "activity.json").write_text('{"events_seen": -5, "last_event_epoch": 1000.0}')
    assert job_store.JobStore._read_activity(tmp_path) == (0, 1000.0)


@pytest.mark.parametrize("bad", ["1e308", "-1e308", "1e18", "1e15"])
def test_read_activity_degrades_unrepresentable_epoch(tmp_path: Path, bad: str):
    # A finite epoch can still be out of range for datetime.fromtimestamp(), which
    # raises OverflowError/OSError/ValueError depending on the platform. Such an
    # epoch must degrade to None so status/list don't crash. The count stays valid.
    (tmp_path / "activity.json").write_text(f'{{"events_seen": 1, "last_event_epoch": {bad}}}')
    assert job_store.JobStore._read_activity(tmp_path) == (1, None)


def test_status_survives_nonfinite_epoch(tmp_path: Path):
    # Regression: a corrupt activity.json with a non-finite epoch must not crash status.
    store = job_store.JobStore(root=tmp_path, ttl_seconds=60, max_seconds=60, max_count=10)
    jid, _ = store.start(lambda jd: ["true"], cwd=str(tmp_path), kind="consult")
    jd = store._job_dir(str(tmp_path), jid)
    (jd / "activity.json").write_text('{"events_seen": 1, "last_event_epoch": NaN}')
    status = store.status(str(tmp_path), jid)
    assert status is not None
    assert status["events_seen"] == 1
    assert status["last_event_at"] is None
    assert status["event_age_ms"] is None


def test_status_survives_unrepresentable_epoch(tmp_path: Path):
    # Regression (#150): a finite-but-out-of-range epoch (e.g. 1e308) used to reach
    # datetime.fromtimestamp() and crash status/list with internal_error.
    store = job_store.JobStore(root=tmp_path, ttl_seconds=60, max_seconds=60, max_count=10)
    jid, _ = store.start(lambda jd: ["true"], cwd=str(tmp_path), kind="consult")
    jd = store._job_dir(str(tmp_path), jid)
    (jd / "activity.json").write_text('{"events_seen": 1, "last_event_epoch": 1e308}')
    status = store.status(str(tmp_path), jid)
    assert status is not None
    assert status["events_seen"] == 1
    assert status["last_event_at"] is None
    assert status["event_age_ms"] is None


def test_activity_recorder_end_to_end_into_job_store(tmp_path: Path):
    """End-to-end: ActivityRecorder → activity.json → JobStore.status surfaces
    events_seen, last_event_at, and event_age_ms. (The consumer's worker drives the
    recorder from its event stream; here we drive it directly — the stream parsing
    is the consumer's to test.)"""
    store = job_store.JobStore(
        root=tmp_path / "jobs", ttl_seconds=3600, max_seconds=60, max_count=10
    )
    cwd = str(tmp_path)
    # Use 'true' (a fast no-op) so the process exits quickly with no result.json;
    # the worker subprocess is NOT the point — we simulate the activity write directly.
    job_id, _ = store.start(lambda jd: ["true"], cwd=cwd, kind="delegate")
    jd = store._job_dir(cwd, job_id)

    recorder = job_store.ActivityRecorder(jd)

    # Two observed events (the consumer's observer filters non-events before recording).
    recorder.record(time.time())
    recorder.record(time.time())

    recorder.flush()

    status = store.status(cwd, job_id)
    assert status is not None
    assert status["events_seen"] == 2
    assert status["last_event_at"] is not None
    assert status["event_age_ms"] is not None and status["event_age_ms"] >= 0


# ------------------------------------------------------- idempotent starts
_SLEEP = "import time; time.sleep(30)"


def test_idempotent_first_start_creates_and_indexes(tmp_path):
    store = _store(tmp_path)
    cwd = str(tmp_path)
    out = store.start_idempotent(
        _factory(_SLEEP), cwd, kind="k", tool="consult", key="k1", arg_hash="AH"
    )
    assert out["kind"] == "created" and out["job_id"]
    assert (store._ws_dir(cwd) / ".idem").is_dir()
    store.cancel(cwd, out["job_id"])


def test_idempotent_duplicate_replays_running_job(tmp_path):
    store = _store(tmp_path)
    cwd = str(tmp_path)
    a = store.start_idempotent(
        _factory(_SLEEP), cwd, kind="k", tool="consult", key="k1", arg_hash="AH"
    )
    b = store.start_idempotent(
        _factory(_SLEEP), cwd, kind="k", tool="consult", key="k1", arg_hash="AH"
    )
    assert b["kind"] == "replay" and b["job_id"] == a["job_id"]
    assert len([j for j in store.list_jobs(cwd)]) == 1  # only one paid job spawned
    store.cancel(cwd, a["job_id"])


def test_idempotent_same_key_different_args_conflicts(tmp_path):
    store = _store(tmp_path)
    cwd = str(tmp_path)
    a = store.start_idempotent(
        _factory(_SLEEP), cwd, kind="k", tool="consult", key="k1", arg_hash="AH"
    )
    b = store.start_idempotent(
        _factory(_SLEEP), cwd, kind="k", tool="consult", key="k1", arg_hash="OTHER"
    )
    assert b["kind"] == "conflict"
    store.cancel(cwd, a["job_id"])


def test_idempotent_replays_terminal_job_until_consumed(tmp_path):
    store = _store(tmp_path)
    cwd = str(tmp_path)
    a = store.start_idempotent(
        _factory(_WRITE_DONE), cwd, kind="k", tool="t", key="k1", arg_hash="AH"
    )
    _wait_terminal(store, cwd, a["job_id"])
    # still on disk -> replay
    b = store.start_idempotent(
        _factory(_WRITE_DONE), cwd, kind="k", tool="t", key="k1", arg_hash="AH"
    )
    assert b["kind"] == "replay" and b["job_id"] == a["job_id"]


def test_idempotent_consumed_result_is_unavailable(tmp_path):
    store = _store(tmp_path)
    cwd = str(tmp_path)
    a = store.start_idempotent(
        _factory(_WRITE_DONE), cwd, kind="k", tool="t", key="k1", arg_hash="AH"
    )
    _wait_terminal(store, cwd, a["job_id"])
    store.discard(cwd, a["job_id"])  # tombstone survives this
    b = store.start_idempotent(
        _factory(_WRITE_DONE), cwd, kind="k", tool="t", key="k1", arg_hash="AH"
    )
    assert b["kind"] == "unavailable"


def test_idempotent_default_extra_carries_only_digest(tmp_path):
    store = _store(tmp_path)
    cwd = str(tmp_path)
    out = store.start_idempotent(
        _factory(_WRITE_DONE), cwd, kind="k", tool="t", key="k1", arg_hash="AH"
    )
    _wait_terminal(store, cwd, out["job_id"])
    extra = store.status(cwd, out["job_id"])["extra"]
    assert set(extra) == {"idempotency_key_digest"}
    assert extra["idempotency_key_digest"] == idempotency.key_digest("t", "k1")


def test_idempotent_extra_merges_with_digest(tmp_path):
    store = _store(tmp_path)
    cwd = str(tmp_path)
    out = store.start_idempotent(
        _factory(_WRITE_DONE),
        cwd,
        kind="k",
        tool="t",
        key="k1",
        arg_hash="AH",
        extra={"result_format": 7, "other": "x"},
    )
    _wait_terminal(store, cwd, out["job_id"])
    extra = store.status(cwd, out["job_id"])["extra"]
    assert extra["result_format"] == 7
    assert extra["other"] == "x"
    assert extra["idempotency_key_digest"] == idempotency.key_digest("t", "k1")


def test_idempotent_empty_extra_is_default(tmp_path):
    store = _store(tmp_path)
    cwd = str(tmp_path)
    out = store.start_idempotent(
        _factory(_WRITE_DONE), cwd, kind="k", tool="t", key="k1", arg_hash="AH", extra={}
    )
    _wait_terminal(store, cwd, out["job_id"])
    extra = store.status(cwd, out["job_id"])["extra"]
    assert set(extra) == {"idempotency_key_digest"}


def test_idempotent_extra_cannot_override_digest(tmp_path):
    # The digest is protocol data the store owns; a colliding caller key loses.
    store = _store(tmp_path)
    cwd = str(tmp_path)
    out = store.start_idempotent(
        _factory(_WRITE_DONE),
        cwd,
        kind="k",
        tool="t",
        key="k1",
        arg_hash="AH",
        extra={"idempotency_key_digest": "forged"},
    )
    _wait_terminal(store, cwd, out["job_id"])
    extra = store.status(cwd, out["job_id"])["extra"]
    assert extra["idempotency_key_digest"] == idempotency.key_digest("t", "k1")


def test_idempotent_extra_does_not_mutate_caller_dict(tmp_path):
    store = _store(tmp_path)
    cwd = str(tmp_path)
    supplied = {"result_format": 1}
    out = store.start_idempotent(
        _factory(_WRITE_DONE),
        cwd,
        kind="k",
        tool="t",
        key="k1",
        arg_hash="AH",
        extra=supplied,
    )
    _wait_terminal(store, cwd, out["job_id"])
    assert supplied == {"result_format": 1}


def test_idem_dir_excluded_from_listing_and_count_cap(tmp_path):
    store = _store(tmp_path, max_count=1)
    cwd = str(tmp_path)
    a = store.start_idempotent(
        _factory(_WRITE_DONE), cwd, kind="k", tool="t", key="k1", arg_hash="AH"
    )
    _wait_terminal(store, cwd, a["job_id"])
    jobs = store.list_jobs(cwd)
    assert [j["job_id"] for j in jobs] == [a["job_id"]]  # .idem is not a job


def test_idempotent_lock_timeout_degrades_to_in_progress(tmp_path):
    # A sibling process holding the cross-process index flock must not hang a keyed
    # start: with a bounded lock_timeout it degrades to a retryable in_progress and
    # spawns no job (zero spend), rather than blocking the caller indefinitely.
    import fcntl
    import os

    store = _store(tmp_path)
    cwd = str(tmp_path)
    idx = store._idem_index(cwd)
    idx_dir = idx.dir
    idx_dir.mkdir(parents=True, exist_ok=True)
    fd = os.open(idx_dir / ".lock", os.O_CREAT | os.O_RDWR, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX)  # stand in for a sibling holding the lock
    try:
        start = time.monotonic()
        out = store.start_idempotent(
            _factory(_SLEEP),
            cwd,
            kind="k",
            tool="consult",
            key="k1",
            arg_hash="AH",
            lock_timeout=0.2,
        )
        elapsed = time.monotonic() - start
        assert out["kind"] == "in_progress"
        assert elapsed < 2.0  # bounded, not hung on the unbounded flock
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)
    assert store.list_jobs(cwd) == []  # no paid job spawned under contention


@pytest.mark.parametrize("existing", [False, True], ids=["fresh", "replay"])
def test_idempotent_record_lock_contention_degrades_to_in_progress(tmp_path, existing):
    # The record lock is bounded by the same lock_timeout (#237): a sibling holding only
    # .records.lock must not park a keyed start, whether it would spawn or replay.
    import fcntl

    store = _store(tmp_path)
    cwd = str(tmp_path)
    if existing:
        first = store.start_idempotent(
            _factory(_WRITE_DONE), cwd, kind="k", tool="consult", key="k1", arg_hash="AH"
        )
        assert _wait_terminal(store, cwd, first["job_id"]) == "done"
    store._ws_dir(cwd).mkdir(parents=True, exist_ok=True)
    fd = os.open(store._ws_dir(cwd) / ".records.lock", os.O_CREAT | os.O_RDWR, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX)  # stand in for a sibling process mid-delete
    try:
        start = time.monotonic()
        out = store.start_idempotent(
            _factory(_SLEEP),
            cwd,
            kind="k",
            tool="consult",
            key="k1",
            arg_hash="AH",
            lock_timeout=0.2,
        )
        assert out["kind"] == "in_progress"
        assert time.monotonic() - start < 2.0  # bounded, not hung on the record lock
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)
    assert len(store.list_jobs(cwd)) == int(existing)  # nothing spawned under contention


def test_a_record_lock_that_cannot_be_opened_never_runs_the_section_unlocked(tmp_path, monkeypatch):
    # Running unlocked would reopen the #237 window against every other process, so a
    # lock file that cannot be opened fails the call instead.
    store, cwd, job_id, jd = _done_job(tmp_path)
    real_open = os.open

    def no_lock(path, *args, **kwargs):
        if Path(path).name == ".records.lock":
            raise PermissionError("open denied")
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(os, "open", no_lock)
    with pytest.raises(PermissionError):
        store.discard(cwd, job_id)
    monkeypatch.undo()
    assert {"meta.json", "result.json"} <= {p.name for p in jd.iterdir()}


def test_idempotent_process_lock_contention_degrades_to_in_progress(tmp_path):
    # The process-local _LOCK is bounded too (#199): if a peer thread holds it (itself
    # likely stuck on the cross-process flock), a keyed start degrades to in_progress
    # rather than parking this worker on _LOCK indefinitely.
    import threading

    from amicus.jobs import store as job_store

    store = _store(tmp_path)
    cwd = str(tmp_path)
    held = threading.Event()
    release = threading.Event()

    def hold_lock():
        with job_store._LOCK:
            held.set()
            release.wait(5.0)

    t = threading.Thread(target=hold_lock)
    t.start()
    try:
        assert held.wait(5.0)  # peer now holds _LOCK
        start = time.monotonic()
        out = store.start_idempotent(
            _factory(_SLEEP),
            cwd,
            kind="k",
            tool="consult",
            key="k1",
            arg_hash="AH",
            lock_timeout=0.2,
        )
        assert out["kind"] == "in_progress"
        assert time.monotonic() - start < 2.0  # bounded, not parked on _LOCK
    finally:
        release.set()
        t.join()
    assert store.list_jobs(cwd) == []


@pytest.mark.parametrize("bad", [-1.0, float("nan"), float("inf")])
def test_idempotent_rejects_non_finite_lock_timeout(tmp_path, bad):
    store = _store(tmp_path)
    with pytest.raises(ValueError):
        store.start_idempotent(
            _factory(_SLEEP),
            str(tmp_path),
            kind="k",
            tool="t",
            key="k1",
            arg_hash="AH",
            lock_timeout=bad,
        )


def test_idempotent_publish_failure_returns_running_job(tmp_path, monkeypatch, caplog):
    # A publish() failure happens AFTER the paid worker is spawned. It must not be
    # reported as "failed to start" (false, and a retry would double-spend): the
    # caller gets the real running handle, and a same-key retry fails closed (#200).
    from amicus.jobs import idempotency

    store = _store(tmp_path)
    cwd = str(tmp_path)
    monkeypatch.setattr(idempotency.IdempotencyIndex, "publish", _raise_oserror("publish failed"))
    with caplog.at_level("ERROR"):
        out = store.start_idempotent(
            _factory(_SLEEP), cwd, kind="k", tool="consult", key="k1", arg_hash="AH"
        )
    assert out["kind"] == "created" and out["job_id"]  # real handle, not a failure
    assert store.status(cwd, out["job_id"]) is not None  # worker really spawned
    assert len(store.list_jobs(cwd)) == 1  # spawned exactly once
    assert any(out["job_id"] in r.getMessage() for r in caplog.records)  # logged
    retry = store.start_idempotent(
        _factory(_SLEEP), cwd, kind="k", tool="consult", key="k1", arg_hash="AH"
    )
    assert retry["kind"] == idempotency.IN_PROGRESS  # fails closed, no double-spend
    store.cancel(cwd, out["job_id"])


# --- result_ok stamping (#335) -------------------------------------------------
# The store stamps a done record's producer-declared outcome (`result.json`'s
# top-level boolean `ok`) into meta at finalization, so status/list can flag a
# stored failure without re-parsing the envelope. null = running, no stored
# envelope, an unclassifiable payload, or a record finalized before the stamp.

_WRITE_ERROR = (
    "import json; open('result.json','w').write("
    "json.dumps({'ok': False, 'tool': 't', 'error': {'code': 'timeout'}}))"
)
_WRITE_NO_OK = "import json; open('result.json','w').write(json.dumps({'tool': 't'}))"
# A sloppy producer that writes `ok: 1` instead of `ok: true`: since Python's bool is an
# int subtype, `isinstance(ok, bool)` — not truthiness — is what keeps this None.
_WRITE_INT_OK = "import json; open('result.json','w').write(json.dumps({'ok': 1, 'tool': 't'}))"


def test_result_ok_true_for_stored_success(tmp_path):
    store = _store(tmp_path)
    cwd = str(tmp_path)
    job_id, _ = store.start(_factory(_WRITE_DONE), cwd, kind="delegate")
    assert _wait_terminal(store, cwd, job_id) == "done"
    assert store.status(cwd, job_id)["result_ok"] is True
    assert store.list_jobs(cwd)[0]["result_ok"] is True  # same on the list surface


def test_result_ok_false_for_stored_error(tmp_path):
    store = _store(tmp_path)
    cwd = str(tmp_path)
    job_id, _ = store.start(_factory(_WRITE_ERROR), cwd, kind="consult")
    assert _wait_terminal(store, cwd, job_id) == "done"
    assert store.status(cwd, job_id)["result_ok"] is False
    assert store.list_jobs(cwd)[0]["result_ok"] is False


def test_result_ok_null_for_unclassifiable_payload(tmp_path):
    # A stored object without a boolean `ok` is not classifiable -> null, never guessed.
    store = _store(tmp_path)
    cwd = str(tmp_path)
    job_id, _ = store.start(_factory(_WRITE_NO_OK), cwd, kind="k")
    assert _wait_terminal(store, cwd, job_id) == "done"
    assert store.status(cwd, job_id)["result_ok"] is None


def test_result_ok_null_for_non_bool_ok_value(tmp_path):
    # `ok: 1` is truthy but not a real boolean; the isinstance guard (not truthiness)
    # must classify it as unclassifiable -> None, never True.
    store = _store(tmp_path)
    cwd = str(tmp_path)
    job_id, _ = store.start(_factory(_WRITE_INT_OK), cwd, kind="k")
    assert _wait_terminal(store, cwd, job_id) == "done"
    assert store.status(cwd, job_id)["result_ok"] is None


def test_result_ok_null_when_stamped_value_is_corrupt(tmp_path):
    # The read guard degrades a present-but-non-bool stamp (corrupt meta) to None rather
    # than surfacing it — a mutant dropping the isinstance check would fail here.
    store = _store(tmp_path)
    cwd = str(tmp_path)
    job_id, _ = store.start(_factory(_WRITE_DONE), cwd, kind="k")
    assert _wait_terminal(store, cwd, job_id) == "done"
    jd = store._job_dir(cwd, job_id)
    meta = json.loads((jd / "meta.json").read_text())
    meta["result_ok"] = "yes"  # not a bool
    (jd / "meta.json").write_text(json.dumps(meta))
    assert store.status(cwd, job_id)["result_ok"] is None


def test_result_ok_null_while_running(tmp_path):
    store = _store(tmp_path)
    cwd = str(tmp_path)
    job_id, _ = store.start(_factory("import time; time.sleep(30)"), cwd, kind="k")
    try:
        st = store.status(cwd, job_id)
        assert st["status"] == "running"
        assert st["result_ok"] is None
    finally:
        store.cancel(cwd, job_id)


def test_result_ok_null_for_failed_without_envelope(tmp_path):
    store = _store(tmp_path)
    cwd = str(tmp_path)
    job_id, _ = store.start(_factory("raise SystemExit(1)"), cwd, kind="k")
    assert _wait_terminal(store, cwd, job_id) == "failed"
    assert store.status(cwd, job_id)["result_ok"] is None


def test_result_ok_not_backfilled_onto_prestamp_record(tmp_path):
    # A record finalized by a release predating this feature carries no stamp; the
    # store reports null and never re-derives it (mirrors server_version's never-
    # backfilled posture), even though result.json is still readable.
    store = _store(tmp_path)
    cwd = str(tmp_path)
    job_id, _ = store.start(_factory(_WRITE_DONE), cwd, kind="k")
    assert _wait_terminal(store, cwd, job_id) == "done"
    jd = store._job_dir(cwd, job_id)
    meta = json.loads((jd / "meta.json").read_text())
    assert meta["result_ok"] is True  # stamped once, at finalization
    del meta["result_ok"]  # simulate a pre-feature record (completed_epoch already set)
    (jd / "meta.json").write_text(json.dumps(meta))
    assert store.status(cwd, job_id)["result_ok"] is None


def test_result_ok_stamped_when_worker_completes_during_cancel_grace(tmp_path, monkeypatch):
    # The one done-transition outside _status_of: the worker finishes during the
    # cancel grace window. Its stored outcome must be stamped too.
    store = _store(tmp_path)
    cwd = str(tmp_path)
    job_id, _ = store.start(_factory("import time; time.sleep(30)"), cwd, kind="k")
    jd = store._job_dir(cwd, job_id)

    def fake_terminate(pid, grace_seconds, **kwargs):
        (jd / "result.json").write_text('{"ok": false, "tool": "t", "error": {"code": "x"}}')
        job_store._kill_pid_tree(pid)

    monkeypatch.setattr(job_store, "_terminate_pid_tree", fake_terminate)
    st = store.cancel(cwd, job_id)
    assert st["status"] == "done"  # completed result preserved, not masked as cancelled
    assert st["result_ok"] is False


def test_start_streams_stdin_text_without_persisting_it(tmp_path: Path):
    """stdin_text reaches the worker over a pipe and never lands in the record —
    the transport for bridges whose prompts must stay off disk and off argv."""
    store = job_store.JobStore(
        root=tmp_path / "jobs", ttl_seconds=3600, max_seconds=60, max_count=10
    )
    cwd = str(tmp_path)
    secret = "the-secret-prompt-text"
    marker = tmp_path / "echoed.txt"
    code = f"import sys, pathlib; pathlib.Path({str(marker)!r}).write_text(sys.stdin.read())"

    job_id, _ = store.start(
        lambda jd: [sys.executable, "-c", code], cwd, kind="consult", stdin_text=secret
    )
    deadline = time.time() + 10
    while time.time() < deadline and not marker.exists():
        time.sleep(0.05)
    assert marker.read_text() == secret

    # Nothing under the record carries the prompt.
    jd = store._job_dir(cwd, job_id)
    for f in jd.rglob("*"):
        if f.is_file():
            assert secret not in f.read_text(errors="replace"), f


def test_start_without_stdin_text_gives_worker_devnull(tmp_path: Path):
    store = job_store.JobStore(
        root=tmp_path / "jobs", ttl_seconds=3600, max_seconds=60, max_count=10
    )
    cwd = str(tmp_path)
    marker = tmp_path / "read.txt"
    code = f"import sys, pathlib; pathlib.Path({str(marker)!r}).write_text(repr(sys.stdin.read()))"
    store.start(lambda jd: [sys.executable, "-c", code], cwd, kind="consult")
    deadline = time.time() + 10
    while time.time() < deadline and not marker.exists():
        time.sleep(0.05)
    assert marker.read_text() == "''"  # DEVNULL: immediate EOF, no hang


# ---------------------------------------------------------------- job-id confinement


def _plant_decoy_record(decoy: Path) -> None:
    """A directory shaped exactly like a live done job record. terminal_status is
    set and completed_epoch is fresh (not expired), so an unguarded store that
    reaches it would REPORT it via status() and DELETE it via discard()."""
    decoy.mkdir(parents=True)
    now = time.time()
    (decoy / "meta.json").write_text(
        json.dumps(
            {
                "job_id": decoy.name,
                "kind": "consult",
                "terminal_status": "done",
                "result_ok": True,
                "started_epoch": now - 5,
                "completed_epoch": now,
                "started_at": "2026-01-01T00:00:00+00:00",
            }
        )
    )
    (decoy / "result.json").write_text(json.dumps({"ok": True, "tool": "t"}))


def test_traversal_job_id_cannot_reach_records_outside_the_store(tmp_path: Path):
    """A job id is used verbatim as a path component, so a traversal-shaped id must
    read as not-found — never resolve to (or delete) a record outside the store."""
    store = _store(tmp_path)
    cwd = str(tmp_path / "workspace")
    Path(cwd).mkdir()
    ws = store._ws_dir(cwd)
    ws.mkdir(parents=True)

    decoy = tmp_path / "outside" / "decoy"
    _plant_decoy_record(decoy)
    traversal_id = os.path.relpath(decoy, ws)

    # Instrument check: the unguarded join really does resolve to the decoy record,
    # so the not-found assertions below could have failed (and do, if the guard is
    # removed — status() would report the decoy and discard() would delete it).
    assert (ws / traversal_id / "meta.json").resolve() == (decoy / "meta.json").resolve()
    assert (ws / traversal_id / "meta.json").is_file()

    assert store.status(cwd, traversal_id) is None
    assert store.result_payload(cwd, traversal_id) == (None, None)
    assert store.cancel(cwd, traversal_id) is None
    assert store.discard(cwd, traversal_id) is DiscardOutcome.MISSING

    # The decoy record is untouched.
    assert (decoy / "meta.json").is_file()
    assert (decoy / "result.json").is_file()


@pytest.mark.parametrize(
    "bad_id",
    [
        "",
        "abc",
        "0123456789abcdef0123456789abcde",  # 31 chars
        "0123456789abcdef0123456789abcdef0",  # 33 chars
        "0123456789ABCDEF0123456789ABCDEF",  # uppercase: never minted
        "0123456789abcdef/123456789abcdef",  # separator
        "..",
    ],
)
def test_malformed_job_ids_read_as_not_found_everywhere(tmp_path: Path, bad_id: str):
    """Every public lookup screens the id shape before the filesystem join; a
    malformed id is by construction not a job this store started."""
    store = _store(tmp_path)
    cwd = str(tmp_path)
    assert store.status(cwd, bad_id) is None
    assert store.result_payload(cwd, bad_id) == (None, None)
    assert store.cancel(cwd, bad_id) is None
    assert store.discard(cwd, bad_id) is DiscardOutcome.MISSING


def test_job_dir_raises_on_malformed_id(tmp_path: Path):
    """The join itself is the backstop: no internal path can put a non-minted
    shape on the filesystem even if a future caller skips the screen."""
    store = _store(tmp_path)
    with pytest.raises(ValueError, match="32 lowercase hexadecimal"):
        store._job_dir(str(tmp_path), "../escape")


def test_job_dir_accepts_the_minted_shape(tmp_path: Path):
    store = _store(tmp_path)
    jd = store._job_dir(str(tmp_path), "0123456789abcdef0123456789abcdef")
    assert jd.name == "0123456789abcdef0123456789abcdef"


def test_list_orders_equal_epochs_by_job_id(tmp_path):
    """#249: a cursor needs a total order, and started_epoch alone can tie (time.time()
    resolution), so job_id breaks the tie; both descend. The tie is written into each
    record rather than by patching time.time, which store.py reaches through the global
    `time` module, so a patch there would move the whole process's clock."""
    store = _store(tmp_path)
    cwd = str(tmp_path)
    ids = []
    for _ in range(4):
        jid, _ = store.start(_factory(_WRITE_DONE), cwd, kind="k")
        _wait_terminal(store, cwd, jid)
        ids.append(jid)
    for jd in store._job_dirs(store._ws_dir(cwd)):
        meta = store._read_meta(jd)
        assert meta is not None
        meta["started_epoch"] = 1_700_000_000.0
        store._write_meta(jd, meta)
    listed = [j["job_id"] for j in store.list_jobs(cwd)]
    assert listed == sorted(ids, reverse=True)


# ---------------------------------------------------------------------------
# #280: a finished job's done outcome is stamped once and never re-derived from
# result.json, so a transient read error on the stored result cannot turn it failed.


def _deny_result_read(monkeypatch, jd: Path, exc: type[OSError] = PermissionError) -> None:
    """Make result.json unreadable the way a permission blip or EIO would: the file is
    present, the open fails. FileNotFoundError is deliberately not an option here, since
    an absent result is a different fact (the job produced none)."""
    real_read_text = Path.read_text

    def denied(self, *args, **kwargs):
        if self == jd / "result.json":
            raise exc("result read denied")
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", denied)


def test_done_stamps_terminal_status(tmp_path):
    # The one done-transition in _status_of stamps the outcome, as cancel's already does,
    # so later reads short-circuit on the stamp rather than re-reading result.json.
    _store_, _cwd, _job_id, jd = _done_job(tmp_path)
    meta = json.loads((jd / "meta.json").read_text())
    assert meta["terminal_status"] == "done"
    assert meta["result_ok"] is True
    assert meta["completed_epoch"] is not None


def test_done_record_stays_done_when_its_result_is_unreadable(tmp_path, monkeypatch):
    # #280: before the stamp, this read returned failed, and amicus_job_result then told
    # the caller to start a new paid job for a result that still existed.
    store, cwd, job_id, jd = _done_job(tmp_path)
    _deny_result_read(monkeypatch, jd)
    st = store.status(cwd, job_id)
    assert st["status"] == "done"
    assert st["result_available"] is True
    assert st["result_ok"] is True
    assert [j["status"] for j in store.list_jobs(cwd)] == ["done"]
    monkeypatch.undo()
    _assert_still_done(store, cwd, job_id)


def test_count_cap_never_evicts_an_undelivered_result_it_cannot_read(tmp_path, monkeypatch):
    # The #244 guarantee must hold through a read error too: an undelivered done result
    # is neither reclassified as evictable nor deleted; the new start is refused.
    store = _store(tmp_path, max_count=1)
    cwd = str(tmp_path)
    first, _ = store.start(_factory(_WRITE_DONE), cwd, kind="k")
    assert _wait_terminal(store, cwd, first) == "done"
    jd = store._job_dir(cwd, first)
    _deny_result_read(monkeypatch, jd)
    with pytest.raises(JobCapReached):
        store.start(_factory(_WRITE_DONE), cwd, kind="k")
    monkeypatch.undo()
    _assert_still_done(store, cwd, first)


def test_done_marker_backfilled_onto_prestamp_record(tmp_path):
    # A record finalized by a release before the stamp has completed_epoch and a readable
    # result but no terminal_status. The marker is written on the next read, and nothing
    # else is: the completion clock is kept and result_ok stays as it was, which for a
    # record that never had one is absent (never backfilled, as the test above pins).
    store, cwd, job_id, jd = _done_job(tmp_path)
    meta = json.loads((jd / "meta.json").read_text())
    completed = meta["completed_epoch"]
    meta["terminal_status"] = None
    del meta["result_ok"]
    (jd / "meta.json").write_text(json.dumps(meta))
    st = store.status(cwd, job_id)
    assert st["status"] == "done" and st["result_ok"] is None
    after = json.loads((jd / "meta.json").read_text())
    assert after["terminal_status"] == "done"
    assert after["completed_epoch"] == completed
    assert "result_ok" not in after


def _unobserved_done(store: JobStore, cwd: str, job_id: str, monkeypatch) -> Path:
    """Let a worker finish while every read of its result.json is denied, so the record
    is the one #280 is about on its first observation: result present, nothing stamped.
    Returns once a status read raises; a read before the worker exits says running."""
    jd = store._job_dir(cwd, job_id)
    _deny_result_read(monkeypatch, jd)
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        try:
            st = store.status(cwd, job_id)
        except ResultUnreadable:
            return jd
        assert st is not None and st["status"] == "running"
        time.sleep(0.02)
    raise AssertionError("worker did not finish in time")


def _unstamped(jd: Path) -> None:
    meta = json.loads((jd / "meta.json").read_text())
    assert meta["terminal_status"] is None
    assert meta["completed_epoch"] is None
    assert "result_ok" not in meta


def test_first_observation_of_an_unreadable_result_stamps_nothing(tmp_path, monkeypatch):
    # The record is neither finalized as failed (its completion clock is not started) nor
    # served; once the file reads back, the first successful read stamps done with its
    # own result_ok, exactly as if the blip had never happened.
    store = _store(tmp_path)
    cwd = str(tmp_path)
    job_id, _ = store.start(_factory(_WRITE_DONE), cwd, kind="k")
    jd = _unobserved_done(store, cwd, job_id, monkeypatch)
    _unstamped(jd)
    with pytest.raises(ResultUnreadable):
        store.result_payload(cwd, job_id)
    with pytest.raises(ResultUnreadable):
        store.list_jobs(cwd)
    _unstamped(jd)
    monkeypatch.undo()
    st = store.status(cwd, job_id)
    assert st["status"] == "done" and st["result_ok"] is True
    assert json.loads((jd / "meta.json").read_text())["terminal_status"] == "done"
    _assert_still_done(store, cwd, job_id)


def test_unreadable_result_is_not_finalized_as_timeout(tmp_path, monkeypatch):
    # The deadline path's result-first read (test_timeout_grace_completion_prefers_result)
    # must not read an unreadable result as absent and stamp timeout over it.
    store = _store(tmp_path)
    cwd = str(tmp_path)
    job_id, _ = store.start(_factory(_SLEEP), cwd, kind="k")
    jd = store._job_dir(cwd, job_id)
    meta = store._read_meta(jd)
    pid = meta["pid"]
    try:
        meta["deadline_epoch"] = time.time() - 1  # already overran
        store._write_meta(jd, meta)
        (jd / "result.json").write_text('{"ok": true, "tool": "t"}')
        monkeypatch.setattr(job_store, "_terminate_pid_tree", lambda *a, **k: None)
        _deny_result_read(monkeypatch, jd)
        with pytest.raises(ResultUnreadable):
            store.status(cwd, job_id)
        _unstamped(jd)
        monkeypatch.undo()
        monkeypatch.setattr(job_store, "_terminate_pid_tree", lambda *a, **k: None)
        assert store.status(cwd, job_id)["status"] == "done"
    finally:
        job_store._kill_pid_tree(pid)


def test_discard_never_deletes_a_record_whose_result_it_cannot_read(tmp_path, monkeypatch):
    # A consume that read the record as failed (as it did before #280) and now revalidates
    # under a read error must not delete the result: the named state is unverifiable.
    store = _store(tmp_path)
    cwd = str(tmp_path)
    job_id, _ = store.start(_factory(_WRITE_DONE), cwd, kind="k")
    jd = _unobserved_done(store, cwd, job_id, monkeypatch)
    assert store.discard(cwd, job_id, expected="failed") is DiscardOutcome.DELETE_FAILED
    assert store.discard(cwd, job_id) is DiscardOutcome.DELETE_FAILED
    assert (jd / "result.json").exists()
    _unstamped(jd)
    monkeypatch.undo()
    _assert_still_done(store, cwd, job_id)
    assert store.discard(cwd, job_id) is DiscardOutcome.REMOVED


def test_cancel_does_not_finalize_a_stopped_worker_whose_result_is_unreadable(
    tmp_path, monkeypatch
):
    # The post-termination read (test_result_ok_stamped_when_worker_completes_during_
    # cancel_grace) finds a result it cannot read: the record is left unfinalized rather
    # than stamped cancelled over a result that is there.
    store = _store(tmp_path)
    cwd = str(tmp_path)
    job_id, _ = store.start(_factory(_SLEEP), cwd, kind="k")
    jd = store._job_dir(cwd, job_id)

    def fake_terminate(pid, grace_seconds, **kwargs):
        (jd / "result.json").write_text('{"ok": true, "tool": "t"}')
        job_store._kill_pid_tree(pid)
        _deny_result_read(monkeypatch, jd)

    monkeypatch.setattr(job_store, "_terminate_pid_tree", fake_terminate)
    with pytest.raises(ResultUnreadable):
        store.cancel(cwd, job_id)
    _unstamped(jd)
    monkeypatch.undo()
    st = store.cancel(cwd, job_id)  # idempotent: a finished job is returned, not signalled
    assert st["status"] == "done" and st["result_ok"] is True


def test_cancel_propagates_an_unreadable_result_before_signalling(tmp_path, monkeypatch):
    store = _store(tmp_path)
    cwd = str(tmp_path)
    job_id, _ = store.start(_factory(_WRITE_DONE), cwd, kind="k")
    jd = _unobserved_done(store, cwd, job_id, monkeypatch)
    with pytest.raises(ResultUnreadable):
        store.cancel(cwd, job_id)
    _unstamped(jd)


def test_unreadable_record_is_held_by_the_cap_and_never_evicted(tmp_path, monkeypatch):
    # Unobserved, it may be exactly the undelivered result #244 protects, so it counts
    # as held and the new start is refused rather than paid for over its deletion.
    store = _store(tmp_path, max_count=1)
    cwd = str(tmp_path)
    first, _ = store.start(_factory(_WRITE_DONE), cwd, kind="k")
    jd = _unobserved_done(store, cwd, first, monkeypatch)
    with pytest.raises(JobCapReached):
        store.start(_factory(_WRITE_DONE), cwd, kind="k")
    assert (jd / "result.json").exists()
    monkeypatch.undo()
    _assert_still_done(store, cwd, first)


def test_unreadable_record_is_kept_until_its_retention_bound(tmp_path, monkeypatch):
    # Before the TTL the reaper keeps it (nothing has been able to say it is not a
    # result); past it, aged from its deadline since no completion clock was stamped, it
    # goes like any finalized record, so it cannot outlive the disclosed retention. A
    # start older than the TTL alone is not past it: a job that ran longer than the TTL
    # would otherwise be expired the moment it finished (PR #296 review).
    store = _store(tmp_path, ttl_seconds=3600)
    cwd = str(tmp_path)
    job_id, _ = store.start(_factory(_WRITE_DONE), cwd, kind="k")
    jd = _unobserved_done(store, cwd, job_id, monkeypatch)
    store._reap_workspace(cwd)
    assert (jd / "result.json").exists()
    meta = json.loads((jd / "meta.json").read_text())
    meta["started_epoch"] = time.time() - 10_000  # outran the TTL; deadline still ahead
    store._write_meta(jd, meta)
    store._reap_workspace(cwd)
    assert (jd / "result.json").exists()
    with pytest.raises(ResultUnreadable):
        store.status(cwd, job_id)
    meta["deadline_epoch"] = time.time() - 10_000
    store._write_meta(jd, meta)
    store._reap_workspace(cwd)
    assert store._gone(jd)


def test_expired_legacy_record_with_an_unreadable_result_is_reaped_on_read(tmp_path, monkeypatch):
    # A record finalized by an older release (completed_epoch set, no terminal_status)
    # whose result stops reading back past its TTL is removed on the next read, as any
    # expired record is, instead of raising forever.
    store, cwd, job_id, jd = _done_job(tmp_path)
    meta = json.loads((jd / "meta.json").read_text())
    meta["terminal_status"] = None
    meta["completed_epoch"] = time.time() - 10_000
    store._write_meta(jd, meta)
    _deny_result_read(monkeypatch, jd)
    assert store.status(cwd, job_id) is None
    assert store._gone(jd)


def test_idempotent_key_keeps_replaying_a_job_whose_result_is_unreadable(tmp_path, monkeypatch):
    # The index asks the store whether the backing job exists; an unreadable result is
    # reported as live, so the key replays to it (whose own reads say what is wrong)
    # rather than classifying it gone and letting a new paid run start under the key.
    store = _store(tmp_path)
    cwd = str(tmp_path)
    kw = dict(kind="k", tool="consult", key="k1", arg_hash="AH")
    first = store.start_idempotent(_factory(_WRITE_DONE), cwd, **kw)
    assert first["kind"] == "created"
    _unobserved_done(store, cwd, first["job_id"], monkeypatch)
    again = store.start_idempotent(_factory(_WRITE_DONE), cwd, **kw)
    assert again == {"kind": "replay", "job_id": first["job_id"]}
    assert len(store._job_dirs(store._ws_dir(cwd))) == 1


def test_expired_unstamped_record_with_an_unreadable_result_is_reaped_on_read(
    tmp_path, monkeypatch
):
    # Review finding: the direct read used the completion clock alone, which an unstamped
    # record has not got, so it raised on status forever where the reaper (aged from the
    # start) would have removed it. Both now apply one retention bound.
    store = _store(tmp_path, ttl_seconds=3600)
    cwd = str(tmp_path)
    job_id, _ = store.start(_factory(_WRITE_DONE), cwd, kind="k")
    jd = _unobserved_done(store, cwd, job_id, monkeypatch)
    meta = json.loads((jd / "meta.json").read_text())
    meta["started_epoch"] = time.time() - 10_000
    meta["deadline_epoch"] = time.time() - 10_000
    store._write_meta(jd, meta)
    assert store.status(cwd, job_id) is None
    assert store._gone(jd)


def _deny_meta_read(monkeypatch, jd: Path, exc: type[OSError] = PermissionError) -> None:
    """Make meta.json present but unreadable (#530), as ``_deny_result_read`` does for
    result.json: a missing meta.json is a different fact (not a record yet)."""
    real_read_text = Path.read_text

    def denied(self, *args, **kwargs):
        if self == jd / "meta.json":
            raise exc("meta read denied")
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", denied)


def test_count_cap_counts_and_keeps_a_record_whose_meta_cannot_be_read(tmp_path, monkeypatch):
    # #530: a failed record is evictable, but one whose meta.json cannot be read is
    # unknowable, so it holds its slot and is never deleted, as an unreadable result is.
    store = _store(tmp_path, max_count=1)
    cwd = str(tmp_path)
    first = _failed_job(store, cwd)
    jd = store._job_dir(cwd, first)
    _deny_meta_read(monkeypatch, jd, OSError)
    with pytest.raises(JobCapReached):
        store.start(_factory(_WRITE_DONE), cwd, kind="k")
    assert (jd / "meta.json").exists()


def test_a_record_whose_meta_cannot_be_read_is_never_reported_absent(tmp_path, monkeypatch):
    store = _store(tmp_path)
    cwd = str(tmp_path)
    first = _failed_job(store, cwd)
    jd = store._job_dir(cwd, first)
    _deny_meta_read(monkeypatch, jd)
    with pytest.raises(ResultUnreadable):
        store.status(cwd, first)
    with pytest.raises(ResultUnreadable):
        store.cancel(cwd, first)
    assert store.discard(cwd, first, expected="failed") is DiscardOutcome.DELETE_FAILED
    facts = store._resolve_job_facts(cwd, first)
    assert facts is not None and facts.exists and not facts.terminal
    with pytest.raises(job_store.MetaUnreadable):
        store.list_jobs(cwd)  # never omitted: a cursor would skip it for good
    assert (jd / "meta.json").exists()
    monkeypatch.undo()
    assert store.status(cwd, first)["status"] == "failed"


def test_cancel_whose_meta_read_fails_after_signalling_finalizes_nothing(tmp_path, monkeypatch):
    # #530: the post-termination re-read fails on meta.json. The worker was signalled, so
    # the error says so; nothing is stamped cancelled and nothing is deleted.
    store = _store(tmp_path)
    cwd = str(tmp_path)
    job_id, _ = store.start(_factory("import time; time.sleep(30)"), cwd, kind="k")
    jd = store._job_dir(cwd, job_id)
    pid = store._read_meta(jd)["pid"]
    try:
        monkeypatch.setattr(
            job_store, "_terminate_pid_tree", lambda *a, **k: _deny_meta_read(monkeypatch, jd)
        )
        with pytest.raises(job_store.MetaUnreadable) as info:
            store.cancel(cwd, job_id)
        assert info.value.signalled is True
        monkeypatch.undo()
        meta = json.loads((jd / "meta.json").read_text())
        assert meta["terminal_status"] is None
    finally:
        job_store._terminate_pid_tree(pid, grace_seconds=0.0)


# ---------------------------------------------------------------- worker reaping (#658)


def test_a_detached_worker_is_reaped_without_a_status_poll(tmp_path: Path):
    """The supervisor thread reaps a worker the moment it exits, so an idle server
    never holds a zombie and the worker's Popen is not collected while running."""
    store = _store(tmp_path)
    cwd = str(tmp_path)
    job_id, _ = store.start(_factory(_WRITE_DONE), cwd, kind="consult")
    jd = store._job_dir(cwd, job_id)
    pid = json.loads((jd / "meta.json").read_text())["pid"]
    # Watch the supervisor's record rather than calling waitpid, which would race it.
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and pid not in job_store._REAPED:
        time.sleep(0.02)
    assert pid in job_store._REAPED, "the worker was not reaped without a status poll"
    with pytest.raises(ChildProcessError):
        os.waitpid(pid, os.WNOHANG)


def test_a_reaped_worker_pid_reused_by_another_process_is_not_running(tmp_path, monkeypatch):
    """Once the supervisor frees the PID, an unrelated process may take it: the owned
    job must still read as finished, so cancel or a deadline never signals that PID."""
    store = _store(tmp_path)
    cwd = str(tmp_path)
    job_id, _ = store.start(_factory(_WRITE_DONE), cwd, kind="consult")
    jd = store._job_dir(cwd, job_id)
    meta = json.loads((jd / "meta.json").read_text())
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and meta["pid"] not in job_store._REAPED:
        time.sleep(0.02)
    monkeypatch.setattr(job_store, "_pid_alive", lambda _pid: True)  # the PID was reused
    assert not job_store._is_running(meta["pid"])
    assert not store._job_running(jd, meta)


def test_write_stdin_closes_the_pipe_when_the_write_fails():
    class _Stdin:
        closed = False

        def write(self, _text: str) -> None:
            raise BrokenPipeError

        def close(self) -> None:
            self.closed = True

    class _Proc:
        stdin = _Stdin()

    proc = _Proc()
    job_store._write_stdin(proc, "prompt")  # type: ignore[arg-type]
    assert proc.stdin.closed
