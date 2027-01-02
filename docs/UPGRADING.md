# Upgrading amicus

Release-to-release upgrade notes for amicus operators and MCP clients, newest first.
For every user-visible change, see [`CHANGELOG.md`](../CHANGELOG.md).
For migrating from the archived sibling servers (`codex-in-claude`, `moonbridge`, `claude-in-codex`), see [`docs/MIGRATION.md`](MIGRATION.md).

## Upgrading from 0.22.0

The fingerprint moves to `amicus/0.1/schema-115`, so a fingerprint-aware client re-reads the catalog.
Nothing a caller sends has to change.

### Action required

- **Stored results (`RESULT_FORMAT` 15):** Fetch or consume any result a 0.22.0 server stored before upgrading, because `RESULT_FORMAT` moves to 15 to carry `feature_pin_overridden`.
- **Invalid or disallowed `AMICUS_CODEX_EXTRA_ARGS`:** Remove any `-c web_search`, `-c features.memories`, `-c features.memory_tool`, or `--enable`/`--disable` of `memories` or `memory_tool` from `AMICUS_CODEX_EXTRA_ARGS`; invalid entries now refuse every codex run pre-spend as `extra_args_rejected` (#805, #811), and `amicus_backends` shows the reason as a warning.
- **Managed codex layers that leave `memories` or `remote_plugin` on:** Ask the administrator to drop that setting, or use another backend, because every codex run under such a layer is now refused pre-spend as `feature_pin_overridden` (#812, #815), with `details.reason` saying which case it is.
- **Clients reading `error.backend: null`:** Stop treating `error.backend: null` as "refused before dispatch"; a paid call refused for a blank prompt input or a `backend_options` violation now carries the selected backend there, as `meta.backend` already did.

### Behavior and schema changes

- **Codex memories, web search, and managed feature pins:** Every codex run now disables codex's memories feature and built-in web search (#805), and `amicus_backends(detail="full")` says so under `implicit_context` and `egress`.
  A codex run is refused pre-spend as `feature_pin_overridden` when managed requirements or a legacy `managed_config.toml` leave `memories` (or its alias `memory_tool`, which wins where both are pinned) or `remote_plugin` connectors enabled, or when resolved feature state cannot be read (#812, #815), except that a config file codex cannot load is refused as `user_config_rejected`; requirements disallowing `approval_policy = "never"` are still reported first as `approval_pin_overridden`.
  A legacy `managed_config.toml` or MDM layer can still set another web-search mode undetected, and an administrator turning on `sleep_tool` or `goals` is disclosed rather than refused.
  Feature-state reads run before every codex call (dry runs included) with limits of 10 s for `codex --version` and 30 s per probe (up to ~70 s on codex 0.170+, or ~40 s on older codex); a `-c` override codex rejects or (on codex 0.175+) does not know fails as `extra_args_rejected` where codex's message names that override's key.
  A codex older than 0.175 accepts an unknown key in those reads and refuses it only when the run starts, so a dry run on such a codex does not show it.
- **Error codes and repairs:** `job_result_incompatible` now carries `repair.next_step: inspect_and_retry` instead of `start_new_job` (#816), so a caller offers recovery on a release that reads the record's result format, from the same `AMICUS_STATE_DIR` while the record lasts, before starting a new job.
  A claude run stopped by an Anthropic API account spend cap now fails as a non-temporary `nonzero_exit` naming the cap instead of `claude_rate_limited` (#761); a 429 throttle remains `claude_rate_limited`.
  Reading `amicus://backends/{backend}` or `amicus://models/{backend}` with an unknown backend id now returns `repair.tool: "amicus_backends"`, `repair.arguments: {}`, and `repair.next_step: "use_allowed_value"`.
- **Schema and descriptions:** `amicus_adversarial_review` and `amicus_adversarial_review_async` now accept `codex`, `claude`, and `pi` (adding `adversarial_review` to Codex and Pi, updating their disclosures and `error_codes`, and allowing text-only critiques outside a Git repository on all three backends); `amicus_adversarial_review_dry_run` joins the free preview tools (ADR 0062), giving every paid verb a `_dry_run` preview (21 tools total); `amicus_delegate`, `amicus_delegate_async`, and `amicus_delegate_dry_run` now accept `claude` in addition to `codex` and `pi` (running Claude in restricted edit-only mode with no shell or network tools, rejecting `backend_options.access` pre-spend on `delegate`, surfacing partial permission denials on `meta.security_warnings`, and capturing partial worktree diffs on `budget_exceeded`, ADR 0061); paid tool descriptions note that annotations describe the worst enabled backend, and sync paid tools under `AMICUS_TASKS=1` note when they answer with a task; `amicus://params` adds `cursor`; `amicus_capabilities.annotations_reading` includes pi's `.pi/commands/` startup rename; `amicus_job_result`, `amicus_job_consume_result`, and `amicus_job_export_diff` require `meta` in `outputSchema`; `context_too_large` leaves the `error_codes` rows of `amicus_review_changes_async`, `amicus_adversarial_review`, and `amicus_adversarial_review_async` while staying in the closed enum; and `backend_options` drops its duplicate nested object description.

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
Rename each to the `AMICUS_*` name in the [`MIGRATION.md`](MIGRATION.md#environment-variables) table; a name left set is reported by `amicus_backends`, for a backend setting only while that backend is enabled and loaded, and otherwise ignored.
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
`amicus_capabilities(detail="contracts")` is rejected as `invalid_arguments`, and the default `amicus_backends` omits four disclosure fields; [`MIGRATION.md`](MIGRATION.md#discovery-defaults-are-concise) has the replacement calls.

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
An adversarial review no longer inherits your Claude configuration unless the call passes `backend_options.config_mode` as `inherit` or `scoped`, the two modes that read the workspace's `CLAUDE.md` and `.claude/settings.json` (and, under `inherit` only, `.claude/settings.local.json`); [`MIGRATION.md`](MIGRATION.md#behavior-deltas) has the details.
`amicus_backends` reports that option's per-verb defaults in `default_by_verb`, and its common `default` is null where the verbs differ.

**A bool in a prose list is dropped and counted (#52).**
0.2.0 delivered a bool entry of `questions`, `assumptions` or `next_steps` as the string `"True"` or `"False"`.
It is now dropped and counted in `lists_diagnostics`, as a null, object or array entry is.

**A resource's size is the native `size` field (#48).**
The `size_bytes` key under the `dev.bconnelly.amicus/triage` `_meta` block is gone; read `Resource.size`, which only the three static resources carry.
