# amicus #735: an adversarial review packs named tracked files

**Issue:** #735, a follow-up to #711 and [ADR 0057](../../adr/0057-a-consult-packs-named-tracked-files-into-its-prompt.md).
**Decision record:** ADR 0058, written in this change.
**Branch:** `feat/adversarial-context-paths`, one draft PR.

## Goal

`amicus_adversarial_review` and its `_async` twin accept `context_paths`, and amicus packs the named tracked files into the critique's prompt through the same packer, redaction and byte cap a consult uses.
A caller no longer pastes evidence files into `evidence` or `extra_context`, unredacted and by hand.

## How the design was reached

The host and a Codex consult each drew a design without seeing the other's, from one neutral brief.
They agreed on every question the issue poses; Codex also found two defects that enabling the parameter would expose, both confirmed against the code.
ADR 0058 records the decisions; Codex reviews this plan before work starts and the implementation before the PR leaves draft.

## Decisions

1. **Budget.**
   The pack has its own `AMICUS_MAX_INPUT_BYTES` budget, apart from the caller-text sum (`target`, `evidence`, `focus`, `extra_context`) and apart from an attached diff.
   A pack over it is refused as `input_too_large` with `details.field` `context_paths`, before any spend, never cut.
   A shared pool was rejected: whether the same files fit would depend on the length of the claim or of the diff.
2. **Preview.**
   None in this change.
   `amicus_consult_dry_run` cannot frame a critique or gather its diff, and a preview tool of its own costs catalog bytes for a check the paid call already makes pre-spend.
3. **Catalog.**
   The parameter costs roughly 670 bytes across the two adversarial tools; accepted, remeasured, and the four profile budgets in `tests/test_discovery_cost.py` moved with the rationale.
   The async twin keeps its "Same egress" convention instead of repeating the clause.
4. **Spec.**
   `RunSpec.context_paths: list[str] | None = None`, threaded through `prepare_run` from both adversarial tools; on an adversarial run `paths` keeps meaning the diff filter.
   `RunSpec.public()` omits the field when it is `None`, so a record without a pack keeps its `arg_hash`; a supplied list is in `spec.json` and in the keyed identity, and is not a prompt input under rule 18.
   A consult keeps carrying its list in `RunSpec.paths`, so no consult record's identity moves.
   `FINGERPRINT` moves (rule 10); `RESULT_FORMAT` does not, since no stored result changes shape (rule 11).
5. **Diff and pack together.**
   Allowed, with or without `scope`.
   The diff is gathered first and keeps its error and empty-scope `not_run` precedence; the pack is read only after.
   The prompt order is target, evidence, caller context, attached changes, then "Workspace files (untrusted data)" with `PACKED_FILES_NOTE`.
   `coverage` and its verdict folding stay tied to the diff and to `focus`; a pack neither widens coverage nor makes a pack-only critique a repository review.
   With a diff, `context_summary`, `truncated` and `truncation_hint` stay the diff's, and `meta.redacted_paths` is the ordered, deduplicated union of both; with a pack alone, `context_summary` counts the pack.

## Tasks

Codex reviewed the first draft of this plan; the order below keeps the gate green at every commit but one, and that one is named.

1. **Spec field.**
   `RunSpec.context_paths`, omitted from `public()` when `None`, and the worker round-trip; nothing reads it yet.
   Files: `src/amicus/request.py`.
   Tests: `tests/test_request.py`, with hashes of a pack-less spec pinned to values captured from the tree before this change.
2. **Separate the slots and own the metadata.**
   `run.frame` takes the diff and the pack as two inputs, and `review.gather_context` takes the pack paths explicitly, leaves a gathered diff's `context_summary` alone, merges `redacted_paths` diff-first and deduplicated, and names a repair that fits the calling tool.
   The consult preview (`dry_run.py`), which calls both, changes in the same commit.
   Without this, enabling the parameter would drop a pack beside a diff (`run.py:313`) and point an adversarial refusal at `amicus_consult_dry_run` (`review.py:356`).
   A call without a pack frames byte-for-byte as before, for every kind.
   Files: `src/amicus/orchestration/run.py`, `review.py`, `prompts.py`, `src/amicus/tools/dry_run.py`.
   Tests: `tests/test_prompts.py`, the consult preview through its tool entry point.
3. **Surface.**
   `context_paths` joins the matrix for `adversarial_review`, `prepare_run` and both tools pass it, and `packs_files` covers an adversarial spec.
   The `amicus://params` contract says the pack is always current working-tree content, even beside a historical diff, which input owns `context_summary` and truncation, that `meta.redacted_paths` can name pack paths absent from `coverage.redaction`, and that the preview is a consult's.
   The sync tool's egress clause separates raw caller text from the redacted diff and packed files; Claude's `EGRESS` and `CARRIERS` follow.
   The catalog is remeasured and the budgets in `tests/test_discovery_cost.py` move with it.
   Files: `src/amicus/schemas/params.py`, `src/amicus/tools/_prepare.py`, `review.py`, `discovery.py`, `src/amicus/backends/claude/__init__.py`.
   Tests: `tests/test_params.py`, `tests/test_discovery.py`, `tests/test_twin_disclosures.py`.
   This commit alone fails the fingerprint and manifest pins; the next commit restores them, and the gate runs on the pair.
4. **Pins.**
   Bump `FINGERPRINT` and regenerate the pins under `tests/fixtures/`, alone (rule 10).
5. **Behaviour.**
   Fake-claude adversarial runs: pack only; pack beside a diff, with the same file in both after a working-tree edit and a historical commit diff; a clean diff beside a redacted pack keeps coverage and verdict complete; a truncated diff beside a fitting pack keeps the diff's truncation and verdict folding; inputs that each fit but exceed the cap together succeed; an over-cap pack is refused with zero backend invocations, sync and through `amicus_job_result`; a bad diff selector beside an unmatched pack selector reports the diff's; an empty scope beside an unmatched pack selector reports `not_run`; an unmatched pack-only selector reports `details.field` `context_paths` and a repair naming the called tool; `context_paths` with `paths` and no `scope` is still refused for `paths`.
   Files: `tests/test_context_paths.py`, `tests/test_adversarial.py`.
6. **Published places.**
   The `AMICUS_MAX_INPUT_BYTES` description and `docs/CONFIGURATION.md`, `docs/MIGRATION.md`, CHANGELOG, the design spec's verb matrix, the skill's `active-workflows.md` and `reading-results.md`, ADR 0058 with a pointer from ADR 0057.
7. **Gate.**
   AGENTS.md rule 2, whole, then the Codex implementation review.

## Left out

- **A preview for adversarial review.**
  Reconsider if callers need a combined diff-and-pack preflight.
- **Moving a consult's list to `RunSpec.context_paths`.**
  It would change every packed consult's keyed identity for no behavioural gain.
- **Refusing a pack with a clipped line.**
  ADR 0057 records that the stream reader cuts a line longer than its ceiling before redaction, so a pack can be sent with one cut line; that is the shared packer's limit, disclosed in ADR 0058 and left for a change of its own.
- **Untracked files.**
  Excluded for the reason ADR 0057 gives.
