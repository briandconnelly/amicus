"""`scripts/release.py ci`: the AGENTS.md rule-2 gate as CI ran it on the release commit.

The release steps read the gate's result from GitHub rather than running it again by hand
(docs/RELEASING.md step 3). `gh api` is stubbed; the gate's job names are read from the
repository's own workflows, so a change to them that this no longer reads fails here.

The positive control runs first, so a broken stub cannot make a refusal pass vacuously.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

_SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
_spec = importlib.util.spec_from_file_location("release", _SCRIPTS / "release.py")
assert _spec is not None and _spec.loader is not None
release = importlib.util.module_from_spec(_spec)
sys.modules["release"] = release
_spec.loader.exec_module(release)

REPO = Path(__file__).resolve().parent.parent
SHA = "a" * 40
GATE = release.gate_checks(REPO)
PATH = f"repos/{release.REPOSITORY}/commits/{SHA}/check-runs?per_page=100"
PR = 42
PR_VIEW = ["gh", "pr", "view", str(PR), "--json", "isDraft,headRefOid"]


def _run(
    name: str, run_id: int, status="completed", conclusion="success", app="github-actions"
) -> dict:
    return {
        "app": {"slug": app},
        "id": run_id,
        "name": name,
        "status": status,
        "conclusion": conclusion,
        "html_url": f"https://github.com/{release.REPOSITORY}/runs/{run_id}",
    }


class FakeGh:
    """Answer the check-run lookup and, when configured, the PR lookup."""

    def __init__(
        self,
        pages: list[list[dict]],
        returncode: int = 0,
        *,
        pr_response: tuple[int, str] | None = None,
    ):
        self.pages = [{"total_count": len(page), "check_runs": page} for page in pages]
        self.returncode = returncode
        self.pr_response = pr_response
        self.calls: list[list[str]] = []

    def __call__(self, cmd, *args, **kwargs):
        cmd = [str(part) for part in cmd]
        self.calls.append(cmd)
        if cmd == PR_VIEW:
            assert self.pr_response is not None
            status, body = self.pr_response
            return subprocess.CompletedProcess(cmd, status, body, "gh: Not Found (HTTP 404)\n")
        assert cmd == ["gh", "api", "--paginate", "--slurp", PATH], cmd
        return subprocess.CompletedProcess(
            cmd, self.returncode, json.dumps(self.pages), "gh: Not Found (HTTP 404)\n"
        )


MAIN = "b" * 40


class FakeGit:
    """The fetch of origin's main and the two questions asked of it; anything else fails."""

    def __init__(self, *, fetch: int = 0, contained: int = 0):
        self.fetch = fetch
        self.contained = contained
        self.calls: list[list[str]] = []

    def __call__(self, cmd, *args, **kwargs):
        cmd = [str(part) for part in cmd]
        self.calls.append(cmd)
        if cmd[:2] == ["git", "fetch"]:
            assert cmd[-1] == "+refs/heads/main:refs/remotes/origin/main", cmd
            return subprocess.CompletedProcess(cmd, self.fetch, "", "fatal: unreachable\n")
        if cmd == ["git", "rev-parse", "--verify", "--quiet", "refs/remotes/origin/main^{commit}"]:
            return subprocess.CompletedProcess(cmd, 0, MAIN + "\n", "")
        if cmd == ["git", "merge-base", "--is-ancestor", MAIN, SHA]:
            return subprocess.CompletedProcess(cmd, self.contained, "", "")
        raise AssertionError(f"unexpected git {cmd!r}")


def _ci(run: FakeGh, sha: str = SHA, git: FakeGit | None = None, *, pr: int | None = None) -> int:
    ctx = release.Context(repo_root=REPO, run=run, git=git or FakeGit())
    args = ["ci", "--sha", sha]
    if pr is not None:
        args.extend(["--pr", str(pr)])
    return release.main(args, context=ctx)


def _passing(start: int = 1) -> list[dict]:
    return [_run(name, start + n) for n, name in enumerate(GATE)]


# --- positive control ------------------------------------------------------------------


def test_every_gate_job_passing_passes_and_names_them(capsys):
    others = [_run("analyze (python)", 90, conclusion="failure"), _run("test / marketplace", 91)]
    # Two pages, as --paginate --slurp gives them, with other checks around the gate's.
    run = FakeGh([[*_passing()[:2], others[0]], [*_passing()[2:], others[1]]])
    git = FakeGit()
    assert _ci(run, git=git) == 0
    out = capsys.readouterr()
    assert out.err == ""
    assert all(name in out.out for name in GATE)
    assert len(run.calls) == 1
    assert ["git", "merge-base", "--is-ancestor", MAIN, SHA] in git.calls


def test_the_gate_is_lint_plus_one_job_per_python_version_ci_tests():
    """Read from the workflows: the lint job plus every version in the matrix."""
    workflow = (REPO / release.GATE_WORKFLOW).read_text(encoding="utf-8")
    assert GATE[0] == "test / lint + types"
    matrix_jobs = GATE[1:]
    assert len(matrix_jobs) >= 2
    for name in matrix_jobs:
        assert name.startswith("test / tests (py3."), name
        assert f'"{name.rsplit("(py", 1)[1].rstrip(")")}"' in workflow, name


def test_a_ready_pr_pointing_to_the_release_commit_passes():
    run = FakeGh([_passing()], pr_response=(0, json.dumps({"isDraft": False, "headRefOid": SHA})))
    assert _ci(run, pr=PR) == 0
    assert run.calls == [PR_VIEW, ["gh", "api", "--paginate", "--slurp", PATH]]


# --- refusals ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("response", "reason"),
    [
        ((0, json.dumps({"isDraft": True, "headRefOid": SHA})), f"`gh pr ready {PR}`"),
        ((0, json.dumps({"isDraft": False, "headRefOid": MAIN})), "differs from --sha"),
        ((1, ""), f"`gh pr view {PR}` failed"),
        ((0, "not JSON"), f"could not read PR #{PR}"),
        ((0, json.dumps({"headRefOid": SHA})), f"could not read PR #{PR}"),
    ],
)
def test_a_pr_problem_stops_ci_even_with_passing_checks(capsys, response, reason):
    run = FakeGh([_passing()], pr_response=response)
    assert _ci(run, pr=PR) == 1
    out = capsys.readouterr()
    assert reason in out.err
    assert out.out == ""
    assert run.calls == [PR_VIEW]


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"status": "in_progress", "conclusion": None}, "still in_progress"),
        ({"status": "queued", "conclusion": None}, "still queued"),
        ({"conclusion": "failure"}, "failure (https://github.com/"),
        ({"conclusion": "cancelled"}, "cancelled"),
        ({"conclusion": "skipped"}, "skipped"),
    ],
)
def test_a_gate_job_that_has_not_succeeded_fails(capsys, change, reason):
    runs = _passing()
    runs[-1] = {**runs[-1], **change}
    assert _ci(FakeGh([runs])) == 1
    err = capsys.readouterr().err
    assert "has NOT passed" in err
    assert f"{GATE[-1]}: {reason}" in err


def test_a_gate_job_that_never_ran_fails():
    assert _ci(FakeGh([_passing()[1:]])) == 1


def test_no_check_runs_at_all_fails_rather_than_passing_vacuously(capsys):
    assert _ci(FakeGh([[]])) == 1
    assert capsys.readouterr().err.count("has not run on") == len(GATE)


def test_a_same_named_check_run_from_another_app_does_not_count(capsys):
    """Any app can create a check run named like the gate; only GitHub Actions' runs count."""
    impostor = [_run(name, 100 + n, app="some-other-app") for n, name in enumerate(GATE)]
    assert _ci(FakeGh([impostor])) == 1
    assert f"{GATE[0]}: has not run" in capsys.readouterr().err
    # Nor does a newer passing impostor hide a failed gate job.
    failed = [_run(GATE[0], 1, conclusion="failure"), *_passing(start=2)[1:]]
    assert _ci(FakeGh([[*failed, _run(GATE[0], 99, app="some-other-app")]])) == 1


def test_the_newest_run_of_a_job_decides():
    failed_then_passed = [_run(GATE[0], 1, conclusion="failure"), *_passing(start=10)]
    assert _ci(FakeGh([failed_then_passed])) == 0
    passed_then_failed = [*_passing(start=10), _run(GATE[0], 99, conclusion="failure")]
    assert _ci(FakeGh([passed_then_failed])) == 1


def test_ci_on_a_release_main_has_moved_past_did_not_test_its_tree(capsys):
    """Copilot on #580: CI on a pull request tests the head merged with main. Only when main
    is in the release commit's history is that merge the release commit's own tree."""
    assert _ci(FakeGh([_passing()]), git=FakeGit(contained=1)) == 1
    err = capsys.readouterr().err
    assert f"origin/main ({MAIN}) is not in {SHA}'s history" in err
    assert "needs new evidence" in err


@pytest.mark.parametrize(
    ("git", "reason"),
    [
        (FakeGit(fetch=128), "`git fetch origin` failed"),
        (FakeGit(contained=128), "could not tell whether origin/main"),
    ],
)
def test_a_tree_that_cannot_be_checked_fails(capsys, git, reason):
    assert _ci(FakeGh([_passing()]), git=git) == 1
    assert reason in capsys.readouterr().err


def test_a_failed_lookup_fails(capsys):
    assert _ci(FakeGh([], returncode=1)) == 1
    assert "could not read the check runs" in capsys.readouterr().err


@pytest.mark.parametrize("sha", ["abc123", "A" * 40, "HEAD"])
def test_only_a_full_sha_is_looked_up(capsys, sha):
    run = FakeGh([_passing()])
    assert _ci(run, sha) == 1
    assert run.calls == []
    assert "is not a full commit SHA" in capsys.readouterr().err


def test_workflows_this_cannot_read_fail_rather_than_guess(tmp_path, capsys):
    workflows = tmp_path / ".github" / "workflows"
    workflows.mkdir(parents=True)
    (workflows / "ci.yml").write_text("jobs:\n  test:\n    uses: ./.github/workflows/test.yml\n")
    (workflows / "test.yml").write_text(
        "jobs:\n  lint:\n    name: lint + types\n  gate:\n    name: tests\n"
    )
    with pytest.raises(ValueError, match="matrix"):
        release.gate_checks(tmp_path)
    run = FakeGh([_passing()])
    ctx = release.Context(repo_root=tmp_path, run=run, git=FakeGit())
    assert release.main(["ci", "--sha", SHA], context=ctx) == 1
    assert run.calls == []
    assert "could not tell which jobs are the gate" in capsys.readouterr().err


@pytest.mark.parametrize("edit", ["include", "exclude"])
def test_a_matrix_with_include_or_exclude_is_refused_rather_than_read_short(tmp_path, edit):
    """Copilot on #580: a version moved into `include` still runs a job the list omits."""
    workflows = tmp_path / ".github" / "workflows"
    workflows.mkdir(parents=True)
    (workflows / "ci.yml").write_text((REPO / release.CI_WORKFLOW).read_text())
    gate = (REPO / release.GATE_WORKFLOW).read_text()
    listed = '        python-version: ["3.11", "3.12", "3.13", "3.14", "3.15"]\n'
    assert gate.count(listed) == 1, "the fixture edits the committed matrix"
    moved = '        python-version: ["3.11", "3.12", "3.13", "3.14"]\n'
    moved += f'        {edit}:\n          - python-version: "3.15"\n'
    (workflows / "test.yml").write_text(gate.replace(listed, moved))
    with pytest.raises(ValueError, match="include or exclude"):
        release.gate_checks(tmp_path)
    # The committed workflow, unedited, reads as before.
    (workflows / "test.yml").write_text(gate)
    assert release.gate_checks(tmp_path) == GATE


def test_missing_lint_job_is_refused(tmp_path):
    workflows = tmp_path / ".github" / "workflows"
    workflows.mkdir(parents=True)
    (workflows / "ci.yml").write_text((REPO / release.CI_WORKFLOW).read_text())
    (workflows / "test.yml").write_text(
        "jobs:\n  gate:\n    name: tests (py${{ matrix.python-version }})\n"
        '    strategy:\n      matrix:\n        python-version: ["3.14"]\n'
    )
    with pytest.raises(ValueError, match="lint"):
        release.gate_checks(tmp_path)


def test_only_the_gate_jobs_own_matrix_and_name_are_read(tmp_path):
    workflows = tmp_path / ".github" / "workflows"
    workflows.mkdir(parents=True)
    (workflows / "ci.yml").write_text((REPO / release.CI_WORKFLOW).read_text())
    gate = (REPO / release.GATE_WORKFLOW).read_text()
    # Another job's include, after the gate job, is not the gate's.
    other = "\n  other:\n    name: other\n    strategy:\n      matrix:\n        include:\n"
    (workflows / "test.yml").write_text(gate + other + "          - x: 1\n")
    assert release.gate_checks(tmp_path) == GATE


# --- waiting for jobs that have not finished (#604) ----------------------------------------


class Clock:
    """A fake monotonic clock that `sleep` advances, so a wait runs instantly."""

    def __init__(self):
        self.now = 0.0
        self.slept: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


class SequenceGh(FakeGh):
    """Each check-run lookup answers with the next page set; the last one repeats."""

    def __init__(self, reads: list[list[dict]]):
        super().__init__([])
        self.reads = reads

    def __call__(self, cmd, *args, **kwargs):
        index = min(sum(c[:2] == ["gh", "api"] for c in self.calls), len(self.reads) - 1)
        self.pages = [{"total_count": len(self.reads[index]), "check_runs": self.reads[index]}]
        return super().__call__(cmd, *args, **kwargs)


def _waiting(run: FakeGh, wait: float, clock: Clock, *, pr: int | None = None) -> int:
    ctx = release.Context(
        repo_root=REPO, run=run, git=FakeGit(), monotonic=clock.monotonic, sleep=clock.sleep
    )
    extra = ["--pr", str(pr)] if pr is not None else []
    return release.main(["ci", "--sha", SHA, "--wait", str(wait), *extra], context=ctx)


def test_a_wait_sees_running_jobs_through_to_success(capsys):
    running = [_run(name, n, status="in_progress", conclusion=None) for n, name in enumerate(GATE)]
    run = SequenceGh([running[:1], running, _passing(10)])
    clock = Clock()
    assert _waiting(run, 600, clock) == 0
    assert clock.slept == [release.CI_POLL_SECONDS] * 2
    out = capsys.readouterr()
    assert "waiting for" in out.out
    assert "the rule-2 gate passed" in out.out


def test_a_wait_gives_up_at_its_deadline_and_still_fails(capsys):
    running = [_run(name, n, status="queued", conclusion=None) for n, name in enumerate(GATE)]
    clock = Clock()
    assert _waiting(SequenceGh([running]), 70, clock) == 1
    assert sum(clock.slept) == 70  # never sleeps past the deadline
    assert "still queued" in capsys.readouterr().err


@pytest.mark.parametrize("conclusion", ["failure", "cancelled"])
def test_a_finished_failure_stops_the_wait_at_once(capsys, conclusion):
    """Waiting can only let unfinished jobs finish; it never sits on a known failure."""
    jobs = [_run(GATE[0], 1, conclusion=conclusion)]
    jobs += [
        _run(name, n + 2, status="in_progress", conclusion=None) for n, name in enumerate(GATE[1:])
    ]
    clock = Clock()
    assert _waiting(SequenceGh([jobs]), 600, clock) == 1
    assert clock.slept == []
    assert conclusion in capsys.readouterr().err


def test_without_a_wait_an_unfinished_job_fails_at_once(capsys):
    running = [_run(name, n, status="in_progress", conclusion=None) for n, name in enumerate(GATE)]
    clock = Clock()
    assert _waiting(SequenceGh([running]), 0, clock) == 1
    assert clock.slept == []


class ChangingPr(SequenceGh):
    """CI runs, then passes; the PR reads as `after` from its second lookup on."""

    def __init__(self, reads: list[list[dict]], after: dict):
        super().__init__(reads)
        self.after = after

    def __call__(self, cmd, *args, **kwargs):
        views = sum(c == PR_VIEW for c in self.calls)
        body = self.after if views else {"isDraft": False, "headRefOid": SHA}
        self.pr_response = (0, json.dumps(body))
        return super().__call__(cmd, *args, **kwargs)


@pytest.mark.parametrize(
    ("after", "reason"),
    [
        ({"isDraft": True, "headRefOid": SHA}, "draft"),
        ({"isDraft": False, "headRefOid": MAIN}, MAIN),
    ],
)
def test_a_pr_that_changes_during_the_wait_fails_ci(capsys, after, reason):
    """Fable on #609: `ci --pr --wait` reads the PR again once the wait is over."""
    running = [_run(name, n, status="in_progress", conclusion=None) for n, name in enumerate(GATE)]
    run = ChangingPr([running, _passing(10)], after)
    assert _waiting(run, 600, Clock(), pr=PR) == 1
    assert [c for c in run.calls if c == PR_VIEW] == [PR_VIEW, PR_VIEW]
    assert reason in capsys.readouterr().err
