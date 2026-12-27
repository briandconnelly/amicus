"""Build the `codex exec` argv, run the free probes, and classify a failed run into an
SDK ClassifiedFailure (ported from codex-in-claude `codex.py`)."""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING

from amicus.backends.codex import contract, normalize
from amicus.backends.codex.config import (
    EXTRA_SETTING_FLAGS_MIN_VERSION,
    ExtraArgs,
    isolation_flags,
)
from amicus.schemas import instructions
from amicus.sdk.backend.protocol import ClassifiedFailure, RepairHint
from amicus.sdk.conventions import preflight
from amicus.sdk.core import redaction, runtime

if TYPE_CHECKING:  # pragma: no cover
    from collections.abc import Callable

    from amicus.sdk.conventions.preflight import FlagSupport
    from amicus.sdk.core.runtime import CommandRun


def _gate_optional(
    tokens: list[str], fs: FlagSupport, keep: frozenset[str] = frozenset()
) -> tuple[list[str], list[str]]:
    """Drop help-gated flags the CLI does not advertise, except those in `keep`."""
    kept: list[str] = []
    dropped: list[str] = []
    i = 0
    while i < len(tokens):
        token = tokens[i]
        takes_value = contract.HELP_GATED_FLAGS.get(token)
        if takes_value is not None and token not in keep and not preflight.is_supported(token, fs):
            dropped.append(token)
            i += 2 if takes_value else 1
            continue
        kept.append(token)
        i += 1
    return kept, dropped


def build_exec_command(
    *,
    codex_bin: str,
    cwd: str,
    sandbox: str,
    isolation: str,
    output_last_message_path: str,
    model: str | None = None,
    reasoning_effort: str | None = None,
    developer_instructions: str | None = None,
    output_schema_path: str | None = None,
    skip_git_repo_check: bool = False,
    extra_args: tuple[str, ...] = (),
    flag_support: FlagSupport,
    require_model_flag: bool = False,
) -> tuple[list[str], list[str]]:
    """The `codex exec` invocation; the prompt rides stdin (trailing `-`). Returns
    (argv, dropped_help_gated_flags). Plugin-owned tokens precede operator extra args;
    The approval pin is a `-c` override on every run, so `--strict-config` rides on every
    run too. A reasoning effort is always sent, by the flag where `flag_support` shows the
    installed codex declares it and by its `-c` key otherwise, so it is never among the
    dropped flags."""
    tokens = [codex_bin, *contract.EXEC_SUBCOMMAND, "--json", "--sandbox", sandbox, "--cd", cwd]
    tokens += ["--output-last-message", output_last_message_path, "--ephemeral"]
    for feature in contract.MODEL_RUN_DISABLED_FEATURES:
        tokens += [contract.DISABLE_FEATURE_FLAG, feature]
    tokens += [
        "-c",
        f"{contract.APPROVAL_POLICY_CONFIG_KEY}={contract.APPROVAL_POLICY_PINNED_VALUE}",
    ]
    tokens += web_search_tokens(flag_support)
    if sandbox == contract.SANDBOX_WORKSPACE_WRITE:
        tokens += ["-c", f"{contract.WORKSPACE_WRITE_NETWORK_ACCESS_CONFIG_KEY}=false"]
        tokens += ["-c", f"{contract.WORKSPACE_WRITE_WRITABLE_ROOTS_CONFIG_KEY}=[]"]
    tokens += isolation_flags(isolation)
    if skip_git_repo_check:
        tokens += ["--skip-git-repo-check"]
    if output_schema_path:
        tokens += ["--output-schema", output_schema_path]
    if model:
        tokens += [contract.MODEL_FLAG, model]
    if reasoning_effort is not None:
        tokens += effort_tokens(reasoning_effort, flag_support)
    if developer_instructions is not None:
        tokens += [
            "-c",
            f"{contract.DEVELOPER_INSTRUCTIONS_CONFIG_KEY}="
            + json.dumps(instructions.compose(developer_instructions), ensure_ascii=False),
        ]
    # The approval pin is a `-c` on every run, so every run is strict (#650).
    tokens += [contract.STRICT_CONFIG_FLAG]
    keep = frozenset({contract.MODEL_FLAG}) if require_model_flag and model else frozenset()
    cmd, dropped = _gate_optional(tokens, flag_support, keep)
    cmd += list(extra_args)
    cmd += [contract.STDIN_PROMPT]
    return cmd, dropped


def effort_tokens(reasoning_effort: str, flag_support: FlagSupport) -> list[str]:
    """The argv tokens that carry a reasoning effort: codex 0.180's `--effort`, as one
    attached token, where the help was read and declares it, else the `-c` key every
    supported minor reads (#803)."""
    if preflight.is_declared(contract.EFFORT_FLAG, flag_support):
        return [f"{contract.EFFORT_FLAG}={reasoning_effort}"]
    # TOML-string-encoded (JSON string syntax is valid TOML); ensure_ascii=False keeps astral
    # characters scalar.
    return [
        "-c",
        f"{contract.MODEL_REASONING_EFFORT_CONFIG_KEY}="
        f"{json.dumps(reasoning_effort, ensure_ascii=False)}",
    ]


def web_search_tokens(flag_support: FlagSupport) -> list[str]:
    """The argv tokens that pin built-in web search off: codex 0.180's `--web-search`, as
    one attached token, where the help was read and declares it, else the `-c` key (#805)."""
    if preflight.is_declared(contract.WEB_SEARCH_FLAG, flag_support):
        return [f"{contract.WEB_SEARCH_FLAG}={contract.WEB_SEARCH_PINNED_MODE}"]
    return ["-c", f'{contract.WEB_SEARCH_CONFIG_KEY}="{contract.WEB_SEARCH_PINNED_MODE}"']


def plugin_config_keys_for(
    *, sandbox: str, reasoning_effort: str | None, developer_instructions: str | None
) -> frozenset[str]:
    """The config KEYS amicus sets for a run of this shape: by `-c`, or for the effort by
    the flag that replaces its key where codex has one. Which carrier a run used is not
    needed to attribute a rejection: the operator cannot set any of these keys, and a value
    in the user's own file is told apart by the value codex names."""
    keys: set[str] = {contract.APPROVAL_POLICY_CONFIG_KEY, contract.WEB_SEARCH_CONFIG_KEY}
    if sandbox == contract.SANDBOX_WORKSPACE_WRITE:
        keys.add(contract.WORKSPACE_WRITE_NETWORK_ACCESS_CONFIG_KEY)
        keys.add(contract.WORKSPACE_WRITE_WRITABLE_ROOTS_CONFIG_KEY)
    if reasoning_effort is not None:
        keys.add(contract.MODEL_REASONING_EFFORT_CONFIG_KEY)
    if developer_instructions is not None:
        keys.add(contract.DEVELOPER_INSTRUCTIONS_CONFIG_KEY)
    return frozenset(keys)


# --- free probes -------------------------------------------------------------------------------


def codex_version(binary: str, timeout_seconds: int = 10) -> str | None:
    """Raw `codex --version` output (the IDENTITY version parsing reads), or None."""
    run = runtime.run_sync_capture(
        [binary, *contract.VERSION_ARGS], timeout_seconds=timeout_seconds
    )
    if run.binary_missing or run.exit_code != 0:
        return None
    return run.stdout.strip() or None


async def codex_version_async(binary: str, *, cwd: str, timeout_seconds: int = 10) -> str | None:
    """`codex_version`, cancellable: the requirements gate runs it on the event loop (#713)."""
    # stdin_text="": EOF, never the server's own stdin (the MCP stdio channel).
    run = await runtime.run_async(
        [binary, *contract.VERSION_ARGS], cwd, timeout_seconds, stdin_text=""
    )
    if run.binary_missing or run.timed_out or run.exit_code != 0:
        return None
    if run.stdout_truncated or run.stdout_capture_failed:
        # A partial line could read as a legacy release and waive the probe: unknown instead.
        return None
    return run.stdout.strip() or None


def login_status(binary: str, timeout_seconds: int = 10) -> tuple[bool | None, str | None]:
    """(logged_in, status detail). None when the probe could not answer."""
    run = runtime.run_sync_capture(
        [binary, *contract.LOGIN_STATUS_ARGS], timeout_seconds=timeout_seconds
    )
    if run.binary_missing or run.timed_out:
        return None, None
    if run.exit_code != 0:
        if contract.is_auth_failure(run.stdout, run.stderr):
            return False, "Codex reports no authenticated session; run `codex login`."
        diagnostic = next(
            (
                safe_echo(line.strip())
                for text in (run.stderr, run.stdout)
                for line in text.splitlines()
                if line.strip()
            ),
            None,
        )
        if diagnostic:
            return None, f"Codex login status probe failed: {diagnostic}"
        return None, "Codex login status probe failed without diagnostic output."
    blob = f"{run.stdout}\n{run.stderr}".lower()
    if contract.LOGIN_METHOD_CHATGPT.lower() in blob:
        method = "ChatGPT"
    elif contract.LOGIN_METHOD_API_KEY.lower() in blob:
        method = "API key"
    else:
        method = None
    detail = (
        f"Codex reports an authenticated session ({method})."
        if method
        else "Codex reports an authenticated session."
    )
    return True, detail


def approval_pin_refusal(reason: str, detail: str) -> ClassifiedFailure:
    return ClassifiedFailure(
        code=contract.APPROVAL_PIN_OVERRIDDEN_CODE,
        detail=f"{detail} No model call was made.",
        details={"reason": reason},
    )


def _memories_pin_refusal() -> ClassifiedFailure:
    return ClassifiedFailure(
        code=contract.FEATURE_PIN_OVERRIDDEN_CODE,
        detail=(
            "An administrator's codex requirements turn codex's memories feature on, which "
            "overrides amicus's disable, so codex could load saved memories into the run. No "
            "model call was made."
        ),
        details={"reason": contract.MEMORIES_REQUIRED_REASON},
    )


def _startup_config_load_failure(found: contract.StartupConfigLoadFailure) -> ClassifiedFailure:
    """The probe could not load a config file (#804): the run is still refused, but as the
    user's config to fix, located by the file and line codex reported and nothing else."""
    where = f"{safe_echo(found.source_path)}:{found.line}"
    return _user_config_rejected(
        f"codex could not load its configuration ({where}), so amicus could not read "
        "codex's managed requirements and started no run. No model call was made.",
        "Fix or remove the setting on that line of the file, then rerun; codex's own "
        "message is withheld because it can quote the file. backend_options.isolation does "
        "not help here: amicus reads codex's requirements before every run, and that read "
        "loads the file whatever the isolation says.",
    )


def feature_pin_refusal(reason: str, detail: str) -> ClassifiedFailure:
    return ClassifiedFailure(
        code=contract.FEATURE_PIN_OVERRIDDEN_CODE,
        detail=f"{detail} No model call was made.",
        details={"reason": reason},
    )


_ENABLED_FEATURE_RISK: dict[str, str] = {
    contract.REMOTE_PLUGIN_FEATURE: (
        "codex could offer the run third-party connectors, a network side-effect channel "
        "outside the sandbox"
    ),
    contract.MEMORIES_FEATURE: "codex could load saved memories into the run",
}


def _operator_override_rejection(
    key: str | None, extra_args: tuple[str, ...]
) -> ClassifiedFailure | None:
    """A probe's config rejection as the operator's to fix, when the key codex names is one
    their AMICUS_CODEX_EXTRA_ARGS set, spelled as they wrote it, or a dot-boundary ancestor
    of one: codex names only the first segment it does not know of a dotted key, and the
    parent of one whose value it cannot place (#722). Else None, and the probe's own
    classification stands. Never a descendant: codex merges an override into the table a
    config file wrote, so a refusal below an operator's key can be the file's. The run sends
    the same override and codex would refuse it the same way. Never for a key amicus pins,
    and only the key codex named is echoed, never a value."""
    if key is None or _covers_plugin_owned_key(key):
        return None
    if not any(
        own == key or own.startswith(key + ".") for own in contract.operator_config_keys(extra_args)
    ):
        return None
    return _extra_args_rejected([key])


async def check_resolved_features(
    binary: str, *, cwd: str, env: dict[str, str], extra_args: tuple[str, ...] = ()
) -> ClassifiedFailure | None:
    """Refuse pre-spend when codex resolves on a feature in REFUSED_WHEN_ENABLED despite the
    disables every run sends (#812, #815): some layer above the command line, managed
    requirements or a legacy managed_config.toml, has overridden them.

    Runs on every supported release. Any outcome other than a well-formed listing fails
    closed, and nothing the probe printed is echoed: its stderr can quote a config file. A
    feature flag codex no longer knows is reported as the contract drift it is, since the
    run sends the same flag. Async and cancellable, as check_managed_requirements is.
    """
    run = await runtime.run_async(
        [binary, *contract.features_probe_args(extra_args)],
        cwd,
        contract.REQUIREMENTS_PROBE_TIMEOUT_SECONDS,
        stdin_text="",
        env=env,
        max_output_bytes=contract.REQUIREMENTS_PROBE_MAX_BYTES,
    )
    unconfirmed = "so amicus cannot confirm that the features it disables stay off."
    if run.binary_missing:
        return feature_pin_refusal(
            "probe_failed", f"codex's feature-state probe could not be started, {unconfirmed}"
        )
    if run.timed_out:
        return feature_pin_refusal(
            "probe_timeout", f"codex's feature-state probe timed out, {unconfirmed}"
        )
    if run.exit_code != 0:
        # By line: codex can print a warning of its own ahead of the error.
        lines = [line.strip() for line in run.stderr.splitlines()]
        # Before the bootstrap line, which this message opens with when a value is refused:
        # an override the operator sent is theirs to fix, not a file's.
        theirs = _operator_override_rejection(
            contract.parse_features_probe_override_rejection(run.stderr), extra_args
        )
        if theirs is not None:
            return theirs
        # Before the feature-flag wording, which is searched on every line: this message
        # goes on to quote the user's file, and a line there can look like a diagnostic.
        if contract.BOOTSTRAP_CONFIG_FAILURE_LINE in lines:
            return _user_config_rejected(
                "codex could not load its configuration, so amicus could not read the "
                "feature state codex resolves and started no run. No model call was made.",
                "Run `codex features list` to see the setting codex rejects, fix or remove "
                "it, then rerun; codex's own message is withheld because it can quote the "
                "file. backend_options.isolation does not help here: amicus reads codex's "
                "feature state before every run, and that read loads the file whatever the "
                "isolation says.",
            )
        unknown = next(
            (
                line.removeprefix(contract.UNKNOWN_FEATURE_FLAG_MARKER).lstrip(": ")
                for line in lines
                if line.startswith(contract.UNKNOWN_FEATURE_FLAG_MARKER)
            ),
            None,
        )
        if unknown is not None:
            # The run sends the same flags and codex would refuse it the same way: blame the
            # operator's entry only when the name is one they passed as a feature and not
            # one amicus sends. Only such a name is echoed, never another token or value.
            theirs = (
                unknown in contract.operator_feature_names(extra_args)
                and unknown not in contract.MODEL_RUN_DISABLED_FEATURES
            )
            return _extra_args_rejected([unknown]) if theirs else _contract_changed()
        return feature_pin_refusal(
            "probe_failed",
            f"codex's feature-state probe exited {run.exit_code}, {unconfirmed}",
        )
    if run.stdout_truncated or run.stdout_capture_failed:
        return feature_pin_refusal(
            "probe_malformed", "codex's feature-state probe output was too large to read."
        )
    resolved = contract.parse_resolved_features(run.stdout)
    if resolved is None:
        return feature_pin_refusal(
            "probe_malformed",
            f"codex's feature-state probe output did not have the expected shape, {unconfirmed}",
        )
    for feature, reason in contract.REFUSED_WHEN_ENABLED.items():
        if resolved[feature]:
            return feature_pin_refusal(
                reason,
                f"codex resolves its {feature} feature on despite amicus's disable, so a "
                "layer codex ranks above the command line (an administrator's managed "
                "requirements or a legacy managed_config.toml) overrides it and "
                f"{_ENABLED_FEATURE_RISK[feature]}.",
            )
    return None


async def check_managed_requirements(
    binary: str, *, cwd: str, env: dict[str, str], extra_args: tuple[str, ...] = ()
) -> ClassifiedFailure | None:
    """Refuse pre-spend when codex's managed requirements disallow the approval pin (#672) or
    force on the memories feature amicus disables (#812).

    The caller has ruled out only a legacy release without the probe. Any probe outcome
    other than a well-formed answer fails closed: a run whose pin cannot be
    confirmed is not started. Only the allowlist is ever echoed, and for a config file codex
    could not load the file and line it named, never the rest of the probe's output.
    Async so a job cancel kills the probe's process group rather than waiting out its
    timeout (#713); cancellation propagates and is never read as a refusal.
    """
    run = await runtime.run_async(
        [binary, *contract.requirements_probe_args(extra_args)],
        cwd,
        contract.REQUIREMENTS_PROBE_TIMEOUT_SECONDS,
        stdin_text="",
        env=env,
        max_output_bytes=contract.REQUIREMENTS_PROBE_MAX_BYTES,
    )
    if run.binary_missing:
        # The sentinel covers every spawn OSError, and the run resolves its binary again, so
        # a probe that could not start is never read as success (#712 review).
        return approval_pin_refusal(
            "probe_failed",
            "codex's managed-requirements probe could not be started, so amicus cannot "
            "confirm that its approval and memories pins hold.",
        )
    if run.timed_out:
        return approval_pin_refusal(
            "probe_timeout",
            "codex's managed-requirements probe timed out, so amicus cannot confirm that "
            "its approval and memories pins hold.",
        )
    if run.exit_code != 0:
        if not (run.stdout_truncated or run.stdout_capture_failed):
            unloadable = contract.parse_startup_config_load_failure(run.stdout)
            if unloadable is not None:
                return _startup_config_load_failure(unloadable)
            # The same failure with no file named is an override codex refused.
            theirs = _operator_override_rejection(
                contract.parse_startup_probe_override_rejection(run.stdout), extra_args
            )
            if theirs is not None:
                return theirs
        return approval_pin_refusal(
            "probe_failed",
            f"codex's managed-requirements probe exited {run.exit_code}, so amicus cannot "
            "confirm that its approval and memories pins hold.",
        )
    if run.stdout_truncated or run.stdout_capture_failed:
        return approval_pin_refusal(
            "probe_malformed",
            "codex's managed-requirements probe output was too large to read.",
        )
    found = contract.parse_managed_requirements(run.stdout)
    if found is None:
        return approval_pin_refusal(
            "probe_malformed",
            "codex's managed-requirements probe output did not have the expected shape, so "
            "amicus cannot confirm that its approval and memories pins hold.",
        )
    allowed = found.allowed_approval_policies
    if allowed is not None and contract.NEVER_APPROVAL_POLICY not in allowed:
        shown = ", ".join(safe_echo(json.dumps(v)) for v in allowed[:8]) or "none"
        return approval_pin_refusal(
            "disallowed",
            "An administrator's codex requirements disallow approval_policy=never (allowed: "
            f"{shown}), so codex would replace amicus's pin and could grant escalations.",
        )
    return _memories_pin_refusal() if found.forces_memories else None


_ECHO_MAX_CHARS = 200
_ECHO_TRUNC_MARKER = "…[truncated]"


def _bounded_echo(text: str) -> str:
    if len(text) <= _ECHO_MAX_CHARS:
        return text
    return text[: _ECHO_MAX_CHARS - len(_ECHO_TRUNC_MARKER)] + _ECHO_TRUNC_MARKER


def safe_echo(text: str | None) -> str:
    """Sanitize (strip controls, redact) then bound a single-token echoed span."""
    return _bounded_echo(redaction.sanitize_echo(text))


def version_display(version: str | None) -> str | None:
    """The bounded, sanitized DISPLAY copy of a version string; None when nothing survives."""
    return safe_echo(version) or None


# --- classification ----------------------------------------------------------------------------

_CAPTURE_FAILED_TIMEOUT_MESSAGE = (
    "codex exceeded the timeout, and amicus's output capture failed mid-run (a capture "
    "thread died). Codex may have been blocked on an undrained pipe rather than slow, so this "
    "may be a bridge fault rather than a model timeout."
)
_CAPTURE_FAILED_TIMEOUT_ALTERNATIVE = (
    "Retry the same call once first: if the capture failure caused this timeout, the retry "
    "may finish normally. If it times out again without this notice, treat it as an ordinary "
    "timeout — prefer the matching async tool, or narrow the task; raising timeout_seconds "
    "helps only within the host's own tool-call limit. Each retry is a new paid run."
)
_CAPTURE_FAILED_EXIT_NOTE = (
    " (amicus's output capture failed mid-run, so part of codex's output may have been lost "
    "and this diagnosis may be incomplete)"
)
_IGNORE_CONFIG_LAST_RESORT = (
    "As a last resort, backend_options.isolation='ignore-config' "
    "skips your config file for the run — but it drops ALL of it (model provider, MCP "
    "servers, and every other setting), so prefer fixing the setting."
)
_CONFIG_VALUE_REPAIR_TAIL = (
    "Remove or change the setting in your Codex config — checking any operator-selected "
    "profile too — then rerun. " + _IGNORE_CONFIG_LAST_RESORT
)


def _contract_changed() -> ClassifiedFailure:
    return ClassifiedFailure(
        code="cli_contract_changed",
        detail=(
            "codex rejected a flag or value amicus sent — its CLI contract likely changed "
            "for your installed version."
        ),
    )


def _extra_args_rejected(matched: list[str], extra: ExtraArgs | None = None) -> ClassifiedFailure:
    named = ", ".join(safe_echo(d) for d in matched) if matched else "AMICUS_CODEX_EXTRA_ARGS"
    # A flag codex gained in 0.180 for a setting that was a `-c` key until then (#806): an
    # older codex refuses it, and a newer one refuses a value it does not list.
    newer = [d for d in matched if extra is not None and d in extra.setting_flags]
    since = ""
    if newer:
        since = (
            f" {', '.join(newer)} is a codex {EXTRA_SETTING_FLAGS_MIN_VERSION}+ flag: an "
            "older codex refuses it and takes the same setting as a -c key, and a codex "
            "that has it refuses a value it does not list."
        )
    return ClassifiedFailure(
        code="extra_args_rejected",
        detail=(
            f"codex rejected an argument from AMICUS_CODEX_EXTRA_ARGS ({named}) — the "
            "passthrough option/config key/profile is not accepted by your installed codex."
        ),
        repair=RepairHint(
            next_step="correct_config",
            alternative=(
                f"Fix or remove the offending entry ({named}) in AMICUS_CODEX_EXTRA_ARGS; "
                "this is operator config, NOT a contract drift. Verify the option against "
                f"`codex --help` / `codex exec --help` for your installed version.{since}"
            ),
        ),
    )


def _user_config_rejected(detail: str, alternative: str | None = None) -> ClassifiedFailure:
    return ClassifiedFailure(
        code="user_config_rejected",
        detail=detail,
        repair=RepairHint(next_step="correct_config", alternative=alternative)
        if alternative
        else None,
    )


def _covers_plugin_owned_key(key: str) -> bool:
    # Case-sensitive, as codex's own key matching is: an operator's `MODEL_REASONING_EFFORT.x`
    # is not amicus's lowercase pin.
    return any(
        owned == key or owned.startswith(key + ".") for owned in contract.PLUGIN_OWNED_CONFIG_KEYS
    )


def _strict_config_failure(
    rejection: contract.StrictConfigRejection, extra: ExtraArgs
) -> ClassifiedFailure:
    if rejection.origin == "override":
        # A reported key that is, or is an ancestor of, a key amicus pins blames amicus first:
        # codex names only the first unknown segment of a dotted key (#722).
        if _covers_plugin_owned_key(rejection.key):
            return _contract_changed()
        if extra.owns_config_key(rejection.key, ancestors=True):
            return _extra_args_rejected([rejection.key])
        return _contract_changed()
    if extra.owns_profile_file(rejection.source_path):
        return _extra_args_rejected([rejection.key])
    where = safe_echo(rejection.source_path) or "your Codex config"
    line = f":{rejection.line}" if rejection.line is not None else ""
    return _user_config_rejected(
        f"codex refused to start: your Codex config sets `{safe_echo(rejection.key)}`, which "
        f"this codex version does not recognize ({where}{line}). No model call was made."
    )


def _config_value_failure(
    key: str,
    *,
    what_is_wrong: str,
    alternative: str,
    extra: ExtraArgs,
    plugin_config_keys: frozenset[str],
) -> ClassifiedFailure:
    if key in plugin_config_keys:
        return _contract_changed()
    if extra.owns_config_key(key):
        return _extra_args_rejected([key])
    caveat = ""
    if extra.profile_names:
        selected = ", ".join(safe_echo(n) for n in extra.profile_names)
        caveat = (
            f" The setting may instead come from the operator profile selected by "
            f"AMICUS_CODEX_EXTRA_ARGS ({selected}), which amicus cannot inspect — check there too."
        )
    return _user_config_rejected(
        f"codex refused to start: your Codex config sets `{safe_echo(key)}` {what_is_wrong} "
        f"Remove or change that setting.{caveat} No model call was made.",
        alternative,
    )


def _config_file_value_failure(
    rejection: contract.InvalidConfigFileValue, extra: ExtraArgs
) -> ClassifiedFailure:
    """An invalid VALUE in a config file codex loaded (#804). codex names the file and the
    line and not the key, and the value is the user's own text, so neither is reported."""
    expected = safe_echo(rejection.expected)
    wrong = (
        f"a value this codex version does not accept (expected one of {expected})"
        if rejection.kind == "unknown_variant"
        else f"a value of the wrong type (expected {expected})"
    )
    where = f"{safe_echo(rejection.source_path)}:{rejection.line}"
    profile = extra.profile_for_file(rejection.source_path)
    if profile is not None:
        named = safe_echo(profile)
        return ClassifiedFailure(
            code="extra_args_rejected",
            detail=(
                f"codex refused to start: the profile selected by AMICUS_CODEX_EXTRA_ARGS "
                f"({named}) sets {wrong} at {where}. No model call was made."
            ),
            repair=RepairHint(
                next_step="correct_config",
                alternative=(
                    f"Fix the setting on that line of the profile's file, or remove the "
                    f"profile ({named}) from AMICUS_CODEX_EXTRA_ARGS; this is operator "
                    "config, NOT a contract drift. codex reports the line, not the key."
                ),
            ),
        )
    return _user_config_rejected(
        f"codex refused to start: your Codex config sets {wrong} at {where}. "
        "No model call was made.",
        "Change or remove the setting on that line of the file, then rerun; codex reports "
        "the line, not the key. " + _IGNORE_CONFIG_LAST_RESORT,
    )


def _descriptor_in_blob(descriptor: str, blob: str) -> bool:
    pattern = rf"(?<![\w-]){re.escape(descriptor)}(?![\w-])"
    return re.search(pattern, blob, re.IGNORECASE) is not None


def _extra_args_drift_match(extra: ExtraArgs, *texts: str | None) -> list[str] | None:
    """The operator's descriptors a rejection names anywhere in its text. A setting flag is
    left out: it is blamed only by `_rejected_setting_flag`, on the line where clap names
    what it refused, because clap also names flags it merely suggests (`tip: a similar
    argument exists: '--verbosity'`)."""
    if not extra.configured or not extra.valid or not extra.descriptors:
        return None
    blob = "\n".join(t for t in texts if t)
    matched = [
        d
        for d in extra.descriptors
        if d not in extra.setting_flags and _descriptor_in_blob(d, blob)
    ]
    return matched or None


# clap's opening line for a flag it does not know and for a value it will not take, as
# codex-cli 0.152.0 and 0.179.0 printed the first and 0.180.0 the second for the flags
# AMICUS_CODEX_EXTRA_ARGS admits (#806). The quoted value is the operator's own text.
# A flag with a value parser of its own adds `: <reason>` to the second, as 0.180.0 does for
# an empty `--effort`; no flag the variable admits was seen to, and the reason is not read.
# With a reason the line no longer ends at the flag, so that form is read only where
# nothing on the line spells a second `' for '--flag`: the flag is then the first one named,
# and a value or a reason written to look like another refusal cannot move the blame.
# The form without a reason ends at its flag, so the flag is the last one named, but only
# where nothing before it reads as a flag followed by a reason: a line that does is a
# reasoned refusal of that earlier flag just as well, and neither flag is blamed.
_CLAP_NO_SECOND_FLAG = r"(?:(?!' for '--)[^\n])*"
_CLAP_NO_REASONED_FLAG = r"(?:(?!' for '--[a-z][a-z-]* <[A-Z_]+>': )[^\n])*"
_CLAP_REFUSED_FLAG = re.compile(
    r"\Aerror: (?:unexpected argument '(?P<unknown>--[a-z][a-z-]*)' found[ \t\r]*$"
    rf"|invalid value '{_CLAP_NO_REASONED_FLAG}' for '(?P<valued>--[a-z][a-z-]*) <[A-Z_]+>'"
    r"[ \t\r]*$"
    rf"|invalid value '{_CLAP_NO_SECOND_FLAG}' for '(?P<reasoned>--[a-z][a-z-]*) <[A-Z_]+>'"
    rf": {_CLAP_NO_SECOND_FLAG}$)",
    re.MULTILINE,
)


def _rejected_setting_flag(extra: ExtraArgs, stderr: str | None) -> str | None:
    """The operator's setting flag clap refused, read from the first line of stderr alone."""
    if not (extra.configured and extra.valid and extra.setting_flags and stderr):
        return None
    found = _CLAP_REFUSED_FLAG.match(stderr)
    if found is None:
        return None
    flag = found.group("unknown") or found.group("valued") or found.group("reasoned")
    return flag if flag in extra.setting_flags else None


def _mask_setting_values(extra: ExtraArgs, text: str) -> str:
    """`text` without the operator's setting-flag values: a diagnostic amicus does not
    recognise is passed on, and may quote one."""
    if not (extra.configured and extra.valid):
        return text
    for value in extra.setting_values():
        text = re.sub(rf"(?<![\w-]){re.escape(value)}(?![\w-])", "<value>", text)
    return text


def _usage_limit_failure(reset: contract.UsageLimitReset | None) -> ClassifiedFailure:
    """A plan usage limit with no relative delay: never a guessed backoff (#165). codex
    states the reset as a clock time, so it is echoed for the caller to read rather than
    converted into retry_after_ms; the zone caveat is stated only when the phrase names
    none."""
    if reset is None:
        return ClassifiedFailure(
            code="codex_rate_limited",
            detail="codex hit a usage limit; the retry delay is unknown.",
            repair=RepairHint(
                next_step="inspect_and_retry",
                alternative=(
                    "Check Codex's usage-limit message or account usage settings for the "
                    "reset time, then retry once quota is available. Do not automatically "
                    "retry on a short timer; amicus could not determine the delay."
                ),
            ),
        )
    lifts = f"codex reported the limit lifts at {reset.when}"
    caveat = "" if reset.zone_stated else " (a clock time with no time zone stated)"
    return ClassifiedFailure(
        code="codex_rate_limited",
        detail=f"codex hit a usage limit; {lifts}{caveat}, so the retry delay is unknown.",
        details={"reason": lifts},
        repair=RepairHint(
            next_step="inspect_and_retry",
            alternative=(
                f"Codex reported the limit lifts at {reset.when}{caveat}; confirm it against "
                "account usage settings, then retry once quota is available. Do not "
                "automatically retry on a short timer; amicus could not determine the delay."
            ),
        ),
    )


def classify_failure(
    run: CommandRun,
    *,
    events: str | None,
    extra_args: ExtraArgs,
    reasoning_effort: str | None,
    sanitize: Callable[[str], str] | None,
    plugin_config_keys: frozenset[str],
) -> ClassifiedFailure:
    """Map a non-success run into the shared taxonomy. Order: binary missing → timeout →
    the four config-parse grammars (stderr only, ahead of the substring matchers they could
    satisfy) → auth → drift (with effort/operator attribution) → rate limit → nonzero_exit.
    `sanitize` replaces the generic branch's sanitizer (delegate passes the worktree-aware
    one) and runs BEFORE the 300-char cut."""
    if run.binary_missing:
        return ClassifiedFailure(
            code="codex_not_found",
            detail="The `codex` CLI was not found; run amicus_backends for the resolution detail.",
        )
    if run.timed_out:
        if run.capture_failed:
            return ClassifiedFailure(
                code="timeout",
                detail=_CAPTURE_FAILED_TIMEOUT_MESSAGE,
                # The hint says to retry the same call once, so the flag agrees with it
                # (#245); the shared rule marks every other timeout non-temporary.
                retryable=True,
                repair=RepairHint(
                    next_step="retry_after_delay", alternative=_CAPTURE_FAILED_TIMEOUT_ALTERNATIVE
                ),
            )
        return ClassifiedFailure(code="timeout", detail="codex exceeded the timeout.")
    # stdout/last_message contain model prose and tool output, not just diagnostics.
    diagnostics = normalize.failure_diagnostics(events or run.stdout)
    event_error = normalize.extract_error_message(diagnostics)
    # Before the unknown-key grammar, which searches every line: this message ends in an
    # excerpt of the user's file, and a comment there can look like a diagnostic (#804).
    in_file = contract.parse_invalid_config_file_value(run.stderr)
    if in_file is not None:
        return _config_file_value_failure(in_file, extra_args)
    strict = contract.parse_strict_config_rejection(run.stderr)
    if strict is not None:
        return _strict_config_failure(strict, extra_args)
    retired = contract.parse_unsupported_config_setting(run.stderr)
    if retired is not None:
        owned = plugin_config_keys
        named = retired.value.strip('"')
        if (
            retired.key == contract.APPROVAL_POLICY_CONFIG_KEY
            and named != contract.APPROVAL_POLICY_PINNED_VALUE.strip('"')
        ):
            # amicus sends approval_policy on every run, but only ever as "never": a retired
            # value codex names is some other layer's, such as the user's own config (#650).
            owned = owned - {contract.APPROVAL_POLICY_CONFIG_KEY}
        if (
            retired.key == contract.WEB_SEARCH_CONFIG_KEY
            and named != contract.WEB_SEARCH_PINNED_MODE
        ):
            # Likewise the web search pin, which amicus only ever sends as "disabled" (#805).
            owned = owned - {contract.WEB_SEARCH_CONFIG_KEY}
        if retired.key == contract.MODEL_REASONING_EFFORT_CONFIG_KEY and named != reasoning_effort:
            # The same for the effort, whichever carrier took it (#803): a retired value
            # that is not the one this run asked for is the user's own config's.
            owned = owned - {contract.MODEL_REASONING_EFFORT_CONFIG_KEY}
        return _config_value_failure(
            retired.key,
            what_is_wrong=(
                f"to {safe_echo(retired.value)}, which this codex version no longer supports."
            ),
            alternative=(
                "This codex version no longer supports that config VALUE (the key itself is "
                "still recognized, and codex reports no file or line for it). "
                + _CONFIG_VALUE_REPAIR_TAIL
            ),
            extra=extra_args,
            plugin_config_keys=owned,
        )
    invalid = contract.parse_invalid_config_value(run.stderr)
    if invalid is not None:
        expected = safe_echo(invalid.expected)
        what = (
            f"to a value this codex version does not accept (expected one of {expected})."
            if invalid.kind == "unknown_variant"
            else f"to a value of the wrong type (expected {expected})."
        )
        return _config_value_failure(
            invalid.key,
            what_is_wrong=what,
            alternative=(
                "codex refused that config VALUE: the key itself is recognized, but the value "
                "is not one it accepts, and codex reports no file or line for it. "
                + _CONFIG_VALUE_REPAIR_TAIL
            ),
            extra=extra_args,
            plugin_config_keys=plugin_config_keys,
        )
    # Before the auth and drift matchers, which read the whole text: clap quotes the
    # operator's value, and a value can spell anything, `unauthorized` included.
    refused_flag = _rejected_setting_flag(extra_args, run.stderr)
    if refused_flag is not None:
        return _extra_args_rejected([refused_flag], extra_args)
    if reasoning_effort is not None and contract.is_effort_flag_value_rejection(run.stderr):
        # clap names the flag, which only amicus sends, so the value is the caller's. Before
        # the auth matcher, which reads the whole text: clap quotes the value, and a value
        # can spell anything, `unauthorized` included.
        return ClassifiedFailure(
            code="invalid_reasoning_effort",
            detail="codex rejected the requested reasoning_effort before starting a run.",
            details={"field": "reasoning_effort"},
        )
    if contract.is_auth_failure(run.stderr, diagnostics, event_error):
        return ClassifiedFailure(code="codex_auth_required", detail="codex is not authenticated.")
    if contract.is_contract_drift(run.stderr, diagnostics, event_error):
        matched = _extra_args_drift_match(extra_args, run.stderr, diagnostics, event_error)
        if matched is not None and contract.is_reasoning_effort_rejection(*matched):
            return _extra_args_rejected(matched, extra_args)
        if reasoning_effort is not None and contract.is_reasoning_effort_rejection(
            run.stderr, diagnostics, event_error
        ):
            return ClassifiedFailure(
                code="invalid_reasoning_effort",
                detail=(
                    "The Codex backend rejected the requested reasoning_effort for this "
                    "model/account."
                ),
                details={"field": "reasoning_effort"},
            )
        plugin_owns_dash_c = bool(plugin_config_keys)
        if matched is not None and not (plugin_owns_dash_c and set(matched) <= {"-c"}):
            return _extra_args_rejected(matched, extra_args)
        return _contract_changed()
    if contract.is_rate_limited(run.stderr, diagnostics, event_error):
        retry_after = contract.parse_retry_after_ms(run.stderr, diagnostics, event_error)
        if retry_after is None and contract.is_usage_limit(run.stderr, diagnostics, event_error):
            return _usage_limit_failure(
                contract.parse_usage_limit_reset(run.stderr, diagnostics, event_error)
            )
        if retry_after is None:
            retry_after = contract.RATE_LIMIT_DEFAULT_BACKOFF_MS
        if contract.is_model_at_capacity(run.stderr, diagnostics, event_error):
            # codex's own advice is to switch models, so it reaches the caller beside the
            # backoff (#302).
            return ClassifiedFailure(
                code="codex_rate_limited",
                detail="codex reported the selected model is at capacity.",
                retry_after_ms=retry_after,
                repair=RepairHint(
                    next_step="retry_after_delay",
                    alternative=(
                        "The selected model is at capacity, which is usually brief. Retry "
                        "after the delay, or call again with a different model."
                    ),
                ),
            )
        return ClassifiedFailure(
            code="codex_rate_limited",
            detail="codex hit a usage/rate limit.",
            retry_after_ms=retry_after,
        )
    # Masked before it is trimmed: a value may end in a space the trim would take first.
    raw = _mask_setting_values(extra_args, event_error or run.stderr or diagnostics).strip()
    detail = (sanitize(raw) if sanitize is not None else redaction.sanitize_echo_prose(raw))[:300]
    message = f"codex exited {run.exit_code}: {detail}"
    if run.capture_failed:
        message += _CAPTURE_FAILED_EXIT_NOTE
    return ClassifiedFailure(code="nonzero_exit", detail=message)
