"""Gather a git diff for review. We run git ourselves so the agent gets exactly the
reviewed text (redacted, bounded) rather than reaching for files itself.

CLI-agnostic: timeout and byte budget are passed in by the caller so this module
stays free of project config. Scopes: working_tree | branch | commit."""

from __future__ import annotations

import contextlib
import hashlib
import io
import math
import os
import re
import signal
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, TypeVar

from amicus.orchestration import gitproc
from amicus.sdk.core import streamcap
from amicus.sdk.core.redaction import DiffRedactor

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

T = TypeVar("T")

_REF_RE = re.compile(r"^[A-Za-z0-9._/-]+$")
_WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:")

# Repo-config-independent `-c` overrides sent on every git invocation here. These run in
# the server process against a possibly-untrusted workspace, so:
#   core.quotepath=true  -- deterministic path-header quoting regardless of the caller's
#                           config (git still C-quotes control chars either way; this only
#                           governs high-bit bytes, keeping the reviewed diff caller-agnostic).
#   core.fsmonitor=false -- never execute a repo-configured fsmonitor program. Index-refreshing
#                           commands (diff, ls-files --others) otherwise spawn it in-process,
#                           outside the agent sandbox (mirrors worktree.py's hardening).
#   color.ui / color.diff=false -- a repository whose config says `always` colors a diff even
#                           into a pipe, and an escape sequence ahead of `diff --git` or of a
#                           line's `+` hides both from the redactor: the file is neither
#                           withheld nor masked.
#   diff.submodule=short -- a gitlink is its one `Subproject commit` line. `log` and `diff`
#                           would expand it into another repository's history or files,
#                           rendered by a child git these flags do not reach.
#   diff.noprefix / mnemonicPrefix / srcPrefix / dstPrefix -- pinned to git's `a/` and `b/`.
#                           The redactor reads a file's path out of its `diff --git` header;
#                           a configured prefix such as `foo` turns `id_rsa` into
#                           `fooid_rsa`, which is not withheld, and any other one is
#                           reported as part of the path.
_GIT_HARDENING_FLAGS = [
    "-c",
    "core.quotepath=true",
    "-c",
    "core.fsmonitor=false",
    "-c",
    "color.ui=false",
    "-c",
    "color.diff=false",
    "-c",
    "diff.submodule=short",
    "-c",
    "diff.noprefix=false",
    "-c",
    "diff.mnemonicPrefix=false",
    "-c",
    "diff.srcPrefix=a/",
    "-c",
    "diff.dstPrefix=b/",
]

# The accepted `untracked` policies (kept in sync with schemas.Untracked at the API
# boundary). _core validates its own inputs so a raw worker spec or future direct caller
# can't pass a bad value and get a silently-degraded review (#322).
_UNTRACKED_POLICIES = frozenset({"explicit_only", "include", "exclude"})

# Upper bound (UTF-8 BYTES) on the resolved core.excludesFile value (#330 review). The
# value comes from merged git config, which INCLUDES the untrusted repo-local `.git/config`,
# so a workspace could set an arbitrarily large value. A real filesystem path is far under
# this; a larger value is rejected (fail-closed) rather than interpolated into the next git
# argv (where it would spike server memory and could exceed the OS argv limit, E2BIG).
_EXCLUDES_VALUE_MAX = 8192

# F1a: maximum bytes of git stderr retained in memory (keeps draining to avoid
# the >64 KB pipe-buffer deadlock while bounding how much we hold).
_STDERR_CAP = 64 * 1024

# F3: per-line memory ceiling for the diff stream reader — distinct from the
# display/store cap (max_bytes). Ensures lines up to 8 MiB (minified JS/CSS,
# etc.) are processed whole so diff_bytes stays exact and the redactor sees
# the full line before it decides what to store.
_MAX_DIFF_LINE_BYTES = 8 * 1024 * 1024


class InvalidScopeError(ValueError):
    """Unrecognized diff scope."""


class InvalidBaseError(ValueError):
    """Malformed/unsafe/unresolvable base ref for scope=branch."""


class InvalidCommitError(ValueError):
    """Malformed/unsafe/unresolvable commit for scope=commit."""


class InvalidPathsError(ValueError):
    """Malformed/unsafe git pathspec filter."""


class InvalidUntrackedError(ValueError):
    """The `untracked` policy is not one of explicit_only/include/exclude. Raised at
    gather_diff entry so a mistyped value fails loudly instead of silently behaving
    like `exclude` and reporting a successful partial review."""


class GitUnavailableError(RuntimeError):
    """git executable missing or unlaunchable."""


class WorkspaceMissingError(RuntimeError):
    """The directory git was to run in no longer exists, or is not a directory (#248): it
    passed workspace resolution and vanished before the spawn, which raises the same
    FileNotFoundError a missing git executable does."""


def _spawn_failure(cwd: str) -> Exception:
    """The error for a git spawn that raised FileNotFoundError or NotADirectoryError: the
    directory, when it is gone, else the executable."""
    if not Path(cwd).is_dir():
        return WorkspaceMissingError(f"workspace directory no longer exists: {cwd}")
    return GitUnavailableError("git executable not found")


class NotAGitRepoError(RuntimeError):
    """The selected workspace is not a git working tree."""


@dataclass
class DiffSummary:
    files_changed: int = 0
    lines_added: int = 0
    lines_removed: int = 0


@dataclass
class DiffResult:
    text: str
    summary: DiffSummary
    truncated: bool = False
    truncation_hint: str | None = None
    redacted_paths: list[str] = field(default_factory=list)
    # #433: the same union `redacted_paths` carries, split by what happened to each
    # file. `withheld_paths`: hunks dropped whole (the file path itself looked
    # secret-bearing). `masked_paths`: sent, but with >=1 inline value replaced.
    # Disjoint, each in its own encounter order. `inline_masks`: total emitted
    # replacement markers across `masked_paths` (see `DiffRedactor`/
    # `_redact_secret_values` for why that differs from a raw candidate-match count).
    withheld_paths: list[str] = field(default_factory=list)
    masked_paths: list[str] = field(default_factory=list)
    inline_masks: int = 0
    diff_bytes: int = 0
    # Untracked-file coverage (#319). Counts scoped to the review's pathspec.
    # `untracked_detected` is None for non-working_tree scopes, where untracked files
    # are irrelevant; `untracked_included` is how many were actually gathered (and thus
    # sent). `detected - included` is the omitted (unreviewed) count.
    untracked_detected: int | None = None
    untracked_included: int = 0
    # #336: working_tree gathers run several sequential git invocations (summary, diff,
    # untracked). This flags a best-effort detection that the working tree was modified across
    # that window, so the gathered pieces may not describe one consistent snapshot. Only ever
    # set for working_tree; branch/commit gather from immutable git objects (their refs are pinned
    # to object IDs once, so their separate invocations can't disagree — #355) and run no check.
    tree_changed_during_gather: bool = False


def _valid_ref(ref: str) -> bool:
    return bool(ref) and not ref.startswith("-") and bool(_REF_RE.match(ref))


def normalize_paths(paths: list[str] | None) -> list[str] | None:
    """Validate path filters before they reach git argv."""
    if not paths:
        return None
    normalized: list[str] = []
    for path in paths:
        if path == "":
            raise InvalidPathsError("paths entries must not be empty")
        if "\0" in path:
            # No file name holds one, and argv cannot carry one: git would never be reached.
            raise InvalidPathsError("path must not contain a NUL character")
        if path.startswith("-"):
            raise InvalidPathsError(f"path must not start with '-': {path!r}")
        if path.startswith(":"):
            raise InvalidPathsError(f"git pathspec magic is not supported: {path!r}")
        if "\\" in path:
            raise InvalidPathsError(f"path must use '/' separators: {path!r}")
        if path.startswith("/") or _WINDOWS_DRIVE_RE.match(path):
            raise InvalidPathsError(f"path must be repo-relative: {path!r}")
        if any(segment == ".." for segment in path.split("/")):
            raise InvalidPathsError(f"path must not contain '..' segments: {path!r}")
        normalized.append(path)
    return normalized


def _is_not_git_repo_error(stderr: str) -> bool:
    return "not a git repository" in stderr.lower()


def _git(
    cwd: str,
    args: list[str],
    timeout: float,
    extra_env: dict[str, str] | None = None,
    stdin: str | None = None,
) -> str:
    env = _base_git_env()
    if extra_env:
        env.update(extra_env)
    try:
        proc = subprocess.run(
            # See _GIT_HARDENING_FLAGS. encoding+surrogateescape so non-UTF-8 bytes git
            # may emit or consume (binary paths, symlink targets) round-trip instead of
            # raising UnicodeDecodeError/UnicodeEncodeError.
            ["git", *_GIT_HARDENING_FLAGS, *args],
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="surrogateescape",
            timeout=timeout,
            check=False,
            env=env,
            input=stdin,
        )
    except (FileNotFoundError, NotADirectoryError) as exc:
        raise _spawn_failure(cwd) from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"git {' '.join(args)} timed out after {timeout}s") from exc
    if proc.returncode != 0:
        message = proc.stderr.strip() or "git failed"
        if _is_not_git_repo_error(message):
            raise NotAGitRepoError(message)
        raise RuntimeError(message)
    return proc.stdout


def _review_root(cwd: str, timeout: float) -> str:
    """The directory every git call of a review runs from (#684): the work tree's top level,
    or ``cwd`` itself where there is no work tree (a bare repository, which commit and branch
    review read objects from). The path is read as bytes and loses exactly the one newline git
    ends it with, so a directory name with a CR, or ending in a newline, comes back intact."""
    if _git(cwd, ["rev-parse", "--is-inside-work-tree"], timeout).strip() != "true":
        return cwd
    env = _base_git_env()
    try:
        proc = subprocess.run(
            ["git", *_GIT_HARDENING_FLAGS, "rev-parse", "--show-toplevel"],
            cwd=cwd,
            capture_output=True,
            timeout=timeout,
            check=False,
            env=env,
        )
    except (FileNotFoundError, NotADirectoryError) as exc:
        raise _spawn_failure(cwd) from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"git rev-parse timed out after {timeout}s") from exc
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.decode("utf-8", "replace").strip() or "git failed")
    return os.fsdecode(proc.stdout.removesuffix(b"\n"))


# Generous per-record cap (UTF-8 BYTES) for EVERY git stream this module reads through
# `_run_git_lines` — both untracked listings, both numstats, and the working-tree state token.
# A single path or numstat record far larger than any real one (a genuine path is < PATH_MAX)
# is truncated by the bounded reader; each consumer then decides what a truncated record
# means for it (the untracked GATHER fails loudly rather than hashing a fabricated name;
# `count_untracked` counts it, since it never reads the file behind the name; `_sum_numstat`
# counts it too, since its numeric fields precede the pathname). Bounds transient per-record
# memory without touching real input.
_STREAM_RECORD_MAX = 1 << 20

# Sanity ceiling (UTF-8 BYTES) on a single untracked path. No real repo-relative path
# approaches this (OS PATH_MAX is ~4 KiB), so a longer record — a genuinely absurd path or one
# the bounded reader truncated near its byte cap — is rejected outright rather than hashed under
# a corrupt name. A pure length test, so it cannot false-positive a normal filename that merely
# happens to end in the reader's truncation-marker text.
#
# INVARIANT (`_STREAM_RECORD_MAX` > this): a reader-truncated record is ~`_STREAM_RECORD_MAX`
# bytes, so it only trips this reject while the reader cap stays well ABOVE this ceiling. If the two
# ever crossed, a truncated (corrupt) path could fall under this ceiling and be hashed anyway,
# silently restoring the bug this reject removes. Pinned by
# test_untracked_reject_ceiling_below_reader_cap.
_MAX_UNTRACKED_PATH_BYTES = 8192


def _run_git_lines(
    args: list[str],
    *,
    cwd: str,
    env: dict[str, str],
    timeout: int,
    sep: str,
    consume: Callable[[Iterator[str]], T],
    excludes: list[str] | None = None,
) -> T:
    """Run a hardened ``git`` command through the bounded streaming runner
    (:func:`gitproc.run_lines`), mapping its typed errors back onto this module's git error
    vocabulary exactly as :func:`_git` does — same error types, and a timeout message naming the
    same ``args`` — so a streamed call and a captured call fail the same way. ``excludes``
    (``-c core.excludesFile=...``) is injected ahead of the subcommand for the untracked-
    enumeration calls (#330). A record cap of :data:`_STREAM_RECORD_MAX` keeps transient
    memory O(one record + chunk)."""
    argv = ["git", *_GIT_HARDENING_FLAGS, *(excludes or []), *args]
    try:
        return gitproc.run_lines(
            argv,
            cwd=cwd,
            env=env,
            timeout=timeout,
            max_line_bytes=_STREAM_RECORD_MAX,
            sep=sep,
            consume=consume,
        )
    except gitproc.GitBinaryNotFound as exc:
        raise _spawn_failure(cwd) from exc
    except gitproc.GitStreamTimeout as exc:
        raise RuntimeError(f"git {' '.join(args)} timed out after {timeout}s") from exc
    except gitproc.GitStreamFailed as exc:
        message = exc.stderr.strip() or "git failed"
        if _is_not_git_repo_error(message):
            raise NotAGitRepoError(message) from exc
        raise RuntimeError(message) from exc


def _sum_numstat(records: Iterator[str]) -> tuple[int, int, int]:
    """Sum a newline-delimited ``git diff --numstat`` stream into
    ``(files, lines_added, lines_removed)``.

    The single parser for every numstat this module reads — the tracked diff's summary and
    the throwaway-index diff behind untracked gathering — so the two can never drift. It
    consumes the stream record-by-record (never a whole capture), because ``--numstat``
    emits one record per changed file and is therefore unbounded in the workspace's
    changed-file count (#331, #350).

    Format notes, all load-bearing:

    * Records are newline-delimited, NOT ``-z``: a rename keeps its whole ``old => new``
      pathname inside the third field, so the split still yields exactly three fields.
      (``-z`` would restructure a rename into several NUL-separated fields.)
    * ``-`` stands in for either count on a binary file: it is one changed *file* with no
      line tally, so it is counted in ``files`` and left out of the line totals.
    * A record whose split is not three fields is skipped rather than fatal — the
      pre-existing posture of both parsers this replaced.
    * A record the bounded reader truncated mid-pathname still counts exactly: both numeric
      columns and both tabs precede the pathname. Counting it beats failing loudly (the
      arithmetic is recoverable) and beats sniffing the truncation marker (which would
      false-positive a real pathname containing that text).
    * The trailing separator, when present, lands on the *pathname* field — never on a
      numeric column — so the final record of output that does not end in a newline counts
      like any other. It is stripped anyway, to keep the parsed pathname clean for any
      future field this consumer grows.
    """
    files = added = removed = 0
    for record in records:
        parts = record.rstrip("\n").split("\t")
        if len(parts) != 3:
            continue
        files += 1
        if parts[0].isdigit():
            added += int(parts[0])
        if parts[1].isdigit():
            removed += int(parts[1])
    return files, added, removed


def _path() -> str:
    return os.environ.get("PATH", "/usr/bin:/bin:/usr/local/bin")


# The ONLY env vars the excludes resolver adds on top of the enumeration child's stripped
# env (`_base_git_env`). They locate the user's GLOBAL git config + excludes layer — the one
# thing the HOME-stripped child cannot see — so the resolver reports exactly the effective
# `core.excludesFile` the child would honor if it had that layer. This is an ALLOWLIST (not a
# denylist) on purpose: everything else is EXCLUDED by omission so the resolver reads the SAME
# system + local layers, and discovers the SAME repo, as the child — no divergence can mask an
# ignore the child would honor (#330 review). Deliberately omitted:
#   * repo-discovery vars (GIT_DIR, GIT_CEILING_DIRECTORIES, GIT_DISCOVERY_ACROSS_FILESYSTEM,
#     …) — the resolver must discover the same repo the child does, for the local layer;
#   * the `git config`-only single-file override GIT_CONFIG and command-scope injection
#     (GIT_CONFIG_COUNT/KEY/VALUE/PARAMETERS) — the child honors none of these;
#   * GIT_CONFIG_SYSTEM / GIT_CONFIG_NOSYSTEM — the child reads git's compiled-in SYSTEM
#     config and honors neither, so the resolver must too. Honoring an inherited
#     GIT_CONFIG_NOSYSTEM would let the resolver miss a system `core.excludesFile` the child
#     still applies, and the injected `-c` would then mask it.
_RESOLVER_GLOBAL_CONFIG_VARS = (
    "HOME",
    "XDG_CONFIG_HOME",
    "GIT_CONFIG_GLOBAL",
)


def _base_git_env() -> dict[str, str]:
    """The complete replacement environment for every hardened git child here: C locale
    for deterministic output plus PATH, and nothing else. No HOME/XDG means git reads no
    global config (hooks, fsmonitor, attributes) from the user's home — deliberate
    hardening. The global *excludes* layer, which is data-only, is reintroduced narrowly
    and explicitly via `-c core.excludesFile` on the untracked-enumeration calls (see
    `_global_excludes_flags`); nothing else from the user's home is restored."""
    return {"LC_ALL": "C", "LANG": "C", "PATH": _path()}


def _resolver_env() -> dict[str, str]:
    """Environment for the excludes resolver (:func:`_global_excludes_flags`): the
    enumeration child's stripped env (:func:`_base_git_env`) plus ONLY the global-config
    source vars in :data:`_RESOLVER_GLOBAL_CONFIG_VARS`. Building it as base-plus-allowlist
    (rather than server-env-minus-denylist) guarantees the resolver differs from the child
    solely by the global config layer: it discovers the same repo (no inherited GIT_DIR or
    GIT_CEILING_DIRECTORIES) and reads the same system+local config, so it can never inject
    an override that masks a repo-local ``core.excludesFile`` the child would honor (#330)."""
    env = _base_git_env()
    for var in _RESOLVER_GLOBAL_CONFIG_VARS:
        value = os.environ.get(var)
        if value is not None:
            env[var] = value
    return env


def _default_excludes_path() -> str | None:
    """git's default `core.excludesFile` location, computed from the SERVER's env (which
    has HOME/XDG): ``$XDG_CONFIG_HOME/git/ignore`` when ``XDG_CONFIG_HOME`` is set and
    non-empty, else ``$HOME/.config/git/ignore``. ``None`` only when HOME is truly unset.

    git distinguishes an UNSET HOME from a present-but-EMPTY one: with ``HOME=""`` it uses
    ``/.config/git/ignore`` (empty home == ``/``), so match that with ``home is not None``
    and a literal ``$HOME/...`` join — ``Path("") / ".config"`` would wrongly yield a
    *relative* path. Only a truly-unset HOME (and no XDG) means no default (#330 review)."""
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg:  # git: an unset OR empty XDG_CONFIG_HOME falls through to $HOME
        return str(Path(xdg) / "git" / "ignore")
    home = os.environ.get("HOME")
    if home is not None:
        return f"{home}/.config/git/ignore"
    return None


def _global_excludes_flags(cwd: str, timeout: int) -> list[str]:
    """``-c core.excludesFile=<path>`` args that re-supply the user's GLOBAL git-ignore
    layer to the HOME-stripped enumeration children (#330), which otherwise misclassify a
    globally-ignored file (e.g. one listed in ``~/.config/git/ignore``) as untracked and
    — with ``untracked="include"`` — send its contents to the agent.

    The effective path is resolved from the SERVER's own environment, which has HOME/XDG,
    mirroring git's own resolution:

    * If ``core.excludesFile`` is SET in the merged config (system+global+local, at git's
      own precedence via ``git config``), its value is used verbatim — even if the file is
      empty, missing, or a directory — because an explicit setting SUPPRESSES the default
      location in git's semantics (``-c core.excludesFile=/missing`` disables global
      ignores rather than falling back). Reading the repo-local layer here honors
      local-over-global precedence, so this never overrides a repo-local setting.
    * If UNSET, the default location (:func:`_default_excludes_path`) is used, even if
      absent (git no-ops on a missing excludes file). If no default is computable, no flag
      is emitted (the child then has no global layer, matching git under the same env).

    The resolver runs under :func:`_resolver_env` (the child's stripped env plus only the
    global-config source vars), anchored to ``cwd``, so it discovers the same repo and reads
    the same system+local config the child does — adding only the global layer. ``--path``
    expands a leading ``~``. A relative value is passed through UNCHANGED: git resolves a
    relative ``core.excludesFile`` against the process cwd, and the enumeration child runs
    with the SAME ``cwd``, so the relative form resolves identically (joining it onto ``cwd``
    here would double-prefix under a relative ``cwd``).

    ``-z`` NUL-terminates the value so an excludesFile path containing a newline is
    preserved intact (a plain ``--get`` would let a multi-line value be truncated to its
    first line, pointing at the wrong ignore file). The value is read through
    :func:`gitproc.run_lines` — the shared watchdog/concurrent-stderr-drain runner — so a
    stalled or verbose child is killed at ``timeout`` and never deadlocks, and memory stays
    bounded. Merged config includes the untrusted repo-local layer, so accumulation stops
    and fails closed once the value's UTF-8 length exceeds :data:`_EXCLUDES_VALUE_MAX`,
    rather than materializing an arbitrarily large value and interpolating it into the next
    git argv. Fails loud on that or any ``git config`` outcome other than "found" (0) or
    "absent" (1) so a broken resolver cannot silently restore the egress bug."""
    env = _resolver_env()

    def _read_value(lines: Iterator[str]) -> str:
        # `git config -z --get` prints `<value>\0`; the value may itself contain newlines, so
        # accumulate physical lines until the NUL terminator — enforcing the byte cap DURING
        # accumulation (+1 for the NUL) so a pathological multi-line value cannot defeat the
        # bound. run_lines drains and bounds anything left unread.
        parts: list[str] = []
        total = 0
        for line in lines:
            parts.append(line)
            total += len(line.encode("utf-8", "surrogateescape"))
            if total > _EXCLUDES_VALUE_MAX + 1:
                raise RuntimeError(
                    "core.excludesFile value exceeds the size cap; refusing to use it"
                )
            if "\0" in line:
                break
        return "".join(parts)

    try:
        # max_line_bytes sits above the reject cap so no in-cap value is truncated; a larger
        # single line is truncated (bounding memory) and then rejected by the cap check.
        raw = gitproc.run_lines(
            ["git", "--no-pager", "config", "-z", "--path", "--get", "core.excludesFile"],
            cwd=cwd,
            env=env,
            timeout=timeout,
            max_line_bytes=_EXCLUDES_VALUE_MAX + 1024,
            consume=_read_value,
        )
    except gitproc.GitBinaryNotFound as exc:
        raise _spawn_failure(cwd) from exc
    except gitproc.GitStreamTimeout as exc:
        raise RuntimeError(f"git config core.excludesFile timed out after {timeout}s") from exc
    except gitproc.GitStreamFailed as exc:
        if exc.returncode == 1:  # git config: key absent across all config
            default = _default_excludes_path()
            if default is None:
                return []
            return ["-c", f"core.excludesFile={default}"]
        raise RuntimeError(exc.stderr.strip() or "git config core.excludesFile failed") from exc
    # `-z`: the value is everything up to the NUL terminator (byte-exact, newlines intact).
    value = raw.split("\0", 1)[0]
    if len(value.encode("utf-8", "surrogateescape")) > _EXCLUDES_VALUE_MAX:
        raise RuntimeError("core.excludesFile value exceeds the size cap; refusing to use it")
    return ["-c", f"core.excludesFile={value}"]


def _resolve_commit(cwd: str, ref: str, timeout: int) -> str | None:
    """Resolve ``ref`` to its immutable commit object ID via
    ``git rev-parse --verify --quiet <ref>^{commit}``, or ``None`` if it does not resolve to a
    commit. Maps launch/repo failures onto this module's error vocabulary exactly as
    :func:`_git` does.

    Pinning the mutable refs a gather reads (``HEAD``, a branch ``base``, a symbolic ``commit``)
    to object IDs BEFORE the summary/diff invocations is what keeps those separate ``git`` calls
    describing the SAME object: a concurrent commit/reset/ref-update between them can no longer
    split the summary from the transmitted patch while coverage still reports ``complete`` (#355).
    """
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"],
            cwd=cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="surrogateescape",
            timeout=timeout,
            check=False,
            env=_base_git_env(),
        )
    except (FileNotFoundError, NotADirectoryError) as exc:
        raise _spawn_failure(cwd) from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"git rev-parse timed out after {timeout}s") from exc
    if proc.returncode != 0:
        if _is_not_git_repo_error(proc.stderr):
            raise NotAGitRepoError(proc.stderr.strip() or "not a git repository")
        return None
    return proc.stdout.strip() or None


def _require_head(cwd: str, timeout: int) -> str:
    """Resolve HEAD to its commit object ID, or raise if it does not resolve (an unborn branch).

    #355 review F1: the pre-fix scopes fell back to the symbolic ``HEAD`` when it could not be
    pinned, but that reintroduces exactly the mutable ref this change removes — if HEAD is unborn
    at resolution but a first commit appears mid-gather, the separate summary/diff invocations can
    resolve different commits, and ``branch`` scope has no state token to catch it. There is no
    committed base to diff against anyway, so fail closed (a `RuntimeError`, caught by
    ``orchestration.GITDIFF_EXCEPTIONS`` like the git error the old fallback ultimately produced)
    rather than pin to something mutable."""
    head = _resolve_commit(cwd, "HEAD", timeout)
    if head is None:
        raise RuntimeError(
            "cannot resolve HEAD to a commit (unborn branch?); the diff has no committed base"
        )
    return head


def _commit_base(cwd: str, commit_sha: str, timeout: int) -> str:
    """The tree-ish a commit-scope review diffs ``commit_sha`` against: its first parent, or the
    repository's empty tree for a root commit (#682).

    The parents come from the commit object's own ``parent`` headers, not from a history walk,
    because a shallow boundary hides parents from ``rev-list`` while the object still names
    them. A named first parent that is not present locally fails the gather (a ``RuntimeError``,
    mapped to ``git_unavailable``) instead of falling back to the empty tree, which would review
    the whole tree as if the commit had introduced it."""
    for line in _git(cwd, ["cat-file", "commit", commit_sha], timeout).split("\n"):
        if not line:  # end of the headers
            break
        if line.startswith("parent "):
            parent = line[len("parent ") :].strip()
            if _resolve_commit(cwd, parent, timeout) is None:
                raise RuntimeError(
                    "the commit's first parent is not present locally (a shallow clone?); "
                    "fetch more history to review it"
                )
            return parent
    return _empty_tree(cwd, timeout)


def _diff_args(
    cwd: str, scope: str, base: str | None, commit: str | None, timeout: int
) -> tuple[list[str], str | None]:
    """Build the git argv for ``scope`` and return it alongside the pinned HEAD object ID (only
    for ``working_tree``; ``None`` otherwise).

    #355: every ref that feeds these args is resolved to an immutable object ID HERE, once, so the
    summary and the transmitted diff — separate git invocations sharing this arg list — can never
    describe different objects under a concurrent ref move. The returned HEAD id lets the
    ``working_tree`` caller also disclose a HEAD move that its porcelain token cannot see on its
    own (review F2)."""
    # --no-ext-diff + --no-textconv prevent configured external/textconv diff
    # drivers from executing commands during our own git call.
    common = ["diff", "--no-ext-diff", "--no-textconv"]
    if scope == "working_tree":
        # Pin HEAD's tree (the diff's base side); the working tree it is compared against is still
        # mutable, which is #336's state-token concern, not this one. Return the pinned id so the
        # caller can compare it to HEAD at the end of the gather (review F2).
        head_sha = _require_head(cwd, timeout)
        return [*common, "--end-of-options", head_sha], head_sha
    if scope == "branch":
        # Distinguish an omitted base from a present-but-invalid one: an omitted input
        # renders as "omitted" rather than leaking the Python literal `None`/`''` into
        # the human message, while a real bad ref keeps its `repr` (which surfaces
        # stray whitespace/quoting the caller needs to see).
        if not base:
            raise InvalidBaseError("base ref is required for a branch diff but was omitted")
        if not _valid_ref(base):
            raise InvalidBaseError(f"invalid base ref: {base!r}")
        base_sha = _resolve_commit(cwd, base, timeout)
        if base_sha is None:
            raise InvalidBaseError(f"base ref does not resolve to a commit: {base!r}")
        # Pin both ends of the range. `<base_sha>...<head_sha>` preserves the three-dot merge-base
        # semantics of `<base>...HEAD` while being immutable. `branch` has no state token, so an
        # unresolvable HEAD fails closed (review F1) rather than falling back to a mutable ref.
        head_sha = _require_head(cwd, timeout)
        return [*common, "--end-of-options", f"{base_sha}...{head_sha}"], None
    if scope == "commit":
        if not commit:
            raise InvalidCommitError("commit is required for a commit diff but was omitted")
        if not _valid_ref(commit):
            raise InvalidCommitError(f"invalid commit: {commit!r}")
        # `^{commit}` peels an annotated tag to the commit it points at, so a `commit=<tag>` review
        # shows that commit's own diff rather than the tag object's metadata (tagger/message) —
        # the reviewable change set, matching this scope's intent (#355 review).
        commit_sha = _resolve_commit(cwd, commit, timeout)
        if commit_sha is None:
            raise InvalidCommitError(f"commit does not resolve: {commit!r}")
        # #682: a commit is reviewed against its FIRST parent (for a merge, what landed on the
        # branch it was merged into), or against the empty tree for a root. `git show` printed a
        # combined diff for a merge, which is empty for a clean one while --numstat still counted
        # files. One `git diff <base> <sha>` argument list now feeds both the summary and patch.
        return [
            *common,
            "--end-of-options",
            _commit_base(cwd, commit_sha, timeout),
            commit_sha,
        ], None
    raise InvalidScopeError(f"invalid scope: {scope}")


def _empty_tree(cwd: str, timeout: float, env: dict[str, str] | None = None) -> str:
    """The empty tree's object ID in ``cwd``'s own object format (#685).

    Diffing a temp index or a root commit against it yields exactly the entries as ``new file``
    patches. The id differs between SHA-1 and SHA-256 repositories, so it is asked of git
    (``hash-object -t tree --stdin`` on empty input, without ``-w``: nothing is written) under
    the same hardened environment as every other gather call, once per gather, and never cached
    across calls because one process can serve repositories of both formats."""
    return _git(cwd, ["hash-object", "-t", "tree", "--stdin"], timeout, env, stdin="").strip()


def _untracked_new_file_diff(
    cwd: str,
    norm_paths: list[str],
    timeout: int,
    acc: _BoundedDiffAccumulator,
    empty_tree: str,
) -> tuple[int, int]:
    """Build new-file patches for the untracked files among ``norm_paths`` and feed
    them into ``acc``.

    Returns ``(files, added_lines)``. ``git ls-files --others --exclude-standard``
    enumerates untracked files under the named paths while skipping gitignored ones;
    the injected ``-c core.excludesFile`` re-supplies the user's global ignore layer the
    HOME-stripped env would otherwise drop, so the set matches `git add`'s default (#330)
    and a globally-ignored file is never gathered and sent. An explicitly-named new file
    is thus reviewed instead of silently producing an empty review (#74). Untracked files
    can never appear in ``git diff HEAD``, so there is no double-counting with the tracked
    diff.

    The patches are produced by ``git`` itself: each discovered path's content is
    hashed into a blob and recorded in a throwaway index (``GIT_INDEX_FILE``, never the
    repo's real index/working tree), which is then streamed through
    ``_stream_redacted_diff`` into ``acc`` — so the diff is never materialised whole
    in memory (F1b). Letting git format the patch — rather than hand-rolling it —
    gets correct handling of symlinks (``mode 120000``), binary files,
    control-character path quoting, and line counts (via ``--numstat``) for free.

    Blobs are created with ``hash-object --no-filters`` and entries with
    ``update-index --cacheinfo`` (not ``git add``) so configured gitattributes clean
    filters and EOL normalization never run: gathering stays side-effect-free of repo
    config and the reviewer sees the raw working-tree bytes, matching the deliberate
    ``--no-ext-diff``/``--no-textconv`` posture elsewhere here.

    Object writes are redirected to a temp object dir (``GIT_OBJECT_DIRECTORY``), with
    the repo's real objects as a read-only alternate, so the raw (pre-redaction) bytes
    of an untracked secret never persist as a blob in the repo's own ``.git/objects``.
    The temp index and objects are discarded with the tempdir, leaving no trace.

    Both cardinality-driven git outputs are streamed, never captured whole (#331): the
    ``ls-files -z`` listing is fed record-by-record into the per-path index build (single
    enumeration — no second count that could disagree under concurrent mutation, #322 F3),
    and ``--numstat`` is summed through the same bounded reader. Memory stays O(one record +
    chunk) regardless of how many untracked files the workspace has. The whole composed
    listing-plus-index-build phase is bounded by one absolute ``deadline``: each per-path
    ``git`` child gets only the remaining time, and a consumer raise mid-stream reaps the
    ``ls-files`` producer, so the phase cannot run past ``timeout`` even though the producer's
    own watchdog only bounds the producer."""
    # `-c core.excludesFile=...` re-supplies the user's global ignore layer, which the
    # HOME-stripped env would otherwise drop, so a globally-ignored file is not gathered
    # and sent (#330). Passed via `_run_git_lines(excludes=...)`, which injects it ahead of the
    # subcommand.
    excludes = _global_excludes_flags(cwd, timeout)
    # Streaming the listing straight into the index build is a single enumeration (no separate
    # count that could disagree under concurrent mutation, #322 F3), so the temp object dir must
    # exist before enumeration starts. That means rev-parse + tempdir run even for a clean tree
    # (the old whole-capture path could early-return on an empty listing first); the extra work is
    # one cheap git call on a path only reached when untracked gathering was requested.
    real_objects = _git(
        cwd, ["rev-parse", "--path-format=absolute", "--git-path", "objects"], timeout
    ).strip()
    # One budget for the streamed producer AND the per-path consumer work it drives, so the
    # composed phase is bounded by `timeout` (the producer watchdog alone would not stop the
    # consumer once ls-files is killed — #331 review, HIGH).
    deadline = time.monotonic() + timeout
    with tempfile.TemporaryDirectory() as tmp:
        objects = Path(tmp) / "objects"
        objects.mkdir()
        env = {
            "GIT_INDEX_FILE": str(Path(tmp) / "index"),
            "GIT_OBJECT_DIRECTORY": str(objects),
            "GIT_ALTERNATE_OBJECT_DIRECTORIES": real_objects,
        }

        def _budget() -> float:
            # Time left in the phase deadline, recomputed at EVERY nested git call so a slow
            # `hash-object` shrinks what `update-index` gets — the composed phase never runs
            # materially past `timeout` (#331 review, HIGH). Raises the moment it is spent
            # so the raise reaps the ls-files producer via run_lines.
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeError(f"untracked index build timed out after {timeout}s")
            return remaining

        def _index_untracked(records: Iterator[str]) -> int:
            # ls-files -z emits `path\0` per file; the bounded reader yields each record WITH
            # its trailing NUL (embedded newlines preserved). Build the throwaway index one
            # path at a time — never materialising the whole listing.
            count = 0
            for record in records:
                path = record[:-1] if record.endswith("\0") else record
                if not path:  # defensive: ls-files -z does not emit an empty record
                    continue
                if len(path.encode("utf-8", "surrogateescape")) > _MAX_UNTRACKED_PATH_BYTES:
                    # No real repo-relative path approaches this ceiling, so an over-long record
                    # — whether a genuinely huge path or one the reader truncated (leaving it
                    # near the byte cap) — is pathological. Fail loudly rather than hash it; a
                    # length test can't false-positive a normal name the way sniffing the
                    # reader's truncation marker could (#331 review, MEDIUM).
                    raise RuntimeError(
                        f"untracked path exceeds {_MAX_UNTRACKED_PATH_BYTES} bytes; "
                        "refusing to hash it"
                    )
                full = Path(cwd) / path
                try:
                    if full.is_symlink():
                        # Hash the link target text, not the dereferenced file, as a 120000 blob.
                        mode = "120000"
                        target = os.readlink(full)  # noqa: PTH115 — raw target, not a Path
                        blob = _git(
                            cwd, ["hash-object", "-w", "--stdin"], _budget(), env, stdin=target
                        )
                    else:
                        mode = "100755" if full.stat().st_mode & 0o111 else "100644"
                        hash_args = ["hash-object", "--no-filters", "-w", "--", path]
                        blob = _git(cwd, hash_args, _budget(), env)
                except FileNotFoundError as exc:
                    # The file was enumerated by ls-files but vanished (a concurrent delete)
                    # before this build could stat/read it. Surface a structured RuntimeError
                    # (caught by orchestration.GITDIFF_EXCEPTIONS) instead of letting a raw
                    # FileNotFoundError escape the gather as an unstructured error (#353).
                    raise RuntimeError(f"untracked file vanished during gather: {path!r}") from exc
                cacheinfo = f"{mode},{blob.strip()},{path}"
                update_args = ["update-index", "--add", "--cacheinfo", cacheinfo]
                _git(cwd, update_args, _budget(), env)
                count += 1
            return count

        indexed = _run_git_lines(
            ["ls-files", "--others", "--exclude-standard", "-z", "--", *norm_paths],
            cwd=cwd,
            env=_base_git_env(),
            timeout=timeout,
            sep="\0",
            consume=_index_untracked,
            excludes=excludes,
        )
        if indexed == 0:
            return 0, 0
        diff_args = ["diff", "--no-ext-diff", "--no-textconv", "--cached", empty_tree]
        # F1b: stream through the bounded redactor instead of materialising the whole
        # patch as a string; extra_env carries GIT_INDEX_FILE / GIT_OBJECT_DIRECTORY.
        _stream_redacted_diff(cwd, diff_args, timeout, acc, extra_env=env)

        files, added, _removed = _run_git_lines(
            [*diff_args, "--numstat"],
            cwd=cwd,
            env={**_base_git_env(), **env},
            timeout=timeout,
            sep="\n",
            consume=_sum_numstat,
        )
        # Every entry is a never-committed file added whole, so `removed` is structurally 0.
        return files, added


def _summary(cwd: str, diff_args: list[str], timeout: int) -> DiffSummary:
    summary_args = list(diff_args)
    summary_args.insert(1, "--numstat")
    # Streamed, not captured whole: `--numstat` is one record per changed file, so a
    # whole capture is unbounded in the workspace's changed-file count on the DEFAULT
    # review path (#350). Memory stays O(one record + chunk).
    files, added, removed = _run_git_lines(
        summary_args,
        cwd=cwd,
        env=_base_git_env(),
        timeout=timeout,
        sep="\n",
        consume=_sum_numstat,
    )
    return DiffSummary(files_changed=files, lines_added=added, lines_removed=removed)


# How a review diff shows a carriage return (#631). A CR_MARK or CR_MARK_ESCAPE already in
# a file is shown prefixed by CR_MARK_ESCAPE, so the rendering is injective: no file text
# can look like a rendered carriage return or like another escaped symbol. The prompt says
# what both mean whenever a diff contains either symbol; see ``prompts.diff_block``.
CR_MARK = "\u240d"
CR_MARK_ESCAPE = "\u241b"


def render_carriage_returns(text: str) -> str:
    """``text`` with each ``\\r`` as CR_MARK and each CR_MARK or CR_MARK_ESCAPE already in
    it prefixed by CR_MARK_ESCAPE."""
    return (
        text.replace(CR_MARK_ESCAPE, CR_MARK_ESCAPE * 2)
        .replace(CR_MARK, CR_MARK_ESCAPE + CR_MARK)
        .replace("\r", CR_MARK)
    )


class _BoundedDiffAccumulator:
    """Feed logical diff lines through an incremental redactor, storing only the
    first ``max_bytes`` of redacted output while counting the full redacted size so
    ``diff_bytes`` stays exact. Memory stays bounded regardless of diff size."""

    def __init__(self, max_bytes: int) -> None:
        self._max_bytes = max_bytes
        self._redactor = DiffRedactor()
        self._head: list[str] = []
        # _stored tracks len("\n".join(self._head).encode("utf-8", "replace")) exactly,
        # including the joining newlines between lines, so text() is always <= max_bytes.
        self._stored = 0
        self._line_count = 0
        self._content_bytes = 0
        self.truncated = False

    @property
    def max_line_bytes(self) -> int:
        """Per-line byte cap passed to the stream reader.

        Two distinct caps:
        - ``_MAX_DIFF_LINE_BYTES``: a base per-line floor (8 MiB) — how much
          of a single line we buffer before processing (redacting + counting).
          Ensures a realistic long line (e.g. minified JS/CSS) is processed
          whole so ``diff_bytes`` stays exact and secrets at the boundary
          are fully seen by the redactor.
        - ``self._max_bytes``: display/store cap — how much redacted text is
          stored and returned. Lines that do not fit in ``text()`` are still
          counted in ``diff_bytes`` but dropped from the stored head.

        The effective per-line ceiling is ``max(_MAX_DIFF_LINE_BYTES, max_bytes)``
        — it SCALES UP with the operator-configured diff display budget
        (``<PREFIX>_MAX_INPUT_BYTES``), not a fixed 8 MiB. This means:
        - A line up to this ceiling is processed whole (exact ``diff_bytes``,
          full redaction visibility). Transient peak allocation is bounded by
          the operator budget, not attacker-controlled input size.
        - A line exceeding the ceiling is truncated by the stream reader, making
          ``diff_bytes`` a lower bound for that line."""
        return max(_MAX_DIFF_LINE_BYTES, self._max_bytes)

    def feed(self, logical_line: str) -> None:
        # #433 review C2: the redaction disclosure (withheld_paths/masked_paths/
        # inline_masks) must describe only what's actually RETAINED in `text()`, not
        # the full stream — `masked_paths` documents files SENT with a value replaced,
        # so a mask (or a withhold) whose output line(s) land in the dropped tail past
        # the byte cap must not be recorded. `track=False` computes this call's output
        # without applying its disclosure event; `commit_pending()` is called only once
        # EVERY output line this call produced is confirmed to have fit in `_head` —
        # `was_already_truncated` catches a call that starts already past the cap
        # (nothing it produces can ever land), and `overflowed_this_call` catches an
        # event whose OWN output line(s) are what first crosses the cap (a header line
        # that fits followed by a marker line that doesn't, say) — both must suppress
        # the commit, not just the obviously-post-cap case. Still exactly one pass:
        # `overflowed_this_call` is set on the FIRST line within this call that
        # doesn't fit, at which point `self.truncated` also flips, so later lines in
        # the same call take the same branch without re-setting it.
        was_already_truncated = self.truncated
        overflowed_this_call = False
        # A line's trailing \r is held back from the redactor and, like any other \r, shown
        # as CR_MARK on what it emits: a review diff is read, never applied, and a raw \r is
        # invisible to a reviewer (#631). Rendered before sizing, so the cap and
        # `diff_bytes` count exactly the text that is sent.
        cr = "\r" if logical_line.endswith("\r") else ""
        for emitted in self._redactor.feed(logical_line.removesuffix("\r"), track=False):
            out = render_carriage_returns(emitted + cr)
            n = len(out.encode("utf-8", "replace"))
            self._content_bytes += n
            self._line_count += 1
            # sep accounts for the joining "\n" between stored lines.
            sep = 1 if self._head else 0
            if not self.truncated and self._stored + sep + n <= self._max_bytes:
                self._head.append(out)
                self._stored += sep + n
            else:
                if not self.truncated:
                    overflowed_this_call = True
                self.truncated = True
        if not was_already_truncated and not overflowed_this_call:
            self._redactor.commit_pending()

    @property
    def redacted_paths(self) -> list[str]:
        return self._redactor.redacted

    @property
    def withheld_paths(self) -> list[str]:
        return self._redactor.withheld_paths

    @property
    def masked_paths(self) -> list[str]:
        return self._redactor.masked_paths

    @property
    def inline_masks(self) -> int:
        return self._redactor.inline_masks

    @property
    def diff_bytes(self) -> int:
        # Mirrors len("\n".join(lines).encode()): content bytes + (N-1) newlines.
        return self._content_bytes + max(0, self._line_count - 1)

    def text(self) -> str:
        return "\n".join(self._head)


def _stream_redacted_diff(  # noqa: PLR0915
    cwd: str,
    args: list[str],
    timeout: int,
    acc: _BoundedDiffAccumulator,
    *,
    extra_env: dict[str, str] | None = None,
) -> None:
    """Run `git <args>` and feed its stdout, line by line, into `acc` — bounded in
    memory. Raises the same typed errors as `_git` on git failure/timeout."""
    env = _base_git_env()
    if extra_env:
        env.update(extra_env)
    try:
        proc = subprocess.Popen(
            ["git", *_GIT_HARDENING_FLAGS, *args],  # see _GIT_HARDENING_FLAGS
            cwd=cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            start_new_session=True,
        )
    except (FileNotFoundError, NotADirectoryError) as exc:
        raise _spawn_failure(cwd) from exc
    # Binary pipes behind an explicit ``newline=""`` decoder, as in ``gitproc.run_lines``
    # (#353): text mode's universal newlines would turn each ``\r\n`` into ``\n`` and hide a
    # line-ending change from the reviewer (#631). The wrappers own the raw pipes.
    assert proc.stdout is not None
    assert proc.stderr is not None
    stdout = io.TextIOWrapper(proc.stdout, encoding="utf-8", errors="surrogateescape", newline="")
    stderr_pipe = io.TextIOWrapper(
        proc.stderr, encoding="utf-8", errors="surrogateescape", newline=""
    )
    deadline = time.monotonic() + timeout
    timed_out = threading.Event()
    stderr_buf: list[str] = []
    # Fix 2: guard kill and reap with a lock + flag so the Timer callback
    # cannot signal a reaped (potentially reused) PID.  A list is used instead
    # of nonlocal to match the surrounding style (e.g. _queued_bytes in runtime).
    _kill_lock = threading.Lock()
    _finished = [False]  # set by main thread before proc.wait(); callback no-ops after

    def _kill() -> None:
        with _kill_lock:
            if _finished[0]:
                return
            timed_out.set()
            # Fix 1: use proc.pid directly as the pgid.  Because proc was spawned
            # with start_new_session=True, it is its own process-group leader, so
            # pgid == proc.pid.  Critically, proc.pid is used instead of
            # os.getpgid(proc.pid) because on macOS getpgid raises ESRCH on a zombie,
            # whereas the process group is still live as long as any member (e.g. a
            # grandchild holding an inherited pipe) survives.
            with contextlib.suppress(ProcessLookupError, PermissionError):
                if hasattr(os, "killpg"):
                    os.killpg(proc.pid, signal.SIGKILL)
                else:  # pragma: no cover - non-POSIX fallback
                    proc.kill()

    def _drain_stderr() -> None:
        # F1a: keep draining to EOF (avoids the >64 KB pipe-buffer deadlock
        # the concurrent thread was added to prevent) while retaining at most
        # _STDERR_CAP bytes so large git diagnostics cannot OOM the server.
        cap = streamcap.BoundedCapture(_STDERR_CAP)
        for line in streamcap.iter_bounded_lines(stderr_pipe, _STDERR_CAP):
            cap.add(line)
        stderr_buf.append(cap.result())

    timer = threading.Timer(timeout, _kill)
    stderr_thread = threading.Thread(target=_drain_stderr, daemon=True)
    try:
        timer.start()
        stderr_thread.start()
        # One logical line per record: git ends a diff line with \n alone, so a \r, form
        # feed or Unicode separator inside one stays in it (#631).
        for physical in streamcap.iter_bounded_lines(stdout, acc.max_line_bytes):
            acc.feed(physical.removesuffix("\n"))
        # Drain finished (stdout EOF).  Disable the Timer's killer first so the
        # kill+reap below is main-thread-only (no killpg-after-reap race), then
        # bound the wait by the remaining deadline — git may have closed stdout
        # yet still be running (e.g. closed its fds but stays alive).
        with _kill_lock:
            _finished[0] = True
        timer.cancel()
        # Bound the process exit AND the stderr drain by the remaining deadline. git may
        # have closed stdout while still running, or a descendant may hold only stderr
        # open.  If either overruns, kill the group so _drain_stderr reaches EOF and the
        # timed_out flag is set for the error path below.
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(timeout=max(0.0, deadline - time.monotonic()))
        stderr_thread.join(timeout=max(0.0, deadline - time.monotonic()))
        if proc.poll() is None or stderr_thread.is_alive():
            timed_out.set()
            with contextlib.suppress(ProcessLookupError, PermissionError):
                if hasattr(os, "killpg"):
                    os.killpg(proc.pid, signal.SIGKILL)
                else:  # pragma: no cover - non-POSIX fallback
                    proc.kill()
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(timeout=5)
            stderr_thread.join(timeout=5)
    finally:
        timer.cancel()  # idempotent: cleans up on exception paths
        for pipe in (stdout, stderr_pipe):
            with contextlib.suppress(OSError):
                pipe.close()
    if timed_out.is_set():
        raise RuntimeError(f"git {' '.join(args)} timed out after {timeout}s")
    stderr = "".join(stderr_buf)
    if proc.returncode != 0:
        message = stderr.strip() or "git failed"
        if _is_not_git_repo_error(message):
            raise NotAGitRepoError(message)
        raise RuntimeError(message)


def count_untracked(cwd: str, paths: list[str] | None, timeout: int) -> int:
    """Count untracked, non-ignored files within ``paths`` WITHOUT reading their
    contents — an egress-free disclosure of the review's blind spot (#319).

    Unlike :func:`_untracked_new_file_diff`, which hashes each file's bytes into a
    throwaway index to build a reviewable patch (and so transmits them), this only
    enumerates paths. ``--exclude-standard`` skips gitignored files, and the injected
    ``-c core.excludesFile`` re-supplies the user's global ignore layer that the
    HOME-stripped env would otherwise drop, so the count matches ``git add``'s default
    (#330). Output is NUL-delimited (``-z``) so a filename containing a newline counts as
    one entry, keeping the coverage arithmetic (``detected == included + omitted``) exact
    for any valid git path.

    ``paths`` is the caller's raw pathspec; it is validated via :func:`normalize_paths`,
    so an empty/`-`-leading/absolute/`..` entry raises :class:`InvalidPathsError` just
    as it would for a gathered diff.
    """
    norm_paths = normalize_paths(paths)
    # #684: count from the repository's top level, as `gather_diff` gathers, so a nested
    # directory's count (the delegate preview passes one) uses the same boundary and
    # root-relative `paths`.
    cwd = _review_root(cwd, timeout)
    excludes = _global_excludes_flags(cwd, timeout)
    args = ["ls-files", "--others", "--exclude-standard", "-z"]
    if norm_paths:
        args = [*args, "--", *norm_paths]

    def _count_records(records: Iterator[str]) -> int:
        # ls-files -z emits `path\0` per file; the bounded reader yields each record WITH
        # its trailing NUL, so counting records is exactly the NUL count this used to take
        # from raw stdout — a trailing separator adds no phantom record, and a record the
        # reader truncated at `_STREAM_RECORD_MAX` is still one record. The empty-record
        # skip mirrors `_index_untracked`, keeping the two enumerations' arithmetic aligned.
        #
        # Deliberately does NOT apply `_index_untracked`'s `_MAX_UNTRACKED_PATH_BYTES`
        # reject: that guard exists so a corrupt (reader-truncated) name is never HASHED and
        # sent. Nothing here is read, hashed, or transmitted — an over-long entry is still an
        # untracked file, so counting it keeps the blind-spot disclosure honest where
        # rejecting it would fail a review over a path it never touches.
        count = 0
        for record in records:
            path = record[:-1] if record.endswith("\0") else record
            if not path:  # defensive: ls-files -z does not emit an empty record
                continue
            count += 1
        return count

    # Streamed through the shared bounded runner (#351) rather than a hand-rolled reader:
    # an untrusted workspace can have arbitrarily many untracked files, and this runs on the
    # default working_tree review path. `run_lines` bounds stdout to O(one record + chunk),
    # drains stderr CONCURRENTLY under a byte cap (a post-EOF read would wedge on a >64 KiB
    # diagnostic until the watchdog fired), and owns the process-group kill/reap — one copy
    # of that lifecycle, shared with every other streamed git call in this module.
    return _run_git_lines(
        args,
        cwd=cwd,
        env=_base_git_env(),
        timeout=timeout,
        sep="\0",
        consume=_count_records,
        excludes=excludes,
    )


def _worktree_state_token(
    cwd: str, paths: list[str] | None, excludes: list[str], timeout: int
) -> str:
    """A cheap best-effort fingerprint of the working tree's changed-file set, used to
    detect a concurrent mutation across a ``working_tree`` gather (#336).

    Streams ``git status --porcelain -z`` through the bounded runner (never captured whole,
    like :func:`count_untracked`), folding each NUL record into a digest. Scoped and
    configured to MATCH the gathered diff so the token moves for exactly the changes a review
    covers, no more:

    - ``--untracked-files=all`` — plain status collapses an untracked *directory* to one
      entry, but the untracked enumeration (``ls-files --others``) lists every file; ``all``
      keeps the two consistent and also overrides a hostile ``status.showUntrackedFiles=no``.
    - the same normalized ``paths`` pathspec — an out-of-scope edit must not trip detection.
    - the same global-``excludes`` layer the enumeration uses — a globally-ignored scratch
      file must not trip it either.
    - ``--no-optional-locks`` + the shared ``core.fsmonitor=false`` hardening — status must
      not write the index or run a repo-configured fsmonitor in this process.

    This is a CLASSIFICATION fingerprint, not a content hash. It is a best-effort signal that
    the working tree was *modified during the gather*, not a proof of diff inconsistency: it
    trips on file additions/removals and porcelain status changes (including a concurrent
    ``git add`` that does not alter the reviewed ``git diff HEAD`` patch, and an edit that
    lands anywhere in the bracketed window — both are real concurrent modifications, disclosed
    conservatively). It does NOT trip on a content-only re-edit of an already-modified file or
    an A->B->A round trip between the two captures, so its ABSENCE is not proof the tree held
    still. A staging-insensitive token (``git diff HEAD --name-status`` plus a separate
    untracked scan) or a retry-to-stabilize loop would narrow the conservative cases, but both
    were judged disproportionate for this low-priority disclosure (#336).
    """
    hasher = hashlib.sha256()

    def _fold(records: Iterator[str]) -> str:
        for rec in records:
            # surrogateescape mirrors the runner's decode so a non-UTF-8 path round-trips
            # instead of raising; the NUL keeps record boundaries unambiguous in the digest.
            hasher.update(rec.encode("utf-8", "surrogateescape"))
            hasher.update(b"\0")
        return hasher.hexdigest()

    args = ["--no-optional-locks", "status", "--porcelain", "--untracked-files=all", "-z"]
    if paths:
        args = [*args, "--", *paths]
    return _run_git_lines(
        args,
        cwd=cwd,
        env=_base_git_env(),
        timeout=timeout,
        sep="\0",
        consume=_fold,
        excludes=excludes,
    )


def _index_tags(records: Iterator[str]) -> tuple[int, int]:
    """Read ``git ls-files -v -z``: how many index entries it listed, and how many of them
    git will not read from the working tree. Each record is a tag, a space and a path. A
    lowercase tag is an assume-unchanged entry and ``S`` a skip-worktree one (a sparse
    checkout's excluded file); for both, a diff serves the indexed blob, not the file."""
    matched = cached = 0
    for record in records:
        if not record.strip("\0"):
            continue
        matched += 1
        tag = record[:1]
        cached += tag == "S" or tag.islower()
    return matched, cached


def gather_tree(cwd: str, paths: list[str] | None, *, timeout: int, max_bytes: int) -> DiffResult:
    """Pack the working-tree content of the TRACKED files ``paths`` name, as git new-file
    patches, for a consult's ``context_paths`` (#711, ADR 0057).

    The patch is ``git diff <empty tree> -- <paths>``: every index entry the pathspecs match,
    compared against nothing, so each file arrives whole with its working-tree bytes. Git
    renders it, so the redactor, the byte accounting, the symlink rule (a link is its target
    text, never the file behind it) and the binary rule (a notice, no bytes) are the ones a
    review diff already has, and a file line that looks like a ``diff --git`` header cannot
    be read as one: every content line arrives behind a ``+``.

    Untracked files are never packed, ignored or not, and a tracked file deleted from the
    working tree is absent. ``paths`` are pathspecs relative to the work tree's top level, as
    a review's are (#684). Every entry must match at least one tracked file: a typo that
    silently narrowed the pack would leave the model answering about less than was asked.

    An entry that matches a skip-worktree or assume-unchanged file is refused too: git would
    serve the indexed blob for it, not the file. A submodule is its one ``Subproject commit``
    line, and color is off, both forced by ``_GIT_HARDENING_FLAGS`` whatever the repository
    configures.

    Nothing is cut here. ``truncated`` reports that the redacted pack passed ``max_bytes``,
    ``diff_bytes`` is its whole size, and the caller refuses the run rather than send a
    prefix. No snapshot is taken: files that change while git reads them are read as they
    are at that moment."""
    norm_paths = normalize_paths(paths)
    if not norm_paths:
        raise InvalidPathsError("context_paths must name at least one path")
    if _git(cwd, ["rev-parse", "--is-inside-work-tree"], timeout).strip() != "true":
        raise NotAGitRepoError("context_paths needs a working tree, and this repository has none")
    cwd = _review_root(cwd, timeout)
    # One listing per entry, so the refusal can name the entry that matched nothing. They
    # share one deadline: up to MAX_CONTEXT_PATHS listings must not each get the whole timeout.
    deadline = time.monotonic() + timeout
    unmatched: list[str] = []
    cached: list[str] = []
    for path in norm_paths:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RuntimeError(f"git ls-files timed out after {timeout}s")
        matched, from_index = _run_git_lines(
            ["ls-files", "-v", "-z", "--", path],
            cwd=cwd,
            env=_base_git_env(),
            timeout=max(1, math.ceil(remaining)),
            sep="\0",
            consume=_index_tags,
        )
        if not matched:
            unmatched.append(path)
        elif from_index:
            cached.append(path)
    if unmatched:
        named = ", ".join(repr(path) for path in unmatched)
        raise InvalidPathsError(f"context_paths entries match no tracked file: {named}")
    if cached:
        # Refused, not packed: the pack is described as working-tree content, and for these
        # git would send what the index holds, which may be absent from disk or long stale.
        named = ", ".join(repr(path) for path in cached)
        raise InvalidPathsError(
            "context_paths entries match files git does not read from the working tree "
            f"(skip-worktree or assume-unchanged): {named}"
        )
    diff_args = [
        "diff",
        "--no-ext-diff",
        "--no-textconv",
        "--end-of-options",
        _empty_tree(cwd, timeout),
        "--",
        *norm_paths,
    ]
    summary = _summary(cwd, diff_args, timeout)
    acc = _BoundedDiffAccumulator(max_bytes)
    _stream_redacted_diff(cwd, diff_args, timeout, acc)
    return DiffResult(
        text=acc.text(),
        summary=summary,
        truncated=acc.truncated,
        redacted_paths=acc.redacted_paths,
        withheld_paths=acc.withheld_paths,
        masked_paths=acc.masked_paths,
        inline_masks=acc.inline_masks,
        diff_bytes=acc.diff_bytes,
    )


def gather_diff(
    cwd: str,
    scope: str,
    *,
    base: str | None = None,
    commit: str | None = None,
    paths: list[str] | None = None,
    untracked: str = "explicit_only",
    timeout: int,
    max_bytes: int,
) -> DiffResult:
    """Gather, redact, and bound a diff for the given scope. Raises the typed
    errors above for invalid scope/base/commit/paths or git problems.

    ``untracked`` governs how untracked (never-committed) files are treated in
    ``working_tree`` scope — it is inert for branch/commit scopes:

    - ``"explicit_only"`` (default): include only untracked files named in ``paths``
      (#74). Untracked files not named are omitted (and disclosed via the counts).
    - ``"include"``: include every non-ignored untracked file in scope. This gathers —
      and therefore transmits — their contents, so it is an explicit opt-in. Scope is the whole
      repository, not the workspace subdirectory (#684).
    - ``"exclude"``: never include untracked files, even when named.
    """
    if untracked not in _UNTRACKED_POLICIES:
        raise InvalidUntrackedError(
            f"untracked must be one of {sorted(_UNTRACKED_POLICIES)}, got {untracked!r}"
        )
    norm_paths = normalize_paths(paths)
    # #684: the review boundary is the whole repository. Every git call below runs from the
    # work tree's top level, so the tracked diff (already repository-wide), the state token, the
    # untracked enumeration and the throwaway index all describe the same file set whether the
    # workspace is the root or a subdirectory, and `paths` are root-relative pathspecs.
    cwd = _review_root(cwd, timeout)
    # #355: `_diff_args` resolves every ref (HEAD, base, commit) to an immutable object ID here,
    # once, so the summary and the transmitted diff below cannot describe different objects under
    # a concurrent ref move. It also raises InvalidBaseError/InvalidCommitError for an
    # unresolvable ref, folding in the reachability check that used to be a separate `_ref_exists`,
    # and fails closed on an unborn HEAD rather than pinning to a mutable ref. `pinned_head` is the
    # resolved HEAD object ID for working_tree (None otherwise), used below to disclose a HEAD move.
    diff_args, pinned_head = _diff_args(cwd, scope, base, commit, timeout)
    if norm_paths:
        diff_args = [*diff_args, "--", *norm_paths]
    # #336: bracket the whole working_tree gather (summary + diff + untracked — several
    # sequential git invocations) with a cheap state token so a concurrent mutation across
    # that window can be disclosed instead of being hidden under a false `complete`. Resolve
    # the global-excludes layer once and reuse it for both captures so they stay comparable.
    # branch/commit scopes read immutable objects and need no check.
    state_excludes: list[str] = []
    state_token: str | None = None
    if scope == "working_tree":
        state_excludes = _global_excludes_flags(cwd, timeout)
        state_token = _worktree_state_token(cwd, norm_paths, state_excludes, timeout)
    summary = _summary(cwd, diff_args, timeout)
    acc = _BoundedDiffAccumulator(max_bytes)
    _stream_redacted_diff(cwd, diff_args, timeout, acc)
    # Untracked-file coverage. `git diff HEAD` never sees untracked files.
    untracked_detected: int | None = None
    untracked_included = 0
    if scope == "working_tree":
        gather_untracked = untracked == "include" or (
            untracked == "explicit_only" and bool(norm_paths)
        )
        if gather_untracked:
            # F1b: _untracked_new_file_diff streams directly into acc (never materialised
            # whole). An empty pathspec (`include` without paths) lists every untracked file.
            # Everything in the gathered scope IS included, so detected == included from this
            # ONE enumeration — no second count_untracked call whose result could disagree
            # under concurrent mutation (which would break detected==included+omitted). (#322 F3)
            u_files, u_added = _untracked_new_file_diff(
                cwd, norm_paths or [], timeout, acc, _empty_tree(cwd, timeout)
            )
            summary.files_changed += u_files
            summary.lines_added += u_added
            untracked_included = u_files
            untracked_detected = u_files
        else:
            # Not gathering: count (only) the untracked files being omitted, so the blind
            # spot is disclosed. included stays 0, so omitted == detected — no race.
            untracked_detected = count_untracked(cwd, norm_paths, timeout)
    # #336: re-capture the token after the last gather step. A mismatch means the tree's
    # changed-file set moved while we were reading it, so the pieces may be inconsistent.
    tree_changed_during_gather = False
    if scope == "working_tree":
        token_moved = _worktree_state_token(cwd, norm_paths, state_excludes, timeout) != state_token
        # #355 review F2: pinning HEAD froze the diff's base, so the porcelain token — which is
        # HEAD-relative — can no longer, on its own, catch a concurrent HEAD move (reset/checkout)
        # that landed before the first capture: both captures would then see only the post-move
        # state and compare equal while the diff still uses the pre-move base. Re-read HEAD and
        # compare it to the pinned id; any move discloses that the base and worktree may not
        # describe one snapshot. (An A→B→A round trip is still missed, matching the token's own
        # best-effort limitation.)
        head_moved = _resolve_commit(cwd, "HEAD", timeout) != pinned_head
        tree_changed_during_gather = token_moved or head_moved
    diff_bytes = acc.diff_bytes
    truncated = acc.truncated
    hint = None
    if truncated:
        hint = (
            f"diff exceeded {max_bytes} bytes; retry with paths=[...], a closer "
            "branch base, or a single commit"
        )
    return DiffResult(
        text=acc.text(),
        summary=summary,
        truncated=truncated,
        truncation_hint=hint,
        redacted_paths=acc.redacted_paths,
        withheld_paths=acc.withheld_paths,
        masked_paths=acc.masked_paths,
        inline_masks=acc.inline_masks,
        diff_bytes=diff_bytes,
        untracked_detected=untracked_detected,
        untracked_included=untracked_included,
        tree_changed_during_gather=tree_changed_during_gather,
    )
