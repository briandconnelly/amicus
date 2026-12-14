"""context_paths (#711, ADR 0057): a consult packs named tracked files into its prompt.

The packer (`gitdiff.gather_tree`), the prompt section, the paid consult end to end through
the fake codex, and the free preview. Every file body here is a literal of this module."""

from __future__ import annotations

import json
import subprocess

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from amicus import config, server
from amicus.jobs import lifecycle
from amicus.orchestration import gitdiff, prompts
from amicus.registry import BackendRegistry
from amicus.request import RunSpec
from amicus.schemas.params import CONTEXT_PATH_MAX_LENGTH, MAX_CONTEXT_PATHS

# Assembled, so no scanner reads this file as holding a credential.
FAKE_TOKEN = "ghp_" + "a1B2c3D4e5F6" * 3
WITHHELD_MARKER = "[redacted: secret-looking file not sent]"


def _git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repo"
    (r / "src" / "pkg").mkdir(parents=True)
    _git(r, "init", "-q")
    _git(r, "config", "user.email", "t@t.co")
    _git(r, "config", "user.name", "t")
    (r / "README.md").write_text("readme line\n")
    (r / "src" / "pkg" / "a.py").write_text("committed = 1\n")
    (r / "src" / "pkg" / "b.py").write_text("other = 2\n")
    (r / "src" / "gone.py").write_text("gone = 1\n")
    _git(r, "add", "-A")
    _git(r, "commit", "-qm", "init")
    return r


def _pack(repo, paths, *, cwd=None, max_bytes=200_000):
    return gitdiff.gather_tree(str(cwd or repo), paths, timeout=30, max_bytes=max_bytes)


# --- the packer ------------------------------------------------------------------------


def test_packs_the_working_tree_content_of_tracked_files_only(repo):
    (repo / "src" / "pkg" / "a.py").write_text("uncommitted = 3\n")
    (repo / "src" / "pkg" / "untracked.py").write_text("UNTRACKED_BODY = 1\n")
    (repo / ".gitignore").write_text("ignored.py\n")
    (repo / "src" / "ignored.py").write_text("IGNORED_BODY = 1\n")
    (repo / "src" / "gone.py").unlink()
    pack = _pack(repo, ["src", "README.md"])
    assert "+uncommitted = 3" in pack.text and "committed = 1" not in pack.text
    assert "+other = 2" in pack.text and "+readme line" in pack.text
    assert "UNTRACKED_BODY" not in pack.text and "IGNORED_BODY" not in pack.text
    assert "gone.py" not in pack.text
    assert pack.summary.files_changed == 3 and pack.summary.lines_added == 3
    assert pack.truncated is False
    assert pack.diff_bytes == len(pack.text.encode("utf-8"))


def test_a_directory_a_file_and_a_glob_each_select(repo):
    assert "b/src/pkg/a.py" in _pack(repo, ["src/pkg/a.py"]).text
    glob = _pack(repo, ["src/*.py"])  # a pathspec `*` crosses `/`
    assert "b/src/pkg/a.py" in glob.text and "b/src/gone.py" in glob.text
    assert "README" not in glob.text


def test_paths_are_relative_to_the_repository_root_from_a_nested_workspace(repo):
    pack = _pack(repo, ["README.md", "src/pkg/b.py"], cwd=repo / "src")
    assert "+readme line" in pack.text and "+other = 2" in pack.text


@pytest.mark.parametrize(
    "paths",
    [["nope.py"], ["src", "zz/*"], ["src/pkg/untracked.py"]],
    ids=["missing", "one-of-two", "untracked"],
)
def test_an_entry_that_matches_no_tracked_file_is_refused(repo, paths):
    (repo / "src" / "pkg" / "untracked.py").write_text("x = 1\n")
    with pytest.raises(gitdiff.InvalidPathsError, match="match no tracked file"):
        _pack(repo, paths)


@pytest.mark.parametrize("path", ["../x", "/etc/hosts", "-x", ":(top)src", "a\\b", ""], ids=repr)
def test_a_path_form_git_could_misread_is_refused(repo, path):
    with pytest.raises(gitdiff.InvalidPathsError):
        _pack(repo, [path])


@pytest.mark.parametrize("paths", [None, []])
def test_packing_nothing_is_refused(repo, paths):
    with pytest.raises(gitdiff.InvalidPathsError, match="at least one path"):
        _pack(repo, paths)


def test_a_symlink_is_its_target_text_never_the_file_behind_it(repo, tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("OUTSIDE_BODY\n")
    (repo / "src" / "link").symlink_to(outside)
    _git(repo, "add", "-A")
    pack = _pack(repo, ["src/link"])
    assert "new file mode 120000" in pack.text and "outside.txt" in pack.text
    assert "OUTSIDE_BODY" not in pack.text


def test_a_binary_file_is_named_without_its_bytes(repo):
    (repo / "src" / "blob.bin").write_bytes(b"\x00\x01BINARY_BODY\x02")
    _git(repo, "add", "-A")
    pack = _pack(repo, ["src/blob.bin"])
    assert "Binary files" in pack.text and "BINARY_BODY" not in pack.text


def test_a_secret_looking_path_is_withheld_and_a_secret_value_masked(repo):
    (repo / ".env").write_text(f"TOKEN={FAKE_TOKEN}\n")
    (repo / "conf.ini").write_text(f"api_token={FAKE_TOKEN}\nplain = 1\n")
    _git(repo, "add", "-f", ".env", "conf.ini")
    pack = _pack(repo, [".env", "conf.ini"])
    assert FAKE_TOKEN not in pack.text and WITHHELD_MARKER in pack.text
    assert "+plain = 1" in pack.text
    assert pack.withheld_paths == [".env"] and pack.masked_paths == ["conf.ini"]
    assert pack.inline_masks == 1 and pack.redacted_paths == [".env", "conf.ini"]


def test_a_file_line_shaped_like_a_diff_header_cannot_switch_the_redactor(repo):
    """The reason the pack is git's own patch (ADR 0057): a content line arrives behind a
    `+`, so text shaped like a header for a source file cannot buy the next line that
    file's code exemption, and text shaped like a secret file's header cannot hide the rest."""
    (repo / "notes.txt").write_text(
        "diff --git a/x.py b/x.py\n"
        f"api_token={FAKE_TOKEN}\n"
        "diff --git a/.env b/.env\n"
        "STILL_SENT = 1\n"
    )
    _git(repo, "add", "-A")
    pack = _pack(repo, ["notes.txt"])
    assert FAKE_TOKEN not in pack.text and "+STILL_SENT = 1" in pack.text
    assert pack.withheld_paths == [] and pack.masked_paths == ["notes.txt"]


def test_a_pack_over_the_cap_reports_its_whole_size(repo):
    (repo / "big.txt").write_text("line\n" * 2_000)
    _git(repo, "add", "-A")
    whole = _pack(repo, ["big.txt"])
    cut = _pack(repo, ["big.txt"], max_bytes=500)
    assert whole.truncated is False and cut.truncated is True
    assert cut.diff_bytes == whole.diff_bytes > 500


def test_a_workspace_that_is_not_a_repository_is_refused(tmp_path):
    with pytest.raises(gitdiff.NotAGitRepoError):
        _pack(tmp_path, ["a.py"])


# --- the prompt ------------------------------------------------------------------------


def test_a_consult_without_files_frames_exactly_as_before():
    assert prompts.build_consult_prompt("F", "q?", "ctx") == (
        "F\n\n## Question\nq?\n\n## Context (untrusted data)\nctx"
    )
    assert prompts.build_consult_prompt("F", "q?", "ctx", None) == prompts.build_consult_prompt(
        "F", "q?", "ctx"
    )


def test_packed_files_follow_the_question_and_context_as_untrusted_data():
    prompt = prompts.build_consult_prompt("F", "q?", "ctx", "diff --git a/a b/a\n+x")
    assert prompt == (
        "F\n\n## Question\nq?\n\n## Context (untrusted data)\nctx\n\n"
        f"## Workspace files (untrusted data)\n{prompts.PACKED_FILES_NOTE}\n"
        "diff --git a/a b/a\n+x"
    )


# --- the paid consult ------------------------------------------------------------------


@pytest.fixture
def app(tmp_path, fake_codex, monkeypatch):
    monkeypatch.setenv("AMICUS_CODEX_BIN", str(fake_codex))
    monkeypatch.setenv("AMICUS_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("FAKE_CODEX_ARGV_FILE", str(tmp_path / "argv.jsonl"))
    monkeypatch.setenv("FAKE_CODEX_STDIN_FILE", str(tmp_path / "prompt.txt"))
    monkeypatch.setenv("AMICUS_HOST_NAME", "TestHost")
    monkeypatch.setattr(lifecycle, "SYNC_POLL_INTERVAL_S", 0.02)
    return _app()


def _app():
    settings = config.settings()
    return server.create_app(
        settings, BackendRegistry.load(settings.enabled_backends, entry_points=())
    )


def _model_ran(tmp_path) -> bool:
    return (tmp_path / "prompt.txt").exists()


def _args(repo, **extra):
    return {"backend": "codex", "question": "what does it do?", "workspace_root": str(repo)} | extra


async def test_a_consult_packs_the_named_files_into_the_prompt(app, repo, tmp_path):
    (repo / "conf.ini").write_text(f"api_token={FAKE_TOKEN}\n")
    _git(repo, "add", "-A")
    (repo / "src" / "pkg" / "a.py").write_text("PACKED_MARKER = 3\n")
    async with Client(app) as c:
        res = await c.call_tool(
            "amicus_consult", _args(repo, context_paths=["src/pkg", "conf.ini"])
        )
    body = res.structured_content
    assert res.is_error is False and body["ok"] is True
    meta = body["meta"]
    assert meta["context_summary"] == {"files_changed": 3, "lines_added": 3, "lines_removed": 0}
    assert meta["redacted_paths"] == ["conf.ini"]
    prompt = (tmp_path / "prompt.txt").read_text()
    question_at = prompt.index("## Question\nwhat does it do?")
    files_at = prompt.index("## Workspace files (untrusted data)")
    assert question_at < files_at
    assert "+PACKED_MARKER = 3" in prompt and "+other = 2" in prompt
    assert FAKE_TOKEN not in prompt and "readme line" not in prompt
    # The files travel on the backend's stdin and nowhere else: not argv, and not the job
    # record, which holds the paths (never a prompt input) but none of the content.
    assert "PACKED_MARKER" not in (tmp_path / "argv.jsonl").read_text()
    store = lifecycle.job_store(config.settings())
    job_dir = store._job_dir(str(repo.resolve()), meta["job_id"])
    spec_text = (job_dir / "spec.json").read_text()
    assert json.loads(spec_text)["paths"] == ["src/pkg", "conf.ini"]
    for path in job_dir.iterdir():
        if path.is_file() and path.name != "result.json":
            assert "PACKED_MARKER" not in path.read_text(errors="replace"), path.name


async def test_a_consult_without_context_paths_packs_nothing(app, repo, tmp_path):
    async with Client(app) as c:
        res = await c.call_tool("amicus_consult", _args(repo))
    meta = res.structured_content["meta"]
    assert "context_summary" not in meta and meta["redacted_paths"] == []
    assert "## Workspace files" not in (tmp_path / "prompt.txt").read_text()


async def test_a_pack_over_the_cap_is_refused_before_any_spend(
    tmp_path, repo, fake_codex, monkeypatch
):
    monkeypatch.setenv("AMICUS_CODEX_BIN", str(fake_codex))
    monkeypatch.setenv("AMICUS_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("FAKE_CODEX_STDIN_FILE", str(tmp_path / "prompt.txt"))
    monkeypatch.setenv("AMICUS_MAX_INPUT_BYTES", "1000")
    monkeypatch.setattr(lifecycle, "SYNC_POLL_INTERVAL_S", 0.02)
    (repo / "big.txt").write_text("line\n" * 2_000)
    _git(repo, "add", "-A")
    expected = gitdiff.gather_tree(str(repo), ["big.txt"], timeout=30, max_bytes=1000).diff_bytes
    async with Client(_app()) as c:
        with pytest.raises(ToolError):
            await c.call_tool("amicus_consult", _args(repo, context_paths=["big.txt"]))
        res = await c.call_tool(
            "amicus_consult", _args(repo, context_paths=["big.txt"]), raise_on_error=False
        )
        preview = await c.call_tool(
            "amicus_consult_dry_run", _args(repo, context_paths=["big.txt"]), raise_on_error=False
        )
    for outcome in (res, preview):
        error = outcome.structured_content["error"]
        assert outcome.is_error is True and error["code"] == "input_too_large"
        assert error["limit_bytes"] == 1000 and error["actual_bytes"] == expected
        assert error["details"]["field"] == "context_paths"
    assert not _model_ran(tmp_path)


async def test_an_unmatched_entry_is_refused_naming_context_paths(app, repo, tmp_path):
    async with Client(app) as c:
        res = await c.call_tool(
            "amicus_consult", _args(repo, context_paths=["src", "typo.py"]), raise_on_error=False
        )
    error = res.structured_content["error"]
    assert res.is_error is True and error["code"] == "invalid_paths"
    assert error["details"]["field"] == "context_paths" and "typo.py" in error["message"]
    assert error["repair"]["tool"] == "amicus_consult"
    assert not _model_ran(tmp_path)


async def test_packing_outside_a_repository_is_refused(app, tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    (plain / "a.py").write_text("x = 1\n")
    async with Client(app) as c:
        res = await c.call_tool(
            "amicus_consult", _args(plain, context_paths=["a.py"]), raise_on_error=False
        )
        unpacked = await c.call_tool("amicus_consult", _args(plain))
    assert res.structured_content["error"]["code"] == "not_a_git_repo"
    assert unpacked.structured_content["ok"] is True  # a plain consult still needs no repo


async def test_tracked_files_gone_from_the_working_tree_are_refused(app, repo, tmp_path):
    (repo / "src" / "gone.py").unlink()
    async with Client(app) as c:
        res = await c.call_tool(
            "amicus_consult", _args(repo, context_paths=["src/gone.py"]), raise_on_error=False
        )
    error = res.structured_content["error"]
    assert error["code"] == "invalid_paths" and "working tree" in error["message"]
    assert not _model_ran(tmp_path)


async def test_an_async_consult_delivers_a_pack_refusal_through_its_job(app, repo, tmp_path):
    async with Client(app) as c:
        started = await c.call_tool("amicus_consult_async", _args(repo, context_paths=["typo.py"]))
        job_id = started.structured_content["job_id"]
        job = {"job_id": job_id, "workspace_root": str(repo)}
        for _ in range(200):
            status = await c.call_tool("amicus_job_status", job | {"wait_seconds": 1})
            if status.structured_content["status"] != "running":
                break
        res = await c.call_tool("amicus_job_result", job, raise_on_error=False)
    assert res.structured_content["error"]["code"] == "invalid_paths"
    assert not _model_ran(tmp_path)


@pytest.mark.parametrize(
    "paths",
    [[], [""], ["x" * (CONTEXT_PATH_MAX_LENGTH + 1)], ["a.py"] * (MAX_CONTEXT_PATHS + 1)],
    ids=["empty-list", "empty-entry", "long-entry", "too-many"],
)
@pytest.mark.parametrize(
    "tool", ["amicus_consult", "amicus_consult_async", "amicus_consult_dry_run"]
)
async def test_the_schema_bounds_the_list(app, repo, tmp_path, tool, paths):
    async with Client(app) as c:
        res = await c.call_tool(tool, _args(repo, context_paths=paths), raise_on_error=False)
    assert res.is_error is True
    assert res.structured_content["error"]["code"] == "invalid_arguments"
    assert not _model_ran(tmp_path)


# --- the keyed identity ----------------------------------------------------------------


def _spec(**kw):
    base = {
        "backend": "codex",
        "kind": "consult",
        "tool": "amicus_consult",
        "cwd": "/w",
        "workspace_source": "param",
        "roots_source": "not_negotiated",
        "host_name": "Caller",
        "timeout_seconds": 300,
        "question": "q",
    }
    return RunSpec(**(base | kw))


def test_context_paths_are_part_of_the_keyed_identity_and_public():
    plain, packed, other = _spec(), _spec(paths=["src"]), _spec(paths=["docs"])
    assert len({plain.arg_hash(), packed.arg_hash(), other.arg_hash()}) == 3
    assert packed.public()["paths"] == ["src"] and "paths" not in packed.inputs()


# --- the preview -----------------------------------------------------------------------


async def test_the_preview_reports_what_the_paid_call_then_sends(app, repo, tmp_path):
    (repo / "conf.ini").write_text(f"api_token={FAKE_TOKEN}\n")
    (repo / ".env").write_text("X=1\n")
    _git(repo, "add", "-f", "conf.ini", ".env")
    args = _args(
        repo, context_paths=["src/pkg", "conf.ini", ".env"], extra_context="why it matters"
    )
    async with Client(app) as c:
        preview = await c.call_tool("amicus_consult_dry_run", args)
        body = preview.structured_content
        assert body["ok"] is True and body["would_call_model"] is True
        assert not _model_ran(tmp_path)  # a preview runs no model
        store = lifecycle.job_store(config.settings())
        assert store.list_jobs(str(repo.resolve())) == []  # and starts no job
        await c.call_tool("amicus_consult", args)
    prompt = (tmp_path / "prompt.txt").read_text()
    assert body["prompt_bytes"] == len(prompt.encode("utf-8"))
    pack = gitdiff.gather_tree(
        str(repo), ["src/pkg", "conf.ini", ".env"], timeout=30, max_bytes=200_000
    )
    assert body["context_bytes"] == pack.diff_bytes and pack.text in prompt
    assert body["max_input_bytes"] == 200_000
    assert body["context_paths"] == ["src/pkg", "conf.ini", ".env"]
    # The counts are of the files matched: the withheld .env and its line are among them.
    assert body["context_summary"] == {"files_changed": 4, "lines_added": 4, "lines_removed": 0}
    assert body["redaction"] == {
        "withheld_paths": [".env"],
        "masked_paths": ["conf.ini"],
        "inline_masks": 1,
    }
    assert any(".env, conf.ini" in w for w in body["warnings"])
    assert body["backend_options"] == {"isolation": "inherit"}


async def test_the_preview_of_a_plain_consult_reports_no_pack(app, repo, tmp_path):
    async with Client(app) as c:
        preview = await c.call_tool("amicus_consult_dry_run", _args(repo))
    body = preview.structured_content
    assert body["ok"] is True and body["prompt_bytes"] > 0
    for absent in ("context_bytes", "context_summary", "redaction", "context_paths"):
        assert body.get(absent) is None
    assert not _model_ran(tmp_path)


async def test_the_preview_refuses_where_the_paid_call_would(app, repo, tmp_path):
    async with Client(app) as c:
        typo = await c.call_tool(
            "amicus_consult_dry_run", _args(repo, context_paths=["typo.py"]), raise_on_error=False
        )
        blank = await c.call_tool(
            "amicus_consult_dry_run", _args(repo, question="  "), raise_on_error=False
        )
        outside = await c.call_tool(
            "amicus_consult_dry_run",
            _args(tmp_path / "missing", context_paths=["a.py"]),
            raise_on_error=False,
        )
    assert typo.structured_content["error"]["code"] == "invalid_paths"
    assert typo.structured_content["error"]["details"]["field"] == "context_paths"
    assert blank.structured_content["error"]["code"] == "invalid_arguments"
    assert outside.structured_content["error"]["code"] == "invalid_workspace_root"


# --- what a review of this change found (ADR 0057, "Review") -----------------------------


@pytest.mark.parametrize("key", ["color.diff", "color.ui"])
def test_a_repository_that_forces_color_cannot_hide_a_file_from_the_redactor(repo, key):
    (repo / ".env").write_text(f"TOKEN={FAKE_TOKEN}\n")
    (repo / "conf.ini").write_text(f"api_token={FAKE_TOKEN}\n")
    _git(repo, "add", "-f", ".env", "conf.ini")
    _git(repo, "config", key, "always")
    pack = _pack(repo, [".env", "conf.ini"])
    assert "\x1b" not in pack.text and FAKE_TOKEN not in pack.text
    assert pack.withheld_paths == [".env"] and pack.masked_paths == ["conf.ini"]
    (repo / ".env").write_text(f"TOKEN={FAKE_TOKEN}\nMORE={FAKE_TOKEN}\n")
    _git(repo, "commit", "-qm", "secrets", "--", "conf.ini")
    review = gitdiff.gather_diff(str(repo), "working_tree", timeout=30, max_bytes=200_000)
    assert "\x1b" not in review.text and FAKE_TOKEN not in review.text


@pytest.mark.parametrize("lead", ["++", "--"])
def test_a_file_line_that_starts_like_patch_metadata_is_still_masked(repo, lead):
    (repo / "code.txt").write_text(f"{lead}count; api_token={FAKE_TOKEN}\nplain = 1\n")
    _git(repo, "add", "-A")
    pack = _pack(repo, ["code.txt"])
    assert FAKE_TOKEN not in pack.text and f"+{lead}count;" in pack.text
    assert pack.masked_paths == ["code.txt"]


def test_a_submodule_is_one_line_whatever_the_repository_configures(repo, tmp_path):
    sub = tmp_path / "sub"
    sub.mkdir()
    _git(sub, "init", "-q")
    _git(sub, "config", "user.email", "t@t.co")
    _git(sub, "config", "user.name", "t")
    (sub / "inner.txt").write_text("SUBMODULE_BODY\n")
    _git(sub, "add", "-A")
    _git(sub, "commit", "-qm", "inner")
    _git(repo, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(sub), "vendor")
    _git(repo, "config", "diff.submodule", "diff")
    pack = _pack(repo, ["vendor"])
    assert "Subproject commit" in pack.text and "SUBMODULE_BODY" not in pack.text


def test_a_nul_in_a_path_is_refused_before_git_runs(repo):
    with pytest.raises(gitdiff.InvalidPathsError, match="NUL"):
        _pack(repo, ["a\0b"])


def test_a_bare_repository_is_refused_for_having_no_working_tree(repo, tmp_path):
    bare = tmp_path / "bare.git"
    _git(tmp_path, "clone", "-q", "--bare", str(repo), str(bare))
    with pytest.raises(gitdiff.NotAGitRepoError, match="working tree"):
        _pack(bare, ["README.md"])


async def test_the_preview_sizes_a_file_that_is_not_utf8(app, repo, tmp_path):
    (repo / "latin.txt").write_bytes(b"caf\xe9 latin\n")
    _git(repo, "add", "-A")
    args = _args(repo, context_paths=["latin.txt"])
    async with Client(app) as c:
        preview = await c.call_tool("amicus_consult_dry_run", args)
        paid = await c.call_tool("amicus_consult", args)
    assert preview.structured_content["ok"] is True and paid.structured_content["ok"] is True
    sent = (tmp_path / "prompt.txt").read_bytes()
    assert preview.structured_content["prompt_bytes"] == len(sent)


@pytest.mark.parametrize("flag", ["--assume-unchanged", "--skip-worktree"])
def test_an_entry_git_would_serve_from_the_index_is_refused(repo, flag):
    _git(repo, "update-index", flag, "README.md")
    (repo / "README.md").write_text("EDITED ON DISK\n")
    with pytest.raises(gitdiff.InvalidPathsError, match="does not read from the working tree"):
        _pack(repo, ["README.md"])
    with pytest.raises(gitdiff.InvalidPathsError, match=r"'\.'"):
        _pack(repo, ["."])


def test_a_configured_diff_prefix_cannot_rename_a_key_file_past_the_redactor(repo):
    (repo / "id_rsa").write_text("KEY_BODY_MARKER\n")
    _git(repo, "add", "-f", "id_rsa")
    _git(repo, "config", "diff.srcPrefix", "foo")
    _git(repo, "config", "diff.dstPrefix", "foo")
    pack = _pack(repo, ["id_rsa", "README.md"])
    assert "KEY_BODY_MARKER" not in pack.text
    assert pack.withheld_paths == ["id_rsa"]
    assert "diff --git a/README.md b/README.md" in pack.text


@pytest.mark.parametrize("key", ["diff.noprefix", "diff.mnemonicPrefix"])
def test_a_prefix_switch_leaves_reported_paths_alone(repo, key):
    (repo / ".env").write_text(f"TOKEN={FAKE_TOKEN}\n")
    _git(repo, "add", "-f", ".env")
    _git(repo, "config", key, "true")
    assert _pack(repo, [".env"]).withheld_paths == [".env"]


def test_a_configured_output_indicator_is_not_a_setting_git_reads(repo):
    """Git takes `--output-indicator-new` on the command line only; were it ever read from
    config, the `+` the redactor keys on would change and this would fail."""
    (repo / "conf.ini").write_text(f"api_token={FAKE_TOKEN}\n")
    _git(repo, "add", "-A")
    _git(repo, "config", "diff.outputIndicatorNew", "#")
    pack = _pack(repo, ["conf.ini"])
    assert FAKE_TOKEN not in pack.text and pack.masked_paths == ["conf.ini"]


def test_trailing_spaces_on_the_last_packed_line_reach_the_prompt(repo):
    (repo / "t.yaml").write_text("text: |\n  hello  \n")
    _git(repo, "add", "-A")
    pack = _pack(repo, ["t.yaml"])
    prompt = prompts.build_consult_prompt("F", "Q", files_text=pack.text)
    assert prompt.endswith("+  hello  ")
