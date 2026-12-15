"""Operator settings resolved from the AMICUS_* namespace (with removed-name tombstones)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from amicus.config import model_policy
from amicus.config.envspec import EnvConflictError, EnvNamespace, EnvVar, is_env_placeholder
from amicus.config.model_policy import ModelPolicy
from amicus.schemas.codes import BACKEND_IDS
from amicus.schemas.params import MAX_TIMEOUT_SECONDS, MIN_TIMEOUT_SECONDS

if TYPE_CHECKING:  # pragma: no cover
    from collections.abc import Mapping

PROFILE_DEFAULT: tuple[str, ...] = BACKEND_IDS
DEFAULT_TIMEOUT_SECONDS = 300
DEFAULT_MAX_INPUT_BYTES = 200_000
DEFAULT_JOB_TTL_SECONDS = 86_400
DEFAULT_JOB_MAX_SECONDS = 1_800
DEFAULT_JOB_MAX_COUNT = 50
DEFAULT_MAX_OUTPUT_BYTES = 10 * 1024 * 1024
DEFAULT_MAX_DELEGATE_DIFF_BYTES = 200_000
DEFAULT_GIT_TIMEOUT_SECONDS = 60
DEFAULT_LOG_LEVEL = "WARNING"
VALID_LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")
_TRUE = frozenset({"1", "true", "yes", "on"})

# The three siblings' prefixes. Not read since 0.4.0 (#176): each declaration below names
# its former sibling names as `removed` tombstones, so a name still set is reported and its
# value never used.
_RETIRED_PREFIXES = ("CODEX_IN_CLAUDE_", "MOONBRIDGE_", "CLAUDE_IN_CODEX_")
# Every environment namespace this server looks at: its own, read for values, and the
# retired ones, inspected only for a stale name. Anything that wants to give a spawned
# server a clean configuration strips exactly these.
ENV_PREFIXES: tuple[str, ...] = ("AMICUS_", *_RETIRED_PREFIXES)


def _retired(suffix: str, *prefixes: str) -> tuple[str, ...]:
    return tuple(f"{p}{suffix}" for p in (prefixes or _RETIRED_PREFIXES))


GLOBAL_ENV = EnvNamespace(
    prefix="AMICUS_",
    vars=(
        EnvVar(
            "AMICUS_BACKENDS",
            "Comma-separated enabled backends; unset, every in-tree backend is enabled. "
            "Names are case-sensitive.",
        ),
        EnvVar(
            "AMICUS_TIMEOUT_SECONDS",
            "Default sync deadline (10-600).",
            str(DEFAULT_TIMEOUT_SECONDS),
            removed=_retired("TIMEOUT_SECONDS"),
        ),
        EnvVar(
            "AMICUS_MAX_INPUT_BYTES",
            "Byte budget applied independently to the caller-input sum, to the gathered "
            "diff (truncated on excess, not rejected) and to the files a consult's or "
            "adversarial review's context_paths pack (rejected on excess).",
            str(DEFAULT_MAX_INPUT_BYTES),
            removed=_retired("MAX_INPUT_BYTES"),
        ),
        EnvVar(
            "AMICUS_JOB_TTL",
            "Seconds a terminal job record is retained.",
            str(DEFAULT_JOB_TTL_SECONDS),
            removed=_retired("JOB_TTL"),
        ),
        EnvVar(
            "AMICUS_JOB_MAX_SECONDS",
            "Background job wall-clock cap (60-7200).",
            str(DEFAULT_JOB_MAX_SECONDS),
            removed=_retired("JOB_MAX_SECONDS"),
        ),
        EnvVar(
            "AMICUS_JOB_MAX_COUNT",
            "Retained job records per workspace (1-1000).",
            str(DEFAULT_JOB_MAX_COUNT),
            removed=_retired("JOB_MAX_COUNT"),
        ),
        EnvVar(
            "AMICUS_MAX_OUTPUT_BYTES",
            "Byte ceiling for a backend process's captured stdout+stderr (head+tail kept).",
            str(DEFAULT_MAX_OUTPUT_BYTES),
            removed=_retired("MAX_OUTPUT_BYTES"),
        ),
        EnvVar(
            "AMICUS_MAX_DELEGATE_DIFF_BYTES",
            "Byte cap for the diff a delegate returns, inline or exported (diffstat stays whole); "
            "it also sets the longest line a patch may carry, 64 KiB to 4 MiB, and a file with a "
            "longer line is withheld whole and named in meta.omitted_paths.",
            str(DEFAULT_MAX_DELEGATE_DIFF_BYTES),
            removed=_retired("MAX_DELEGATE_DIFF_BYTES"),
        ),
        EnvVar(
            "AMICUS_GIT_TIMEOUT_SECONDS",
            "Per-git-command timeout for diff gathering and worktrees (1-3600).",
            str(DEFAULT_GIT_TIMEOUT_SECONDS),
            removed=_retired("GIT_TIMEOUT_SECONDS"),
        ),
        EnvVar(
            "AMICUS_STATE_DIR",
            "Absolute directory for job records; unset, it is `$XDG_CACHE_HOME/amicus/jobs`, "
            "or `~/.cache/amicus/jobs` when `XDG_CACHE_HOME` is not an absolute path. A "
            "delegate's private capture repository goes in a sibling named for it with "
            "`-capture` appended, such as `~/.cache/amicus/jobs-capture`. Keep both outside "
            "`/tmp` and `$TMPDIR`: codex's sandbox can write those, and a capture repository "
            "there is no longer out of the delegate's reach.",
        ),
        EnvVar(
            "AMICUS_LOG_LEVEL",
            "Diagnostic log level (stderr).",
            DEFAULT_LOG_LEVEL,
            removed=_retired("LOG_LEVEL", "CODEX_IN_CLAUDE_", "MOONBRIDGE_"),
        ),
        EnvVar(
            "AMICUS_LOG_FILE",
            "Optional file mirroring the stderr log.",
            None,
            removed=_retired("LOG_FILE", "CODEX_IN_CLAUDE_", "MOONBRIDGE_"),
        ),
        EnvVar(
            "AMICUS_TASKS", "`1` to register the paid sync tools with the tasks extension.", "0"
        ),
        EnvVar(
            "AMICUS_SERVE_SKILL",
            "`1` to serve the collaborating-with-amicus skill over the MCP skills extension; "
            "ignored under `--no-serve-skill`.",
            "0",
        ),
        EnvVar(
            "AMICUS_TASKS_BACKEND_URL",
            "Docket backend for the tasks extension (memory:// or redis://).",
            "memory://",
        ),
        EnvVar("AMICUS_HOST_NAME", "Override the host name used in prompt framing."),
        EnvVar(
            "AMICUS_ALLOW_CWD_WORKSPACE",
            "`1` to allow falling back to the server cwd (disclosed).",
            "0",
        ),
        EnvVar(
            "AMICUS_DENY_MODELS",
            "Comma-separated `backend:glob` model denylist (backend codex, claude, pi or `*`; "
            "case-insensitive; `*` crosses `/`). It checks the model selector amicus sends, "
            "not the model a CLI runs; a backend with rules refuses a call with no selector. "
            "Malformed, every paid tool and dry run refuses with model_policy_invalid; a value "
            "that is an unexpanded ${...} placeholder is refused as unexpanded_env_placeholder, "
            "like any other variable.",
        ),
    ),
)


@dataclass(frozen=True)
class Settings:
    enabled_backends: tuple[str, ...]
    timeout_seconds: int
    max_input_bytes: int
    job_ttl_seconds: int
    job_max_seconds: int
    job_max_count: int
    max_output_bytes: int
    max_delegate_diff_bytes: int
    git_timeout_seconds: int
    state_dir: Path
    log_level: str
    log_file: str | None
    tasks_enabled: bool
    tasks_backend_url: str
    serve_skill: bool
    host_name: str | None
    allow_cwd_workspace: bool
    model_policy: ModelPolicy
    # Set when AMICUS_DENY_MODELS is malformed: paid tools and dry runs fail closed on it.
    model_policy_error: str | None
    env_warnings: tuple[str, ...]
    config_errors: tuple[str, ...]
    placeholders: tuple[str, ...]
    # The subset of config_errors with no safe default: `server.main` refuses to start.
    fatal_errors: tuple[str, ...] = ()


def _bounded_int(
    name: str, value: str | None, default: int, lo: int, hi: int, warnings: list[str]
) -> int:
    if value is None:
        return default
    try:
        parsed = int(value)
    except ValueError:
        warnings.append(f"{name}={value!r} is not an integer; using {default}")
        return default
    return max(lo, min(hi, parsed))


def _profile(raw: str | None, errors: list[str], fatal: list[str]) -> tuple[str, ...]:
    if raw is None or not raw.strip():
        return PROFILE_DEFAULT
    out: list[str] = []
    saw_token = False
    for token in (t.strip() for t in raw.split(",")):
        if not token:
            continue
        saw_token = True
        if token not in BACKEND_IDS:
            errors.append(f"AMICUS_BACKENDS entry {token!r} is not an in-tree backend")
            continue
        if token not in out:
            out.append(token)
    if out or not saw_token:
        return tuple(out) or PROFILE_DEFAULT
    # Explicit and wrong is not the same as unset (#308): the all-backends default would
    # enable exactly what the operator tried to restrict, so nothing is enabled and the
    # server refuses to start, as it does for a relative AMICUS_STATE_DIR.
    problem = (
        "AMICUS_BACKENDS names no in-tree backend (the names are codex, claude and pi, "
        "case-sensitive); amicus will not start with every backend enabled in its place"
    )
    errors.append(problem)
    fatal.append(problem)
    return ()


def settings(environ: Mapping[str, str] | None = None) -> Settings:
    """Resolve every setting once. Never raises on a malformed or conflicting setting:
    those ride `env_warnings`, `config_errors` and `placeholders` so `amicus_backends` can
    report them. A home directory that cannot be resolved is not that kind of problem and
    does raise (`Path.home`/`expanduser`, RuntimeError), as a startup failure (#147)."""
    report = GLOBAL_ENV.report(environ)
    warnings = list(report.warnings)
    errors = list(report.errors)
    env = os.environ if environ is None else environ

    def get(name: str) -> str | None:
        try:
            return GLOBAL_ENV.resolve(name, environ).value
        except EnvConflictError:
            # Already recorded by report(); fall back to the amicus name (unless it's an
            # unexpanded placeholder, already recorded in report.placeholders) or the default.
            own = env.get(name)
            if is_env_placeholder(own):
                own = None
            return own if own is not None else GLOBAL_ENV.var(name).default

    # A relative directory would name one place to the server and another to a job worker,
    # which runs with cwd=<job_dir>, so it is refused rather than anchored (#173). It is
    # fatal, not defaulted: the operator chose where whole answers are kept, and the default
    # is somewhere they did not choose. The value is operator-controlled and unbounded, so
    # the error names the variable only.
    fatal: list[str] = []
    state_dir = None
    state_raw = get("AMICUS_STATE_DIR")
    if state_raw:
        candidate = Path(state_raw).expanduser()
        if candidate.is_absolute():
            state_dir = candidate
        else:
            fatal.append(
                "AMICUS_STATE_DIR must be an absolute path (or start with ~); amicus will "
                "not start with a relative one, and will not fall back to the default"
            )
            errors.extend(fatal)
    if state_dir is None:
        # XDG Base Directory: a $XDG_CACHE_HOME that is not absolute AS WRITTEN is invalid
        # and must be ignored, so it is tested before, and instead of, any ~ expansion.
        base = Path(env.get("XDG_CACHE_HOME") or "")
        cache = base if base.is_absolute() else Path.home() / ".cache"
        state_dir = cache / "amicus" / "jobs"
    parsed_policy = model_policy.parse(get("AMICUS_DENY_MODELS"))
    policy_error = parsed_policy if isinstance(parsed_policy, str) else None
    if policy_error is not None:
        errors.append(policy_error)
    level = (get("AMICUS_LOG_LEVEL") or DEFAULT_LOG_LEVEL).strip().upper()
    return Settings(
        enabled_backends=_profile(get("AMICUS_BACKENDS"), errors, fatal),
        timeout_seconds=_bounded_int(
            "AMICUS_TIMEOUT_SECONDS",
            get("AMICUS_TIMEOUT_SECONDS"),
            DEFAULT_TIMEOUT_SECONDS,
            MIN_TIMEOUT_SECONDS,
            MAX_TIMEOUT_SECONDS,
            warnings,
        ),
        max_input_bytes=_bounded_int(
            "AMICUS_MAX_INPUT_BYTES",
            get("AMICUS_MAX_INPUT_BYTES"),
            DEFAULT_MAX_INPUT_BYTES,
            1_000,
            10**9,
            warnings,
        ),
        job_ttl_seconds=_bounded_int(
            "AMICUS_JOB_TTL", get("AMICUS_JOB_TTL"), DEFAULT_JOB_TTL_SECONDS, 60, 10**9, warnings
        ),
        job_max_seconds=_bounded_int(
            "AMICUS_JOB_MAX_SECONDS",
            get("AMICUS_JOB_MAX_SECONDS"),
            DEFAULT_JOB_MAX_SECONDS,
            60,
            7_200,
            warnings,
        ),
        job_max_count=_bounded_int(
            "AMICUS_JOB_MAX_COUNT",
            get("AMICUS_JOB_MAX_COUNT"),
            DEFAULT_JOB_MAX_COUNT,
            1,
            1_000,
            warnings,
        ),
        max_output_bytes=_bounded_int(
            "AMICUS_MAX_OUTPUT_BYTES",
            get("AMICUS_MAX_OUTPUT_BYTES"),
            DEFAULT_MAX_OUTPUT_BYTES,
            65_536,
            10**10,
            warnings,
        ),
        max_delegate_diff_bytes=_bounded_int(
            "AMICUS_MAX_DELEGATE_DIFF_BYTES",
            get("AMICUS_MAX_DELEGATE_DIFF_BYTES"),
            DEFAULT_MAX_DELEGATE_DIFF_BYTES,
            1_000,
            10**9,
            warnings,
        ),
        git_timeout_seconds=_bounded_int(
            "AMICUS_GIT_TIMEOUT_SECONDS",
            get("AMICUS_GIT_TIMEOUT_SECONDS"),
            DEFAULT_GIT_TIMEOUT_SECONDS,
            1,
            3_600,
            warnings,
        ),
        state_dir=state_dir,
        log_level=level if level in VALID_LOG_LEVELS else DEFAULT_LOG_LEVEL,
        log_file=get("AMICUS_LOG_FILE") or None,
        tasks_enabled=(get("AMICUS_TASKS") or "0").strip().lower() in _TRUE,
        tasks_backend_url=get("AMICUS_TASKS_BACKEND_URL") or "memory://",
        serve_skill=(get("AMICUS_SERVE_SKILL") or "0").strip().lower() in _TRUE,
        host_name=get("AMICUS_HOST_NAME") or None,
        allow_cwd_workspace=(get("AMICUS_ALLOW_CWD_WORKSPACE") or "0").strip().lower() in _TRUE,
        model_policy=parsed_policy if isinstance(parsed_policy, ModelPolicy) else ModelPolicy(),
        model_policy_error=policy_error,
        env_warnings=tuple(warnings),
        config_errors=tuple(errors),
        fatal_errors=tuple(fatal),
        placeholders=tuple(report.placeholders),
    )
