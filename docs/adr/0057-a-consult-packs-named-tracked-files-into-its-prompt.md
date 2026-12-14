# ADR 0057: a consult packs named tracked files into its prompt

**Status:** Accepted (2026-12-13)

Adds one optional parameter, `context_paths`, to `amicus_consult` and `amicus_consult_async`, and one free tool, `amicus_consult_dry_run` (issue #711).

## Context

A broad consult on a 1M-context model read a repository through its harness's tool loop.
Every model call re-sent the accumulated context, so the run used 7.7M input tokens to read about 310k tokens of source that would have fit in one prompt.
The caller could not pack the files itself: `extra_context` would pull them through the calling agent's own context and is not redacted, and `amicus_review_changes` packs a diff, not a tree.

The design was drawn twice, independently, by the host and by a Codex consult, and the two were then compared.
Both built the parameter, the preview, the refusal of an oversized pack and the rule that every entry must match.
They differed on how files are read and redacted, on untracked files, on the budget, on what a result discloses and on a tool-less mode; the decisions below record which side each took and why.

## Decision

**The pack is git's own patch of the working tree against the empty tree.**
`git diff <empty tree> -- <paths>` renders every index entry the pathspecs match as a new-file patch holding its working-tree bytes.
The patch then takes the path a review's diff takes: the same `DiffRedactor`, the same byte accounting, the same hardened git environment.
So "the same secret redaction as gathered diffs", which the issue asks for, is literally the same code rather than a second implementation to keep in step.
A symlink is its target text and never the file behind it, a binary file is a notice without bytes, and a tracked file deleted from the working tree is absent, all by git's rendering.
The alternative was a reader of amicus's own that opens each file and feeds it to the plain-text redactor.
It was rejected because it adds a second file reader, with its own symlink, special-file and race handling, where git's is already trusted for reviews.
The objection to the diff redactor, that file text shaped like a `diff --git` header could switch its per-file state, does not reach a rendered patch: every content line arrives behind a `+`, and a test pins that.

**Only tracked files are packed.**
An untracked file is never packed, ignored or not, even when it is named exactly.
A directory or a glob is how a tree is named, and one that swept in scratch notes or local data would send them to a provider nobody chose to send them to.
A review's `untracked` policy was the alternative; it was left out because a consult has no `coverage` in which to disclose what was and was not swept in.

**Entries are git pathspecs relative to the repository's top level, and each must match.**
They take the validation a review's `paths` takes, and the same root (#684), so the surface has one rule for a path list.
An entry that matches no tracked file is `invalid_paths`, naming it: a typo that silently narrowed the pack would leave the model answering about less than was asked.
The list holds 1 to 64 entries of at most 512 characters each.

**A pack over the budget is refused, never cut.**
The pack has its own `AMICUS_MAX_INPUT_BYTES` budget, separate from the caller-text sum, as a review's diff has.
A review of a truncated diff says so in its `coverage`; a consult has none, and a model asked about a tree would answer from an arbitrary prefix of it.
So the refusal is `input_too_large`, with the pack's whole redacted size in `actual_bytes`, before any spend.
The default budget, 200,000 bytes, is smaller than the tree in the issue, so an operator who wants that case raises the variable.
That default was kept because raising it for everyone raises what one call can cost, and the issue itself asks that the files count against the input budget.

**No stored result changes shape, so `RESULT_FORMAT` does not move.**
A packed consult reports on fields `Meta` already has: `context_summary` counts the files matched and their lines, and `redacted_paths` names every file withheld or masked.
A typed pack summary on the paid result was the alternative, and would have made every stored result of the previous format unreadable for an additive change.
The preview's result is new and is never stored, so it carries the full breakdown: `context_bytes`, the cap, and `redaction` with withheld paths, masked paths and the mask count.

**`context_paths` is not a prompt input; the files' content is never stored.**
The paths ride `RunSpec.paths`, the public field a review's path filter already uses, so they are in `spec.json` and in the keyed identity, and a record written before this change keeps its `arg_hash`.
They are not added to `INPUT_FIELDS`, which AGENTS.md rule 18 enumerates.
The content is read in the worker and reaches the backend on its stdin inside the prompt, as a review's diff does; amicus writes it to no file, argv or log.
A keyed replay returns the stored answer and does not read the files again, so a caller who wants the current bytes uses a new key.

**The preview is a tool of its own.**
`amicus_consult_dry_run` takes a consult's arguments, packs and frames exactly as the paid call does, runs the backend's free pre-spend checks and starts no job.
It also previews a consult that names no files.
The paid call packs again: a preview is a measurement at one moment, not a reservation.

## Consequences

On `claude`, whose consults default to `access="toolless"`, a packed consult is already one model request.
On `codex` and `pi` the backend keeps its read tools, so it can still fetch files; the prompt tells it the packed files are whole and need no second read, which is advice and not a control.
A tool-less mode for `pi` is left for a change of its own, because it touches the pi CLI contract and its help gating.

`amicus_consult_async` returns its job handle before the files are read, so a pack refusal arrives through the job's result, as a review's gather refusal does.

`FINGERPRINT` moves: two tools gain a parameter, one tool is added, and descriptions and the instructions text change.

## What this does not protect against

Redaction is best effort and never a guarantee: it cannot recognize every credential, and it does nothing for proprietary text.
Packing is not a read boundary: a backend with file tools can read files the caller did not name, inside the workspace or outside it.
The pack is no snapshot: files that change while git reads them are read as they are at that moment, and nothing discloses it.
The byte budget is not a token budget: it neither predicts cost nor proves the prompt fits a model's context window.
Git may run a repository's configured clean filters while it compares the working tree, as it does for a `working_tree` review.
