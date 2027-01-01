# ADR 0001: Tool annotations follow the worst enabled backend

**Status:** Accepted (2026-09-04, M0)

## Context

One tool serves several backends whose observable effects differ.
Claude's config modes may run workspace hooks, so claude-in-codex marks paid tools `destructiveHint: true`.
Codex and Kimi confine writes to a throwaway worktree, so their bridges mark paid tools `destructiveHint: false`.
An annotation set is static per tool, but the backend is a per-call parameter.

## Decision

Annotate each tool for its worst enabled backend, per `[3.ap-mode-annotations]`.
The enabled set comes from `AMICUS_BACKENDS` (default: every in-tree backend), so a profile that enables Claude advertises paid tools as `destructiveHint: true`, and a codex/kimi-only profile advertises `false`.
Each backend's own `AnnotationEffects` is published on `amicus_backends` so an agent can read the per-backend truth.
Job reads (`amicus_job_status`, `amicus_job_result`, `amicus_job_list`) advertise `readOnlyHint: true` under the observable-scope reading (`[3.mutation-scope]`), documented on `amicus_capabilities.annotations_reading`.

## Consequences

- A user who enables Claude pays mutation-grade approval friction on codex-only calls; this is a deliberate UX regression, disclosed on `amicus_capabilities`.
- The manifest snapshot and discovery-cost ratchet are measured per profile, because the annotations differ per profile.
- Host approval behaviour is captured in M6 (the design spec's "Annotations" section, since removed from the tree: `git show 2cc187d0:docs/superpowers/specs/2026-09-04-amicus-design.md`).

## Amendment (2026-11-09): Pi, and a backend amicus has no declaration for

Pi is the second backend whose paid calls are destructive: its delegate runs shell commands with no OS sandbox.
`KNOWN_EFFECTS` has said so since Pi landed, and a profile that enables Pi advertises paid tools as `destructiveHint: true` whether or not Claude is enabled.
An enabled id with no entry in `KNOWN_EFFECTS` is annotated for the worst case.

Issue #442 found that `annotations_reading` explained every destructive profile as "Claude Code is enabled and its config modes may run workspace hooks", including a Pi-only profile.
The sentence is now built from the enabled backends, not the loaded ones: each enabled backend that makes paid tools destructive is named with its own reason from `DESTRUCTIVE_REASONS`, in declaration order.
An enabled id with no declaration is named as annotated for the worst case because amicus has no declaration for it, never given a borrowed cause.
A test fails a backend that `KNOWN_EFFECTS` marks destructive without a reason.

## Amendment (2026-11-14): Kimi

Kimi is the third backend whose paid calls are destructive (issue #426).
It has no sandbox and no approvals: its prompt mode runs shell commands and writes files ungated, and a worktree changes its working directory, not its reach.
The Context above, that Kimi confines writes to a throwaway worktree, described its bridge's annotation rather than its behaviour, and `KNOWN_EFFECTS` declared `false` on that basis until this amendment.
A profile that enables Kimi now advertises paid tools as `destructiveHint: true`, and `DESTRUCTIVE_REASONS` names Kimi with its reason.
A codex-only profile is the one in-tree profile whose paid tools still advertise `false`.

## Amendment (2026-12-25): the description says it, and Pi's reason is whole

The Decision cites `[3.ap-mode-annotations]`, which asks a combined tool to state in its description that its annotations describe the whole tool rather than the selected mode.
Only `amicus_capabilities.annotations_reading` said so, and a host can show one tool's definition alone.
Every paid tool's description now carries one sentence from `tools/_resolve.ANNOTATIONS_SCOPE`: the annotations describe the worst enabled backend, not the one `backend` selects.
The backends and their reasons stay on `annotations_reading`, so the catalog pays for the rule once per tool and for the detail once.

`DESTRUCTIVE_REASONS` named Pi's delegate alone, which read as though a Pi consult or review changed nothing.
Pi may rename a workspace's `.pi/commands/` to `.pi/prompts/` at startup on any run, so the reason now names both.
An audit proposed computing `destructiveHint` per verb, so that a `codex,pi` profile would advertise `false` on consult and review; that rename is why it was declined.
No annotation changes with this amendment.
