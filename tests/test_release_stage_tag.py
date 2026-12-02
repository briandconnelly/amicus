"""`scripts/release.py stage-tag`: RELEASING step 3 after the evidence, up to a local tag (#604).

The fixture is real git: a bare `origin` holding `main`, and a checkout at the release commit
with a record in `.release-evidence/`, as the release worktree has it after a passing evidence
run. `gh`, the pytest freshness check, the release-state check and the install rehearsal are
stubbed; `git` runs for real, so the tag it makes is a real annotated tag. Nothing here pushes.

The positive control runs first, so a broken fixture cannot make a refusal pass vacuously.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from tests.support.releasefixture import git as _git

_SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
_spec = importlib.util.spec_from_file_location("release", _SCRIPTS / "release.py")
assert _spec is not None and _spec.loader is not None
release = importlib.util.module_from_spec(_spec)
sys.modules["release"] = release
_spec.loader.exec_module(release)

REPO = Path(__file__).resolve().parent.parent
VERSION = "1.3.0"
TAG = f"v{VERSION}"
PR = 42
IDENTITY = {"GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}
PYTEST = ["uv", "run", "pytest", "tests/test_release_evidence.py", "-v", "--no-cov"]


@pytest.fixture
def checkout(tmp_path) -> tuple[Path, str]:
    origin = tmp_path / "origin.git"
    work = tmp_path / "amicus"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    work.mkdir()
    _git(work, "init", "-q", "-b", "main")
    # gate_checks reads the gate's job names from the workflows, as CI runs them.
    for name in (release.CI_WORKFLOW, release.GATE_WORKFLOW):
        (work / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REPO / name, work / name)
    (work / ".gitignore").write_text(".release-evidence/\n", encoding="utf-8")
    _git(work, "add", "-A")
    _git(work, "commit", "-q", "-m", "release")
    sha = _git(work, "rev-parse", "HEAD")
    _git(work, "remote", "add", "origin", str(origin))
    _git(work, "push", "-q", "origin", "main")
    record = work / release.EVIDENCE_PATH
    record.parent.mkdir()
    record.write_text(json.dumps({"commit": sha, "suites": {}}, indent=2) + "\n")
    return work, sha


class FakeRun:
    """`gh`, the checks and the rehearsal stubbed; `git` real; anything else fails."""

    def __init__(self, sha: str, *, draft=False, reply_version=VERSION, **returncodes: int):
        self.sha = sha
        self.draft = draft
        self.reply_version = reply_version
        self.returncodes = returncodes
        # The head the PR reads as after its first lookup: a push while CI was waited for.
        self.moved_to: str | None = None
        self.state = "OPEN"
        self.base = "main"
        self.calls: list[list[str]] = []

    def __call__(self, cmd, *args, **kwargs):
        cmd = [str(part) for part in cmd]
        self.calls.append(cmd)
        if cmd[0] == "git":
            # A tagger identity, so `git tag -a` runs where no global one is configured (CI).
            env = {**(kwargs.pop("env", None) or os.environ), **IDENTITY}
            check = kwargs.pop("check", False)
            return subprocess.run(cmd, *args, check=check, env=env, **kwargs)
        if cmd[:3] == ["gh", "pr", "view"]:
            views = sum(c[:3] == ["gh", "pr", "view"] for c in self.calls)
            head = self.moved_to if self.moved_to and views > 1 else self.sha
            body = json.dumps(
                {
                    "isDraft": self.draft,
                    "headRefOid": head,
                    "headRefName": "chore/release",
                    "state": self.state,
                    "baseRefName": self.base,
                    "isCrossRepository": False,
                }
            )
            return subprocess.CompletedProcess(cmd, 0, body, "")
        if cmd[:2] == ["gh", "api"]:
            runs = [
                {"app": {"slug": "github-actions"}, "id": n, "name": name, "status": "completed"}
                | {"conclusion": "success", "html_url": "u"}
                for n, name in enumerate(release.gate_checks(REPO))
            ]
            return subprocess.CompletedProcess(cmd, 0, json.dumps([{"check_runs": runs}]), "")
        if cmd == PYTEST:
            assert kwargs["env"]["AMICUS_RELEASE_CHECK"] == "1"
            return subprocess.CompletedProcess(cmd, self.returncodes.get("pytest", 0))
        if cmd[:5] == ["uv", "run", "python", "scripts/check_release_state.py", "--tag"]:
            return subprocess.CompletedProcess(cmd, self.returncodes.get("state", 0))
        if cmd[0].endswith("/uvx"):
            assert cmd[2] == f"git+{release.release_state.MARKETPLACE_URL}@{self.sha}", cmd
            info = {"name": "amicus", "version": self.reply_version}
            reply = json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"serverInfo": info}})
            return subprocess.CompletedProcess(cmd, 0, reply + "\n", "")
        raise AssertionError(f"unexpected command {cmd!r}")

    def ran(self, prefix: list[str]) -> bool:
        return any(c[: len(prefix)] == prefix for c in self.calls)


def _stage(work: Path, run: FakeRun, sha: str) -> int:
    ctx = release.Context(repo_root=work, run=run)
    args = ["stage-tag", "--pr", str(PR), "--version", VERSION, "--sha", sha, "--wait", "0"]
    return release.main(args, context=ctx)


def _tag_message(work: Path) -> bytes:
    raw = subprocess.run(
        ["git", "cat-file", "tag", TAG], cwd=work, capture_output=True, check=True
    ).stdout
    return raw.partition(b"\n\n")[2]


# --- positive control ------------------------------------------------------------------


def test_stage_tag_tags_locally_with_the_record_verbatim_and_pushes_nothing(checkout, capsys):
    work, sha = checkout
    run = FakeRun(sha)
    assert _stage(work, run, sha) == 0
    out = capsys.readouterr()
    assert out.err == ""
    assert _git(work, "cat-file", "-t", TAG) == "tag"
    assert _git(work, "rev-parse", f"{TAG}^{{commit}}") == sha
    assert _tag_message(work) == (work / release.EVIDENCE_PATH).read_bytes()
    assert "Nothing was pushed or merged" in out.out
    # In order: CI, the record, the tag, the release-state check, then the rehearsal.
    order = [
        ["gh", "pr", "view"],
        ["gh", "api"],
        PYTEST,
        ["git", "tag", "-a", TAG, "--cleanup=verbatim", "-F"],
        ["uv", "run", "python", "scripts/check_release_state.py"],
    ]
    found = [next(i for i, c in enumerate(run.calls) if c[: len(p)] == p) for p in order]
    assert found == sorted(found)
    assert any(c[0].endswith("/uvx") for c in run.calls[found[-1] :])
    # Nothing leaves this machine: no push, no merge, and origin has no tag.
    assert ["gh", "pr", "merge"] not in [c[:3] for c in run.calls]
    assert not any(c[:2] == ["git", "push"] for c in run.calls)
    assert _git(work, "ls-remote", "--tags", "origin") == ""


def test_a_rerun_keeps_the_matching_tag_it_made(checkout, capsys):
    work, sha = checkout
    assert _stage(work, FakeRun(sha), sha) == 0
    run = FakeRun(sha)
    assert _stage(work, run, sha) == 0
    assert "keeping it" in capsys.readouterr().out
    assert not run.ran(["git", "tag", "-a"])


# --- refusals ----------------------------------------------------------------------------


def test_a_tag_from_another_record_is_never_kept_or_replaced(checkout, capsys):
    work, sha = checkout
    other = work.parent / "other.json"
    other.write_text('{"commit": "old"}\n')
    _git(work, "tag", "-a", TAG, "--cleanup=verbatim", "-F", str(other), sha)
    run = FakeRun(sha)
    assert _stage(work, run, sha) == 1
    err = capsys.readouterr().err
    assert "byte for byte" in err and f"`git tag -d {TAG}`" in err
    assert _tag_message(work) == other.read_bytes()  # left as it was
    assert not run.ran(["uv", "run", "python", "scripts/check_release_state.py"])


def test_a_record_naming_another_commit_stops_before_tagging(checkout, capsys):
    work, sha = checkout
    (work / release.EVIDENCE_PATH).write_text(json.dumps({"commit": "f" * 40}))
    run = FakeRun(sha)
    assert _stage(work, run, sha) == 1
    assert "not the release commit" in capsys.readouterr().err
    assert not run.ran(["git", "tag"])


def test_a_stale_record_stops_before_tagging(checkout, capsys):
    work, sha = checkout
    run = FakeRun(sha, pytest=1)
    assert _stage(work, run, sha) == 1
    assert not run.ran(["git", "tag"])
    assert "it made stays" not in capsys.readouterr().err


def test_a_dirty_tree_stops_before_anything(checkout, capsys):
    """Fable on #609: nothing else in these tests would catch an uncommitted change."""
    work, sha = checkout
    (work / "stray.txt").write_text("x\n")
    run = FakeRun(sha)
    assert _stage(work, run, sha) == 1
    assert not run.ran(["gh"])
    assert not run.ran(["git", "tag"])


def test_a_draft_pr_stops_before_anything(checkout, capsys):
    work, sha = checkout
    run = FakeRun(sha, draft=True)
    assert _stage(work, run, sha) == 1
    assert f"`gh pr ready {PR}`" in capsys.readouterr().err
    assert not run.ran(PYTEST)


def test_head_other_than_the_release_commit_stops(checkout, capsys):
    work, sha = checkout
    other = "0" * 40
    run = FakeRun(other)
    assert _stage(work, run, other) == 1
    assert "run this in its worktree" in capsys.readouterr().err
    assert not run.ran(["gh"])


def test_a_tag_already_on_origin_stops(checkout, capsys):
    work, sha = checkout
    _git(work, "tag", TAG, sha)
    _git(work, "push", "-q", "origin", TAG)
    _git(work, "tag", "-d", TAG)
    run = FakeRun(sha)
    assert _stage(work, run, sha) == 1
    assert "already exists on origin" in capsys.readouterr().err


def test_a_failed_release_state_check_leaves_the_local_tag_for_a_rerun(checkout, capsys):
    work, sha = checkout
    assert _stage(work, FakeRun(sha, state=1), sha) == 1
    assert f"nothing was pushed; the local {TAG} it made stays" in capsys.readouterr().err
    assert _stage(work, FakeRun(sha), sha) == 0


def test_a_rehearsal_answering_another_version_fails(checkout, capsys):
    work, sha = checkout
    assert _stage(work, FakeRun(sha, reply_version="1.2.9"), sha) == 1
    assert "reports version '1.2.9'" in capsys.readouterr().err


def test_a_pr_that_moves_while_ci_is_waited_for_stops_before_tagging(checkout, capsys):
    work, sha = checkout
    run = FakeRun(sha)
    run.moved_to = "e" * 40
    assert _stage(work, run, sha) == 1
    assert "differs from --sha" in capsys.readouterr().err
    assert not run.ran(["git", "tag"])


@pytest.mark.parametrize("wait", ["inf", "nan", "-1", "soon"])
def test_a_wait_that_never_ends_is_refused(wait, capsys):
    with pytest.raises(SystemExit):
        release.build_parser().parse_args(["ci", "--sha", "a" * 40, "--wait", wait])
    assert "--wait" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("field", "value", "reason"), [("state", "CLOSED", "not OPEN"), ("base", "dev", "not main")]
)
def test_a_closed_or_retargeted_pr_is_never_tagged(checkout, capsys, field, value, reason):
    """Codex on #609: `ci --pr` reads only the draft state and head, so the full PR is read
    again just before the tag."""
    work, sha = checkout
    run = FakeRun(sha)
    setattr(run, field, value)
    assert _stage(work, run, sha) == 1
    assert reason in capsys.readouterr().err
    assert not run.ran(["git", "tag"])
