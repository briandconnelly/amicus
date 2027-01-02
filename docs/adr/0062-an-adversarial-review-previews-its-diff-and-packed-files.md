# ADR 0062: an adversarial review previews its diff and packed files

**Status:** Accepted (2027-01-01)

Adds `amicus_adversarial_review_dry_run`, a free preview tool for `amicus_adversarial_review` and `amicus_adversarial_review_async`, superseding the preview deferral and consult-only over-cap pack repair in [ADR 0058](0058-an-adversarial-review-packs-named-tracked-files.md).

## Context

After adversarial reviews were widened to Codex and Pi (ADR 0040 amendment) and delegation was enabled on Claude (ADR 0061), all three in-tree backends support all four paid verbs, leaving `amicus_adversarial_review` as the only paid verb without a free `_dry_run` preview tool.
ADR 0058 deferred a dedicated preview because of catalog wire cost, noting it was worth revisiting if callers needed a combined diff-and-pack preflight.
An adversarial review can attach an optional git diff (`scope`, `base`, `commit`, `paths`, `untracked`), optional packed tracked files (`context_paths`), both, or neither, and also resolves verb-specific defaults (such as Claude's `config_mode="safe"`), so neither `amicus_consult_dry_run` nor `amicus_review_changes_dry_run` can accurately preview it.

## Decision

**Add `amicus_adversarial_review_dry_run` as a free tool in `FREE_TOOLS`.**
It accepts the same parameters as `amicus_adversarial_review` minus execution-only parameters (`timeout_seconds`, `detail`, `idempotency_key`) and omits `instructions_append` to preserve the fixed critic stance.
It registers after `amicus_delegate_dry_run` in `src/amicus/tools/dry_run.py` and `src/amicus/tools/__init__.py`.

**Share the paid composition pipeline so previews cannot drift.**
`orchestration/run.py:compose` gathers any attached diff first, then packs any `context_paths`, builds `coverage` (always non-null, including for scopeless critiques where a nonblank `focus` still marks `coverage` as `partial`), and frames the exact prompt and schema.
When an attached `scope` gathers nothing (`not_run`), the preview returns `would_call_model=false`, `prompt_bytes=0`, validated `coverage`, and `null` `context_bytes`/`redaction`, skipping packing, framing, and backend validation just as the paid call does.
For runnable calls, the preview runs the backend's free pre-spend validation (`_refusal`) without creating a job or execution site (`WorktreeSite` or `EmptyDirSite`), so text-only critiques outside a Git repository succeed as previews on every backend.

**Result shape (`AdversarialDryRunResult`) follows ADR 0058's ownership rules.**
`coverage` is required and reflects the diff (or scopeless `focus`), `context_summary` reflects the diff when `scope` is attached else the pack, `context_bytes` and top-level `redaction` reflect the pack alone, and `meta.redacted_paths` carries the deduplicated diff-first union.
An over-cap adversarial `context_paths` refusal in `orchestration/review.py:gather_context` now points callers at `amicus_adversarial_review_dry_run`.

## Consequences

- Every paid verb now has a matching free `_dry_run` preview tool (21 tools total).
- `tools/list` grows by the measured schema size of `amicus_adversarial_review_dry_run`, recorded in `tests/test_discovery_cost.py` and `docs/DISCOVERY-BUDGET.md`.
- `RESULT_FORMAT` remains `15` (dry runs are never stored in jobs); `FINGERPRINT` moves to `amicus/0.1/schema-115` with regenerated pins under `tests/fixtures/`.
