"""A job record that is not one (#695): `amicus.jobs.records` tells absent, unreadable,
corrupt and valid apart, and the store keeps a corrupt record, without letting it break
the rest of its workspace, until it is past the retention amicus discloses."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest

from amicus._worker import _atomic_write
from amicus.jobs import records
from amicus.jobs.records import MetaCorrupt, MetaUnreadable, ResultUnreadable
from amicus.jobs.store import DiscardOutcome, JobCapReached, JobStore

_WRITE_DONE = "import json; open('result.json','w').write(json.dumps({'ok': True, 'tool': 't'}))"
_DONE_PAYLOAD = {"ok": True, "tool": "t"}  # what _WRITE_DONE writes
_HUGE_INT = "1" + "0" * 400  # parses as an int no float can hold


def _store(tmp_path, **kw) -> JobStore:
    opts = {"ttl_seconds": 3600, "max_seconds": 60, "max_count": 50}
    opts.update(kw)
    return JobStore(root=tmp_path / "jobs", **opts)


def _factory(code: str):
    return lambda _jd: [sys.executable, "-c", code]


def _done_job(store: JobStore, cwd: str) -> tuple[str, Path]:
    job_id, _ = store.start(_factory(_WRITE_DONE), cwd, kind="k")
    deadline = time.monotonic() + 5.0
    while store.status(cwd, job_id)["status"] == "running":
        assert time.monotonic() < deadline
        time.sleep(0.02)
    assert store.status(cwd, job_id)["status"] == "done"
    return job_id, store._job_dir(cwd, job_id)


def _seed_done(store: JobStore, cwd: str) -> tuple[str, Path]:
    """The record `_done_job` leaves, written through the store's own writers with no
    worker process: the metadata `JobStore.start` writes, `_worker._atomic_write` for the
    payload, then `JobStore._mark_done` to stamp it done and publish meta.json. For tests
    whose assertions begin after completion; `test_a_seeded_done_record_matches_a_real_one`
    keeps it in step with a real run."""
    job_id = uuid4().hex
    jd = store._job_dir(cwd, job_id)
    jd.mkdir(parents=True)
    (jd / "stderr.log").touch()  # JobStore.start opens it for the worker
    started = time.time()
    meta = {
        "job_id": job_id,
        "kind": "k",
        "pid": 0,  # inert: a done record is never signalled
        "owner": uuid4().hex,  # no live process in this run owns it
        "started_epoch": started,
        "started_at": datetime.now(UTC).isoformat(),
        "deadline_epoch": started + store.max_seconds,
        "completed_epoch": None,
        "terminal_status": None,
        "delivered_epoch": None,
        "extra": {},
    }
    _atomic_write(jd / "result.json", dict(_DONE_PAYLOAD))
    store._mark_done(jd, meta, dict(_DONE_PAYLOAD))
    return job_id, jd


def test_a_seeded_done_record_matches_a_real_one(tmp_path):
    """The seeded record has a real run's metadata keys and values, up to ids, process
    identity and clocks, the same files, the same payload, and
    reads, lists, fetches and discards the same way."""
    store = _store(tmp_path)
    cwd = str(tmp_path)
    real_id, real = _done_job(store, cwd)
    seeded_id, seeded = _seed_done(store, cwd)
    real_meta = json.loads((real / "meta.json").read_text())
    seeded_meta = json.loads((seeded / "meta.json").read_text())
    assert seeded_meta.keys() == real_meta.keys()
    varying = {"job_id", "pid", "owner", "started_epoch", "started_at"}
    varying |= {"deadline_epoch", "completed_epoch"}
    assert {k: v for k, v in seeded_meta.items() if k not in varying} == {
        k: v for k, v in real_meta.items() if k not in varying
    }
    for meta, job_id in ((real_meta, real_id), (seeded_meta, seeded_id)):
        assert meta["job_id"] == job_id and meta["delivered_epoch"] is None
        assert meta["started_epoch"] <= meta["completed_epoch"]
        assert meta["deadline_epoch"] == meta["started_epoch"] + store.max_seconds
    assert {p.name for p in real.iterdir()} == {p.name for p in seeded.iterdir()}
    for jd in (real, seeded):
        assert json.loads((jd / "result.json").read_text()) == _DONE_PAYLOAD
    for job_id in (real_id, seeded_id):
        status = store.status(cwd, job_id)
        assert status["status"] == "done" and status["result_ok"] is True
        assert store.result_payload(cwd, job_id)[1] == _DONE_PAYLOAD
    assert {row["job_id"] for row in store.list_jobs(cwd)} == {real_id, seeded_id}
    for job_id, jd in ((real_id, real), (seeded_id, seeded)):
        store.discard(cwd, job_id, expected="done")
        assert not jd.exists()


def _with(**changes) -> object:
    """A corruption that keeps the record a JSON object and breaks the named fields."""

    def edit(meta: dict) -> bytes:
        return json.dumps({**meta, **changes}).encode()

    return edit


def _raw(text: str) -> object:
    """A corruption given as JSON text, for values json.dumps cannot write."""

    def edit(meta: dict) -> bytes:
        return text.replace("VALID", json.dumps(meta)[1:-1]).encode()

    return edit


def _without(key: str) -> object:
    def edit(meta: dict) -> bytes:
        return json.dumps({k: v for k, v in meta.items() if k != key}).encode()

    return edit


# Every shape here once raised out of, or silently mis-served, an operation on the whole
# workspace. The first four are the issue's table.
CORRUPT = {
    "array": lambda _meta: b"[]",
    "invalid_utf8": lambda _meta: b"\xff\xfe{}",
    "string_started_epoch": _with(started_epoch="soon"),
    "unparsable_json": lambda _meta: b"{bad json",
    "empty_file": lambda _meta: b"",
    "empty_object": lambda _meta: b"{}",
    "json_null": lambda _meta: b"null",
    "nested_past_the_parser": lambda _meta: b"[" * 200_000,
    "missing_started_epoch": _without("started_epoch"),
    "bool_started_epoch": _with(started_epoch=True),
    "nan_started_epoch": _raw('{VALID, "started_epoch": NaN}'),
    "infinite_started_epoch": _raw('{VALID, "started_epoch": Infinity}'),
    "negative_started_epoch": _with(started_epoch=-1.0),
    "unrepresentable_started_epoch": _with(started_epoch=1e308),
    "oversized_int_started_epoch": _raw(f'{{VALID, "started_epoch": {_HUGE_INT}}}'),
    "null_deadline_epoch": _with(deadline_epoch=None),
    "string_deadline_epoch": _with(deadline_epoch="never"),
    "unrepresentable_completed_epoch": _with(completed_epoch=1e308),
    "string_completed_epoch": _with(completed_epoch="yesterday"),
    "string_delivered_epoch": _with(delivered_epoch="yes"),
    "another_jobs_id": _with(job_id="0" * 32),
    "non_string_job_id": _with(job_id=7),
    "non_string_kind": _with(kind=["consult"]),
    "non_string_started_at": _with(started_at=1700000000),
    "unhashable_terminal_status": _with(terminal_status=["done"]),
    "unknown_terminal_status": _with(terminal_status="exploded"),
    "list_extra": _with(extra=["backend"]),
    "string_cleanup_warnings": _with(cleanup_warnings="none"),
    "non_string_cleanup_warning": _with(cleanup_warnings=[1]),
}


@pytest.fixture(params=sorted(CORRUPT))
def corrupted(request, tmp_path) -> tuple[JobStore, str, str, Path, bytes]:
    """A workspace holding one healthy done job and one whose meta.json was corrupted
    after it finished, its result.json still beside it."""
    store = _store(tmp_path)
    cwd = str(tmp_path)
    _seed_done(store, cwd)
    job_id, jd = _seed_done(store, cwd)
    planted = CORRUPT[request.param](json.loads((jd / "meta.json").read_text()))
    (jd / "meta.json").write_bytes(planted)
    return store, cwd, job_id, jd, planted


def _assert_preserved(jd: Path, planted: bytes) -> None:
    assert (jd / "meta.json").read_bytes() == planted
    assert json.loads((jd / "result.json").read_text()) == {"ok": True, "tool": "t"}


def test_read_meta_tells_corrupt_from_absent_and_unreadable(corrupted, monkeypatch):
    _store_, _cwd, _job_id, jd, _planted = corrupted
    with pytest.raises(MetaCorrupt) as info:
        records.read_meta(jd)
    # No errno and nothing of the file: what it holds never leaves the store.
    assert info.value.errno is None and info.value.args == ("job record corrupt",)
    assert isinstance(info.value, MetaUnreadable)


def test_a_corrupt_record_leaves_the_listing_working(corrupted):
    store, cwd, job_id, jd, planted = corrupted
    listed = store.list_jobs(cwd)
    assert [row["status"] for row in listed] == ["done"]
    assert listed[0]["job_id"] != job_id
    _assert_preserved(jd, planted)


def test_a_corrupt_record_does_not_stop_a_start_while_capacity_remains(corrupted):
    store, cwd, _job_id, jd, planted = corrupted
    new_id, _ = _done_job(store, cwd)
    assert new_id in {row["job_id"] for row in store.list_jobs(cwd)}
    _assert_preserved(jd, planted)


def test_a_corrupt_record_is_reported_as_such_on_its_own_reads(corrupted):
    store, cwd, job_id, jd, planted = corrupted
    for read in (store.status, store.result_payload, store.cancel, store.mark_delivered):
        with pytest.raises(MetaCorrupt) as info:
            read(cwd, job_id)
        assert info.value.signalled is False  # nothing was sent to any worker
    # The state the caller named cannot be verified, so nothing is deleted.
    for expected in ("done", "failed", "cancelled", "timeout"):
        assert store.discard(cwd, job_id, expected=expected) is DiscardOutcome.DELETE_FAILED
    # A key that points at it keeps pointing at it: never reclaimed for a new paid run.
    facts = store._resolve_job_facts(cwd, job_id)
    assert facts is not None and facts.exists and not facts.terminal
    _assert_preserved(jd, planted)


def _age(jd: Path, seconds: float) -> None:
    """Backdate the directory and everything in it, as if nothing had changed since."""
    then = time.time() - seconds
    for path in (*jd.iterdir(), jd):
        os.utime(path, (then, then), follow_symlinks=False)


def test_a_corrupt_record_with_a_result_expires_on_the_ttl(corrupted):
    """It holds an answer no call can return, so it must not outlive the retention the
    tools disclose. Its own clocks cannot be trusted; its files' can."""
    store, cwd, job_id, jd, planted = corrupted
    _age(jd, store.ttl_seconds - 60)
    assert store.list_jobs(cwd) and jd.is_dir()  # not yet: a listing reaps what is due
    _assert_preserved(jd, planted)
    _age(jd, store.ttl_seconds + 60)
    healthy = [row["job_id"] for row in store.list_jobs(cwd)]
    assert not jd.exists() and job_id not in healthy and len(healthy) == 1
    assert store.status(cwd, job_id) is None  # and reads as any expired record does


def test_a_direct_read_expires_a_due_corrupt_record_too(corrupted):
    store, cwd, job_id, jd, _planted = corrupted
    _age(jd, store.ttl_seconds + 60)
    assert store.status(cwd, job_id) is None and not jd.exists()


def test_an_expired_corrupt_record_frees_its_slot(corrupted, tmp_path):
    _store_, cwd, _job_id, jd, _planted = corrupted
    full = _store(tmp_path, max_count=2)
    healthy = next(row["job_id"] for row in full.list_jobs(cwd))
    healthy_dir = full._job_dir(cwd, healthy)
    (healthy_dir / "meta.json").write_bytes(b"[]")  # two corrupt records fill the cap
    with pytest.raises(JobCapReached):
        full.start(_factory(_WRITE_DONE), cwd, kind="k")
    _age(jd, full.ttl_seconds + 60)
    job_id, _ = full.start(_factory(_WRITE_DONE), cwd, kind="k")
    assert not jd.exists() and healthy_dir.is_dir() and full._job_dir(cwd, job_id).is_dir()


def test_one_newer_file_keeps_a_corrupt_record(corrupted):
    """Age is the newest change to anything in the directory, not the oldest."""
    store, cwd, _job_id, jd, planted = corrupted
    _age(jd, store.ttl_seconds + 60)
    os.utime(jd / "result.json")
    store.list_jobs(cwd)
    _assert_preserved(jd, planted)


def test_a_corrupt_record_without_a_result_waits_out_a_whole_job_first(corrupted):
    """Nothing says its worker stopped, and the store cannot stop it, so it is kept for
    everything a job could take and then the TTL: the idempotency horizon."""
    store, cwd, _job_id, jd, planted = corrupted
    (jd / "result.json").unlink()
    horizon = store.ttl_seconds + store.max_seconds + store.terminate_grace_seconds
    assert horizon == store._idem_index(cwd).horizon_seconds
    _age(jd, horizon - 30)  # well past the TTL alone
    store.list_jobs(cwd)
    assert (jd / "meta.json").read_bytes() == planted
    _age(jd, horizon + 30)
    store.list_jobs(cwd)
    assert not jd.exists()


@pytest.mark.parametrize("lock", ["worker.lock", "terminate.lock"])
def test_a_corrupt_record_is_never_removed_while_a_lock_on_it_is_held(corrupted, lock, tmp_path):
    """A live worker holds worker.lock for its whole life, and a claimant terminating one
    holds terminate.lock. Here a real second process holds it; however old everything
    looks, the directory stays, on a listing, a direct read and a start at a full cap."""
    store, cwd, job_id, jd, planted = corrupted
    holder = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import fcntl, os, sys\n"
            "fd = os.open(sys.argv[1], os.O_CREAT | os.O_RDWR, 0o600)\n"
            "fcntl.flock(fd, fcntl.LOCK_EX)\n"
            "print('held', flush=True)\n"
            "sys.stdin.read()\n",
            str(jd / lock),
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert holder.stdout is not None and holder.stdout.readline().strip() == "held"
        _age(jd, 10 * (store.ttl_seconds + store.max_seconds))
        full = _store(tmp_path, max_count=1)
        full.list_jobs(cwd)
        with pytest.raises(MetaCorrupt):
            full.status(cwd, job_id)
        with pytest.raises(JobCapReached):
            full.start(_factory(_WRITE_DONE), cwd, kind="k")
        _assert_preserved(jd, planted)
        assert holder.poll() is None
    finally:
        holder.communicate("")
    # Released, and still as old: the same listing now removes it.
    _age(jd, 10 * (store.ttl_seconds + store.max_seconds))
    store.list_jobs(cwd)
    assert not jd.exists()


def test_a_corrupt_record_dated_in_the_future_is_kept(corrupted):
    store, cwd, _job_id, jd, planted = corrupted
    _age(jd, -3600)
    store.list_jobs(cwd)
    _assert_preserved(jd, planted)


def test_only_a_plain_job_directory_is_ever_removed_as_corrupt(tmp_path):
    """Removal reaches a directory amicus has never been able to interpret, so it is held
    to what a job directory is: named as a job id, not a symlink, holding regular files."""
    store = _store(tmp_path)
    cwd = str(tmp_path)
    _job_id, real = _seed_done(store, cwd)
    ws = real.parent
    odd = ws / "not-a-job-id"
    nested = ws / ("a" * 32)
    target = tmp_path / "elsewhere"
    link = ws / ("b" * 32)
    for directory in (odd, nested, target):
        directory.mkdir()
        (directory / "meta.json").write_bytes(b"[]")
        (directory / "result.json").write_text("{}")
    (nested / "sub").mkdir()
    link.symlink_to(target, target_is_directory=True)
    for directory in (odd, nested, target):
        _age(directory, store.ttl_seconds + 60)
    os.utime(link, (0, 0), follow_symlinks=False)
    # Asked directly as well as through a listing: removing any of these would fail part
    # way and be rolled back, which would hide a guard that had stopped refusing them.
    assert store._corrupt_expired(real) is False  # still fresh
    _age(real, store.ttl_seconds + 60)
    assert store._corrupt_expired(real) is True  # the control: a plain job directory is due
    assert [store._corrupt_expired(d) for d in (odd, nested, link)] == [False, False, False]
    (real / "meta.json").write_bytes(b"[]")
    _age(real, store.ttl_seconds + 60)  # the write above made it new again
    store.list_jobs(cwd)
    assert not real.exists()
    assert (odd / "meta.json").exists() and (nested / "meta.json").exists()
    assert link.is_symlink() and (target / "result.json").exists()


def test_a_transiently_unreadable_record_is_still_never_reaped(tmp_path, monkeypatch):
    """Only a record that was read and is not one expires this way. One that could not be
    read may be intact, so its age stays unknowable, as before (#530)."""
    store = _store(tmp_path)
    cwd = str(tmp_path)
    _job_id, jd = _seed_done(store, cwd)
    _age(jd, 10 * store.ttl_seconds)
    real = Path.read_text

    def deny(self, *a, **kw):
        if self.name == "meta.json":
            raise PermissionError(13, "denied")
        return real(self, *a, **kw)

    monkeypatch.setattr(Path, "read_text", deny)
    with pytest.raises(MetaUnreadable):
        store.list_jobs(cwd)
    with pytest.raises(JobCapReached):
        _store(tmp_path, max_count=1).start(_factory(_WRITE_DONE), cwd, kind="k")
    assert (jd / "meta.json").exists() and (jd / "result.json").exists()


def test_a_corrupt_record_holds_its_slot_and_is_never_evicted(corrupted, tmp_path):
    """Counted like an unreadable record (#530): whether its result was returned, and
    whether its worker stopped, cannot be known, so the cap may not delete it. A full cap
    refuses before anything is spawned, and says how many of its slots are corrupt."""
    store, cwd, job_id, jd, planted = corrupted
    healthy = next(row["job_id"] for row in store.list_jobs(cwd))
    assert store.discard(cwd, healthy) is DiscardOutcome.REMOVED
    full = _store(tmp_path, max_count=1)
    before = sorted(p.name for p in store._ws_dir(cwd).iterdir())
    with pytest.raises(JobCapReached) as info:
        full.start(_factory(_WRITE_DONE), cwd, kind="k")
    assert (info.value.held, info.value.corrupt) == (1, 1)
    assert sorted(p.name for p in store._ws_dir(cwd).iterdir()) == before
    assert job_id in before
    _assert_preserved(jd, planted)


def test_a_repaired_record_reads_back_as_it_was(tmp_path):
    store = _store(tmp_path)
    cwd = str(tmp_path)
    job_id, jd = _seed_done(store, cwd)
    good = (jd / "meta.json").read_bytes()
    (jd / "meta.json").write_bytes(b"[]")
    with pytest.raises(MetaCorrupt):
        store.status(cwd, job_id)
    (jd / "meta.json").write_bytes(good)
    rec, payload = store.result_payload(cwd, job_id)
    assert rec["status"] == "done" and payload == {"ok": True, "tool": "t"}


def test_an_absent_meta_is_not_a_record(tmp_path):
    jd = tmp_path / ("a" * 32)
    jd.mkdir()
    assert records.read_meta(jd) is None


def test_an_unreadable_meta_is_not_corrupt(tmp_path):
    jd = tmp_path / ("a" * 32)
    (jd / "meta.json").mkdir(parents=True)  # a directory: EISDIR, or EACCES on Windows
    with pytest.raises(MetaUnreadable) as info:
        records.read_meta(jd)
    assert not isinstance(info.value, MetaCorrupt) and info.value.errno is not None


def test_the_exceptions_are_still_importable_from_the_store():
    from amicus.jobs import store

    assert store.ResultUnreadable is ResultUnreadable
    assert store.MetaUnreadable is MetaUnreadable


# --- what the validator must NOT reject ---------------------------------------


def _valid(job_id: str, **changes) -> dict:
    now = time.time()
    meta = {
        "job_id": job_id,
        "kind": "k",
        "pid": 1,
        "owner": "someone-else",
        "started_epoch": now - 5,
        "started_at": "2026-01-01T00:00:00+00:00",
        "deadline_epoch": now + 60,
        "completed_epoch": now,
        "terminal_status": "done",
        "delivered_epoch": None,
        "extra": {},
    }
    meta.update(changes)
    return meta


@pytest.mark.parametrize(
    "changes",
    [
        {},
        # Malformed, and each already degraded by the reader that owns it: `_meta_pid`
        # treats the pid as absent, `_claim_of` the claim as none, and a status row
        # reports result_ok only when it is a real boolean.
        {"pid": "12"},
        {"pid": True},
        {"pid": -4},
        {"terminating": "soon"},
        {"terminating": {"reason": "timeout", "epoch": "now"}},
        {"result_ok": "yes"},
        # Written by a release newer than this one.
        {"some_future_field": {"anything": [1, 2]}},
        # Integers where this release writes floats.
        {"started_epoch": 1_700_000_000, "completed_epoch": 1_700_000_001},
        {"cleanup_warnings": ["could not remove a worktree"]},
        {"delivered_epoch": 1_700_000_002.5},
    ],
    ids=str,
)
def test_tolerated_fields_do_not_make_a_record_corrupt(tmp_path, changes):
    jd = tmp_path / ("b" * 32)
    jd.mkdir()
    meta = _valid(jd.name, **changes)
    (jd / "meta.json").write_text(json.dumps(meta))
    assert records.read_meta(jd) == meta


@pytest.mark.parametrize(
    "missing",
    ["job_id", "kind", "started_at", "deadline_epoch", "delivered_epoch", "extra", "pid", "owner"],
)
def test_a_record_an_older_release_wrote_is_valid(tmp_path, missing):
    """Only `started_epoch` is required. `delivered_epoch` in particular predates
    delivery tracking, and its absence is what tells the cap so."""
    jd = tmp_path / ("c" * 32)
    jd.mkdir()
    meta = _valid(jd.name)
    del meta[missing]
    (jd / "meta.json").write_text(json.dumps(meta))
    assert records.read_meta(jd) == meta
    assert missing not in records.read_meta(jd)


def test_a_termination_claim_with_an_oversized_epoch_reads_as_no_claim(tmp_path):
    """`math.isfinite` raises on an int no float can hold; the claim is malformed, which
    `_claim_of` reports as none, and the record stays valid and listable."""
    store = _store(tmp_path)
    cwd = str(tmp_path)
    job_id, jd = _seed_done(store, cwd)
    text = (jd / "meta.json").read_text()
    claim = f', "terminating": {{"reason": "timeout", "epoch": {_HUGE_INT}}}}}'
    (jd / "meta.json").write_text(text[:-1] + claim)
    assert JobStore._claim_of(records.read_meta(jd)) is None
    assert [row["job_id"] for row in store.list_jobs(cwd)] == [job_id]


def test_an_activity_file_with_an_oversized_epoch_does_not_break_a_status_read(tmp_path):
    store = _store(tmp_path)
    cwd = str(tmp_path)
    job_id, jd = _seed_done(store, cwd)
    (jd / "activity.json").write_text(f'{{"events_seen": 3, "last_event_epoch": {_HUGE_INT}}}')
    row = store.status(cwd, job_id)
    assert (row["events_seen"], row["last_event_at"]) == (3, None)


def test_write_meta_round_trips_through_read_meta(tmp_path):
    jd = tmp_path / ("d" * 32)
    jd.mkdir()
    meta = _valid(jd.name)
    records.write_meta(jd, meta)
    assert records.read_meta(jd) == meta
    assert not (jd / "meta.json.tmp").exists()


def test_meta_corrupt_is_caught_wherever_an_unreadable_record_is():
    assert issubclass(MetaCorrupt, MetaUnreadable) and issubclass(MetaUnreadable, ResultUnreadable)
    assert MetaCorrupt(signalled=True).signalled is True
