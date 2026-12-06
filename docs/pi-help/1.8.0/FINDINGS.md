# pi 1.8.0 — amicus evidence

Captured 2026-12-05 on the maintainer's machine by running the binary, to check the latest pi release against the 1.7 contract (issue #612).
No model call was made, and the live suite was not run.

## What the captures show

- `pi-version.txt`: `1.8.0`.
- `pi-help.txt`: from `pi --help` with the resource-suppression flags, as for 1.7.0.
  It is byte-identical to `../1.7.0/pi-help.txt`, so every flag the amicus contract sends is still advertised with the same text, and the `--thinking` vocabulary is unchanged.
  A trailing blank line was stripped from the capture, as for 1.7.0.
- `list-models-shape.txt`: the first four lines of `pi --list-models kimi-k3` with the suppression flags; trailing whitespace was stripped.
  It is identical to `../1.7.0/list-models-shape.txt`.
- `pi auth check --json --no-refresh --model openrouter/moonshotai/kimi-k3` printed `{"status":"ready","provider":"openrouter","authType":"oauth"}` and exited 0, the shape amicus reads.

## Source compared with 1.7.0

Both releases were installed side by side by pi's own installer, and these were compared on 2026-12-05.

- Every line of `dist/core/agent-session.js` in `@earendil-works/pi-coding-agent` that names `auto_retry_start`, `compaction_start`, `compaction_end` or `willRetry`, the events the spend cap gates on (#454), is identical.
- `usage.cost.totalFromProvider` is set to `true` in `dist/utils/openrouter-cost.js` of `@earendil-works/pi-ai`, as before, and now also in `dist/api/openrouter-images-shared.js`.
  The new site sets it only beside a `usage.cost` that OpenRouter's images endpoint reported, so the flag still marks a provider-reported cost, which is what `amicus.backends.pi.budget` reads it as.
- `formatTokenCount` in `dist/cli/list-models.js` is identical, so `amicus.backends.pi.models.tokens` decodes the same format.
- `getSupportedThinkingLevels` and `clampThinkingLevel` in `dist/models.js` of `@earendil-works/pi-ai` are identical, so ADR 0052's reading still holds.

## The RPC model listing

`echo '{"type":"get_available_models"}' | pi --mode rpc --no-session` with the suppression flags, from the maintainer's own configuration, printed one `response` line for `get_available_models` with `success: true`.
Its 419 rows carried only top-level keys and `cost` keys that `../1.6.0/rpc-models-shape.txt` already lists; per-row counts were not recorded.

## What was not tested

- `tests/test_pi_live.py` was not run, so no paid call has exercised 1.8.0.
- The zero-spend probe on issue #423 was not repeated, so the flags' effects are inferred from the unchanged help.
- No `find` comparison of `~/.pi` was taken.
