# Backend CLI compatibility checks, by consequence

amicus maintains a set of assumptions about each backend CLI: flags it sends, config keys it pins, output it parses, and stderr wording it classifies.
Each new CLI release is a reason to re-check them, and the cost of that is real.
This page classifies every such check by what breaks when it is wrong, so that the cost is spent where a miss is unsafe and not where it is only less informative (issue #818).

It is a classification, not a change: nothing here weakens a check.
An item marked as chosen to relax has its own issue, and stays as it is until that issue is resolved.

## The two classes

**Keep.**
A miss changes authority, exposure, spend or result integrity, or hands the caller a wrong repair.
"Authority" is what a run may do: its sandbox, its tools, its approvals.
"Exposure" is what a run sends, loads or leaves on disk, and what amicus discloses about that.
"Spend" is whether a call is paid for, paid for twice, or stopped at its cap.
"Result integrity" is whether the answer amicus delivers is the one the backend gave.
A wrong repair counts because an agent follows `error.repair`: an error that says "retry in 60 s" or "update the plugin" when neither is true is acted on.

**Diagnostic.**
A miss costs detail only.
The failure is still reported, under a conservative generic error whose repair is still true, and nothing is retried unsafely.
A diagnostic check is a candidate to relax, which means a new CLI release no longer obliges anyone to re-observe it.
Not every candidate is worth relaxing: several cost nothing to keep.

## Codex: what the contract checks at run time

Every row is in `src/amicus/backends/codex/contract.py` unless it names another file.

| Check | If it is wrong | Class | Reason |
| --- | --- | --- | --- |
| `ALWAYS_SEND_FLAGS`, sent ungated (`--sandbox`, `--ignore-user-config`, `--ignore-rules`, `--ephemeral`, `--output-last-message`, `--output-schema` among them) | a guarantee is dropped without a failure | Keep | authority, exposure and result integrity: these flags carry the sandbox, the isolation option, session persistence and the answer file |
| `VALID_SANDBOXES` and `FORBIDDEN_SURFACE_PHRASES` | a run starts under a wider sandbox, or a bypass flag reaches a default path | Keep | authority |
| The six `PLUGIN_OWNED_CONFIG_KEYS` pins, `approval_policy="never"` and the two workspace-write pins among them | a user config or profile grants approvals, network access or extra writable roots | Keep | authority and exposure |
| `MODEL_RUN_DISABLED_FEATURES` and `FEATURE_ALIASES` (`remote_plugin`, `sleep_tool`, `goals`, `memories` and its `memory_tool` alias) | the model is offered a tool or a memory amicus says it is not | Keep | authority and exposure: these are the model-facing tool-disable controls |
| The web-search pin, by flag or by key | a run searches the web while amicus discloses that it does not | Keep | exposure |
| The requirements probe: `requirements_probe_args`, `parse_managed_requirements`, `REQUIREMENTS_PROBE_MIN_VERSION` | a managed policy overrides the approval pin or forces memories on, and the run goes ahead | Keep | authority: this is the managed-requirements refusal (`approval_pin_overridden`, `feature_pin_overridden`) |
| The resolved-feature probe: `features_probe_args`, `parse_resolved_features`, `REFUSED_WHEN_ENABLED` | a managed layer turns memories or `remote_plugin` back on over the disables, and the run goes ahead | Keep | authority and exposure: this is the only check of a feature the legacy `managed_config.toml` layer turns on (the requirements probe sees that layer's approval policy only), and the only managed-layer check at all on codex 0.152 through 0.169 |
| `parse_startup_config_load_failure` | a config file codex cannot load is refused as a pin override instead of as the user's own config | Keep | wrong repair: `approval_pin_overridden` and `user_config_rejected` send the caller to different people |
| `parse_startup_probe_override_rejection` and `parse_features_probe_override_rejection` | an operator's `-c` override codex refuses is reported as a pin override or as the user's own config instead of as the operator's entry | Keep | wrong repair: `extra_args_rejected` sends the caller to `AMICUS_CODEX_EXTRA_ARGS`, and the other two codes to an administrator or a config file |
| The `AMICUS_CODEX_EXTRA_ARGS` admission rules and the reserved keys behind them | an operator argument overrides a pin, or its value is echoed | Keep | authority and exposure |
| The developer-instructions carrier (`DEVELOPER_INSTRUCTIONS_CONFIG_KEY` on argv) | a prompt input rides a carrier that amicus does not disclose | Keep | exposure: AGENTS.md rule 18 |
| The effort carrier, chosen from `exec --help` (`EFFORT_FLAG`, `MODEL_REASONING_EFFORT_CONFIG_KEY`, `HELP_GATED_FLAGS`) | the requested effort or model is silently not applied | Keep | result integrity, and for `--model` the operator's model policy |
| Result and event extraction (`normalize.py`, the answer file, `--output-schema`) | the delivered answer is not the backend's | Keep | result integrity |
| `CONTRACT_DRIFT_STDERR_PATTERNS` and `is_contract_drift` | a rejected flag is reported as a generic failure, or a generic failure as drift | Keep | wrong repair: `cli_contract_changed` tells the caller to update the plugin |
| The four config grammars: `parse_strict_config_rejection`, `parse_unsupported_config_setting`, `parse_invalid_config_value`, `parse_invalid_config_file_value` | a config rejection is not attributed | Keep | wrong repair: they run ahead of the substring matchers on purpose, and an unparsed rejection can satisfy one of those and be reported as drift, auth or a rate limit |
| `strip_override_deprecation_warnings` and `OVERRIDE_DEPRECATION_WARNING_FLAGS` | a rejection behind a new warning line is not parsed | Keep | the same wrong repair as the row above, one step earlier |
| `AUTH_FAILURE_PATTERNS` and the `login status` readiness probe | an unauthenticated backend is reported ready, or an auth failure as something else | Keep | spend and wrong repair: readiness decides whether a paid call is attempted |
| `RATE_LIMIT_PATTERNS`, `MODEL_AT_CAPACITY_PATTERN` among them, and `is_usage_limit` | a plan usage limit is given the 60 s default backoff, or a rate limit is reported as a generic exit with no backoff at all | Keep | wrong repair: `retry_after_delay` on a limit that lifts in hours sends an agent into a retry loop, and the capacity phrase is the only rate-limit marker in the message codex prints for it |
| `parse_retry_after_ms` | a rate limit that states its delay gets the 60 s default, and a usage limit that states a relative delay is handled as one that states none | Keep | wrong repair: a caller told to retry in 60 s when codex said 300 s retries early |
| `REASONING_EFFORT_REJECTION_MARKERS` and `is_effort_flag_value_rejection` | a rejected effort is reported as contract drift | Keep | wrong repair: `invalid_reasoning_effort` names the argument to fix |
| The disclosure strings (`READ_SCOPE_FACT`, `WORKSPACE_WRITE_SCOPE_FACT`, `SKILLS_DISCOVERY_FACT`, `MEMORIES_FACT`, `WEB_SEARCH_FACT`, `APPROVAL_POLICY_FACT`) | `amicus_backends` states something the CLI no longer does | Keep | exposure: the disclosure is what a caller consents on |
| `SUPPORTED_VERSIONS` | a version nobody checked carries no warning | Keep | it is advisory and never blocks, but it is the only record that the rows above were re-read for a minor |
| `parse_usage_limit_reset` and its date, clock and zone grammar | the reset time is not echoed | Diagnostic, relaxed (#821) | the code, `inspect_and_retry` and the absence of a `retry_after_ms` are the same with or without a time read; what differs is the message, `details.reason` and the repair's prose, which without a time say the delay is unknown; the parser is kept as it is and its wording is no longer reconciled on an upgrade |
| `KNOWN_MODEL_SLUGS` as the fallback model listing | `amicus_models` lists a stale set when codex's own cache is unreadable | Diagnostic, relaxed (#822) | the listing is advisory and marked `source: "static"`, and a slug it lacks is still accepted on a call; it is refreshed when a slug in it is no longer served or a release needs a new default, not on every minor, and its dated observations live in `CODEX-CLI-VERSIONS.md` |
| The served catalog's `default_reasoning_level` and `supported_reasoning_levels` shapes (`models.py`) | a model's efforts are listed as unknown | Diagnostic | the parser degrades to `None` and the backend validates the real value; kept because the degradation is silent, and moved by #822 from the logged-in catalog read to `scripts/check_codex_model_shapes.py`, which checks both shapes strictly in the bundled catalog and in the models cache amicus parses |
| The switch-models advice added by `is_model_at_capacity` | the advice is not added | Diagnostic | once the phrase is recognised as a rate limit, which the keep row above covers, the advice changes only the repair's prose; it rides the same pattern, so there is nothing separate to relax |
| `LOGIN_METHOD_CHATGPT` and `LOGIN_METHOD_API_KEY` | the login method is missing from the probe's detail string | Diagnostic | readiness is the probe's exit status, and `status.py` publishes the detail only when the probe could not answer, so the method reaches no caller today; nothing to save |
| `USAGE_EVENT_MARKERS` and usage extraction | `meta.usage` is null or partial | Diagnostic | codex takes no budget cap from amicus, so usage is reporting only; kept because tolerant parsing degrades it silently |

## Codex: the steps of the upgrade procedure

The steps are those of [`UPGRADING-CODEX.md`](UPGRADING-CODEX.md), and [`CODEX-CLI-VERSIONS.md`](CODEX-CLI-VERSIONS.md) records which of them each supported version received.

| Step | What it protects | Class | A new release still requires it |
| --- | --- | --- | --- |
| 1. The mechanical check (`check_backend_compat.py`) | `ALWAYS_SEND_FLAGS` still declared, the version in the supported set | Keep | yes |
| 2. `compare`: authenticating the old binary against its committed help capture | every later comparison, which is only as good as its baseline | Keep | yes |
| 2. `compare`: the help surfaces and `features list` | a removed flag or a feature whose default moved | Keep | yes |
| 2. Reading upstream source for each feature whose stage or default moved | whether a new feature can reach a `codex exec` run | Keep | yes |
| 2. The model-facing tool catalog capture, with both disable controls | that the disables still remove the tools | Keep | yes; its models are the bundled catalog's and one run on codex's fallback metadata, read from the binaries (#822) |
| 2. The served model catalog (`compare --debug-models`, which needs a login) | `KNOWN_MODEL_SLUGS` matching what is served | Diagnostic, relaxed (#822) | no: the capture no longer takes its model set from the tuple, which it reads only to name the slugs it left out, and `--debug-models` stays as an option |
| 2. The reasoning-level shapes (`check_codex_model_shapes.py`) | the two shapes `models.py` reads, in the bundled catalog and in the models cache | Diagnostic | yes, and it needs no login of its own; it exits 3 until a logged-in run of the new binary has rewritten the cache, which the live gate does |
| 3. Zero-spend: pins and disables under `--strict-config`, on both carriers | a renamed, removed or no longer admitted pin | Keep | yes |
| 3. Zero-spend: the strict-config, invalid-value and retired-setting grammars | config rejections attributed to the right party | Keep | yes |
| 3. Zero-spend: the contract-drift grammar | `cli_contract_changed` still recognised | Keep | yes |
| 3. Zero-spend: logged-out `login status` | the readiness probe | Keep | yes |
| 3. Zero-spend: the logged-in `login status` forms, where they can be observed | the two login-method markers | Diagnostic | the procedure already makes it optional, and the markers reach no caller today |
| 3. Notes and source: flag meaning, sandbox values and the `SandboxWorkspaceWrite` struct | a flag that kept its name and changed its guarantee, or a new widening key that arrives unpinned | Keep | yes |
| 3. Notes and source: implicit context | what codex loads with no flag at all | Keep | yes |
| 3. Notes and source: structured output, event and result surface | the answer and its metadata | Keep | yes for the answer; a lost usage field is diagnostic and is recorded in `CHANGELOG.md` |
| 3. Notes and source: failure classification | auth, capacity and rate-limit wording | Keep, except the reset time | yes for detection and for a relative delay; the reset-time wording is no longer tracked (#821) |
| 3. Notes and source: new capabilities | nothing shipped: it is a scan for what a later change might adopt | Diagnostic | it gates nothing in the support PR; kept because it costs one read of `--help` and is where a new carrier would first show |
| 3. Notes and source: carriers | the rule-18 exemption for the argv token | Keep | yes, and again before every release |
| 3. By hand, zero-spend, on every new minor: the managed-requirements cases with the unpinned run as the positive control, the `app-server --print-startup-config` flag, JSON path and `never` spelling, the config-load failure shape (`sandbox_mode = "yolo"` in a scratch `config.toml`), what both probes print for a refused `-c` value and an unknown `-c` key, flat and dotted, behind the PATH-aliases warning too, and whether a valid `-c` still masks a refused value of the same key in `config.toml`, and the `features list` rows with the disables on argv under a requirements pin and a legacy `managed_config.toml` | whether a requirements pin is still read and refused as `feature_pin_overridden` or `approval_pin_overridden`, whether an unloadable config is still refused as `user_config_rejected`, whether a refused override is still reported as `extra_args_rejected`, and whether `features list` still reports the state a run resolves | Keep | yes, whatever the notes say: `compare` covers none of them |
| 3. Spending and by-hand probes the notes select: memories and web search, reasoning effort, the two workspace-write pins, and the paid approval-policy probe | a key that keeps its name while its meaning, default or precedence changes | Keep | when the notes touch that surface, as the procedure already says; the approval probe only when the maintainer asks, because it spends |
| 4. `SUPPORTED_VERSIONS`, the version record, the tests' literals, the help capture | the claim that this minor was checked, and the next upgrade's baseline | Keep | yes |
| 4. `KNOWN_MODEL_SLUGS` | the fallback listing | Diagnostic, relaxed (#822) | no: only when a slug in it is no longer served or the release needs a new default |
| 5 and 6. Fingerprint, the gate, the live gate under rule 5 | the published surface and the end-to-end proof | Keep | yes |

## Claude and pi

Neither has a per-release procedure of its own: a release becomes an issue through [`WATCHING.md`](WATCHING.md), and both are re-checked before an amicus release.
Their contracts are classified here by section rather than by line, because nothing in either was found to be worth relaxing.

| Backend | Check | Class | Reason |
| --- | --- | --- | --- |
| claude | `ALWAYS_SEND_FLAGS` (`--tools`, `--no-session-persistence`, `--strict-mcp-config` with the empty `--mcp-config`, `--setting-sources`, `--safe-mode`, `--bare`, `--max-budget-usd`) | Keep | authority, exposure and spend: the tool allowlist, prompt persistence, the config modes and the budget stop |
| claude | `--effort` and `VALID_EFFORTS` | Keep | result integrity: claude warns on an effort it does not recognise and runs at its default, so the pre-spend check against this list is the only protection, and no other flag carries the setting when this one is dropped |
| claude | `--model`, help-gated | Keep | authority: it carries the operator's model policy |
| claude | `--disallowed-tools`, help-gated | Keep | authority, as defence in depth: the primary guard, `--tools`, is always sent |
| claude | The JSON envelope: `SUCCESS_SUBTYPES` and result extraction | Keep | result integrity |
| claude | Hook settings detection (`HOOK_SETTINGS_FILES_BY_MODE`) and the disclosure strings | Keep | exposure: hooks run outside the tool allowlist, and the warning is how a caller learns of it |
| claude | Budget-stop, logged-out, invalid-key, auth-mention, permission-denied, rate-limit and drift signatures | Keep | spend and wrong repair: a budget stop may already have spent, and each of the others names a different repair, `claude_permission_error` sending the caller to `backend_options.access` |
| claude | `USAGE_KEYS` | Diagnostic | reporting only: the cap is enforced by the CLI's own `--max-budget-usd`; nothing to save |
| claude | `KNOWN_MODELS` | Diagnostic | a static advisory listing led by aliases that track the latest model; it is not re-derived per release, so there is nothing to relax |
| claude | `SUPPORTED_MAJORS` | Keep | advisory, and covers every 2.x release, so it costs nothing per release |
| pi | `RUN_FLAGS` and `SUPPRESSION_FLAGS` (`--no-session`, `--no-context-files`, `--no-skills`, `--no-extensions`, `--no-mcp`, `--no-prompt-templates`, `--no-themes`, `--no-approve`, `--offline`) | Keep | exposure and authority: no session store, and no context file, skill, extension, MCP server, prompt template or theme is loaded |
| pi | The empty `--append-system-prompt`, `RUN_ENV_SET` and `RUN_ENV_DROP` | Keep | exposure: they keep a discovered `APPEND_SYSTEM.md` inert, turn telemetry and the version check off, and drop a session-directory override |
| pi | `EGRESS`, `CARRIERS`, `READ_ONLY_HONESTY` and `IMPLICIT_CONTEXT_DISCLOSURE` | Keep | exposure: the working directory, user settings, `models.json` and credentials still load, and the disclosure is where a caller learns that |
| pi | `READ_ONLY_TOOLS`, `WRITE_TOOLS` and the fixed system-prompt argv token | Keep | authority, and rule 18: the token must stay a literal |
| pi | The `auth check` readiness probe and the exact-model pre-spend checks | Keep | spend: they are what refuses a call before it is paid for |
| pi | `EFFORTS` and the thinking flag of the model's catalog row | Keep | result integrity, in part: a level outside the vocabulary, or any level but `off` on a model that does not think, is refused before the call; a level a thinking model does not advertise is accepted, pi clamps it, and the levels it advertises inform `amicus_models` and never refuse a call |
| pi | The budget probe's stream reading (`budget.py`: the `auto_retry_start` and `compaction_start` gates, the final stop reasons, `message_end` and `compaction_end`, cost provenance and the `provider` and `estimate` bases) | Keep | spend: this is what enforces `max_budget_usd`, and a renamed gate event lets pi run past the cap unstopped, which is why the names are re-read in pi's source for each supported release |
| pi | Answer selection and failure detection (`normalize.py`: the last assistant `message_end`, the `error` and `aborted` stop reasons, the `length` stop, and `empty_response`) | Keep | result integrity: a provider failure exits 0, so a renamed stop reason would deliver a partial answer as a success |
| pi | The RPC model catalog and its prices (`scripts/check_pi_pricing.py`) | Keep | spend: the prices on `amicus_models` are what a host screens a model's cost on, and a reply amicus cannot read loses them without an error |
| pi | Run-time auth, spend-cap, spend-exhausted, output-reservation, invalid-model, provider-model-not-found, bodiless-404, missing-region, rate-limit and drift signatures | Keep | spend and wrong repair: each maps to a code whose repair differs, and the two provider-configuration ones would otherwise be a generic exit |
| pi | `parse_retry_after_ms` | Keep | wrong repair, as for codex: a miss gives the 60 s default where the provider stated a longer delay |
| pi | `output_reservation_figures` | Diagnostic | the two token figures add detail to an error that is classified without them; nothing to save |
| pi | `SUPPORTED_VERSIONS` | Keep | advisory; it is what the watch compares a new minor against |

## The release steps that touch a backend CLI

| Step ([`RELEASING.md`](RELEASING.md)) | Class | Reason |
| --- | --- | --- |
| Bring each CLI to npm's `latest` before the evidence run, where a deprecated backend may stay behind on a version its contract supports and a fix release may hold a backend below a `latest` the contract does not support | Keep | the release vouches for those exact versions |
| `check_backend_compat.py`: installed, authenticated, a supported version, every `ALWAYS_SEND_FLAGS` flag declared, `latest` readable | Keep | each fails closed, and the check costs one command |
| Reading a `FLAGS DIFFER` against the newest capture | Keep | the script reports the difference and does not fail on it, so the lookup of each removed flag in the contract is the check |
| The evidence script's version checks: it refuses before any gate when an installed CLI is not the version planned, and fails the record when one changes during the run | Keep | the record names the versions it vouches for |
| `check_pi_pricing.py` | Keep | spend, as above |
| The rule-18 carrier re-check | Keep | exposure: the exemption holds only while no alternative is found, and the looking is the evidence |
| The live gates under rule 5 | Keep | the only end-to-end proof, and the only step that spends |

## What was chosen to relax

Two items, each with its own issue.
Neither was relaxed by this page: each is relaxed by the change that resolves its issue, and is marked relaxed below once that change has landed.

**The usage-limit reset time (#821), relaxed.**
`parse_usage_limit_reset` reads a clock time out of codex's usage-limit message.
A miss changes the error's message, its `details.reason` and the prose of its repair, and leaves its code, its `inspect_and_retry` step and the absence of an automatic delay as they are.
The decision is to keep the parser exactly as it is and to stop reconciling its wording, rather than to reduce the grammar: the grammar costs nothing while it reads what codex prints, and cutting it would only lose the zone and seconds forms it already tolerates.
A new codex release no longer requires re-observing the reset phrase, or changing the grammar when its date, clock or zone format moves; `UPGRADING-CODEX.md`'s "Failure classification" step says so.
A phrase the grammar does not read is held to the same code and repair by `test_a_usage_limit_whose_reset_phrase_is_not_read_keeps_its_code_and_repair` in `tests/test_codex_cli.py`, and at the wire by the `try again at noon.` case of `test_usage_limit_retry_guidance_reaches_wire` in `tests/test_codex_adapter.py`.
`is_usage_limit`, which decides that the failure is a plan limit at all, and `parse_retry_after_ms`, which reads a relative delay, are not part of this and stay in the keep class.

**The fallback model listing and the served-catalog log (#822), relaxed.**
`KNOWN_MODEL_SLUGS` is advisory as a listing, but it was also the model set the wire capture ran on, and the capture is a keep-class check.
That coupling is why every upgrade re-read the served catalog with a logged-in account, reordered the tuple and added a dated sentence to its comment.
The capture now takes its models from the bundled catalog in use, hidden slugs included, and adds one run on a slug no catalog holds, which codex runs on its fallback metadata.
That run is deliberate: on 0.180.0 no bundled model offers the goal tools on an authoritative carrier, and the goals control had been passing only because `gpt-reserve`, a served-only slug in the tuple, happened to run on fallback metadata.
A new codex release no longer requires an edit to the tuple or a new line of provenance, and the dated observations moved to `CODEX-CLI-VERSIONS.md`.
What the capture gives up is a served-only model run under its own name by default: it reports each such slug the tuple knows as not captured under its own metadata, which a capture with no login never had, and `--model` still runs one.
The logged-in `codex debug models` run is no longer required.
Its second job, observing the two reasoning-level shapes, is kept and moved to `scripts/check_codex_model_shapes.py`, which reads the bundled catalog and the models cache amicus parses, and counts the cache as an observation only when the new version wrote it.

The other diagnostic rows are not chosen, because relaxing them saves little or nothing.
The switch-models advice and pi's reservation figures ride patterns that are kept anyway, the usage fields and the login-method markers are looked at only when the notes or the opportunity bring them up, and the reasoning-level shapes are checked by a script rather than by a reader.

## How long an upgrade takes today

No upgrade has been timed from start to finish, so this is a proxy and is labelled as one.
The interval below runs from the support PR's first commit to its merge, read from this repository's history.

| Support PR | Version | First commit to merge |
| --- | --- | ---: |
| #646 | 0.174 | 73 minutes |
| #721 | 0.177 | 18 minutes |
| #780 | 0.179 | 65 minutes |
| #802 | 0.180 | 47 minutes |

The median of the four is 56 minutes.
That interval leaves out the evidence gathering done before the first commit, and it includes time spent waiting on CI and review.
The interval from a version's tracking issue to the merge is a second proxy: 91 minutes for 0.174 (#645) and 40 minutes for 0.177 (#720).
Neither issue marks the start of the upgrade work: #645 records a triage and #720 a failed release live gate, so the interval says when the gap was written down, not when the gathering began.
Neither proxy counts work a release caused after its support PR merged: 0.180's effort and web-search flags and its memories pin landed separately, in #808, #810 and the changes after them.
A later change to this procedure should be judged against a timed cycle, recorded here with the active time, the waiting and any paid probes separated.
