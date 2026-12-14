"""The persisted task_id -> job_id map (ADR 0004)."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from amicus.jobs import taskmap
from amicus.jobs.taskmap import MAX_ENTRIES, TaskJobMap


def test_record_and_lookup_survive_a_reopen(tmp_path):
    path = tmp_path / "tasks.json"
    m = TaskJobMap(path)
    assert m.job_for("t1") is None and m.entries() == {}
    m.record("t1", "j1")
    m.record("t2", "j2")
    again = TaskJobMap(path)
    assert again.job_for("t1") == "j1" and again.task_for("j2") == "t2"
    assert again.task_for("nope") is None
    assert again.entries() == {"t1": "j1", "t2": "j2"}


def test_a_missing_file_initializes_normally(tmp_path):
    path = tmp_path / "nested" / "tasks.json"
    assert TaskJobMap(path).entries() == {}
    TaskJobMap(path).record("t", "j")
    assert TaskJobMap(path).job_for("t") == "j"
    assert not list(path.parent.glob("*.tmp"))
    assert not list(path.parent.glob("tasks.json.corrupt-*")), "nothing to preserve"


@pytest.mark.parametrize(
    "damaged",
    [b"{not json", b'["t1", "j1"]', b"\xff\xfe not utf-8"],
    ids=["malformed-json", "non-object-root", "invalid-utf8"],
)
def test_a_damaged_map_is_preserved_before_the_next_record(tmp_path, damaged):
    """#679: a damaged map reads as empty for a lookup, and the next record() keeps its
    bytes beside it rather than overwriting the only copy of the earlier associations."""
    path = tmp_path / "tasks.json"
    path.write_bytes(damaged)
    task_map = TaskJobMap(path)
    assert task_map.entries() == {} and task_map.read_strict() == {}
    task_map.record("t", "j")
    assert task_map.entries() == {"t": "j"}
    [backup] = tmp_path.glob("tasks.json.corrupt-*")
    assert backup.read_bytes() == damaged
    task_map.record("t2", "j2")
    assert len(list(tmp_path.glob("tasks.json.corrupt-*"))) == 1, "a sound map is not copied"
    assert not list(tmp_path.glob("*.tmp"))


def test_a_failed_replace_leaves_the_damaged_map_in_place(tmp_path, monkeypatch):
    path = tmp_path / "tasks.json"
    path.write_bytes(b"{not json")

    def _fail(self, target):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(Path, "replace", _fail)
    with pytest.raises(OSError, match="No space"):
        TaskJobMap(path).record("t", "j")
    with pytest.raises(OSError, match="No space"):
        TaskJobMap(path).record("t", "j")
    assert path.read_bytes() == b"{not json"
    assert [b.read_bytes() for b in tmp_path.glob("tasks.json.corrupt-*")] == [b"{not json"]
    monkeypatch.undo()
    TaskJobMap(path).record("t", "j")
    assert TaskJobMap(path).entries() == {"t": "j"}
    assert [b.read_bytes() for b in tmp_path.glob("tasks.json.corrupt-*")] == [b"{not json"]


def test_a_preserved_copy_is_never_overwritten(tmp_path, monkeypatch):
    path = tmp_path / "tasks.json"
    clash = tmp_path / "tasks.json.corrupt-1"
    clash.write_bytes(b"older")
    path.write_bytes(b"[]")
    stamps = iter([1, 2])
    monkeypatch.setattr(taskmap.time, "time_ns", lambda: next(stamps))
    TaskJobMap(path).record("t", "j")
    assert clash.read_bytes() == b"older"
    assert (tmp_path / "tasks.json.corrupt-2").read_bytes() == b"[]"


def test_record_survives_concurrent_writers(tmp_path, monkeypatch):
    """N threads calling record() on one TaskJobMap concurrently must all survive: a
    tasked call's task_id -> job_id mapping is this task's entire recovery guarantee,
    and losing an entry under concurrency means amicus_job_list(task_id=...) comes back
    empty for a job that is still running and still spending money.

    This tests mutual exclusion, not the lock deadline: 200 writers released at once can
    outrun the 2 s deadline on a slow runner (#372), so the deadline is raised here, and
    a writer that raises fails the test as that error rather than as a missing entry."""
    monkeypatch.setattr(taskmap, "LOCK_ACQUIRE_TIMEOUT_S", 60.0)
    task_map = TaskJobMap(tmp_path / "tasks.json")
    n = 200
    barrier = threading.Barrier(n)
    errors: list[BaseException] = []

    def _record(i: int) -> None:
        barrier.wait()
        try:
            task_map.record(f"task-{i}", f"job-{i}")
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=_record, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert errors == []
    entries = task_map.entries()
    assert len(entries) == n
    assert entries == {f"task-{i}": f"job-{i}" for i in range(n)}


def test_map_does_not_grow_without_bound(tmp_path):
    """Recording well past MAX_ENTRIES must never leave the file holding more than
    MAX_ENTRIES mappings — the whole point of pruning is that the read-modify-write cost
    and the lock hold time around it stop growing on a long-running server."""
    task_map = TaskJobMap(tmp_path / "tasks.json")
    overflow = 50
    for i in range(MAX_ENTRIES + overflow):
        task_map.record(f"task-{i}", f"job-{i}")

    entries = task_map.entries()
    assert len(entries) == MAX_ENTRIES


def test_pruning_keeps_the_most_recently_recorded_entries(tmp_path):
    """Pruning evicts the OLDEST insertions, never one among the last MAX_ENTRIES: a
    client that just started a paid job can still recover it by task_id while the map is
    at capacity. Older associations are lost whether or not their jobs finished."""
    task_map = TaskJobMap(tmp_path / "tasks.json")
    overflow = 50
    total = MAX_ENTRIES + overflow
    for i in range(total):
        task_map.record(f"task-{i}", f"job-{i}")

    entries = task_map.entries()
    # The earliest-recorded entries are gone, and every entry among the last MAX_ENTRIES
    # recorded survived. The bound counts task ids recorded, not jobs in flight (#680).
    for i in range(overflow):
        assert f"task-{i}" not in entries
    for i in range(overflow, total):
        assert entries[f"task-{i}"] == f"job-{i}"


def test_sequential_records_evict_a_still_running_jobs_association(tmp_path):
    """#680: jobs that each finish before the next starts still count toward the bound,
    so a long-running job's association is lost after MAX_ENTRIES later task ids."""
    task_map = TaskJobMap(tmp_path / "tasks.json")
    task_map.record("long-running", "job-long")
    for i in range(MAX_ENTRIES - 1):
        task_map.record(f"task-{i}", f"job-{i}")
    assert task_map.job_for("long-running") == "job-long", "at the bound, still kept"
    task_map.record("one-more", "job-more")
    assert task_map.job_for("long-running") is None
    assert len(task_map.entries()) == MAX_ENTRIES


def test_re_recording_a_task_id_does_not_refresh_its_position(tmp_path):
    task_map = TaskJobMap(tmp_path / "tasks.json")
    task_map.record("first", "job-a")
    for i in range(MAX_ENTRIES - 1):
        task_map.record(f"task-{i}", f"job-{i}")
    task_map.record("first", "job-b")
    task_map.record("one-more", "job-more")
    assert task_map.job_for("first") is None


def test_a_failed_read_aborts_the_record_and_keeps_the_existing_entries(tmp_path, monkeypatch):
    """A read that fails for any reason but a missing file says nothing about what the map
    holds, so record() must not write over it: that would drop every other task's entry."""
    path = tmp_path / "tasks.json"
    task_map = TaskJobMap(path)
    task_map.record("t1", "j1")
    real_read_text = Path.read_text

    def _fail_once(self, *args, **kwargs):
        if self == path:
            monkeypatch.setattr(Path, "read_text", real_read_text)
            raise OSError(5, "Input/output error")
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", _fail_once)
    with pytest.raises(OSError, match="Input/output error"):
        task_map.record("t2", "j2")
    assert task_map.entries() == {"t1": "j1"}
    assert not list(tmp_path.glob("*.tmp"))
    task_map.record("t2", "j2")
    assert task_map.entries() == {"t1": "j1", "t2": "j2"}, "control: the retry lands"


def test_a_failed_read_still_reads_as_empty_for_a_lookup(tmp_path, monkeypatch):
    path = tmp_path / "tasks.json"
    task_map = TaskJobMap(path)
    task_map.record("t1", "j1")

    def _fail(self, *args, **kwargs):
        raise OSError(5, "Input/output error")

    monkeypatch.setattr(Path, "read_text", _fail)
    assert task_map.entries() == {} and task_map.job_for("t1") is None
    with pytest.raises(OSError, match="Input/output error"):
        task_map.read_strict()


def test_a_symlink_to_the_live_map_is_not_taken_as_its_copy(tmp_path):
    path = tmp_path / "tasks.json"
    path.write_bytes(b"{not json")
    (tmp_path / "tasks.json.corrupt-0").symlink_to(path)
    TaskJobMap(path).record("t", "j")
    copies = [b.read_bytes() for b in tmp_path.glob("tasks.json.corrupt-*") if not b.is_symlink()]
    assert copies == [b"{not json"]
