# Host tool-call timeouts

How long a host lets one MCP tool call run before abandoning it, measured on 2026-12-13.
This sets how large a `wait_seconds` (amicus_job_status, amicus_job_result, amicus_job_export_diff) a caller on that host can pass without the call failing at the client (#724).

## Results

| Host | Version | Longest call that completed | Limit observed | Does progress extend it? |
| --- | --- | --- | --- | --- |
| Claude Code | 2.1.346 | 610 s, with no progress sent | none up to 610 s | not needed up to 610 s |
| Codex CLI | 0.177.4 | 130 s | 300 s by default | no |
| Codex CLI (`AMICUS_TASKS=1`, paid sync tasks) | 0.180.0 | 310.40 s (307 s run, 62 `tasks/get` polls) | per-request `tool_timeout_sec` on model-initiated calls | not measured per RPC (tasks use separate polls) |

Claude Code held a 610 s call that sent no progress notifications and relayed its result, so a 600 s wait fit it as configured here; that is a lower bound for this probe, not a guarantee for every 600 s amicus call.
Codex cancelled a 610 s call that sent no progress, and a 330 s call that sent a progress notification every 5 s, at exactly 300 s, and itself reported `timed out awaiting tools/call after 300s`.
Codex's per-server `tool_timeout_sec` sets that limit: with `mcp_servers.probe.tool_timeout_sec=20`, a 30 s call was cancelled at 20 s.
The limit covers the whole tool call, including amicus's lookup before a wait and its fetch or export after it, so a Codex host should pass at most about 280 s, or raise amicus's `tool_timeout_sec` in its Codex config:

```toml
[mcp_servers.amicus]
tool_timeout_sec = 660
```

If the config already has an `[mcp_servers.amicus]` table, add the key to it.
The probes measured 20 s and 5 s overrides.
The example's 660 s setting is inferred from those measurements.
The same limit bounds amicus's sync tools on Codex, whose default 300 s deadline plus its 30 s grace window can outlast the host (#733).
Both hosts sent a progress token with every call to the standalone sleep probe listed below.
Neither environment set `MCP_TOOL_TIMEOUT`, and neither config set a tool timeout, so these are the defaults.

The runs were, per host: Claude Code 70 s and 130 s without progress, 130 s with progress, and 610 s without progress, all completed; Codex 70 s with and without progress and 130 s with progress, completed, then 610 s without progress and 330 s with progress, both cancelled at 300 s, and 30 s under a 20 s `tool_timeout_sec`, cancelled at 20 s.

## What happens to an amicus job

For #733, Codex CLI 0.177.4's app-server called amicus over stdio at merge commit `9c61542f`, with a deliberately slow fake backend.
At the default 300 s limit, Codex returned `timed out awaiting tools/call after 300s` for both an unkeyed and a keyed `amicus_consult` call.
The caller received a host error in place of the amicus envelope and its repair instructions.
The unkeyed job became `cancelled`, and `amicus_job_result` returned `job_cancelled`.
The keyed job was still running after the cutoff and later returned a successful result through `amicus_job_result`.

With `tool_timeout_sec=5`, both `amicus_delegate` workers edited their worktrees before Codex timed out.
Exporting the unkeyed job's diff returned `job_cancelled`, while the keyed job completed and its result included the diff.
Under the same limit, `amicus_consult_async` returned a job handle promptly and its result was fetched after about 18 s.

For work that may outlast the host limit, start with the matching `_async` tool or supply an `idempotency_key` to the sync call.
After a keyed sync call is cut off, use `amicus_job_list` to find the job and `amicus_job_result` to fetch its result (ADR 0020).
Repeating the exact keyed sync call also reattaches without starting a new run while the key and job are retained, though the new wait can hit the same host limit.
Codex controls `tool_timeout_sec`.
amicus uses its own deadline and documents the host limit in its tool help, since it cannot read the host's configured value.
Raising `timeout_seconds` helps only within that host limit.

## Codex CLI 0.180.0 with `AMICUS_TASKS=1`

Codex CLI 0.180.0 negotiates `2026-07-28` and `io.modelcontextprotocol/tasks` on `tools/call` (#841, `docs/host-captures/codex/0.180.0/`).
Probed on 2026-12-28 over stdio against amicus `22455093` and FastMCP 4.2.11 with a local mock model and the fake Codex backend, model-initiated `amicus_consult` calls outlived `tool_timeout_sec` when `AMICUS_TASKS=1`:

- At `tool_timeout_sec=3`, an 8 s fake run timed out after 3 s with tasks off and succeeded after about 10 s with tasks on, with the first `tasks/get` poll arriving at 5 s (past the 3 s per-request timeout).
- At the default 300 s timeout, a 307 s fake run timed out at 300.00 s with tasks off and succeeded after 310.40 s with tasks on (measured from `tools/call`, across 62 `tasks/get` polls).
- In `app-server`, interrupting a turn after the first working poll sent `tasks/cancel` and received an acknowledgment, cancelling an unkeyed job while keeping a keyed job recoverable and successful; two `codex exec` `SIGINT` probes sent `tasks/cancel` without waiting for an acknowledgment before exit, and both unkeyed jobs still finished with successful results.

On model-initiated calls, Codex 0.180.0 applies `tool_timeout_sec` per RPC request (`tools/call` and each `tasks/get`) rather than across the entire task; an explicit caller-supplied deadline is a separate case and was not probed.
This exception applies only to the four paid sync tools when a modern-era client negotiates `io.modelcontextprotocol/tasks` against an `AMICUS_TASKS=1` server; the free job tools (`amicus_job_status`, `amicus_job_result`, `amicus_job_export_diff`) are not task-enabled, so their `wait_seconds` calls remain bounded by Codex's 300 s `tool_timeout_sec` ceiling even with tasks enabled.
Because `AMICUS_TASKS=0` remains the default, the 300 s ceiling and the `_async` / `idempotency_key` guidance above also still apply to paid sync calls unless the server is started with `AMICUS_TASKS=1`.

## What was not measured

Other hosts, and other versions of these two, were not probed.
Claude Code was not probed past 610 s, so whether it has a limit above that is unknown.
Whether Claude Code would cancel a call earlier under a different `MCP_TOOL_TIMEOUT` was not probed.

## How to re-run

`scripts/probe_host_tool_timeout.py` is a one-tool MCP server whose `sleep(seconds, progress)` tool logs when a call starts and whether it ended or was cancelled, and after how long.
Run each host from an empty scratch directory, with `LOG` an absolute path to a new log file and `S` the absolute path of the script.
The recipes paste both paths into JSON and TOML strings unescaped, so neither path may contain a double quote or a backslash.
Each run spends a small amount of that host's model quota.

Claude Code:

```sh
printf '{"mcpServers":{"probe":{"command":"uv","args":["run","-q","--script","%s","%s"]}}}' "$S" "$LOG" > probe.json
claude -p "Call the probe server's sleep tool exactly once with seconds=70 and progress=false. Do not retry. Then reply with the tool's output, or the exact error text if it failed." --mcp-config probe.json --strict-mcp-config --allowedTools mcp__probe__sleep --model haiku
```

Codex, which approves only the probe server's tools and keeps every other approval at `never`:

```sh
codex exec --skip-git-repo-check -c 'mcp_servers.probe.command="uv"' -c "mcp_servers.probe.args=[\"run\",\"-q\",\"--script\",\"$S\",\"$LOG\"]" -c 'mcp_servers.probe.default_tools_approval_mode="approve"' -c 'approval_policy="never"' -c 'model_reasoning_effort="low"' "Call the probe server's sleep tool exactly once with seconds=70 and progress=false. Do not retry. Then reply with the tool's output, or the exact error text if it failed."
```

Change `seconds` and `progress` in the prompt to probe other durations, and add `-c 'mcp_servers.probe.tool_timeout_sec=20'` to check that setting.
Take the outcome from the host: the tool output it relays (`slept N`), or its own timeout error, such as Codex's `timed out awaiting tools/call after Ns`.
The log corroborates the timing: `end ok after Ns` is written just before the tool returns, and `aborted CancelledError after Ns` when the server's handler is cancelled, which a connection teardown can also cause.
