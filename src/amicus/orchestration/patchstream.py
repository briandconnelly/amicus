"""A delegate's patch, taken off a git stream one record at a time (#686).

``git diff`` prints the whole change, however large, and the caller wants a patch that fits a
byte budget, redacted, without its binary stubs. ``PatchAccumulator`` is that reduction as a
state machine over the stream's lines, so the full patch is never held in memory and nothing
is cut before it has been redacted:

- Each logical line goes through ``DiffRedactor`` first, and only the redacted text counts
  against the budget, so a secret straddling the cap is masked or withheld, never half sent.
  A line's own ``\\r`` is held back from the redactor and put back on what it emits, exactly as
  ``redaction.redact`` does, so a CRLF file's patch still applies (#629).
- The budget is met on a whole line: the retained patch is a prefix of the redacted one that
  ends at a line break, and every later line is read and dropped.
- A file section git replaced by a ``Binary files ... differ`` stub does not apply and is
  removed; its paths are reported (#683).
- A line over the per-record ``ceiling`` arrives from the bounded reader already cut and
  marked. Cutting a line mid-token could hand half a credential to a pattern that no longer
  matches it, so the whole file section is withheld and its path reported instead.
- Lines must be strict UTF-8, as the whole patch was when it was decoded in one piece.

Sections pair with the ``--numstat`` entries by position, git printing both from one queue.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from amicus.sdk.core import streamcap
from amicus.sdk.core.redaction import DiffRedactor

if TYPE_CHECKING:
    from collections.abc import Iterable


class PatchDecodeError(ValueError):
    """A line of the patch is not valid UTF-8. Carries no text from it."""


@dataclass(frozen=True)
class NumstatEntry:
    binary: bool
    added: int
    removed: int
    paths: tuple[str, ...]  # one path, or the old and the new of a rename


def parse_numstat(tokens: Iterable[str]) -> list[NumstatEntry]:
    """``git diff --numstat -z`` split on NUL: ``A\\tD\\tpath``, or ``A\\tD\\t`` followed by
    the old and the new path of a rename. A binary file reports ``-`` for both counts."""
    items = [t for t in tokens if t]
    entries: list[NumstatEntry] = []
    i = 0
    while i < len(items):
        added, removed, path = items[i].split("\t", 2)
        if path:
            paths, i = (path,), i + 1
        else:
            paths, i = (items[i + 1], items[i + 2]), i + 3
        binary = added == "-"
        entries.append(
            NumstatEntry(binary, 0 if binary else int(added), 0 if binary else int(removed), paths)
        )
    return entries


@dataclass(frozen=True)
class PatchResult:
    diff: str
    truncated: bool  # the byte budget ended the patch before git's output did
    omitted_paths: tuple[str, ...]  # binary changes the patch cannot carry
    withheld_paths: tuple[str, ...]  # files withheld whole for a line over the ceiling
    redacted_paths: tuple[str, ...]


@dataclass
class PatchAccumulator:
    entries: list[NumstatEntry]
    max_bytes: int | None
    ceiling: int
    _redactor: DiffRedactor = field(default_factory=DiffRedactor, init=False)
    _out: list[str] = field(default_factory=list, init=False)
    _bytes: int = field(default=0, init=False)
    _section: int = field(default=-1, init=False)
    _start: tuple[int, int] = field(default=(0, 0), init=False)
    _in_header: bool = field(default=False, init=False)
    _dropping: bool = field(default=False, init=False)
    _capped: bool = field(default=False, init=False)
    _truncated: bool = field(default=False, init=False)
    _stubs: list[int] = field(default_factory=list, init=False)
    _withheld: list[str] = field(default_factory=list, init=False)

    def feed(self, raw: str) -> None:
        """One line of git's output, with its ``\\n`` unless it is the stream's last."""
        if not raw.isascii():
            try:
                raw.encode("utf-8")
            except UnicodeEncodeError:
                raise PatchDecodeError from None
        body = raw[:-1] if raw.endswith("\n") else raw
        if body.startswith("diff --git "):
            self._section += 1
            self._in_header = True
            self._dropping = False
            self._start = (len(self._out), self._bytes)
        elif self._in_header:
            if body.startswith("@@ "):
                self._in_header = False
            elif body.startswith("Binary files ") and body.endswith(" differ"):
                self._stubs.append(self._section)
                self._drop_section()
                return
        if self._dropping or self._capped:
            return
        if self._over_ceiling(raw):
            self._withhold_section()
            return
        self._emit(raw, body)

    def _over_ceiling(self, raw: str) -> bool:
        # The reader cuts a record at the ceiling and ends it with a marker, so a cut record
        # is as long as the ceiling allows; a line that merely ends like the marker is not.
        return (
            streamcap.is_loss_marker(raw)
            and len(raw.encode("utf-8", "replace")) >= self.ceiling - 8
        )

    def _drop_section(self) -> None:
        count, size = self._start
        del self._out[count:]
        self._bytes = size
        self._dropping = True

    def _withhold_section(self) -> None:
        self._drop_section()
        self._truncated = True
        if 0 <= self._section < len(self.entries):
            self._withheld.append(self.entries[self._section].paths[-1])

    def _emit(self, raw: str, body: str) -> None:
        cr = "\r" if body.endswith("\r") else ""
        lines = self._redactor.feed(body.removesuffix("\r"))
        if not lines:
            return
        text = "\n".join(line + cr for line in lines) + ("\n" if raw.endswith("\n") else "")
        size = len(text.encode("utf-8"))
        if self.max_bytes is not None and self._bytes + size > self.max_bytes:
            self._capped = True
            self._truncated = True
            return
        self._out.append(text)
        self._bytes += size

    def finish(self) -> PatchResult:
        sections = self._section + 1
        if len(self.entries) == sections:
            omitted = [p for i in self._stubs for p in self.entries[i].paths]
        else:
            # Git printed the two from one queue, so this does not happen; if it did, name
            # every binary entry rather than risk hiding an omission.
            omitted = [p for e in self.entries if e.binary for p in e.paths]
        return PatchResult(
            diff="".join(self._out),
            truncated=self._truncated,
            omitted_paths=tuple(dict.fromkeys(omitted)),
            withheld_paths=tuple(dict.fromkeys(self._withheld)),
            redacted_paths=tuple(self._redactor.redacted),
        )
