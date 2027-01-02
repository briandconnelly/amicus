"""DirectSite and WorktreeSite: the amicus-wt- policy, aliases, capture, teardown."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from tests.support import fakeplugin

from amicus.orchestration import isolation
from amicus.request import RunSpec
from amicus.sdk.backend.contract import IsolationPolicy


def _git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "t@t.co")
    _git(tmp_path, "config", "user.name", "t")
    (tmp_path / "a.py").write_text("x = 1\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "init")
    return tmp_path


def _spec(kind, cwd):
    return RunSpec(
        backend="fake",
        kind=kind,
        tool="amicus_consult",
        cwd=cwd,
        workspace_source="param",
        roots_source="client",
        host_name="H",
        timeout_seconds=10,
    )


def test_direct_site_is_a_passthrough(tmp_path):
    with isolation.DirectSite(str(tmp_path)) as site:
        assert site.cwd == str(tmp_path) and site.aliases == () and site.security_warnings == ()
        assert site.capture_diff() is None


def test_worktree_site_creates_captures_and_tears_down(repo):
    parents: list[str] = []
    with isolation.WorktreeSite(str(repo), git_timeout=30, on_parent=parents.append) as site:
        assert site.cwd != str(repo) and Path(site.cwd).is_dir()
        assert Path(parents[0]).name.startswith(isolation.WORKTREE_PREFIX)
        assert site.aliases and all(a.startswith(("/", "file://")) for a in site.aliases)
        Path(site.cwd, "a.py").write_text("x = 2\n")
        diff = site.capture_diff()
        assert diff and "+x = 2" in diff.diff
        wt_path = site.cwd
    assert not Path(wt_path).exists() and not Path(parents[0]).exists()
    assert (repo / "a.py").read_text() == "x = 1\n"


def test_worktree_site_warns_when_new_ignore_rules_hide_paths(repo):
    # #622: a .gitignore the delegate adds keeps new files out of the diff; say so.
    with isolation.WorktreeSite(str(repo), git_timeout=30) as site:
        assert site.security_warnings == ()
        Path(site.cwd, ".gitignore").write_text("hidden.py\n")
        Path(site.cwd, "hidden.py").write_text("h = 1\n")
        diff = site.capture_diff()
        assert diff and ".gitignore" in diff.diff and "hidden.py\n" in diff.diff
        assert site.security_warnings == (isolation.hidden_paths_warning(1),)
        site.capture_diff()  # a second capture does not repeat the warning
        assert len(site.security_warnings) == 1


def test_hidden_paths_warning_counts():
    assert "1 new path " in isolation.hidden_paths_warning(1)
    assert "2 new paths " in isolation.hidden_paths_warning(2)


def test_worktree_site_maps_git_failures_to_site_errors(tmp_path):
    with (
        pytest.raises(isolation.SiteError) as exc,
        isolation.WorktreeSite(str(tmp_path), git_timeout=30),
    ):
        pass  # pragma: no cover
    assert exc.value.code == "not_a_git_repo" and exc.value.field == "workspace_root"
    empty = tmp_path / "empty"
    empty.mkdir()
    _git(empty, "init", "-q")
    with (
        pytest.raises(isolation.SiteError) as exc2,
        isolation.WorktreeSite(str(empty), git_timeout=30),
    ):
        pass  # pragma: no cover
    assert exc2.value.code == "worktree_error"


def test_select_site_by_kind_and_policy(tmp_path):
    plugin = fakeplugin.make_plugin()
    assert isinstance(
        isolation.select_site(_spec("consult", str(tmp_path)), plugin), isolation.DirectSite
    )
    assert isinstance(
        isolation.select_site(_spec("delegate", str(tmp_path)), plugin), isolation.WorktreeSite
    )
    import dataclasses

    all_tiers = fakeplugin.make_plugin(
        contract=dataclasses.replace(
            fakeplugin.make_contract(), isolation_policy=IsolationPolicy.WORKTREE_ALL_TIERS
        )
    )
    # Non-repo consult under WORKTREE_ALL_TIERS now runs in an EmptyDirSite (Task 6, ADR
    # 0009), not a WorktreeSite: see test_select_site_uses_the_empty_dir_only_... below.
    assert isinstance(
        isolation.select_site(_spec("consult", str(tmp_path)), all_tiers), isolation.EmptyDirSite
    )


def test_worktree_config_is_orchestration_policy():
    assert isolation.WORKTREE_CONFIG.prefix == "amicus-wt-"
    assert (isolation.WORKTREE_CONFIG.identity_name, isolation.WORKTREE_CONFIG.identity_email) == (
        "amicus",
        "amicus@local",
    )


def test_empty_dir_site_is_isolated_warned_and_torn_down():
    recorded: list[str] = []
    with isolation.EmptyDirSite(on_parent=recorded.append) as site:
        assert Path(site.cwd).is_dir() and Path(site.cwd).name.startswith(isolation.WORKTREE_PREFIX)
        assert recorded == [site.cwd]
        assert site.security_warnings == (isolation.NO_REPO_WARNING,)
        assert site.aliases and site.capture_diff() is None
        Path(site.cwd, "scratch.txt").write_text("x")
        cwd = site.cwd
    assert not Path(cwd).exists()


def test_select_site_passes_on_parent_to_empty_dir_and_refuses_vanished_workspace(tmp_path):
    import dataclasses

    from amicus.orchestration import worktree

    all_tiers = fakeplugin.make_plugin(
        contract=dataclasses.replace(
            fakeplugin.make_contract(), isolation_policy=IsolationPolicy.WORKTREE_ALL_TIERS
        )
    )
    recorded: list[str] = []
    site = isolation.select_site(
        _spec("adversarial_review", str(tmp_path)), all_tiers, on_parent=recorded.append
    )
    assert isinstance(site, isolation.EmptyDirSite)
    with site:
        assert recorded == [site.cwd]

    missing = tmp_path / "vanished"
    assert worktree.is_git_repo(str(missing), timeout=5) is False
    with pytest.raises(isolation.SiteError) as exc_info:
        isolation.select_site(_spec("adversarial_review", str(missing)), all_tiers)
    assert exc_info.value.code == "invalid_workspace_root"
    assert exc_info.value.field == "workspace_root"
    assert exc_info.value.vanished is True


def test_empty_dir_site_cleans_up_if_on_parent_fails():
    seen: list[Path] = []

    def boom(path: str) -> None:
        seen.append(Path(path))
        raise RuntimeError("cleanup registration failed")

    with (
        pytest.raises(RuntimeError, match="cleanup registration failed"),
        isolation.EmptyDirSite(on_parent=boom),
    ):
        pass  # pragma: no cover
    assert len(seen) == 1 and not seen[0].exists()


def test_select_site_uses_the_empty_dir_only_for_a_non_repo_consult_under_all_tiers(
    tmp_path_factory, repo
):
    import dataclasses

    # `repo` git-inits `tmp_path` in place and returns it, so a non-repo directory for this
    # test has to live outside that tree entirely (a subdirectory would still resolve to the
    # same repository, since git discovery walks upward) — a fresh tmp_path_factory dir.
    non_repo = tmp_path_factory.mktemp("non_repo")

    all_tiers = fakeplugin.make_plugin(
        contract=dataclasses.replace(
            fakeplugin.make_contract(), isolation_policy=IsolationPolicy.WORKTREE_ALL_TIERS
        )
    )
    assert isinstance(
        isolation.select_site(_spec("consult", str(non_repo)), all_tiers), isolation.EmptyDirSite
    )
    assert isinstance(
        isolation.select_site(_spec("consult", str(repo)), all_tiers), isolation.WorktreeSite
    )
    assert isinstance(
        isolation.select_site(_spec("review_changes", str(non_repo)), all_tiers),
        isolation.WorktreeSite,
    )
    assert isinstance(
        isolation.select_site(_spec("delegate", str(non_repo)), all_tiers), isolation.WorktreeSite
    )
    sandboxed = fakeplugin.make_plugin()
    assert isinstance(
        isolation.select_site(_spec("consult", str(non_repo)), sandboxed), isolation.DirectSite
    )


def test_worktree_site_names_a_repo_that_vanished_before_the_worker_ran(tmp_path):
    """#248 (Copilot on #255): a delegate job's repo can pass the preflight and be deleted
    before the worker creates its worktree; create() then raises a raw FileNotFoundError,
    which the worker stored as internal_error. It is invalid_workspace_root instead."""
    with (
        pytest.raises(isolation.SiteError) as exc,
        isolation.WorktreeSite(str(tmp_path / "gone"), git_timeout=30),
    ):
        pass  # pragma: no cover
    assert exc.value.code == "invalid_workspace_root" and exc.value.field == "workspace_root"
    assert exc.value.vanished is True


def test_a_vanished_site_error_carries_the_reason_of_its_source():
    from amicus.orchestration import run as run_mod
    from amicus.schemas.envelope import Meta

    plugin = fakeplugin.make_plugin(features=frozenset({"delegate"}))
    err = isolation.SiteError(
        "invalid_workspace_root", "gone", field="workspace_root", vanished=True
    )
    for source, reason in (
        ("roots", "root_not_a_directory"),
        ("param", "not_a_directory"),
        ("cwd", "cwd_gone"),
    ):
        out = run_mod._site_error(err, Meta(workspace_source=source), plugin)["error"]
        assert out["code"] == "invalid_workspace_root"
        assert out["details"]["field"] == "workspace_root"
        assert out["details"]["reason"] == reason, source
    # A site error that is not a vanished workspace carries no reason.
    plain = isolation.SiteError("not_a_git_repo", "x", field="workspace_root")
    out = run_mod._site_error(plain, Meta(workspace_source="roots"), plugin)["error"]
    assert "reason" not in out["details"]


def test_worktree_site_maps_a_non_utf8_capture_to_a_site_error(repo):
    # #632: a delegate's non-UTF-8 change is a structured worktree_error, not a crash.
    with isolation.WorktreeSite(str(repo), git_timeout=30) as site:
        (Path(site.cwd) / "a.py").write_bytes(b"x = '\xe9'\n")
        with pytest.raises(isolation.SiteError) as ei:
            site.capture_diff()
    assert ei.value.code == "worktree_error"
    assert "not valid UTF-8" in str(ei.value)
