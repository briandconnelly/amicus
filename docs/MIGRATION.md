# Migration guide

amicus replaces three older single-model servers: `codex-in-claude`, `moonbridge`, and `claude-in-codex`.
All three are archived, and their final releases are `codex-in-claude` 0.24.0, `moonbridge` 0.4.0 and `claude-in-codex` 0.10.0.
Each sibling's tools, environment variables, and jobs now live behind one server with `backend` as a parameter.
This guide covers the environment-variable renames, the tool-name mapping for each sibling, and the behavior changes a migrating user actually hits.

## Environment variables

Every `AMICUS_*` name below is declared once in `src/amicus/config/envspec.py` (global) and each backend's `config.py` (per backend).
A sibling's old name was read during a deprecation window that closed with `0.3.0`: it supplied the setting only when the new `AMICUS_*` name was unset, and every such read logged a warning.
The sibling names were removed in `0.4.0` (#176): a sibling name is never read, and the `AMICUS_*` name's value or default applies.
A sibling name that is still set is reported as a warning naming the `AMICUS_*` name to set: in `amicus_backends`' `env_warnings` for a global setting, and in that backend's `status.warnings` for a backend setting, which exists only while that backend is enabled and loaded.
A stale name for a backend that is not enabled affects nothing and is not reported.
Its value is never read, not even to recognise an unexpanded `${...}` placeholder, so it is never compared with the `AMICUS_*` value and the conflict error the window had is gone with it.

| amicus name | former sibling names (not read since 0.4.0) | default |
| --- | --- | --- |
| `AMICUS_BACKENDS` | — | — |
| `AMICUS_TIMEOUT_SECONDS` | `CODEX_IN_CLAUDE_TIMEOUT_SECONDS`, `MOONBRIDGE_TIMEOUT_SECONDS`, `CLAUDE_IN_CODEX_TIMEOUT_SECONDS` | `300` |
| `AMICUS_MAX_INPUT_BYTES` | `CODEX_IN_CLAUDE_MAX_INPUT_BYTES`, `MOONBRIDGE_MAX_INPUT_BYTES`, `CLAUDE_IN_CODEX_MAX_INPUT_BYTES` | `200000` |
| `AMICUS_JOB_TTL` | `CODEX_IN_CLAUDE_JOB_TTL`, `MOONBRIDGE_JOB_TTL`, `CLAUDE_IN_CODEX_JOB_TTL` | `86400` |
| `AMICUS_JOB_MAX_SECONDS` | `CODEX_IN_CLAUDE_JOB_MAX_SECONDS`, `MOONBRIDGE_JOB_MAX_SECONDS`, `CLAUDE_IN_CODEX_JOB_MAX_SECONDS` | `1800` |
| `AMICUS_JOB_MAX_COUNT` | `CODEX_IN_CLAUDE_JOB_MAX_COUNT`, `MOONBRIDGE_JOB_MAX_COUNT`, `CLAUDE_IN_CODEX_JOB_MAX_COUNT` | `50` |
| `AMICUS_MAX_OUTPUT_BYTES` | `CODEX_IN_CLAUDE_MAX_OUTPUT_BYTES`, `MOONBRIDGE_MAX_OUTPUT_BYTES`, `CLAUDE_IN_CODEX_MAX_OUTPUT_BYTES` | `10485760` |
| `AMICUS_MAX_DELEGATE_DIFF_BYTES` | `CODEX_IN_CLAUDE_MAX_DELEGATE_DIFF_BYTES`, `MOONBRIDGE_MAX_DELEGATE_DIFF_BYTES`, `CLAUDE_IN_CODEX_MAX_DELEGATE_DIFF_BYTES` | `200000` |
| `AMICUS_GIT_TIMEOUT_SECONDS` | `CODEX_IN_CLAUDE_GIT_TIMEOUT_SECONDS`, `MOONBRIDGE_GIT_TIMEOUT_SECONDS`, `CLAUDE_IN_CODEX_GIT_TIMEOUT_SECONDS` | `60` |
| `AMICUS_STATE_DIR` | — | — |
| `AMICUS_LOG_LEVEL` | `CODEX_IN_CLAUDE_LOG_LEVEL`, `MOONBRIDGE_LOG_LEVEL` | `WARNING` |
| `AMICUS_LOG_FILE` | `CODEX_IN_CLAUDE_LOG_FILE`, `MOONBRIDGE_LOG_FILE` | — |
| `AMICUS_SERVE_SKILL` | — | `0` |
| `AMICUS_TASKS` | — | `0` |
| `AMICUS_TASKS_BACKEND_URL` | — | `memory://` |
| `AMICUS_HOST_NAME` | — | — |
| `AMICUS_ALLOW_CWD_WORKSPACE` | — | `0` |
| `AMICUS_DENY_MODELS` | — | — |
| `AMICUS_CODEX_BIN` | `CODEX_IN_CLAUDE_CODEX_BIN` | — |
| `AMICUS_CODEX_EXTRA_ARGS` | `CODEX_IN_CLAUDE_EXTRA_ARGS` | — |
| `AMICUS_CODEX_MODEL` | `CODEX_IN_CLAUDE_MODEL` | — |
| `AMICUS_CODEX_REASONING_EFFORT` | `CODEX_IN_CLAUDE_REASONING_EFFORT` | — |
| `AMICUS_CODEX_ISOLATION` | `CODEX_IN_CLAUDE_ISOLATION` | `inherit` |
| `AMICUS_CODEX_SUPPORTED_VERSIONS` | `CODEX_IN_CLAUDE_SUPPORTED_VERSIONS` | — |
| `AMICUS_CLAUDE_BIN` | — | — |
| `AMICUS_CLAUDE_CONFIG_MODE` | `CLAUDE_IN_CODEX_CLAUDE_CONFIG` | `inherit` |
| `AMICUS_CLAUDE_ACCESS` | `CLAUDE_IN_CODEX_ACCESS` | `toolless` |
| `AMICUS_CLAUDE_MODEL` | `CLAUDE_IN_CODEX_MODEL` | — |
| `AMICUS_CLAUDE_REASONING_EFFORT` | `CLAUDE_IN_CODEX_EFFORT` | `medium` |
| `AMICUS_CLAUDE_MAX_BUDGET_USD` | `CLAUDE_IN_CODEX_MAX_BUDGET_USD` | `1.0` |
| `AMICUS_CLAUDE_SUPPORTED_MAJORS` | `CLAUDE_IN_CODEX_SUPPORTED_MAJORS` | — |
| `AMICUS_PI_BIN` | — | — |
| `AMICUS_PI_MAX_BUDGET_USD` | — | — |
| `AMICUS_PI_MODEL` | — | — |
| `AMICUS_PI_REASONING_EFFORT` | — | — |
| `AMICUS_PI_SUPPORTED_VERSIONS` | — | — |

`AMICUS_CLAUDE_BIN` has no sibling equivalent, because `claude-in-codex` offered no CLI-path override to rename.
`AMICUS_CODEX_BIN` had one — `CODEX_IN_CLAUDE_CODEX_BIN`, as the table above shows — because `codex-in-claude` did.
`AMICUS_STATE_DIR`, `AMICUS_SERVE_SKILL`, `AMICUS_TASKS`, `AMICUS_TASKS_BACKEND_URL`, `AMICUS_HOST_NAME`, `AMICUS_ALLOW_CWD_WORKSPACE`, `AMICUS_DENY_MODELS`, `AMICUS_BACKENDS`, and `AMICUS_CLAUDE_BIN` are new in amicus and have no sibling equivalent.
The `AMICUS_PI_*` names are new too: the pi backend has no sibling, so none of them ever had a former name.

## Tool-name mapping

Most amicus tools take `backend` as a required parameter (no default); pick `"codex"`, `"pi"`, or `"claude"` to reproduce a sibling's behavior.
The `kimi` backend has been removed; map `moonbridge` calls to `backend="pi"` with an exact listed `provider/id`.
`amicus_backends` and `amicus_job_list` take `backend` as an optional filter instead (omit it to see every backend or every job).
`amicus_capabilities` has no `backend` parameter at all: it reports the whole server (tool inventory, fingerprint, error catalog), not one backend's readiness — use `amicus_backends(backend=...)` for that.

### From `codex-in-claude`

| old tool | new call |
| --- | --- |
| `codex_consult` | `amicus_consult(backend="codex", ...)` |
| `codex_consult_async` | `amicus_consult_async(backend="codex", ...)` |
| `codex_review_changes` | `amicus_review_changes(backend="codex", ...)` |
| `codex_review_changes_async` | `amicus_review_changes_async(backend="codex", ...)` |
| `codex_delegate` | `amicus_delegate(backend="codex", ...)` |
| `codex_delegate_async` | `amicus_delegate_async(backend="codex", ...)` |
| `codex_delegate_dry_run` | `amicus_delegate_dry_run(backend="codex", ...)` |
| `codex_dry_run` | `amicus_review_changes_dry_run(backend="codex", ...)` |
| `codex_status` | `amicus_backends(backend="codex")` |
| `codex_capabilities` | `amicus_capabilities()` (server-wide now; per-backend detail is `amicus_backends(backend="codex")`) |
| `codex_models` | `amicus_models(backend="codex")` |
| `codex_transfer` | not ported; there is no amicus equivalent |
| `codex_job_status` | `amicus_job_status(...)` |
| `codex_job_result` | `amicus_job_result(...)` |
| `codex_job_consume_result` | `amicus_job_consume_result(...)` |
| `codex_job_cancel` | `amicus_job_cancel(...)` |
| `codex_job_list` | `amicus_job_list(...)` |

### From `moonbridge`

| old tool | new call |
| --- | --- |
| `kimi_consult` | `amicus_consult(backend="pi", ...)` |
| `kimi_consult_async` | `amicus_consult_async(backend="pi", ...)` |
| `kimi_review_changes` | `amicus_review_changes(backend="pi", ...)` |
| `kimi_review_changes_async` | `amicus_review_changes_async(backend="pi", ...)` |
| `kimi_delegate` | `amicus_delegate(backend="pi", ...)` |
| `kimi_delegate_async` | `amicus_delegate_async(backend="pi", ...)` |
| `kimi_delegate_dry_run` | `amicus_delegate_dry_run(backend="pi", ...)` |
| `kimi_dry_run` | `amicus_review_changes_dry_run(backend="pi", ...)` |
| `kimi_status` | `amicus_backends(backend="pi")` |
| `kimi_capabilities` | `amicus_capabilities()` (server-wide now; per-backend detail is `amicus_backends(backend="pi")`) |
| `kimi_models` | `amicus_models(backend="pi")` |
| `kimi_job_status` | `amicus_job_status(...)` |
| `kimi_job_result` | `amicus_job_result(...)` |
| `kimi_job_consume_result` | `amicus_job_consume_result(...)` |
| `kimi_job_cancel` | `amicus_job_cancel(...)` |
| `kimi_job_list` | `amicus_job_list(...)` |

### From `claude-in-codex`

| old tool | new call |
| --- | --- |
| `claude_consult` | `amicus_consult(backend="claude", ...)` |
| `claude_consult_async` | `amicus_consult_async(backend="claude", ...)` |
| `claude_review_changes` | `amicus_review_changes(backend="claude", ...)` |
| `claude_review_changes_async` | `amicus_review_changes_async(backend="claude", ...)` |
| `claude_adversarial_review` | `amicus_adversarial_review(backend="claude", ...)` |
| `claude_adversarial_review_async` | `amicus_adversarial_review_async(backend="claude", ...)` |
| `claude_dry_run` | `amicus_review_changes_dry_run(backend="claude", ...)` |
| `claude_status` | `amicus_backends(backend="claude")` |
| `claude_capabilities` | `amicus_capabilities()` (server-wide now; per-backend detail is `amicus_backends(backend="claude")`) |
| `claude_models` | `amicus_models(backend="claude")` |
| `claude_job_status` | `amicus_job_status(...)` |
| `claude_job_result` | `amicus_job_result(...)` |
| `claude_job_consume_result` | `amicus_job_consume_result(...)` |
| `claude_job_cancel` | `amicus_job_cancel(...)` |
| `claude_job_list` | `amicus_job_list(...)` |

`claude-in-codex` had no `claude_delegate`: Claude is review-only in amicus too, so `amicus_delegate` and `amicus_delegate_async` reject `backend="claude"` at the boundary as `invalid_arguments` with `details.allowed_values`, because each tool's `backend` enum is the set it accepts, and any backend outside it, in-tree or not, is `invalid_arguments`; `feature_unsupported` is only a defensive check, returned if the named backend's declared features lack the verb, which no backend a tool's enum accepts does today.
`amicus_adversarial_review(_async)` is the only pair that rejects `backend="codex"` and `backend="pi"`, because only Claude declares the `adversarial_review` capability.

## Behavior deltas

`amicus_dry_run` was renamed `amicus_review_changes_dry_run` (#98), and the sibling maps above point at the new name.
The old name worked as a deprecated alias in 0.3.x and 0.4.x, and 0.5.0 removed it at the end of that window (#204); the new name takes the same arguments.
Call the new name in anything you write now.

Review results and `amicus_review_changes_dry_run` carry a top-level `coverage` object, in the shape `codex_review_changes` returns (#65).
Its `status`, untracked counts, `omission_reasons` and `redaction` read as they do there, and it adds one reason of amicus's own: `focused`, for a call that passed `focus`.
Adversarial reviews carry it too, with null untracked counts when no scope was attached.
`amicus_review_changes_dry_run` now accepts `focus` and reports `coverage` and `max_input_bytes`, so a preview reports the same omissions the paid call will.
It still has no `redacted_paths_count` or top-level `deadline_advisory`: count `meta.redacted_paths` instead, and read the advisory from `warnings`.

Claude adversarial reviews (sync and async) now default to `config_mode="safe"`, isolating them from inherited Claude instructions that can displace the JSON critique contract (#64); admin-managed settings and the hooks of managed plugins still apply under `safe` (#764).
When `AMICUS_CLAUDE_CONFIG_MODE=bare`, the default remains `bare` so API-key-only installations keep their authentication path.
Consult and review-changes calls still use the configured default, and an explicit `backend_options.config_mode` overrides the default on every verb.
This also applies when the operator explicitly configures `inherit` or `scoped`; use a per-call override to opt an adversarial review into inherited configuration.
`amicus_backends` reports structured `default_by_verb` values and a null common `default` when the verbs differ; each call's `meta.backend_details.config_mode` reports its resolved mode.
`amicus_review_changes_dry_run` previews review-changes defaults, not adversarial-review defaults.
If an explicitly inherited configuration produces `review_status: unstructured`, read `raw_response.text`, then change `backend_options.config_mode` to `safe` before making another paid call.
An unreadable answer alone does not establish config displacement, so it is not reported as a configuration failure.

`idempotency_key` is accepted on the sync tools as well as the `_async` twins, as on both siblings (#66; before this it was async-only, and this guide did not say so).
A keyed sync call behaves as the siblings' did: a duplicate awaits the existing run and returns its result marked `meta.idempotency_replayed`, a transient keyed outcome is waited on for about a second before it is surfaced, and a keyed wait that times out or is cancelled leaves the run going and points at `amicus_job_status`.
Two things are new (ADR 0020).
A keyed sync run gets the job deadline (`AMICUS_JOB_MAX_SECONDS`), as an `_async` run does, and `timeout_seconds` bounds only how long the call waits; on the siblings the worker kept the caller's timeout, so their "the run continues" claim held only for a worker slower to finalize than the grace window.
And because neither sibling had the tasks extension: a keyed task's job survives `tasks/cancel`, while an unkeyed task's is cancelled with it.
An empty key is rejected pre-spend on every paid tool, as it was on the siblings.

These are the differences a user migrating from a single-model server actually hits; they are deliberate, not bugs.

**Approval friction follows the worst enabled backend (ADR 0001).**
One tool serves every backend, so its annotations are static and must cover the strictest case.
Enabling the Claude or pi backend gives *every* tool mutation-grade annotations, including `amicus_consult(backend="codex", ...)`; a pi delegate runs shell commands and writes files with no sandbox.
A call that never prompted under `codex-in-claude` alone can now prompt for approval once Claude is enabled.
A `pi` delegate runs shell commands and writes files without an OS sandbox, so its worktree does not confine its reach.
Enable only the codex backend (`AMICUS_BACKENDS=codex`) to get the old, lighter approval friction back.
`amicus_backends` publishes each backend's own `AnnotationEffects` so an agent can read the per-backend truth directly.

**Remove the sibling servers when you switch; do not run them alongside amicus.**
A host that still has `codex-in-claude`, `moonbridge`, or `claude-in-codex` registered sees two servers offering the same job, and it may pick the sibling.
This was observed: on the Codex CLI capture, a cold-start run with the maintainer's full MCP fleet loaded called a sibling second-opinion server's status and consult tools and never reached amicus (`docs/host-captures/install-smoke/codex/0.153.4/notes.md`).
Delete each sibling's entry from your host's MCP configuration in the same change that adds amicus, and keep one of them only while you are still comparing the two.
`amicus_backends` is the tool that reports what amicus itself can reach; a sibling's `*_status` tool answers only for that sibling.

**One server, one job store.**
Jobs started against any backend share the same job store under `AMICUS_STATE_DIR`, instead of each sibling keeping its own.
`AMICUS_JOB_MAX_COUNT` is enforced per workspace, but the underlying task map is one file per state directory, so jobs from `codex`, `claude` and `pi` calls are visible to `amicus_job_list` together.
Point `AMICUS_STATE_DIR` at separate directories only if you need to keep job history isolated per backend or per project.

**`backend_options` is a closed superset (ADR 0002).**
Every backend's options (`isolation`, `config_mode`, `access`, `max_budget_usd`, and the rest) live in one closed schema shared by all calls.
A key that the selected backend does not accept is a validation error (`invalid_arguments`, `details.field = "backend_options.<key>"`), not a value that gets silently dropped the way an unrecognized sibling option might have been.
Check `amicus_backends(backend=...)` or a tool's `amicus_review_changes_dry_run` echo to see which options apply to your chosen backend before spending.

**Sibling environment names are not read since `0.4.0`.**
Every sibling env var above was read, with a warning, through `0.3.0`; from `0.4.0` it supplies nothing, and the `AMICUS_*` name's value or default applies (#176).
A sibling name that is still set is reported as a warning naming the `AMICUS_*` name to set, and it is never compared with that name's value, so the conflict error the window had is gone with it.
There is no hard failure: a forgotten rename shows up only as the default taking effect, and as that warning.

### Discovery defaults are concise

`amicus_backends` now takes `detail` and defaults to `summary`, which omits each backend's `egress`, `carriers`, `readonly_honesty` and `implicit_context` and lists those names in the top-level `omitted_fields`.
Pass `detail="full"` to read them.
A `null` there means no loaded plugin declares one.
The `amicus://backends/{backend}` resource is always the full entry.
`amicus_capabilities(detail="contracts")` is removed: pass `include_tool_details=false` for the same rowless payload, and `detail` now selects only how much each `tool_details` row carries (`summary` is `name`, `cost`, `stability`, `backends`; `full` adds the rest, including `error_codes`).

## Upgrading from 0.22.0

The fingerprint moves to `amicus/0.1/schema-112`, so a fingerprint-aware client re-reads the catalog.
Nothing a caller sends has to change.
Every codex run now disables codex's memories feature and sets its built-in web search to disabled (#805), and `amicus_backends(detail="full")` says so under the codex backend's `implicit_context` and `egress`; a deployment that relied on either in a codex run loses it, and an operator whose `AMICUS_CODEX_EXTRA_ARGS` sets `-c web_search`, `-c features.memories`, `-c features.memory_tool`, or `--enable`/`--disable` of `memories` or `memory_tool` must remove that entry, which is now refused.
A layer codex ranks above the command line does not bring either back safely: one that leaves memories on gets the run refused, as the `feature_pin_overridden` sentence below describes, and a legacy `managed_config.toml` or an MDM layer can still set another web-search mode, which amicus does not detect.
An `AMICUS_CODEX_EXTRA_ARGS` that amicus cannot accept, that entry included, now refuses every codex run before spending as `extra_args_rejected` (#811), where the run used to go ahead without any of the variable's arguments; `amicus_backends` shows the reason as a warning.
A codex run is now refused before spending as `feature_pin_overridden` when a layer codex ranks above the command line, an administrator's managed requirements or a legacy `managed_config.toml`, leaves on codex's memories feature (`memories`, or its alias `memory_tool`, which wins where both are pinned) or its `remote_plugin` connectors (#812, #815); ask the administrator to drop that setting, or use another backend.
amicus reads the resolved feature state before every run on every supported codex, and a run whose feature state cannot be read is refused under the same code, with `details.reason` saying which case it is.
Those reads come before the model call, on a dry run too, and each has a limit of its own, 10 s for `codex --version` and 30 s for each of the two probes, so a codex call can take up to about 70 s longer to start or to be refused when codex is slow to answer them, or 40 s on a codex older than 0.170, which has no requirements probe.
A `-c` override in `AMICUS_CODEX_EXTRA_ARGS` whose value codex does not accept ends those reads before the run, and so does a `-c` key that codex 0.175 or later does not know; either is reported as `extra_args_rejected` naming the key as codex names it, which for a dotted key codex does not know is its leading part, up to the first segment codex does not know.
A codex older than 0.175 accepts an unknown key in those reads and refuses it only when the run starts, which reports it the same way, so a dry run on such a codex does not show it.
Requirements that disallow `approval_policy = "never"` are still reported first, as `approval_pin_overridden`.
A deployment whose administrator turns `sleep_tool` or `goals` on is not refused: codex can then offer those tools, to a model it offers them to at all, despite amicus's disables, which `amicus_backends(detail="full")` now says.
`RESULT_FORMAT` moves to 15, because a stored error can carry that code; fetch or consume any result a 0.22.0 server stored before upgrading.
`job_result_incompatible` now carries `repair.next_step: inspect_and_retry` where it said `start_new_job` (#816): the record is kept, reading it again on this release returns the same error, and a release that reads its result format can still deliver it from the same `AMICUS_STATE_DIR` while the record lasts, so a caller that started a new job on this code now offers that recovery to the user first.
A claude run that an Anthropic API account's spent spend cap stops now fails as a non-temporary `nonzero_exit` with a repair naming the cap, where it failed as `claude_rate_limited` with a repair to wait and retry (#761); a caller that retried on that code now stops, and a 429 that is a throttle is still `claude_rate_limited`.
A client that read `error.backend: null` as "refused before dispatch" must stop: a paid call refused for a blank prompt input or a `backend_options` violation now carries the selected backend there, as `meta.backend` already did.
A read of `amicus://backends/{backend}` or `amicus://models/{backend}` with an unknown backend id now carries `repair.tool: "amicus_backends"`, `repair.arguments: {}` and `repair.next_step: "use_allowed_value"` in `error.data`, where it carried the tool-less `list_resources` repair; a URI no template matches is unchanged.
Every paid tool's description gains one sentence saying its annotations describe the worst enabled backend, and on a server whose tasks extension loaded (`AMICUS_TASKS=1` with the `fastmcp[tasks]` extra) the four sync paid tools gain one saying when they answer with a task; no annotation, parameter or result changes.
`amicus://params` gains a `cursor` entry stating `amicus_job_list`'s paging contract, and `amicus_capabilities.annotations_reading` words pi's destructive reason to include its startup rename of `.pi/commands/`.
The `outputSchema` of `amicus_job_result`, `amicus_job_consume_result` and `amicus_job_export_diff` now requires `meta` on a delivered success and points it at `amicus://result-meta`; every success already carried it.
`context_too_large` leaves the `error_codes` rows of `amicus_review_changes_async`, `amicus_adversarial_review` and `amicus_adversarial_review_async` on `amicus_capabilities`: no tool ever returned it, and it stays in the error catalog's closed enum, so a client that branches on it keeps compiling against the same set.
The `backend_options` parameter's schema no longer carries a second description on the object inside it; the parameter's own description is unchanged.

## Upgrading from 0.21.0

The fingerprint moves to `amicus/0.1/schema-105`, so a fingerprint-aware client re-reads the catalog.
claude's `implicit_context` on `amicus_backends(detail="full")` no longer says that `safe` disables all hooks and that `bare` loads nothing (#764): managed plugins' hooks run in every mode, and admin-managed settings still apply under `safe`.
`amicus_capabilities.annotations_reading` now gives claude's destructive reason as "its config modes may run workspace or managed hooks".
In the catalog, only prose changed: tool descriptions, the `idempotency_key` and `timeout_seconds` parameter descriptions, the server instructions and, on `amicus_capabilities`, the `tool_details` rows and one added `prerequisites` entry naming `amicus_backends(detail=full)`; no tool, parameter, result schema or error changed.
Each `_async` tool's description now opens with its task rather than "Async twin of ...", and every paid tool's description names `amicus_backends(detail=full)` as the read before a first paid call, so a client that matched on the old opening words must match on the tool name instead.
A pi run the provider refuses because a spending cap or quota is used up now fails as a non-temporary `nonzero_exit` whose repair names the cap or credit to raise, where it used to be a temporary `pi_rate_limited` with a 60 s retry (#759); a client that waits out `pi_rate_limited` should not retry this one.
amicus now requires `fastmcp>=4.2.10,<4.3` and `mcp>=2.4,<2.5`, so an environment that pins either lower beside amicus has to lift that pin (#755).

## Upgrading from 0.20.0

The fingerprint moves to `amicus/0.1/schema-103`, so a fingerprint-aware client re-reads the catalog.
`amicus_capabilities` takes a new optional `include_instructions`, which adds the server instructions text as `instructions`, and there is a new resource, `amicus://instructions`, with the same text; an agent whose host showed a cut copy of the instructions reads the rest from either, and nothing changes for a caller that omits the flag.
The instructions and `amicus_capabilities.prerequisites` now say to pass an absolute `workspace_root` on every call that declares the parameter, whichever protocol era the client speaks; resolution is unchanged, so a handshake-era client that relied on its file roots still can.
The paid tools' descriptions changed and their behavior did not: each `_async` twin states its egress in full, the review, adversarial and delegate descriptions say a backend with read access reads files itself, and each sync tool names its `_async` twin, so a client that cached a description re-reads it.
The `workspace_root` description says to pass it on every call, and the `timeout_seconds` description states the built-in 300 s default; `meta.timeout_seconds` on a dry run reports the deadline in effect, as it already did.
`wait_seconds` now accepts up to 600 s and is also taken by `amicus_job_result` and `amicus_job_export_diff` (#724), and job waits send progress notifications to a client that passes a progress token; nothing changes for a caller that omits it, and 50 s remains the value that fits the common 60 s request timeout.
Codex 0.177.4 cancels a tool call at 300 s by default, so a Codex host should pass at most about 280 s or raise amicus's `tool_timeout_sec` in its Codex config (`docs/HOST-TOOL-TIMEOUTS.md`).
The same limit bounds a sync paid call, so on Codex prefer the `_async` twin or an `idempotency_key` for work that may run past about four minutes (#733).
In the amicus probe, the host cutoff cancelled the unkeyed job, while the keyed job stayed recoverable through `amicus_job_list` and `amicus_job_result`.
You can also repeat the exact keyed sync call to reattach while the key and job are retained.
`amicus_consult` and `amicus_consult_async` gain an optional `context_paths`, and there is a new free tool, `amicus_consult_dry_run` (#711, ADR 0057): a call that names no `context_paths` behaves as before, and one that does sends the tracked files it names, best-effort secret-redacted, to the backend's provider inside the prompt.
`amicus_adversarial_review` and `amicus_adversarial_review_async` take the same `context_paths` (#735, ADR 0058), independent of `scope` and `paths`; a critique that names none behaves and hashes as before, and one beside an attached diff reports the diff's `context_summary` and coverage.
Git output that amicus gathers is now read with color forced off and submodules as one line, and a file line that begins `++` or `--` is scanned for secrets like any other (#711): under a repository's `color.diff=always`, a review's added lines had been sent unmasked.
pi gains `backend_options.budget_basis` (#716): omitted, it is `provider` and the cap behaves as before; `estimate` lets `max_budget_usd` count pi's own price for a call whose provider reported no cost, a weaker cap because that price table can be wrong.
A keyed pi call made on a 0.20.0 server and repeated with the same `idempotency_key` after the upgrade is refused as a conflict rather than replayed, because the resolved options it is matched on now include the basis; this server cannot read that job's stored result either, so fetch or consume it on 0.20.0 before upgrading.
Three `_async` descriptions now carry a disclosure their sync twin already made (#697): `amicus_consult_async` that pi may rename the workspace's `.pi/commands/` to `.pi/prompts/` at startup, and `amicus_review_changes_async` and `amicus_adversarial_review_async` that a scope that gathers nothing returns `review_status=not_run` with no spend; no tool's behavior changes.
`RESULT_FORMAT` moves to 14, because a stored delegate result can carry the new `meta.omitted_paths` (#683), a stored error can carry the new `approval_pin_overridden` code (#672), and a stored result's `meta.usage` can carry the new `cost_source` and loop-shape fields (#710); fetch or consume any result a 0.20.0 server stored before upgrading.
When the provider reports no cost, a pi run's `meta.usage.cost_usd` now carries pi's own positive price, marked `cost_source: "estimate"`, as claude's cost now is too (#710); where pi has no price either, both stay `null`, so branch on `cost_source` before treating `cost_usd` as billed.
On codex 0.170 and later, a codex run is now refused before spending as `approval_pin_overridden` when the administrator's managed requirements disallow `approval_policy = "never"`, or when amicus cannot read them (#672); `details.reason` says which, and codex 0.152 through 0.169 runs unchecked as before.
`amicus_job_list(task_id=...)` now returns a temporary `internal_error` whose repair repeats the same call when the task-to-job index cannot be read, instead of an empty page that looked like a miss (#678); do not start a new job on it.
That index keeps the 1,000 distinct task ids most recently first recorded per state directory, counting every tasked call whether or not its job has finished, and recording a task id again does not refresh it, so an older job is found by listing without `task_id` (#680).
A damaged index is now kept beside it as `tasks.json.corrupt-*` when the next association is recorded, rather than overwritten (#679).
A delegate's binary changes are no longer returned as a stub that does not apply: they are left out of `diff`, named in `meta.omitted_paths` and flagged by `meta.truncated`, so recreate those files by hand.
A `scope="commit"` review of a merge now reviews the merge against its first parent (#682), and a review whose summary counts changes but whose patch is empty returns `not_run` when the cause is known (a byte cut or files withheld) and is refused before spending as `git_unavailable` otherwise.
From a nested `workspace_root`, review gathering now uses the whole repository as its boundary (#684): `untracked="include"` also gathers and sends untracked files outside the workspace subdirectory.
The server instructions and `issues_url`'s description now send a suspected vulnerability to private reporting per `SECURITY.md` rather than the public tracker (#692); `issues_url` itself is unchanged.
A job record whose `meta.json` is not a job record is now reported as corrupt rather than raising out of every listing and paid call in its workspace (#695): the listing skips it, a read of that job returns a non-temporary `internal_error`, and the record holds a slot of the per-workspace cap until it expires or an operator repairs or removes it.
A corrupt record expires once nothing in its directory has changed for `AMICUS_JOB_TTL` if the job published a result, and for that plus a job's maximum run time if it did not; it is never removed while a worker holds the job's lock.
A `meta.json` that is not valid JSON is treated the same way, where it used to read as no record: that job's reads returned `job_not_found`, the cap did not count it and nothing ever removed it.

## Upgrading from 0.19.0

The fingerprint moves to `amicus/0.1/schema-87`, so a fingerprint-aware client re-reads the catalog.
Every model-bearing codex run now pins `approval_policy` to `never`, whatever your Codex config or `isolation` says (#650).
A command that would need approval is declined, so a workflow that relied on an `approvals_reviewer` granting escalations now fails instead.
In that release, an administrator's managed requirements that disallow `never` still overrode the pin, with only a codex startup warning; the release after 0.20.0 refuses such a run on codex 0.170 and later (#672).
Every codex run is now `--strict-config`, so a default consult or review refuses before spending, as `user_config_rejected`, when your `config.toml` holds a key this codex version does not know; remove the key, or pass `backend_options.isolation: "ignore-config"`.

The claude backend's default reasoning effort is now `medium`, not `xhigh` (#654).
A call that omits `reasoning_effort` now runs shallower and cheaper; pass `reasoning_effort: "xhigh"` or set `AMICUS_CLAUDE_REASONING_EFFORT=xhigh` to restore the old default.
A keyed claude call that omitted `reasoning_effort` before upgrading was recorded with `xhigh`, so repeating it unchanged is refused with `idempotency_conflict`; while that job is retained, repeat it with `reasoning_effort: "xhigh"` to replay it, or fetch it by id through `amicus_job_list` and `amicus_job_result`.
A client on the 2026-07-28 protocol now sees `roots_source: "not_negotiated"` where it saw `probe_failed` (#653); `probe_failed` now means a roots request that could be sent and failed, so update any handling that branches on it.

## Upgrading from 0.18.0

The fingerprint moves to `amicus/0.1/schema-86`, so a fingerprint-aware client re-reads the catalog.
`amicus_models`'s `query` gains an optional `slug_contains` (#619); a client that sends no such key needs no change.
A delegate result, and a stopped delegate's `partial`, now carry a required `baseline`: `source_commit`, `tree` and `seed` (#616).
`RESULT_FORMAT` moves from 10 to 11, so `amicus_job_result` and `amicus_job_consume_result` return `job_result_incompatible` for any job result an earlier server stored, of every job kind; fetch or consume the results you need before upgrading.
A host that rebuilds a delegate's baseline compares its `git write-tree` with `baseline.tree` before applying the diff, as the skill's review recipe now does.
`meta.usage.input_tokens` now counts every prompt token on every backend, cache reads and cache writes included (#614, ADR 0056).
On claude and pi it rises by `cached_input_tokens` plus `cache_creation_input_tokens`; a caller that added those to it must stop, and should read both as parts of it.
A claude envelope that lacks a cache key now reports `input_tokens: null`.
`total_tokens` is the backend's own total when it reports one, so it need not equal `input_tokens + output_tokens`.
The usage change does not by itself move `RESULT_FORMAT`; a result's `meta.server_version` names the release that produced it, and a release after 0.18.0 uses the new counts.

## Upgrading from 0.17.0

Nothing in this release breaks a 0.17.0 caller, and `RESULT_FORMAT` does not move, so a result a 0.17.0 server stored stays readable.
The fingerprint stays `amicus/0.1/schema-83`, so a fingerprint-aware client need not re-read the catalog.
pi 1.7 is now a supported version, so `amicus_backends` no longer warns on it.
The `collaborating-with-amicus` skill now asks for the user's authorization before a model-only request falls back to `pi` (#526).

## Upgrading from 0.16.0

Nothing in this release breaks a 0.16.0 caller, and `RESULT_FORMAT` does not move, so a result a 0.16.0 server stored stays readable.
The fingerprint stays `amicus/0.1/schema-83`, so a fingerprint-aware client need not re-read the catalog.
amicus now requires `fastmcp>=4.2.2`, because 4.2.0 and 4.2.1 list no served skill.
The new `AMICUS_SERVE_SKILL` is off by default; an install made without the plugin can set it to `1` to have the server serve the `collaborating-with-amicus` skill over the MCP skills extension (ADR 0055).
A plugin install needs no change: its `.mcp.json` passes `--no-serve-skill`, which outranks the variable.
The server now warns on stderr, with a count and never the values, when it is launched with arguments other than `--no-serve-skill`, which it still ignores.

## Upgrading from 0.15.0

Nothing in this release breaks a 0.15.0 caller, and `RESULT_FORMAT` does not move, so a result a 0.15.0 server stored stays readable.
The discovery surface moves to `amicus/0.1/schema-83`, so a fingerprint-aware client re-reads the catalog once.
Each `amicus_models` row gains `pricing` and `advertised_reasoning_efforts`, and the result gains `selection` and `hidden_by_policy`, so a client that validates that result against a closed schema must admit them.
A `pi` row's `context_tokens` and `max_output_tokens` can now be pi's exact figures where they were rounded ones, so a client that compared them with a stored value will see them change.
The new error codes `model_denied`, `model_policy_invalid` and `export_failed` can reach a client that branches on `error.code`; the first two only where an operator sets `AMICUS_DENY_MODELS`.
An operator who sets `AMICUS_DENY_MODELS` should know that a paid call naming no model is refused on a backend with rules, so pass `model` or set that backend's `AMICUS_*_MODEL`.

## Upgrading from 0.14.0

**Breaking: the deprecated `kimi` backend has been removed (#423).**
Install and authenticate pi, enable `pi`, set `AMICUS_PI_MODEL` to an exact `provider/id` listed by `amicus_models(backend="pi")` (for example `openrouter/moonshotai/kimi-k3`), and change calls to `backend="pi"`.
`AMICUS_KIMI_*` settings are now undeclared and ignored; remove them and use the corresponding `AMICUS_PI_*` settings where available.
`isolation="ignore-skills"` is no longer accepted, and `backend_options.isolation` applies only to `codex`.
`AMICUS_BACKENDS=kimi` is fatal because it enables no in-tree backend; `codex,kimi` keeps `codex` enabled and reports a nonfatal configuration error for `kimi`.
A stored format-10 job result whose backend is `kimi` remains fetchable; removal does not change `RESULT_FORMAT`.

The changes below are the ones an operator running amicus 0.14.0 may have to handle before running the next release.
A job result stored by 0.14.0 is no longer readable: `RESULT_FORMAT` moved from 9 to 10, so fetch or consume any stored result you still need before upgrading.
The discovery surface moves to `amicus/0.1/schema-74`, so a fingerprint-aware client re-reads the catalog once.
`amicus_models` gains `context_tokens` and `max_output_tokens` on each model, `null` except on `pi`, so a client that validates that result against a closed schema must admit them.
A delegate's `timeout` error can now carry a `partial` field holding the incomplete diff the backend left, and so can a `budget_exceeded` error from a `pi` delegate stopped at its spend cap, so a client that validates error envelopes against a closed schema must admit it.
A background delegate's backend now stops a reserve before `AMICUS_JOB_MAX_SECONDS` (a tenth of it, 15 to 120 seconds), and such a job now ends `done` with `result_ok: false` rather than with status `timeout`.
The Claude Code slash commands (`/amicus:consult`, `/amicus:review`, `/amicus:delegate`, `/amicus:delegate-async`, `/amicus:adversarial`, `/amicus:dry-run`, `/amicus:jobs` and `/amicus:status`) are removed: ask in your own words instead, and the `collaborating-with-amicus` skill covers each of them.

## Upgrading from 0.13.0

The changes below are the ones an operator running amicus 0.13.0 may have to handle before running 0.14.0.
`CHANGELOG.md`'s 0.14.0 section lists every user-visible change since 0.13.0, including the ones that require no migration.
A job result stored by 0.13.0 is still readable: `RESULT_FORMAT` did not move.
The discovery surface moves to `amicus/0.1/schema-67`, so a fingerprint-aware client re-reads the catalog once.
`amicus_review_changes_dry_run` and `amicus_delegate_dry_run` now run the selected backend's own pre-spend validation, so a preview that 0.13.0 answered `ok: true` can now be refused with the error the paid call would return, such as a `pi` preview with no model; a caller that treated any dry-run answer as success must branch on `ok`.
A profile that enables `kimi` now advertises the paid tools as `destructiveHint: true`, so a host that gates destructive tools may ask for approval where it did not, including on calls routed to `codex`; set `AMICUS_BACKENDS=codex` to keep the lighter approval friction.
A tool failure's `meta.timeout_seconds` is now omitted where no deadline applies, so a client must not require the key on discovery tools, job tools or a refusal made before a run is prepared.
A `pi` or `kimi` model or effort refusal that points at `amicus_models` now carries `repair.next_step` `use_allowed_value`, where it carried `correct_arguments`.
A `pi` `invalid_model` refusal keeps `details.field`, with its catalog reason in `details.reason` as `catalog=<reason>`.
The `kimi` backend is frozen at Kimi Code 2.5 until it is removed in 0.15.0 or later: a newer kimi release is outside the supported set, and `amicus_backends` warns on it.

## Upgrading from 0.12.0

The changes below are the ones an operator running amicus 0.12.0 may have to handle before running 0.13.0.
`CHANGELOG.md`'s 0.13.0 section lists every user-visible change since 0.12.0, including the ones that require no migration.
A job result stored by 0.12.0 is still readable: `RESULT_FORMAT` did not move.
The discovery surface moves to `amicus/0.1/schema-63`, so a fingerprint-aware client re-reads the catalog once.
The default `AMICUS_BACKENDS` profile now includes `pi`; where the pi CLI is not installed, `amicus_backends` reports it with `status.installed: false`, adds no warning, and nothing else changes, and an explicit `AMICUS_BACKENDS` enables `pi` only if it names it.
A `pi` call needs an exact `provider/id`, from `AMICUS_PI_MODEL` or the call's `model`, listed by `pi --list-models`; without one the call is refused before it spends.
The `kimi` backend still works, but is deprecated: `amicus_backends` and every envelope from a `kimi` call carry a `deprecation` marker, and it is removed in 0.15.0 or later.
To move from `kimi` to `pi`, install the pi CLI and give it the provider's credentials, enable `pi`, set `AMICUS_PI_MODEL` to the exact `provider/id` the kimi config used (for example `openrouter/moonshotai/kimi-k3`), confirm `amicus_backends` reports `pi` ready, and pass `backend: "pi"`.
A `pi` delegate's writes are not confined to the worktree, since pi has no OS sandbox, and a shell command it leaves running in the background can outlive the run (#424).

## Upgrading from 0.11.1

The changes below are the ones an operator running amicus 0.11.1 may have to handle before running 0.12.0.
`CHANGELOG.md`'s 0.12.0 section lists every user-visible change since 0.11.1, including the ones that require no migration.
A job result stored by 0.11.1 is still readable: `RESULT_FORMAT` did not move.
The discovery surface moves to `amicus/0.1/schema-59`, so a fingerprint-aware client re-reads the catalog once.
`amicus_models` gains `truncated` and `truncation_hint`; `truncated` is true when `models` stops at amicus's bound on a larger catalog, and an absent slug may then still be valid.
A kimi call naming a catalogued alias past the 256th, with a `reasoning_effort` that alias does not declare, is now refused as `invalid_reasoning_effort` before any spend, where 0.11.1 passed the effort to kimi, which ignored it.
A kimi run on Kimi Code 2.5 or later now runs with `--environment local`, so a remote `[environments] default` in kimi's config.toml no longer applies to it; a kimi older than 2.5 is unaffected.
An environment that pins `fastmcp` below 4.1.4 or `mcp` below 2.3 beside amicus has to lift that pin, because amicus now requires both.

## Upgrading from 0.11.0

Nothing an operator running amicus 0.11.0 has to handle before running 0.11.1.
`CHANGELOG.md`'s 0.11.1 section lists every user-visible change since 0.11.0.
A job result stored by 0.11.0 is still readable: `RESULT_FORMAT` did not move.
The discovery surface stays `amicus/0.1/schema-58`, so a fingerprint-aware client has nothing to re-read.
No tool call 0.11.0 accepted is rejected.

## Upgrading from 0.10.0

The change below is the one an operator running amicus 0.10.0 may have to handle before running 0.11.0.
`CHANGELOG.md`'s 0.11.0 section lists every user-visible change since 0.10.0, including the ones that require no migration.
A job result stored by 0.10.0 is still readable: `RESULT_FORMAT` did not move.
The discovery surface moves from `amicus/0.1/schema-56` to `amicus/0.1/schema-58`, both labelled **Surface**: a fingerprint-aware client re-reads the catalog and nothing else has to change.
No tool call 0.10.0 accepted is rejected.

**A paid kimi run no longer inherits `KIMI_CODE_TRUST_WORKSPACE` (#354).**
Kimi Code 2.2.0 treats its cwd as trusted while that variable is truthy, and a trusted workspace starts the repository's project-level MCP servers.
amicus now drops the variable from every paid kimi run, whatever its value, so a repository amicus runs kimi in is no longer trusted because the server's environment set it.
An operator who set it in the server's environment so kimi would trust the workspaces amicus runs it in no longer gets that, and amicus offers no setting to restore it.
The free probes (`--version`, `--help`, `provider list` and the login probe) still inherit it, and the server's own environment is left alone.

## Upgrading from 0.9.0

The change below is the one an operator running amicus 0.9.0 may have to handle before running 0.10.0.
`CHANGELOG.md`'s 0.10.0 section lists every user-visible change since 0.9.0, including the ones that require no migration.
A job result stored by 0.9.0 is still readable: `RESULT_FORMAT` did not move.
The discovery surface moves from `amicus/0.1/schema-55` to `amicus/0.1/schema-56`, labelled **Surface**: a fingerprint-aware client re-reads the catalog and nothing else has to change.
No tool call 0.9.0 accepted is rejected.

**Upgrade every server that shares a state root (#237).**
0.10.0 serializes every read, write and delete of a workspace's job records across server processes with a lock file, `.records.lock`, in that workspace's directory under the state root.
A 0.9.0 server sharing the same `AMICUS_STATE_DIR` does not take it, so against that server a status or consume call can still briefly read a finished job as failed, and the per-workspace job cap can still be exceeded by one start per process.
Like the per-job worker lock, it is an advisory `flock` and needs a local filesystem to be reliable.
A job list, or a job call with a well-formed job id, for a workspace with no records now creates that workspace's directory to hold the lock file, and one whose lock file cannot be created fails rather than running unlocked.

## Upgrading from 0.8.1

The changes below are the ones a caller using amicus 0.8.1 may have to handle before running 0.9.0.
`CHANGELOG.md`'s 0.9.0 section lists every user-visible change since 0.8.1, including the ones that require no migration.
A job result stored by 0.8.1 is still readable: `RESULT_FORMAT` did not move.
The discovery surface moves from `amicus/0.1/schema-53` to `amicus/0.1/schema-55`, both labelled **Surface**: a fingerprint-aware client re-reads the catalog and nothing else has to change.
No tool call 0.8.1 accepted is rejected.

**An explicit `AMICUS_BACKENDS` that names no backend refuses to start (#308).**
A value whose every entry is unknown, such as a typo or `Codex` for `codex` (names are case-sensitive), used to enable all three backends and report a non-fatal `config_errors` entry; it now enables none and `amicus-mcp` exits 1 naming the variable on stderr, as a relative `AMICUS_STATE_DIR` does.
Unset still enables all three, and a list with at least one valid name still drops the wrong ones with a non-fatal error.
An operator whose configuration started before should check `amicus_backends`' `config_errors` on 0.8.1 for an `AMICUS_BACKENDS entry ... is not an in-tree backend` line, which is the case that now refuses.

**An unstructured review carries its answer at either `detail` (#306).**
A review or adversarial review whose answer amicus could not parse (`review_status: unstructured`) returned `raw_response.text` only at `detail=full`, and `amicus_job_consume_result` at its default `detail=summary` deleted the record after delivering a result with that text nulled.
The text is now delivered at either detail, on the sync call, on `amicus_job_result` and on consume, and the fixed summary no longer promises a later fetch.
A caller that read an unstructured summary and then fetched the record at `detail=full` can drop the second call; one that consumed at summary and lost the answer no longer does.

**`amicus_capabilities` carries `issues_url` (#320).**
A new field on both detail levels names where a defect in amicus itself is reported, with its obligations in the field description: offer it to the user with `error.code`, `fingerprint` and `server_version` rather than opening an issue unasked, and put no prompt input or backend answer in a report.
A client with a closed schema for `amicus_capabilities` must admit the field.

## Upgrading from 0.8.0

The changes below are the ones a caller using amicus 0.8.0 may have to handle before running 0.8.1.
`CHANGELOG.md`'s 0.8.1 section lists every user-visible change since 0.8.0, including the ones that require no migration.
A job result stored by 0.8.0 is still readable: `RESULT_FORMAT` did not move, and a record 0.8.0 finalized gains the `done` stamp 0.8.1 writes on its next successful read.
No change in 0.8.1 rejects a call 0.8.0 accepted.

**A stored result that cannot be read is a temporary error, not a failed job (#280).**
A finished job whose `result.json` exists but cannot be opened, as after a permission blip or an `EIO` or `EMFILE` error, read as `failed`, and `amicus_job_result` returned `job_failed` with a repair that says to start a new job.
It now returns `internal_error` with `temporary: true`, a `retry_after_ms`, and a repair naming the same free call with the same arguments, including the `detail` a result fetch or consume was asked for; the message says the job is not failed and not to start a new one.
On a record not yet stamped `done`, `amicus_job_status`, `amicus_job_cancel` and `amicus_job_list` can return the same error, and a sync call or a keyed replay that meets it returns it instead of a result; on a stamped record only a result fetch opens the file, so the others answer from the stamp.
A caller that branched on `job_failed` to start a new paid job should instead repeat the free call named in `error.repair` after `retry_after_ms`; the record is kept, a consume on it deletes nothing, and it holds a slot of the per-workspace job cap until it reads back or `AMICUS_JOB_TTL` expires it.
A result that parses but does not validate is unchanged from 0.8.0: `internal_error` with `temporary: false` and `start_new_job`.

**The conformance kit refuses more plugins (#127).**
This reaches only code that loads a backend plugin directly, since `AMICUS_BACKENDS` still accepts the three in-tree ids alone.
`check_backend` now probes the effort gate as the contract declares it, so a plugin whose contract declares `shape_only` validation but whose `validate_request` accepts a malformed level, or whose refusal is not `invalid_reasoning_effort`, reports a violation and does not load; `check_contract` refuses a contract that pairs `effort_silently_ignored_upstream` with `shape_only`.
A plugin that refuses every request pre-spend, for a configuration error it reports itself, still loads: the probes are skipped for it.
The new `check_prepared_run` is for a plugin's own tests and is never called at load.

## Upgrading from 0.7.0

The changes below are the ones a caller using amicus 0.7.0 may have to handle before running 0.8.0.
`CHANGELOG.md`'s 0.8.0 section lists every user-visible change since 0.7.0, including the ones that require no migration.
A job result stored by 0.7.0 is still readable: `RESULT_FORMAT` did not move.
No change in 0.8.0 rejects a call 0.7.0 accepted.

**An error a keyed run stores is never temporary (#254).**
A paid call made with an `idempotency_key` whose run ends in an error that was temporary, such as `backend_rate_limited`, `nonzero_exit` or `internal_error`, now returns it with `temporary: false` and `retry_after_ms: null`, because repeating the call under the same key only replays that stored error.
Where the repair said `retry_after_delay`, it now says `use_new_idempotency_key` on the same tool, and a delay the backend asked for is stated in the repair's text instead of `retry_after_ms`.
A caller that retried a keyed call under the same key on `temporary: true` should retry under a new `idempotency_key`, after any delay the text names; the retry is a new paid run.
The same failure on an unkeyed call is unchanged.

**A job result that cannot be read is never temporary (#277).**
A finished job whose stored result does not validate returns `internal_error` with `temporary: false` and `start_new_job`, where it said `temporary: true`.
Start a new job, with a new `idempotency_key` if the call passed one, rather than reading the result again.
Such a record holds a slot of the per-workspace job cap until `AMICUS_JOB_TTL` expires it, and neither a fetch nor a consume frees it.

**A workspace deleted before the backend started is `invalid_workspace_root` (#259).**
A consult or review whose workspace directory vanished between resolving it and starting the backend CLI failed as `<backend>_not_found`, such as `codex_not_found`, whose repair says to install the CLI.
It now fails as `invalid_workspace_root`, with the `details.reason` of the workspace's source, as a vanished workspace already did wherever amicus runs git in it.
A caller that branched on `<backend>_not_found` for that case should pass an existing `workspace_root` instead of reinstalling the CLI.

## Upgrading from 0.6.0

The changes below are the ones a caller using amicus 0.6.0 may have to handle before running 0.7.0.
`CHANGELOG.md`'s 0.7.0 section lists every user-visible change since 0.6.0, including the ones that require no migration.
A job result stored by 0.6.0 is still readable: `RESULT_FORMAT` did not move.

**A sync `timeout` is never temporary, and its repair names the `_async` twin (#245).**
On codex and kimi the envelope said `temporary: true` with `retry_after_delay`; it now says `temporary: false` with `start_new_job` and `repair.tool` set to the verb's `_async` tool.
Claude's `temporary` and `next_step` are unchanged; it now also names the `_async` tool and shares the new text.
The `_async` tool runs to `AMICUS_JOB_MAX_SECONDS`, not `timeout_seconds`, so it is named only when `AMICUS_JOB_MAX_SECONDS` exceeds the deadline that passed; otherwise `repair.tool` is absent and the text says to narrow the task or have the operator raise `AMICUS_JOB_MAX_SECONDS`.
A background run (an `_async` job or a keyed sync call) that passes `AMICUS_JOB_MAX_SECONDS` returns `timeout` with no `repair.tool` and prose naming that deadline.
A caller that retried the same sync call on `temporary: true` should start the `_async` twin named in `repair.tool`, when there is one, with its original arguments instead; the retry is a new paid run.

**A backend a verb never accepts is rejected at the boundary (#246).**
`amicus_delegate` with `claude`, or `amicus_adversarial_review` with `codex` or `kimi`, now fails as `invalid_arguments` with `details.allowed_values`, where it failed as `feature_unsupported`.
A caller that branched on `feature_unsupported` for those picks should read the tool's `backend` enum, which is now the accepted set.

**A new paid call can be refused as `job_cap_reached` (#244).**
0.6.0 made room under the per-workspace cap (`AMICUS_JOB_MAX_COUNT`, default 50) by evicting the oldest finished records, including results nobody had fetched.
0.7.0 evicts only expired records, terminal errors, results it has already returned once and records an earlier release wrote, counts running jobs toward the cap, and refuses a new paid call before anything is spent when only running jobs and unfetched results remain.
A result 0.6.0 stored carries no delivery record, so 0.7.0 still evicts it at the cap like any other earlier-release record: fetch any 0.6.0 result you still need before the upgraded server starts another paid call in that workspace.
A caller that starts many jobs without fetching their results should fetch or consume them, or cancel a running job, and then retry; the error's repair lists the workspace's jobs.

**A stale client root is refused as `invalid_workspace_root`, reason `root_not_a_directory` (#248).**
A handshake-era client whose advertised first root no longer exists used to get `git_unavailable` from the first git-based call; it now gets the workspace refusal, with no repair, before any work.
Fix the root the client advertises, or pass `workspace_root`.

## Upgrading from 0.5.0

The changes below are the ones a caller or operator using amicus 0.5.0 may have to handle before running 0.6.0.
`CHANGELOG.md`'s 0.6.0 section lists every user-visible change since 0.5.0, including the ones that require no migration.
A job result stored by 0.5.0 is still readable: `RESULT_FORMAT` did not move.

**`amicus_job_consume_result` deletes a failed, cancelled or timed-out job's record, and `not_done` is now `state_changed` (#126).**
Such a job still returns its terminal error, and `meta.consume` now reports the delete, so a repeat call returns `job_not_found` after `removed` or `missing`; in 0.5.0 the record stayed until it expired or the per-workspace cap evicted it, and no `meta.consume` was attached.
A caller that read a terminal error through consume and then expected the record to remain must read it with `amicus_job_result` instead, which deletes nothing.
A caller that branched on `meta.consume.discard_outcome` being `not_done` must branch on `state_changed`, which means the record was not, or not verifiably, still in the state the call returned it in; its `follow_up` still names the `amicus_job_status` call that shows what is left.
A failed record the store cannot prove final returns `state_changed` on every retry and stays until it expires or is evicted, so stop retrying it.

**An answer the output capture cut is `answer_unavailable`, not a shorter or earlier answer (#198).**
0.5.0 could deliver a Kimi consult or review whose final message was dropped at `AMICUS_MAX_OUTPUT_BYTES` as `ok: true` with the interim message before it, and a Claude envelope cut the same way as `invalid_json`.
Both are now `answer_unavailable`, with `error.details.reason` `stream_truncated` (repair `reduce_input`: narrow the task, ask for a shorter answer, or raise `AMICUS_MAX_OUTPUT_BYTES`) or `stream_capture_failed` (temporary, repair `retry_then_report`).
A caller that handled `answer_unavailable` only for a refused answer file, or `invalid_json` for a cut Claude envelope, should branch on `error.details.reason`; the code is now listed on `amicus_adversarial_review` and its async twin as well.
An answer read from a file, and a Kimi delegate's diff, are unaffected.

**A `CODEX_HOME` that is not an absolute path as written is refused (#193).**
A relative value, or one starting with a literal `~`, used to name one directory to the server and another to each codex run, and codex does not expand `~` at all.
A paid Codex call now fails before codex starts, as `user_config_rejected`, and `amicus_backends` reports codex with `authenticated: null` and a warning naming the variable.
Set `CODEX_HOME` to an absolute path in the environment amicus runs in, or unset it to use codex's default; an empty value is still treated as unset.

## Upgrading from 0.4.0

The changes below are the ones an operator or caller using amicus 0.4.0 has to handle before running 0.5.0.
`CHANGELOG.md`'s 0.5.0 section lists every user-visible change since 0.4.0, including the ones that require no migration.

**A job result stored by 0.4.0 is no longer readable (#140, #162).**
`RESULT_FORMAT` moved from 7 to 9: to 8 because `findings_diagnostics.reasons` gained `backend_artifact_reference_removed`, and to 9 because `error.code` gained `answer_unavailable`, each a value a 0.4.0 reader's closed enum rejects.
`amicus_job_result` and `amicus_job_consume_result` return `job_result_incompatible` for a record 0.4.0 wrote.
Fetch or consume any stored result you still need before upgrading; the record itself stays until `AMICUS_JOB_TTL` or the per-workspace cap evicts it.

**A finding that cited one of amicus's own temporary files no longer carries it (#140).**
On Kimi, which is handed its prompt as a file, a finding could come back with `file` set to that temporary path and `line` set to an offset into amicus's framing.
Such a `file` is now null together with its `line`, the path is replaced by `[amicus temporary file]` wherever the answer's text named it, and `findings_diagnostics.reasons` says `backend_artifact_reference_removed` at `dropped: 0`.
A caller that treated any non-null `findings_diagnostics` as loss should read the reason: this one loses nothing a caller could have opened.

**`amicus_dry_run` is gone (#204).**
It was the deprecated alias of `amicus_review_changes_dry_run` since 0.3.0 (#98), with a marker in its lifecycle `_meta` and on its `amicus_capabilities` row naming 0.5.0 as its removal, and ADR 0028 removes a tool at that release.
Call `amicus_review_changes_dry_run` with the same arguments; the result is the same except that `tool` names the tool you called.
A call to the old name now returns `isError: true` with the text `Unknown tool: 'amicus_dry_run'` and no `structuredContent`: it comes from the MCP layer, so there is no amicus error envelope and no `error.code` to branch on.

**An answer file amicus refuses to read is `answer_unavailable`, not an empty answer (#162).**
amicus reads a backend's answer file only if it is a regular file within a 1,000,000-byte limit.
A refused file used to be indistinguishable from a backend that wrote nothing: a Codex review returned `invalid_json`, and a Codex consult returned `ok: true` with the summary "(the backend returned no message)".
Both now return `answer_unavailable` with `error.details.reason` set to `artifact_oversize`, `artifact_not_regular` or `artifact_unreadable`; it is temporary only for an unreadable file whose cause passes, such as descriptor exhaustion, and for oversize its repair is `reduce_input`.
A caller that treated "(the backend returned no message)" as the backend having nothing to say should branch on `ok` first, as it always should have.
A delegate whose summary file was refused, and which has no other whole answer from the backend, is still `ok: true` when its diff was captured, with the diff and a `meta.security_warnings` entry.

## Upgrading from 0.3.0

The changes below are the ones an operator or caller using amicus 0.3.0 has to handle before running 0.4.0.
`CHANGELOG.md`'s 0.4.0 section lists every user-visible change since 0.3.0, including the ones that require no migration.

**Sibling environment names are no longer read (#176).**
`CODEX_IN_CLAUDE_*`, `MOONBRIDGE_*` and `CLAUDE_IN_CODEX_*` supplied a setting through 0.3.0 when the `AMICUS_*` name was unset; from 0.4.0 they supply nothing.
Rename each to the `AMICUS_*` name in the table above; a name left set is reported by `amicus_backends`, for a backend setting only while that backend is enabled and loaded, and otherwise ignored.
The settings where this matters most are the ones whose default is looser than what you had set, such as `CODEX_IN_CLAUDE_ISOLATION=ignore-rules` or `CLAUDE_IN_CODEX_CLAUDE_CONFIG=safe`, which now fall back to `inherit`.

**A review amicus cannot parse is delivered as `unstructured` (#139).**
A review or critique whose answer is not one readable JSON object returned `invalid_json` or `schema_violation`; it now returns `ok: true` with `review_status: unstructured`, `verdict` and `confidence` set to `unknown`, and the whole answer in `raw_response.text` at `detail="full"`.
Branch on `review_status` before reading the verdict, and read that text before paying for the same review again.
Only an answer amicus could not read at all is still an error: `invalid_json` for an empty one, or `empty_response` on Kimi, which detects it first, and, from 0.5.0, `answer_unavailable` for an answer file amicus refuses to read (see "Upgrading from 0.4.0").

**A job result stored by 0.3.0 is no longer readable (#139).**
`RESULT_FORMAT` moved from 6 to 7 for the unstructured review result, so `amicus_job_result` and `amicus_job_consume_result` return `job_result_incompatible` for a record 0.3.0 wrote rather than manufacturing the new shape for an older run.
Fetch or consume any stored result you still need before upgrading; the record itself stays until `AMICUS_JOB_TTL` or the per-workspace cap evicts it.

## Upgrading from 0.2.0

The changes below are the ones a caller written against amicus 0.2.0 has to handle.
`CHANGELOG.md`'s 0.3.0 section lists every user-visible change since 0.2.0, and a caller written against 0.2.0 needs to change nothing for the ones not listed here.

**Every success `meta` is sparse on the wire (#47).**
A `meta` key whose value is null is omitted from every tool's success, not only from a delivered paid result as before.
Read an absent key as null.
Seven keys are always present, and the result-meta schema requires exactly them: `elapsed_ms`, `truncated`, `compat_warnings`, `security_warnings`, `redacted_paths`, `request_id` and `fingerprint`.

**A review that did not run reports `confidence: unknown` (#54).**
`review_status: not_run` carried `confidence: low`; it now carries `unknown`, the value an unreadable backend rating has carried since 0.2.0.
Branch on `review_status` for whether a review ran, and read `unknown` as "no rating", never as a low one.

**A finished job's `poll_after_ms` is null (#95, #101).**
`amicus_job_status`, `amicus_job_cancel` and a replayed keyed `_async` handle report `poll_after_ms: null` on every terminal status; a replayed handle used to report `1000`.
While a job runs the hint grows with its elapsed time to a ceiling of 30 s, where the SDK amicus was built on stopped at 10 s.
Poll only while `status` is `running`; a caller that read a non-null hint as "still running" waited one extra interval on every finished job.

**The free discovery tools default to a summary (#46).**
`amicus_capabilities(detail="contracts")` is rejected as `invalid_arguments`, and the default `amicus_backends` omits four disclosure fields; the "Discovery defaults are concise" section above has the replacement calls.

**A review amicus cannot parse is delivered as `unstructured` (#139).**
A review or critique whose answer is not one readable JSON object returned `invalid_json` or `schema_violation`; it now returns `ok: true` with `review_status: unstructured`, `verdict` and `confidence` `unknown`, and the whole answer in `raw_response.text` at `detail="full"`.
Branch on `review_status` before reading the verdict, and read that text before paying for the same review again.
Only an answer amicus could not read at all is still an error: `invalid_json` for an empty one, or `empty_response` on Kimi, which detects it first, and, from 0.5.0, `answer_unavailable` for an answer file amicus refuses to read (see "Upgrading from 0.4.0").

**A job result stored by 0.2.0 is no longer readable (#65, #52, #139).**
`RESULT_FORMAT` moved from 4 to 15, so `amicus_job_result` and `amicus_job_consume_result` return `job_result_incompatible` for a record 0.2.0 wrote, rather than a result whose new fields would answer for a run that never measured them.
Fetch or consume any stored result you still need before upgrading; the record itself stays until `AMICUS_JOB_TTL` or the per-workspace cap evicts it.

**An empty `idempotency_key` is rejected (#66).**
The four `_async` tools accepted `""`; every paid tool now rejects it before spending as `invalid_arguments` (`minLength: 1`).
Omit the key instead.

**`amicus_dry_run` is a deprecated alias (#98), and 0.5.0 removed it (#204).**
Call `amicus_review_changes_dry_run`.

**Two workspace errors carry no `repair` (#42).**
`invalid_workspace_root` and `workspace_outside_roots` omit the `error.repair` key, because no call can supply the caller's directory; read `details.field`, `details.reason` (a fixed token naming the cause, #214) and `error.candidate_roots` instead.
Every other repair that names a tool carries a complete call in `repair.arguments`.

**Claude adversarial reviews default to `config_mode="safe"` (#64).**
An adversarial review no longer inherits your Claude configuration unless the call passes `backend_options.config_mode` as `inherit` or `scoped`, the two modes that read the workspace's `CLAUDE.md` and `.claude/settings.json` (and, under `inherit` only, `.claude/settings.local.json`); the "Behavior deltas" section above has the details.
`amicus_backends` reports that option's per-verb defaults in `default_by_verb`, and its common `default` is null where the verbs differ.

**A bool in a prose list is dropped and counted (#52).**
0.2.0 delivered a bool entry of `questions`, `assumptions` or `next_steps` as the string `"True"` or `"False"`.
It is now dropped and counted in `lists_diagnostics`, as a null, object or array entry is.

**A resource's size is the native `size` field (#48).**
The `size_bytes` key under the `dev.bconnelly.amicus/triage` `_meta` block is gone; read `Resource.size`, which only the three static resources carry.
