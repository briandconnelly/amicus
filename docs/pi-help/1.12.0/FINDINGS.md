# pi 1.12.0 — amicus evidence

Captured 2026-12-25 on the maintainer's machine by running the binary, to check the latest pi release against the 1.11 contract (issue #794).
No model call was made for this capture, and the live suite was not run.

`~/.pi/agent/models.json` was present when the captures ran.
For the model they used, `openrouter/moonshotai/kimi-k3`, it applied one override: `maxTokens` set to `32000`, which matches the `32K` max-out the listing shows.

## What the captures show

- `pi-version.txt`: `1.12.0`.
- `pi-help.txt`: from `pi --help` with the resource-suppression flags, as for 1.11.0.
  It is byte-identical to `../1.11.0/pi-help.txt`, so every flag the amicus contract sends is still advertised with the same text, and the `--thinking` vocabulary is unchanged.
  A trailing blank line was stripped from the capture, as for 1.11.0.
- `list-models-shape.txt`: the first four lines of `pi --list-models kimi-k3` with the suppression flags; trailing whitespace was stripped.
  The columns and number formats are those of `../1.11.0/list-models-shape.txt`; the last row differs because the catalog now lists `moonshotai/kimi-k3:tee`.
- `pi auth check --json --no-refresh --model openrouter/moonshotai/kimi-k3` printed `{"status":"ready","provider":"openrouter","authType":"oauth"}` and exited 0, the shape amicus reads.

## Source compared with 1.11.0

The npm tarballs of `@earendil-works/pi-coding-agent`, `@earendil-works/pi-ai` and `@earendil-works/pi-agent-core` at 1.11.0 and 1.12.0 were unpacked side by side and compared on 2026-12-25; pi-coding-agent 1.12.0 depends on the 1.12.0 release of the other two.
The comparison read the unbundled `dist/` modules, not the minified `dist/bundle/` that the `pi` command runs.

- `dist/core/agent-session.js` in `@earendil-works/pi-coding-agent` is identical, so the events the spend cap gates on (#454) are unchanged.
- `dist/cli/args.js`, `dist/cli/list-models.js`, `dist/migrations.js`, `dist/modes/print-mode.js` and `dist/modes/rpc/rpc-mode.js` in the same package are identical, so flag parsing, the token format, the `.pi/commands/` rename, print mode and the RPC listing are unchanged.
- `dist/models.js`, `dist/utils/retry.js` and `dist/api/anthropic-messages.js` in `@earendil-works/pi-ai` are identical, so ADR 0052's reading of the thinking levels still holds, and the cost calculation and the retry list are unchanged.
- The statements in `@earendil-works/pi-ai`'s `dist/` JavaScript that name `totalFromProvider` are the same, at the same lines.
- `@earendil-works/pi-agent-core` differs only in `package.json`.

## Changes that reach an amicus run

- The `bash` tool, which only a delegate has, counts a command's timeout and reported run time from when the shell is spawned, not from after pi's own setup.
- An expired or refused Google AI Ultra sign-in now says "Please sign in again" where it said "Run /login to sign in again".
  Only that hint changed, and amicus's failure patterns match neither wording of it.
  When Google's endpoint answers 401, pi still puts the status first in the message, so amicus classifies it as `pi_auth_required` as before.
- `@earendil-works/pi-coding-agent` moves its `semver` dependency from 7.8.5 to 7.8.6, which pi's changelog describes as fixing a moderate ReDoS in version range parsing (GHSA-rfgr-cjwv-66j6).
  pi resolves the packages its settings configure at startup, before it applies `--no-extensions`, and parses an npm package's version range with `semver` there.
  The maintainer's user settings configured no packages, so the captures did not exercise that path.
- The bundled model catalog data changed for several providers, which `amicus_models` reads live from pi.

## The RPC model listing

`echo '{"type":"get_available_models"}' | pi --mode rpc --no-session` with the suppression flags, from an empty scratch directory and the maintainer's own configuration, printed one `response` line for `get_available_models` with `success: true`.
Its 443 rows carried no key path that `../1.6.0/rpc-models-shape.txt` does not already list, and every row's `type` was `chat`.

## What was not tested

- `tests/test_pi_live.py` was not run.
- The zero-spend probe on issue #423 was not repeated, so the flags' effects are inferred from the unchanged help and argument parser.
- No `find` comparison of `~/.pi` was taken.
