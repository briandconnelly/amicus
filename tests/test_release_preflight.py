"""`scripts/release.py preflight`: the checks that run before live-gate evidence spends (#377).

The evidence was recorded in the main checkout for 0.3.0, 0.6.0 and 0.7.0, each time spending
the quota of every backend before a later check noticed (#241). `preflight` runs first.

The fixture is real git: a bare `origin`, a main checkout, and the release PR's branch checked
out in a linked worktree. The main checkout is detached at the very same commit, so the only
thing that separates the two is which checkout they are; that is what the acceptance test needs.
`gh` and `check_backend_compat.py` are stubbed, and the stub fails the test loudly if anything
tries to run the evidence script.

The positive control runs first, so a broken fixture cannot make a refusal pass vacuously.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest
from tests.support.releasefixture import (
    NEXT,
    TODAY,
    UNRELEASED_BODY,
    SeedCache,
    build_released_repo,
    changelog,
)
from tests.support.releasefixture import git as _git

_SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, _SCRIPTS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


release = _load("release")

BRANCH = f"chore/release-{NEXT}"
PATCH = "1.2.3"  # a patch release after PREVIOUS, as a fix release is

PR = 42
REPO = Path(__file__).resolve().parent.parent
FIXES_ONLY = """### Fixed

- A broken thing.

### Security

- An unsafe thing.
"""


class Layout:
    def __init__(self, tmp_path: Path):
        self.origin = tmp_path / "origin.git"
        self.main = tmp_path / "amicus"
        self.worktree = tmp_path / "amicus-wt-release"
        self.head = ""


def _uv_lock(cmd, *args, **kwargs):
    """`prepare`'s `uv lock` and `uv lock --check`, which would otherwise resolve an index."""
    assert list(cmd) in (["uv", "lock"], ["uv", "lock", "--check"]), cmd
    return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")


@pytest.fixture
def layout(tmp_path, release_seeds) -> Layout:
    """PR C as `prepare` leaves it, committed and pushed, checked out in a linked worktree."""
    return _layout(tmp_path, release_seeds, NEXT)


@pytest.fixture
def patch_layout(tmp_path, release_seeds) -> Layout:
    """The same for a patch release whose changelog has only fixes, as a fix release's has."""
    return _layout(tmp_path, release_seeds, PATCH, unreleased=FIXES_ONLY)


def _build_layout(root: Path, version: str, unreleased: str) -> str:
    """Everything but the linked worktree, which each copy adds for itself; returns the head."""
    lay = Layout(root)
    _git(root, "init", "-q", "--bare", "-b", "main", str(lay.origin))
    build_released_repo(lay.main, release)
    # The gate's job names are read from the release worktree's own workflows.
    for workflow in (release.CI_WORKFLOW, release.GATE_WORKFLOW):
        (lay.main / workflow).parent.mkdir(parents=True, exist_ok=True)
        (lay.main / workflow).write_text((REPO / workflow).read_text(encoding="utf-8"))
    if unreleased != UNRELEASED_BODY:
        (lay.main / "CHANGELOG.md").write_text(changelog("\n" + unreleased), encoding="utf-8")
    (lay.main / ".gitignore").write_text(".release-evidence/\n", encoding="utf-8")
    _git(lay.main, "add", ".gitignore", ".github", "CHANGELOG.md")
    _git(lay.main, "commit", "-q", "-m", "ignore the evidence record")
    _git(lay.main, "remote", "add", "origin", str(lay.origin))
    _git(lay.main, "push", "-q", "origin", "main")
    _git(lay.main, "switch", "-q", "-c", BRANCH)
    ctx = release.Context(repo_root=lay.main, run=_uv_lock, today=lambda: TODAY)
    assert release.main(["prepare", version], context=ctx) == 0
    _git(lay.main, "commit", "-q", "-am", f"chore(release): {version}")
    _git(lay.main, "push", "-q", "origin", BRANCH)
    head = _git(lay.main, "rev-parse", "HEAD")
    # The main checkout sits at the same commit, so only "which checkout" tells them apart.
    _git(lay.main, "switch", "-q", "--detach", head)
    return head


def _layout(
    tmp_path: Path, seeds: SeedCache, version: str, *, unreleased: str = UNRELEASED_BODY
) -> Layout:
    """A private copy of the layout (SeedCache). Its linked worktree is added here, in the
    copy, never repaired from the seed's, which older git can rewrite through the copy."""
    root = tmp_path / "seeded"
    head = seeds.copy_to(
        root,
        ("preflight", version, unreleased),
        lambda seed: _build_layout(seed, version, unreleased),
        origin_consumers=("amicus",),
    )
    lay = Layout(root)
    lay.head = head
    _git(lay.main, "worktree", "add", "-q", str(lay.worktree), BRANCH)
    return lay


def test_each_layout_copy_has_its_own_linked_worktree(tmp_path, release_seeds):
    """The copy's worktree links to the copy's own git directory, both ways, and the seed has
    no worktree for a copy to inherit."""
    lay = _layout(tmp_path, release_seeds, NEXT)
    root = lay.main.parent.resolve()
    for checkout in (lay.main, lay.worktree):
        common = _git(checkout, "rev-parse", "--path-format=absolute", "--git-common-dir")
        assert Path(common).resolve() == (lay.main / ".git").resolve()
        url = _git(checkout, "remote", "get-url", "origin")
        assert Path(url).resolve() == lay.origin.resolve()
    gitdir = Path(_git(lay.worktree, "rev-parse", "--path-format=absolute", "--git-dir"))
    assert gitdir.resolve().is_relative_to(root)
    backlink = Path((gitdir / "gitdir").read_text(encoding="utf-8").strip())
    # The backlink may be relative to the metadata directory (worktree.useRelativePaths).
    assert (gitdir / backlink).resolve() == (lay.worktree / ".git").resolve()
    assert _git(lay.worktree, "rev-parse", "HEAD") == lay.head
    seed = release_seeds.seed_path(("preflight", NEXT, UNRELEASED_BODY))
    assert not (seed / "amicus" / ".git" / "worktrees").exists()


class FakeRun:
    """`gh pr view`, `uv lock --check` and `check_backend_compat.py`; anything else fails loudly."""

    def __init__(
        self, head: str, *, state="OPEN", base="main", gh_returncode=0, compat=0, lock_check=0
    ):
        self.calls: list[list[str]] = []
        self.pr = {
            "headRefOid": head,
            "headRefName": f"chore/release-{NEXT}",
            "state": state,
            "baseRefName": base,
            "isCrossRepository": False,
        }
        self.gh_returncode = gh_returncode
        self.compat = compat
        self.lock_check = lock_check
        self.head = head
        # The check runs GitHub reports on the release commit: every gate job passed.
        self.check_runs = [
            {
                "id": n,
                "name": name,
                "status": "completed",
                "conclusion": "success",
                "app": {"slug": "github-actions"},
            }
            for n, name in enumerate(release.gate_checks(REPO), start=1)
        ]

    def __call__(self, cmd, *args, **kwargs):
        cmd = [str(part) for part in cmd]
        self.calls.append(cmd)
        assert not any("record_live_gate_evidence" in part for part in cmd), "never spend"
        if cmd[:3] == ["gh", "pr", "view"]:
            assert cmd[3] == str(PR)
            stdout = self.pr if isinstance(self.pr, str) else json.dumps(self.pr)
            return subprocess.CompletedProcess(
                cmd, self.gh_returncode, stdout=stdout, stderr="gh: not found\n"
            )
        if cmd[:2] == ["gh", "api"]:
            assert cmd[-1].endswith(f"/commits/{self.head}/check-runs?per_page=100"), cmd
            pages = [{"total_count": len(self.check_runs), "check_runs": self.check_runs}]
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(pages), stderr="")
        if cmd == ["uv", "lock", "--check"]:
            return subprocess.CompletedProcess(
                cmd, self.lock_check, stdout="", stderr="error: the lockfile needs updating\n"
            )
        if cmd[1].endswith("scripts/check_backend_compat.py"):
            assert cmd[0] == sys.executable
            assert kwargs["cwd"] == Path(cmd[1]).parent.parent  # its --docs-root is relative
            if isinstance(self.compat, Exception):
                raise self.compat
            return subprocess.CompletedProcess(cmd, self.compat)
        raise AssertionError(f"unexpected command {cmd!r}")

    def ran(self, *cmd: str) -> bool:
        return list(cmd) in self.calls

    def ran_compat(self) -> bool:
        return any(c[1].endswith("scripts/check_backend_compat.py") for c in self.calls)


def _preflight(checkout: Path, run: FakeRun, *, version: str = NEXT, extra=()) -> int:
    ctx = release.Context(repo_root=checkout, run=run)
    argv = ["preflight", "--pr", str(PR), "--version", version, *extra]
    return release.main(argv, context=ctx)


def _assert_refused(layout, capsys, run: FakeRun, reason: str, **kwargs) -> None:
    checkout = kwargs.pop("checkout", layout.worktree)
    assert _preflight(checkout, run, **kwargs) == 1
    out = capsys.readouterr()
    assert "does NOT hold" in out.err
    assert reason in out.err
    assert "record_live_gate_evidence" not in out.out


# --- positive control ------------------------------------------------------------------


def test_preflight_holds_in_the_release_worktree_and_prints_the_command(layout, capsys):
    run = FakeRun(layout.head)
    assert _preflight(layout.worktree, run) == 0
    out = capsys.readouterr()
    assert out.err == ""
    assert f"preflight holds for {NEXT} at {layout.head}" in out.out
    command = release.evidence_command(layout.worktree, NEXT)
    assert command in out.out
    assert command.startswith(f"cd {layout.worktree} && ")
    assert command.endswith(f"scripts/record_live_gate_evidence.py --version {NEXT}")
    assert run.ran_compat()
    assert run.ran("uv", "lock", "--check")
    assert [c[:3] for c in run.calls if c[0] == "gh"] == [
        ["gh", "pr", "view"],
        ["gh", "api", "--paginate"],
    ]
    # The rest of the release, with this PR and commit filled in, printed after the command.
    after = out.out.split(command, 1)[1]
    for block in release.next_steps(NEXT, PR, layout.head):
        assert " &&\\\n  ".join(block) in after, block
    assert f"post-merge --release-sha {layout.head} --version {NEXT}" in after


def test_next_steps_check_everything_before_the_push_and_chain_it():
    """Copilot on #571: lines pasted one by one still push after a failed check, and the
    first draft skipped step 3's freshness, tag-state, rehearsal and gate checks. Those now run
    in `stage-tag`, before anything is merged, rather than as lines to paste (#604)."""
    sha = "abc123"
    pre, post = release.next_steps("1.2.3", 42, sha)
    order = [
        f"uv run python scripts/release.py stage-tag --pr 42 --version 1.2.3 --sha {sha}",
        f"gh pr merge 42 --merge --match-head-commit {sha}",
        f"post-merge --release-sha {sha} --version 1.2.3",
        "git push origin v1.2.3",
    ]
    assert len(pre) == len(order)
    for line, expected in zip(pre, order, strict=True):
        assert expected in line, (expected, line)
    assert not any("uv run pytest &&" in line or line.endswith("uv run pytest") for line in pre)
    assert post == ["uv run python scripts/release.py post-publish --version 1.2.3"]


def test_the_evidence_path_is_the_one_the_evidence_script_writes():
    evidence = release.release_state._load_evidence_module()
    assert Path(release.EVIDENCE_PATH) == evidence.EVIDENCE_PATH


# --- acceptance: the main checkout --------------------------------------------------------


def test_preflight_fails_in_the_main_checkout(layout, capsys):
    """Same commit, same PR, clean, same version: only the checkout is wrong, and it fails."""
    _assert_refused(
        layout, capsys, FakeRun(layout.head), "is the main checkout", checkout=layout.main
    )


# --- the PR's head ---------------------------------------------------------------------


def test_a_head_other_than_the_prs_is_refused(layout, capsys):
    _assert_refused(layout, capsys, FakeRun("f" * 40), f"but PR #{PR}'s head on GitHub is")


def test_an_unpushed_commit_is_refused(layout, capsys):
    _git(layout.worktree, "commit", "-q", "--allow-empty", "-m", "not pushed")
    _assert_refused(layout, capsys, FakeRun(layout.head), "HEAD is")


@pytest.mark.parametrize("state", ["MERGED", "CLOSED"])
def test_a_pr_that_is_not_open_is_refused(layout, capsys, state):
    _assert_refused(layout, capsys, FakeRun(layout.head, state=state), f"is {state}, not OPEN")


def test_a_pr_not_against_main_is_refused(layout, capsys):
    _assert_refused(layout, capsys, FakeRun(layout.head, base="develop"), "targets 'develop'")


def test_a_failed_gh_lookup_is_a_failure(layout, capsys):
    _assert_refused(layout, capsys, FakeRun(layout.head, gh_returncode=1), "gh: not found")


@pytest.mark.parametrize(
    "payload", ["not json", json.dumps({"state": "OPEN"}), json.dumps({"headRefOid": "main"})]
)
def test_an_unreadable_gh_answer_is_a_failure(layout, capsys, payload):
    run = FakeRun(layout.head)
    run.pr = payload
    _assert_refused(layout, capsys, run, f"could not read PR #{PR}")


# --- the tree and the version ------------------------------------------------------------


def test_a_modified_file_is_refused(layout, capsys):
    (layout.worktree / ".gitignore").write_text("changed\n", encoding="utf-8")
    _assert_refused(layout, capsys, FakeRun(layout.head), "the tree is not clean")


def test_an_untracked_file_is_refused_even_when_status_hides_untracked_files(layout, capsys):
    _git(layout.worktree, "config", "status.showUntrackedFiles", "no")
    (layout.worktree / "stray.txt").write_text("x\n", encoding="utf-8")
    assert _git(layout.worktree, "status", "--porcelain") == ""  # the hole #385 is about
    _assert_refused(layout, capsys, FakeRun(layout.head), "stray.txt")


def test_an_ignored_evidence_record_does_not_make_the_tree_dirty(layout, capsys):
    (layout.worktree / ".release-evidence").mkdir()
    (layout.worktree / release.EVIDENCE_PATH).write_text("{}\n", encoding="utf-8")
    assert _preflight(layout.worktree, FakeRun(layout.head)) == 0


def test_a_version_the_checkout_does_not_declare_is_refused(layout, capsys):
    _assert_refused(
        layout, capsys, FakeRun(layout.head), f"declares '{NEXT}', not '1.4.0'", version="1.4.0"
    )


@pytest.mark.parametrize("version", ["1.3", "v1.3.0", " 1.3.0"])
def test_a_malformed_version_is_refused(layout, capsys, version):
    _assert_refused(layout, capsys, FakeRun(layout.head), "is not X.Y.Z", version=version)


# --- tags ------------------------------------------------------------------------------


def test_a_tag_already_on_origin_is_refused(layout, capsys):
    _git(layout.main, "tag", f"v{NEXT}", layout.head)
    _git(layout.main, "push", "-q", "origin", f"v{NEXT}")
    _git(layout.main, "tag", "-d", f"v{NEXT}")
    _assert_refused(layout, capsys, FakeRun(layout.head), f"v{NEXT} already exists on origin")


def test_an_unreachable_origin_is_a_failure_not_an_absent_tag(layout, capsys):
    _git(layout.worktree, "remote", "set-url", "origin", str(layout.origin.parent / "gone.git"))
    _assert_refused(layout, capsys, FakeRun(layout.head), "could not ask origin")


def test_a_local_tag_is_refused(layout, capsys):
    _git(layout.worktree, "tag", "-a", f"v{NEXT}", "-m", "earlier attempt")
    _assert_refused(layout, capsys, FakeRun(layout.head), f"git tag -d v{NEXT}")


# --- the release-state checks `prepare` ran ------------------------------------------------


def test_a_pre_tag_release_state_problem_fails_preflight(layout, capsys):
    init = layout.worktree / "src/amicus/__init__.py"
    init.write_text(init.read_text().replace(NEXT, "9.9.9"), encoding="utf-8")
    _git(layout.worktree, "commit", "-q", "-am", "a literal that disagrees")
    head = _git(layout.worktree, "rev-parse", "HEAD")
    _assert_refused(layout, capsys, FakeRun(head), "src/amicus/__init__.py")


def test_a_stale_lock_fails_preflight(layout, capsys):
    run = FakeRun(layout.head, lock_check=1)
    _assert_refused(layout, capsys, run, "`uv lock --check` failed")


# --- the backend-CLI check -----------------------------------------------------------------


def test_a_failing_backend_compat_check_is_refused(layout, capsys):
    _assert_refused(layout, capsys, FakeRun(layout.head, compat=1), "check_backend_compat.py")


def test_a_backend_compat_check_that_cannot_run_is_refused(layout, capsys):
    run = FakeRun(layout.head, compat=OSError("no python"))
    _assert_refused(layout, capsys, run, "no python")


@pytest.mark.parametrize("cross", [True, None])
def test_a_fork_pr_gets_none_of_its_checkouts_scripts_run(layout, capsys, cross):
    run = FakeRun(layout.head)
    if cross is None:
        del run.pr["isCrossRepository"]
    else:
        run.pr["isCrossRepository"] = cross
    _assert_refused(layout, capsys, run, "never comes from a fork")
    assert not run.ran_compat()


# --- a bug or security fix release (`--fix`) -------------------------------------------------


def _compat_calls(run: FakeRun) -> list[list[str]]:
    return [c[2:] for c in run.calls if c[1].endswith("scripts/check_backend_compat.py")]


def test_preflight_fix_holds_for_a_patch_release_and_checks_the_clis_as_one(patch_layout, capsys):
    run = FakeRun(patch_layout.head)
    assert _preflight(patch_layout.worktree, run, version=PATCH, extra=["--fix"]) == 0
    out = capsys.readouterr()
    assert out.err == ""
    assert f"preflight holds for {PATCH}" in out.out
    assert "This is a fix release" in out.out
    assert _compat_calls(run) == [["--fix"]]
    # Without --fix, the same patch release checks every CLI against npm's latest.
    run = FakeRun(patch_layout.head)
    assert _preflight(patch_layout.worktree, run, version=PATCH) == 0
    assert _compat_calls(run) == [[]]
    assert "This is a fix release" not in capsys.readouterr().out


def test_preflight_fix_refuses_a_changelog_with_more_than_fixes(layout, capsys):
    """The default fixture's section has `### Added` beside `### Fixed`."""
    run = FakeRun(layout.head)
    _assert_refused(layout, capsys, run, "section has `### Added`", extra=["--fix"])
    run = FakeRun(layout.head)
    _assert_refused(layout, capsys, run, "pass --override-fix-changelog", extra=["--fix"])


def test_preflight_fix_override_warns_and_holds(layout, capsys):
    run = FakeRun(layout.head)
    extra = ["--fix", "--override-fix-changelog"]
    assert _preflight(layout.worktree, run, extra=extra) == 0
    out = capsys.readouterr()
    assert f"preflight holds for {NEXT}" in out.out
    assert "WARNING: --override-fix-changelog" in out.err
    assert "section has `### Added`" in out.err
    assert "Say in the release PR why" in out.err
    assert _compat_calls(run) == [["--fix"]]


def test_override_fix_changelog_applies_only_with_fix(layout, capsys):
    run = FakeRun(layout.head)
    _assert_refused(
        layout, capsys, run, "applies only with --fix", extra=["--override-fix-changelog"]
    )


def test_a_fix_release_need_not_be_a_patch_release(tmp_path, release_seeds, capsys):
    """Eligibility follows what the release ships, not its version number."""
    lay = _layout(tmp_path, release_seeds, NEXT, unreleased=FIXES_ONLY)
    run = FakeRun(lay.head)
    assert _preflight(lay.worktree, run, extra=["--fix"]) == 0
    assert "WARNING" not in capsys.readouterr().err


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        ("### Fixed\n", "no entry under `### Fixed` or `### Security`"),
        ("- An uncategorized thing.\n\n### Fixed\n\n- A fix.\n", "under no `###` category"),
    ],
)
def test_the_fix_changelog_check_needs_categorized_fix_entries(tmp_path, body, reason):
    (tmp_path / "CHANGELOG.md").write_text(
        f"# Changelog\n\n## [Unreleased]\n\n## [1.2.3] - 2026-01-01\n\nLead.\n\n{body}\n"
        "## [1.2.2] - 2025-12-01\n\n### Added\n\n- Older.\n\n[Unreleased]: x\n",
        encoding="utf-8",
    )
    problems = release.release_state.fix_changelog_problems("1.2.3", repo_root=tmp_path)
    assert any(reason in p for p in problems), problems
    # An earlier section's categories are not this release's.
    assert not any("Added" in p for p in problems)


def test_a_gate_that_has_not_passed_in_ci_stops_preflight_before_any_spend(layout, capsys):
    run = FakeRun(layout.head)
    run.check_runs[0]["conclusion"] = "failure"
    _assert_refused(layout, capsys, run, f"{run.check_runs[0]['name']}: failure")


def test_the_printed_evidence_command_records_the_fix_mode(layout, capsys):
    """Issue #582: the record carries the mode, so the command preflight prints passes it on."""
    run = FakeRun(layout.head)
    extra = ["--fix", "--override-fix-changelog"]
    assert _preflight(layout.worktree, run, extra=extra) == 0
    command = release.evidence_command(layout.worktree, NEXT, fix=True, override=True)
    assert command.endswith(f"--version {NEXT} --fix --override-fix-changelog")
    assert command in capsys.readouterr().out


# --- the PR moving while CI is waited for (#604, Copilot on #609) --------------------------


class MovingRun(FakeRun):
    """The PR's head reads as `moved` from its second lookup on: a push during the wait."""

    def __init__(self, head: str, moved: str):
        super().__init__(head)
        self.moved = moved
        self.views = 0

    def __call__(self, cmd, *args, **kwargs):
        if [str(c) for c in cmd][:3] == ["gh", "pr", "view"]:
            self.views += 1
            if self.views > 1:
                self.pr = {**self.pr, "headRefOid": self.moved}
        return super().__call__(cmd, *args, **kwargs)


def test_a_pr_that_moves_while_ci_is_waited_for_fails_the_preflight(layout, capsys):
    run = MovingRun(layout.head, "e" * 40)
    _assert_refused(layout, capsys, run, "moved to", extra=("--wait-ci", "60"))


def test_without_a_wait_the_pr_is_read_once(layout):
    run = MovingRun(layout.head, "e" * 40)
    assert _preflight(layout.worktree, run) == 0
    assert run.views == 1


def test_the_cli_check_runs_after_the_ci_wait(layout):
    """Fable on #609: a CLI published during the wait is checked, so the order is the point."""
    run = FakeRun(layout.head)
    assert _preflight(layout.worktree, run, extra=["--wait-ci", "60"]) == 0
    ci = max(i for i, c in enumerate(run.calls) if c[:2] == ["gh", "api"])
    compat = min(
        i
        for i, c in enumerate(run.calls)
        if c[1:] and c[1].endswith("scripts/check_backend_compat.py")
    )
    assert ci < compat
