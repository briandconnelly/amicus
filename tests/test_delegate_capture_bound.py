"""Delegate capture is bounded and redact-first (#686)."""

from __future__ import annotations

import subprocess
import tracemalloc
from pathlib import Path

import pytest
from tests.sdk.conftest import run_git

from amicus.errors import error_envelope
from amicus.orchestration import finalize as fz
from amicus.orchestration import isolation, worktree
from amicus.schemas.envelope import DelegateBaseline, Meta
from amicus.sdk.backend.protocol import ExecResult

_BASELINE = DelegateBaseline(source_commit="1" * 40, tree="2" * 40, seed="seeded")
_MIB = 1024 * 1024


@pytest.fixture
def repo(tmp_path):
    run_git(tmp_path, "init", "-q")
    run_git(tmp_path, "config", "user.email", "t@t.co")
    run_git(tmp_path, "config", "user.name", "t")
    (tmp_path / "a.py").write_text("x = 1\n")
    run_git(tmp_path, "add", "-A")
    run_git(tmp_path, "commit", "-qm", "init")
    return tmp_path


def _capture(repo, edit, *, cap: int | None = None, timeout: int = 60) -> worktree.Capture:
    wt = worktree.create(str(repo), timeout=30)
    try:
        edit(Path(wt.path))
        return worktree.capture(
            wt.path,
            timeout=timeout,
            baseline=wt.baseline,
            capture_dir=wt.capture_dir,
            max_diff_bytes=cap,
        )
    finally:
        worktree.remove(str(repo), wt, timeout=30)


def _write_big(root: Path, size: int = 64 * _MIB) -> None:
    line = ("0123456789abcdef" * 64 + "\n").encode()  # 1025 bytes
    with (root / "big.txt").open("wb") as fh:
        for _ in range(size // len(line)):
            fh.write(line)


def _peak_of(fn):
    tracemalloc.start()
    try:
        result = fn()
        return result, tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def test_a_64_mib_change_with_a_1_mib_limit_stays_under_8_mib_on_both_paths(repo):
    """The success path and the stopped-run path share ``capture_diff``; each is measured
    through its own presentation, so no step re-materializes the patch."""
    cap = _MIB
    with isolation.WorktreeSite(str(repo), git_timeout=120, max_diff_bytes=cap) as site:
        _write_big(Path(site.cwd))

        def success():
            captured = site.capture_diff()
            return captured, fz.delegate_result(
                ExecResult(answer="ok"),
                Meta(),
                captured=captured,
                aliases=(),
                max_diff_bytes=cap,
                baseline=_BASELINE,
            )

        def stopped():
            captured = site.capture_diff()
            return captured, fz.with_partial_work(
                error_envelope("timeout", "stopped", Meta()), captured, cap, baseline=_BASELINE
            )

        (captured, ok), ok_peak = _peak_of(success)
        (_c, partial), stop_peak = _peak_of(stopped)
    print(f"tracemalloc peak: success={ok_peak} stopped={stop_peak}")
    assert ok_peak < 8 * _MIB and stop_peak < 8 * _MIB
    assert len(ok["diff"].encode()) <= cap and ok["meta"]["truncated"] is True
    assert "AMICUS_MAX_DELEGATE_DIFF_BYTES" in ok["meta"]["truncation_hint"]
    assert len(partial["partial"]["diff"].encode()) <= cap
    # The summary counts the whole change, not the retained prefix.
    assert captured.stat is not None and captured.stat.lines_added == 64 * _MIB // 1025


def test_a_credential_straddling_the_cap_is_never_partly_sent(repo):
    secret = "sk-" + "e" * 40
    filler = "".join(f"line {i:04d} padding padding padding\n" for i in range(60))
    body = filler + f'TOKEN = "{secret}"\n' + "tail = 1\n" * 20

    def edit(root):
        (root / "conf.txt").write_text(body)

    full = _capture(repo, edit)
    assert secret not in full.diff and full.redacted_paths == ("conf.txt",)
    secret_at = full.diff.index("[redacted")
    for cap in range(secret_at - 30, secret_at + 60, 7):
        captured = _capture(repo, edit, cap=cap)
        assert len(captured.diff.encode()) <= cap
        assert "sk-e" not in captured.diff, cap
        assert captured.truncated


def test_a_multi_line_private_key_is_redacted_before_the_cap(repo):
    key = (
        "-----BEGIN " + "PRIVATE KEY-----\n"
        "MIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSjAgEAAoIBAQC7\n"
        "abcdefghijklmnop\n"
        "-----END " + "PRIVATE KEY-----\n"
    )

    def edit(root):
        (root / "k.txt").write_text(key + "x = 1\n" * 10)

    captured = _capture(repo, edit, cap=400)
    assert "MIIEvQIBADANBg" not in captured.diff and "abcdefghijklmnop" not in captured.diff
    assert captured.redacted_paths == ("k.txt",)


def test_a_line_over_the_ceiling_withholds_its_whole_file_section(repo):
    secret = "sk-" + "e" * 40
    cap = 100_000
    long_line = "x" * (cap - 10) + secret + "y" * 200

    def edit(root):
        (root / "wide.js").write_text(long_line + "\n")
        (root / "ok.py").write_text("ok = 1\n")

    captured = _capture(repo, edit, cap=cap)
    assert "sk-e" not in captured.diff and "wide.js" not in captured.diff
    assert "+ok = 1" in captured.diff
    assert captured.omitted_paths == () and captured.withheld_paths == ("wide.js",)
    meta = Meta()
    fz.present_diff(captured, meta, cap)
    assert meta.omitted_paths == ["wide.js"] and meta.truncated is True
    assert "line" in (meta.truncation_hint or "")


def test_crlf_and_a_missing_final_newline_round_trip_under_the_cap(repo):
    (repo / "c.txt").write_bytes(b"x\r\ny\r\nz")
    run_git(repo, "add", "-A")
    run_git(repo, "commit", "-qm", "crlf")

    def edit(root):
        (root / "c.txt").write_bytes(b"x\r\nY\r\nz!")

    captured = _capture(repo, edit, cap=_MIB)
    assert " x\r\n-y\r\n" in captured.diff and "+Y\r\n+z!\n\\ No newline" in captured.diff
    done = subprocess.run(
        ["git", "apply", "-"],
        cwd=repo,
        input=captured.diff.encode(),
        capture_output=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert (repo / "c.txt").read_bytes() == b"x\r\nY\r\nz!"


def test_an_unterminated_last_line_is_kept_unterminated(repo):
    # git always ends a diff with a newline, so feed the accumulator directly.
    from amicus.orchestration import patchstream

    acc = patchstream.PatchAccumulator(max_bytes=None, ceiling=_MIB)
    for line in ("diff --git a/f b/f\n", "+a\r\n", "+b"):
        acc.feed(line)
    assert acc.finish().diff == "diff --git a/f b/f\n+a\r\n+b"


def test_a_cap_that_holds_nothing_is_truncated_not_unchanged(repo):
    captured = _capture(repo, lambda root: (root / "a.py").write_text("x = 2\n"), cap=10)
    assert captured.diff == "" and captured.truncated and captured.changed
    out = fz.delegate_result(
        ExecResult(answer="done"),
        Meta(),
        captured=captured,
        aliases=(),
        max_diff_bytes=10,
        baseline=_BASELINE,
    )
    assert not out["summary"].startswith("The backend made no changes.")
    assert out["meta"]["truncated"] is True and "10 bytes" in out["meta"]["truncation_hint"]
    assert out["diffstat"] == "1 file changed, 1 insertion(+), 1 deletion(-)"


def test_binary_sections_are_still_omitted_after_the_cap_is_reached(repo):
    def edit(root):
        (root / "a.py").write_text("x = 2\n" * 200)
        (root / "z.bin").write_bytes(b"\x00\x01")

    captured = _capture(repo, edit, cap=300)
    assert captured.truncated and captured.omitted_paths == ("z.bin",)


def test_a_non_utf8_line_is_still_a_decode_error(repo):
    with pytest.raises(worktree.GitOutputDecodeError, match="not valid UTF-8"):
        _capture(repo, lambda root: (root / "a.py").write_bytes(b"x = '\xe9'\n"), cap=_MIB)


# --- review findings (Codex review of the branch) --------------------------------------------


def test_a_dropped_binary_section_does_not_use_up_the_budget(repo):
    """The binary stub's header bytes are never emitted, so they cannot cap the patch."""

    def edit(root):
        (root / ("a" + "n" * 80 + ".bin")).write_bytes(b"\x00\x01\x02")
        (root / "b.py").write_text("b = 1\n")

    full = _capture(repo, edit)
    text_only = full.diff
    assert len(full.omitted_paths) == 1 and "b.py" in text_only
    captured = _capture(repo, edit, cap=len(text_only.encode()) + 20)
    assert captured.diff == text_only and not captured.truncated


def test_a_record_over_the_ceiling_is_withheld_after_the_cap_is_reached(repo):
    long_line = "x" * 70_000

    def edit(root):
        (root / "a.py").write_text("v = 1\n" * 500)
        (root / "z.js").write_text(long_line + "\n")

    captured = _capture(repo, edit, cap=2000)
    assert captured.withheld_paths == ("z.js",)
    assert "z.js" not in captured.diff and "xxxx" not in captured.diff
    assert captured.truncated


def test_a_record_over_the_ceiling_rolls_back_the_retained_prefix_of_its_file(repo):
    def edit(root):
        (root / "a.js").write_text("v = 1\n" * 50 + "x" * 70_000 + "\n")

    captured = _capture(repo, edit, cap=2000)
    assert captured.withheld_paths == ("a.js",)
    assert captured.diff == "" and "v = 1" not in captured.diff
    assert not captured.truncated


def test_a_legitimate_line_ending_like_the_truncation_marker_is_kept(repo):
    ceiling = 4 * _MIB
    n = ceiling - 5 - 21  # the whole record, "+" ... marker text ... "\n", is ceiling - 5 bytes
    line = "x" * n + "…[line truncated]"

    def edit(root):
        (root / "m.txt").write_text(line + "\n")

    captured = _capture(repo, edit)
    assert captured.withheld_paths == () and "…[line truncated]\n" in captured.diff


def _delegate_summary(captured, cap):
    meta = Meta()
    out = fz.delegate_result(
        ExecResult(answer="done"),
        meta,
        captured=captured,
        aliases=(),
        max_diff_bytes=cap,
        baseline=_BASELINE,
    )
    return out


def test_a_text_change_withheld_for_a_long_line_is_not_called_binary_or_over_budget(repo):
    def edit(root):
        (root / "wide.js").write_text("x" * 80_000 + "\n")

    captured = _capture(repo, edit, cap=70_000)
    out = _delegate_summary(captured, 70_000)
    assert out["summary"].startswith("The backend changed files, but none is in the diff")
    assert "binary" not in out["summary"]
    assert out["meta"]["truncated"] is True
    hint = out["meta"]["truncation_hint"]
    assert "AMICUS_MAX_DELEGATE_DIFF_BYTES" not in hint and "exceeded" not in hint
    assert "withheld whole" in hint


def test_a_text_change_cut_to_nothing_by_the_budget_is_not_called_binary(repo):
    captured = _capture(repo, lambda root: (root / "a.py").write_text("x = 2\n"), cap=10)
    out = _delegate_summary(captured, 10)
    assert "binary" not in out["summary"]
    assert "10 bytes" in out["meta"]["truncation_hint"]


def test_a_binary_only_change_still_says_so(repo):
    captured = _capture(repo, lambda root: (root / "z.bin").write_bytes(b"\x00\x01"), cap=_MIB)
    out = _delegate_summary(captured, _MIB)
    assert out["summary"].startswith("The backend changed only binary files")


def test_a_non_utf8_omitted_path_serializes_on_both_paths():
    captured = worktree.Capture(
        diff="",
        omitted_paths=("caf\udce9.bin",),
        stat=fz.ContextSummary(files_changed=1, lines_added=0, lines_removed=0),
    )
    out = _delegate_summary(captured, _MIB)
    assert out["meta"]["omitted_paths"] == ["caf\\xe9.bin"]
    stopped = fz.with_partial_work(
        error_envelope("timeout", "stopped", Meta()), captured, _MIB, baseline=_BASELINE
    )
    assert stopped["meta"]["omitted_paths"] == ["caf\\xe9.bin"]


def test_many_small_files_do_not_grow_capture_memory_with_their_number(repo):
    count = 8000
    with isolation.WorktreeSite(str(repo), git_timeout=120, max_diff_bytes=_MIB) as site:
        # Written before the peak is read: pathlib interns every file name, and the
        # process-wide intern table is reallocated whole when it fills, a multi-MB block
        # whose timing depends on what ran earlier in the process (#771).
        root = Path(site.cwd) / "d"
        root.mkdir()
        for i in range(count):
            (root / f"file-with-a-longish-name-{i:05d}.bin").write_bytes(b"\x00" + b"%d" % i)
        captured, peak = _peak_of(site.capture_diff)
    print(f"tracemalloc peak: {peak}")
    assert captured.stat is not None and captured.stat.files_changed == count
    assert len(captured.omitted_paths) <= 100 and captured.omitted_count == count
    assert peak < _MIB


def test_a_budget_that_fits_the_redacted_record_but_not_the_raw_one_keeps_the_placeholder(repo):
    secret = "sk-" + "e" * 40
    body = f'TOKEN = "{secret}"\n'

    def edit(root):
        (root / "conf.txt").write_text(body)

    full = _capture(repo, edit)
    assert secret not in full.diff and "[redacted" in full.diff
    raw_patch = full.diff.replace(full.diff.split('TOKEN = "')[1].split('"')[0], secret)
    cap = len(full.diff.encode())
    assert len(raw_patch.encode()) > cap  # the raw record could not have fit
    captured = _capture(repo, edit, cap=cap)
    assert captured.diff == full.diff and not captured.truncated


def test_a_private_key_block_is_sized_after_redaction_at_a_verified_cap(repo):
    key_lines = [
        "-----BEGIN " + "PRIVATE KEY-----",
        "MIIEvQIBADANBgkqhkiG9w0BAQEFAASCBKcwggSjAgEAAoIBAQC7",
        "abcdefghijklmnopqrstuvwxyz0123456789abcdefghijklmnop",
        "-----END " + "PRIVATE KEY-----",
    ]

    def edit(root):
        (root / "k.txt").write_text("\n".join(key_lines) + "\nx = 1\n")

    full = _capture(repo, edit)
    assert "MIIEvQ" not in full.diff and "[redacted" in full.diff
    # Cap at the end of the redacted block's first body line holding the placeholder.
    head, _, rest = full.diff.partition("[redacted")
    cap = len((head + "[redacted" + rest.partition("\n")[0] + "\n").encode())
    raw_through_key = sum(len(f"+{line}\n".encode()) for line in key_lines[:3])
    assert len(head.encode()) + raw_through_key > cap  # the raw block alone would overrun it
    captured = _capture(repo, edit, cap=cap)
    assert "[redacted" in captured.diff and "MIIEvQ" not in captured.diff
    assert "abcdefghijkl" not in captured.diff and len(captured.diff.encode()) <= cap


def _commit(repo, name: str, data: bytes) -> None:
    (repo / name).write_bytes(data)
    run_git(repo, "add", "-A")
    run_git(repo, "commit", "-qm", f"add {name}")


def test_a_regular_file_turned_symlink_is_withheld_as_one_unit(repo):
    """git prints a type change as two sections (delete, add) for one numstat entry; a long
    line in the old file must not leave the add section behind as an unappliable half."""
    _commit(repo, "link.txt", b"x" * 150_000 + b"\n")

    def edit(root):
        (root / "link.txt").unlink()
        (root / "link.txt").symlink_to("target")

    captured = _capture(repo, edit, cap=100_000)
    assert captured.diff == ""
    assert captured.withheld_paths == ("link.txt",) and captured.withheld_count == 1
    meta = Meta()
    fz.present_diff(captured, meta, 100_000)
    assert meta.omitted_paths == ["link.txt"]


def test_an_omitted_unit_that_met_the_cap_frees_it_for_later_sections(repo):
    """A symlink turned binary file: the deletion half meets the cap, then the binary half
    omits the whole unit; the room it held must be free for a later text change (#691)."""
    (repo / "a_link").symlink_to("t" * 800)
    _commit(repo, "z.txt", b"old\n")

    def edit(root):
        (root / "a_link").unlink()
        (root / "a_link").write_bytes(b"\x00" + bytes(range(1, 200)))
        (root / "z.txt").write_bytes(b"new\n")

    captured = _capture(repo, edit, cap=300)
    assert captured.omitted_count == 1
    assert "z.txt" in captured.diff and "+new" in captured.diff
    assert not captured.truncated


def test_a_modified_binary_rename_names_both_endpoints(repo):
    _commit(repo, "old.bin", b"\x00" + bytes(range(1, 200)))

    def edit(root):
        (root / "old.bin").unlink()
        (root / "new.bin").write_bytes(b"\x00" + bytes(range(1, 200)) + b"\x01")

    captured = _capture(repo, edit, cap=_MIB)
    assert captured.omitted_count == 1
    assert captured.omitted_paths == ("old.bin -> new.bin",)


def test_a_literal_backslash_name_is_distinct_from_an_escaped_byte():
    cap = worktree.Capture(
        diff="",
        omitted_paths=("caf\udce9.bin", "caf\\xe9.bin"),
        stat=fz.ContextSummary(files_changed=2, lines_added=0, lines_removed=0),
    )
    out = _delegate_summary(cap, _MIB)
    assert out["meta"]["omitted_paths"] == ["caf\\xe9.bin", "caf\\\\xe9.bin"]


def test_withheld_sections_leave_no_redaction_bookkeeping():
    """A section rolled back before it was sent must not leave its redaction trail behind,
    or a stream of such files grows the accumulator without bound."""
    from amicus.orchestration.patchstream import PatchAccumulator
    from amicus.sdk.core.streamcap import TruncatedRecord

    cut = TruncatedRecord("+" + "z" * 100 + "\u2026[line truncated]\n")

    def run(count: int):
        acc = PatchAccumulator(max_bytes=None, ceiling=200)
        for i in range(count):
            acc.feed(f"diff --git a/s{i}/.env b/s{i}/.env\n")
            acc.feed("--- a/x\n")
            acc.feed("+++ b/x\n")
            acc.feed("@@ -0,0 +1 @@\n")
            acc.feed(cut)
        return acc

    acc = run(500)
    result = acc.finish()
    assert result.withheld_count == 500 and result.diff == ""
    assert result.redacted_paths == ()
    redactor = acc._redactor
    assert not (redactor.redacted or redactor.withheld_paths or redactor.masked_paths)
    _, peak = _peak_of(lambda: run(20_000))
    assert peak < 256 * 1024
