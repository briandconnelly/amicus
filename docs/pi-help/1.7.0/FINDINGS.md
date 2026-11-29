# pi 1.7.0 — amicus evidence

Captured 2026-11-29 on the maintainer's machine by running the binary, to check the latest pi release against the 1.6 contract (issue #595).
No model call was made, and the live suite was not run.

## What the captures show

- `pi-version.txt`: `1.7.0`.
- `pi-help.txt`: from `pi --help` with the resource-suppression flags, as for 1.6.0 and 1.6.1.
  Against `../1.6.1/pi-help.txt` it differs in three places: `--session-dir` now says what it overrides, a new `--agent-dir` flag overrides `PI_CODING_AGENT_DIR`, and `PI_TELEMETRY` is gone from the environment-variable list.
  amicus sends neither `--session-dir` nor `--agent-dir`; every flag the amicus contract sends is still advertised with the same text, and the `--thinking` vocabulary is unchanged.
  A trailing blank line was stripped from the capture, as for 1.6.0.
- `list-models-shape.txt`: the first four lines of `pi --list-models kimi-k3` with the suppression flags; trailing whitespace was stripped.
  The columns are unchanged; the `model` column is wider because the full listing now includes `moonshotai/kimi-k3.1-pro:batch`, and the catalog now lists kimi-k3's output limit as `32K`.
- `pi auth check --json --no-refresh --model openrouter/moonshotai/kimi-k3` printed `{"status":"ready","provider":"openrouter","authType":"oauth"}` and exited 0, the shape amicus reads.

## Source compared with 1.6.1

Both releases were installed side by side by pi's own installer, and these were compared on 2026-11-29.

- Every line of `dist/core/agent-session.js` in `@earendil-works/pi-coding-agent` that names `auto_retry_start`, `compaction_start`, `compaction_end` or `willRetry`, the events the spend cap gates on (#454), is identical.
- `usage.cost.totalFromProvider` is still set to `true` only in `dist/utils/openrouter-cost.js` of `@earendil-works/pi-ai`.
- `formatTokenCount` in `dist/cli/list-models.js` is identical, so `amicus.backends.pi.models.tokens` decodes the same format.
- `getSupportedThinkingLevels` and `clampThinkingLevel` in `dist/models.js` of `@earendil-works/pi-ai` are identical, so ADR 0052's reading still holds.

## The RPC model listing

`echo '{"type":"get_available_models"}' | pi --mode rpc --no-session` with the suppression flags, from an empty scratch directory and the maintainer's own configuration, printed one `response` line for `get_available_models` with `success: true`.
Its 419 rows carried only top-level keys and `cost` keys that `../1.6.0/rpc-models-shape.txt` already lists; per-row counts were not recorded.

## What was not tested

- `tests/test_pi_live.py` was not run, so no paid call has exercised 1.7.0.
- The zero-spend probe on issue #423 was not repeated, so the flags' effects are inferred from the unchanged help.
- No `find` comparison of `~/.pi` was taken.
