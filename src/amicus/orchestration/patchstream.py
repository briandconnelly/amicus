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
- A file section's header is held back until the section shows a hunk, so a section git
  replaced by a ``Binary files ... differ`` stub, which does not apply, is removed before it
  has cost any budget; its path is reported (#683).
- A line over the per-record ``ceiling`` arrives from the bounded reader already cut and
  marked as cut. Cutting a line mid-token could hand half a credential to a pattern that no
  longer matches it, so the whole file section is withheld, whether or not the budget has been
  met, and its path reported instead. Withholding a section that met the budget frees it.
- Lines must be strict UTF-8, as the whole patch was when it was decoded in one piece.

Memory does not grow with the number of files: ``--numstat`` is folded into totals as it
streams, and the accumulator keeps only the position of the first ``SAMPLE`` sections of each
kind it leaves out, with their counts. Sections pair with ``--numstat`` entries by position,
git printing both from one queue, so those positions name the paths on a second numstat read.
A type change (a regular file replaced by a symlink, or the reverse) is one numstat entry but
two sections, a delete and an add, under one identical ``diff --git`` header. They are one
unit here: the second section of a header equal to the previous one does not advance the
position, and omitting or withholding either drops both, so the patch never carries half of
the change. A section that is dropped takes its redaction bookkeeping with it, so the
redactor's lists grow only with the sections that were kept.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from amicus.sdk.core import streamcap
from amicus.sdk.core.redaction import DiffRedactor

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Iterator


class PatchDecodeError(ValueError):
    """A line of the patch is not valid UTF-8. Carries no text from it."""


SAMPLE = 100  # sections named per kind; the counts are exact


@dataclass(frozen=True)
class NumstatTotals:
    files: int
    added: int
    removed: int


def _numstat_entries(tokens: Iterable[str]) -> Iterator[tuple[bool, int, int, tuple[str, ...]]]:
    """``git diff --numstat -z`` split on NUL: ``A\\tD\\tpath``, or ``A\\tD\\t`` followed by
    the old and the new path of a rename. A binary file reports ``-`` for both counts.
    Yields ``(binary, added, removed, paths)`` one entry at a time."""
    it = (t for t in tokens if t)
    for item in it:
        added, removed, path = item.split("\t", 2)
        paths = (path,) if path else (next(it), next(it))
        binary = added == "-"
        yield binary, 0 if binary else int(added), 0 if binary else int(removed), paths


def sum_numstat(tokens: Iterable[str]) -> NumstatTotals:
    files = added = removed = 0
    for _binary, a, r, _paths in _numstat_entries(tokens):
        files += 1
        added += a
        removed += r
    return NumstatTotals(files, added, removed)


def numstat_paths(tokens: Iterable[str], sections: Collection[int]) -> dict[int, str]:
    """The path of each entry at the given positions; a rename reads ``old -> new``."""
    want = set(sections)
    found: dict[int, str] = {}
    for index, (_b, _a, _r, paths) in enumerate(_numstat_entries(tokens)):
        if index in want:
            found[index] = " -> ".join(paths)
            if len(found) == len(want):
                break
    return found


def binary_paths(tokens: Iterable[str], limit: int = SAMPLE) -> list[str]:
    """The path of each of the first ``limit`` binary entries; a rename reads ``old -> new``."""
    found: list[str] = []
    for binary, _a, _r, paths in _numstat_entries(tokens):
        if binary:
            found.append(" -> ".join(paths))
            if len(found) >= limit:
                break
    return found


@dataclass(frozen=True)
class PatchResult:
    diff: str
    sections: int  # file sections git printed
    truncated: bool  # the byte budget ended the patch before git's output did
    omitted_count: int  # binary changes the patch cannot carry
    omitted_sections: tuple[int, ...]  # the first ``SAMPLE`` of them, by position
    withheld_count: int  # files withheld whole for a line over the ceiling
    withheld_sections: tuple[int, ...]
    redacted_paths: tuple[str, ...]


@dataclass
class PatchAccumulator:
    max_bytes: int | None
    ceiling: int
    _redactor: DiffRedactor = field(default_factory=DiffRedactor, init=False)
    _out: list[str] = field(default_factory=list, init=False)
    _bytes: int = field(default=0, init=False)
    _section: int = field(default=-1, init=False)
    _start: tuple[int, int, int, int] = field(default=(0, 0, 0, 0), init=False)
    _last_header: str | None = field(default=None, init=False)
    _header: list[tuple[str, str]] = field(default_factory=list, init=False)
    _in_header: bool = field(default=False, init=False)
    _dropping: bool = field(default=False, init=False)
    _capped: bool = field(default=False, init=False)
    _cap_section: int = field(default=-1, init=False)
    _truncated: bool = field(default=False, init=False)
    _omitted: int = field(default=0, init=False)
    _omitted_at: list[int] = field(default_factory=list, init=False)
    _withheld: int = field(default=0, init=False)
    _withheld_at: list[int] = field(default_factory=list, init=False)

    def feed(self, raw: str) -> None:
        """One line of git's output, with its ``\\n`` unless it is the stream's last."""
        if not raw.isascii():
            try:
                raw.encode("utf-8")
            except UnicodeEncodeError:
                raise PatchDecodeError from None
        body = raw[:-1] if raw.endswith("\n") else raw
        if body.startswith("diff --git "):
            self._flush_header()
            if body != self._last_header:
                self._last_header = body
                self._section += 1
                self._dropping = False
                self._start = (
                    len(self._out),
                    self._bytes,
                    len(self._redactor.redacted),
                    len(self._redactor.withheld_paths),
                )
            # else: the second half of a type change, the same unit as the section before it.
            self._in_header = not self._dropping
        if self._dropping:
            return
        if streamcap.was_truncated(raw):
            self._withhold_section()
            return
        if self._in_header:
            if body.startswith("Binary files ") and body.endswith(" differ"):
                self._omit_section()
                return
            if not body.startswith("@@ "):
                if not self._capped:
                    self._header.append((raw, body))
                return
            self._flush_header()
        if self._capped:
            return
        self._emit(raw, body)

    def _flush_header(self) -> None:
        """The section's header has shown it is a patch that applies, or ended without a hunk
        (a mode change, a rename): it now counts against the budget."""
        self._in_header = False
        header, self._header = self._header, []
        if self._dropping or self._capped:
            return
        for raw, body in header:
            self._emit(raw, body)
            if self._capped:
                return

    def _drop_section(self) -> None:
        count, size, redacted, withheld = self._start
        del self._out[count:]
        self._bytes = size
        # What the redactor noted about this unit was never sent, so none of it is kept.
        red = self._redactor
        for path in red.redacted[redacted:]:
            if path in red.masked_paths:
                red.masked_paths.remove(path)
            red._masked_counts.pop(path, None)
        del red.redacted[redacted:]
        del red.withheld_paths[withheld:]
        self._header = []
        self._in_header = False
        self._dropping = True
        if self._capped and self._cap_section == self._section:
            # What met the budget is gone, whether withheld or omitted, so its room is free
            # for the sections after it.
            self._capped = False
            self._truncated = False

    def _omit_section(self) -> None:
        self._omitted += 1
        if len(self._omitted_at) < SAMPLE:
            self._omitted_at.append(self._section)
        self._drop_section()

    def _withhold_section(self) -> None:
        self._withheld += 1
        if len(self._withheld_at) < SAMPLE:
            self._withheld_at.append(self._section)
        self._drop_section()

    def _emit(self, raw: str, body: str) -> None:
        cr = "\r" if body.endswith("\r") else ""
        lines = self._redactor.feed(body.removesuffix("\r"))
        if not lines:
            return
        text = "\n".join(line + cr for line in lines) + ("\n" if raw.endswith("\n") else "")
        size = len(text.encode("utf-8"))
        if self.max_bytes is not None and self._bytes + size > self.max_bytes:
            self._capped = True
            self._cap_section = self._section
            self._truncated = True
            return
        self._out.append(text)
        self._bytes += size

    def finish(self) -> PatchResult:
        self._flush_header()
        return PatchResult(
            diff="".join(self._out),
            sections=self._section + 1,
            truncated=self._truncated,
            omitted_count=self._omitted,
            omitted_sections=tuple(self._omitted_at),
            withheld_count=self._withheld,
            withheld_sections=tuple(self._withheld_at),
            redacted_paths=tuple(self._redactor.redacted),
        )
