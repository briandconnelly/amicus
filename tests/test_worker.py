"""python -m amicus._worker: spec + stdin inputs → run_request → result.json; crash sink."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import signal
import subprocess
import sys
import threading

import pytest
from tests.conftest import spawned_server_env
from tests.support import fakeplugin

from amicus import _worker, errors, obs
from amicus.request import RunSpec

_PUBLIC = dict(
    backend="fake",
    kind="consult",
    tool="amicus_consult",
    cwd="/repo",
    workspace_source="param",
    roots_source="client",
    host_name="H",
    timeout_seconds=10,
    options={},
)


@pytest.fixture(autouse=True)
def _release_job_locks():
    """Close the job-lock descriptors `_worker.main` takes in this process. A real worker
    holds its lock until it exits; a test is not a worker process, so without this each one
    that runs `main` on a job directory leaves an open descriptor for the session (#152)."""
    before = list(_worker._held_locks)
    try:
        yield
    finally:
        for fd in [fd for fd in _worker._held_locks if fd not in before]:
            _worker._held_locks.remove(fd)
            os.close(fd)


def _job(tmp_path, **over):
    jd = tmp_path / "job"
    jd.mkdir()
    (jd / "spec.json").write_text(json.dumps({**_PUBLIC, **over}))
    return jd


def _use_fake_plugin(monkeypatch):
    monkeypatch.setattr(_worker, "load_plugin", fakeplugin.make_plugin)


def test_worker_runs_the_loop_with_the_streamed_inputs(tmp_path, monkeypatch):
    _use_fake_plugin(monkeypatch)
    seen = {}

    async def fake_run(spec, plugin, *, on_event=None, on_worktree_parent=None, **_):
        seen["spec"] = spec
        assert callable(on_event) and callable(on_worktree_parent)
        return {"ok": True, "tool": "amicus_consult", "summary": spec.question}

    monkeypatch.setattr(_worker, "run_request", fake_run)
    jd = _job(tmp_path)
    assert _worker.main([str(jd)], stdin_text=json.dumps({"question": "why?"})) == 0
    assert json.loads((jd / "result.json").read_text())["summary"] == "why?"
    assert isinstance(seen["spec"], RunSpec) and seen["spec"].question == "why?"
    assert "question" not in json.loads((jd / "spec.json").read_text())


def test_worker_crash_keeps_exception_text_out_of_the_stored_result(tmp_path, monkeypatch):
    _use_fake_plugin(monkeypatch)
    marker = "PROMPTMARKER56"

    async def boom(spec, *a, **k):
        raise RuntimeError(f"backend rejected {spec.question}")

    monkeypatch.setattr(_worker, "run_request", boom)
    jd = _job(tmp_path)
    assert _worker.main([str(jd)], stdin_text=json.dumps({"question": marker})) == 0
    stored = (jd / "result.json").read_text()
    out = json.loads(stored)
    assert (
        out["ok"] is False
        and out["error"]["code"] == "internal_error"
        and out["error"]["message"] == "background worker crashed: RuntimeError"
    )
    assert marker not in stored and out["meta"]["backend"] == "fake"


@pytest.mark.parametrize("keyed", [False, True])
def test_worker_stores_a_keyed_runs_temporary_error_as_non_temporary(tmp_path, monkeypatch, keyed):
    """#254: the same keyed call replays the stored record (ADR 0020), so the worker stores a
    keyed run's temporary error as non-temporary (ADR 0046); unkeyed, it is left as it was."""
    _use_fake_plugin(monkeypatch)

    async def boom(spec, *a, **k):
        raise RuntimeError("x")

    monkeypatch.setattr(_worker, "run_request", boom)
    jd = _job(tmp_path, keyed=keyed)
    assert _worker.main([str(jd)], stdin_text=json.dumps({"question": "q"})) == 0
    error = json.loads((jd / "result.json").read_text())["error"]
    assert error["code"] == "internal_error" and error["temporary"] is (not keyed)
    assert error["repair"]["alternative"].startswith(errors.KEYED_REPLAY_NOTE) is keyed


def test_worker_stores_a_keyed_error_as_non_temporary_before_its_spec_loads(tmp_path, monkeypatch):
    """A keyed job whose inputs fail to load never builds a RunSpec, but its spec.json already
    says it was keyed, so its stored crash is non-temporary too."""
    _use_fake_plugin(monkeypatch)
    jd = _job(tmp_path, keyed=True)
    assert _worker.main([str(jd)], stdin_text="not json") == 0
    error = json.loads((jd / "result.json").read_text())["error"]
    assert error["code"] == "internal_error" and error["temporary"] is False
    assert error["repair"]["alternative"].startswith(errors.KEYED_REPLAY_NOTE)


def test_worker_reports_an_unavailable_backend(tmp_path, monkeypatch):
    monkeypatch.setattr(_worker, "load_plugin", lambda backend_id: None)
    jd = _job(tmp_path, backend="nope")
    assert _worker.main([str(jd)], stdin_text="{}") == 0
    out = json.loads((jd / "result.json").read_text())
    assert out["error"]["code"] == "backend_unavailable"


def _spy_load_plugin(monkeypatch, calls: list[str]):
    def spy(backend_id):
        calls.append(backend_id)
        return fakeplugin.make_plugin(backend_id)

    monkeypatch.setattr(_worker, "load_plugin", spy)


def test_worker_refuses_undecodable_stdin(tmp_path, monkeypatch):
    plugin_calls: list[str] = []
    run_calls: list[str] = []
    _spy_load_plugin(monkeypatch, plugin_calls)

    async def fake_run(spec, plugin, *, on_event=None, on_worktree_parent=None, **_):
        run_calls.append("ran")
        return {"ok": True, "tool": "amicus_consult", "summary": "s"}

    monkeypatch.setattr(_worker, "run_request", fake_run)
    jd = _job(tmp_path)
    assert _worker.main([str(jd)], stdin_text="not json") == 0
    out = json.loads((jd / "result.json").read_text())
    assert out["ok"] is False and out["error"]["code"] == "internal_error"
    assert out["error"]["message"] == "background worker crashed: ValueError"
    assert "not json" not in out["error"]["message"]
    assert not plugin_calls and not run_calls


def test_worker_refuses_a_non_object_stdin_payload(tmp_path, monkeypatch):
    plugin_calls: list[str] = []
    run_calls: list[str] = []
    _spy_load_plugin(monkeypatch, plugin_calls)

    async def fake_run(spec, plugin, *, on_event=None, on_worktree_parent=None, **_):
        run_calls.append("ran")
        return {"ok": True, "tool": "amicus_consult", "summary": "s"}

    monkeypatch.setattr(_worker, "run_request", fake_run)
    jd = _job(tmp_path)
    assert _worker.main([str(jd)], stdin_text="[]") == 0
    out = json.loads((jd / "result.json").read_text())
    assert out["ok"] is False and out["error"]["code"] == "internal_error"
    assert out["error"]["message"] == "background worker crashed: ValueError"
    assert not plugin_calls and not run_calls


def test_worker_no_args_and_missing_spec(tmp_path):
    assert _worker.main([]) == 2
    empty = tmp_path / "nospec"
    empty.mkdir()
    assert _worker.main([str(empty)], stdin_text="{}") == 2


def test_worker_records_activity_and_cleanup_manifest(tmp_path, monkeypatch):
    _use_fake_plugin(monkeypatch)

    roots: list[str | None] = []

    async def fake_run(spec, plugin, *, on_event=None, on_worktree_parent=None, capture_root=None):
        roots.append(capture_root)
        on_worktree_parent("/tmp/amicus-wt-abc")
        on_worktree_parent("/state-capture/amicus-cap-abc")
        on_event('{"type":"x"}')
        on_event("not json")
        return {"ok": True, "tool": "amicus_consult", "summary": "s"}

    monkeypatch.setattr(_worker, "run_request", fake_run)
    jd = _job(tmp_path)
    _worker.main([str(jd)], stdin_text="{}")
    # A delegate declares its worktree parent and then its capture dir; both are kept.
    assert json.loads((jd / "cleanup.json").read_text()) == {
        "paths": ["/tmp/amicus-wt-abc", "/state-capture/amicus-cap-abc"]
    }
    # Named from the job dir's store root, not re-read from the environment.
    assert roots == [str(jd.parent.parent.with_name(f"{jd.parent.parent.name}-capture"))]
    assert json.loads((jd / "activity.json").read_text())["events_seen"] == 1


@pytest.mark.skipif(not hasattr(signal, "SIGTERM"), reason="POSIX only")
def test_worker_sigterm_cancels_cleanly_and_leaves_no_result(tmp_path, monkeypatch):
    _use_fake_plugin(monkeypatch)
    state = {"cleaned": False}

    async def fake_run(spec, plugin, *, on_event=None, on_worktree_parent=None, **_):
        try:
            await asyncio.sleep(10)
        finally:
            state["cleaned"] = True

    monkeypatch.setattr(_worker, "run_request", fake_run)
    jd = _job(tmp_path)
    threading.Timer(0.3, lambda: os.kill(os.getpid(), signal.SIGTERM)).start()
    assert _worker.main([str(jd)], stdin_text="{}") == 0
    assert state["cleaned"] and not (jd / "result.json").exists()


def test_worker_subprocess_end_to_end_with_the_fake_codex(tmp_path, fake_codex):
    """The real entrypoint, the real codex plugin, a stand-in codex binary: spec.json +
    stdin → result.json, with the prompt never touching the job dir."""
    jd = tmp_path / "job"
    jd.mkdir()
    spec = {
        **_PUBLIC,
        "backend": "codex",
        "cwd": str(tmp_path),
        "options": {"isolation": "inherit"},
    }
    (jd / "spec.json").write_text(json.dumps(spec))
    env = {
        **os.environ,
        "AMICUS_CODEX_BIN": str(fake_codex),
        "FAKE_CODEX_STDIN_FILE": str(tmp_path / "prompt.txt"),
    }
    for key in list(env):
        if key.startswith("CODEX_IN_CLAUDE_"):
            del env[key]
    proc = subprocess.run(
        [sys.executable, "-m", "amicus._worker", str(jd)],
        input=json.dumps({"question": "SECRET-QUESTION-42"}),
        cwd=str(jd),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    out = json.loads((jd / "result.json").read_text())
    assert (
        out["ok"] is True
        and out["summary"] == "Looks fine"
        and out["meta"]["usage"]["cached_input_tokens"] == 80
    )
    assert "SECRET-QUESTION-42" in (tmp_path / "prompt.txt").read_text()
    assert "SECRET-QUESTION-42" not in (jd / "spec.json").read_text()


# --- #128: the worker process installs the log policy ----------------------------------
#
# This process's stdout and stderr are both `<job_dir>/stderr.log` (`JobStore.start`), so a
# record that reaches `logging.lastResort` is written to a file the job keeps. `lastResort`
# renders an exception's own text and its traceback; the policy handlers `obs.configure`
# installs render only its type and frame locations. Before this, the worker never called
# `obs.configure`, so the SDK runtime's `logger.error("stdout capture failed: %s", exc,
# exc_info=True)` (`sdk/core/runtime.py:317`) landed there verbatim.
#
# Assembled from fragments so the literal never appears on a source line of THIS file, which
# a failure's own traceback would print. It does appear in the generated script below, which
# is the point: the control's traceback renders that line and the marker with it.
_LEAK_MARKER = "PROMPT" + "MARKER" + "128"

_POLICY_HANDLERS = (obs.PolicyStreamHandler, obs.PolicyFileHandler)

# What `amicus.sdk.core.runtime` logs on a capture failure, verbatim from runtime.py:317.
_WORKER_LEAK_SCRIPT = f"""
import logging
{{preamble}}
logger = logging.getLogger("amicus.sdk.core.runtime")
try:
    raise ValueError({_LEAK_MARKER!r})
except ValueError as exc:
    logger.error("stdout capture failed: %s", exc, exc_info=True)
"""


def _run_redirected(tmp_path, name, preamble, **extra_env):
    """Run a script with stdout AND stderr on one file, the way `JobStore.start` puts both
    on `stderr.log`, and return what was written.

    The environment comes from `spawned_server_env`, not from this process. An ambient
    `AMICUS_LOG_LEVEL=CRITICAL` silences the ERROR record entirely, which would leave the
    marker absent for a reason that has nothing to do with the policy — the "record itself
    never arrived" assertion below is what catches that, and pinning the level is what keeps
    it from firing on a developer's shell rather than on a defect. The helper is what strips
    the retired `*_LOG_FILE` names too, an incident its own docstring records."""
    script = tmp_path / f"{name}.py"
    script.write_text(_WORKER_LEAK_SCRIPT.format(preamble=preamble), encoding="utf-8")
    env = spawned_server_env() | {"AMICUS_LOG_LEVEL": "INFO"} | extra_env
    log = tmp_path / f"{name}.log"
    with log.open("w") as sink:
        subprocess.run(
            [sys.executable, str(script)],
            stdout=sink,
            stderr=sink,
            cwd=tmp_path,
            env=env,
            check=False,
        )
    return log.read_text(encoding="utf-8")


def test_the_worker_entry_keeps_exception_text_out_of_the_job_log(tmp_path):
    """The real entry runs first, exactly as the worker process reaches it."""
    output = _run_redirected(tmp_path, "worker", "from amicus import _worker\n_worker.main([])")
    assert _LEAK_MARKER not in output, "the exception's own text reached the job's log"
    assert "amicus.sdk.core.runtime" in output, "the record itself never arrived"
    assert "Traceback (most recent call last)" not in output


def test_without_the_worker_entry_the_same_record_dumps_it(tmp_path):
    """Mutation control: the identical record, from a process that never configured — the
    worker's own state before #128. If this does not leak, the assertion above proves
    nothing about the policy."""
    output = _run_redirected(tmp_path, "control", "")
    assert _LEAK_MARKER in output, "control did not reproduce the leak; the test proves nothing"
    assert "Traceback (most recent call last)" in output


def test_the_policy_is_installed_before_the_first_early_return(monkeypatch):
    """`main([])` returns 2 without reading a job dir, and the handlers are already on. The
    worker process always makes the first `obs.configure` call, so the flag starts clear."""
    monkeypatch.setattr(obs, "_configured", False)
    amicus_log = logging.getLogger(obs.ROOT_LOGGER_NAME)
    monkeypatch.setattr(amicus_log, "handlers", [])
    monkeypatch.setattr(amicus_log, "propagate", True)
    assert not [h for h in amicus_log.handlers if isinstance(h, _POLICY_HANDLERS)]

    assert _worker.main([]) == 2

    assert [h for h in amicus_log.handlers if isinstance(h, _POLICY_HANDLERS)]
    assert amicus_log.propagate is False


_REAL_ENTRY = "from amicus import _worker\n_worker.main([])"


def test_an_absolute_log_file_is_honoured_and_gets_the_same_policy(tmp_path):
    """`AMICUS_LOG_FILE` is inherited from the server, and the worker still writes to it —
    through a `PolicyFileHandler`, so the exception's text is withheld there too."""
    target = tmp_path / "amicus.log"
    _run_redirected(tmp_path, "abs", _REAL_ENTRY, AMICUS_LOG_FILE=str(target))
    assert target.exists(), "the worker ignored an absolute AMICUS_LOG_FILE"
    written = target.read_text(encoding="utf-8")
    assert "amicus.sdk.core.runtime" in written
    assert _LEAK_MARKER not in written


def test_a_relative_log_file_does_not_land_in_the_job_directory(tmp_path):
    """`logging.FileHandler` resolves a relative path against the cwd, and the worker's cwd
    is the job directory. Honouring it would put a different file in every job directory and
    leave it there, so `_worker_settings` drops it; the server's own handler still has it."""
    stray = tmp_path / "amicus.log"
    output = _run_redirected(tmp_path, "rel", _REAL_ENTRY, AMICUS_LOG_FILE="amicus.log")
    assert not stray.exists(), "a relative AMICUS_LOG_FILE was written into the job directory"
    assert "amicus.sdk.core.runtime" in output, "dropping the file also lost the stderr record"
    assert _LEAK_MARKER not in output


def test_the_worker_takes_its_lock_after_a_probe_releases_it(tmp_path):
    """Every store liveness probe briefly takes worker.lock. A worker whose own attempt
    collided with one used to give up and run unlocked, leaving a live worker whose lock read
    as free, which a discard takes as a sign the worker is gone (#126). It now retries."""
    import fcntl

    from amicus.jobs.store import _worker_lock_held

    lock = tmp_path / "worker.lock"
    probe = os.open(str(lock), os.O_CREAT | os.O_WRONLY, 0o600)
    fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
    release = threading.Timer(0.05, lambda: os.close(probe))
    release.start()
    before = list(_worker._held_locks)
    try:
        _worker._hold_job_lock(tmp_path)
        release.join()
        taken = [fd for fd in _worker._held_locks if fd not in before]
        assert len(taken) == 1, "the worker gave up on the collision"
        assert _worker_lock_held(lock) is True
    finally:
        release.join()
        for fd in [fd for fd in _worker._held_locks if fd not in before]:
            _worker._held_locks.remove(fd)
            os.close(fd)


def test_cleanup_manifest_starts_over_when_unreadable(tmp_path):
    (tmp_path / "cleanup.json").write_text("not json")
    _worker._write_cleanup_manifest(tmp_path, "/tmp/amicus-wt-x")
    assert json.loads((tmp_path / "cleanup.json").read_text()) == {"paths": ["/tmp/amicus-wt-x"]}
    (tmp_path / "cleanup.json").write_text('{"paths": "bad"}')
    _worker._write_cleanup_manifest(tmp_path, "/tmp/amicus-wt-y")
    assert json.loads((tmp_path / "cleanup.json").read_text()) == {"paths": ["/tmp/amicus-wt-y"]}


def test_the_worker_does_not_load_the_mcp_sdk():
    """Every job starts a fresh worker; the `mcp` SDK roughly doubled its startup and the
    worker never speaks MCP. The probe follows the worker's real start, import and then
    `obs.configure`, which loads `fastmcp` and `mcp_types` on purpose (#128) but not `mcp`."""
    probe = (
        "import sys, amicus._worker as w\n"
        "from amicus import obs\n"
        "obs.configure(w._worker_settings())\n"
        "print(sorted(m for m in sys.modules if m.split('.')[0] == 'mcp'))\n"
    )
    out = subprocess.run(
        [sys.executable, "-c", probe], capture_output=True, text=True, check=True
    ).stdout
    assert out.strip() == "[]"
