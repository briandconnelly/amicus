"""A persisted task_id -> job_id map, written atomically under a cross-process flock
(ADR 0004). ``record()`` is a read-modify-write over the whole file: two concurrent
tasked runs (same or different amicus processes sharing AMICUS_STATE_DIR) racing this
without a lock interleave and the later writer silently drops the earlier entry, which
defeats the map's entire purpose (a client that loses its task id must still recover the
job via amicus_job_list(task_id=...)). The lock mirrors the SDK's own approach to
cross-process coordination (an advisory ``flock`` on a lockfile, bounded by a timeout so
a contended lock degrades to a raised OSError rather than hanging a worker) for
consistency with ``lifecycle.py``'s idempotency locking, rather than an in-process
``threading.Lock`` — which would not protect two separate server processes sharing one
state dir, the exact scenario the tasks extension is built for.

The map is bounded, not job-store-aware: it deliberately does NOT check whether a job_id
still exists on disk to decide staleness. Job records live under the job store's root
(``settings.state_dir``, the same directory this file's parent is), keyed by a
workspace-hash directory a caller-supplied ``cwd`` produces — but a map entry only ever
records a ``job_id``, never the ``cwd`` that produced it, so "does this job still exist"
cannot be answered without either changing the persisted shape (out of scope for a prune
fix) or re-deriving cwd hashes by brute force. Even a filesystem probe scoped to "does any
workspace directory under this root contain a directory named ``job_id``" is unsound as a
staleness signal on its own: nothing here guarantees the job store and the task map share
a root in every deployment, and a probe that treats "no such directory" as "stale" would
prune an entry the instant it's written in any environment where the two roots diverge —
turning a bookkeeping decoupling elsewhere in the codebase into a silent loss of the
recovery guarantee this map exists to provide. Given ``amicus.jobs`` is free to import
the SDK's job store (import-linter only forbids ``amicus.server``/``amicus.tools`` from
this package) but the SDK's own store API requires a ``cwd`` for every existence check,
there is no coupling that is both correct and decoupled from the persisted shape. So this
prunes by a bounded, oldest-first eviction instead: entries are written in insertion order
(the JSON object key order, no longer alphabetically sorted) and, once a new task_id would
push the map past MAX_ENTRIES, the oldest first insertions are dropped first. Re-recording a
task_id already present updates its job without refreshing its position.

The bound counts distinct task_ids recorded, not jobs in flight (#680). Every tasked call
on every workspace sharing this state dir records one, whether or not its job has
finished, so a job's association is evicted once MAX_ENTRIES later task_ids have been
recorded, even if every one of those jobs ran and finished before the next started. A
long-running job can therefore lose recovery by task_id while it is still running; the
job itself is untouched and an unfiltered amicus_job_list in its workspace still finds
it. amicus_capabilities' tasks.fallback discloses this bound to clients.

A map that reads but does not decode to a JSON object (malformed JSON, invalid UTF-8, a
non-object root) is damaged, not empty (#679); an object's non-string values are coerced
with str(), not treated as damage. Lookups read it as empty, but record()
first preserves its bytes under a unique ``tasks.json.corrupt-*`` name beside it, by a
hard link that leaves the live path in place, before replacing the map, so the earlier
associations stay recoverable by hand. Preserved copies are never pruned here."""

from __future__ import annotations

import contextlib
import json
import math
import os
import stat
import tempfile
import time
from pathlib import Path

# Bound on acquiring the map's cross-process lock: a sibling holding it degrades this
# record() call to a raised OSError (caught and logged by lifecycle.run_sync's narrow
# OSError handler) rather than blocking a worker indefinitely.
LOCK_ACQUIRE_TIMEOUT_S = 2.0
_LOCK_POLL_SECONDS = 0.01

# Bound on the number of task_id -> job_id entries the map retains. Once record() would
# push the map past this, the oldest entries (by insertion order) are dropped first, under
# the same lock as the write, so the file — and the read-modify-write cost and lock hold
# time around it — can never grow without bound. See the module docstring for why this is
# a size bound rather than a job-liveness check, and how the value below was chosen.
MAX_ENTRIES = 1000


def _acquire_flock(fd: int, timeout: float) -> None:
    """Take ``LOCK_EX`` on ``fd``, polling ``LOCK_NB`` until ``timeout`` elapses. Raises
    OSError on timeout (never blocks indefinitely) so a stuck sibling degrades a single
    record() call instead of hanging the caller."""
    try:
        import fcntl  # noqa: PLC0415 - POSIX only; server startup guard rejects non-POSIX
    except ImportError:  # pragma: no cover - non-POSIX
        return
    if not math.isfinite(timeout) or timeout < 0:
        raise ValueError(f"timeout must be finite and non-negative, got {timeout!r}")
    deadline = time.monotonic() + timeout
    while True:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise OSError("timed out acquiring the task map lock") from None
            time.sleep(min(_LOCK_POLL_SECONDS, remaining))


def _release_flock(fd: int) -> None:
    try:
        import fcntl  # noqa: PLC0415 - mirrors the import guard in _acquire_flock
    except ImportError:  # pragma: no cover - non-POSIX
        return
    with contextlib.suppress(OSError):
        fcntl.flock(fd, fcntl.LOCK_UN)


class TaskMapDamaged(ValueError):
    """The map file was read but does not hold a JSON object."""


class TaskJobMap:
    def __init__(self, path: Path) -> None:
        self._path = Path(path)

    def _load(self) -> dict[str, str]:
        """The map on disk. A missing file is an empty map. A file that reads but is not a
        JSON object raises TaskMapDamaged. Any other OSError propagates: it says nothing
        about what the file holds, so a writer that took it for an empty map would replace
        every entry with its own."""
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except ValueError as exc:  # JSONDecodeError and UnicodeDecodeError
            raise TaskMapDamaged(str(exc)) from exc
        if not isinstance(raw, dict):
            raise TaskMapDamaged(f"root is {type(raw).__name__}, not an object")
        return {str(k): str(v) for k, v in raw.items()}

    def _read(self) -> dict[str, str]:
        """``_load`` for a lookup, which writes nothing: a damaged or unreadable map is
        empty. A caller that must tell an unreadable map from a miss uses read_strict."""
        try:
            return self.read_strict()
        except OSError:
            return {}

    def read_strict(self) -> dict[str, str]:
        """``_load`` with a damaged map read as empty, as a lookup reads it, but an OSError
        raised: a filtered lookup that read no map must not report a genuine miss (#678)."""
        try:
            return self._load()
        except TaskMapDamaged:
            return {}

    def _preserve_damaged(self) -> Path:
        """Hard-link the damaged map to a new unique name beside it, never overwriting one
        and never removing the live path, so a failed replace still leaves it in place. A
        copy already linked to the same file is reused, so repeated failed records do not
        pile up links to one inode."""
        live = self._path.stat()
        for existing in self._path.parent.glob(f"{self._path.name}.corrupt-*"):
            with contextlib.suppress(OSError):
                # lstat, not samefile: a symlink to the live path would resolve to the
                # replacement once it lands and preserve nothing.
                st = existing.lstat()
                if stat.S_ISREG(st.st_mode) and (st.st_dev, st.st_ino) == (
                    live.st_dev,
                    live.st_ino,
                ):
                    return existing
        while True:
            backup = self._path.with_name(f"{self._path.name}.corrupt-{time.time_ns()}")
            try:
                os.link(self._path, backup)
            except FileExistsError:
                continue
            return backup

    def entries(self) -> dict[str, str]:
        return self._read()

    def job_for(self, task_id: str) -> str | None:
        return self._read().get(task_id)

    def task_for(self, job_id: str) -> str | None:
        """The first task that named ``job_id``, in insertion order. A keyed sync replay
        from another task records a further forward entry (so that task can recover the
        job by task_id) without changing which task the job reports. Record order is not
        creation: an untasked creator records nothing, and a creator and a replayer that
        both record may do so in either order."""
        for task_id, job in self._read().items():
            if job == job_id:
                return task_id
        return None

    def record(self, task_id: str, job_id: str) -> None:
        """Read-modify-write the whole map under an exclusive cross-process lock, so
        concurrent tasked runs never clobber each other's entries. Raises OSError (never
        blocks indefinitely) if the lock cannot be taken within LOCK_ACQUIRE_TIMEOUT_S, or
        if the existing map cannot be read, in which case nothing is written. A damaged map is
        preserved beside it first, then replaced (#679).

        Prunes under the SAME lock, before writing: once the map would hold more than
        MAX_ENTRIES, the oldest entries (by insertion order, i.e. JSON object key order —
        the file is no longer written with sort_keys, since alphabetical order would
        destroy the recency signal eviction depends on) are dropped first. A second lock
        or a background sweep would let pruning race a concurrent record(); doing it here
        makes that impossible."""
        self._path.parent.mkdir(parents=True, exist_ok=True)
        lock_path = self._path.with_name(self._path.name + ".lock")
        lock_fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o644)
        try:
            _acquire_flock(lock_fd, LOCK_ACQUIRE_TIMEOUT_S)
            try:
                try:
                    data = self._load()
                except TaskMapDamaged:
                    self._preserve_damaged()
                    data = {}
                data[task_id] = job_id
                if len(data) > MAX_ENTRIES:
                    for stale_task_id in list(data)[: len(data) - MAX_ENTRIES]:
                        del data[stale_task_id]
                fd, tmp_name = tempfile.mkstemp(dir=self._path.parent, suffix=".tmp")
                tmp = Path(tmp_name)
                try:
                    with os.fdopen(fd, "w", encoding="utf-8") as fh:
                        json.dump(data, fh)
                    tmp.replace(self._path)
                finally:
                    if tmp.exists():
                        tmp.unlink()
            finally:
                _release_flock(lock_fd)
        finally:
            os.close(lock_fd)
