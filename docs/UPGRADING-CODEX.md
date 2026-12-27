# Upgrading the supported `codex` version

This is the procedure for adding a new OpenAI `codex` CLI minor to amicus's codex contract.
It pairs the mechanical check (`scripts/check_backend_compat.py`, no prompt sent, no spend) with the judgment checks a script cannot make: `--help` proves a flag exists, never that its meaning still holds.
It was ported from codex-in-claude's `docs/UPGRADING-CODEX.md` and adapted to what amicus actually ports, pins and records.

Every assumption amicus makes about the CLI lives in `src/amicus/backends/codex/contract.py`, so most steps come down to this: probe the new CLI, confirm or update that one file, and prove it with tests.
Each support PR appends the checks for the new minor to [`docs/CODEX-CLI-VERSIONS.md`](CODEX-CLI-VERSIONS.md).

This is not a release.
Cutting a release is `docs/RELEASING.md`, whose precondition "The backend CLIs are current and checked" runs the same mechanical check again, and a supported-version change is its own PR there, ahead of any release.

You usually do not have to notice a new minor yourself.
A scheduled Claude Code routine checks npm's `latest` dist-tag for `@openai/codex` and, for each new minor, opens a draft PR titled `chore(backends): support codex-cli <major>.<minor>` that does the zero-spend steps below and holds an evaluation of the release notes.
It skips a minor that already has such a PR in any state, or a closed `codex-upgrade` issue titled `chore(backends): track codex <major>.<minor>`, and names an open one in the PR body with `Closes`.
Issues opened before that title existed are titled `chore(cli-contract): track codex <major>.<minor>`.
The other backend CLIs and the capped `fastmcp` and `mcp` packages are watched by `check_backend_compat.py watch` instead, described in `docs/WATCHING.md`.
That evaluation is read from the notes alone; nothing in it was run against a binary, so everything below still runs locally, where an authenticated `codex` is installed.
A patch release within a supported minor needs no change to the set, though the steps below can still be run to refresh a capture.

## 0. Prerequisites

- The new `codex` is installed with `npm install -g @openai/codex@<version>` and authenticated with `codex login`.
  Everything below verifies this installed binary; the scratch binaries in step 2 exist only as a comparison baseline.
- `npm` is available, for step 2's comparison against the previous version.
- You are on a clean branch named `chore/codex-<major>-<minor>`, such as `chore/codex-0-164`, which is what the earlier support PRs used.
- `AMICUS_CODEX_BIN` is exported as the absolute path of that installed binary, such as `export AMICUS_CODEX_BIN="$(npm prefix -g)/bin/codex"`, and `"$AMICUS_CODEX_BIN" --version` reports the new version.
  The mechanical check and `--write` find codex the way the server does: `AMICUS_CODEX_BIN` first, then under WSL2 the native install paths before `PATH`, so without the pin they can inspect a different binary than the one step 2 probes.
- No `AMICUS_CODEX_SUPPORTED_VERSIONS` override is set, so you test the shipped set rather than your environment.
- Your `codex login status` output stays out of commits, issues and PRs, because it can carry account-identifying detail.

## 1. Run the mechanical check (no spend)

```sh
uv run python scripts/check_backend_compat.py
```

It runs `--version`, `exec --help` and the free login probe for every backend, and reports for codex:

- a `FAIL` line for an installed version outside the shipped `SUPPORTED_VERSIONS`, which is expected for a new minor until step 4 adds it;
- a `FAIL` line for a flag in `ALWAYS_SEND_FLAGS` that `exec --help` no longer declares, which is a real contract break that must be resolved before anything ships;
- `same flags and words`, `same flags` with changed wording, or `FLAGS DIFFER` against the newest capture under `docs/codex-help/`.

`FLAGS DIFFER` is not by itself a failure, since upstream adds flags constantly, but every removed flag must be looked up in `contract.py` before going on.
An added flag is a candidate for step 3's adoption review.
The script's docstring and `docs/RELEASING.md` describe every other line it can print.

This is the mechanical half only: for codex it reads `exec --help` alone, against the newest capture rather than the previous binary.
Step 2's `compare` subcommand gathers the rest of the evidence from the old and new binaries side by side, and step 3 reads it.

## 2. Gather old and new evidence

The judgment checks are only as good as what they compare against, so compare the new binary with the previous minor's.
`codex` ships on npm, so any earlier version installs side by side without touching the global install.
Drive both binaries by absolute path, so a difference is attributable to the version and not to whichever binary was first on `PATH`.
`$NEW` is the binary `AMICUS_CODEX_BIN` names, because it is the one the contract check and the live gate verify; only `$OLD` comes from npm.

```sh
SCRATCH=$(mktemp -d)
npm install --prefix "$SCRATCH/old" @openai/codex@<old-version> >/dev/null
OLD="$SCRATCH/old/node_modules/.bin/codex"
NEW="$AMICUS_CODEX_BIN"
uv run python scripts/check_backend_compat.py compare --backend codex --old-bin "$OLD" --new-bin "$NEW"
```

Keep that shell for the rest of this procedure, and run every probe in step 3 as `"$NEW"` rather than a bare `codex`.

If the new binary was installed some other way than npm, also install the new version from npm and confirm its `--help` matches the installed one's, so a difference cannot be the distribution channel rather than the version.

`compare` runs every command of either binary in a fresh scratch `HOME` and `CODEX_HOME` with no credentials, under an environment that keeps your `PATH` and nothing else, so no `OPENAI_API_KEY`, `CODEX_API_KEY` or `CODEX_ACCESS_TOKEN` reaches it.
It prints what it checked, what differed and what it did not run, then a `FAIL` line for each problem.
It exits 0 when nothing failed, 1 when something did, and 2 when it stopped before comparing; the script's docstring defines each.
A difference is evidence for step 3 to read, not by itself a failure.

### Help surfaces

`compare` collects `--help`, `exec --help`, `exec review --help`, `login --help` and `features list` from both binaries and compares each one.
For a difference it lists the flags, subcommands and features added, removed or changed, then the text diff.
The committed capture holds `codex exec --help` only, which is why the other surfaces are compared binary to binary.

Before comparing anything, it authenticates the retrieved old binary: its `exec --help` must match `docs/codex-help/<old-version>/codex-help.txt`, and a mismatch stops the comparison until it is reconciled.
The match ignores trailing whitespace on each line and blank lines at the end, because the trailing-whitespace and end-of-file hooks strip both from a capture as it is committed; any other difference is a mismatch.
Matching help is good evidence the retrieved build is the one checked last time, and no evidence about its behavior, so treat any difference below as associated with the version and reconcile it against the release notes before recording it.
If the previous minor has no capture, `compare` fails on that, still compares everything else, and names the newest capture that exists; compare against that one by hand and say so in the PR.
If npm is unreachable, the committed captures are the only baseline, and every other comparison below has no offline substitute.

### Feature flags

`compare` reads `features list` in its scratch home, so your own config cannot move a default, and lists each feature whose stage or default moved, appeared or went away.
For each row whose stage or default moved, read the feature at the release tag in `openai/codex` (the `codex-rs` sources at `rust-v<version>`) to decide whether it can reach a `codex exec` run amicus makes, and record that in the PR, as #294 and #353 did.
A feature read only under `tui/` cannot.

### The model-facing tool catalog

`--help` and `features list` stop at what the CLI accepts; neither shows the tool list codex sends the model.
This check exists because codex 0.152.0 dropped `update_plan` from the default tool set and added a gated `clock.sleep` while every `--help` surface was byte-identical.
It was compared for 0.154 through 0.160 with codex-in-claude's `scripts/capture_wire_tools.py` (#194, #294) and skipped for 0.161 through 0.164, because amicus had no instrument of its own until #380.

```sh
uv run python scripts/capture_codex_wire_tools.py --old-bin "$OLD" --new-bin "$NEW" --out "$SCRATCH/wire-tools.json"
```

It spends nothing.
Every run points codex at a fake Responses server on `127.0.0.1` through a `model_providers` entry passed as `-c` overrides, with no `env_key` and no credential anywhere in a scratch home that `login status` must first report as logged out.
The fake answers the first request with a completed one-word turn, so codex exits promptly and no model turn leaves the machine.
The same server is each run's HTTP(S) proxy, so whatever codex tries to reach beyond loopback is refused and its host listed under `OUTBOUND`; 0.163.0 and 0.164.0 try `chatgpt.com`, `ab.chatgpt.com`, `github.com` and `api.github.com`, and an attempt on `api.openai.com` is a `FAIL`.
A client that ignored the proxy settings would not show up there, so `OUTBOUND` is what codex tried through the proxy, not proof that it tried nothing else.
The only prompt is a literal of the script, over stdin, and it keeps only each tool's qualified name and a short hash of its definition (a namespace's own description gets an entry of its own), never a raw request, a header or instructions text.

It captures each model on both binaries through the argv amicus builds for a read-only run, once with amicus's `MODEL_RUN_DISABLED_FEATURES` disabled and once without, and diffs the two binaries.
The models are every slug of the bundled catalog in use, hidden ones included, followed by `amicus-fallback-metadata-probe`, a slug no catalog holds, which codex runs on its fallback metadata.
That last run stands for every model the catalog in use does not know, a served-only one included, and it is not optional: on 0.180.0 no bundled model offers the goal tools on an authoritative carrier, so it is the only baseline the goals control has.
The set is read from the binaries, never from `KNOWN_MODEL_SLUGS`, so a new release needs no edit to that tuple before the capture is run (#822).
`--model SLUG`, repeatable, names the set instead, and is how a model only the served catalog has is captured under its own name; it too runs on fallback metadata, because its own metadata needs a login.
With no `--model`, the script stops when a catalog the set comes from is unreadable, empty or holds an entry with no usable slug.
A disable that the binary's `features list` does not list is reported as unsupported on that binary and not sent, because codex rejects an unknown `--disable` at startup, and a run that fails at startup or sends no tools is a `FAIL`, never an empty catalog, as is one that does not exit 0 after exactly one request.

Which tools codex offers depends on the model's metadata, which a logged-in codex reads from the served catalog.
A scratch home has no login, so by default both binaries get the new binary's bundled catalog (`codex debug models --bundled`) through `-c model_catalog_json`, which holds the metadata constant so that a difference is the binary's.
`--catalog own` lets each binary use its own bundled catalog, and `--catalog-bin PATH` takes the shared one from a third binary.
A model missing from the catalog in use runs on codex's fallback metadata, and the report says which.

The disables are the positive control, checked tool by tool: `clock.sleep`, and each of `create_goal`, `get_goal` and `update_goal`, must appear in some model's baseline on an authoritative carrier (the top-level `tools` or an `additional_tools` item) and be gone from that model's disabled run, or the probe is blind and the diff proves nothing.
A name read only from a code-mode `exec` description does not count as a baseline, because it may be missing merely because it was deferred, but one still declared after its disable fails the control.
A control with any tool lacking an authoritative baseline is reported as unobserved, and then the script does not declare the probe validated.
`--omit-disables` is the negative control for the control itself: the disabled runs then send no `--disable`, and every applicable control must fail.
It exits 0 when validated, 1 on any `FAIL`, 2 when it stopped before capturing and 3 when nothing failed but a control was unobserved; the script's docstring defines each.

Its blind spots are reported as unobserved rather than guessed at.
A scratch home never shows the plugin-tool family, so the `remote_plugin` disable has no control.
A `code_mode_only` model offers its tools nested inside a code-mode `exec` tool, and their names are read from that tool's description, which codex says may omit deferred tools, so a nested name that disappears is not proof of a removal; a change to any nested declaration still moves `exec`'s own hash.
The served catalog is never read, so a model only it has is not captured under its own metadata.
The report says so under `UNOBSERVED`, and names each slug of `KNOWN_MODEL_SLUGS` that no bundled catalog in use holds, `gpt-reserve` on 0.180.0; any other served-only model is unknown to it.

Replayed against 0.164.0's bundled catalog, 0.151.0 to 0.152.0 shows `clock.sleep` added and `update_plan` removed, and with `--omit-disables` the `sleep_tool` control fails on 0.152.0 (#380).
Read each difference against the release notes, as for any other surface.

### The served model catalog

`codex debug models` prints the catalog the backend serves to a client version.
It needs an account, so `compare` lists it as not run unless you pass `--debug-models`, which runs it on both binaries under your own environment and login and diffs the two.
That is the catalog served to your account today, never a replay of the one an earlier support PR recorded.
An upgrade no longer requires that run (#822).
It had two jobs, and each now has another owner.

The first was keeping `KNOWN_MODEL_SLUGS` equal to what is served, because the tool-catalog capture ran on that tuple.
The capture now takes its models from the bundled catalog, so the tuple is only the fallback listing `amicus_models` returns when codex's own models cache cannot be read, and that listing is advisory.
Refresh it when a slug in it is no longer served, or when a release needs a new default model, and not otherwise: a new minor alone is no reason to edit it.
The catalog is served per client version and per account, so it can change with no CLI upgrade at all; when you do refresh the tuple, record what was served, to which client versions and on what date under "Served catalog observations" in [`CODEX-CLI-VERSIONS.md`](CODEX-CLI-VERSIONS.md), not in a source comment.

The second was confirming that `default_reasoning_level` is still a string and `supported_reasoning_levels` is still a list of `{effort, …}` objects, because the parser degrades to `None` on drift, silently for agents.
That observation is kept, and moved to a script that needs no login of its own:

```sh
uv run python scripts/check_codex_model_shapes.py --bin "$NEW"
```

It checks both shapes strictly, entry by entry, in two places.
The new binary's bundled catalog is always read, in a scratch home.
The models cache, `$CODEX_HOME/models_cache.json`, is the file amicus parses and the catalog your account was served; it records the client version that wrote it, so it counts as an observation of the served shape for the new version only when that version wrote it.
The script never logs in and never refreshes the cache: any logged-in run of the new binary does, and step 6's live gate is one, so run the script again after it.
It exits 0 when both shapes hold in both places, 1 when a shape moved, 2 when the binary could not be read and 3 when nothing moved but the cache is missing or another version wrote it, which means the served shape is not yet observed for this version.
A bundled catalog and a served one are different sources, so a pass on the bundled catalog alone is not a pass.
Where it read a cache, it also says which slugs of `KNOWN_MODEL_SLUGS` that cache no longer holds and which served slugs the tuple lacks; that line never fails the check, and is the evidence for the refresh rule above.
A shape change belongs in `CHANGELOG.md`.

## 3. Review what changed (judgment)

The script confirms shapes; you confirm meaning.
Work from step 2's evidence and the release notes for every release between the two versions, and record each check you ran, and each you did not, in the PR.

### Zero-spend checks

Step 2's `compare` runs each of these on both binaries except the logged-in `login status` forms, and reports each under `CHECKED` or as a `FAIL`; the list below is what each of its probes asserts.
Every probe gets its own empty scratch `CODEX_HOME`, `login status` there must report logged out before the probe starts, and no API key or access token is passed, so a run that gets past config loading stops at the unauthenticated 401 instead of spending.
From 0.177 it stops earlier, at codex's local ``Error: Not logged in. Run `codex login` or set CODEX_API_KEY.``, which codex reaches only after loading config under `--strict-config` and validating every `--disable`, so the probes accept that exact line too and no request is made.
From 0.180 the pins probe prints ``Warning: -c/--config for model_reasoning_effort is deprecated. Use --effort <LEVEL>.`` ahead of that line, because 0.180 gave the key a dedicated flag; `ended` drops such lines with `contract.strip_override_deprecation_warnings` and nothing else, and that function matches only the eight key and flag pairs in `OVERRIDE_DEPRECATION_WARNING_FLAGS`, each as 0.180.0 printed it.
That stopping point is the expected result, and an exported key would turn it into a real turn, which is why a probe run by hand must unset `OPENAI_API_KEY`, `CODEX_API_KEY` and `CODEX_ACCESS_TOKEN` too.
macOS has no `timeout`, so bound a probe run by hand with `perl -e 'alarm 90; exec @ARGV' <command>`, where exit 142 means the alarm fired.

- **Pins and disables.**
  The six `PLUGIN_OWNED_CONFIG_KEYS` pins and every `--disable` in `MODEL_RUN_DISABLED_FEATURES`, sent together under `--strict-config`, must get past config loading on both binaries.
  `--strict-config` turns a renamed or removed key into a startup failure, and an unknown `--disable` name fails as `Error: Unknown feature flag`, which amicus classifies as `cli_contract_changed`.
  This probe also checks legacy-key admission: codex 0.175.0 deprecated `-c`/`--config` and restricted it to a frozen list of legacy keys (openai/codex#65357), and from that release `exec` rejects any other key with ``Error: unknown configuration field `<key>` for -c/--config. Use a dedicated flag or set the key in config.toml.``, with or without `--strict-config` (observed on 0.177.4; "from 0.177" in the grammar check below is when amicus began parsing that form, because 0.175 and 0.176 were never supported).
  All six pins are on that list at `codex-rs/utils/cli/src/legacy_fields.rs` in `rust-v0.177.4`, `rust-v0.179.0` and `rust-v0.180.0`, and neither 0.177.4's nor 0.179.0's `exec --help` offers a dedicated flag for any of them; `--add-dir` only adds writable roots, so it cannot express `writable_roots=[]`.
  0.180.0 adds `--effort` for `model_reasoning_effort` and `--web-search` for `web_search`, and still reads both keys from `-c`, each with a deprecation warning of the form above; its `exec --help` offers no flag for the other four.
- **Pins and disables, on the carriers amicus selects.**
  The same run, built from that binary's own `exec --help` as a run builds it: `--effort=<value>` where the help declares `--effort`, `-c model_reasoning_effort` elsewhere (#803), and likewise `--web-search=disabled` or `-c web_search="disabled"` (#805).
  It must get past config loading without either key's deprecation warning, so a binary that deprecates the key without declaring the flag, or declares a flag it then refuses, fails here.
  The probe above leaves the help unread and so keeps every pin on its `-c` key: that is what a run sends when its help probe fails, and it is the only check that the key is still admitted.
  "Declares" means the flag heads an option row of the help, read by `preflight.parse_declared`; 0.180.0's help also names `--effort` inside `--remote`'s description, and a mention there does not count.
  `app-server` skips the legacy-key check, so `--print-startup-config` showing a key accepted says nothing about `exec`; only the `exec` probe here answers that.
  If a release drops a pin from the list or removes `-c` altogether, follow the fallback in ADR 0007's addendum rather than moving the key into a config file.
- **Strict-config grammar.**
  An unknown key in a `-c` override and an unknown key in the scratch `config.toml` must each still produce a form `parse_strict_config_rejection` parses with the right origin and key.
  The file form starts with `STRICT_CONFIG_ERROR_PREFIX`; the override form is the older `STRICT_CONFIG_ERROR_PREFIX` line ending in `STRICT_CONFIG_OVERRIDE_ORIGIN_PHRASE`, or, from 0.177, the line starting `STRICT_CONFIG_OVERRIDE_PREFIX_0_177` and ending in `STRICT_CONFIG_OVERRIDE_ORIGIN_PHRASE_0_177`.
  As a positive control, `--strict-config --ignore-user-config` beside that same bad file must get past config loading.
  If the wording moves, a pin drift degrades from `cli_contract_changed` to a generic `nonzero_exit`: the run still fails, but the diagnosis is lost.
- **Invalid-value and retired-setting grammars.**
  An invalid value, such as `-c 'sandbox_mode="yolo"'`, must still parse with `parse_invalid_config_value`, and a retired setting, such as `-c 'approval_policy="untrusted"'`, must still parse with `parse_unsupported_config_setting`.
  The invalid value is also sent after `-c model_reasoning_effort`, as a run with a reasoning effort carries it where the help does not declare `--effort`: 0.180 prints its deprecation warning for that key ahead of the rejection, and `parse_invalid_config_value`, which otherwise requires the message to be the whole of stderr, must read past it.
  A line of that kind in any other wording, or for a key outside `OVERRIDE_DEPRECATION_WARNING_FLAGS`, is not read past, so it fails this probe and the pins probe; add it to that table only as observed.
  The same invalid value written to the scratch `config.toml` must parse with `parse_invalid_config_file_value`, alone and on a run that carries `-c model_reasoning_effort`: under `--strict-config` codex reports a value in a file by file, line and column, with an excerpt of the source and no key, which is a different message from the override form's.
  That parser reads the location and what codex expected, and nothing from the excerpt, which is the user's own text.
  It was observed for `unknown variant` and `invalid type` on 0.152.0, 0.179.0 and 0.180.0; the probe sends the first.
- **Contract-drift grammar.**
  An unknown flag and an invalid `--sandbox` value must still match `CONTRACT_DRIFT_STDERR_PATTERNS`, so `is_contract_drift` classifies them.
- **Login status.**
  Logged-out `codex login status` must be unchanged, and if you can observe the logged-in forms without pasting them anywhere, they must still carry `LOGIN_METHOD_CHATGPT` or `LOGIN_METHOD_API_KEY`.

Encode only phrasings seen in real output, and never a guessed one.

### Checks that read the notes and the source

- **Flag meaning.**
  A flag `--help` still lists may have changed behavior, and a change in meaning is a guarantee change even though the name held, so treat it like a removal.
  Read the notes for anything touching the flags in `ALWAYS_SEND_FLAGS`: `--sandbox`, `--ignore-user-config`, `--ignore-rules`, `--ephemeral`, `--output-last-message` and `--output-schema` carry the guarantees.
- **Sandbox values.**
  `VALID_SANDBOXES` must still exist with the same boundaries, and no default path may emit `danger-full-access` or any `--dangerously-bypass-*` (`FORBIDDEN_SURFACE_PHRASES`).
  If the notes touch the sandbox, re-read `WORKSPACE_WRITE_SCOPE_FACT` and `READ_SCOPE_FACT` against them.
  `READ_SCOPE_FACT` is a ceiling claim, so if a release did confine reads the disclosure would be over-broad rather than unsafe, and the response is to re-probe before narrowing anything.
  Also diff upstream's complete `SandboxWorkspaceWrite` struct (`codex-rs` `config/src/types.rs`) between the previous checked release tag and the new one.
  At `rust-v0.180.0`, as at `rust-v0.179.0`, `rust-v0.177.4`, `rust-v0.174.0`, `rust-v0.172.0`, `rust-v0.171.0`, `rust-v0.169.0`, `rust-v0.167.0`, `rust-v0.166.0`, `rust-v0.165.0`, `rust-v0.164.0` and `rust-v0.163.0`, it has four fields: `writable_roots` and `network_access`, which amicus pins, and `exclude_tmpdir_env_var` and `exclude_slash_tmp`, which amicus leaves alone because they only narrow the writable scope.
  An added field, or a changed type or default on any of the four, is a finding to read for widening behavior, because a new widening key would arrive unpinned.
- **Implicit context.**
  `SKILLS_DISCOVERY_FACT` and `SKILL_BODY_FACT` describe what codex loads with no flag at all: `AGENTS.md` files and discovered skills.
  `--help` cannot see this surface, so read the notes for any change to instruction-file or skill loading, and re-check the disclosure where one appears.
- **Structured output.**
  amicus sends `--output-schema` on `codex exec`; confirm the notes do not change how the final message is held to it.
- **Event and result surface.**
  `USAGE_EVENT_MARKERS` and the result extraction in `src/amicus/backends/codex/normalize.py` read the `--json` stream tolerantly, so a renamed usage or session field degrades metadata silently instead of failing.
  If the notes touch the JSONL events, inspect a real stream, and record a lost field in `CHANGELOG.md` as a conscious call.
- **Failure classification.**
  Reconcile any new auth, capacity or rate-limit wording the notes mention against `AUTH_FAILURE_PATTERNS`, `MODEL_AT_CAPACITY_PATTERN` and `RATE_LIMIT_PATTERNS`, using observed output only.
  That includes the phrase `is_usage_limit` reads to tell a plan usage limit from an ordinary rate limit, and the relative delay `parse_retry_after_ms` reads.
  The clock time a usage limit states for its reset is the exception, and is not reconciled (#821): do not re-observe the phrase, and do not change `parse_usage_limit_reset`'s date, clock or zone grammar when its format moves.
  A reset phrase the grammar no longer reads is accepted as "delay unknown": the error keeps its code, its `inspect_and_retry` step and the absence of a `retry_after_ms`, and loses only the echoed time.
- **New capabilities.**
  Scan the `Commands:` section of `codex --help` for new subcommands, `exec --help` for new flags, and `features list` for new features.
  A release's most relevant new surface is often there rather than in a flag the contract already sends.
  Adopting one is a separate, deliberate change, never part of a version bump.
- **Carriers.**
  AGENTS.md rule 18 exempts Codex's `-c developer_instructions` argv token only while no other channel for developer instructions is known.
  The formal re-check happens before every release (`docs/RELEASING.md`), but if these notes add such a channel, say so in the PR and open an issue, because the exemption no longer holds.

### Checks that spend

Each run below spends a trivial request, so run them when the notes touch the sandbox, config precedence or reasoning effort, and say in the PR when they were not run.
They guard the case `--strict-config` cannot see: a key that keeps its name while its meaning, default or accepted values change.

- **Memories and web search (zero-spend, not in `compare`).**
  amicus disables the `memories` feature and pins `web_search` to `disabled` on every run (#805).
  Neither is a tool the wire capture's controls can see removed in a scratch home, so check them by hand when the release notes touch memories, web search or the `-c` legacy list: point a run built by `cli.build_exec_command` at a loopback fake Responses server, as `scripts/capture_codex_wire_tools.py` does, and read the request body.
  For memories, enable the feature in the scratch `config.toml`, put a marker string in `$CODEX_HOME/memories/memory_summary.md`, and confirm the body carries the marker without `--disable memories` (the positive control) and not with it.
  Repeat with `memory_tool = true` under `[features]`, the feature's legacy alias, which codex applies after `memories`: with only `--disable memories` the marker was back on all three releases, and `--disable memory_tool` beside it removed it against the alias in `config.toml`, the alias and the feature together with `memories.use_memories = true`, and an operator's `--enable memory_tool` or `-c features.memory_tool=true`.
  `features list` shows no alias, so read `features/src/legacy.rs` at the new tag for an alias added to a feature amicus disables, and add it to `FEATURE_ALIASES`.
  For web search, use a model slug with no catalog metadata, whose request carries a top-level `web_search` tool by default, and confirm the tool is absent with the pin while `web_search = "live"` in `config.toml`, the same in a profile file, `tools.web_search = true`, and `--enable` of each `web_search*` feature are each set.
  On 0.152.0, 0.179.0 and 0.180.0 all of that held with the `-c` key, and on 0.180.0, the only one of the three with the flag, with `--web-search=disabled` too, which there also beat a later `-c web_search="live"`.
  A user's own invalid `web_search` or `features.memories` value is reported in the file form, by file and line, on all three, so the override form naming `web_search` can only be amicus's pin.
  Neither pin reaches a layer codex ranks above the command line: a legacy `managed_config.toml`, from a file or MDM, sits over session flags in `config/src/loader/README.md` at rust-v0.180.0, and `core/src/config/managed_features.rs` replaces a configured feature with one the requirements pin.
  Both were observed on 2026-12-26 (#812) on 0.152.0, 0.171.0, 0.179.0 and 0.180.0, and the requirements cases on 0.170.0 too, with files under `/etc/codex` written as root in a throwaway Linux container, logged out, against the same fake server; the MDM forms were not tested.
  In `requirements.toml`, `[features] memories = true` or `memory_tool = true` brings the marker back despite both disables, and where the two disagree `memory_tool` wins.
  `app-server --print-startup-config` prints such a pin in `configRequirements.requirements.featureRequirements`, under the name the administrator wrote, and `null` there when requirements exist and pin no feature; `contract.parse_managed_requirements` reads it and amicus refuses the run as `feature_pin_overridden`.
  Requirements cannot override the web-search pin: `allowed_web_search_modes = ["live"]` is printed as `["live","disabled"]` and `[]` as `["disabled"]`, and neither run offered the tool.
  In `managed_config.toml`, `web_search = "live"` puts the tool back with live access and `memory_tool = true` brings the marker back, while `memories = true` alone does not, because amicus's own `memory_tool` disable still applies after it; the startup-config probe shows none of the three.
  `codex --disable … features list`, with the five disables a run sends, prints the state codex resolves for each feature after every layer, on all four releases, and makes no model request (#812, #815).
  Its `memories` row read `true` for the requirements pin of either name and for `memory_tool = true` in `managed_config.toml`, and `false` for `memories = true` alone there and for a requirements pair where `memory_tool = false`, which is what the request carried in each case.
  A requirements pin of `remote_plugin`, `sleep_tool` or `goals`, and `remote_plugin = true` in `managed_config.toml`, turned that row `true` too, while a user or project `config.toml` and an operator's `--enable` did not.
  With the requirements pin, a run built by `cli.build_exec_command` offered `clock.sleep` again despite the disables on 0.171.0, 0.179.0 and 0.180.0, for models of each release's own bundled catalog, and on 0.152.0 for models of 0.171.0's catalog, since its own holds none that is offered the tool.
  It offered the three goal tools again on 0.171.0, 0.179.0 and 0.180.0; 0.152.0 offered them to no model captured, pinned or not.
  What `remote_plugin` turns on needs a login and was not observed.
  `contract.parse_resolved_features` reads those rows before every run, on every supported release, and amicus refuses the run as `feature_pin_overridden` when `memories` or `remote_plugin` resolves on (`REFUSED_WHEN_ENABLED`), or when the listing cannot be read.
  It does not refuse for `sleep_tool` or `goals`, which `amicus_backends` discloses instead: the run's own deadline bounds a sleep, codex refuses `create_goal` under `--ephemeral`, and a refusal would stop every codex run for an organization that pins either on.
  `features list` wrote nothing into a fresh `CODEX_HOME`, takes no `--profile`, and with a `config.toml` codex cannot load it exits 1 with `Error: failed to load bootstrap configuration` on stderr and the file quoted after it, which amicus reports as `user_config_rejected` without the quote.
  A `-c` override whose value codex refuses prints that same first line, then `Caused by:` and the indented serde message and key line, on 0.152.0, 0.171.0 and 0.180.0, and from 0.175.0 on (0.175.0 to 0.180.0 observed) an unknown `-c` key prints the unknown-field sentence alone, where 0.152.0 and 0.171.0 to 0.174.0 accept the key and leave it to `exec`; `contract.parse_features_probe_override_rejection` reads the key, and a key `AMICUS_CODEX_EXTRA_ARGS` set is reported as `extra_args_rejected`.
  With a `CODEX_HOME` codex cannot write to, 0.152.0, 0.171.0 and 0.180.0 printed `WARNING: proceeding, even though we could not create PATH aliases: Permission denied (os error 13)` ahead of either message, and the parser reads past that one line, error included.
  codex names a dotted key it does not know only up to the first segment it does not know, `-c bogus_key_zz.sub=1` as `bogus_key_zz` and `-c tui.bogus_zz.deeper=1` as `tui.bogus_zz`, and a release that does not refuse `-c model_verbosity.sub=1` as an unknown key refuses its value and names `model_verbosity`, so a key codex names is also the operator's when it is a dot-boundary ancestor of one they set.
  A key below one they set is not: with `network_access = 5` under `[sandbox_workspace_write]` in a scratch `config.toml` and `-c sandbox_workspace_write={exclude_slash_tmp=true}`, `features list` named `sandbox_workspace_write.network_access` on 0.152.0, 0.171.0 and 0.180.0, which is the file's entry and not the override's.
  Repeat the dotted key, the read-only `CODEX_HOME` and that file case on a new minor.
  On a new minor, repeat the rows above with files under `/etc/codex` as root in a throwaway container, and confirm that each row still agrees with the request: the marker for `memories`, and the tool catalog from `scripts/capture_codex_wire_tools.py` for `sleep_tool` and `goals`.
  The legacy layer's `web_search` is the one setting neither probe shows, so the egress fact on `amicus_backends` still discloses that gap.
  It can be read without a spend: an `app-server` stdio session that sends `initialize` and then `config/read` with `includeLayers` returned the effective `web_search`, its origin and every layer on all four.
  amicus does not do that yet: the server answers only while stdin stays open, which amicus's runner does not support, and it is a full app-server start that filled a fresh `CODEX_HOME` with state databases and bundled skills, whose behavior when logged in was not measured.
  That session's `config.features` is the merged configuration before requirements and aliases are applied, so it is no substitute for `features list`.
  The probe takes neither `--profile` nor `--ignore-user-config`, while `codex exec` bootstraps its cloud policy with both (`exec/src/lib.rs` at rust-v0.180.0), so a run with either can load another policy than the one checked; that is read from source, not observed, and disclosed.
  On a new minor, repeat the requirements cases, with the unpinned run as the positive control.
  The key does not beat a later `-c` of the same key, which is why `AMICUS_CODEX_EXTRA_ARGS` refuses it.
  What a catalog model in code mode is offered inside its `exec` tool was not read, and a model that needs a login to list was not captured.
- **Reasoning effort.**
  Effort has two carriers, chosen per run from the installed codex's `exec --help`: `--effort=<value>` as one token where the help declares `--effort` (0.180 and later), and `-c model_reasoning_effort=…` (`MODEL_REASONING_EFFORT_CONFIG_KEY`), TOML-string-encoded, everywhere else, which includes a help probe that failed (#803).
  The key is the fallback because every supported minor reads it and 0.152 and 0.179 reject the flag as `unexpected argument '--effort' found`; the flag is preferred because 0.180 calls the key deprecated and a later release may stop reading it.
  The value is attached because clap refuses a separate value that starts with a hyphen, and an attached one passes whatever it holds.
  With a valid model and a bogus effort, the run must fail with both `REASONING_EFFORT_REJECTION_MARKERS` in bracketed form, which proves the carrier is still read; run it once per carrier the new release offers, building the argv with `cli.build_exec_command` so the probe sends what a run sends.
  On 0.180.0 both carriers drew ``[ReasoningEffortParam] [reasoning.effort] [invalid_enum_value] Invalid value: 'bogus-zzz'.`` in a 400 `invalid_request_error`, and both were classified `invalid_reasoning_effort`.
  amicus picks the carrier from a help text cached for `HELP_CACHE_TTL_SECONDS` and read again at once when the executable's path, inode, size or modification time changes, so swap the binary in place and confirm the next run's argv follows the new help.
  Neither carrier validates the level locally on 0.180.0: a bogus value passes argument parsing and config loading on both, and only an empty one is refused at startup (`reasoning_effort must not be empty`), which amicus refuses itself as `invalid_reasoning_effort` before any model-bearing codex run; a model policy check may already have read `exec --help`.
  If a release starts validating the level in clap, its refusal reaches `contract.is_effort_flag_value_rejection`, which reads only the opening `error: invalid value '…' for '--effort <LEVEL>'` that 0.180.0 prints for the empty value; confirm the wording still matches.
  0.180's `--effort` takes precedence over the `-c` key, and it refuses the flag given twice, so amicus sends exactly one carrier per run.
- **Approval-policy pin.**
  `-c 'approval_policy="never"'` (`APPROVAL_POLICY_CONFIG_KEY`) rides every model-bearing run, so an approval policy or `approvals_reviewer` in the user's config or profile cannot grant an escalation (#650).
  The zero-spend check above proves only that the key and value still load.
  Whether the pin wins over a profile that sets another policy and `approvals_reviewer = "auto_review"` is a paid probe: run it under rule 5 only when the maintainer asks.
  `codex exec --json` emits no approval-decision event, so ask for a command that needs escalation, such as a write outside the workspace and both temp roots, and judge each run by that command's `exit_code` and whether its effect exists afterward, never the model's prose.
  Run it twice: unpinned, where the reviewer must grant the escalation (the positive control, without which a blocked pinned run proves nothing), and pinned, where it must be declined.
  From 0.180.0 an eligible `workspace-write` session with no reviewer configured defaults to the automatic one, so the unpinned run may need no profile at all; the default applies only under a policy that routes to that reviewer, `on-request` or granular (`routes_approval_policy_to_guardian` in `ext/guardian-reviewer/src/routing.rs` at `rust-v0.180.0`), which the pinned `never` is not.
  Managed requirements that disallow `never` override the pin with a startup warning (`apply_requirement_constrained_value` at `rust-v0.174.0`, `rust-v0.177.4`, `rust-v0.179.0` and `rust-v0.180.0`); re-read that path upstream, since the disclosure names this exception.
  Before every run that passes amicus's own local checks (an invalid `AMICUS_CODEX_EXTRA_ARGS`, for one, is refused first), amicus reads the composed requirements with `codex -c 'approval_policy="never"' app-server --print-startup-config` (#672), waived only for a `codex --version` that parses as older than 0.170 (`REQUIREMENTS_PROBE_MIN_VERSION`), and refuses the run as `approval_pin_overridden` when `configRequirements.requirements.allowedApprovalPolicies` is a list without `never`, or when the probe fails, times out or prints another shape, with the one exception described two lines below.
  A legacy `managed_config.toml` that sets `approval_policy` surfaces in that same list: with `approval_policy = "on-request"` in `/etc/codex/managed_config.toml` the probe printed `["on-request"]` on 0.170.0, 0.171.0, 0.179.0 and 0.180.0, and on 0.171.0 and 0.180.0 it still did with a `requirements.toml` beside it that allowed both `never` and `on-request`, so that layer is refused the same way; repeat that case on a new minor.
  On a new minor, confirm `app-server --help` still lists the flag, that it still starts no thread and makes no model request (`app-server/src/startup_config.rs`), and that the JSON path and the `never` spelling (`AskForApproval` in `app-server-protocol`) are unchanged; `contract.parse_managed_requirements` reads them, and `featureRequirements` beside them.
  The probe loads `config.toml` before it composes anything, so on 0.170 and later a file codex cannot load ends the probe before `exec` ever sees it: exit 1, `Error: startup configuration unavailable` on stderr, and on stdout one JSON object whose `error.data` holds `reason: "configLoad"`, `filePath`, `line`, `column` and `detail` (observed on 0.171.0, 0.179.0 and 0.180.0 for an unknown variant, a wrong type and a TOML syntax error).
  `contract.parse_startup_config_load_failure` reads `reason`, `filePath` and `line` and never `detail` or `message`, which quote the file, and the run is refused as `user_config_rejected` naming the location (#804); any other failing shape still refuses as `approval_pin_overridden`, with the one exception on the next line.
  An operator's `-c` override codex refuses ends the probe the same way with `filePath`, `line` and `column` all null: for `-c model_verbosity=bogus` the `detail` was the serde message and an ``in `model_verbosity` `` line on 0.171.0 and 0.180.0, and for `-c bogus_key_zz=1` it was the unknown-field sentence of the strict-config override form from 0.178.0 on (0.178.0 to 0.180.0 observed), while 0.171.0 to 0.177.0 accepted that key here; `contract.parse_startup_probe_override_rejection` reads only the key from `detail`, and where that key is one `AMICUS_CODEX_EXTRA_ARGS` set, spelled the same, or a dot-boundary ancestor of one, the run is refused as `extra_args_rejected`.
  Repeat both overrides on a new minor, and repeat `model_verbosity = "bogus"` in a scratch `config.toml` beside `-c model_verbosity=low`, which let `features list` succeed on 0.152.0, 0.171.0 and 0.180.0 and this probe on 0.171.0 and 0.180.0: that is what makes a refusal naming the operator's key the operator's, and `sandbox_workspace_write = "bogus"` in the file beside `-c sandbox_workspace_write.network_access=true`, which both probes also accepted on those releases, does the same for an ancestor of it; a managed layer setting the same key to a refused value was not observed.
  Confirm that shape on a new minor with `sandbox_mode = "yolo"` in a scratch `config.toml`: no `compare` probe covers it.
- **Workspace-write network pin.**
  `-c sandbox_workspace_write.network_access=false` (`WORKSPACE_WRITE_NETWORK_ACCESS_CONFIG_KEY`) closes egress against a user config file or profile that opens it.
  In a subshell with a scratch `CODEX_HOME` holding a copy of `auth.json`, removed by an `EXIT` trap, set `network_access = true` in both `config.toml` and a profile, then ask codex to run `curl` against a public URL three times: with no pin, which must reach the network (the positive control), with the pin, and with the pin and the profile, which must both be blocked.
  Judge each run by the `command_execution` item's `exit_code` in the `--json` stream, never the model's prose.
  Write the profile as its own file, `$CODEX_HOME/<name>.config.toml`, selected with `-p <name>`: codex 0.169.0 refuses `-p <name>` at startup while `config.toml` still holds a legacy `[profiles.<name>]` table, so a probe written that way never reaches the pin.
- **Workspace-write writable-roots pin.**
  `-c 'sandbox_workspace_write.writable_roots=[]'` (`WORKSPACE_WRITE_WRITABLE_ROOTS_CONFIG_KEY`) gets the same three runs, with the config naming a writable root under `$HOME`, a separate pre-absent target file per run, and the target directory removed in the same `EXIT` trap.
  The target must sit outside the workspace and both temp roots, because `workspace-write` already permits `/tmp` and `$TMPDIR`, and a target there passes every run vacuously.
  Judge each run by whether the file exists afterward, never by what the model or the command reported.

## 4. Update the contract and the files around it

Add the new minor to `SUPPORTED_VERSIONS`.
amicus keeps every minor it has checked, and the set is advisory: a version outside it warns on `amicus_backends` and never blocks.
Remove an older minor only as a deliberate decision of its own, never as part of adding one.

Start by searching the whole tree for the previous minor, such as `grep -rFn 0.163 src tests docs CHANGELOG.md`, and reconcile every hit; `-F` keeps the dot literal.
The usual places are:

| File | What changes |
|------|--------------|
| `src/amicus/backends/codex/contract.py` | `SUPPORTED_VERSIONS`; the version list in the `MODEL_RUN_DISABLED_FEATURES` comment; any flag, sandbox, grammar or event drift step 3 found; `KNOWN_MODEL_SLUGS` only when a slug in it is no longer served or the release needs a new default, as step 2's "The served model catalog" says |
| [`docs/CODEX-CLI-VERSIONS.md`](CODEX-CLI-VERSIONS.md) | Add a row naming the comparison version, checks performed, omissions and unobserved controls |
| `tests/test_codex_contract.py`, `tests/test_codex_config.py` | the literals that stand for the supported set or the current version |
| `docs/codex-help/<new-version>/` | the capture, written by `uv run python scripts/check_backend_compat.py --write` or by step 2's `compare --write` from the binary you verified, so the next upgrade can authenticate its baseline against it |
| `CHANGELOG.md` | an entry under `## [Unreleased]` |

Leave the release version literals alone; AGENTS.md rule 19 moves them only in a `chore(release):` PR.

## 5. `FINGERPRINT` and breaking changes

A codex upgrade usually changes nothing an MCP client can observe.
Adding a minor, refreshing a warning, adding a signature for an existing error code and updating tests or docs all leave the discovery surface unchanged, so `FINGERPRINT` stays.

A codex change moves it only when you carry the change into amicus's surface, touching a category in `FINGERPRINT_COVERS` (`src/amicus/schemas/fingerprint.py`).
Then AGENTS.md rule 10 applies: bump `FINGERPRINT` and regenerate the pins under `tests/fixtures/` in their own commit.
After the bump, `uv run python scripts/regenerate_fingerprint_pins.py` writes every pin it moves (each profile's manifest snapshot, `tests/fixtures/fingerprint_pins.json` and, when its output changed, the wire-shape snapshot) and prints the diff to review before you commit.
It refuses unless `FINGERPRINT` has advanced past its value at the merge-base with `origin/main`, and `--check` only reports stale pins without writing.
It does not move `RESULT_FORMAT`, the result-format snapshot or the discovery-cost budget: it reports their drift, and each stays a deliberate decision of its own.
Whether that change is also breaking is a separate question, and `CHANGELOG.md`'s lead defines the **Breaking** and **Surface** labels.

## 6. Verify and open the PR

```sh
uv run python scripts/check_backend_compat.py   # codex now passes the version check
```

Then run the gate, which AGENTS.md rule 2 defines.
The live gate, `tests/test_codex_live.py`, is the end-to-end proof against the new binary, but it spends quota, so it runs only under AGENTS.md rule 5, when the maintainer asks; a support PR that did not run it says so.
A logged-in run of the new binary, the live gate included, rewrites the models cache, so run step 2's `check_codex_model_shapes.py` again afterwards; a support PR whose run of it exited 3 says the served shape was not observed for the new version.

Title the PR `chore(backends): support codex-cli <major>.<minor>` and close the tracking issue from it.
Its body says what was checked and against which version, what was not checked, and the gate's result, as #294 and #353 do.

## Gotchas this procedure guards against

- A flag stays in `--help` while its meaning changes, which only step 3 can catch.
- A guarantee-bearing flag disappears and someone moves it to `HELP_GATED_FLAGS` to quiet the failure, which silently drops the guarantee; an `ALWAYS_SEND_FLAGS` failure fails loud by design.
- A help formatting change produces a false parser result, so confirm a `FAIL` or `FLAGS DIFFER` against the raw `--help` text before acting on it.
- A stderr wording change makes a genuine contract break classify as `nonzero_exit`, or a broad pattern such as `429` masks a more specific cause.
- A JSONL change moves error text or usage keys, and tolerant parsing degrades the metadata without failing.
- A surface nobody captured reads as unchanged because nobody looked; the comparison against the previous binary is what lets you ask a question the captures do not already answer.
- A long-lived amicus server caches `codex exec --help` for `HELP_CACHE_TTL_SECONDS`, so after an in-place upgrade it re-probes only once that lapses; restart it when validating.
