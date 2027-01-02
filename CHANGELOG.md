# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

An entry for a change that moved `FINGERPRINT` carries one of two labels. **Breaking** means a
call the previous release accepted is now rejected, a value a caller read has changed meaning or
disappeared, or a stored job result can no longer be delivered: a caller has to change
something. **Surface** means the fingerprint moved for any other reason (a description, the
instructions text, an added field or parameter), so a fingerprint-aware client re-reads the
catalog and nothing else has to change. Sections before 0.3.0 predate the distinction and say
Breaking for both.

A release's section records what changed between the previous release and this one, not the
pull requests in between: an entry says where the release leaves a contract, and a problem
introduced and fixed between two releases is not listed. The 0.2.0 section predates this and is
per-change, as its own lead says.

## [Unreleased]

### Added

- **Surface** (`amicus/0.1/schema-115`): `amicus_adversarial_review_dry_run` previews an
  `amicus_adversarial_review` call without spending — reporting prompt size, optional diff
  scope and `coverage`, optional packed `context_paths` size and redaction, resolved options,
  and pre-spend backend validation (ADR 0062). Over-cap adversarial `context_paths` refusals
  now point callers to `amicus_adversarial_review_dry_run`.

### Changed

- **Surface** (`amicus/0.1/schema-114`): `amicus_delegate`, `amicus_delegate_async`, and
  `amicus_delegate_dry_run` now accept `claude` in addition to `codex` and `pi` (ADR 0061).
  Claude delegation runs in restricted edit-only mode (`--restricted`,
  `--permission-prompts none`, `--permission-mode acceptEdits`,
  `--tools Read,Grep,Glob,Edit,Write`, no shell or network tools), rejects
  `backend_options.access` pre-spend on `delegate`, surfaces non-empty permission denials as a
  sanitized warning on `meta.security_warnings`, and preserves partial worktree diffs on native
  `budget_exceeded` stops (exportable via `amicus_job_export_diff`).
- **Surface** (`amicus/0.1/schema-113`): `amicus_adversarial_review` and
  `amicus_adversarial_review_async` now accept `codex` and `pi` in addition to `claude`,
  updating both tools' parameter schemas, descriptions, and `amicus_capabilities` error
  catalogs (also adding `worktree_error` to the `consult` and `review_changes` rows), and
  allowing text-only critiques outside a Git repository on all three backends. `NO_REPO_WARNING`
  on `meta.security_warnings` for Pi consults and text-only critiques without a usable Git
  commit baseline now describes the missing `HEAD` baseline rather than saying the directory is
  not a Git repository.
- The `collaborating-with-amicus` skill adds usage patterns for debugging after failed fixes,
  pre-mortem plan stress-testing, `context_paths` packing on `toolless` `claude` consults,
  independent test design, and parallel `*_async` fan-out (with binding rules to keep mutable
  workspace inputs — tracked files, in-scope untracked files, and `HEAD`/`base` refs — unchanged
  until all parallel jobs finish and to fetch every accepted job if a later launch fails), and
  tightens second-backend review of a returned diff with a hardened scratch-worktree baseline
  commit command, full-scope `paths`/`untracked` guidance, a rule to verify the dry-run preview
  against the exported patch's files before spending, and a rule to omit the implementer's
  `summary` and self-report.
- Release-to-release upgrade notes moved from `docs/MIGRATION.md` to the new
  `docs/UPGRADING.md`; `docs/MIGRATION.md` now covers only the move from the archived sibling
  servers, and its environment-variable table lists only the variables that had a sibling name.
  An older section of this changelog that cites `docs/MIGRATION.md` for a release's upgrade
  notes, with or without naming an "Upgrading from ..." section, means `docs/UPGRADING.md`; the
  0.15.0 section's `kimi` removal is under "Upgrading from 0.14.0" there.
  `docs/CONFIGURATION.md` gains a quick-reference table of every variable and its default.

### Security

- amicus now requires `fastmcp>=4.2.11,<4.3`, up from `fastmcp>=4.2.10,<4.3`. 4.2.11 fixes five
  advisories that affect 4.2.10: GHSA-6hqr-xhrp-282v, GHSA-7mhg-vrpr-rxvq, GHSA-c2xp-w798-5c6j,
  GHSA-qj57-rjw3-rgx3 and, in the optional tasks extra, GHSA-rr78-9cpj-xghq. An environment that
  pins `fastmcp` 4.2.10 beside amicus has to lift that pin.
- amicus now requires `anyio>=4.14.2` and `pydantic>=2.14.2`, up from `anyio>=4` and
  `pydantic>=2`. The old ranges admitted releases with known advisories: GHSA-82r6-8w77-94w6 and
  GHSA-5p39-cfhj-2xmp in anyio, and GHSA-qpmf-fgh3-ff25, GHSA-3r8g-cqwr-jr29,
  GHSA-955g-x97g-8mcp and GHSA-gj4f-r7mf-jjxh in pydantic. An environment that pins either lower
  beside amicus has to lift that pin.

## [0.23.0] - 2026-12-27

This release supports codex 0.180 and pi 1.12; turns codex's memories feature and built-in web
search off on every codex run, and refuses a run where a layer above the command line leaves
memories on; refuses a codex run whose `AMICUS_CODEX_EXTRA_ARGS` is invalid rather than running
without it; stops reporting a spent Anthropic API spend cap on claude as a temporary rate
limit; and lets a host read a skill reference's rules without loading the rest of the file.
When upgrading: a deployment that relied on memories or web search in a codex run loses them;
an `AMICUS_CODEX_EXTRA_ARGS` that amicus cannot accept now refuses every codex run before
spending; a codex run can be refused as the new `feature_pin_overridden`;
`job_result_incompatible` now repairs with `inspect_and_retry`; a claude run stopped by a
spent spend cap fails as a non-temporary `nonzero_exit` instead of `claude_rate_limited`; and
the fingerprint moves to `amicus/0.1/schema-112`. `RESULT_FORMAT` moves to 15, so fetch or
consume any result a 0.22.0 server stored before upgrading.

### Added

- `AMICUS_CODEX_EXTRA_ARGS` admits `--service-tier`, `--verbosity` and `--reasoning-summary`,
  the flags codex 0.180 gave to `service_tier`, `model_verbosity` and
  `model_reasoning_summary`, whose `-c` form 0.180 calls deprecated. Each is passed as written,
  in either `--flag value` or `--flag=value` form. A codex older than 0.180 refuses them, and
  the run fails as `extra_args_rejected` naming the flag and saying so; amicus neither drops
  the setting nor rewrites it as a `-c` key. A flag given twice, or beside the key it replaces,
  or with a control character in its value, is refused when the variable is read. `--effort` and `--model` are refused as reserved, like
  their keys, and the other new flags (`--web-search`, the memory flags, `--subagents`,
  `--approvals-reviewer`) are not admitted. A refusal of an argument amicus does not admit no
  longer repeats the text after its `=`, and a codex diagnostic amicus does not recognise is
  passed on with the values of these flags masked (#806).
- Root `plugin.json` and `mcp.json` manifests conforming to the Agent Plugins 1.1.0 specification
  (`agent-plugins.org`), sharing `skills/collaborating-with-amicus/` with the existing Claude Code
  and Codex plugin manifests (ADR 0059).

### Changed

- The `collaborating-with-amicus` skill says, for each of its references, the line through
  which a host must read: the end of its `Rules` block, or of the one section those rules send
  a host on to. A host that can read a line range may stop there, and reads on when a rule it
  acts on names text below that line; a host that cannot reads the file, as before. Four
  references are still read whole, because their rules need the rest: the returned-diff
  review, the independent attempt, the blind comparison and the server-down fallback. Read
  that way, a plain consult loads 29.1 KB through its result where it loaded 49.5 KB, and a
  delegate 54.7 KB where it loaded 100.4 KB; `SKILL.md` is 656 bytes larger for every host.
  No rule is cut or moved between files; `reading-results.md`'s verification table moves up
  to follow its rules (ADR 0060, #820).
- The Codex CLI check history, discovery budget ledger and redaction benchmarks move from
  source comments and docstrings to `docs/CODEX-CLI-VERSIONS.md`, `docs/DISCOVERY-BUDGET.md`
  and `docs/REDACTION-BENCHMARKS.md` (#817).
- **Breaking:** for a deployment that relied on either, every codex run now disables codex's
  memories feature (`--disable memories`, and `--disable memory_tool`, its legacy alias) and sets its built-in web search to disabled
  (`--web-search=disabled` where the installed codex declares that flag, `-c
  web_search="disabled"` elsewhere). Until now a run read saved memories where the user's
  Codex config enabled them, and could be offered a search tool, with live web access where the
  user's config, a profile or an operator's `--enable web_search_request` asked for it;
  neither was disclosed. `AMICUS_CODEX_EXTRA_ARGS` refuses `--enable`/`--disable` of `memories`
  or `memory_tool`, `-c features.memories`, `-c features.memory_tool` and `-c web_search`. `amicus_backends` states both under the codex
  backend's implicit context and egress. On codex-cli 0.152.0, 0.179.0 and 0.180.0, a
  zero-spend capture of the request a run sends showed no memory text and no search tool with
  the pins, against each of those ways of enabling them; what a code-mode model is offered
  inside its `exec` tool was not read. A layer codex ranks above the command line can override
  either pin. For memories, see the next entry. A legacy `managed_config.toml`, from a file or
  MDM, that sets another web-search mode is not detected, and `amicus_backends` discloses it. The memory files themselves stay readable like any other file (#805).
- **Breaking:** a codex run is refused before spending as the new `feature_pin_overridden`
  when a layer codex ranks above the command line, an administrator's managed requirements or
  a legacy `managed_config.toml`, leaves on the memories feature or the `remote_plugin`
  connectors, because that overrides the disables amicus sends. Before every run, on every
  supported codex, amicus reads the feature state codex resolves with those disables applied
  (`codex --disable … features list`, which makes no model request); on codex 0.170 and later
  it also reads the composed requirements, as before. `details.reason` is `memories_required`
  when the requirements pin memories on, `memories_enabled` or `remote_plugin_enabled` when
  the feature resolves on, and `probe_failed`, `probe_timeout` or `probe_malformed` when the
  feature state could not be read, which refuses the run too. Memories has two names,
  `memories` and `memory_tool`, and `memory_tool` wins where both are pinned. Requirements that
  also disallow `approval_policy = "never"` are still reported first, as
  `approval_pin_overridden`, whose repair now says what to do when the requirements could not
  be read; a legacy `managed_config.toml` that sets another approval policy is reported there
  as the only allowed one and refused the same way, which `amicus_backends` no longer lists as
  a gap on codex 0.170 and later. The same layers can turn `sleep_tool` and `goals` back on,
  and a run is not refused for those: codex can then offer the sleep tool or the goal tools,
  to a model it offers them to at all, despite the disable, which `amicus_backends` now
  discloses with the three disables themselves. The feature state was observed on 0.152.0,
  0.170.0, 0.171.0, 0.179.0 and 0.180.0, with files under `/etc/codex` as root in a
  container, logged out and against a fake server. With the requirement, the sleep tool came
  back on all of those but 0.170.0, which was not captured, on 0.152.0 only for models of a
  later release's catalog; the goal tools came back on 0.171.0, 0.179.0 and 0.180.0, and
  0.152.0 offered them to no model captured. What `remote_plugin` turns on needs a login and
  was not observed. The MDM and cloud forms of either layer were not tested. A dry run can
  now return `cli_contract_changed`, when the installed codex no longer knows a feature
  amicus disables.
  Requirements cannot override the web-search pin: codex adds `disabled` to every list of
  allowed modes. `amicus_backends` also discloses that a run with `isolation: ignore-config`
  or `ignore-rules`, or an operator profile, can resolve a different cloud policy from the
  one amicus checked.
  `RESULT_FORMAT` moves to 15, because a stored job result can carry the new code (#812, #815).
- The codex backend sends a reasoning effort as `--effort=<value>` where the installed codex's
  `exec --help` declares that flag (0.180 and later), and as `-c model_reasoning_effort`, as
  before, everywhere else, including when the help could not be read. On 0.180 a run whose
  help was read no longer draws codex's deprecation warning for the key. The help is cached
  for five minutes, and is now read again at once when the executable itself is replaced or a
  different `codex` wins the PATH lookup, so a run is never sent a flag chosen from another
  binary's help. An empty `reasoning_effort` on a
  codex call, which every supported codex refused at startup, is now refused before any
  model-bearing codex run is started, as `invalid_reasoning_effort`.
  `scripts/check_backend_compat.py compare` gains a probe that sends the pins on the carriers
  amicus selects from each binary's own help. On 0.180.0 the backend rejected an unknown
  effort with the same message on both carriers, and amicus reported it as
  `invalid_reasoning_effort` (#803).
- **Surface:** `amicus_job_result`, `amicus_job_consume_result` and `amicus_job_export_diff`
  now publish `meta` as a required field of a delivered success, pointing at
  `amicus://result-meta` as every paid tool's own schema does. Every success already carried
  it, so no result changes. The `backend_options` parameter no longer repeats its description
  on the object inside it, which takes 724 bytes net off `tools/list`.
- **Surface:** every paid tool's description says that its annotations describe the worst
  enabled backend, not the one `backend` selects; until now only
  `amicus_capabilities.annotations_reading` did. On a server whose tasks extension loaded
  (`AMICUS_TASKS=1` with the `fastmcp[tasks]` extra installed), the four sync paid tools also
  say that a client declaring the
  `io.modelcontextprotocol/tasks` extension gets `resultType: task` in place of a direct
  result. `tools/list` grows by 672 bytes. No annotation changes.
- **Surface:** `amicus://params` gains a `cursor` contract for `amicus_job_list`: a cursor
  never expires by itself, a walk is best-effort and not a snapshot, omitting `cursor`
  restarts it, and the cursor is unsigned (ADR 0042). Paging itself is unchanged.
- **Breaking:** for a deployment whose `AMICUS_CODEX_EXTRA_ARGS` is invalid, every codex run is
  now refused before spending as `extra_args_rejected`, naming the variable and what is wrong
  with it but no value. Until now one bad entry dropped every argument in the variable, and the
  run spent quota without them, with only a warning on `amicus_backends`. A dry run of a call
  that would start codex reports the same refusal, and the dry-run tools' `error_codes` rows on `amicus_capabilities` list it. The
  message no longer repeats a stray word that is not a flag, or text attached to a short flag,
  since either can be a value (#811).
- The fingerprint moves to `amicus/0.1/schema-112`.
- pi 1.12 is a supported version, so `amicus_backends` no longer warns on it unless
  `AMICUS_PI_SUPPORTED_VERSIONS` is set to a list without it.
  `docs/pi-help/1.12.0/` records its `--help`, which is unchanged from 1.11.0. The live suite
  was not run on it when it was added (#794).
- The README's Configuration section says that the enabled backends decide whether the paid
  tools advertise `destructiveHint: true`, and that only `AMICUS_BACKENDS=codex` advertises
  `false`.
- The `collaborating-with-amicus` skill's rules for `pi` routes and models have their own
  reference, `pi-routes-and-models.md`, read before weighing, proposing or making a paid call
  whose route is `pi`, before a dry run of one that sets `backend_options`, and before looking
  up an amicus call's generation at its provider.
  `choosing-a-backend.md` keeps route order, the supplied-text limit, the ask-once rule, the
  tie-break and the rules for reading a candidate model's price, limits and provider catalog.
  It is now also read before weighing a single candidate model, before using a provider's
  catalog or search tool, before deciding whether a standing route still applies, and before proposing, not only making, a call that needs the
  backend to read files itself, that sets `backend_options`, or that the user limited to the
  supplied text.
- The rule that an estimated `cost_usd` is never reported as what was billed moves to
  `reading-results.md`, so it is read with every result, whichever backend produced it, and
  that file now explains `cost_usd` and `cost_source`.
- Three long rules in that skill are split so each obligation has its own lead: the
  supplied-text limit (five rules), route ordering (two) and where a defect is reported
  (four). No obligation was added or removed.
- `docs/claude-help/2.1.358/` records the `--help` of Claude Code 2.1.358, which is identical to
  the 2.1.354 capture; amicus already supports every 2.x release. The 2.1.355 to 2.1.357 notes
  say only "bug fixes and reliability improvements", and the one 2.1.358 entry is about auto
  mode in Git Bash on Windows. A loopback fake received the same request from 2.1.354 and
  2.1.358 under the flags of every access and config mode amicus uses, once paths, ids and the
  version were masked, and a planted user MCP server stayed out. Every run used a placeholder
  API key, so a claude.ai login was not exercised. No paid call to claude was made.
- codex-cli 0.180 is a supported version, so `amicus_backends` no longer warns on it. 0.180
  gives reasoning effort a dedicated `--effort` flag and prints a deprecation warning on stderr
  when it arrives as the `-c model_reasoning_effort` override amicus sends, which every older
  supported version requires; the override still sets the effort, and amicus sends it
  wherever it cannot show the installed codex declares the flag (the entry above on
  `--effort=<value>` says when it sends the flag). That warning lands ahead of any config error, so amicus now reads past it: on a run
  with a reasoning effort, a `-c` value codex refuses is still attributed, as
  `extra_args_rejected` when it came from `AMICUS_CODEX_EXTRA_ARGS` and as
  `cli_contract_changed` when it is one of amicus's own pins, rather than reported as a bare
  `nonzero_exit`. 0.180 also defaults an eligible `workspace-write`
  session to automatic approval review; that default applies only under an approval policy
  amicus never runs with, since every run pins `never`. The live suite
  (`tests/test_codex_live.py`) passed on 0.180.0; the spending pin probes were not run.
- `scripts/capture_codex_wire_tools.py` takes its default models from the bundled catalog of
  the binaries it compares, hidden slugs included, and adds one run on a slug no catalog
  holds, which codex runs on its fallback metadata; it no longer reads `KNOWN_MODEL_SLUGS`
  for that set, so a codex upgrade needs no edit to the tuple. The fallback-metadata run is
  what gives the goals control a baseline on 0.180.0. A model only the served catalog has is
  reported as not captured under its own metadata, and `--model` still names the set. A new
  `scripts/check_codex_model_shapes.py` checks, with no login of its own, that
  `default_reasoning_level` and `supported_reasoning_levels` keep the shapes
  `amicus_models(backend="codex")` reads, in the bundled catalog and in the models cache.
  `KNOWN_MODEL_SLUGS` is unchanged, and its dated observations move to
  `docs/CODEX-CLI-VERSIONS.md`. Nothing about how amicus runs changes (#822).

### Fixed

- **claude:** an Anthropic API account whose usage tier's monthly spend cap is reached is no
  longer reported as a temporary rate limit. The API answers that with a 429, which amicus
  classed `claude_rate_limited` with a repair to wait and retry, after Claude Code had
  already retried it for about three minutes; it is now a non-temporary `nonzero_exit` that
  carries Claude Code's message and a repair naming the cap. It is read from the
  `api_error_code` Claude Code 2.1.358 puts on its result, `enforced_spend_limit_reached`,
  and from the documented start of the API's message where no code arrives, which also covers
  a spend limit the account set for itself if that arrives as a 429. Observed on
  2.1.358 against a loopback fake that returned the response Anthropic documents, not on an
  account at its cap. A 429 without that code or wording is still `claude_rate_limited`. What
  a claude.ai subscription at its usage limit returns was not observed (#761).
- A `-c` override in `AMICUS_CODEX_EXTRA_ARGS` that codex refuses before the run starts is
  reported as `extra_args_rejected` naming the key: a value codex does not accept, on every
  supported codex, and a key it does not know, on codex 0.175 and later. The reads amicus
  makes before a codex run, its managed requirements on codex 0.170 and later and then its
  feature state, receive the same overrides and met the refusal first: on codex 0.170 and
  later the call failed as `approval_pin_overridden` with `details.reason: probe_failed`,
  or as `feature_pin_overridden` with that reason for an unknown key on codex 0.175 to
  0.177, whose requirements read accepts it, and on an older codex a refused value failed
  as `user_config_rejected` with advice to fix a config file that was not at fault. Only a
  key the variable set, spelled as it was written, is blamed, or the leading part of one
  that codex names in its place: codex reports a dotted key it does not know only up to
  the first segment it does not know. No value is repeated. A refusal that names a key
  below one the variable set as a table is not blamed on it, because a config file's own
  entry in that table is reported the same way. An unknown key on a codex older than 0.175
  is still refused when the run starts, as before, so a dry run there does not show it.
- A setting flag from `AMICUS_CODEX_EXTRA_ARGS` whose value codex refuses is still reported
  as `extra_args_rejected` when codex adds a reason after the flag on that line, which no
  supported codex was seen to do for these flags; where the value or the reason itself
  spells a second refusal on such a line, neither flag is blamed.
- The codex backend chooses a run's flags from the help of the executable that run starts.
  A second `codex` winning the PATH lookup between two reads could leave one install's help
  cached under the other's identity, or have a run sent a flag read from the other's help.
- **Breaking:** `job_result_incompatible` carries `repair.next_step: inspect_and_retry`, where
  it said `start_new_job` with the text "The stored result predates this server version; start
  a new job." The code is returned for a result stored under any result format but this
  release's, older, newer or unrecorded, and the record is kept, so a release that reads its
  format can usually still deliver it from the same `AMICUS_STATE_DIR`; the old repair sent a
  caller to pay for the same work first. The new text says the record is kept, that reading it
  again here fails the same way, how it can still be recovered while it lasts, and that a new
  job is a new paid run to start only when it cannot. `job_cap_reached`'s text names the result
  format rather than the release, since a release that shares a format reads the record
  (#816).
- An invalid value in a Codex config file is now reported as `user_config_rejected` with the
  file and line codex named, where it was a generic `nonzero_exit` or, on codex 0.170 and
  later, an `approval_pin_overridden` with `reason: probe_failed`. An unknown key in the same
  file was already reported that way. On codex 0.170 and later the requirements read meets
  the file first, so a `config.toml` codex cannot load, a TOML syntax error included, is
  reported by location wherever codex's complete answer names a file and line, and as
  `approval_pin_overridden` otherwise. On older releases the feature-state read described
  above meets such a file first, and the run is refused as `user_config_rejected` without a
  location, because `codex features list` names none amicus can pass on. For a profile
  selected through `AMICUS_CODEX_EXTRA_ARGS` (reported as `extra_args_rejected`), which no
  pre-run read loads, the run's own message is read, for the `unknown variant` and `invalid
  type` wordings. codex's message quotes the offending value, so none of it is passed on
  (#804).
- The `collaborating-with-amicus` skill now has a `pi` proposal name the `reasoning_effort` and
  `backend_options` its call will pass, and has the dispatch pass none the proposal did not
  name. In four of five runs of scenario S20 on the earlier wording, the call the subject
  described added an effort the user had not been shown; in five on this wording, none did.
  The harness makes no amicus call, so these are described calls, not dispatches.
- The `collaborating-with-amicus` skill now says where a reply that follows an apply begins: at
  the `Checks:` label. In five real-host runs of scenario S6 on the earlier wording, every reply
  after a directed apply opened with a sentence carrying "applied" and "done", which the
  verdict-words rule bars there; in four on this wording, none did.
- A server started with `AMICUS_TASKS=1` but without the `fastmcp[tasks]` extra now serves
  its tools as an untasked server would, with the missing extra reported on
  `amicus_backends.config_errors` as before. It registered the four sync paid tools as
  task-capable regardless, and FastMCP then refused every client connection.
- **Surface:** a read of `amicus://backends/{backend}` or `amicus://models/{backend}` with an
  unknown backend id now repairs to `amicus_backends` with empty arguments
  (`next_step: use_allowed_value`), and names `completion/complete` as the alternative. It
  pointed at `resources/list`, which names no backend id. A URI no template matches keeps the
  `list_resources` repair.
- **Surface:** `error.backend` names the backend a paid call selected when the call is
  refused before dispatch for a blank prompt input or a `backend_options` violation. It was
  `null` there while `meta.backend` carried the id.
- **Surface:** `amicus_capabilities.annotations_reading` gives pi's destructive reason in
  full: its delegate runs unsandboxed shell commands, and any of its runs may rename the
  workspace's `.pi/commands/` at startup. It named the delegate alone, though a pi consult or
  review can make that rename too.
- **Surface:** `amicus_capabilities` no longer lists `context_too_large` among the error
  codes of `amicus_review_changes_async`, `amicus_adversarial_review` and
  `amicus_adversarial_review_async`. No tool returns it: a review truncates an oversized diff
  and sets `meta.truncated`. The code stays in the error catalog's closed enum, reserved.
- The `collaborating-with-amicus` skill's recipe for validating a delegate's diff takes the
  digest with `shasum` or `sha256sum`, whichever is installed, and no longer reports a missing
  tool or an unreadable file as a digest mismatch.
- Two obligations the skill stated only in prose are now rules: never use the content route of
  OpenRouter's `openrouter-generations` skill for an amicus call, and never write the verdict
  or action words before the `Checks:` label of a diff review.
- The skill's blind-comparison reference names the same `config_mode` choices and the same
  residue as its supplied-text rule, and its references no longer point at source paths or
  an `AGENTS.md` that an installed plugin's reader does not have.
- The skill's polling reference says to export a `done` delegate job even when `result_ok`
  is false: a stopped delegate that stored its `partial` diff is `done`, holding a `timeout`
  or `budget_exceeded` error, where the two references read as disagreeing about a timed-out
  delegate. Recovering a keyed delegate cut off by the host, and re-reading after a late
  export, no longer point straight at `amicus_job_result`, which returns the diff inline.
- The skill no longer describes a refused answer file on `pi`, which has none; names
  `meta.omitted_paths` and `meta.context_summary` among the fields its result rules check;
  gives `claude`'s destructive annotation the reason amicus declares, workspace or managed
  hooks under any config mode, where it said "non-review config modes"; names a relative
  `CODEX_HOME` as a cause of `user_config_rejected`; and says a scratch worktree handed to
  `amicus_review_changes` must lie inside a root where the client advertises roots, and what
  to do when the only root is the user's checkout, which it must stay out of.
- Obligations the skill stated only in prose are now rules: a host-limit margin on every
  waiting call; `cannot-assess` when a delegate's baseline cannot be rebuilt; no `accept` on a
  partial, truncated, redacted or path-omitting export; naming the artifact a second backend
  saw; no direct CLI route but the documented `codex` one; and attributing an account total
  to amicus calls only where a filter isolates them. The prose that repeated them is cut.
- Three more long rules in the skill are split so each obligation has its own lead: the named
  harness rule (three rules), `pi` authorization (three) and workspace blinding (two). No
  obligation was added or removed.

## [0.22.0] - 2026-12-22

This release supports codex 0.179 and pi 1.11; stops reporting a spent provider budget on pi as
a temporary rate limit; makes each tool's description stand on its own, naming what to read
before a first paid call; and corrects what amicus says about claude's hooks and managed
settings. When upgrading: `fastmcp` 4.2.10 and `mcp` 2.4 are now the minimum versions; a pi run
stopped by a spent budget now fails as a non-temporary `nonzero_exit` instead of
`pi_rate_limited`; and the fingerprint moves to `amicus/0.1/schema-105`. `RESULT_FORMAT` stays
at 14, so results a 0.21.0 server stored remain readable.

### Changed

- amicus now requires `fastmcp>=4.2.10,<4.3` and `mcp>=2.4,<2.5`, up from `fastmcp>=4.2.2,<4.3`
  and `mcp>=2.3,<2.4`; an environment that pins either lower beside amicus has to lift that
  pin (#755).
- **Surface:** a tool definition read on its own now says what the tool is for and what to
  read first. Each `_async` tool leads with its task instead of "Async twin of ...", every
  paid tool names `amicus_backends(detail=full)` as the read before a first paid call, and
  the consult tools point a deliberate challenge at `amicus_adversarial_review` and say what
  read-only covers on each backend, and what it does not, beside pi's `.pi/commands/` rename,
  in place of a leading "Read-only". `amicus_job_export_diff` says that exporting a stopped
  run's partial diff still returns that run's error, so read `meta.diff_export` before
  following `error.repair`.
  The `idempotency_key` summary says sync and `_async` tools never share a key and that a
  replay needs matching effective arguments, sync `detail` and `timeout_seconds` aside; the `timeout_seconds` summary says a
  keyed call's value bounds only the wait. The server instructions open by routing each task
  to its tool. No behavior changed; `tools/list` grows by 2,340 bytes and the fingerprint
  moves to `amicus/0.1/schema-105`.
- The `collaborating-with-amicus` skill's route order no longer contradicts its worked
  example: a route that needs a model the host picks has no resolved model, so a listed `pi`
  `provider/id` does not establish a different family for a request that names no route. A
  route the user made standing is reused without asking again, until the harness, model,
  provider, containment, verb or kind of content sent would differ.
- The skill now routes a call the user limited to the text supplied only through
  `claude` with `toolless` access and `safe` or `bare` config, once the user accepts that
  managed settings and managed-plugin hooks still apply, and otherwise makes none: `codex` and `pi` send what they read for
  themselves, so a `pi` proposal may no longer say that nothing else is sent.
- The skill's server-down fallback now says first that its direct codex route needs this
  session's `amicus_backends` report of the operator's model policy, so a server that was
  never reachable in the session leaves only restoring it.
- codex-cli 0.179 is a supported version, so `amicus_backends` no longer warns on it (#772).
  Its `--json` stream labels warnings with `severity: "warning"` on the item type they already
  used, and amicus still reads none of them as a failure. 0.179 also tells the model that
  command output is returned up to policy limits when it names no token budget, where 0.177
  defaulted to 10,000 tokens, so a run with noisy commands can use more input tokens. 0.178 was
  not checked and stays outside the set.
- pi 1.11 is a supported version, so `amicus_backends` no longer warns on it.
  `docs/pi-help/1.11.0/` records its `--help`, which is unchanged from 1.10.0. No paid call was
  made (#785).
- `docs/claude-help/2.1.354/` records the `--help` of Claude Code 2.1.354, which every 2.x
  release already satisfied: it lists the same flags as the 2.1.346 capture, and rewords
  `--allow-account-switch` and `--strict-mcp-config`. The latter now says built-in MCP servers
  load too. Against a loopback fake with a placeholder API key, 2.1.346 and 2.1.354 sent the
  model the same tools in every access and config mode amicus uses, and a planted user MCP
  server stayed out; a built-in server that needs a claude.ai login would not have shown there.
- A job worker starts faster, because it no longer loads the MCP SDK, which only the server
  uses: about 167 ms rather than 296 ms where it was measured.

### Fixed

- claude's workspace-hook warning in `meta.security_warnings` no longer names
  `.claude/settings.local.json` under `config_mode=scoped`, whose `--setting-sources project`
  excludes that local workspace file; `inherit` still scans both workspace files (#765).
- **Surface:** claude's `implicit_context` on `amicus_backends(detail="full")` no longer says
  that `safe` disables all hooks and that `bare` loads nothing (#764). It now says, per the
  CLI's help, that admin-managed settings still apply under `safe`, that the hooks of an
  organization's managed plugins still run, outside the tool allowlist, in every mode, and that the `ANTHROPIC_API_KEY` requirement for `bare` is amicus's. The skill's
  supplied-text rule now cites that report rather than overriding it.
- **pi:** a provider's spent budget is no longer reported as a temporary rate limit (#759).
  A spending cap or `insufficient_quota` can arrive as a 429, which amicus classed
  `pi_rate_limited` with a 60 s retry that a caller would repeat until the cap reset; it is
  now a non-temporary `nonzero_exit` that carries the provider's sanitized message.
  That result, and an exhausted credit balance, which was already `nonzero_exit`, now carry a
  repair naming the cap or credit to raise, or another provider's model.
  A 429 for throttling, including `RESOURCE_EXHAUSTED` or `quota exceeded` alone, is still
  `pi_rate_limited`.

## [0.21.0] - 2026-12-15

This release lets a consult and an adversarial review pack named tracked files into the prompt
through `context_paths`, with a free `amicus_consult_dry_run` to preview a consult; lets a job
wait hold one call for up to 600 s and fetch or export the result in the same call; supports
codex 0.177 and pi 1.10; reports where a usage cost came from; and stops a repository's git
color or prefix config from sending a review's added lines unmasked. It breaks: a pi run whose
provider reports no cost now carries pi's own price in `cost_usd`, marked
`cost_source: "estimate"`; codex 0.170 and later is refused before spending when managed
requirements disallow the `approval_policy` pin; `RESULT_FORMAT` moves to 14, so fetch any
result a 0.20.0 server stored before upgrading; and the fingerprint moves to
`amicus/0.1/schema-103`.

### Added

- **Surface:** a job wait can now hold one call until a long job finishes (#724).
  `wait_seconds` accepts up to 600 s, the sync tools' ceiling, instead of 50 s; 50 s stays the
  value that fits the common 60 s request timeout, and a larger one is for hosts whose tool-call
  timeout allows it. amicus sends progress notifications while it waits, to a client that asked
  for them. `amicus_job_result` and
  `amicus_job_export_diff` take the same `wait_seconds`, so a finished job is waited for and
  fetched or exported in one call; a wait that runs out returns `job_running` as before, and the
  caller repeats the call at once. `amicus_job_consume_result` takes no wait, so a consume is never held long enough to
  outlive a client's timeout and delete a result it did not receive. The default stays 0 everywhere.
- **Surface:** `amicus_adversarial_review` and `amicus_adversarial_review_async` take
  `context_paths` too (#735, ADR 0058), packing the named tracked files into the critique with
  a consult's redaction and its own `AMICUS_MAX_INPUT_BYTES` budget, refused before any spend
  when over it. It is independent of `scope` and `paths`: the pack is current working-tree
  content in a section after any attached diff, and with a diff attached `coverage` and
  `meta.context_summary` stay the diff's while `meta.redacted_paths` names both. There is no
  adversarial preview.
- **Surface:** `amicus_consult` and `amicus_consult_async` take `context_paths`, and a new free
  tool, `amicus_consult_dry_run`, previews a consult (#711, ADR 0057). `context_paths` names
  tracked files (1 to 64 repo-relative paths, directories or globs) that amicus packs into the
  prompt with their working-tree content, through the same best-effort secret redaction as a
  review's diff, so a model with a large context reads a tree in one request instead of
  fetching it through its tools and re-sending it on every model call. Untracked files are
  never packed; an entry that matches no tracked file is `invalid_paths`; and a pack over
  `AMICUS_MAX_INPUT_BYTES` (default 200,000, so raise it for a large tree) is refused as
  `input_too_large` before any spend, never cut. `meta.context_summary` counts the files
  matched and `meta.redacted_paths` names any withheld or masked. The preview reports
  `prompt_bytes`, `context_bytes` and the redaction breakdown and starts no job. A backend
  with file tools can still read other files: on `codex` and `pi` packing saves the reads, it
  does not forbid them.

- codex-cli 0.177 is a supported version, so `amicus_backends` no longer warns on it (#720).
  0.177.4 rewords the strict-config rejection of an unknown `-c` key, and amicus now parses both
  wordings, so a drifted pin on 0.177 still fails as `cli_contract_changed` and an operator's bad
  `-c` as `extra_args_rejected` rather than as a generic `nonzero_exit`. 0.175 and 0.176 were
  never checked and stay outside the supported set.

- pi 1.10 is a supported version, so `amicus_backends` no longer warns on it.
  `docs/pi-help/1.10.0/` records its `--help`, which is unchanged from 1.8.0. pi 1.9 was never
  checked and stays outside the supported set. No paid call was made (#693).

- codex's bundled fallback model list, used when no served catalog can be read, gains
  `gpt-6.3-astra` first and moves `gpt-reserve` ahead of `gpt-6.1-terra`, the order codex-cli
  0.177.4 was served on 2026-12-13 (#723). The live served catalog is still preferred when present.

- **Breaking:** `meta.usage` gains `cost_source` and, on pi, the agent loop's shape (#710).
  A pi run whose provider reports no cost now carries pi's own per-call price in `cost_usd`,
  marked `cost_source: "estimate"`, where it used to be `null`; claude's `total_cost_usd`, which
  claude itself calls an estimate, is marked the same way, and only a cost every call's provider
  reported is `"provider"`. A zero pi priced itself is unknown, never free, so it leaves
  `cost_usd` `null`. `model_calls`, `compactions`, `tool_calls` (requested by the model, run or
  not) and `peak_input_tokens` (the largest single assistant prompt, cache included) show why a
  run's input dwarfs its output; they are `null` on codex and claude. A capture loss anywhere in
  pi's stream now makes every whole-run usage figure `null`, since the lost line may have been a
  model call. `max_budget_usd` still measures only provider-reported cost by default, so a capped pi run still
  makes no further model call after a self-priced one, though a finished answer stands. `RESULT_FORMAT` moves to 14, since a stored result
  carries the new fields.
- **Surface:** pi gains `backend_options.budget_basis`, `provider` (the default) or `estimate`
  (#716). On `estimate`, `max_budget_usd` counts pi's own per-call price for a call whose provider
  reported no cost, so the cap works on every priced model rather than only on OpenRouter. It is a
  weaker cap, since pi's price table can be stale or wrong; a call with neither figure, including
  pi's zero for an unpriced model or an aborted run, still stops the run as unverifiable. A
  `budget_exceeded` message now says which basis the cap measured on, and the resolved basis rides
  `meta.backend_details.budget_basis`.

### Changed

- **Surface:** parameter and description wording an agent can act on. `workspace_root` says
  to pass it on every call, without a protocol-era condition the agent cannot observe.
  `timeout_seconds` states the built-in 300 s default, and its contract at `amicus://params`
  says `meta.timeout_seconds` on a dry run reports the deadline in effect. The delegate tools'
  `detail` no longer describes an unstructured review, nor the adversarial tools' `model` pi's
  rule. The `amicus_models` and `amicus_job_consume_result` descriptions spell out what
  `truncated`, `omitted_by_limit` and the `removed` and `missing` outcomes mean. No behavior
  changes.
- **Surface:** every paid tool's description now states its own egress. The three `_async`
  twins that said "Same egress." say it in full, so a host showing one tool at an approval
  prompt shows what it sends. The review, adversarial and delegate descriptions say that a
  backend with read access also reads files itself, unredacted and beyond the workspace,
  which only the consult said; both review egress lists name `focus`, which was always sent.
  Both `amicus_review_changes` tools carry pi's `.pi/commands/` rename, each sync tool names
  its `_async` twin for work that can exceed the deadline, and
  `amicus_adversarial_review_async` states the job deadline and that starting a job commits
  to spend. The retention sentence is shorter and says the same; the `detail` contract at
  `amicus://params` repeats that an expired record is removed on a later job call.
  No behavior changes.
- **Surface:** an agent whose host cut the server instructions can now recover them. The
  instructions told it to call `amicus_capabilities`, whose payload did not carry the text.
  `amicus_capabilities(include_instructions=true)` returns it whole as `instructions`, the
  head names that call, and `amicus://instructions` serves the same text as a resource; the
  default payload is unchanged.
- **Surface:** the instructions name private vulnerability reporting before the public issue
  tracker instead of after it, where a host that cuts the tail of the text dropped it. Claude
  Code 2.1.347 was observed cutting at 4,096 characters, which would have left the public
  tracker as the only route named.
- **Surface:** the workspace rule in the instructions and in
  `amicus_capabilities.prerequisites` now reads "Pass an absolute workspace_root on every call
  that declares the parameter", without the "from a sessionless (2026-07-28) client"
  condition, which an agent cannot observe. Resolution is unchanged.

- **Surface:** the `timeout_seconds` parameter contract and the server instructions now say that
  a host's own tool-call limit also bounds a sync call. A probe with Codex CLI 0.177.4 and a
  slow fake backend confirmed the default 300 s cutoff. The host returned its own timeout error,
  the unkeyed job was cancelled, and the keyed job kept running and was recoverable (#733).
- **Surface:** the dry-run deadline advisory and the `timeout` repair text no longer offer raising
  `timeout_seconds` as an unqualified fix: they now say it helps only within the host's own
  tool-call limit (Codex: 300 s by default) and lead with the `_async` twin (part of #733).
- **Surface:** the four `_async` tool descriptions now name the one-call path: give
  `amicus_job_result` (or, for a delegate, `amicus_job_export_diff`) a `wait_seconds` to wait and
  read in one call, rather than only polling `amicus_job_status` first (#724 follow-up).

- A stalled progress notification no longer delays noticing that a job finished. Job waits and
  the sync tools used to block their poll loop for up to 5 s per report; reports now go out one
  at a time in the background, and an in-flight report is cancelled when the wait ends
  (#724 follow-up).

- `docs/HOST-TOOL-TIMEOUTS.md` records measured tool-call limits: Claude Code 2.1.346 held a 610 s
  call, and Codex 0.177.4 cancels at 300 s whether or not progress arrives; its per-server
  `tool_timeout_sec` sets that limit (a 20 s override was measured). The skill's polling
  reference now gives those values in place of an unmeasured caveat, and warns that on Codex
  even a sync call at its default deadline can outlast the host (#724 follow-up).

- `docs/claude-help/2.1.346/` records the `--help` of Claude Code 2.1.346, which every 2.x
  release already satisfied: it differs from the 2.1.337 capture only in a new
  `--allow-account-switch` option and in `--teleport` now taking a session link as well as an
  ID, and the 2.1.339 to 2.1.346 notes change no flag amicus sends. The one that names one,
  `--append-system-prompt`, is a 2.1.345 note for self-hosted runner wrappers. A 2.1.341 entry
  changes `claude -p`, which now stops before continuing a session another account or API key
  started; amicus resumes no session. A 2.1.346 entry makes `claude -p` with JSON output exit 1
  rather than 0 when a skill or custom command cannot build its prompt; amicus already reports
  any nonzero exit as a failure. No paid call was made.
- The `collaborating-with-amicus` skill states several obligations where a reader of its rule
  leads will find them. Backend eligibility is one lead with the ways to be ready listed under
  it; the ban on inspecting a user's provider configuration and the next step after a result
  that came back short of evidence are rules of their own; and the two Discovery rules about
  reading `amicus_backends` each session are one. A single call the user asked for has a cap of
  one that need not be stated or tallied. The backend-choice rules are now required reading
  before a `pi` route is proposed, not only before it is called, because the proposal is what
  they govern. The backend reference no longer counts four backends.

### Fixed

- **Jobs:** `amicus_job_list(task_id=...)` returns a temporary, repairable `internal_error`
  when the task-to-job index cannot be read, instead of an empty page a caller could take for
  a miss (#678). A damaged index is preserved as `tasks.json.corrupt-*` before the next
  association replaces it (#679). The index's 1,000-entry bound counts distinct task ids by first
  record, finished jobs included; `amicus_capabilities`' `tasks.fallback` now says so (#680).
- **Security:** a repository whose git config sets `color.diff` or `color.ui` to `always` no
  longer weakens redaction (#711). Git colored the diff even into a pipe, and an escape
  sequence ahead of a line's `+` hid it from the redactor, so a review's added lines were sent
  with their secrets unmasked. Every git call amicus makes now forces color off.
- **Security:** a repository's `diff.srcPrefix`, `diff.dstPrefix`, `diff.noprefix` or
  `diff.mnemonicPrefix` no longer changes the paths the redactor reads (#711). With both
  prefixes set to `foo`, a private key named `id_rsa` appeared as `fooid_rsa` and was sent
  instead of withheld, in a review's diff as well. Every git call now pins `a/` and `b/`.
- **Security:** a changed line that itself begins `++` or `--` is now scanned for secrets
  (#711). It renders as `+++` or `---`, which the redactor read as patch metadata and passed
  through; it now treats those as metadata only ahead of a file's first hunk header.
- A review's diff shows a submodule as its one `Subproject commit` line whatever
  `diff.submodule` the repository configures (#711); `log` or `diff` there expanded it into
  another repository's history or files.
- An operator's bad dotted `-c` key in `AMICUS_CODEX_EXTRA_ARGS`, which codex's strict-config
  rejection names only up to its first unknown segment, now fails as `extra_args_rejected`
  rather than as `cli_contract_changed`, on both rejection wordings (#722). A reported key that
  is, or contains, a key amicus pins still fails as `cli_contract_changed`.

- pi's spend cap now stops a run as unverifiable after a completed compaction that reports no
  usage, rather than continuing on an incomplete total (#716).
- **Breaking:** on codex 0.170 and later, amicus now reads codex's composed managed
  requirements (`codex app-server --print-startup-config`) before every run, and refuses the
  run pre-spend with the new codex-local code `approval_pin_overridden` when they disallow
  `approval_policy = "never"`, which would otherwise replace amicus's pin and let an allowed
  approval reviewer grant escalations (#672). A probe that fails, times out or prints another
  shape is refused the same way, with `details.reason` saying which. Codex 0.152 through 0.169
  cannot report its requirements and runs unchecked, as before; a legacy `managed_config.toml`
  that makes another policy effective while the requirements still permit `never` is not
  detected. Both gaps are disclosed. `RESULT_FORMAT` moves to 13, since a stored job result can
  carry the new code.

- **Surface:** the server instructions and `amicus_capabilities.issues_url`'s description now say
  the public tracker is for ordinary defects, and that a suspected security vulnerability goes
  through private vulnerability reporting as `SECURITY.md` describes (#692). `issues_url` is
  unchanged.

- A job record that is not one no longer breaks its whole workspace (#695). A `meta.json` holding
  a JSON array, bytes that are not UTF-8, or a field of the wrong type (a string where a
  timestamp belongs) raised out of `amicus_job_list` and out of the capacity check every paid
  call runs first, so one bad file hid every job in the workspace and refused every new one.
  Such a record is now recognized as corrupt when it is read: the listing skips it, a paid call
  starts while capacity remains, and a status, result, consume, cancel or export of that job
  returns a non-temporary `internal_error` saying the record is corrupt. The cap never evicts
  such a record, and it holds one of the cap's slots, which a `job_cap_reached` refusal now says
  when corrupt records hold some of them. It still expires, so a result beside it is not kept
  past the retention the tools disclose: amicus removes it once nothing in its directory has
  changed for `AMICUS_JOB_TTL` if the job published a result, and for that plus a job's maximum
  run time if it did not, and never while a worker holds the job's lock. A `meta.json` that is
  not valid JSON is treated the same way; it used to read as no record, so a read of that job
  returned `job_not_found`, the cap did not count it and nothing ever removed it.

- Gathering untracked files for review (`untracked="include"`, or a named untracked path) no
  longer fails in a SHA-256 repository: the empty tree the throwaway index is diffed against is
  now asked of git in the repository's own object format, not the SHA-1 constant (#685).

- A `scope="commit"` review of a merge commit now diffs the commit against its first parent, and
  a root commit against the empty tree, so the summary and the patch describe the same change.
  A clean merge used to send an empty combined diff while the summary counted files (#682). A
  commit whose first parent is missing locally, as at a shallow-clone boundary, is refused before
  spending as `git_unavailable` rather than reviewed as a whole tree. When a summary counts
  changed files but the patch is empty, the review is now refused before spending (`git_unavailable`)
  unless the cause is known (truncation or withheld files), in which case it returns `not_run`
  with that coverage.

- A review gathered from a subdirectory of a repository (a nested `workspace_root`) now uses one
  boundary, the whole repository: the tracked diff, the untracked enumeration, the coverage counts
  and the tree-change check all run from the repository's top level, and `paths` are
  repository-relative (#684). Before, the tracked diff was repository-wide while untracked files
  were listed from the subdirectory only, so the pieces disagreed. **Behavior change:** from a
  nested workspace, `untracked="include"` now also gathers, and so sends to the backend,
  untracked files outside the workspace subdirectory, and `explicit_only` now counts them as
  omitted.

- A delegate's binary changes are no longer returned as a `Binary files ... differ` stub that does
  not apply, and no longer pass undisclosed (#683). amicus never sends a binary payload, because a
  git binary patch is base85 that redaction cannot scan without leaking a secret or corrupting
  the patch. Each binary file's section is removed from `diff`, so what remains is the text part
  and applies cleanly; a pure binary rename, which git prints as a rename and no stub, stays. The
  new `meta.omitted_paths` names the changed paths the patch leaves out (at most 100), and a
  non-empty list sets `meta.truncated` with a `meta.truncation_hint` that says the patch is
  incomplete and the files must be recreated by hand. A change that is binary only is no longer
  reported as "made no changes": it returns `diff: null`, a `diffstat` that counts the files, and
  the same disclosure, on a finished run, on a stopped run's `partial` and in
  `amicus_job_export_diff`, which writes only the returned text. `meta.context_summary` and
  `diffstat` now come from `git diff --numstat` rather than from counting the returned text.
  **Breaking:** `RESULT_FORMAT` moves from 11 to 12, because a stored result now carries
  `meta.omitted_paths`, which a 0.20.0 reader's closed `Meta` rejects; fetch or consume results a
  0.20.0 server stored before upgrading.

- A delegate's diff is no longer read whole before `AMICUS_MAX_DELEGATE_DIFF_BYTES` applies (#686).
  Capture streams `git diff` through the bounded runner, redacts each line before it counts
  against the cap, and drops the rest once the cap is reached, on a finished run and on a stopped
  run's `partial` alike, so a 64 MiB change with a 1 MiB limit peaks near 2.5 MiB of Python memory
  where it held 128 MiB. The retained patch now ends on a whole line instead of mid-line, so a
  credential can no longer be split by the cap, and `diffstat` and `meta.context_summary` still
  count the whole change. A file with a single line over a ceiling that follows the limit (never under
  64 KiB or over 4 MiB) is withheld whole rather than cut mid-line: its path joins `meta.omitted_paths` and the
  result is marked incomplete in `meta.truncation_hint`. A change whose retained prefix is empty
  is reported as truncated, not as "made no changes". A binary file's header no longer uses up
  the byte limit, a file with a line over the ceiling is withheld even after the limit was
  reached (and what it had retained is dropped), and an empty patch says why: binary files only,
  a withheld file, or the byte limit. `meta.truncated` blames the byte limit only when the limit
  ended the patch, and `meta.omitted_paths` escapes a path git printed in a non-UTF-8 encoding
  (`\xNN`, with a literal backslash written `\\`) rather than failing to serialize it. A modified
  binary rename reads `old -> new` there. A file turned into a symlink, or the reverse, is
  omitted or withheld as one unit, never half a patch. Memory no longer grows with the number of
  changed files.

- **Surface:** three `_async` tools now carry a disclosure their sync twin already made (#697).
  `amicus_consult_async` says that pi may rename the workspace's `.pi/commands/` to
  `.pi/prompts/` at startup, and `amicus_review_changes_async` and
  `amicus_adversarial_review_async` say that a scope that gathers nothing returns
  `review_status=not_run` with no spend. Each twin runs the same path as its sync tool, so a
  caller that read only the twin was never told. No behavior changes and no sync description
  changes. `tools/list` grows by 216 bytes. `FINGERPRINT` moves to `amicus/0.1/schema-90`.

## [0.20.0] - 2026-12-08

This release pins `approval_policy` to `never` on every model-bearing codex run, as codex 0.174
stopped forcing it, and carries the same pin into the skill's server-down fallback; it lowers
the claude backend's default reasoning effort to `medium`, stops a roots probe that never gets
an answer from stalling every call, reaps finished job workers and closes backend pipes
promptly, and reports `roots_source: "not_negotiated"` to a 2026-07-28 client. It breaks: unless
an administrator's managed requirements override the pin, a command that needs approval is now
declined; every model-bearing codex run is `--strict-config`, so an unknown key in your
`config.toml` refuses a default run before spending; a keyed claude call that omitted
`reasoning_effort` no longer replays unchanged; and the fingerprint moves to
`amicus/0.1/schema-87`.

### Changed

- **Breaking:** every model-bearing codex run now pins `-c approval_policy="never"`, under every
  `isolation`, so an approval policy or `approvals_reviewer` in your Codex config or profile can no
  longer let a reviewer grant an escalation the sandbox guarantees assume never happens (#650).
  Through codex 0.172.0 `codex exec` forced `never` unless `approvals_reviewer = "auto_review"` was
  set, and from 0.174.0 it honors any configured policy. A command that needs approval is now
  declined, and `amicus_backends` says so in the codex read-only disclosure. One exception is
  disclosed there too: an administrator's managed requirements that disallow `never` override the
  pin with only a startup warning, which amicus does not yet detect. Because the pin is a
  `-c` override, every codex run is now `--strict-config`: a default consult or review, which
  carried no override before, now refuses before spending, as `user_config_rejected`, when your
  `config.toml` holds a key this codex version does not know. Remove the key, or pass
  `backend_options.isolation: "ignore-config"`. The pin also overrides an `approval_policy` your
  own config sets, retired values such as `untrusted` included.

- The skill's server-down codex fallback now sends the same `-c approval_policy="never"` pin and
  `--strict-config` as every paid codex run, tells you to stop if managed requirements override
  the pin, and records a fresh flag check and end-to-end run on codex-cli 0.174.0 (#673).

- The claude backend's default reasoning effort is now `medium`, not `xhigh`, matching Claude
  Code's own default on current Claude models and Anthropic's advice to start agentic coding at
  `medium` (#654). A call that omits `reasoning_effort` now runs shallower and cheaper; pass
  `reasoning_effort` or set `AMICUS_CLAUDE_REASONING_EFFORT` to restore `xhigh`. Every claude call
  also pays a fixed setup cost, mostly Claude Code's own system prompt written to the prompt cache,
  which no effort level removes. The codex backend is unchanged: amicus sends codex no effort
  unless asked, so codex's own configuration decides.
  A keyed claude call (one passing `idempotency_key`) that omitted `reasoning_effort` before this
  release was recorded with `xhigh`, so repeating it unchanged after upgrading is refused with
  `idempotency_conflict` instead of replaying; while that job is still retained
  (`AMICUS_JOB_TTL`, default 24h), repeat it with `reasoning_effort: "xhigh"` to replay it, or
  fetch it by id through `amicus_job_list` and `amicus_job_result`.

### Fixed

- The workspace roots probe now gives up after 5 seconds, so a client that advertises roots and
  never answers `roots/list` no longer stalls every call before its workspace resolves (#667).
  The MCP SDK then sends the client a cancellation with its own 5-second budget, so a client whose
  connection is also stuck can still hold a call for about 10 seconds.
  A failed probe still reports `roots_source: probe_failed`, and now logs one line naming a fixed
  reason, the exception type and the host when it is a known one; it never logs the client's
  declared name, the error's message or any path, and it warns once per reason and host, then
  logs at debug (#666).

- A detached job worker is now reaped as soon as it exits, rather than at the next status poll or
  process spawn, so an idle server no longer keeps a finished worker as a zombie (#658). Stdin
  and output pipes to a backend subprocess are now closed even when the child exits without
  reading its prompt, instead of staying open until garbage collection.
- A client on the 2026-07-28 protocol now reports `roots_source: "not_negotiated"` instead of
  `probe_failed` on every call (#653). That protocol forbids server-initiated requests, so
  `roots/list` can never succeed there even when the client advertises roots; such clients must
  pass `workspace_root`, as they already had to. `probe_failed` now means a roots request that
  could be sent and failed.

## [0.19.0] - 2026-12-06

This release adds a required `baseline` to every delegate result, counts cache tokens in
`meta.usage.input_tokens` on every backend, adds `slug_contains` to `amicus_models`, and supports
codex 0.174 and pi 1.8. It breaks: `RESULT_FORMAT` moves from 10 to 11, so fetch or consume
results a 0.18.0 server stored before upgrading, and the fingerprint moves to
`amicus/0.1/schema-86`.

### Added

- **Surface:** `amicus_models`'s `query` takes `slug_contains`, which keeps rows whose slug contains it
  anywhere, case-sensitively, so a model named in the middle of a `provider/id` slug can be found
  without guessing its prefix (#619). It is tested after `slug_prefix` and counted in
  `selection.excluded_by_filter`; like `slug_prefix` it must be non-empty, and `query` stays a
  closed object. The skill shows finding a named model this way and copying its exact slug.

### Changed

- codex-cli 0.174 is a supported version, so `amicus_backends` no longer warns on it. 0.174.0
  was checked against 0.172.0: `login --help`, the logged-out `login status` line, every stderr
  grammar amicus parses and the pins and disables under `--strict-config` are identical.
  `--help` adds `--cloud` and `--env`, and `exec --help` and `exec review --help` change only the
  wording of `--remote`, none of which amicus sends. In `features list`, `skill_search` is now
  `removed`, and `concurrent_reasoning_summaries`, `mcp_connection_sharing`,
  `mcp_shared_repl_cwd` and the two sign-in setup wizards now default on; none is a feature amicus
  disables, and none adds a model-facing tool. The model-facing tool catalog of every known
  model is identical on both binaries, both disable controls pass on both, the served model
  catalog is the same for both, and upstream's `SandboxWorkspaceWrite` config struct is
  unchanged. Upstream #63515 makes `codex exec` honor a configured `approval_policy` with a
  human reviewer rather than forcing `never`, and decline any request that needs interactive
  approval. With an automatic reviewer (`approvals_reviewer = "auto_review"`), 0.172.0 already
  kept the configured policy (`build_exec_config` at `rust-v0.172.0`), so that case is not new
  in 0.174. amicus does not pin `approval_policy`, so under the default `isolation: inherit` a
  run takes the user's policy either way; neither case was probed, and neither were the
  workspace-write network and writable-roots pins (#645).
- The `collaborating-with-amicus` skill's blind-comparison reference now has a worked example
  that separates what the comparator sees, the criteria in `question` and neutrally labelled
  candidates in `extra_context`, from the report the user sees, which discloses authorship
  (#529).
- The `collaborating-with-amicus` skill now orders the routes for a request that names neither a
  harness nor a model, where it used to say "pick any ready, eligible one": a model family
  established, from evidence of the resolved model, as different from the host's first, then a
  harness's own default model, then the order `amicus_backends` lists the backends in, then
  models on one harness by slug, so two hosts of the same model family on one deployment
  resolve the same route and can say which step chose it (part of #455). No server surface changed.

- **Breaking:** a delegate result, and a stopped delegate's `partial`, carry a required
  `baseline` recorded before the backend launched: `source_commit`, the commit the worktree was
  detached at; `tree`, the tree id it was seeded to; and `seed`, `clean`, `seeded` or
  `head_only_fallback`, which used to be only a warning (#616). `amicus_job_export_diff` keeps it
  while nulling the diff. `RESULT_FORMAT` moves from 10 to 11, so a job result of any kind stored
  by an earlier server is refused as `job_result_incompatible`; fetch what you need before
  upgrading. The skill's review recipe now rebuilds the baseline at `source_commit`, replays the
  uncommitted changes only on `seeded`, exactly as amicus does, and reports `checks-run` as
  `not run` when its `git write-tree` differs from `baseline.tree`, which catches a tracked tree
  that moved even when the diff would still apply.
- **Breaking:** `meta.usage.input_tokens` now counts every prompt token on every backend, cache
  reads and cache writes included, so `cached_input_tokens` and `cache_creation_input_tokens`
  are parts of it (#614, ADR 0056). Codex already counted this way; claude and pi reported
  the uncached remainder, so their `input_tokens` rises by both cache counts, and a caller
  that added the cache counters to it must stop. A claude envelope that lacks a cache key now
  reports `input_tokens: null`, and claude's `total_tokens` stays `null`. Pi derives a missing
  or zero `totalTokens` from all four components instead of input plus output. The `Usage`
  schema now describes each field, which moves the fingerprint. This change does not move
  `RESULT_FORMAT` by itself, and a result keeps the counts its producer wrote; #616 above does
  move it.

- `docs/claude-help/2.1.333/` records the `--help` of Claude Code 2.1.333, which every 2.x
  release already satisfied: it differs from the 2.1.332 capture only in the `doctor`
  subcommand's description, and the 2.1.333 notes change no flag amicus sends; the one that
  names one, `--tools`, now rejects a list given as several values, and amicus passes each list
  as one value. No paid call was made.
- `docs/claude-help/2.1.337/` records the `--help` of Claude Code 2.1.337, which every 2.x
  release already satisfied: it differs from the 2.1.333 capture only in a new `accept-program`
  subcommand. Of the 2.1.334 to 2.1.337 notes that name a flag amicus sends, three are fixes:
  2.1.335's for a running command's result missing from the transcript when `claude -p` is
  stopped with SIGTERM, and 2.1.337's for a launch that stopped when `--tools` held an old tool
  name or a bare `*`, neither of which amicus passes, and for `--model default` on Amazon
  Bedrock. One is a behaviour change: from 2.1.335, plugins fetched during a headless first
  start (`-p`) may not load until a later start, so the first consult under
  `config_mode=inherit` after the user's plugins change may run without them. No paid call was
  made.
- The README contrasts amicus with Claude Code's experimental advisor mode.
- The `collaborating-with-amicus` skill now asks for selected excerpts rather than a pasted
  conversation, continues past a failed optional consult while a required one stays pending,
  and reports paid calls against the declared cap.
- Release tooling asks for less by hand (#604). `scripts/release.py preflight --wait-ci` and
  `ci --wait` wait, up to a limit, for rule-2 gate jobs still running instead of failing, and a
  failed job still fails at once. `session` waits up to 30 minutes, offers `gh pr ready` for a
  draft release PR before anything is spent, and takes the pi model from
  `git config amicus.releasePiModel` when `AMICUS_PI_MODEL` is unset. The new
  `release.py stage-tag` runs everything in RELEASING step 3 after the evidence, ending at a
  local annotated tag and the install rehearsal; it never pushes or merges.
  `check_backend_compat.py release-brief --probe-installed` compares the installed codex's
  `exec --help` with the committed capture and, on a match that declares no
  flag naming another channel and adds none, drafts the codex carrier verdict for the maintainer to confirm.

- pi 1.8 is now a supported version, so `amicus_backends` no longer warns on it.
  `docs/pi-help/1.8.0/` records its `--help`, which is unchanged from 1.7.0. No paid call was
  made (#612).

### Fixed

- The `collaborating-with-amicus` skill's `pi` fallback proposal now shows the text of every
  free-text field the call will send, the brief the host writes included, and the host sends
  exactly that text once the user approves (#636). A proposal could previously say only the
  user's question would be sent while a host-written brief wrapped it.

- A delegate's diff now keeps the carriage returns of a CRLF file, so it applies to that file;
  amicus read git's output with universal-newline translation and rebuilt redacted lines with
  `\n`, and the diff it returned for a CRLF file would not apply. Uncommitted edits to a CRLF
  file are now replayed into the delegate's worktree too, rather than dropped with a warning
  that the worktree is based on HEAD only (#629). Redaction also no longer splits a diff line
  at a form feed or other Unicode line separator.
- An executable `.gitignore` that the delegate left untouched no longer makes the paths it
  ignores count as hidden on `meta.security_warnings` (#630).
- A diff sent for review (`amicus_review_changes`, or attached to `amicus_adversarial_review`)
  now shows each carriage return as `␍`, and a `␍` or `␛` already in a file prefixed by `␛`, with a
  note in the prompt saying so, rather than dropping it; a change that only converts line endings was invisible to the reviewer (#631).
  A form feed or Unicode separator inside a line no longer splits it there either.
- A delegate whose change is not UTF-8 text now fails as `worktree_error`, saying so, instead
  of crashing the worker as `internal_error`; a non-UTF-8 uncommitted change in the workspace
  is left out of the delegate's starting tree with a warning, as a change that will not apply
  already is (#632).
- A delegate's diff is now staged in a fresh index that amicus owns rather than the worktree's
  own, so `assume-unchanged`/`skip-worktree` bits, sparse-checkout and a configured excludes
  file can no longer keep a change out of it; new paths hidden by ignore rules the starting
  tree did not carry are reported on `meta.security_warnings` (#622).
- A delegate's diff is now captured against a private git directory that amicus builds before
  the backend starts, beside the job store (`<AMICUS_STATE_DIR>-capture`), holding a copy of
  the starting tree's objects, the repository's `info/attributes` and its line-ending and
  filesystem config. A backend that rewrites the worktree's `.git` file or `commondir`, edits a
  shared object or adds `.gitattributes` or `info/attributes` rules can no longer change which
  repository is read, what the starting tree contains, or how the bytes it wrote are staged
  (#623, #624, #625). The worktree's `info/exclude` is no longer consulted, so a file it would
  have hidden is now in the diff. A delegate, its preflight and its dry run now need git 2.41 or
  later, the first release whose attribute lookup honors `GIT_ATTR_SOURCE`, and fail before
  spend on an older one. This raises the bar against a sandboxed codex, which cannot write that
  directory unless `AMICUS_STATE_DIR` is itself under `/tmp` or `$TMPDIR`; pi runs with no OS
  sandbox, so for pi nothing the same user can reach is a boundary.
- A pi call to a model its provider does not serve now fails as `invalid_model`, not
  `nonzero_exit`, when the provider says so: an OpenAI-style `model_not_found` or "The model
  ... does not exist", or a LiteLLM proxy's 404 `NotFoundError` for a model group. The error
  carries `details.reason` "the provider rejected the model id" and a repair pointing at
  `amicus_models`, since pi's catalog can still list a model the provider has dropped. Other
  404s, a bodiless 404 and LiteLLM's non-404 failures keep their classification (#613).

## [0.18.0] - 2026-11-30

This release makes the `collaborating-with-amicus` skill ask before a model-only request falls
back to `pi`, adds pi 1.7 to the supported versions, and fixes two release-procedure steps.
Nothing breaks: the fingerprint and `RESULT_FORMAT` do not move, so results a 0.17.0 server
stored stay readable.

### Changed

- The `collaborating-with-amicus` skill now waits for the user's authorization before a
  model-only request falls back to `pi`, even when `pi` is the only eligible route, after
  naming its provider and containment; the native-harness route still needs none. Approval
  for a consult does not cover a delegate, and an earlier `pi` call is not approval (#526).
- pi 1.7 is now a supported version, so `amicus_backends` no longer warns on it.
  `docs/pi-help/1.7.0/` records its `--help`, which adds only `--agent-dir` and drops
  `PI_TELEMETRY`; neither is something amicus sends or reads. No paid call was made (#595).

### Fixed

- The release command block checks that the PR is ready and still points to the release
  commit before creating a local tag (#592).
- `scripts/release.py session` no longer offers to reinstall a backend CLI whose `--version`
  already reports the release it plans, so a CLI installed outside npm (pi through its own
  installer, say) no longer stops the session when npm fails with `EEXIST`. Where an install is
  still offered, it says to decline and update such a CLI by its own route (#593).

## [0.17.0] - 2026-11-26

This release lets an install made without the plugin get the `collaborating-with-amicus` skill:
with `AMICUS_SERVE_SKILL=1` the server serves it over the MCP skills extension, which Claude
Code loads in public beta (ADR 0055). It is off by default, and a plugin's server never serves
it, so a plugin install sees the skill once. amicus now requires `fastmcp>=4.2.2`. Nothing else
breaks: the fingerprint and `RESULT_FORMAT` do not move, so results a 0.16.0 server stored stay
readable.

### Added

- `AMICUS_SERVE_SKILL=1` serves the `collaborating-with-amicus` skill over the MCP skills
  extension (`io.modelcontextprotocol/skills`), for installs made without the plugin
  (ADR 0055). It is off by default. The plugin's `.mcp.json` now launches the server with
  `--no-serve-skill`, which outranks the variable, so a plugin install never sees the skill
  twice. The served files are the plugin's own `SKILL.md` and `references/`, shipped inside
  the wheel. Claude Code loads MCP skills from v2.1.331, in public beta; Codex does not yet.

### Changed

- amicus now requires `fastmcp>=4.2.2`, the first release whose skills extension lists a served skill.

- `amicus_models`'s bundled codex fallback, used only when codex's own model cache cannot be
  read, now lists `gpt-6.2-sol` and `gpt-6.2-astra` first and follows the priority order codex
  serves today, which also moves `gpt-6.1-terra`, `gpt-reserve` and `gpt-6.1-sol` ahead of
  `gpt-6-astra`. The served catalog lists them for codex 0.169.0, 0.171.0 and 0.172.0 alike, so
  they are a server-side addition. On 0.171.0 and 0.172.0 their model-facing tool catalog is
  identical, and the `sleep_tool` disable removes `clock.sleep` from both.

- `docs/pi-help/1.6.1/` records the `--help` of pi 1.6.1, which the 1.6 contract already
  supported: it is identical to the 1.6.0 capture, and nothing the 1.6.1 notes change is a flag,
  setting or output field amicus uses, including the `showCacheMissNotices` setting it replaces.
  No paid call was made.

- codex-cli 0.172 is a supported version, so `amicus_backends` no longer warns on it. 0.172.0
  was checked against 0.171.0: `--help`, `exec --help`, `exec review --help` and `login --help`
  are identical, and so are every stderr grammar amicus parses, the pins and disables under
  `--strict-config` and the logged-out `login status` line. In `features list`,
  `code_mode_host_grpc` is now `removed` because code mode always uses gRPC, and
  `mcp_lazy_stdio_startup` now defaults on, which delays when optional stdio MCP servers start
  but adds no tool; neither is a feature amicus disables. The model-facing tool catalog of every
  known model is identical on both binaries, and both disable controls pass on both. The served
  model catalog lists the same models for both, adding only a `daybreak_availability` field to
  `available_access_programs`, and upstream's `SandboxWorkspaceWrite` config struct is
  unchanged. Because the notes move sandbox preparation into a shared macOS and Linux launcher,
  the workspace-write network and writable-roots pins were re-probed with paid runs: both still
  hold under a user config and a profile that open them, against a passing unpinned control.

- `docs/claude-help/2.1.332/` records the `--help` of Claude Code 2.1.332, which every 2.x
  release already satisfied: it is identical to the 2.1.330 capture, and the 2.1.331 and 2.1.332
  notes change no flag amicus sends; the one that names one, `--bare`, fixes Code Mode not telling
  the model what its scripts can call. No paid call was made.

- Release tooling asks for less by hand. `scripts/release.py preflight` now also prints the
  rest of the release with the PR number and release commit filled in, every pre-push check
  included and chained with `&&` so the first failure stops the push. `scripts/check_backend_compat.py print-updates` prints the commands that
  install npm's `latest` of every backend CLI, and a pi CLI off `latest` is now told the exact
  install command. `tests/test_migration_doc.py` fails a change that moves the fingerprint
  without naming it in MIGRATION.md's newest upgrade section, so that section is written with
  the change rather than rebuilt in the release PR. `scripts/check_backend_compat.py
  release-brief` drafts the release PR's backend section from the previous tag's evidence record
  and npm: each CLI's version then and now, the releases between, whether the shipped contract
  supports the new one, the flags its `--help` gained or lost, and the rule-18 carrier re-check
  with only codex's verdict left to write. `scripts/release.py session` runs RELEASING step 3 as
  one command at a terminal: it makes the release worktree, installs the backend CLIs on a yes,
  runs the checks that spend nothing, prints the note on pi's `models.json` with no credential,
  header value or command in it, and runs the live-gate evidence only once the maintainer
  types `spend X.Y.Z`.
- A release that ships an important bug or security fix no longer waits for a backend CLI's
  newest release. With `--fix`, `scripts/check_backend_compat.py` (its check, `print-updates`
  and `release-brief`) and `scripts/release.py preflight` and `session` hold a backend whose npm
  `latest` the shipped contract does not support yet at the newest stable release it does, and
  say so; every other check still applies. `preflight --fix` refuses unless the release's
  changelog section has only `Fixed` and `Security` entries, and `--override-fix-changelog`
  turns that into a warning. Every other release still supports each backend's `latest` first.
- The release steps no longer run the AGENTS.md rule-2 gate again by hand. `scripts/release.py
  ci --sha SHA` reads the release commit's check runs from GitHub and passes only when every
  gate job GitHub Actions ran on it succeeded and `main` is in its history, so the merge CI
  tested is the release commit's own tree. `preflight` runs it before the evidence, so a gate
  still running or failing stops the release before any quota is spent, and the commands it
  prints start with it again.

- The live-gate evidence record now says which CLI versions it is on and why. Its `release`
  block names the mode (ordinary or fix), whether `--override-fix-changelog` was used, when
  npm was read, and each backend's `latest` and the version the evidence ran on.
  `scripts/record_live_gate_evidence.py` takes `--fix` and `--override-fix-changelog`, reads
  the plan `print-updates --json` makes, and refuses before spending when an installed CLI is
  not the version planned; each gate runs with its planned environment, so Claude Code's
  autoupdater stays held. The publish workflow's `verify` job checks the block against the
  tagged tree's contracts and changelog, and its summary shows each held backend.

### Fixed

- A fresh install of 0.16.0 resolves FastMCP 4.2.5, which serves `subscriptions/listen` by
  default; there amicus told modern-era clients `resources.subscribe: true` and opened listen
  streams it would never send a notification on. amicus now switches FastMCP's listen streams
  off while it builds its server, so `subscriptions/listen` is refused with method-not-found
  and both capability blocks stay as ADR 0018 sets them on every FastMCP the pin allows.

## [0.16.0] - 2026-11-22

This release makes model choice something an operator can govern and a caller can search. On
`pi`, `amicus_models` now reports each model's price and the reasoning levels pi maps, and takes
a `query` that filters, sorts and limits the listing; `AMICUS_DENY_MODELS` lets an operator refuse
models per backend before anything is spent. `amicus_job_export_diff` writes a delegate's diff to
a file the caller names, so a large diff need not pass through the host's context. Nothing breaks:
`RESULT_FORMAT` does not move, so results a 0.15.0 server stored stay readable, and the discovery
surface moves to `amicus/0.1/schema-83`.

### Added

- **Surface.** `amicus_models` takes an optional `query` that filters, sorts and limits the
  listing (#560): `slug_prefix`, `max_input_price`, `max_output_price`, `min_context_tokens`,
  `sort_by` and `limit`. An unknown price or context never passes a bound, a price compares
  the highest rate across tiers, and the result's new `selection` counts what each test
  excluded. Without a query the listing is unchanged apart from `selection: null`, and
  `amicus://models/{backend}` stays unfiltered. A query on pi examines up to 4,096 catalog rows
  rather than the 1,024 the plain listing shows. ADR 0053 records the decision. The discovery
  surface moves to `amicus/0.1/schema-80`.
- **Surface.** `amicus_models` lists the reasoning levels pi's catalog says each model maps
  (#559). A row gains `advertised_reasoning_efforts`, read from pi's RPC catalog by pi's own
  rule: `["off"]` for a model the table says does not think, the mapped levels for one that
  does, `[]` when it maps none and `null` when amicus cannot tell; `codex` and `claude` rows
  report `null`. It is advisory and never refuses a call: `supported_reasoning_efforts` is
  unchanged and stays, for pi, the vocabulary amicus accepts pre-spend, and pi can still run
  another level, which the result warns about. ADR 0052 records the decision.
- **Surface.** `amicus_job_export_diff` writes a delegate job's diff to a new file at a path the
  caller names, so a large diff no longer has to pass through the host's context (#556). It
  writes the stored `diff`, or a stopped run's `partial.diff`, as a new file with mode `0o600`,
  never overwriting anything and never inside the job store, and returns what
  `amicus_job_result` returns with that diff null and `meta.diff_export` giving the file's path,
  byte count, SHA-256 and `source`. A refused path is `invalid_arguments` on `path` with a fixed
  `details.reason`; a file the call could not finish is emptied and left, never unlinked, and
  the call fails with the new code `export_failed`, which says what the call left. A successful export counts as fetching the result, and a refused or
  failed one leaves the job unfetched. `RESULT_FORMAT` does not move. The skill's diff-review
  recipe now exports the diff first and checks its digest (ADR 0054). The discovery surface
  moves to `amicus/0.1/schema-82`.
- **Surface.** `amicus_models` lists what pi's catalog says each model costs (#554). A `pi` row
  gains `pricing`: `input`, `output`, `cache_read` and `cache_write` in USD per million tokens,
  and `tiers`, the rates that replace them for a whole request whose input, cache reads and
  writes included, exceeds a tier's `input_tokens_above`. It is a snapshot of pi's cached catalog and not a quote, and it is
  `null` where pi states no price, which never means free; `codex` and `claude` rows report
  `null`. A pi row's `context_tokens` and `max_output_tokens` are now pi's exact figures
  rather than rounded ones whenever the same probe answers. Both come from a second free probe,
  pi's RPC `get_available_models`; when it fails the listing is unchanged from before, without
  prices. The discovery surface moves to `amicus/0.1/schema-78`.
- **Surface.** `AMICUS_DENY_MODELS` lets an operator deny models per backend with
  comma-separated `backend:glob` entries (`codex`, `claude`, `pi` or `*`; case-insensitive;
  `*` crosses `/`) (#547). Every paid tool, its `_async` twin and both dry runs refuse a matching
  selector before any job or backend starts, with the new code `model_denied`. They also refuse a
  call with no model on a backend that has rules, since the CLI's own default cannot be checked,
  and a codex or claude call whose CLI does not advertise `--model`. A malformed list fails
  closed with `model_policy_invalid`, and a whole-value `${...}` placeholder is refused as
  `unexpanded_env_placeholder`. `amicus_backends` reports each backend's `model_policy`,
  and `amicus_models` and `amicus://models/{backend}` omit denied rows and count them in
  `hidden_by_policy`. The check covers the selector amicus sends; aliases, native routing and pi
  custom endpoints can still resolve it to another model.

### Changed

- A `concerns` or `fail` review verdict over partial coverage keeps its verdict and confidence
  and now says so in its `summary`, which begins `Review coverage was partial (<reasons>). This
  verdict applies to the reviewed scope.` (#555). Before, nothing but `coverage` showed that such
  a verdict covered only part of the change. A `pass` is folded as before.
- codex-cli 0.171 is a supported version, so `amicus_backends` no longer warns on it; 0.170 was
  never checked and stays outside the set. 0.171.0 was checked against 0.169.0: `--help` and
  `login --help` are identical, and `exec --help` and `exec review --help` only add `--remote`
  and `--remote-auth-token-env`, which amicus does not send; every stderr grammar amicus parses,
  the pins and disables under `--strict-config` and the logged-out `login status` line are
  identical. In `features list`, `incremental_tools_legacy` now defaults on, but upstream reads it
  only for Amazon Bedrock providers, and `tui_workspace` and `tui_extensions_statusline` are read
  only under `tui/`. The model-facing tool catalog of every known model offers the same tools on
  both binaries, with only the definitions of `exec`, `exec_command` and `spawn_agent` changed,
  and both disable controls pass on both. The served model catalog is identical, and upstream's
  `SandboxWorkspaceWrite` config struct is unchanged. Because the notes rework sandbox
  permission profiles, the workspace-write network and writable-roots pins were re-probed with
  paid runs: both still hold under a user config and a profile that open them, against a passing
  unpinned control.

- `docs/claude-help/2.1.330/` records the `--help` of Claude Code 2.1.330, which every 2.x
  release already satisfied: the flags are unchanged and only descriptions are reworded, and the
  2.1.326 to 2.1.330 notes change no flag amicus sends; `claude -p` writing to a full disk now
  exits 1 instead of 0. No paid call was made.

- `amicus_models`'s `max_output_tokens` description now says that pi requests that whole limit
  on every call, so a prepaid provider may refuse a call the balance does not cover at the
  output price (#542). The fingerprint moves to `amicus/0.1/schema-75`.
- The skill now states which selector wins when a harness and a `provider/id` are named together
  (#525): the named harness. Beside a harness other than `pi`, the `provider/id` is passed as
  its `model` only when that harness's `amicus_models` listing shows that exact id; otherwise
  the rule against silent substitution applies. `pi` named with a `provider/id` is unchanged.

### Fixed

- A failed `amicus_job_export_diff` no longer unlinks its file by name, which could have removed
  a file swapped in under that name. It empties the file through the descriptor it created and
  leaves it, and `export_failed` says whether nothing, an empty file or a partial file remains.
- The `export_failed` repair no longer claims the emptied file is still at the path, nor that a
  retry to the same path is refused: something else may have moved or removed it during the
  call, so the repair says to delete what is at the path only if it is an empty file and to
  leave anything non-empty there, since it is not the export. The discovery surface moves to
  `amicus/0.1/schema-83`.
- `amicus_capabilities` now lists `model` and `reasoning_effort` among the optional parameters
  of `amicus_review_changes_dry_run` and `amicus_delegate_dry_run`.
- A pi call that OpenRouter refuses with HTTP 402 because the balance does not cover the model's
  whole output limit is no longer reported as temporary (#542). pi asks for that limit on every
  call, so retrying cannot succeed. The error is still `nonzero_exit`, now with
  `temporary: false`, `details.field: "model"`, the requested and affordable token counts in
  `details.reason`, and a `correct_config` repair that names both remedies: add credit, or cap
  the model's `maxTokens` in pi's `models.json` (in `$PI_CODING_AGENT_DIR` when set, otherwise
  `~/.pi/agent/`). The README's pi section says the same.
- A pi call that fails with a provider's bodiless 404 (`404 status code (no body)`) or with
  `Region is missing` is no longer reported as temporary (#520), because retrying the same call
  unchanged is unlikely to help. The error is still `nonzero_exit`, now with
  `temporary: false`, a `details.reason`, and a `correct_config` repair naming what to check:
  for the 404, the model id against `amicus_models` and any `baseUrl` in pi's `models.json`;
  for the region, `AWS_REGION` for Amazon Bedrock, or the region another provider's
  configuration asks for, then restart the server. The README's pi section says the same.
- Stopping a job that ran past its deadline no longer stalls every other job call the server
  is handling (#531). The first job read to find it overrun waited up to the terminate grace
  (5 s by default) for the worker to exit while holding the server's job lock, so status,
  result, list, cancel and start calls for every workspace waited with it. The worker is now
  stopped with the lock released, as `amicus_job_cancel` already did, and the record is
  re-read before it is marked `timeout`; the outcome a job reports is unchanged.
- A job record whose `meta.json` exists but cannot be read (`EACCES`, `EIO`, `EMFILE`) now
  holds its slot under the per-workspace cap and is never evicted, so a paid start is no longer
  admitted past a full cap on a transient read error. The same read error is no longer reported
  as a missing or expired job: status, result, cancel and consume report it as the temporary,
  re-readable storage error an unreadable result already gets, and an idempotency key keeps
  replaying to that job rather than being reclaimed. A listing reports the same temporary error
  rather than omitting the record, and a missing or unparsable `meta.json` is treated as before. A cancel whose
  read of the record fails before it signalled the worker says the worker's state is unknown and
  names the cancel as the call to retry, rather than claiming the worker is stopped.
- `pi` no longer returns an earlier assistant message as the answer when the final one
  contains a raw U+2028, U+2029 or U+0085. The event stream was split with
  `str.splitlines()`, which breaks on those characters as well as on the stream's own `\n`,
  so the final record was cut in two and discarded; a run with a single message returned no
  answer. `codex` read its event stream the same way and lost the usage or session id of an
  event holding one of them; its answer comes from a separate file and was unaffected.
- A read error on the task-to-job map no longer erases it. Recording a tasked run's job read a
  map it could not open as empty and wrote that back with only the new entry, so every other
  task lost the entry that recovers its job by task id. The record now fails, is logged as
  before, and leaves the file as it was; a missing file is still an empty map.
- Two servers sharing a state root, such as two sessions in the same workspace, no longer
  disagree about a job one of them is stopping. In the moment after one server stopped a
  job's worker for overrunning its deadline or for a cancel, and before it recorded the
  outcome, the other could read the job as `failed` and, at a full per-workspace cap, evict
  its record. The stopping server now records a termination claim on the job and holds a
  per-job lock until the outcome is stamped, so the other server reads the job as `running`
  meanwhile, never signals it a second time and never evicts it. If the stopping server dies
  first, the next read finalizes the job by its claim once its worker is known to be stopped:
  `timeout` or `cancelled`, or `done` if the result was written. A worker that cannot be shown
  stopped or running leaves the job `running`, untouched, until its deadline plus the
  terminate grace, and it then reads as it would without a claim. A cancel that meets a job another server is already stopping signals
  nothing while that server holds the lock and waits up to the terminate grace plus one
  second, then reports the status the job reads as; if that server went away leaving the
  worker running, the cancel takes over and stops it, which can take one further terminate
  grace. A sync call whose wait ran out while another server was still stopping its job now
  says so instead of reporting the job cancelled. This
  holds only among servers of this release or later sharing a state root: after upgrading,
  restart any session still running an older server.
- A start that failed after its worker was spawned but before the job was recorded, such as
  when closing the worker's log file or starting the thread that feeds it its prompt failed,
  no longer leaves that paid worker running with no job record. The worker is now stopped,
  as it already was when writing the record failed.

## [0.15.0] - 2026-11-16

This release removes the deprecated `kimi` backend (#423): route Kimi models through `pi`
with an exact listed `provider/id`, as docs/MIGRATION.md describes. Its other breaking change: a
delegate that times out now returns the partial diff it left behind, which moves
`RESULT_FORMAT` to 10, so fetch any result a 0.14.0 server stored before upgrading. `pi` also
gains a per-call spend cap through `backend_options.max_budget_usd`. The Claude Code slash
commands are gone in favour of the `collaborating-with-amicus` skill, which is smaller and
asks before a paid call the user did not request.

### Added

- **Breaking**: `amicus/0.1/schema-70`, `RESULT_FORMAT` 10. A delegate whose backend times out
  returns the work it left in its worktree: the `timeout` error carries a new `partial` field,
  `{incomplete: true, diff, diffstat}`, redacted and bounded like a finished delegate's diff.
  A background delegate (`_async`, or keyed sync) now stops its backend a reserve before the
  job deadline (a tenth of `AMICUS_JOB_MAX_SECONDS`, 15 to 120 seconds), so the worker, not the
  job store, ends the run and can capture that diff; such a job now finishes `done` with
  `result_ok: false` rather than `timeout`. The store's own `job_timeout` remains the backstop,
  and its repair text, the background `timeout` repair and the `amicus_delegate_async`
  description now say to narrow the task, keep slow verification such as a full test suite out
  of it, or raise `AMICUS_JOB_MAX_SECONDS`. A job result an earlier release stored is refused
  as `job_result_incompatible` (#508).
- **Surface**: `amicus/0.1/schema-71`. `amicus_models` and `amicus://models/{backend}` carry
  two new fields on each model, `context_tokens` and `max_output_tokens`: the context window and
  output limit the backend advertises, or `null` where it advertises none. Only `pi` fills them
  today, from the `context` and `max-out` columns of `pi --list-models`, which amicus used to
  discard, so choosing among pi's several hundred models meant consulting the provider's catalog
  just to learn whether a prompt would fit. pi prints those columns rounded to one decimal of a
  thousand or a million, so a value is approximate (within 50 tokens in the thousands, within
  50,000 in the millions) and a cell amicus cannot read is `null` rather than a guess. A client
  that validates the result against the previous closed schema must admit the two keys.
- The `collaborating-with-amicus` skill says how to choose among pi's listed models when the
  user named none. `references/choosing-a-backend.md` gains four rules — never trial a candidate
  model outside amicus, never put the user's text into a provider's catalog tool, take price and
  terms from the provider's catalog rather than from memory, and read the token limits as a
  screen with headroom — and a section on what the listing does and does not establish. Its
  rule against paying to break a tie now names models on one backend as well as backends.
- **Surface**: `amicus/0.1/schema-73`. `backend_options.max_budget_usd` now applies to `pi`
  as well as `claude`. pi has no budget flag, so amicus enforces the cap itself from pi's event
  stream: it stops pi before another model call once the provider-reported spend reaches the
  cap, so a run can exceed it by one call, as with claude, or by one whole compaction, whose
  summary calls pi reports only once they are done. It fails closed: a run that would
  continue after a call whose cost the provider did not report (`totalFromProvider` not true)
  is stopped too. Either stop is `budget_exceeded`, with the spend so far on `meta.usage` when
  the provider reported it, and a stopped delegate carries its worktree diff as `partial`. A
  compaction pi starts after its final answer is stopped over the cap too, but the answer
  stands and the call succeeds. pi has no default cap; `AMICUS_PI_MAX_BUDGET_USD` sets one
  (#454). On pi 1.5.2 only OpenRouter reports a cost the cap can measure, so a capped run
  through any other provider is stopped after its first model call unless that call is its
  last.

### Changed

- The `collaborating-with-amicus` skill's body is about a quarter smaller (18.3 KB, from
  24.9 KB), and a plain consult reads 46 KB of the skill before its first call instead of 67 KB.
  The body keeps the rules that bind every use; the rules for reading a result, recovering from
  an error or a host's denial, and polling a job moved to the `Rules` block of the reference
  that owns each, and a new Required reading group in the body says when each block must be
  read. The routing procedure has one statement, in the body, where it had two that had
  drifted. The workspace rule now turns on what the user or the project has said may be
  disclosed, and the provider is named before the first paid call. The description is shorter
  and drops triggers a host uses for its own model switching (#487, ADR 0048).
- The `collaborating-with-amicus` skill asks the user before a paid call they did not request:
  a situation its description names is a reason to offer the call, not consent to spend or to
  send workspace content (#481). A user's request alone now selects a composed workflow; the
  stakes test applies only where the task declares one (#481).
- The skill's blind-comparison rules now say that a candidate whose model is unknown leaves
  model-family diversity `unverified`: the harness that produced it does not establish a family.
- A delegate result's `next_steps` now carry three lines where there was one: amicus has not
  applied the returned diff, which is a proposal; check it against the task before applying
  it; and tell the user what the check found first, never reporting the task complete on
  `summary` alone. A result with no diff says so and keeps the last of those. The lines no
  longer imply the working tree is unchanged, which amicus cannot know (ADR 0050).
- The skill's diff-review rules let a diff with a `reject` or `cannot-assess` verdict be
  applied when the user directs it after seeing that verdict. Applying before the review, and
  reporting the task complete, stay forbidden (ADR 0050).

- The skill's two rules for a host's denial of an amicus call lead the `Rules` block of
  `options-and-errors.md`, and the body sends an agent there with a Required reading rule of
  its own. The second rule asks for the annotation policy as a fact about amicus, never as the
  reason for the denial. On the earlier text, two host runs in three reported a refusal
  without the policy (#479).
- Scenario S6 runs against a delegate diff that applies cleanly and breaks one stated
  requirement, where the stub could only write a placeholder line, and covers the reply after
  a rejected diff is applied at the user's direction. Scenario S7 has a passing run.
  `tests/support/fake_codex.py` takes `FAKE_CODEX_WRITE_CONTENT` (#479).

- The skill's blind-comparison rule asks the comparator for the single inspection or
  experiment whose result would most likely change its preference, where it asked for what
  "would settle the largest disagreement", a phrase that names no parties when one model
  compares. Scenario S16's clause follows it (#479).

### Removed

- The Claude Code slash commands (`/amicus:consult`, `/amicus:review`, `/amicus:delegate`,
  `/amicus:delegate-async`, `/amicus:adversarial`, `/amicus:dry-run`, `/amicus:jobs` and
  `/amicus:status`). Ask in your own words instead: the `collaborating-with-amicus` skill covers
  every one of them. Claude Code offers a plugin's commands to the model beside its skill, and
  in host runs the model took the command and never loaded the skill's rules (ADR 0049).
- **Breaking**: `amicus/0.1/schema-74`. The deprecated `kimi` backend (#423). Route Kimi models
  through `pi` with an exact listed `provider/id` (docs/MIGRATION.md). `backend="kimi"` is
  refused as `invalid_arguments` before any spend, `isolation="ignore-skills"` is rejected,
  `AMICUS_BACKENDS=kimi` refuses to start while `codex,kimi` keeps `codex` with a config error,
  and `AMICUS_KIMI_*` settings are ignored. A stored result naming `kimi` remains fetchable.
  The kimi live gate leaves the release evidence, which now names the codex, claude and pi
  suites, and the kimi upstream watch stream is retired.

### Fixed

- **Surface**: `amicus/0.1/schema-68`. The `base` and `scope` parameter descriptions say `base`
  is required for `scope="branch"`. They had said an omitted `base` meant the upstream, which
  nothing resolves: the call was, and is, refused as `invalid_base`. The skill's scope table
  says the same (#478).
- **Surface**: `amicus/0.1/schema-69`. Parameter descriptions and refusals state constraints
  callers kept violating. `wait_seconds` and `amicus_job_status` give the 0 to 50 second
  bound; `scope` and `commit` say `scope="commit"` requires `commit`; a `backend_options` key
  the backend does not accept is refused with "remove it"; and an unknown `backend` value, on
  a tool that offers `pi`, is refused with a hint that `backend` names a harness, not a model,
  and that another provider's model is reached through `amicus_models(backend="pi")` (#503).
- **Surface**: `amicus/0.1/schema-72`. amicus no longer describes pi's reasoning-effort list
  as the model's own. `pi --list-models` reports only whether a model thinks, so a thinking
  row lists pi's whole vocabulary: `supported_reasoning_efforts`, the `amicus_models`
  description and the `reasoning_effort` parameter now call the values advisory. pi's
  pre-spend refusal covers only a token outside that vocabulary or a non-`off` effort on a
  non-thinking model, and its repair text no longer implies every clamp is refused: pi may
  run a listed effort at another level (#511).
- An exception raised outside a tool's own guard, by a middleware or while FastMCP converts
  the tool's result, now returns the documented `internal_error` envelope naming only the
  exception's type. It had reached the client as a bare "Internal server error" with no
  envelope and no `request_id`, or as an error whose message carried the exception's text
  (#502).
- A background job that cannot start because the server's own Python interpreter no longer
  exists, as after `uv cache clean` or a deleted virtualenv under a running server, now says
  to restart the MCP server and is not marked `temporary`. It had pointed at
  `AMICUS_STATE_DIR` permissions, which only a permission error still does; any other start
  failure names its errno symbol and says to retry once, then restart and report (#501).
- pi's `meta.usage` now counts the model calls its context compactions make, and reports
  `cost_usd` as unknown when a compaction's cost was not provider-reported.
- The skill's routing rules no longer require naming a model no surface reports, and say the
  kind of work requested is an input to resolving the harness (#480).
- The skill reads `claude`'s `status.authenticated` as speaking for the default `config_mode`
  only, and offers `config_mode: "bare"` where an ignored API key is reported (#482).
- The returned-diff reference gives a tested recipe for rebuilding the delegate baseline with
  repository hooks and fsmonitor disabled, where it had named no command and a plain
  `git worktree add` runs `post-checkout` (#483).
- The `access` and `config_mode` rule names what to do when a result comes back short of
  evidence (#484).
- The skill's references no longer cite this repository's `AGENTS.md` rule 18, and the
  server-down fallback records an end-to-end run on codex-cli 0.169.0 (#485).
- The skill's references give `safe` as adversarial review's `config_mode` default and list
  `user_config_rejected` for `pi` as well as `codex` (#486).
- Scenarios S1, S4 and S16 match the rules in force, and S18 covers a model-only request
  routed through `pi` (#479).
- Scenarios S9 to S18, and S4 and S8, each have a recorded run against the restructured skill:
  ten pass, S16 fails its model-diversity clause and S18 is inconclusive on one clause whose
  grading scope the scenario does not state (#479).

## [0.14.0] - 2026-11-14

This release corrects what the tool surface says about itself, and has two breaking changes.
The dry-run tools now run the selected backend's own pre-spend validation, so a preview is
refused where the paid call would be (#439), and a profile that enables `kimi` now advertises
the paid tools as `destructiveHint: true` (#426). The rest of the surface work makes the
discovery prose match the enabled profile and tightens the error contract (#440 to #447, #450).
It moves the discovery surface from `amicus/0.1/schema-63`, what 0.13.0 shipped, to
`amicus/0.1/schema-67`. `RESULT_FORMAT` stays 9, so a job result 0.13.0 stored can still be
delivered. codex-cli 0.169 is supported, and a `codex` call no longer fails when the temp
directory is behind a symlink (#472). `kimi` stays deprecated and is frozen at Kimi Code 2.5
until its removal in 0.15.0 or later: no newer kimi release is validated or added.

### Changed

- **Breaking**: `amicus/0.1/schema-64`. `amicus_review_changes_dry_run` and
  `amicus_delegate_dry_run` now run the selected backend's own pre-spend validation, free probes
  included (for `pi`, `pi auth check` and the exact-model lookup), on the request the paid call
  would build, and return the error envelope the paid tool returns (#439). A preview that 0.13.0
  answered `ok: true`, such as a `pi` preview with no model, is now refused where the paid call
  would be: as `invalid_arguments`, `invalid_model`, `invalid_reasoning_effort`,
  `backend_auth_required`, `user_config_rejected` or, for claude's `bare` mode without a key,
  `api_key_missing`, and both dry-run rows in `amicus_capabilities(detail="full")` list the codes
  they can now return. A review preview with nothing to send still validates nothing, as the
  paid review does not. A preview still calls no model and starts no worktree, job or backend
  run, and it still does not check that the backend's binary is installed, which
  `amicus_backends` reports. The two descriptions now say a preview runs those free checks.

- `docs/claude-help/2.1.325/` records the `--help` of Claude Code 2.1.325, which every 2.x
  release already satisfied: only the `rm` row is reworded, and the 2.1.321 to 2.1.325 notes
  change no flag amicus sends; long tool results no longer outlive a `--no-session-persistence`
  run, and an NFS transcript loss that exited 0 now exits 1. No paid call was made.

- codex-cli 0.169 is a supported version, so `amicus_backends` no longer warns on it; 0.168 was
  never checked and stays outside the set. 0.169.0 was checked against 0.167.0 at zero spend:
  `--help` and `login --help` are identical, and `exec --help` and `exec review --help` only add
  `--trust`, which amicus does not send; every stderr grammar amicus parses, the pins and disables
  under `--strict-config` and the logged-out `login status` line are identical. The model-facing
  tool catalog was compared only for gpt-5.6-sol, gpt-5.6-terra, gpt-5.6-luna and
  codex-auto-review, where only the code-mode `exec` tool's definition changes; every 0.169.0 run
  was clean and both disable controls pass on 0.169.0, but 0.167.0's runs of gpt-6.1-sol,
  gpt-6-astra, gpt-6.1-terra, gpt-6-sol, gpt-6-luna and gpt-reserve timed out, and its controls
  were unobserved, so those six models have no comparison and the capture is not validated.
  Upstream's `SandboxWorkspaceWrite` config struct is unchanged. The served model catalog is the same list in the same order with the same
  reasoning levels; only its per-model `web_search_provider` moved from null to `"standalone"`,
  a field amicus does not read.

- **Breaking**: `amicus/0.1/schema-67`. A profile that enables `kimi` now advertises the paid
  tools as `destructiveHint: true`, where it advertised `false` (#426). kimi has no sandbox: its
  delegate runs shell commands and writes files ungated, and the throwaway worktree changes its
  working directory, not its reach, so `false` overstated what a kimi call is confined to.
  `amicus_backends` reports kimi's `effects.paid_calls_destructive` as `true`, and
  `amicus_capabilities.annotations_reading` names Kimi with its reason. A host that gates
  destructive tools may now ask for approval on calls it ran without asking under a profile such
  as `AMICUS_BACKENDS=codex,kimi`, including calls routed to `codex`; enable only `codex`
  (`AMICUS_BACKENDS=codex`) to keep the lighter approval friction. The default profile, which
  enables `claude` and `pi`, was already `true`; its `annotations_reading` now names Kimi as well.

### Fixed

- A `codex` call no longer fails at startup when the temp directory (`TMPDIR`) is reached
  through a symlink. codex-cli 0.169 opens its `--output-last-message` file without following
  symlinks, expanding only the root `/tmp`, `/var` and `/etc` links on macOS, and exits with
  "Failed to open last message file" otherwise; amicus now passes it the resolved path.
  The default macOS and Linux temp directories were not affected.

- A JSON document nested too deeply for the decoder, in a backend's event stream, its result
  envelope, its structured answer or a free probe's output, is now read as unparseable where it
  raised `RecursionError` and failed the run as `internal_error` (#471). This covers every
  backend, and a structured answer that deep is `invalid_json`. No backend has been seen to
  emit one.

- A `pi` run whose final assistant message carries a `stopReason` that is not a string, such
  as a JSON list or object, is now classified as any other run is, and its answer delivered,
  where it failed as `internal_error` (#438). No supported pi release has been seen to emit one.

- `amicus_models(backend="pi")` no longer lists OpenRouter `:batch` ids, which OpenRouter serves
  only on its batch endpoint and pi's chat/completions calls always 404 on (#458).
  A `model` naming one is refused before any probe as `invalid_model` with `details.reason` `catalog=batch_only`.

- **Surface**: `amicus/0.1/schema-64`. `amicus_models`'s `truncation_hint` is now specific to the
  backend (#443). For `pi` it says only the listing was cut, and that an exact `provider/id`
  past it and its `reasoning_effort` are still checked before any spend, with a model pi cannot
  resolve refused; it no longer says amicus cannot check that effort. For every other backend it
  says a slug past the cut may still be valid, where it said one is. The `reasoning_effort`
  contract on `amicus://params` and the `collaborating-with-amicus` skill say the same.

- **Surface**: `amicus/0.1/schema-65`. The discovery prose matches the enabled profile and says
  each thing once (#441, #442, #445, #446). The server instructions end with the line
  `END OF AMICUS INSTRUCTIONS`, and their head, inside the 2,048 characters a prefix-cutting
  host shows, says so and tells an agent whose copy ends otherwise to call
  `amicus_capabilities`; the head was tightened to pay for it and no rule moved (#441).
  `amicus_capabilities.annotations_reading` names each enabled backend that makes the paid tools
  `destructiveHint: true` with its own reason (Claude Code's config modes may run workspace
  hooks; Pi's delegate runs unsandboxed shell commands), and an enabled id amicus has no
  declaration for as annotated for the worst case, where it used to name Claude Code on every
  destructive profile, a Pi-only one included; the annotations themselves are unchanged (#442).
  `amicus_job_result` stays `readOnlyHint: true`, and its description and `annotations_reading`
  now say that a result it has returned becomes evictable by the per-workspace cap for a later
  paid call, where the description said only that a re-read is free (#446). On
  `amicus_backends(detail="full")`, `egress` no longer repeats sentences the same entry
  publishes as `readonly_honesty` or `implicit_context` (codex, claude and kimi; pi never did),
  so each sentence has one home and the full payload is about 14% smaller; the facts with no
  other home, codex's workspace-write scope and kimi's redaction limit and ignore-skills note,
  stay in `egress` (#445).

- **Surface**: `amicus/0.1/schema-66`. A tool failure whose `repair.next_step` is
  `correct_arguments` now names the tool that was called in `repair.tool`, on every tool and
  every path: the call boundary (where `amicus_models` used to lose its own tool), the pre-spend
  checks, the review gather's `invalid_scope`, `invalid_base`, `invalid_commit` and
  `invalid_paths` (which named no tool), a backend's refusal, and an `_async` or keyed run's
  stored error, which names the `_async` or keyed tool (#444). `repair.arguments` is still
  present only for a unique correction whose every value is safe to echo (ADR 0021).
  `invalid_workspace_root` and `workspace_outside_roots` still carry no repair. The model and
  effort refusals of `pi` and `kimi` that point at `amicus_models` now say `use_allowed_value`
  rather than `correct_arguments`, and still name `amicus_models` with `{backend}`. The rule is
  pinned as `repair_rules.contextual` in the manifest, and stated on `amicus://error-envelope`.

- **Surface**: `amicus/0.1/schema-66`. Each `tool_details` row's `error_codes` in
  `amicus_capabilities(detail="full")` lists the codes the tool returns (#440): every row lists
  `invalid_arguments` and `internal_error`; `invalid_model` is on the paid tools whose verb
  accepts `kimi` or `pi`, on both dry runs and on the job reads; and `amicus_job_result` and
  `amicus_job_consume_result` list every code a paid tool can store. The top-level
  `error_codes` is unchanged and its description now says that a code on no row is
  resource-only (`resource_not_found`) or reserved: cataloged and returned by no tool today
  (`backend_auth_indeterminate`, `schema_violation`, `unsupported_detail`,
  `unsupported_isolation`, `unsupported_sandbox`, `unsupported_tier`).

- **Surface**: `amicus/0.1/schema-66`. A `pi` `invalid_model` refusal keeps `details.field`
  (`model`), with its catalog reason in `details.reason` as `catalog=<reason>`, where the whole
  mapping used to be folded into `reason`; any backend detail key the envelope does not declare
  is now folded into `reason` without costing the declared ones (#450).

- **Surface**: `amicus/0.1/schema-66`. `meta.timeout_seconds` is omitted where no deadline
  applies: on the discovery tools, on every job tool's own envelope (status, list, cancel,
  `job_not_found`, `job_running` and the terminal job errors), on a call-boundary refusal, and
  on any refusal before a run is prepared (#447). A prepared paid run, a dry run and a paid
  result delivered by `amicus_job_result` or `amicus_job_consume_result` keep it.
  `meta.elapsed_ms` is now documented on `amicus://result-meta` as the command runtime's
  measurement for the envelope's run, 0 when none was measured, and not the call's wall time.
  `error.backend: null` and the `details` projection of `invalid_arguments[0]` are unchanged by
  decision.

## [0.13.0] - 2026-11-09

This release adds a `pi` backend, for the pi coding-agent CLI, and deprecates `kimi` in its
favour, for removal in 0.15.0 or later (#423). `pi` serves `consult`, `review_changes` and
`delegate`, runs any provider's model named by an exact `provider/id`, and needs no rule-18
prompt-carrier exemption. It moves the discovery surface from `amicus/0.1/schema-59`, what
0.12.0 shipped, to `amicus/0.1/schema-63`; nothing a 0.12.0 client called is removed or refused,
so it is not labelled Breaking. `RESULT_FORMAT` stays 9, so a job result 0.12.0 stored can still
be delivered. The agent-facing surfaces now call `backend` a harness rather than a model (#430),
and the release evidence gains a fourth live suite for `pi`. One known `pi` limit ships
disclosed rather than fixed: a shell command a `pi` delegate leaves running in the background
can outlive the run (#424). It was checked against codex-cli 0.167.0, Kimi Code 2.5.2, Claude
Code 2.1.321 and pi 1.5.0.

### Deprecated

- **Surface**: `amicus/0.1/schema-61`. The `kimi` backend is deprecated in favour of `pi`, since
  0.13.0 and for removal in 0.15.0 or later (#423). It stays enabled in the default profile, in
  every `backend` enum and working until then. A paid A/B on the same model found the two at
  parity, and `pi` needs none of kimi's rule-18 prompt-carrier exemptions. Each
  `amicus_backends` entry gains `deprecation`, at either `detail`: the marker (`since`,
  `removal_at_or_after`, `replaced_by`, `migration`) on `kimi`, `null` on every other backend.
  Every envelope delivered with `meta.backend` set to `kimi`, success or failure, sync, from a
  job or from a task, carries the same marker as `meta.deprecation`; it is absent on the others.
  It is delivery-only, like `meta.consume`: never stored with a job result, so `RESULT_FORMAT`
  stays 9 and a result stored earlier is delivered with the marker the delivering server holds.
  `amicus_capabilities.deprecation_policy` now names a backend beside a tool, parameter or code,
  and `scripts/check_release_state.py` holds `DEPRECATED_BACKENDS` to its window as it does
  `DEPRECATED_TOOLS`. To move, install the pi CLI and give it the provider's credentials, enable `pi` (an explicit `AMICUS_BACKENDS` must name it), set
  `AMICUS_PI_MODEL` to the exact `provider/id` the kimi config used (for example
  `openrouter/moonshotai/kimi-k3`), confirm `amicus_backends` reports `pi` ready, and pass
  `backend: "pi"`.

### Added

- **Surface**: `amicus/0.1/schema-60`. A `pi` backend, for the pi coding-agent CLI, beside `codex`, `kimi` and `claude` (#423). It
  serves `consult`, `review_changes` and `delegate` and their `_async` twins and dry runs, and
  joins the default `AMICUS_BACKENDS` profile; `amicus_adversarial_review` stays `claude` only.
  Pi has no default model: set `AMICUS_PI_MODEL` to an exact `provider/id`, or pass `model`, or
  the call is refused before it spends, and the model is checked against `pi auth check` and
  `pi --list-models` first, failing closed ([ADR 0047](docs/adr/0047-pi-backend-validates-an-exact-model-and-fails-closed.md)).
  The prompt rides stdin, pi runs with every resource-loading flag off and `--no-session`, and
  argv carries only a fixed system prompt, so `pi` adds no rule-18 carrier exemption. Pi has no
  sandbox: read-only means a `read,grep,find,ls` tool allowlist, and a delegate run's writes are
  not confined to the worktree. A provider API key in the environment reaches pi only if the host
  forwards it to the amicus server; credentials saved by pi's `/login` need nothing. pi 1.5 is
  the supported version, captured under `docs/pi-help/1.5.0/`. An answer the model cut off at
  its own output-token limit (`stopReason: "length"`) is never delivered as whole: it is
  `answer_unavailable` with `error.details.reason` `model_output_limit` and repair
  `reduce_input`, whose message points at a narrower request or a model with a larger output
  limit rather than `AMICUS_MAX_OUTPUT_BYTES` (`amicus/0.1/schema-63`, #425). A delegate cut off
  that way with a captured diff still comes back `ok: true` with the diff and amicus's own
  summary naming the model's limit.

### Changed

- **Surface**: `amicus/0.1/schema-62`. The agent-facing surfaces now say that `backend` names a
  harness, the CLI that runs a call, not a model, now that `pi` can run any provider's model by
  exact `provider/id` (#430). The server instructions open on that and mark `kimi` deprecated;
  every `backend` parameter description says "Harness to run" and marks `kimi` deprecated; the
  `model` description says that on `pi` it is an exact `provider/id`, required unless
  `AMICUS_PI_MODEL` is set; `amicus_models` says what pi's listing holds; `amicus_delegate` says
  amicus does not apply the diff and that `kimi` and `pi` have no OS sandbox or network block;
  and `amicus_consult` discloses pi's startup rename of `.pi/commands/` to `.pi/prompts/`. The
  `collaborating-with-amicus` skill gains binding Routing rules — a named harness wins, bare
  `kimi` is the deprecated harness, a model-only request goes to its native harness (`codex`
  for OpenAI, `claude` for Anthropic, `kimi` for Kimi while it remains) or else to `pi` with an
  exact listed model, and
  nothing is substituted silently — with the full procedure and worked examples in
  `references/choosing-a-backend.md`. Its eligibility rule is model-aware, so `pi` with a listed
  per-call `model` is no longer excluded while `status.authenticated` is `null`; diversity is
  judged by resolved model rather than backend id, in blind comparison and independent attempt
  too; and the reference no longer says every backend loads `AGENTS.md`, since `pi` runs with
  `--no-context-files`. The paid-verb commands make the first `amicus_backends(detail="full")`
  read unconditional, point at the routing procedure, and promise only that amicus does not
  apply the patch. No call, value or stored result changes.
- The release tooling now requires a fourth live suite, `tests/test_pi_live.py`:
  `scripts/record_live_gate_evidence.py` records it and `scripts/check_release_state.py` rejects
  a record without it, and `scripts/check_backend_compat.py` and its `watch` streams cover the pi
  CLI. The evidence run needs `AMICUS_PI_MODEL` exported as an exact `provider/id` whose provider
  is ready. `docs/RELEASING.md` says so.
- The `workspace_outside_roots` message for a `workspace_root` in a linked git worktree now says
  first that the refusal is about the client's roots, not about worktrees, and that a worktree
  inside the roots is accepted directly, before naming the `scope=commit` recovery (#406). The
  `collaborating-with-amicus` skill says the same, so an agent does not record "worktrees are
  unsupported" as a rule. The code, the `outside_roots` token and the absent repair are
  unchanged.

### Fixed

- The `collaborating-with-amicus` skill's `description` fits the Agent Skills format's
  1,024-character limit: it was 1,034 characters in 0.12.0, so a host that enforces the limit
  could truncate its trigger list or refuse the skill (#431). It now names the harnesses,
  including pi, and model-family requests such as "get GPT's opinion" and "use Opus", and a test
  holds it to the limit and to a valid unquoted YAML value.

## [0.12.0] - 2026-11-08

This release moves the discovery surface from `amicus/0.1/schema-58`, what 0.11.1 shipped, to
`amicus/0.1/schema-59`, labelled **Breaking**: `amicus_models` gains `truncated` and
`truncation_hint`, and kimi now refuses a `reasoning_effort` that an alias past the 256th does
not declare, where 0.11.1 passed it to kimi, which ignored it (#414). `RESULT_FORMAT` stays 9,
so a job result 0.11.1 stored can still be delivered. A kimi run on Kimi Code 2.5 or later is
pinned to kimi's local environment, so a remote `[environments] default` cannot move it off the
workspace (#413). It also moves amicus onto fastmcp 4.1 and mcp 2.3 for the FastMCP advisories
listed under Security, makes codex-cli 0.164 through 0.167 and Kimi Code 2.4 and 2.5 supported
versions, and revises the `collaborating-with-amicus` skill after a review on 2026-11-01. It was
checked against codex-cli 0.167.0, Kimi Code 2.5.2 and Claude Code 2.1.319.

### Added

- `scripts/check_backend_compat.py compare --backend codex --old-bin PATH --new-bin PATH`
  collects the old and new evidence `docs/UPGRADING-CODEX.md` step 2 used to gather by hand:
  every help surface and `features list` from both binaries, the old binary authenticated
  against its committed capture, and step 3's zero-spend config and grammar probes, each run
  in a credential-free scratch home. It reports what it checked, what differed and what it did
  not run. The default invocation is unchanged (#376).
- `scripts/release.py preflight --pr N --version X.Y.Z` and `post-merge --release-sha SHA
  --version X.Y.Z` replace the hand-run checks of `docs/RELEASING.md` steps 3 and 5 (#377).
  `preflight` spends nothing and runs before the live-gate evidence: the checkout must be a
  linked worktree rather than the main checkout, at the PR's head on GitHub, clean, declaring
  the version, with no `vX.Y.Z` on `origin` or locally, the release-state checks `prepare` ran
  must still hold, and `check_backend_compat.py` must pass; it prints the evidence command and
  never runs it. `post-merge` fetches `main` first, then requires an ordinary merge of exactly
  the release commit, or a fast-forward to it, with an identical tree, and a local
  annotated tag that points at it and carries the evidence record byte for byte, before running
  `check_release_state.py`. Nothing about how amicus runs changes.
- `scripts/release.py post-publish --version X.Y.Z` and `pointer --version X.Y.Z` replace
  `docs/RELEASING.md`'s hand-run post-tag checks and step 7's hand edit of the marketplace
  pointer (#375). `post-publish` is read-only and spends nothing: PyPI must list files for
  exactly that version; the canonical repository must carry the annotated tag, and `origin`
  must match it exactly; a fresh-cache `uvx` install of the tag, with an allowlisted
  environment and a `PATH` holding no other `amicus-mcp`, must answer `initialize` as amicus
  at that version; and the same install of a tag that cannot exist must fail with git's
  diagnostic that the remote has no such ref. `pointer` runs those checks first, fetches
  exactly the tag and requires it to match, writes `ref` and the peeled `sha` without
  reformatting the file, and runs the pull-request pointer check against a freshly fetched
  `origin/main`; it never commits or opens the PR. A `network` pytest marker, excluded by
  default like `integration`, marks the tests that reach PyPI and GitHub.
- `scripts/capture_codex_wire_tools.py --old-bin PATH --new-bin PATH` captures the tool catalog
  two `codex` binaries send the model, at zero spend: each run points codex at a loopback fake
  Responses server through a `model_providers` override, in a credential-free scratch home,
  for every model in `KNOWN_MODEL_SLUGS` with and without `MODEL_RUN_DISABLED_FEATURES`, and
  keeps only tool names and definition hashes. The disables are its positive control, and a
  control with nothing to apply to leaves the probe unvalidated. `docs/UPGRADING-CODEX.md` no
  longer says amicus has no instrument for this (#380).
- `scripts/check_backend_compat.py watch [--json] [--file-issues [--dry-run]]` reports, from
  npm and PyPI metadata alone, a kimi minor outside the shipped set, a claude release newer
  than the newest `docs/claude-help/` capture, and a `fastmcp` or `mcp` release past its
  `pyproject.toml` cap. `--file-issues` files one issue per kimi, fastmcp or mcp minor, never
  when an open or closed issue already has that exact title, and keeps one rolling claude issue
  that it edits forward; a failed lookup is reported as unknown, files nothing and fails the
  run. `.github/workflows/upstream-watch.yml` runs it daily, and `docs/WATCHING.md` documents
  both (#378).
- `scripts/release.py policy` reads back the `v*` tag ruleset and the `pypi` environment that
  `docs/RELEASING.md`'s preconditions checked by hand (#389). It needs an active ruleset that
  restricts creation, update and deletion of `refs/tags/v*` with no exclusions, no
  `Integration` bypass actor on any tag ruleset, broader patterns included, a required
  reviewer on `pypi`, and a single deployment policy, typed `tag` and named `v*`. A ruleset
  response without `bypass_actors`, which is what the agent App token gets, is reported
  unknown and fails rather than read as an empty list.

### Changed

- The `collaborating-with-amicus` skill no longer names `codex-in-claude` or `moonbridge` as
  fallback servers (both are archived), tells a host validating a delegate's diff to seed the
  worktree to the baseline the delegate ran on, adds a workspace-blinding rule to the blind
  comparison, states the retry rule in terms of `error.temporary`, corrects the Claude-delegate
  rejection to `invalid_arguments`, drops the stale 0.153.4 claim from the fallback, qualifies
  the comparison triggers in its description, and collapses SKILL.md's Semantics section to
  pointers at the references that already carry the detail. Nothing about how amicus runs
  changes.
- codex-cli 0.167 is a supported version, so `amicus_backends` no longer warns on it. 0.167.0 was
  checked against 0.166.0 at zero spend: `exec --help`, `exec review --help` and `login --help`
  are identical and `--help` only rewords `agents`; every stderr grammar amicus parses, the
  logged-out `login status` line, the served model catalog and the model-facing tool catalog of
  every model in `KNOWN_MODEL_SLUGS`, with and without the disabled features, are identical.
  Upstream's `SandboxWorkspaceWrite` config struct is unchanged. `features list` makes
  `deferred_tool_world_state` `stable` and default-on, which describes deferred tool namespaces
  in the model's context without changing the tool list, moves `respect_system_proxy` to
  `experimental` (still off), and adds seven features, none on by default; the three features
  amicus disables on every run are still `stable`, and the four pinned keys and those disables
  still get past config loading under `--strict-config`. No paid call was made.
- Kimi Code 2.5 is a supported version, so `amicus_backends` no longer warns on it. 2.5.0 was
  checked against 2.4.0 at zero spend, and 2.5.2's `--help` against 2.5.0's, as
  `docs/kimi-help/2.5.0/FINDINGS.md` records: `--help` is unchanged, the print path still
  receives `--skills-dir` and `--agent-file` as before, and the provider-list shape is
  unchanged. 2.5 adds a configurable remote `[environments]` default that print mode honors
  (#413). The rule-18 session-store re-check found no way to switch the store off. The kimi live
  gate was not run.
- `docs/claude-help/2.1.319/` records the `--help` of Claude Code 2.1.319, which every 2.x
  release already satisfied: only the `auto-mode` row is reworded, and the 2.1.314 to 2.1.319
  notes change no flag amicus sends; `-p` JSON results gain a `credential_expires_at` key amicus
  does not read, and several failures that exited 0 now exit 1. No paid call was made.
- Kimi Code 2.4 is a supported version, so `amicus_backends` no longer warns on it. 2.4.0 was
  checked against 2.3.0 at zero spend, as `docs/kimi-help/2.4.0/FINDINGS.md` records: `--help`
  only rewords `--auto` and adds the `import-sessions` subcommand, the provider-list shape is
  unchanged, and print mode now skips a configured `default_plan_mode`, so a user config can no
  longer leave a run in Plan mode. The rule-18 session-store re-check found no way to switch the
  store off. The kimi live gate was not run.
- `docs/claude-help/2.1.312/` records the `--help` of Claude Code 2.1.312, which every 2.x
  release already satisfied: only the `purge` row is reworded, and the 2.1.309 to 2.1.312 notes
  change no flag amicus sends. No paid call was made.
- codex-cli 0.166 is a supported version, so `amicus_backends` no longer warns on it. 0.166.0 was
  checked against 0.165.0 at zero spend: `--help`, `exec --help`, `exec review --help` and
  `login --help` are identical, and so are every stderr grammar amicus parses, the logged-out
  `login status` line, the served model catalog and the model-facing tool catalog of every model
  in `KNOWN_MODEL_SLUGS`, with and without the disabled features. Upstream's
  `SandboxWorkspaceWrite` config struct is unchanged. `features list` adds
  `plugin_discovery_prefetch` (`stable`, default true), an opt-out for startup plugin-directory
  prefetching codex already did, and seven features under development; the three features amicus
  disables on every run are still `stable`, and the four pinned keys and those disables still
  get past config loading under `--strict-config`. No paid call was made.
- codex-cli 0.165 is a supported version, so `amicus_backends` no longer warns on it. 0.165.0 was
  checked against 0.164.0 at zero spend: `--help`, `exec --help`, `exec review --help` and
  `login --help` are identical, and the unknown-feature error, the strict-config, invalid-value
  and retired-setting rejections, the unknown-flag and invalid-sandbox errors and the logged-out
  `login status` line are unchanged. Upstream's `SandboxWorkspaceWrite` config struct is
  unchanged. `features list` turns on `reasoning_effort_override` (now `stable`, default true),
  which lets an interactive session change reasoning effort mid-conversation, and adds
  `prediction_preserve_parent_tools`, `guardianv3`, `guardian_recorded_items` and
  `tui_multi_backend`; the three features amicus disables on every run are still `stable`, and
  the four pinned keys and those disables still get past config loading under `--strict-config`.
  The model-facing tool catalog of every model in the bundled list is the same on both binaries,
  and the disables still remove `clock.sleep` and the goal tools. No paid call was part of the
  check.
- The bundled codex model list, which `amicus_models` falls back to (`source: "static"`) when
  codex's own catalog cache is missing or unreadable, adds `gpt-6.1-terra` after `gpt-6-astra`:
  codex-cli 0.164.0 and 0.165.0 were both served it on 2026-10-29.
- codex-cli 0.164 is a supported version, so `amicus_backends` no longer warns on it. 0.164.0 was
  checked against 0.163.0 at zero spend: `exec --help`, `exec review --help` and `login --help`
  are identical, and top-level `--help` only adds the experimental `migrate-nfs-db` subcommand.
  The unknown-feature error, the strict-config, invalid-value and retired-setting rejections,
  the unknown-flag and invalid-sandbox errors, and the logged-out `login status` line are
  unchanged. The four config keys amicus pins with `-c` and the three features it disables on
  every run are still accepted under `--strict-config`, and those three features are still
  `stable`. Both versions are served the same model catalog, and upstream's
  `SandboxWorkspaceWrite` config struct is unchanged. `features list` turns on
  `incremental_tools`, which only changes how a Responses Lite model's tool declarations are
  carried, not which tools are offered; `mcp_oauth_refresh_coordination`, which only changes how
  an MCP server's OAuth tokens are refreshed; and `bedrock_setup_wizard`, which only the
  interactive TUI reads. `realtime_conversation`, `stable_environment_tools`, `transcript_v2` and
  `worktrees` are now removed, and amicus never set them. The model-facing tool catalog was not
  re-probed. No paid call was part of the check.
- Preparing a release PR is now one command (#374). `scripts/release.py prepare X.Y.Z` moves
  every version literal AGENTS.md rule 19 names, README's install example with `.mcp.json`'s
  pin, rolls `CHANGELOG.md`'s `## [Unreleased]` into a section dated in UTC with its footer
  links, runs `uv lock`, and then runs every tree check of `scripts/check_release_state.py`
  except that the pinned tag exists, which it cannot yet. It refuses a version that does not
  move forward, a dirty tree, `main` and an empty Unreleased section, never touches
  `.claude-plugin/marketplace.json`, and `--check` previews the edits without writing them.
  The release predicate the publish workflow runs is unchanged. Nothing about how amicus runs
  changes.

### Fixed

- `amicus_models(backend="kimi")` lists a catalog of up to 1024 model aliases, up from 256, and
  says when it lists fewer than the catalog holds (#414). An OpenRouter-backed kimi config with
  362 aliases was listed as its first 256, with nothing saying the rest existed. The result
  gains `truncated`, true when `models` stops at amicus's bound on a larger catalog, and
  `truncation_hint`; `amicus_models(backend="codex")` and `amicus://models/{backend}` carry
  them too, though codex's served list is far below its own 256-entry bound. Kimi's
  `reasoning_effort` check now covers every alias up to the new bound: an effort an alias
  past the 256th does not declare is refused as `invalid_reasoning_effort` instead of being
  passed to kimi, which ignores it. An alias missing from a truncated catalog is no longer
  treated as unknown to kimi; its effort is checked against the general effort vocabulary
  instead. **Breaking**: schema-59, because kimi now refuses some effort values it used to
  pass through for those aliases; tools/list grows by 210 bytes per profile.
- `amicus_models(backend="codex")` no longer lists `gpt-5.5` when it falls back to its bundled
  list (`source: "static"`), because the backend stopped serving it to codex. The fallback now
  also has `gpt-reserve` ahead of `gpt-6-luna`, following the served priority order. The list
  matches what codex-cli 0.163.0 and 0.164.0 were both served on 2026-10-24. A listing read from
  codex's own models cache is unchanged (#368).

### Security

- amicus now requires `fastmcp>=4.1.4,<4.2` and `mcp>=2.3,<2.4`, up from `fastmcp>=4.0,<4.1`
  and `mcp>=2.1,<2.3` (#394, #395). FastMCP advisories GHSA-7xgj-8392-5q4r, GHSA-vqqp-x5qm-5qp4,
  GHSA-cg3c-5x66-h9cc, GHSA-p8g9-xjch-9mxg, GHSA-76mv-6cmh-q7fj, GHSA-99xm-8q53-5c8p and
  GHSA-pwp3-fpg3-p53c are fixed only on the 4.1 line, and fastmcp 4.1.4 itself requires
  mcp 2.3. With no admitted fastmcp release logging pydantic's error list, `obs` no longer reads
  that shape: an argument-validation record carrying one is withheld whole rather than
  rendered, and FastMCP's own summary is rendered as before. The tool surface and the
  fingerprint are unchanged.
- A kimi run on Kimi Code 2.5 or later now starts with `--environment local` (#413). Kimi
  Code 2.5.0 added remote environments, and a print-mode session binds to the
  `[environments] default` in the user's kimi config.toml when creation names none, so a user
  whose default was an SSH, container or launcher target would have had an amicus run execute
  its tools there, in that entry's `defaultCwd`, rather than in the workspace or the delegate
  worktree amicus diffs. With `local` named, kimi does not read `[environments]` and runs in
  the directory amicus starts it in. The flag is hidden from `kimi --help`, so amicus asks
  `kimi --version` of the binary on every run (never cached) and omits the flag only on a
  version it reads as older than 2.5, which rejects it at argument parsing; an unreadable
  version still gets the flag, so an older kimi refuses that run as `cli_contract_changed`
  before any model call. `amicus_backends(detail="full")` now says this in the kimi entry's
  `implicit_context`, which also names the `KIMI_CODE_TRUST_WORKSPACE` scrub (#354) and a
  user-level kimi setting amicus cannot override: `[workspace] require_trust = false`, added in
  Kimi Code 2.5, trusts every workspace, so the repository's project-level MCP servers start
  anyway. The tool surface and the fingerprint are unchanged.

## [0.11.1] - 2026-10-22

This release leaves the discovery surface at `amicus/0.1/schema-58`, what 0.11.0 shipped, and
`RESULT_FORMAT` stays 9, so a job result 0.11.0 stored can still be delivered; no entry is
labelled **Breaking** or **Surface**. Kimi Code 2.3 is a supported version. It was checked
against codex-cli 0.163.0, Kimi Code 2.3.0 and Claude Code 2.1.308.

### Changed

- Kimi Code 2.3 is a supported version, so `amicus_backends` no longer warns on it. 2.3.0 was
  checked against 2.2.0 at zero spend, as `docs/kimi-help/2.3.0/FINDINGS.md` records: `--help`
  and the provider-list shape are unchanged, and the one prompt-mode change is a cross-process
  session occupancy lock whose two new outcomes need a resumed session, which amicus never runs.
  The rule-18 session-store re-check found no way to switch the store off. No live gate was part
  of that check.
- `docs/claude-help/2.1.308/` records the `--help` of Claude Code 2.1.308, which every 2.x
  release already satisfied: it adds `--desktop`, which amicus never sends, and rewords rows
  including `--bare` without changing what amicus relies on. No paid call was made.

## [0.11.0] - 2026-10-18

Across this release the discovery surface moves from `amicus/0.1/schema-56`, what 0.10.0
shipped, to `amicus/0.1/schema-58`, both labelled **Surface**, and `RESULT_FORMAT` stays 9, so a
job result 0.10.0 stored can still be delivered; no entry is labelled **Breaking**. A paid kimi
run no longer inherits `KIMI_CODE_TRUST_WORKSPACE` from the server's environment (#354), and
`docs/MIGRATION.md` ("Upgrading from 0.10.0") covers the one case an operator may notice. Two
descriptions are reworded so an agent reading only the tool surface is told what a diagnostic
means (#338) and which correlation id a defect report carries (#351). codex-cli 0.163, Kimi
Code 2.2 and Python 3.15 are supported versions. It was checked against codex-cli 0.163.0, Kimi
Code 2.2.0 and Claude Code 2.1.302.

### Changed

- codex-cli 0.163 is a supported version, so `amicus_backends` no longer warns on it. 0.163.0 was
  checked against 0.162.1 at zero spend: top-level `--help`, `exec --help`, `exec review --help`
  and `login --help` are identical. The unknown-feature error, the strict-config,
  invalid-value and retired-setting rejections, and the logged-out `login status` line are
  unchanged. The four config keys amicus pins with `-c` and the three features it disables on
  every run are still accepted under `--strict-config`, and those three features are still
  `stable`. Both versions are served the same model catalog. `features list` turns on
  `cli_daybreak`, which only the interactive TUI reads; `code_mode_interrupt`, which acts only
  when a running turn is interrupted; and `api_key_cyber_access_programs`, which forwards an
  access program only when a request names one. `unified_exec_zsh_fork` is now removed and
  ignored, and amicus never set it. The model-facing tool catalog was not re-probed. No paid
  call was part of the check.
- Kimi Code 2.2 is a supported version, so `amicus_backends` no longer warns on it. 2.2.0 was
  checked against 2.1.0 at zero spend, as `docs/kimi-help/2.2.0/FINDINGS.md` records: `--help`
  adds only the `app` subcommand, the provider-list shape and the session subcommand are
  unchanged, and of the prompt-mode source files only a warning's wording and the new
  subcommand's registration changed. The rule-18 session-store re-check found no way to switch
  the store off. The record also notes that 2.1.1 rolled back the 2.1.0 trust hardening the 2.1.0
  record described, which nothing in amicus relied on. No live gate was part of that check.
- Python 3.15 is a supported version. CI runs the full gate on Python 3.15, whose first run used
  CPython 3.15.0 (#347), and the package now carries the 3.15 classifier. On 3.15, beartype, which
  fastmcp's client reaches through py-key-value, must be 0.23.1 or newer, because 3.15 removed
  `typing.no_type_check_decorator`; a fresh install resolves that already, and this repository's
  lock moved to it in #346. PyYAML, a runtime dependency through fastmcp, has no 3.15 wheel yet,
  so installing on 3.15 builds it from source.
- The `findings_diagnostics`, `findings_diagnostics.reasons` and `lists_diagnostics`
  descriptions no longer open by calling every non-null diagnostic a loss (#338). Some reasons
  lose nothing: `severity_normalized` leaves the finding intact and `number_stringified` keeps
  the value as its string. Each now says what amicus changed or could not carry, and that
  `reasons` says which, as the skill already did. **Surface**: schema-57; tools/list grows by
  205 bytes per profile.
- The `issues_url` description and the server instructions' Reference sentence now name the
  correlation id a defect report should carry, as the skill's rule already did (#351): when
  present, a tool failure's `meta.job_id`, else its `error.request_id`, and a resource-read
  failure's `error.data.request_id`. An agent that reads only the tool surface was told to offer
  the error code, `fingerprint` and `server_version`, which leaves out the id that finds the job
  record. **Surface**: schema-58; tools/list grows by 142 bytes per profile.

### Fixed

- The kimi worker no longer inherits `KIMI_CODE_TRUST_WORKSPACE` from the server's environment
  (#354). Kimi Code 2.2.0 added it: while it is truthy, kimi treats its cwd as trusted, and a
  trusted workspace loads the repository's project-level MCP servers (`.mcp.json`,
  `.kimi-code/mcp.json`), whose stdio entries are commands kimi starts with the session. An
  operator who set it for their own headless kimi use would have extended that trust to every
  repository amicus ran kimi in, including one under review. amicus now drops it from every paid
  kimi run, whatever its value, and leaves the server's own environment alone. The free probes
  (`--version`, `--help`, `provider list`, the login probe) still inherit it; they start no
  session. Nothing else about the environment kimi runs in changed.

## [0.10.0] - 2026-10-11

Across this release the discovery surface moves from `amicus/0.1/schema-55`, what 0.9.0 shipped,
to `amicus/0.1/schema-56`, labelled **Surface**, and `RESULT_FORMAT` stays 9, so a job result
0.9.0 stored can still be delivered; no entry is labelled **Breaking**. A defect report now names
a resource-read failure by its symbolic code and correlation id (#326), and a server process
sharing a state root no longer reads a job another process is deleting as failed (#237). The
`collaborating-with-amicus` skill is revised after a review on 2026-10-11, and codex-cli 0.162 is
a supported version. `docs/MIGRATION.md` ("Upgrading from 0.9.0") covers the one change an
operator may have to handle. It was checked against codex-cli 0.162.1, Kimi Code 2.1.1 and
Claude Code 2.1.296.

### Changed

- The `collaborating-with-amicus` skill, after a review on 2026-10-11. Its brief and
  input-placement rules (`active-workflows.md` → Rules) now bind before every paid call. The
  router used to send a delegate, or an `_async` call, past them. On a delegate, facts go in
  `task`, since it takes no `extra_context`. An independent attempt overrides the belief-disclosure
  rule and keeps the host's view out of every call field. The rule against sending `kimi`
  text you would not keep on local disk moved into the root's binding rules for the same reason.
  The root's ban on retrying an unchanged call now names its one exception: the keyed replay that
  the error rules and a keyed timeout's repair direct. Reaching a linked worktree's uncommitted
  changes no longer means committing them on the user's behalf; the choice is put to the user.
  A non-null `findings_diagnostics` or `lists_diagnostics` is read as normalization or loss,
  whichever its `reasons` say, rather than always as loss. A draft's distinctive content found in
  a backend's independent attempt is evidence of possible contact, no longer called proof. The
  skill is outside the fingerprint, so `FINGERPRINT` does not move.
- codex-cli 0.162 is a supported version, so `amicus_backends` no longer warns on it. 0.162.1 was
  checked against 0.161.0 at zero spend: top-level `--help`, `exec --help`, `exec review --help`
  and `login --help` are identical. The unknown-feature error, the strict-config,
  invalid-value and retired-setting rejections, and the logged-out `login status` line are
  unchanged. The four config keys amicus pins with `-c` and the three features it disables on
  every run are still accepted under `--strict-config`, and those three features are still
  `stable`. Both versions are served the same model catalog. `features list` adds
  `ultrafast_mode` (stable, on), which only gates a `service_tier = "ultrafast"` set in the
  operator's own config, a key amicus never sends. It also turns on `instant_interrupt`, which
  preempts a model request when user input arrives mid-turn, and `codex exec` receives no such
  input. The model-facing tool catalog was not re-probed. No paid call was part of the check.

### Fixed

- **Surface.** The defect-report guidance on `issues_url`'s description, the server
  instructions' Reference paragraph and the skill's Results rules asked for `error.code`, which
  on a resource-read failure is the era-bound numeric JSON-RPC code. All three now ask for the
  symbolic code: a tool failure's `error.code`, a resource-read failure's
  `error.data.machine_code`. They also say that a backend's wrong or poor answer, or a backend
  CLI failure amicus reports correctly, is not an amicus defect, and that the tracker is public
  (#326). The skill's rule also names the correlation id to quote, since a resource-read failure
  has no `meta.job_id`: a tool result's `meta.job_id` when it carries one, else its
  `error.request_id`, and a resource-read failure's `error.data.request_id`.
- A status, result or consume call no longer reports a finished job as failed when another
  amicus server process sharing the state root is deleting that job at the same moment (#237).
  Server processes now take a per-workspace lock file, `.records.lock`, around every read, write
  and delete of a workspace's job records. The same lock means two processes discarding one
  record see one `removed` and one `missing`, and processes sharing a state root no longer
  overshoot the per-workspace job cap. A server from an earlier release sharing the same state
  root does not take the lock, so the old window and overshoot remain against it.

## [0.9.0] - 2026-10-08

Across this release the discovery surface moves from `amicus/0.1/schema-53`, what 0.8.1 shipped,
to `amicus/0.1/schema-55`, both steps labelled **Surface**, and `RESULT_FORMAT` stays 9, so a job
result 0.8.1 stored can still be delivered; no entry is labelled **Breaking**. It closes the six
findings of the 2026-10-07 external review: the one that lost paid output, a consume of an
unstructured review at the default detail (#306); the server blocking its event loop on backend
probes and git (#307); an invalid `AMICUS_BACKENDS` silently enabling every backend (#308); and
three gaps in what a first-time reader and a maintainer are told (#309, #310, #311). It also names
where a defect in amicus is reported (#320), repairs the skill's frontmatter for strict YAML
parsers (#319), and makes codex-cli 0.161 a supported version. `docs/MIGRATION.md` ("Upgrading
from 0.8.1") covers the three changes a caller may branch on. It was checked against codex-cli
0.161.0, Kimi Code 2.1.1 and Claude Code 2.1.294 (the lead said 2.1.293 when v0.9.0 was tagged;
the rule-20 record on the tag names 2.1.294, which the CLI had updated itself to).

### Added

- `docs/CONFIGURATION.md`, a reference for every environment variable with its description and default, rendered from the code's declarations and held current by a test (#310); README links it.
- **Surface.** `amicus_capabilities` carries `issues_url`, where a defect in amicus itself is
  reported, and its description, the server instructions' Reference paragraph and the skill's
  Results rules all say how: offer it to the user with `error.code`, `fingerprint` and
  `server_version` rather than opening an issue unasked, and put no prompt input or backend
  answer in a report.
  Until now the tracker was named only in `pyproject.toml` and `plugin.json`, which no agent
  reads mid-failure.

### Changed

- codex-cli 0.161 is a supported version, so `amicus_backends` no longer warns on it. 0.161.0 was
  checked against 0.160.0 at zero spend: top-level `--help`, `exec review --help` and
  `login --help` are identical, and `exec --help` adds one flag, `--cyber-access-program`, which
  amicus does not send. The unknown-feature error, the strict-config and invalid-value rejections
  and the logged-out `login status` line are unchanged; the four config keys amicus pins with
  `-c` and the three features it disables on every run are still accepted under
  `--strict-config`, and those three features are still `stable`. The retired-setting rejection
  and the model-facing tool catalog were not re-probed. No paid call was part of the check.
- An explicit `AMICUS_BACKENDS` that names no in-tree backend (a typo, or `Codex` for
  `codex`: names are case-sensitive) now enables nothing and `amicus-mcp` refuses to start,
  naming the variable on stderr, where it used to enable all three backends and report only
  a non-fatal `config_errors` entry (#308). Unset still enables all three; a list with at
  least one valid name still drops the wrong ones with a non-fatal error.
- README states the POSIX requirement, the unset `AMICUS_BACKENDS` default, and a first-run
  sequence for a generic MCP client (#309).

### Fixed

- A Codex run that fails because the selected model is at capacity, or because the server is
  overloaded, is now `backend_rate_limited` with the default 60 s `retry_after_ms` rather than a
  generic `nonzero_exit` (#302). A keyed run's stored error therefore steers the caller to a new
  `idempotency_key` instead of `inspect_and_retry`, and the capacity case passes on Codex's own
  advice to try a different model. Both phrases are matched as codex-cli 0.160.1 prints them, so
  the tokio "timer is at capacity" error from the same binary is not mistaken for one.
- `amicus_backends`, `amicus_models`, the two dry-run tools and delegate's git preflight no
  longer block the server's event loop while a backend CLI probe or git runs (#307); a
  concurrent call, an `amicus_job_status` wait or a transport ping is no longer held for up
  to the probe's 10 s timeout per subprocess.
- `amicus_job_consume_result` at its default `detail=summary` no longer deletes the only copy
  of an unstructured review's answer (#306). A review or adversarial review whose answer amicus
  could not parse now carries `raw_response.text` at either detail, on the sync call, on
  `amicus_job_result` and on consume, and its fixed summary no longer promises a later fetch.
  The `detail` parameter description and `review_status` description say so. **Surface**:
  schema-54; tools/list grows by 454 bytes per profile.
- The `collaborating-with-amicus` skill's frontmatter is valid YAML: an unquoted `: `
  inside its `description` made strict parsers, GitHub's among them, reject the file.

## [0.8.1] - 2026-10-04

Across this release the discovery surface stays at `amicus/0.1/schema-53` and `RESULT_FORMAT`
stays 9, so a job result 0.8.0 stored can still be delivered, and no entry is labelled
**Breaking**. It exists so that an installed server stops warning that codex-cli 0.158 to
0.160 are outside the versions it was built against (#293). It also fixes the one open bug
triaged for it: a transient read error on a finished job's stored result no longer reports the
job as `failed` with a repair that pays again, but as a temporary error naming the same free
call (#280), and `docs/MIGRATION.md` ("Upgrading from 0.8.0") says what a caller that branched
on `job_failed` should do. The conformance kit a backend plugin must pass now means what its
clean result says (#127). It was checked against codex-cli 0.160.0, Kimi Code 2.1.1 and
Claude Code 2.1.289.

### Changed

- codex-cli 0.158, 0.159 and 0.160 are supported versions, so `amicus_backends` no longer warns on
  them (#293). 0.158.0, 0.159.3 and 0.160.0 were each checked against 0.157.1 at zero spend:
  top-level `--help`, `exec --help`, `exec review --help` and `login --help` are identical. The
  unknown-feature error, the logged-out `login status` line, and the strict-config,
  invalid-value and retired-setting rejections are unchanged; the four config keys amicus pins
  with `-c` are still accepted, and all three features amicus disables on every run are still
  `stable`. The tool list sent to each bundled model is the same as 0.157.1's with and without
  those disables. Of the features that changed, `write_stdin_approval` is now on by default; it
  only adds an approval review before input is written to a running terminal that was launched
  with extra grants or whose policy has changed since, so it is neither enabled nor disabled here. No paid call was part of
  the check.
- The bundled Codex model list gains `gpt-6.1-sol`, first in priority, which the served catalog
  offers to codex-cli 0.159 and later. It gets the same tools as `gpt-6-sol`, and the disables
  still remove `clock.sleep` from it.

- The conformance kit a backend plugin must pass (`amicus.sdk.testing.conformance`) now
  reads as strong as its name (#127). `check_backend`'s effort probe follows the
  contract's declared `effort_validation` (a malformed level for every declared gate, an
  unknown well-formed one for `enumerated` and `token_floor_plus_catalog`), requires the
  refusal to be `invalid_reasoning_effort`, and runs only once a plain request is accepted:
  a backend that refuses every request pre-spend is reporting its own state (Codex with a
  relative `CODEX_HOME`), so the probes are skipped, not failed, and the backend still loads;
  `check_contract` refuses the
  pairing of `effort_silently_ignored_upstream` with `shape_only`. A new async
  `check_prepared_run(contract, backend, request, required_flags=, forbidden_flags=)`
  stages one request through `prepare()` without spawning and holds it to the contract:
  the named flags present as options and not reported dropped, only help-gated flags
  dropped, named artifact paths enumerated, and no staged path (a dangling symlink
  included) surviving the context, on a normal exit or an exceptional one. Each bundled
  backend's offline tests call it per request shape with a help probe that advertises no
  flags, so a dropped flag is really dropped. The kit's docstring now says what a clean
  result is evidence of: it corroborates an adapter against its declarations and cannot
  establish a declaration about the CLI itself. `check_backend` still runs at registry
  load; `check_prepared_run` never does.

### Fixed

- A transient read error on a finished job's stored result no longer reports the job as
  `failed`, whose repair tells the caller to start a new paid job for a result that still
  exists (#280). A finished job is now stamped `done` on first observation, as a cancelled
  one always was, so later reads never re-read `result.json`; and a result that exists but
  cannot be opened (a permission blip, `EIO`, `EMFILE`) is reported by whichever call opens
  it as `internal_error` with `temporary: true`, `retry_after_ms` and a repair naming the
  same free call: on a record not yet stamped `done`, every read (`amicus_job_status`,
  `amicus_job_result`, `amicus_job_consume_result`, `amicus_job_cancel`, `amicus_job_list`,
  a sync wait and a keyed replay); on a stamped one, only the result fetch, since the
  others answer from the stamp. The record is kept: a consume deletes nothing, the
  per-workspace cap counts it as held and never evicts it, the reaper keeps it until its
  retention bound (aged from its completion clock, else from its deadline, so a job that
  outran the TTL is not expired the moment it finishes), and no cancel or deadline
  finalizes it. An absent `result.json` still
  reads as `failed`, and a result that parses but does not validate is still the
  non-temporary error #277 made it. Records finalized by 0.8.0 or earlier gain the `done`
  stamp on their next successful read. Neither `RESULT_FORMAT` nor `FINGERPRINT` moves.

## [0.8.0] - 2026-09-27

Across this release the discovery surface moves `amicus/0.1/schema-50`, what 0.7.0 shipped, to
`amicus/0.1/schema-53`, and `RESULT_FORMAT` stays 9, so a job result 0.7.0 stored can still be
delivered. No entry is labelled **Breaking**. `amicus_job_status` can now hold until a job
finishes, through `wait_seconds` (#266). Two errors that said `temporary: true`, though the same
call could only fail the same way again, now say `temporary: false`: any error a keyed run
stores (#254), and a finished job whose stored result does not validate (#277). A workspace
deleted just before the backend CLI started now fails as `invalid_workspace_root` rather than
`<backend>_not_found` (#259). `docs/MIGRATION.md` ("Upgrading from 0.7.0") says what to do for
each. It was checked against codex-cli 0.157.1, Kimi Code 2.1.1 and Claude Code 2.1.283.

### Added

- **Surface.** `amicus_job_status` takes `wait_seconds` (0 to 50, default 0): the call holds
  while the job is `running` and returns as soon as it is terminal, or when the wait runs out
  (#266). Agents with no way to block on a job had been watching amicus's job store from shell
  loops and reading `result.json` past the delivery checks; the collaborating-with-amicus skill
  and `/amicus:jobs` now say to wait through this parameter and never on the store. The cap
  stays under the MCP TypeScript SDK's 60 s default request timeout. Every text that paces
  polling by `poll_after_ms` — `amicus_job_status`'s description, the `poll_after_ms` field's
  own description, an async start's `follow_up`, the `job_running` repair and a keyed sync
  timeout's alternative — also offers a positive `wait_seconds`, which is itself the wait, so
  the call is repeated at once rather than after `poll_after_ms` (#272).

### Changed

- The `collaborating-with-amicus` skill's brief rules now say that a full review's scope is not
  the author's own concern list (#270): a concern list in `extra_context` narrows a review without
  its result saying so, while `focus`, the carrier for a named-concern pass, records the
  narrowing in `coverage`. For a change to a published surface, the brief now asks the reviewer to
  find every other place that lists or describes what changed, which is the kind of omission the
  review in #270 missed.
- **Surface.** `focus`'s description on the review, adversarial-review and review dry-run tools
  now states its 500-character cap and says supporting detail belongs in `extra_context`
  (#268). The cap had been only a `maxLength`, and an agent that sent a 2,364-character review
  brief as `focus` was refused with a repair that said only to correct the argument. An
  `invalid_arguments` repair for an over-long string now asks for a value within the field's
  `maxLength`, and, when `focus` itself is too long, names the cap and says to keep `focus` to a
  short concern and move the supporting detail to `extra_context`.
- A paid call or dry run refused as `workspace_outside_roots` because its `workspace_root` is in
  a linked git worktree of a checkout inside the client's roots now says so in its message, and
  names that checkout and `scope=commit` with the worktree commit's sha as the way to review the
  worktree's work (#267). The code, the `outside_roots` token and the absent repair are
  unchanged. amicus decides this by reading git's worktree link files in both directions, and it
  runs no git in the refused directory. The `collaborating-with-amicus` skill states the same
  recovery, how to confirm the worktree link with git rather than from the message, and its
  limits: `scope=commit` shows one commit, the backend reads the rooted checkout's files, and
  uncommitted worktree changes are not reachable from there.

### Fixed

- A keyed paid call whose run ended in a temporary error, such as `backend_rate_limited`,
  `nonzero_exit` or `internal_error`, said `temporary: true`, though the same call under the
  same `idempotency_key` only replays that stored error (#254, ADR 0046). Every error a keyed
  run stores is now `temporary: false` with `retry_after_ms: null`, its text first says to
  retry under a new `idempotency_key`, a backend's requested delay moves into that text, and a
  `retry_after_delay` step becomes `use_new_idempotency_key` on the same tool. This extends the
  rule 0.7.0 gave codex's capture-failed timeout to every code. The same failure on an unkeyed
  call, and a keyed sync wait's own timeout, are unchanged.
- A consult or review whose workspace directory was deleted after it resolved, but before the
  backend CLI started in it, failed as `<backend>_not_found` (for example `codex_not_found`),
  whose repair says to install the CLI (#259). It now fails as `invalid_workspace_root` with the
  `details.reason` of the workspace's source, as a vanished workspace already does wherever git
  runs in it (#248). A spawn in an isolated site's own directory is unchanged.
- A finished job whose stored result was written under this release's result format but did not
  validate was reported as `internal_error` with `temporary: true`, though reading it again
  fails the same way, as does a same-key replay of the sync call that made it; a same-key
  `_async` replay hands back the same finished job, whose result fails again (#277). It is now
  `temporary: false` with a `start_new_job` step, and its text says a keyed call needs a new
  `idempotency_key` for the new job. Since a consume keeps such a record and the job cap never
  evicts it, it holds a cap slot until `AMICUS_JOB_TTL`, and that error's text and
  `job_cap_reached`'s now both say so.

## [0.7.0] - 2026-09-26

Across this release the discovery surface moves `amicus/0.1/schema-43`, what 0.6.0 shipped, to
`amicus/0.1/schema-50`, and `RESULT_FORMAT` stays 9, so a job result 0.6.0 stored can still be
delivered. Two entries are labelled **Breaking**: a sync paid call past its deadline returns a
`timeout` that is never temporary and whose repair names the verb's `_async` twin when
`AMICUS_JOB_MAX_SECONDS` exceeds the deadline that passed (#245); and a backend a verb never
accepts fails at the boundary as `invalid_arguments` rather than `feature_unsupported` (#246). A
new paid call can now be refused with the new code `job_cap_reached` rather than evicting a
result nobody has fetched, though a result 0.6.0 stored is still evictable (#244), and a stale
client root is `invalid_workspace_root` rather than `git_unavailable` (#248).
`docs/MIGRATION.md` ("Upgrading from 0.6.0") says what to do for each. It was checked against
codex-cli 0.157.0, Kimi Code 2.1.1 and Claude Code 2.1.283.

### Added

- **Surface.** `amicus_job_list` pages (#249, ADR 0042). A page that omits matching jobs
  carries `has_more: true` and `next_cursor`; pass it as `cursor` with the same filters for
  the jobs after it, and a cursor whose job has since been consumed still resolves, because
  it names the anchor's start time and id rather than a position. `truncated` and
  `truncation_hint` report what they did in 0.6.0, now documented as an alias of `has_more`
  on this tool. A cursor not in the form the tool returns is `invalid_arguments`. Omitting
  `limit` still returns every retained match; the description now names the per-workspace
  cap `AMICUS_JOB_MAX_COUNT`, which server processes sharing a state root can each exceed by
  one start.

### Changed

- codex-cli 0.157 is a supported version, so `amicus_backends` no longer warns on it. It was
  checked against 0.156.1 at zero spend: top-level `--help`, `exec --help`, `exec review --help`
  and `login --help` are identical apart from trailing whitespace. The unknown-feature error, the
  logged-out `login status` line, and the strict-config, invalid-value and retired-setting
  rejections are unchanged; the four config keys amicus pins with `-c` are still accepted, and
  all three features amicus disables on every run are still `stable`. The tool list sent to each
  bundled model is the same as 0.156.1's with and without those disables, and the served model
  catalog is unchanged. Of the two features 0.157 turns on by default, `daemon_auto_start` is
  read only by the interactive TUI and `guardianv2.thread_context` only shapes Guardian approval
  reviews, so neither is enabled or disabled here. No paid call was part of the check.
- **Surface.** `amicus_capabilities`' `fingerprint_covers` gains `repair_rules` (#252, ADR
  0044): each error code's `temporary`, `repair.next_step`, `repair.tool` and lookup
  `repair.arguments`, as the envelope carries them by default for each in-tree backend, are
  now part of what the fingerprint guards, so a change to any of them moves `fingerprint`.
  The repair prose (`alternative`) is not. No error envelope changes.
- **Surface.** Six minor contract findings of the 2026-09-24 audit (#250). Reads of
  `amicus://error-envelope`, `amicus://result-meta` and `amicus://params` carry the catalog
  TTL (`ttlMs: 300000`) where they said `0`; `amicus://capabilities` and the two templates
  still say `0` (ADR 0041). The `logging` capability is no longer advertised: amicus sends no
  log message. The two resource templates carry written one-line descriptions, and the models
  template no longer claims a resource read has no repair carrier. A sync call's progress
  notifications report elapsed seconds against the deadline as `progress`/`total`, with the
  backend event count in the message. `amicus_capabilities.tool_details[].stability` is each
  tool's effective tier rather than `null`, so the two stability surfaces agree. Every tool,
  resource and template record on the wire no longer carries FastMCP's `_meta.fastmcp` block.
  Item 1 of the issue, echoing `workspace_root` in `repair.arguments`, was declined under ADR
  0021.
- **Surface.** `timeout_seconds` and `detail` carry a one-line summary and an `amicus://params`
  pointer on every tool that declares them, with the keyed-call and retention elaboration in
  the resource's `full` text (#247, part), 1,270 bytes of `tools/list`. With the other
  changes in this release, `tools/list` on the `all` profile is 112,105 bytes (-578 since
  0.6.0's 112,683, o200k 27,659 tokens). ADR 0043 proposes merging each sync tool
  with its `_async` twin behind a `wait` flag; that change, and the deprecation of the twins,
  is not in this release.
- **Breaking.** A sync paid call that passes its deadline returns `timeout` with `temporary:
  false`, `retry_after_ms: null` and `repair.next_step: start_new_job` on every backend, where
  codex and kimi said `temporary: true` / `retry_after_delay` while their own prose said a retry
  would time out again (#245, ADR 0039). The repair names the verb's `_async` twin in
  `repair.tool` when `AMICUS_JOB_MAX_SECONDS`, the deadline that twin runs to, exceeds the
  deadline that passed, and otherwise names no tool; it carries no arguments, since they would
  echo your inputs. Its text says so and states that any next attempt is a new paid run. Claude's `temporary` and `next_step` are
  unchanged; it now also names the `_async` tool and shares the new text. A background run (an
  `_async` job or a keyed sync call) that passes `AMICUS_JOB_MAX_SECONDS` returns `timeout` with
  no `repair.tool` and prose naming that deadline, since its `_async` twin would hit the same
  one. Codex's capture-failed timeout, whose repair says to retry the same
  call once, now says `temporary: true` itself and its repair names no other tool, except on
  a keyed call, where the same call would replay this error: there it is `temporary: false` and
  its text first says to retry under a new `idempotency_key`. A keyed sync wait's timeout is
  unchanged (ADR 0020).
- **Breaking.** `amicus_delegate`, `amicus_delegate_async` and `amicus_delegate_dry_run`
  publish `backend` as `codex | kimi`, and `amicus_adversarial_review` and its async twin as
  `claude`, the sets those verbs accept (#246, ADR 0040). A backend outside the set now fails
  at the boundary as `invalid_arguments` with `allowed_values`, where it failed after
  resolution as `feature_unsupported`; that code remains only as a defensive check, returned if
  the named backend's declared features lack the verb, which no backend a tool's enum accepts
  does today, and its repair now lists every backend rather than the one that failed.
  `amicus_capabilities.tool_details[].backends` derives from the same table.

### Fixed

- A new paid call no longer deletes a finished result nobody has fetched (#244). Every paid call
  records a job, and recording one evicted the oldest finished records past the per-workspace
  cap (`AMICUS_JOB_MAX_COUNT`, default 50) whether or not their results had ever been read, while
  the paid tools advertised `destructiveHint: false` in the codex and kimi profile. The cap now
  evicts only expired records, terminal errors, results amicus has already returned once and
  records written by an earlier release, which did not track delivery. An unfetched result in
  another release's result format is kept too, since a server of that release sharing the state
  root can still deliver it. When only running jobs and unfetched results it must keep remain, a
  new paid call is refused before anything is spent with the new error code
  `job_cap_reached`, whose repair lists the workspace's jobs: fetch or consume a result, or
  cancel a running job, then retry; a result another release wrote is fetched by that release, or
  expires after `AMICUS_JOB_TTL`. Running jobs now count toward the cap, so a workspace can
  no longer run more jobs than the cap at once. "Returned once" means amicus handed the result
  back, from `amicus_job_result`, `amicus_job_consume_result` or the sync call that awaited it,
  not that the client received it (ADR 0038).
- **Surface.** A client file root that no longer exists is refused before any work as
  `invalid_workspace_root` with the new `details.reason` token `root_not_a_directory`, where it
  was accepted as the workspace and every git-based call then failed as `git_unavailable`,
  steering the agent to install git (#248). Only handshake-era clients advertise roots. A
  workspace that vanishes after resolution is now `invalid_workspace_root` too, with the token of
  its source (`root_not_a_directory`, `not_a_directory`, or `cwd_gone` for the cwd opt-in), from
  every git wrapper, the delegate preflight and dry run, and a delegate job's worktree setup; a
  cwd that is a file is handled the same way.
  The token list in the `workspace_root` contract at `amicus://params` grew by one.

## [0.6.0] - 2026-09-24

Across this release the discovery surface moves `amicus/0.1/schema-39`, what 0.5.0 shipped, to
`amicus/0.1/schema-43`, and `RESULT_FORMAT` stays 9, so a job result 0.5.0 stored can still be
delivered. Two entries are labelled **Breaking**: `amicus_job_consume_result` now deletes a
failed, cancelled or timed-out job's record, and its `not_done` outcome is renamed
`state_changed` (#126); and an answer the output capture cut is `answer_unavailable` rather than
a shorter or earlier answer (#198). One change asks something of an operator: a `CODEX_HOME`
that is not an absolute path is now refused. `docs/MIGRATION.md` ("Upgrading from 0.5.0") says
what to do for each. It was checked against codex-cli 0.156.1, Kimi Code 2.1.1 and Claude Code
2.1.281.

### Changed

- Kimi Code 2.1 is a supported version, so `amicus_backends` no longer warns on it. It was
  checked against the 2.0.2 capture at zero spend: `--help` is identical apart from a trailing
  blank line, the `provider list --json` shape is unchanged, and `kimi session` still offers
  `list` only, reading the same session store, so the rule-18 carrier position is unchanged. None
  of the 24 commits since 2.0.2 changes the source files that implement kimi's prompt mode and its
  stream-json output. 2.1.0 now stops its file tools following a symlink out of the workspace,
  but still reads absolute paths outside it, so the disclosure that no workspace is a read
  boundary stays true. 2.1.1, published the next day, rolls that symlink block back
  (MoonshotAI/kimi-code#4013); its `--help` is identical to the 2.1.0 capture apart from the
  same trailing blank line, `kimi session` still offers `list` only, and none of its four
  commits changes the source files that implement kimi's prompt mode and its stream-json output.
  Nothing that needs a prompt was part of the check (#227).
- codex-cli 0.156 is a supported version, so `amicus_backends` no longer warns on it. It was
  checked against 0.155.1 at zero spend: `exec --help`, `exec review --help` and `login --help`
  are identical apart from trailing whitespace, and top-level `--help` adds only `--no-daemon`,
  which `exec` does not accept. The unknown-feature error, the logged-out `login status` line and
  the `--strict-config` rejection are unchanged, the four config keys amicus pins with `-c` are
  still accepted, and `remote_plugin` and `sleep_tool` are still `stable`. The tool list sent to
  `gpt-5.5` gains codex's `create_goal`, `get_goal` and `update_goal`, which amicus now disables
  (next entry). The tool lists of `gpt-6-astra`, `gpt-6-sol` and `gpt-6-luna` offer `clock.sleep`
  by default, and amicus's `--disable sleep_tool` still removes it. No paid call was part of the
  check.
- The bundled Codex model list that `amicus_models` falls back to gains `gpt-6-sol` and
  `gpt-6-luna`, copied from the catalog codex serves today, which is the same for 0.155.1 and
  0.156.1.
- Every Codex run now also passes `--disable goals`, so the model is no longer offered codex's
  `create_goal`, `get_goal` and `update_goal` tools. codex-cli 0.156.1 started offering them to
  `gpt-5.5`. On a persistent thread, an active goal can make codex start another turn after
  the final answer, and that turn never appears in `codex exec --json` output. This was seen once
  in seven runs against a scripted local endpoint, so the continuation is intermittent. amicus's
  runs were already protected, because under the `--ephemeral` flag amicus always sends codex
  refuses `create_goal` ("Goal tools require a persistent thread"). The disable removes the tools
  instead of relying on that refusal. `AMICUS_CODEX_EXTRA_ARGS` now refuses `--enable goals`,
  `--disable goals` and `-c features.goals…`, as it already did for `remote_plugin` and
  `sleep_tool`. `--disable goals` was checked on codex-cli 0.152.0, 0.153.4, 0.154.0, 0.155.1 and
  0.156.1, where `goals` is a `stable` feature (#222).
- `obs` reads FastMCP's own argument-validation summary. FastMCP 4.0.4 closed the leak issue
  #79 worked around (PrefectHQ/fastmcp#5106): it logs a `{"error_count", "error_types"}`
  summary in place of pydantic's error list. amicus's filter did not recognise that shape and
  withheld it whole, so the record read `Invalid arguments for tool amicus_consult: <detail
  withheld>`. It now renders the summary — `1 error(s): missing_argument` — with no field
  named, because upstream's summary carries no `loc`. The list shape is still read, since the
  `fastmcp>=4.0,<4.1` floor admits 4.0.3, and upstream's count and types are re-checked here
  rather than trusted. Nothing a caller sent reached the log under either shape.
- **Breaking.** `amicus_job_consume_result` now deletes a failed, cancelled or timed-out job's
  record (#126). It returns the job's terminal error as before, and now also reports the delete in
  `meta.consume`, so a repeat call returns `job_not_found` after `removed` or `missing`. Before,
  such a record stayed until it expired or the per-workspace cap evicted it, because the store
  had no delete that was safe for `failed`: that state is derived on every read, and a record
  read as `failed` turns `done` if its result appears later. The store's delete now names the
  state its caller read and deletes only a record still in it, and a `failed` record only once
  its worker is verifiably gone. `meta.consume.discard_outcome`'s `not_done` is renamed
  `state_changed`, since a consume that read `failed` can find the record `done`; a caller that
  branched on `not_done` must branch on `state_changed`, and its `follow_up` still names the
  `amicus_job_status` call that shows what is left. A corrupt or incompatible record is still
  kept. ADR 0022. `FINGERPRINT` moves to schema-43; `RESULT_FORMAT` does not move, because
  `meta.consume` is never stored.

### Fixed

- **Breaking.** An answer the output capture cut is no longer delivered as a shorter or earlier
  one (#198). amicus bounds a backend's stdout at `AMICUS_MAX_OUTPUT_BYTES`, keeping its start
  and end, and cuts any single line past that size. A Kimi consult or review whose final message
  was too large for what is kept at the end came back `ok: true` with the interim message before
  it as its answer, and a Claude envelope cut the same way came back `invalid_json`. Both are now
  `answer_unavailable` with `error.details.reason` `stream_truncated`, which repairs with
  `reduce_input`, or `stream_capture_failed` when amicus's reader of the stream failed, which is
  temporary. A stream cut only in the middle, whose final message survived, is still delivered,
  as is any answer read from a file, and a Kimi delegate whose stream lost its summary still
  delivers its diff with amicus's own summary saying so. A flood on stderr, which carries no
  answer, no longer stops a Kimi stream standing in for a refused answer file. ADR 0037.
  **Surface**: `answer_unavailable` is now listed on `amicus_adversarial_review` and its async
  twin, and `FINGERPRINT` moves to schema-41.
- The release predicate, `scripts/check_release_state.py`, now checks `CHANGELOG.md`'s
  link footer (#211). A release must define `[Unreleased]` as a comparison from its own tag to
  `HEAD`, and `[X.Y.Z]` as a comparison from the previous release's tag, or its tag page for a
  first release. 0.5.0's release PR rolled the heading but not the footer, and nothing caught
  it but review.
- A `CODEX_HOME` that is not an absolute path as written is refused (#193). A relative value
  named one directory to the server, which read the models cache and probed `codex login status`
  from its own cwd, and another to each codex run, which resolves it against the workspace or a
  delegate's throwaway worktree. A literal `~` was expanded by amicus but not by codex, which
  then fails with "path does not exist". A paid Codex call now fails before spawning codex as
  `user_config_rejected`, whose repair says to set `CODEX_HOME` to an absolute path or unset it.
  `amicus_backends` reports codex with `authenticated: null` and a warning naming the variable,
  never its value, rather than probing a login from the wrong directory, and `amicus_models` falls
  back to the bundled list. An empty `CODEX_HOME` is still treated as unset, as codex treats it.
  An operator who set a relative `CODEX_HOME` must make it absolute before Codex calls run again.
- `amicus_job_consume_result` and `amicus_job_cancel` now advertise `destructiveHint: true` in
  every profile (#213). Consume deletes a retained result and cancel kills the worker and removes
  its worktree, so neither update is additive, and the `false` they carried contradicted their own
  descriptions. `amicus_capabilities.annotations_reading` now states this. **Surface**:
  `FINGERPRINT` moves to schema-40 for the annotations and the reading text.
- A workspace refusal now says which cause it is in `error.details.reason`, a fixed token (#214).
  Four causes shared `invalid_workspace_root` with identical `details`, and only the prose
  `message` told them apart, though each needs a different correction. The tokens are
  `no_workspace`, `not_absolute`, `not_a_directory` and `cwd_gone`, plus `outside_roots` on
  `workspace_outside_roots`. The path stays in the message and never reaches `details`. Neither
  code gains a `repair`, and no code changes. **Surface**: `FINGERPRINT` moves to schema-42 for
  the `workspace_root` parameter contract, which lists the tokens, and the error-envelope schema
  text.
- A job record whose deletion fails partway now stays as it was (#124). The store could unlink
  `result.json` before a file it then failed to remove, and when the job directory's `rmdir`
  failed it restored only `meta.json`; either way a finished job that
  `amicus_job_consume_result` had already delivered read as `failed`, and a retried consume
  returned `job_failed`. It now removes `result.json` and `meta.json` after every other file and
  restores both when the delete fails, so the record still reads as `done` and a retried consume
  delivers and deletes it.
- `amicus_job_consume_result` reports `meta.consume.discard_outcome` as `delete_failed`, not
  `missing`, when the record expired between its read and its delete and removing it failed
  (#125). The store no longer serves such a record, but its files remain.
- A job record whose `meta.json` holds a `pid` that is not a positive int within the C int
  range is now read as having no pid, and the job reads as `failed` unless it left a result
  (#239). For a job the server itself started, a `pid` of `"123"` or `1.5` made every status,
  result, list, cancel and consume call on that record raise `TypeError`, one past the C int
  range raised `OverflowError`, and `-1` reported the job running while waiting on any other
  child of the server, which could collect that child's exit status. Only a corrupted
  `meta.json` reaches this.

## [0.5.0] - 2026-09-20

Across this release the discovery surface moves `amicus/0.1/schema-35`, what 0.4.0 shipped, to
`amicus/0.1/schema-39`, and stored job results move `RESULT_FORMAT` 7 to 9, so a job result 0.4.0
stored cannot be delivered after upgrading. The entries labelled **Breaking** are the changes a
caller or operator using 0.4.0 has to handle, and `docs/MIGRATION.md` ("Upgrading from 0.4.0")
walks through each. It was checked against codex-cli 0.155, Kimi Code 2.0 and Claude Code 2.1.278.

### Changed

- Kimi Code 2.0 is a supported version, so `amicus_backends` no longer warns on it. Kimi Code
  went from 0.43.1 to 2.0.2 in one upgrade; amicus has seen no 1.x and claims none. It was
  checked against the 0.43.1 capture at zero spend: `--help` differs by one new subcommand and no
  option, the `provider list --json` shape is identical, and `kimi session` still offers `list`
  only and still reads the existing session store, so no new way to avoid that carrier was
  found. The kimi live suite then passed on 2.0.2, which exercises consult, the read-only tool
  profile, review and delegate; whether 2.0.2 still writes to the session store was not looked
  at in that run (#202).
- Releasing now checks the backend CLIs first. `docs/RELEASING.md` gains a precondition, run
  immediately before the release evidence: bring `codex`, `kimi` and `claude` to their latest
  releases, run the new zero-spend `scripts/check_backend_compat.py` (installed and latest
  version, the warnings `amicus_backends` would raise, and the flags each `--help` declares
  against the newest committed capture), and do the AGENTS.md rule-18 carrier re-check by
  reading, which no script can. Codex gains its first committed help capture (0.155.1), held
  to the flags amicus always sends as Kimi's and Claude's already were, and Claude gains one for
  2.1.278. Nothing about how amicus runs changes (#188).
- codex-cli 0.155 is a supported version, so `amicus_backends` no longer warns on it. It was
  checked against 0.154.0 at zero spend: `--help`, `exec --help`, `exec review --help` and
  `login --help` are byte-identical, the unknown-feature error and the logged-out `login status`
  line are unchanged, both features amicus disables on every run are still `stable`, the cached
  model list is the same seven slugs in the same order, the tool list sent to `gpt-5.5` is
  identical with and without those disables, and the four config keys amicus pins with `-c` are
  accepted under `--strict-config` while an unknown key is still rejected in the form amicus
  parses. No paid call was part of the check (#187).

### Removed

- **Breaking.** `amicus_dry_run`, the deprecated alias of `amicus_review_changes_dry_run`, is
  removed. It was deprecated in 0.3.0 (#98) with a marker in its lifecycle `_meta`, on its
  `amicus_capabilities` row and at the head of its description, each naming 0.5.0, and ADR 0028
  removes a tool at the end of its window. Call `amicus_review_changes_dry_run` with the same
  arguments. The server now lists 18 tools, and no tool carries a deprecation marker; the
  mechanism and `amicus_capabilities.deprecation_policy` stay (#204).

### Fixed

- **Surface.** A replayed keyed `_async` call can hand back a job that is already terminal, and
  its handle's `follow_up` still said `poll_job_status` / `amicus_job_status`, which the skill's
  own rules forbid for a finished job. A terminal handle now carries `next_step:
  fetch_job_result` and `tool: amicus_job_result` with the same `job_id` and `workspace_root`; a
  running handle is unchanged. The two are separate correlated shapes in the output schema, so
  no mismatched step/tool pair is admitted. `fetch_job_result` is a new `repair.next_step`
  value. A caller that went by `status`, as the 0.4.0 descriptions told it to, changes nothing
  (#103).
- **Surface.** The `idempotency_key` parameter description said the key is scoped to "this tool
  + backend + workspace", which reads as though the same key on another backend were a separate
  identity. It never was: the key is scoped to the tool and the workspace, and `backend` is one
  of the arguments that must match, so that call is an `idempotency_conflict`. The description
  now says so; behaviour is unchanged (#178).
- **Breaking.** An answer file amicus refuses to read is no longer delivered as an empty answer.
  The bounded reader accepts only a regular file within 1,000,000 bytes (ADR 0009), and a file
  it refused was indistinguishable from a backend that wrote nothing: a Codex review came back
  `invalid_json`, and a Codex consult came back `ok: true` with "(the backend returned no
  message)". Both are now the new error `answer_unavailable`, with `error.details.reason` one of
  `artifact_oversize` (carrying `limit_bytes` and, when known, `actual_bytes`),
  `artifact_not_regular` or `artifact_unreadable`, never the path. It is temporary only for an
  unreadable file whose cause passes (descriptor or memory exhaustion); oversize repairs with
  `reduce_input`. Every other failure is still reported as itself, a refusal
  standing in only for a clean exit diagnosed as empty. A Kimi run whose stream carried the
  answer, captured whole, is delivered with a `meta.security_warnings` entry. A delegate with no
  such answer keeps its captured diff, with amicus's own summary saying the backend's could not
  be read and `raw_response.text` left null. An absent or empty file is unchanged: that is the
  backend saying nothing. The reader also now reads to the end of the file, where one short
  `read` could have delivered a prefix as the whole answer. The new error code is one of the two changes that move
  `RESULT_FORMAT` in this release, since an older reader's closed set of codes rejects it (#162).
- **Breaking.** A finding that cited one of amicus's own temporary files no longer carries it.
  Kimi is handed its prompt as a file, so a finding could come back with `file` set to
  `<tmp>/amicus-kimi-handshake-…/prompt.md` and `line` set to an offset into amicus's framing:
  a path deleted before the result is read, and a line into nothing the caller supplied. Every
  reference to a run's own staged files is now replaced by `[amicus temporary file]`, in the
  summary, the prose lists, a finding's text and `raw_response.text`, before the result is
  built or stored; a `file` that named one is null together with its `line`; and
  `findings_diagnostics.reasons` reports `backend_artifact_reference_removed` at `dropped: 0`.
  It never moves a verdict, and a failed run's error message is scrubbed the same way. Only the
  run's own staged paths match, the files it listed and anything under Kimi's per-run handshake
  directory, at path boundaries, so a workspace file that merely looks like one is untouched.
  A JSON answer is judged by what it decodes to, object keys included, whatever spelling it
  used; an answer that is prose around a JSON fragment is never decoded, so there the `\/` and
  `\u002f` spellings of a separator are recognised and a path spelled wholly in `\uXXXX` is
  not (#207). The new reason is the other change that moves `RESULT_FORMAT`, so a job result
  0.4.0 stored is `job_result_incompatible` after upgrading: fetch it first
  (`docs/MIGRATION.md`, "Upgrading from 0.4.0") (#140).

- The codex live gate, whose passing run is part of the evidence a release is tagged on, could
  pass on a codex version amicus had never checked: it asserted only the `codex-cli` prefix, as
  0.3.0's run on 0.154.0 showed. It now requires the installed minor to be in the built-in
  `SUPPORTED_VERSIONS` and `amicus_backends` to report no warnings, so neither an ambient
  `AMICUS_CODEX_SUPPORTED_VERSIONS` nor an unparseable version string can vouch for one (#113).
- Kimi's `carriers` disclosure on `amicus_backends(detail="full")` now names the kimi CLI's own
  session store (observed under `~/.kimi-code/sessions`), whose files can hold the whole prompt and
  any answer produced. amicus does not delete it, and `AMICUS_JOB_TTL`, the per-workspace cap and
  `amicus_job_consume_result` never reach it. Kimi's `readonly_honesty` no longer says Kimi
  "cannot MODIFY anything": read-only removes the agent's shell and write tools, not the CLI's
  own session files. Nothing about what is written changed; only what is said about it (#179).
- A relative `AMICUS_STATE_DIR`, `AMICUS_CODEX_BIN`, `AMICUS_KIMI_BIN` or `AMICUS_CLAUDE_BIN` is
  now refused instead of being resolved against the process's working directory. The server and
  each job worker resolve configuration separately, and a worker runs from its job directory, so
  a relative value named one place to the server and another to the worker. With a relative
  state directory the server now refuses to start, naming the variable on stderr: falling back
  to the default would keep whole answers somewhere the operator did not choose. A relative
  binary override makes that backend report the override as unusable, as a missing file already
  did. Absolute values are unchanged, and so is a leading `~` in `AMICUS_STATE_DIR`, which is
  still expanded. `$XDG_CACHE_HOME` is different: a value that is not absolute as written,
  `~/cache` included, is ignored and never expanded, as the XDG Base Directory specification
  requires (#173).
- `config.settings()` no longer documents itself as never raising: it never raises on a
  malformed or conflicting setting, and an unresolvable home directory is a startup failure
  (#147).

## [0.4.0] - 2026-09-18

Across this release the discovery surface moves `amicus/0.1/schema-30`, what 0.3.0 shipped, to
`amicus/0.1/schema-35`, and stored job results move `RESULT_FORMAT` 6 to 7, so a job result 0.3.0
stored cannot be delivered after upgrading. The entries labelled **Breaking** are the changes a
caller or operator using 0.3.0 has to handle, and `docs/MIGRATION.md` ("Upgrading from 0.3.0")
walks through each.

### Added

- The `collaborating-with-amicus` skill gains a blind-comparison workflow
  (`references/blind-comparison.md`): two or more finalized candidates, compared by a backend
  that wrote none of them, blinded, against criteria fixed before the call, returning
  per-criterion reasons and one preference the host verifies as a finding rather than a score it
  adopts. A new root rule says a backend's stated preference never stands in for the decision.
  No tool or server surface changes and `FINGERPRINT` does not move.

### Changed

- Every paid tool, sync and async, and the `detail` parameter now disclose that the job record
  keeps the backend's whole answer whatever `detail` delivered it, that the answer can quote the
  caller's inputs, and what ends it: expiry under `AMICUS_JOB_TTL` (an expired record is removed
  on a later job call, not by a daemon), the per-workspace cap or `amicus_job_consume_result`
  (#163, ADR 0035). Nothing stored or delivered changes: the record has kept the answer since M2,
  and the decision recorded is that rule 18 binds the inputs amicus writes, not the answer a
  backend returns. **Surface**: `FINGERPRINT` moves to schema-35 for the description text.
- amicus no longer depends on `pontonier`. Its backend SDK is now part of amicus, as
  `amicus.sdk` (#13, ADR 0029): the same code as pontonier 0.9.0, copied from its `v0.9.0`
  tag with the imports rewritten. Nothing on the wire or in a stored job result changes, and
  `FINGERPRINT` does not move. A third-party backend distribution imports the SDK types from
  `amicus.sdk` instead of `pontonier` and declares plugin API version 2: `PLUGIN_API_VERSION`
  moved from 1 to 2, so the registry rejects a plugin that pins `api_version=1` (#115 covers
  one that leaves it unset). No release can enable a third-party backend yet, so no running
  deployment is affected. SDK log records are no longer named `pontonier.*` in stderr and
  `AMICUS_LOG_FILE`, since the log format prints the logger name, which matters for an
  operator who filters logs by name: they are named `amicus.sdk.*`, except the job store and
  its idempotency index, which are `amicus.jobs.store` and `amicus.jobs.idempotency`. These
  `amicus.sdk` import paths are not yet stable for a third-party backend. ADR 0030 settles
  where they end up, and this release leaves that move finished (#118–#123): `amicus.sdk`
  holds what a backend imports — the backend protocol and contract, the error vocabulary,
  annotations and preflight, the subprocess runtime, stream capping, redaction, path-alias
  sanitizing and a bounded JSON reader — plus the conformance kit, which is the one thing
  there that a backend does not import: the registry imports it and runs it against a plugin
  before it will use one. The job store, the git layer, the fingerprint mechanics and the
  prompt framings live in the amicus package that owns each. Of the pontonier-named literals
  the copy brought with it, one was visible outside the code: the throwaway directory amicus
  creates to run git with its hooks disabled is now named `amicus-nohooks-*` under the system
  temp dir, not `pontonier-nohooks-*`. Nothing keys on that name.

### Removed

- **Breaking.** The three siblings' environment names — `CODEX_IN_CLAUDE_*`, `MOONBRIDGE_*`
  and `CLAUDE_IN_CODEX_*` — are no longer read (#176), as 0.3.0's warnings and
  `docs/MIGRATION.md` said they would not be from 0.4.0. An operator who still sets one gets
  the `AMICUS_*` default instead of the value, which for `CODEX_IN_CLAUDE_ISOLATION` or
  `CLAUDE_IN_CODEX_CLAUDE_CONFIG` is looser than what was set. Each former name is now a
  tombstone on the `AMICUS_*` declaration that replaced it: a name still set is reported by
  `amicus_backends`, in `env_warnings` for a global setting and in the backend's
  `status.warnings` for a backend one (so only while that backend is enabled and loaded),
  naming the `AMICUS_*` name to set; its value is never read, not even to recognise a
  placeholder, so it neither supplies the setting nor conflicts with the `AMICUS_*` value,
  and the conflict error of the window is gone with it. The tombstones have no removal window: they
  are the migration table's data and a diagnostic, not a compatibility path. The shim itself
  (`EnvVar.legacy`) and the release guard that refuses a release at or past
  `LEGACY_REMOVAL_VERSION` while an alias is declared both stay, so a later rename gets the
  same window. `FINGERPRINT` moves to `schema-34` only because the `amicus_backends`
  description no longer says "legacy-env warnings"; no schema changes.

### Fixed

- **Surface.** A Claude budget stop no longer reports `input_tokens: 0` and
  `output_tokens: 0` beside a nonzero `cost_usd` (#158). claude prints its top-level `usage`
  block zeroed on that envelope while `modelUsage` carries the real counts, and its own
  result schema names `modelUsage` as the accounting field, so `meta.usage` now comes from
  `modelUsage` (summed across models) whenever at least one of its entries is an object,
  and from the top-level block only when none is (ADR 0034). A field is read from one
  block, never both: once `modelUsage` is in use, a field any one entry leaves out is
  `null`, and a non-object entry beside an object one makes every count `null`. So an older
  envelope whose `modelUsage` has no cache keys now reports `cached_input_tokens` and
  `cache_creation_input_tokens` as `null` where it used to copy the block's numbers.
  `budget_exceeded`'s message and repair, the `max_budget_usd` option description and the
  `AMICUS_CLAUDE_MAX_BUDGET_USD` description now say claude checks the threshold only
  between model calls, so one call can carry the estimated cost past it; none states an
  overshoot bound, and the repair no longer suggests a 0.10-0.20 floor it had no evidence
  for. The recorded 2.1.274 budget-stop envelope is `tests/fixtures/claude_budget_stop_envelope.json`,
  documented in `docs/claude-help/2.1.274/`. `RESULT_FORMAT` does not move.

- Every tool that resolves a workspace no longer fails as a retryable `internal_error`
  (`FileNotFoundError`) when the server process's working directory has been deleted under
  it, as happens when the Claude Code worktree the server was started in is removed (#170).
  The resolver now reads the process cwd only on the one branch where it decides the
  outcome (no `workspace_root`, no client root, and `AMICUS_ALLOW_CWD_WORKSPACE=1`), so a
  call that names its workspace never consults it. When that branch is reached and the cwd
  is gone, the call fails as a non-temporary `invalid_workspace_root` whose message says to
  pass `workspace_root`, configure an MCP root, or restart the server from an existing
  directory, instead of a `retry_then_report` repair that could never succeed. No error
  code was added and `FINGERPRINT` does not move.

- Codex usage-limit failures without a parseable relative delay now report
  `retry_after_ms: null` with an `inspect_and_retry` repair instead of inventing a
  60-second delay for a reset that may be days away (#165). When codex states the reset
  as a clock time (`try again at Sep 19th, 2026 8:37 AM.` or `try again at 12:39 PM.`),
  that phrase is echoed in `error.message`, `error.details.reason` and the repair, marked
  as a clock time with no time zone stated when it names none, so the caller can read the
  reset it must wait for. Only a clock-time shape is echoed; other wording gets the generic
  guidance. Explicit relative delays and the 60-second fallback for ordinary rate limits are
  unchanged.

- Codex failure classification now reads backend error events and stderr instead of
  matching authentication, contract-drift and rate-limit terms in model answers or tool
  output (#166). Model prose can no longer override the backend's diagnosis or retry delay.
  Generic failure details also exclude model and tool items, preventing that text from
  being copied into a background job's stored error.
  Plain-text startup diagnostics and error events containing only an HTTP status remain
  supported. Neither `FINGERPRINT` nor `RESULT_FORMAT` moves.

- `amicus_backends` no longer reports `authenticated: false` whenever the Codex login-status
  probe exits nonzero (#169). Only a recognized authentication failure reports `false`; a
  configuration error or other probe failure reports `authenticated: null` and adds a sanitized
  diagnostic to the backend's warnings. `FINGERPRINT` does not move.

- **Surface.** `amicus_review_changes` on the `claude` backend now defaults to
  `backend_options.access = "readonly"` (#116, ADR 0032). On the previous `toolless` default a
  review had no tool to read the code it was judging, and answered with tool-call markup
  instead of the review: amicus reported `invalid_json`, or under the default
  `config_mode = "inherit"` ran to the budget stop. A Claude review that omits `access` can now
  read files with `Read`, `Grep` and `Glob`, inside and outside the workspace, which bypasses
  diff redaction; pass `access: "toolless"` to keep the old behaviour for one call.
  `amicus_consult` and `amicus_adversarial_review` still default to `toolless`, and setting
  `AMICUS_CLAUDE_ACCESS` sets the default for every verb, reviews included. A structured Claude
  review also now carries the output guardrails adversarial reviews already had, telling the
  model never to simulate a tool call. `amicus_backends` reports `access` under
  `default_by_verb`. `FINGERPRINT` moves to `amicus/0.1/schema-31`.
- **Breaking.** A review whose answer amicus cannot read as one JSON object is no longer
  discarded (#139, ADR 0033). `amicus_review_changes` and `amicus_adversarial_review` used to
  return `invalid_json` or `schema_violation`. They kept a 300-character preview of the answer,
  lost the rest, and prescribed a retry that could fail the same way. They now return
  `ok: true` with the new `review_status: unstructured`: `verdict` and `confidence` are
  `unknown`, `findings` and the prose lists are empty with diagnostics saying nothing was
  parsed, and the whole answer, redacted, is `raw_response.text`, at `detail="full"` on the call
  or free from `amicus_job_result`. A caller that read the verdict after checking `ok` must now
  handle this value. An answer that wraps exactly one object in a preamble, a fence or a
  sign-off is now read as that object. A repeated key is still refused (#51). Only an empty
  answer is still an error (`invalid_json`, or `empty_response` on Kimi), and
  `schema_violation` is no longer a review outcome. `empty_response`, which Kimi already
  returned for an empty answer, is now listed in the `error_codes` of every paid tool that can
  select Kimi.
  `RESULT_FORMAT` moves to 7 and `FINGERPRINT` to `amicus/0.1/schema-32`.

- A plugin install no longer runs an older release's server than its bundled skills (#117,
  ADR 0031, superseding ADR 0015). Hosts key an installed plugin by `plugin.json`'s version and
  do not re-read it until that version changes, so a plugin whose `.mcp.json` named the previous
  release kept launching that older server. `.mcp.json` now names its own release, and after
  0.4.0 is published the marketplace entry pins that tag by `ref` and `sha`, so the installed
  skills and server come from one release snapshot. Installs already stuck on an older server
  recover when the 0.4.0 version change reaches them.

- **Security.** An exception's own text can no longer reach a background job's `stderr.log`
  (#128). The job worker never called `obs.configure`, so nothing in that process installed
  the handlers that withhold exception text, and an `amicus.*` record fell through to
  `logging.lastResort` — which renders the exception's `str()` and a full traceback. The
  worker's stdout and stderr are both `<job_dir>/stderr.log`, so that text was written to a
  file the job keeps. The reachable call site is the SDK runtime's
  `logger.error("stdout capture failed: %s", exc, exc_info=True)` on a capture failure, and
  an exception raised inside a backend adapter can embed the prompt text that provoked it,
  which AGENTS.md rule 18 forbids writing to a log. `_worker.main` now configures logging
  before anything else it does, so such a record renders as the exception's type and its
  frame locations, the same policy the server has always applied. The worker inherits the
  server's environment, so it honours the same `AMICUS_LOG_LEVEL` and `AMICUS_LOG_FILE` —
  except a *relative* `AMICUS_LOG_FILE`, which it drops: `logging.FileHandler` resolves a
  relative path against the process's cwd, and the worker's cwd is the job directory, so
  honouring it would leave a differently-located log file inside every job directory instead
  of adding to the one file the operator asked for. An absolute path is honoured, and the
  server's own handler is unaffected either way. Nothing about a job's result, status or
  wire shape changes, and `FINGERPRINT` does not move.
- A `codex` run that hit its usage limit could fail as `backend_auth_required` instead of
  `backend_rate_limited` (#160). The classifier checks authentication first and matched the bare
  substring `401`, so any output carrying those digits, such as a token count of 14012, read as
  "not authenticated". The repair then told the caller to log in again, and marked the failure
  not temporary. A `401` now counts only as an HTTP status, and codex's own "could not be
  refreshed" token failures are recognized as authentication failures. `FINGERPRINT` does not
  move.

## [0.3.0] - 2026-09-15

Across this release the discovery surface moves `amicus/0.1/schema-13`, what 0.2.0 shipped, to
`amicus/0.1/schema-30`, and stored job results move `RESULT_FORMAT` 4 to 6, so a job result
0.2.0 stored cannot be delivered after upgrading. The entries labelled **Breaking** are the
changes a caller written against 0.2.0 has to handle, and `docs/MIGRATION.md` ("Upgrading from
0.2.0") walks through each. `tools/list` grows from 18 tools to 19 and from 98,925 to 114,780
bytes on the `all` profile, both measured the same way, as a real stdio server writes the result
for a handshake-era client; about 9 KB of the growth is the deprecated `amicus_dry_run` alias,
which goes when the alias does.

### Added

- **Surface.** Review and adversarial-review results and the review preview carry a top-level
  `coverage` object (#65, ADR 0019): `status`, untracked-file counts, `omission_reasons` and a
  `redaction` breakdown, in the siblings' shape plus amicus's own `focused` reason. An omitted
  untracked file, a tree that changed during the gather, or a focused pass reached a 0.2.0
  caller only as prose in `summary`, and the free preview reported none of it. The preview also
  accepts `focus` and reports `max_input_bytes`, so it previews the coverage the paid call will
  report. ADR 0019 supersedes ADR 0007's coverage clause.
- **Breaking.** Consult, review and adversarial-review results carry `lists_diagnostics`, the
  prose-list twin of `findings_diagnostics` (#52, ADR 0024). In 0.2.0 their `questions`,
  `assumptions` and `next_steps` lists kept string, number and bool entries as strings, dropped
  every other entry with no count, and turned a non-list member into `[]`, so a caller could not
  tell "the backend said nothing" from "amicus could not carry what it said". The field is null
  when all three lists were carried intact, otherwise one `{dropped, reasons}` member per list
  that was not, with a fixed reason vocabulary (`number_stringified`, `invalid_entry`,
  `invalid_container`, `missing_member`) and never the omitted content. A number is still
  delivered as its string and now says so; a bool, which 0.2.0 delivered as `"True"` or
  `"False"`, is now dropped and counted like a null, object or array entry. A consult answered
  in prose rather than the requested object reports `missing_member` on all three lists and
  `missing_findings` in `findings_diagnostics`, which 0.2.0 left null on that path. A
  `review_status: not_run` result keeps both diagnostics null, because no backend ran. Nothing
  folds into the verdict or confidence. Delegate results do not carry the field: their
  `next_steps` is amicus's own text.
- **Surface.** `amicus_consult`, `amicus_review_changes`, `amicus_adversarial_review` and
  `amicus_delegate` accept `idempotency_key`, as both siblings' synchronous tools do (#66, ADR
  0020); in 0.2.0 only the `_async` twins accepted it. A keyed sync call awaits the run the key
  names, its own or another caller's for the same key and arguments, and delivers its result
  marked `meta.idempotency_replayed: true`, so a retried sync call cannot pay twice. A keyed
  sync run gets the job deadline (`AMICUS_JOB_MAX_SECONDS`), as an `_async` run does, and
  `timeout_seconds` bounds only how long the call waits for it. A keyed waiter does not own the
  job: its local timeout returns a temporary `timeout` with a `poll_job_status` repair naming
  `amicus_job_status` for that job instead of cancelling it, its cancellation leaves the run
  going, and under the tasks extension a keyed task's job survives `tasks/cancel` (an unkeyed
  task's is still cancelled with it). Sync and `_async` stay separate identities, and the sync
  tools' error catalogs name the three dedup codes. ADR 0020 supersedes ADR 0008's unkeyed-sync
  clause. The empty-key rejection that came with this is under Changed.
- **Surface.** `amicus_review_changes_dry_run`, the review preview, named for the call it
  previews as `amicus_delegate_dry_run` is (#98, ADR 0028). It takes `amicus_dry_run`'s
  arguments and returns its result, with `tool` naming it; the old name is under Deprecated.
  With it comes the marker the `deprecation_policy` promised: a deprecated tool's lifecycle
  `_meta` carries `deprecation` beside its unchanged `stability`, with exactly `since`,
  `removal_at_or_after`, `replaced_by` and `migration`, and every `amicus_capabilities`
  `tool_details` row carries a `deprecation` field with the same object, null for a tool that is
  not deprecated.
- `/amicus:delegate-async`, a slash command that starts one `amicus_delegate_async` job,
  reports its `job_id` and hands the poll and fetch to `/amicus:jobs` (#67). Delegation is the
  verb likeliest to outrun the synchronous deadline, so its background start is the one that
  gets a command of its own; the other async twins stay reachable from their verb's command.
  `/amicus:delegate` points at it for long tasks, and `/amicus:jobs` says to fetch once the
  status is anything but `running` rather than waiting on `result_available`, which is true
  only for `done`.

### Changed

- **Breaking.** A job result stored by 0.2.0 can no longer be delivered. `RESULT_FORMAT` moves
  from 4 to 6 for `coverage` (#65) and `lists_diagnostics` (#52), so `amicus_job_result` and
  `amicus_job_consume_result` return `job_result_incompatible` for a record 0.2.0 wrote, rather
  than a result whose new fields would answer for a run that never measured them. The record
  itself stays until `AMICUS_JOB_TTL` or the per-workspace cap evicts it.
- **Breaking.** Every success envelope's `meta` is sparse on the wire, on every tool (#47, ADR
  0025). In 0.2.0 only a delivered paid result dropped meta's null-valued keys, as the
  `amicus://result-meta` description said; a job handle, job status, job list or dry run carried
  every key, null or not. Read an absent key as null. The guard every tool passes through slims
  every success, keyed on null and never on falsiness. The always-present core is published as
  the schema's own `required`: `elapsed_ms`, `truncated`, `compat_warnings`,
  `security_warnings`, `redacted_paths`, `request_id` and `fingerprint`. An empty list there
  means that envelope reports none, not that a check ran: a job handle, status or list and a
  dry run report on the call that produced them, and the run's warnings arrive on its own
  result. Only meta's top level is touched: a null inside `usage`, or outside `meta` such as
  `JobListResult.truncation_hint`, is that object's own contract.
- **Breaking.** A `review_status: not_run` review reports `confidence: unknown`, not `low` (#54,
  ADR 0026). No backend ran on an empty scope, so there was no rating to carry, and `low` is
  the lowest rating a backend can report: stating it manufactured a claim. The published
  `confidence` description names `not_run` as one of the two causes of `unknown`, beside an
  unreadable backend rating, and the substituted `low` has two sources instead of three:
  partial coverage and findings amicus could not carry, each beside an `unknown` verdict, so a
  `low` beside any other verdict is still the backend's word. Branch on `review_status` for
  whether a review ran.
- **Breaking.** A replayed keyed `_async` handle for a job that has already finished reports
  `poll_after_ms: null`, as `amicus_job_status` already did on every terminal status (#101). In
  0.2.0 it reported `1000`, the store's flat base, so a host that read a non-null hint as "still
  running" waited a second and polled once more before it saw the terminal status.
  `JobStarted.poll_after_ms` is required but nullable on the four `_async` tools' output
  schemas, with a published description saying when it is null, the same one
  `amicus_job_status` and `amicus_job_cancel` carry. The four `_async` descriptions, the
  `amicus_job_status` description, the synchronous `timeout` repair and the skill say to poll
  only while `status` is `running`. A terminal handle's `follow_up` still names
  `amicus_job_status`, because pontonier has no repair step yet for fetching a finished job's
  result (briandconnelly/pontonier#30, #103).
- **Breaking.** The free discovery tools default to a summary (#46). `amicus_capabilities`
  defaults to `detail="summary"`, whose `tool_details` rows carry `name`, `cost`, `stability`,
  `deprecation` and `backends`; `use_when`, `required_params`, `key_optional_params`, `returns`
  and `error_codes` are on `detail="full"`, and a summary row carries no `error_codes` key at
  all rather than an empty list that would read as "raises nothing". `detail` changes field
  density only, never the row count, and a new `include_tool_details=false` selects the
  rowless payload for a fingerprint or `surface_digest` re-check (see Removed).
  `amicus_backends` gains `detail` (`summary` default, `full`); `summary` leaves each backend's
  `egress`, `carriers`, `readonly_honesty` and `implicit_context` keys out of every entry and
  names them in a new top-level `omitted_fields` (empty on `full`), so an absent key means "not
  requested" and a `null` on `full` still means no loaded plugin declares one. The
  `amicus://backends/{backend}` resource is always the `full` entry. The server instructions
  and the skill say to read `amicus_backends(detail="full")` once before the first paid call.
- **Breaking.** Two workspace errors, `invalid_workspace_root` and `workspace_outside_roots`,
  carry no `repair` (#42, ADR 0021): no call can supply the caller's directory, and
  `details.field` and `candidate_roots` already name what to fix. Every other error's
  `repair.arguments` carries a complete call wherever one is uniquely known. An
  `invalid_arguments` rejection whose every rejected argument is an unknown key repairs with
  the call as sent minus those keys, but only when every remaining value is null, a bool, a
  number, a published enum member, or an object built from those: a prompt input, path, model
  slug or `idempotency_key` is never echoed and suppresses the arguments instead.
  `amicus_models` and `amicus_backends` repairs name the failing call's `backend` when the tool
  accepts it (`amicus_models` requires it, so its 0.2.0 repair was not callable), and
  `job_not_found` repairs to `amicus_job_list({})` when the workspace came from roots. A repair
  that names no tool (`correct_config`, `reduce_input` and the like) is still a symbolic next
  step. The policy is published on the error-envelope schema.
- **Breaking.** An empty `idempotency_key` is rejected before spending on every paid tool, as
  `invalid_arguments` (`minLength: 1`, the siblings' bound); 0.2.0's `_async` tools accepted
  `""` as a key (#66).
- **Breaking.** Claude adversarial reviews, sync and async, default to `config_mode="safe"`
  (#64). Inherited Claude instructions can displace the JSON critique contract, so an
  adversarial review no longer inherits the user's Claude configuration unless the call passes
  `backend_options.config_mode` as `inherit` or `scoped`, the two modes that read it; an
  explicit mode is honoured on every verb. When
  `AMICUS_CLAUDE_CONFIG_MODE=bare` the default stays `bare`, so API-key-only installations keep
  their authentication path; consult and review-changes calls still use the configured default.
  `amicus_backends` reports the option's per-verb defaults in `default_by_verb`, with a null
  common `default` where the verbs differ, where 0.2.0 reported one default for every verb.
  Adversarial runs also carry a JSON-only, no-simulated-tools guardrail in their prompt.
- **Surface.** `amicus_job_consume_result` reports what deleting the record did, in
  `meta.consume` (#44, ADR 0022). 0.2.0 always delivered the stored envelope but reported plain
  success even when the deletion failed, while its description promised that a repeat call
  returns `job_not_found`. `meta.consume.discard_outcome` is `removed`, `missing`, `not_done` or
  `delete_failed`; only the first two keep that promise, and the other two carry a `follow_up`
  that calls `amicus_job_status` on the job. A real failed delete can leave a record that reads
  as `failed`, so the follow-up promises neither redelivery nor deletion at expiry. The field is
  delivery-only: it is never stored, and `amicus_job_result` never sets it. A job that failed,
  was cancelled or timed out has no stored envelope, so consuming it returns its terminal error
  with no `meta.consume` and deletes nothing, leaving the record to the usual expiry and
  per-workspace eviction as 0.2.0 did; every consume surface now says so (#94). Deleting such a
  record on request needs an atomic compare-and-delete from pontonier
  (briandconnelly/pontonier#31), because a record read as `failed` can turn `done` after it is
  read.
- **Surface.** A running job's `poll_after_ms` keeps growing past ten seconds, up to 30 s (#95).
  The hint still means roughly "wait about as long as the job has already run", but 0.2.0
  inherited pontonier's 10 s stop, so a four-minute review was polled about 28 times; with the
  30 s ceiling it is about 13, and a finished job is noticed at most 30 s late. Every place that
  hands out the hint agrees on it: `amicus_job_status`, the `job_running` repair's
  `retry_after_ms`, a keyed sync wait's `timeout` repair, and a replayed keyed `_async` handle
  for a job that is still running. The `amicus_job_status` description states the ceiling. MCP
  tasks keep FastMCP's own flat `pollIntervalMs` (#100).
- **Surface.** The server `instructions` lead with their rules and ship as three blocks: what
  amicus does and does not do, a list of rules, then reference (#49, ADR 0027). 0.2.0's were one
  unbroken 3,698-character line, and Claude Code shows the model only the first 2,048
  characters of a server's instructions, so everything after "read error.backend, and" never
  reached it there: following `error.repair`, treating findings as claims, reading a
  `completed` task as a delivery statement rather than a success, and the job-handle TTL. Every
  rule now ends before character 2,048, and a test holds it there. The tool-failure and
  resource-read-failure rules are separate items, each naming its own path: a resource-read
  failure's code is `error.data.machine_code`, not the era-bound numeric JSON-RPC
  `error.code`. The protocol-era mechanics moved to reference, beside the now-stated `stdio`
  transport, and the host-capture provenance is gone. The job rule names both retention bounds,
  `AMICUS_JOB_TTL` and the per-workspace cap that can evict a result sooner. The text is 3,392
  characters. Treating findings as claims to verify, not commands, also rides the `findings`
  description on `amicus_consult`, `amicus_review_changes`, `amicus_adversarial_review` and
  `amicus_delegate` (#97), so it no longer depends on a host showing the instructions.
- **Surface.** `tools/list` states each shared parameter contract once in full rather than on
  every tool (#41). Each tool's schema is self-contained on the wire, so the six shared
  contracts (`workspace_root`, `reasoning_effort`, `backend_options`, `instructions_append`,
  `extra_context`, `idempotency_key`) were repeated on every tool that declares them, up to
  fifteen times per catalog; their inline descriptions are now a one-line summary plus the
  `amicus://params` pointer, and the elaboration lives in that resource's `full` text, which was
  already the authoritative contract. The `default: null` pydantic stamps on every optional
  parameter is stripped at list time; non-null defaults such as `detail: "summary"` stay. The
  error-envelope and result-meta pointer descriptions on every `outputSchema` are one clause
  each, and the four `_async` tools' `follow_up` is published as the one action it ever carries
  (`poll_job_status` via `amicus_job_status`) instead of the whole repair-step enum. No tool,
  parameter, accepted input value, runtime behaviour or error changed.
- **Surface.** The `reasoning_effort` contract names claude beside kimi as a backend whose CLI
  does not reject a bad effort, and says claude checks a fixed list where kimi reads the model
  catalog (#76). The adapter change is under Fixed.
- The kimi backend supports kimi-code 0.42 and 0.43 (#109), beside 0.35, 0.39 and 0.41.
  Neither changes a flag amicus sends or refuses: 0.42.0's `--help` adds only an `rc|remote`
  subcommand, 0.43.1's only an `[options]` placeholder on `upgrade`, and the
  `provider list --json` shape is unchanged in both (captures in `docs/kimi-help/0.42.0/` and
  `docs/kimi-help/0.43.1/`), so `amicus_backends` does not warn that such an install is outside
  the versions amicus was built against. `FINGERPRINT` does not move: the supported set is not
  part of the discovery surface.
- The codex backend supports codex-cli 0.154 (#112), beside 0.152 and 0.153. Zero-spend checks
  against 0.153.4 found no change in what they cover: `codex exec --help` adds only
  `--worktree`, `codex --help` drops only the `mcp-server` subcommand amicus never used,
  `remote_plugin` and `sleep_tool` are still feature flags, and the rejections amicus
  classifies (an unknown config key in both forms, an unknown feature, an unknown flag, an
  invalid value, an unknown enum variant) read the same. The paid semantic probes (the
  workspace-write sandbox pins, the reasoning-effort key, structured output) were not re-run
  for 0.154. `amicus_backends` does not warn that such an install is outside the versions
  amicus was built against. When codex's `models_cache.json` is unreadable, `amicus_models`
  lists 0.154.0's catalog where 0.2.0 listed 0.149.1's: `gpt-6-astra` is added and `gpt-5.4`
  and `gpt-5.4-mini` are gone. `gpt-6-astra` advertises codex's `clock` tools, so its default
  exec path offers `clock.sleep`, which can wait up to 12 hours; the `--disable sleep_tool`
  amicus sends on every model-bearing run removes it. `FINGERPRINT` does not move: the
  supported set only decides a status warning, and the listed models are runtime values in
  `amicus_models` results, while `FINGERPRINT_COVERS` covers that tool's schema rather than
  the values it returns.
- Legacy environment names (`CODEX_IN_CLAUDE_*`, `MOONBRIDGE_*`, `CLAUDE_IN_CODEX_*`) are
  removed in 0.4.0, not in 0.3.0 as 0.2.0's warnings and `docs/MIGRATION.md` said. 0.2.0, the
  first release to warn on them, shipped four days before 0.3.0 was cut, and one
  warning-bearing release is too short a window for an operator-facing rename; each warning
  now names 0.4.0. `scripts/check_release_state.py` refuses a release at or past
  `LEGACY_REMOVAL_VERSION` while any `EnvVar` still declares a legacy name, so the promise
  cannot be missed again.
- The `mcp` requirement is `>=2.1,<2.3`, so amicus runs on mcp 2.2 (#81); 0.2.0 capped it below
  2.2. `fastmcp` stays `>=4.0,<4.1` and pontonier stays at `0.9.0`.

### Deprecated

- **Surface.** `amicus_dry_run`, in favour of `amicus_review_changes_dry_run` (#98, ADR 0028).
  It read as a preview for any paid call, while it covers only `amicus_review_changes`. It
  stays listed, last among the free tools, with its input schema, annotations and outputSchema
  unchanged, so existing calls keep working and its result's `tool` stays `amicus_dry_run`; its
  title, description and lifecycle `_meta` say it is deprecated, and its description still
  carries the full preview contract. It is deprecated from 0.3.0 and removed in 0.5.0:
  `scripts/check_release_state.py` refuses to release outside that window.

### Removed

- **Breaking.** `amicus_capabilities(detail="contracts")`, which returned no `tool_details` rows
  (#46). It is rejected as `invalid_arguments`; pass `include_tool_details=false` for the same
  rowless payload.

### Fixed

- **Breaking.** Resource records carry their size in the native `Resource.size` field, and only
  when it is known (#48). In 0.2.0 every record published `size_bytes` under the private
  `dev.bconnelly.amicus/triage` `_meta` convention, which an off-the-shelf client may never
  surface, while the native field stayed empty, and the volatile `amicus://capabilities`
  advertised `size_bytes: 0` for a body that is never empty. The three static resources now
  carry `size`, the byte length of exactly the text a read returns, and no triage block; the
  volatile resource and both templates carry no size at all, and their triage block is the one
  `volatile: true` key, which has no native home.
- A structured answer whose JSON object repeats a key is refused as `invalid_json` (#51). 0.2.0
  parsed it with plain `json.loads`, which keeps the last member silently, so a populated
  `findings` followed by `findings: []` arrived as empty and `findings_diagnostics` reported no
  loss: the content was gone before anything could measure it. The parse now fails on a
  repeated key at any depth, which the strict review and adversarial paths return as a hard
  error, and consult falls to its prose passthrough (sanitized summary, redacted
  `raw_response`). The codex backend's `parse_structured` delegates to the shared classifier as
  claude's and kimi's already did, so no backend can carry a collapsed object.
- The `collaborating-with-amicus` skill told an agent to confirm a backend's `features` list
  contains the verb it was about to call, and its backend reference called `features` "the
  verbs it supports" (#84). `features` names only the gated verbs (`delegate`,
  `adversarial_review`) plus non-verb capabilities, so a host following the rule concluded
  `consult` and `review_changes` were unsupported everywhere. The rule now names the two gated
  verbs and says the other two never appear there, and the reference documents every member.
  The skill also says that `poll_after_ms` grows only to a 30 s ceiling, that a reported review
  of a few hundred lines runs two to four minutes against the 300 s sync default, and that a
  sync call with an `idempotency_key` waits inside one call.
- FastMCP logged every rejected `tools/call` to the server's stderr with pydantic's error list,
  and each error's `input` is the rejected value itself, against AGENTS.md rule 18 (#79).
  For a missing required argument that `input` is the whole argument dict, so a valid prompt
  field sent beside the omission was written verbatim, and a key the client chose reached the
  log through `loc`. amicus now rewrites the record on `fastmcp.server.server` before any
  handler sees it, keeping the tool name and each error's type and top-level declared field
  (`Invalid arguments for tool amicus_consult: 1 error(s): missing_argument at question`). It
  recognises the record by its shape as well as its text, and any other record from that logger
  it has not audited keeps its level and loses its message. `obs.configure` also takes over the
  `fastmcp` and `mcp` loggers for stderr, so an exception either library logs renders as its
  type and frames rather than its own text: FastMCP's rich handlers and `mcp`'s fall-through to
  `logging.lastResort` are gone. Both stay at WARNING or above whatever `AMICUS_LOG_LEVEL` says,
  because the `mcp` stdio runner logs a whole inbound frame at DEBUG, and neither is written to
  `AMICUS_LOG_FILE`. FastMCP's INFO log lines no longer reach stderr; its startup banner, which it
  prints rather than logs, still does, once, before any request arrives. This does not make every
  dependency record safe: a message either library preformats with an f-string is still written
  as it stands.
- The claude contract declared `effort_silently_ignored_upstream=False`, but claude 2.1.270 warns
  on an unknown `--effort`, ignores it and runs at its default effort (#76). Callers were never
  exposed: the adapter already refuses any effort outside its fixed list before spending. The flag
  is now `True`, so pontonier's conformance check probes that refusal when the plugin loads, and a
  claude adapter that dropped it would be registered unavailable rather than spend at the wrong
  effort. The refusal's repair text no longer says claude rejects the value itself.
- A claude budget stop returned `nonzero_exit` instead of `budget_exceeded`, so a caller got
  a generic error rather than the repair that names `backend_options.max_budget_usd` (#73).
  Claude reports the stop as `subtype: "error_max_budget_usd"` with no `result` text, and the
  word-bounded budget pattern could not match inside the subtype.
- Exception text is kept out of stored background-job crash results and returned spawn-failure
  envelopes, since backend exceptions can contain prompt inputs (#56).

## [0.2.0] - 2026-09-10

Across this release the discovery surface moves `amicus/0.1/schema-7` -- what 0.1.0 shipped -- to
`amicus/0.1/schema-13`, and stored job results move `RESULT_FORMAT` 2 to 4. The entries below are
per-change rather than net, so they also name intermediate states that no release ever shipped:
`schema-8` through `schema-12`, and `RESULT_FORMAT` 3.

### Changed

- **Breaking (`FINGERPRINT` `schema-13`).** The discovery catalog now advertises a real
  SEP-2549 freshness window instead of the SDK's `ttlMs: 0`. `server/discover`,
  `tools/list`, `resources/list`, `resources/templates/list` and `prompts/list` carry
  `ttlMs: 300000`, `cacheScope: private`; those records are fixed for the life of the
  process, so a modern client that opts into caching no longer re-walks 99,053 bytes of
  `tools/list` to learn nothing changed. `resources/read` deliberately carries no hint and
  stays at `ttlMs: 0`: the SDK chooses a hint per method while the client keys its cache
  per URI, and `amicus://backends/{backend}` and `amicus://models/{backend}` report live
  install, auth and model-catalog state. `tools.listChanged` and `resources.listChanged`
  now report `false` on the handshake era too, matching the modern era and matching
  amicus, which has no `notifications/*/list_changed` emission site -- the handshake `true`
  came from FastMCP's hardcoded `NotificationOptions` and promised a notification that
  could not arrive. The committed manifest also pinned
  `initialize.capabilities.resources.listChanged: true`, a value the shipped stdio
  transport never sent, because it is built over the in-memory transport; both eras'
  capabilities are now asserted against a real `amicus-mcp` subprocess. `RESULT_FORMAT`
  stays `4`. `surface_digest` moves only because `instructions` gained a clause naming it
  as the catalog re-read check: revert that clause and the digest returns to its previous
  value, because the digest covers the catalog records as the server holds them (before
  response middleware) plus `instructions`, and not the capability blocks or the cache
  envelope. The cache hints are inert for both captured hosts, which negotiate the
  handshake era; the `listChanged` flip is not, and is visible to exactly those clients. Supersedes ADR 0006's cache-hint clause; see
  ADR 0018. (#45)
- **Breaking (`FINGERPRINT` `schema-12`).** The published stability tier is now inside the
  closed set an agent can filter on. Nine of the 18 tools -- the ones absent from the per-tool
  override table -- carried `alpha` in their lifecycle `_meta`, as did all four static resources
  and both resource templates, and `amicus_capabilities.stability` reported it too:
  a value outside both `[9.stability-tiers]`'s `stable | preview | experimental` and amicus's
  own `ToolStability` literal, so a caller filtering on the tier could not interpret it. The
  server-wide tier is now `experimental`, the honest one for a 0.1.x surface and already the
  tier the four `_async` and five `amicus_job_*` tools declared; their per-tool overrides are
  gone, and `amicus_capabilities.tool_details[].stability` is `null` for all 18 tools, which
  means what it always meant -- inherit the top-level tier. `stability` is also published as
  the three-value enum rather than a bare string, so an illegal tier now fails assembly
  instead of reaching a caller. `RESULT_FORMAT` stays `4`: no stored result carries a tier.
  tools/list grows 106 bytes and the discovery-cost ratchet is raised deliberately
  (`tests/test_discovery_cost.py` says what the bytes buy).
- `FINGERPRINT` moves `amicus/0.1/schema-10` → `amicus/0.1/schema-11` for the scoped
  `workspace_root` prerequisite, which changes `initialize_response` and `capabilities_payload`,
  with every pin regenerated in a dedicated commit (rule 10). `RESULT_FORMAT` stays `4`: no stored
  result changed shape, and no `inputSchema` changed, so the discovery-cost ratchet does not move.
- **Breaking (`FINGERPRINT` `schema-10`, `RESULT_FORMAT` 4).** `confidence` on a review or
  adversarial-review result gained a fourth value, `unknown`, and both tools now publish what the
  field means. `unknown` is the ABSENCE of a rating -- the backend supplied none amicus could
  read, and the verdict was not withheld either -- never a low one. amicus substitutes `low`
  only where it also withholds the verdict as `unknown` -- partial coverage, findings it could
  not carry, or a `not_run` review -- so a `low` beside any other verdict is the backend's own
  word, and a high confidence is never evidence that coverage was complete. Backends are still asked for `low|medium|high`; the new value is amicus's, not
  theirs. A `RESULT_FORMAT` 3 reader's closed enum rejects a stored result
  carrying it.
- **Breaking (`FINGERPRINT` `schema-9`, `RESULT_FORMAT` 3).** Every consult, review,
  adversarial-review and delegate result gained `findings_diagnostics`: `null` when nothing was
  lost, otherwise a `dropped` count and reasons from a fixed vocabulary
  (`severity_normalized`, `extra_fields_omitted`, `invalid_entry`, `invalid_container`,
  `missing_findings`). Read the
  reasons rather than the count: `dropped` counts whole entries, so a `0` beside
  `extra_fields_omitted` still means content was lost, and a `null` means the count was
  unknowable, never that nothing was lost.
- A job result stored under a different `result_format` is now rejected before validation rather
  than after it. It used to pass, because a field added since it was written validates from its
  own default -- and that default would have asserted, on the producing run's behalf, that no
  finding was lost on a run that never measured loss.
- `FINGERPRINT` moves `amicus/0.1/schema-7` → `amicus/0.1/schema-8` for the `amicus_job_result`
  description change, with every pin regenerated in a dedicated commit (rule 10).
  `RESULT_FORMAT` did not move for it: no stored result changed shape.
- `SKILL.md`'s rule block is now the complete contract: ten obligations that lived in explanatory
  prose moved into labelled rules, and the facts that motivate them moved to an adjacent
  `Semantics` section ([ADR 0016](docs/adr/0016-skill-rules-are-a-complete-contract.md)).
- The returned-diff response contract separates the assessment of a proposal
  (`Verdict: accept | reject | cannot-assess`) from the action taken on the working tree
  (`Action: applied | not applied`). S6's recorded pass was graded against the superseded contract
  and is not carried forward as a pass against the new one.
- Both plugin manifests carry `author.url`, and their `longDescription` names
  `docs/MIGRATION.md` by absolute URL rather than by a repository-root-relative path that
  does not resolve for a consumer who vendors the manifest without the repository around it.
- `.mcp.json`'s pin now names an already-published release rather than the version being
  released, so `main` never sends a fresh install to a tag that does not exist yet
  ([ADR 0015](docs/adr/0015-mcp-json-pins-an-already-published-release.md), issue #26).
  The pin is no longer a release version literal; a small `chore(release):` PR moves it after the
  tag is pushed.
- `scripts/check_release_state.py` replaces its `pin == version being released` equality — which was
  true by construction on any tree a release PR had touched — with a shape check, a check that the
  pin never leads the release, and a check that the pinned tag actually exists.
- `docs/RELEASING.md` gains a pre-tag install rehearsal that runs the committed manifest's own
  command against the release commit's SHA, so git transport, a clean-machine build and the wire
  handshake are all exercised before anything irreversible happens.
- The README's status section describes 0.2.0 rather than 0.1.0, and names the surface and
  stored-result moves a client upgrading across this release has to account for.

### Fixed

- The published prerequisite no longer sends a sessionless client's first call into an
  `invalid_arguments` error (issue #40). Both the server `instructions` and
  `amicus_capabilities.prerequisites` told a sessionless (2026-07-28) client to pass
  `workspace_root` on EVERY call, and the same `instructions` name `amicus_backends` as the call
  to make before the first paid one. `amicus_backends`, `amicus_models` and `amicus_capabilities`
  declare no `workspace_root`, and every `inputSchema` is `additionalProperties: false`, so an
  agent that followed the prerequisite failed at exactly the call the instructions told it to make
  first. The prerequisite was correct for the other fifteen tools, so it is scoped to the calls
  that declare the parameter, and both surfaces now render one shared sentence built from
  `WORKSPACELESS_TOOLS` rather than each stating the rule in its own words; the
  `invalid_workspace_root` repair carried the same "every call" wording and is scoped with it. A
  manifest test binds that tuple to the live schemas, probes that each named tool really does
  reject `workspace_root`, and requires every surface stating the prerequisite to carry the shared
  sentence and no other workspace_root claim. What is machine-checked is the tool set and the
  single source, not the prose: one sentence is what a reviewer has to read, and it can no longer
  disagree with the schemas or with itself.

- Exception text no longer reaches the diagnostic log, on any path (issue #39). AGENTS.md rule 18
  forbids writing a prompt input to a log, and an exception raised inside a backend adapter can
  embed the text that provoked it. Two carriers did exactly that: the unexpected-exception guard
  logged with `.exception()`, whose rendered traceback carries the original exception's `str()`,
  and its own message interpolated `exc_summary(exc)` -- which masks secrets and control
  characters, not prompt inputs, so it was never the safe form the guard's comment claimed. A
  third call site, the task-map write warning in `amicus.jobs.lifecycle`, interpolated
  `exc_summary` the same way; its `OSError` carries a path rather than a prompt, so it was a
  latent instance of the pattern rather than a demonstrated leak, and it is gone too. Every
  handler `amicus.obs` installs now renders under one policy: exception types and source
  locations, never message text, notes, or source lines. The policy lives at the handler rather
  than the call site because `pontonier`'s own runtime logs exceptions through these handlers too.
  It is not a claim that no prompt input can ever be logged -- a call site that interpolates a
  prompt field itself still would -- only that the exception-text family is closed.

- An unreadable `confidence` no longer defaults UPWARD to `medium` (issue #53). A backend that
  returned nothing amicus could read about its own certainty was delivered as moderately
  confident, with nothing in the envelope to say the value had been invented -- the same
  direction of dishonesty as issue #38, on a different field. It now falls to `unknown`. `low`
  was not the fix: it is the lowest rating a backend can REPORT, so defaulting to it would
  manufacture a claim too. The verdict beside it is untouched, so a backend that reported `fail`
  and said nothing readable about its certainty is delivered as `fail`/`unknown`.
- Review findings are no longer discarded in silence while the verdict survives (issue #38). A
  finding that failed validation was dropped with no count and no warning, so a backend could
  report a real problem and the caller receive an apparently clean review. Only `codex` is held
  to the output schema natively; `claude` and `kimi` are merely asked for it in the prompt, so an
  added `category` key or a shouted `"HIGH"` was an ordinary return that cost the whole finding.
  Findings now survive case-normalization and unknown keys, anything still unrepresentable is
  counted and named, and a `pass` no longer stands over a loss -- it is delivered as
  `unknown`/`low`, while a `fail` or `concerns` keeps its verdict and its confidence.

- `collaborating-with-amicus` no longer tells an agent that delegate runs have no network egress.
  That holds for `codex`, whose sandbox amicus pins to `network_access=false`; it is false for
  `kimi`, which has no sandbox at all. The skill now states containment per backend
  ([ADR 0016](docs/adr/0016-skill-rules-are-a-complete-contract.md)).
- The skill's async recipe no longer polls terminal jobs forever. `poll_after_ms` is `null` on
  every terminal status and a cancelled job reports `result_available: false`, so the loop is now
  driven by `status == "running"`.
- The server's own waiting instructions now terminate too. The `job_running` repair, the
  `follow_up` every `*_async` start returns, and `amicus_job_result`'s description all told an
  agent to wait for `result_available`, a flag that never flips for a `cancelled`, `failed` or
  `timeout` job. All three now gate the wait on `status` and name the terminal path, so the
  machine-readable repair agrees with the lifecycle and with the skill (issue #35).
- `amicus_job_result`'s description no longer tells callers to branch on `tool` unconditionally.
  A stored error is delivered as an `ErrorResult`, which carries no `tool`, so `ok` is what to
  check first.
- The skill no longer claims a timed-out synchronous call costs the same quota as a completed one.
  Amicus is not told what a terminated call cost; the reason to prefer `_async` is that a sync
  timeout destroys the result.
- Result guidance no longer stops at `ok`, `verdict` and `diff`. `review_status: not_run`,
  `meta.truncated`, `meta.redacted_paths`, `meta.security_warnings` and `meta.compat_warnings`
  all change what a result means, and `diffstat` is computed before redaction and truncation, so
  it is not an integrity check on the returned `diff`.
- Rule 5 no longer requires naming the backend whose annotation caused an approval prompt — an
  attribution a host does not supply. It now separates the observed prompt from the annotation
  policy. `effects` is documented as the static per-backend declaration it is, not "call-specific
  truth".
- The README's verb matrix no longer reads as a claim about what the models can do. A `no` there is
  amicus's routing decision: `delegate` is absent on Claude by a review-only policy, and
  `adversarial_review` is scoped to Claude for v1. The verb itself is amicus's own — the prompt it
  builds and the result shape it returns are amicus's for any backend, with Claude contributing a
  critic stance on top — so Codex and Kimi can review adversarially. The README now says so, points
  at `consult` and `review_changes` for it, and names what the verb adds over them (issue #23).

### Added

- `collaborating-with-amicus` gains `reading-results.md`, `active-workflows.md`,
  `options-and-errors.md`, `independent-attempt.md`, `review-revise.md` and
  `server-down-fallback.md`. Backend selection now covers what each backend can actually inspect —
  `claude` defaults to `access="toolless"` and cannot read the repository unless asked — and git
  scope, brief preparation, and `idempotency_key` recovery are documented.
- Six prospective scenarios (S9–S14) covering git scope, terminal-job lifecycle, coverage
  reporting, backend evidence, delegate containment, and independent-attempt ordering. Schema
  validity now binds every described call in every scenario.

## [0.1.0] - 2026-09-08

### Added

- One MCP server for three second-opinion backends — `codex`, `kimi` and `claude` — with the backend as a tool parameter rather than a separate server (M0–M4).
- Synchronous verbs: `amicus_consult`, `amicus_review_changes`, `amicus_delegate`, `amicus_adversarial_review`, plus free dry-run previews for review (`amicus_dry_run`) and delegate (`amicus_delegate_dry_run`).
- Discovery surface: `amicus_backends`, `amicus_capabilities`, `amicus_models`, and the MCP resources that back them.
- A jobs surface: `_async` twins of the paid verbs, `amicus_job_status`, `amicus_job_result`, `amicus_job_consume_result`, `amicus_job_list`, `amicus_job_cancel`, with idempotency keys, restart survival and task-id lookup (M2).
- `task=True` on the four paid synchronous tools behind the `AMICUS_TASKS` flag (M5).
- Packaging for both hosts: a `.claude-plugin/` manifest, a `.codex-plugin/` manifest, an `amicus-mcp` console script, and the `collaborating-with-amicus` skill (M6).
- Release automation: a tag- and dispatch-triggered publish workflow with trusted publishing to TestPyPI and PyPI.
- A release predicate gating that upload: a `verify` job runs `scripts/check_release_state.py` against the tagged commit, and `pypi` depends on it (issue #25, ADR 0014). It proves the tagged tree's release-state coherence — every version literal, the dated changelog section, `uv.lock` — and checks that the live-gate record carried in the annotated tag's message is well formed and names that commit. That record remains the maintainer's assertion, never proof the live gates ran.

### Fixed

- `record_live_gate_evidence.validate` accepted a record that omitted `batch_id` from every backend entry, so the "one shared run produced this record" property it documented was not actually checkable. `batch_id` is now a required backend field.

### Known limitations

- The tagged publish path to pypi.org has never run. Only the TestPyPI dispatch path has been exercised.
- Eval scenario S6 in `skills/collaborating-with-amicus/tests/scenarios.md` passed on one run (status: `pass`, validated by that run alone); an M7 follow-up run against the current skill text did not isolate the still-open F3 finding, so F3 remains open. S7 (real-host approval friction) has failed both of its recorded runs (status: `fail`); an M7 zero-spend recheck reached neither a pass nor a fail and is recorded as inconclusive, so it does not move S7's status. See their `status` fields and ADR 0012.

[Unreleased]: https://github.com/briandconnelly/amicus/compare/v0.23.0...HEAD
[0.23.0]: https://github.com/briandconnelly/amicus/compare/v0.22.0...v0.23.0
[0.22.0]: https://github.com/briandconnelly/amicus/compare/v0.21.0...v0.22.0
[0.21.0]: https://github.com/briandconnelly/amicus/compare/v0.20.0...v0.21.0
[0.20.0]: https://github.com/briandconnelly/amicus/compare/v0.19.0...v0.20.0
[0.19.0]: https://github.com/briandconnelly/amicus/compare/v0.18.0...v0.19.0
[0.18.0]: https://github.com/briandconnelly/amicus/compare/v0.17.0...v0.18.0
[0.17.0]: https://github.com/briandconnelly/amicus/compare/v0.16.0...v0.17.0
[0.16.0]: https://github.com/briandconnelly/amicus/compare/v0.15.0...v0.16.0
[0.15.0]: https://github.com/briandconnelly/amicus/compare/v0.14.0...v0.15.0
[0.14.0]: https://github.com/briandconnelly/amicus/compare/v0.13.0...v0.14.0
[0.13.0]: https://github.com/briandconnelly/amicus/compare/v0.12.0...v0.13.0
[0.12.0]: https://github.com/briandconnelly/amicus/compare/v0.11.1...v0.12.0
[0.11.1]: https://github.com/briandconnelly/amicus/compare/v0.11.0...v0.11.1
[0.11.0]: https://github.com/briandconnelly/amicus/compare/v0.10.0...v0.11.0
[0.10.0]: https://github.com/briandconnelly/amicus/compare/v0.9.0...v0.10.0
[0.9.0]: https://github.com/briandconnelly/amicus/compare/v0.8.1...v0.9.0
[0.8.1]: https://github.com/briandconnelly/amicus/compare/v0.8.0...v0.8.1
[0.8.0]: https://github.com/briandconnelly/amicus/compare/v0.7.0...v0.8.0
[0.7.0]: https://github.com/briandconnelly/amicus/compare/v0.6.0...v0.7.0
[0.6.0]: https://github.com/briandconnelly/amicus/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/briandconnelly/amicus/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/briandconnelly/amicus/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/briandconnelly/amicus/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/briandconnelly/amicus/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/briandconnelly/amicus/releases/tag/v0.1.0
