# Security policy

## Supported versions

Only the latest release of amicus receives security fixes.
Upgrade to it before reporting, if you can.

## Reporting a vulnerability

Please report vulnerabilities privately through GitHub's private vulnerability reporting:
<https://github.com/briandconnelly/amicus/security/advisories/new>.

Do not open a public issue, pull request or discussion for a suspected vulnerability.

Include what you can of:

- the amicus version (`server_version` from `amicus_capabilities`) and the backend involved;
- steps to reproduce, or a proof of concept;
- the impact you expect.

Leave out any prompt input, backend answer or credential you would not want published.

## Scope

In scope: amicus itself, including its MCP server, `amicus.sdk`, the plugin manifests and the release and publish workflows.

Out of scope: vulnerabilities in a backend CLI (Codex, Claude Code, pi, Kimi) or in a model provider; report those to their maintainers.
amicus does not sandbox a backend beyond what that backend's own CLI enforces, so a backend reading files the OS user can read is expected behavior, not a vulnerability.
