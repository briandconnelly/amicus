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
| `parse_startup_config_load_failure` | a config file codex cannot load is refused as a pin override instead of as the user's own config | Keep | wrong repair: `approval_pin_overridden` and `user_config_rejected` send the caller to different people |
| The `AMICUS_CODEX_EXTRA_ARGS` admission rules and the reserved keys behind them | an operator argument overrides a pin, or its value is echoed | Keep | authority and exposure |
| The developer-instructions carrier (`DEVELOPER_INSTRUCTIONS_CONFIG_KEY` on argv) | a prompt input rides a carrier that amicus does not disclose | Keep | exposure: AGENTS.md rule 18 |
| The effort carrier, chosen from `exec --help` (`EFFORT_FLAG`, `MODEL_REASONING_EFFORT_CONFIG_KEY`, `HELP_GATED_FLAGS`) | the requested effort or model is silently not applied | Keep | result integrity, and for `--model` the operator's model policy |
| Result and event extraction (`normalize.py`, the answer file, `--output-schema`) | the delivered answer is not the backend's | Keep | result integrity |
| `CONTRACT_DRIFT_STDERR_PATTERNS` and `is_contract_drift` | a rejected flag is reported as a generic failure, or a generic failure as drift | Keep | wrong repair: `cli_contract_changed` tells the caller to update the plugin |
| The four config grammars: `parse_strict_config_rejection`, `parse_unsupported_config_setting`, `parse_invalid_config_value`, `parse_invalid_config_file_value` | a config rejection is not attributed | Keep | wrong repair: they run ahead of the substring matchers on purpose, and an unparsed rejection can satisfy one of those and be reported as drift, auth or a rate limit |
| `strip_override_deprecation_warnings` and `OVERRIDE_DEPRECATION_WARNING_FLAGS` | a rejection behind a new warning line is not parsed | Keep | the same wrong repair as the row above, one step earlier |
| `AUTH_FAILURE_PATTERNS` and the `login status` readiness probe | an unauthenticated backend is reported ready, or an auth failure as something else | Keep | spend and wrong repair: readiness decides whether a paid call is attempted |
| `RATE_LIMIT_PATTERNS` and `is_usage_limit` | a plan usage limit is given the 60 s default backoff, or a rate limit is reported as a generic exit | Keep | wrong repair: `retry_after_delay` on a limit that lifts in hours sends an agent into a retry loop |
| `REASONING_EFFORT_REJECTION_MARKERS` and `is_effort_flag_value_rejection` | a rejected effort is reported as contract drift | Keep | wrong repair: `invalid_reasoning_effort` names the argument to fix |
| The disclosure strings (`READ_SCOPE_FACT`, `WORKSPACE_WRITE_SCOPE_FACT`, `SKILLS_DISCOVERY_FACT`, `MEMORIES_FACT`, `WEB_SEARCH_FACT`, `APPROVAL_POLICY_FACT`) | `amicus_backends` states something the CLI no longer does | Keep | exposure: the disclosure is what a caller consents on |
| `SUPPORTED_VERSIONS` | a version nobody checked carries no warning | Keep | it is advisory and never blocks, but it is the only record that the rows above were re-read for a minor |
| `parse_usage_limit_reset` and its date, clock and zone grammar | the reset time is not echoed | Diagnostic, chosen to relax (#821) | with no time read, `cli._usage_limit_failure` still returns `inspect_and_retry` with no `retry_after_ms` and says the delay is unknown |
| `KNOWN_MODEL_SLUGS` as the fallback model listing, with its dated provenance comment | `amicus_models` lists a stale set when codex's own cache is unreadable | Diagnostic, chosen to relax (#822) | the listing is advisory and marked `source: "static"`, and a slug it lacks is still accepted on a call |
| The served catalog's `default_reasoning_level` and `supported_reasoning_levels` shapes (`models.py`) | a model's efforts are listed as unknown | Diagnostic | the parser degrades to `None` and the backend validates the real value; kept because the degradation is silent |
| `parse_retry_after_ms` | a rate limit gets the 60 s default in place of the stated delay | Diagnostic | the classification and the repair are unchanged, and the default is conservative; nothing to save by relaxing it |
| `MODEL_AT_CAPACITY_PATTERN` | the advice to switch models is not added | Diagnostic | the error is the same `codex_rate_limited` with the same backoff; nothing to save |
| `LOGIN_METHOD_CHATGPT` and `LOGIN_METHOD_API_KEY` | the login method is not named on `amicus_backends` | Diagnostic | readiness comes from the probe's outcome, not from the method's name; nothing to save |
| `USAGE_EVENT_MARKERS` and usage extraction | `meta.usage` is null or partial | Diagnostic | codex takes no budget cap from amicus, so usage is reporting only; kept because tolerant parsing degrades it silently |

## Codex: the steps of the upgrade procedure

The steps are those of [`UPGRADING-CODEX.md`](UPGRADING-CODEX.md), and [`CODEX-CLI-VERSIONS.md`](CODEX-CLI-VERSIONS.md) records which of them each supported version received.

| Step | What it protects | Class | A new release still requires it |
| --- | --- | --- | --- |
| 1. The mechanical check (`check_backend_compat.py`) | `ALWAYS_SEND_FLAGS` still declared, the version in the supported set | Keep | yes |
| 2. `compare`: authenticating the old binary against its committed help capture | every later comparison, which is only as good as its baseline | Keep | yes |
| 2. `compare`: the help surfaces and `features list` | a removed flag or a feature whose default moved | Keep | yes |
| 2. Reading upstream source for each feature whose stage or default moved | whether a new feature can reach a `codex exec` run | Keep | yes |
| 2. The model-facing tool catalog capture, with both disable controls | that the disables still remove the tools | Keep | yes |
| 2. The served model catalog (`compare --debug-models`, which needs a login) | `KNOWN_MODEL_SLUGS` matching what is served | Diagnostic, chosen to relax (#822) | not once the capture takes its models from the bundled catalog; until then yes, because the capture reads this tuple |
| 3. Zero-spend: pins and disables under `--strict-config`, on both carriers | a renamed, removed or no longer admitted pin | Keep | yes |
| 3. Zero-spend: the strict-config, invalid-value and retired-setting grammars | config rejections attributed to the right party | Keep | yes |
| 3. Zero-spend: the contract-drift grammar | `cli_contract_changed` still recognised | Keep | yes |
| 3. Zero-spend: logged-out `login status` | the readiness probe | Keep | yes |
| 3. Notes and source: flag meaning, sandbox values and the `SandboxWorkspaceWrite` struct | a flag that kept its name and changed its guarantee, or a new widening key that arrives unpinned | Keep | yes |
| 3. Notes and source: implicit context | what codex loads with no flag at all | Keep | yes |
| 3. Notes and source: structured output, event and result surface | the answer and its metadata | Keep | yes for the answer; a lost usage field is diagnostic and is recorded in `CHANGELOG.md` |
| 3. Notes and source: failure classification | auth, capacity and rate-limit wording | Keep, except the reset time | yes for detection; the reset-time wording is the part #821 would stop tracking |
| 3. Notes and source: new capabilities | nothing shipped: it is a scan for what a later change might adopt | Diagnostic | it gates nothing in the support PR; kept because it costs one read of `--help` and is where a new carrier would first show |
| 3. Notes and source: carriers | the rule-18 exemption for the argv token | Keep | yes, and again before every release |
| 3. Spending and by-hand probes: memories and web search, reasoning effort, the approval-policy pin, the two workspace-write pins | a key that keeps its name while its meaning, default or precedence changes | Keep | when the notes touch that surface, as the procedure already says; the approval probe only when the maintainer asks |
| 4. `SUPPORTED_VERSIONS`, the version record, the tests' literals, the help capture | the claim that this minor was checked, and the next upgrade's baseline | Keep | yes |
| 4. `KNOWN_MODEL_SLUGS` and its provenance comment | the fallback listing | Diagnostic, chosen to relax (#822) | as the served-catalog row above |
| 5 and 6. Fingerprint, the gate, the live gate under rule 5 | the published surface and the end-to-end proof | Keep | yes |

## Claude and pi

Neither has a per-release procedure of its own: a release becomes an issue through [`WATCHING.md`](WATCHING.md), and both are re-checked before an amicus release.
Their contracts are classified here by section rather than by line, because nothing in either was found to be worth relaxing.

| Backend | Check | Class | Reason |
| --- | --- | --- | --- |
| claude | `ALWAYS_SEND_FLAGS` (`--tools`, `--no-session-persistence`, `--strict-mcp-config` with the empty `--mcp-config`, `--setting-sources`, `--safe-mode`, `--bare`, `--max-budget-usd`) | Keep | authority, exposure and spend: the tool allowlist, prompt persistence, the config modes and the budget stop |
| claude | `HELP_GATED_FLAGS` (`--effort`, `--model`, `--disallowed-tools`) | Keep | `--model` carries the operator's model policy; the other two reduce depth behind a primary guard that is still sent |
| claude | The JSON envelope: `SUCCESS_SUBTYPES` and result extraction | Keep | result integrity |
| claude | Hook settings detection (`HOOK_SETTINGS_FILES_BY_MODE`) and the disclosure strings | Keep | exposure: hooks run outside the tool allowlist, and the warning is how a caller learns of it |
| claude | Budget-stop, logged-out, invalid-key, rate-limit and drift signatures | Keep | spend and wrong repair: a budget stop may already have spent, and each of the others names a different repair |
| claude | `USAGE_KEYS` | Diagnostic | reporting only: the cap is enforced by the CLI's own `--max-budget-usd`; nothing to save |
| claude | `KNOWN_MODELS` | Diagnostic | a static advisory listing led by aliases that track the latest model; it is not re-derived per release, so there is nothing to relax |
| claude | `SUPPORTED_MAJORS` | Keep | advisory, and covers every 2.x release, so it costs nothing per release |
| pi | `RUN_FLAGS` and `SUPPRESSION_FLAGS` (`--no-session`, `--no-context-files`, `--no-skills`, `--no-extensions`, `--no-mcp`, `--no-approve`, `--offline` among them) | Keep | exposure and authority: no session store, no implicit context, and no extension or MCP tool |
| pi | `READ_ONLY_TOOLS`, `WRITE_TOOLS` and the fixed system-prompt argv token | Keep | authority, and rule 18: the token must stay a literal |
| pi | The `auth check` readiness probe and the exact-model pre-spend checks | Keep | spend: they are what refuses a call before it is paid for |
| pi | The RPC model catalog and its prices (`scripts/check_pi_pricing.py`) | Keep | spend: the prices on `amicus_models` are what a host screens a model's cost on, and a reply amicus cannot read loses them without an error |
| pi | Spend-cap, spend-exhausted, output-reservation, invalid-model, provider-model-not-found, rate-limit and drift signatures | Keep | spend and wrong repair: each maps to a code whose repair differs |
| pi | `output_reservation_figures` and `parse_retry_after_ms` | Diagnostic | the figures and the stated delay add detail to an error that is classified without them; nothing to save |
| pi | `SUPPORTED_VERSIONS` | Keep | advisory; it is what the watch compares a new minor against |

## The release steps that touch a backend CLI

| Step ([`RELEASING.md`](RELEASING.md)) | Class | Reason |
| --- | --- | --- |
| Bring each CLI to npm's `latest` before the evidence run | Keep | the release vouches for those exact versions |
| `check_backend_compat.py`: installed, authenticated, supported, `ALWAYS_SEND_FLAGS` declared, `same flags` against the newest capture | Keep | fails closed, and costs one command |
| `check_pi_pricing.py` | Keep | spend, as above |
| The rule-18 carrier re-check | Keep | exposure: the exemption holds only while no alternative is found, and the looking is the evidence |
| The live gates under rule 5 | Keep | the only end-to-end proof, and the only step that spends |

## What was chosen to relax

Two items, each with its own issue.
Neither is relaxed by this page.

**The usage-limit reset time (#821).**
`parse_usage_limit_reset` reads a clock time out of codex's usage-limit message.
A miss changes one sentence of the error and nothing about its code or its repair.
Once resolved, a new codex release no longer requires re-observing the reset phrase, or changing the grammar when its date, clock or zone format moves.
`is_usage_limit`, which decides that the failure is a plan limit at all, is not part of this and stays in the keep class.

**The fallback model listing and the served-catalog log (#822).**
`KNOWN_MODEL_SLUGS` is advisory as a listing, but it is also the model set the wire capture runs on, and the capture is a keep-class check.
That coupling is why every upgrade re-reads the served catalog with a logged-in account, reorders the tuple and adds a dated sentence to its comment.
Once the capture takes its models from the bundled catalog, a new codex release no longer requires a logged-in `codex debug models` run, an edit to the tuple, or a new line of provenance.

The other diagnostic rows are not chosen, because relaxing them saves nothing: none is re-observed on an upgrade unless the release notes mention its wording.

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
Where a tracking issue was opened by the routine at the start of the work, the interval from that issue to the merge is a second proxy that includes the gathering: 91 minutes for 0.174 (#645) and 40 minutes for 0.177 (#720).
Neither proxy counts work a release caused after its support PR merged: 0.180's effort and web-search flags and its memories pin landed separately, in #808, #810 and the changes after them.
A later change to this procedure should be judged against a timed cycle, recorded here with the active time, the waiting and any paid probes separated.
