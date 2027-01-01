#!/usr/bin/env python
"""Check that a tree — and, at release time, the tag that names it — is releasable.

This is the release predicate the publish workflow reads. It answers two different kinds of
question, and the difference matters more than the code:

1. **Release-state coherence** (`check_tree`). Every version literal AGENTS.md rule 19
   covers (`docs/RELEASING.md` lists them),
   the root Agent Plugins manifests `plugin.json` and `mcp.json` (ADR 0059) among them,
   agrees with the version being released, `CHANGELOG.md` has exactly one dated section for
   that version with `## [Unreleased]` above it and footer links that follow the roll,
   `uv.lock` is current, `.mcp.json`'s and `mcp.json`'s pins
   name this release's tag and that tag resolves IN THIS CHECKOUT, the marketplace pointer
   is well formed, older than this release and consistent at its tag, every tool
   and backend deprecation window (`DEPRECATED_TOOLS` in `src/amicus/tools/_meta.py`,
   `DEPRECATED_BACKENDS` in `src/amicus/backends/__init__.py`) contains this release, and no
   `EnvVar` still declares a legacy name once this release reaches `LEGACY_REMOVAL_VERSION`
   (`src/amicus/config/envspec.py`). These are facts of the tagged tree (and, for the pin, of
   this checkout), so a green result here *proves* them.
   Nothing self-asserts.

   "In this checkout" is the exact claim, and it is deliberately not "on the remote". A
   local-only tag would satisfy this check while being unfetchable by the users the pin exists
   to serve. That gap is closed by where the check runs rather than by the check itself: the
   `verify` job checks out from GitHub with `fetch-depth: 0`, so the tags it sees are the
   remote's. Read a local pass as "my checkout has it", and the CI pass as "GitHub has it".

   `.mcp.json`'s and `mcp.json`'s pins ARE version literals: each names the release being
   made, because a plugin host installs the release tag and must launch that release's server
   (#117, ADR 0059).
   Before its tag is pushed, the release tag exists only locally, which `docs/RELEASING.md`
   step 3 creates before running this. `check_marketplace` covers the marketplace pointer,
   which names an EARLIER, internally consistent release: for Claude Code and Codex marketplace
   installs, that pointer—not `.mcp.json`—decides which snapshot a host installs, and it
   advances only after publishing.

   `check_tree_pre_tag` runs every one of these checks except the pinned tag's existence,
   for `scripts/release.py prepare` to report on the release PR before step 3 may create
   the tag. It is not part of the predicate: nothing in this script's CLI calls it.

2. **The live-gate assertion** (`check_tag`). AGENTS.md rule 20's evidence record, carried in
   the annotated tag's own message. A green result here proves only that a well-formed record
   naming *this* commit exists and asserts three passing suites. It does NOT prove the runs
   happened: the maintainer writes that record, and `scripts/record_live_gate_evidence.py`
   says so in its own docstring. This is a machine-checked maintainer assertion, not an
   attestation, and every document that mentions it must say so. Its `release` block is
   checked against the tagged tree as well (`check_release_selection`, issue #582): the CLI
   versions it names must be ones the tagged contracts support, a backend below npm's
   `latest` must be deprecated or held by a fix release whose `latest` the tagged contract
   does not support, and a fix release without the changelog override must have a changelog
   section of fixes only. The `latest` it records is the maintainer's observation of npm.

What this script cannot check at all, and what no CI job could: rule 19's procedural clauses.
Two PRs, an ordinary merge commit, the maintainer merging rather than an agent, the tag pushed
immediately after the merge. Those are conventions plus platform controls (the `v*` ruleset of
rule 21, the `pypi` environment reviewer), and calling this script "rule 19 enforcement" would
be exactly the false confidence issue #25 was filed about.

The evidence rides the annotated tag's message rather than a git note or a side ref, because
the tag is the object the rule-21 ruleset protects and the object whose push triggers the
publish. A separate ref would be a second, separately-pushed, separately-mutable thing, and
the window between pushing it and pushing the tag would be one more sequencing convention.

Freshness is deliberately NOT checked here. `record_live_gate_evidence.validate` enforces a
24-hour window locally, before the tag exists; applying it after tagging would let queue time
or a slow deployment approval turn a legitimate, immutable tag into one that can never be
published.

Usage:
    # Before tagging: tree only, version taken from pyproject.toml.
    uv run python scripts/check_release_state.py

    # In the publish workflow: tree, tag object and the evidence it carries.
    uv run python scripts/check_release_state.py --tag v1.2.3 --commit "$GITHUB_SHA" \
        --summary "$GITHUB_STEP_SUMMARY"

    # On a pull request: only the marketplace pointer, and its change from the base.
    uv run python scripts/check_release_state.py --base "$BASE_SHA"

Exits 0 when every check passes, 1 otherwise, printing each problem.

Pure stdlib (no deps): this script must run in a bare checkout without a synced environment.
"""

from __future__ import annotations

import argparse
import ast
import importlib.util
import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

REPO_ROOT = Path(__file__).resolve().parent.parent

# Use `fullmatch` with these, never `match`: `$` also matches before a trailing newline, so
# `match` accepts "1.2.3\n" (a Copilot finding on PR #384).
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
TAG_RE = re.compile(r"^v(?P<version>\d+\.\d+\.\d+)$")
_INIT_VERSION_RE = re.compile(r'^__version__ = "(?P<version>[^"]+)"$', re.MULTILINE)
_MCP_SOURCE_RE = re.compile(
    r"^git\+https://github\.com/briandconnelly/amicus\.git@v(?P<version>\d+\.\d+\.\d+)$"
)

# The repository `CHANGELOG.md`'s comparison-link footer points at (#211).
CHANGELOG_REPO_URL = "https://github.com/briandconnelly/amicus"
# CommonMark reads a link reference definition indented up to three spaces.
_LINK_DEFINITION_RE = re.compile(
    r"^ {0,3}\[(?P<label>[^\]]+)\]:[ \t]*(?P<url>\S+)[ \t]*$", re.MULTILINE
)
_DATED_HEADING_RE = re.compile(
    r"^## \[(?P<version>\d+\.\d+\.\d+)\] - \d{4}-\d{2}-\d{2}$", re.MULTILINE
)

MARKETPLACE_PATH = ".claude-plugin/marketplace.json"
MARKETPLACE_URL = "https://github.com/briandconnelly/amicus.git"
_PRE_AGENT_PLUGINS_PLUGIN_MANIFESTS: tuple[str, ...] = (
    ".claude-plugin/plugin.json",
    ".codex-plugin/plugin.json",
)
PLUGIN_MANIFESTS: tuple[str, ...] = (
    *_PRE_AGENT_PLUGINS_PLUGIN_MANIFESTS,
    "plugin.json",
)
_PRE_AGENT_PLUGINS_MCP_MANIFESTS: tuple[str, ...] = (".mcp.json",)
MCP_MANIFESTS: tuple[str, ...] = (*_PRE_AGENT_PLUGINS_MCP_MANIFESTS, "mcp.json")
# Last published release cut before root plugin.json and mcp.json were added (ADR 0059).
# Historical tags at or below this version are checked only for the pre-existing manifests;
# every tag above it must carry and match all three plugin.json files and both MCP manifests.
LAST_PRE_AGENT_PLUGINS_VERSION = "0.22.0"
# Until a self-consistent release tag exists the entry must stay "./", so "./" is accepted up
# to this version and never after it. Read from the tree, which a shallow checkout cannot fake.
PRE_ACTIVATION_MAX = "0.4.0"
_ENTRY_KEYS = frozenset({"name", "description", "source"})
_POINTER_KEYS = frozenset({"source", "url", "ref", "sha"})
_SHA_RE = re.compile(r"^[0-9a-f]{40}$")

# A signature block, if the maintainer signs the tag, follows the message. Cut it off rather
# than fail to parse: rule 20 does not require a signature, but it must not forbid one either.
_SIGNATURE_RE = re.compile(r"^-----BEGIN (?:PGP|SSH) SIGNATURE-----$", re.MULTILINE)


def _load_evidence_module():
    """Import `record_live_gate_evidence` by path; `scripts/` is not an importable package."""
    path = Path(__file__).resolve().parent / "record_live_gate_evidence.py"
    spec = importlib.util.spec_from_file_location("record_live_gate_evidence", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def declared_version(repo_root: Path = REPO_ROOT) -> str:
    """The version `pyproject.toml` declares — the one every other literal must match."""
    data = tomllib.loads((repo_root / "pyproject.toml").read_text(encoding="utf-8"))
    return str(data["project"]["version"])


def _json_field(repo_root: Path, relative: str, field: str) -> object:
    return json.loads((repo_root / relative).read_text(encoding="utf-8"))[field]


def _parts(version: str) -> tuple[int, ...]:
    """`"0.10.0"` as `(0, 10, 0)`, so versions compare numerically rather than as strings."""
    return tuple(int(part) for part in version.split("."))


def mcp_pin(
    repo_root: Path = REPO_ROOT, *, manifest: str = ".mcp.json"
) -> tuple[str | None, list[str]]:
    """The version an MCP manifest's `--from` source pins, and any problem with that source.

    This is its shape — this repo, over git, at some `vX.Y.Z`. `check_version_literals`
    requires the version to be the one being released; `check_mcp_pin_tag_exists` proves
    the tag is real, where a checkout with tags is available.
    """
    return _pin_from_text((repo_root / manifest).read_text(encoding="utf-8"), manifest=manifest)


def _pin_from_text(text: str, *, manifest: str = ".mcp.json") -> tuple[str | None, list[str]]:
    server = json.loads(text)
    args = server["mcpServers"]["amicus"]["args"]
    if "--from" not in args:
        return None, [f"{manifest} must install from an explicit `--from` source"]
    index = args.index("--from") + 1
    # A manifest ending in a bare `--from`, or carrying a non-string there, is malformed. Report
    # it as a release-state problem: this script is the release gate, so it must not crash with
    # an IndexError or TypeError on exactly the input it exists to reject.
    if index >= len(args):
        return None, [f"{manifest} has a trailing `--from` with no source after it"]
    source = args[index]
    if not isinstance(source, str):
        return None, [f"{manifest}'s `--from` source is {source!r}, which is not a string"]
    match = _MCP_SOURCE_RE.fullmatch(source)
    if match is None:
        return None, [
            f"{manifest} installs {source!r}, which is not this repository at a vX.Y.Z tag"
        ]
    return match.group("version"), []


def check_mcp_pin_tag_exists(
    *,
    repo_root: Path = REPO_ROOT,
    git: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> list[str]:
    """The tag each MCP manifest sends users to must actually exist. No exceptions.

    The pin names the release being made, so before the push this passes only because
    `docs/RELEASING.md` step 3 creates the annotated tag locally first. That keeps this check
    unconditional: there is deliberately no pre-tag exception, because an exception keyed on
    `git tag -l` would read a `--no-tags` or shallow checkout as a repository with no releases.
    Requiring the tag turns that case into a loud, actionable failure — create the local tag,
    or fetch your tags — instead of a silent pass.

    A tagless checkout therefore FAILS here rather than passing, which is the intended
    behaviour and why `publish.yml` sets `fetch-depth: 0`.
    """
    problems: list[str] = []
    checked_tags: set[str] = set()
    for manifest in MCP_MANIFESTS:
        pinned, pin_problems = mcp_pin(repo_root, manifest=manifest)
        if pinned is None:
            problems.extend(pin_problems)
            continue

        tag = f"v{pinned}"
        if tag in checked_tags:
            continue
        checked_tags.add(tag)
        try:
            proc = git(
                ["git", "rev-parse", "--verify", "--quiet", f"refs/tags/{tag}"],
                cwd=repo_root,
                capture_output=True,
                text=True,
                check=False,
            )
        except OSError as exc:  # git missing: report it rather than silently skipping the check
            problems.append(f"could not check whether {tag} exists: {exc}")
            continue
        if proc.returncode != 0:
            problems.append(
                f"{manifest} pins {tag}, which does not exist in this checkout; users installing "
                f"from this manifest would get an unresolvable ref. If {tag} is a real release, "
                "this checkout is missing its tags — fetch them and re-run."
            )
    return problems


def check_version_literals(version: str, *, repo_root: Path = REPO_ROOT) -> list[str]:
    """Every rule-19 literal, both MCP manifests' pins included, must equal `version`.

    `tests/test_packaging.py` already asserts these agree with each other on every PR. This
    checks them against the version actually being released, on the tagged tree, in the
    workflow that publishes — which is the part CI never ran, because `ci.yml` triggers on
    pushes to `main` and on pull requests, never on a tag.

    `.mcp.json` and `mcp.json` are among them: each pins this release's own tag (#117).
    """
    problems: list[str] = []

    declared = declared_version(repo_root)
    if declared != version:
        problems.append(f"pyproject.toml declares version {declared!r}, expected {version!r}")

    init_text = (repo_root / "src/amicus/__init__.py").read_text(encoding="utf-8")
    match = _INIT_VERSION_RE.search(init_text)
    if match is None:
        problems.append('src/amicus/__init__.py has no `__version__ = "..."` line')
    elif match.group("version") != version:
        problems.append(
            f"src/amicus/__init__.py declares {match.group('version')!r}, expected {version!r}"
        )

    for manifest in PLUGIN_MANIFESTS:
        found = _json_field(repo_root, manifest, "version")
        if found != version:
            problems.append(f"{manifest} declares {found!r}, expected {version!r}")

    for manifest in MCP_MANIFESTS:
        pinned, pin_problems = mcp_pin(repo_root, manifest=manifest)
        problems += pin_problems
        if pinned is not None and pinned != version:
            problems.append(
                f"{manifest} pins v{pinned}, expected v{version}: the pin names its own release, "
                "so a host installing this tag runs the server its skills were written for"
            )

    return problems


def marketplace_source(
    version: str, *, repo_root: Path = REPO_ROOT, text: str | None = None
) -> tuple[str | dict | None, list[str]]:
    """The marketplace entry's `source`, and every shape problem with the file.

    The root is checked only for `name` and `plugins`, because nothing else there can change
    which snapshot a host installs. The plugin entry and its source are closed: an unlisted
    key there fails, since `version`, `strict` or a component key could change what runs.
    `source` is either `"./"`, accepted only up to `PRE_ACTIVATION_MAX`, or a pointer at
    this repository by `ref` and `sha`.
    """
    if text is None:
        text = (repo_root / MARKETPLACE_PATH).read_text(encoding="utf-8")
    data = json.loads(text)
    if not isinstance(data, dict) or data.get("name") != "amicus":
        return None, [f'{MARKETPLACE_PATH} must be an object whose `name` is "amicus"']
    plugins = data.get("plugins")
    if not isinstance(plugins, list) or len(plugins) != 1 or not isinstance(plugins[0], dict):
        return None, [f"{MARKETPLACE_PATH} must list exactly one plugin"]
    entry = plugins[0]
    problems: list[str] = []
    if set(entry) != _ENTRY_KEYS:
        problems.append(
            f"{MARKETPLACE_PATH}'s plugin entry has keys {sorted(entry)}, expected exactly "
            f"{sorted(_ENTRY_KEYS)}"
        )
    if entry.get("name") != "amicus":
        problems.append(f'{MARKETPLACE_PATH}\'s plugin entry must be named "amicus"')
    if not isinstance(entry.get("description"), str) or not entry.get("description"):
        problems.append(f"{MARKETPLACE_PATH}'s plugin entry needs a non-empty `description`")

    source = entry.get("source")
    if source == "./":
        if _parts(version) > _parts(PRE_ACTIVATION_MAX):
            problems.append(
                f'{MARKETPLACE_PATH} still installs from "./" at {version}; after '
                f"{PRE_ACTIVATION_MAX} the entry must pin a release tag by `ref` and `sha`"
            )
        return (None if problems else source), problems
    if not isinstance(source, dict):
        return None, [*problems, f'{MARKETPLACE_PATH}\'s `source` must be "./" or a pointer']
    if set(source) != _POINTER_KEYS:
        problems.append(
            f"{MARKETPLACE_PATH}'s pointer has keys {sorted(source)}, expected exactly "
            f"{sorted(_POINTER_KEYS)} (sha included)"
        )
    if source.get("source") != "url":
        problems.append(f'{MARKETPLACE_PATH}\'s pointer `source` must be "url"')
    if source.get("url") != MARKETPLACE_URL:
        problems.append(f"{MARKETPLACE_PATH}'s pointer `url` must be {MARKETPLACE_URL}")
    if not isinstance(source.get("ref"), str) or not TAG_RE.fullmatch(source["ref"]):
        problems.append(f"{MARKETPLACE_PATH}'s pointer `ref` must be vX.Y.Z")
    if not isinstance(source.get("sha"), str) or not _SHA_RE.fullmatch(source["sha"]):
        problems.append(f"{MARKETPLACE_PATH}'s pointer `sha` must be 40 lowercase hex digits")
    return (None if problems else source), problems


def _pointer_version(source: str | dict) -> str | None:
    """The version a well-formed pointer names, or None for the pre-activation `"./"`."""
    if isinstance(source, dict) and isinstance(source.get("ref"), str):
        match = TAG_RE.fullmatch(source["ref"])
        return match.group("version") if match else None
    return None


def check_marketplace_consistency(
    source: str | dict,
    *,
    repo_root: Path = REPO_ROOT,
    git: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> list[str]:
    """The tag a pointer names exists, is annotated, is the pinned commit, and agrees with itself.

    Needs the tags fetched. A tag whose `.mcp.json` names a different release than its
    `plugin.json` files is exactly the skew every tag from 0.2.0 to 0.3.0 carries, and a host
    installing it would run the wrong server, so it is rejected here rather than pointed at.
    """
    ref_version = _pointer_version(source)
    if ref_version is None:
        return []
    assert isinstance(source, dict)
    ref, sha = source["ref"], source["sha"]

    def run(*args: str) -> subprocess.CompletedProcess[str]:
        return git(["git", *args], cwd=repo_root, capture_output=True, text=True, check=False)

    try:
        kind = run("cat-file", "-t", f"refs/tags/{ref}")
        if kind.returncode != 0:
            return [f"{MARKETPLACE_PATH} points at {ref}, which does not exist in this checkout"]
        if kind.stdout.strip() != "tag":
            return [f"{MARKETPLACE_PATH} points at {ref}, which is not an annotated tag"]
        peeled = run("rev-parse", f"refs/tags/{ref}^{{commit}}").stdout.strip()
        if peeled != sha:
            return [f"{MARKETPLACE_PATH}'s `sha` {sha} is not {ref}'s commit ({peeled})"]
        historical = _parts(ref_version) <= _parts(LAST_PRE_AGENT_PLUGINS_VERSION)
        plugin_manifests = _PRE_AGENT_PLUGINS_PLUGIN_MANIFESTS if historical else PLUGIN_MANIFESTS
        mcp_manifests = _PRE_AGENT_PLUGINS_MCP_MANIFESTS if historical else MCP_MANIFESTS
        problems: list[str] = []
        for manifest in plugin_manifests:
            shown = run("show", f"refs/tags/{ref}:{manifest}")
            if shown.returncode != 0:
                problems.append(f"{ref} is missing or could not read {manifest}")
                continue
            found = json.loads(shown.stdout).get("version")
            if found != ref_version:
                problems.append(f"{ref}'s {manifest} declares {found!r}, not {ref_version!r}")
        for manifest in mcp_manifests:
            shown = run("show", f"refs/tags/{ref}:{manifest}")
            if shown.returncode != 0:
                problems.append(f"{ref} is missing or could not read {manifest}")
                continue
            pinned, _ = _pin_from_text(shown.stdout, manifest=manifest)
            if pinned != ref_version:
                problems.append(
                    f"{ref}'s {manifest} pins v{pinned}, not {ref}: a host installing that tag "
                    "would run another release's server"
                )
        return problems
    except (OSError, ValueError) as exc:  # git missing, or a file at the tag is not readable
        return [f"could not check {MARKETPLACE_PATH}'s pointer {ref}: {exc}"]


def check_marketplace(
    version: str,
    *,
    repo_root: Path = REPO_ROOT,
    git: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> list[str]:
    """The release predicate's view of the pointer: well-formed, older than this release, sound.

    The pointer advances only after a release is published, so on the tree being tagged it
    must name an EARLIER release. That is a structural condition, not proof the named release
    was published; publication stays a maintainer assertion.
    """
    source, problems = marketplace_source(version, repo_root=repo_root)
    if source is None:
        return problems
    ref_version = _pointer_version(source)
    if ref_version is not None and _parts(ref_version) >= _parts(version):
        return [
            f"{MARKETPLACE_PATH} points at v{ref_version}, which is not older than the "
            f"{version} being released; the pointer advances only after publishing"
        ]
    return check_marketplace_consistency(source, repo_root=repo_root, git=git)


def check_marketplace_transition(base: str | dict, head: str | dict, declared: str) -> list[str]:
    """A pull request's pointer change: never ahead of the declared version, never backwards.

    Activation is one-way (`"./"` never returns once `main` left it) and a pointer may stay or
    advance but never retreat. The version key alone cannot stop either, because a PR could
    lower the version literals and restore `"./"`, or move to an older consistent tag.
    """
    problems: list[str] = []
    head_version, base_version = _pointer_version(head), _pointer_version(base)
    if head_version is not None and _parts(head_version) > _parts(declared):
        problems.append(
            f"{MARKETPLACE_PATH} points at v{head_version}, ahead of the declared {declared}"
        )
    if base_version is not None and head_version is None:
        problems.append(f'{MARKETPLACE_PATH} returns to "./" after activation, which is one-way')
    if (
        base_version is not None
        and head_version is not None
        and _parts(head_version) < _parts(base_version)
    ):
        problems.append(
            f"{MARKETPLACE_PATH} moves its pointer back from v{base_version} to v{head_version}"
        )
    return problems


def check_changelog(version: str, *, repo_root: Path = REPO_ROOT) -> list[str]:
    """`CHANGELOG.md` must carry exactly one dated section for `version`, below `Unreleased`,
    and footer link definitions for both.

    `docs/RELEASING.md` step 2 rolls `## [Unreleased]` into `## [X.Y.Z] - YYYY-MM-DD` and
    leaves a fresh empty `## [Unreleased]` above it, so "exactly one dated heading, with an
    Unreleased heading before it" is precisely the state that procedure produces. An empty
    Unreleased section is correct here and is not checked for content.
    """
    text = (repo_root / "CHANGELOG.md").read_text(encoding="utf-8")
    problems: list[str] = []

    heading = re.compile(rf"^## \[{re.escape(version)}\] - \d{{4}}-\d{{2}}-\d{{2}}$", re.MULTILINE)
    matches = list(heading.finditer(text))
    if not matches:
        problems.append(
            f"CHANGELOG.md has no dated `## [{version}] - YYYY-MM-DD` section for this release"
        )
    elif len(matches) > 1:
        problems.append(f"CHANGELOG.md has {len(matches)} dated sections for {version}, expected 1")

    unreleased = re.search(r"^## \[Unreleased\]$", text, re.MULTILINE)
    if unreleased is None:
        problems.append("CHANGELOG.md has no `## [Unreleased]` heading")
    elif matches and unreleased.start() > matches[0].start():
        problems.append("CHANGELOG.md's `## [Unreleased]` heading is below the released section")

    if len(matches) == 1:
        problems += _check_changelog_links(text, version, matches[0].end())
    return problems


FIX_CATEGORIES = ("Fixed", "Security")
_CATEGORY_RE = re.compile(r"^### +(?P<name>.+?)[ \t]*$")
# What ends a release's section: the next release's heading, or the link definitions below.
_SECTION_END_RE = re.compile(r"^(?:## \[|\[[^\]]+\]: )", re.MULTILINE)


def fix_changelog_problems(version: str, *, repo_root: Path = REPO_ROOT) -> list[str]:
    """Why `version`'s CHANGELOG.md section is not a fix release's, or [] when it is: at least
    one entry, and every entry under `### Fixed` or `### Security` (docs/RELEASING.md,
    "Bug-fix and security releases"). The lead paragraph before the first category is allowed.
    A heading says nothing about whether an entry under it is a fix; that stays the
    maintainer's reading."""
    try:
        text = (repo_root / "CHANGELOG.md").read_text(encoding="utf-8")
    except OSError as exc:
        return [
            f"CHANGELOG.md could not be read, so whether {version} ships only fixes is "
            f"unknown: {exc}"
        ]
    heading = re.search(
        rf"^## \[{re.escape(version)}\] - \d{{4}}-\d{{2}}-\d{{2}}[ \t]*$", text, re.MULTILINE
    )
    if heading is None:
        return [
            f"CHANGELOG.md has no dated section for {version}, so whether it ships only "
            "fixes is unknown"
        ]
    after = _SECTION_END_RE.search(text, heading.end() + 1)
    body = text[heading.end() : after.start() if after else len(text)]
    problems: list[str] = []
    category: str | None = None
    entries = 0
    for line in body.splitlines():
        found = _CATEGORY_RE.match(line)
        if found:
            category = found["name"]
            if category not in FIX_CATEGORIES:
                problems.append(
                    f"CHANGELOG.md's {version} section has `### {category}`; a fix release has "
                    "only `### Fixed` and `### Security`"
                )
        elif line.startswith("- "):
            if category is None:
                problems.append(
                    f"CHANGELOG.md's {version} section has an entry under no `###` category"
                )
            elif category in FIX_CATEGORIES:
                entries += 1
    if not entries:
        problems.append(
            f"CHANGELOG.md's {version} section has no entry under `### Fixed` or `### Security`"
        )
    return problems


def _link_label_key(label: str) -> str:
    """A reference label as CommonMark matches it: case-folded, whitespace collapsed.

    Keying labels verbatim would let a stale `[unreleased]:` above a correct `[Unreleased]:`
    pass as two different labels, while a renderer resolves both to the stale first one.
    """
    return " ".join(label.split()).casefold()


def _check_changelog_links(text: str, version: str, released_end: int) -> list[str]:
    """The footer's `[Unreleased]` and `[version]` link definitions must follow the roll (#211).

    Rolling the heading without the footer leaves `[Unreleased]` comparing from the previous
    release and `[version]` undefined, which renders as literal brackets. The previous release
    is the next dated heading below this one; with none, this is the first release and its
    link is the tag page instead of a comparison. Older definitions are not checked: a release
    moves only these two.
    """
    below = _DATED_HEADING_RE.search(text, released_end)
    expected = {
        "Unreleased": f"{CHANGELOG_REPO_URL}/compare/v{version}...HEAD",
        version: (
            f"{CHANGELOG_REPO_URL}/compare/v{below['version']}...v{version}"
            if below
            else f"{CHANGELOG_REPO_URL}/releases/tag/v{version}"
        ),
    }
    definitions: dict[str, list[str]] = {}
    for match in _LINK_DEFINITION_RE.finditer(text):
        definitions.setdefault(_link_label_key(match["label"]), []).append(match["url"])

    problems: list[str] = []
    for label, url in expected.items():
        found = definitions.get(_link_label_key(label), [])
        if not found:
            problems.append(f"CHANGELOG.md has no `[{label}]:` link definition; expected {url}")
        elif len(found) > 1:
            problems.append(f"CHANGELOG.md has {len(found)} `[{label}]:` links, expected 1")
        elif found[0] != url:
            problems.append(f"CHANGELOG.md's `[{label}]` link is {found[0]}, expected {url}")
    return problems


def check_lock(
    *,
    repo_root: Path = REPO_ROOT,
    run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> list[str]:
    """`uv.lock` must already match `pyproject.toml`.

    AGENTS.md rule 19 makes regenerating the lock part of the release PR, and this is the one
    clause of that rule a tagged tree can actually prove.
    """
    try:
        proc = run(
            ["uv", "lock", "--check"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as exc:  # uv missing: report it rather than silently skipping the check
        return [f"could not run `uv lock --check`: {exc}"]
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip().splitlines()
        tail = detail[-1] if detail else f"exit {proc.returncode}"
        return [f"`uv lock --check` failed: {tail}"]
    return []


DEPRECATIONS_PATH = "src/amicus/tools/_meta.py"
_DEPRECATIONS_TABLE = "DEPRECATED_TOOLS"
BACKEND_DEPRECATIONS_PATH = "src/amicus/backends/__init__.py"
_BACKEND_DEPRECATIONS_TABLE = "DEPRECATED_BACKENDS"
# Every deprecation table the release predicate holds to its window: (path, table name).
DEPRECATION_TABLES: tuple[tuple[str, str], ...] = (
    (DEPRECATIONS_PATH, _DEPRECATIONS_TABLE),
    (BACKEND_DEPRECATIONS_PATH, _BACKEND_DEPRECATIONS_TABLE),
)


def _assigned_names(node: ast.stmt) -> list[str]:
    if isinstance(node, ast.Assign):
        return [target.id for target in node.targets if isinstance(target, ast.Name)]
    if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
        return [node.target.id]
    return []


def deprecation_windows(
    repo_root: Path = REPO_ROOT,
    *,
    rel_path: str = DEPRECATIONS_PATH,
    table_name: str = _DEPRECATIONS_TABLE,
) -> tuple[dict[str, tuple[str, str]], list[str]]:
    """`{name: (since, removal_at_or_after)}`, read statically from one deprecation table:
    `DEPRECATED_TOOLS` by default, or any other `DEPRECATION_TABLES` names.

    Statically, because the `verify` job runs this script with `--no-project`: amicus itself
    is not importable there. A test pins this read against each runtime table, so a table
    this parser cannot read fails there rather than passing here as "no deprecations"."""
    path = repo_root / rel_path
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except (OSError, SyntaxError) as exc:
        return {}, [f"could not read {rel_path}: {exc}"]
    table = next(
        (
            node.value
            for node in tree.body
            if isinstance(node, (ast.Assign, ast.AnnAssign)) and table_name in _assigned_names(node)
        ),
        None,
    )
    if not isinstance(table, ast.Dict):
        return {}, [f"{rel_path} has no literal `{table_name}` dict"]
    windows: dict[str, tuple[str, str]] = {}
    problems: list[str] = []
    for key, value in zip(table.keys, table.values, strict=True):
        fields = {
            keyword.arg: keyword.value.value
            for keyword in (value.keywords if isinstance(value, ast.Call) else [])
            if isinstance(keyword.value, ast.Constant) and isinstance(keyword.value.value, str)
        }
        if not (
            isinstance(key, ast.Constant)
            and isinstance(key.value, str)
            and {"since", "removal_at_or_after"} <= fields.keys()
        ):
            problems.append(
                f"{rel_path}: every `{table_name}` entry needs a literal "
                "name and literal `since` and `removal_at_or_after` strings"
            )
            continue
        windows[key.value] = (fields["since"], fields["removal_at_or_after"])
    return windows, problems


def check_deprecations(version: str, *, repo_root: Path = REPO_ROOT) -> list[str]:
    """Every shipped deprecation window must contain `version`: the deprecation took effect
    no later than this release, and this release is still before its removal.

    A `since` later than the release would publish, in fingerprint-covered metadata, a
    deprecation that never took effect. A release at or past `removal_at_or_after` with the
    entry still in the table ships the tool or backend past the end its marker announced;
    amicus reads that field as the release that removes it. Both are fixed in an ordinary PR
    (move the window, or remove the tool or backend), never in the release PR, which moves
    only version literals (AGENTS.md rule 19)."""
    windows: dict[str, tuple[str, str]] = {}
    problems: list[str] = []
    for rel_path, table_name in DEPRECATION_TABLES:
        table, table_problems = deprecation_windows(
            repo_root, rel_path=rel_path, table_name=table_name
        )
        problems.extend(table_problems)
        # A tool and a backend never share a name (tools are amicus_*, backends are not).
        windows.update(table)
    for name, (since, removal) in windows.items():
        if not (VERSION_RE.fullmatch(since) and VERSION_RE.fullmatch(removal)):
            problems.append(
                f"{name}: since {since!r} and removal_at_or_after {removal!r} must be X.Y.Z"
            )
            continue
        if _parts(since) > _parts(version):
            problems.append(
                f"{name} is marked deprecated since {since}, after the {version} being "
                "released; move its window to this release in an ordinary PR"
            )
        if _parts(version) >= _parts(removal):
            problems.append(
                f"{name} still ships at {version}, at or past its removal_at_or_after "
                f"{removal}; remove it in an ordinary PR before releasing"
            )
    return problems


# Where each backend's shipped contract names the CLI versions it supports, and how: codex and
# pi by (major, minor), claude by major (`builtin_supported` in check_backend_compat.py).
CLI_CONTRACTS: dict[str, tuple[str, str]] = {
    "codex": ("src/amicus/backends/codex/contract.py", "SUPPORTED_VERSIONS"),
    "claude": ("src/amicus/backends/claude/contract.py", "SUPPORTED_MAJORS"),
    "pi": ("src/amicus/backends/pi/contract.py", "SUPPORTED_VERSIONS"),
}


def supported_cli_sets(
    repo_root: Path = REPO_ROOT,
) -> tuple[dict[str, frozenset], list[str]]:
    """Each backend's supported CLI versions, read statically from the tree's contracts, as
    `deprecation_windows` reads its tables: the `verify` job cannot import amicus. Each must
    be a literal `frozenset({...})` of (major, minor) pairs, or of majors for claude; anything
    else is a problem rather than an empty set. A test pins this read to the runtime sets."""
    sets: dict[str, frozenset] = {}
    problems: list[str] = []
    for backend, (rel_path, name) in CLI_CONTRACTS.items():
        path = repo_root / rel_path
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except (OSError, SyntaxError) as exc:
            problems.append(f"could not read {rel_path}: {exc}")
            continue
        node = next(
            (
                n.value
                for n in tree.body
                if isinstance(n, (ast.Assign, ast.AnnAssign)) and name in _assigned_names(n)
            ),
            None,
        )
        try:
            if not (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "frozenset"
                and len(node.args) == 1
                and not node.keywords
            ):
                raise ValueError("not a literal frozenset")
            members = ast.literal_eval(node.args[0])
            want = 1 if name == "SUPPORTED_MAJORS" else 2
            if not isinstance(members, set) or not members:
                raise ValueError("not a non-empty set")
            for member in members:
                parts = (member,) if want == 1 else member
                if not (
                    isinstance(parts, tuple)
                    and len(parts) == want
                    and all(isinstance(x, int) and not isinstance(x, bool) for x in parts)
                ):
                    raise ValueError(f"unexpected member {member!r}")
        except ValueError as exc:
            problems.append(f"{rel_path}: `{name}` cannot be read statically ({exc})")
            continue
        sets[backend] = frozenset(members)
    return sets, problems


def cli_supported(sets: dict[str, frozenset], backend: str, version: str) -> bool:
    """Whether the contract read by `supported_cli_sets` supports this X.Y.Z of the CLI."""
    parts = _parts(version)
    supported = sets.get(backend, frozenset())
    return (parts[0] in supported) if backend == "claude" else (parts[:2] in supported)


def check_release_selection(
    record: dict, version: str, *, repo_root: Path = REPO_ROOT
) -> list[str]:
    """The evidence record's `release` block against the tagged tree (issue #582).

    Every CLI version the evidence is on must be one the tagged contract supports. A backend
    may be below the `latest` npm named only when it is deprecated in the tagged tree, or when
    the release is a fix release and the tagged contract does not support that `latest`
    (docs/RELEASING.md, "Bug-fix and security releases"). A fix release without the changelog
    override must have a changelog section of fixes only. `latest` is the maintainer's
    observation of npm, recorded with the run; this cannot re-read it, since npm moves on.
    Shape problems are `validate_record`'s to report, so a malformed block is skipped here."""
    release = record.get("release")
    chosen = release.get("backends") if isinstance(release, dict) else None
    if not isinstance(release, dict) or not isinstance(chosen, dict):
        return []
    sets, problems = supported_cli_sets(repo_root)
    deprecated, deprecation_problems = deprecation_windows(
        repo_root, rel_path=BACKEND_DEPRECATIONS_PATH, table_name=_BACKEND_DEPRECATIONS_TABLE
    )
    problems += deprecation_problems
    fix = release.get("mode") == "fix"
    for backend, entry in chosen.items():
        selected = entry.get("selected") if isinstance(entry, dict) else None
        latest = entry.get("latest") if isinstance(entry, dict) else None
        if backend not in sets or not all(
            isinstance(v, str) and VERSION_RE.fullmatch(v) for v in (selected, latest)
        ):
            continue
        assert isinstance(selected, str)
        assert isinstance(latest, str)
        if not cli_supported(sets, backend, selected):
            problems.append(
                f"{backend} {selected}, which the evidence is on, is outside the tagged tree's "
                "supported versions"
            )
        if selected == latest or backend in deprecated:
            continue
        if not fix:
            problems.append(
                f"{backend}'s evidence is on {selected}, below npm's latest {latest}, in a "
                "release that is not a fix release"
            )
        elif cli_supported(sets, backend, latest):
            problems.append(
                f"{backend} is held at {selected} below npm's latest {latest}, which the tagged "
                "tree supports; a fix release holds only a backend whose latest it does not"
            )
    if fix and release.get("changelog_override") is not True:
        problems += fix_changelog_problems(version, repo_root=repo_root)
    return problems


def describe_release(record: dict | None) -> list[str]:
    """The `release` block as lines for the publish summary the pypi reviewer reads."""
    release = record.get("release") if isinstance(record, dict) else None
    if not isinstance(release, dict) or not isinstance(release.get("backends"), dict):
        return []
    fix = release.get("mode") == "fix"
    lines = [f"- mode: {'fix release' if fix else 'ordinary release'}"]
    if release.get("changelog_override") is True:
        lines.append(
            "- `--override-fix-changelog`: the changelog section carries more than fixes; "
            "the release PR says why"
        )
    for backend, entry in release["backends"].items():
        if not isinstance(entry, dict):
            continue
        selected, latest = entry.get("selected"), entry.get("latest")
        held = f", held below npm's latest {latest}" if selected != latest else ""
        lines.append(f"- {backend}: evidence on {selected}{held}")
    lines.append(f"- npm observed at {release.get('observed_at')}")
    return lines


LEGACY_ENV_SPEC_PATH = "src/amicus/config/envspec.py"
_LEGACY_REMOVAL_NAME = "LEGACY_REMOVAL_VERSION"
GLOBAL_ENV_PATH = "src/amicus/config/__init__.py"
BACKEND_ENV_GLOB = "src/amicus/backends/*/config.py"
_ENV_VAR_CALL = "EnvVar"
_LEGACY_POSITION = 3  # EnvVar(name, description, default, legacy)


def env_declaration_files(repo_root: Path = REPO_ROOT) -> list[Path]:
    """Every module that declares `EnvVar`s: the global namespace and each backend's."""
    return [repo_root / GLOBAL_ENV_PATH, *sorted(repo_root.glob(BACKEND_ENV_GLOB))]


def _module_strings(tree: ast.Module) -> dict[str, str]:
    """Module-level `NAME = "literal"` assignments, for resolving `f"{PREFIX}BIN"`."""
    strings: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant):
            value = node.value.value
            if isinstance(value, str):
                for name in _assigned_names(node):
                    strings[name] = value
    return strings


def _string_of(node: ast.expr, strings: dict[str, str]) -> str | None:
    """A string literal, or an f-string whose only placeholders are module-level string
    constants; None for anything else."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        out = ""
        for part in node.values:
            if isinstance(part, ast.Constant) and isinstance(part.value, str):
                out += part.value
            elif (
                isinstance(part, ast.FormattedValue)
                and isinstance(part.value, ast.Name)
                and part.value.id in strings
            ):
                out += strings[part.value.id]
            else:
                return None
        return out
    return None


def _declares_legacy(call: ast.Call) -> bool:
    """Whether an `EnvVar(...)` call carries a legacy tuple. Fails closed: only an absent
    argument or an empty tuple/list literal means "no legacy names"; `_legacy(...)`, a
    name, or any other expression counts as declaring some, because this script cannot
    evaluate it and the release predicate must not read an alias it cannot see as gone."""
    # `EnvVar("X", "d", *tail)` or `EnvVar("X", "d", **fields)` can carry the legacy
    # argument inside a value this script cannot see, so either counts as declaring some
    # (a Copilot review finding on PR #107).
    if any(isinstance(arg, ast.Starred) for arg in call.args) or any(
        keyword.arg is None for keyword in call.keywords
    ):
        return True
    legacy: ast.expr | None = None
    if len(call.args) > _LEGACY_POSITION:
        legacy = call.args[_LEGACY_POSITION]
    for keyword in call.keywords:
        if keyword.arg == "legacy":
            legacy = keyword.value
    if legacy is None:
        return False
    return not (isinstance(legacy, (ast.Tuple, ast.List)) and not legacy.elts)


def legacy_env_state(
    repo_root: Path = REPO_ROOT,
) -> tuple[str | None, dict[str, bool], list[str]]:
    """`(removal_version, {env var name: declares legacy}, problems)`, read statically.

    Statically for the reason `deprecation_windows` is: the `verify` job cannot import
    amicus. A test pins this read against `packaging.declared_vars()`, so a declaration
    shape this parser misses fails there rather than passing here as "no aliases"."""
    problems: list[str] = []
    removal: str | None = None
    spec_path = repo_root / LEGACY_ENV_SPEC_PATH
    try:
        spec_tree = ast.parse(spec_path.read_text(encoding="utf-8"), filename=str(spec_path))
    except (OSError, SyntaxError) as exc:
        return None, {}, [f"could not read {LEGACY_ENV_SPEC_PATH}: {exc}"]
    removal = _module_strings(spec_tree).get(_LEGACY_REMOVAL_NAME)
    if removal is None:
        problems.append(f"{LEGACY_ENV_SPEC_PATH} has no literal `{_LEGACY_REMOVAL_NAME}` string")
    declared: dict[str, bool] = {}
    for path in env_declaration_files(repo_root):
        relative = path.relative_to(repo_root).as_posix()
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except (OSError, SyntaxError) as exc:
            problems.append(f"could not read {relative}: {exc}")
            continue
        strings = _module_strings(tree)
        for node in ast.walk(tree):
            if not (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == _ENV_VAR_CALL
            ):
                continue
            name = _string_of(node.args[0], strings) if node.args else None
            if name is None:
                name = f"{relative}:{node.lineno}"
            if name in declared:
                # Fail closed on a name declared twice: the runtime resolves the FIRST
                # declaration, so a later alias-free duplicate must not hide an earlier
                # alias-bearing one (a Codex review finding, 2026-09-14).
                problems.append(f"{relative}:{node.lineno}: {name} is declared more than once")
            declared[name] = declared.get(name, False) or _declares_legacy(node)
    return removal, declared, problems


def check_legacy_env(version: str, *, repo_root: Path = REPO_ROOT) -> list[str]:
    """Once a release reaches `LEGACY_REMOVAL_VERSION`, no `EnvVar` may still declare a
    legacy name: the shim warns that the names are "removed in" that version, and a release
    that ships them anyway makes every such warning false. Fixed in an ordinary PR (drop the
    aliases, or move the version), never in the release PR (AGENTS.md rule 19)."""
    removal, declared, problems = legacy_env_state(repo_root)
    if removal is None:
        return problems
    if not VERSION_RE.fullmatch(removal):
        return [*problems, f"{_LEGACY_REMOVAL_NAME} {removal!r} must be X.Y.Z"]
    if _parts(version) < _parts(removal):
        return problems
    still = sorted(name for name, has_legacy in declared.items() if has_legacy)
    if still:
        problems.append(
            f"{version} is at or past {_LEGACY_REMOVAL_NAME} {removal} but "
            f"{len(still)} EnvVar(s) still declare legacy names ({', '.join(still)}); "
            "drop the aliases or move the version in an ordinary PR before releasing"
        )
    return problems


def check_tree(
    version: str,
    *,
    repo_root: Path = REPO_ROOT,
    run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    git: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> list[str]:
    """Every release-state fact this tree can prove about `version`.

    `run` drives `uv lock --check` and `git` drives the tag lookup; they are separate
    parameters so a test can stub one without silently satisfying the other.
    """
    return _tree_problems(version, repo_root=repo_root, run=run, git=git, pin_tag_exists=True)


def check_tree_pre_tag(
    version: str,
    *,
    repo_root: Path = REPO_ROOT,
    run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    git: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> list[str]:
    """`check_tree` without one check: that the tag the MCP manifests pin exists in this checkout.

    For preparing the release PR (`scripts/release.py prepare`), before any evidence is
    recorded and so before `docs/RELEASING.md` step 3 may create the tag. Every other check
    runs exactly as `check_tree` runs it, the pin's shape and version included. This is not
    the release predicate: `main()` and the `verify` job never call it, and a pass here says
    nothing about the tag, which `check_tree` still requires with no pre-tag exception.
    """
    return _tree_problems(version, repo_root=repo_root, run=run, git=git, pin_tag_exists=False)


def _tree_problems(
    version: str,
    *,
    repo_root: Path,
    run: Callable[..., subprocess.CompletedProcess[str]],
    git: Callable[..., subprocess.CompletedProcess[str]],
    pin_tag_exists: bool,
) -> list[str]:
    problems = [
        *check_version_literals(version, repo_root=repo_root),
        *check_changelog(version, repo_root=repo_root),
        *check_lock(repo_root=repo_root, run=run),
    ]
    if pin_tag_exists:
        problems += check_mcp_pin_tag_exists(repo_root=repo_root, git=git)
    return [
        *problems,
        *check_marketplace(version, repo_root=repo_root, git=git),
        *check_deprecations(version, repo_root=repo_root),
        *check_legacy_env(version, repo_root=repo_root),
    ]


def version_for_tag(tag: str) -> tuple[str | None, list[str]]:
    match = TAG_RE.fullmatch(tag)
    if match is None:
        return None, [f"tag {tag!r} is not of the form vX.Y.Z"]
    return match.group("version"), []


def evidence_from_tag_message(message: str) -> tuple[dict | None, list[str]]:
    """Parse the evidence record out of an annotated tag's message.

    Anything from a signature block onward is dropped, so signing the tag stays possible.
    """
    signature = _SIGNATURE_RE.search(message)
    body = message[: signature.start()] if signature else message
    body = body.strip()
    if not body:
        return None, ["the tag message is empty; it must carry the live-gate evidence record"]
    try:
        record = json.loads(body)
    except json.JSONDecodeError as exc:
        return None, [f"the tag message is not the JSON evidence record: {exc}"]
    if not isinstance(record, dict):
        return None, ["the tag message parsed as JSON but is not an object"]
    return record, []


def check_tag(
    tag: str,
    *,
    commit: str,
    object_type: str,
    peeled_commit: str,
    message: str,
    version: str | None = None,
    repo_root: Path = REPO_ROOT,
) -> list[str]:
    """The tag must be annotated, name `commit`, and carry a usable rule-20 evidence record.

    `object_type` is what `git cat-file -t <tag>` reports: a lightweight tag reports `commit`
    and is refused, because it has no message and so can carry no evidence at all.
    """
    problems: list[str] = []

    if object_type != "tag":
        return [
            f"{tag} is a lightweight tag (git reports object type {object_type!r}); "
            "rule 20 requires an annotated tag whose message carries the evidence record"
        ]

    if peeled_commit != commit:
        problems.append(f"{tag} points at {peeled_commit!r}, but this run is for {commit!r}")

    record, parse_problems = evidence_from_tag_message(message)
    problems += parse_problems
    if record is None:
        return problems

    evidence = _load_evidence_module()
    problems += evidence.validate_record(record, head=commit, tree_clean=True)
    if version is not None:
        problems += check_release_selection(record, version, repo_root=repo_root)
    return problems


def _git(*args: str, repo_root: Path = REPO_ROOT) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo_root, capture_output=True, text=True, check=True
    ).stdout.strip()


def _write_summary(
    path: Path,
    *,
    tag: str | None,
    version: str,
    problems: list[str],
    release: list[str] | None = None,
) -> None:
    lines = ["## Release predicate", ""]
    lines.append(f"- version: `{version}`")
    if tag:
        lines.append(f"- tag: `{tag}`")
    lines.append("")
    if problems:
        lines.append("**FAILED** — the following must be fixed before this can be published:")
        lines += [f"- {problem}" for problem in problems]
    else:
        lines.append("**Release-state coherence: PASSED.** Every version literal, the changelog")
        lines.append(
            "section and its footer links, and `uv.lock` agree with this tag, on this tree."
        )
        lines.append("")
        lines.append(
            "**Install manifest: PASSED.** `.mcp.json` and `mcp.json` pin this release's own "
            "tag, and the marketplace pointer names an earlier tag whose manifests and MCP "
            "pin(s) all agree. This checkout is GitHub's, fetched with full tags, so both tags "
            "really are on the remote. Marketplace users (Claude Code and Codex) do not receive "
            "this release until the pointer PR advances the marketplace after publishing; Agent "
            "Plugins clients loading the tag directly receive it as soon as the tag is pushed."
        )
        if tag:
            lines.append("")
            lines.append(
                "**Live-gate record: PRESENT and consistent.** The annotated tag carries a "
                "well-formed record naming this exact commit and asserting that all three live "
                "gates passed. The CLI versions it names are ones the tagged contract "
                "supports, and any backend below npm's latest is deprecated or held by a fix "
                "release whose latest the tagged contract does not support:"
            )
            lines.append("")
            lines += release or ["- (no release block)"]
            lines.append("")
            lines.append(
                "> This record is the maintainer's assertion, machine-checked for shape and "
                "for naming this commit. It is an honest-mistake guard, not an attestation: "
                "the runs happen on the maintainer's machine and the record is written there, "
                "so a green check here is not proof the three suites actually ran. Approve the "
                "deployment on that understanding."
            )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None, *, repo_root: Path = REPO_ROOT) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--tag",
        help="the annotated tag to check; omit to check only the tree, before tagging",
    )
    parser.add_argument(
        "--commit",
        help="the commit the tag must point at (GITHUB_SHA in the publish workflow)",
    )
    parser.add_argument("--summary", help="write a Markdown summary to this file")
    parser.add_argument(
        "--base",
        help="pull-request mode: check only the marketplace pointer, against this base commit",
    )
    args = parser.parse_args(argv)

    if args.base:
        return _main_pull_request(args.base, repo_root=repo_root)

    problems: list[str] = []
    tag_is_well_formed = False
    release_lines: list[str] = []

    if args.tag:
        parsed, tag_problems = version_for_tag(args.tag)
        problems += tag_problems
        tag_is_well_formed = parsed is not None
        version = parsed if parsed is not None else declared_version(repo_root)
    else:
        version = declared_version(repo_root)

    if not VERSION_RE.fullmatch(version):
        problems.append(f"version {version!r} is not X.Y.Z")

    problems += check_tree(version, repo_root=repo_root)

    if tag_is_well_formed:
        commit = args.commit or _git("rev-parse", "HEAD", repo_root=repo_root)
        try:
            object_type = _git("cat-file", "-t", args.tag, repo_root=repo_root)
            peeled = _git("rev-list", "-n", "1", args.tag, repo_root=repo_root)
            message = _git("tag", "-l", "--format=%(contents)", args.tag, repo_root=repo_root)
        except subprocess.CalledProcessError as exc:
            problems.append(f"could not read tag {args.tag!r}: {(exc.stderr or '').strip() or exc}")
        else:
            problems += check_tag(
                args.tag,
                commit=commit,
                object_type=object_type,
                peeled_commit=peeled,
                message=message,
                version=version,
                repo_root=repo_root,
            )
            release_lines = describe_release(evidence_from_tag_message(message)[0])

    if args.summary:
        _write_summary(
            Path(args.summary),
            tag=args.tag,
            version=version,
            problems=problems,
            release=release_lines,
        )

    if problems:
        print("the release predicate does NOT hold:", file=sys.stderr)
        for problem in problems:
            print(f"  - {problem}", file=sys.stderr)
        return 1

    print(f"release predicate holds for {args.tag or version}.")
    return 0


def check_pull_request(
    base: str,
    *,
    repo_root: Path = REPO_ROOT,
    git: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> list[str]:
    """The pull-request job: the head tree's pointer, and its change from `base`.

    Only the marketplace is checked. An ordinary pull request carries no dated changelog
    section or release tag, so the rest of the release predicate does not apply to it.
    """
    declared = declared_version(repo_root)
    head, problems = marketplace_source(declared, repo_root=repo_root)
    if head is None:
        return problems
    problems = check_marketplace_consistency(head, repo_root=repo_root, git=git)
    try:
        base_text = _git("show", f"{base}:{MARKETPLACE_PATH}", repo_root=repo_root)
        base_data = json.loads(base_text)
        base_source = base_data["plugins"][0]["source"]
    except (subprocess.CalledProcessError, ValueError, KeyError, IndexError, TypeError) as exc:
        return [*problems, f"could not read {MARKETPLACE_PATH} at the base {base}: {exc}"]
    return [*problems, *check_marketplace_transition(base_source, head, declared)]


def _main_pull_request(base: str, *, repo_root: Path) -> int:
    problems = check_pull_request(base, repo_root=repo_root)
    if problems:
        print("the marketplace pointer check does NOT hold:", file=sys.stderr)
        for problem in problems:
            print(f"  - {problem}", file=sys.stderr)
        return 1
    print("marketplace pointer check holds.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
