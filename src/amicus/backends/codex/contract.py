"""Single source of truth for the external `codex` CLI contract (ported from
codex-in-claude `cli_contract.py`).
See docs/CODEX-CLI-VERSIONS.md for the checks performed on each CLI version.

Every assumption amicus makes about the `codex` CLI — subcommands, flags, sandbox values,
config keys it pins, the event/result extraction surface, and the stderr phrasings that
mean the contract drifted — lives here so an upstream change is centralized and testable.
The app-server surface (session transfer, quota reads) is deliberately not ported: amicus
defers Codex `transfer`.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Literal

from amicus.sdk.backend import contract as _pc
from amicus.sdk.core import redaction

CODEX_BIN = "codex"

# `exec` runs Codex headlessly; if it disappears upstream a run must fail loudly.
EXEC_SUBCOMMAND = ("exec",)
# Tells `codex exec` to read the prompt from stdin (keeps context/diffs off argv).
STDIN_PROMPT = "-"

# Free probes (no model call).
VERSION_ARGS = ("--version",)
LOGIN_STATUS_ARGS = ("login", "status")
EXEC_HELP_ARGS = ("exec", "--help")

# --- Sandbox modes (security boundary) ---------------------------------------------
# read-only is the consult/review posture; workspace-write is delegate's, confined to a
# throwaway worktree. amicus NEVER sends danger-full-access, --dangerously-bypass-*, or
# --approve-for-me (which would let a read-only run acquire write capability).
SANDBOX_READ_ONLY = "read-only"
SANDBOX_WORKSPACE_WRITE = "workspace-write"
SANDBOX_DANGER_FULL = "danger-full-access"
VALID_SANDBOXES = (SANDBOX_READ_ONLY, SANDBOX_WORKSPACE_WRITE, SANDBOX_DANGER_FULL)

# --- Features forced off on every model-bearing run --------------------------------
# remote_plugin (codex 0.143+ default-on third-party connectors: a network side-effect
# channel outside the sandbox); sleep_tool (0.152+, a native sleep of up to 12h that can
# burn a run's budget into `timeout`; 0.154.0's gpt-6-astra advertises `clock`, so its default
# exec path offers `clock.sleep`); and goals (#222: `stable` on 0.152.0, 0.153.4, 0.154.0,
# 0.155.1, 0.156.1, 0.157.0, 0.157.1 through 0.167.0, 0.169.0, 0.171.0, 0.172.0, 0.174.0,
# 0.177.4, 0.179.0 and 0.180.0, and
# 0.156.1 onward also offers its create/get/update_goal tools to gpt-5.5).
# Under the `--ephemeral` amicus always sends, create_goal is refused ("Goal tools require a
# persistent thread"); on a persistent thread an active goal can make exec send a "continue
# working toward the active thread goal" request after the final answer, a turn its JSONL
# never reports. Disabling goals removes the tools instead of relying on that refusal.
# memories (#805): `stable` and off by default on 0.152.0, 0.179.0 and 0.180.0, so a run read
# saved memories only where the user's config enabled the feature, which `isolation: inherit`
# lets through. With it enabled and a marker in `$CODEX_HOME/memories/memory_summary.md`, the
# request a run on amicus's argv sent carried the marker on all three, in both sandboxes;
# with `--disable memories` it did not, and no version warns about that flag (a loopback
# fake Responses server, logged out, 2026-12-25). 0.180's `--no-read-memories` does the same
# on that release alone, so the feature is disabled instead and nothing is version-gated.
# `memory_tool` is codex's legacy alias for the same feature (`features/src/legacy.rs` at
# rust-v0.180.0) and is applied after it: with `memory_tool = true` in the user's config, or
# `--enable memory_tool` from the operator, the marker was back in the request on all three
# releases despite `--disable memories`. `--disable memory_tool` beside it removed the marker
# against the alias, the feature, both with `memories.use_memories = true`, and an operator's
# `--enable memory_tool` or `-c features.memory_tool=true` after it (same probe, same day).
# `features list` does not show an alias, so a consumer that asks what a binary supports
# reads FEATURE_ALIASES. Neither disable reaches a layer codex ranks above the command line
# (`config/src/loader/README.md`, `core/src/config/managed_features.rs` at rust-v0.180.0).
# Observed in a container as root on 0.152.0, 0.171.0, 0.179.0 and 0.180.0 (same fake server,
# 2026-12-26, #812): `[features] memories = true` or `memory_tool = true` in
# /etc/codex/requirements.toml brought the marker back, and so did `memory_tool = true` in a
# legacy /etc/codex/managed_config.toml, where `memories = true` alone did not. amicus reads
# the requirements before a run and refuses the first case, and the resolved-feature probe
# below refuses both (#812, #815).
# `--disable X` == `-c features.X=false`, wins over any `--enable` in either order, and an
# unknown feature name fails loud as `Error: Unknown feature flag` (classified
# cli_contract_changed). One `--disable` per entry, in this order, emitted before operator
# extra args; the config denylist derives from the same tuple.
DISABLE_FEATURE_FLAG = "--disable"
REMOTE_PLUGIN_FEATURE = "remote_plugin"
SLEEP_TOOL_FEATURE = "sleep_tool"
GOALS_FEATURE = "goals"
MEMORIES_FEATURE = "memories"
MEMORY_TOOL_FEATURE = "memory_tool"
MODEL_RUN_DISABLED_FEATURES: tuple[str, ...] = (
    REMOTE_PLUGIN_FEATURE,
    SLEEP_TOOL_FEATURE,
    GOALS_FEATURE,
    MEMORIES_FEATURE,
    MEMORY_TOOL_FEATURE,
)
# A legacy name codex accepts for another feature: absent from `features list`, accepted by
# `--disable`, and it fails loud as an unknown feature flag if a release retires it.
FEATURE_ALIASES: dict[str, str] = {MEMORY_TOOL_FEATURE: MEMORIES_FEATURE}

# --- Implicit Codex context (disclosed on every egress carrier) ---------------------
SKILLS_DISCOVERY_FACT = (
    "Codex auto-loads the resolved workspace's AGENTS.md and, in a repository, ancestor "
    "AGENTS.md files through its root, plus a user-global $CODEX_HOME/AGENTS.override.md, "
    "else $CODEX_HOME/AGENTS.md; it discovers skills in the workspace's .agents/skills/ "
    "and user-global "
    "$CODEX_HOME/skills/ (default ~/.codex/skills/), reachable from outside the workspace."
)
SKILLS_ISOLATION_NOTE = "The isolation option does not suppress any of it."
SKILL_BODY_FACT = (
    "A skill's name and description arrive up front; selecting one makes the model read "
    "its body, which can reach OpenAI even if your inputs never mention it."
)
SKILLS_DISCOVERY_FACT_FULL = f"{SKILLS_DISCOVERY_FACT} {SKILLS_ISOLATION_NOTE}"
# Neither probe takes --profile or --ignore-user-config, and `codex exec` bootstraps its
# cloud policy with both (`exec/src/lib.rs` at rust-v0.180.0). Read from source, not observed.
# Both isolations that skip the user's config send --ignore-user-config (config.isolation_flags).
REQUIREMENTS_PROBE_CONFIG_GAP = (
    "on a run with isolation ignore-config or ignore-rules, or an operator profile, Codex "
    "can pick its cloud policy by login settings the check did not read"
)
MEMORIES_FACT = (
    "amicus disables Codex's memories feature on every run, over your Codex config and "
    "AMICUS_CODEX_EXTRA_ARGS, so that saved memories are not loaded; the memory files stay "
    "readable like any other file. A layer Codex ranks above the command line (an "
    "administrator's requirements.toml, MDM or cloud policy, or a legacy "
    "managed_config.toml) can turn the feature back on, so before each run amicus reads the "
    "feature state Codex resolves with the disables applied, and on codex 0.170 and later "
    "the composed requirements too, and refuses the run, pre-spend, when memories is left "
    f"on. One gap remains: {REQUIREMENTS_PROBE_CONFIG_GAP}. The check was observed against "
    "the file forms of both layers, not their MDM or cloud forms."
)
IMPLICIT_CONTEXT_DISCLOSURE = f"{SKILLS_DISCOVERY_FACT_FULL} {SKILL_BODY_FACT} {MEMORIES_FACT}"

# --- The other features disabled on every run (#815) ------------------------------------
DISABLED_FEATURES_FACT = (
    "amicus also disables Codex's remote_plugin connectors, its sleep tool and its goal "
    "tools on every run, over your Codex config and AMICUS_CODEX_EXTRA_ARGS. The same "
    "managed layers can turn each back on. The check that reads Codex's resolved feature "
    "state refuses the run, pre-spend, when remote_plugin is left on, under the gap and "
    "the limit named for memories. It does not refuse for sleep_tool or goals: where an "
    "administrator turns either on, Codex can offer that tool, to a model it offers it to "
    "at all, despite the disable, and amicus does not report it on the run."
)

# --- Built-in web search (pinned off, #805) ---------------------------------------------
WEB_SEARCH_FACT = (
    "amicus sets Codex's built-in web search to disabled on every run, over your Codex "
    "config and AMICUS_CODEX_EXTRA_ARGS; that covers the built-in search tool only. A "
    "legacy managed_config.toml or MDM layer, which Codex ranks above the command line, "
    "can set another search mode, which amicus does not detect."
)

# --- Read scope: the sandbox bounds writes, not reads ------------------------------
READ_SCOPE_FACT = (
    "Codex can read files outside the workspace — up to everything the OS user running it "
    "can read — and send them to OpenAI. The sandbox bounds writes, not reads, so no "
    "choice of workspace is a read boundary."
)

# --- workspace-write write scope ----------------------------------------------------
WORKSPACE_WRITE_SCOPE_FACT = (
    "The worktree does not bound Codex's writes: codex's workspace-write sandbox also "
    "lets commands write the OS temp roots (/tmp and $TMPDIR) by default."
)

# --- Strict config validation ----------------------------------------------------------
# `--strict-config` turns codex's silent tolerance of an unknown config KEY into a
# zero-spend startup failure. It rides every model-bearing run, because the approval_policy
# pin below is a `-c` override on each (#650); at `inherit` isolation it also hard-fails on
# an unknown key anywhere in the user's own config.toml.
STRICT_CONFIG_FLAG = "--strict-config"

# --- Flag classes -----------------------------------------------------------------------
# ALWAYS_SEND: guarantee-bearing, never gated on `--help` parsing; codex rejecting one at
# arg-parse is zero-spend and classified cli_contract_changed.
ALWAYS_SEND_FLAGS = frozenset(
    {
        "--sandbox",
        "--cd",
        "--json",
        "--output-last-message",
        "--skip-git-repo-check",
        "--ephemeral",
        "--ignore-user-config",
        "--ignore-rules",
        "--add-dir",
        "--output-schema",
        DISABLE_FEATURE_FLAG,
        STRICT_CONFIG_FLAG,
    }
)
# HELP_GATED: dropping one only reduces depth. Value: whether the flag takes an argument.
MODEL_FLAG = "--model"
HELP_GATED_FLAGS: dict[str, bool] = {MODEL_FLAG: True}
# REPLACES_A_KEY: a flag a release gave to a setting amicus used to send as `-c <key>`. It
# is sent only where `exec --help` was read and DECLARES it (preflight.is_declared, which
# fails closed), and the key is sent everywhere else, so the setting is never dropped and a
# help probe that failed keeps the carrier every supported minor reads. Never in
# ALWAYS_SEND_FLAGS, whose members exist on every supported minor. Sent as ONE token,
# `--flag=value`: clap refuses a separate value that starts with a hyphen (`--effort -x` is
# `unexpected argument '-x'`, `--effort --model` is `a value is required`), while the
# attached form carries any value (observed on 0.180.0 for `--model`, `-x`, a space and
# non-ASCII text). codex refuses such a flag given twice (`the argument '--effort <LEVEL>'
# cannot be used multiple times`), and amicus sends it once.
EFFORT_FLAG = "--effort"

# --- Config keys the plugin pins through `-c` -------------------------------------------
# Effort has two carriers. `codex exec` had no flag for it before 0.180, so through 0.179 it
# is `-c model_reasoning_effort=<value>` (TOML-string-encoded). 0.180 added `--effort`, which
# no older supported minor accepts (`unexpected argument '--effort' found`), and still reads
# the key but warns on stderr that it is deprecated (OVERRIDE_DEPRECATION_WARNING_PREFIX
# below); the key is on a frozen legacy list (`utils/cli/src/legacy_fields.rs` at
# rust-v0.180.0), and a release that drops it will reject the override outright. So amicus
# sends the flag where `exec --help` declares it and the key elsewhere (#803). Both reach
# the backend unvalidated: a value codex has never heard of gets past argument parsing and
# config loading on either carrier. Every supported minor refuses an EMPTY one at startup
# (`reasoning_effort must not be empty`, from clap for the flag and from the config loader
# for the key), so the adapter refuses it before any model-bearing run.
# The two workspace-write pins close the config-file/--profile channels for network egress
# and writable roots. developer_instructions carries the caller's instructions_append as
# the FIRST developer-role message.
MODEL_REASONING_EFFORT_CONFIG_KEY = "model_reasoning_effort"
# Built-in web search is an egress channel beside the one amicus discloses: a model that can
# search sends query text it derives from the prompt, and brings back content that was never
# in the workspace. It is pinned off on every run (#805), by `--web-search=disabled` where
# `exec --help` declares that flag (0.180) and by `-c web_search="disabled"` elsewhere, the
# same selection as the effort. What was observed, on 0.152.0, 0.179.0 and 0.180.0, against a
# loopback fake Responses server, logged out (2026-12-25): the request for a model with no
# catalog metadata carries `{"type":"web_search","external_web_access":false}` by default,
# in both sandboxes, and `external_web_access: true` once the user's config, a profile file,
# or `--enable web_search_request` (which AMICUS_CODEX_EXTRA_ARGS admits) asks for it. With
# the pin the tool is absent in every one of those cases, and beside `tools.web_search =
# true` and each `web_search*` feature flag; on 0.180 the flag also beats a later `-c
# web_search="live"`. The key form does NOT beat a later `-c` of the same key, so an
# operator may not set it (config.py refuses the key). Not observed: a catalog model's
# request offered no top-level search tool with or without the pin, and what a code-mode
# model is offered inside its `exec` tool was not read.
WEB_SEARCH_FLAG = "--web-search"
WEB_SEARCH_CONFIG_KEY = "web_search"
WEB_SEARCH_PINNED_MODE = "disabled"
WORKSPACE_WRITE_NETWORK_ACCESS_CONFIG_KEY = "sandbox_workspace_write.network_access"
WORKSPACE_WRITE_WRITABLE_ROOTS_CONFIG_KEY = "sandbox_workspace_write.writable_roots"
DEVELOPER_INSTRUCTIONS_CONFIG_KEY = "developer_instructions"
# Pinned on every model-bearing run (#650): through 0.172.0 `codex exec` forced `never`
# unless the user's config named `approvals_reviewer = "auto_review"`, and from 0.174.0 it
# honors any configured policy, so without the pin a reviewer the user configured could
# grant an escalation the sandbox guarantees above assume never happens. From 0.180.0 no
# configuration is needed for that: an eligible workspace-write session with no reviewer set
# defaults to the automatic one, but only under a policy that routes to it, `on-request` or
# granular, which `never` is not (`core/src/config/mod.rs` and
# `ext/guardian-reviewer/src/routing.rs` at rust-v0.180.0).
APPROVAL_POLICY_CONFIG_KEY = "approval_policy"
APPROVAL_POLICY_PINNED_VALUE = '"never"'
APPROVAL_POLICY_FACT = (
    "Every model-bearing run pins approval_policy to never, whatever the user's Codex "
    "config or isolation option says, so a command that would need approval is declined. "
    "Managed requirements (an administrator's requirements.toml, MDM or cloud policy) that "
    "disallow never would override the pin, so on codex 0.170 and later amicus reads the "
    "composed requirements before each run and refuses it, pre-spend, when they do. A "
    "legacy managed_config.toml that sets another policy is reported there as the only "
    "allowed one, and is refused the same way. Two gaps remain: on codex 0.152 through "
    "0.169, which cannot report its requirements, amicus does not check either layer; and "
    f"{REQUIREMENTS_PROBE_CONFIG_GAP}."
)

# --- Managed-requirements probe (#672, #812) ---------------------------------------------------
# A legacy /etc/codex/managed_config.toml's `approval_policy` surfaces here as a requirement:
# with `approval_policy = "on-request"` there the probe printed `allowedApprovalPolicies:
# ["on-request"]` on 0.170.0, 0.171.0, 0.179.0 and 0.180.0, and on 0.171.0 and 0.180.0 still
# did with a requirements.toml beside it that allowed both `never` and `on-request`; with
# `"never"` it printed `["never"]` (container, as root, logged out, 2026-12-26). So the
# allowlist check below refuses that layer too. Its `web_search` does not surface here.
# `codex app-server --print-startup-config` (codex 0.170+) composes every managed
# requirements layer, starts no thread and makes no model request, and prints one JSON
# object. It reads requirements from its cwd, so it runs in the run's own cwd. It is waived
# only for a `codex --version` that parses as older than 0.170, where the flag does not
# exist; `--strict-config` is deliberately NOT sent, because at
# ignore-config isolation the run itself skips the user's config.toml and a strict probe would
# refuse a run that codex would start.
REQUIREMENTS_PROBE_MIN_VERSION = (0, 170)
OLDEST_SUPPORTED_MINOR = 152
_LEGACY_VERSION_LINE = re.compile(r"codex-cli 0\.(?P<minor>\d{1,6})\.\d{1,6}")


def predates_requirements_probe(version_output: str | None) -> bool:
    """True only for an unambiguous `codex-cli 0.M.P` with 152 <= M < 170: the releases
    that lack `--print-startup-config`. Anything else (a development build's 0.0.0, a
    wrapper's extra lines, an unreadable or oversized version) is probed, and fails closed."""
    if version_output is None:
        return False
    match = _LEGACY_VERSION_LINE.fullmatch(version_output.strip())
    if match is None:
        return False
    minor = int(match.group("minor"))
    return OLDEST_SUPPORTED_MINOR <= minor < REQUIREMENTS_PROBE_MIN_VERSION[1]


PRINT_STARTUP_CONFIG_FLAG = "--print-startup-config"
REQUIREMENTS_PROBE_TIMEOUT_SECONDS = 30  # codex's own cloud-policy startup timeout is 20 s
REQUIREMENTS_PROBE_MAX_BYTES = 256 * 1024
APPROVAL_PIN_OVERRIDDEN_CODE = "approval_pin_overridden"
FEATURE_PIN_OVERRIDDEN_CODE = "feature_pin_overridden"
MEMORIES_REQUIRED_REASON = "memories_required"
NEVER_APPROVAL_POLICY = "never"
_READ_REQUIREMENTS = frozenset({"allowedApprovalPolicies", "featureRequirements"})


_PROBE_FORWARDED_FLAGS = frozenset({"-c", "--config", "--enable", "--disable"})


def _forwarded_overrides(extra_args: tuple[str, ...]) -> tuple[str, ...]:
    """The operator's validated config and feature overrides from AMICUS_CODEX_EXTRA_ARGS,
    which a probe forwards because the run receives them too.

    `extra_args` is ExtraArgs.tokens, always flag/value pairs. A profile is not forwarded:
    codex accepts --profile only on runtime subcommands, not `app-server` or `features`.
    Nothing a caller supplied is ever among them (AGENTS.md rule 18): a probe's argv is built
    from this allowlist and amicus's own literals, never from a run's argv."""
    forwarded: list[str] = []
    for flag, value in zip(extra_args[::2], extra_args[1::2], strict=True):
        if flag in _PROBE_FORWARDED_FLAGS:
            forwarded += [flag, value]
    return tuple(forwarded)


_FEATURE_TOGGLE_FLAGS = frozenset({"--enable", "--disable"})


def operator_feature_names(extra_args: tuple[str, ...]) -> frozenset[str]:
    """The feature names the operator's AMICUS_CODEX_EXTRA_ARGS enables or disables: the
    value of each `--enable`/`--disable` pair and nothing else."""
    return frozenset(
        value
        for flag, value in zip(extra_args[::2], extra_args[1::2], strict=True)
        if flag in _FEATURE_TOGGLE_FLAGS
    )


_CONFIG_OVERRIDE_FLAGS = frozenset({"-c", "--config"})


def operator_config_keys(extra_args: tuple[str, ...]) -> frozenset[str]:
    """The config keys the operator's AMICUS_CODEX_EXTRA_ARGS sets with `-c`/`--config`, as
    written: the text before the first `=` of each such pair, and never a value."""
    return frozenset(
        value.split("=", 1)[0].strip()
        for flag, value in zip(extra_args[::2], extra_args[1::2], strict=True)
        if flag in _CONFIG_OVERRIDE_FLAGS and "=" in value
    )


def requirements_probe_args(extra_args: tuple[str, ...] = ()) -> tuple[str, ...]:
    """The probe's argv after the binary: the same pin the run sends, the operator's
    overrides (which can never name approval_policy), then the subcommand."""
    return (
        "-c",
        f"{APPROVAL_POLICY_CONFIG_KEY}={APPROVAL_POLICY_PINNED_VALUE}",
        *_forwarded_overrides(extra_args),
        "app-server",
        PRINT_STARTUP_CONFIG_FLAG,
    )


@dataclass(frozen=True)
class ManagedRequirements:
    """What a startup-config probe says of the pins a requirements layer can override."""

    # None when no requirement restricts the policy.
    allowed_approval_policies: list[object] | None = None
    forces_memories: bool = False


def _forces_memories(features: dict[str, object]) -> bool | None:
    """Whether a `featureRequirements` object turns memories on; None when it is unreadable.

    Codex prints the keys as the administrator wrote them. Where both names are pinned the
    legacy one wins, whichever way it points: codex folds them in key order, and the request
    it sent agreed on every release observed (#812)."""
    pins = [features[k] for k in (MEMORIES_FEATURE, MEMORY_TOOL_FEATURE) if k in features]
    if not all(isinstance(pin, bool) for pin in pins):
        return None
    return bool(pins and pins[-1])


def parse_managed_requirements(stdout: str) -> ManagedRequirements | None:
    """Read a startup-config probe's stdout, or None when it is not the documented shape.

    A key that is missing is malformed; a key that is present and null is unrestricted. Web
    search is not read: codex adds `disabled` to every `allowedWebSearchModes` (#812)."""
    try:
        doc = json.loads(stdout)
    except (ValueError, RecursionError):  # a deeply nested document raises the latter
        return None
    if not isinstance(doc, dict) or "configRequirements" not in doc:
        return None
    reqs_read = doc["configRequirements"]
    if not isinstance(reqs_read, dict) or "requirements" not in reqs_read:
        return None
    reqs = reqs_read["requirements"]
    if reqs is None:
        return ManagedRequirements()
    if not isinstance(reqs, dict) or not reqs.keys() >= _READ_REQUIREMENTS:
        return None
    allowed, features = reqs["allowedApprovalPolicies"], reqs["featureRequirements"]
    if allowed is not None and not isinstance(allowed, list):
        return None
    if features is not None and not isinstance(features, dict):
        return None
    forces = _forces_memories(features or {})
    if forces is None:
        return None
    return ManagedRequirements(allowed_approval_policies=allowed, forces_memories=forces)


# --- Resolved-feature probe (#812, #815) ----------------------------------------------------
# `codex <the run's --disable flags> features list` prints one row per feature, `name  stage
# state`, with the state codex resolves after every layer. It makes no model request, wrote
# nothing into a fresh CODEX_HOME, and exists on every supported release, 0.152.0 included.
# Observed as root in a throwaway Linux container on 0.152.0, 0.171.0, 0.179.0 and 0.180.0,
# logged out, with all five disables on argv (2026-12-26): with no managed file every row
# below read `false`, whatever a user or project config.toml or an operator `--enable` said;
# `[features] X = true` in /etc/codex/requirements.toml turned X's row `true` for each of
# remote_plugin, sleep_tool, goals and memories, and `memory_tool = true` there turned the
# memories row `true`; in a legacy /etc/codex/managed_config.toml, `remote_plugin = true` and
# `memory_tool = true` did the same, while `memories = true` alone left its row `false`. The
# memories rows agreed with what the request carried in every case #812 measured, and the
# sleep_tool and goals rows with the tool catalog: with the requirement, `clock.sleep` was
# back in the request despite the disables on 0.171.0, 0.179.0 and 0.180.0 for models of each
# release's own bundled catalog, and on 0.152.0 for models of 0.171.0's (its own catalog has
# none that is offered the tool), and the three goal tools were back on 0.171.0, 0.179.0 and
# 0.180.0 (0.152.0 offered them to no model captured, pinned or not). What remote_plugin
# turns on was not observed: its tools need a login. The MDM and cloud forms of either layer
# were not tested.
# An alias has no row of its own (FEATURE_ALIASES), so the rows read are the canonical names.
FEATURES_LIST_ARGS = ("features", "list")
RESOLVED_FEATURES: tuple[str, ...] = tuple(
    name for name in MODEL_RUN_DISABLED_FEATURES if name not in FEATURE_ALIASES
)
# A run is refused when one of these resolves on. sleep_tool and goals are not among them
# (#815): what they cost is spend the run's own deadline bounds, codex refuses create_goal
# under the `--ephemeral` every run sends, and refusing would stop every codex run for an
# organization that pins either on for its interactive users. They stay disclosed.
REFUSED_WHEN_ENABLED: dict[str, str] = {
    REMOTE_PLUGIN_FEATURE: "remote_plugin_enabled",
    MEMORIES_FEATURE: "memories_enabled",
}
# stderr's first line when `features list` cannot load a config file; the lines after it
# quote the file. Identical on 0.152.0 and 0.180.0.
BOOTSTRAP_CONFIG_FAILURE_LINE = "Error: failed to load bootstrap configuration"
# stderr when a release no longer knows a feature amicus disables: `exec` fails the same way.
UNKNOWN_FEATURE_FLAG_MARKER = "Error: Unknown feature flag"
_FEATURE_STATES = {"true": True, "false": False}


def features_probe_args(extra_args: tuple[str, ...] = ()) -> tuple[str, ...]:
    """The resolved-feature probe's argv after the binary: every disable a run sends, in the
    run's order and before the operator's overrides as the run has them, then the
    subcommand."""
    disables = [
        token for name in MODEL_RUN_DISABLED_FEATURES for token in (DISABLE_FEATURE_FLAG, name)
    ]
    return (*disables, *_forwarded_overrides(extra_args), *FEATURES_LIST_ARGS)


def parse_resolved_features(stdout: str) -> dict[str, bool] | None:
    """The state `features list` resolved for each RESOLVED_FEATURES name, or None unless
    every one of them has exactly one row ending in `true` or `false`.

    A stage can hold a space (`under development`), so the state is the last field and the
    name the first. Rows for other features are not read."""
    found: dict[str, bool] = {}
    for line in stdout.splitlines():
        fields = line.split()
        if not fields or fields[0] not in RESOLVED_FEATURES:
            continue
        state = _FEATURE_STATES.get(fields[-1]) if len(fields) >= 3 else None
        if state is None or fields[0] in found:
            return None
        found[fields[0]] = state
    return found if len(found) == len(RESOLVED_FEATURES) else None


@dataclass(frozen=True)
class StartupConfigLoadFailure:
    """Where the startup-config probe says codex could not load its configuration."""

    source_path: str
    line: int


STARTUP_CONFIG_LOAD_REASON = "configLoad"
_STARTUP_CONFIG_LINE_MAX = 999_999_999


def parse_startup_config_load_failure(stdout: str) -> StartupConfigLoadFailure | None:
    """Read a FAILED startup-config probe's stdout for a config-load error, else None.

    The probe loads config.toml before it composes any requirements, so a file codex cannot
    load ends it, exit 1, with `Error: startup configuration unavailable` on stderr and one
    JSON object on stdout: `{"error": {"data": {"reason": "configLoad", "filePath", "line",
    "column", "detail"}, "message"}}` (observed on 0.171.0, 0.179.0 and 0.180.0 for an
    unknown variant, a wrong type and a TOML syntax error). Only the location is read:
    `detail` and `message` quote the file's own text."""
    try:
        doc = json.loads(stdout)
    except (ValueError, RecursionError):
        return None
    error = doc.get("error") if isinstance(doc, dict) else None
    data = error.get("data") if isinstance(error, dict) else None
    if not isinstance(data, dict) or data.get("reason") != STARTUP_CONFIG_LOAD_REASON:
        return None
    path, line = data.get("filePath"), data.get("line")
    if not isinstance(path, str) or not 0 < len(path) <= STRICT_CONFIG_PATH_MAX_CHARS:
        return None
    if "\n" in path or "\r" in path:
        return None
    if isinstance(line, bool) or not isinstance(line, int):
        return None
    if not 0 < line <= _STARTUP_CONFIG_LINE_MAX:
        return None
    return StartupConfigLoadFailure(source_path=path, line=line)


PLUGIN_OWNED_CONFIG_KEYS = frozenset(
    {
        APPROVAL_POLICY_CONFIG_KEY,
        MODEL_REASONING_EFFORT_CONFIG_KEY,
        WEB_SEARCH_CONFIG_KEY,
        WORKSPACE_WRITE_NETWORK_ACCESS_CONFIG_KEY,
        WORKSPACE_WRITE_WRITABLE_ROOTS_CONFIG_KEY,
        DEVELOPER_INSTRUCTIONS_CONFIG_KEY,
    }
)

# --- Strict-config rejection grammar ------------------------------------------------------
# Two stderr shapes for an unknown key (verified live on 0.148.0): an OVERRIDE form naming a
# key from argv, and a FILE form naming a key in a user-owned config file. Anchored to whole
# lines and matched on stderr ALONE so model-produced text cannot impersonate it. codex 0.177
# rewords the OVERRIDE form (observed on 0.177.4, `utils/cli/src/config_override.rs` at
# rust-v0.177.4); the FILE form is unchanged, and both override wordings are accepted.
STRICT_CONFIG_ERROR_PREFIX = "Error loading config.toml"
STRICT_CONFIG_OVERRIDE_ORIGIN_PHRASE = "in -c/--config override"
STRICT_CONFIG_OVERRIDE_PREFIX_0_177 = "Error: unknown configuration field"
STRICT_CONFIG_OVERRIDE_ORIGIN_PHRASE_0_177 = (
    "for -c/--config. Use a dedicated flag or set the key in config.toml."
)
STRICT_CONFIG_KEY_MAX_CHARS = 256
STRICT_CONFIG_PATH_MAX_CHARS = 4096
_STRICT_CONFIG_OVERRIDE_PATTERN = re.compile(
    rf"^{re.escape(STRICT_CONFIG_ERROR_PREFIX)}: unknown configuration field "
    rf"`(?P<key>[^`\n]{{1,{STRICT_CONFIG_KEY_MAX_CHARS}}})` "
    rf"{re.escape(STRICT_CONFIG_OVERRIDE_ORIGIN_PHRASE)}[ \t\r]*$",
    re.MULTILINE,
)
_STRICT_CONFIG_OVERRIDE_PATTERN_0_177 = re.compile(
    rf"^{re.escape(STRICT_CONFIG_OVERRIDE_PREFIX_0_177)} "
    rf"`(?P<key>[^`\n]{{1,{STRICT_CONFIG_KEY_MAX_CHARS}}})` "
    rf"{re.escape(STRICT_CONFIG_OVERRIDE_ORIGIN_PHRASE_0_177)}[ \t\r]*$",
    re.MULTILINE,
)
_STRICT_CONFIG_FILE_PATTERN = re.compile(
    rf"^(?P<path>[^\n]{{1,{STRICT_CONFIG_PATH_MAX_CHARS}}}?):(?P<line>\d{{1,9}}):\d{{1,9}}: "
    rf"unknown configuration field `(?P<key>[^`\n]{{1,{STRICT_CONFIG_KEY_MAX_CHARS}}})`"
    rf"[ \t\r]*$",
    re.MULTILINE,
)


@dataclass(frozen=True)
class StrictConfigRejection:
    """A parsed `--strict-config` unknown-key rejection. `origin` is where codex read the
    key from: "override" (an argv `-c`, ours or the operator's) or "file" (a user-owned
    config file, located by `source_path`/`line`)."""

    origin: Literal["override", "file"]
    key: str
    source_path: str | None = None
    line: int | None = None


def parse_strict_config_rejection(text: str | None) -> StrictConfigRejection | None:
    """Parse the unknown-key rejection out of STDERR alone, else None."""
    if not text:
        return None
    for pattern in (_STRICT_CONFIG_OVERRIDE_PATTERN, _STRICT_CONFIG_OVERRIDE_PATTERN_0_177):
        override = pattern.search(text)
        if override is not None:
            return StrictConfigRejection(origin="override", key=override.group("key"))
    if STRICT_CONFIG_ERROR_PREFIX not in text:
        return None
    in_file = _STRICT_CONFIG_FILE_PATTERN.search(text)
    if in_file is not None:
        return StrictConfigRejection(
            origin="file",
            key=in_file.group("key"),
            source_path=in_file.group("path"),
            line=int(in_file.group("line")),
        )
    return None


# --- Retired config SETTING rejection (codex 0.149) ---------------------------------------
# The key is recognized and only its VALUE is no longer accepted; the trailing imperative
# and the end anchor make the match exact rather than a prefix.
UNSUPPORTED_CONFIG_SETTING_PREFIX = "Error: "
UNSUPPORTED_CONFIG_SETTING_PHRASE = "is no longer supported"
UNSUPPORTED_CONFIG_SETTING_SUFFIX = "; remove this setting"
_UNSUPPORTED_CONFIG_SETTING_PATTERN = re.compile(
    rf"^{re.escape(UNSUPPORTED_CONFIG_SETTING_PREFIX)}"
    rf"(?P<key>[A-Za-z0-9_.]{{1,{STRICT_CONFIG_KEY_MAX_CHARS}}}) = "
    rf"(?P<value>[^\n]{{1,{STRICT_CONFIG_KEY_MAX_CHARS}}}?) "
    rf"{re.escape(UNSUPPORTED_CONFIG_SETTING_PHRASE)}"
    rf"{re.escape(UNSUPPORTED_CONFIG_SETTING_SUFFIX)}[ \t\r]*$",
    re.MULTILINE,
)


@dataclass(frozen=True)
class UnsupportedConfigSetting:
    key: str
    value: str


def parse_unsupported_config_setting(text: str | None) -> UnsupportedConfigSetting | None:
    if not text or UNSUPPORTED_CONFIG_SETTING_PHRASE not in text:
        return None
    m = _UNSUPPORTED_CONFIG_SETTING_PATTERN.search(text)
    if m is None:
        return None
    return UnsupportedConfigSetting(key=m.group("key"), value=m.group("value"))


# --- `-c` deprecation warnings (codex 0.180) ----------------------------------------------
# codex 0.180 gave eight config keys a dedicated `exec` flag and prints one stderr line for
# each that still arrives as `-c`, ahead of any config error and of the run itself
# (`utils/cli/src/conversation_flag.rs` at rust-v0.180.0; all eight lines observed on
# 0.180.0). The key is still read. model_reasoning_effort is the one amicus sends; an
# operator's AMICUS_CODEX_EXTRA_ARGS can carry the others. The lines are stripped only as
# whole lines at the head of stderr, so a grammar anchored to the whole blob still sees the
# message it expects and nothing else. Only these eight key and flag pairs match, each line
# exactly as it was printed: a reworded line, or one for a ninth key, is left in place, so
# the grammar behind it fails to parse and the drift shows up in the compare probes rather
# than being read past. On `exec resume`, which amicus never runs, upstream appends advice
# to the reasoning-summary line; that form was not observed and does not match.
OVERRIDE_DEPRECATION_WARNING_PREFIX = "Warning: -c/--config for "
OVERRIDE_DEPRECATION_WARNING_PHRASE = " is deprecated. Use "
OVERRIDE_DEPRECATION_WARNING_FLAGS: dict[str, str] = {
    "web_search": "--web-search <MODE>",
    "approvals_reviewer": "--approvals-reviewer <VALUE>",
    "agents.enabled": "--subagents or --no-subagents",
    "model_verbosity": "--verbosity <VALUE>",
    "model_reasoning_summary": "--reasoning-summary <VALUE>",
    "service_tier": "--service-tier <TIER>",
    MODEL_REASONING_EFFORT_CONFIG_KEY: "--effort <LEVEL>",
    "memories.use_memories": "--read-memories or --no-read-memories",
}
_OVERRIDE_DEPRECATION_WARNING_LINES = re.compile(
    r"\A(?:(?:"
    + "|".join(
        re.escape(
            f"{OVERRIDE_DEPRECATION_WARNING_PREFIX}{key}"
            f"{OVERRIDE_DEPRECATION_WARNING_PHRASE}{flag}."
        )
        for key, flag in OVERRIDE_DEPRECATION_WARNING_FLAGS.items()
    )
    + r")[ \t\r]*\n)+"
)


def strip_override_deprecation_warnings(text: str | None) -> str | None:
    """`text` without codex 0.180's `-c` deprecation warnings at its head; unchanged when it
    starts with anything else."""
    if not text or not text.startswith(OVERRIDE_DEPRECATION_WARNING_PREFIX):
        return text
    return _OVERRIDE_DEPRECATION_WARNING_LINES.sub("", text, count=1)


# --- Invalid config VALUE rejection (codex 0.149) -----------------------------------------
# A recognized key whose value fails serde validation. The OVERRIDE form, for a key from
# argv, is a two-line message that is the ENTIRE stderr, apart from 0.180's `-c` deprecation
# warnings ahead of it. Anchored to the whole blob (\A..\Z). The offending value is
# consumed, never captured (it is free-form user text, plausibly a secret).
INVALID_CONFIG_VALUE_UNKNOWN_VARIANT_PHRASE = "unknown variant "
INVALID_CONFIG_VALUE_INVALID_TYPE_PHRASE = "invalid type: "
INVALID_CONFIG_VALUE_KEY_LINE_PREFIX = "in `"
INVALID_CONFIG_VALUE_MAX_VARIANTS = 64
# What both forms say is wrong, after their own lead-in: the serde message, whose offending
# value is matched lazily and never captured. A value that holds codex's own separator cannot
# move a capture onto user text, because codex's real `expected` clause always follows it.
_INVALID_CONFIG_VALUE_MESSAGE = (
    rf"(?:"
    rf"{re.escape(INVALID_CONFIG_VALUE_UNKNOWN_VARIANT_PHRASE)}"
    rf"`[^\n]*?`, expected one of "
    rf"(?P<variants>`[^`\n]{{1,{STRICT_CONFIG_KEY_MAX_CHARS}}}`"
    rf"(?:, `[^`\n]{{1,{STRICT_CONFIG_KEY_MAX_CHARS}}}`)"
    rf"{{0,{INVALID_CONFIG_VALUE_MAX_VARIANTS - 1}}})"
    rf"|"
    rf"{re.escape(INVALID_CONFIG_VALUE_INVALID_TYPE_PHRASE)}"
    rf"[^\n]*?, expected "
    rf"(?P<expected_type>[^\n,]{{1,{STRICT_CONFIG_KEY_MAX_CHARS}}})"
    rf")[ \t\r]*\n"
)
_INVALID_CONFIG_VALUE_PATTERN = re.compile(
    rf"\A{re.escape(STRICT_CONFIG_ERROR_PREFIX)}: "
    rf"{_INVALID_CONFIG_VALUE_MESSAGE}"
    rf"{re.escape(INVALID_CONFIG_VALUE_KEY_LINE_PREFIX)}"
    rf"(?P<key>[A-Za-z0-9_.]{{1,{STRICT_CONFIG_KEY_MAX_CHARS}}})`[ \t\r\n]*\Z"
)
# The FILE form (#804): the same serde message for a value in a config file codex loaded,
# the user's config.toml or a `--profile` file. Under `--strict-config`, which every run
# carries, codex prints the file, line and column in place of the key, then a three-line
# excerpt of the source: a gutter, the offending line under its own line number, and a caret
# line. Observed on 0.152.0, 0.179.0 and 0.180.0 for `unknown variant` and for `invalid
# type`, in config.toml and in a profile file. The key is never named, and the excerpt is
# the user's own text, so nothing is read from it: it is matched only so that the message is
# the ENTIRE stderr, as above, and a rendering nobody has observed fails to parse.
_INVALID_CONFIG_FILE_VALUE_PATTERN = re.compile(
    rf"\A{re.escape(STRICT_CONFIG_ERROR_PREFIX)}:[ \t\r]*\n"
    rf"(?P<path>[^\n]{{1,{STRICT_CONFIG_PATH_MAX_CHARS}}}?):(?P<line>\d{{1,9}}):\d{{1,9}}: "
    rf"{_INVALID_CONFIG_VALUE_MESSAGE}"
    rf"[ \t]*\|[ \t\r]*\n"
    rf"[ \t]*(?P=line) \|[^\n]*\n"
    rf"[ \t]*\|[ \t]*\^+[ \t\r\n]*\Z"
)


@dataclass(frozen=True)
class InvalidConfigValue:
    key: str
    kind: Literal["unknown_variant", "invalid_type"]
    expected: str


# --- Override rejections the pre-run probes meet first -------------------------------------
# Both probes are sent the operator's `-c` overrides, as the run is, and load the config
# before `exec` does, so a `-c` codex refuses ends the probe. What each printed for
# `-c model_verbosity=bogus` (unknown variant), `-c model_verbosity=5` and
# `-c sandbox_workspace_write.network_access=5` (invalid type), and `-c bogus_key_zz=1`
# (unknown key), observed 2026-12-26:
# `features list`, exit 1, the whole of stderr: for a refused VALUE, on 0.152.0, 0.171.0 and
# 0.180.0, BOOTSTRAP_CONFIG_FAILURE_LINE, a blank line, `Caused by:`, then the serde message
# and the ``in `key` `` line of the override form above, each indented; for an unknown KEY,
# from 0.175.0 on (0.175.0 to 0.180.0 observed), the 0.177 override sentence above (0.152.0
# and 0.171.0 to 0.174.0 accept the key here, exit 0, and leave it to `exec --strict-config`).
# `app-server --print-startup-config`, exit 1 on 0.171.0 and 0.180.0: the configLoad object
# of parse_startup_config_load_failure with `filePath`, `line` and `column` all null, and a
# `detail` that is the serde message and key line unindented, or the unknown-key sentence
# without its `Error: ` lead-in (from 0.178.0 on; 0.171.0 to 0.177.0 accept the key here).
# The key is codex's echo of the override's own spelling, case and quotes included. It is
# the full dotted path for a refused value of a key codex knows, and otherwise stops short:
# an unknown key is named up to its first unknown segment (`-c bogus_key_zz.sub=1` as
# `bogus_key_zz`, `-c tui.bogus_zz.deeper=1` as `tui.bogus_zz`, 0.175.0 to 0.180.0), and
# where a release does not refuse `-c model_verbosity.sub=1` as an unknown key it refuses
# the value and names `model_verbosity` (`features list` to 0.174.0, the startup probe to
# 0.177.0). So the key named can be a dot-boundary ancestor of the one the operator wrote.
# It can also lie BELOW an operator's key without being theirs: codex merges an override
# into the table a file wrote, and with `network_access = 5` under `[sandbox_workspace_write]`
# in config.toml and `-c sandbox_workspace_write={exclude_slash_tmp=true}`, `features list`
# named `sandbox_workspace_write.network_access` on 0.152.0, 0.171.0 and 0.180.0. A
# descendant is therefore never read as the operator's, which leaves an inline-table
# override with a bad member (`-c sandbox_workspace_write={network_access=5}`) unattributed.
# A config FILE that sets the same key to a refused value prints the same
# bootstrap text, but not while an override sets that key: with `model_verbosity = "bogus"`
# in config.toml and `-c model_verbosity=low`, `features list` succeeded on 0.152.0, 0.171.0
# and 0.180.0, and the startup-config probe on 0.171.0 and 0.180.0 (0.152.0 has no such probe).
# The same holds one level up: with `sandbox_workspace_write = "bogus"` in config.toml and
# `-c sandbox_workspace_write.network_access=true`, both succeeded on those releases.
# So a refusal naming a key the operator set, or its ancestor, is the operator's, with one
# case not observed:
# a managed layer above the command line setting that same key to a refused value.
# Each grammar is the ENTIRE text, so a file excerpt cannot impersonate it; the value is
# consumed and never captured.
BOOTSTRAP_CAUSE_LINE = "Caused by:"
# What codex prints first when it cannot write its PATH helpers, as root in a container or
# with a CODEX_HOME it cannot write to: this text, `: `, and the OS error, on one line
# (`arg0/src/lib.rs` at rust-v0.152.0 and rust-v0.180.0; observed on 0.152.0, 0.171.0 and
# 0.180.0 as `: Permission denied (os error 13)`). The error is consumed and never read.
PATH_ALIASES_WARNING_LINE = "WARNING: proceeding, even though we could not create PATH aliases"
_PATH_ALIASES_WARNING = re.compile(rf"\A{re.escape(PATH_ALIASES_WARNING_LINE)}: [^\n]*\n")
_PROBE_KEY_LINE = (
    rf"{re.escape(INVALID_CONFIG_VALUE_KEY_LINE_PREFIX)}"
    rf"(?P<key>[^`\n]{{1,{STRICT_CONFIG_KEY_MAX_CHARS}}})`"
)
_PROBE_UNKNOWN_KEY_SENTENCE = (
    rf"unknown configuration field `(?P<key>[^`\n]{{1,{STRICT_CONFIG_KEY_MAX_CHARS}}})` "
    rf"{re.escape(STRICT_CONFIG_OVERRIDE_ORIGIN_PHRASE_0_177)}"
)
_FEATURES_PROBE_INVALID_VALUE_PATTERN = re.compile(
    rf"\A{re.escape(BOOTSTRAP_CONFIG_FAILURE_LINE)}[ \t\r]*\n[ \t\r]*\n"
    rf"{re.escape(BOOTSTRAP_CAUSE_LINE)}[ \t\r]*\n"
    rf"[ \t]+{_INVALID_CONFIG_VALUE_MESSAGE}"
    rf"[ \t]+{_PROBE_KEY_LINE}[ \t\r\n]*\Z"
)
_FEATURES_PROBE_UNKNOWN_KEY_PATTERN = re.compile(
    rf"\AError: {_PROBE_UNKNOWN_KEY_SENTENCE}[ \t\r\n]*\Z"
)
_STARTUP_PROBE_INVALID_VALUE_PATTERN = re.compile(
    rf"\A{_INVALID_CONFIG_VALUE_MESSAGE}{_PROBE_KEY_LINE}[ \t\r\n]*\Z"
)
_STARTUP_PROBE_UNKNOWN_KEY_PATTERN = re.compile(rf"\A{_PROBE_UNKNOWN_KEY_SENTENCE}[ \t\r\n]*\Z")


def _first_key(text: str, *patterns: re.Pattern[str]) -> str | None:
    for pattern in patterns:
        found = pattern.match(text)
        if found is not None:
            return found.group("key")
    return None


def parse_features_probe_override_rejection(stderr: str | None) -> str | None:
    """The config key a FAILED `features list` says an override got wrong, else None.

    Read from stderr alone, which must be one of the two observed messages and nothing
    else, behind only codex's own PATH-aliases warning."""
    if not stderr:
        return None
    text = _PATH_ALIASES_WARNING.sub("", stderr, count=1)
    return _first_key(
        text, _FEATURES_PROBE_INVALID_VALUE_PATTERN, _FEATURES_PROBE_UNKNOWN_KEY_PATTERN
    )


def parse_startup_probe_override_rejection(stdout: str) -> str | None:
    """The config key a FAILED startup-config probe says an override got wrong, else None.

    Only for the configLoad object that names no file: `filePath`, `line` and `column`
    present and null. One that names a file is parse_startup_config_load_failure's."""
    try:
        doc = json.loads(stdout)
    except (ValueError, RecursionError):
        return None
    error = doc.get("error") if isinstance(doc, dict) else None
    data = error.get("data") if isinstance(error, dict) else None
    if not isinstance(data, dict) or data.get("reason") != STARTUP_CONFIG_LOAD_REASON:
        return None
    if any(name not in data or data[name] is not None for name in ("filePath", "line", "column")):
        return None
    detail = data.get("detail")
    if not isinstance(detail, str):
        return None
    return _first_key(
        detail, _STARTUP_PROBE_INVALID_VALUE_PATTERN, _STARTUP_PROBE_UNKNOWN_KEY_PATTERN
    )


def parse_invalid_config_value(text: str | None) -> InvalidConfigValue | None:
    text = strip_override_deprecation_warnings(text)
    if not text or not text.startswith(STRICT_CONFIG_ERROR_PREFIX):
        return None
    m = _INVALID_CONFIG_VALUE_PATTERN.match(text)
    if m is None:
        return None
    if m.group("variants") is not None:
        return InvalidConfigValue(
            key=m.group("key"), kind="unknown_variant", expected=m.group("variants")
        )
    return InvalidConfigValue(
        key=m.group("key"), kind="invalid_type", expected=m.group("expected_type")
    )


@dataclass(frozen=True)
class InvalidConfigFileValue:
    """A parsed invalid VALUE in a config file. codex locates it by `source_path` and `line`
    and does not name the key."""

    source_path: str
    line: int
    kind: Literal["unknown_variant", "invalid_type"]
    expected: str


def parse_invalid_config_file_value(text: str | None) -> InvalidConfigFileValue | None:
    """Parse the file form of an invalid config value out of STDERR alone, else None."""
    text = strip_override_deprecation_warnings(text)
    if not text or not text.startswith(STRICT_CONFIG_ERROR_PREFIX):
        return None
    m = _INVALID_CONFIG_FILE_VALUE_PATTERN.match(text)
    if m is None:
        return None
    variants = m.group("variants")
    return InvalidConfigFileValue(
        source_path=m.group("path"),
        line=int(m.group("line")),
        kind="unknown_variant" if variants is not None else "invalid_type",
        expected=variants if variants is not None else m.group("expected_type"),
    )


# --- Reasoning effort ---------------------------------------------------------------------
# The backend's rejection of a bad effort VALUE reads "[ReasoningEffortParam] [reasoning.effort]
# [invalid_enum_value] ...", which also matches the generic drift patterns; both markers in
# their bracketed field form distinguish a caller error from contract drift.
REASONING_EFFORT_REJECTION_MARKERS = ("reasoning.effort", "reasoningeffortparam")
# clap's own refusal of a value given to `--effort`, on stderr, before any request. Only the
# empty value has produced it (0.180.0: `error: invalid value '' for '--effort <LEVEL>':
# reasoning_effort must not be empty`), and amicus refuses that one itself; the line is read
# so that a later release that validates the level locally reports the caller's value, not a
# contract change. Matched on stderr alone and anchored to the line clap prints first.
_EFFORT_FLAG_VALUE_REJECTION = re.compile(
    rf"\Aerror: invalid value '[^\n]*' for '{re.escape(EFFORT_FLAG)} <LEVEL>'"
)
REASONING_EFFORT_TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,31}\Z")
SUPPORTED_EFFORTS_MAX_ENTRIES = 16

# --- Model catalog (advisory discovery) ---------------------------------------------------
MODELS_CACHE_FILENAME = "models_cache.json"
MODELS_CACHE_MAX_BYTES = 1_000_000
MODELS_CACHE_MAX_ENTRIES = 256
MODEL_SLUG_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
# The fallback listing `amicus_models` returns, marked `source: "static"`, when codex's own
# models cache cannot be read. It is advisory: a slug it lacks is still accepted on a call.
# It is not re-derived on a codex upgrade (#822): refresh it when a slug in it is no longer
# served or a release needs a new default, as docs/UPGRADING-CODEX.md says. The order is the
# served catalog's priority order when it was last refreshed, and
# docs/CODEX-CLI-VERSIONS.md records what was served, to which client versions, and when.
KNOWN_MODEL_SLUGS: tuple[str, ...] = (
    "gpt-6.3-astra",
    "gpt-6.2-sol",
    "gpt-6.2-astra",
    "gpt-reserve",
    "gpt-6.1-terra",
    "gpt-6.1-sol",
    "gpt-6-astra",
    "gpt-6-sol",
    "gpt-6-luna",
    "gpt-5.6-sol",
    "gpt-5.6-terra",
    "gpt-5.6-luna",
    "codex-auto-review",
)

HELP_CACHE_TTL_SECONDS = 300

# Advisory: a mismatch warns on amicus_backends, never blocks.
SUPPORTED_VERSIONS = frozenset(
    {
        (0, 152),
        (0, 153),
        (0, 154),
        (0, 155),
        (0, 156),
        (0, 157),
        (0, 158),
        (0, 159),
        (0, 160),
        (0, 161),
        (0, 162),
        (0, 163),
        (0, 164),
        (0, 165),
        (0, 166),
        (0, 167),
        (0, 169),
        (0, 171),
        (0, 172),
        (0, 174),
        (0, 177),
        (0, 179),
        (0, 180),
    }
)

# --- Result / event extraction surface -----------------------------------------------------
USAGE_EVENT_MARKERS = ("token_count", "usage")

# --- Login-status signatures ----------------------------------------------------------------
LOGIN_METHOD_CHATGPT = "ChatGPT"
LOGIN_METHOD_API_KEY = "API key"

# --- Contract-drift stderr signatures (clap) --------------------------------------------------
CONTRACT_DRIFT_STDERR_PATTERNS = (
    "unexpected argument",
    "unrecognized subcommand",
    "unrecognized option",
    "unknown option",
    "unknown flag",
    "invalid value",
    "invalid choice",
    "no such subcommand",
    "found argument",
    "unknown feature flag",
)

# Regexes, not substrings (issue #160): a bare "401" matched token counts and ids such as
# `"input_tokens":14012`, so a usage limit read as "not authenticated". A 401 counts only in
# an HTTP-status context (codex renders `unexpected status 401 ...`), or as a JSON
# `status`/`status_code` value. The two refresh
# phrasings are codex-cli 0.154.0's own.
AUTH_FAILURE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bnot logged in\b", re.I),
    re.compile(r"\bnot authenticated\b", re.I),
    re.compile(r"\brun `?codex login\b", re.I),
    re.compile(r"\b(?:status(?: code)?|http(?:/\d(?:\.\d)?)?)[ \t:=]+401\b", re.I),
    re.compile(r'"(?:status|status_code)"[ \t]*:[ \t]*"?401\b', re.I),
    re.compile(r"\bunauthorized\b", re.I),
    re.compile(r"\b(?:access token|authentication session) could not be refreshed\b", re.I),
)

# The capacity and overload phrases are codex-cli 0.160.1's own (#302). The capacity one is
# matched whole: the same binary prints tokio's "timer is at capacity", which is not one.
MODEL_AT_CAPACITY_PATTERN = "selected model is at capacity"
RATE_LIMIT_PATTERNS = (
    "rate limit",
    "too many requests",
    "usage limit",
    "quota",
    "retry-after",
    MODEL_AT_CAPACITY_PATTERN,
    "server overloaded",
)
_HTTP_429_PATTERN = re.compile(r"\b429\b")
RATE_LIMIT_DEFAULT_BACKOFF_MS = 60_000
_SECOND_UNITS = frozenset({"", "s", "sec", "secs", "second", "seconds"})
_RETRY_AFTER_PATTERN = re.compile(
    r"(?:retry[-\s]?after|try\s+again\s+in)[\s:]*?(\d+)[ \t]*(-?[a-z]+)?",
    re.IGNORECASE,
)


def _blob(texts: tuple[str | None, ...]) -> str:
    return "\n".join(t for t in texts if t)


def is_contract_drift(*texts: str | None) -> bool:
    blob = _blob(texts).lower()
    return any(p in blob for p in CONTRACT_DRIFT_STDERR_PATTERNS)


def is_reasoning_effort_rejection(*texts: str | None) -> bool:
    blob = _blob(texts).lower()
    return all(f"[{m}]" in blob for m in REASONING_EFFORT_REJECTION_MARKERS)


def is_effort_flag_value_rejection(stderr: str | None) -> bool:
    return bool(stderr) and _EFFORT_FLAG_VALUE_REJECTION.match(stderr or "") is not None


def is_auth_failure(*texts: str | None) -> bool:
    blob = _blob(texts)
    return any(p.search(blob) for p in AUTH_FAILURE_PATTERNS)


def is_rate_limited(*texts: str | None) -> bool:
    blob = _blob(texts).lower()
    if any(p in blob for p in RATE_LIMIT_PATTERNS):
        return True
    return _HTTP_429_PATTERN.search(blob) is not None


def is_model_at_capacity(*texts: str | None) -> bool:
    return MODEL_AT_CAPACITY_PATTERN in _blob(texts).lower()


def parse_retry_after_ms(*texts: str | None) -> int | None:
    """Backoff in ms from a seconds-valued Retry-After, else None (caller applies the
    default); minutes/hours and HTTP-date forms are rejected, not misread."""
    match = _RETRY_AFTER_PATTERN.search(_blob(texts))
    if match is None or (match.group(2) or "").lower() not in _SECOND_UNITS:
        return None
    return int(match.group(1)) * 1000


def is_usage_limit(*texts: str | None) -> bool:
    """A plan usage limit may reset days later; no short backoff can be assumed."""
    return "usage limit" in _blob(texts).lower()


# codex-cli 0.154.0 states a usage-limit reset as a clock time with no zone, either
# `try again at Sep 19th, 2026 8:37 AM.` or `try again at 12:39 PM.` (both captured
# 2026-09-17). The phrase is echoed, not parsed into a delay: without a zone it cannot
# become one. Only a clock-time shape matches, so wording such as `try again at noon.`
# falls back to the generic guidance instead of being labelled a clock time; a zone
# suffix, should codex ever print one, is kept and reported as stated.
# Best-effort, and not reconciled on a codex upgrade (#821): a phrase this grammar no longer
# reads costs the echo only, because the caller gets the same code, the same
# `inspect_and_retry` step and no `retry_after_ms` with or without it. Deciding that the
# failure is a usage limit at all is `is_usage_limit`'s job, which is reconciled.
USAGE_LIMIT_RESET_MAX_CHARS = 64
_RESET_DATE = r"(?:[A-Za-z]{3,9}\.?\s+\d{1,2}(?:st|nd|rd|th)?,?\s+(?:\d{4}\s+)?)?"
_RESET_CLOCK = r"\d{1,2}:\d{2}(?::\d{2})?(?:\s*[AaPp]\.?[Mm])?"
_RESET_ZONE = r"(?:[ \t]*(?-i:UTC|GMT|Z|[A-Z]{2,5}|[+-]\d{2}:?\d{2})\b)?"
_USAGE_LIMIT_RESET_PATTERN = re.compile(
    r"try\s+again\s+at\s+(?P<when>"
    + _RESET_DATE
    + _RESET_CLOCK
    + r")(?P<zone>"
    + _RESET_ZONE
    + r")",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class UsageLimitReset:
    """The reset phrase codex printed after `try again at`, sanitized and bounded, and
    whether it named a time zone (codex-cli 0.154.0 never has)."""

    when: str
    zone_stated: bool


def parse_usage_limit_reset(*texts: str | None) -> UsageLimitReset | None:
    """The clock-time reset phrase after `try again at`, else None. Relative delays
    (`try again in ...`) belong to :func:`parse_retry_after_ms`."""
    match = _USAGE_LIMIT_RESET_PATTERN.search(_blob(texts))
    if match is None:
        return None
    zone = match.group("zone").strip()
    when = redaction.sanitize_echo(f"{match.group('when').strip()} {zone}".strip())
    if not when:
        return None
    return UsageLimitReset(when=when[:USAGE_LIMIT_RESET_MAX_CHARS], zone_stated=bool(zone))


# --- The SDK contract -------------------------------------------------------------------
# Wire prose that would contradict this contract. The sibling-name canaries live in amicus's
# own union (tests/test_surface_honesty.py); here only the mechanism claims.
FORBIDDEN_SURFACE_PHRASES = ("applies the diff to your working tree", "--dangerously-bypass")

CONTRACT = _pc.BackendContract(
    backend_id="codex",
    display_name="Codex",
    bin_name=CODEX_BIN,
    env_prefix="AMICUS_CODEX_",
    exec_argv_prefix=EXEC_SUBCOMMAND,
    always_send_flags=tuple(sorted(ALWAYS_SEND_FLAGS)),
    help_gated_flags=tuple(sorted(HELP_GATED_FLAGS)),
    forbidden_surface_phrases=FORBIDDEN_SURFACE_PHRASES,
    supported_features=frozenset({"adversarial_review", "delegate", "usage_accounting"}),
    readonly_honesty_statement=(
        "Read-only runs under codex's --sandbox read-only OS sandbox. Redaction of "
        "gathered diffs and returned output is best-effort defense-in-depth; it never "
        f"covers supplied inputs or files Codex reads itself. {READ_SCOPE_FACT} "
        f"{APPROVAL_POLICY_FACT} {DISABLED_FEATURES_FACT}"
    ),
    implicit_context_disclosure=IMPLICIT_CONTEXT_DISCLOSURE,
    structured_output="argv_flag",
    model_catalog=_pc.ModelCatalog(
        strategy="cache_with_static_fallback",
        model_identifier_authority="advisory",
        effort_metadata_authority="advisory",
    ),
    isolation_policy=_pc.IsolationPolicy.SANDBOX_FLAG,
    needs_orphan_sweep=False,
    effort_silently_ignored_upstream=False,
    effort_validation="shape_only",
    usage_event_markers=USAGE_EVENT_MARKERS,
    failure_signatures=_pc.FailureSignatures(
        auth=tuple(f"(?i){p.pattern}" for p in AUTH_FAILURE_PATTERNS),
        contract_drift=tuple(f"(?i){re.escape(p)}" for p in CONTRACT_DRIFT_STDERR_PATTERNS),
        rate_limited=tuple(f"(?i){re.escape(p)}" for p in RATE_LIMIT_PATTERNS),
    ),
)
