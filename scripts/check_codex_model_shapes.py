#!/usr/bin/env python
"""Check that codex's model catalog still has the two reasoning-level shapes amicus reads.

`amicus_models(backend="codex")` reads `$CODEX_HOME/models_cache.json`, the catalog a logged-in
codex was served and wrote to disk, and takes two fields from each entry:
`default_reasoning_level`, a string, and `supported_reasoning_levels`, a list of objects that
each carry an `effort` string. The parser (`amicus.backends.codex.models`) is tolerant on
purpose: when either field moves it lists that model's efforts as unknown and says nothing. So
the shapes are checked here, strictly, where the tolerant parser would hide a change (#822).

Two sources are read, and neither needs a login of this script's own:

    * the binary's bundled catalog (`codex debug models --bundled`), in a scratch home. It is
      what this release of the CLI ships, and it is always read;
    * the models cache itself, where one exists: `$CODEX_HOME/models_cache.json`, or `--cache
      PATH`. It is the file amicus parses, and it records the client version that wrote it,
      so it is an observation of the served shape for `--bin`'s version only when that
      version wrote it. Nothing here logs in or refreshes it: a logged-in run of the new
      binary does that, and the live gate is one.

Where a cache was read, the report also says how amicus's fallback listing
(`KNOWN_MODEL_SLUGS`) compares with its slugs. That line never changes the exit code: the
listing is advisory, and docs/UPGRADING-CODEX.md says when it is refreshed.

Only shapes and slugs are printed, with the cache's `client_version` and `fetched_at` where
the whole value is a release number or a timestamp. The cache's other fields (its etag and
identity among them) are never printed, and no entry's text is.

Usage:
    uv run python scripts/check_codex_model_shapes.py --bin PATH [--cache PATH]

Exit codes:
    0  both shapes hold in the bundled catalog and in a cache written by `--bin`'s version
    1  a shape moved, in either source: each entry and field is named
    2  stopped: the binary's version or its bundled catalog could not be read
    3  both shapes hold wherever they were read, but the served shape was not observed for
       this version: there is no cache, it could not be read, or another client version
       wrote it
"""

from __future__ import annotations

import argparse
import contextlib
import importlib.util
import json
import re
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

from amicus.backends.codex import contract as codex_contract
from amicus.backends.codex import models as codex_models
from amicus.sdk.core.jsoncache import read_bounded_json

if TYPE_CHECKING:  # pragma: no cover
    from types import ModuleType


def _load_compat() -> ModuleType:
    """`check_backend_compat.py`, for its scratch home, loaded by path because `scripts/` is
    not a package."""
    if "check_backend_compat" in sys.modules:
        return sys.modules["check_backend_compat"]
    path = Path(__file__).with_name("check_backend_compat.py")
    spec = importlib.util.spec_from_file_location("check_backend_compat", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["check_backend_compat"] = module
    spec.loader.exec_module(module)
    return module


compat = _load_compat()

DEFAULT_FIELD = "default_reasoning_level"
SUPPORTED_FIELD = "supported_reasoning_levels"


# The two cache fields the report repeats. Each is printed only when the whole value has the
# expected form, so no other text from the cache reaches the output.
_CLIENT_VERSION = re.compile(r"\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?")
_FETCHED_AT = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?(?:Z|[+-]\d{2}:\d{2})")


def _stamp(cache: object, key: str, form: re.Pattern[str]) -> str | None:
    value = cache.get(key) if isinstance(cache, dict) else None
    return value if isinstance(value, str) and form.fullmatch(value) else None


def _kind(value: object) -> str:
    return "null" if value is None else type(value).__name__


def _is_effort(value: object) -> bool:
    return isinstance(value, str) and bool(
        codex_contract.REASONING_EFFORT_TOKEN_PATTERN.match(value)
    )


def shape_problems(catalog: object) -> list[str]:
    """Every way `catalog` departs from the shape amicus reads, entry by entry; empty when it
    holds. Stricter than the parser: one malformed effort object is a problem here, where the
    parser drops it and keeps the rest."""
    entries = catalog.get("models") if isinstance(catalog, dict) else None
    if not isinstance(entries, list):
        return [f"the catalog is not an object with a `models` list (found {_kind(catalog)})"]
    if not entries:
        return ["the catalog lists no models"]
    found: list[str] = []
    if len(entries) > codex_contract.MODELS_CACHE_MAX_ENTRIES:
        found.append(
            f"{len(entries)} entries, more than the {codex_contract.MODELS_CACHE_MAX_ENTRIES} "
            "amicus reads"
        )
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            found.append(f"entry {index}: not an object ({_kind(entry)})")
            continue
        slug = entry.get("slug")
        if not isinstance(slug, str) or not codex_contract.MODEL_SLUG_PATTERN.match(slug):
            found.append(f"entry {index}: `slug` is not a slug amicus lists ({_kind(slug)})")
            continue
        default = entry.get(DEFAULT_FIELD)
        if not _is_effort(default):
            found.append(f"{slug}: `{DEFAULT_FIELD}` is not an effort string ({_kind(default)})")
        levels = entry.get(SUPPORTED_FIELD)
        if not isinstance(levels, list):
            found.append(f"{slug}: `{SUPPORTED_FIELD}` is not a list ({_kind(levels)})")
            continue
        if not levels:
            found.append(f"{slug}: `{SUPPORTED_FIELD}` is empty")
        if len(levels) > codex_contract.SUPPORTED_EFFORTS_MAX_ENTRIES:
            found.append(
                f"{slug}: `{SUPPORTED_FIELD}` has {len(levels)} members, more than the "
                f"{codex_contract.SUPPORTED_EFFORTS_MAX_ENTRIES} amicus reads"
            )
        for position, level in enumerate(levels):
            if not isinstance(level, dict):
                found.append(
                    f"{slug}: `{SUPPORTED_FIELD}[{position}]` is not an object ({_kind(level)})"
                )
            elif not _is_effort(level.get("effort")):
                found.append(
                    f"{slug}: `{SUPPORTED_FIELD}[{position}].effort` is not an effort string "
                    f"({_kind(level.get('effort'))})"
                )
    return found or parser_problems(catalog, entries)


def parser_problems(catalog: Any, entries: list[Any]) -> list[str]:
    """The strict reading passed; confirm amicus's own parser then reads every entry with
    both fields, so the two cannot drift apart unnoticed."""
    listing = codex_models.parse_models(catalog)
    if listing is None or len(listing.models) != len(entries) or listing.truncated:
        return ["amicus's parser did not read every entry the strict check accepted"]
    return [
        f"{model.slug}: amicus's parser read no efforts from an entry the strict check accepted"
        for model in listing.models
        if model.default_reasoning_effort is None or not model.supported_reasoning_efforts
    ]


def read_bundled(binary: str) -> object | None:
    """`codex debug models --bundled`, in a scratch home with no login; None when unreadable."""
    with compat.Scratch() as scratch:
        run = scratch.run([binary, "debug", "models", "--bundled"])
    if not compat.surface_ok(run):
        return None
    try:
        return json.loads(run.stdout)
    except ValueError:
        return None


def default_cache() -> Path | None:
    home = codex_models.codex_home()
    return None if home is None else home / codex_contract.MODELS_CACHE_FILENAME


def _count(catalog: object) -> int:
    entries = catalog.get("models") if isinstance(catalog, dict) else None
    return len(entries) if isinstance(entries, list) else 0


def fallback_line(served: Any) -> str:
    """How amicus's fallback listing compares with the served slugs: information for deciding
    whether to refresh it, never a failure, because the listing is advisory."""
    slugs = [m["slug"] for m in served["models"]]
    known = codex_contract.KNOWN_MODEL_SLUGS
    gone = [s for s in known if s not in slugs]
    new = [s for s in slugs if s not in known]
    if not gone and not new:
        return "fallback listing (KNOWN_MODEL_SLUGS): the same slugs as this cache"
    return (
        "fallback listing (KNOWN_MODEL_SLUGS): differs from this cache, which is a reason to "
        f"refresh it only as docs/UPGRADING-CODEX.md says; no longer served: "
        f"{', '.join(gone) or 'none'}; served and not listed: {', '.join(new) or 'none'}"
    )


def check(binary: str, cache: Path | None) -> tuple[list[str], int]:
    """The report's lines and the exit code."""
    version = compat.read_version(binary)
    if version is None:
        return [f"STOPPED: {binary} printed no release for --version"], 2
    bundled = read_bundled(binary)
    if bundled is None:
        return [f"STOPPED: `debug models --bundled` could not be read from {binary}"], 2
    lines = [f"codex model shapes: {version} ({binary})"]
    problems = [f"bundled catalog: {p}" for p in shape_problems(bundled)]
    if not problems:
        lines.append(
            f"bundled catalog: {_count(bundled)} models, `{DEFAULT_FIELD}` a string and "
            f"`{SUPPORTED_FIELD}` a list of objects with `effort`, on every one"
        )
    unobserved: str | None = None
    served = (
        None if cache is None else read_bounded_json(cache, codex_contract.MODELS_CACHE_MAX_BYTES)
    )
    if cache is None:
        unobserved = "no CODEX_HOME could be resolved, so no models cache was read"
    elif served is None:
        unobserved = f"{cache} is missing or could not be read"
    else:
        writer = _stamp(served, "client_version", _CLIENT_VERSION)
        when = _stamp(served, "fetched_at", _FETCHED_AT) or "unknown"
        cache_problems = [f"models cache ({cache}): {p}" for p in shape_problems(served)]
        problems += cache_problems
        if not cache_problems:
            lines.append(
                f"models cache ({cache}): {_count(served)} models, both shapes hold; written "
                f"by client version {writer or 'unknown'}, fetched {when}"
            )
            lines.append(fallback_line(served))
        if writer != version:
            unobserved = (
                f"{cache} was written by client version {writer or 'unknown'}, not {version}; "
                f"run {version} once while logged in, then run this again"
            )
    lines += [f"FAIL {problem}" for problem in problems]
    if problems:
        return lines, 1
    if unobserved:
        return [*lines, f"UNOBSERVED the served shape for {version}: {unobserved}"], 3
    return [*lines, f"OBSERVED: both shapes hold in the catalog served to {version}"], 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Check the two reasoning-level shapes amicus reads from codex's model "
        "catalog, in the binary's bundled catalog and in the models cache (#822)."
    )
    parser.add_argument("--bin", required=True, type=Path, dest="binary")
    parser.add_argument(
        "--cache",
        type=Path,
        help="the models cache to read; default: $CODEX_HOME/models_cache.json, as amicus "
        "resolves it",
    )
    args = parser.parse_args(argv)
    lines, code = check(str(args.binary.absolute()), args.cache or default_cache())
    print("\n".join(lines))
    return code


if __name__ == "__main__":
    with contextlib.suppress(BrokenPipeError):
        sys.exit(main())
