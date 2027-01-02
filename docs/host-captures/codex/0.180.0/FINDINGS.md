# Codex CLI 0.180.0 — amicus tasks host capture

Captured against Codex CLI 0.180.0 over stdio with `AMICUS_TASKS=1`, a local mock model provider, and the fake Codex backend, spending no model quota (#841).

## What the capture shows

- `connection.log`: amicus logged `protocol=2026-07-28`, `client=codex-mcp-client/0.180.0`, and `tasks_negotiated=True` for both `amicus_backends` and `amicus_consult`.
  `tests/test_host_captures.py` asserts that `0.180.0` negotiates a modern protocol version with tasks enabled, alongside the earlier handshake-era capture for `0.153.4`.
- Paid task lifecycle (measured on 2026-12-28 against amicus `22455093` and FastMCP 4.2.11): a model-initiated `amicus_consult` returned a task, displayed progress in `codex exec --json`, and delivered the completed result; a fake backend auth failure completed the transport task with `ok=false`, `isError=true`, and `backend_auth_required`, which Codex marked as a failed tool call.
- Timeouts: with `tool_timeout_sec=3`, an 8 s fake run timed out at 3 s with tasks off and succeeded after about 10 s with tasks on; at the default 300 s limit, a 307 s run timed out at 300.00 s with tasks off and succeeded after 310.40 s with tasks on (62 `tasks/get` polls).
- Cancellation: interrupting a turn in `app-server` with the connection kept open sent `tasks/cancel` and received an acknowledgment, leaving an unkeyed job cancelled and a keyed job recoverable and successful; two `codex exec` `SIGINT` probes sent `tasks/cancel` without waiting for an acknowledgment before exit, and both unkeyed jobs still finished with successful results.

## What this settles

- Codex CLI 0.180.0 is the first captured host that negotiates the modern `2026-07-28` era and `io.modelcontextprotocol/tasks` on an `AMICUS_TASKS=1` server (amending ADR 0004).
- With `AMICUS_TASKS=0` (the default), Codex remains bound by its 300 s `tool_timeout_sec` ceiling; with `AMICUS_TASKS=1`, model-initiated task calls outlive that per-request limit (recorded in `docs/HOST-TOOL-TIMEOUTS.md`).
- Polling comparison across 5 s, 2 s, and 1 s `pollIntervalMs` hints confirmed that Codex polls at the advertised interval plus request overhead, supporting keeping FastMCP's 5 s default (#100) and keeping `execution_ttl` alignment (#460) at low priority.
