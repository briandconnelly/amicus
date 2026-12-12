"""Diff gathering before any spend, gitdiff error mapping, and the coverage fold."""

from __future__ import annotations

import subprocess

import pytest
from tests.support import fakeplugin

from amicus.orchestration import review
from amicus.orchestration.gitdiff import DiffResult, DiffSummary, InvalidUntrackedError
from amicus.request import RunSpec, meta_for
from amicus.schemas.results import Coverage


def _spec(cwd, **kw):
    base = dict(
        backend="fake",
        kind="review_changes",
        tool="amicus_review_changes",
        cwd=cwd,
        workspace_source="param",
        roots_source="client",
        host_name="H",
        timeout_seconds=10,
        scope="working_tree",
    )
    base.update(kw)
    return RunSpec(**base)


def _git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "t@t.co")
    _git(tmp_path, "config", "user.name", "t")
    (tmp_path / "m.py").write_text("a = 1\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "init")
    return tmp_path


def test_gather_returns_the_diff_and_stamps_meta(repo):
    (repo / "m.py").write_text("a = 2\n")
    spec = _spec(str(repo))
    meta = meta_for(spec)
    diff = review.gather(spec, meta, fakeplugin.make_plugin())
    assert isinstance(diff, DiffResult) and "+a = 2" in diff.text
    assert meta.context_summary is not None and meta.context_summary.files_changed == 1
    assert meta.truncated is False


def test_gather_not_run_on_a_clean_tree_and_discloses_omitted_untracked(repo):
    spec = _spec(str(repo))
    out = review.gather(spec, meta_for(spec), fakeplugin.make_plugin())
    assert isinstance(out, dict) and out["ok"] is True
    # Issue #54: no backend ran, so there is no rating to carry - `unknown`, never `low`.
    assert (out["review_status"], out["verdict"], out["confidence"]) == (
        "not_run",
        "unknown",
        "unknown",
    )
    (repo / "new.py").write_text("n = 1\n")
    out = review.gather(spec, meta_for(spec), fakeplugin.make_plugin())
    assert (
        out["review_status"] == "not_run"
        and "1 untracked" in out["summary"]
        and 'untracked="include"' in out["summary"]
    )
    out = review.gather(
        _spec(str(repo), untracked="exclude"), meta_for(spec), fakeplugin.make_plugin()
    )
    assert "name them in paths" not in out["summary"]


def test_not_run_keeps_both_diagnostics_null_because_review_status_is_the_signal(repo):
    """The documented exception to "null means measured and clean" (#52, Copilot's review
    of PR #90): no backend ran, so there is no output for either diagnostic to measure, and
    `review_status` is the machine signal. Pinned so a future site that starts emitting
    `missing_member` here, describing output that never existed, has to change the docs."""
    out = review.gather(_spec(str(repo)), meta_for(_spec(str(repo))), fakeplugin.make_plugin())
    assert out["review_status"] == "not_run"
    assert out["findings_diagnostics"] is None and out["lists_diagnostics"] is None
    assert out["findings"] == [] and out["next_steps"] == [] and out["questions"] == []


def test_not_run_discloses_the_omitted_untracked_file_as_coverage(repo):
    """#65: the omission reaches the caller as a field it can branch on, not only as prose."""
    (repo / "new.py").write_text("n = 1\n")
    spec = _spec(str(repo))
    out = review.gather(spec, meta_for(spec), fakeplugin.make_plugin())
    assert out["review_status"] == "not_run"
    assert out["coverage"] == {
        "status": "partial",
        "untracked_files_detected": 1,
        "untracked_files_included": 0,
        "untracked_files_omitted": 1,
        "omission_reasons": ["untracked_omitted"],
        "redaction": None,
    }


def _stub_gather(monkeypatch, result):
    monkeypatch.setattr(review.gitdiff, "gather_diff", lambda *a, **k: result)


def test_gather_refuses_when_the_summary_counts_files_but_the_patch_is_empty(repo, monkeypatch):
    """#682: files_changed > 0 with an empty patch and no known cause is a gather
    disagreement; it must not spend, and must not read as a clean no-change scope."""
    _stub_gather(monkeypatch, DiffResult(text="", summary=DiffSummary(files_changed=3)))
    spec = _spec(str(repo), scope="commit", commit="HEAD")
    out = review.gather(spec, meta_for(spec), fakeplugin.make_plugin())
    assert isinstance(out, dict) and out["ok"] is False
    assert out["error"]["code"] == "git_unavailable"
    assert "summary" in out["error"]["message"] and "patch" in out["error"]["message"]


def test_gather_empty_patch_with_a_known_cause_stays_not_run(repo, monkeypatch):
    truncated = DiffResult(
        text="", summary=DiffSummary(files_changed=3), truncated=True, truncation_hint="x"
    )
    withheld = DiffResult(
        text="",
        summary=DiffSummary(files_changed=1),
        redacted_paths=[".env"],
        withheld_paths=[".env"],
    )
    for known in (truncated, withheld):
        _stub_gather(monkeypatch, known)
        spec = _spec(str(repo), scope="commit", commit="HEAD")
        out = review.gather(spec, meta_for(spec), fakeplugin.make_plugin())
        assert isinstance(out, dict) and out["ok"] is True
        assert out["review_status"] == "not_run"
        assert "left no patch text" in out["summary"]


def test_gather_non_empty_patch_proceeds(repo, monkeypatch):
    ok = DiffResult(text="diff --git a/x b/x\n", summary=DiffSummary(files_changed=1))
    _stub_gather(monkeypatch, ok)
    spec = _spec(str(repo), scope="commit", commit="HEAD")
    assert review.gather(spec, meta_for(spec), fakeplugin.make_plugin()) is ok


def test_gather_maps_gitdiff_errors(repo, tmp_path_factory):
    spec = _spec(str(repo), scope="branch", base="no-such-ref")
    out = review.gather(spec, meta_for(spec), fakeplugin.make_plugin())
    assert (
        out["ok"] is False
        and out["error"]["code"] == "invalid_base"
        and out["error"]["details"]["field"] == "base"
    )
    # A directory outside `repo`: nested inside it, git would resolve the ancestor .git and
    # this would silently become an empty diff rather than exercise not_a_git_repo.
    plain = tmp_path_factory.mktemp("plain")
    out = review.gather(_spec(str(plain)), meta_for(spec), fakeplugin.make_plugin())
    assert out["error"]["code"] == "not_a_git_repo"


def test_gather_rebounds_extra_context(repo):
    spec = _spec(str(repo), extra_context="x" * 2000, max_input_bytes=1000)
    out = review.gather(spec, meta_for(spec), fakeplugin.make_plugin())
    assert out["error"]["code"] == "input_too_large" and out["error"]["limit_bytes"] == 1000


def test_gitdiff_error_invalid_untracked_never_echoes_and_redacts():
    from amicus.schemas.envelope import Meta

    out = review.gitdiff_error(
        InvalidUntrackedError("untracked must be one of [...], got 'bogus'"),
        Meta(),
        fakeplugin.make_plugin(),
    )
    assert (
        out["error"]["code"] == "invalid_arguments"
        and out["error"]["details"]["field"] == "untracked"
    )
    assert "bogus" not in str(out) and out["error"]["invalid_arguments"][0]["allowed_values"] == [
        "explicit_only",
        "include",
        "exclude",
    ]
    secret = "sk-" + "c" * 32
    out = review.gitdiff_error(
        RuntimeError(f"git failed token={secret}"), Meta(), fakeplugin.make_plugin()
    )
    assert secret not in str(out) and out["error"]["code"] == "git_unavailable"


def test_build_coverage_and_the_fold_that_reads_it():
    clean = DiffResult(text="d", summary=DiffSummary(1, 1, 0), untracked_detected=0)
    complete = review.build_coverage("working_tree", clean, focused=False)
    assert complete.model_dump() == {
        "status": "complete",
        "untracked_files_detected": 0,
        "untracked_files_included": 0,
        "untracked_files_omitted": 0,
        "omission_reasons": [],
        "redaction": None,
    }
    partial = DiffResult(
        text="d",
        summary=DiffSummary(1, 1, 0),
        untracked_detected=2,
        truncated=True,
        redacted_paths=[".env"],
        tree_changed_during_gather=True,
    )
    everything = review.build_coverage("working_tree", partial, focused=True)
    assert (everything.status, everything.untracked_files_omitted) == ("partial", 2)
    assert everything.omission_reasons == [
        "untracked_omitted",
        "tree_changed_during_gather",
        "truncated",
        "redacted",
        "focused",
    ]
    commit = review.build_coverage("commit", partial, focused=False)
    assert commit.untracked_files_detected is None and commit.omission_reasons == [
        "truncated",
        "redacted",
    ]
    # A critique with no attached scope gathered nothing, so only a focus can make it partial.
    assert review.build_coverage(None, None, focused=False).status == "complete"
    assert review.build_coverage(None, None, focused=True).omission_reasons == ["focused"]
    assert review.apply_coverage("pass", "high", "fine", complete) == ("pass", "high", "fine")
    v, c, s = review.apply_coverage("pass", "high", "fine", commit)
    assert (
        (v, c) == ("unknown", "low")
        and s.startswith(
            "Overall verdict is unknown because coverage is partial (truncated, redacted)"
        )
        and s.endswith("fine")
    )
    v, c, s = review.apply_coverage("fail", "high", "bad", commit)
    assert (v, c) == ("fail", "high") and s == (
        "Review coverage was partial (truncated, redacted). "
        "This verdict applies to the reviewed scope. bad"
    )


REASONS = ["untracked_omitted", "tree_changed_during_gather", "truncated", "redacted", "focused"]


def _coverage_with(*reasons):
    """A `Coverage` built through its validator: the two working-tree reasons need the
    untracked counts, and `untracked_omitted` needs an omitted file."""
    working_tree = {"untracked_omitted", "tree_changed_during_gather"} & set(reasons)
    counts = {}
    if working_tree:
        omitted = 1 if "untracked_omitted" in reasons else 0
        counts = dict(
            untracked_files_detected=1,
            untracked_files_included=1 - omitted,
            untracked_files_omitted=omitted,
        )
    return Coverage(
        status="partial" if reasons else "complete", omission_reasons=list(reasons), **counts
    )


@pytest.mark.parametrize("verdict", ["concerns", "fail"])
@pytest.mark.parametrize("reason", REASONS)
def test_a_negative_verdict_over_partial_coverage_keeps_its_verdict_and_says_so(verdict, reason):
    coverage = _coverage_with(reason)
    assert coverage.omission_reasons == [reason]
    assert review.apply_coverage(verdict, "high", "bad", coverage) == (
        verdict,
        "high",
        f"Review coverage was partial ({reason}). This verdict applies to the reviewed scope. bad",
    )


def test_the_caveat_joins_reasons_in_their_fixed_order():
    coverage = _coverage_with("truncated", "redacted")
    assert review.apply_coverage("fail", "low", "bad", coverage)[2].startswith(
        "Review coverage was partial (truncated, redacted). "
    )


@pytest.mark.parametrize("verdict", ["pass", "concerns", "fail", "unknown"])
def test_complete_coverage_changes_nothing(verdict):
    assert review.apply_coverage(verdict, "high", "s", _coverage_with()) == (verdict, "high", "s")


def test_a_model_unknown_over_partial_coverage_is_left_alone():
    assert review.apply_coverage("unknown", "low", "s", _coverage_with("truncated")) == (
        "unknown",
        "low",
        "s",
    )


def test_build_coverage_breaks_redaction_down_only_from_what_the_split_fields_saw():
    split = DiffResult(
        text="d",
        summary=DiffSummary(2, 1, 0),
        untracked_detected=0,
        redacted_paths=[".env", "a.py"],
        withheld_paths=[".env"],
        masked_paths=["a.py"],
        inline_masks=2,
    )
    cov = review.build_coverage("working_tree", split, focused=False)
    assert cov.omission_reasons == ["redacted"] and cov.redaction is not None
    assert cov.redaction.model_dump() == {
        "withheld_paths": [".env"],
        "masked_paths": ["a.py"],
        "inline_masks": 2,
    }
    # Redaction that fell wholly past the byte cap: the reason stands, no breakdown is invented.
    capped = DiffResult(
        text="d",
        summary=DiffSummary(1, 1, 0),
        untracked_detected=0,
        truncated=True,
        redacted_paths=[".env"],
    )
    cov = review.build_coverage("working_tree", capped, focused=False)
    assert cov.omission_reasons == ["truncated", "redacted"] and cov.redaction is None


def test_gitdiff_error_maps_a_vanished_workspace_to_its_source_token():
    """#248: the token names the source that supplied the directory, and the code carries
    no repair (ADR 0021)."""
    from amicus.orchestration.gitdiff import WorkspaceMissingError
    from amicus.schemas.envelope import Meta

    for source, reason in (("roots", "root_not_a_directory"), ("param", "not_a_directory")):
        out = review.gitdiff_error(
            WorkspaceMissingError("gone"), Meta(workspace_source=source), fakeplugin.make_plugin()
        )
        assert out["error"]["code"] == "invalid_workspace_root"
        assert out["error"]["details"]["reason"] == reason
        assert out["error"]["details"]["field"] == "workspace_root"
        assert "repair" not in out["error"]
