"""Feature-detect which backend CLI flags exist, by parsing its --help once.

Only HELP_GATED flags (depth/cosmetic) are gated on this probe: dropping one
when absent keeps the server working across a minor upstream change. The
guarantee-bearing ALWAYS_SEND flags are never gated here — their removal is
caught loudly at run time (cli_contract_changed), not silently pre-empted,
because ``--help`` parsing is fuzzy and a false negative must never drop a
safety/isolation flag.

Everything degrades, nothing crashes: any probe failure yields
``help_parsed=False``, which makes ``is_supported()`` return True for every
flag (fail open).

The probing rules are shared; the probe target is not. Each bridge constructs a
:class:`HelpProbe` from its contract (binary, help argv, TTL, always-send set)
and keeps its own instance — the cache lives on the instance, so two backends
in one process never share probe results.
"""

from __future__ import annotations

import re
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from amicus.sdk.core import runtime

if TYPE_CHECKING:  # pragma: no cover
    from collections.abc import Callable

_LONG_FLAG_RE = re.compile(r"--[a-z][a-z0-9-]+")
# An option row: an indent of at most eight columns, then the option names, up to the gap
# before the description. codex indents rows by 2 or 6 and puts the description on the next
# line; claude indents by 2 and describes on the same line. Description text wraps at 10
# columns or deeper, and may itself begin with a flag, so the indent is what tells them apart.
_OPTION_ROW_RE = re.compile(r"^ {1,8}(-\S.*?)(?: {2,}|$)", re.MULTILINE)
_DECLARED_FLAG_RE = re.compile(r"(?<![\w-])--[A-Za-z][\w-]*")


@dataclass(frozen=True)
class FlagSupport:
    supported: frozenset[str]
    help_parsed: bool  # False => probe failed; callers must fail open
    # The long flags the help DECLARES, from its option rows alone, which leaves out a flag
    # another option's description only mentions. Not a subset of ``supported``: the two
    # are read by different grammars, and a camel-case flag such as claude's
    # ``--allowedTools`` is declared while the tolerant grammar never returns it whole.
    declared: frozenset[str] = frozenset()


def parse_supported(help_text: str) -> frozenset[str]:
    """Extract long-flag names from help text. Deliberately tolerant: this only
    governs HELP_GATED flags, where a stray/missing match drops a harmless flag."""
    return frozenset(_LONG_FLAG_RE.findall(help_text))


def parse_declared(help_text: str) -> frozenset[str]:
    """The long flags ``help_text`` DECLARES, from its option rows alone.
    ``parse_supported`` takes every ``--flag`` token in the text, which suits a help-gated
    flag, where a stray match sends something harmless. It would hide a removal, and it
    would report a flag another option's description only mentions: claude's help names
    ``--mcp-config`` inside two other options' descriptions."""
    return frozenset(
        flag for row in _OPTION_ROW_RE.findall(help_text) for flag in _DECLARED_FLAG_RE.findall(row)
    )


def is_supported(flag: str, fs: FlagSupport) -> bool:
    """Whether ``flag`` may be sent. Fails OPEN: when the probe could not run
    (``help_parsed=False``) every flag is treated as supported."""
    return (not fs.help_parsed) or (flag in fs.supported)


def is_declared(flag: str, fs: FlagSupport) -> bool:
    """Whether the help was read and declares ``flag``. Fails CLOSED, the opposite of
    ``is_supported``: it answers for a flag that REPLACES an older carrier, where the
    older one is what to send whenever the newer cannot be shown to exist."""
    return fs.help_parsed and flag in fs.declared


@dataclass
class HelpProbe:
    """Cached ``--help`` prober for one backend CLI.

    ``help_argv`` is the full probe command (binary first). ``always_send_flags``
    is the guarantee-bearing set used only for the advisory
    :meth:`missing_expected_flags` diagnostic.
    """

    help_argv: tuple[str, ...]
    always_send_flags: tuple[str, ...] = ()
    cache_ttl_seconds: float = 300.0
    probe_timeout_seconds: int = 10
    # Where to spawn the probe; None inherits this process's cwd. A callable, so a backend
    # whose CLI touches its cwd at startup can name (and recreate) a neutral directory on
    # every probe rather than once at load; None means there is none, so the probe does not run.
    probe_cwd: Callable[[], str | None] | None = None
    # Which executable to probe, asked on every call; None keeps ``help_argv[0]``. A backend
    # that resolves its CLI afresh for each run passes the same resolver here, so the help a
    # run's flags are chosen from is the help of the binary that run will start: a second
    # install appearing earlier on PATH would otherwise be run on the first one's help.
    binary: Callable[[], str] | None = None
    _cache: tuple[float, tuple[object, ...] | None, FlagSupport] | None = field(
        default=None, repr=False
    )

    def _argv(self, executable: str | None = None) -> list[str]:
        if executable is not None:
            return [executable, *self.help_argv[1:]]
        if self.binary is None:
            return list(self.help_argv)
        return [self.binary(), *self.help_argv[1:]]

    def _binary_identity(self, executable: str) -> tuple[object, ...] | None:
        """What the probed executable is right now: its resolved path, inode, size and
        modification time, or None where it cannot be found or read. A cached answer is
        reused only for the same identity, so replacing the CLI in place, an upgrade or a
        downgrade, is noticed on the next call rather than after the TTL. Best effort: a
        launcher script that stays byte-identical while the program behind it changes
        looks unchanged, and the TTL is what catches that."""
        found = shutil.which(executable)
        if found is None:
            return None
        try:
            real = Path(found).resolve()
            st = real.stat()
        except OSError:
            return None
        return (str(real), st.st_ino, st.st_size, st.st_mtime_ns)

    def _probe_help(self, argv: list[str]) -> str:
        """The probe's raw help text, or "" on any failure (callers fail open)."""
        if self.probe_cwd is None:
            # Exactly the call made before probe_cwd existed.
            run = runtime.run_sync_capture(argv, timeout_seconds=self.probe_timeout_seconds)
        else:
            cwd = self.probe_cwd()
            if cwd is None:
                return ""  # no safe directory to spawn from: the probe fails, nothing runs
            run = runtime.run_sync_capture(
                argv, timeout_seconds=self.probe_timeout_seconds, cwd=cwd
            )
        if run.binary_missing or run.timed_out:
            # A timeout carries a marker, not help text: parsed, it would read as a CLI that
            # advertises no flags at all (amicus #547).
            return ""
        return f"{run.stdout}\n{run.stderr}"

    def flag_support(self, force: bool = False, *, executable: str | None = None) -> FlagSupport:
        """Cached FlagSupport for the installed CLI. ``force=True`` bypasses the
        cache; the cache also expires after ``cache_ttl_seconds`` so a long-lived
        MCP server notices an in-place CLI upgrade, and is dropped at once when the
        executable itself changes (see ``_binary_identity``). ``executable`` names the
        binary to probe in place of a fresh lookup: a caller that has already resolved the
        one it is about to start passes it, so the flags are chosen from that binary's help."""
        now = time.monotonic()
        # Resolved once: an identity taken from one lookup and a help read from another
        # would cache the second executable's help under the first one's identity.
        argv = self._argv(executable)
        identity = self._binary_identity(argv[0])
        if not force and self._cache is not None:
            stamped, cached_identity, value = self._cache
            if now - stamped < self.cache_ttl_seconds and cached_identity == identity:
                return value
        help_text = self._probe_help(argv)
        if not help_text.strip():
            value = FlagSupport(supported=frozenset(), help_parsed=False)
        else:
            value = FlagSupport(
                supported=parse_supported(help_text),
                help_parsed=True,
                declared=parse_declared(help_text),
            )
        self._cache = (now, identity, value)
        return value

    def reset_cache(self) -> None:
        """Drop the cached probe (used by tests)."""
        self._cache = None

    def missing_expected_flags(self, fs: FlagSupport) -> list[str]:
        """Guarantee-bearing ALWAYS_SEND flags that ``--help`` did not list. Empty
        when the probe could not run. Diagnostic only — surfaced by a status tool,
        it does NOT gate execution."""
        if not fs.help_parsed:
            return []
        return sorted(f for f in self.always_send_flags if f not in fs.supported)
