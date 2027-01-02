# ADR 0058: an adversarial review packs named tracked files

**Status:** Accepted (2026-12-14)

Adds `context_paths` to `amicus_adversarial_review` and `amicus_adversarial_review_async` (issue #735), extending [ADR 0057](0057-a-consult-packs-named-tracked-files-into-its-prompt.md) from a consult to a critique.

## Context

An adversarial review attacks a plan or claim, and the evidence for it is often a set of files.
Without this change the caller pasted them into `evidence` or `extra_context`, which pulls them through the caller's own context and is not redacted.
ADR 0057 had already built a packer, a redaction path and a byte cap for a consult; the issue asked whether the same could serve a critique, and left three questions open: the budget, the preview and the catalog cost.

The design was drawn twice, independently, by the host and by a Codex consult, and the two agreed on all three.
Codex reviewed the plan before work started and the implementation before review, and the decisions below include what those reviews changed.

## Decision

**The packer, redaction and refusal are ADR 0057's, unchanged.**
Only tracked files are packed, each entry is a git pathspec that must match, the pack has its own `AMICUS_MAX_INPUT_BYTES` budget, and a pack over it is refused as `input_too_large` before any spend, never cut.

**The pack's budget is its own, apart from both the caller text and an attached diff.**
A shared pool was rejected: whether the same files fit would then depend on the length of the claim or of the diff, and a caller could not predict it.
So a call whose inputs each fit is sent even when together they exceed the cap.

**No preview.**
`amicus_consult_dry_run` frames a consult and cannot gather a critique's diff, so extending it would preview a prompt the paid call never sends.
A preview tool of its own would cost catalog bytes for a check the paid call already makes before spending: an over-cap or unmatched pack is refused with no model call.
That is worth revisiting if callers need a combined diff-and-pack preflight.

**`context_paths` is independent of `scope` and `paths`, and rides a spec field of its own.**
On an adversarial review `paths` already filters the attached diff, so the pack cannot ride `RunSpec.paths` as a consult's does.
It rides `RunSpec.context_paths`, which `RunSpec.public()` omits while it is unset, so a stored record without a pack keeps the `arg_hash` it had; a test pins those hashes to values captured before the field existed.
A consult keeps carrying its list in `paths`, so no packed consult's keyed identity moves either.
The list is a selector, not a prompt input under AGENTS.md rule 18: it is in `spec.json` and in the keyed identity, and the file content reaches the backend only on its stdin.
`FINGERPRINT` moves; `RESULT_FORMAT` does not, because no stored result changes shape.

**A pack and a diff may come together, in separate sections, and the diff owns the metadata.**
The diff is gathered first, so a diff error or an empty scope is reported before the pack is read.
The prompt keeps the attached changes where they were and adds "Workspace files" after them; the two never share one slot, which was the defect Codex found in the first design pass: the prompt builder took one attachment, so a pack beside a diff would have been dropped.
The pack is always current working-tree content, even beside a branch or commit diff, and the same file may appear in both.
`coverage`, its verdict folding, `meta.context_summary`, `meta.truncated` and `meta.truncation_hint` describe the diff alone; a pack neither widens coverage nor makes a pack-only critique a repository review.
`meta.redacted_paths` lists the diff's redactions then the pack's, each path once, so it can name pack paths that `coverage.redaction` does not.
Without a diff, `meta.context_summary` counts the pack, as a consult's does.

**What the implementation's review changed.**
Codex's review of the implementation confirmed that a record without a pack keeps its hash and that a consult frames byte for byte as before, and raised five smaller points, all taken.
The parameter contract said `meta.context_summary` counts the pack without saying "when no diff is attached"; the not-run and selector repairs told a caller to drop `scope` "to critique the target alone", which is no longer what dropping it does when files are packed; the capabilities row did not mention packed evidence; the skill did not say that `coverage` never accounts for the pack; and the test of `meta.redacted_paths` order could not fail on a reversed order, which a deliberate reversal then confirmed it now does.

## Consequences

The adversarial tools' descriptions and Claude's egress and carrier text now name packed files.
The parameter costs each adversarial tool's schema about as much as it cost each consult tool's.
An over-cap pack's repair names `amicus_consult_dry_run` only on a consult, where that preview exists.

## What this does not protect against

Everything ADR 0057 lists under the same heading applies, including the clipped-line hole: the stream reader cuts a line longer than its ceiling before it is redacted or counted, so in rare cases a pack is sent with one line cut.
Codex's plan review proposed closing it here; it is the shared packer's limit, and changing it for one verb would leave consults with the hole, so it is left for a change of its own.
A `claude` critique runs tool-less by default, so it reads only what is packed or pasted; with readonly access it can still read files that were not named.

## Amendment (2027-01-01): adversarial review preview added

The "No preview" decision and the consult-only over-cap repair note above are superseded by [ADR 0062](0062-an-adversarial-review-previews-its-diff-and-packed-files.md), which adds `amicus_adversarial_review_dry_run` and points over-cap adversarial `context_paths` refusals at it.
The independent budgets, diff-first gather order, current-working-tree packing semantics, and redaction/coverage ownership rules of this ADR remain unchanged.
