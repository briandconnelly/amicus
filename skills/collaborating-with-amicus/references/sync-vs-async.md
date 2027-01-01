# Sync vs async

Every paid verb (`amicus_consult`, `amicus_review_changes`, `amicus_delegate`,
`amicus_adversarial_review`) has an `_async` twin. Both spend quota; the difference is when and how
you get the result back.

## Rules

SKILL.md → Binding rules → Required reading sends you here before the first `_async` call, keyed
sync call or job-lifecycle call. Choosing `_async` and recovering a job are governed by SKILL.md →
Binding rules → Spend, and the ban on reading the job store by SKILL.md → Binding rules → Jobs.
These are this file's own:

- **Poll only while `status == "running"`.** Once a job is terminal, fetch its result or its
  terminal error instead of polling again.
- **While `status == "running"`, wait at least the returned `poll_after_ms` before the next
  poll, or pass `amicus_job_status` a positive `wait_seconds`, which is itself the wait: when
  that call returns `running`, call again at once.** `amicus_job_result` and
  `amicus_job_export_diff` take the same `wait_seconds`; a `job_running` from one of them after
  a positive wait is the same signal, so repeat that call at once, ignoring its
  `retry_after_ms`.
- **Fetch a job's result in the same turn `amicus_job_status` reports it terminal**, rather
  than leaving it to expire or to fill the per-workspace cap.
- **Take a delegate job's result with `amicus_job_export_diff` before any
  `amicus_job_result`**: a fetch returns the whole diff into your context, and the export writes
  it to a file and returns the rest ([reviewing a returned diff](reviewing-a-returned-diff.md)).
- **Keep any positive `wait_seconds` inside your host's tool-call limit, with a margin.** The
  same bound on a sync paid call is a rule in [active workflows](active-workflows.md).
- **Prefer `amicus_job_result` over `amicus_job_consume_result`** whenever another step may still
  need the artifact.
- **When running parallel `*_async` jobs that must share one revision, keep mutable workspace
  inputs — tracked files, any in-scope untracked files, and `HEAD` or any `base` ref the batch
  uses — unchanged until all jobs finish.** An immutable `commit` pins the gathered diff only,
  not files a backend reads itself.
- **If a later launch in a parallel batch fails, still wait for and fetch every earlier accepted
  job** and report the missing coverage rather than abandoning completed work.

## The deadline

An unkeyed synchronous call runs to a bounded deadline (`timeout_seconds`, default 300s, at most
600s). If the backend has not finished by then the call is terminated: a consult or review
returns nothing, and a delegate returns only the `partial` diff described below, when the backend
stopped at that deadline in time to capture it. If the wait's grace window also runs out, or the
call is cancelled, the work is unrecoverable. An `_async` call returns a job handle immediately
and the backend keeps running against a separate, longer job deadline (`AMICUS_JOB_MAX_SECONDS`,
default 1800s). Starting the job commits the spend right away, even if you never poll.

The default leaves a review little margin. A review of a few hundred lines at medium effort has
been reported to take two to four minutes on `codex` ([#84](https://github.com/briandconnelly/amicus/issues/84)): inside the 300s default,
but close enough that a slower draw is lost with it. For an unkeyed sync review of more than a
small diff, use a form that keeps the result, or raise `timeout_seconds` toward its ceiling on
a host whose own limit allows it.

Your host's own tool-call limit bounds a sync call too, and it counts the whole call: setup,
`timeout_seconds`, and the 30 s grace amicus waits after it. Codex 0.177.4 cancels a tool call
at 300 s by default (docs/HOST-TOOL-TIMEOUTS.md in the amicus repository), so even the default
deadline can outlast it, and raising `timeout_seconds` there does not help. In the amicus probe, the unkeyed job was cancelled and its
result was unavailable, while the keyed job completed and was recoverable. On Codex, use
`_async` or an `idempotency_key` for anything that may run past about four minutes. If you do
make an unkeyed sync call there, keep `timeout_seconds` under about 240, so amicus's own
`timeout` envelope, with its repair and a delegate's `partial` diff, arrives before the host
cuts the call. A keyed call cut off by the host keeps running: recover it
with `amicus_job_list` and `amicus_job_result` (for a delegate, the export first), or, except
for a delegate, whose replay returns its diff inline, repeat the same keyed call. Do not switch
to the `_async` twin then: it pays twice.

Prefer `_async`, or a sync call with an `idempotency_key`, for:

- a high-reasoning-effort or broad repo-grounded consult
- a multi-file or whole-branch review
- any delegate task (implementation work is usually the slowest of the four verbs)

A delegate that runs out of time is not a total loss: its `timeout` error carries the diff it
left as `partial` (`incomplete: true`), when amicus could capture it, with the `baseline` it was
made against. Review it like any returned diff before reusing any of it. A background delegate's backend is stopped a short reserve before
the job deadline so that capture can happen. Keep a delegate's task small, and leave slow
verification such as a full test suite out of it: run that yourself on the diff you get back.

What a terminated sync call costs at the provider is not reported to amicus, so nothing here
claims it equals a completed call's cost. The reason to prefer `_async` under uncertainty is that
an unkeyed sync timeout destroys the result you paid for, apart from a delegate's best-effort
`partial` diff.

A sync call made with an `idempotency_key` is the exception. Its run gets the job deadline
(`AMICUS_JOB_MAX_SECONDS`), as an `_async` run does, and `timeout_seconds` only bounds the wait:
at that bound the call returns `timeout` with a `poll_job_status` repair for the job, which keeps
going, and repeating the same keyed call reattaches to it without new spend. Starting the `_async`
twin or dropping the key there is a second paid run; the Spend rules in SKILL.md say what to do
with that repair. A keyed sync call waits for a long run inside a single call, as does
`amicus_job_status` with a positive `wait_seconds` (see Polling below). Sync and
`_async` are separate identities (ADR 0020) in amicus's design, so a keyed sync call cannot wait on a job you
started with the `_async` twin.

## What `_async` returns

A job handle: `job_id`, `status`, `poll_after_ms`, `expires_at`, and a `follow_up` pointer. It is
not the consult/review/delegate result. A fresh start is always `running`. Repeating a keyed
`_async` call replays the existing job's handle instead, and that job may already be terminal:
then `poll_after_ms` is `null` and `follow_up` names `amicus_job_result` with
`next_step: fetch_job_result`, where a running handle names `amicus_job_status` with
`poll_job_status`. Both take the same `job_id` and `workspace_root`, and `status` still says
which case you are in.

## Polling

1. Call the matching `_async` tool once and keep its `job_id`.
2. Read the handle's `status`. If it is already terminal (a keyed replay can return one), do
   not poll. For a delegate job whose status is `done`, call `amicus_job_export_diff` as
   [reviewing a returned diff](reviewing-a-returned-diff.md) describes, even though the handle's
   `follow_up` names `amicus_job_result`; otherwise call `amicus_job_result`
   with the same `job_id` and absolute `workspace_root`, which returns the stored result for
   `done` and the terminal error for any other status, then go to step 5. A handle carries no
   `result_available`, so step 4's branches are for `amicus_job_status` responses only. Otherwise
   the job is running: go to step 3, which offers either a status poll or a waiting fetch,
   always with the same `job_id` and the same absolute `workspace_root`.
3. **While `status` is `running`** (from the handle or a poll), honor each new `poll_after_ms`
   and poll again, or poll with a positive `wait_seconds` and call again at once. Instead of
   polling, including straight from a running handle, you may call the step-4
   fetch (`amicus_job_result`, or `amicus_job_export_diff` for a delegate) with a positive
   `wait_seconds`: it waits, then delivers. If it returns `job_running`, the wait ran out and the
   job is still going; repeat the same call at once.
4. **Once `status` is terminal** — `done`, `failed`, `cancelled`, or `timeout` — stop polling and
   branch:
   - `done` with `result_available: true` → fetch it. For a delegate, fetch it by exporting its
     diff with `amicus_job_export_diff` first, as
     [reviewing a returned diff](reviewing-a-returned-diff.md) describes: the export counts as the
     fetch and keeps the diff out of your context. Export even when `result_ok` is false: a
     stopped delegate that stored its `partial` diff is `done`, holding a `timeout` or
     `budget_exceeded` error.
   - any other terminal status → there is no result to wait for. `amicus_job_result` returns the
     terminal error (`job_cancelled`, `job_failed`, …); read `error.code` and `error.repair`.
5. Branch on the *fetched envelope's* own `ok`. A `done` job can hold a stored error
   (`result_ok: false`) — see [reading results](reading-results.md).

To wait without spending turns on it, pass `wait_seconds` (up to 600 s) to `amicus_job_status`.
Up to 50 s fits a host on the common 60 s request timeout; pass more only when you know your
host's tool-call timeout allows it, and less on a host with a shorter one. The host's limit
covers the whole call, including the lookup before the wait and the fetch or export after it,
so leave a margin. Measured defaults (docs/HOST-TOOL-TIMEOUTS.md in the amicus repository):
Claude Code 2.1.346 held a 610 s call, so a 600 s wait fit it there; Codex 0.177.4 cancels a
tool call at 300 s, so on Codex pass at most about 280 s unless amicus's `tool_timeout_sec` in
its Codex config is raised. amicus sends progress notifications while it waits; they may help a
client that resets its timer on them, but Claude Code needed none through 610 s, and Codex's
limit held even when they arrived.
The call holds while the job is `running` and returns as soon as it is terminal, or when the wait
runs out with the job still running.
`amicus_job_result` and `amicus_job_export_diff` take the same `wait_seconds`, so one call can
wait for a job and then fetch or export it; if the wait runs out first they return
`job_running`, which then means only that the job is still going: repeat the same call at once,
ignoring that envelope's `retry_after_ms`. `amicus_job_consume_result` takes no wait, because a
consume still holding when its client gave up would delete a result nobody received.
If your client's MCP request timeout is shorter than the wait, that one call fails at the client
and the job keeps running; pass a smaller `wait_seconds`. For a status call nothing else changes.
A fetch or export that finishes after its client gave up still counts as delivered, so the
result becomes evictable by the per-workspace cap (re-read it promptly with `amicus_job_result`)
and an export's file is still written: look for that file before any re-read, which would
return a delegate's diff inline.

`poll_after_ms` grows with elapsed time — roughly "wait as long as the job has already run" —
up to `30 s`, amicus's ceiling. Once a job is older than that it is polled about every thirty
seconds: a two-to-four-minute review costs roughly 9–13 status calls, and a finished job is
noticed at most thirty seconds late. A hint that stops growing is the ceiling, not a stalled job.
If that many polls is too many, the keyed sync form above waits inside one call instead.

**`poll_after_ms` is `null` on every terminal status.** A loop written as "repeat until
`result_available` is true" therefore never terminates for a cancelled, failed, or timed-out job:
the flag stays false and there is no interval left to honor. Drive the loop from `status`.

`amicus_job_cancel` stops a running job (SIGTERM, then SIGKILL) and cleans up its worktree;
calling it on an already-terminal job is a no-op that returns the job unchanged. A cancelled job
reports `result_available: false`.

### Running multiple async jobs in parallel

Complementary review lenses ([active workflows](active-workflows.md)) and two-worker attempts
([independent attempt](independent-attempt.md)) can launch their `*_async` calls up front rather
than waiting sequentially:

1. Declare the decision-wide cap before the first launch and track `(job_id, workspace_root,
   verb, revision, lens)` for each accepted handle.
2. Start all authorized independent `*_async` jobs before waiting. Async handles return after
   spawning, before workers necessarily gather their inputs or finish reading the workspace, so
   keep mutable workspace inputs — tracked files, any in-scope untracked files, and `HEAD` or any
   `base` ref the batch uses — unchanged until all jobs finish, per Rules above; targeting an
   immutable `commit` pins the gathered diff only, not files a backend reads itself.
3. If a later launch fails, follow Rules above: wait for and fetch every earlier accepted job,
   and report the missing lens or worker coverage rather than abandoning completed work.
4. For an independent attempt, still finalize your own attempt before fetching any worker result.
5. Fetch each terminal job promptly using its own branch (export-first via
   `amicus_job_export_diff` for delegates; `amicus_job_result` otherwise). Delivery makes a
   record evictable under `AMICUS_JOB_MAX_COUNT` rather than deleting it; only
   `amicus_job_consume_result`, eviction, or expiry removes it.

## Recovering a lost job

`amicus_job_list` narrows by `backend`, `status`, or `task_id`. A job started under MCP task
support (where the host tracks a `task_id` rather than the raw tool response) is recoverable via
`amicus_job_list(task_id=...)` even if you never captured `job_id`.

Job records expire after `AMICUS_JOB_TTL` (default 24h). A per-workspace cap
(`AMICUS_JOB_MAX_COUNT`, default 50) evicts the oldest terminal records first, but never a running
job or a result amicus has not yet returned (records written before delivery tracking are
evictable): when only those remain, a new paid call is refused
pre-spend with `job_cap_reached`, whose repair lists the workspace's jobs. Fetch or consume a
finished result, or cancel a running job, then retry. A result stored under another result
format reads as `job_result_incompatible` here and a consume keeps it: fetch it with a release
that reads it, or let `AMICUS_JOB_TTL` expire it. A corrupt job record holds a slot that no listing shows and no
call frees: the refusal says how many there are, and amicus removes each only once it has
expired, which is at least `AMICUS_JOB_TTL` away, unless an operator removes it sooner. An
`amicus_job_list` result carries its own `truncated` and
`truncation_hint` when the listing itself was cut.

A record keeps the backend's whole answer, whatever `detail` delivered it, which is what makes
`amicus_job_result(detail="full")` free later. That answer can quote your inputs, and only
expiry (an expired record is removed on a later job call, not by a daemon), eviction under the
per-workspace cap once amicus has returned it, or `amicus_job_consume_result` removes it.
