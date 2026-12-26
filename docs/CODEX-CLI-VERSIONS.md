# Codex CLI version checks

[The CLI contract](../src/amicus/backends/codex/contract.py) defines the supported versions.
[The upgrade procedure](UPGRADING-CODEX.md) explains how to extend this record.
The served catalog lists models, while each model-facing catalog lists the tools available to that model.
The two disable controls check `sleep_tool` and goals.
The spending pin probes check workspace-write network access and writable roots.

| CLI version | Compared with | Checks and exceptions |
| --- | --- | --- |
| 0.152.0 | — | Verified the contract ported from codex-in-claude |
| 0.153.x | — | Verified the ported contract |
| 0.154.0 | — | Zero-spend only, covering `--help`, `features list`, stderr grammars and the model-facing tool catalog |
| 0.155.1 | — | Zero-spend only, limited to `--help`, the rows of `features list` amicus sends, unknown-feature and strict-config grammars, the four `-c` pins under `--strict-config` and gpt-5.5's tool catalog |
| 0.156.1 | — | The 0.155.1 checks plus tool catalogs for gpt-6-astra, gpt-6-sol and gpt-6-luna with and without the disabled features |
| 0.157.0 | 0.156.1 | The 0.156.1 checks plus invalid-value and retired-setting grammars and tool catalogs for every model in `KNOWN_MODEL_SLUGS` |
| 0.157.1 | — | Comparison baseline for the next three versions |
| 0.158.0 | 0.157.1 | The 0.157.0 checks plus the served catalog's gpt-6.1-sol |
| 0.159.3 | 0.157.1 | The 0.158.0 checks |
| 0.160.0 | 0.157.1 | The 0.158.0 checks |
| 0.161.0 | 0.160.0 | Four help surfaces, `features list`, unknown-feature, strict-config and invalid-value stderr grammars, pinned keys and disables under `--strict-config`, and `login status`, omitting the retired-setting grammar and model-facing tool catalog |
| 0.162.1 | 0.161.0 | The 0.161.0 checks plus the retired-setting grammar and served catalog, still omitting the model-facing tool catalog |
| 0.163.0 | 0.162.1 | The 0.162.1 checks |
| 0.164.0 | 0.163.0 | The 0.162.1 checks |
| 0.165.0 | 0.164.0 | The 0.162.1 checks plus tool catalogs for every model in `KNOWN_MODEL_SLUGS` and the served catalog's gpt-6.1-terra |
| 0.166.0 | 0.165.0 | The 0.165.0 checks |
| 0.167.0 | 0.166.0 | The 0.165.0 checks |
| 0.169.0 | 0.167.0 | The 0.165.0 checks with tool catalog comparisons limited to gpt-5.6-sol, gpt-5.6-terra, gpt-5.6-luna and codex-auto-review because the other six runs timed out on 0.167.0 with controls unobserved, leaving those six catalogs captured on 0.169.0 with both controls passing but no comparison |
| 0.171.0 | 0.169.0 | The 0.169.0 checks with full tool catalog comparisons for every model in `KNOWN_MODEL_SLUGS`, both controls passing on both binaries, the served catalog and both spending pin probes |
| 0.172.0 | 0.171.0 | The 0.171.0 zero-spend checks including all known models' tool catalogs with both controls passing on both binaries, the served catalog and upstream's `SandboxWorkspaceWrite` struct, plus both spending pin probes |
| 0.174.0 | 0.172.0 | The 0.172.0 zero-spend checks without the spending pin probes |
| 0.177.4 | 0.174.0 | The 0.174.0 zero-spend checks plus the requirements-probe surface, with the exceptions below and no spending pin probes |
| 0.178 | — | Never installed and excluded from the supported set |
| 0.179.0 | 0.177.4 | The 0.177.4 zero-spend checks including the served catalog, upstream's `SandboxWorkspaceWrite` struct, the requirements-probe surface and every known model's tool catalog with both controls passing on both binaries, plus the `--json` stream for a warning and a failed turn against a loopback fake, without spending pin probes |
| 0.180.0 | 0.179.0 | The 0.179.0 zero-spend checks including both controls passing on both binaries for every known model, plus the stderr line for each `-c` key that gained a dedicated flag, alone and before each config rejection, omitting the `--json` stream and spending pin probes |

## Served catalog observations

`KNOWN_MODEL_SLUGS` is the fallback listing `amicus_models` returns when codex's own models cache cannot be read.
These are the observations its order and contents were taken from, moved here from the comment above the tuple (#822).
The catalog is served per client version and per account, so each line says which client versions were served what, and when.
An upgrade no longer adds a line: one is added when the tuple is refreshed, as [`UPGRADING-CODEX.md`](UPGRADING-CODEX.md) says.

| Date | Client versions | What was served |
| --- | --- | --- |
| 2026-09-23 | 0.155.1, 0.156.1 | The list the tuple was first copied from, in priority order; both were served it, so gpt-6-sol and gpt-6-luna were a server-side addition, not a 0.156 one |
| 2026-09-25 | 0.157.0 | The same list |
| 2026-10-03 | 0.157.1, 0.158.0, 0.159.3, 0.160.0 | 0.159.3 and 0.160.0 were also served gpt-6.1-sol, first in priority, and 0.157.1 and 0.158.0 were not, so it was gated on the client version |
| 2026-10-24 | 0.163.0, 0.164.0 | The same list without gpt-5.5, and with gpt-reserve (priority 4) ahead of gpt-6-luna (5), #368 |
| 2026-10-29 | 0.164.0, 0.165.0, 0.166.0 | All three were served gpt-6.1-terra after gpt-6-astra, so it was a server-side addition, not a 0.165 one |
| 2026-11-08 | 0.166.0, 0.167.0 | The same list |
| 2026-11-14 | 0.167.0, 0.169.0 | The same list |
| 2026-11-21 | 0.169.0, 0.171.0 | The same list |
| 2026-11-25 | 0.169.0, 0.171.0, 0.172.0 | All three were served gpt-6.2-sol and gpt-6.2-astra first, then gpt-6.1-terra, gpt-reserve and gpt-6.1-sol ahead of gpt-6-astra, so the 6.2 models were a server-side addition |
| 2026-12-06 | 0.172.0, 0.174.0 | The same catalog |
| 2026-12-13 | 0.174.0, 0.177.4 | Both were served gpt-reserve ahead of gpt-6.1-terra, and 0.177.4 alone was served gpt-6.3-astra first, so it was gated on the client version; the tuple follows 0.177.4's order |

From the change that resolved #822, the tool-catalog capture takes its models from the bundled catalog and one run on codex's fallback metadata, not from this tuple.
Rows of the table at the top that say "every model in `KNOWN_MODEL_SLUGS`" or "every known model" describe captures made before that change.
On 2026-12-26, codex-cli 0.180.0's bundled catalog held 15 slugs: the tuple's without gpt-reserve, plus gpt-5.5 and the hidden gpt-daybreak-blue-latest and gpt-daybreak-red-latest.
With that set and the fallback-metadata run, both controls passed on 0.180.0 compared with itself; without the fallback-metadata run the goals control was unobserved, because no bundled model offers the goal tools on an authoritative carrier.

## 0.177.4 exceptions

The override form of the strict-config grammar changed wording, and the pins-and-disables probe stopped at a local `Not logged in` refusal before reaching the 401.
Both controls passed on both binaries for every model then in `KNOWN_MODEL_SLUGS`, with the goals control reading the `goals.` namespace on 0.177.4.
Only 0.177.4 was served gpt-6.3-astra, so its tool catalog was captured separately against 0.174.0.
The `sleep_tool` control passed on both binaries, but the goals control was unobserved on both because this `code_mode_only` model offers goal tools only inside `exec`.
That capture remains unvalidated.
