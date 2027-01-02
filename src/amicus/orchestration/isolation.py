"""Where a run executes: the workspace itself (DirectSite) or a throwaway worktree seeded
from tracked state (WorktreeSite). The worktree prefix and baseline identity are amicus
policy, shared by every backend and by the JobStore's cleanup guard."""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

from amicus.orchestration import worktree
from amicus.schemas.envelope import DelegateBaseline
from amicus.sdk.backend.contract import IsolationPolicy
from amicus.sdk.core import pathalias, redaction

if TYPE_CHECKING:  # pragma: no cover
    from collections.abc import Callable

    from amicus.plugin import BackendPlugin
    from amicus.request import RunSpec

# The worktree module's own defaults are amicus's values since #123, so there is nothing
# left to override here; these two names stay as the seam every other module reads the
# policy through (the job store's cleanup guard, the dry-run plan, the sites below).
WORKTREE_PREFIX = worktree.WORKTREE_PREFIX
CAPTURE_PREFIX = worktree.CAPTURE_PREFIX
WORKTREE_CONFIG = worktree.DEFAULT_CONFIG

# Stamped on meta.security_warnings when a consult or text-only adversarial review runs
# without a usable git commit baseline under a backend that isolates every tier. The site
# changes only the working directory: no repository was made available there, so an answer
# that appears repo-grounded would be unfounded. It is NOT a read boundary — a backend whose
# tools accept absolute paths can still read host files (amicus_backends discloses each
# backend's read reach).
NO_REPO_WARNING = (
    "workspace_root has no usable git commit baseline (HEAD), so this ran in an empty "
    "temporary directory: no repository was made available as the working directory, so the "
    "answer has no repository context. This changes only the working directory; the backend's "
    "own read reach (see amicus_backends readonly_honesty) is unchanged."
)


# Stamped on meta.security_warnings when a delegate's capture left new paths out of its diff
# because an ignore rule the baseline did not carry hides them: one in a ``.gitignore`` the
# delegate added or changed (#622; capture reads no ``info/exclude``, #623). Only the count is
# given; the paths are the delegate's choosing.
def hidden_paths_warning(count: int) -> str:
    noun = "path" if count == 1 else "paths"
    return (
        f"the diff omits {count} new {noun} in the worktree that ignore rules absent from the "
        "starting tree hide (a new or changed .gitignore): "
        "the diff may not be the delegate's complete change"
    )


class SiteError(Exception):
    """A site could not be set up or its diff captured; rendered as an error envelope."""

    def __init__(
        self,
        code: str,
        detail: str,
        *,
        field: str | None = None,
        repair_alternative: str | None = None,
        vanished: bool = False,
    ) -> None:
        super().__init__(detail)
        self.code = code
        self.detail = detail
        self.field = field
        self.repair_alternative = repair_alternative
        # The workspace passed resolution and was gone when the site was set up (#248); the
        # renderer, which knows the workspace's source, names the reason.
        self.vanished = vanished


class DirectSite:
    baseline: DelegateBaseline | None = None  # no worktree, so no delegate baseline

    def __init__(self, cwd: str) -> None:
        self.cwd = cwd
        self.aliases: tuple[str, ...] = ()
        self.security_warnings: tuple[str, ...] = ()

    def __enter__(self) -> DirectSite:
        return self

    def __exit__(self, *exc: object) -> bool:
        return False

    def capture_diff(self) -> worktree.Capture | None:
        return None


class EmptyDirSite:
    """An empty temp dir for a consult outside any repository (ADR 0009): isolation is kept,
    nothing is readable, and the caller is told so."""

    baseline: DelegateBaseline | None = None  # no worktree, so no delegate baseline

    def __init__(self, *, on_parent: Callable[[str], None] | None = None) -> None:
        self._on_parent = on_parent
        self._tmp: tempfile.TemporaryDirectory[str] | None = None
        self.cwd = ""
        self.aliases: tuple[str, ...] = ()
        self.security_warnings: tuple[str, ...] = (NO_REPO_WARNING,)

    def __enter__(self) -> EmptyDirSite:
        tmp = tempfile.TemporaryDirectory(prefix=WORKTREE_PREFIX)
        try:
            if self._on_parent is not None:
                self._on_parent(tmp.name)
            self.aliases = pathalias.path_aliases(tmp.name)
        except BaseException:
            tmp.cleanup()
            raise
        self._tmp = tmp
        self.cwd = tmp.name
        return self

    def __exit__(self, *exc: object) -> bool:
        if self._tmp is not None:
            self._tmp.cleanup()
        return False

    def capture_diff(self) -> worktree.Capture | None:
        return None


class WorktreeSite:
    def __init__(
        self,
        repo: str,
        *,
        git_timeout: int,
        on_parent: Callable[[str], None] | None = None,
        private_root: str | None = None,
        capture: bool = True,
        max_diff_bytes: int | None = None,
    ) -> None:
        self._repo = repo
        self._timeout = git_timeout
        self._on_parent = on_parent
        self._private_root = private_root
        self._capture = capture
        self._max_diff_bytes = max_diff_bytes
        self._wt: worktree.Worktree | None = None
        self.cwd = repo
        self.aliases: tuple[str, ...] = ()
        self.security_warnings: tuple[str, ...] = ()

    def __enter__(self) -> WorktreeSite:
        try:
            self._wt = worktree.create(
                self._repo,
                timeout=self._timeout,
                on_parent=self._on_parent,
                config=WORKTREE_CONFIG,
                private_root=self._private_root,
                capture=self._capture,
            )
        except (FileNotFoundError, NotADirectoryError) as exc:
            self._raise_if_vanished(exc)
            raise
        except worktree.NotAGitRepoError as exc:
            self._raise_if_vanished(exc)
            raise SiteError(
                "not_a_git_repo", redaction.sanitize_echo_prose(str(exc)), field="workspace_root"
            ) from exc
        except (worktree.NoCommitsError, worktree.WorktreeError) as exc:
            self._raise_if_vanished(exc)
            raise SiteError(
                "worktree_error",
                redaction.sanitize_echo_prose(str(exc))[:300],
                repair_alternative="Ensure the repo has at least one commit and a clean git state.",
            ) from exc
        self.cwd = self._wt.path
        self.aliases = pathalias.path_aliases(self._wt.path)
        self.security_warnings = (self._wt.baseline_warning,) if self._wt.baseline_warning else ()
        return self

    def _raise_if_vanished(self, exc: Exception) -> None:
        """A delegate job's repo can pass the preflight and be deleted before the worker gets
        here (#248); create() then fails with a raw spawn error or a git error about it."""
        if not Path(self._repo).is_dir():
            raise SiteError(
                "invalid_workspace_root",
                "the workspace directory no longer exists",
                field="workspace_root",
                vanished=True,
            ) from exc

    def __exit__(self, *exc: object) -> bool:
        if self._wt is not None:
            worktree.remove(self._repo, self._wt, timeout=self._timeout)
        return False

    @property
    def baseline(self) -> DelegateBaseline | None:
        """What the worktree started from (#616), or None before it exists."""
        if self._wt is None:
            return None
        return DelegateBaseline(
            source_commit=self._wt.source_commit,
            tree=self._wt.baseline,
            seed=self._wt.seed,  # ty: ignore[invalid-argument-type]
        )

    def capture_diff(self) -> worktree.Capture | None:
        assert self._wt is not None
        try:
            captured = worktree.capture(
                self._wt.path,
                timeout=self._timeout,
                baseline=self._wt.baseline,
                capture_dir=self._wt.capture_dir,
                config=WORKTREE_CONFIG,
                max_diff_bytes=self._max_diff_bytes,
            )
        except worktree.WorktreeError as exc:
            raise SiteError(
                "worktree_error", redaction.sanitize_echo_prose(str(exc))[:300]
            ) from exc
        if captured.hidden:
            warning = hidden_paths_warning(len(captured.hidden))
            if warning not in self.security_warnings:
                self.security_warnings = (*self.security_warnings, warning)
        return captured


def select_site(
    spec: RunSpec,
    plugin: BackendPlugin,
    on_parent: Callable[[str], None] | None = None,
    private_root: str | None = None,
) -> DirectSite | WorktreeSite | EmptyDirSite:
    """``private_root`` is where a delegate's capture git dir goes; it must be a directory
    the backend cannot write (see ``worktree.create``)."""
    all_tiers = plugin.contract.isolation_policy is IsolationPolicy.WORKTREE_ALL_TIERS
    if spec.kind != "delegate" and not all_tiers:
        return DirectSite(spec.cwd)
    # A consult or text-only adversarial review (no attached scope or context_paths) has no
    # diff to gather and nothing to apply, so outside a repository with a valid HEAD it can
    # still run — isolated in an empty dir. Review needs the repo's diff, delegate needs a
    # baseline, and a critique with scope/context_paths already failed not_a_git_repo at
    # gather, so those never fall back here.
    text_only_critique = (
        spec.kind == "adversarial_review" and spec.scope is None and not spec.context_paths
    )
    if (spec.kind == "consult" or text_only_critique) and all_tiers:
        if not Path(spec.cwd).is_dir():
            raise SiteError(
                "invalid_workspace_root",
                "workspace_root does not exist or is not a directory.",
                field="workspace_root",
                vanished=True,
            )
        if not worktree.is_git_repo(spec.cwd, timeout=spec.git_timeout):
            if not Path(spec.cwd).is_dir():
                raise SiteError(
                    "invalid_workspace_root",
                    "workspace_root does not exist or is not a directory.",
                    field="workspace_root",
                    vanished=True,
                )
            return EmptyDirSite(on_parent=on_parent)
    return WorktreeSite(
        spec.cwd,
        git_timeout=spec.git_timeout,
        on_parent=on_parent,
        private_root=private_root,
        capture=spec.kind == "delegate",
        max_diff_bytes=spec.max_diff_bytes,
    )
