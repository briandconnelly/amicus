#!/usr/bin/env python
"""Run the three live backend gates and record whether they PASSED on this commit.

This is an honest-mistake guard, not an attestation. The record it writes
(`.release-evidence/live-gates.json`) is a gitignored local file a maintainer can hand-edit,
so it proves nothing against a determined author. What it catches is the ordinary slip: tagging
evidence taken on the wrong commit, on a dirty tree, from a partial run, or too long ago.

AGENTS.md rule 20 requires that the live gates — tests/test_codex_live.py,
tests/test_claude_live.py and tests/test_pi_live.py — have all
PASSED (not merely run) on the exact commit being tagged, with that outcome recorded here.
A record showing a failed suite is not evidence; it is a reason not to tag.

This script itself is the deliberate, maintainer-run trigger for `-m integration` that
AGENTS.md rule 5 requires: it must never be invoked by the test suite, a pre-commit/pre-push
hook, CI, or anything else automatic. Only a maintainer choosing to spend the live backends'
quota runs it, and only after deciding to in the current session.

Usage:
    AMICUS_REQUIRE_LIVE=1 uv run python scripts/record_live_gate_evidence.py --version X.Y.Z \
        [--fix [--override-fix-changelog]]

    `--fix` records a bug or security fix release (docs/RELEASING.md, "Bug-fix and security
    releases"), and `--override-fix-changelog`, only with `--fix`, records that its changelog
    section carries more than fixes; `release.py preflight` prints the command with both as
    they were given to it.

    `--version` is required and names the release being made, as X.Y.Z. `-h`/`--help`, or a
    prefix of it such as `--he`, prints this text and exits 0, even beside other arguments;
    without it, a missing or malformed `--version` or any other argument is refused with exit
    2. Both happen before git is consulted or any gate runs, so asking the script what it does
    never spends quota (issue #242).

Where it runs (issue #241):
    Run it from the release PR's worktree, never from the main checkout. Release evidence was
    recorded in the main checkout three releases running, and each time the quota for every
    backend was spent before a later check noticed. So before any gate runs, the
    script refuses when:
    - the checkout's declared version (`project.version` in its pyproject.toml) is not
      `--version`, which is the main checkout between releases, since it still declares the
      previous release; or
    - a local tag `v<version>` already exists, which is a rerun after the local tag was
      created, or a version that was already released. This reads local tags only, so a
      clone without that tag passes it: it guards against a collision, not against releasing
      a published version again.
    Neither establishes that HEAD is the release PR's branch tip; the runbook's own checks do.

Behavior (all-or-nothing):
    - Refuses to run at all on a dirty working tree, or from the wrong checkout (above).
    - Runs, for each backend, `AMICUS_REQUIRE_LIVE=1 uv run pytest -m integration --no-cov
      <test_file>` as a subprocess and captures its exit status and CLI version.
    - Writes EVIDENCE_PATH only when every exit status is 0 and the tree is still clean
      afterwards. Otherwise writes FAILURE_PATH for diagnosis, leaves any previous
      EVIDENCE_PATH untouched (a stale success file surviving a failed run is acceptable and
      intended -- the freshness check in `validate` rejects it on the commit mismatch), and
      exits nonzero.

Which CLI versions (issue #582):
    Before any gate runs, the script asks `scripts/check_backend_compat.py print-updates
    --json` (with `--fix` when given) which version of each backend CLI the evidence is
    for, and reads each installed CLI's `--version`. It refuses, spending nothing, when that
    plan cannot be read or a lookup in it failed, or when an installed CLI is not the version
    planned: only a deprecated backend may be behind it, on a stable release. Each gate runs
    with the environment its install was planned with, so Claude Code's autoupdater stays held
    (#323), and a CLI whose version changed during the run fails the record. The record's
    `release` block names the mode, whether the changelog override was used, when the plan was
    read, and for each backend the `latest` npm named and the version `selected`; the publish
    workflow's `verify` job checks it against the tagged tree (`check_release_state.py`).

Record shape:
    The top-level record carries a `batch_id` (a fresh uuid4 hex minted once per run), and
    `main` stamps that same `batch_id` into every backend entry under `backends`. `validate`
    requires every backend entry to CARRY a `batch_id` and to agree with the record's -- this
    is what makes "one shared run produced this whole record" a checkable property instead of
    an assumption. Requiring the field is load-bearing, and was missing until issue #25: while
    `batch_id` was merely checked-if-present, a record that omitted it from every entry
    passed. Each backend entry's `test_file` must equal the suite that backend's gate
    actually runs (`_TEST_FILES[backend]`); a record whose entries were hand-copied from a
    different backend's run is rejected on this check.

Pure stdlib (no deps): this script must run in any environment without extra setup. The plan
comes from `check_backend_compat.py`, which imports amicus and reads npm, so it runs as a
subprocess under `uv run`, as the gates do.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING
from xml.etree import ElementTree

if TYPE_CHECKING:
    from collections.abc import Callable

REPO_ROOT = Path(__file__).resolve().parent.parent
EVIDENCE_PATH = Path(".release-evidence/live-gates.json")
FAILURE_PATH = Path(".release-evidence/live-gates.failed.json")

BACKENDS = ("codex", "claude", "pi")

_TEST_FILES = {name: f"tests/test_{name}_live.py" for name in BACKENDS}
_BINARY_ENV_VARS = {
    "codex": "AMICUS_CODEX_BIN",
    "claude": "AMICUS_CLAUDE_BIN",
    "pi": "AMICUS_PI_BIN",
}

_REQUIRED_TOP_LEVEL_FIELDS = (
    "batch_id",
    "recorded_at",
    "commit",
    "tree_clean",
    "backends",
    "release",
)
_RELEASE_MODES = ("ordinary", "fix")
_UPDATES_COMMAND = (
    "uv",
    "run",
    "python",
    "scripts/check_backend_compat.py",
    "print-updates",
    "--json",
)
# The first X.Y.Z in a `--version` line, not inside a longer number, and any suffix after it:
# "codex-cli 0.172.0", "2.1.331 (Claude Code)" and pi's bare "1.6.0" all read as their release.
_CLI_RELEASE = re.compile(
    r"(?<![\d.])(\d+\.\d+\.\d+)((?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?)(?![\d.])"
)
_REQUIRED_BACKEND_FIELDS = ("test_file", "exit_status", "cli_version", "batch_id")

# The outcome enums a JUnit `<testcase>` can carry as a child element. Anything else is a pass.
_NOT_PASSED_OUTCOMES = ("failure", "error", "skipped")

# The ONLY keys `_summarize_junit` may put in the record, and the reason this is an allowlist
# rather than a denylist: a JUnit report also carries `message` and `type` attributes, element
# text (the traceback), and `<system-out>`/`<system-err>` sections, every one of which can hold
# model prose or an echoed prompt. Reading tag names and integers cannot reach any of them.
# `tests/test_live_gate_report.py` proves it on a report built to be full of prose.
_REPORT_KEYS = ("total", "not_passed", "counts")

# A version string is one short line. The longest seen in practice is "codex-cli 0.153.4"; the
# cap is generous against that and still bounds a wrapper that prints something else entirely.
_VERSION_MAX_CHARS = 120

# The shape of a release version, as `--version` accepts it and as the `v*` tags carry it.
_RELEASE_VERSION = re.compile(r"\d+\.\d+\.\d+")


def _git(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], cwd=REPO_ROOT, capture_output=True, text=True, check=True)


def _git_head() -> str:
    return _git("rev-parse", "HEAD").stdout.strip()


def _git_dirty_paths() -> list[str]:
    # Both flags override user config: `status.showUntrackedFiles=no` would otherwise hide an
    # untracked file and `submodule.<name>.ignore` a dirty submodule, so a dirty tree reads clean.
    status = _git(
        "status", "--porcelain", "--untracked-files=all", "--ignore-submodules=none"
    ).stdout
    return [line for line in status.splitlines() if line.strip()]


def _declared_version() -> str:
    """The version this checkout declares, from `project.version` in its pyproject.toml.

    Raises OSError, ValueError (tomllib's decode error is one) or KeyError when it cannot be
    read; `main` refuses on any of them rather than spend.
    """
    with (REPO_ROOT / "pyproject.toml").open("rb") as f:
        version = tomllib.load(f)["project"]["version"]
    if not isinstance(version, str):
        raise ValueError(f"project.version is not a string: {version!r}")
    return version


def _tag_exists(tag: str) -> bool:
    """Whether a local tag of this name exists, annotated or lightweight.

    `rev-parse -q --verify` exits 1 for a ref that does not exist and 128 for anything else it
    cannot do; only the first means absent, so any other failure raises instead of passing.
    """
    proc = subprocess.run(
        ["git", "rev-parse", "-q", "--verify", f"refs/tags/{tag}"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode == 0:
        return True
    if proc.returncode == 1:
        return False
    raise subprocess.CalledProcessError(proc.returncode, proc.args, proc.stdout, proc.stderr)


def _cli_version(backend: str) -> str | None:
    """The backend CLI's own `--version` output, resolved the way the live-ready probe does:
    an AMICUS_<BACKEND>_BIN override, else the bare binary name on PATH."""
    binary = os.environ.get(_BINARY_ENV_VARS[backend], backend)
    resolved = shutil.which(binary) or binary
    try:
        proc = subprocess.run(
            [resolved, "--version"], capture_output=True, text=True, timeout=10, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    return _bound_version(proc.stdout)


def _bound_version(raw: str) -> str | None:
    """The first line of `--version` output, length-capped and stripped of control characters.

    The binary is whatever `AMICUS_<BACKEND>_BIN` names, so its stdout is not this repository's
    to trust: a wrapper script can print anything, and whatever it prints lands in a file under
    `.release-evidence/`. A version string is one short line; taking only that, and only its
    printable characters, keeps an unexpected payload out of the record without pretending to
    know every CLI's exact format.
    """
    first_line = raw.strip().splitlines()[0] if raw.strip() else ""
    printable = "".join(ch for ch in first_line if ch.isprintable())
    return printable[:_VERSION_MAX_CHARS].strip() or None


def cli_release(cli_version: object) -> tuple[str, str] | None:
    """(X.Y.Z, suffix) from a recorded `--version` line, or None when it names no release.
    A non-empty suffix is a prerelease or a build, never the stable release rule 20 needs."""
    if not isinstance(cli_version, str):
        return None
    found = _CLI_RELEASE.search(cli_version)
    return (found[1], found[2]) if found else None


def _version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in version.split("."))


def _plan_updates(fix: bool) -> tuple[dict[str, dict], list[str]]:
    """`print-updates --json` from this checkout, as {backend: update}, and any problem with it.
    Spends nothing: it reads npm's metadata and runs no backend."""
    cmd = [*_UPDATES_COMMAND, *(["--fix"] if fix else [])]
    try:
        proc = subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True, check=False)
        payload = json.loads(proc.stdout)
    except (OSError, ValueError) as exc:
        return {}, [f"`{' '.join(cmd)}` did not give a plan: {exc}"]
    return parse_plan(payload)


def parse_plan(payload: object) -> tuple[dict[str, dict], list[str]]:
    """The update plan `print-updates --json` printed, checked for shape: one update per
    backend, each an X.Y.Z with string environment values, and no failed lookup."""
    if not isinstance(payload, dict):
        return {}, ["the update plan is not a JSON object"]
    failed = payload.get("failed")
    if not isinstance(failed, list) or not all(isinstance(f, str) for f in failed):
        return {}, ["the update plan's `failed` is not a list of strings"]
    if failed:
        return {}, [f"the update plan could not be made: {problem}" for problem in failed]
    updates = payload.get("updates")
    plan: dict[str, dict] = {}
    for update in updates if isinstance(updates, list) else []:
        if not isinstance(update, dict) or update.get("backend") not in BACKENDS:
            return {}, [f"the update plan has an unexpected update {update!r}"]
        env = update.get("env", {})
        argv = update.get("argv")
        if (
            not isinstance(argv, list)
            or not all(isinstance(part, str) for part in argv)
            or update["backend"] in plan
            or not isinstance(update.get("version"), str)
            or not _RELEASE_VERSION.fullmatch(update["version"])
            or not isinstance(env, dict)
            or not all(isinstance(k, str) and isinstance(v, str) for k, v in env.items())
            or not isinstance(update.get("held_below"), str | None)
            or not isinstance(update.get("deprecated", False), bool)
        ):
            return {}, [f"the update plan has a malformed update {update!r}"]
        plan[update["backend"]] = update
    if set(plan) != set(BACKENDS):
        return {}, [f"the update plan names {sorted(plan)}, not every backend {list(BACKENDS)}"]
    return plan, []


def select_versions(
    plan: dict[str, dict], installed: dict[str, str | None]
) -> tuple[dict[str, dict[str, str]], list[str]]:
    """For each backend, the `latest` npm named and the installed version the evidence will be
    on, or why the installed CLI is not the one planned. A deprecated backend may stay behind
    its planned version on a stable release (AGENTS.md rule 20, as `docs/RELEASING.md` details);
    nothing else may differ."""
    selected: dict[str, dict[str, str]] = {}
    problems: list[str] = []
    for backend in BACKENDS:
        update = plan[backend]
        planned = update["version"]
        found = cli_release(installed.get(backend))
        latest = update.get("held_below") or planned
        if found == (planned, ""):
            selected[backend] = {"latest": latest, "selected": planned}
        elif (
            update.get("deprecated")
            and found is not None
            and not found[1]
            and _version_key(found[0]) < _version_key(planned)
        ):
            selected[backend] = {"latest": latest, "selected": found[0]}
        else:
            problems.append(
                f"{backend}: installed {installed.get(backend)!r} is not {planned}, the version "
                f"planned; install it with `{' '.join(update.get('argv') or [])}` first"
            )
    return selected, problems


def _summarize_junit(xml_path: Path) -> dict[str, object] | None:
    """Reduce a JUnit report to node ids and counts, reading tag names and integers only.

    Never reads an element's text or its `message`/`type` attributes, and never looks at
    `<system-out>`/`<system-err>`: those carry the traceback and the captured output, which is
    where a model's prose or an echoed prompt would be. What comes back is which test did not
    pass and how it did not pass — enough to rerun that one test instead of respending on every
    suite, and not enough to leak anything (AGENTS.md rule 18).
    """
    try:
        root = ElementTree.parse(xml_path).getroot()
    except (OSError, ElementTree.ParseError):
        return None

    not_passed: list[dict[str, str]] = []
    counts = dict.fromkeys(_NOT_PASSED_OUTCOMES, 0)
    total = 0
    for case in root.iter("testcase"):
        total += 1
        outcome = next((child.tag for child in case if child.tag in _NOT_PASSED_OUTCOMES), None)
        if outcome is None:
            continue
        counts[outcome] += 1
        # `classname` and `name` are pytest's own identifiers, not model output.
        not_passed.append(
            {
                "test": f"{case.get('classname', '')}::{case.get('name', '')}",
                "outcome": outcome,
            }
        )
    return {"total": total, "counts": counts, "not_passed": not_passed}


def _run_backend_gate(
    backend: str, batch_id: str, extra_env: dict[str, str] | None = None
) -> dict[str, object]:
    """`extra_env` is the environment the backend's install was planned with, such as Claude
    Code's DISABLE_AUTOUPDATER=1, so nothing moves the CLI while its gate runs (#323)."""
    test_file = _TEST_FILES[backend]
    print(f"[{backend}] running {test_file} (AMICUS_REQUIRE_LIVE=1, -m integration) ...")
    env = {**os.environ, **(extra_env or {})}
    env["AMICUS_REQUIRE_LIVE"] = "1"
    with tempfile.TemporaryDirectory() as tmp:
        # The report is read, reduced and discarded with the temp dir; only the reduction is
        # ever written to `.release-evidence/`.
        report = Path(tmp) / "junit.xml"
        proc = subprocess.run(
            [
                "uv",
                "run",
                "pytest",
                "-m",
                "integration",
                "--no-cov",
                f"--junitxml={report}",
                test_file,
            ],
            cwd=REPO_ROOT,
            env=env,
            check=False,
        )
        summary = _summarize_junit(report)
    status = "PASSED" if proc.returncode == 0 else f"FAILED (exit {proc.returncode})"
    print(f"[{backend}] {status}")
    not_passed = summary["not_passed"] if summary is not None else None
    if isinstance(not_passed, list):
        for entry in not_passed:
            print(f"[{backend}]   {entry['outcome']}: {entry['test']}")
    entry_record: dict[str, object] = {
        "test_file": test_file,
        "exit_status": proc.returncode,
        "cli_version": _cli_version(backend),
        "batch_id": batch_id,
    }
    if summary is not None:
        entry_record["report"] = summary
    return entry_record


def _write_json(repo_root: Path, path: Path, payload: dict[str, object]) -> None:
    full_path = repo_root / path
    full_path.parent.mkdir(parents=True, exist_ok=True)
    full_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def _release_version(value: str) -> str:
    if not _RELEASE_VERSION.fullmatch(value):
        raise argparse.ArgumentTypeError(f"expected X.Y.Z, got {value!r}")
    return value


def _parse_args(argv: list[str]) -> argparse.Namespace | int:
    """Parse the command line; return the parsed arguments, or an exit code to stop with.

    argparse exits by raising SystemExit, for `--help` and for a bad argument alike. That is
    caught and turned into a return value so `main` stays a function tests can call.
    """
    parser = argparse.ArgumentParser(
        prog="record_live_gate_evidence.py",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--version",
        required=True,
        type=_release_version,
        metavar="X.Y.Z",
        help="the version being released; the checkout must declare it and must not tag it yet",
    )
    parser.add_argument(
        "--fix",
        action="store_true",
        help="a bug or security fix release: plan the CLIs with `print-updates --fix`",
    )
    parser.add_argument(
        "--override-fix-changelog",
        action="store_true",
        help="with --fix: record that the changelog section carries more than fixes",
    )
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2
    if args.override_fix_changelog and not args.fix:
        print("--override-fix-changelog applies only with --fix", file=sys.stderr)
        return 2
    return args


def _wrong_checkout(
    version: str, declared_version: Callable[[], str], tag_exists: Callable[[str], bool]
) -> list[str]:
    """Why this checkout cannot be the release tree for `version`; empty when it can be."""
    try:
        declared = declared_version()
    except (OSError, ValueError, KeyError) as exc:
        return [f"cannot read this checkout's declared version from pyproject.toml: {exc}"]
    if declared != version:
        return [
            f"this checkout declares version {declared}, not {version}.",
            "Run this from the release PR's worktree, not the main checkout (issue #241).",
        ]
    tag = f"v{version}"
    try:
        exists = tag_exists(tag)
    except (OSError, subprocess.CalledProcessError) as exc:
        return [f"cannot tell whether the tag {tag} exists: {exc}"]
    if exists:
        return [
            f"the tag {tag} already exists in this repository.",
            "If it is a local tag from an earlier attempt at this release that was never "
            f"pushed, delete it with `git tag -d {tag}` and rerun; if {tag} was released, "
            "this version cannot be released again.",
        ]
    return []


def main(
    argv: list[str] | None = None,
    *,
    repo_root: Path = REPO_ROOT,
    git_head: Callable[[], str] = _git_head,
    git_dirty_paths: Callable[[], list[str]] = _git_dirty_paths,
    run_gate: Callable[[str, str, dict[str, str]], dict[str, object]] = _run_backend_gate,
    declared_version: Callable[[], str] = _declared_version,
    tag_exists: Callable[[str], bool] = _tag_exists,
    plan_updates: Callable[[bool], tuple[dict[str, dict], list[str]]] = _plan_updates,
    cli_version: Callable[[str], str | None] = _cli_version,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> int:
    """Run every live gate and write EVIDENCE_PATH or FAILURE_PATH under `repo_root`.

    `git_head`, `git_dirty_paths`, `run_gate`, `declared_version`, `tag_exists`,
    `plan_updates`, `cli_version` and `now` are
    injectable seams: tests substitute fakes here (no real git repo, no subprocess, no live
    backend) to exercise the all-or-nothing write logic, the dirty-tree and wrong-checkout
    refusals and the failure-diagnostics path hermetically. The
    default arguments are what a real release run uses. `argv` is the command line without
    the program name; None means an empty one, not `sys.argv`, so a test calling `main()`
    never parses pytest's own arguments.
    """
    args = _parse_args([] if argv is None else argv)
    if isinstance(args, int):
        return args

    dirty = git_dirty_paths()
    if dirty:
        print("refusing to run: the working tree is dirty:", file=sys.stderr)
        for line in dirty:
            print(f"  {line}", file=sys.stderr)
        return 1

    wrong = _wrong_checkout(args.version, declared_version, tag_exists)
    if wrong:
        print("refusing to run:", *wrong, file=sys.stderr)
        return 1

    plan, problems = plan_updates(args.fix)
    observed_at = now().isoformat()
    selection: dict[str, dict[str, str]] = {}
    if not problems:
        installed = {backend: cli_version(backend) for backend in BACKENDS}
        selection, problems = select_versions(plan, installed)
    if problems:
        print("refusing to run: the backend CLIs are not the ones planned:", file=sys.stderr)
        for problem in problems:
            print(f"  {problem}", file=sys.stderr)
        return 1

    commit = git_head()
    batch_id = uuid.uuid4().hex
    backends: dict[str, dict[str, object]] = {}
    for backend in BACKENDS:
        backends[backend] = run_gate(backend, batch_id, dict(plan[backend].get("env") or {}))

    all_passed = all(entry["exit_status"] == 0 for entry in backends.values())
    # A CLI that moved while its gate ran is not the version the plan named.
    moved = [
        name
        for name, entry in backends.items()
        if cli_release(entry.get("cli_version")) != (selection[name]["selected"], "")
    ]
    tree_clean_after = not git_dirty_paths()

    record: dict[str, object] = {
        "batch_id": batch_id,
        "recorded_at": now().isoformat(),
        "commit": commit,
        "tree_clean": tree_clean_after,
        "backends": backends,
        "release": {
            "mode": "fix" if args.fix else "ordinary",
            "changelog_override": args.override_fix_changelog,
            "observed_at": observed_at,
            "backends": selection,
        },
    }

    if all_passed and tree_clean_after and not moved:
        _write_json(repo_root, EVIDENCE_PATH, record)
        print(f"wrote {EVIDENCE_PATH}: every live gate passed on {commit}.")
        return 0

    _write_json(repo_root, FAILURE_PATH, record)
    if not all_passed:
        failed = [name for name, entry in backends.items() if entry["exit_status"] != 0]
        print(f"one or more live gates failed: {', '.join(failed)}.", file=sys.stderr)
    if not tree_clean_after:
        print("the working tree became dirty during the run.", file=sys.stderr)
    if moved:
        print(f"a CLI's version changed during the run: {', '.join(moved)}.", file=sys.stderr)
    print(
        f"wrote {FAILURE_PATH} for diagnosis; {EVIDENCE_PATH} was left untouched.",
        file=sys.stderr,
    )
    return 1


def _check_commit(record: dict, head: str) -> list[str]:
    commit = record.get("commit")
    if isinstance(commit, str):
        if commit != head:
            return [f"record commit {commit!r} does not match HEAD {head!r}"]
        return []
    if "commit" in record:
        return ["record 'commit' is not a string"]
    return []


def _check_tree_clean(record: dict, tree_clean: bool) -> list[str]:
    problems: list[str] = []
    if not tree_clean:
        problems.append("the working tree is not clean right now; evidence cannot be trusted")
    if "tree_clean" in record and record.get("tree_clean") is not True:
        problems.append("record was taken on a dirty tree ('tree_clean' is not true)")
    return problems


def _check_batch_id(record: dict) -> list[str]:
    batch_id = record.get("batch_id")
    if not isinstance(batch_id, str) or not batch_id:
        return [f"record 'batch_id' must be a non-empty string, got {batch_id!r}"]
    return []


def _check_backends(record: dict) -> list[str]:
    problems: list[str] = []
    backends = record.get("backends")
    if not isinstance(backends, dict):
        if "backends" in record:
            problems.append("record 'backends' is not an object")
        backends = {}

    record_batch_id = record.get("batch_id")

    for name in BACKENDS:
        entry = backends.get(name)
        if entry is None:
            problems.append(f"record is missing an entry for backend '{name}'")
            continue
        if not isinstance(entry, dict):
            problems.append(f"record entry for backend '{name}' is not an object")
            continue
        for field in _REQUIRED_BACKEND_FIELDS:
            if field not in entry:
                problems.append(f"record entry for backend '{name}' is missing '{field}'")
        exit_status = entry.get("exit_status")
        if "exit_status" in entry and exit_status != 0:
            problems.append(f"backend '{name}' exit_status is {exit_status!r}, not 0")
        test_file = entry.get("test_file")
        if "test_file" in entry and test_file != _TEST_FILES[name]:
            problems.append(
                f"backend '{name}' test_file is {test_file!r}, expected {_TEST_FILES[name]!r}"
            )
        entry_batch_id = entry.get("batch_id")
        if "batch_id" in entry and entry_batch_id != record_batch_id:
            problems.append(
                f"backend '{name}' batch_id {entry_batch_id!r} does not match "
                f"record batch_id {record_batch_id!r}"
            )
    return problems


def _check_release(record: dict) -> list[str]:
    """The `release` block: which mode, and the version of each CLI the evidence is on. Only
    its shape and its agreement with the record are checked here; whether a hold was allowed
    depends on the tagged tree's contracts, which `check_release_state.py` reads."""
    release = record.get("release")
    if not isinstance(release, dict):
        return [] if "release" not in record else ["record 'release' is not an object"]
    problems: list[str] = []
    mode = release.get("mode")
    if mode not in _RELEASE_MODES:
        problems.append(
            f"record 'release.mode' must be one of {list(_RELEASE_MODES)}, got {mode!r}"
        )
    override = release.get("changelog_override")
    if not isinstance(override, bool):
        problems.append(f"record 'release.changelog_override' must be a boolean, got {override!r}")
    elif override and mode != "fix":
        problems.append("record 'release.changelog_override' is true outside a fix release")
    observed = release.get("observed_at")
    try:
        datetime.fromisoformat(observed) if isinstance(observed, str) else None
    except ValueError:
        observed = None
    if not isinstance(observed, str):
        problems.append("record 'release.observed_at' is not an ISO 8601 timestamp")
    chosen = release.get("backends")
    if not isinstance(chosen, dict) or set(chosen) != set(BACKENDS):
        return [*problems, f"record 'release.backends' must name exactly {list(BACKENDS)}"]
    entries = record.get("backends")
    for name in BACKENDS:
        entry = chosen[name]
        latest = entry.get("latest") if isinstance(entry, dict) else None
        selected = entry.get("selected") if isinstance(entry, dict) else None
        if not (
            isinstance(latest, str)
            and isinstance(selected, str)
            and _RELEASE_VERSION.fullmatch(latest)
            and _RELEASE_VERSION.fullmatch(selected)
        ):
            problems.append(f"record 'release.backends.{name}' needs X.Y.Z 'latest' and 'selected'")
            continue
        if _version_key(selected) > _version_key(latest):
            problems.append(f"backend '{name}' selected {selected} is ahead of latest {latest}")
        gate = entries.get(name) if isinstance(entries, dict) else None
        if not isinstance(gate, dict):
            continue  # `_check_backends` already reports the malformed entry
        recorded = gate.get("cli_version")
        if cli_release(recorded) != (selected, ""):
            problems.append(
                f"backend '{name}' cli_version {recorded!r} is not the stable release "
                f"{selected} the record says the evidence is on"
            )
    return problems


def _parse_recorded_at(record: dict) -> tuple[datetime | None, list[str]]:
    """Whether `recorded_at` is a usable timestamp at all, separate from how old it is.

    Split out so `validate_record` can reject a malformed timestamp without applying an age
    limit: a record carrying `"recorded_at": 123` is broken whoever reads it, while a record
    carrying a valid but old timestamp is only a problem before the tag exists. Returns the
    parsed timestamp, or None with the reason it could not be used.
    """
    recorded_at = record.get("recorded_at")
    if not isinstance(recorded_at, str):
        if "recorded_at" in record:
            return None, [f"record 'recorded_at' is not a string, got {recorded_at!r}"]
        return None, []

    try:
        parsed = datetime.fromisoformat(recorded_at)
    except ValueError:
        return None, [f"record 'recorded_at' is not a valid ISO 8601 timestamp: {recorded_at!r}"]

    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed, []


def _check_age(recorded_at: datetime, now: datetime, max_age_hours: int) -> list[str]:
    age_seconds = (now - recorded_at).total_seconds()
    if age_seconds < 0:
        return ["record 'recorded_at' is in the future"]
    if age_seconds > max_age_hours * 3600:
        hours = age_seconds / 3600
        return [f"record is too old: recorded {hours:.1f}h ago, max age is {max_age_hours}h"]
    return []


def validate_record(record: dict, *, head: str, tree_clean: bool) -> list[str]:
    """Every check on an evidence record EXCEPT freshness.

    "Except freshness" means the age limit only. A `recorded_at` that is missing, not a
    string, or not a parseable timestamp is a broken record whoever reads it, and is rejected
    here too.

    Split out of `validate` so `scripts/check_release_state.py` can reuse it in the publish
    workflow, where the age limit must not be applied: a tag is immutable, so queue time or a slow
    deployment approval could otherwise turn a legitimate tag into one that can never be
    published. Freshness belongs to the local pre-tag procedure, where a stale record can
    still be replaced by re-running the gates.
    """
    if not isinstance(record, dict):
        return ["record is not a JSON object"]

    problems: list[str] = [
        f"record is missing required field '{field}'"
        for field in _REQUIRED_TOP_LEVEL_FIELDS
        if field not in record
    ]
    problems += _check_commit(record, head)
    problems += _check_tree_clean(record, tree_clean)
    problems += _check_batch_id(record)
    problems += _check_backends(record)
    problems += _check_release(record)
    problems += _parse_recorded_at(record)[1]
    return problems


def validate(
    record: dict, *, head: str, tree_clean: bool, now: datetime, max_age_hours: int = 24
) -> list[str]:
    """Check a live-gate evidence record against the facts of the run about to tag it.

    Pure: reads only its arguments, never the filesystem, never shells out. This is what makes
    the negative controls in tests/test_release_evidence.py ordinary unit tests instead of
    manual mutations of a file on disk.

    Returns a list of human-readable problems; an empty list means the record is usable release
    evidence -- i.e. it shows all three live gates (codex, claude, pi) PASSED, on this exact
    commit, on a clean tree, recently enough to still be trustworthy, each backend entry
    naming the suite that backend's gate actually runs (`test_file` matches `_TEST_FILES`),
    and every entry sharing the record's own `batch_id` -- proof they came from the
    same run rather than a hand-repaired mix of entries from different runs.
    """
    problems = validate_record(record, head=head, tree_clean=tree_clean)
    if not isinstance(record, dict):
        return problems
    recorded_at, shape_problems = _parse_recorded_at(record)
    # A shape problem is already in `problems` via validate_record; don't report it twice.
    if recorded_at is not None and not shape_problems:
        problems += _check_age(recorded_at, now, max_age_hours)
    return problems


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
