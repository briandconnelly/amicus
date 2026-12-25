# ADR 0059: root manifests follow the Agent Plugins specification

**Status:** Accepted (2026-12-25)

Adds root `plugin.json` and `mcp.json` files conforming to Agent Plugins 1.1.0 (`agent-plugins.org`), alongside the existing `.claude-plugin/`, `.codex-plugin/` and `.mcp.json` manifests.

## Context

amicus already ships a Claude Code plugin (`.claude-plugin/plugin.json`), a Codex plugin (`.codex-plugin/plugin.json`) and a shared `.mcp.json`, plus a portable Agent Skill at `skills/collaborating-with-amicus/`.
Clients outside Claude Code and Codex had to configure the MCP server by hand and opt into `AMICUS_SERVE_SKILL=1` to receive the skill.
The Agent Plugins specification (v1.1.0) defines a vendor-neutral package layout with fixed root paths: `plugin.json`, `mcp.json` and `skills/`.

## Decision

**Ship root `plugin.json` and `mcp.json` alongside the existing dotfile manifests, sharing `skills/`.**
The two sets of paths do not collide, so Claude Code and Codex marketplace installs continue to read `.claude-plugin/`, `.codex-plugin/` and `.mcp.json` unchanged while Agent Plugins 1.1.0 clients can load a release tag directly once published.

**`mcp.json` is a separate file from `.mcp.json`, not a symlink.**
Agent Plugins 1.1.0 requires `$schema` at the document root and `"type": "stdio"` on each server entry, and closes both schemas against extra keys, so it rejects `.mcp.json`'s `env_vars` passthrough list.
Root `mcp.json` therefore carries the exact same `command` and `args` (including `--no-serve-skill`, per ADR 0055) without `env_vars`.
Packaging tests validate both root files against vendored copies of the 1.1.0 JSON Schemas and assert that their metadata, version, command and args stay equal to both host manifests.

**Both files are release-synchronized version literals.**
`scripts/release.py prepare` moves `plugin.json`'s `version` and `mcp.json`'s `--from` tag pin together with the existing manifests, and `scripts/check_release_state.py` enforces them on the release tree.
In `check_marketplace_consistency`, tags at or below `0.22.0` (the last release cut before this change) are checked only for the pre-existing manifests, while every tag above `0.22.0` must carry and match all three `plugin.json` files and both `.mcp.json` and `mcp.json`.

## Consequences

- Agent Plugins 1.1.0 clients that implement both skills and MCP can install amicus from any release tag after `v0.22.0` and receive both the MCP server and the `collaborating-with-amicus` skill; `v0.22.0` and earlier tags do not carry the root manifests.
- Clients should install a release tag rather than `main`: between releases, `main`'s `skills/` can advance ahead of the release tag pinned in `mcp.json`, and between a release merge and its tag push `mcp.json` on `main` pins a tag that does not exist yet.
- Agent Plugins 1.1.0 §11.2 allows clients to conform with skills only or MCP only; an MCP-only client receives the server without the skill because `mcp.json` passes `--no-serve-skill`, so users on such a client who want MCP-served skills should configure the bare MCP command with `AMICUS_SERVE_SKILL=1` instead.
- Under the Agent Plugins specification, clients decide whether to inherit, omit or sanitize ambient environment variables for `stdio` MCP servers, and `mcp.json` cannot declare an `env_vars` passthrough list; users on clients that sanitize the environment configure `AMICUS_*` variables and provider API keys through their client's own settings.
- Under Agent Plugins 1.1.0 §7.2.1, a client launches a `stdio` server with the plugin root as its working directory when `cwd` is omitted; setting `AMICUS_ALLOW_CWD_WORKSPACE` there resolves the installed plugin directory rather than the user's project, so users should rely on client workspace roots or pass `workspace_root` explicitly.
- Distribution and marketplaces are outside the Agent Plugins specification, so `.claude-plugin/marketplace.json` stays unchanged.
- `AGENTS.md` rule 19 should be updated in a separate governance PR (per rule 9) to list `plugin.json` and `mcp.json` among the release version literals before the next release.
