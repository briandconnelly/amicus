"""CodexBackend: the behavior half of the Codex contract on the SDK lifecycle
(ported from codex-in-claude `backend.py`). Since the sibling's re-plumb this adapter IS
the hot path; amicus runs it from `orchestration.run`."""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

from amicus.backends.codex import cli, contract, normalize
from amicus.backends.codex.binary import BinaryNotFoundError
from amicus.backends.codex.config import reasoning_effort_shape_error, sandbox_for_kind
from amicus.backends.codex.models import CodexModels
from amicus.schemas import instructions
from amicus.sdk.backend.protocol import (
    ClassifiedFailure,
    ExecResult,
    PreparedRun,
    RepairHint,
    Usage,
)
from amicus.sdk.core import pathalias

if TYPE_CHECKING:  # pragma: no cover
    from collections.abc import AsyncGenerator

    from amicus.backends.codex.binary import CodexBinary
    from amicus.backends.codex.config import CodexConfig
    from amicus.sdk.backend.protocol import RunOutcome, RunRequest
    from amicus.sdk.conventions.preflight import HelpProbe

TEMP_PREFIX = "amicus-codex-"
_INSTRUCTION_KINDS = frozenset({"consult", "review_changes"})


class CodexBackend:
    def __init__(
        self,
        config: CodexConfig,
        binary: CodexBinary,
        help_probe: HelpProbe,
        *,
        check_managed_requirements: bool = False,
    ) -> None:
        self._config = config
        self._binary = binary
        self._help_probe = help_probe
        # The managed-requirements check of the approval (#672) and memories (#812) pins; the plugin
        # factory turns it on, and only a direct construction in a test leaves it off.
        self._check_managed_requirements = check_managed_requirements

    # --- resolution the adapter and the classifier must agree on ----------------------------
    def _sandbox(self, request: RunRequest) -> str:
        return request.access or sandbox_for_kind(request.kind)

    def _isolation(self, request: RunRequest) -> str:
        return request.isolation or self._config.isolation

    def _model(self, request: RunRequest) -> str | None:
        return request.model or self._config.model

    def _effort(self, request: RunRequest) -> str | None:
        # Exact-None precedence: an explicit "" is the caller's value, and is refused.
        if request.reasoning_effort is not None:
            return request.reasoning_effort
        return self._config.reasoning_effort

    def validate_request(self, request: RunRequest) -> ClassifiedFailure | None:
        return self._local_refusal(request)

    async def validate_request_async(self, request: RunRequest) -> ClassifiedFailure | None:
        """The managed-requirements probe, awaited so a job cancel kills it (#713)."""
        return await self._managed_requirements_refusal(request)

    def _local_refusal(self, request: RunRequest) -> ClassifiedFailure | None:
        """The checks that spawn nothing; prepare repeats only these, so a run probes its
        managed requirements once (in the orchestration's validate_request_async)."""
        if self._config.home_error is not None:
            # Refused pre-spend (#193): codex would resolve it against request.cwd, a
            # directory the readiness probe never looked at.
            return ClassifiedFailure(
                code="user_config_rejected",
                detail=f"{self._config.home_error} No model call was made.",
                repair=RepairHint(
                    next_step="correct_config",
                    alternative=(
                        "Set CODEX_HOME to an absolute path (or unset it) in the environment "
                        "the amicus server starts with, restart the server, then rerun "
                        "amicus_backends."
                    ),
                ),
            )
        extra_args = self._config.extra_args
        if not extra_args.valid:
            # Refused rather than run without them (#811): an invalid value yields no tokens
            # at all, so one bad entry would silently drop every other, such as a profile.
            return ClassifiedFailure(
                code="extra_args_rejected",
                detail=(
                    f"AMICUS_CODEX_EXTRA_ARGS is invalid: {extra_args.error}. amicus will not "
                    "run codex without the arguments you configured. No model call was made."
                ),
                repair=RepairHint(
                    next_step="correct_config",
                    alternative=(
                        "Fix or remove the offending entry in AMICUS_CODEX_EXTRA_ARGS in the "
                        "environment the amicus server starts with, restart the server, then "
                        "rerun amicus_backends."
                    ),
                ),
            )
        effort = self._effort(request)
        if effort == "":
            # Every supported codex refuses an empty effort at startup, on either carrier
            # (`reasoning_effort must not be empty`), so it is refused here, before any
            # model-bearing run (#803).
            return ClassifiedFailure(
                code="invalid_reasoning_effort",
                detail=(
                    "the requested reasoning_effort is empty, which codex refuses; omit it "
                    "for the backend default."
                ),
                details={"field": "reasoning_effort"},
            )
        if effort is not None:
            reason = reasoning_effort_shape_error(effort)
            if reason is not None:
                return ClassifiedFailure(
                    code="invalid_reasoning_effort",
                    detail=f"the requested reasoning_effort {reason}.",
                    details={"field": "reasoning_effort"},
                )
        raw = request.instructions_append
        if raw is not None and request.kind not in _INSTRUCTION_KINDS:
            return ClassifiedFailure(
                code="invalid_arguments",
                detail=(
                    f"instructions_append is not accepted for kind {request.kind!r}: only "
                    "consult and review_changes carry a caller developer turn (delegate edits "
                    "files)."
                ),
                details={"field": "instructions_append"},
            )
        if raw is not None:
            text = instructions.normalize(raw)
            if text is None:
                return ClassifiedFailure(
                    code="invalid_arguments",
                    detail="instructions_append is blank after normalization.",
                    details={"field": "instructions_append"},
                )
            boundary = instructions.boundary_error(text)
            if boundary is not None:
                return ClassifiedFailure(
                    code="invalid_arguments",
                    detail=f"instructions_append {boundary[0]}",
                    details={"field": "instructions_append"},
                )
        return None

    async def _managed_requirements_refusal(self, request: RunRequest) -> ClassifiedFailure | None:
        """Every codex run is model-bearing and carries the approval pin and the feature
        disables, so every run is checked: its managed requirements first, then the feature
        state codex resolves (#812, #815).
        A legacy release without the requirements probe (codex 0.152-0.169) skips only that
        one, and the disclosure names the gap. An unresolved binary is left to
        backend_not_found."""
        if not self._check_managed_requirements:
            return None
        if not Path(request.cwd).is_absolute():
            # Only a run's own resolved directory is a place to read requirements from: the
            # orchestration and the dry run always pass an absolute cwd, and the SDK's
            # load-time conformance request ("."), which never runs, would otherwise spawn
            # a probe at every registry load.
            return None
        binary = self._binary.resolve()
        if binary is None:
            return None
        env = self.scrub_env(dict(os.environ), request.config_mode)
        extra_args = self._config.extra_args.tokens
        # Waived only for an unambiguous legacy release; anything else is probed.
        version = await cli.codex_version_async(binary, cwd=request.cwd)
        if not contract.predates_requirements_probe(version):
            refusal = await cli.check_managed_requirements(
                binary, cwd=request.cwd, env=env, extra_args=extra_args
            )
            if refusal is not None:
                return refusal
        return await cli.check_resolved_features(
            binary, cwd=request.cwd, env=env, extra_args=extra_args
        )

    @contextlib.asynccontextmanager
    async def prepare(self, request: RunRequest) -> AsyncGenerator[PreparedRun]:
        # Fail closed for a direct caller that skipped validate_request. Only the checks that
        # spawn nothing: the requirements probe ran in the orchestration's validate_request_async.
        if (invalid := self._local_refusal(request)) is not None:
            raise ValueError(invalid.detail)
        resolved_bin = self._binary.resolve()
        if resolved_bin is None:
            # The run-loop's ordering check normally keeps us from ever getting here with
            # an unresolved binary; this is defense in depth against spawning whatever
            # `codex` happens to be on PATH if that check were ever lost or bypassed.
            raise BinaryNotFoundError(
                "the codex binary could not be resolved; refusing to spawn a PATH-searched "
                "fallback."
            )
        with tempfile.TemporaryDirectory(prefix=TEMP_PREFIX) as made:
            # codex 0.169 opens --output-last-message without following symlinks (it
            # expands only the root /tmp, /var and /etc links on macOS) and fails the run
            # at startup otherwise, so a TMPDIR behind any other symlink broke every call.
            tmp = os.path.realpath(made)
            last_msg_path = str(Path(tmp) / "last-message.txt")
            schema_path: str | None = None
            if request.schema is not None:
                schema_path = str(Path(tmp) / "schema.json")
                Path(schema_path).write_text(json.dumps(request.schema), encoding="utf-8")
            cmd, dropped = cli.build_exec_command(
                codex_bin=resolved_bin,
                cwd=request.cwd,
                sandbox=self._sandbox(request),
                isolation=self._isolation(request),
                output_last_message_path=last_msg_path,
                model=self._model(request),
                reasoning_effort=self._effort(request),
                developer_instructions=instructions.normalize(request.instructions_append),
                output_schema_path=schema_path,
                # Consult and text-only adversarial reviews do not require a git repo
                # (a critique with scope or context_paths already fails not_a_git_repo
                # during gather before the backend runs).
                skip_git_repo_check=request.kind in {"consult", "adversarial_review"},
                extra_args=self._config.extra_args.tokens,
                # The binary this run starts, not a second lookup of it.
                flag_support=self._help_probe.flag_support(executable=resolved_bin),
                require_model_flag=request.require_model_flag,
            )
            yield PreparedRun(
                argv=tuple(cmd),
                env=self.scrub_env(dict(os.environ), request.config_mode),
                cwd=request.cwd,
                stdin_text=request.prompt,
                artifacts=tuple(p for p in (last_msg_path, schema_path) if p),
                artifact_paths={
                    name: path
                    for name, path in (("last-message", last_msg_path), ("schema", schema_path))
                    if path
                },
                answer_artifacts=("last-message",),
                dropped_flags=tuple(dropped),
            )

    def finalize(self, outcome: RunOutcome, request: RunRequest) -> ExecResult:
        answer = outcome.artifact_texts.get("last-message") or ""
        usage, session_id = normalize.parse_event_metadata(outcome.events)
        structured = normalize.parse_structured(answer) if request.schema is not None else None
        return ExecResult(
            answer=answer,
            structured=structured,
            usage=Usage(
                input_tokens=usage.input_tokens,
                output_tokens=usage.output_tokens,
                total_tokens=usage.total_tokens,
                cached_input_tokens=usage.cached_input_tokens,
            )
            if usage is not None
            else None,
            session_id=session_id,
        )

    def classify_failure(self, outcome: RunOutcome, request: RunRequest) -> ClassifiedFailure:
        aliases = request.sanitize_aliases
        sanitize = (lambda t: pathalias.sanitize_echo_prose(t, aliases) or "") if aliases else None
        effort = self._effort(request)
        return cli.classify_failure(
            outcome.run,
            events=outcome.events or None,
            extra_args=self._config.extra_args,
            reasoning_effort=effort,
            sanitize=sanitize,
            plugin_config_keys=cli.plugin_config_keys_for(
                sandbox=self._sandbox(request),
                reasoning_effort=effort,
                developer_instructions=instructions.normalize(request.instructions_append),
            ),
        )

    def list_models(self) -> tuple[str, ...]:
        return tuple(m.slug for m in CodexModels(self._config).read().models)

    def auth_probe(self) -> bool | None:
        binary = self._binary.resolve()
        if binary is None:
            return None
        return cli.login_status(binary)[0]

    def scrub_env(self, env: dict[str, str], config_mode: str | None) -> dict[str, str]:  # noqa: ARG002
        # Codex inherits the caller's environment: auth rides $CODEX_HOME, and connector
        # suppression is argv (`--disable remote_plugin`), not env.
        return env
