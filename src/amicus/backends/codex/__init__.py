"""The Codex backend plugin (M1): `plugin()` assembles the frozen SDK contract, the
adapter, and the amicus-side facts from the AMICUS_CODEX_* environment."""

from __future__ import annotations

from typing import TYPE_CHECKING

from amicus.backends.codex import config as codex_config
from amicus.backends.codex import contract
from amicus.backends.codex.adapter import CodexBackend
from amicus.backends.codex.binary import CodexBinary
from amicus.backends.codex.models import CodexModels
from amicus.backends.codex.options import options_for
from amicus.backends.codex.status import CodexStatus
from amicus.plugin import BackendPlugin
from amicus.sdk.conventions.annotations import AnnotationEffects
from amicus.sdk.conventions.envelope import BackendErrorVocabulary, RepairRule
from amicus.sdk.conventions.preflight import HelpProbe

if TYPE_CHECKING:  # pragma: no cover
    from collections.abc import Mapping

VOCABULARY = BackendErrorVocabulary(
    backend_id="codex",
    display_name="Codex",
    install_hint=(
        "Install the codex CLI (`npm install -g @openai/codex`), then rerun amicus_backends."
    ),
    login_hint="Run `codex login`, then rerun amicus_backends.",
    status_tool="amicus_backends",
)
LOCAL_CODES: dict[str, RepairRule] = {
    "user_config_rejected": RepairRule(
        "correct_config",
        None,
        False,
        "The codex CLI refused to start because of a key or value in your own Codex config; "
        "the message names it. Fix that setting (or pass backend_options.isolation="
        "'ignore-config' to skip your config file for one run), then retry. No model call "
        "was made.",
    ),
    contract.APPROVAL_PIN_OVERRIDDEN_CODE: RepairRule(
        "correct_config",
        None,
        False,
        "Before a run amicus reads codex's managed requirements (an administrator's "
        "requirements.toml, MDM or cloud policy) to confirm that its pins hold, and it refused "
        "this one; details.reason says why. disallowed: they disallow the approval_policy=never "
        "amicus pins, so ask the administrator to allow never. probe_failed, probe_timeout or "
        "probe_malformed: they could not be read, so check that the installed codex runs and is "
        "a version amicus supports. A probe failure can also come from a config.toml "
        "codex cannot load, which the probe reads whatever backend_options.isolation says; "
        "fix it and retry. Or use another backend. No model call was made.",
    ),
    contract.FEATURE_PIN_OVERRIDDEN_CODE: RepairRule(
        "correct_config",
        None,
        False,
        "amicus disables codex's memories and remote_plugin features, and before a run it "
        "reads the feature state codex resolves to confirm that a layer above the command "
        "line (an administrator's requirements.toml, MDM or cloud policy, or a legacy "
        "managed_config.toml) has not turned one back on; it refused this run, and "
        "details.reason says why. memories_required: the managed requirements pin memories "
        "on. memories_enabled or remote_plugin_enabled: codex resolves that feature on "
        "despite the disable. For those three, ask the administrator to remove the setting. "
        "probe_failed, probe_timeout or probe_malformed: the feature state could not be read, "
        "so check that `codex features list` runs and that the installed codex is a version "
        "amicus supports. Or use another backend. No model call was made.",
    ),
}
EGRESS = (
    "Sends your question/task/target/evidence, focus, extra_context and instructions_append "
    "raw, and the secret-redacted diff for reviews and critiques and files a consult's or "
    "critique's context_paths name, to OpenAI via the codex CLI. "
    f"{contract.WEB_SEARCH_FACT} "
    f"{contract.WORKSPACE_WRITE_SCOPE_FACT}"
)
CARRIERS = (
    "The prompt (framing, question/task/target/evidence/diff/packed files, focus, "
    "extra_context) rides the codex process's stdin; instructions_append rides the command "
    "line as the `-c developer_instructions` config override, so it is visible in local "
    "process listings for the run's duration."
)


def plugin(environ: Mapping[str, str] | None = None) -> BackendPlugin:
    cfg = codex_config.load_config(environ)
    binary = CodexBinary(cfg)

    # resolve() is None only for an unusable AMICUS_CODEX_BIN override (codex_bin() raises
    # exactly then), which always means bin_override is set; probe that same
    # already-known-unusable value rather than falling back to a PATH-searched "codex",
    # which would silently ignore the operator's override and spawn the real CLI.
    def token() -> str:
        return binary.resolve() or cfg.bin_override or contract.CODEX_BIN

    # Resolved on every probe, as a run resolves it: `codex` is looked up on PATH each
    # time, and the carrier a run picks for its effort must come from that binary's help.
    help_probe = HelpProbe(
        help_argv=(token(), *contract.EXEC_HELP_ARGS),
        binary=token,
        always_send_flags=contract.CONTRACT.always_send_flags,
        cache_ttl_seconds=contract.HELP_CACHE_TTL_SECONDS,
    )
    return BackendPlugin(
        contract=contract.CONTRACT,
        backend=CodexBackend(cfg, binary, help_probe, check_managed_requirements=True),
        options=options_for(cfg),
        status=CodexStatus(cfg, binary, help_probe),
        models=CodexModels(cfg),
        binary=binary,
        help_probe=help_probe,
        vocabulary=VOCABULARY,
        env=codex_config.ENV,
        effects=AnnotationEffects(paid_calls_destructive=False, job_reads_read_only=True),
        local_codes=LOCAL_CODES,
        egress=EGRESS,
        carriers=CARRIERS,
    )
