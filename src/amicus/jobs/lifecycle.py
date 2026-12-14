"""start / await / run_sync over the SDK's JobStore (ported from codex-in-claude
server.py's `_start_job`/`_await_job_result`/`_run_sync`; the keyed path lands here in M2;
ADR 0008). The prompt inputs stream to the worker over stdin; only `RunSpec.public()` is
persisted."""

from __future__ import annotations

import asyncio
import contextlib
import errno
import sys
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from amicus import obs
from amicus.errors import async_twin_for, error_envelope
from amicus.jobs.delivery import finished_job_envelope, unreadable_result_envelope
from amicus.jobs.polling import job_status_arguments, poll_hint_ms
from amicus.jobs.records import MetaCorrupt, MetaUnreadable, ResultUnreadable
from amicus.jobs.store import JobCapReached, JobStore
from amicus.orchestration.isolation import CAPTURE_PREFIX, WORKTREE_PREFIX
from amicus.schemas.fingerprint import RESULT_FORMAT
from amicus.schemas.results import JobFollowUp, JobResultFollowUp, JobStarted

if TYPE_CHECKING:  # pragma: no cover
    from collections.abc import Callable, Coroutine

    from amicus.config import Settings
    from amicus.jobs.taskmap import TaskJobMap
    from amicus.plugin import BackendPlugin
    from amicus.request import RunSpec
    from amicus.schemas.envelope import Meta

SYNC_POLL_INTERVAL_S = 0.25
SYNC_AWAIT_GRACE_S = 30
SYNC_PROGRESS_THROTTLE_S = 1.0
SYNC_PROGRESS_REPORT_TIMEOUT_S = 5.0

# The waiting instruction a RUNNING handle carries, which every fresh async start is; a
# terminal one, which a replayed keyed start can return, carries FETCH_FOLLOW_UP below
# (#103). Kept beside the repair table's job_running prose (errors.py) and
# amicus_job_result's description: all describe one lifecycle, and
# tests/test_surface_honesty.py holds them to it.
POLL_FOLLOW_UP = (
    "Poll amicus_job_status with these arguments while status is running, honoring "
    "poll_after_ms, or pass a positive wait_seconds, which is itself the wait, and poll again "
    "at once. On any terminal status, call amicus_job_result for the stored result "
    "or the terminal error; or call it now with a positive wait_seconds to wait and fetch "
    "in one call. Recover a lost job_id with amicus_job_list."
)

FETCH_FOLLOW_UP = (
    "This job is already terminal, so do not poll it: call amicus_job_result with these "
    "arguments for the stored result or the terminal error."
)

# Bound on acquiring the idempotency coordination locks for a keyed start: a peer holding
# the flock degrades to a retryable idempotency_in_progress instead of hanging a worker.
IDEM_LOCK_ACQUIRE_TIMEOUT_S = 0.5
IDEM_IN_PROGRESS_RETRY_MS = 250
IDEM_IO_ERROR_RETRY_MS = 1000
# A keyed SYNC start waits this long, re-asking at the poll interval, for a transient keyed
# outcome (a concurrent reservation still publishing, a flaky read) to resolve before
# surfacing it; publication is normally sub-second, so a momentary blip self-heals into a
# clean replay instead of bouncing the caller (#66; the _async twin never waits).
IDEM_SYNC_INPROGRESS_WAIT_S = 1.0
IDEM_SYNC_INPROGRESS_POLL_S = 0.05
# The alternative on a keyed sync wait that hit its local deadline. The run was NOT
# cancelled: another idempotent caller may be awaiting it, and sync and _async are
# different dedup identities, so the static timeout repair's "use the async variant"
# would start a SECOND paid run while this one completes unobserved.
KEYED_TIMEOUT_ALTERNATIVE = (
    "This keyed run continues in the background to its own deadline. Poll amicus_job_status "
    "with the arguments above while status is running, honoring poll_after_ms, or pass a "
    "positive wait_seconds, which is itself the wait, and poll again at once; on any "
    "terminal status call amicus_job_result. Do not switch to the async twin or drop the "
    "idempotency_key: either starts a new paid run under a different dedup identity. "
    "Repeating this exact keyed call reattaches to the same run without new spend (it may "
    "hit the same local wait deadline)."
)
_IDEM_MESSAGES: dict[str, str] = {
    "idempotency_conflict": (
        "idempotency_key already used with different effective arguments (backend, model, "
        "reasoning_effort, scope, options or the prompt inputs)."
    ),
    "idempotency_result_unavailable": (
        "A prior run for this idempotency_key already completed; its result is no longer "
        "available (consumed or evicted)."
    ),
    "idempotency_in_progress": (
        "Idempotency coordination is momentarily busy (a run is still starting or the "
        "workspace lock is contended); retry shortly."
    ),
}
# Terminal keyed outcomes -> (code, retry_after_ms). Anything unexpected degrades to the
# retryable in_progress so a new SDK outcome can never become a silent success.
_IDEM_TERMINAL: dict[str, tuple[str, int | None]] = {
    "conflict": ("idempotency_conflict", None),
    "unavailable": ("idempotency_result_unavailable", None),
    "in_progress": ("idempotency_in_progress", IDEM_IN_PROGRESS_RETRY_MS),
}
# An unexpected SDK outcome degrades to the retryable in_progress.
_IDEM_UNKNOWN_OUTCOME = _IDEM_TERMINAL["in_progress"]


def job_store(settings: Settings) -> JobStore:
    return JobStore(
        root=settings.state_dir,
        ttl_seconds=settings.job_ttl_seconds,
        max_seconds=settings.job_max_seconds,
        max_count=settings.job_max_count,
        cleanup_root=Path(tempfile.gettempdir()),
        cleanup_prefix=WORKTREE_PREFIX,
        extra_cleanup_areas=((capture_root(settings.state_dir), CAPTURE_PREFIX),),
    )


def capture_root(store_root: Path) -> Path:
    """Where a delegate's capture git dir goes: beside the job store, so outside the temp
    roots a codex sandbox may write (#623, #625). pi has no sandbox, so for pi this is no
    boundary; nothing a same-user process can reach is. Derived from the store's root, not
    the environment, so a worker and the store that reaps it always agree on it."""
    return store_root.with_name(f"{store_root.name}-capture")


def worker_cmd(job_dir: object) -> list[str]:
    return [sys.executable, "-m", "amicus._worker", str(job_dir)]


def _extra(spec: RunSpec) -> dict[str, Any]:
    return {"result_format": RESULT_FORMAT, "backend": spec.backend, "tool": spec.tool}


def _follow_up(status: str, arguments: dict[str, Any]) -> JobFollowUp | JobResultFollowUp:
    """A running job is polled; a terminal one, which a replayed keyed start can hand back,
    is fetched (#103). Both tools take the same arguments, so only the pair changes."""
    if status == "running":
        return JobFollowUp(
            next_step="poll_job_status",
            tool="amicus_job_status",
            arguments=arguments,
            alternative=POLL_FOLLOW_UP,
        )
    return JobResultFollowUp(
        next_step="fetch_job_result",
        tool="amicus_job_result",
        arguments=arguments,
        alternative=FETCH_FOLLOW_UP,
    )


def job_started_handle(
    job_id: str,
    *,
    spec: RunSpec,
    status: str,
    started_at: str,
    deadline: int,
    expires_at: str | None,
    meta: Meta,
    poll_after_ms: int | None = 1000,
    task_id: str | None = None,
) -> dict[str, Any]:
    meta.job_id = job_id
    meta.task_id = task_id
    return JobStarted(
        job_id=job_id,
        backend=spec.backend,
        kind=spec.kind,
        status=status,  # ty: ignore[invalid-argument-type]
        started_at=started_at,
        deadline_seconds=deadline,
        poll_after_ms=poll_after_ms,
        expires_at=expires_at,
        task_id=task_id,
        follow_up=_follow_up(status, job_status_arguments(job_id, spec.cwd)),
        meta=meta,
    ).model_dump(mode="json")


def _interpreter_gone() -> bool:
    """True only when stat confirms this server's interpreter is absent. Any other stat
    failure (a parent that denies traversal, say) is not proof of absence, and
    `Path.exists` would hide it, or raise it on an older Python."""
    try:
        Path(sys.executable).stat()
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return False


def _spawn_failure(exc: Exception, meta: Meta, plugin: BackendPlugin) -> dict[str, Any]:
    """The envelope for an OSError while starting a job (#501). The worker is this
    server's own interpreter, so a missing file most often means that interpreter's
    environment was removed under a running server (a cleaned uv cache, a deleted venv):
    retrying cannot help, a restart can. Only a permission error points at the state
    dir. The message names the exception type and errno symbol, never its text."""
    kind = obs.safe_type_name(exc)
    code = errno.errorcode.get(exc.errno, "") if isinstance(exc, OSError) and exc.errno else ""
    label = f"{kind} ({code})" if code else kind
    if isinstance(exc, FileNotFoundError) and _interpreter_gone():
        return error_envelope(
            "internal_error",
            "failed to start background job: this server's Python interpreter no longer exists",
            meta,
            plugin=plugin,
            temporary=False,
            repair_alternative=(
                "The amicus server's environment was removed while it was running (for "
                "example by `uv cache clean` or a deleted virtualenv). Restart the MCP "
                "server, then retry."
            ),
        )
    if isinstance(exc, PermissionError):
        alternative = "Check the job state-dir permissions (AMICUS_STATE_DIR) and retry."
    else:
        alternative = (
            "Retry once; if it recurs, restart the MCP server and report it with this request_id."
        )
    return error_envelope(
        "internal_error",
        f"failed to start background job: {label}",
        meta,
        plugin=plugin,
        repair_alternative=alternative,
    )


def _corrupt_held(exc: JobCapReached) -> tuple[str, str | None]:
    """What a cap refusal adds when corrupt records hold some of its slots (#695), as
    (a sentence for the message, the repair's alternative or None to keep the table's).
    The listing the repair names does not show them and nothing a caller can call frees
    one, so the table's advice (fetch, consume, cancel) is incomplete when some slots are
    corrupt and impossible when all of them are. Each does expire, but on the store's
    clock (``JobStore._corrupt_expired``), which is at least AMICUS_JOB_TTL away."""
    if not exc.corrupt:
        return "", None
    these = (
        "1 of these is a corrupt job record"
        if exc.corrupt == 1
        else f"{exc.corrupt} of these are corrupt job records"
    )
    operator = (
        "amicus removes each once it has gone unchanged for AMICUS_JOB_TTL (longer by a "
        "job's maximum run time if it published no result), and until then an operator can "
        "repair or remove them under AMICUS_STATE_DIR, or raise AMICUS_JOB_MAX_COUNT"
    )
    message = (
        f" {these} that amicus_job_list does not show and that no fetch or consume frees: "
        f"{operator}."
    )
    if exc.corrupt >= exc.held:
        return message, (
            "Every record holding this workspace's cap is corrupt, so amicus_job_list shows "
            "none of them and no fetch, consume or cancel frees a slot. Nothing was spent. "
            f"Retrying soon does not help: {operator}."
        )
    return message, (
        "Fetch a finished result (amicus_job_result, or amicus_job_consume_result to delete "
        "it) or cancel a running job, then retry. Nothing was spent. That frees only the "
        f"slots amicus_job_list shows. For the corrupt records: {operator}."
    )


def _cap_reached(exc: JobCapReached, meta: Meta, plugin: BackendPlugin, cwd: str) -> dict[str, Any]:
    """The pre-spend refusal for a full per-workspace cap (#244). Its repair lists this
    workspace's jobs, where the running ones and the finished results to fetch are."""
    corrupt_message, alternative = _corrupt_held(exc)
    return error_envelope(
        "job_cap_reached",
        f"this workspace holds {exc.held} job records and AMICUS_JOB_MAX_COUNT is "
        f"{exc.max_count}; none can be evicted without losing a running job or a result "
        "not yet returned, so this call was refused before anything was spent." + corrupt_message,
        meta,
        plugin=plugin,
        repair_arguments={"workspace_root": cwd},
        repair_alternative=alternative,
    )


def idem_error(
    code: str,
    meta: Meta,
    plugin: BackendPlugin,
    *,
    tool: str,
    retry_after_ms: int | None = None,
) -> dict[str, Any]:
    return error_envelope(
        code,
        _IDEM_MESSAGES[code],
        meta,
        plugin=plugin,
        retry_after_ms=retry_after_ms,
        repair_tool=tool,
        repair_alternative=(
            "Retry the same call with the same idempotency_key after retry_after_ms."
            if code == "idempotency_in_progress"
            else "Call the same tool again with a new idempotency_key (a new paid run)."
        ),
    )


def _idem_io_error(meta: Meta, plugin: BackendPlugin, *, tool: str) -> dict[str, Any]:
    return error_envelope(
        "internal_error",
        "Transient storage error reading the idempotency record.",
        meta,
        plugin=plugin,
        retry_after_ms=IDEM_IO_ERROR_RETRY_MS,
        repair_tool=tool,
        repair_alternative="Retry the same call with the same idempotency_key.",
    )


def mark_replayed(envelope: dict[str, Any]) -> dict[str, Any]:
    """Stamp meta.idempotency_replayed on an outgoing envelope so the caller can see that no
    new spend occurred. Applied after the envelope is built, never persisted."""
    meta = envelope.get("meta")
    if isinstance(meta, dict):
        meta["idempotency_replayed"] = True
    return envelope


_PENDING_START_CLEANUPS: set[asyncio.Future] = set()


def _swallow(fut: asyncio.Future) -> None:
    if not fut.cancelled():
        fut.exception()


def _stop_orphaned_start(store: JobStore, cwd: str) -> Callable[[asyncio.Future], None]:
    def _cb(fut: asyncio.Future) -> None:
        _PENDING_START_CLEANUPS.discard(fut)
        if fut.cancelled() or fut.exception() is not None:
            return
        job_id, _ = fut.result()
        with contextlib.suppress(RuntimeError):
            cancel = asyncio.get_running_loop().run_in_executor(None, store.cancel, cwd, job_id)
            cancel.add_done_callback(_swallow)

    return _cb


async def start_job(
    store: JobStore, spec: RunSpec, meta: Meta, plugin: BackendPlugin, *, deadline: int
) -> dict[str, Any]:
    """Spawn the detached worker (off-loop, shielded so a cancellation mid-spawn cannot
    orphan a paid job) and return the JobStarted handle or an internal_error envelope."""
    start_fut = asyncio.ensure_future(
        asyncio.to_thread(
            store.start,
            worker_cmd,
            spec.cwd,
            kind=spec.kind,
            extra=_extra(spec),
            write_spec=spec.public(),
            stdin_text=spec.inputs_json(),
        )
    )
    try:
        job_id, started_at = await asyncio.shield(start_fut)
    except asyncio.CancelledError:
        _PENDING_START_CLEANUPS.add(start_fut)
        start_fut.add_done_callback(_stop_orphaned_start(store, spec.cwd))
        raise
    except JobCapReached as exc:
        return _cap_reached(exc, meta, plugin, spec.cwd)
    except OSError as exc:
        return _spawn_failure(exc, meta, plugin)
    return job_started_handle(
        job_id,
        spec=spec,
        status="running",
        started_at=started_at,
        deadline=deadline,
        expires_at=None,
        meta=meta,
    )


def _reserve_keyed(store: JobStore, spec: RunSpec, key: str) -> Coroutine[Any, Any, dict[str, Any]]:
    """The one keyed reservation both start paths make: (tool, key) in the workspace index
    under this spec's dedup identity, off the event loop because the store call blocks on
    a cross-process lock. One call site, so a sync and an _async keyed call can never be
    given different identities for the same key (ADR 0020). The caller decides how to
    await it: plainly (`start_async`), or shielded so a cancellation mid-thread leaves the
    committed job running (`_start_keyed_sync`)."""
    return asyncio.to_thread(
        store.start_idempotent,
        worker_cmd,
        spec.cwd,
        kind=spec.kind,
        tool=spec.tool,
        key=key,
        arg_hash=spec.arg_hash(),
        extra=_extra(spec),
        write_spec=spec.public(),
        stdin_text=spec.inputs_json(),
        lock_timeout=IDEM_LOCK_ACQUIRE_TIMEOUT_S,
    )


async def start_async(
    store: JobStore,
    spec: RunSpec,
    meta: Meta,
    plugin: BackendPlugin,
    *,
    deadline: int,
    idempotency_key: str | None,
) -> dict[str, Any]:
    """The _async return path. Unkeyed it is exactly start_job. Keyed it reserves
    (tool, key) in the workspace index: a first reservation spawns and returns a running
    handle; a duplicate returns the existing job's REAL handle; the other outcomes become
    their envelopes (ADR 0008 decision 2). The store call blocks on a cross-process lock,
    so it runs off the event loop; an _async caller never waits on in_progress.

    A cancellation that lands during a keyed spawn leaves the job running (the reservation
    and worker are already committed); the caller recovers it by replaying the same key or
    via amicus_job_list — deliberately unlike the unkeyed path, which cancels its orphan."""
    if idempotency_key is None:
        return await start_job(store, spec, meta, plugin, deadline=deadline)
    try:
        outcome = await _reserve_keyed(store, spec, idempotency_key)
    except JobCapReached as exc:
        return _cap_reached(exc, meta, plugin, spec.cwd)
    except OSError as exc:
        return _spawn_failure(exc, meta, plugin)
    result_kind = outcome["kind"]
    if result_kind == "created":
        return job_started_handle(
            outcome["job_id"],
            spec=spec,
            status="running",
            started_at=outcome["started_at"],
            deadline=deadline,
            expires_at=None,
            meta=meta,
        )
    if result_kind == "replay":
        try:
            snap = await asyncio.to_thread(store.status, spec.cwd, outcome["job_id"])
        except ResultUnreadable as exc:
            return _unreadable_result(outcome["job_id"], spec.cwd, meta, plugin, exc)
        if snap is None:
            return idem_error("idempotency_result_unavailable", meta, plugin, tool=spec.tool)
        return mark_replayed(
            job_started_handle(
                outcome["job_id"],
                spec=spec,
                status=snap["status"],
                started_at=snap["started_at"],
                deadline=snap["deadline_seconds"],
                expires_at=snap["expires_at"],
                meta=meta,
                # The status tool's own hint: the capped growing one while the job runs
                # (#95), null once it is terminal (#101).
                poll_after_ms=poll_hint_ms(snap),
            )
        )
    if result_kind == "io_error":
        return _idem_io_error(meta, plugin, tool=spec.tool)
    code, retry = _IDEM_TERMINAL.get(result_kind, _IDEM_UNKNOWN_OUTCOME)
    return idem_error(code, meta, plugin, tool=spec.tool, retry_after_ms=retry)


class ProgressReporter:
    """Send at most one progress report at a time, without blocking job polling."""

    def __init__(self, ctx: Any) -> None:
        self._ctx = ctx
        self._task: asyncio.Task[None] | None = None
        self._closed = False

    def report(
        self, *, progress: float, total: float, message: str, remaining: float | None = None
    ) -> None:
        if self._closed or (self._task is not None and not self._task.done()):
            return
        timeout = SYNC_PROGRESS_REPORT_TIMEOUT_S
        if remaining is not None:
            timeout = min(timeout, remaining)
        self._task = asyncio.create_task(self._send(progress, total, message, timeout))

    async def _send(self, progress: float, total: float, message: str, timeout: float) -> None:
        with contextlib.suppress(Exception):
            async with asyncio.timeout(timeout):
                await self._ctx.report_progress(progress=progress, total=total, message=message)

    async def close(self) -> None:
        """Stop for good: cancel any report in flight and refuse new ones. Idempotent."""
        self._closed = True
        if self._task is not None:
            if not self._task.done():
                self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)


async def await_job_result(
    store: JobStore,
    cwd: str,
    job_id: str,
    kind: str,
    meta: Meta,
    detail: str,
    timeout: int,
    ctx: Any,
    plugin: BackendPlugin,
    *,
    keyed: bool = False,
    vanished: Callable[[], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Await this handler's own detached job. Explicit cancellation cancels the job so
    spend stops; a transport drop leaves the record recoverable. Polling continues while
    throttled progress is sent when the caller gave a progress token (a no-op otherwise).
    Progress gives elapsed seconds against the deadline, with the backend event count in
    the message. The job record has no phase to report (#250). An unkeyed call reports against
    its own ``timeout``, because the job record's own deadline is always the store's max_seconds
    (AMICUS_JOB_MAX_SECONDS) regardless of what the caller asked for; a keyed call reports
    against the shared job's own ``deadline_seconds``, since it runs to that deadline
    rather than to this waiter's ``timeout`` (#66, ADR 0020).

    When ``keyed`` (this call carried an idempotency_key) the job is a durable shared run:
    neither the local grace deadline nor this waiter's own cancellation cancels it, because
    another idempotent caller may be awaiting the same job. It runs to its own deadline and
    stays recoverable by job_id; only amicus_job_cancel stops it (#66, ADR 0020).

    ``vanished`` builds the envelope for a record that is gone before its result was read.
    For a job this call spawned that is an internal_error (the default); for a REPLAYED job
    it is a race with consumption or eviction, which is idempotency_result_unavailable, the
    same code start_async gives an already-evicted key."""
    deadline = time.monotonic() + timeout + SYNC_AWAIT_GRACE_S
    last_progress_at = 0.0
    progress = ProgressReporter(ctx)

    def _vanished(what: str) -> dict[str, Any]:
        if vanished is not None:
            return vanished()
        return error_envelope("internal_error", what, meta, plugin=plugin)

    try:
        while True:
            rec = await asyncio.to_thread(store.status, cwd, job_id)
            if rec is None:
                return _vanished("job record disappeared while awaiting")
            if rec["status"] != "running":
                break
            events = rec.get("events_seen", 0)
            now = time.monotonic()
            if ctx is not None and now - last_progress_at >= SYNC_PROGRESS_THROTTLE_S:
                last_progress_at = now
                elapsed_s = rec.get("elapsed_ms", 0) / 1000
                total_s = float(rec.get("deadline_seconds") or timeout) if keyed else float(timeout)
                shown = min(elapsed_s, total_s)
                progress.report(
                    progress=shown,
                    total=total_s,
                    message=(
                        f"running: {shown:.0f}s of the {total_s:.0f}s deadline; "
                        f"backend events: {events}"
                    ),
                )
            if time.monotonic() > deadline:
                if keyed:
                    return _keyed_timeout(rec, cwd, job_id, timeout, meta, plugin)
                stopped = await asyncio.to_thread(store.cancel, cwd, job_id)
                # Cancel returns a job still running when another server sharing the state
                # is stopping it: claim no confirmed stop then.
                outcome = (
                    "the job is still being stopped by another server sharing the state; "
                    "amicus_job_status reports its outcome."
                    if stopped is not None and stopped.get("status") == "running"
                    else "job cancelled."
                )
                return error_envelope(
                    "timeout",
                    f"the run exceeded {timeout}s and the grace window; {outcome}",
                    meta,
                    plugin=plugin,
                    # The twin runs to the job deadline; it is worth naming only when that
                    # is longer than the wait that just passed (ADR 0039).
                    repair_tool=async_twin_for(kind) if store.max_seconds > timeout else None,
                )
            await asyncio.sleep(SYNC_POLL_INTERVAL_S)
    except asyncio.CancelledError:
        if not keyed:
            with contextlib.suppress(Exception):
                await asyncio.shield(asyncio.to_thread(store.cancel, cwd, job_id))
        raise
    except ResultUnreadable as exc:
        return _unreadable_result(job_id, cwd, meta, plugin, exc, detail=detail)
    finally:
        await progress.close()
    try:
        rec2, payload = await asyncio.to_thread(store.result_payload, cwd, job_id)
    except ResultUnreadable as exc:
        return _unreadable_result(job_id, cwd, meta, plugin, exc, detail=detail)
    if rec2 is None:
        return _vanished("job record expired before its result was read")
    envelope, delivered = finished_job_envelope(rec2, payload, job_id, kind, meta, detail, cwd)
    if delivered:
        await mark_delivered(store, cwd, job_id)
    return envelope


async def mark_delivered(store: JobStore, cwd: str, job_id: str) -> None:
    """Let the count cap evict a result amicus has now returned once (#244). A failed
    stamp only keeps the record protected until its TTL, so it never fails the delivery;
    nor does a record that stopped reading back between the delivery and the stamp."""
    with contextlib.suppress(OSError, ResultUnreadable):
        await asyncio.to_thread(store.mark_delivered, cwd, job_id)


def _unreadable_result(
    job_id: str,
    cwd: str,
    meta: Meta,
    plugin: BackendPlugin,
    exc: ResultUnreadable,
    *,
    detail: str | None = None,
) -> dict[str, Any]:
    """A sync wait or a keyed replay met a stored result (#280) or a job record (#530)
    that could not be read. Nothing is signalled or deleted on either, so the job is left
    exactly as it is, keyed or not, and the caller fetches it free once the file reads back, at the
    detail the wait was asked for where that is known (a replay's start has none)."""
    arguments = job_status_arguments(job_id, cwd)
    if detail is not None:
        arguments["detail"] = detail
    return unreadable_result_envelope(
        meta,
        tool="amicus_job_result",
        next_step="fetch_job_result",
        arguments=arguments,
        job_id=job_id,
        errno=exc.errno,
        plugin=plugin,
        record=isinstance(exc, MetaUnreadable),
        corrupt=isinstance(exc, MetaCorrupt),
    )


def _keyed_timeout(
    rec: dict[str, Any], cwd: str, job_id: str, timeout: int, meta: Meta, plugin: BackendPlugin
) -> dict[str, Any]:
    """The `timeout` envelope for a keyed wait whose run was left going: it keeps the code
    but steers to amicus_job_status for THIS job (as job_running does), echoing the record's
    status tool's own poll hint (jobs/polling.py) so the backoff matches it."""
    return error_envelope(
        "timeout",
        f"this wait exceeded {timeout}s and the grace window; the keyed job continues to its "
        "own deadline (AMICUS_JOB_MAX_SECONDS); fetch it via amicus_job_result.",
        meta,
        plugin=plugin,
        # Temporary whatever the backend's own timeout rule says (Claude's is not): the
        # run is still going, and a non-temporary error drops retry_after_ms.
        temporary=True,
        repair_next_step="poll_job_status",
        repair_tool="amicus_job_status",
        repair_arguments=job_status_arguments(job_id, cwd),
        retry_after_ms=poll_hint_ms(rec),
        repair_alternative=KEYED_TIMEOUT_ALTERNATIVE,
    )


def _record_late_keyed_start(
    task_map: TaskJobMap, task_id: str
) -> Callable[[asyncio.Future], None]:
    """Done-callback for a keyed start whose awaiting task was cancelled mid-thread: the
    thread still publishes (or replays) a job, and this task must be able to recover it
    through amicus_job_list(task_id=...), so the association is written once the id is
    known. The keyed job itself is left running, as every keyed path leaves it."""

    def _cb(fut: asyncio.Future) -> None:
        _PENDING_START_CLEANUPS.discard(fut)
        if fut.cancelled() or fut.exception() is not None:
            return
        outcome = fut.result()
        job_id = outcome.get("job_id") if outcome.get("kind") in ("created", "replay") else None
        if not job_id:
            return
        with contextlib.suppress(RuntimeError):
            rec = asyncio.get_running_loop().run_in_executor(None, task_map.record, task_id, job_id)
            rec.add_done_callback(_swallow)

    return _cb


async def _start_keyed_sync(
    store: JobStore,
    spec: RunSpec,
    meta: Meta,
    plugin: BackendPlugin,
    *,
    key: str,
    task_id: str | None = None,
    task_map: TaskJobMap | None = None,
) -> tuple[dict[str, Any], bool]:
    """Reserve (tool, key) for a sync waiter: ``({"job_id": ...}, replayed)`` names the
    job to await (a new run, or the EXISTING run for this key+args), else an error
    envelope, with ``replayed`` true whenever the key resolved to an existing run. A
    transient outcome is re-asked for up to IDEM_SYNC_INPROGRESS_WAIT_S before it is
    surfaced. meta.job_id is set as soon as the job is known, so a keyed timeout or
    terminal-error envelope built from this meta names the durable job to recover.

    The reservation runs off-loop and is shielded: a cancellation that lands mid-thread
    leaves the job running (it is shared), and when this call is tasked the task id is
    still recorded against the job once the thread reports it."""
    wait_deadline = time.monotonic() + IDEM_SYNC_INPROGRESS_WAIT_S
    while True:
        start_fut = asyncio.ensure_future(_reserve_keyed(store, spec, key))
        try:
            outcome = await asyncio.shield(start_fut)
        except asyncio.CancelledError:
            if task_id is not None and task_map is not None:
                _PENDING_START_CLEANUPS.add(start_fut)
                start_fut.add_done_callback(_record_late_keyed_start(task_map, task_id))
            raise
        except JobCapReached as exc:
            return _cap_reached(exc, meta, plugin, spec.cwd), False
        except OSError as exc:
            return _spawn_failure(exc, meta, plugin), False
        result_kind = outcome["kind"]
        if result_kind in ("created", "replay"):
            job_id = outcome["job_id"]
            if result_kind == "replay":
                try:
                    snap = await asyncio.to_thread(store.status, spec.cwd, job_id)
                except ResultUnreadable as exc:
                    return _unreadable_result(job_id, spec.cwd, meta, plugin, exc), True
                if snap is None:
                    return idem_error(
                        "idempotency_result_unavailable", meta, plugin, tool=spec.tool
                    ), True
            meta.job_id = job_id
            return {"job_id": job_id}, result_kind == "replay"
        if result_kind in ("conflict", "unavailable"):
            code, retry = _IDEM_TERMINAL[result_kind]
            return idem_error(code, meta, plugin, tool=spec.tool, retry_after_ms=retry), False
        # in_progress, io_error, or an outcome this release does not know: transient.
        if time.monotonic() >= wait_deadline:
            if result_kind == "io_error":
                return _idem_io_error(meta, plugin, tool=spec.tool), False
            code, retry = _IDEM_TERMINAL.get(result_kind, _IDEM_UNKNOWN_OUTCOME)
            return idem_error(code, meta, plugin, tool=spec.tool, retry_after_ms=retry), False
        await asyncio.sleep(IDEM_SYNC_INPROGRESS_POLL_S)


def current_task_id() -> str | None:
    """The tasks-extension task id when this coroutine runs inside a task-augmented call
    (ADR 0004), else None. The import is lazy: the extension is only active under
    AMICUS_TASKS=1, and a server without it must never pay for the import."""
    try:
        from fastmcp_tasks.context import get_task_context  # noqa: PLC0415
    except ImportError:
        return None
    task_id = getattr(get_task_context(), "task_id", None)
    return task_id if isinstance(task_id, str) and task_id else None


def _with_task_id(envelope: dict[str, Any], task_id: str | None) -> dict[str, Any]:
    meta = envelope.get("meta")
    if task_id is not None and isinstance(meta, dict):
        meta["task_id"] = task_id
    return envelope


async def run_sync(
    store: JobStore,
    spec: RunSpec,
    meta: Meta,
    plugin: BackendPlugin,
    *,
    timeout: int,
    detail: str,
    ctx: Any,
    task_map: TaskJobMap | None = None,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """The synchronous paid-tool tail: start the detached job and await it. Under a
    task-augmented call the task id is recorded against the job as soon as the job exists,
    so amicus_job_list(task_id=...) recovers it after a cancel or after the task's result
    window lapses, and it rides meta.task_id on whatever envelope is returned.

    Keyed (#66, ADR 0020): a first reservation awaits its own new job; a duplicate awaits
    the EXISTING job and stamps meta.idempotency_replayed on whatever it delivers; conflict
    and unavailable are their envelopes. ``timeout`` bounds only this wait: a keyed run
    was prepared with the job deadline, as the _async twin's is. A keyed wait never
    cancels the shared job, on timeout or on this waiter's cancellation, so a tasked keyed
    call's job survives tasks/cancel and is recovered through amicus_job_list(task_id=...)
    or by replaying the key."""
    keyed = idempotency_key is not None
    task_id = current_task_id()
    if keyed:
        handle, replayed = await _start_keyed_sync(
            store, spec, meta, plugin, key=idempotency_key, task_id=task_id, task_map=task_map
        )
    else:
        handle, replayed = await start_job(store, spec, meta, plugin, deadline=timeout), False
    if handle.get("ok") is False:
        return _with_task_id(mark_replayed(handle) if replayed else handle, task_id)
    job_id = handle["job_id"]
    if task_id is not None and task_map is not None:
        try:
            await asyncio.to_thread(task_map.record, task_id, job_id)
        except asyncio.CancelledError:
            # A cancellation landing between start_job returning and await_job_result
            # being entered would otherwise propagate straight out of run_sync, past
            # await_job_result's own cancel-on-CancelledError handler, and orphan the
            # already-spawned job. Shield the cleanup (mirrors await_job_result) and
            # re-raise so the caller still sees the cancellation. A keyed job is shared
            # and is left running, exactly as await_job_result leaves it.
            if not keyed:
                with contextlib.suppress(Exception):
                    await asyncio.shield(asyncio.to_thread(store.cancel, spec.cwd, job_id))
            raise
        except OSError as exc:
            # The type, not `exc_summary(exc)`: rule 18 keeps exception text out of the
            # log, and `exc_summary` masks secrets rather than prompt inputs. The path
            # this failed on is already named by `job_id`. Through `safe_type_name` rather
            # than `type(exc).__name__`, because `__name__` is writable: a forged one
            # carrying a newline would otherwise arrive as an ordinary string and forge a
            # whole log line.
            obs.get_logger(__name__).warning(
                "task map write failed for task %s -> job %s: %s",
                task_id,
                job_id,
                obs.safe_type_name(exc),
            )
    envelope = await await_job_result(
        store,
        spec.cwd,
        job_id,
        spec.kind,
        meta,
        detail,
        timeout,
        ctx,
        plugin,
        keyed=keyed,
        vanished=(
            (lambda: idem_error("idempotency_result_unavailable", meta, plugin, tool=spec.tool))
            if replayed
            else None
        ),
    )
    if replayed:
        envelope = mark_replayed(envelope)
    return _with_task_id(envelope, task_id)
