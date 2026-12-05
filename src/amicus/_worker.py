"""Detached background worker: `python -m amicus._worker <job_dir>`.

Reads `<job_dir>/spec.json` (the public RunSpec half) and the input half from stdin,
re-resolves the backend plugin by id, runs `orchestration.run.run_request`, and writes
`<job_dir>/result.json` atomically. Import-light: never the FastMCP app. A crash still
leaves a readable envelope; a SIGTERM (cancel/timeout) cancels cleanly and leaves none.

`main` configures logging before anything else it does, including before the argument
checks that return 2, because this process's stdout and stderr are both the job's own
`stderr.log` (`jobs.store.JobStore.start`) and an unconfigured `amicus.*` logger falls
through to `logging.lastResort`, which renders an exception's text and traceback straight
into that file (#128). The policy handlers `obs.configure` installs are what withhold it,
and they are only installed by calling it. "Import-light" survives that: `configure`
imports the `fastmcp` package to take its logger over, which is a dependency this process
already has, not the FastMCP app."""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import json
import os
import signal
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from amicus import config, obs
from amicus.errors import error_envelope, keyed_stored_error
from amicus.jobs.lifecycle import capture_root
from amicus.jobs.store import ActivityRecorder
from amicus.orchestration.run import run_request
from amicus.registry import BackendRegistry
from amicus.request import RunSpec, meta_for
from amicus.schemas.envelope import Meta

if TYPE_CHECKING:  # pragma: no cover
    from collections.abc import Callable

    from amicus.config import Settings
    from amicus.plugin import BackendPlugin

_held_locks: list[int] = []


# How long the worker keeps trying for its lock. Every JobStore liveness probe briefly
# takes the same lock, so a probe can collide with the worker's own attempt; giving up on
# that collision left a live worker whose lock read as free, which a discard would take as
# proof the worker is gone (#126). A probe holds it for microseconds.
_LOCK_ATTEMPT_SECONDS = 2.0
_LOCK_RETRY_SECONDS = 0.005


def _hold_job_lock(job_dir: Path) -> None:
    """Hold `<job_dir>/worker.lock` for this process's life so the JobStore can tell this
    worker from a reused PID after a server restart."""
    try:
        import fcntl  # noqa: PLC0415
    except ImportError:  # pragma: no cover
        return
    with contextlib.suppress(OSError):
        fd = os.open(str(job_dir / "worker.lock"), os.O_CREAT | os.O_WRONLY, 0o600)
        deadline = time.monotonic() + _LOCK_ATTEMPT_SECONDS
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    os.close(fd)
                    return
                time.sleep(_LOCK_RETRY_SECONDS)
            except OSError:  # pragma: no cover
                os.close(fd)
                return
        _held_locks.append(fd)


def load_plugin(backend_id: str) -> BackendPlugin | None:
    return BackendRegistry.load((backend_id,)).get(backend_id)


def _atomic_write(path: Path, payload: dict[str, Any]) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload))
    tmp.replace(path)


def _write_cleanup_manifest(job_dir: Path, path: str) -> None:
    """Add ``path`` to the job's cleanup manifest: a delegate declares its worktree parent
    and then its capture dir, and a hard kill must leave both reapable."""
    manifest = job_dir / "cleanup.json"
    try:
        paths = json.loads(manifest.read_text()).get("paths", [])
    except (OSError, ValueError, AttributeError):
        paths = []
    if not isinstance(paths, list):
        paths = []
    _atomic_write(manifest, {"paths": [*paths, path]})


def _activity_observer(job_dir: Path) -> tuple[Callable[[str], None], ActivityRecorder]:
    recorder = ActivityRecorder(job_dir)

    def _observe(line: str) -> None:
        text = line.strip()
        if not text or text[0] != "{":
            return
        try:
            event = json.loads(text)
        except (ValueError, RecursionError):
            return
        if isinstance(event, dict):
            recorder.record(time.time())

    return _observe, recorder


async def _run(job_dir: Path, spec: RunSpec, plugin: BackendPlugin) -> dict[str, Any]:
    loop = asyncio.get_running_loop()
    task = asyncio.current_task()
    assert task is not None
    with contextlib.suppress(NotImplementedError, RuntimeError, ValueError):
        loop.add_signal_handler(signal.SIGTERM, task.cancel)
    on_event, recorder = _activity_observer(job_dir)
    try:
        return await run_request(
            spec,
            plugin,
            on_event=on_event,
            on_worktree_parent=lambda parent: _write_cleanup_manifest(job_dir, parent),
            # A job dir is <store root>/<workspace>/<job id>: name the capture root from the
            # store that started this job, which is the one that will reap it.
            capture_root=str(capture_root(job_dir.parent.parent)),
        )
    finally:
        recorder.flush()


def _parse_stdin_inputs(raw_inputs: str) -> dict[str, Any]:
    """Undecodable or non-object stdin must fail the job rather than silently degrade to
    an empty prompt (which would spend a real backend call on nothing); the message never
    echoes the stdin text itself."""
    if not raw_inputs.strip():
        return {}
    try:
        inputs = json.loads(raw_inputs)
    except ValueError as exc:
        raise ValueError("worker stdin was not valid JSON") from exc
    if not isinstance(inputs, dict):
        raise ValueError("worker stdin was not a JSON object")
    return inputs


def _worker_settings() -> Settings:
    """The server's settings, minus a relative `AMICUS_LOG_FILE`.

    `logging.FileHandler` resolves a relative path against the process's cwd, and this
    process's cwd is the job directory (`JobStore.start` passes `cwd=str(jd)`). Honouring a
    relative path here would put a differently-located log file inside every job directory
    and leave it there, rather than adding to the one file the operator asked for. The
    server's own handler still receives it, resolved against the server's cwd."""
    settings = config.settings()
    if settings.log_file and not Path(settings.log_file).is_absolute():
        return dataclasses.replace(settings, log_file=None)
    return settings


def main(argv: list[str] | None = None, stdin_text: str | None = None) -> int:
    # First, and before every early return below: see the module docstring (#128).
    obs.configure(_worker_settings())
    args = argv if argv is not None else sys.argv[1:]
    if not args:
        return 2
    job_dir = Path(args[0])
    spec_path = job_dir / "spec.json"
    if not spec_path.exists():
        return 2
    _hold_job_lock(job_dir)
    spec: RunSpec | None = None
    plugin: BackendPlugin | None = None
    keyed_tool: str | None = None
    try:
        public = json.loads(spec_path.read_text())
        # Read raw, so a spec that fails to load below is still stored as keyed (ADR 0046).
        if isinstance(public, dict) and public.get("keyed") is True:
            tool = public.get("tool")
            keyed_tool = tool if isinstance(tool, str) else None
        raw_inputs = stdin_text if stdin_text is not None else sys.stdin.read()
        inputs = _parse_stdin_inputs(raw_inputs)
        spec = RunSpec.from_parts(public, inputs)
        plugin = load_plugin(spec.backend)
        if plugin is None:
            payload = error_envelope(
                "backend_unavailable",
                f"backend {spec.backend!r} could not be loaded in the worker",
                meta_for(spec),
                backend=spec.backend,
            )
        else:
            payload = asyncio.run(_run(job_dir, spec, plugin))
    except asyncio.CancelledError:
        return 0  # graceful termination: the JobStore owns the terminal status
    except Exception as exc:
        payload = error_envelope(
            "internal_error",
            f"background worker crashed: {obs.safe_type_name(exc)}",
            meta_for(spec) if spec is not None else Meta(),
            plugin=plugin,
        )
    if keyed_tool is not None:
        # The one place a keyed run's outcome is stored, so the one place its replay is
        # made honest: the same keyed call returns this record rather than running (ADR 0046).
        payload = keyed_stored_error(payload, keyed_tool)
    _atomic_write(job_dir / "result.json", payload)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
