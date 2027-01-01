# Contributing to amicus

Thanks for helping. Bug reports, fixes and new ideas are all welcome.

## Reporting a bug

To report a security vulnerability, follow [`SECURITY.md`](SECURITY.md) instead: do not open a public issue.

Open an issue at <https://github.com/briandconnelly/amicus/issues>. Include the error's `code`,
the `fingerprint` and `server_version` from `amicus_capabilities`, and the job id or request id
if you have one. The tracker is public, so leave out your prompts, the models' answers and
anything secret.

## Setting up

You need Python 3.11 or newer and [`uv`](https://docs.astral.sh/uv/).

```sh
uv sync
uv run prek install --prepare-hooks   # one-time local hooks
```

The hooks run checks locally on commit and push. The gate a change must pass — whose static checks
CI runs once and whose `pytest` suite CI runs on every supported Python version — is defined once,
as rule 2 in [`AGENTS.md`](AGENTS.md). Unit tests never call a real backend CLI, so they spend no
quota.

## Conventions

- Commit messages and PR titles follow [Conventional Commits](https://www.conventionalcommits.org/);
  `scripts/check_commit_message.py` lists the allowed types and scopes.
- Under `docs/`, Markdown is written one sentence per line.
- Decisions with lasting consequences are recorded as ADRs under `docs/adr/`.

[`AGENTS.md`](AGENTS.md) holds the full set of rules, written for coding agents but binding on
everyone working in the repository.

## Common tasks

| Task | Read path |
| --- | --- |
| Fix a bug or add a feature | [`AGENTS.md`](AGENTS.md) → [`REVIEW.md`](REVIEW.md) → relevant ADRs in [`docs/adr/`](docs/adr/) |
| Add a backend plugin | [`AGENTS.md`](AGENTS.md) → `src/amicus/plugin.py` → [`docs/adr/0029-the-backend-sdk-lives-in-tree.md`](docs/adr/0029-the-backend-sdk-lives-in-tree.md) and [`docs/adr/0030-the-sdk-keeps-what-a-backend-imports.md`](docs/adr/0030-the-sdk-keeps-what-a-backend-imports.md) |
| Cut a release | [`AGENTS.md`](AGENTS.md) (rules 19–24) → [`docs/RELEASING.md`](docs/RELEASING.md) |

## Finding your way around

| Question | Read |
| --- | --- |
| Architecture decisions | [`docs/adr/`](docs/adr/) |
| What a pull request reviewer checks and how to report findings | [`REVIEW.md`](REVIEW.md) |
| How a release is cut | [`docs/RELEASING.md`](docs/RELEASING.md) |
| How a new codex minor becomes supported | [`docs/UPGRADING-CODEX.md`](docs/UPGRADING-CODEX.md) |
| Which checks each supported codex CLI version received | [`docs/CODEX-CLI-VERSIONS.md`](docs/CODEX-CLI-VERSIONS.md) |
| Why each raise of the `tools/list` discovery budget was made | [`docs/DISCOVERY-BUDGET.md`](docs/DISCOVERY-BUDGET.md) |
| The timings and superseded designs behind the redaction bounds | [`docs/REDACTION-BENCHMARKS.md`](docs/REDACTION-BENCHMARKS.md) |
| Which backend CLI checks guard authority, exposure, spend or result integrity, and which are diagnostic only | [`docs/BACKEND-COMPAT-CHECKS.md`](docs/BACKEND-COMPAT-CHECKS.md) |
| How new pi, claude, fastmcp and mcp releases become issues | [`docs/WATCHING.md`](docs/WATCHING.md) |
| How long Claude Code and Codex let one tool call run, and how to re-measure it | [`docs/HOST-TOOL-TIMEOUTS.md`](docs/HOST-TOOL-TIMEOUTS.md) |
| What each route of the skill makes a host read, and what was decided from it | [`docs/SKILL-READING.md`](docs/SKILL-READING.md); re-measure with [`scripts/measure_skill_reading.py`](scripts/measure_skill_reading.py) |
| How a `FINGERPRINT` bump regenerates its test pins | [`scripts/regenerate_fingerprint_pins.py`](scripts/regenerate_fingerprint_pins.py) (its docstring) |
| Every environment variable, its meaning and default | [`docs/CONFIGURATION.md`](docs/CONFIGURATION.md) |
| Release-to-release upgrade notes | [`docs/UPGRADING.md`](docs/UPGRADING.md) |
| Migrating from archived sibling servers | [`docs/MIGRATION.md`](docs/MIGRATION.md) |
| The router skill an agent loads to call amicus | [`skills/collaborating-with-amicus/`](skills/collaborating-with-amicus/) |
| Host captures and CLI evidence | [`docs/host-captures/`](docs/host-captures/), [`docs/claude-help/`](docs/claude-help/), [`docs/codex-help/`](docs/codex-help/), [`docs/kimi-help/`](docs/kimi-help/), [`docs/pi-help/`](docs/pi-help/) |
| Past MCP surface review walks | [`docs/reviews/`](docs/reviews/) |
| Past design specs and milestone plans | git history |
