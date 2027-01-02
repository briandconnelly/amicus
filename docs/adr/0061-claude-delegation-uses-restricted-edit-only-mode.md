# ADR 0061: Claude delegation uses restricted edit-only mode

**Status:** Accepted (2027-01-01)

## Context

After adversarial reviews were widened to Codex and Pi (ADR 0040 amendment), `amicus_delegate`, `amicus_delegate_async`, and `amicus_delegate_dry_run` remained the only paid tools that excluded an in-tree backend (`claude`).
Claude Code's CLI (`2.1.263`–`2.1.358`, all 13 committed captures under `docs/claude-help/`) exposes `--restricted`, `--permission-prompts none`, and `--permission-mode acceptEdits`, which let headless `-p` runs edit files in a throwaway git worktree without `--dangerously-skip-permissions` and without granting shell or network tools.
A live verification spike on Claude Code `2.1.358` in both a plain repository and a linked git worktree (`git worktree add --detach`) confirmed that:

- `Edit` and `Write` inside the worktree succeed (`exit_code=0`, `subtype="success"`), and `--restricted` combines cleanly with `--safe-mode` and `--setting-sources project`.
- `Read`, `Write`, `Grep`, and `Glob` on out-of-tree paths, `Read` and `Write` through symlinks pointing outside the worktree, `Edit` on `.git/config`, and `Write` on a linked worktree's `.git` pointer file are all denied automatically without hanging.
- Sentinel `SessionStart`, `PreToolUse`, and `PostToolUse` hooks planted in both `.claude/settings.json` and `.claude/settings.local.json` do not fire under either `inherit` or `scoped` when `--restricted` is passed; a positive-control run of the same `SessionStart` hook without `--restricted` fired as expected.
- A mid-edit `--max-budget-usd` stop returns `exit_code=1`, `is_error=true`, `subtype="error_max_budget_usd"`, leaving already-written edits on disk in the worktree.
- `config_mode=bare` with `--restricted` was not live-tested because `ANTHROPIC_API_KEY` was unset on the maintainer's machine, and user-installed plugins' hooks under `inherit` or `scoped` with `--restricted` were not live-tested.

## Decision

**Claude delegation runs in fixed restricted edit-only mode.**
On `request.kind == "delegate"`, `ClaudeBackend` always sends `--restricted`, `--permission-prompts none`, `--permission-mode acceptEdits`, `--tools Read,Grep,Glob,Edit,Write`, and (help-gated defense in depth) `--disallowed-tools Bash,NotebookEdit,WebFetch,WebSearch`.
`--restricted`, `--permission-prompts`, and `--permission-mode` join `ALWAYS_SEND_FLAGS` so `amicus_backends` flags any CLI that drops them and a runtime drift surfaces as `cli_contract_changed`.
Claude cannot run shell, build, or test commands during delegation; this is a CLI permission policy rather than an OS sandbox, and `READ_ONLY_HONESTY` states both facts.

**System prompt stays constant on argv.**
`DELEGATE_GUARDRAILS` replaces `CRITIC_GUARDRAILS` on `--append-system-prompt` for `delegate`, separating the delegated task (the instruction to implement) from repository files and tool results (untrusted data) and instructing Claude never to fabricate command or test output.
`ClaudeFraming` continues to prepend `critic_stance` only to `CRITIC_VERBS`, and strips the shared `" Run available tests when useful."` sentence on `delegate` so the user-turn framing does not contradict `DELEGATE_GUARDRAILS`.

**Option interactions are explicit and pre-spend.**
`backend_options.access` and `AMICUS_CLAUDE_ACCESS` apply only to read-only verbs (`consult`, `review_changes`, `adversarial_review`); `options_for(config)` excludes `delegate` from the `access` `OptionSpec`, and an explicit `backend_options.access` on `delegate` is refused pre-spend at the tool boundary (`option_violations`, before `amicus_delegate_async` creates a job) with `ClaudeBackend.validate_request` as a backstop.
`config_mode` (`inherit`, `scoped`, `safe`, `bare`) and `max_budget_usd` (`$1.00` default, `$0.01`–`$5.00` bounds) remain configurable on `delegate`.
Because `--restricted` ignores user, project, and local settings files, `ClaudeBackend.finalize` skips workspace `hook_security_warnings` on `delegate`, while `IMPLICIT_CONTEXT_DISCLOSURE` states that managed settings still apply, managed plugins' hooks still run in every mode (`safe`, `bare`, and `--restricted` included), and user-installed plugins' hooks may still apply under `inherit` or `scoped` unless `config_mode` is `safe` or `bare`.

**Permission denials and partial diffs are surfaced honestly.**
When a `delegate` run finishes with a non-empty answer and non-empty `permission_denials`, `ClaudeBackend.finalize` emits a sanitized warning carrying the denial count and sorted tool names (never raw paths) on `meta.security_warnings`.
Both `adapter.inspect_outcome` and `cli.classify_envelope` return delegate-specific `claude_permission_error` repair guidance that never points callers at `backend_options.access`.
In `orchestration.run._with_partial`, `code == "budget_exceeded"` is included alongside `run.timed_out` and `run.stop_reason is not None` so a mid-edit Claude budget stop preserves its worktree diff as `partial` (exportable via `amicus_job_export_diff`, ADR 0054).
Other post-spawn failures (`claude_rate_limited`, `nonzero_exit`, `claude_permission_error`) remain outside `partial` capture so `partial` continues to mean a stopped run (`timeout` or `budget_exceeded`), matching `finalize.with_partial_work`.

## Consequences

- All three in-tree backends (`codex`, `claude`, `pi`) now support all four paid verbs (`consult`, `review_changes`, `adversarial_review`, `delegate`); `DelegateBackendId` widens to `BackendId` and `delegate` tools reuse `BackendParam`.
- `paid_calls_destructive` was already `True` for `claude`, so tool annotations are unchanged.
- `RESULT_FORMAT` remains `15`; `FINGERPRINT` moves to `amicus/0.1/schema-114` with regenerated pins under `tests/fixtures/`.
