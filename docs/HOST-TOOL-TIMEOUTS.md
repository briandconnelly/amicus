# Host tool-call timeouts

How long a host lets one MCP tool call run before abandoning it, measured on 2026-12-13.
This sets how large a `wait_seconds` (amicus_job_status, amicus_job_result, amicus_job_export_diff) a caller on that host can pass without the call failing at the client (#724).

## Results

| Host | Version | Longest call that completed | Limit observed | Does progress extend it? |
| --- | --- | --- | --- | --- |
| Claude Code | 2.1.346 | 610 s, with no progress sent | none up to 610 s | not needed up to 610 s |
| Codex CLI | 0.177.4 | 130 s | 300 s by default | no |

Claude Code held a 610 s call that sent no progress notifications, so amicus's 600 s ceiling fits it as configured here.
Codex cancelled a 610 s call, and a 330 s call that sent a progress notification every 5 s, at exactly 300 s, reporting `timed out awaiting tools/call after 300s`.
Codex's per-server `tool_timeout_sec` sets that limit: with `mcp_servers.probe.tool_timeout_sec=20`, a 30 s call was cancelled at 20 s.
So a Codex host should keep `wait_seconds` under 300, or raise amicus's `tool_timeout_sec` in its Codex config, for example `[mcp_servers.amicus] tool_timeout_sec = 660`.
Both hosts sent a progress token with every call.
Neither environment set `MCP_TOOL_TIMEOUT`, and neither config set a tool timeout, so these are the defaults.

## What was not measured

Other hosts, and other versions of these two, were not probed.
Claude Code was not probed past 610 s, so whether it has a limit above that is unknown.
Whether Claude Code would cancel a call earlier under a different `MCP_TOOL_TIMEOUT` was not probed.

## How to re-run

`scripts/probe_host_tool_timeout.py` is a one-tool MCP server whose `sleep(seconds, progress)` tool logs when a call starts and whether it ended or was cancelled, and after how long.
Run each host from an empty scratch directory, with `LOG` an absolute path to a new log file and `S` the absolute path of the script.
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
Read the log: `end ok after Ns` means the host held the call, and `aborted CancelledError after Ns` means it gave up at N seconds.
