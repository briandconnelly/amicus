# Server-down fallback

Use this only after an MCP transport error shows the amicus server is unavailable — a connection
failure, not a tool returning `ok: false`. A tool that answers is not a server that is down.

Which case you are in decides what is open. A server that failed after this session's
`amicus_backends` report may leave the one direct route below; a server that was never reachable
in this session leaves only restoring it, because the denylist rule below cannot be met.

## Rules

- **Ask the user to restart or reconnect the amicus MCP server first**, and confirm recovery with
  free `amicus_backends`.
- **Never take the direct CLI route unless `amicus_backends` reported, in this session and
  before the server failed, that the operator has no model denylist** (`model_policy`). A
  server never reachable in this session gave no such report, and an earlier session's does
  not count: restore the server instead.
- **Never write prompt text to a file or onto a command line in a fallback you construct.**
- **Take no direct CLI route but the `codex` command below, and never improvise one for
  `claude` or `pi`.**
- **Never construct a write-capable or delegate-tier fallback.** Restore the server instead.
- **Keep every flag in a fallback command.** If the CLI rejects one, stop and report the drift —
  never drop a flag to make the command run.
- **Never use the direct CLI route when only the supplied prompt may be disclosed.** It reaches
  the filesystem; the prompt is not the limit of what it sends.
- **Point `WORKSPACE` only at a directory the user has approved for disclosure.**
- **Never treat a `model_denied` or `model_policy_invalid` refusal as the server being down.**
  The operator's `AMICUS_DENY_MODELS` refused it, and a direct CLI call would bypass that policy.
- **Stop and restore the server instead if codex warns that managed requirements disallow
  `approval_policy = "never"`.** The pin is then overridden and an approval reviewer they allow
  can widen the sandbox. A warning seen only after the run means its answer came from such a
  run: say so when reporting it.
- **Never retry either route while the transport condition is unchanged.**
- **Read [reading results](reading-results.md) → Rules before acting on a fallback's answer.**
  It has no envelope, so the field rules have nothing to read; the rules on unverified claims,
  matching verification to the claim, and preserving disagreement bind it unchanged.

## Why the plugin path is preferred

Going around amicus loses workspace-aware diff gathering, the input byte cap, best-effort
redaction of gathered diffs, packed files and returned output, structured results with `error.repair`, and the
job record. Everything you gather, bound, and sanitize in a fallback, you do by hand — and the
answer comes back as prose you must treat as an unverified claim with no envelope.

## No sibling server

`codex-in-claude` and `moonbridge`, the servers amicus was ported from, are deprecated and
archived; neither is a fallback. Restore amicus, or use the one direct route below.

## Last resort: the codex CLI directly

`codex` is the only direct CLI fallback documented here. Its prompt travels on **stdin**, so a
hand-rolled call can keep prompt text off disk and off the command line, as the rule above
requires. Read-only consult only. An administrator's codex layer can override its pins, unchecked
on this route: requirements or a legacy `managed_config.toml` can turn back on any feature the
command disables (amicus refuses a run for memories and `remote_plugin`), and that legacy file
can turn on live web search.

```sh
codex exec \
  --json \
  --sandbox read-only \
  --cd "$WORKSPACE" \
  --skip-git-repo-check \
  --ephemeral \
  --ignore-user-config \
  --ignore-rules \
  --disable remote_plugin \
  --disable sleep_tool \
  --disable goals \
  --disable memories \
  --disable memory_tool \
  -c 'approval_policy="never"' \
  -c 'web_search="disabled"' \
  --strict-config \
  -
```

Send the prompt on stdin; the trailing `-` is what selects it.

Every flag here is one amicus's own codex runs can send,
selected here for codex's strictest config isolation: no persisted session, no
`$CODEX_HOME/config.toml`, no execpolicy rules, no remote-plugin connectors, and an explicit
working root instead of the ambient directory.

The `-c 'approval_policy="never"'` pin and `--strict-config` are the ones every paid amicus codex
run sends. From
codex-cli 0.174.0, `codex exec` no longer forces `never` and honors a configured policy, and
`--ignore-user-config` drops only `$CODEX_HOME/config.toml`, so without the pin a policy or
approval reviewer from another config layer could grant an escalation the read-only sandbox
assumes never happens. `--strict-config` turns an unknown config key into a startup failure
instead of a silent no-op. Managed requirements (an administrator's `requirements.toml`) that
disallow `never` still override the pin with a startup warning; the Rules block says what to do
then.

**That is not what an ordinary amicus call sends.** `--ignore-user-config` and `--ignore-rules`
are sent only under a non-default isolation, and `--skip-git-repo-check` conditionally, so this
command is deliberately stricter than the default paid path, not a reproduction of it.

`--disable sleep_tool` is spend hygiene, not a guarantee: it removes a native sleep of up to
12 hours, and no server deadline bounds this route. `--disable goals` is
the same: its goal tools can start another turn after the answer. The memory disables and
the `web_search` pin, added since and accepted on 0.180.0 but not run end to end, turn off
memory loading and built-in web search.

**Verification status of this command.** Every flag was checked against `codex exec --help` on
codex-cli 0.174.0 with a negative control, and the full command was run end to end once on that
version with a one-line prompt on stdin. That establishes that the combination runs and answers
on that version, not that each flag has the isolation effect described above. The installed
codex may be a later release: `amicus_backends` reports its version and whether amicus was
built against it.
Confirm each flag is still accepted rather than assuming; a rejection is CLI drift worth
reporting, never a flag to drop.

## Why there is no claude or pi fallback here

`claude` does take its prompt on stdin, so the prompt-carrier rule is not what stops it. Its read-only tier is a
tool allowlist assembled from several flags rather than a single sandbox switch, and no verified
invocation is published here.

Those flags are not interchangeable. `--tools` is the **primary** allowlist and
`--disallowed-tools` is defense in depth, so losing them is not the same failure: omitting
`--disallowed-tools` while `--tools Read,Grep,Glob` still stands leaves a read-only run with one
layer gone, whereas getting `--tools` wrong leaves a write-capable one. An improvised command
gives you no way to know which you built.

`pi` also takes its prompt on stdin, so the prompt-carrier rule is not what stops it either. It has no sandbox: its read-only tier is a `--tools` allowlist, a hand-rolled run needs an exact `provider/id` model and eight resource-suppression flags that keep a hostile workspace's extensions, context files and session path out, and no verified invocation is published here.

## What still applies

Everything in SKILL.md → Semantics → Data exposure. A fallback changes the transport, not the
exposure: the backend still reads files outside the workspace, still auto-loads `AGENTS.md` and
discovers skills from outside it, and still sends what it reads to its provider. Redaction does
not cover what you supply, and none of it covers a route amicus is not on.
