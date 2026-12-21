# pi 1.11.0 — amicus evidence

Captured 2026-12-21 on the maintainer's machine by running the binary, to check the latest pi release against the 1.10 contract (issue #785).
No model call was made, and the live suite was not run.

`~/.pi/agent/models.json` was present when the captures ran.
For the model they used, `openrouter/moonshotai/kimi-k3`, it applied one override: `maxTokens` set to `32000`, which matches the `32K` max-out the listing shows.

## What the captures show

- `pi-version.txt`: `1.11.0`.
- `pi-help.txt`: from `pi --help` with the resource-suppression flags, as for 1.10.0.
  It is byte-identical to `../1.10.0/pi-help.txt`, so every flag the amicus contract sends is still advertised with the same text, and the `--thinking` vocabulary is unchanged.
  A trailing blank line was stripped from the capture, as for 1.10.0.
- `list-models-shape.txt`: the first four lines of `pi --list-models kimi-k3` with the suppression flags; trailing whitespace was stripped.
  It is identical to `../1.10.0/list-models-shape.txt`.
- `pi auth check --json --no-refresh --model openrouter/moonshotai/kimi-k3` printed `{"status":"ready","provider":"openrouter","authType":"oauth"}` and exited 0, the shape amicus reads.

## Source compared with 1.10.0

The npm tarballs of `@earendil-works/pi-coding-agent` and `@earendil-works/pi-ai` at 1.10.0 and 1.11.0 were unpacked side by side and compared on 2026-12-21; pi-coding-agent 1.11.0 depends on pi-ai 1.11.0.

- Every line of `dist/core/agent-session.js` in `@earendil-works/pi-coding-agent` that names `auto_retry_start`, `compaction_start`, `compaction_end` or `willRetry`, the events the spend cap gates on (#454), is identical.
- The sites in `@earendil-works/pi-ai`'s `dist/` JavaScript that set or pass `usage.cost.totalFromProvider` are the same files and statements as in 1.10.0; only the line number in `dist/models.js` moved.
- `dist/cli/list-models.js`, which holds `formatTokenCount`, is identical, so `amicus.backends.pi.models.tokens` decodes the same format.
- `getSupportedThinkingLevels`, `clampThinkingLevel` and `calculateCost` in `dist/models.js` of `@earendil-works/pi-ai` are identical, so ADR 0052's reading still holds.
- `dist/cli/args.js`, `dist/migrations.js` and `dist/modes/print-mode.js` in `@earendil-works/pi-coding-agent` are identical, so flag parsing, the `.pi/commands/` rename and print mode are unchanged.

## Changes that reach an amicus run

- pi retries one more failure: Claude 5.6's `schema_enforcement_failed` stop reason.
  `dist/api/anthropic-messages.js` maps it to `stopReason: "error"`, and `dist/utils/retry.js` lists it as retryable, so the retry is announced by `auto_retry_start` and the spend cap still gates it.
- When Claude rejects a strict tool schema for a keyword outside JSON Schema, pi resends the request with non-strict tools inside the same call, as it already did for the strict-tool limits.
  That resend emits no event amicus gates on; it follows a request the provider refused as invalid.
- The file tools now take a path as written: a leading `@` is kept, and Unicode spaces are replaced only when the path as written names nothing.

## The RPC model listing

`echo '{"type":"get_available_models"}' | pi --mode rpc --no-session` with the suppression flags, from an empty scratch directory and the maintainer's own configuration, printed one `response` line for `get_available_models` with `success: true`.
Its 417 rows carried no key path that `../1.6.0/rpc-models-shape.txt` does not already list, and every row's `type` was `chat`, although 1.11.0 lets `models.json` declare decision and image models.
No such entry was configured, so whether one would be listed was not tested.

## What was not tested

- `tests/test_pi_live.py` was not run, so no paid call has exercised 1.11.0.
- The zero-spend probe on issue #423 was not repeated, so the flags' effects are inferred from the unchanged help and argument parser.
- No `find` comparison of `~/.pi` was taken.
