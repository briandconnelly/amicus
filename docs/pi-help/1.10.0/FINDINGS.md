# pi 1.10.0 — amicus evidence

Captured 2026-12-13 on the maintainer's machine by running the binary, to check the latest pi release against the 1.8 contract (issue #693).
No model call was made, and the live suite was not run.
pi 1.9 was skipped: it was never installed or captured, and it stays outside the supported set (issue #677).

`~/.pi/agent/models.json` was present when the captures ran.
For the model they used, `openrouter/moonshotai/kimi-k3`, it applied one override: `maxTokens` set to `32000`, which matches the `32K` max-out the listing shows.

## What the captures show

- `pi-version.txt`: `1.10.0`.
- `pi-help.txt`: from `pi --help` with the resource-suppression flags, as for 1.8.0.
  It is byte-identical to `../1.8.0/pi-help.txt`, so every flag the amicus contract sends is still advertised with the same text, and the `--thinking` vocabulary is unchanged.
  A trailing blank line was stripped from the capture, as for 1.8.0.
- `list-models-shape.txt`: the first four lines of `pi --list-models kimi-k3` with the suppression flags; trailing whitespace was stripped.
  It is identical to `../1.8.0/list-models-shape.txt`.
- `pi auth check --json --no-refresh --model openrouter/moonshotai/kimi-k3` printed `{"status":"ready","provider":"openrouter","authType":"oauth"}` and exited 0, the shape amicus reads.

## Source compared with 1.8.0

The npm tarballs of `@earendil-works/pi-coding-agent` and `@earendil-works/pi-ai` at 1.8.0 and 1.10.0 were unpacked side by side and compared on 2026-12-13; pi-coding-agent 1.10.0 depends on pi-ai 1.10.0.

- Every line of `dist/core/agent-session.js` in `@earendil-works/pi-coding-agent` that names `auto_retry_start`, `compaction_start`, `compaction_end` or `willRetry`, the events the spend cap gates on (#454), is identical.
- The sites in `@earendil-works/pi-ai`'s `dist/` JavaScript that set or pass `usage.cost.totalFromProvider` are the same files and lines as in 1.8.0: `true` in `dist/utils/openrouter-cost.js` and `dist/api/openrouter-images-shared.js`, `false` in `dist/models.js`, and a pass-through in `dist/api/json-request.js`.
- `formatTokenCount` in `dist/cli/list-models.js` is identical, so `amicus.backends.pi.models.tokens` decodes the same format.
- `getSupportedThinkingLevels` and `clampThinkingLevel` in `dist/models.js` of `@earendil-works/pi-ai` are identical, so ADR 0052's reading still holds.

## The RPC model listing

`echo '{"type":"get_available_models"}' | pi --mode rpc --no-session` with the suppression flags, from an empty scratch directory and the maintainer's own configuration, printed one `response` line for `get_available_models` with `success: true`.
Its 420 rows carried no key path that `../1.6.0/rpc-models-shape.txt` does not already list; per-row counts were not recorded.

## What was not tested

- `tests/test_pi_live.py` was not run, so no paid call has exercised 1.10.0.
- The zero-spend probe on issue #423 was not repeated, so the flags' effects are inferred from the unchanged help.
- No `find` comparison of `~/.pi` was taken.
