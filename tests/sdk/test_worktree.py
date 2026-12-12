"""Worktree lifecycle: create (seeded from live state), capture diff, remove."""

from __future__ import annotations

import os
import shlex
import subprocess
from pathlib import Path

import pytest
from tests.sdk.conftest import run_git

from amicus.orchestration import gitdiff, gitproc, worktree
from amicus.sdk.core import pathalias


def _git(cwd, *args):
    run_git(cwd, *args)


@pytest.fixture
def repo(tmp_path):
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "t@t.co")
    _git(tmp_path, "config", "user.name", "t")
    (tmp_path / "a.py").write_text("x = 1\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "init")
    return tmp_path


def test_git_ok_redacts_secret_in_error(repo, monkeypatch):
    secret = "sk-" + "b" * 32
    fake = subprocess.CompletedProcess(
        args=[], returncode=1, stdout="", stderr=f"fatal: token={secret}"
    )
    monkeypatch.setattr(worktree, "_git", lambda *a, **k: fake)
    with pytest.raises(worktree.WorktreeError) as ei:
        worktree._git_ok(str(repo), ["status"], 30)
    assert secret not in str(ei.value)
    assert "[redacted: secret value]" in str(ei.value)


def test_git_ok_redacts_secret_straddling_truncation_boundary(repo, monkeypatch):
    # A secret crossing the 200-char cut must still be redacted (redact, then truncate).
    secret = "sk-" + "a" * 40
    fake = subprocess.CompletedProcess(args=[], returncode=1, stdout="", stderr="x" * 190 + secret)
    monkeypatch.setattr(worktree, "_git", lambda *a, **k: fake)
    with pytest.raises(worktree.WorktreeError) as ei:
        worktree._git_ok(str(repo), ["status"], 30)
    assert "sk-aaaaaaa" not in str(ei.value)


# --- _git_ok: optional `aliases` sanitizes argv + stderr together (#420) ------------
#
# `_git_ok`'s message interpolates argv verbatim (`git {' '.join(args)}`), so a worktree
# path can appear there even with empty stderr. Default `aliases=()` is today's behavior
# (argv untouched, only stderr redacted) for non-worktree callers; a caller that knows the
# destination path passes `aliases=path_aliases(wt)` and gets the WHOLE raw message
# (argv + stderr) run through `sanitize_prose` before truncation.


def test_git_ok_without_aliases_leaks_worktree_path_positive_control(repo, monkeypatch):
    """Positive control: proves the assertions in the sibling tests below can actually
    fail. Without `aliases`, a worktree path embedded in argv is NOT sanitized — that is
    today's documented default for non-worktree callers (e.g. the rev-parse in `plan()`)."""
    fake = subprocess.CompletedProcess(args=[], returncode=1, stdout="", stderr="")
    monkeypatch.setattr(worktree, "_git", lambda *a, **k: fake)
    wt_path = "/private/tmp/pontonier-worktree-zzz/tree"
    with pytest.raises(worktree.WorktreeError) as ei:
        worktree._git_ok(str(repo), ["worktree", "add", "--detach", "--quiet", wt_path, "HEAD"], 30)
    assert wt_path in str(ei.value)


def test_git_ok_with_aliases_sanitizes_worktree_path_in_argv(repo, monkeypatch):
    fake = subprocess.CompletedProcess(args=[], returncode=1, stdout="", stderr="")
    monkeypatch.setattr(worktree, "_git", lambda *a, **k: fake)
    wt_path = "/private/tmp/pontonier-worktree-zzz/tree"
    aliases = pathalias.path_aliases(wt_path)
    with pytest.raises(worktree.WorktreeError) as ei:
        worktree._git_ok(
            str(repo),
            ["worktree", "add", "--detach", "--quiet", wt_path, "HEAD"],
            30,
            aliases=aliases,
        )
    msg = str(ei.value)
    assert wt_path not in msg
    assert "pontonier-worktree-" not in msg


def test_git_ok_ordering_attack_b_relativize_first_would_shorten_secret_below_floor(
    repo, monkeypatch, tmp_path
):
    """Attack B: naive relativize-then-redact shortens `api_key=<root>/abcdefgh` to
    `api_key=./abcdefgh`, below the redactor's 16-char floor, so the secret escapes.
    Must still redact."""
    wt_path = str(tmp_path / "pontonier-worktree-b" / "tree")
    aliases = pathalias.path_aliases(wt_path)
    fake = subprocess.CompletedProcess(
        args=[], returncode=1, stdout="", stderr=f"api_key={wt_path}/abcdefgh"
    )
    monkeypatch.setattr(worktree, "_git", lambda *a, **k: fake)
    with pytest.raises(worktree.WorktreeError) as ei:
        worktree._git_ok(str(repo), ["status"], 30, aliases=aliases)
    msg = str(ei.value)
    assert "abcdefgh" not in msg
    assert wt_path not in msg
    assert "[redacted: secret value]" in msg


def test_git_ok_ordering_attack_a_redact_first_would_fragment_the_alias(
    repo, monkeypatch, tmp_path
):
    """Attack A: naive redact-then-relativize lets the redactor consume PART of the
    `file://` alias, leaving an un-relativizable dead-path remainder. Must still
    relativize (or, as here, fully redact the value the alias rides on)."""
    wt_path = str(tmp_path / "pontonier-worktree-a" / "tree")
    aliases = pathalias.path_aliases(wt_path)
    crafted = f"api_key={'A' * 16}=file://{wt_path}/abcdefgh"
    fake = subprocess.CompletedProcess(args=[], returncode=1, stdout="", stderr=crafted)
    monkeypatch.setattr(worktree, "_git", lambda *a, **k: fake)
    with pytest.raises(worktree.WorktreeError) as ei:
        worktree._git_ok(str(repo), ["status"], 30, aliases=aliases)
    msg = str(ei.value)
    assert "abcdefgh" not in msg
    assert wt_path not in msg
    assert "pontonier-worktree-" not in msg


def test_create_sanitizes_worktree_path_in_worktree_add_failure(repo, monkeypatch):
    """Covers the `create()` call site's `aliases=path_aliases(wt)` wiring specifically
    (worktree.py's `_git_ok(repo, ["worktree", "add", …, wt, "HEAD"], timeout, aliases=…)`).
    `wt` is destination argv, not stderr, so even an EMPTY stderr must not leak it. If the
    `aliases` kwarg were dropped from that call site, `_git_ok` would fall back to its
    aliases=() default (argv untouched), and this test would fail."""
    real_run = subprocess.run

    def fake_run(cmd, **kwargs):
        if "worktree" in cmd and "add" in cmd:
            return subprocess.CompletedProcess(cmd, 1, b"", b"")
        return real_run(cmd, **kwargs)

    monkeypatch.setattr(worktree.subprocess, "run", fake_run)
    with pytest.raises(worktree.WorktreeError) as ei:
        worktree.create(str(repo), timeout=30)
    assert worktree.WORKTREE_PREFIX not in str(ei.value)  # the live prefix, never a literal


def test_create_cleans_parent_on_worktree_add_timeout(repo, monkeypatch):
    # A git hang during `worktree add` raises TimeoutExpired (not WorktreeError); the
    # cleanup must still fire so the temp parent dir does not leak.
    real_git_ok = worktree._git_ok

    def fake_git_ok(repo_arg, args, timeout, **kwargs):
        if args[:2] == ["worktree", "add"]:
            raise subprocess.TimeoutExpired(cmd="git worktree add", timeout=timeout)
        return real_git_ok(repo_arg, args, timeout, **kwargs)

    monkeypatch.setattr(worktree, "_git_ok", fake_git_ok)
    seen: list[str] = []
    with pytest.raises(subprocess.TimeoutExpired):
        worktree.create(str(repo), timeout=30, on_parent=seen.append)
    assert seen and not Path(seen[0]).exists()


def test_create_and_remove(repo):
    wt = worktree.create(str(repo), timeout=30)
    assert Path(wt.path).is_dir()
    assert (Path(wt.path) / "a.py").read_text() == "x = 1\n"
    worktree.remove(str(repo), wt, timeout=30)
    assert not Path(wt.path).exists()


def test_create_reports_parent_early(repo):
    # The on_parent hook fires as soon as the temp parent exists, so a caller can
    # record it for cleanup even if the worker is hard-killed mid-create.
    seen: list[str] = []
    wt = worktree.create(str(repo), timeout=30, on_parent=seen.append)
    try:
        assert seen == [wt.parent, wt.capture_dir]
        assert Path(wt.parent).is_dir()
    finally:
        worktree.remove(str(repo), wt, timeout=30)


def test_create_cleans_temp_parent_if_on_parent_raises(repo):
    # If the on_parent hook raises (e.g. disk-full writing the manifest), the temp
    # parent must not leak — that is the very leak this hook exists to prevent.
    seen: list[str] = []

    def boom(parent):
        seen.append(parent)
        raise RuntimeError("disk full")

    with pytest.raises(RuntimeError):
        worktree.create(str(repo), timeout=30, on_parent=boom)
    assert seen and not Path(seen[0]).exists()


def test_seeds_uncommitted_tracked_changes(repo):
    (repo / "a.py").write_text("x = 2\n")  # uncommitted change in live tree
    wt = worktree.create(str(repo), timeout=30)
    try:
        assert (Path(wt.path) / "a.py").read_text() == "x = 2\n"
        assert wt.baseline_warning is None
    finally:
        worktree.remove(str(repo), wt, timeout=30)


def test_capture_diff_isolates_agent_changes(repo):
    (repo / "a.py").write_text("x = 2\n")  # pre-existing uncommitted change
    wt = worktree.create(str(repo), timeout=30)
    try:
        # Simulate the agent editing inside the worktree.
        (Path(wt.path) / "a.py").write_text("x = 2\ny = 9\n")
        (Path(wt.path) / "new.py").write_text("print('new')\n")
        diff = worktree.capture_diff(
            wt.path, timeout=30, baseline=wt.baseline, capture_dir=wt.capture_dir
        )
        # Only the agent's changes (not the pre-existing baseline) are additions.
        assert "+y = 9" in diff
        assert "new.py" in diff
        assert "+x = 2" not in diff  # baseline was committed, not re-reported as added
    finally:
        worktree.remove(str(repo), wt, timeout=30)


def test_capture_diff_excludes_build_artifacts(repo):
    wt = worktree.create(str(repo), timeout=30)
    try:
        (Path(wt.path) / "real.py").write_text("v = 1\n")
        cache = Path(wt.path) / "__pycache__"
        cache.mkdir()
        (cache / "real.cpython-314.pyc").write_bytes(b"\x00\x01junk")
        (Path(wt.path) / "a.pyc").write_bytes(b"\x00")
        diff = worktree.capture_diff(
            wt.path, timeout=30, baseline=wt.baseline, capture_dir=wt.capture_dir
        )
        assert "real.py" in diff
        assert "__pycache__" not in diff
        assert ".pyc" not in diff
    finally:
        worktree.remove(str(repo), wt, timeout=30)


def test_create_records_baseline_tree(repo):
    (repo / "a.py").write_text("x = 2\n")  # seeded into a baseline commit
    wt = worktree.create(str(repo), timeout=30)
    try:
        head = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=wt.path, capture_output=True, text=True, check=True
        ).stdout.strip()
        tree = subprocess.run(
            ["git", "rev-parse", f"{head}^{{tree}}"],
            cwd=wt.path,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        assert wt.baseline == tree
    finally:
        worktree.remove(str(repo), wt, timeout=30)


@pytest.mark.parametrize(
    "move_head",
    [
        pytest.param(["commit", "-qam", "agent"], id="commit"),
        pytest.param(["commit", "-q", "--amend", "-am", "agent"], id="amend"),
        pytest.param(["reset", "-q", "--soft", "HEAD~1"], id="reset-to-parent"),
    ],
)
def test_capture_diff_is_relative_to_recorded_baseline_when_head_moves(repo, move_head):
    """#617: a delegate that commits, amends or resets inside its worktree must not drop
    its work from the diff or shift the base: the diff is against the recorded baseline."""
    (repo / "a.py").write_text("x = 2\n")  # live change -> baseline commit on top of init
    wt = worktree.create(str(repo), timeout=30)
    try:
        (Path(wt.path) / "a.py").write_text("x = 2\ny = 9\n")
        _git(wt.path, "-c", "user.email=a@a.co", "-c", "user.name=a", *move_head)
        diff = worktree.capture_diff(
            wt.path, timeout=30, baseline=wt.baseline, capture_dir=wt.capture_dir
        )
        assert "+y = 9" in diff
        assert "+x = 2" not in diff  # the baseline is not re-reported as the agent's
    finally:
        worktree.remove(str(repo), wt, timeout=30)


def test_capture_diff_ignores_replace_refs_planted_for_the_baseline(repo):
    """An agent that plants refs/replace/<baseline> must not swap the diff's base."""
    wt = worktree.create(str(repo), timeout=30)
    try:
        p = Path(wt.path)
        (p / "a.py").write_text("x = 1\nhidden = 1\n")
        _git(wt.path, "-c", "user.email=a@a.co", "-c", "user.name=a", "commit", "-qam", "fake")
        fake = subprocess.run(
            ["git", "rev-parse", "HEAD^{tree}"],
            cwd=wt.path,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        _git(wt.path, "replace", wt.baseline, fake)
        diff = worktree.capture_diff(
            wt.path, timeout=30, baseline=wt.baseline, capture_dir=wt.capture_dir
        )
        assert "+hidden = 1" in diff
    finally:
        worktree.remove(str(repo), wt, timeout=30)


@pytest.mark.parametrize("target", ["HEAD", "HEAD^{tree}", "HEAD:a.py"])
def test_create_refuses_repo_with_replace_refs(repo, target):
    """A live checkout materialized through a replace ref -- on the commit, its tree or a
    blob -- cannot be mirrored faithfully with replacements off, so create fails closed
    before any worktree exists (Codex review of #617)."""
    (repo / "a.py").write_text("x = 1\nreplaced = 1\n")
    _git(repo, "commit", "-qam", "replacement")
    replacement = subprocess.run(
        ["git", "rev-parse", target], cwd=repo, capture_output=True, text=True, check=True
    ).stdout.strip()
    _git(repo, "reset", "-q", "--hard", "HEAD~1")
    original = subprocess.run(
        ["git", "rev-parse", target], cwd=repo, capture_output=True, text=True, check=True
    ).stdout.strip()
    _git(repo, "replace", original, replacement)
    before = _worktree_count(repo)
    with pytest.raises(worktree.WorktreeError, match="refs/replace"):
        worktree.create(str(repo), timeout=30)
    assert _worktree_count(repo) == before


def _plant_replace_ref(repo):
    (repo / "a.py").write_text("x = 1\nreplaced = 1\n")
    _git(repo, "commit", "-qam", "replacement")
    _git(repo, "replace", "HEAD~1", "HEAD")
    _git(repo, "reset", "-q", "--hard", "HEAD~1")


@pytest.mark.parametrize(
    "guard",
    [
        pytest.param(lambda r: worktree.ensure_repo_with_head(r, timeout=30), id="preflight"),
        pytest.param(lambda r: worktree.plan(r, timeout=30), id="dry-run-plan"),
    ],
)
def test_preflight_and_plan_refuse_repo_with_replace_refs(repo, guard):
    """The async delegate preflight and the dry run must refuse what create() refuses,
    so an unsupported workspace fails before a job starts (Copilot review of #621)."""
    _plant_replace_ref(repo)
    with pytest.raises(worktree.WorktreeError, match="refs/replace"):
        guard(str(repo))


def test_is_git_repo_unaffected_by_replace_refs(repo):
    """is_git_repo only picks a consult strategy; replace refs must not change it."""
    _plant_replace_ref(repo)
    assert worktree.is_git_repo(str(repo), timeout=30)


def test_capture_diff_fails_closed_when_baseline_object_is_gone(repo):
    wt = worktree.create(str(repo), timeout=30)
    try:
        with pytest.raises(worktree.WorktreeError):
            worktree.capture_diff(
                wt.path, timeout=30, baseline="0" * 40, capture_dir=wt.capture_dir
            )
    finally:
        worktree.remove(str(repo), wt, timeout=30)


def test_capture_diff_empty_when_no_changes(repo):
    wt = worktree.create(str(repo), timeout=30)
    try:
        assert (
            worktree.capture_diff(
                wt.path, timeout=30, baseline=wt.baseline, capture_dir=wt.capture_dir
            ).strip()
            == ""
        )
    finally:
        worktree.remove(str(repo), wt, timeout=30)


def test_not_a_git_repo(tmp_path):
    with pytest.raises(worktree.NotAGitRepoError):
        worktree.create(str(tmp_path), timeout=30)


def test_no_commits(tmp_path):
    _git(tmp_path, "init", "-q")
    with pytest.raises(worktree.NoCommitsError):
        worktree.create(str(tmp_path), timeout=30)


# --- plan(): read-only baseline preview, no worktree created ------------------


def test_plan_clean_repo(repo):
    plan = worktree.plan(str(repo), timeout=30)
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True, check=True
    ).stdout.strip()
    assert plan.head_commit == head
    assert plan.head_subject == "init"
    assert plan.tracked_files == 1
    assert plan.tracked_bytes == len(b"x = 1\n")
    assert plan.uncommitted_tracked_files == 0
    assert plan.untracked_files == 0


def test_plan_counts_uncommitted_and_untracked(repo):
    (repo / "a.py").write_text("x = 2\n")  # uncommitted tracked change
    (repo / "new.txt").write_text("hi\n")  # untracked
    plan = worktree.plan(str(repo), timeout=30)
    assert plan.uncommitted_tracked_files == 1
    assert plan.untracked_files == 1
    # tracked_files/bytes reflect the HEAD baseline, not the dirty working tree.
    assert plan.tracked_files == 1
    assert plan.tracked_bytes == len(b"x = 1\n")


def test_plan_counts_staged_changes_as_uncommitted(repo):
    (repo / "a.py").write_text("x = 99\n")
    _git(repo, "add", "-A")  # staged but not committed
    plan = worktree.plan(str(repo), timeout=30)
    assert plan.uncommitted_tracked_files == 1


def test_plan_does_not_create_a_worktree(repo, monkeypatch):
    def boom(*a, **k):  # plan must never call create()
        raise AssertionError("plan must not create a worktree")

    monkeypatch.setattr(worktree, "create", boom)
    worktree.plan(str(repo), timeout=30)
    # And no stray worktrees were registered.
    out = subprocess.run(
        ["git", "worktree", "list"], cwd=repo, capture_output=True, text=True, check=True
    ).stdout
    assert out.count("\n") == 1  # only the main worktree


def test_parse_tracked_counts_gitlinks_and_skips_malformed():
    # A submodule gitlink is counted as a file but contributes 0 bytes (size '-');
    # a malformed line (no tab) is ignored entirely. Lines arrive with trailing newlines,
    # as the streaming line reader yields them.
    lines = [
        "100644 blob abc123 5\ta.py\n",
        "160000 commit deadbeef -\tvendor/sub\n",  # submodule: counted, 0 bytes
        "garbage line without tab\n",  # malformed: skipped
    ]
    files, total = worktree._parse_tracked(lines)
    assert files == 2
    assert total == 5


def test_parse_tracked_survives_truncated_pathname():
    # The streaming cap can truncate a pathological pathname (appending a marker), but the
    # counted/summed fields precede the tab, so the entry still parses as one file.
    truncated = "100644 blob abc123 7\tsome/very/long/pa" + "…[line truncated]\n"
    files, total = worktree._parse_tracked([truncated])
    assert files == 1
    assert total == 7


def test_count_uncommitted_fail_soft_returns_zero_on_git_failure(repo, monkeypatch):
    # A non-zero git exit must NOT break the free preview: the count degrades to 0
    # (the pre-#326 _count_nonempty_lines semantic), not an error.
    def boom(*a, **k):
        raise gitproc.GitStreamFailed(1, "boom")

    monkeypatch.setattr(gitproc, "run_lines", boom)
    assert worktree._count_uncommitted(str(repo), 30) == 0


def test_count_uncommitted_maps_timeout_to_worktree_error(repo, monkeypatch):
    # A timeout / missing binary is an infrastructure fault, not a transient hiccup: it
    # surfaces as WorktreeError (never a falsely-authoritative 0).
    def boom(*a, **k):
        raise gitproc.GitStreamTimeout("timed out")

    monkeypatch.setattr(gitproc, "run_lines", boom)
    with pytest.raises(worktree.WorktreeError):
        worktree._count_uncommitted(str(repo), 30)


def test_tracked_files_and_bytes_maps_failure_to_worktree_error(repo, monkeypatch):
    # ls-tree is fail-loud: any git failure surfaces as WorktreeError (unlike the
    # fail-soft uncommitted count).
    def boom(*a, **k):
        raise gitproc.GitStreamFailed(128, "fatal: not a tree object")

    monkeypatch.setattr(gitproc, "run_lines", boom)
    with pytest.raises(worktree.WorktreeError):
        worktree._tracked_files_and_bytes(str(repo), 30)


def test_plan_tracked_and_uncommitted_counts_use_streamed_runner(repo, monkeypatch):
    # plan()'s tracked and uncommitted counts must route through the bounded streaming
    # runner (gitproc.run_lines), so a pathological listing is counted in bounded memory
    # (#326). Proven by spying: a clean plan() calls run_lines for BOTH counts. The untracked
    # count uses gitdiff.count_untracked, which routes both its global-excludes resolution
    # (`git config`, #330) and — since #351 — its own `ls-files -z` listing through the same
    # runner, so a clean plan() makes exactly four run_lines calls.
    (repo / "a.py").write_text("x = 2\n")  # one uncommitted tracked change
    calls = []
    real = gitproc.run_lines

    def spy(cmd, **k):
        calls.append(" ".join(cmd))
        return real(cmd, **k)

    monkeypatch.setattr(gitproc, "run_lines", spy)
    worktree.plan(str(repo), timeout=30)
    # ls-tree (tracked), diff --numstat (uncommitted), the excludes resolver (config), and
    # the untracked ls-files enumeration.
    assert len(calls) == 4
    assert any("ls-tree" in c for c in calls)
    assert any("--numstat" in c for c in calls)
    assert any("config" in c and "core.excludesFile" in c for c in calls)
    assert any("ls-files" in c and "--others" in c for c in calls)


def test_plan_streams_large_tracked_and_uncommitted_listing_exactly(repo):
    # A tracked listing larger than one read chunk must be counted exactly by the bounded
    # streaming reader — never materialized whole (#326). 1500 entries of ~70 bytes each
    # exceed the 64 KiB stdout chunk, exercising multi-chunk streaming end to end.
    n = 1500
    for i in range(n):
        (repo / f"pkg_{i:05d}_module.py").write_text("x = 1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "bulk")
    for i in range(0, n, 2):  # modify half → uncommitted tracked changes
        (repo / f"pkg_{i:05d}_module.py").write_text("x = 2\n")
    plan = worktree.plan(str(repo), timeout=60)
    assert plan.tracked_files == n + 1  # + the original a.py from the fixture
    assert plan.uncommitted_tracked_files == n // 2


def test_plan_not_a_git_repo(tmp_path):
    with pytest.raises(worktree.NotAGitRepoError):
        worktree.plan(str(tmp_path), timeout=30)


@pytest.mark.parametrize("helper", ["_tracked_files_and_bytes", "_count_untracked"])
def test_plan_names_a_repo_that_vanishes_inside_a_translating_helper(tmp_path, monkeypatch, helper):
    """#248 (Copilot on #255): these helpers already turn a failed spawn into WorktreeError,
    which plan() re-raised before its directory check, so a repo deleted mid-plan was a
    worktree_error. The repo is deleted just before the real helper runs."""
    import shutil

    r = tmp_path / "r"
    r.mkdir()
    for args in (
        ("init", "-q"),
        ("config", "user.email", "t@t.co"),
        ("config", "user.name", "t"),
    ):
        _git(r, *args)
    (r / "a.py").write_text("x = 1\n")
    _git(r, "add", "-A")
    _git(r, "commit", "-qm", "init")
    real = getattr(worktree, helper)

    def vanish_then_run(repo, timeout):
        shutil.rmtree(repo)
        return real(repo, timeout)

    monkeypatch.setattr(worktree, helper, vanish_then_run)
    with pytest.raises(gitdiff.WorkspaceMissingError):
        worktree.plan(str(r), timeout=30)


def test_plan_raises_workspace_missing_when_the_repo_directory_is_gone(tmp_path):
    """#248: the cwd itself vanishing raises the same FileNotFoundError a missing git
    executable does; plan() tells the two apart by checking the directory, exactly like
    gitdiff._spawn_failure. Control: a real non-repo directory (test_plan_not_a_git_repo,
    above) still raises NotAGitRepoError, not WorkspaceMissingError."""
    gone = tmp_path / "gone"
    with pytest.raises(gitdiff.WorkspaceMissingError):
        worktree.plan(str(gone), timeout=30)


def test_plan_no_commits(tmp_path):
    _git(tmp_path, "init", "-q")
    with pytest.raises(worktree.NoCommitsError):
        worktree.plan(str(tmp_path), timeout=30)


def test_plan_maps_git_infra_failure_to_worktree_error(repo, monkeypatch):
    # A missing git binary / subprocess timeout must surface as WorktreeError (a
    # structured error the dry-run tool maps to worktree_error), not escape raw.
    def boom(*a, **k):
        raise FileNotFoundError("git not found")

    monkeypatch.setattr(worktree, "_git", boom)
    with pytest.raises(worktree.WorktreeError):
        worktree.plan(str(repo), timeout=30)


def test_plan_untracked_count_uses_shared_inventory(repo, monkeypatch):
    # plan() must delegate its untracked count to the shared gitdiff.count_untracked
    # primitive (NUL-safe, memory-bounded, fsmonitor-hardened) so the two dry-run tools
    # share ONE inventory implementation and cannot drift (#323). Proven by making that
    # primitive the only thing that can fail the count: were plan() still running its own
    # `ls-files` line-count, this monkeypatch would be inert and no error would surface.
    def boom(*a, **k):
        raise RuntimeError("ls-files exploded")

    monkeypatch.setattr(gitdiff, "count_untracked", boom)
    with pytest.raises(worktree.WorktreeError):
        worktree.plan(str(repo), timeout=30)


def test_plan_counts_newline_named_untracked_file_once(repo):
    # Characterization, NOT a red-green regression test: git C-quotes control characters
    # (newline included) by default, so the pre-#323 line-count already reported this
    # correctly. It pins that the shared-inventory swap keeps a pathological filename
    # counting as exactly ONE untracked file. (count_untracked's own -z NUL path has its
    # true red-green guard in test_gitdiff.py::test_count_untracked_newline_in_filename_counts_once
    # — that path emits raw newlines and genuinely needs NUL-counting; this one does not.)
    (repo / "we\nird.txt").write_bytes(b"w = 1\n")
    plan = worktree.plan(str(repo), timeout=30)
    assert plan.untracked_files == 1


def test_plan_untracked_count_respects_global_core_excludesfile(
    repo, tmp_path_factory, monkeypatch
):
    # plan()'s untracked count flows through gitdiff.count_untracked, so it inherits the
    # global-excludes fix (#330): a globally-ignored file must not inflate the delegate
    # dry-run's baseline untracked count. RED before the fix. The global config lives
    # OUTSIDE the repo (which aliases tmp_path) so it is not itself an untracked entry.
    outside = tmp_path_factory.mktemp("global-git-cfg")
    ignore = outside / "global_ignore"
    ignore.write_text("secret.txt\n")
    config = outside / "globalconfig"
    config.write_text(f"[core]\n\texcludesFile = {ignore}\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    (repo / "secret.txt").write_text("shh\n")  # globally ignored -> not counted
    (repo / "keep.txt").write_text("keep\n")  # untracked -> counted (positive control)
    plan = worktree.plan(str(repo), timeout=30)
    assert plan.untracked_files == 1


def test_remove_is_idempotent(repo):
    wt = worktree.create(str(repo), timeout=30)
    worktree.remove(str(repo), wt, timeout=30)
    # Second remove must not raise.
    worktree.remove(str(repo), wt, timeout=30)


def test_remove_survives_unneutralizable_filter_introduced_after_create(repo, tmp_path):
    # remove() promises best-effort teardown that never raises. Its git calls now route
    # through filter enumeration, which fails closed (WorktreeError) on an un-neutralizable
    # driver name. If such config appears AFTER the worktree exists (create() would have
    # failed closed earlier), teardown must still not raise and must delete the temp parent.
    wt = worktree.create(str(repo), timeout=30)
    _git(repo, "config", "filter.ev=il.smudge", "false")
    worktree.remove(str(repo), wt, timeout=30)  # must not raise
    assert not Path(wt.parent).exists()


def test_ensure_repo_with_head_raises_outside_repo(tmp_path):
    import pytest

    from amicus.orchestration import worktree

    with pytest.raises(worktree.NotAGitRepoError):
        worktree.ensure_repo_with_head(str(tmp_path), timeout=10)


# --- baseline seeding must never silently misattribute live changes ----------


def _subcommand(args):
    """``args`` without leading ``-c key=value`` pairs (capture prefixes ``_CAPTURE_FLAGS``)."""
    while args[:1] == ["-c"]:
        args = args[2:]
    while args[:1] == ["--literal-pathspecs"]:
        args = args[1:]
    return args


def _fail_git_on(monkeypatch, predicate, stderr="simulated git failure"):
    """Wrap worktree._git so calls matching predicate(args) fail; others run real."""
    real = worktree._git

    def fake(repo, args, timeout, **kwargs):
        if predicate(_subcommand(args)):
            return subprocess.CompletedProcess(["git", *args], 1, "", stderr)
        return real(repo, args, timeout, **kwargs)

    monkeypatch.setattr(worktree, "_git", fake)


def _fail_git_on_with_path(monkeypatch, predicate):
    """Like `_fail_git_on`, but the injected stderr embeds the exact path git was invoked
    against — `_git`'s `repo` argument IS the worktree path for every call `_seed_uncommitted`
    / `capture_diff` make against `wt`, so this mirrors a real diagnostic naming it."""
    real = worktree._git

    def fake(repo, args, timeout, **kwargs):
        if predicate(_subcommand(args)):
            return subprocess.CompletedProcess(
                ["git", *args], 1, "", f"fatal: could not do it in {repo}"
            )
        return real(repo, args, timeout, **kwargs)

    monkeypatch.setattr(worktree, "_git", fake)


def _worktree_count(repo):
    out = subprocess.run(
        ["git", "worktree", "list"], cwd=repo, capture_output=True, text=True, check=True
    ).stdout
    return len([ln for ln in out.splitlines() if ln.strip()])


def test_seed_commit_failure_raises_and_does_not_leak(repo, monkeypatch):
    # A live uncommitted change exists, the patch applies, but the baseline commit
    # fails. The worktree must NOT be left holding the live change (it would later
    # be misattributed to the agent) — create() raises and cleans up.
    (repo / "a.py").write_text("x = 2\n")
    _fail_git_on(monkeypatch, lambda args: "commit" in args)
    with pytest.raises(worktree.WorktreeError, match="baseline"):
        worktree.create(str(repo), timeout=30)
    assert _worktree_count(repo) == 1  # throwaway worktree was removed


def test_seed_add_failure_raises(repo, monkeypatch):
    (repo / "a.py").write_text("x = 2\n")
    _fail_git_on(monkeypatch, lambda args: args[:2] == ["add", "-A"])
    with pytest.raises(worktree.WorktreeError, match="baseline"):
        worktree.create(str(repo), timeout=30)
    assert _worktree_count(repo) == 1


def test_seed_commit_failure_sanitizes_worktree_path(repo, monkeypatch):
    # #420: the commit-failure message must not leak the worktree's absolute path.
    (repo / "a.py").write_text("x = 2\n")
    _fail_git_on_with_path(monkeypatch, lambda args: "commit" in args)
    with pytest.raises(worktree.WorktreeError, match="baseline") as ei:
        worktree.create(str(repo), timeout=30)
    assert worktree.WORKTREE_PREFIX not in str(ei.value)  # the live prefix, never a literal


def test_seed_add_failure_sanitizes_worktree_path(repo, monkeypatch):
    (repo / "a.py").write_text("x = 2\n")
    _fail_git_on_with_path(monkeypatch, lambda args: args[:2] == ["add", "-A"])
    with pytest.raises(worktree.WorktreeError, match="baseline") as ei:
        worktree.create(str(repo), timeout=30)
    assert worktree.WORKTREE_PREFIX not in str(ei.value)  # the live prefix, never a literal


def test_seed_filter_driver_enumeration_failure_sanitized(repo, monkeypatch):
    # Round-3 review finding: `_hardening_flags(wt)` runs from inside `_seed_uncommitted`
    # (the `git apply` call), so a filter-enumeration failure there can also carry the
    # worktree path — not just the more obvious staging/commit failures above.
    (repo / "a.py").write_text("x = 2\n")  # uncommitted change -> the seeding path is used
    parents: list[str] = []
    real_run = subprocess.run

    def fake_run(cmd, **kwargs):
        wt_guess = str(Path(parents[0]) / "tree") if parents else None
        if "--get-regexp" in cmd and kwargs.get("cwd") == wt_guess:
            return subprocess.CompletedProcess(
                cmd, 2, b"", f"fatal: cannot enumerate filters in {kwargs['cwd']}".encode()
            )
        return real_run(cmd, **kwargs)

    monkeypatch.setattr(worktree.subprocess, "run", fake_run)
    with pytest.raises(worktree.WorktreeError, match="filter drivers") as ei:
        worktree.create(str(repo), timeout=30, on_parent=parents.append)
    assert worktree.WORKTREE_PREFIX not in str(ei.value)  # the live prefix, never a literal


def test_seed_dirty_after_commit_raises(repo, monkeypatch):
    # commit reports success but is a no-op, leaving staged changes behind. The
    # porcelain-status guard must catch the partial seed rather than let the agent
    # run on top of un-baselined live changes.
    (repo / "a.py").write_text("x = 2\n")
    real = worktree._git

    def fake(r, args, timeout, **kwargs):
        if "commit" in args:
            return subprocess.CompletedProcess(["git", *args], 0, "", "")
        return real(r, args, timeout, **kwargs)

    monkeypatch.setattr(worktree, "_git", fake)
    with pytest.raises(worktree.WorktreeError, match="dirty"):
        worktree.create(str(repo), timeout=30)
    assert _worktree_count(repo) == 1


def test_seed_unexpected_exception_cleans_up(repo, monkeypatch):
    # A non-WorktreeError during seeding (e.g. a git subprocess timeout) must still
    # tear down the throwaway worktree rather than leak it.
    def boom(*a, **k):
        raise subprocess.TimeoutExpired(cmd="git", timeout=1)

    monkeypatch.setattr(worktree, "_seed_uncommitted", boom)
    with pytest.raises(subprocess.TimeoutExpired):
        worktree.create(str(repo), timeout=30)
    assert _worktree_count(repo) == 1


def test_capture_diff_add_failure_raises(repo, monkeypatch):
    wt = worktree.create(str(repo), timeout=30)
    try:
        _fail_git_on(monkeypatch, lambda args: args[:2] == ["add", "-A"])
        with pytest.raises(worktree.WorktreeError):
            worktree.capture_diff(
                wt.path, timeout=30, baseline=wt.baseline, capture_dir=wt.capture_dir
            )
    finally:
        worktree.remove(str(repo), wt, timeout=30)


def test_capture_diff_add_failure_sanitizes_worktree_path(repo, monkeypatch):
    # #420: the worktree is torn down before this text reaches the caller — it must not
    # carry the (already-dead) absolute path.
    wt = worktree.create(str(repo), timeout=30)
    try:
        _fail_git_on_with_path(monkeypatch, lambda args: args[:2] == ["add", "-A"])
        with pytest.raises(worktree.WorktreeError) as ei:
            worktree.capture_diff(
                wt.path, timeout=30, baseline=wt.baseline, capture_dir=wt.capture_dir
            )
        assert wt.path not in str(ei.value)
        assert os.path.realpath(wt.path) not in str(ei.value)
    finally:
        worktree.remove(str(repo), wt, timeout=30)


def test_capture_diff_diff_failure_sanitizes_worktree_path(repo, monkeypatch):
    # The diff is streamed rather than run through `_git`, so the failure arrives from the
    # bounded runner with git's stderr, which names the worktree.
    wt = worktree.create(str(repo), timeout=30)
    real = gitproc.run_lines

    def fake(argv, **kwargs):
        if "diff" in argv and "--numstat" not in argv:
            raise gitproc.GitStreamFailed(1, f"fatal: could not do it in {wt.path}")
        return real(argv, **kwargs)

    monkeypatch.setattr(gitproc, "run_lines", fake)
    try:
        with pytest.raises(worktree.WorktreeError) as ei:
            worktree.capture_diff(
                wt.path, timeout=30, baseline=wt.baseline, capture_dir=wt.capture_dir
            )
        assert wt.path not in str(ei.value) and "could not do it" in str(ei.value)
    finally:
        worktree.remove(str(repo), wt, timeout=30)


def test_capture_diff_filter_driver_enumeration_failure_sanitized(repo, monkeypatch):
    # Round-3 review finding: `capture_diff` runs `_git(wt, …)`, so a filter-enumeration
    # failure during its `git add`/`git diff` can also carry the worktree path.
    wt = worktree.create(str(repo), timeout=30)
    try:
        real_run = subprocess.run

        def fake_run(cmd, **kwargs):
            if "--get-regexp" in cmd and kwargs.get("cwd") == wt.path:
                return subprocess.CompletedProcess(
                    cmd, 2, b"", f"fatal: cannot enumerate filters in {kwargs['cwd']}".encode()
                )
            return real_run(cmd, **kwargs)

        monkeypatch.setattr(worktree.subprocess, "run", fake_run)
        with pytest.raises(worktree.WorktreeError, match="filter drivers") as ei:
            worktree.capture_diff(
                wt.path, timeout=30, baseline=wt.baseline, capture_dir=wt.capture_dir
            )
        assert wt.path not in str(ei.value)
    finally:
        worktree.remove(str(repo), wt, timeout=30)


# --- Repo-config hardening (#156): worktree git ops must not run repo-configured code.


def _sentinel_script(path, sentinel, *, exit_code=0):
    # shlex.quote so a tmp path with shell metacharacters can't make `touch` silently
    # no-op and turn a genuine execution into a false-negative (absent sentinel).
    path.write_text(f"#!/bin/sh\ntouch {shlex.quote(str(sentinel))}\nexit {exit_code}\n")
    path.chmod(0o755)


def _install_hook(repo, name, sentinel):
    _sentinel_script(repo / ".git" / "hooks" / name, sentinel)


def test_sentinel_hook_fires_under_plain_git(repo, tmp_path):
    # Positive control: the sentinel mechanism really detects hook execution, so the
    # "not sentinel.exists()" assertions below are meaningful and not false negatives.
    sentinel = tmp_path / "control_ran"
    _install_hook(repo, "post-commit", sentinel)
    (repo / "a.py").write_text("x = 5\n")
    _git(repo, "commit", "-aqm", "change")  # plain (unhardened) git -> hook fires
    assert sentinel.exists()


def test_create_does_not_run_post_checkout_hook(repo, tmp_path):
    # `git worktree add` checks out HEAD and would fire a repo-configured post-checkout
    # hook; the hardened hooksPath override must suppress it.
    sentinel = tmp_path / "post_checkout_ran"
    _install_hook(repo, "post-checkout", sentinel)
    wt = worktree.create(str(repo), timeout=30)
    try:
        assert not sentinel.exists()
    finally:
        worktree.remove(str(repo), wt, timeout=30)


def test_seed_does_not_run_post_commit_hook(repo, tmp_path):
    # --no-verify does NOT suppress post-commit; the hooksPath override must.
    sentinel = tmp_path / "post_commit_ran"
    _install_hook(repo, "post-commit", sentinel)
    (repo / "a.py").write_text("x = 7\n")  # uncommitted -> a baseline commit happens
    wt = worktree.create(str(repo), timeout=30)
    try:
        assert wt.baseline_warning is None
        assert not sentinel.exists()
    finally:
        worktree.remove(str(repo), wt, timeout=30)


def test_baseline_commit_does_not_invoke_gpg_signing(repo, tmp_path):
    # commit.gpgsign=true (not suppressed by --no-verify) would run a configured
    # signing program; --no-gpg-sign must keep it from executing.
    sentinel = tmp_path / "gpg_ran"
    script = tmp_path / "fakegpg.sh"
    _sentinel_script(script, sentinel, exit_code=1)  # a real signer that can't sign
    _git(repo, "config", "commit.gpgsign", "true")
    _git(repo, "config", "gpg.program", str(script))
    (repo / "a.py").write_text("x = 9\n")  # uncommitted -> a baseline commit happens
    wt = worktree.create(str(repo), timeout=30)
    try:
        assert wt.baseline_warning is None
        assert not sentinel.exists()
    finally:
        worktree.remove(str(repo), wt, timeout=30)


def test_capture_diff_does_not_run_fsmonitor(repo, tmp_path):
    # A repo-configured core.fsmonitor program runs on index refresh (git add); the
    # hardened core.fsmonitor=false override must suppress it.
    sentinel = tmp_path / "fsmonitor_ran"
    script = tmp_path / "fsm.sh"
    _sentinel_script(script, sentinel)
    _git(repo, "config", "core.fsmonitor", str(script))
    wt = worktree.create(str(repo), timeout=30)
    try:
        (Path(wt.path) / "x.py").write_text("v = 1\n")
        worktree.capture_diff(wt.path, timeout=30, baseline=wt.baseline, capture_dir=wt.capture_dir)
        assert not sentinel.exists()
    finally:
        worktree.remove(str(repo), wt, timeout=30)


# --- gitattributes clean/smudge/process filter isolation (#163) --------------------
#
# git runs a repo-configured filter driver as an external command at several points in
# the worktree lifecycle: smudge/process on checkout (`worktree add HEAD`), and
# clean/process on staging + working-tree diffs (`git add`, `git diff HEAD`). Because
# these ops run in the *server* process (not Kimi's sandbox), that is repo-controlled
# code execution. The hardening neutralizes every configured `filter.<driver>` via
# highest-precedence `-c` overrides, so no filter command ever executes.


def _filter_script(path, sentinel):
    # A gitattributes filter that proves execution (touches the sentinel) while passing
    # content through unchanged (`exec cat`), so it works both as a positive control and
    # as a realistic clean/smudge filter that would not corrupt content when it does run.
    path.write_text(f"#!/bin/sh\ntouch {shlex.quote(str(sentinel))}\nexec cat\n")
    path.chmod(0o755)


def _install_filter(repo, script, *, process=False, required=False):
    # Commit an in-tree `.gitattributes` binding every path to the `evil` driver, then
    # activate the driver's config ONLY afterward so the setup commit itself never fires
    # it (a false positive). `evil` selects clean+smudge unconditionally; process/required
    # are opt-in for the harder cases.
    (repo / ".gitattributes").write_text("* filter=evil\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "add gitattributes")
    _git(repo, "config", "filter.evil.smudge", str(script))
    _git(repo, "config", "filter.evil.clean", str(script))
    if process:
        _git(repo, "config", "filter.evil.process", str(script))
    if required:
        _git(repo, "config", "filter.evil.required", "true")


def test_smudge_filter_fires_under_plain_git(repo, tmp_path):
    # Positive control: the sentinel filter really executes under unhardened git, so the
    # "not sentinel.exists()" assertions below are meaningful and not false negatives.
    sentinel = tmp_path / "control_ran"
    script = tmp_path / "flt.sh"
    _filter_script(script, sentinel)
    _install_filter(repo, script)
    wt = tmp_path / "plain_wt"
    _git(repo, "worktree", "add", "--detach", str(wt), "HEAD")  # plain git -> smudge fires
    try:
        assert sentinel.exists()
    finally:
        _git(repo, "worktree", "remove", "--force", str(wt))


def test_create_does_not_run_smudge_filter(repo, tmp_path):
    # `git worktree add HEAD` checks out HEAD and would run the smudge filter; the
    # neutralization must suppress it and leave the raw committed bytes in the worktree.
    sentinel = tmp_path / "smudge_ran"
    script = tmp_path / "flt.sh"
    _filter_script(script, sentinel)
    _install_filter(repo, script)
    wt = worktree.create(str(repo), timeout=30)
    try:
        assert not sentinel.exists()
        assert (Path(wt.path) / "a.py").read_text() == "x = 1\n"
    finally:
        worktree.remove(str(repo), wt, timeout=30)


def test_seed_does_not_run_clean_filter(repo, tmp_path):
    # Seeding uncommitted tracked changes reads `git diff HEAD` (clean filter on the
    # working-tree->index conversion) and stages with `git add -A`; neither may execute
    # the filter, and the baseline must still capture the raw dirty content.
    sentinel = tmp_path / "clean_ran"
    script = tmp_path / "flt.sh"
    _filter_script(script, sentinel)
    _install_filter(repo, script)
    (repo / "a.py").write_text("x = 2\n")  # dirty tracked -> exercises _seed_uncommitted
    wt = worktree.create(str(repo), timeout=30)
    try:
        assert wt.baseline_warning is None
        assert not sentinel.exists()
        assert (Path(wt.path) / "a.py").read_text() == "x = 2\n"
    finally:
        worktree.remove(str(repo), wt, timeout=30)


def test_capture_diff_does_not_run_clean_filter(repo, tmp_path):
    # `git add -A` in capture_diff would run the clean filter on the agent's edits; the
    # neutralization must suppress it while the edit still appears in the diff.
    sentinel = tmp_path / "clean_ran"
    script = tmp_path / "flt.sh"
    _filter_script(script, sentinel)
    _install_filter(repo, script)
    wt = worktree.create(str(repo), timeout=30)
    try:
        (Path(wt.path) / "a.py").write_text("x = 99\n")  # agent edit
        diff = worktree.capture_diff(
            wt.path, timeout=30, baseline=wt.baseline, capture_dir=wt.capture_dir
        )
        assert not sentinel.exists()
        assert "x = 99" in diff
    finally:
        worktree.remove(str(repo), wt, timeout=30)


def test_plan_does_not_run_clean_filter(repo, tmp_path):
    # plan()'s `git diff --numstat HEAD` counts dirty tracked files and would run the
    # clean filter during a free, no-spend preview; it must not.
    sentinel = tmp_path / "clean_ran"
    script = tmp_path / "flt.sh"
    _filter_script(script, sentinel)
    _install_filter(repo, script)
    (repo / "a.py").write_text("x = 3\n")  # dirty tracked
    data = worktree.plan(str(repo), timeout=30)
    assert not sentinel.exists()
    assert data.uncommitted_tracked_files == 1


def test_create_does_not_run_required_process_filter(repo, tmp_path):
    # A `filter.<d>.process` driver takes precedence over smudge/clean and, when
    # `required`, aborts checkout if it does not run; the neutralization must disable the
    # process filter AND keep checkout succeeding (required=false) without executing it.
    sentinel = tmp_path / "process_ran"
    script = tmp_path / "flt.sh"
    _filter_script(script, sentinel)
    _install_filter(repo, script, process=True, required=True)
    wt = worktree.create(str(repo), timeout=30)
    try:
        assert not sentinel.exists()
        assert (Path(wt.path) / "a.py").read_text() == "x = 1\n"
    finally:
        worktree.remove(str(repo), wt, timeout=30)


def test_create_does_not_run_empty_named_filter(repo, tmp_path):
    # A driver configured as `[filter ""]` enumerates from git as `filter..smudge` (empty
    # subsection, two dots) and is selected by a committed `.gitattributes` entry
    # `path filter=` (empty attribute value). The driver-name regex must still match the
    # empty name so the driver is neutralized rather than silently left active.
    sentinel = tmp_path / "empty_ran"
    script = tmp_path / "flt.sh"
    _filter_script(script, sentinel)
    (repo / ".gitattributes").write_text("* filter=\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "add gitattributes")
    _git(repo, "config", "filter..smudge", str(script))
    _git(repo, "config", "filter..clean", str(script))
    wt = worktree.create(str(repo), timeout=30)
    try:
        assert not sentinel.exists()
        assert (Path(wt.path) / "a.py").read_text() == "x = 1\n"
    finally:
        worktree.remove(str(repo), wt, timeout=30)


def test_unneutralizable_filter_name_fails_closed(repo, tmp_path):
    # A driver name that can't be safely expressed as a `git -c` override (an `=` splits
    # key from value, so the override would silently miss it) must fail closed with a
    # zero-spend WorktreeError rather than run the filter unneutralized.
    (repo / ".gitattributes").write_text("* filter=ev=il\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "attrs")
    _git(repo, "config", "filter.ev=il.smudge", str(tmp_path / "nope.sh"))
    with pytest.raises(worktree.WorktreeError, match="cannot be safely neutralized"):
        worktree.create(str(repo), timeout=30)


def test_unneutralizable_filter_name_sanitizes_embedded_worktree_path(repo, monkeypatch):
    # #420 review finding 2: this raise interpolates the driver NAME raw, and a name is
    # read from repo-controlled gitattributes/config, so a malformed one can itself embed
    # the worktree path. Must sanitize when the enumeration ran against a worktree
    # (aliases threaded), same as the enumeration-failure branch above it.
    #
    # A short, hardcoded path (not `tmp_path`, which nests several directories deep under
    # pytest and can exceed the driver name's own `[:100]` truncation cap unrelated to this
    # fix — that would make the assertion below pass by accident) so the only thing that
    # can hide `wt_path` from the message is the sanitize_prose fix. The injected `=` sits
    # AFTER a `/` (a valid right-delimiter), not immediately after the path — an `=`
    # immediately abutting the path would itself block alias-matching (same "erring toward
    # a missed rewrite" rule `<root>+suffix` relies on), which would falsely pass this test
    # even without the fix.
    wt_path = "/private/tmp/pontonier-worktree-u1/tree"
    aliases = pathalias.path_aliases(wt_path)
    stdout = f"filter.{wt_path}/sub=evil.smudge\n"
    fake = subprocess.CompletedProcess(args=[], returncode=0, stdout=stdout.encode(), stderr=b"")
    monkeypatch.setattr(worktree.subprocess, "run", lambda *a, **k: fake)
    with pytest.raises(worktree.WorktreeError, match="cannot be safely neutralized") as ei:
        worktree._configured_filter_drivers(str(repo), 30, aliases=aliases)
    assert wt_path not in str(ei.value)
    assert "pontonier-worktree-" not in str(ei.value)


def test_unneutralizable_filter_name_without_aliases_leaks_embedded_worktree_path_positive_control(
    repo, monkeypatch
):
    # Positive control: without aliases (the default, matching a source-repo-scoped
    # enumeration), the same crafted name DOES leak — proves the assertions above are not
    # vacuous.
    wt_path = "/private/tmp/pontonier-worktree-v1/tree"
    stdout = f"filter.{wt_path}/sub=evil.smudge\n"
    fake = subprocess.CompletedProcess(args=[], returncode=0, stdout=stdout.encode(), stderr=b"")
    monkeypatch.setattr(worktree.subprocess, "run", lambda *a, **k: fake)
    with pytest.raises(worktree.WorktreeError, match="cannot be safely neutralized") as ei:
        worktree._configured_filter_drivers(str(repo), 30)
    assert wt_path in str(ei.value)


def test_unneutralizable_filter_name_without_aliases_still_redacts_secret_shaped_name(
    repo, monkeypatch
):
    # #420 review finding 3 (round 4): the no-aliases branch previously applied NEITHER
    # redact_text NOR a length cap, unlike its sibling (the enumeration-failure raise just
    # above it in the source). A driver name that happens to be secret-shaped (the `=` that
    # makes it "unneutralizable" is also what a labelled secret pattern keys on) must still
    # be redacted even when this enumeration is source-repo-scoped (no aliases).
    secret = "z" * 40
    name = f"api_key={secret}"
    stdout = f"filter.{name}.smudge\n"
    fake = subprocess.CompletedProcess(args=[], returncode=0, stdout=stdout.encode(), stderr=b"")
    monkeypatch.setattr(worktree.subprocess, "run", lambda *a, **k: fake)
    with pytest.raises(worktree.WorktreeError, match="cannot be safely neutralized") as ei:
        worktree._configured_filter_drivers(str(repo), 30)
    assert secret not in str(ei.value)
    assert "[redacted: secret value]" in str(ei.value)


def test_capture_diff_unneutralizable_filter_name_sanitized_end_to_end(repo, monkeypatch):
    # Same finding, exercised through the real create() -> capture_diff() wiring rather
    # than calling _configured_filter_drivers directly.
    wt = worktree.create(str(repo), timeout=30)
    try:
        real_run = subprocess.run

        def fake_run(cmd, **kwargs):
            if "--get-regexp" in cmd and kwargs.get("cwd") == wt.path:
                stdout = f"filter.{wt.path}/sub=evil.smudge\n"
                return subprocess.CompletedProcess(cmd, 0, stdout.encode(), b"")
            return real_run(cmd, **kwargs)

        monkeypatch.setattr(worktree.subprocess, "run", fake_run)
        with pytest.raises(worktree.WorktreeError, match="cannot be safely neutralized") as ei:
            worktree.capture_diff(
                wt.path, timeout=30, baseline=wt.baseline, capture_dir=wt.capture_dir
            )
        assert wt.path not in str(ei.value)
        assert "pontonier-worktree-" not in str(ei.value)
    finally:
        worktree.remove(str(repo), wt, timeout=30)


# --- capture_diff: delegate-controlled index/sparse/ignore state cannot hide work (#622) ---


def _wt_git(wt, *args):
    _git(Path(wt.path), *args)


def test_capture_diff_sees_assume_unchanged_and_skip_worktree_edits(repo):
    (repo / "b.py").write_text("b = 1\n")
    _git(repo, "add", "b.py")
    _git(repo, "commit", "-qm", "b")
    wt = worktree.create(str(repo), timeout=30)
    try:
        _wt_git(wt, "update-index", "--assume-unchanged", "a.py")
        _wt_git(wt, "update-index", "--skip-worktree", "b.py")
        (Path(wt.path) / "a.py").write_text("x = 'hidden-a'\n")
        (Path(wt.path) / "b.py").write_text("b = 'hidden-b'\n")
        diff = worktree.capture_diff(
            wt.path, timeout=30, baseline=wt.baseline, capture_dir=wt.capture_dir
        )
        assert "hidden-a" in diff
        assert "hidden-b" in diff
    finally:
        worktree.remove(str(repo), wt, timeout=30)


def test_capture_diff_ignores_sparse_checkout_config(repo):
    (repo / "keep").mkdir()
    (repo / "keep" / "k.py").write_text("k = 1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "keep")
    wt = worktree.create(str(repo), timeout=30)
    try:
        _wt_git(wt, "config", "core.sparseCheckout", "true")
        info = Path(
            subprocess.run(
                ["git", "rev-parse", "--git-path", "info"],
                cwd=wt.path,
                capture_output=True,
                text=True,
                check=True,
            ).stdout.strip()
        )
        if not info.is_absolute():
            info = Path(wt.path) / info
        info.mkdir(parents=True, exist_ok=True)
        (info / "sparse-checkout").write_text("/keep/\n")
        (Path(wt.path) / "a.py").write_text("x = 'sparse-hidden'\n")
        (Path(wt.path) / "new_top.py").write_text("n = 'sparse-new'\n")
        diff = worktree.capture_diff(
            wt.path, timeout=30, baseline=wt.baseline, capture_dir=wt.capture_dir
        )
        assert "sparse-hidden" in diff
        assert "sparse-new" in diff
    finally:
        worktree.remove(str(repo), wt, timeout=30)


def test_capture_diff_leaves_worktree_index_flags_untouched_and_ignores_excludesfile(
    repo, tmp_path
):
    wt = worktree.create(str(repo), timeout=30)
    try:
        excl = tmp_path / "excl"
        excl.write_text("secret_new.py\n")
        _wt_git(wt, "config", "core.excludesFile", str(excl))
        (Path(wt.path) / "secret_new.py").write_text("s = 1\n")
        diff = worktree.capture_diff(
            wt.path, timeout=30, baseline=wt.baseline, capture_dir=wt.capture_dir
        )
        assert "secret_new.py" in diff
    finally:
        worktree.remove(str(repo), wt, timeout=30)


def test_hidden_by_ignore_rules_warns_for_delegate_added_rules(repo):
    (repo / ".gitignore").write_text("build/\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "ignore")
    wt = worktree.create(str(repo), timeout=30)
    try:
        root = Path(wt.path)
        (root / "build").mkdir()
        (root / "build" / "out.txt").write_text("legit ignored\n")
        exclude = Path(
            subprocess.run(
                ["git", "rev-parse", "--git-path", "info/exclude"],
                cwd=wt.path,
                capture_output=True,
                text=True,
                check=True,
            ).stdout.strip()
        )
        if not exclude.is_absolute():
            exclude = root / exclude
        exclude.parent.mkdir(parents=True, exist_ok=True)
        exclude.write_text("via_exclude.py\n")
        (root / "via_exclude.py").write_text("e = 1\n")
        (root / "sub").mkdir()
        (root / "sub" / ".gitignore").write_text("via_gitignore.py\n")
        (root / "sub" / "via_gitignore.py").write_text("g = 1\n")
        captured = worktree.capture(
            wt.path, timeout=30, baseline=wt.baseline, capture_dir=wt.capture_dir
        )
        hidden = captured.hidden
        # Capture never reads the worktree's info/exclude (#623): the file is staged.
        assert "via_exclude.py" not in hidden
        assert "+++ b/via_exclude.py" in captured.diff
        assert "sub/via_gitignore.py" in hidden
        assert not any(p.startswith("build") for p in hidden)
    finally:
        worktree.remove(str(repo), wt, timeout=30)


def test_hidden_by_ignore_rules_empty_when_rules_unchanged(repo):
    (repo / ".gitignore").write_text("build/\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "ignore")
    wt = worktree.create(str(repo), timeout=30)
    try:
        (Path(wt.path) / "build").mkdir()
        (Path(wt.path) / "build" / "out.txt").write_text("x\n")
        assert (
            worktree.capture(
                wt.path, timeout=30, baseline=wt.baseline, capture_dir=wt.capture_dir
            ).hidden
            == ()
        )
    finally:
        worktree.remove(str(repo), wt, timeout=30)


def test_capture_requires_a_baseline(repo):
    wt = worktree.create(str(repo), timeout=30)
    try:
        with pytest.raises(worktree.WorktreeError, match="no baseline"):
            worktree.capture(wt.path, timeout=30, baseline="", capture_dir=wt.capture_dir)
    finally:
        worktree.remove(str(repo), wt, timeout=30)


def _ignored_build_worktree(repo):
    (repo / ".gitignore").write_text("build/\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "ignore")
    wt = worktree.create(str(repo), timeout=30)
    (Path(wt.path) / "build").mkdir()
    (Path(wt.path) / "build" / "out.txt").write_text("x\n")
    return wt


def _git_returning(monkeypatch, sub, returncode):
    real = worktree._git

    def fake(repo, args, timeout, **kwargs):
        if _subcommand(args)[:1] == [sub]:
            return subprocess.CompletedProcess(args, returncode, "", f"fatal: in {repo}")
        return real(repo, args, timeout, **kwargs)

    monkeypatch.setattr(worktree, "_git", fake)


def test_capture_check_ignore_error_raises_sanitized(repo, monkeypatch):
    wt = _ignored_build_worktree(repo)
    try:
        _git_returning(monkeypatch, "check-ignore", 128)
        with pytest.raises(worktree.WorktreeError, match="checking worktree ignore") as ei:
            worktree.capture(wt.path, timeout=30, baseline=wt.baseline, capture_dir=wt.capture_dir)
        assert wt.path not in str(ei.value)
    finally:
        worktree.remove(str(repo), wt, timeout=30)


def test_capture_unexplained_ignored_paths_count_as_hidden(repo, monkeypatch):
    # check-ignore exit 1 ("no match") leaves the paths unexplained: fail closed, report them.
    wt = _ignored_build_worktree(repo)
    try:
        _git_returning(monkeypatch, "check-ignore", 1)
        assert worktree.capture(
            wt.path, timeout=30, baseline=wt.baseline, capture_dir=wt.capture_dir
        ).hidden == ("build/",)
    finally:
        worktree.remove(str(repo), wt, timeout=30)


@pytest.mark.parametrize(("sub", "match"), [("ls-files", "listing ignored")])
def test_capture_ignore_report_failures_raise_sanitized(repo, monkeypatch, sub, match):
    (repo / ".gitignore").write_text("build/\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "ignore")
    wt = worktree.create(str(repo), timeout=30)
    try:
        (Path(wt.path) / "build").mkdir()
        (Path(wt.path) / "build" / "out.txt").write_text("x\n")
        _fail_git_on_with_path(monkeypatch, lambda args: args[:1] == [sub])
        with pytest.raises(worktree.WorktreeError, match=match) as ei:
            worktree.capture(wt.path, timeout=30, baseline=wt.baseline, capture_dir=wt.capture_dir)
        assert wt.path not in str(ei.value)
    finally:
        worktree.remove(str(repo), wt, timeout=30)


def test_capture_trusts_unchanged_baseline_gitignores_in_eol_repo(repo):
    # Kimi review: an untouched .gitignore checked out with CRLF must still match its blob.
    _git(repo, "config", "core.autocrlf", "true")
    (repo / ".gitignore").write_text("build/\ndist/\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "ignore")
    wt = worktree.create(str(repo), timeout=30)
    try:
        for d in ("build", "dist"):
            (Path(wt.path) / d).mkdir()
            (Path(wt.path) / d / "out.txt").write_text("x\n")
        assert (
            worktree.capture(
                wt.path, timeout=30, baseline=wt.baseline, capture_dir=wt.capture_dir
            ).hidden
            == ()
        )
    finally:
        worktree.remove(str(repo), wt, timeout=30)


@pytest.mark.parametrize(
    ("sub", "match"), [("ls-tree", "reading baseline"), ("hash-object", "hashing")]
)
def test_capture_baseline_rule_lookup_failures_raise(repo, monkeypatch, sub, match):
    wt = _ignored_build_worktree(repo)
    try:
        _git_returning(monkeypatch, sub, 128)
        with pytest.raises(worktree.WorktreeError, match=match):
            worktree.capture(wt.path, timeout=30, baseline=wt.baseline, capture_dir=wt.capture_dir)
    finally:
        worktree.remove(str(repo), wt, timeout=30)


def test_capture_warns_when_an_overriding_negation_is_removed(repo):
    # Copilot review on #626: the winning rule is the unchanged root .gitignore, but the
    # delegate deleted the nested negation that used to un-ignore the path.
    (repo / ".gitignore").write_text("*.txt\n")
    (repo / "sub").mkdir()
    (repo / "sub" / ".gitignore").write_text("!new.txt\n")
    (repo / "sub" / "keep.py").write_text("k = 1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "negation")
    wt = worktree.create(str(repo), timeout=30)
    try:
        (Path(wt.path) / "sub" / ".gitignore").unlink()
        (Path(wt.path) / "sub" / "new.txt").write_text("hidden\n")
        captured = worktree.capture(
            wt.path, timeout=30, baseline=wt.baseline, capture_dir=wt.capture_dir
        )
        assert captured.hidden == ("sub/new.txt",)
    finally:
        worktree.remove(str(repo), wt, timeout=30)


@pytest.mark.parametrize("dirname", ["odd\nname", '"quoted', "back\\slash"])
def test_capture_handles_unusual_gitignore_directory_names(repo, dirname):
    # Copilot review on #626: hash-object --stdin-paths reads C-quoted lines.
    (repo / dirname).mkdir()
    (repo / dirname / ".gitignore").write_text("out/\n")
    (repo / dirname / "keep.py").write_text("k = 1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "odd")
    wt = worktree.create(str(repo), timeout=30)
    try:
        (Path(wt.path) / dirname / "out").mkdir()
        (Path(wt.path) / dirname / "out" / "x.txt").write_text("x\n")
        (Path(wt.path) / "real.py").write_text("r = 1\n")
        captured = worktree.capture(
            wt.path, timeout=30, baseline=wt.baseline, capture_dir=wt.capture_dir
        )
        assert "real.py" in captured.diff
        assert captured.hidden == ()
    finally:
        worktree.remove(str(repo), wt, timeout=30)


# --- capture runs against a host-private git dir (#623, #624, #625) -----------------


def _common_dir(wt) -> Path:
    raw = Path(_wt_git_out(wt, "rev-parse", "--git-common-dir").strip())
    return raw if raw.is_absolute() else Path(wt) / raw


def _wt_git_out(wt, *args) -> str:
    return subprocess.run(["git", *args], cwd=wt, capture_output=True, text=True, check=True).stdout


def test_capture_ignores_a_rewritten_worktree_git_pointer(repo, tmp_path):
    # #623: the agent points the worktree's `.git` file at a repository it controls.
    other = tmp_path / "other"
    other.mkdir()
    _git(other, "init", "-q")
    wt = worktree.create(str(repo), timeout=30)
    try:
        (Path(wt.path) / "a.py").write_text("x = 2\n")
        (Path(wt.path) / ".git").write_text(f"gitdir: {other / '.git'}\n")
        diff = worktree.capture_diff(
            wt.path, timeout=30, baseline=wt.baseline, capture_dir=wt.capture_dir
        )
        assert "-x = 1" in diff
        assert "+x = 2" in diff
    finally:
        worktree.remove(str(repo), wt, timeout=30)


def test_capture_ignores_a_rewritten_commondir(repo, tmp_path):
    # #623: the agent rewrites the gitdir's `commondir` file instead.
    other = tmp_path / "other"
    other.mkdir()
    _git(other, "init", "-q")
    wt = worktree.create(str(repo), timeout=30)
    try:
        gitdir = Path(_wt_git_out(wt.path, "rev-parse", "--absolute-git-dir").strip())
        (Path(wt.path) / "a.py").write_text("x = 2\n")
        (gitdir / "commondir").write_text(f"{other / '.git'}\n")
        diff = worktree.capture_diff(
            wt.path, timeout=30, baseline=wt.baseline, capture_dir=wt.capture_dir
        )
        assert "+x = 2" in diff
    finally:
        worktree.remove(str(repo), wt, timeout=30)


@pytest.mark.parametrize("where", ["worktree", "info"])
def test_capture_stages_the_bytes_on_disk_whatever_attributes_the_agent_adds(repo, where):
    # #624: built-in conversions (eol, ident) from agent-written attributes must not
    # change what capture stages.
    wt = worktree.create(str(repo), timeout=30)
    try:
        w = Path(wt.path)
        (w / "b.txt").write_bytes(b"one\r\n$Id: keep $\n")
        rule = "b.txt text eol=lf ident\n"
        if where == "worktree":
            (w / ".gitattributes").write_text(rule)
        else:
            info = _common_dir(wt.path) / "info"
            info.mkdir(exist_ok=True)
            (info / "attributes").write_text(rule)
        diff = worktree.capture_diff(
            wt.path, timeout=30, baseline=wt.baseline, capture_dir=wt.capture_dir
        )
        raw = _wt_git_out(repo, "hash-object", "--no-filters", str(w / "b.txt")).strip()
        assert f"index 0000000..{raw[:7]}" in diff
    finally:
        worktree.remove(str(repo), wt, timeout=30)


def test_capture_ignores_a_tampered_baseline_object(repo):
    # #625: the agent rewrites the shared store's loose object for a baseline blob.
    import zlib

    wt = worktree.create(str(repo), timeout=30)
    try:
        blob = _wt_git_out(wt.path, "rev-parse", "HEAD:a.py").strip()
        loose = _common_dir(wt.path) / "objects" / blob[:2] / blob[2:]
        loose.chmod(0o644)
        loose.write_bytes(zlib.compress(b"blob 6\0x = 2\n"))
        (Path(wt.path) / "a.py").write_text("x = 2\n")
        diff = worktree.capture_diff(
            wt.path, timeout=30, baseline=wt.baseline, capture_dir=wt.capture_dir
        )
        assert "-x = 1" in diff
        assert "+x = 2" in diff
    finally:
        worktree.remove(str(repo), wt, timeout=30)


def test_capture_keeps_the_repositorys_own_info_attributes(repo):
    # #624: the private git dir carries the source's info/attributes, so a file seeded
    # under them (here `ident`, expanded at checkout) is not reported as changed.
    (repo / "a.py").write_text("# $Id$\nx = 1\n")
    _git(repo, "commit", "-qam", "ident")
    (repo / ".git" / "info").mkdir(exist_ok=True)
    (repo / ".git" / "info" / "attributes").write_text("a.py ident\n")
    wt = worktree.create(str(repo), timeout=30)
    try:
        assert "$Id: " in (Path(wt.path) / "a.py").read_text()
        diff = worktree.capture_diff(
            wt.path, timeout=30, baseline=wt.baseline, capture_dir=wt.capture_dir
        )
        assert diff == ""
    finally:
        worktree.remove(str(repo), wt, timeout=30)


def test_capture_keeps_the_repositorys_eol_config(repo):
    # #624: core.autocrlf from the repository's config reaches the private git dir, so
    # files checked out with CRLF are not reported as changed.
    (repo / "t.txt").write_text("one\ntwo\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "txt")
    _git(repo, "config", "core.autocrlf", "true")
    wt = worktree.create(str(repo), timeout=30)
    try:
        assert (Path(wt.path) / "t.txt").read_bytes() == b"one\r\ntwo\r\n"
        diff = worktree.capture_diff(
            wt.path, timeout=30, baseline=wt.baseline, capture_dir=wt.capture_dir
        )
        assert diff == ""
    finally:
        worktree.remove(str(repo), wt, timeout=30)


def test_capture_works_in_a_sha256_repository(tmp_path):
    _git(tmp_path, "init", "-q", "--object-format=sha256")
    _git(tmp_path, "config", "user.email", "t@t.co")
    _git(tmp_path, "config", "user.name", "t")
    (tmp_path / "a.py").write_text("x = 1\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "init")
    wt = worktree.create(str(tmp_path), timeout=30)
    try:
        (Path(wt.path) / "a.py").write_text("x = 2\n")
        diff = worktree.capture_diff(
            wt.path, timeout=30, baseline=wt.baseline, capture_dir=wt.capture_dir
        )
        assert "+x = 2" in diff
    finally:
        worktree.remove(str(tmp_path), wt, timeout=30)


def test_capture_dir_goes_under_private_root_and_is_removed(repo, tmp_path):
    root = tmp_path / "private"
    wt = worktree.create(str(repo), timeout=30, private_root=str(root))
    assert Path(wt.capture_dir).parent == root
    assert Path(wt.capture_dir).name.startswith(worktree.CAPTURE_PREFIX)
    assert root.stat().st_mode & 0o777 == 0o700
    worktree.remove(str(repo), wt, timeout=30)
    assert not Path(wt.capture_dir).exists()


def test_create_without_capture_builds_no_capture_dir(repo):
    seen: list[str] = []
    wt = worktree.create(str(repo), timeout=30, on_parent=seen.append, capture=False)
    try:
        assert wt.capture_dir == ""
        assert seen == [wt.parent]
        with pytest.raises(worktree.WorktreeError, match="no capture repository"):
            worktree.capture(wt.path, timeout=30, baseline=wt.baseline, capture_dir="")
    finally:
        worktree.remove(str(repo), wt, timeout=30)


@pytest.mark.parametrize(
    ("stdout", "returncode"),
    [("git version 2.40.4 (Apple Git-154)\n", 0), ("", 1), ("git version x\n", 0)],
)
def test_create_refuses_git_older_than_2_41(repo, monkeypatch, stdout, returncode):
    real = subprocess.run

    def fake(cmd, *a, **k):
        if list(cmd) == ["git", "--version"]:
            return subprocess.CompletedProcess(cmd, returncode, stdout, "")
        return real(cmd, *a, **k)

    monkeypatch.setattr(worktree.subprocess, "run", fake)
    before = _worktree_count(repo)
    with pytest.raises(worktree.WorktreeError, match=r"needs git 2\.41"):
        worktree.create(str(repo), timeout=30)
    assert _worktree_count(repo) == before


def test_create_cleans_up_when_building_the_capture_dir_fails(repo, tmp_path, monkeypatch):
    def boom(*a, **k):
        raise worktree.WorktreeError("boom")

    monkeypatch.setattr(worktree, "_build_capture_gitdir", boom)
    root = tmp_path / "private"
    seen: list[str] = []
    with pytest.raises(worktree.WorktreeError, match="boom"):
        worktree.create(str(repo), timeout=30, on_parent=seen.append, private_root=str(root))
    assert len(seen) == 2
    assert not any(Path(p).exists() for p in seen)


def test_capture_keeps_a_repository_configured_attributes_file(repo, tmp_path):
    # #624: a repo-local core.attributesFile is snapshotted, so a file seeded under it is
    # not reported as changed, and the agent cannot swap the file capture reads.
    (repo / "a.py").write_text("# $Id$\nx = 1\n")
    _git(repo, "commit", "-qam", "ident")
    external = tmp_path / "attrs"
    external.write_text("a.py ident\n")
    _git(repo, "config", "core.attributesFile", str(external))
    wt = worktree.create(str(repo), timeout=30)
    try:
        assert "$Id: " in (Path(wt.path) / "a.py").read_text()
        external.write_text("")  # what the agent might do; capture uses its snapshot
        diff = worktree.capture_diff(
            wt.path, timeout=30, baseline=wt.baseline, capture_dir=wt.capture_dir
        )
        assert diff == ""
    finally:
        worktree.remove(str(repo), wt, timeout=30)


@pytest.mark.parametrize("entry", ["ensure_repo_with_head", "plan"])
def test_preflight_and_plan_refuse_old_git_like_create(repo, monkeypatch, entry):
    real = subprocess.run

    def fake(cmd, *a, **k):
        if list(cmd) == ["git", "--version"]:
            return subprocess.CompletedProcess(cmd, 0, "git version 2.40.4\n", "")
        return real(cmd, *a, **k)

    monkeypatch.setattr(worktree.subprocess, "run", fake)
    with pytest.raises(worktree.WorktreeError, match=r"needs git 2\.41"):
        getattr(worktree, entry)(str(repo), timeout=30)


def test_capture_handles_a_baseline_with_a_gitlink_and_a_symlink(repo):
    commit = _wt_git_out(repo, "rev-parse", "HEAD").strip()
    _git(repo, "update-index", "--add", "--cacheinfo", f"160000,{commit},sub")
    (repo / "link").symlink_to("a.py")
    _git(repo, "add", "link")
    _git(repo, "commit", "-qm", "gitlink and symlink")
    wt = worktree.create(str(repo), timeout=30)
    try:
        assert (
            worktree.capture_diff(
                wt.path, timeout=30, baseline=wt.baseline, capture_dir=wt.capture_dir
            )
            == ""
        )
        (Path(wt.path) / "a.py").write_text("x = 2\n")
        diff = worktree.capture_diff(
            wt.path, timeout=30, baseline=wt.baseline, capture_dir=wt.capture_dir
        )
        assert "+x = 2" in diff
        assert "sub" not in diff and "link" not in diff
    finally:
        worktree.remove(str(repo), wt, timeout=30)


def _capture_config(wt, key):
    gitdir = Path(wt.capture_dir) / "git"
    return _wt_git_out(gitdir, "config", "--file", str(gitdir / "config"), "--get", key).strip()


def test_capture_attributes_file_is_the_null_device_unless_one_is_snapshotted(repo):
    # An emptied or absent core.attributesFile must not let a system-level file back in.
    _git(repo, "config", "core.attributesFile", "")
    wt = worktree.create(str(repo), timeout=30)
    try:
        assert _capture_config(wt, "core.attributesFile") == os.devnull
    finally:
        worktree.remove(str(repo), wt, timeout=30)


def test_capture_attributes_file_keeps_trailing_whitespace_in_its_path(repo, tmp_path):
    (repo / "a.py").write_text("# $Id$\nx = 1\n")
    _git(repo, "commit", "-qam", "ident")
    external = tmp_path / "attrs "
    external.write_text("a.py ident\n")
    _git(repo, "config", "core.attributesFile", str(external))
    wt = worktree.create(str(repo), timeout=30)
    try:
        assert _capture_config(wt, "core.attributesFile") == str(
            Path(wt.capture_dir) / "attributes"
        )
        diff = worktree.capture_diff(
            wt.path, timeout=30, baseline=wt.baseline, capture_dir=wt.capture_dir
        )
        assert diff == ""
    finally:
        worktree.remove(str(repo), wt, timeout=30)


# --- carriage returns survive capture and seeding (#629) ----------------------------


def _crlf_repo(repo):
    (repo / "c.txt").write_bytes(b"x\r\nz\r\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "crlf")


def test_capture_keeps_carriage_returns_so_the_patch_applies(repo, tmp_path):
    _crlf_repo(repo)
    wt = worktree.create(str(repo), timeout=30)
    try:
        (Path(wt.path) / "c.txt").write_bytes(b"y\r\nz\r\n")
        diff = worktree.capture_diff(
            wt.path, timeout=30, baseline=wt.baseline, capture_dir=wt.capture_dir
        )
    finally:
        worktree.remove(str(repo), wt, timeout=30)
    assert "-x\r\n+y\r\n" in diff
    patch = tmp_path / "p.diff"
    patch.write_bytes(diff.encode())
    _git(repo, "apply", str(patch))
    assert (repo / "c.txt").read_bytes() == b"y\r\nz\r\n"


def test_seed_replays_uncommitted_crlf_edits(repo):
    _crlf_repo(repo)
    (repo / "c.txt").write_bytes(b"y\r\nz\r\n")
    wt = worktree.create(str(repo), timeout=30)
    try:
        assert wt.baseline_warning is None
        assert (Path(wt.path) / "c.txt").read_bytes() == b"y\r\nz\r\n"
    finally:
        worktree.remove(str(repo), wt, timeout=30)


def test_executable_baseline_gitignore_counts_as_unchanged(repo):
    # #630: a 100755 .gitignore is a regular ignore file; untouched, what it ignores is not
    # reported as hidden.
    (repo / ".gitignore").write_text("build/\n")
    (repo / ".gitignore").chmod(0o755)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "exec ignore")
    assert _wt_git_out(repo, "ls-files", "-s", ".gitignore").startswith("100755")
    wt = worktree.create(str(repo), timeout=30)
    try:
        (Path(wt.path) / "build").mkdir()
        (Path(wt.path) / "build" / "out.txt").write_text("ignored\n")
        captured = worktree.capture(
            wt.path, timeout=30, baseline=wt.baseline, capture_dir=wt.capture_dir
        )
        assert captured.hidden == ()
    finally:
        worktree.remove(str(repo), wt, timeout=30)


def test_a_crlf_delegate_diff_survives_presentation_and_export(repo, tmp_path):
    # #629 end to end: capture -> finalize.present_diff (redaction, bounding) -> the export
    # writer, then `git apply` against the original repository.
    import json

    from amicus.jobs import export
    from amicus.orchestration import finalize
    from amicus.schemas.envelope import Meta

    _crlf_repo(repo)
    wt = worktree.create(str(repo), timeout=30)
    try:
        (Path(wt.path) / "c.txt").write_bytes(b"y\r\nz\r\n")
        captured = worktree.capture_diff(
            wt.path, timeout=30, baseline=wt.baseline, capture_dir=wt.capture_dir
        )
    finally:
        worktree.remove(str(repo), wt, timeout=30)
    shown, _ = finalize.present_diff(worktree.Capture(diff=captured), Meta(), 1_000_000)
    stored = json.loads(json.dumps({"diff": shown}))["diff"]
    out = tmp_path / "out" / "p.diff"
    out.parent.mkdir()
    export.write_diff_file(str(out), stored, job_store_root=str(tmp_path / "store"))
    _git(repo, "apply", str(out))
    assert (repo / "c.txt").read_bytes() == b"y\r\nz\r\n"


@pytest.mark.parametrize("inner", ["\x0c", "\r", "\u2028"])
def test_a_line_separator_inside_a_diff_line_is_counted_once(inner):
    from amicus.orchestration import finalize
    from amicus.schemas.envelope import Meta

    diff = f"diff --git a/x b/x\n--- a/x\n+++ b/x\n@@ -0,0 +1 @@\n+a{inner}+b\n"
    shown, stat = finalize.present_diff(worktree.Capture(diff=diff), Meta(), 1_000_000)
    assert shown == diff
    assert finalize._diffstat(diff).lines_added == 1
    assert stat is not None


# --- non-UTF-8 git output is a WorktreeError, never a crash (#632) -------------------


def test_capture_of_a_non_utf8_change_is_a_worktree_error(repo):
    wt = worktree.create(str(repo), timeout=30)
    try:
        (Path(wt.path) / "a.py").write_bytes(b"x = '\xe9'\n")
        with pytest.raises(worktree.WorktreeError, match="not valid UTF-8") as ei:
            worktree.capture(wt.path, timeout=30, baseline=wt.baseline, capture_dir=wt.capture_dir)
        assert worktree.WORKTREE_PREFIX not in str(ei.value)
    finally:
        worktree.remove(str(repo), wt, timeout=30)


def test_seeding_a_non_utf8_uncommitted_change_falls_back_to_head(repo):
    (repo / "a.py").write_bytes(b"x = '\xe9'\n")
    wt = worktree.create(str(repo), timeout=30)
    try:
        assert wt.baseline_warning is not None
        assert (Path(wt.path) / "a.py").read_text() == "x = 1\n"
    finally:
        worktree.remove(str(repo), wt, timeout=30)


def test_a_non_utf8_filter_driver_listing_is_a_worktree_error(repo, monkeypatch):
    fake = subprocess.CompletedProcess(
        args=[], returncode=0, stdout=b"filter.\xe9.clean\n", stderr=b""
    )
    monkeypatch.setattr(worktree.subprocess, "run", lambda *a, **k: fake)
    with pytest.raises(worktree.WorktreeError, match="not valid UTF-8") as ei:
        worktree._configured_filter_drivers(str(repo), 30)
    # Not the decode subclass: seeding must not mistake this for a non-UTF-8 live diff.
    assert not isinstance(ei.value, worktree.GitOutputDecodeError)


def test_git_ok_sanitizes_a_decode_failure_with_its_aliases(repo, monkeypatch):
    wt_path = str(repo / "tree")
    raw = f"oops {wt_path}"

    def fail(*a, **k):
        raise worktree.GitOutputDecodeError(raw)

    monkeypatch.setattr(worktree, "_git", fail)
    with pytest.raises(worktree.GitOutputDecodeError) as ei:
        worktree._git_ok(str(repo), ["status"], 30, aliases=pathalias.path_aliases(wt_path))
    assert wt_path not in str(ei.value)


# --- the recorded baseline identity (#616) --------------------------------------------


def _head(repo):
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True, check=True
    ).stdout.strip()


def test_a_clean_tree_records_its_head_and_a_clean_seed(repo):
    wt = worktree.create(str(repo), timeout=30)
    try:
        assert wt.seed == "clean"
        assert wt.source_commit == _head(repo)
        assert wt.baseline_warning is None
    finally:
        worktree.remove(str(repo), wt, timeout=30)


def test_a_seeded_tree_records_the_source_commit_not_the_baseline_commit(repo):
    head = _head(repo)
    (repo / "a.py").write_text("x = 2\n")
    wt = worktree.create(str(repo), timeout=30)
    try:
        assert wt.seed == "seeded"
        assert wt.source_commit == head
        assert _head(wt.path) != head  # the worktree's HEAD is the seeded baseline commit
    finally:
        worktree.remove(str(repo), wt, timeout=30)


def test_a_head_only_fallback_is_recorded_as_such(repo):
    (repo / "a.py").write_bytes(b"x = '\xe9'\n")
    wt = worktree.create(str(repo), timeout=30)
    try:
        assert wt.seed == "head_only_fallback"
        assert wt.baseline_warning is not None
        assert wt.source_commit == _head(repo)
    finally:
        worktree.remove(str(repo), wt, timeout=30)


def test_the_skill_recipe_rebuilds_the_recorded_tree(repo, tmp_path_factory):
    # The replay `reviewing-a-returned-diff.md` check 3 prescribes for a `seeded` baseline:
    # a scratch worktree at source_commit, the live tracked diff against it applied to the
    # working tree and staged with `add -A`, as `_seed_uncommitted` does. Its `write-tree`
    # must equal the recorded tree, and must stop equalling it once the live tree moves.
    (repo / "a.py").write_text("x = 2\n")
    (repo / "b.py").write_text("y = 1\n")
    _git(repo, "add", "-N", "b.py")
    wt = worktree.create(str(repo), timeout=30)
    worktree.remove(str(repo), wt, timeout=30)
    assert wt.seed == "seeded"

    def rebuild() -> str:
        scratch = tmp_path_factory.mktemp("scratch") / "tree"
        patch = tmp_path_factory.mktemp("patch") / "baseline.patch"
        run = lambda *a, **k: subprocess.run(  # noqa: E731
            ["git", *a], capture_output=True, check=True, **k
        )
        run("worktree", "add", "--detach", "--quiet", str(scratch), wt.source_commit, cwd=repo)
        try:
            patch.write_bytes(
                run("diff", "--no-ext-diff", "--no-textconv", wt.source_commit, cwd=repo).stdout
            )
            run("apply", "--whitespace=nowarn", str(patch), cwd=scratch)
            run("add", "-A", cwd=scratch)
            return run("write-tree", cwd=scratch).stdout.decode().strip()
        finally:
            run("worktree", "remove", "--force", str(scratch), cwd=repo)

    assert rebuild() == wt.baseline
    (repo / "c.py").write_text("untracked\n")  # untracked: not part of the baseline
    assert rebuild() == wt.baseline
    (repo / "a.py").write_text("x = 3\n")  # a tracked edit after the delegate started
    assert rebuild() != wt.baseline


def test_seeding_diffs_against_the_recorded_commit_when_head_moves_mid_create(repo, monkeypatch):
    # Codex review of #616: if the live HEAD moves after `worktree add`, a diff against the
    # live HEAD would seed from the wrong commit and record `clean` over a tree that is not
    # the live state. Diffing against the recorded commit keeps the two in step.
    first = _head(repo)
    real = worktree._worktree_head_commit

    def then_move_head(wt, timeout):
        commit = real(wt, timeout)
        (repo / "a.py").write_text("x = 5\n")
        _git(repo, "commit", "-qam", "moved")
        return commit

    monkeypatch.setattr(worktree, "_worktree_head_commit", then_move_head)
    wt = worktree.create(str(repo), timeout=30)
    try:
        assert wt.source_commit == first
        assert wt.seed == "seeded"
        assert (Path(wt.path) / "a.py").read_text() == "x = 5\n"  # the live tracked state
    finally:
        worktree.remove(str(repo), wt, timeout=30)
