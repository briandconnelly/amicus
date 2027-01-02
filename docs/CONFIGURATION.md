# Configuration reference

Every environment variable amicus declares, rendered from its declaration in the code by `scripts/render_configuration_doc.py`; edit the declaration, not this file.
After changing a declaration, run `uv run python scripts/render_configuration_doc.py --write` and commit the result.
A value is read once at startup.
`AMICUS_ALLOW_UNSUPPORTED_PLATFORM` is the one variable read outside the declarations: an unsupported escape hatch for the POSIX startup check, left undeclared on purpose so that no reference or host passthrough advertises it.
`AMICUS_BACKENDS` is the one most installs set; see the README for where a client sets environment variables.
Former sibling names are listed in `docs/MIGRATION.md` and are not read.

## Quick reference

| Variable | Group | Default |
| --- | --- | --- |
| [`AMICUS_BACKENDS`](#amicus_backends) | Server | unset |
| [`AMICUS_TIMEOUT_SECONDS`](#amicus_timeout_seconds) | Server | `300` |
| [`AMICUS_MAX_INPUT_BYTES`](#amicus_max_input_bytes) | Server | `200000` |
| [`AMICUS_JOB_TTL`](#amicus_job_ttl) | Server | `86400` |
| [`AMICUS_JOB_MAX_SECONDS`](#amicus_job_max_seconds) | Server | `1800` |
| [`AMICUS_JOB_MAX_COUNT`](#amicus_job_max_count) | Server | `50` |
| [`AMICUS_MAX_OUTPUT_BYTES`](#amicus_max_output_bytes) | Server | `10485760` |
| [`AMICUS_MAX_DELEGATE_DIFF_BYTES`](#amicus_max_delegate_diff_bytes) | Server | `200000` |
| [`AMICUS_GIT_TIMEOUT_SECONDS`](#amicus_git_timeout_seconds) | Server | `60` |
| [`AMICUS_STATE_DIR`](#amicus_state_dir) | Server | unset |
| [`AMICUS_LOG_LEVEL`](#amicus_log_level) | Server | `WARNING` |
| [`AMICUS_LOG_FILE`](#amicus_log_file) | Server | unset |
| [`AMICUS_TASKS`](#amicus_tasks) | Server | `0` |
| [`AMICUS_SERVE_SKILL`](#amicus_serve_skill) | Server | `0` |
| [`AMICUS_TASKS_BACKEND_URL`](#amicus_tasks_backend_url) | Server | `memory://` |
| [`AMICUS_HOST_NAME`](#amicus_host_name) | Server | unset |
| [`AMICUS_ALLOW_CWD_WORKSPACE`](#amicus_allow_cwd_workspace) | Server | `0` |
| [`AMICUS_DENY_MODELS`](#amicus_deny_models) | Server | unset |
| [`AMICUS_CODEX_BIN`](#amicus_codex_bin) | Codex | unset |
| [`AMICUS_CODEX_EXTRA_ARGS`](#amicus_codex_extra_args) | Codex | unset |
| [`AMICUS_CODEX_MODEL`](#amicus_codex_model) | Codex | unset |
| [`AMICUS_CODEX_REASONING_EFFORT`](#amicus_codex_reasoning_effort) | Codex | unset |
| [`AMICUS_CODEX_ISOLATION`](#amicus_codex_isolation) | Codex | `inherit` |
| [`AMICUS_CODEX_SUPPORTED_VERSIONS`](#amicus_codex_supported_versions) | Codex | unset |
| [`AMICUS_CLAUDE_BIN`](#amicus_claude_bin) | Claude | unset |
| [`AMICUS_CLAUDE_CONFIG_MODE`](#amicus_claude_config_mode) | Claude | `inherit` |
| [`AMICUS_CLAUDE_ACCESS`](#amicus_claude_access) | Claude | `toolless` |
| [`AMICUS_CLAUDE_MODEL`](#amicus_claude_model) | Claude | unset |
| [`AMICUS_CLAUDE_REASONING_EFFORT`](#amicus_claude_reasoning_effort) | Claude | `medium` |
| [`AMICUS_CLAUDE_MAX_BUDGET_USD`](#amicus_claude_max_budget_usd) | Claude | `1.0` |
| [`AMICUS_CLAUDE_SUPPORTED_MAJORS`](#amicus_claude_supported_majors) | Claude | unset |
| [`AMICUS_PI_BIN`](#amicus_pi_bin) | Pi | unset |
| [`AMICUS_PI_MODEL`](#amicus_pi_model) | Pi | unset |
| [`AMICUS_PI_REASONING_EFFORT`](#amicus_pi_reasoning_effort) | Pi | unset |
| [`AMICUS_PI_MAX_BUDGET_USD`](#amicus_pi_max_budget_usd) | Pi | unset |
| [`AMICUS_PI_SUPPORTED_VERSIONS`](#amicus_pi_supported_versions) | Pi | unset |

## Server

### `AMICUS_BACKENDS`

Comma-separated enabled backends; unset, every in-tree backend is enabled.
Names are case-sensitive.
Unset by default.

### `AMICUS_TIMEOUT_SECONDS`

Default sync deadline (10-600).
Default: `300`.
Former names, no longer read: `CODEX_IN_CLAUDE_TIMEOUT_SECONDS`, `MOONBRIDGE_TIMEOUT_SECONDS`, `CLAUDE_IN_CODEX_TIMEOUT_SECONDS`.

### `AMICUS_MAX_INPUT_BYTES`

Byte budget applied independently to the caller-input sum, to the gathered diff (truncated on excess, not rejected) and to the files a consult's or adversarial review's context_paths pack (rejected on excess).
Default: `200000`.
Former names, no longer read: `CODEX_IN_CLAUDE_MAX_INPUT_BYTES`, `MOONBRIDGE_MAX_INPUT_BYTES`, `CLAUDE_IN_CODEX_MAX_INPUT_BYTES`.

### `AMICUS_JOB_TTL`

Seconds a terminal job record is retained.
Default: `86400`.
Former names, no longer read: `CODEX_IN_CLAUDE_JOB_TTL`, `MOONBRIDGE_JOB_TTL`, `CLAUDE_IN_CODEX_JOB_TTL`.

### `AMICUS_JOB_MAX_SECONDS`

Background job wall-clock cap (60-7200).
Default: `1800`.
Former names, no longer read: `CODEX_IN_CLAUDE_JOB_MAX_SECONDS`, `MOONBRIDGE_JOB_MAX_SECONDS`, `CLAUDE_IN_CODEX_JOB_MAX_SECONDS`.

### `AMICUS_JOB_MAX_COUNT`

Retained job records per workspace (1-1000).
Default: `50`.
Former names, no longer read: `CODEX_IN_CLAUDE_JOB_MAX_COUNT`, `MOONBRIDGE_JOB_MAX_COUNT`, `CLAUDE_IN_CODEX_JOB_MAX_COUNT`.

### `AMICUS_MAX_OUTPUT_BYTES`

Byte ceiling for a backend process's captured stdout+stderr (head+tail kept).
Default: `10485760`.
Former names, no longer read: `CODEX_IN_CLAUDE_MAX_OUTPUT_BYTES`, `MOONBRIDGE_MAX_OUTPUT_BYTES`, `CLAUDE_IN_CODEX_MAX_OUTPUT_BYTES`.

### `AMICUS_MAX_DELEGATE_DIFF_BYTES`

Byte cap for the diff a delegate returns, inline or exported (diffstat stays whole); it also sets the longest line a patch may carry, 64 KiB to 4 MiB, and a file with a longer line is withheld whole and named in meta.omitted_paths.
Default: `200000`.
Former names, no longer read: `CODEX_IN_CLAUDE_MAX_DELEGATE_DIFF_BYTES`, `MOONBRIDGE_MAX_DELEGATE_DIFF_BYTES`, `CLAUDE_IN_CODEX_MAX_DELEGATE_DIFF_BYTES`.

### `AMICUS_GIT_TIMEOUT_SECONDS`

Per-git-command timeout for diff gathering and worktrees (1-3600).
Default: `60`.
Former names, no longer read: `CODEX_IN_CLAUDE_GIT_TIMEOUT_SECONDS`, `MOONBRIDGE_GIT_TIMEOUT_SECONDS`, `CLAUDE_IN_CODEX_GIT_TIMEOUT_SECONDS`.

### `AMICUS_STATE_DIR`

Absolute directory for job records; unset, it is `$XDG_CACHE_HOME/amicus/jobs`, or `~/.cache/amicus/jobs` when `XDG_CACHE_HOME` is not an absolute path.
A delegate's private capture repository goes in a sibling named for it with `-capture` appended, such as `~/.cache/amicus/jobs-capture`.
Keep both outside `/tmp` and `$TMPDIR`: codex's sandbox can write those, and a capture repository there is no longer out of the delegate's reach.
Unset by default.

### `AMICUS_LOG_LEVEL`

Diagnostic log level (stderr).
Default: `WARNING`.
Former names, no longer read: `CODEX_IN_CLAUDE_LOG_LEVEL`, `MOONBRIDGE_LOG_LEVEL`.

### `AMICUS_LOG_FILE`

Optional file mirroring the stderr log.
Unset by default.
Former names, no longer read: `CODEX_IN_CLAUDE_LOG_FILE`, `MOONBRIDGE_LOG_FILE`.

### `AMICUS_TASKS`

`1` to register the paid sync tools with the tasks extension.
Default: `0`.

### `AMICUS_SERVE_SKILL`

`1` to serve the collaborating-with-amicus skill over the MCP skills extension; ignored under `--no-serve-skill`.
Default: `0`.

### `AMICUS_TASKS_BACKEND_URL`

Docket backend for the tasks extension (memory:// or redis://).
Default: `memory://`.

### `AMICUS_HOST_NAME`

Override the host name used in prompt framing.
Unset by default.

### `AMICUS_ALLOW_CWD_WORKSPACE`

`1` to allow falling back to the server cwd (disclosed).
Default: `0`.

### `AMICUS_DENY_MODELS`

Comma-separated `backend:glob` model denylist (backend codex, claude, pi or `*`; case-insensitive; `*` crosses `/`).
It checks the model selector amicus sends, not the model a CLI runs; a backend with rules refuses a call with no selector.
Malformed, every paid tool and dry run refuses with model_policy_invalid; a value that is an unexpanded ${...} placeholder is refused as unexpanded_env_placeholder, like any other variable.
Unset by default.

## Codex

### `AMICUS_CODEX_BIN`

Absolute path to the codex executable; used exactly as given.
Unset by default.
Former names, no longer read: `CODEX_IN_CLAUDE_CODEX_BIN`.

### `AMICUS_CODEX_EXTRA_ARGS`

Operator-only extra global codex options (-c/--config, -p/--profile, --enable/--disable, and --service-tier, --verbosity, --reasoning-summary, which need codex 0.180+) added to every paid run; allowlisted, never echoed.
An invalid value refuses every codex run.
Unset by default.
Former names, no longer read: `CODEX_IN_CLAUDE_EXTRA_ARGS`.

### `AMICUS_CODEX_MODEL`

Default model slug when a call omits `model`.
Unset by default.
Former names, no longer read: `CODEX_IN_CLAUDE_MODEL`.

### `AMICUS_CODEX_REASONING_EFFORT`

Default reasoning effort when a call omits `reasoning_effort`.
Unset by default.
Former names, no longer read: `CODEX_IN_CLAUDE_REASONING_EFFORT`.

### `AMICUS_CODEX_ISOLATION`

Default backend_options.isolation: inherit | ignore-config | ignore-rules.
Default: `inherit`.
Former names, no longer read: `CODEX_IN_CLAUDE_ISOLATION`.

### `AMICUS_CODEX_SUPPORTED_VERSIONS`

Comma-separated codex major.minor versions treated as supported (advisory).
Unset by default.
Former names, no longer read: `CODEX_IN_CLAUDE_SUPPORTED_VERSIONS`.

## Claude

### `AMICUS_CLAUDE_BIN`

Absolute path to the claude executable; used exactly as given.
Unset by default.

### `AMICUS_CLAUDE_CONFIG_MODE`

Default backend_options.config_mode: inherit | scoped | safe | bare.
Adversarial reviews default to safe even when inherit/scoped is configured, or bare when bare is configured.
Explicit per-call config_mode overrides apply.
Default: `inherit`.
Former names, no longer read: `CLAUDE_IN_CODEX_CLAUDE_CONFIG`.

### `AMICUS_CLAUDE_ACCESS`

Default `backend_options.access` for read-only verbs: toolless | readonly.
Unset, `amicus_review_changes` runs readonly and consult/adversarial_review run toolless.
Set to any value, even toolless, that value applies to every read-only verb.
Ignored on `amicus_delegate`, which always runs restricted edit-only mode.
Default: `toolless`.
Former names, no longer read: `CLAUDE_IN_CODEX_ACCESS`.

### `AMICUS_CLAUDE_MODEL`

Default model slug when a call omits `model`.
Unset by default.
Former names, no longer read: `CLAUDE_IN_CODEX_MODEL`.

### `AMICUS_CLAUDE_REASONING_EFFORT`

Default reasoning effort when a call omits `reasoning_effort`: low | medium | high | xhigh | max.
Default: `medium`.
Former names, no longer read: `CLAUDE_IN_CODEX_EFFORT`.

### `AMICUS_CLAUDE_MAX_BUDGET_USD`

Default backend_options.max_budget_usd (0.01-5.00), a best-effort stop threshold checked between model calls.
Default: `1.0`.
Former names, no longer read: `CLAUDE_IN_CODEX_MAX_BUDGET_USD`.

### `AMICUS_CLAUDE_SUPPORTED_MAJORS`

Comma-separated claude major versions treated as supported (advisory).
Unset by default.
Former names, no longer read: `CLAUDE_IN_CODEX_SUPPORTED_MAJORS`.

## Pi

### `AMICUS_PI_BIN`

Absolute path to the pi executable; used exactly as given.
Unset by default.

### `AMICUS_PI_MODEL`

Default model (`provider/id`, as `pi --list-models` prints it) when a call omits `model`.
Unset by default.

### `AMICUS_PI_REASONING_EFFORT`

Default reasoning effort when a call omits `reasoning_effort`.
Unset by default.

### `AMICUS_PI_MAX_BUDGET_USD`

Default backend_options.max_budget_usd (0.01-5.00) for pi.
Unset, the default, means no cap. amicus enforces it from pi's stream between model calls and stops a run whose spend the provider did not report, unless the call passes backend_options.budget_basis "estimate".
Unset by default.

### `AMICUS_PI_SUPPORTED_VERSIONS`

Comma-separated pi major.minor versions treated as supported (advisory).
Unset by default.
