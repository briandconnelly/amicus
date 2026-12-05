# ADR 0056: `usage.input_tokens` includes the cache on every backend

**Status:** Accepted (2026-12-04)

## Context

Issue #614 reported that `meta.usage.input_tokens` meant different things on different backends.
Codex passes OpenAI's count, which includes cache reads, so `cached_input_tokens` is a part of it.
Claude and pi report the uncached remainder, with cache reads and writes beside it, so a pi result could show `cached_input_tokens` several times larger than `input_tokens`.
The `Usage` schema said neither, so a caller comparing context size or spend across backends was off by a large factor.

pi-ai 1.7.0 subtracts the cache from `input` for every provider it supports, and treats a zero `totalTokens` as unknown in `utils/estimate.js`.
Claude's `modelUsage` reports `thinkingTokens` beside `outputTokens`, and nothing recorded in this repository shows whether the second covers the first.

## Decision

**`input_tokens` is every prompt token the run sent, cache reads and cache writes included; `cached_input_tokens` and `cache_creation_input_tokens` are parts of it.**
The schema's field descriptions state this, so it is part of the published contract and moves the fingerprint.

Codex is unchanged.
Claude's `input_tokens` is its input count plus both cache counts, read from the one source ADR 0034 selects, and `None` unless that source states all three; ADR 0034's other rules stand.
Claude's `total_tokens` stays `None`: the inclusive input removes ADR 0034's reason, but a sum would still claim that `outputTokens` covers thinking tokens, which is unrecorded.
Pi's `input_tokens` sums `input + cacheRead + cacheWrite` over every model call, and is `None` unless every call states all three.
A pi call whose usage is absent or not an object leaves every whole-run figure `None`, cost included, since any sum would be partial.
A pi call's positive `totalTokens` is authoritative; a missing or zero one is derived from the four components, and the run's total is `None` when any call can be neither read nor derived.
A total a backend reports wins over the component sum everywhere, so `input_tokens + output_tokens` equals `total_tokens` only where amicus derived the total.

Adding a separate `uncached_input_tokens` field was rejected: `Usage` forbids extra keys, so it would move `RESULT_FORMAT` and make every stored result undeliverable, and `input_tokens` would stay ambiguous.

## Consequences

- Claude and pi `input_tokens` rise by the cache counts; a caller that added the cache counters to it must stop.
- A claude envelope whose source lacks a cache key, such as the sibling's golden recording, reports `input_tokens: None` where it used to report the uncached count.
- `RESULT_FORMAT` does not move: no field changes type.
  A result stored before the change is still delivered with its old counts, under the new fingerprint; its `meta.server_version` names the release that produced it.
- Codex's reader also accepts an Anthropic-style `cache_read_input_tokens` key; no codex release is known to emit it, and if one did its input count might not include the cache.
- The claude differential test applies this change to the sibling's recorded usage rather than editing the recording.
