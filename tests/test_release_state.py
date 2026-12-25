"""The release predicate `scripts/check_release_state.py` enforces in the publish workflow.

Two kinds of check live in that script and they are worth different amounts, so they are
tested separately here:

- The tree checks prove facts. A green `check_tree` means the literals, the changelog section
  and its footer links, and `uv.lock` really do agree, on this tree.
- `check_tag` proves only that a well-formed evidence record naming this commit exists. It
  cannot prove the live gates ran. The tests below assert the shape of that check, never that
  it establishes more than it does.

Every rejection path is exercised, because a predicate that cannot fail would be exactly the
false confidence issue #25 was filed about. The positive control -- the fixture passing
unmodified -- runs first, so a broken fixture cannot make the negative controls pass
vacuously.

Two layers, deliberately. Most checks below call the predicate functions directly against a
fixture tree, which is where the many rejection paths are cheap to cover. The last section
drives `main()` against a REAL git repository with real annotated and lightweight tags,
because that is the only thing that exercises what the workflow actually depends on: `git
cat-file -t`, peeling the tag to its commit, and reading the message back out. Injected values
cannot fail those commands.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "check_release_state.py"
_spec = importlib.util.spec_from_file_location("check_release_state", _SCRIPT)
assert _spec is not None and _spec.loader is not None
release_state = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(release_state)

VERSION = "1.2.3"
COMMIT = "a" * 40
BATCH = "b" * 32
# The release the marketplace pointer names while VERSION is being released.
PREVIOUS = "1.2.2"
PREVIOUS_SHA = "c" * 40
MARKETPLACE_URL = "https://github.com/briandconnelly/amicus.git"

BACKENDS = ("codex", "claude", "pi")


def _record(**overrides):
    record = {
        "batch_id": BATCH,
        "recorded_at": "2026-09-08T12:00:00+00:00",
        "commit": COMMIT,
        "tree_clean": True,
        "backends": {
            name: {
                "test_file": f"tests/test_{name}_live.py",
                "exit_status": 0,
                "cli_version": f"{name}-cli 1.0.0",
                "batch_id": BATCH,
            }
            for name in BACKENDS
        },
        "release": {
            "mode": "ordinary",
            "changelog_override": False,
            "observed_at": "2026-09-08T11:00:00+00:00",
            "backends": {name: {"latest": "1.0.0", "selected": "1.0.0"} for name in BACKENDS},
        },
    }
    record.update(overrides)
    return record


# The fixture's contracts support every CLI the fixture record names (1.0.0), and codex 1.1.
CONTRACTS = {
    "codex": "%s = frozenset(\n    {\n        (1, 0),  # a comment\n        (1, 1),\n    }\n)\n",
    "claude": "%s = frozenset({1})\n",
    "pi": "%s = frozenset({(1, 0)})\n",
}

CHANGELOG_BASE = "https://github.com/briandconnelly/amicus"
CHANGELOG = f"""# Changelog

## [Unreleased]

## [{VERSION}] - 2026-09-08

### Added

- A thing.

## [{PREVIOUS}] - 2026-09-01

### Added

- An earlier thing.

[Unreleased]: {CHANGELOG_BASE}/compare/v{VERSION}...HEAD
[{VERSION}]: {CHANGELOG_BASE}/compare/v{PREVIOUS}...v{VERSION}
[{PREVIOUS}]: {CHANGELOG_BASE}/releases/tag/v{PREVIOUS}
"""

DEPRECATIONS = """DEPRECATED_TOOLS: dict[str, ToolDeprecation] = {
    "old_tool": ToolDeprecation(
        since="1.2.0",
        removal_at_or_after="1.4.0",
        replaced_by="new_tool",
        migration="Call new_tool.",
    ),
}
"""

BACKEND_DEPRECATIONS = """DEPRECATED_BACKENDS: dict[str, ToolDeprecation] = {
    "old_backend": ToolDeprecation(
        since="1.1.0",
        removal_at_or_after="1.3.0",
        replaced_by="new_backend",
        migration=("Pass backend: " '"new_backend".'),
    ),
}
"""


LEGACY_REMOVAL = "2.0.0"  # after VERSION, so the unmodified fixture passes
ENVSPEC = f'LEGACY_REMOVAL_VERSION = "{LEGACY_REMOVAL}"\n'
# One alias the parser cannot evaluate (a helper call, as the real global namespace uses),
# one declared as the real backend namespaces declare it (a tuple of f-strings over a
# module-level prefix), and two with none: absent, and the empty tuple.
ENV_DECLARATIONS = """PREFIX = "AMICUS_"
_LEGACY = "OLD_"

GLOBAL_ENV = EnvNamespace(
    prefix=PREFIX,
    vars=(
        EnvVar("AMICUS_TIMEOUT", "seconds", "300", _legacy("TIMEOUT")),
        EnvVar(f"{PREFIX}BIN", "path", None, (f"{_LEGACY}BIN",)),
        EnvVar("AMICUS_BACKENDS", "which backends"),
        EnvVar("AMICUS_TASKS", "tasks", "0", ()),
    ),
)
"""


def _pointer(ref: str, sha: str) -> dict:
    return {"source": "url", "url": MARKETPLACE_URL, "ref": ref, "sha": sha}


def _marketplace(source) -> dict:
    return {
        "name": "amicus",
        "owner": {"name": "someone", "url": "https://example.invalid"},
        "plugins": [{"name": "amicus", "description": "a plugin", "source": source}],
    }


def _write_marketplace(repo: Path, source, *, data: dict | None = None) -> None:
    body = data if data is not None else _marketplace(source)
    (repo / ".claude-plugin" / "marketplace.json").write_text(
        json.dumps(body) + "\n", encoding="utf-8"
    )


def _mcp_json(version: str) -> str:
    return (
        json.dumps(
            {
                "mcpServers": {
                    "amicus": {
                        "command": "uvx",
                        "args": [
                            "--from",
                            f"git+https://github.com/briandconnelly/amicus.git@v{version}",
                            "amicus-mcp",
                        ],
                    }
                }
            }
        )
        + "\n"
    )


@pytest.fixture
def repo(tmp_path):
    """A minimal tree carrying every file the release predicate reads."""
    (tmp_path / "src" / "amicus").mkdir(parents=True)
    (tmp_path / ".claude-plugin").mkdir()
    (tmp_path / ".codex-plugin").mkdir()

    (tmp_path / "pyproject.toml").write_text(
        f'[project]\nname = "amicus"\nversion = "{VERSION}"\n', encoding="utf-8"
    )
    (tmp_path / "src" / "amicus" / "__init__.py").write_text(
        f'"""amicus."""\n\n__version__ = "{VERSION}"\n', encoding="utf-8"
    )
    for manifest in release_state.PLUGIN_MANIFESTS:
        (tmp_path / manifest).write_text(
            json.dumps({"name": "amicus", "version": VERSION}) + "\n", encoding="utf-8"
        )
    for mcp_manifest in release_state.MCP_MANIFESTS:
        (tmp_path / mcp_manifest).write_text(_mcp_json(VERSION), encoding="utf-8")
    _write_marketplace(tmp_path, _pointer(f"v{PREVIOUS}", PREVIOUS_SHA))
    (tmp_path / "CHANGELOG.md").write_text(CHANGELOG, encoding="utf-8")
    (tmp_path / "src" / "amicus" / "tools").mkdir()
    (tmp_path / release_state.DEPRECATIONS_PATH).write_text(DEPRECATIONS, encoding="utf-8")
    (tmp_path / "src" / "amicus" / "backends").mkdir()
    (tmp_path / release_state.BACKEND_DEPRECATIONS_PATH).write_text(
        BACKEND_DEPRECATIONS, encoding="utf-8"
    )
    (tmp_path / "src" / "amicus" / "config").mkdir()
    (tmp_path / release_state.LEGACY_ENV_SPEC_PATH).write_text(ENVSPEC, encoding="utf-8")
    (tmp_path / release_state.GLOBAL_ENV_PATH).write_text(ENV_DECLARATIONS, encoding="utf-8")
    for backend, (rel_path, name) in release_state.CLI_CONTRACTS.items():
        (tmp_path / rel_path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel_path).write_text(CONTRACTS[backend] % name, encoding="utf-8")
    return tmp_path


def _lock_ok(*args, **kwargs):
    return subprocess.CompletedProcess(args=["uv", "lock", "--check"], returncode=0, stdout="")


def _lock_stale(*args, **kwargs):
    return subprocess.CompletedProcess(
        args=["uv", "lock", "--check"],
        returncode=2,
        stdout="",
        stderr="error: The lockfile is not up-to-date with pyproject.toml\n",
    )


def _tag_exists(*args, **kwargs):
    """`git rev-parse --verify refs/tags/<tag>` finding the tag."""
    return subprocess.CompletedProcess(args=["git"], returncode=0, stdout="deadbeef\n")


def _consistent_git(cmd, *args, **kwargs):
    """Real-`git`-shaped answers for a release tree whose pointer names a consistent PREVIOUS.

    Dispatches on the command, so a check that issues a command this fake does not expect
    fails loudly rather than reading a canned success.
    """

    def ok(out: str = "") -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args=cmd, returncode=0, stdout=out)

    rest = cmd[1:]
    if rest[:3] == ["rev-parse", "--verify", "--quiet"]:
        return ok("deadbeef\n")
    if rest[:2] == ["cat-file", "-t"]:
        return ok("tag\n")
    if rest[0] == "rev-parse" and rest[1].endswith("^{commit}"):
        return ok(PREVIOUS_SHA + "\n")
    if rest[0] == "show" and (rest[1].endswith(":.mcp.json") or rest[1].endswith(":mcp.json")):
        return ok(_mcp_json(PREVIOUS))
    if rest[0] == "show" and rest[1].endswith("plugin.json"):
        return ok(json.dumps({"name": "amicus", "version": PREVIOUS}))
    raise AssertionError(f"unexpected git command {cmd!r}")


def _tag_missing(*args, **kwargs):
    """`git rev-parse --verify --quiet` on a ref that is not present: non-zero, no output."""
    return subprocess.CompletedProcess(args=["git"], returncode=1, stdout="")


# --- positive control ------------------------------------------------------------------


def test_the_unmodified_fixture_satisfies_the_tree_predicate(repo):
    """The instrument can report a pass. Every negative control below depends on this."""
    problems = release_state.check_tree(VERSION, repo_root=repo, run=_lock_ok, git=_consistent_git)
    assert problems == []


# --- version literals ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "mutate"),
    [
        ("pyproject.toml", lambda text: text.replace(VERSION, "9.9.9")),
        ("src/amicus/__init__.py", lambda text: text.replace(VERSION, "9.9.9")),
        (".claude-plugin/plugin.json", lambda text: text.replace(VERSION, "9.9.9")),
        (".codex-plugin/plugin.json", lambda text: text.replace(VERSION, "9.9.9")),
        ("plugin.json", lambda text: text.replace(VERSION, "9.9.9")),
        ("mcp.json", lambda text: text.replace(f"@v{VERSION}", "@v9.9.9")),
    ],
)
def test_a_literal_left_behind_is_rejected(repo, path, mutate):
    target = repo / path
    target.write_text(mutate(target.read_text(encoding="utf-8")), encoding="utf-8")
    problems = release_state.check_version_literals(VERSION, repo_root=repo)
    assert any(path.split("/")[-1] in problem or path in problem for problem in problems), problems


# --- the .mcp.json pin ----------------------------------------------------------------------
#
# The pin is a version literal naming the release being made (#117). What is checked is that
# it has the right shape, equals the release, and that the tag it names is real.


def _repin(repo, source):
    path = repo / ".mcp.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    args = data["mcpServers"]["amicus"]["args"]
    args[args.index("--from") + 1] = source
    path.write_text(json.dumps(data) + "\n", encoding="utf-8")


def test_a_pin_trailing_the_release_is_rejected(repo):
    """`.mcp.json` names its own release again (the release-activation spec, #117).

    Under ADR 0015 a pin trailing the release was the intended state. A host installs the tag
    snapshot, and a trailing pin makes that snapshot launch the previous release's server
    under the new release's skills, so the pin is a rule-19 version literal again.
    """
    _repin(repo, "git+https://github.com/briandconnelly/amicus.git@v1.2.2")
    problems = release_state.check_version_literals(VERSION, repo_root=repo)
    assert any("v1.2.2" in problem for problem in problems), problems


def test_a_pin_leading_the_release_is_rejected(repo):
    """A pin can never name a release that has not happened; that is the bug being fixed."""
    _repin(repo, "git+https://github.com/briandconnelly/amicus.git@v9.9.9")
    problems = release_state.check_version_literals(VERSION, repo_root=repo)
    assert any("9.9.9" in problem for problem in problems), problems


def test_pins_compare_numerically_not_as_strings(repo):
    """`v1.2.10` must read as newer than `v1.2.3`, which string comparison gets backwards."""
    _repin(repo, "git+https://github.com/briandconnelly/amicus.git@v1.2.10")
    problems = release_state.check_version_literals(VERSION, repo_root=repo)
    assert any("1.2.10" in problem for problem in problems), problems


@pytest.mark.parametrize(
    "source",
    [
        "amicus",
        "amicus==1.2.3",
        "git+https://github.com/someone-else/amicus.git@v1.2.3",
        "git+https://github.com/briandconnelly/amicus.git@main",
        "git+https://github.com/briandconnelly/amicus.git",
        "git+https://github.com/briandconnelly/amicus.git@v1.2.3\n",
    ],
)
def test_a_source_that_is_not_this_repo_at_a_version_tag_is_rejected(repo, source):
    """Mutation-tested shape: a wrong owner, a wrong ref kind or no ref at all must all fail.

    Without this the pin could drift to a mutable ref or another repository and the release
    predicate would notice nothing, which is exactly how the old check failed silently.
    """
    _repin(repo, source)
    pinned, problems = release_state.mcp_pin(repo)
    assert pinned is None
    assert problems


def test_a_trailing_from_with_no_source_is_reported_not_crashed_on(repo):
    """A malformed manifest must fail through the checker's diagnostics, not an IndexError.

    This script IS the release gate, so crashing on the input it exists to reject would turn
    a rejection into a traceback in the publish workflow.
    """
    path = repo / ".mcp.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["mcpServers"]["amicus"]["args"] = ["uvx", "--from"]
    path.write_text(json.dumps(data) + "\n", encoding="utf-8")
    pinned, problems = release_state.mcp_pin(repo)
    assert pinned is None
    assert any("trailing `--from`" in problem for problem in problems), problems


def test_a_non_string_from_source_is_reported_not_crashed_on(repo):
    """Same for a non-string source, which would otherwise raise TypeError in the regex."""
    path = repo / ".mcp.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["mcpServers"]["amicus"]["args"] = ["uvx", "--from", {"oops": True}, "amicus-mcp"]
    path.write_text(json.dumps(data) + "\n", encoding="utf-8")
    pinned, problems = release_state.mcp_pin(repo)
    assert pinned is None
    assert any("not a string" in problem for problem in problems), problems


def test_a_manifest_with_no_from_argument_is_rejected(repo):
    path = repo / ".mcp.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["mcpServers"]["amicus"]["args"] = ["amicus-mcp"]
    path.write_text(json.dumps(data) + "\n", encoding="utf-8")
    pinned, problems = release_state.mcp_pin(repo)
    assert pinned is None
    assert problems


def test_a_pin_naming_a_tag_that_does_not_exist_is_rejected(repo):
    """`_tag_missing` is the whole point: a manifest sending users to a ref that is not there
    must not pass."""
    _repin(repo, "git+https://github.com/briandconnelly/amicus.git@v1.2.2")
    problems = release_state.check_mcp_pin_tag_exists(repo_root=repo, git=_tag_missing)
    assert any("v1.2.2" in problem for problem in problems), problems


def test_the_same_pin_passes_when_the_tag_exists(repo):
    """The positive control for the test above: the instrument can report a pass."""
    _repin(repo, "git+https://github.com/briandconnelly/amicus.git@v1.2.2")
    assert release_state.check_mcp_pin_tag_exists(repo_root=repo, git=_tag_exists) == []


def test_root_mcp_json_pin_tag_existence_is_checked_independently(repo):
    """Even when `.mcp.json` pins an existing tag, a missing tag in `mcp.json` must fail."""
    path = repo / "mcp.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    args = data["mcpServers"]["amicus"]["args"]
    args[args.index("--from") + 1] = "git+https://github.com/briandconnelly/amicus.git@v9.9.9"
    path.write_text(json.dumps(data) + "\n", encoding="utf-8")

    def only_version_tag_exists(cmd, *args, **kwargs):
        if cmd[-1] == f"refs/tags/v{VERSION}":
            return _tag_exists(cmd, *args, **kwargs)
        return _tag_missing(cmd, *args, **kwargs)

    problems = release_state.check_mcp_pin_tag_exists(repo_root=repo, git=only_version_tag_exists)
    assert any("mcp.json" in problem and "v9.9.9" in problem for problem in problems), problems


def test_a_tagless_checkout_fails_rather_than_being_treated_as_a_first_release(repo):
    """There is NO bootstrap exception, deliberately -- see the checker's docstring.

    `git tag -l` sees only locally fetched tags, so "no tags" cannot distinguish a repository
    that has never released from a `--no-tags` or shallow checkout. An exception keyed on it
    would let a later release with a mistakenly bumped pin pass on an incomplete checkout.
    0.1.0 is published, so a genuine bootstrap can never recur here anyway, and the failure
    message says what to do about it.
    """
    problems = release_state.check_mcp_pin_tag_exists(repo_root=repo, git=_tag_missing)
    assert any(f"v{VERSION}" in problem for problem in problems), problems
    assert any("fetch them and re-run" in problem for problem in problems), problems


def test_a_later_release_pinned_to_its_own_unpushed_tag_is_rejected(repo):
    """The pin names its own release, so the check needs that tag to exist -- no exception.

    `docs/RELEASING.md` step 3 creates the annotated tag locally before running the checker,
    which is what lets this pass before the push. Without it, the release is refused here
    rather than tagged and published against a manifest nothing verified.
    """
    problems = release_state.check_mcp_pin_tag_exists(repo_root=repo, git=_tag_missing)
    assert any(f"v{VERSION}" in problem for problem in problems), problems


# --- the pre-tag tree check `scripts/release.py prepare` reports (#374) --------------------


def _consistent_git_without_the_release_tag(cmd, *args, **kwargs):
    """`_consistent_git`, except that the release's own tag is not there yet."""
    if cmd[1:4] == ["rev-parse", "--verify", "--quiet"]:
        return _tag_missing(cmd, *args, **kwargs)
    return _consistent_git(cmd, *args, **kwargs)


def test_the_pre_tag_check_skips_only_the_pinned_tag_lookup(repo):
    """Before the tag exists the full predicate fails on exactly one problem, the tag, and
    the pre-tag check reports nothing; when the tag exists, the two agree."""
    git = _consistent_git_without_the_release_tag
    full = release_state.check_tree(VERSION, repo_root=repo, run=_lock_ok, git=git)
    assert full == release_state.check_mcp_pin_tag_exists(repo_root=repo, git=git) != []
    assert release_state.check_tree_pre_tag(VERSION, repo_root=repo, run=_lock_ok, git=git) == []
    assert release_state.check_tree_pre_tag(
        VERSION, repo_root=repo, run=_lock_ok, git=_consistent_git
    ) == release_state.check_tree(VERSION, repo_root=repo, run=_lock_ok, git=_consistent_git)


def test_the_pre_tag_check_issues_no_tag_lookup(repo):
    def git(cmd, *args, **kwargs):
        assert cmd[1:4] != ["rev-parse", "--verify", "--quiet"], "looked the tag up"
        return _consistent_git(cmd, *args, **kwargs)

    assert release_state.check_tree_pre_tag(VERSION, repo_root=repo, run=_lock_ok, git=git) == []


@pytest.mark.parametrize(
    ("relative", "old", "new", "expected"),
    [
        (".mcp.json", f"@v{VERSION}", f"@v{PREVIOUS}", f"expected v{VERSION}"),
        ("pyproject.toml", VERSION, "9.9.9", "pyproject.toml declares"),
        ("CHANGELOG.md", f"## [{VERSION}] - ", "## [9.9.9] - ", "no dated"),
    ],
)
def test_the_pre_tag_check_still_runs_every_other_check(repo, relative, old, new, expected):
    """Skipping the lookup is not skipping the pin: its version is still checked, as is
    everything else `check_tree` reads."""
    path = repo / relative
    path.write_text(path.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")
    problems = release_state.check_tree_pre_tag(
        VERSION, repo_root=repo, run=_lock_ok, git=_consistent_git_without_the_release_tag
    )
    assert any(expected in problem for problem in problems), problems


def test_the_pre_tag_check_still_runs_the_lock_check(repo):
    problems = release_state.check_tree_pre_tag(
        VERSION, repo_root=repo, run=_lock_stale, git=_consistent_git_without_the_release_tag
    )
    assert any("uv lock --check" in problem for problem in problems), problems


def test_the_cli_never_runs_the_pre_tag_check(repo, monkeypatch):
    """`main()` is the predicate the `verify` job runs: it must keep requiring the tag."""

    def forbidden(*args, **kwargs):
        raise AssertionError("main() called check_tree_pre_tag")

    monkeypatch.setattr(release_state, "check_tree_pre_tag", forbidden)
    monkeypatch.setattr(release_state, "check_tree", lambda *a, **k: ["sentinel"])
    assert release_state.main([], repo_root=repo) == 1


# --- marketplace pointer (the release-activation spec, #117) --------------------------------


def _shape(repo, version=VERSION):
    return release_state.marketplace_source(version, repo_root=repo)[1]


def _entry(repo) -> dict:
    return json.loads((repo / ".claude-plugin" / "marketplace.json").read_text(encoding="utf-8"))


def test_the_fixture_pointer_passes_shape_ordering_and_consistency(repo):
    """Positive control for this section: the fixture's v1.2.2 pointer is accepted."""
    assert release_state.check_marketplace(VERSION, repo_root=repo, git=_consistent_git) == []


def test_the_pre_activation_source_is_accepted_up_to_0_4_0(repo):
    """Before the first consistent tag exists the entry must stay "./", so it is allowed."""
    _write_marketplace(repo, "./")
    assert _shape(repo, "0.3.0") == []
    assert _shape(repo, "0.4.0") == []


def test_the_pre_activation_source_is_rejected_after_0_4_0(repo):
    """No release after 0.4.0 may install from main; this is what makes the exception expire."""
    _write_marketplace(repo, "./")
    assert any('"./"' in problem for problem in _shape(repo, "0.4.1")), _shape(repo, "0.4.1")
    assert _shape(repo, VERSION)


def test_the_pre_activation_versions_compare_numerically(repo):
    """0.10.0 is after 0.4.0, which string comparison gets backwards."""
    _write_marketplace(repo, "./")
    assert _shape(repo, "0.10.0")


def test_an_extra_key_on_the_plugin_entry_is_rejected(repo):
    """The entry is closed: `version`, `strict` or a component key could change what runs."""
    data = _entry(repo)
    data["plugins"][0]["skills"] = ["./skills/"]
    _write_marketplace(repo, None, data=data)
    assert any("skills" in problem for problem in _shape(repo)), _shape(repo)


def test_a_missing_sha_is_rejected(repo):
    data = _entry(repo)
    del data["plugins"][0]["source"]["sha"]
    _write_marketplace(repo, None, data=data)
    assert any("sha" in problem for problem in _shape(repo)), _shape(repo)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("ref", "1.2.2"),
        ("ref", "v1.2"),
        ("sha", "C" * 40),
        ("sha", "c" * 39),
        ("url", "https://github.com/someone-else/amicus.git"),
        ("source", "git-subdir"),
        ("ref", "v1.2.2\n"),
        ("sha", "c" * 40 + "\n"),
    ],
)
def test_a_malformed_pointer_value_is_rejected(repo, field, value):
    data = _entry(repo)
    data["plugins"][0]["source"][field] = value
    _write_marketplace(repo, None, data=data)
    assert any(field in problem for problem in _shape(repo)), _shape(repo)


def test_unrelated_root_metadata_is_not_inspected(repo):
    """Only `name` and `plugins` at the root can change which snapshot runs."""
    data = _entry(repo)
    data["owner"] = []
    data["metadata"] = {"anything": True}
    _write_marketplace(repo, None, data=data)
    assert _shape(repo) == []


@pytest.mark.parametrize(
    "mutate",
    [
        lambda data: data.pop("plugins"),
        lambda data: data["plugins"].append(dict(data["plugins"][0])),
        lambda data: data.update(name="someone-else"),
    ],
    ids=["no-plugins", "two-plugins", "wrong-name"],
)
def test_a_root_that_does_not_name_exactly_one_amicus_plugin_is_rejected(repo, mutate):
    data = _entry(repo)
    mutate(data)
    _write_marketplace(repo, None, data=data)
    assert _shape(repo)


def test_a_pointer_at_the_release_being_made_is_rejected(repo):
    """The pointer advances only after publishing, so at tag time it must trail the release."""
    _write_marketplace(repo, _pointer(f"v{VERSION}", PREVIOUS_SHA))
    problems = release_state.check_marketplace(VERSION, repo_root=repo, git=_consistent_git)
    assert any("older" in problem for problem in problems), problems


def test_pointer_ordering_compares_numerically(repo):
    """v1.2.10 is newer than the 1.2.3 being released, which string comparison gets backwards."""
    _write_marketplace(repo, _pointer("v1.2.10", PREVIOUS_SHA))
    problems = release_state.check_marketplace(VERSION, repo_root=repo, git=_consistent_git)
    assert any("older" in problem for problem in problems), problems


# One row per scenario the spec traces: a legitimate pull request must pass, a rollback or a
# pointer ahead of the declared version must not. v0.1.0 is consistent, so R2 is caught ONLY
# by the transition rule -- the reason that rule exists.
_TRANSITIONS = [
    ("ordinary PR, 0.3.0 lifetime", "./", "./", "0.3.0", True),
    ("0.4.0 release PR", "./", "./", "0.4.0", True),
    ("0.4.0 pointer PR", "./", "v0.4.0", "0.4.0", True),
    ("ordinary PR, 0.4.0 lifetime", "v0.4.0", "v0.4.0", "0.4.0", True),
    ("0.5.0 release PR", "v0.4.0", "v0.4.0", "0.5.0", True),
    ("0.5.0 pointer PR", "v0.4.0", "v0.5.0", "0.5.0", True),
    ("R1 object back to ./", "v0.4.0", "./", "0.4.0", False),
    ("R2 v0.4.0 back to v0.1.0", "v0.4.0", "v0.1.0", "0.4.0", False),
    ("R3 downgrade + ./", "v0.5.0", "./", "0.4.0", False),
    ("R5 pointer ahead of declared", "v0.4.0", "v0.5.0", "0.4.0", False),
]


def _as_source(value: str):
    return value if value == "./" else _pointer(value, PREVIOUS_SHA)


@pytest.mark.parametrize(
    ("base", "head", "declared", "allowed"),
    [row[1:] for row in _TRANSITIONS],
    ids=[row[0] for row in _TRANSITIONS],
)
def test_pull_request_transitions(base, head, declared, allowed):
    problems = release_state.check_marketplace_transition(
        _as_source(base), _as_source(head), declared
    )
    assert (problems == []) is allowed, problems


def test_an_init_without_a_version_line_is_rejected(repo):
    (repo / "src" / "amicus" / "__init__.py").write_text('"""amicus."""\n', encoding="utf-8")
    problems = release_state.check_version_literals(VERSION, repo_root=repo)
    assert any("__version__" in problem for problem in problems), problems


# --- changelog -------------------------------------------------------------------------


def test_a_changelog_without_a_dated_section_is_rejected(repo):
    (repo / "CHANGELOG.md").write_text(
        CHANGELOG.replace(f"## [{VERSION}] - 2026-09-08", "## [0.0.9] - 2026-01-01"),
        encoding="utf-8",
    )
    problems = release_state.check_changelog(VERSION, repo_root=repo)
    assert any("no dated" in problem for problem in problems), problems


def test_an_unreleased_stub_that_was_never_rolled_over_is_rejected(repo):
    """The release PR must roll `Unreleased` into a dated section; an un-rolled file fails."""
    (repo / "CHANGELOG.md").write_text(
        "# Changelog\n\n## [Unreleased]\n\n### Added\n\n- A thing.\n", encoding="utf-8"
    )
    problems = release_state.check_changelog(VERSION, repo_root=repo)
    assert any("no dated" in problem for problem in problems), problems


def test_two_dated_sections_for_one_version_are_rejected(repo):
    text = (repo / "CHANGELOG.md").read_text(encoding="utf-8")
    (repo / "CHANGELOG.md").write_text(
        text + f"\n## [{VERSION}] - 2026-09-07\n\n- A duplicate.\n", encoding="utf-8"
    )
    problems = release_state.check_changelog(VERSION, repo_root=repo)
    assert any("expected 1" in problem for problem in problems), problems


def test_a_missing_unreleased_heading_is_rejected(repo):
    text = (repo / "CHANGELOG.md").read_text(encoding="utf-8")
    (repo / "CHANGELOG.md").write_text(text.replace("## [Unreleased]\n\n", ""), encoding="utf-8")
    problems = release_state.check_changelog(VERSION, repo_root=repo)
    assert any("Unreleased" in problem for problem in problems), problems


def test_an_unreleased_heading_below_the_release_is_rejected(repo):
    (repo / "CHANGELOG.md").write_text(
        f"# Changelog\n\n## [{VERSION}] - 2026-09-08\n\n- A thing.\n\n## [Unreleased]\n",
        encoding="utf-8",
    )
    problems = release_state.check_changelog(VERSION, repo_root=repo)
    assert any("below" in problem for problem in problems), problems


# --- changelog link footer (#211) ------------------------------------------------------


def _changelog_with(old: str, new: str) -> str:
    assert old in CHANGELOG, old
    return CHANGELOG.replace(old, new)


def test_the_fixture_footer_passes(repo):
    assert release_state.check_changelog(VERSION, repo_root=repo) == []


def test_an_unreleased_link_still_comparing_from_the_previous_release_is_rejected(repo):
    """The #206 miss: the heading rolled, the `[Unreleased]` definition did not."""
    (repo / "CHANGELOG.md").write_text(
        _changelog_with(f"compare/v{VERSION}...HEAD", f"compare/v{PREVIOUS}...HEAD"),
        encoding="utf-8",
    )
    problems = release_state.check_changelog(VERSION, repo_root=repo)
    assert any("`[Unreleased]`" in p and f"v{VERSION}...HEAD" in p for p in problems), problems


def test_a_missing_unreleased_link_is_rejected(repo):
    (repo / "CHANGELOG.md").write_text(
        _changelog_with(f"[Unreleased]: {CHANGELOG_BASE}/compare/v{VERSION}...HEAD\n", ""),
        encoding="utf-8",
    )
    problems = release_state.check_changelog(VERSION, repo_root=repo)
    assert any("no `[Unreleased]:` link" in p for p in problems), problems


def test_a_missing_release_link_is_rejected(repo):
    """The other half of the #206 miss: `[X.Y.Z]` had no definition at all."""
    (repo / "CHANGELOG.md").write_text(
        _changelog_with(f"[{VERSION}]: {CHANGELOG_BASE}/compare/v{PREVIOUS}...v{VERSION}\n", ""),
        encoding="utf-8",
    )
    problems = release_state.check_changelog(VERSION, repo_root=repo)
    assert any(f"no `[{VERSION}]:` link" in p for p in problems), problems


def test_a_release_link_comparing_from_the_wrong_release_is_rejected(repo):
    (repo / "CHANGELOG.md").write_text(
        _changelog_with(f"compare/v{PREVIOUS}...v{VERSION}", f"compare/v1.0.0...v{VERSION}"),
        encoding="utf-8",
    )
    problems = release_state.check_changelog(VERSION, repo_root=repo)
    assert any(f"`[{VERSION}]`" in p and f"v{PREVIOUS}...v{VERSION}" in p for p in problems), (
        problems
    )


def test_a_link_to_another_repository_is_rejected(repo):
    (repo / "CHANGELOG.md").write_text(
        _changelog_with(
            f"[Unreleased]: {CHANGELOG_BASE}/", "[Unreleased]: https://github.com/someone/amicus/"
        ),
        encoding="utf-8",
    )
    problems = release_state.check_changelog(VERSION, repo_root=repo)
    assert any("`[Unreleased]`" in p for p in problems), problems


def test_a_duplicate_link_definition_is_rejected(repo):
    """Markdown resolves a duplicated label to its FIRST definition, so a correct second one
    would hide behind a stale first one; the check reports the duplicate instead."""
    (repo / "CHANGELOG.md").write_text(
        _changelog_with(
            "[Unreleased]:",
            f"[Unreleased]: {CHANGELOG_BASE}/compare/v{PREVIOUS}...HEAD\n[Unreleased]:",
        ),
        encoding="utf-8",
    )
    problems = release_state.check_changelog(VERSION, repo_root=repo)
    assert any("2 `[Unreleased]:` links" in p for p in problems), problems


@pytest.mark.parametrize(
    "stale_label",
    ["[unreleased]:", "[UNRELEASED]:", "[ Unreleased ]:", "   [Unreleased]:"],
    ids=["lowercase", "uppercase", "padded", "indented"],
)
def test_a_stale_definition_markdown_would_match_is_a_duplicate(repo, stale_label):
    """CommonMark matches labels case-insensitively with whitespace collapsed, and still
    reads a definition indented up to three spaces, so each variant here is the definition a
    renderer resolves `[Unreleased]` to -- and it is stale."""
    (repo / "CHANGELOG.md").write_text(
        _changelog_with(
            "[Unreleased]:",
            f"{stale_label} {CHANGELOG_BASE}/compare/v{PREVIOUS}...HEAD\n[Unreleased]:",
        ),
        encoding="utf-8",
    )
    problems = release_state.check_changelog(VERSION, repo_root=repo)
    assert any("2 `[Unreleased]:` links" in p for p in problems), problems


def test_a_correct_definition_in_another_case_is_accepted(repo):
    """The same normalization cuts the other way: `[unreleased]:` DOES define `[Unreleased]`."""
    (repo / "CHANGELOG.md").write_text(
        _changelog_with("[Unreleased]:", "[unreleased]:"), encoding="utf-8"
    )
    assert release_state.check_changelog(VERSION, repo_root=repo) == []


def test_a_first_release_links_to_its_tag(repo):
    """With no earlier dated section there is nothing to compare from, so the release's link
    is the tag page -- the form `[0.1.0]` has."""
    (repo / "CHANGELOG.md").write_text(
        f"# Changelog\n\n## [Unreleased]\n\n## [{VERSION}] - 2026-09-08\n\n- A thing.\n\n"
        f"[Unreleased]: {CHANGELOG_BASE}/compare/v{VERSION}...HEAD\n"
        f"[{VERSION}]: {CHANGELOG_BASE}/releases/tag/v{VERSION}\n",
        encoding="utf-8",
    )
    assert release_state.check_changelog(VERSION, repo_root=repo) == []


def test_a_first_release_with_a_compare_link_is_rejected(repo):
    (repo / "CHANGELOG.md").write_text(
        f"# Changelog\n\n## [Unreleased]\n\n## [{VERSION}] - 2026-09-08\n\n- A thing.\n\n"
        f"[Unreleased]: {CHANGELOG_BASE}/compare/v{VERSION}...HEAD\n"
        f"[{VERSION}]: {CHANGELOG_BASE}/compare/v{PREVIOUS}...v{VERSION}\n",
        encoding="utf-8",
    )
    problems = release_state.check_changelog(VERSION, repo_root=repo)
    assert any(f"releases/tag/v{VERSION}" in p for p in problems), problems


def test_the_repository_changelog_footer_matches_its_declared_version():
    """The real file, not a fixture: `main` must satisfy the footer check for the version it
    declares, which is the state every release PR is checked against."""
    root = _SCRIPT.parent.parent
    version = release_state.declared_version(root)
    problems = [p for p in release_state.check_changelog(version, repo_root=root) if "link" in p]
    assert problems == [], problems


# --- uv.lock ---------------------------------------------------------------------------


def test_a_stale_lockfile_is_rejected(repo):
    problems = release_state.check_lock(repo_root=repo, run=_lock_stale)
    assert any("uv lock --check" in problem for problem in problems), problems


def test_a_missing_uv_binary_is_reported_rather_than_skipped(repo):
    def run(*args, **kwargs):
        raise FileNotFoundError("uv")

    problems = release_state.check_lock(repo_root=repo, run=run)
    assert any("could not run" in problem for problem in problems), problems


# --- the tag and the evidence it carries -----------------------------------------------


def _check_tag(**overrides):
    kwargs = {
        "commit": COMMIT,
        "object_type": "tag",
        "peeled_commit": COMMIT,
        "message": json.dumps(_record(), indent=2),
    }
    kwargs.update(overrides)
    return release_state.check_tag(f"v{VERSION}", **kwargs)


def test_an_annotated_tag_carrying_a_complete_record_is_accepted():
    assert _check_tag() == []


def test_a_lightweight_tag_is_rejected():
    problems = _check_tag(object_type="commit")
    assert any("lightweight" in problem for problem in problems), problems


def test_a_tag_pointing_at_another_commit_is_rejected():
    problems = _check_tag(peeled_commit="c" * 40)
    assert any("points at" in problem for problem in problems), problems


def test_an_empty_tag_message_is_rejected():
    problems = _check_tag(message="   \n")
    assert any("empty" in problem for problem in problems), problems


def test_a_prose_tag_message_is_rejected():
    problems = _check_tag(message="Release 1.2.3\n")
    assert any("not the JSON evidence record" in problem for problem in problems), problems


def test_a_json_message_that_is_not_an_object_is_rejected():
    problems = _check_tag(message="[1, 2, 3]")
    assert any("not an object" in problem for problem in problems), problems


def test_a_record_naming_another_commit_is_rejected():
    problems = _check_tag(message=json.dumps(_record(commit="c" * 40)))
    assert any("commit" in problem for problem in problems), problems


def test_a_record_with_a_failed_suite_is_rejected():
    record = _record()
    record["backends"]["pi"]["exit_status"] = 1
    problems = _check_tag(message=json.dumps(record))
    assert any("exit_status" in problem for problem in problems), problems


def test_a_record_missing_a_backend_is_rejected():
    record = _record()
    del record["backends"]["claude"]
    problems = _check_tag(message=json.dumps(record))
    assert any("claude" in problem for problem in problems), problems


def test_a_three_suite_record_without_pi_is_rejected():
    record = _record()
    del record["backends"]["pi"]
    problems = _check_tag(message=json.dumps(record))
    assert any("pi" in problem for problem in problems), problems


def test_a_record_taken_on_a_dirty_tree_is_rejected():
    problems = _check_tag(message=json.dumps(_record(tree_clean=False)))
    assert any("dirty" in problem for problem in problems), problems


def test_a_signed_tag_keeps_its_record_readable():
    """Rule 20 does not require a signature, and must not break on one either."""
    message = (
        json.dumps(_record(), indent=2)
        + "\n-----BEGIN PGP SIGNATURE-----\nnot-a-real-signature\n-----END PGP SIGNATURE-----\n"
    )
    assert _check_tag(message=message) == []


def test_freshness_is_deliberately_not_checked_after_tagging():
    """An old but otherwise valid record still publishes.

    A tag is immutable. If queue time or a slow deployment approval could age a record past a
    window, a legitimate tag would become permanently unpublishable. Freshness is enforced
    locally, before the tag exists, by `record_live_gate_evidence.validate`.
    """
    stale = _record(recorded_at="2020-01-01T00:00:00+00:00")
    assert _check_tag(message=json.dumps(stale)) == []


# --- the tag name ----------------------------------------------------------------------


@pytest.mark.parametrize("tag", ["1.2.3", "v1.2", "release-1.2.3", "v1.2.3-rc1", "v1.2.3\n"])
def test_a_tag_that_is_not_vX_Y_Z_is_rejected(tag):
    version, problems = release_state.version_for_tag(tag)
    assert version is None
    assert problems


def test_a_well_formed_tag_yields_its_version():
    assert release_state.version_for_tag("v1.2.3") == ("1.2.3", [])


# --- deprecation windows ---------------------------------------------------------------


def _set_window(repo: Path, old: str, new: str) -> None:
    path = repo / release_state.DEPRECATIONS_PATH
    text = path.read_text(encoding="utf-8")
    assert old in text, f"known positive: the fixture no longer carries {old!r}"
    path.write_text(text.replace(old, new), encoding="utf-8")


def _tree(repo: Path) -> list[str]:
    return release_state.check_tree(VERSION, repo_root=repo, run=_lock_ok, git=_consistent_git)


def test_a_deprecation_dated_after_the_release_is_rejected(repo):
    """#98: `since` names an unreleased version when the work lands. If the next release is
    not that version, the marker would publish a deprecation that never took effect."""
    _set_window(repo, 'since="1.2.0"', 'since="1.3.0"')
    problems = _tree(repo)
    assert len(problems) == 1 and "deprecated since 1.3.0" in problems[0]


def test_a_window_whose_since_is_this_release_is_accepted(repo):
    _set_window(repo, 'since="1.2.0"', f'since="{VERSION}"')
    assert _tree(repo) == []


def test_windows_compare_numerically_not_as_strings(repo):
    """As strings, "1.10.0" sorts before "1.2.3"; only a numeric comparison rejects it."""
    _set_window(repo, 'since="1.2.0"', 'since="1.10.0"')
    assert any("deprecated since 1.10.0" in p for p in _tree(repo))


def test_a_release_at_the_removal_version_with_the_tool_still_listed_is_rejected(repo):
    _set_window(repo, 'removal_at_or_after="1.4.0"', f'removal_at_or_after="{VERSION}"')
    problems = _tree(repo)
    assert len(problems) == 1 and f"at or past its removal_at_or_after {VERSION}" in problems[0]


def test_a_window_with_a_trailing_newline_is_rejected(repo):
    _set_window(repo, 'since="1.2.0"', 'since="1.2.0\\n"')
    assert any("must be X.Y.Z" in p for p in _tree(repo)), _tree(repo)


def test_a_version_with_a_trailing_newline_is_rejected_by_the_cli(repo, capsys):
    (repo / "pyproject.toml").write_text(
        '[project]\nname = "amicus"\nversion = "1.2.3\\n"\n', encoding="utf-8"
    )
    assert release_state.main([], repo_root=repo) == 1
    assert "is not X.Y.Z" in capsys.readouterr().err


def test_an_empty_table_is_accepted(repo):
    (repo / release_state.DEPRECATIONS_PATH).write_text(
        "DEPRECATED_TOOLS: dict[str, ToolDeprecation] = {}\n", encoding="utf-8"
    )
    assert _tree(repo) == []


def test_a_missing_table_file_is_rejected_rather_than_read_as_no_deprecations(repo):
    (repo / release_state.DEPRECATIONS_PATH).unlink()
    assert any("could not read" in p for p in _tree(repo))


def test_a_table_the_parser_cannot_find_is_rejected(repo):
    _set_window(repo, "DEPRECATED_TOOLS:", "RENAMED_TABLE:")
    assert any("no literal `DEPRECATED_TOOLS` dict" in p for p in _tree(repo))


def test_a_window_that_is_not_a_literal_is_rejected(repo):
    _set_window(repo, 'since="1.2.0"', "since=SINCE")
    assert any("literal `since` and `removal_at_or_after`" in p for p in _tree(repo))


# --- backend deprecation windows (`DEPRECATED_BACKENDS`) --------------------------------


def _set_backend_window(repo: Path, old: str, new: str) -> None:
    path = repo / release_state.BACKEND_DEPRECATIONS_PATH
    text = path.read_text(encoding="utf-8")
    assert old in text, f"known positive: the fixture no longer carries {old!r}"
    path.write_text(text.replace(old, new), encoding="utf-8")


def test_the_unmodified_backend_window_is_read_and_accepted(repo):
    """The known positive the rejections below rely on: the fixture's backend entry is read,
    and a release inside its window passes."""
    windows, problems = release_state.deprecation_windows(
        repo,
        rel_path=release_state.BACKEND_DEPRECATIONS_PATH,
        table_name="DEPRECATED_BACKENDS",
    )
    assert problems == [] and windows == {"old_backend": ("1.1.0", "1.3.0")}
    assert _tree(repo) == []


def test_a_backend_deprecation_dated_after_the_release_is_rejected(repo):
    _set_backend_window(repo, 'since="1.1.0"', 'since="1.3.0"')
    problems = _tree(repo)
    assert len(problems) == 1 and "old_backend is marked deprecated since 1.3.0" in problems[0]


def test_a_release_at_the_removal_version_with_the_backend_still_listed_is_rejected(repo):
    _set_backend_window(repo, 'removal_at_or_after="1.3.0"', f'removal_at_or_after="{VERSION}"')
    problems = _tree(repo)
    assert len(problems) == 1 and (
        f"old_backend still ships at {VERSION}, at or past its removal_at_or_after" in problems[0]
    )


def test_a_backend_window_that_is_not_a_literal_is_rejected(repo):
    _set_backend_window(repo, 'since="1.1.0"', "since=SINCE")
    assert any("DEPRECATED_BACKENDS` entry needs a literal" in p for p in _tree(repo)), _tree(repo)


def test_a_missing_backend_table_file_is_rejected_rather_than_read_as_no_deprecations(repo):
    (repo / release_state.BACKEND_DEPRECATIONS_PATH).unlink()
    assert any(
        f"could not read {release_state.BACKEND_DEPRECATIONS_PATH}" in p for p in _tree(repo)
    )


def test_a_backend_table_the_parser_cannot_find_is_rejected(repo):
    _set_backend_window(repo, "DEPRECATED_BACKENDS:", "RENAMED_TABLE:")
    assert any("no literal `DEPRECATED_BACKENDS` dict" in p for p in _tree(repo))


def test_an_empty_backend_table_is_accepted(repo):
    (repo / release_state.BACKEND_DEPRECATIONS_PATH).write_text(
        "DEPRECATED_BACKENDS: dict[str, ToolDeprecation] = {}\n", encoding="utf-8"
    )
    assert _tree(repo) == []


def test_a_window_that_is_not_a_version_is_rejected(repo):
    _set_window(repo, 'since="1.2.0"', 'since="soon"')
    assert any("must be X.Y.Z" in p for p in _tree(repo))


# --- the legacy environment window -------------------------------------------------------


def _set_removal(repo: Path, version: str) -> None:
    (repo / release_state.LEGACY_ENV_SPEC_PATH).write_text(
        f'LEGACY_REMOVAL_VERSION = "{version}"\n', encoding="utf-8"
    )


def _set_declarations(repo: Path, source: str) -> None:
    (repo / release_state.GLOBAL_ENV_PATH).write_text(source, encoding="utf-8")


def test_the_static_read_sees_which_declarations_carry_legacy_names(repo):
    """The instrument, before the predicate: a helper call and a tuple of f-strings both
    count as declaring aliases (the first because it cannot be evaluated, the second by
    value); an absent argument and an empty tuple both count as none."""
    removal, declared, problems = release_state.legacy_env_state(repo)
    assert problems == []
    assert removal == LEGACY_REMOVAL
    assert declared == {
        "AMICUS_TIMEOUT": True,
        "AMICUS_BIN": True,
        "AMICUS_BACKENDS": False,
        "AMICUS_TASKS": False,
    }


def test_a_release_at_the_legacy_removal_version_with_aliases_declared_is_rejected(repo):
    _set_removal(repo, VERSION)
    problems = _tree(repo)
    assert len(problems) == 1
    assert f"at or past LEGACY_REMOVAL_VERSION {VERSION}" in problems[0]
    assert (
        "AMICUS_TIMEOUT, AMICUS_BIN" in problems[0] or "AMICUS_BIN, AMICUS_TIMEOUT" in problems[0]
    )
    assert "AMICUS_BACKENDS" not in problems[0]


def test_a_release_past_the_legacy_removal_version_with_aliases_declared_is_rejected(repo):
    _set_removal(repo, "1.0.0")
    assert any("still declare legacy names" in p for p in _tree(repo))


def test_removal_versions_compare_numerically_not_as_strings(repo):
    """As strings "1.10.0" > "1.2.3", so a string comparison would reject this release."""
    _set_removal(repo, "1.10.0")
    assert _tree(repo) == []


def test_a_release_past_the_removal_version_with_no_aliases_left_is_accepted(repo):
    _set_removal(repo, "1.0.0")
    _set_declarations(
        repo,
        'GLOBAL_ENV = EnvNamespace(prefix="AMICUS_", vars=(EnvVar("AMICUS_A", "a"),'
        ' EnvVar("AMICUS_B", "b", None, ()), EnvVar("AMICUS_C", "c", legacy=[])))\n',
    )
    assert _tree(repo) == []


def test_a_legacy_removal_version_with_a_trailing_newline_is_rejected(repo):
    _set_removal(repo, "2.0.0\\n")
    assert any("must be X.Y.Z" in p for p in _tree(repo)), _tree(repo)


def test_a_legacy_argument_the_parser_cannot_evaluate_counts_as_declared(repo):
    """Fail closed: `legacy=NAMES` might be empty at runtime, but the script cannot know."""
    _set_removal(repo, "1.0.0")
    _set_declarations(
        repo, 'GLOBAL_ENV = EnvNamespace(vars=(EnvVar("AMICUS_A", "a", None, legacy=NAMES),))\n'
    )
    assert any("AMICUS_A" in p and "still declare legacy names" in p for p in _tree(repo))


@pytest.mark.parametrize(
    "declaration",
    [
        'EnvVar("AMICUS_A", "a", *TAIL)',
        'EnvVar("AMICUS_A", "a", **FIELDS)',
        'EnvVar("AMICUS_A", *REST)',
    ],
)
def test_an_unpacked_argument_counts_as_declaring_aliases(repo, declaration):
    """Copilot review finding on PR #107: `EnvVar("AMICUS_A", "a", *TAIL)` with
    `TAIL = (None, ("OLD_A",))` is a runtime alias the AST shows as three positional nodes.
    Anything unpacked into the call is treated as legacy-bearing."""
    _set_removal(repo, "1.0.0")
    _set_declarations(repo, f"GLOBAL_ENV = EnvNamespace(vars=({declaration},))\n")
    _, declared, _ = release_state.legacy_env_state(repo)
    assert declared == {"AMICUS_A": True}
    assert any("AMICUS_A" in p and "still declare legacy names" in p for p in _tree(repo))


def test_a_duplicate_name_cannot_hide_an_earlier_alias(repo):
    """Codex review finding (2026-09-14): a last-write-wins read would see only the second,
    alias-free declaration, while `EnvNamespace.var()` resolves the first. The scan ORs the
    flags and reports the duplicate itself, even before the removal version is reached."""
    _set_declarations(
        repo,
        'GLOBAL_ENV = EnvNamespace(vars=(EnvVar("AMICUS_A", "a", None, ("OLD_A",)),'
        ' EnvVar("AMICUS_A", "a again"),))\n',
    )
    _, declared, problems = release_state.legacy_env_state(repo)
    assert declared == {"AMICUS_A": True}
    assert any("AMICUS_A is declared more than once" in p for p in problems)
    _set_removal(repo, "1.0.0")
    assert any("AMICUS_A" in p and "still declare legacy names" in p for p in _tree(repo))


def test_a_missing_removal_version_is_rejected_rather_than_read_as_never(repo):
    (repo / release_state.LEGACY_ENV_SPEC_PATH).write_text("X = 1\n", encoding="utf-8")
    assert any("no literal `LEGACY_REMOVAL_VERSION`" in p for p in _tree(repo))


def test_a_removal_version_that_is_not_x_y_z_is_rejected(repo):
    _set_removal(repo, "soon")
    assert any("must be X.Y.Z" in p for p in _tree(repo))


def test_a_missing_declaration_module_is_rejected(repo):
    (repo / release_state.GLOBAL_ENV_PATH).unlink()
    _set_removal(repo, "1.0.0")
    assert any("could not read" in p for p in _tree(repo))


# --- this repository -------------------------------------------------------------------


def test_this_repository_s_version_literals_all_agree():
    """The literals must agree on every commit, so this runs against the real tree.

    Deliberately NOT the whole tree predicate. `check_changelog` does not hold on an ordinary
    commit and is not supposed to: `docs/RELEASING.md` step 2 rolls `## [Unreleased]` into a
    dated section in the release PR, so between releases there is no dated section for the
    version `pyproject.toml` declares. Asserting the full predicate here would either fail on
    `main` or force the changelog to be rolled over early, which is the state the release PR
    exists to create. `check_lock` is excluded for a different reason: `uv lock --check` is
    already a pre-commit hook, and re-running it here would spend a resolver call per test
    run to re-prove what that hook proves.
    """
    repo_root = Path(__file__).resolve().parent.parent
    version = release_state.declared_version(repo_root)
    problems = release_state.check_version_literals(version, repo_root=repo_root)
    assert problems == [], "; ".join(problems)


def test_the_static_read_of_the_deprecation_table_matches_the_runtime_table():
    """The script reads `DEPRECATED_TOOLS` with `ast` because the `verify` job cannot import
    amicus. This is what keeps that read honest: a table rewritten into a shape the parser
    misses fails here, instead of passing the release predicate as an empty table would."""
    from amicus.tools import _meta

    repo_root = Path(__file__).resolve().parent.parent
    windows, problems = release_state.deprecation_windows(repo_root)
    assert problems == [], "; ".join(problems)
    assert windows == {
        name: (deprecation.since, deprecation.removal_at_or_after)
        for name, deprecation in _meta.DEPRECATED_TOOLS.items()
    }


def test_the_static_read_of_the_backend_deprecation_table_matches_the_runtime_table():
    """The production table is empty; the synthetic backend windows above cover positives."""
    from amicus import backends

    repo_root = Path(__file__).resolve().parent.parent
    windows, problems = release_state.deprecation_windows(
        repo_root,
        rel_path=release_state.BACKEND_DEPRECATIONS_PATH,
        table_name="DEPRECATED_BACKENDS",
    )
    assert problems == [], "; ".join(problems)
    assert windows == {}
    assert windows == {
        name: (deprecation.since, deprecation.removal_at_or_after)
        for name, deprecation in backends.DEPRECATED_BACKENDS.items()
    }


def test_the_static_reader_finds_an_entry_written_the_way_the_real_table_writes_them(tmp_path):
    """The shipped table is empty since `amicus_dry_run` was removed (#204), so the
    comparison above is `{} == {}` and proves nothing by itself. This is its known positive:
    the same source shape the table used, in a scratch tree, must be read back, or the
    release predicate would pass a real deprecation as though the table were empty."""
    meta = tmp_path / release_state.DEPRECATIONS_PATH
    meta.parent.mkdir(parents=True)
    meta.write_text(
        "DEPRECATED_TOOLS: dict[str, ToolDeprecation] = {\n"
        '    "amicus_old": ToolDeprecation(\n'
        '        since="0.5.0",\n'
        '        removal_at_or_after="0.7.0",\n'
        '        replaced_by="amicus_new",\n'
        '        migration=("Call amicus_new " "instead."),\n'
        "    ),\n"
        "}\n"
    )
    backends = tmp_path / release_state.BACKEND_DEPRECATIONS_PATH
    backends.parent.mkdir(parents=True)
    backends.write_text("DEPRECATED_BACKENDS: dict[str, ToolDeprecation] = {}\n")
    windows, problems = release_state.deprecation_windows(tmp_path)
    assert problems == [] and windows == {"amicus_old": ("0.5.0", "0.7.0")}
    assert release_state.check_deprecations("0.6.0", repo_root=tmp_path) == []
    assert release_state.check_deprecations("0.7.0", repo_root=tmp_path) != []
    # An empty literal table, which is what ships, reads as no windows and no problems.
    meta.write_text("DEPRECATED_TOOLS: dict[str, ToolDeprecation] = {}\n")
    assert release_state.deprecation_windows(tmp_path) == ({}, [])


def test_the_static_read_of_the_env_declarations_matches_the_runtime_declarations():
    """Same reason as the deprecation table above: the script reads `EnvVar` calls with
    `ast`, so a declaration shape it misses must fail here, not pass the release predicate
    as an alias-free tree. Every declared name and whether it carries aliases must agree
    with what amicus itself resolves at runtime.

    Since #176 no real declaration carries an alias, so this comparison has no alias-bearing
    positive of its own: that the static read SEES an alias is proved by the synthetic
    fixtures above (`test_the_static_read_sees_which_declarations_carry_legacy_names` and the
    fail-closed cases), and this test's claim is narrowed to name-and-flag parity on the real
    tree. A `removed` tombstone must not read as an alias: it is a keyword the reader does
    not look at, which the last assertion pins."""
    from amicus import packaging
    from amicus.config.envspec import LEGACY_REMOVAL_VERSION

    repo_root = Path(__file__).resolve().parent.parent
    removal, declared, problems = release_state.legacy_env_state(repo_root)
    assert problems == [], "; ".join(problems)
    assert removal == LEGACY_REMOVAL_VERSION
    runtime_vars = packaging.declared_vars()
    runtime_names = [var.name for var in runtime_vars]
    # Compared as a sequence, not a dict: a dict would collapse a duplicate name the way the
    # static read refuses to (see test_a_duplicate_name_cannot_hide_an_earlier_alias).
    assert len(runtime_names) == len(set(runtime_names)), "runtime declares a name twice"
    runtime = {var.name: bool(var.legacy) for var in runtime_vars}
    assert declared == runtime
    assert not any(runtime.values()), "no alias is declared since #176"
    assert any(var.removed for var in runtime_vars), "the tombstones exist and are not aliases"


def test_this_repository_s_tree_passes_the_legacy_release_predicate():
    """The one legacy-window fact that holds on every commit, not only at a release. Before
    0.4.0 it held because the version was before `LEGACY_REMOVAL_VERSION`; from #176 on it
    holds because no declaration carries an alias, whatever the version."""
    repo_root = Path(__file__).resolve().parent.parent
    version = release_state.declared_version(repo_root)
    assert release_state.check_legacy_env(version, repo_root=repo_root) == []


# --- the real git path the workflow depends on -----------------------------------------


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True
    ).stdout.strip()


def _set_release(repo: Path, version: str) -> None:
    """Every rule-19 literal at `version`, `.mcp.json` pinning its own tag."""
    (repo / "pyproject.toml").write_text(
        f'[project]\nname = "amicus"\nversion = "{version}"\n', encoding="utf-8"
    )
    (repo / "src" / "amicus" / "__init__.py").write_text(
        f'"""amicus."""\n\n__version__ = "{version}"\n', encoding="utf-8"
    )
    for manifest in release_state.PLUGIN_MANIFESTS:
        (repo / manifest).write_text(
            json.dumps({"name": "amicus", "version": version}) + "\n", encoding="utf-8"
        )
    for mcp_manifest in release_state.MCP_MANIFESTS:
        (repo / mcp_manifest).write_text(_mcp_json(version), encoding="utf-8")


@pytest.fixture
def git_repo(repo, monkeypatch):
    """The fixture tree as a real git repository: a consistent v1.2.2, then the 1.2.3 release.

    v1.2.2 is a real annotated tag whose manifests and `.mcp.json` all name 1.2.2, so the
    marketplace pointer on the release commit names something `git` can actually verify.

    `check_lock` is stubbed out for this layer only: the fixture has no `uv.lock`, and running
    a real resolver here would test uv rather than the tag handling these tests exist for.
    The lock check has its own negative controls above, with an injected runner.
    """
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "test@example.invalid")
    _git(repo, "config", "user.name", "test")
    _set_release(repo, PREVIOUS)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "previous release")
    _git(repo, "tag", "-a", f"v{PREVIOUS}", "-m", "previous release")
    previous_sha = _git(repo, "rev-parse", "HEAD")

    _set_release(repo, VERSION)
    _write_marketplace(repo, _pointer(f"v{PREVIOUS}", previous_sha))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "release commit")
    monkeypatch.setattr(release_state, "check_lock", lambda **kwargs: [])
    return repo


def _tag_annotated(repo: Path, tag: str, record: dict, ref: str = "HEAD") -> None:
    message = repo / f".{tag}.json"
    message.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    _git(repo, "tag", "-a", tag, "-F", str(message), "--cleanup=verbatim", ref)
    message.unlink()


def test_main_accepts_a_real_annotated_tag_carrying_the_record(git_repo, tmp_path):
    head = _git(git_repo, "rev-parse", "HEAD")
    _tag_annotated(git_repo, f"v{VERSION}", _record(commit=head))
    summary = tmp_path / "summary.md"

    rc = release_state.main(
        ["--tag", f"v{VERSION}", "--commit", head, "--summary", str(summary)],
        repo_root=git_repo,
    )

    assert rc == 0
    text = summary.read_text(encoding="utf-8")
    assert "PASSED" in text
    # The summary must never let a reviewer read the record as proof the suites ran.
    assert "not an attestation" in text
    # It must also REPORT the pin check. The summary is the reviewer's whole decision
    # surface before approving an irreversible upload, so a check that ran silently is one
    # they cannot weigh -- under-reporting misleads as surely as over-claiming.
    assert "Install manifest: PASSED" in text
    assert ".mcp.json" in text


def test_main_rejects_a_real_lightweight_tag(git_repo, capsys):
    """A lightweight tag has no message, so it can carry no evidence at all."""
    head = _git(git_repo, "rev-parse", "HEAD")
    _git(git_repo, "tag", f"v{VERSION}", "HEAD")

    assert release_state.main(["--tag", f"v{VERSION}", "--commit", head], repo_root=git_repo) == 1
    assert "lightweight tag" in capsys.readouterr().err


def test_main_rejects_a_real_tag_whose_message_is_prose(git_repo, capsys):
    head = _git(git_repo, "rev-parse", "HEAD")
    _git(git_repo, "tag", "-a", f"v{VERSION}", "-m", f"Release {VERSION}", "HEAD")

    assert release_state.main(["--tag", f"v{VERSION}", "--commit", head], repo_root=git_repo) == 1
    assert "not the JSON evidence record" in capsys.readouterr().err


def test_main_rejects_a_real_tag_left_on_an_earlier_commit(git_repo, capsys):
    """The PR branch gained a commit after the evidence was taken."""
    head = _git(git_repo, "rev-parse", "HEAD")
    _tag_annotated(git_repo, f"v{VERSION}", _record(commit=head))
    _git(git_repo, "commit", "-q", "--allow-empty", "-m", "a later commit")
    later = _git(git_repo, "rev-parse", "HEAD")

    assert release_state.main(["--tag", f"v{VERSION}", "--commit", later], repo_root=git_repo) == 1
    err = capsys.readouterr().err
    assert "points at" in err, err
    assert "does not match HEAD" in err, err


def test_main_rejects_a_tag_that_does_not_exist(git_repo, capsys):
    head = _git(git_repo, "rev-parse", "HEAD")

    assert release_state.main(["--tag", "v9.9.9", "--commit", head], repo_root=git_repo) == 1
    assert "could not read tag" in capsys.readouterr().err


def test_main_checks_the_tree_alone_when_no_tag_is_given(git_repo):
    """The form `docs/RELEASING.md` step 3 runs: the release tag exists only locally.

    Against REAL git, not a stub. `.mcp.json` pins the release's own v1.2.3, which step 3
    creates locally before checking, and the marketplace points at the real, consistent
    v1.2.2. Both have to be found by `git` for this to pass.
    """
    head = _git(git_repo, "rev-parse", "HEAD")
    _tag_annotated(git_repo, f"v{VERSION}", _record(commit=head))
    assert release_state.main([], repo_root=git_repo) == 0


def _retag_previous(repo: Path, *, lightweight: bool = False, mcp_version: str = PREVIOUS) -> str:
    """Replace v1.2.2 with a tag on a new commit, returning that commit's SHA."""
    _git(repo, "tag", "-d", f"v{PREVIOUS}")
    _git(repo, "checkout", "-q", "-b", "previous", "HEAD~1")
    (repo / ".mcp.json").write_text(_mcp_json(mcp_version), encoding="utf-8")
    _git(repo, "commit", "-q", "--allow-empty", "-am", "retagged previous")
    if lightweight:
        _git(repo, "tag", f"v{PREVIOUS}")
    else:
        _git(repo, "tag", "-a", f"v{PREVIOUS}", "-m", "retagged previous")
    sha = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "-q", "main")
    return sha


def _check_pointer(repo: Path, sha: str) -> list[str]:
    _write_marketplace(repo, _pointer(f"v{PREVIOUS}", sha))
    return release_state.check_marketplace(VERSION, repo_root=repo)


def test_a_real_consistent_pointer_is_accepted(git_repo):
    """Positive control for the real-git pointer checks below."""
    previous_sha = _git(git_repo, "rev-parse", f"v{PREVIOUS}^{{commit}}")
    assert _check_pointer(git_repo, previous_sha) == []


def test_a_historical_tag_without_agent_plugins_root_manifests_is_accepted(git_repo):
    """Tags at or below LAST_PRE_AGENT_PLUGINS_VERSION predate root plugin.json and mcp.json."""
    historical = release_state.LAST_PRE_AGENT_PLUGINS_VERSION
    _git(git_repo, "checkout", "-q", "-b", "historical", "HEAD~1")
    _set_release(git_repo, historical)
    (git_repo / "plugin.json").unlink()
    (git_repo / "mcp.json").unlink()
    _git(git_repo, "commit", "-q", "-am", "historical release without agent-plugins root files")
    _git(git_repo, "tag", "-a", f"v{historical}", "-m", "historical")
    sha = _git(git_repo, "rev-parse", "HEAD")
    _git(git_repo, "checkout", "-q", "main")
    _write_marketplace(git_repo, _pointer(f"v{historical}", sha))
    assert release_state.check_marketplace(VERSION, repo_root=git_repo) == []


@pytest.mark.parametrize("missing", ["plugin.json", "mcp.json"])
def test_a_post_adoption_tag_missing_a_root_manifest_is_rejected(git_repo, missing):
    """Tags after LAST_PRE_AGENT_PLUGINS_VERSION must carry both root manifests unconditionally."""
    _git(git_repo, "tag", "-d", f"v{PREVIOUS}")
    _git(git_repo, "checkout", "-q", "-b", f"missing-{missing}", "HEAD~1")
    (git_repo / missing).unlink()
    _git(git_repo, "commit", "-q", "-am", f"drop {missing}")
    _git(git_repo, "tag", "-a", f"v{PREVIOUS}", "-m", f"missing {missing}")
    sha = _git(git_repo, "rev-parse", "HEAD")
    _git(git_repo, "checkout", "-q", "main")
    problems = _check_pointer(git_repo, sha)
    assert any(
        missing in problem and "missing or could not read" in problem for problem in problems
    ), problems


@pytest.mark.parametrize(
    ("skewed", "mutate", "expected"),
    [
        (
            "plugin.json",
            lambda text: text.replace(PREVIOUS, "1.2.1"),
            "declares '1.2.1'",
        ),
        (
            "mcp.json",
            lambda text: text.replace(f"@v{PREVIOUS}", "@v1.2.1"),
            "pins v1.2.1",
        ),
    ],
)
def test_a_post_adoption_tag_with_a_skewed_root_manifest_is_rejected(
    git_repo, skewed, mutate, expected
):
    """Presence alone is not enough: a skewed root plugin.json or mcp.json must be rejected."""
    _git(git_repo, "tag", "-d", f"v{PREVIOUS}")
    _git(git_repo, "checkout", "-q", "-b", f"skewed-{skewed}", "HEAD~1")
    target = git_repo / skewed
    target.write_text(mutate(target.read_text(encoding="utf-8")), encoding="utf-8")
    _git(git_repo, "commit", "-q", "-am", f"skew {skewed}")
    _git(git_repo, "tag", "-a", f"v{PREVIOUS}", "-m", f"skewed {skewed}")
    sha = _git(git_repo, "rev-parse", "HEAD")
    _git(git_repo, "checkout", "-q", "main")
    problems = _check_pointer(git_repo, sha)
    assert any(skewed in problem and expected in problem for problem in problems), problems


def test_a_pointer_at_a_skewed_tag_is_rejected(git_repo):
    """A tag whose .mcp.json names an earlier release, as every tag from v0.2.0 to v0.3.0 does."""
    sha = _retag_previous(git_repo, mcp_version="1.2.1")
    problems = _check_pointer(git_repo, sha)
    assert any("would run another release's server" in problem for problem in problems), problems


def test_a_sha_that_is_not_the_tag_s_commit_is_rejected(git_repo):
    """A host serves `sha` over a disagreeing `ref` silently, so the two must match."""
    problems = _check_pointer(git_repo, _git(git_repo, "rev-parse", "HEAD"))
    assert any("is not v1.2.2's commit" in problem for problem in problems), problems


def test_a_pointer_at_a_lightweight_tag_is_rejected(git_repo):
    sha = _retag_previous(git_repo, lightweight=True)
    problems = _check_pointer(git_repo, sha)
    assert any("not an annotated tag" in problem for problem in problems), problems


def test_a_pointer_at_a_missing_tag_is_rejected(git_repo):
    previous_sha = _git(git_repo, "rev-parse", f"v{PREVIOUS}^{{commit}}")
    _git(git_repo, "tag", "-d", f"v{PREVIOUS}")
    problems = _check_pointer(git_repo, previous_sha)
    assert any("does not exist in this checkout" in problem for problem in problems), problems


def _commit_all(repo: Path, message: str) -> str:
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


def test_base_mode_accepts_a_pointer_that_advances(git_repo):
    """The pull-request job: head's pointer checked against the base commit it merges into."""
    base = _git(git_repo, "rev-parse", "HEAD")
    # Advance to a real, consistent v1.2.3 released from the base commit.
    _tag_annotated(git_repo, f"v{VERSION}", _record(commit=base))
    _write_marketplace(git_repo, _pointer(f"v{VERSION}", base))
    _commit_all(git_repo, "pointer PR")
    assert release_state.main(["--base", base], repo_root=git_repo) == 0


def test_base_mode_rejects_a_pointer_that_retreats(git_repo, capsys):
    """R2 against real git: back to an older tag that is itself perfectly consistent."""
    base_head = _git(git_repo, "rev-parse", "HEAD")
    _tag_annotated(git_repo, f"v{VERSION}", _record(commit=base_head))
    _write_marketplace(git_repo, _pointer(f"v{VERSION}", base_head))
    base = _commit_all(git_repo, "pointer PR")
    previous_sha = _git(git_repo, "rev-parse", f"v{PREVIOUS}^{{commit}}")
    _write_marketplace(git_repo, _pointer(f"v{PREVIOUS}", previous_sha))
    _commit_all(git_repo, "rollback")
    assert release_state.main(["--base", base], repo_root=git_repo) == 1
    assert "moves its pointer back from v1.2.3 to v1.2.2" in capsys.readouterr().err


def test_main_rejects_a_pin_whose_tag_is_absent_from_a_real_repository(git_repo, capsys):
    """The negative control for the test above, also against real git.

    The fixture pins v1.2.3, which no tag names, so the checker must refuse -- proving the
    pass above came from finding v1.2.2 and not from the check being inert. The REASON is
    asserted, not just the exit code, so an unrelated failure cannot satisfy this.
    """
    assert release_state.main([], repo_root=git_repo) == 1
    assert "v1.2.3, which does not exist in this checkout" in capsys.readouterr().err


def test_a_real_tag_message_survives_git_cleanup_verbatim(git_repo):
    """The exact tagging command the runbook prescribes must round-trip the JSON.

    `git tag -F` applies a cleanup mode to the message. If it stripped or reflowed anything,
    the record would not parse back and every release would fail at `verify`.
    """
    head = _git(git_repo, "rev-parse", "HEAD")
    record = _record(commit=head)
    _tag_annotated(git_repo, f"v{VERSION}", record)

    message = _git(git_repo, "tag", "-l", "--format=%(contents)", f"v{VERSION}")
    assert json.loads(message) == record


# --- the evidence's CLI versions against the tagged tree (issue #582) --------------------

FIXES_ONLY_CHANGELOG = CHANGELOG.replace(
    f"## [{VERSION}] - 2026-09-08\n\n### Added\n\n- A thing.",
    f"## [{VERSION}] - 2026-09-08\n\n### Security\n\n- An unsafe thing.",
)


def test_the_static_read_of_the_cli_contracts_matches_the_runtime_sets():
    from amicus.backends.claude import contract as claude_contract
    from amicus.backends.codex import contract as codex_contract
    from amicus.backends.pi import contract as pi_contract

    sets, problems = release_state.supported_cli_sets(Path(__file__).resolve().parent.parent)
    assert problems == []
    assert sets == {
        "codex": codex_contract.SUPPORTED_VERSIONS,
        "claude": claude_contract.SUPPORTED_MAJORS,
        "pi": pi_contract.SUPPORTED_VERSIONS,
    }


@pytest.mark.parametrize(
    "text",
    [
        "SUPPORTED_VERSIONS = {(1, 0)}\n",
        "SUPPORTED_VERSIONS = frozenset(VERSIONS)\n",
        "SUPPORTED_VERSIONS = frozenset({(1, 'x')})\n",
        "SUPPORTED_VERSIONS = frozenset(set())\n",
        "OTHER = 1\n",
        "this is not python(\n",
    ],
)
def test_a_contract_this_cannot_read_is_a_problem_not_an_empty_set(repo, text):
    (repo / release_state.CLI_CONTRACTS["pi"][0]).write_text(text, encoding="utf-8")
    sets, problems = release_state.supported_cli_sets(repo)
    assert "pi" not in sets
    assert any("contract.py" in p for p in problems), problems


def _held(record, backend, latest, *, mode="fix", override=False):
    record["release"].update(mode=mode, changelog_override=override)
    record["release"]["backends"][backend]["latest"] = latest
    return record


def test_an_ordinary_release_on_every_latest_is_accepted(repo):
    assert release_state.check_release_selection(_record(), VERSION, repo_root=repo) == []


def test_a_fix_release_holding_below_an_unsupported_latest_is_accepted(repo):
    (repo / "CHANGELOG.md").write_text(FIXES_ONLY_CHANGELOG, encoding="utf-8")
    record = _held(_record(), "pi", "1.1.0")
    assert release_state.check_release_selection(record, VERSION, repo_root=repo) == []


def test_an_ordinary_release_below_latest_is_rejected(repo):
    record = _held(_record(), "pi", "1.1.0", mode="ordinary")
    problems = release_state.check_release_selection(record, VERSION, repo_root=repo)
    assert any("pi's evidence is on 1.0.0, below npm's latest 1.1.0" in p for p in problems)


def test_a_fix_release_holding_below_a_supported_latest_is_rejected(repo):
    (repo / "CHANGELOG.md").write_text(FIXES_ONLY_CHANGELOG, encoding="utf-8")
    record = _held(_record(), "codex", "1.1.0")  # the fixture's codex contract supports 1.1
    problems = release_state.check_release_selection(record, VERSION, repo_root=repo)
    assert any("codex is held at 1.0.0 below npm's latest 1.1.0" in p for p in problems)


def test_evidence_on_a_version_the_tagged_contract_does_not_support_is_rejected(repo):
    record = _record()
    for field in ("latest", "selected"):
        record["release"]["backends"]["claude"][field] = "3.0.0"
    problems = release_state.check_release_selection(record, VERSION, repo_root=repo)
    assert any("claude 3.0.0, which the evidence is on, is outside" in p for p in problems)


def test_a_deprecated_backend_may_be_behind_latest_in_an_ordinary_release(repo):
    deprecation = BACKEND_DEPRECATIONS.replace('"old_backend"', '"pi"')
    (repo / release_state.BACKEND_DEPRECATIONS_PATH).write_text(deprecation, encoding="utf-8")
    record = _held(_record(), "pi", "1.1.0", mode="ordinary")
    assert release_state.check_release_selection(record, VERSION, repo_root=repo) == []


def test_a_fix_release_without_the_override_needs_a_fixes_only_changelog(repo):
    """The fixture's section has `### Added`."""
    record = _held(_record(), "pi", "1.1.0")
    problems = release_state.check_release_selection(record, VERSION, repo_root=repo)
    assert any("section has `### Added`" in p for p in problems), problems
    record = _held(_record(), "pi", "1.1.0", override=True)
    assert release_state.check_release_selection(record, VERSION, repo_root=repo) == []


def test_the_summary_shows_the_mode_and_each_hold(git_repo, tmp_path):
    head = _git(git_repo, "rev-parse", "HEAD")
    record = _held(_record(commit=head), "pi", "1.1.0", override=True)
    _tag_annotated(git_repo, f"v{VERSION}", record)
    summary = tmp_path / "summary.md"
    args = ["--tag", f"v{VERSION}", "--commit", head, "--summary", str(summary)]
    assert release_state.main(args, repo_root=git_repo) == 0
    text = summary.read_text(encoding="utf-8")
    assert "- mode: fix release" in text
    assert "`--override-fix-changelog`" in text
    assert "- pi: evidence on 1.0.0, held below npm's latest 1.1.0" in text
    assert "- codex: evidence on 1.0.0\n" in text
    assert "not an attestation" in text


def test_main_rejects_a_tag_whose_hold_the_tagged_tree_does_not_allow(git_repo, capsys):
    head = _git(git_repo, "rev-parse", "HEAD")
    _tag_annotated(
        git_repo, f"v{VERSION}", _held(_record(commit=head), "pi", "1.1.0", mode="ordinary")
    )
    assert release_state.main(["--tag", f"v{VERSION}", "--commit", head], repo_root=git_repo) == 1
    assert "below npm's latest 1.1.0" in capsys.readouterr().err
