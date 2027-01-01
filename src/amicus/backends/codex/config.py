"""Codex-side configuration: the AMICUS_CODEX_* namespace (CODEX_IN_CLAUDE_ names retired in 0.4.0),
the resolved CodexConfig, the operator extra-args allowlist, and the argv policy helpers
(sandbox by kind, isolation flags, effort shape). Ported from codex-in-claude `config.py`."""

from __future__ import annotations

import os
import re
import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from amicus.backends.codex import contract
from amicus.config.envspec import EnvConflictError, EnvNamespace, EnvVar, is_env_placeholder
from amicus.schemas.params import reasoning_effort_shape_error  # noqa: F401
from amicus.sdk.core import redaction

if TYPE_CHECKING:  # pragma: no cover
    from collections.abc import Mapping

PREFIX = "AMICUS_CODEX_"
_RETIRED = "CODEX_IN_CLAUDE_"  # not read; tombstones only (#176)

ENV = EnvNamespace(
    prefix=PREFIX,
    vars=(
        EnvVar(
            f"{PREFIX}BIN",
            "Absolute path to the codex executable; used exactly as given.",
            None,
            removed=(f"{_RETIRED}CODEX_BIN",),
        ),
        EnvVar(
            f"{PREFIX}EXTRA_ARGS",
            "Operator-only extra global codex options (-c/--config, -p/--profile, "
            "--enable/--disable, and --service-tier, --verbosity, --reasoning-summary, which "
            "need codex 0.180+) added to every paid run; allowlisted, never echoed. An invalid "
            "value refuses every codex run.",
            None,
            removed=(f"{_RETIRED}EXTRA_ARGS",),
        ),
        EnvVar(
            f"{PREFIX}MODEL",
            "Default model slug when a call omits `model`.",
            None,
            removed=(f"{_RETIRED}MODEL",),
        ),
        EnvVar(
            f"{PREFIX}REASONING_EFFORT",
            "Default reasoning effort when a call omits `reasoning_effort`.",
            None,
            removed=(f"{_RETIRED}REASONING_EFFORT",),
        ),
        EnvVar(
            f"{PREFIX}ISOLATION",
            "Default backend_options.isolation: inherit | ignore-config | ignore-rules.",
            "inherit",
            removed=(f"{_RETIRED}ISOLATION",),
        ),
        EnvVar(
            f"{PREFIX}SUPPORTED_VERSIONS",
            "Comma-separated codex major.minor versions treated as supported (advisory).",
            None,
            removed=(f"{_RETIRED}SUPPORTED_VERSIONS",),
        ),
    ),
)

CODEX_HOME_VAR = "CODEX_HOME"
CODEX_HOME_NOT_ABSOLUTE = (
    f"{CODEX_HOME_VAR} is set, but it is not an absolute path as written. codex resolves a "
    "relative value against each run's working directory (the workspace, or a delegate's "
    "throwaway worktree) and does not expand a leading `~`, so it would not name the home "
    "amicus reads and probes. Set it to an absolute path, or unset it."
)

VALID_ISOLATIONS = ("inherit", "ignore-config", "ignore-rules")
DEFAULT_ISOLATION = "inherit"

_KIND_SANDBOX = {
    "consult": contract.SANDBOX_READ_ONLY,
    "review_changes": contract.SANDBOX_READ_ONLY,
    "adversarial_review": contract.SANDBOX_READ_ONLY,
    "delegate": contract.SANDBOX_WORKSPACE_WRITE,
}


def sandbox_for_kind(kind: str) -> str:
    return _KIND_SANDBOX.get(kind, contract.SANDBOX_READ_ONLY)


def isolation_flags(isolation: str) -> list[str]:
    if isolation == "inherit":
        return []
    if isolation == "ignore-config":
        return ["--ignore-user-config"]
    if isolation == "ignore-rules":
        return ["--ignore-user-config", "--ignore-rules"]
    raise ValueError(f"unsupported isolation: {isolation}")


# --- Operator extra args (allowlist, never arbitrary argv) ------------------------------------
_EXTRA_CONFIG_FLAGS = ("-c", "--config")
_EXTRA_PROFILE_FLAGS = ("-p", "--profile")
_EXTRA_FEATURE_FLAGS = ("--enable", "--disable")
# Flags codex 0.180 gave to settings that were `-c` keys until then, each with the key it
# replaces (#806). Only the three that change cost or output shape and touch no guarantee:
# `--effort` is amicus's own (the key is reserved below), `--approvals-reviewer` is moot under
# the approval pin, and `--web-search`, the memory flags and `--subagents` are not admitted.
# A codex older than 0.180 refuses each as `unexpected argument '<flag>' found`, which is
# reported as `extra_args_rejected` naming the flag: amicus neither drops nor translates an
# operator's setting. codex refuses a flag given twice, and amicus refuses that first, along
# with a flag beside the key it replaces, where which one wins is codex's business.
_EXTRA_SETTING_FLAGS: dict[str, str] = {
    "--service-tier": "service_tier",
    "--verbosity": "model_verbosity",
    "--reasoning-summary": "model_reasoning_summary",
}
EXTRA_SETTING_FLAGS_MIN_VERSION = "0.180"
# Flags for what amicus itself sets and reports in `meta`: the env var and parameter to use.
_RESERVED_META_FLAGS: dict[str, tuple[str, str, str]] = {
    "--model": ("meta.model", f"{PREFIX}MODEL", "model"),
    "-m": ("meta.model", f"{PREFIX}MODEL", "model"),
    "--effort": ("meta.reasoning_effort", f"{PREFIX}REASONING_EFFORT", "reasoning_effort"),
}
_PLUGIN_OWNED_FEATURES = frozenset(contract.MODEL_RUN_DISABLED_FEATURES)
_PLUGIN_OWNED_FEATURE_REASONS: dict[str, str] = {
    contract.REMOTE_PLUGIN_FEATURE: (
        "amicus disables the remote_plugin connectors as a security guarantee; "
        "an operator override cannot re-enable them"
    ),
    contract.SLEEP_TOOL_FEATURE: (
        "amicus disables the sleep_tool feature on every model-bearing run so a native "
        "sleep (up to 12h) cannot burn the run's budget into a timeout; an operator "
        "override cannot re-enable it"
    ),
    contract.GOALS_FEATURE: (
        "amicus disables codex's goals feature on every model-bearing run so an active goal "
        "cannot schedule continuation turns amicus neither asked for nor accounts for; an "
        "operator override cannot re-enable it"
    ),
    contract.MEMORIES_FEATURE: (
        "amicus disables codex's memories feature on every model-bearing run to keep "
        "saved memories from earlier sessions out of it; an operator override "
        "cannot re-enable the feature"
    ),
    contract.MEMORY_TOOL_FEATURE: (
        "amicus disables codex's memories feature, under this legacy name too, on every "
        "model-bearing run to keep saved memories from earlier sessions out of it; "
        "an operator override cannot re-enable the feature"
    ),
}
_FEATURES_NAMESPACE = "features"
_DENIED_CONFIG_KEY_ROOTS = frozenset({"sandbox", "approval_policy", "shell_environment_policy"})
_DENIED_INSTRUCTION_CONFIG_KEYS = frozenset(
    {
        "developer_instructions",
        "model_instructions_file",
        "experimental_instructions_file",
        "instructions",
        "model_catalog_json",
    }
)
_RESERVED_META_CONFIG_KEYS: dict[str, tuple[str, str, str]] = {
    "model": ("meta.model", f"{PREFIX}MODEL", "model"),
    contract.MODEL_REASONING_EFFORT_CONFIG_KEY: (
        "meta.reasoning_effort",
        f"{PREFIX}REASONING_EFFORT",
        "reasoning_effort",
    ),
}


@dataclass(frozen=True)
class ExtraArgs:
    """Parsed AMICUS_CODEX_EXTRA_ARGS. `tokens` is the validated argv to inject (may carry
    secret `-c` VALUES — never echo it). `descriptors` are RAW identifiers (flag names, config
    KEYS, profile/feature NAMES) matched against a codex rejection; sanitize at emission.
    `tokens` is always flag/value pairs, whichever form the operator wrote. A setting flag's
    VALUE is never a descriptor: only its flag name is."""

    tokens: tuple[str, ...] = ()
    descriptors: tuple[str, ...] = ()
    config_keys: tuple[str, ...] = ()
    profile_names: tuple[str, ...] = ()
    setting_flags: tuple[str, ...] = ()
    option_count: int = 0
    configured: bool = False
    error: str | None = None

    @property
    def valid(self) -> bool:
        return self.error is None

    def owns_config_key(self, key: str, *, ancestors: bool = False) -> bool:
        """True when `key` is an operator `-c` key or a descendant of one.

        With `ancestors`, also when `key` is a dot-boundary ancestor of one: under
        `--strict-config` codex names only the first unknown segment of a dotted override
        key, so `-c a.b.c=1` can be reported as `a` or `a.b` (#722)."""
        if not (self.configured and self.valid):
            return False
        target = _normalize_config_key(key)
        for own in self.config_keys:
            own_n = _normalize_config_key(own)
            if target == own_n or target.startswith(own_n + "."):
                return True
            if ancestors and own_n.startswith(target + "."):
                return True
        return False

    def setting_values(self) -> tuple[str, ...]:
        """The operator's VALUES for the setting flags, longest first: free text amicus
        passes on and must not repeat (#806)."""
        pairs = zip(self.tokens[::2], self.tokens[1::2], strict=True)
        values = {value for flag, value in pairs if flag in self.setting_flags}
        # As written and trimmed: a diagnostic may quote either.
        values |= {value.strip() for value in values}
        return tuple(sorted(values, key=len, reverse=True))

    def profile_for_file(self, path: str | None) -> str | None:
        """The operator profile whose file `path` names, else None."""
        if not (self.configured and self.valid) or not path:
            return None
        base = Path(path.strip()).name
        return next((n for n in self.profile_names if base == f"{n}.config.toml"), None)

    def owns_profile_file(self, path: str | None) -> bool:
        return self.profile_for_file(path) is not None


def _safe_token(token: str) -> str:
    return redaction.sanitize_echo(token)[:60]


def _normalize_config_key(key: str) -> str:
    return ".".join(seg.strip().strip("\"'").strip().lower() for seg in key.split("."))


def _flag_kind(flag: str) -> str | None:
    if flag in _EXTRA_CONFIG_FLAGS:
        return "config"
    if flag in _EXTRA_PROFILE_FLAGS:
        return "profile"
    if flag in _EXTRA_FEATURE_FLAGS:
        return "feature"
    if flag in _EXTRA_SETTING_FLAGS:
        return "setting"
    return None


def _plugin_owned_feature_for_key(normalized: str) -> str | None:
    for feature in contract.MODEL_RUN_DISABLED_FEATURES:
        owned = f"{_FEATURES_NAMESPACE}.{feature}"
        if normalized == owned or normalized.startswith(f"{owned}."):
            return feature
    return None


def _config_key_denial(normalized: str, key: str) -> str | None:
    root = normalized.split(".", 1)[0]
    shown = _safe_token(key.strip())
    if any(root == d or root.startswith(f"{d}_") for d in _DENIED_CONFIG_KEY_ROOTS):
        return (
            f"config key '{shown}' is refused: it could weaken the sandbox / network / "
            "approval / host-env-isolation guarantees amicus advertises"
        )
    if normalized == _FEATURES_NAMESPACE:
        owned = ", ".join(contract.MODEL_RUN_DISABLED_FEATURES)
        return (
            f"config key '{shown}' is refused: the bare features table can reach the "
            f"plugin-owned features ({owned}) amicus forces off on every model-bearing "
            "run; set another feature by its own dotted key instead"
        )
    owned_feature = _plugin_owned_feature_for_key(normalized)
    if owned_feature is not None:
        return f"config key '{shown}' is refused: {_PLUGIN_OWNED_FEATURE_REASONS[owned_feature]}"
    if normalized == contract.WEB_SEARCH_CONFIG_KEY or normalized.startswith(
        f"{contract.WEB_SEARCH_CONFIG_KEY}."
    ):
        return (
            f"config key '{shown}' is refused: amicus sets codex's built-in web search to "
            "disabled on every model-bearing run; an operator override cannot change it"
        )
    if normalized == "developer_instructions":
        return (
            f"config key '{shown}' is refused: a raw override would place operator prose "
            "above the server's framing with no record in the result envelope; use the "
            "instructions_append parameter instead"
        )
    if normalized in _DENIED_INSTRUCTION_CONFIG_KEYS:
        return (
            f"config key '{shown}' is refused: it could replace or redefine model "
            "instructions wholesale (or is reserved for that)"
        )
    reserved = _RESERVED_META_CONFIG_KEYS.get(normalized)
    if reserved is not None:
        meta_field, env_var, param = reserved
        return (
            f"config key '{shown}' is reserved — it would contradict the provenance reported "
            f"in result envelopes ({meta_field}); set {env_var} or the per-call {param} "
            "parameter instead"
        )
    return None


def _unsupported_argument(tok: str) -> str:
    # By the text before `=`: only a `--flag=value` is split upstream, so `-m=x` arrives whole.
    name = tok.split("=", 1)[0]
    reserved = _RESERVED_META_FLAGS.get(name)
    if reserved is not None:
        meta_field, env_var, param = reserved
        return (
            f"{name} is reserved — it would contradict the provenance reported in result "
            f"envelopes ({meta_field}); set {env_var} or the per-call {param} parameter instead"
        )
    # Never a value: text with no leading `-` is usually one an unquoted space cut loose, and
    # a short flag can have its value attached. The refusal reaches callers (#811).
    if not name.startswith("-"):
        return "unsupported argument that is not a flag (withheld; check the quoting)"
    if not name.startswith("--"):
        name = name[:2]
    # Nor the text after `=`: an attached value is the operator's, and may be secret.
    return f"unsupported argument: {_safe_token(name)}"


def _setting_flag_refusal(flag: str, value: str, seen: list[str]) -> str | None:
    if not value.strip():
        return f"{flag} requires a non-empty value"
    if any(ord(ch) < 0x20 or 0x7F <= ord(ch) <= 0x9F for ch in value):
        # codex quotes a value it refuses, and that diagnostic is read line by line: a
        # value with a line break in it could not be told from the lines around it.
        return f"{flag} value contains a control character"
    if flag in seen:
        return f"{flag} is given more than once, which codex refuses"
    return None


def _setting_flag_conflict(
    setting_flags: tuple[str, ...], config_keys: tuple[str, ...]
) -> str | None:
    """A setting flag beside the `-c` key it replaces: which one codex honours is its own
    business, so the operator keeps one."""
    normalized = {_normalize_config_key(key) for key in config_keys}
    for flag in setting_flags:
        key = _EXTRA_SETTING_FLAGS[flag]
        if key in normalized:
            return f"{flag} and the config key '{key}' it replaces are both set; keep one"
    return None


def parse_extra_args(raw: str) -> ExtraArgs:
    """Tokenize + allowlist-validate a non-blank extra-args value. Never raises."""
    parsed = _parse_extra_arg_tokens(raw)
    conflict = _setting_flag_conflict(parsed.setting_flags, parsed.config_keys)
    if conflict is not None:
        return ExtraArgs(configured=True, error=conflict)
    return parsed


def _parse_extra_arg_tokens(raw: str) -> ExtraArgs:
    try:
        toks = shlex.split(raw)
    except ValueError:
        return ExtraArgs(configured=True, error="could not tokenize (unbalanced quotes?)")
    tokens: list[str] = []
    descriptors: list[str] = []
    config_keys: list[str] = []
    profile_names: list[str] = []
    setting_flags: list[str] = []
    count = 0
    i = 0
    while i < len(toks):
        tok = toks[i]
        attached = tok.startswith("--") and "=" in tok
        if attached:
            flag, value = tok.split("=", 1)
        else:
            flag = tok
        kind = _flag_kind(flag)
        if kind is None:
            return ExtraArgs(configured=True, error=_unsupported_argument(tok))
        if not attached:
            if i + 1 >= len(toks):
                return ExtraArgs(configured=True, error=f"{flag} requires a value")
            value = toks[i + 1]
            i += 1
        if value.startswith("-"):
            return ExtraArgs(configured=True, error=f"{flag} value looks like a flag")
        if kind == "config":
            if "=" not in value:
                return ExtraArgs(configured=True, error=f"{flag} expects KEY=VALUE")
            key = value.split("=", 1)[0]
            if not key.strip():
                return ExtraArgs(configured=True, error=f"{flag} has an empty config key")
            denial = _config_key_denial(_normalize_config_key(key), key)
            if denial is not None:
                return ExtraArgs(configured=True, error=denial)
            tokens += [flag, value]
            descriptors += [flag, key]
            config_keys.append(key)
        elif kind == "setting":
            refusal = _setting_flag_refusal(flag, value, setting_flags)
            if refusal is not None:
                return ExtraArgs(configured=True, error=refusal)
            tokens += [flag, value]
            descriptors.append(flag)
            setting_flags.append(flag)
        else:
            if not value:
                return ExtraArgs(configured=True, error=f"{flag} requires a non-empty value")
            if kind == "feature" and value.strip().lower() in _PLUGIN_OWNED_FEATURES:
                reason = _PLUGIN_OWNED_FEATURE_REASONS[value.strip().lower()]
                return ExtraArgs(
                    configured=True,
                    error=(
                        f"feature '{_safe_token(value.strip())}' is managed by amicus and "
                        f"cannot be set via {PREFIX}EXTRA_ARGS (enable or disable): {reason}"
                    ),
                )
            tokens += [flag, value]
            descriptors += [flag, value]
            if kind == "profile":
                profile_names.append(value)
        count += 1
        i += 1
    return ExtraArgs(
        tokens=tuple(tokens),
        setting_flags=tuple(setting_flags),
        descriptors=tuple(dict.fromkeys(descriptors)),
        config_keys=tuple(dict.fromkeys(config_keys)),
        profile_names=tuple(dict.fromkeys(profile_names)),
        option_count=count,
        configured=True,
    )


# --- The resolved config ----------------------------------------------------------------------
@dataclass(frozen=True)
class CodexConfig:
    bin_override: str | None
    extra_args: ExtraArgs
    model: str | None
    reasoning_effort: str | None
    isolation: str
    supported_versions: frozenset[tuple[int, int]]
    warnings: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()
    home_error: str | None = None


def codex_home_error(environ: Mapping[str, str] | None = None) -> str | None:
    """Why $CODEX_HOME is unusable, or None. codex's own variable: a relative value (or a
    literal `~`, which codex does not expand) names a different directory to the server, a
    job worker and each codex run, so it is refused rather than resolved (#193). An empty
    value is unset, as it is to codex. The message never echoes the value."""
    raw = (os.environ if environ is None else environ).get(CODEX_HOME_VAR)
    if raw and not Path(raw).is_absolute():
        return CODEX_HOME_NOT_ABSOLUTE
    return None


def _parse_supported_versions(raw: str | None) -> frozenset[tuple[int, int]]:
    if not raw:
        return contract.SUPPORTED_VERSIONS
    parsed: set[tuple[int, int]] = set()
    for part in raw.split(","):
        bits = part.strip().split(".")
        if len(bits) < 2:
            continue
        try:
            parsed.add((int(bits[0]), int(bits[1])))
        except ValueError:
            return contract.SUPPORTED_VERSIONS
    return frozenset(parsed) or contract.SUPPORTED_VERSIONS


def load_config(environ: Mapping[str, str] | None = None) -> CodexConfig:
    """Resolve every AMICUS_CODEX_* setting once. Never raises: conflicts and bad values ride
    `warnings`/`errors` so amicus_backends can report them."""
    report = ENV.report(environ)
    warnings = list(report.warnings)
    errors = list(report.errors)

    def get(name: str) -> str | None:
        try:
            return ENV.resolve(name, environ).value
        except EnvConflictError:
            import os  # noqa: PLC0415

            env = os.environ if environ is None else environ
            own = env.get(name)
            if is_env_placeholder(own):
                own = None
            return own if own is not None else ENV.var(name).default

    isolation = get(f"{PREFIX}ISOLATION") or DEFAULT_ISOLATION
    if isolation not in VALID_ISOLATIONS:
        warnings.append(
            f"{PREFIX}ISOLATION={isolation!r} is not one of {', '.join(VALID_ISOLATIONS)}; "
            f"using {DEFAULT_ISOLATION}"
        )
        isolation = DEFAULT_ISOLATION
    raw_extra = get(f"{PREFIX}EXTRA_ARGS")
    extra = parse_extra_args(raw_extra) if raw_extra and raw_extra.strip() else ExtraArgs()
    return CodexConfig(
        bin_override=get(f"{PREFIX}BIN") or None,
        extra_args=extra,
        model=get(f"{PREFIX}MODEL") or None,
        reasoning_effort=get(f"{PREFIX}REASONING_EFFORT") or None,
        isolation=isolation,
        supported_versions=_parse_supported_versions(get(f"{PREFIX}SUPPORTED_VERSIONS")),
        warnings=tuple(warnings),
        errors=tuple(errors),
        home_error=codex_home_error(environ),
    )


def parse_version(version: str | None) -> tuple[int, int] | None:
    if not version:
        return None
    match = re.search(r"(\d+)\.(\d+)\.\d+", version)
    if not match:
        return None
    return int(match.group(1)), int(match.group(2))


def version_supported(version: str | None, config: CodexConfig) -> bool | None:
    parsed = parse_version(version)
    if parsed is None:
        return None
    return parsed in config.supported_versions
