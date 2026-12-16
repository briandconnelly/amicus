<!-- Generated from REVIEW.md by scripts/render_copilot_instructions.py; do not edit.
     Edit REVIEW.md, then run
     `uv run python scripts/render_copilot_instructions.py --write`. -->

# Code review guidance

What a reviewer of an amicus pull request, human or agent, should look for and how to report it.
`AGENTS.md` holds the rules every contributor and reviewer works under; this file adds review practice on top of it and does not restate it.
"Rule N" means item N in the numbered list under "Rules" in `AGENTS.md`.
This file is the one source of review guidance for every reviewer, whichever harness or model runs the review (rule 27).
`.github/copilot-instructions.md` is a copy generated from it for GitHub Copilot, which reads only that path; a test fails the gate when the copy is stale.

## How to report

1. Give every defect a concrete input, state or sequence that produces the wrong outcome; if you cannot construct one, label the finding a question, not a bug.
2. Put one issue in each finding, and say whether it blocks merging.
3. When a finding enforces a numbered rule, name the rule number; when it enforces a convention only the surrounding code establishes, describe the pattern the change breaks instead.
4. Rank findings by severity:
   - **Blocking**: a correctness bug the change introduces, a rule-18 leak of a prompt input, a contract change without its `FINGERPRINT` or `RESULT_FORMAT` bump, a weakened release or test guard (rules 6, 20–24), or prose that contradicts the code it ships with.
   - **Non-blocking**: a real but low-impact issue, a missing test for an untested branch, an unclear name.
   - **Pre-existing**: a bug whose impact the change leaves unchanged; report it separately and never block on it.
     A change that exposes an existing bug to new callers or inputs widens its impact, and that widening is the change's own regression.
5. Do not report what the gate (rule 2) reports on its own: lint, format, type, import-boundary and test failures, and Markdown claims a test already pins.
   CI runs the gate on every supported Python version and is authoritative.
6. Do not report style preferences the code base does not already follow, and do not ask for refactors outside the diff.

## What never to propose as a fix

- A new or widened contract the pull request did not already change: a tool name, parameter, description claim, error code, value enum, result envelope, or persisted result shape.
  The surface categories are `FINGERPRINT_COVERS` in `src/amicus/schemas/fingerprint.py`.
  A new contract is a design decision for a milestone plan or the maintainer, so state the concern and say it needs a decision.
  Asking that a contract the pull request does change match its implementation, its plan and its stated intent is a correction, and is in scope.
- A hand edit to a generated pin: the `*_snapshot.json`, `manifest_snapshot.<profile>.json`, `*_differentials.json` and `fingerprint_pins.json` files under `tests/fixtures/`, or `uv.lock`.
  The test that guards each pin names the command that regenerates it; if a pin looks wrong, say which source of truth it disagrees with.
  `tests/fixtures/fakebackend/` is source for the wheel-seam test and is edited by hand.
- Lowering the coverage floor, marking a test `integration` to dodge it, or loosening the guard in `tests/conftest.py`.
- An edit to a sibling checkout (rule 17).

## Where to look hardest

### Prompt inputs (rule 18)

This is the highest-value check in the repository.
The prompt inputs are the fields in `INPUT_FIELDS` (`src/amicus/request.py`).
Trace every new or changed path a value from one of them can take: log lines, exception messages and error envelopes, `repair` hints, subprocess argv, temp files, every job record file including `result.json`, committed fixtures and host captures.
Trace `result.json` too: the output exemption below covers the backend's answer and the result built from it, not a prompt input that amicus copies into an envelope it stores there.
Before flagging, read rule 18's exemptions in `AGENTS.md` itself and check the path against every condition they set.
A backend's native carrier is exempt only when all of rule 18's conditions hold, not merely because it appears in that backend's `CARRIERS` string; a PR that adds a prompt-bearing file and lists it there still breaks the rule unless the rest hold too.
Test-authored literal prompts are exempt, and so is backend output kept on the job record, plus a delegate's diff written, at a caller's request, to the one new file that caller names.
What the repository commits of an answer that repeats a prompt stays bound.
Flag every path the rule does not exempt, including text derived from a prompt such as a truncated preview or a hash that is not `sha256`.

### Agent-visible contract (rules 10 and 11)

- A change to a tool description, schema, error code, enum, capability text or the server instructions moves `FINGERPRINT`, with pins regenerated in their own commit.
- A change to the shape of a stored `result.json` that an older reader's closed schema could reject moves `RESULT_FORMAT`; a new `Meta` field (`src/amicus/schemas/envelope.py`) a stored result carries counts unless it is `Field(exclude=True)`.
  Bookkeeping elsewhere in a job record does not, and an unneeded bump makes existing results unreadable, so flag one in either direction.
- Check that description text says only what the code does: a claimed default, limit, retention period or guarantee must match the source in the same pull request.
- Error envelopes must stay machine-actionable: a stable `code`, the right `backend`, and, where the code's contract supplies a `repair`, one a caller can actually follow.
  Codes in `NO_CORRECTIVE_CALL` (`src/amicus/errors.py`) omit `repair` by design; do not ask for one.

### Jobs and delivery

- `src/amicus/jobs/delivery.py` is the chokepoint for every stored result; a schema gap there reaches every client.
- Look for races and partial writes in `src/amicus/jobs/` (staging file then rename in the same directory), TTL and per-workspace cap accounting, idempotency-key replay versus conflict, and cancellation that leaves a worker or worktree behind.

### Subprocesses and worktrees

- `src/amicus/sdk/` owns the subprocess runtime, stream capping, redaction and path-alias sanitizing; a change that bypasses them, or reads an uncapped stream, is a defect.
- `src/amicus/orchestration/` creates and removes throwaway worktrees and gathers diffs: check cleanup on every exit path, including timeout and cancel, and that nothing is ever applied to the caller's tree.
- `amicus_job_export_diff` writes a new file at the caller's path and must never overwrite one.
- A backend plugin under `src/amicus/backends/<id>/` must not reach into the server layer; import-linter enforces the boundary, but a reviewer should catch a workaround such as a late import or a duplicated helper.

### Releases (rules 19–24)

`scripts/check_release_state.py`, `scripts/record_live_gate_evidence.py`, `scripts/release.py`, `.github/workflows/publish.yml` and `docs/RELEASING.md` implement rules 19 to 24 together; check that a change to one keeps the others true.
Flag any wording that presents the rule-20 record as proof that the live gates ran (rule 23).
A release PR must not touch `.claude-plugin/marketplace.json` (rule 24).

### Workflows and governance

- Under `.github/workflows/`, check rules 14, 15 and 22 and name the one a change breaks.
- A change to `.github/**`, `AGENTS.md` or `CLAUDE.md` inside a milestone pull request breaks rule 9.
- A commit or PR title outside the types and scopes of `scripts/check_commit_message.py` breaks rule 12, and a new scope needs that script changed in the same pull request (rule 13).
- A closing keyword on a partial fix breaks rule 26.

### Tests

- For each added or changed test, name the change to the code under test that would turn it red; flag a test with none.
- Outside `-m integration`, a test that passes only with a real backend CLI on `PATH`, or that spends quota, is a defect; unit tests drive `tests/support/fake_codex.py` and the other fakes.
  The live gates under `-m integration` (`tests/test_*_live.py`) need the real CLIs by design (rules 5 and 20).
- A test that asserts on a mock's call rather than on observable behaviour, when observable behaviour is available, is weak; say so as non-blocking.

### Documentation

- Check every claim in prose that describes code (a tool description, docstring, README section, `CHANGELOG.md` entry, ADR, skill file) against the source in the same pull request.
- Under `docs/`, flag a paragraph that wraps one sentence across several lines, or puts two on one line (rule 16); the gate's check is heuristic and misses both in places.
- A change that alters user-visible behaviour without a `CHANGELOG.md` entry under `## [Unreleased]` is a non-blocking finding.
- A superseded ADR is history, not current policy; flag prose that cites one as though it still governs.
