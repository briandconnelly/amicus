"""A delegate's binary changes are omitted from the returned patch and disclosed (#683)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from tests.sdk.conftest import run_git

from amicus.errors import error_envelope
from amicus.orchestration import finalize as fz
from amicus.orchestration import worktree
from amicus.schemas.envelope import ContextSummary, DelegateBaseline, Meta
from amicus.sdk.backend.protocol import ExecResult

_BASELINE = DelegateBaseline(source_commit="1" * 40, tree="2" * 40, seed="seeded")
_MARKER = b"\x00\x01PAYLOAD-MARKER-\xfe\xff"


@pytest.fixture
def repo(tmp_path):
    run_git(tmp_path, "init", "-q")
    run_git(tmp_path, "config", "user.email", "t@t.co")
    run_git(tmp_path, "config", "user.name", "t")
    (tmp_path / "a.py").write_text("x = 1\n")
    (tmp_path / "keep.bin").write_bytes(b"\x00keep-old")
    (tmp_path / "gone.bin").write_bytes(b"\x00gone-old")
    run_git(tmp_path, "add", "-A")
    run_git(tmp_path, "commit", "-qm", "init")
    return tmp_path


def _capture(wt):
    return worktree.capture(wt.path, timeout=30, baseline=wt.baseline, capture_dir=wt.capture_dir)


def _binary_edit(wt_path: str) -> None:
    root = Path(wt_path)
    (root / "keep.bin").write_bytes(b"\x00keep-new" + _MARKER)  # modify
    (root / "added.bin").write_bytes(b"\x00added" + _MARKER)  # add
    (root / "gone.bin").unlink()  # delete


def test_binary_add_modify_delete_are_omitted_and_named(repo):
    wt = worktree.create(str(repo), timeout=30)
    try:
        _binary_edit(wt.path)
        captured = _capture(wt)
    finally:
        worktree.remove(str(repo), wt, timeout=30)
    assert captured.diff == ""
    assert sorted(captured.omitted_paths) == ["added.bin", "gone.bin", "keep.bin"]
    assert captured.stat is not None and captured.stat.files_changed == 3
    assert captured.changed


def test_text_part_of_a_mixed_change_applies_and_binary_payload_is_absent(repo):
    wt = worktree.create(str(repo), timeout=30)
    try:
        (Path(wt.path) / "a.py").write_text("x = 1\ny = 2\n")
        _binary_edit(wt.path)
        captured = _capture(wt)
    finally:
        worktree.remove(str(repo), wt, timeout=30)
    assert "Binary files" not in captured.diff and "+y = 2" in captured.diff
    assert "keep.bin" not in captured.diff and "added.bin" not in captured.diff
    assert captured.diff.startswith("diff --git a/a.py b/a.py\n")
    for flags in (["--check"], []):
        done = subprocess.run(
            ["git", "apply", *flags, "-"],
            cwd=repo,
            input=captured.diff.encode(),
            capture_output=True,
            check=False,
        )
        assert done.returncode == 0, done.stderr
    assert (repo / "a.py").read_text() == "x = 1\ny = 2\n"
    assert (repo / "keep.bin").read_bytes() == b"\x00keep-old"  # the omitted paths are untouched


def test_a_pure_binary_rename_is_carried_not_omitted(repo):
    wt = worktree.create(str(repo), timeout=30)
    try:
        (Path(wt.path) / "keep.bin").rename(Path(wt.path) / "moved.bin")
        captured = _capture(wt)
    finally:
        worktree.remove(str(repo), wt, timeout=30)
    assert "rename from keep.bin" in captured.diff and captured.omitted_paths == ()


def test_the_binary_payload_is_in_no_captured_text(repo):
    wt = worktree.create(str(repo), timeout=30)
    try:
        _binary_edit(wt.path)
        captured = _capture(wt)
    finally:
        worktree.remove(str(repo), wt, timeout=30)
    assert _MARKER.decode("utf-8", "replace") not in captured.diff
    assert "PAYLOAD-MARKER" not in repr(captured)


def test_binary_only_change_is_disclosed_not_reported_as_no_changes():
    captured = worktree.Capture(
        diff="",
        omitted_paths=("img/a.png", "b.bin"),
        stat=ContextSummary(files_changed=2, lines_added=0, lines_removed=0),
    )
    meta = Meta()
    out = fz.delegate_result(
        ExecResult(answer="done"),
        meta,
        captured=captured,
        aliases=(),
        max_diff_bytes=10_000,
        baseline=_BASELINE,
    )
    assert out["diff"] is None
    assert not out["summary"].startswith("The backend made no changes.")
    assert out["diffstat"] == "2 files changed, 0 insertions(+), 0 deletions(-)"
    m = out["meta"]
    assert m["omitted_paths"] == ["img/a.png", "b.bin"] and m["truncated"] is True
    assert "2 binary" in m["truncation_hint"] and "by hand" in m["truncation_hint"]


def test_a_text_change_with_omitted_binary_is_marked_incomplete():
    captured = worktree.Capture(
        diff="diff --git a/a.py b/a.py\n+x\n",
        omitted_paths=("b.bin",),
        stat=ContextSummary(files_changed=2, lines_added=1, lines_removed=0),
    )
    out = fz.delegate_result(
        ExecResult(answer="done"),
        Meta(),
        captured=captured,
        aliases=(),
        max_diff_bytes=10_000,
        baseline=_BASELINE,
    )
    assert out["diff"] == captured.diff and out["meta"]["truncated"] is True
    assert out["meta"]["omitted_paths"] == ["b.bin"]
    assert out["meta"]["context_summary"]["files_changed"] == 2


def test_no_changes_still_reads_as_no_changes():
    out = fz.delegate_result(
        ExecResult(answer="done"),
        Meta(),
        captured=worktree.Capture(
            diff="", stat=ContextSummary(files_changed=0, lines_added=0, lines_removed=0)
        ),
        aliases=(),
        max_diff_bytes=10_000,
        baseline=_BASELINE,
    )
    assert out["summary"].startswith("The backend made no changes.")
    assert out["meta"].get("omitted_paths") is None and out["meta"]["truncated"] is False


def test_a_stopped_runs_partial_work_carries_the_omission():
    envelope = error_envelope("timeout", "stopped", Meta())
    captured = worktree.Capture(
        diff="",
        omitted_paths=("b.bin",),
        stat=ContextSummary(files_changed=1, lines_added=0, lines_removed=0),
    )
    out = fz.with_partial_work(envelope, captured, 10_000, baseline=_BASELINE)
    assert "diff" not in out["partial"]
    assert out["partial"]["diffstat"] == "1 file changed, 0 insertions(+), 0 deletions(-)"
    assert out["meta"]["omitted_paths"] == ["b.bin"] and out["meta"]["truncated"] is True
