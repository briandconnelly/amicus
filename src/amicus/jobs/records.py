"""Reading and writing a job's ``meta.json``, the record the store keeps for it.

The first piece taken out of ``store.py`` (#695, #701). It holds no lock and knows
nothing about workers: ``JobStore`` calls it from inside its own locked sections, which
are unchanged.

A read has four outcomes, and a caller must be able to tell them apart, because each
permits something different:

- **absent** (``None``): no ``meta.json``. The directory is not a record. It may be
  another process's start mid-spawn, so it is neither counted nor deleted.
- **unreadable** (``MetaUnreadable``): the file exists and could not be opened or read
  (#530). The same read can succeed later.
- **corrupt** (``MetaCorrupt``): the file was read and is not a job record. The same read
  fails the same way until someone repairs the file.
- **valid**: a dict whose fields have the types the store computes with.

Unreadable and corrupt records are both *there*: a paid result may sit beside either, so
neither is ever reaped, evicted or stamped, and each holds a slot of the per-workspace
cap. ``MetaCorrupt`` subclasses ``MetaUnreadable`` so every path that already preserves
an unreadable record preserves a corrupt one without knowing the difference; the paths
that report to a caller tell them apart, because only one of them is worth retrying.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

TERMINAL_STATES = frozenset({"done", "failed", "cancelled", "timeout"})

# 3000-01-01T00:00:00Z. Every epoch the store writes is a ``time.time()`` reading or one
# plus a configured window, and it does arithmetic on what it reads back: differences,
# a multiplication by 1000, ``datetime.fromtimestamp`` of an epoch plus the TTL. A value
# json.loads accepts can break each of those (NaN, Infinity, 1e308, an integer too large
# for a float), so an epoch outside this range marks the record corrupt at the read
# rather than raising from whichever computation meets it first.
_MAX_EPOCH = 32_503_680_000

# Present on every record any release has written (the reader at
# ``c34bd91:src/amicus/sdk/core/jobs.py`` and this one agree), and the one field nothing
# can be derived without: age, order, elapsed time and the deadline window all start here.
_REQUIRED_EPOCH = "started_epoch"
_EPOCHS = ("deadline_epoch",)
_NULLABLE_EPOCHS = ("completed_epoch", "delivered_epoch")
_STRINGS = ("kind", "started_at")


class ResultUnreadable(Exception):
    """A job's ``result.json`` exists but could not be read (``EACCES``, ``EIO``,
    ``EMFILE``, ...), so whether the job is done is not knowable right now (#280).

    Distinct from an absent result, which the store reports as ``None`` and which means
    the job produced none. Raised by every read that would otherwise have to invent a
    terminal state: nothing is stamped on the record, nothing is deleted or finalized,
    and the same read can succeed once the file is readable again, which is why a caller
    reports it as a temporary error naming a free re-read, never as ``failed`` (whose
    repair says to pay again). Carries ``errno`` only: the message of an ``OSError`` can
    name a path, which never leaves the store.

    ``read_meta`` raises the subclass ``MetaUnreadable`` for a ``meta.json`` that exists
    but cannot be read (#530): the record's state is just as unknowable, and the same
    guarantees hold.
    """

    def __init__(self, errno: int | None) -> None:
        super().__init__(f"result unreadable (errno {errno})")
        self.errno = errno


class MetaUnreadable(ResultUnreadable):
    """A job's ``meta.json`` exists but could not be read (#530). Unlike an unreadable
    result, which a read reaches only once the worker is stopped, this can meet a running
    worker. ``signalled`` is True only when ``cancel`` raised it after signalling the
    worker; otherwise nothing is known about the worker, and nothing was sent to it."""

    def __init__(self, errno: int | None, *, signalled: bool = False) -> None:
        super().__init__(errno)
        self.args = (f"job record unreadable (errno {errno})",)
        self.signalled = signalled


class MetaCorrupt(MetaUnreadable):
    """A job's ``meta.json`` was read and is not a job record (#695): bytes that are not
    UTF-8, text that is not JSON, JSON that is not an object, or an object whose fields
    do not have the types the store computes with.

    Everything ``MetaUnreadable`` guarantees holds: the record is there, so it is never
    reaped, evicted, stamped or reported as absent or failed. What differs is that no
    retry helps, since ``meta.json`` is published atomically and this one was read whole.
    It carries no errno and no detail: what the file holds never leaves the store."""

    def __init__(self, *, signalled: bool = False) -> None:
        super().__init__(None, signalled=signalled)
        self.args = ("job record corrupt",)


def usable_epoch(value: object) -> bool:
    """Whether ``value`` is a real number the store can do its arithmetic on. The range
    comparison is the whole check: NaN fails both bounds, an infinity fails one, and an
    integer of any size compares without being converted to a float."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return 0 <= value < _MAX_EPOCH


def _well_formed(meta: object, job_id: str) -> bool:
    """Whether a parsed ``meta.json`` is a record the store can compute with.

    Validates only what the store, or the row it builds from the record, would otherwise
    raise on or misread. Three fields are deliberately left to the readers that already
    degrade them and are tested to: ``pid`` (``_meta_pid`` treats a malformed one as
    absent, so nothing is probed or signalled), ``terminating`` (``_claim_of`` treats a
    malformed claim as none) and ``result_ok`` (reported only when it is a real boolean).
    A key no release writes is ignored, so a newer release sharing this state root can
    add one. A key older releases did not write (``delivered_epoch``, ``result_ok``,
    ``cleanup_warnings``, ``terminating``) may be absent, and absence keeps its meaning.
    """
    if not isinstance(meta, dict):
        return False
    if not usable_epoch(meta.get(_REQUIRED_EPOCH)):
        return False
    if any(key in meta and not usable_epoch(meta[key]) for key in _EPOCHS):
        return False
    if any(meta.get(key) is not None and not usable_epoch(meta[key]) for key in _NULLABLE_EPOCHS):
        return False
    if any(key in meta and not isinstance(meta[key], str) for key in _STRINGS):
        return False
    # The record of some other job, copied or moved here: every answer it gave would be
    # about the wrong job.
    if "job_id" in meta and meta["job_id"] != job_id:
        return False
    terminal = meta.get("terminal_status")
    if terminal is not None and not (isinstance(terminal, str) and terminal in TERMINAL_STATES):
        return False
    if "extra" in meta and not isinstance(meta["extra"], dict):
        return False
    if "cleanup_warnings" in meta:
        warnings = meta["cleanup_warnings"]
        if not isinstance(warnings, list) or not all(isinstance(w, str) for w in warnings):
            return False
    return True


def read_meta(jd: Path) -> dict | None:
    """The job directory's record, or ``None`` when it has no ``meta.json``. Raises
    ``MetaUnreadable`` when the file exists and cannot be read, and ``MetaCorrupt`` when
    it was read and is not a job record."""
    try:
        meta = json.loads((jd / "meta.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise MetaUnreadable(exc.errno) from None
    except (ValueError, RecursionError):
        # Not UTF-8, not JSON (both are ValueError, which no OSError is), or nested past
        # what the parser will follow.
        raise MetaCorrupt from None
    if not _well_formed(meta, jd.name):
        raise MetaCorrupt
    return meta


def write_meta(jd: Path, meta: dict) -> None:
    # Atomic publication: a concurrent reader (status/list/_make_room in another
    # process) must never observe a torn meta.json, which would read as a corrupt record.
    tmp = jd / "meta.json.tmp"
    tmp.write_text(json.dumps(meta))
    tmp.replace(jd / "meta.json")


__all__ = [
    "TERMINAL_STATES",
    "MetaCorrupt",
    "MetaUnreadable",
    "ResultUnreadable",
    "read_meta",
    "usable_epoch",
    "write_meta",
]
