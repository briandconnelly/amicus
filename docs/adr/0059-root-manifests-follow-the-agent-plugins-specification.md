# ADR 0059: root manifests follow the Agent Plugins specification

**Status:** Accepted (2026-12-25)

Adds root `plugin.json` and `mcp.json` files conforming to Agent Plugins 1.1.0 (`agent-plugins.org`), alongside the existing `.claude-plugin/`, `.codex-plugin/` and `.mcp.json` manifests.

## Context

amicus already ships a Claude Code plugin (`.claude-plugin/plugin.json`), a Codex plugin (`.codex-plugin/plugin.json`) and a shared `.mcp.json`, plus a portable Agent Skill at `skills/collaborating-with-amicus/`.
Clients outside Claude Code and Codex had to configure the MCP server by hand and opt into `AMICUS_SERVE_SKILL=1` to receive the skill.
The Agent Plugins specification (v1.1.0) defines a vendor-neutral package layout with fixed root paths: `plugin.json`, `mcp.json` and `skills/`.

## Decision

**Ship root `plugin.json` and `mcp.json` alongside the existing dotfile manifests, sharing `skills/`.**
The two sets of paths do not collide, so Claude Code and Codex marketplace installs continue to read `.claude-plugin/`, `.codex-plugin/` and `.mcp.json` unchanged while any Agent Plugins 1.1.0 client can load the repository root directly.

**`mcp.json` is a separate file from `.mcp.json`, not a symlink.**
Agent Plugins 1.1.0 requires `$schema` and `"type": "stdio"` on each server entry and closes the schema against extra keys, so it rejects `.mcp.json`'s `env_vars` passthrough list.
Root `mcp.json` therefore carries the exact same `command` and `args` (including `--no-serve-skill`, per ADR 0055) without `env_vars`.
Packaging tests validate both root files against vendored copies of the 1.1.0 JSON Schemas and assert that their metadata, version, command and args stay equal to the host manifests.

**Both files are release-synchronized version literals.**
`scripts/release.py prepare` moves `plugin.json`'s `version` and `mcp.json`'s `--from` tag pin together with the existing manifests, and `scripts/check_release_state.py` enforces them on the release tree.
In `check_marketplace_consistency`, `plugin.json` and `mcp.json` are checked on the pointed-at tag whenever that tag carries them, so historical tags cut before this change remain valid during the transition.

## Consequences

- Any Agent Plugins 1.1.0 client can install amicus directly from the repository or a release tag and receive both the MCP server and the `collaborating-with-amicus` skill.
- Under the Agent Plugins specification, clients decide whether to inherit, omit or sanitize ambient environment variables for `stdio` MCP servers, and `mcp.json` cannot declare an `env_vars` passthrough list; users on clients that sanitize the environment configure `AMICUS_*` variables and provider API keys through their client's own settings.
- Distribution and marketplaces are outside the Agent Plugins specification, so `.claude-plugin/marketplace.json` stays unchanged.
- `AGENTS.md` rule 19 should be updated in a separate governance PR to list `plugin.json` and `mcp.json` among the release version literals.
