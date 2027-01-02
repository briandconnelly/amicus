"""Run an agent's writes inside a throwaway git worktree, then capture the diff.

This is the engine of the `propose` tier: the agent edits files in an isolated
worktree (never the live tree), and we return the resulting patch for review. The
worktree mirrors the live tree's *tracked* state (HEAD + uncommitted tracked
changes as a baseline commit) so the agent builds on current code; the returned
diff is exactly the agent's changes on top of that baseline. CLI-agnostic.

Repo-config isolation: these porcelain git ops run in the *server process*, not in
the agent's sandbox, so every invocation is prefixed with ``_hardening_flags`` (see
there), which disables repo-configured hooks, fsmonitor, and every gitattributes
``clean``/``smudge``/``process`` filter driver; the baseline commit also passes
``--no-gpg-sign``. That closes the repo-controlled code-execution surface across the
worktree lifecycle (checkout, staging, and working-tree diffs)."""

from __future__ import annotations

import contextlib
import functools
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, NoReturn, TypeVar

from amicus.orchestration import gitdiff, gitproc, patchstream
from amicus.schemas.envelope import ContextSummary
from amicus.sdk.core.pathalias import path_aliases, sanitize_prose
from amicus.sdk.core.redaction import redact_text

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Iterator

T = TypeVar("T")

# mkdtemp prefix for the throwaway worktree's parent dir. Exposed so a job runner
# can constrain its cleanup to this temp area (see the job store's cleanup_prefix).
WORKTREE_PREFIX = "amicus-wt-"

# mkdtemp prefix for the host-private git dir capture runs against (#623, #625). A job
# runner places it under a root of its own (``create``'s ``private_root``) and constrains
# cleanup to this prefix there, as it does for ``WORKTREE_PREFIX``.
CAPTURE_PREFIX = "amicus-cap-"

# ``GIT_ATTR_SOURCE``, which pins capture's in-tree attributes to the baseline (#624), is
# read by git's attribute lookup from 2.41.0 (``attr.c``); an older git ignores it silently,
# so ``create`` refuses one.
_MIN_GIT = (2, 41)

# Config the seeded worktree resolves that changes how ``git add`` turns working-tree
# bytes into blobs. ``create`` copies each one that is set into the private git dir, so
# capture stages with the policy seeding used rather than with no repository config.
_STAGING_CONFIG_KEYS = (
    "core.autocrlf",
    "core.eol",
    "core.safecrlf",
    "core.filemode",
    "core.symlinks",
    "core.ignorecase",
    "core.precomposeunicode",
    "core.checkroundtripencoding",
)


@dataclass(frozen=True)
class WorktreeConfig:
    """Per-consumer worktree knobs that are visible outside the process.

    ``prefix`` names the temp parent dir (job runners constrain cleanup to
    it), the identity pair signs the baseline commit (git-visible in delegate
    worktree history), and ``extra_excludes`` appends consumer-specific
    pathspecs (e.g. a handshake dir) to the built-in build-artifact exclusions
    when capturing the diff.

    The defaults are amicus's own values (#123), so ``DEFAULT_CONFIG`` is what
    amicus runs with and nothing has to override it."""

    prefix: str = WORKTREE_PREFIX
    identity_name: str = "amicus"
    identity_email: str = "amicus@local"
    extra_excludes: tuple[str, ...] = ()


DEFAULT_CONFIG = WorktreeConfig()

# Per-line cap for plan()'s streamed inventory counts (ls-tree / diff --numstat). Each
# line's counted/summed fields precede the pathname, so even a pathologically long path
# truncated at this cap still parses correctly; the cap only bounds peak memory (#326).
_PLAN_LINE_CAP = 1024 * 1024


class WorktreeError(RuntimeError):
    """Creating, seeding, or removing the worktree failed."""


class GitOutputDecodeError(WorktreeError):
    """git printed output that is not valid UTF-8, such as the diff of a file in another
    encoding (#632). A ``WorktreeError``, so every handler that maps one to a structured
    error maps this too; seeding catches it alone to fall back to HEAD."""


def _decode_stdout(proc: subprocess.CompletedProcess, aliases: Iterable[str]) -> str:
    try:
        return proc.stdout.decode("utf-8")
    except UnicodeDecodeError as exc:
        raw = (
            f"git output is not valid UTF-8 (byte {exc.start}): a file in the change is not "
            "UTF-8 text, and amicus can only carry UTF-8 diffs"
        )
        raise GitOutputDecodeError((sanitize_prose(raw, tuple(aliases)) or "")[:200]) from exc


class NotAGitRepoError(RuntimeError):
    """The workspace is not a git repository (propose requires one)."""


class NoCommitsError(RuntimeError):
    """The repository has no commits to base a worktree on."""


@dataclass
class Worktree:
    path: str  # where the agent runs (the worktree working dir)
    parent: str  # temp dir holding it (removed on teardown)
    baseline: str = ""  # tree id the worktree was seeded with; capture_diff diffs against it
    baseline_warning: str | None = None  # set when uncommitted changes could not be seeded
    # The commit the worktree was detached at, and how the live tree's uncommitted tracked
    # changes reached it: clean | seeded | head_only_fallback (#616).
    source_commit: str = ""
    seed: str = "clean"
    # host-private dir holding the git dir capture runs against (#623, #625); removed on
    # teardown. Empty only for a Worktree that never finished ``create``.
    capture_dir: str = ""


@dataclass
class WorktreePlanData:
    """Read-only preview of the baseline a `create()` run would seed from. Gathered
    without creating a worktree, so counts are advisory: uncommitted tracked changes
    are reported but replay into the worktree is not validated here."""

    head_commit: str  # the HEAD commit the worktree is detached at
    head_subject: str | None  # short subject of HEAD, if readable
    tracked_files: int  # entries in the HEAD tree (blobs + submodule gitlinks)
    tracked_bytes: int  # approximate total size (blob sizes; gitlinks count as 0)
    uncommitted_tracked_files: int  # tracked files changed vs HEAD (would be replayed)
    untracked_files: int  # untracked files (never copied into the worktree)


@functools.lru_cache(maxsize=1)
def _empty_hooks_dir() -> str:
    """An empty directory used as ``core.hooksPath`` so no repo-configured git hook
    (``post-checkout`` on ``worktree add``, ``post-commit`` on the baseline commit,
    etc.) executes during worktree operations. Created once per process and left for
    the OS to reap — it holds nothing sensitive — and deliberately placed *outside*
    any worktree so the sandboxed agent cannot drop a hook file into it."""
    return tempfile.mkdtemp(prefix="amicus-nohooks-")


# A configured filter driver's name (the ``<name>`` in ``[filter "<name>"]``) is
# neutralized by emitting ``-c`` overrides for it. Those overrides are ``key=value``
# argv tokens split on the FIRST ``=``, so a name containing ``=`` (or a control char
# that cannot round-trip) would corrupt the override and leave the driver ACTIVE. We
# refuse to run in that case rather than silently fail to neutralize (fail closed). The
# rejected set is ``=`` plus every ASCII control character (C0 ``0x00-0x1f`` and DEL
# ``0x7f``).
_UNNEUTRALIZABLE_DRIVER_CHARS = re.compile(r"[=\x00-\x1f\x7f]")

# ``git config --name-only --get-regexp ^filter\.`` emits one key per line; the driver
# name is everything between the ``filter.`` prefix and the trailing ``.<var>``. The
# name may itself contain dots (a multi-level subsection), so match greedily; it may also
# be EMPTY -- ``[filter ""]`` enumerates as ``filter..smudge`` and is selectable from a
# committed ``.gitattributes`` via ``path filter=`` -- so use ``*`` not ``+`` (a ``+``
# would skip that key and leave the driver ACTIVE). ``*`` still does not match the
# non-driver key ``filter.smudge`` (a single dot), which has no ``.<var>`` suffix.
_FILTER_KEY_RE = re.compile(r"^filter\.(?P<name>.*)\.(?:smudge|clean|process|required)$")


def _base_hardening_flags() -> list[str]:
    """The repo-config-independent ``-c`` overrides: ``core.hooksPath`` -> an empty dir
    (disables every repo hook, including ``post-checkout`` on ``worktree add`` and
    ``post-commit`` on the baseline commit, which ``--no-verify`` does not suppress) and
    ``core.fsmonitor=false`` (no fsmonitor program); plus ``--no-replace-objects``, so a
    ``refs/replace/`` entry an agent plants in its worktree cannot substitute different
    contents for the recorded baseline at capture (#617). A repository that already has
    replace refs is refused up front (``_refuse_replace_refs``)."""
    return [
        "--no-replace-objects",
        "-c",
        f"core.hooksPath={_empty_hooks_dir()}",
        "-c",
        "core.fsmonitor=false",
    ]


def _configured_filter_drivers(
    repo: str,
    timeout: int,
    *,
    aliases: Iterable[str] = (),
    extra_env: dict[str, str] | None = None,
) -> list[str]:
    """Every gitattributes filter driver name configured for ``repo`` -- from system and
    repo-local config, but NOT the user's global ``~/.gitconfig``. This runs under
    ``_base_env()``, which every other git call here also uses; because that is a
    *complete replacement* environment with no ``HOME``, git cannot locate the global
    config file, so global drivers are read by neither the enumeration nor the ops it
    protects. What we enumerate is therefore exactly the driver set those ops would run.

    Read with a raw subprocess carrying only ``_base_hardening_flags`` -- NOT ``_git``,
    which would recurse back through ``_hardening_flags`` -> here. Raises WorktreeError
    if enumeration fails, or if a driver name cannot be safely expressed as a ``-c``
    override (fail closed; see ``_UNNEUTRALIZABLE_DRIVER_CHARS``).

    ``aliases`` (default ``()``, byte-identical to before) sanitizes the enumeration-failure
    message through ``sanitize_prose`` when ``repo`` is a throwaway worktree -- this is NOT
    pre-worktree-only: `_seed_uncommitted` and `capture_diff` both call ``_hardening_flags``
    (hence here) against ``wt`` (#420).

    ``extra_env`` must be the same environment layer the protected op runs with: capture
    pins ``GIT_DIR`` to its private git dir (#623), and the drivers to neutralize are then
    the ones *that* repository configures, not the ones the worktree's ``.git`` names."""
    raw_proc = subprocess.run(
        ["git", *_base_hardening_flags(), "config", "--name-only", "--get-regexp", r"^filter\."],
        cwd=repo,
        capture_output=True,
        timeout=timeout,
        check=False,
        env={**_base_env(), **(extra_env or {})},
    )
    # Decoded here, not in text mode, so a non-UTF-8 driver name is a WorktreeError like
    # every other failure on this path rather than an exception no caller maps (#632). A
    # plain WorktreeError, not GitOutputDecodeError: seeding falls back to HEAD only when
    # the live diff itself is not UTF-8, never on a failure to neutralize filters.
    try:
        stdout = _decode_stdout(raw_proc, aliases)
    except GitOutputDecodeError as exc:
        raise WorktreeError(f"enumerating filter drivers failed: {exc}"[:200]) from exc
    proc = subprocess.CompletedProcess(
        raw_proc.args,
        raw_proc.returncode,
        stdout,
        raw_proc.stderr.decode("utf-8", errors="replace"),
    )
    # returncode 1 is git's "no matching keys" (no filters configured), not an error.
    if proc.returncode not in (0, 1):
        aliases = tuple(aliases)
        if aliases:
            raw = f"enumerating filter drivers failed: {proc.stderr.strip()}"
            message = (sanitize_prose(raw, aliases) or "")[:200]
        else:
            message = (
                f"enumerating filter drivers failed: "
                f"{(redact_text(proc.stderr.strip()) or '')[:200]}"
            )
        raise WorktreeError(message)
    names: list[str] = []
    seen: set[str] = set()
    for line in proc.stdout.splitlines():
        match = _FILTER_KEY_RE.match(line.strip())
        if match is None:
            continue
        name = match.group("name")
        if name in seen:
            continue
        seen.add(name)
        if _UNNEUTRALIZABLE_DRIVER_CHARS.search(name):
            # The name is read from repo-controlled gitattributes/config, so a malformed
            # one can itself embed the worktree path (#420 review finding 2) -- run the
            # complete message through sanitize_prose (same aliases, same pattern as the
            # enumeration-failure raise above) before truncating, rather than embedding
            # `name` raw. The `aliases=()` branch mirrors that sibling raise too (#420
            # review round 4 finding 3): it previously embedded the name completely raw,
            # with neither redaction nor a length cap, even though the very `=` that makes
            # a name "unneutralizable" is also what a labelled secret pattern keys on
            # (`api_key=<40 z's>` both triggers this branch AND is redactable).
            aliases = tuple(aliases)
            if aliases:
                raw = (
                    f"refusing to run: gitattributes filter driver {name[:100]!r} cannot "
                    "be safely neutralized (its name contains '=' or a control character)"
                )
                message = (sanitize_prose(raw, aliases) or "")[:200]
            else:
                detail = (redact_text(repr(name[:100])) or "")[:200]
                message = (
                    f"refusing to run: gitattributes filter driver {detail} cannot be "
                    "safely neutralized (its name contains '=' or a control character)"
                )
            raise WorktreeError(message)
        names.append(name)
    return names


def _filter_neutralization_flags(
    repo: str,
    timeout: int,
    *,
    aliases: Iterable[str] = (),
    extra_env: dict[str, str] | None = None,
) -> list[str]:
    """``-c`` overrides that disable every configured gitattributes filter driver so no
    ``clean``/``smudge``/``process`` command executes. For each driver we blank the three
    command hooks (an empty command is a no-op, leaving git to use the raw blob bytes)
    and force ``required=false`` so a now-disabled ``required`` filter is non-fatal
    instead of aborting checkout. ``process`` must be blanked explicitly: it takes
    precedence over ``smudge``/``clean``, so overriding only those would still run it.

    ``aliases`` is forwarded to ``_configured_filter_drivers`` -- see there (#420)."""
    flags: list[str] = []
    for name in _configured_filter_drivers(repo, timeout, aliases=aliases, extra_env=extra_env):
        flags += [
            "-c",
            f"filter.{name}.process=",
            "-c",
            f"filter.{name}.smudge=",
            "-c",
            f"filter.{name}.clean=",
            "-c",
            f"filter.{name}.required=false",
        ]
    return flags


def _hardening_flags(
    repo: str,
    timeout: int,
    *,
    aliases: Iterable[str] = (),
    extra_env: dict[str, str] | None = None,
) -> list[str]:
    """``git -c`` overrides prepended to every git call here, to neutralize
    repo-configured code execution in the *server process* (these git ops run here, not
    in the agent's sandbox): repo hooks and fsmonitor (``_base_hardening_flags``) plus every
    configured gitattributes filter driver (``_filter_neutralization_flags``), which git
    would otherwise run during checkout (``worktree add``), staging (``git add -A`` in
    seeding/capture), and working-tree diffs (``git diff HEAD``). The baseline commit
    additionally passes ``--no-gpg-sign`` to keep a configured signing program from
    running.

    Delivered as command-line ``-c`` (not ``GIT_CONFIG_*`` env, which git honors only
    since 2.31 and would fail *open* on an older binary) at the highest config
    precedence, so it overrides the repo's own local config and reaches even the
    standalone ``git apply``. The filter set is enumerated fresh per call (uncached) so a
    driver added between operations in a long-lived server process is never missed.

    ``aliases`` is forwarded to ``_filter_neutralization_flags`` -- pass ``path_aliases(wt)``
    whenever ``repo`` IS the throwaway worktree, so a filter-enumeration failure it triggers
    is sanitized rather than naming a path that is dead by the time the caller reads it
    (#420). Leave it default when ``repo`` is the source repo (structurally worktree-path-free).
    ``extra_env`` is forwarded too; see ``_configured_filter_drivers``."""
    return [
        *_base_hardening_flags(),
        *_filter_neutralization_flags(repo, timeout, aliases=aliases, extra_env=extra_env),
    ]


def _base_env() -> dict[str, str]:
    """Locale/PATH pinning shared by every git subprocess (deterministic output, no
    inherited locale surprises). Delegates to :func:`gitdiff._base_git_env` so the
    stripped-env construction lives in exactly one place across `_core` (#330)."""
    return gitdiff._base_git_env()


def _git(
    repo: str,
    args: list[str],
    timeout: int,
    *,
    aliases: Iterable[str] = (),
    extra_env: dict[str, str] | None = None,
    stdin: str | None = None,
) -> subprocess.CompletedProcess:
    """``aliases`` is forwarded to ``_hardening_flags`` -- pass ``path_aliases(wt)`` when
    ``repo`` is the throwaway worktree (#420); see there. ``extra_env`` is layered over
    ``_base_env()`` (capture uses it for a host-owned ``GIT_INDEX_FILE``, #622).

    Runs on bytes and decodes stdout as strict UTF-8 itself, never through text mode:
    universal-newline translation would turn every ``\r\n`` git prints into ``\n``, and a
    diff of a CRLF file then no longer applies (#629). Strict, because the diff ends in a
    JSON result and an exported UTF-8 file, which a surrogate-escaped byte cannot reach;
    a non-UTF-8 diff fails here as ``GitOutputDecodeError`` rather than later. stderr is only
    ever a diagnostic, so it is decoded with replacement."""
    env = _base_env()
    if extra_env:
        env.update(extra_env)
    proc = subprocess.run(
        ["git", *_hardening_flags(repo, timeout, aliases=aliases, extra_env=extra_env), *args],
        cwd=repo,
        input=None if stdin is None else stdin.encode("utf-8"),
        capture_output=True,
        timeout=timeout,
        check=False,
        env=env,
    )
    return subprocess.CompletedProcess(
        proc.args,
        proc.returncode,
        _decode_stdout(proc, aliases),
        proc.stderr.decode("utf-8", errors="replace"),
    )


def _git_ok(repo: str, args: list[str], timeout: int, *, aliases: Iterable[str] = ()) -> str:
    """Run a git command in ``repo``, raising WorktreeError with the (redacted) stderr on
    failure. The message interpolates argv verbatim, so a worktree path can appear there
    even with empty stderr; ``aliases`` (default ``()``, byte-identical to before) sanitizes
    the WHOLE raw message -- argv and stderr together -- through ``sanitize_prose`` when the
    caller knows ``args`` can name a worktree (#420). ``_git``'s own internal hardening-flags
    call is NOT threaded with these aliases: that call operates on ``repo``, decoupled from
    whatever path the caller's ``args`` happen to reference. A decode failure is the one
    exception: its message is re-sanitized here with ``aliases`` (#632)."""
    try:
        proc = _git(repo, args, timeout)
    except GitOutputDecodeError as exc:
        raise GitOutputDecodeError((sanitize_prose(str(exc), tuple(aliases)) or "")[:200]) from exc
    if proc.returncode != 0:
        aliases = tuple(aliases)
        if aliases:
            raw = f"git {' '.join(args)} failed: {proc.stderr.strip()}"
            message = (sanitize_prose(raw, aliases) or "")[:200]
        else:
            detail = (redact_text(proc.stderr.strip()) or "")[:200]
            message = f"git {' '.join(args)} failed: {detail}"
        raise WorktreeError(message)
    return proc.stdout


def _ensure_repo_with_head(repo: str, timeout: int) -> None:
    inside = _git(repo, ["rev-parse", "--is-inside-work-tree"], timeout)
    if inside.returncode != 0 or inside.stdout.strip() != "true":
        raise NotAGitRepoError("workspace is not a git repository")
    head = _git(repo, ["rev-parse", "--verify", "--quiet", "HEAD"], timeout)
    if head.returncode != 0:
        raise NoCommitsError("repository has no commits to base a worktree on")


def _refuse_replace_refs(repo: str, timeout: int) -> None:
    """Fail closed when the repository has ``refs/replace/`` entries.

    Every git call here runs with ``--no-replace-objects`` (``_base_hardening_flags``), but
    the live checkout was materialized with replacements honored, so its index can carry
    an object id whose stored contents differ from the file on disk. Seeding could then
    miss the difference or fail to replay it, and the delegate would build on, and be
    diffed against, a baseline that is not the live tree (#617)."""
    refs = _git_ok(
        repo, ["for-each-ref", "--count=1", "--format=%(refname)", "refs/replace/"], timeout
    )
    if refs.strip():
        raise WorktreeError(
            "the repository has refs/replace entries, which a delegate worktree cannot "
            "mirror faithfully; remove them (git replace -d) or delegate from a clone without them"
        )


def ensure_repo_with_head(repo: str, *, timeout: int) -> None:
    """Public guard: raise NotAGitRepoError / NoCommitsError / WorktreeError if
    ``repo`` is not a git repo with at least one commit, or has replace refs that
    ``create()`` would refuse, or git is too old for ``create()`` to capture with. Used to
    fail an async delegate fast, before a background job is started."""
    _ensure_repo_with_head(repo, timeout)
    _require_git_attr_source(timeout)
    _refuse_replace_refs(repo, timeout)


def is_git_repo(path: str, *, timeout: int) -> bool:
    """Whether ``path`` is inside a git work tree WITH at least one commit.

    Both conditions matter to callers deciding whether a worktree can be created: a repo
    with no commits has nothing to base one on. Never raises — a caller uses this to pick
    a strategy, not to report an error.
    """
    try:
        _ensure_repo_with_head(path, timeout)
    except (NotAGitRepoError, NoCommitsError, WorktreeError, OSError):
        return False
    return True


def create(
    repo: str,
    *,
    timeout: int,
    on_parent: Callable[[str], None] | None = None,
    config: WorktreeConfig = DEFAULT_CONFIG,
    private_root: str | None = None,
    capture: bool = True,
) -> Worktree:
    """Create a worktree mirroring the live tree's tracked state.

    Raises NotAGitRepoError / NoCommitsError / WorktreeError. On success the
    worktree's HEAD equals the live tree's current tracked content (a baseline
    commit), so a later diff isolates only the agent's edits.

    ``on_parent`` is invoked with the temp parent dir the moment it exists — before
    any slow git work — so a caller can record it for cleanup even if the process is
    hard-killed mid-create. It is invoked again with the capture dir (``capture``), which
    ``create`` places under ``private_root`` (default: the system temp dir).

    ``private_root`` must be a directory the agent cannot write. The default is not: a
    codex sandbox may write the temp roots, and pi has no sandbox at all. ``capture=False``
    (a run that never captures, such as a consult isolated in a worktree) builds no capture
    dir, and ``capture`` then refuses the worktree."""
    _ensure_repo_with_head(repo, timeout)
    if capture:
        _require_git_attr_source(timeout)
    _refuse_replace_refs(repo, timeout)
    parent = tempfile.mkdtemp(prefix=config.prefix)
    if on_parent is not None:
        try:
            on_parent(parent)
        except BaseException:
            # A failing hook (e.g. disk-full writing the manifest) must not leak the
            # temp dir it was meant to register for cleanup.
            shutil.rmtree(parent, ignore_errors=True)
            raise
    wt = str(Path(parent) / "tree")
    try:
        # argv names `wt` (the destination) even though this call runs against `repo` (the
        # source), so the failure message needs `wt`'s aliases -- not `_hardening_flags`'s
        # own repo-scoped enumeration, which stays default (#420). `path_aliases(wt)` here
        # runs BEFORE `wt` itself exists (only `parent`, from `mkdtemp` above, does) --
        # safe despite `path_aliases`'s own "capture while it still exists" docstring
        # caveat, because that caveat is about symlinked ANCESTORS (macOS's /tmp ->
        # /private/tmp): `os.path.realpath` resolves those against `parent`, which already
        # exists, and the leaf `wt` adds is a plain directory `git worktree add` creates
        # fresh -- never itself a symlink -- so its absence at alias-computation time
        # changes nothing `realpath` needs to resolve.
        _git_ok(
            repo,
            ["worktree", "add", "--detach", "--quiet", wt, "HEAD"],
            timeout,
            aliases=path_aliases(wt),
        )
    except BaseException:
        # A git hang (TimeoutExpired) or spawn failure (OSError) is not a WorktreeError,
        # so catch broadly and match the sibling _seed_uncommitted block: best-effort
        # teardown of any partial registration + the temp parent, then re-raise. No leak.
        remove(repo, Worktree(path=wt, parent=parent), timeout=timeout)
        raise

    capture_dir = ""
    try:
        # Read from the worktree itself, so it names the commit actually checked out even
        # if the live HEAD moved while `worktree add` ran (#616).
        source_commit = _worktree_head_commit(wt, timeout)
        seed, warning = _seed_uncommitted(repo, wt, timeout, config, base=source_commit)
        # Record the baseline now, before the agent runs: the agent may commit, amend,
        # reset or check out inside the worktree, so its HEAD at capture time says
        # nothing about what the work was built on (#617). Replace refs are off for
        # every call here (``_base_hardening_flags``), so this tree id means the same
        # contents at seeding and at capture.
        baseline = _git_ok(
            wt, ["rev-parse", "--verify", "HEAD^{tree}"], timeout, aliases=path_aliases(wt)
        ).strip()
        if capture:
            capture_dir = tempfile.mkdtemp(prefix=CAPTURE_PREFIX, dir=_private_root(private_root))
            if on_parent is not None:
                on_parent(capture_dir)
            _build_capture_gitdir(wt, capture_dir, baseline, timeout)
    except BaseException:
        # Any failure after creating the worktree (a raised WorktreeError, or an
        # unexpected error like a git subprocess timeout) must tear it down — so a
        # partial baseline can never be mistaken for a clean one and the temp dir
        # never leaks — then re-raise.
        remove(repo, Worktree(path=wt, parent=parent, capture_dir=capture_dir), timeout=timeout)
        raise
    return Worktree(
        path=wt,
        parent=parent,
        baseline=baseline,
        baseline_warning=warning,
        source_commit=source_commit,
        seed=seed,
        capture_dir=capture_dir,
    )


def _git_version(timeout: int) -> tuple[int, int] | None:
    proc = subprocess.run(
        ["git", "--version"],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
        env=_base_env(),
    )
    match = re.search(r"(\d+)\.(\d+)", proc.stdout) if proc.returncode == 0 else None
    return (int(match.group(1)), int(match.group(2))) if match else None


def _require_git_attr_source(timeout: int) -> None:
    """Refuse before any spend when git is too old to honor ``GIT_ATTR_SOURCE`` (#624)."""
    version = _git_version(timeout)
    if version is None or version < _MIN_GIT:
        found = "an unreadable version" if version is None else "{}.{}".format(*version)
        raise WorktreeError(
            f"delegate needs git {_MIN_GIT[0]}.{_MIN_GIT[1]} or later to capture the "
            f"agent's work safely; found {found}"
        )


def _private_root(private_root: str | None) -> str:
    if private_root is None:
        return tempfile.gettempdir()
    Path(private_root).mkdir(mode=0o700, parents=True, exist_ok=True)
    return private_root


def _capture_gitdir(capture_dir: str) -> str:
    return str(Path(capture_dir) / "git")


def _build_capture_gitdir(wt: str, capture_dir: str, baseline: str, timeout: int) -> None:
    """Build the git dir ``capture`` runs against, before the agent runs (#623, #625).

    It is a bare repository holding a pack of every object the baseline tree reaches,
    copied from the shared store while that store is still the host's, so the agent can
    neither point capture elsewhere by rewriting the worktree's ``.git`` file or
    ``commondir`` nor change what the baseline means by rewriting a shared object. It has
    no alternates, so an object the pack lacks is missing rather than read from the shared
    store. It gets the source repository's object format, an empty template (no
    ``info/exclude``), the seeded worktree's ``info/attributes`` and the staging config
    ``_STAGING_CONFIG_KEYS`` names, so capture converts bytes as seeding did (#624)."""
    aliases = path_aliases(wt)
    gitdir = _capture_gitdir(capture_dir)
    object_format = _git_ok(
        wt, ["rev-parse", "--show-object-format"], timeout, aliases=aliases
    ).strip()
    init = subprocess.run(
        [
            "git",
            *_base_hardening_flags(),
            "init",
            "--bare",
            "--quiet",
            "--template=",
            f"--object-format={object_format}",
            gitdir,
        ],
        cwd=capture_dir,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
        env=_base_env(),
    )
    if init.returncode != 0:
        raise WorktreeError("creating the capture repository failed")
    # Object ids only: a tracked path's bytes need not decode, and the pack needs no names.
    objects = _git_ok(
        wt, ["rev-list", "--objects", "--no-object-names", baseline], timeout, aliases=aliases
    )
    pack = _git(
        wt,
        ["pack-objects", "--quiet", str(Path(gitdir) / "objects" / "pack" / "pack")],
        timeout,
        aliases=aliases,
        stdin=objects,
    )
    if pack.returncode != 0:
        _capture_error("copying the baseline into the capture repository", pack, aliases)
    attributes = _git_ok(
        wt,
        ["rev-parse", "--path-format=absolute", "--git-path", "info/attributes"],
        timeout,
        aliases=aliases,
    ).strip()
    if Path(attributes).is_file():
        info = Path(gitdir) / "info"
        info.mkdir(exist_ok=True)
        shutil.copyfile(attributes, info / "attributes")
    # The effective attributes file (system or repository config, whichever wins) is copied
    # and the copy named, so capture neither loses it nor follows a path the agent could
    # rewrite. Anything else -- unset, emptied by an override, missing -- becomes the null
    # device, so a system file a repository switched off stays off in the private dir too.
    # ``-z`` keeps a pathname's own whitespace: only the NUL terminator is removed.
    attributes_file = os.devnull
    external = _git(wt, ["config", "-z", "--type=path", "--get", "core.attributesFile"], timeout)
    value = external.stdout.removesuffix("\0") if external.returncode == 0 else ""
    if value:
        source = Path(value) if Path(value).is_absolute() else Path(wt) / value
        if source.is_file():
            snapshot = Path(capture_dir) / "attributes"
            shutil.copyfile(source, snapshot)
            attributes_file = str(snapshot)
    settings = [("core.bare", "false"), ("core.attributesFile", attributes_file)]
    for key in _STAGING_CONFIG_KEYS:
        value = _git(wt, ["config", "--get", key], timeout, aliases=aliases)
        if value.returncode == 0:
            settings.append((key, value.stdout.strip()))
    for key, value in settings:
        _git_ok(
            capture_dir, ["config", "--file", str(Path(gitdir) / "config"), key, value], timeout
        )


def _count_uncommitted(repo: str, timeout: int) -> int:
    """Count tracked files changed vs HEAD (staged + unstaged) — the changes
    `_seed_uncommitted` would replay — by streaming `git diff --numstat HEAD` so a repo
    with a pathological number of changed files is counted in bounded memory (#326),
    matching the untracked count. Each non-empty line is one changed file.

    Carries the `--no-ext-diff`/`--no-textconv` hardening the rest of this module uses: a
    free preview must never run a repo-configured diff/textconv helper. (`--numstat` does
    not invoke those helpers today, but the flags keep this defensive and uniform.)

    Fail-soft on a non-zero git exit — returns 0, since a transient git hiccup must not
    break a free preview (the pre-#326 `_count_nonempty_lines` behavior). A timeout or
    missing git binary is an infrastructure fault surfaced as WorktreeError, preserving
    plan()'s contract."""
    cmd = [
        "git",
        *_hardening_flags(repo, timeout),
        "diff",
        "--no-ext-diff",
        "--no-textconv",
        "--numstat",
        "HEAD",
    ]
    try:
        return gitproc.run_lines(
            cmd,
            cwd=repo,
            env=_base_env(),
            timeout=timeout,
            max_line_bytes=_PLAN_LINE_CAP,
            consume=lambda lines: sum(1 for line in lines if line.strip()),
        )
    except gitproc.GitStreamFailed:
        return 0
    except (gitproc.GitStreamTimeout, gitproc.GitBinaryNotFound) as exc:
        raise WorktreeError(
            f"counting uncommitted files failed: {(redact_text(str(exc).strip()) or '')[:200]}"
        ) from exc


def _count_untracked(repo: str, timeout: int) -> int:
    """Count untracked, non-ignored files for the advisory plan preview via the shared
    inventory primitive both dry-run tools use (``gitdiff.count_untracked``): one
    NUL-delimited, memory-bounded, fsmonitor-hardened implementation, so
    a bridge's delegate dry-run and review/dry-run tools can't drift.

    ``count_untracked`` is fail-loud — it raises ``RuntimeError`` (and its
    ``GitUnavailableError``/``NotAGitRepoError`` subclasses) on a git failure or timeout.
    By the time ``plan()`` reaches the untracked count the repo has already passed
    ``_ensure_repo_with_head`` and several git calls, so any failure here is an
    infrastructure fault; translate it to ``WorktreeError`` to preserve ``plan()``'s
    documented contract (git missing / a subprocess timeout -> ``WorktreeError``, never a
    crash and never a falsely-authoritative ``0``)."""
    try:
        return gitdiff.count_untracked(repo, None, timeout)
    except RuntimeError as exc:
        raise WorktreeError(
            f"counting untracked files failed: {(redact_text(str(exc).strip()) or '')[:200]}"
        ) from exc


def _parse_tracked(lines: Iterable[str]) -> tuple[int, int]:
    """Count entries and sum blob sizes over `git ls-tree -r --long` output lines. Each
    entry is `<mode> <type> <sha> <size>\\t<path>`; size is `-` for non-blob entries (e.g.
    submodule gitlinks), which are counted as files but contribute no bytes. A line with
    no tab (or fewer than four leading fields) is skipped. The counted/summed fields all
    precede the tab, so a pathname truncated by the streaming line cap still parses."""
    files = total = 0
    for line in lines:
        meta, sep, _path = line.partition("\t")
        fields = meta.split()
        if not sep or len(fields) < 4:  # a real entry always has a tab before its path
            continue
        files += 1
        size = fields[3]
        if size.isdigit():
            total += int(size)
    return files, total


def _tracked_files_and_bytes(repo: str, timeout: int) -> tuple[int, int]:
    """Count entries in the HEAD tree and sum blob sizes (approximate baseline size) by
    streaming `git ls-tree -r --long HEAD` so a repo with a pathological number of tracked
    entries is counted in bounded memory (#326), matching the untracked count. See
    `_parse_tracked` for the line format. A git failure (non-zero exit, timeout, or a
    missing binary) surfaces as WorktreeError, preserving plan()'s contract."""
    cmd = ["git", *_hardening_flags(repo, timeout), "ls-tree", "-r", "--long", "HEAD"]
    try:
        return gitproc.run_lines(
            cmd,
            cwd=repo,
            env=_base_env(),
            timeout=timeout,
            max_line_bytes=_PLAN_LINE_CAP,
            consume=_parse_tracked,
        )
    except (gitproc.GitStreamFailed, gitproc.GitStreamTimeout, gitproc.GitBinaryNotFound) as exc:
        raise WorktreeError(
            f"counting tracked files failed: {(redact_text(str(exc).strip()) or '')[:200]}"
        ) from exc


def plan(repo: str, *, timeout: int) -> WorktreePlanData:
    """Preview the baseline a `create()` run would seed from — NO worktree created,
    no spend. Raises NotAGitRepoError / NoCommitsError / WorktreeError exactly like
    `create()`, so a dry run fails the same way the real propose run would. An
    infrastructure failure (git missing, a git subprocess timing out) is mapped to
    WorktreeError so the caller returns a structured error rather than crashing."""
    try:
        _ensure_repo_with_head(repo, timeout)
        _require_git_attr_source(timeout)
        _refuse_replace_refs(repo, timeout)
        head = _git_ok(repo, ["rev-parse", "HEAD"], timeout).strip()
        subj = _git(repo, ["log", "-1", "--format=%s"], timeout)
        head_subject = subj.stdout.strip() if subj.returncode == 0 and subj.stdout.strip() else None
        tracked_files, tracked_bytes = _tracked_files_and_bytes(repo, timeout)
        uncommitted = _count_uncommitted(repo, timeout)
        untracked = _count_untracked(repo, timeout)
    except (NotAGitRepoError, NoCommitsError, WorktreeError) as exc:
        # A helper may already have turned a failed spawn into WorktreeError (#248), so a
        # repo that vanished mid-plan is checked for here too; otherwise pass through.
        if not Path(repo).is_dir():
            raise gitdiff.WorkspaceMissingError(
                f"workspace directory no longer exists: {repo}"
            ) from exc
        raise
    except (FileNotFoundError, NotADirectoryError) as exc:
        if not Path(repo).is_dir():
            # The directory passed resolution and vanished before git ran (#248).
            raise gitdiff.WorkspaceMissingError(
                f"workspace directory no longer exists: {repo}"
            ) from exc
        raise WorktreeError(
            f"git command failed during plan: {(redact_text(str(exc)) or '')[:200]}"
        ) from exc
    except (subprocess.SubprocessError, OSError) as exc:
        # git binary missing (FileNotFoundError) or a subprocess timeout, etc.
        raise WorktreeError(
            f"git command failed during plan: {(redact_text(str(exc)) or '')[:200]}"
        ) from exc
    return WorktreePlanData(
        head_commit=head,
        head_subject=head_subject,
        tracked_files=tracked_files,
        tracked_bytes=tracked_bytes,
        uncommitted_tracked_files=uncommitted,
        untracked_files=untracked,
    )


_HEAD_ONLY = "head_only_fallback"


def _worktree_head_commit(wt: str, timeout: int) -> str:
    """The commit ``wt`` is checked out at. Through ``_git`` with ``wt``'s aliases rather than
    ``_git_ok``, whose own hardening-flags call is not threaded with them: a
    filter-enumeration failure there would otherwise name the worktree (#420)."""
    aliases = path_aliases(wt)
    proc = _git(wt, ["rev-parse", "--verify", "HEAD^{commit}"], timeout, aliases=aliases)
    if proc.returncode != 0:
        raw = f"reading the worktree's source commit failed: {proc.stderr.strip()}"
        raise WorktreeError((sanitize_prose(raw, aliases) or "")[:200])
    return proc.stdout.strip()


def _seed_uncommitted(
    repo: str,
    wt: str,
    timeout: int,
    config: WorktreeConfig = DEFAULT_CONFIG,
    *,
    base: str = "HEAD",
) -> tuple[str, str | None]:
    """Replay the live tree's uncommitted *tracked* changes into the worktree and
    commit them as a baseline. Untracked files are intentionally not copied.

    If the patch will not *apply*, that is best-effort: nothing was changed, so we
    leave the worktree at HEAD and return a warning. But once the patch HAS applied,
    the baseline commit must fully succeed — otherwise ``capture_diff`` would later
    report the caller's live changes as the agent's work. Any failure finalizing the
    baseline raises ``WorktreeError`` (the caller maps it to a zero-spend error). Every
    git call against ``wt`` below carries ``wt``'s aliases, so any WorktreeError it raises
    (a staging/commit failure, or a filter-enumeration failure surfaced through
    ``_hardening_flags`` -- round-3 review finding, #420) is sanitized rather than naming
    the worktree, which is dead by the time the caller reads the result.

    ``base`` is the commit ``wt`` was detached at. The live changes are diffed against it
    rather than against the live ``HEAD``, which can move between ``worktree add`` and here:
    the replay must start from the commit the worktree holds and the result records (#616).

    Returns the seed outcome (clean | seeded | head_only_fallback) and the warning a
    fallback carries, which is None otherwise."""
    aliases = path_aliases(wt)
    try:
        diff = _git(repo, ["diff", "--no-ext-diff", "--no-textconv", base], timeout)
    except GitOutputDecodeError:
        # Best effort, like a patch that will not apply: the delegate starts from HEAD and
        # says so. Only a decode failure; every other WorktreeError still fails closed.
        return (
            _HEAD_ONLY,
            "live uncommitted changes are not UTF-8 text; worktree based on HEAD only",
        )
    if diff.returncode != 0:
        return _HEAD_ONLY, "could not read live uncommitted changes; worktree based on HEAD only"
    if not diff.stdout.strip():
        return "clean", None  # HEAD is already the live state
    apply = _git(
        wt, ["apply", "--whitespace=nowarn", "-"], timeout, aliases=aliases, stdin=diff.stdout
    )
    if apply.returncode != 0:
        return _HEAD_ONLY, "uncommitted changes could not be replayed; worktree based on HEAD only"
    add = _git(wt, ["add", "-A"], timeout, aliases=aliases)
    if add.returncode != 0:
        raw = f"staging the baseline failed: {add.stderr.strip()}"
        raise WorktreeError((sanitize_prose(raw, aliases) or "")[:200])
    commit = _git(
        wt,
        [
            "-c",
            f"user.email={config.identity_email}",
            "-c",
            f"user.name={config.identity_name}",
            "commit",
            "--quiet",
            "--no-verify",
            "--no-gpg-sign",
            "-m",
            "baseline: live uncommitted state",
        ],
        timeout,
        aliases=aliases,
    )
    if commit.returncode != 0:
        raw = f"committing the baseline failed: {commit.stderr.strip()}"
        raise WorktreeError((sanitize_prose(raw, aliases) or "")[:200])
    # The baseline commit must leave the worktree clean; any residue means the live
    # changes were not fully captured and would leak into the agent's diff.
    status = _git(
        wt, ["status", "--porcelain=v1", "--untracked-files=all"], timeout, aliases=aliases
    )
    if status.returncode != 0 or status.stdout.strip():
        raise WorktreeError("baseline commit left the worktree dirty; aborting before spend")
    return "seeded", None


# Build/cache artifacts an agent may create by running code — excluded from the
# captured diff so the proposed patch is just the meaningful source changes.
_ARTIFACT_EXCLUDES = (
    # Consumer-specific exclusions (e.g. a bridge's per-run handshake dir) are NOT
    # listed here — pass them via WorktreeConfig.extra_excludes so this module stays
    # backend-agnostic.
    ":(exclude,glob)**/__pycache__/**",
    ":(exclude,glob)**/*.py[co]",
    ":(exclude,glob)**/.pytest_cache/**",
    ":(exclude,glob)**/.ruff_cache/**",
    ":(exclude,glob)**/.mypy_cache/**",
    ":(exclude,glob)**/.DS_Store",
    ":(exclude,glob)**/node_modules/**",
    ":(exclude,glob)**/*.egg-info/**",
)


# ``-c`` overrides for the capture calls only (#622). The delegate can write the worktree's
# config, so sparse-checkout and a per-worktree config layer must not shape what is staged,
# and a configured excludes file must not hide new files. Capture's private git dir has no
# ``info/exclude`` (#623), but the tree's ``.gitignore`` files have no off-switch;
# ``_hidden_by_ignore_rules`` reports what rules absent from the baseline hide instead.
_CAPTURE_FLAGS = (
    "-c",
    "core.sparseCheckout=false",
    "-c",
    "core.sparseCheckoutCone=false",
    "-c",
    "index.sparse=false",
    "-c",
    "extensions.worktreeConfig=false",
    "-c",
    f"core.excludesFile={os.devnull}",
)


@dataclass(frozen=True)
class Capture:
    """What a delegate's worktree holds beyond its baseline, as a result carries it (#686).

    ``diff`` is the patch vs the baseline tree, already redacted and cut to the byte budget
    (``redacted_paths`` names what redaction touched, ``truncated`` says the budget ended it),
    without the sections of changes it cannot carry: binary ones (``omitted_paths``, #683) and
    files withheld whole for a line over the record ceiling (``withheld_paths``). Both path
    lists are samples of the first ``patchstream.SAMPLE``; ``omitted_count`` and
    ``withheld_count`` are the exact totals. ``stat``
    counts the whole change, those included; None means only ``diff`` is known, and its own
    sections are counted. ``hidden`` lists new paths left out because an ignore rule the
    baseline did not carry matches them (#622)."""

    diff: str
    hidden: tuple[str, ...] = ()
    omitted_paths: tuple[str, ...] = ()
    withheld_paths: tuple[str, ...] = ()
    omitted_count: int = 0
    withheld_count: int = 0
    redacted_paths: tuple[str, ...] = ()
    truncated: bool = False
    stat: ContextSummary | None = None

    @property
    def changed(self) -> bool:
        """Whether the worktree differs from the baseline, binary changes included."""
        if self.stat is not None:
            return self.stat.files_changed > 0
        return bool(self.diff.strip())


# A single line of a patch longer than this is not carried: the reader would cut it, and a cut
# line can split a credential across the cut. A file with one is withheld whole (#686).
_RECORD_CEILING_MAX = 4 * 1024 * 1024
_RECORD_CEILING_MIN = 64 * 1024


def _record_ceiling(max_diff_bytes: int | None) -> int:
    wanted = _RECORD_CEILING_MAX if max_diff_bytes is None else max_diff_bytes
    return max(_RECORD_CEILING_MIN, min(wanted, _RECORD_CEILING_MAX))


def _not_utf8(aliases: Iterable[str]) -> GitOutputDecodeError:
    raw = (
        "git output is not valid UTF-8: a file in the change is not UTF-8 text, and amicus "
        "can only carry UTF-8 diffs"
    )
    return GitOutputDecodeError((sanitize_prose(raw, tuple(aliases)) or "")[:200])


def _git_lines(
    repo: str,
    args: list[str],
    timeout: int,
    *,
    what: str,
    aliases: Iterable[str],
    extra_env: dict[str, str],
    max_line_bytes: int,
    consume: Callable[[Iterator[str]], T],
    sep: str = "\n",
) -> T:
    """``_git`` for output that must not be held whole: git's stdout reaches ``consume`` as
    records bounded at ``max_line_bytes``, through the bounded runner, under the same
    hardening and environment. ``consume`` may stop early and the rest is drained; the child
    is reaped on every exit path. Failures keep ``_git``'s shapes: a non-zero exit is the
    sanitized ``WorktreeError`` ``_capture_error`` raises, a timeout is
    ``subprocess.TimeoutExpired`` and a missing git is ``FileNotFoundError``."""
    env = _base_env()
    env.update(extra_env)
    argv = ["git", *_hardening_flags(repo, timeout, aliases=aliases, extra_env=extra_env), *args]
    try:
        return gitproc.run_lines(
            argv,
            cwd=repo,
            env=env,
            timeout=timeout,
            max_line_bytes=max_line_bytes,
            consume=consume,
            sep=sep,
        )
    except gitproc.GitStreamFailed as exc:
        _capture_error(
            what, subprocess.CompletedProcess(argv, exc.returncode, "", exc.stderr), aliases
        )
    except gitproc.GitStreamTimeout as exc:
        raise subprocess.TimeoutExpired(argv, timeout) from exc
    except gitproc.GitBinaryNotFound as exc:
        raise FileNotFoundError(str(exc)) from exc


def _capture_error(
    what: str, proc: subprocess.CompletedProcess, aliases: Iterable[str]
) -> NoReturn:
    raw = f"{what} failed: {proc.stderr.strip()}"
    raise WorktreeError((sanitize_prose(raw, tuple(aliases)) or "")[:200])


def capture(
    wt: str,
    *,
    timeout: int,
    baseline: str,
    capture_dir: str,
    config: WorktreeConfig = DEFAULT_CONFIG,
    max_diff_bytes: int | None = None,
) -> Capture:
    """Stage the agent's changes into a host-owned index and diff it against ``baseline``.

    The diff names ``baseline`` (``Worktree.baseline``, the tree the worktree was seeded
    with) explicitly rather than the worktree's ``HEAD``, so work the agent committed is
    still captured and a moved ``HEAD`` cannot shift the base (#617). Replace refs are
    disabled for every git call here, so a ``refs/replace/`` entry cannot substitute
    different contents for it. If the baseline object is gone (the agent pruned it), the
    diff fails and this raises ``WorktreeError`` rather than guessing a base.

    Staging goes into a fresh ``GIT_INDEX_FILE`` in a private temp dir, seeded from the
    baseline tree, never the worktree's own index: the agent controls that index, and its
    ``assume-unchanged``/``skip-worktree`` bits would keep a modified file from being
    restaged (#622). ``_CAPTURE_FLAGS`` turns off sparse-checkout, worktree config and a
    configured excludes file for the same calls. The fresh index has no stat cache, so
    staging rehashes every tracked file; that is the price of not trusting the agent's.

    Every call runs against ``capture_dir``'s private git dir (``_build_capture_gitdir``)
    with ``GIT_DIR`` and ``GIT_WORK_TREE`` pinned, never the repository the worktree's
    ``.git`` file names (#623), so the baseline's objects come from the private pack
    (#625), and ``GIT_ATTR_SOURCE`` reads in-tree ``.gitattributes`` from the baseline
    tree, so attributes the agent adds or edits cannot change how bytes are staged
    (#624). The worktree's own ``info/exclude`` is therefore not consulted either.

    Staging first means new and deleted files appear in the diff, so the returned
    patch is a complete, git-appliable representation of the agent's work. Common
    build artifacts (``__pycache__``, ``.pyc``, caches) are excluded so the patch
    holds only meaningful source changes. Every git call carries ``wt``'s aliases, so a
    staging/diff failure -- or a filter-enumeration failure surfaced through
    ``_hardening_flags`` -- round-3 review finding, #420 -- is sanitized rather than naming
    the worktree, which is dead by the time the caller reads the result."""
    aliases = path_aliases(wt)
    if not baseline:
        raise WorktreeError("capturing the worktree diff failed: no baseline recorded")
    if not capture_dir:
        raise WorktreeError("capturing the worktree diff failed: no capture repository")
    pathspec = [".", *_ARTIFACT_EXCLUDES, *config.extra_excludes]
    tree = f"{baseline}^{{tree}}"
    # The index lives in the capture dir, which a job's cleanup manifest already names.
    with tempfile.TemporaryDirectory(prefix="index-", dir=capture_dir) as tmp:
        env = {
            "GIT_DIR": _capture_gitdir(capture_dir),
            "GIT_WORK_TREE": wt,
            "GIT_INDEX_FILE": str(Path(tmp) / "index"),
            "GIT_ATTR_SOURCE": baseline,
        }

        def run(args: list[str], stdin: str | None = None) -> subprocess.CompletedProcess:
            return _git(
                wt, [*_CAPTURE_FLAGS, *args], timeout, aliases=aliases, extra_env=env, stdin=stdin
            )

        seed = run(["read-tree", tree])
        if seed.returncode != 0:
            _capture_error("capturing the worktree diff", seed, aliases)
        add = run(["add", "-A", "--", *pathspec])
        if add.returncode != 0:
            _capture_error("staging the worktree diff", add, aliases)
        diff_args = ["diff", "--cached", "--no-ext-diff", "--no-textconv"]
        ceiling = _record_ceiling(max_diff_bytes)

        def stream(what: str, args: list[str], consume, sep: str = "\n"):
            return _git_lines(
                wt,
                [*_CAPTURE_FLAGS, *args],
                timeout,
                what=what,
                aliases=aliases,
                extra_env=env,
                max_line_bytes=ceiling,
                consume=consume,
                sep=sep,
            )

        numstat_args = [*diff_args, "--numstat", "-z", tree, "--", *pathspec]

        def numstat(consume):
            return stream(
                "counting the worktree diff",
                numstat_args,
                lambda records: consume(r.rstrip("\0") for r in records),
                sep="\0",
            )

        totals = numstat(patchstream.sum_numstat)
        acc = patchstream.PatchAccumulator(max_bytes=max_diff_bytes, ceiling=ceiling)

        def take(lines: Iterator[str]) -> patchstream.PatchResult:
            try:
                for line in lines:
                    acc.feed(line)
            except patchstream.PatchDecodeError:
                raise _not_utf8(aliases) from None
            return acc.finish()

        patch = stream("capturing the worktree diff", [*diff_args, tree, "--", *pathspec], take)
        omitted: tuple[str, ...] = ()
        withheld: tuple[str, ...] = ()
        if patch.omitted_sections or patch.withheld_sections:
            # Git printed the diff and its numstat from one queue, so section N is entry N;
            # if the counts ever disagreed, name every binary entry rather than risk hiding one.
            if patch.sections == totals.files:
                named = numstat(
                    lambda tokens: patchstream.numstat_paths(
                        tokens, {*patch.omitted_sections, *patch.withheld_sections}
                    )
                )
                omitted = tuple(named[i] for i in patch.omitted_sections if i in named)
                withheld = tuple(named[i] for i in patch.withheld_sections if i in named)
            else:
                omitted = tuple(numstat(patchstream.binary_paths))
                withheld = ()
        hidden = _hidden_by_ignore_rules(run, wt, baseline, pathspec, aliases)
    return Capture(
        diff=patch.diff,
        hidden=hidden,
        omitted_paths=omitted,
        withheld_paths=withheld,
        omitted_count=patch.omitted_count,
        withheld_count=patch.withheld_count,
        redacted_paths=patch.redacted_paths,
        truncated=patch.truncated,
        stat=ContextSummary(
            files_changed=totals.files, lines_added=totals.added, lines_removed=totals.removed
        ),
    )


def _hidden_by_ignore_rules(
    run: Callable[..., subprocess.CompletedProcess],
    wt: str,
    baseline: str,
    pathspec: list[str],
    aliases: Iterable[str],
) -> tuple[str, ...]:
    """New paths an ignore rule keeps out of the staged index under a policy the baseline did
    not have (#622). A path counts as hidden unless the rule that ignores it comes from a
    ``.gitignore`` AND every ``.gitignore`` that could bear on it -- one in each directory from
    the root down to the path's parent -- is byte-identical to the baseline, or absent from
    both. Checking only the winning rule would miss a removed or edited negation in a nested
    ``.gitignore`` that the unchanged parent rule now wins over. Capture's private git dir has
    no ``info/exclude``, so a rule from anywhere but a ``.gitignore`` is not trusted. Rules
    the baseline already had (a project's ``build/``) hide what they always hid and are not
    reported. An ignored directory is listed once, not file by file."""
    listing = run(
        [
            "ls-files",
            "-z",
            "--others",
            "--ignored",
            "--exclude-standard",
            "--directory",
            "--",
            *pathspec,
        ]
    )
    if listing.returncode != 0:
        _capture_error("listing ignored worktree paths", listing, aliases)
    paths = [p for p in listing.stdout.split("\0") if p]
    if not paths:
        return ()
    check = run(["check-ignore", "-v", "-z", "--stdin"], stdin="\0".join(paths) + "\0")
    # Exit 1 means nothing matched, which cannot happen for paths ls-files just called ignored
    # unless they vanished; such a path stays unexplained and is reported (fail closed).
    if check.returncode not in (0, 1):
        _capture_error("checking worktree ignore rules", check, aliases)
    fields = check.stdout.split("\0")
    explained: dict[str, str] = {}
    for k in range(0, len(fields) - 3, 4):
        source, _line, _pattern, path = fields[k : k + 4]
        explained[path] = source
    chains = {p: _gitignore_chain(p) for p in paths}
    unchanged = _unchanged_gitignores(
        run, wt, baseline, {g for chain in chains.values() for g in chain}, aliases
    )
    return tuple(
        p
        for p in paths
        if explained.get(p) not in chains[p] or not all(g in unchanged for g in chains[p])
    )


def _gitignore_chain(path: str) -> tuple[str, ...]:
    """The ``.gitignore`` paths that can decide whether ``path`` is ignored: one in the root
    and in each directory above ``path`` (``path``'s own ``.gitignore``, for a directory, only
    governs what lies inside it)."""
    parts = path.rstrip("/").split("/")[:-1]
    return tuple("/".join([*parts[:n], ".gitignore"]) for n in range(len(parts) + 1))


def _c_quote(path: str) -> str:
    """``path`` as one ``--stdin-paths`` line: git C-unquotes a line that starts with a double
    quote, so a path with a newline, quote, backslash or control character is quoted."""
    if not any(c in path for c in '"\\\n') and path.isprintable():
        return path
    out = []
    for byte in path.encode():
        ch = chr(byte)
        if ch in '"\\':
            out.append("\\" + ch)
        elif byte < 0x20 or byte == 0x7F or byte >= 0x80:
            out.append(f"\\{byte:03o}")
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


def _unchanged_gitignores(
    run: Callable[..., subprocess.CompletedProcess],
    wt: str,
    baseline: str,
    candidates: set[str],
    aliases: Iterable[str],
) -> set[str]:
    """The ``.gitignore`` paths among ``candidates`` whose worktree state matches the
    baseline: absent from both, or a regular file whose content hashes to the baseline's
    blob at that path. A symlink, or a file on only one side, is changed. Two git calls
    however many candidates there are, so a delegate cannot stretch capture by minting
    ``.gitignore`` files. Hashing applies the same conversions staging does (filter drivers
    are neutralized by ``_hardening_flags``), so an untouched file in an EOL-normalizing
    repo still matches its blob."""
    ordered = sorted(candidates)
    tree = run(["--literal-pathspecs", "ls-tree", "-z", "--full-tree", baseline, "--", *ordered])
    if tree.returncode != 0:
        _capture_error("reading baseline ignore rules", tree, aliases)
    want: dict[str, str] = {}
    for entry in tree.stdout.split("\0"):
        meta, _, path = entry.partition("\t")
        fields = meta.split()
        # Either regular-file mode: git reads a ``.gitignore`` as data whatever its
        # executable bit (#630). Symlinks (120000) and gitlinks (160000) stay untrusted.
        if path and fields[:1] in (["100644"], ["100755"]) and fields[1:2] == ["blob"]:
            want[path] = fields[2]
    unchanged: set[str] = set()
    present: list[str] = []
    for src in ordered:
        on_disk = Path(wt, src)
        if on_disk.is_symlink() or (on_disk.exists() and not on_disk.is_file()):
            continue
        if not on_disk.exists():
            if src not in want:
                unchanged.add(src)
        elif src in want:
            present.append(src)
    if present:
        have = run(
            ["hash-object", "--stdin-paths"],
            stdin="".join(_c_quote(p) + "\n" for p in present),
        )
        if have.returncode != 0:
            _capture_error("hashing worktree ignore rules", have, aliases)
        oids = have.stdout.split()
        unchanged.update(p for p, oid in zip(present, oids, strict=False) if want[p] == oid)
    return unchanged


def capture_diff(
    wt: str,
    *,
    timeout: int,
    baseline: str,
    capture_dir: str,
    config: WorktreeConfig = DEFAULT_CONFIG,
) -> str:
    """The patch half of :func:`capture`, for callers that need no ignore report."""
    return capture(
        wt, timeout=timeout, baseline=baseline, capture_dir=capture_dir, config=config
    ).diff


def remove(repo: str, worktree: Worktree, *, timeout: int) -> None:
    """Tear down the worktree and its temp parent. Best-effort; never raises.

    Also suppress ``WorktreeError``: the git calls route through ``_hardening_flags`` ->
    filter enumeration, which fails closed on an un-neutralizable driver name. Teardown
    must never let that (or any git failure) prevent ``shutil.rmtree`` or escape."""
    with contextlib.suppress(WorktreeError, subprocess.SubprocessError, OSError):
        _git(repo, ["worktree", "remove", "--force", worktree.path], timeout)
    shutil.rmtree(worktree.parent, ignore_errors=True)
    if worktree.capture_dir:
        shutil.rmtree(worktree.capture_dir, ignore_errors=True)
    with contextlib.suppress(WorktreeError, subprocess.SubprocessError, OSError):
        _git(repo, ["worktree", "prune"], timeout)
