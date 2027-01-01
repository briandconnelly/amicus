# Agent working conventions

Rules for any agent or human working in this repository.
The rules bind; the context after them explains and points elsewhere.

## Rules

1. Use `uv` for every project and package operation (`uv sync`, `uv run <cmd>`); never pip, poetry or conda.
2. A change is done only when the gate passes:

   ```sh
   uv run ruff check . && uv run ruff format --check . && uv run ty check && uv run lint-imports && uv run pytest
   ```

3. If you touched `.github/workflows/`, also run `uv run python scripts/check_github_actions_pinning.py`, `uv run zizmor --offline .github/workflows` and `uv run actionlint` before you push.
4. Never lower the coverage floor (`fail_under` in `pyproject.toml`).
5. Never run `-m integration` tests unless the maintainer asked for it in the current session; when asked, run them as `AMICUS_REQUIRE_LIVE=1 uv run pytest -m integration --no-cov`.
6. Never weaken the guard in `tests/conftest.py` that makes the real backend binaries unreachable for unit tests.
7. Write one implementation plan per milestone and open one draft PR per plan; work that is not a milestone needs no plan, which covers a governance PR under rule 9 and a release PR under rule 19.
8. Unless you are the maintainer, never merge a PR and never approve your own PR; never commit to `main`.
9. Never change `.github/**`, `AGENTS.md`, `CLAUDE.md` or `REVIEW.md` inside a milestone plan; those change only in a PR of their own.
10. When a change touches a category in `FINGERPRINT_COVERS` (`src/amicus/schemas/fingerprint.py`), bump `FINGERPRINT` and regenerate the pins under `tests/fixtures/` in their own commit.
11. When a stored job result's shape changes, bump `RESULT_FORMAT` in the same file.
    A new field on `Meta` (`src/amicus/schemas/envelope.py`) that a stored result carries is such a change unless it is declared `Field(exclude=True)`.
12. Write commit messages and PR titles as Conventional Commits, `type(scope)?!?: subject` (scope optional, `!` marks a breaking change), with an imperative lowercase subject and no trailing period, using only the types and scopes in `scripts/check_commit_message.py`.
13. When a change needs a new commit scope, extend `scripts/check_commit_message.py` in that same change.
14. Pin every `uses:` in a workflow to a full commit SHA with the version in a trailing comment.
15. Never add a `pull_request_target` workflow.
16. Under `docs/`, write Markdown with one sentence per line, where a semicolon or a colon joins clauses into one sentence rather than ending one.
17. Never edit a sibling checkout (`~/projects/codex-in-claude`, `~/projects/moonbridge`, `~/projects/claude-in-codex`, `~/projects/pontonier`).
18. Prompt inputs — every field in `INPUT_FIELDS` (`src/amicus/request.py`): `question`, `task`, `extra_context`, `instructions_append`, `focus`, `target`, `evidence`:
    - Never write a prompt input to disk, to a worker's argv, or to a log; pass it over the worker's stdin.
    - Never commit a prompt input anywhere in this repository, including host captures and eval prompt bodies; record an id and a `sha256` instead.
    - A backend's native carrier is exempt only where no documented or observed alternative exists on the CLI release validated for the current amicus release, re-checked before every release on the rule-20 CLI versions and disclosed in `CARRIERS` on `amicus_backends` (currently Codex's `-c developer_instructions` argv token).
    - Prompt text assembled entirely from literals in a test or capture script (including `tests/fixtures/*_differentials.json`) is exempt.
    - Never apply any exemption to text copied, derived, or replayed from a prompt anyone sent, however it is stored or relabelled.
    - A backend's answer and the result amicus builds from it (its parsed fields and, for a delegate, the diff captured from the worktree) are output, not a prompt input, even where they quote or paraphrase one: keep them only on the job record (`result.json`, written through a staging file in the same directory) under the disclosed retention (`AMICUS_JOB_TTL`, per-workspace cap, `amicus_job_consume_result`), and write them to no log, argv, or other file, except a delegate's diff exported on caller request to a new, never-overwritten caller-named path; anything committed from an answer stays bound by the previous bullet wherever it repeats a prompt anyone sent.
19. Release in two PRs: land the work with version literals untouched, then open a `chore(release):` PR that updates the version literals, pins, `CHANGELOG.md`, and `uv.lock` (per `docs/RELEASING.md`) without touching `.claude-plugin/marketplace.json`; only the maintainer merges that PR and pushes the matching tag before any other work follows.
20. Never push a `v*` tag unless all live gates (`tests/test_codex_live.py`, `tests/test_claude_live.py`, `tests/test_pi_live.py`, run under rule 5 on the CLI versions `docs/RELEASING.md` requires) have PASSED on that exact commit, with those outcomes recorded by `scripts/record_live_gate_evidence.py` in `.release-evidence/live-gates.json`, which names that commit; a terminal transcript or a recollection is not a record.
    Never record that evidence until `scripts/release.py ci` passes on that commit.
    Push the tag as an annotated tag carrying that file verbatim (`git tag -a vX.Y.Z -F .release-evidence/live-gates.json --cleanup=verbatim <release-sha>`).
21. Never push a `v*` tag unless a repository ruleset restricts creation, update and deletion of `v*` tags, with no agent identity permitted to bypass it.
22. Never weaken the `verify` job in `.github/workflows/publish.yml`, never let the `pypi` job stop depending on it, and never move a release check into the `pypi` job.
23. Never describe the rule-20 record, in any document or output, as proof that the live gates ran.
24. Keep `.claude-plugin/marketplace.json` pointing (by `ref` and peeled `sha`) only to an already-published release never newer than the tree's declared version; leave it untouched in a rule-19 release PR and advance it in its own `chore(release):` PR after the new tag is published and verified (`docs/RELEASING.md`, no rule-20 evidence needed).
25. Before starting work on an issue, search for open pull requests that address it, including ones from forks (`gh pr list --state open --search "<issue number>"`); if one exists, review or help finish it, and supersede it only with the maintainer's agreement.
26. Use a closing keyword (`Closes`, `Fixes`, `Resolves`) only for a change that resolves the whole issue, and nowhere else in a commit message or PR body; reference a partial fix as `Part of #N`.
27. When reviewing a pull request, follow `REVIEW.md`, whichever harness or model runs the review, and keep review guidance only there rather than in a harness-specific file such as `.github/copilot-instructions.md`.

## Context

### What this is

One MCP server for every second-opinion model: a verb-first tool surface with the backend as a parameter, built on FastMCP and its own in-tree backend SDK, `amicus.sdk`.
The package is `amicus` under `src/`; each backend is a plugin under `src/amicus/backends/<id>/` behind the `BackendPlugin` seam in `src/amicus/plugin.py`.
`amicus.sdk` (under `src/amicus/sdk/`) is the backend-facing layer: the backend protocol and contract, the error vocabulary, annotations and preflight, the subprocess runtime with stream capping, redaction, path-alias sanitizing and a bounded JSON reader, and the conformance kit a plugin must pass before the registry will use it.
It was copied from [pontonier](https://github.com/briandconnelly/pontonier) v0.9.0, and amicus no longer depends on pontonier (ADR 0029).
ADR 0030 holds it to that role, so what only the server uses lives in the amicus package that owns it: the job store is `amicus.jobs`, worktrees and diff gathering are `amicus.orchestration`, and the fingerprint mechanics are `amicus.schemas.fingerprint`.
Import boundaries between layers are enforced by the import-linter contracts in `pyproject.toml`.
A backend's own prompt carriers (for Codex, the developer-instructions argv token and the stdin prompt) are disclosed on `amicus_backends`.
Rule 18's exemption is bounded by evidence rather than by proof, because whether a closed-source CLI offers an alternative cannot be proven, only looked for: the condition is that none was found, documented or observed, and the looking is repeated before every amicus release, on the exact CLI versions the rule-20 evidence run uses.
It is tied to the release rather than to a change in a backend's supported-version set because that set is coarse: every claude 2.x release is covered by major 2, so a new CLI release can become supported without the set ever changing.
Pi needs no exemption: it reads the prompt on stdin, amicus's argv token for it is a fixed literal rather than a prompt input, and `--no-session` leaves no session store (ADR 0047, issue #423).
Codex's argv token exists because `codex exec --help` (first observed on 0.155.1 and re-checked each release) offers the prompt on stdin and no flag for developer-role instructions, leaving `-c developer_instructions` on argv as the only option that writes nothing to disk.

### The gate

Rule 2 is the gate's single definition; other documents link here rather than restating it.
CI (`.github/workflows/test.yml`) runs the static checks once and `pytest` on every supported Python version, and is authoritative; the local hooks below are a convenience.
`pytest` excludes `-m integration` and `-m network` by default (`addopts` in `pyproject.toml`), so the gate never spends quota or runs the release checks that read PyPI and GitHub; opt into the latter with `uv run pytest -m network --no-cov`.
Rule 16 is in the gate through `pytest`: `tests/test_check_sentence_per_line.py` runs `scripts/check_sentence_per_line.py` over the committed `docs/` tree.

### How work is organized

Work is executed in a sibling worktree (`~/projects/amicus-wt-<slug>`) on a feature or fix branch; rules 7–9 govern draft PRs, merges and governance files.
Decisions with lasting consequences are ADRs under `docs/adr/`.
The "Finding your way around" table in `CONTRIBUTING.md` indexes the rest.

### Releases

The executable release procedure, version-literal list, fix-release exceptions, and the design rationale behind rules 19–24 (ADRs 0014 and 0031, `scripts/release.py`, `scripts/check_release_state.py`, and the `release tags` ruleset) live in `docs/RELEASING.md`.
Only the maintainer merges a release PR, pushes a `v*` tag, or approves the `pypi` environment deployment.

### Siblings

The four repositories named in rule 17 are deprecated and archived on GitHub, each at a final release: `codex-in-claude` 0.24.0, `moonbridge` 0.4.0, `claude-in-codex` 0.10.0 and `pontonier` 0.9.1.
amicus was ported from the first three, and `amicus.sdk` came from pontonier's `v0.9.0` tag; amicus depends on none of them (ADR 0029).
The differential fixtures under `tests/fixtures/` were captured inside the siblings' checkouts by `scripts/capture_*_differentials.py`, and each records the sibling commit it came from.
Re-running one means cloning that sibling back to the path rule 17 names and running the script inside it, as the script's docstring shows; rule 17 binds that clone like any other.

### Local hooks

`prek.toml` mirrors the gate as Git hooks; install once with `uv run prek install --prepare-hooks`.
Pre-commit runs file hygiene, ruff, ty, import-linter, the Actions pinning-and-trigger check (rules 14 and 15), the one-sentence-per-line check and `uv lock --check`; pre-push runs pytest; commit-msg runs the Conventional Commits check.

### Spend

`amicus_consult`, `amicus_review_changes` and `amicus_delegate` spend the selected backend's quota on every call, and so does the live gate in `tests/test_codex_live.py`.
Unit tests drive `tests/support/fake_codex.py` instead of the real CLI.
