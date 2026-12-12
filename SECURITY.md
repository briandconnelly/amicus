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

Never include credentials.
Prefer a minimal, sanitized reproduction to real prompts or backend answers.

## Scope

In scope: amicus itself, including its MCP server, `amicus.sdk`, the plugin manifests and the release and publish workflows.

Also in scope: defects in how amicus configures a backend (its sandbox, approval and isolation settings), how it handles files and worktrees, and how it handles prompts and results.

Out of scope: vulnerabilities in a backend CLI itself or in a model provider; report those to their maintainers.
A backend reading files the OS user can read, under the configuration amicus intends, is documented behavior, not a vulnerability.
Containment differs by backend, and not every backend has an OS sandbox; `amicus_backends(detail="full")` discloses each backend's containment, and a backend exceeding what that disclosure states is in scope.
