"""`check_backend_compat.py release-brief` and `print-updates --json`, with git and npm stubbed.

Nothing here reaches the network, origin or a real tag: git is a table of answers that fails
the test on any command it does not know, and npm's lookups are plain functions. The
versions a test calls supported are read from the shipped contracts, so the tests do not
go stale when a support PR moves them.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

from amicus.backends.codex import contract as codex_contract
from amicus.backends.pi import contract as pi_contract

_SCRIPT = Path(__file__).parent.parent / "scripts" / "check_backend_compat.py"
_spec = importlib.util.spec_from_file_location("check_backend_compat", _SCRIPT)
assert _spec is not None
assert _spec.loader is not None
compat = importlib.util.module_from_spec(_spec)
sys.modules["check_backend_compat"] = compat
_spec.loader.exec_module(compat)

TAG = "v1.2.2"
TAG_SHA = "1" * 40
CODEX_OLD = "{}.{}.0".format(*max(codex_contract.SUPPORTED_VERSIONS))
CODEX_NEW = "99.0.0"  # outside every shipped contract
PI = "{}.{}.0".format(*max(pi_contract.SUPPORTED_VERSIONS))
CLAUDE_OLD, CLAUDE_NEW = "2.1.330", "2.1.331"


def _record(**versions: str) -> str:
    return json.dumps(
        {
            "recorded_at": "2026-11-22T15:29:44+00:00",
            "commit": "2" * 40,
            "backends": {b: {"cli_version": v} for b, v in versions.items()},
        },
        indent=2,
    )


def _cat_file(message: str) -> str:
    return (
        f"object {'2' * 40}\ntype commit\ntag {TAG}\ntagger M <m@example.com> 0 +0000\n\n{message}"
    )


RECORD = _record(codex=f"codex-cli {CODEX_OLD}", claude=f"{CLAUDE_OLD} (Claude Code)", pi=PI)


class FakeGit:
    """Answers the git commands it is given; anything else fails the test."""

    def __init__(self, answers: dict):
        self.answers = answers
        self.calls: list[list[str]] = []

    def __call__(self, args: list[str]) -> tuple[int, str]:
        self.calls.append(list(args))
        if tuple(args) not in self.answers:
            raise AssertionError(f"unexpected git {args!r}")
        answer = self.answers[tuple(args)]
        # A list answers successive calls in turn, as an object store does before and after
        # a fetch.
        return answer.pop(0) if isinstance(answer, list) else answer


LS_REMOTE = ("ls-remote", "--tags", "origin", "refs/tags/v*")


def _git(*, message: str = RECORD, extra: dict | None = None) -> FakeGit:
    listing = "\n".join(
        [
            f"{'0' * 40}\trefs/tags/v1.2.1",
            f"{TAG_SHA}\trefs/tags/{TAG}",
            f"{'2' * 40}\trefs/tags/{TAG}^{{}}",
            f"{'3' * 40}\trefs/tags/v1.2.2-rc1",
        ]
    )
    answers = {
        LS_REMOTE: (0, listing),
        ("cat-file", "tag", f"refs/tags/{TAG}"): (0, _cat_file(message)),
        ("cat-file", "tag", TAG_SHA): (0, _cat_file(message)),
    }
    answers.update(extra or {})
    return FakeGit(answers)


LATEST = {"codex": CODEX_NEW, "claude": CLAUDE_NEW, "pi": PI}
PUBLISHED = {
    "codex": [CODEX_OLD, "98.0.0-alpha.1", CODEX_NEW, "99.0.1"],
    "claude": ["2.1.329", CLAUDE_OLD, "2.1.331-next.1", CLAUDE_NEW],
    "pi": [PI],
}


def _capture(root: Path, backend: str, version: str, flags: list[str], findings=False) -> None:
    folder = root / f"{backend}-help" / version
    folder.mkdir(parents=True)
    rows = "\n".join(f"  {flag} <value>  does a thing" for flag in flags)
    (folder / f"{backend}-help.txt").write_text(f"Usage: {backend}\n\nOptions:\n{rows}\n")
    if findings:
        (folder / "FINDINGS.md").write_text("# findings\n")


@pytest.fixture
def docs(tmp_path) -> Path:
    root = tmp_path / "docs"
    _capture(root, "codex", CODEX_OLD, ["--model", "--sandbox"])
    _capture(root, "claude", "2.1.325", ["--print"])
    _capture(root, "claude", CLAUDE_OLD, ["--print", "--effort"])
    _capture(root, "claude", CLAUDE_NEW, ["--print", "--effort", "--brief"], findings=True)
    _capture(root, "pi", PI, ["--no-session"], findings=True)
    return root


def _brief(docs: Path, git: FakeGit | None = None, **kwargs):
    return compat.release_brief(
        docs,
        git=git or _git(),
        latest=kwargs.pop("latest", LATEST.get),
        versions=kwargs.pop("versions", PUBLISHED.get),
        **kwargs,
    )


# --- positive control ------------------------------------------------------------------


def test_brief_reads_the_previous_tag_and_compares_every_backend(docs):
    brief = _brief(docs)
    assert brief.tag == TAG  # the newest X.Y.Z tag; the rc and the peeled line are skipped
    assert brief.recorded_at == "2026-11-22T15:29:44+00:00"
    codex, claude, pi = brief.rows
    assert (codex.previous, codex.latest) == (CODEX_OLD, CODEX_NEW)
    # Stable releases after the previous one, up to latest: no prerelease, nothing past it.
    assert codex.published == [CODEX_NEW]
    assert claude.published == [CLAUDE_NEW]
    assert pi.published == []
    assert codex.blocks and not codex.supported
    assert claude.supported and not claude.blocks
    assert pi.supported and not pi.blocks
    # Flags between the capture at the previous version and the capture of latest.
    assert claude.baseline == CLAUDE_OLD
    assert claude.capture == (docs / "claude-help" / CLAUDE_NEW).as_posix()
    assert (claude.flags_added, claude.flags_removed) == (["--brief"], [])
    assert codex.capture is None
    # Findings committed after the previous version only.
    assert claude.findings == [(docs / "claude-help" / CLAUDE_NEW / "FINDINGS.md").as_posix()]
    assert pi.findings == []
    assert brief.problems == [
        f"codex: npm's latest {CODEX_NEW} is outside the shipped contract's supported "
        "versions, so preflight fails until support for it merges in its own PR, and so does "
        "the evidence run, unless the release ships only bug or security fixes (`--fix`)"
    ]


def test_findings_are_found_in_version_folders_without_a_help_capture(docs):
    # A folder can hold FINDINGS.md and no `--help` capture, as docs/claude-help/2.1.274 does.
    root = docs / "codex-help"
    for version in ("0.0.1", "98.0.0", "98.1.0", "100.0.0"):
        (root / version).mkdir()
        (root / version / "FINDINGS.md").write_text("# findings\n")
    (root / "98.2.0").mkdir()  # no findings
    (root / "notes").mkdir()
    (root / "notes" / "FINDINGS.md").write_text("# not a version\n")
    codex = _brief(docs).rows[0]
    assert codex.capture is None  # still no capture of latest
    # After the previous version, up to latest, oldest first: not before it, not past it.
    assert codex.findings == [
        (root / "98.0.0" / "FINDINGS.md").as_posix(),
        (root / "98.1.0" / "FINDINGS.md").as_posix(),
    ]


def test_the_markdown_draft_leaves_only_the_codex_verdict_to_a_reader(docs):
    text = "\n".join(compat.describe_brief(_brief(docs)))
    assert f"### Backend CLIs since {TAG}" in text
    assert "It installed and ran nothing." in text
    assert (
        f"| codex | {CODEX_OLD} | {CODEX_NEW} | {CODEX_NEW} | "
        "**not supported: blocks the evidence run** | none yet |"
    ) in text
    assert f"| pi | {PI} | {PI} | none | supported |" in text
    assert f"claude: from {CLAUDE_OLD} to {CLAUDE_NEW}, added `--brief`." in text
    assert f"pi: still {PI}, so nothing to compare." in text
    assert f"no capture of {CODEX_NEW} is committed yet" in text
    assert f"`{(docs / 'claude-help' / CLAUDE_NEW / 'FINDINGS.md').as_posix()}`" in text
    assert "### Rule-18 carrier re-check (draft)" in text
    assert f"recorded on codex {CODEX_NEW}, claude {CLAUDE_NEW} and pi {PI}" in text
    assert text.count(compat.TO_WRITE) == 1
    (codex_line,) = [line for line in text.splitlines() if line.startswith(f"- codex {CODEX_NEW}")]
    assert "`-c developer_instructions` on argv" in codex_line
    assert codex_line.endswith(f"Verdict: {compat.TO_WRITE}.")
    assert f"- pi {PI}: holds no carrier exemption" in text


def test_release_brief_main_prints_the_draft_and_fails_on_a_blocker(docs, monkeypatch, capsys):
    monkeypatch.setattr(compat, "run_git", _git())
    monkeypatch.setattr(compat, "latest_upstream", LATEST.get)
    monkeypatch.setattr(compat, "published_versions", PUBLISHED.get)
    assert compat.main(["release-brief", "--docs-root", str(docs)]) == 1
    out = capsys.readouterr()
    assert "### Rule-18 carrier re-check (draft)" in out.out
    assert f"FAIL codex: npm's latest {CODEX_NEW}" in out.err


def test_release_brief_json_carries_every_row_and_whether_it_blocks(docs, monkeypatch, capsys):
    monkeypatch.setattr(compat, "run_git", _git())
    monkeypatch.setattr(compat, "latest_upstream", {**LATEST, "codex": CODEX_OLD}.get)
    monkeypatch.setattr(compat, "published_versions", PUBLISHED.get)
    assert compat.main(["release-brief", "--docs-root", str(docs), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["tag"] == TAG
    assert payload["problems"] == []
    assert [(b["backend"], b["blocks"]) for b in payload["backends"]] == [
        ("codex", False),
        ("claude", False),
        ("pi", False),
    ]


# --- reading the previous release ------------------------------------------------------


def test_a_tag_that_is_not_local_is_fetched_into_fetch_head_never_as_a_local_tag(docs):
    git = _git(
        extra={
            ("rev-parse", "--is-shallow-repository"): (0, "true\n"),
            ("fetch", "--quiet", "--no-tags", "--depth=1", "origin", f"refs/tags/{TAG}"): (0, ""),
            ("cat-file", "tag", TAG_SHA): [(128, ""), (0, _cat_file(RECORD))],
        }
    )
    brief = _brief(docs, git)
    assert [row.previous for row in brief.rows] == [CODEX_OLD, CLAUDE_OLD, PI]
    (fetch,) = [call for call in git.calls if call[0] == "fetch"]
    assert not any(":" in part for part in fetch), "a refspec with a destination makes a tag"


def test_a_complete_clone_fetches_the_tag_without_making_itself_shallow(docs):
    git = _git(
        extra={
            ("rev-parse", "--is-shallow-repository"): (0, "false\n"),
            ("fetch", "--quiet", "--no-tags", "origin", f"refs/tags/{TAG}"): (0, ""),
            ("cat-file", "tag", TAG_SHA): [(128, ""), (0, _cat_file(RECORD))],
        }
    )
    assert _brief(docs, git).rows[0].previous == CODEX_OLD


def test_a_stale_local_tag_is_never_read_in_place_of_origins(docs):
    stale = RECORD.replace(CODEX_OLD, "1.0.0")
    git = _git(
        message=stale,
        extra={
            ("rev-parse", "--is-shallow-repository"): (0, "false\n"),
            ("fetch", "--quiet", "--no-tags", "origin", f"refs/tags/{TAG}"): (0, ""),
            ("cat-file", "tag", TAG_SHA): [(128, ""), (0, _cat_file(RECORD))],
        },
    )
    brief = _brief(docs, git)
    assert brief.rows[0].previous == CODEX_OLD
    assert ["cat-file", "tag", f"refs/tags/{TAG}"] not in git.calls


def test_since_naming_a_tag_origin_does_not_have_is_a_problem_not_a_local_read(docs):
    brief = _brief(docs, _git(), since="v1.0.9")
    assert "v1.0.9 is not a tag on origin, so it names no published release" in brief.problems
    assert [row.previous for row in brief.rows] == [None, None, None]


def test_since_names_the_tag_and_a_local_one_is_read_when_origin_cannot_be(docs):
    git = _git(extra={LS_REMOTE: (128, "")})
    brief = _brief(docs, git, since=TAG)
    assert brief.tag == TAG
    assert [row.previous for row in brief.rows] == [CODEX_OLD, CLAUDE_OLD, PI]
    assert brief.problems[0] == "could not list origin's tags (`git ls-remote --tags origin`)"


def test_a_tag_that_cannot_be_read_anywhere_is_a_problem_not_a_guess(docs):
    git = _git(
        extra={
            ("cat-file", "tag", TAG_SHA): (128, ""),
            ("rev-parse", "--is-shallow-repository"): (0, "false\n"),
            ("fetch", "--quiet", "--no-tags", "origin", f"refs/tags/{TAG}"): (128, ""),
        }
    )
    brief = _brief(docs, git)
    assert f"could not read the annotated tag {TAG} locally or from origin" in brief.problems
    assert [row.previous for row in brief.rows] == [None, None, None]
    assert all(row.published is None for row in brief.rows)


@pytest.mark.parametrize(
    "record",
    [
        json.dumps({**json.loads(RECORD), "backends": {}}),
        _record(codex="codex-cli dev", claude="unknown", pi="?"),
    ],
)
def test_a_record_with_no_readable_version_names_every_backend_missing(docs, record):
    brief = _brief(docs, _git(message=record))
    for backend in ("codex", "claude", "pi"):
        assert f"{backend}: {TAG}'s evidence record names no version for it" in brief.problems


def test_a_message_that_is_not_the_record_is_reported(docs):
    brief = _brief(docs, _git(message="release 1.2.2\n"))
    assert any(
        p.startswith(f"{TAG}: the tag message is not the JSON evidence record")
        for p in brief.problems
    )


def test_a_record_missing_a_backend_says_so(docs):
    message = _record(codex=f"codex-cli {CODEX_OLD}", pi=PI)
    brief = _brief(docs, _git(message=message))
    assert f"claude: {TAG}'s evidence record names no version for it" in brief.problems
    assert brief.rows[1].published is None


def test_origin_without_a_release_tag_has_nothing_to_compare(docs):
    brief = _brief(docs, FakeGit({LS_REMOTE: (0, "")}))
    assert brief.tag is None
    assert "origin has no vX.Y.Z tag, so there is no previous release to compare" in brief.problems


def test_since_must_be_a_release_tag(capsys):
    with pytest.raises(SystemExit) as raised:
        compat.main(["release-brief", "--since", "1.2.2"])
    assert raised.value.code == 2
    assert "not a release tag" in capsys.readouterr().err


# --- npm -----------------------------------------------------------------------------


def test_a_failed_npm_lookup_is_unknown_and_fails(docs):
    brief = _brief(docs, latest={"codex": CODEX_OLD, "claude": CLAUDE_NEW}.get)
    assert "pi: the latest release could not be read from npm" in brief.problems
    text = "\n".join(compat.describe_brief(brief))
    assert "| pi | " + PI + " | unknown | unknown | unknown | none yet |" in text
    assert "pi: npm's latest could not be read, so the version to check is unknown." in text


def test_an_unreadable_version_list_is_unknown_and_fails(docs):
    brief = _brief(docs, versions={"codex": [CODEX_NEW], "pi": [PI]}.get)
    assert "claude: npm's list of published versions could not be read" in brief.problems


def test_many_releases_are_summarised_by_their_ends(docs):
    many = [f"2.1.{n}" for n in range(331, 341)]
    brief = _brief(
        docs, latest={**LATEST, "claude": "2.1.340"}.get, versions={**PUBLISHED, "claude": many}.get
    )
    assert compat._published_cell(brief.rows[1].published) == "10 (2.1.331 to 2.1.340)"


def test_a_deprecated_backend_behind_latest_does_not_block(docs, monkeypatch):
    monkeypatch.setattr(
        compat.in_tree, "backend_deprecation", lambda b: object() if b == "codex" else None
    )
    codex = _brief(docs).rows[0]
    assert codex.deprecated and not codex.blocks
    assert compat._contract_cell(codex) == "deprecated, frozen at its supported set"


def test_a_fix_brief_holds_the_unsupported_backend_and_does_not_block(docs):
    brief = _brief(docs, fix=True)
    assert brief.fix and brief.problems == []
    codex = brief.rows[0]
    # The newest stable release below 99.0.0 that the contract supports; npm lists no other.
    assert codex.held == CODEX_OLD and codex.subject == CODEX_OLD and not codex.blocks
    assert codex.published == [] and codex.capture is not None
    text = "\n".join(compat.describe_brief(brief))
    assert "Capture of the version held |" in text
    assert f"not supported; this fix release holds it at {CODEX_OLD}" in text
    assert f"codex: still {CODEX_OLD}, so nothing to compare." in text
    assert f"recorded on codex {CODEX_OLD}, claude {CLAUDE_NEW} and pi {PI}" in text
    assert f"holds codex at {CODEX_OLD} (npm's {CODEX_NEW})" in text
    assert any(line.startswith(f"- codex {CODEX_OLD}:") for line in text.splitlines())
    # A supported latest is never held, fix or not.
    assert brief.rows[1].held is None and brief.rows[1].subject == CLAUDE_NEW


def test_a_fix_brief_with_nothing_to_hold_at_still_blocks(docs):
    brief = _brief(docs, fix=True, versions={**PUBLISHED, "codex": [CODEX_NEW]}.get)
    assert brief.rows[0].held is None and brief.rows[0].blocks
    (problem,) = brief.problems
    assert problem.startswith("codex:") and "even a fix release has no codex" in problem


def test_release_brief_fix_json_says_so_and_names_the_version_held(docs, monkeypatch, capsys):
    monkeypatch.setattr(compat, "run_git", _git())
    monkeypatch.setattr(compat, "latest_upstream", LATEST.get)
    monkeypatch.setattr(compat, "published_versions", PUBLISHED.get)
    assert compat.main(["release-brief", "--docs-root", str(docs), "--json", "--fix"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["fix"] is True and payload["problems"] == []
    codex = payload["backends"][0]
    assert (codex["held"], codex["subject"], codex["blocks"]) == (CODEX_OLD, CODEX_OLD, False)


def test_published_versions_reads_npms_list(monkeypatch):
    seen = []

    def run(cmd, **kwargs):
        seen.append(cmd)
        return compat.subprocess.CompletedProcess(cmd, 0, stdout='"1.0.0"\n', stderr="")

    monkeypatch.setattr(compat.subprocess, "run", run)
    assert compat.published_versions("pi") == ["1.0.0"]
    assert seen == [["npm", "view", compat.NPM_PACKAGES["pi"], "versions", "--json"]]
    assert compat.published_versions("kimi") is None


@pytest.mark.parametrize(
    ("returncode", "stdout"), [(1, "[]"), (0, "not json"), (0, "{}"), (0, "[1, 2]")]
)
def test_published_versions_is_none_when_npm_does_not_answer_a_list(
    monkeypatch, returncode, stdout
):
    def run(cmd, **kwargs):
        return compat.subprocess.CompletedProcess(cmd, returncode, stdout=stdout, stderr="")

    monkeypatch.setattr(compat.subprocess, "run", run)
    assert compat.published_versions("pi") is None


# --- print-updates --json ---------------------------------------------------------------


def test_print_updates_json_gives_each_install_as_argv_and_its_env(capsys, monkeypatch):
    latest = {"codex": "0.171.0", "claude": "2.1.330", "pi": "1.6.0"}
    monkeypatch.setattr(compat, "latest_upstream", latest.get)
    assert compat.main(["print-updates", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["failed"] == []
    assert payload["updates"] == [
        {
            "backend": "codex",
            "version": "0.171.0",
            "argv": ["npm", "install", "-g", "@openai/codex@0.171.0"],
            "env": {},
            "held_below": None,
            "deprecated": False,
        },
        {
            "backend": "claude",
            "version": "2.1.330",
            "argv": ["claude", "install", "2.1.330"],
            "env": {"DISABLE_AUTOUPDATER": "1"},
            "held_below": None,
            "deprecated": False,
        },
        {
            "backend": "pi",
            "version": "1.6.0",
            "argv": ["npm", "install", "-g", "@earendil-works/pi-coding-agent@1.6.0"],
            "env": {},
            "held_below": None,
            "deprecated": False,
        },
    ]


def test_print_updates_json_still_fails_on_a_lookup_it_could_not_make(capsys, monkeypatch):
    monkeypatch.setattr(compat, "latest_upstream", {"codex": "0.171.0"}.get)
    assert compat.main(["print-updates", "--json"]) == 1
    out = capsys.readouterr()
    payload = json.loads(out.out)
    assert [u["backend"] for u in payload["updates"]] == ["codex"]
    assert payload["failed"] == [
        "claude: the latest release could not be read from npm",
        "pi: the latest release could not be read from npm",
    ]
    assert "FAIL pi:" in out.err


# --- `--probe-installed`: the codex carrier observation (#604) ----------------------------


def _help(docs: Path, version: str) -> str:
    return (docs / "codex-help" / version / "codex-help.txt").read_text()


def _codex_line(brief) -> str:
    text = "\n".join(compat.describe_brief(brief))
    (line,) = [line for line in text.splitlines() if line.startswith(f"- codex {CODEX_NEW}")]
    return line


def test_a_matching_installed_help_drafts_the_verdict_and_still_leaves_it_to_write(docs):
    _capture(docs, "codex", CODEX_NEW, ["--model", "--sandbox"])
    # Raw help pads lines with spaces, as codex's does; the comparison uses the hooks' policy.
    raw = _help(docs, CODEX_NEW).replace("\n", "  \n")
    brief = _brief(docs, probe=lambda: (CODEX_NEW, raw))
    codex = brief.rows[0]
    assert codex.help_clean
    assert "no flag was added since the previous release" in (codex.help_observed or "")
    line = _codex_line(brief)
    assert "Observed: the installed codex" in line
    assert "Draft, yours to confirm against the release notes or replace" in line
    # The draft never stands in for the verdict: rule 18's re-check takes a reader.
    assert line.endswith(f"Verdict: {compat.TO_WRITE}.")
    # Only codex is probed.
    assert all(row.help_observed is None for row in brief.rows[1:])


@pytest.mark.parametrize(
    ("installed", "help_text", "flags", "expect"),
    [
        (CODEX_NEW, None, None, "could not be read"),
        (None, "x", None, "could not be read"),
        (CODEX_OLD, "x", None, f"is {CODEX_OLD}, not {CODEX_NEW}"),
        (CODEX_NEW, "Usage: codex\n", None, "no capture is committed"),
        (CODEX_NEW, "Usage: codex\n\nOptions:\n  --other <value>  x\n", ["--model"], "differs"),
        (CODEX_NEW, "SAME", ["--model", "--developer-instructions"], "may be another channel"),
        # Fable on #609: a system-prompt flag is a channel too, whatever its words.
        (CODEX_NEW, "SAME", ["--model", "--system-prompt-file"], "may be another channel"),
        # A flag no word names is still new since the previous release, so it is read, not drafted.
        (CODEX_NEW, "SAME", ["--model", "--sandbox", "--brief"], "flags were added"),
    ],
)
def test_anything_but_a_clean_match_drafts_no_verdict(docs, installed, help_text, flags, expect):
    if flags is not None:
        _capture(docs, "codex", CODEX_NEW, flags)
    if help_text == "SAME":
        help_text = _help(docs, CODEX_NEW)
    brief = _brief(docs, probe=lambda: (installed, help_text))
    codex = brief.rows[0]
    assert not codex.help_clean
    assert expect in (codex.help_observed or "")
    line = _codex_line(brief)
    assert "Draft, yours" not in line
    assert line.endswith(f"Verdict: {compat.TO_WRITE}.")


def test_a_flag_merely_mentioned_in_prose_is_not_a_declared_channel(docs):
    _capture(docs, "codex", CODEX_NEW, ["--model"])
    path = docs / "codex-help" / CODEX_NEW / "codex-help.txt"
    path.write_text(path.read_text() + "\nSee --developer-instructions in the docs.\n")
    brief = _brief(docs, probe=lambda: (CODEX_NEW, path.read_text()))
    assert brief.rows[0].help_clean


def test_without_the_probe_nothing_is_observed(docs):
    _capture(docs, "codex", CODEX_NEW, ["--model"])
    line = _codex_line(_brief(docs))
    assert "Observed" not in line and "Draft, yours" not in line


def test_a_relative_codex_bin_is_resolved_before_the_scratch_directory(tmp_path, monkeypatch):
    """Copilot on #609: the probes run inside a scratch directory, where a path relative to
    the caller's directory names nothing. Fable on #609: the link itself is run, not its
    target, as the evidence recorder runs it, so a shim manager's link keeps its name."""
    shim = tmp_path / "shim"
    shim.write_text("#!/bin/sh\n")
    shim.chmod(0o755)
    tool = tmp_path / "bin" / "codex"
    tool.parent.mkdir()
    tool.symlink_to(shim)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AMICUS_CODEX_BIN", "./bin/codex")
    seen: list[str] = []
    monkeypatch.setattr(compat, "read_version", lambda b: seen.append(b) or CODEX_NEW)

    class FakeScratch:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return None

        def run(self, argv):
            seen.append(argv[0])
            return compat.Run(tuple(argv), 0, "help\n")

    monkeypatch.setattr(compat, "Scratch", FakeScratch)
    assert compat.probe_installed_codex() == (CODEX_NEW, "help\n")
    assert seen == [str(Path.cwd() / "bin" / "codex")] * 2


def test_a_codex_bin_that_cannot_be_found_reads_as_unreadable(monkeypatch):
    monkeypatch.setenv("AMICUS_CODEX_BIN", "/nonexistent/codex")
    assert compat.probe_installed_codex() == (None, None)
