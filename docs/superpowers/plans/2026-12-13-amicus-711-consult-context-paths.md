# amicus #711: a consult packs named tracked files

**Issue:** #711.
**Decision record:** [ADR 0057](../../adr/0057-a-consult-packs-named-tracked-files-into-its-prompt.md).
**Branch:** `feat/consult-context-paths`, one draft PR.

This is not a milestone under AGENTS.md rule 7; the plan exists because the maintainer asked for one.

## Goal

A caller names tracked files in `context_paths`, and amicus packs them into a consult's prompt, redacted, so a large-context model reads a tree in one request.
The guidance-only alternative the issue names was weighed and set aside: it narrows what a backend fetches, and a backend that fetches at all still re-sends what it has read on every later model call.

## How the design was reached

The host and a Codex consult each drew a design without seeing the other's, from one neutral brief.
The comparison, and which side each decision took, is in ADR 0057.

## Tasks

1. **Pack.**
   `gitdiff.gather_tree` renders `git diff <empty tree> -- <paths>` through the existing redacting accumulator and refuses an entry that matches no tracked file.
   Files: `src/amicus/orchestration/gitdiff.py`.
   Tests: the packer section of `tests/test_context_paths.py`.
2. **Run.**
   `review.gather_context` maps the pack to a `DiffResult` or a zero-spend envelope (`invalid_paths`, `not_a_git_repo`, `git_unavailable`, `input_too_large`), `_compose` calls it for a consult that named paths, and the consult prompt gains a "Workspace files" section.
   Files: `src/amicus/orchestration/review.py`, `run.py`, `prompts.py`.
   Tests: the prompt and paid-consult sections of `tests/test_context_paths.py`.
3. **Surface.**
   `context_paths` joins the parameter matrix for `consult`, with its contract at `amicus://params`, and both consult tools pass it as `RunSpec.paths`.
   Files: `src/amicus/schemas/params.py`, `src/amicus/tools/consult.py`.
4. **Preview.**
   `amicus_consult_dry_run` and `ConsultDryRunResult`, registered first among the free tools.
   Files: `src/amicus/tools/dry_run.py`, `tools/__init__.py`, `tools/discovery.py`, `schemas/results.py`, `server.py`.
   Tests: the preview section of `tests/test_context_paths.py`.
5. **Published places.**
   The backends' egress text, the `AMICUS_MAX_INPUT_BYTES` description and `docs/CONFIGURATION.md`, README, CHANGELOG, the skill and ADR 0057.
6. **Pins.**
   Bump `FINGERPRINT` and regenerate the pins under `tests/fixtures/` in a commit of their own (rule 10).
   `RESULT_FORMAT` stays: no stored result changes shape (rule 11).
7. **Gate.**
   AGENTS.md rule 2, whole.

## Left out

- **Untracked files.**
  A glob would sweep in files nobody chose to send, and a consult has no `coverage` to disclose it in.
- **A tool-less mode for pi.**
  pi 1.10 offers `--no-tools`; wiring it changes the pi CLI contract and its help gating, and is a change of its own.
- **`amicus_adversarial_review`.**
  It already attaches a diff by `scope`; whether it should also take a tree is a separate question.
- **A budget of its own.**
  The pack shares `AMICUS_MAX_INPUT_BYTES`; a separate variable is the maintainer's call, since it sets what one call may cost by default.
- **A snapshot or a changed-during-read disclosure.**
  A consult has nowhere to report one.
