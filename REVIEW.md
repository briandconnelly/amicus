# Code review guidance

What a reviewer of an amicus pull request, human or agent, should look for and how to report it.
`AGENTS.md` holds the rules every contributor and reviewer works under; read it before reviewing if it is not already in context.
This file adds review practice on top of `AGENTS.md` and does not restate its rules; "Rule N" means item N under "Rules" in `AGENTS.md`.

## How to report

1. Give every defect a concrete input, state or sequence that produces the wrong outcome; if you cannot construct one, label the finding a question, not a bug.
2. Put one issue in each finding, and say whether it blocks merging.
3. When a finding enforces a numbered rule, name the rule number; when it enforces a convention only the surrounding code establishes, describe the pattern the change breaks instead.
4. Rank findings by severity:
   - **Blocking**: a correctness bug the change introduces, a rule-18 leak of a prompt input, a contract change without its `FINGERPRINT` or `RESULT_FORMAT` bump, a security, isolation or cleanup defect, a violation of any `AGENTS.md` rule not marked non-blocking below, or prose that contradicts the code it ships with.
   - **Non-blocking**: a real but low-impact issue, a missing test for an untested branch, a weak mock-only test, a missing `CHANGELOG.md` entry for user-visible behaviour, a rule-16 line-layout violation, or an unclear name.
   - **Pre-existing**: a bug whose impact the change leaves unchanged; report it separately and never block on it.
     A change that exposes an existing bug to new callers or inputs widens its impact, and that widening is the change's own regression.
5. Do not report what CI (`.github/workflows/test.yml`, which runs the rule-2 gate plus Actions pinning/auditing and the marketplace-pointer check) reports on its own: lint, format, type, import-boundary and test failures, and Markdown claims a test already pins.
   CI runs on every supported Python version and is authoritative; focus on the gaps noted below that CI does not catch.
6. Do not report style preferences the code base does not already follow, and do not ask for refactors outside the diff.

## What never to propose as a fix

- A new or widened contract the pull request did not already change: a tool name, parameter, description claim, error code, value enum, result envelope, or persisted result shape.
  The surface categories are `FINGERPRINT_COVERS` in `src/amicus/schemas/fingerprint.py`.
  A new contract is a design decision for a milestone plan or the maintainer, so state the concern and say it needs a decision.
  Asking that a contract the pull request does change match its implementation, its plan and its stated intent is a correction, and is in scope.
- A hand edit to a generated file: the `*_snapshot.json`, `manifest_snapshot.<profile>.json`, `*_differentials.json` and `fingerprint_pins.json` files under `tests/fixtures/`, `docs/CONFIGURATION.md` (rendered by `scripts/render_configuration_doc.py`), or `uv.lock`.
  For `uv.lock` the regeneration command is `uv lock` (rule 19); for the others, the test that guards the file names it.
  If a generated file looks wrong, say which source of truth it disagrees with.
  `tests/fixtures/fakebackend/` is source for the wheel-seam test and is edited by hand.
- Lowering the coverage floor, marking a test `integration` to dodge it, or loosening the guard in `tests/conftest.py`.
- An edit to a sibling checkout (rule 17).

## Where to look hardest

### Prompt inputs (rule 18)

Trace every new or changed path a value from `INPUT_FIELDS` (`src/amicus/request.py`) can take: log lines, exception messages and error envelopes, `repair` hints, subprocess argv, temp files, every job record file including `result.json`, committed fixtures and host captures.
Trace `result.json` too: rule 18's output exemption covers the backend's answer and the result built from it, not a prompt input that amicus copies into an envelope it stores there.
Before flagging, read rule 18's exemptions in `AGENTS.md` itself and check the path against every condition they set.
Do not treat a backend's `CARRIERS` string as an exemption by itself: a PR that adds a prompt-bearing file and lists it there still breaks rule 18 unless every condition in the rule holds.
Flag every path rule 18 does not exempt, including derived prompt text such as a truncated preview or a digest.
The digests of prompt text allowed today are these `sha256` uses, each only in the place named:
- the `sha256` recorded beside an id, in place of the prompt text, in a committed host capture or eval;
- the `arg_hash` the idempotency index stores (`src/amicus/jobs/idempotency.py`), computed from `RunSpec.identity()`, whose `inputs_digest` is an intermediate value that is not itself written anywhere;
- the `instructions_append` fingerprint (`InstructionsFingerprint`) in a result's `meta`.

Flag any of them written to a new destination, such as a log line, even when an existing helper computes it.

### Agent-visible contract (rules 10 and 11)

- For a contract-semantic change in any `FINGERPRINT_COVERS` category, compare `FINGERPRINT` with the base branch and check that it moved, and that the regenerated pins land in their own commit (rule 10).
  CI does not check the bump: `tests/test_manifest.py` compares the surface only with the fixtures in the same checkout, so pins rewritten without a bump pass.
- Check `RESULT_FORMAT` in both directions (rule 11): bump it when a stored `result.json` shape changes in a way an older reader's closed schema could reject (including a new `Meta` field in `src/amicus/schemas/envelope.py` unless declared `Field(exclude=True)`), and flag an unneeded bump for bookkeeping elsewhere in a job record because it makes existing results unreadable.
- Check that description text says only what the code does: a claimed default, limit, retention period or guarantee must match the source in the same pull request.
- Check that error envelopes stay machine-actionable: a stable `code`, the right `backend`, and, where the code's contract supplies a `repair`, one a caller can actually follow.
  Codes in `NO_CORRECTIVE_CALL` (`src/amicus/errors.py`) omit `repair` by design; do not ask for one.

### Jobs and delivery

- Scrutinize any change to `src/amicus/jobs/delivery.py` (the chokepoint for every stored result, where a schema gap reaches every client).
- Check `src/amicus/jobs/` for races and partial writes (staging file then rename in the same directory), TTL and per-workspace cap accounting, idempotency-key replay versus conflict, and cancellation that leaves a worker or worktree behind.

### Subprocesses and worktrees

- Flag any change that bypasses `src/amicus/sdk/`'s subprocess runtime, stream capping, redaction or path-alias sanitizing, or reads an uncapped stream.
- Check `src/amicus/orchestration/` for throwaway-worktree cleanup on every exit path (including timeout and cancel) and verify nothing is ever applied to the caller's tree.
- Verify `amicus_job_export_diff` writes only a new file at the caller's path and never overwrites an existing one.
- Flag any backend plugin under `src/amicus/backends/<id>/` that works around import-linter's server-layer boundary via a late import or a duplicated helper.

### Releases (rules 19–24)

- `scripts/check_release_state.py`, `scripts/record_live_gate_evidence.py`, `scripts/release.py`, `.github/workflows/publish.yml` and `docs/RELEASING.md` implement rules 19–24 together; check that a change to one keeps the others true.
- Flag any wording that presents the rule-20 record as proof that the live gates ran (rule 23).
- Flag a release PR that touches `.claude-plugin/marketplace.json` (rule 24; CI checks pointer consistency, not whether the PR is a release PR).

### Workflows and governance

- Under `.github/workflows/`, CI checks that each `uses:` has a full SHA and a version comment, and that nothing uses `pull_request_target` (rules 14 and 15).
  Check what CI does not: that a new or changed SHA is the commit its version comment names in that action's own repository (rule 14), and that `.github/workflows/publish.yml` does not weaken `verify`, decouple `pypi` from `verify`, or move a release check behind the `pypi` environment approval (rule 22).
- Flag any change to `.github/**`, `AGENTS.md`, `CLAUDE.md` or `REVIEW.md` inside a milestone pull request (rule 9).
- Flag a commit or PR title outside the types and scopes of `scripts/check_commit_message.py` (rule 12), or a new scope without updating that script in the same pull request (rule 13).
- Flag a closing keyword (`Closes`, `Fixes`, `Resolves`) on a partial fix (rule 26).

### Tests

- Verify that each added or changed test would fail if the behaviour under test broke; flag any test that would still pass if that behaviour broke (do not list passing tests in the review).
- Outside `-m integration`, flag any test that passes only with a real backend CLI on `PATH` or spends quota; unit tests drive `tests/support/fake_codex.py` and the other fakes, while the live gates (`tests/test_*_live.py`) use real CLIs under `-m integration` by design (rules 5 and 20).
- Flag as non-blocking a test that asserts on a mock's call rather than on observable behaviour when observable behaviour is available.

### Documentation

- Check every claim in prose that describes code (a tool description, docstring, README section, `CHANGELOG.md` entry, ADR, skill file) against the source in the same pull request.
- Under `docs/`, flag a paragraph that wraps one sentence across several lines, or puts two on one line (rule 16, non-blocking); the gate's check is heuristic and misses both in places.
- Flag as non-blocking a change that alters user-visible behaviour without a `CHANGELOG.md` entry under `## [Unreleased]`.
- Flag prose that cites a superseded ADR as though it still governs.

## Context

This file is the one source of review guidance for every reviewer, whichever harness or model runs the review (rule 27).
Claude code review and GitHub Copilot code review on GitHub.com both read it from the repository, and an agent that loads `AGENTS.md` reaches it through rule 27.
The repository keeps no harness-specific copy, so Copilot code review run in an IDE, which reads only `.github/copilot-instructions.md`, works without this guidance.
