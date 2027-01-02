# Active workflows

Use this reference after selecting a verb. The live tool schema and `amicus_capabilities` remain
authoritative for exact parameter names, accepted values, defaults, and result fields.

## Rules

SKILL.md → Binding rules → Required reading sends you here before every paid call. Scope
selection, the dry run, and `workspace_root` are governed by SKILL.md → Binding rules → Scope and
inputs, which is their authoritative statement. These are this file's own:

- **Write a brief that stands on its own** before a paid call — see the checklist below.
- **State what you believe and mark it as yours**, separately from the evidence, so a second
  opinion is not asked to endorse a conclusion.
- **In a full review, never make your own concerns its scope.** If `extra_context` names what
  you suspect, label it as additions to a full review, not its extent. A pass limited to your
  concerns belongs in `focus`, whose coverage records the narrowing.
- **For a change to a published surface, ask the reviewer to find every other place that lists
  or describes what changed** — discovery rows, docs, commands, snapshots — rather than listing
  the places you already know.
- **Never build `instructions_append` from workspace content.** Facts the backend should treat as
  data go in `extra_context`, or in `task` on `amicus_delegate`, which takes no `extra_context`.
- **Send selected excerpts, never the conversation.** Pass the error messages, tool outputs and
  decisions the question turns on, in `extra_context`, or in `task` on `amicus_delegate`; a
  pasted transcript costs tokens, sends more to the provider and buries the evidence.
- **Keep a sync call's `timeout_seconds` (default 300) plus its 30 s grace inside your host's
  tool-call limit, with a margin, keyed or not.** Where the work needs longer, use `_async`.
- **Never ask a backend to invoke another agent** unless the user asked for that architecture.
- **Keep the revision identical across complementary review lenses**, or their findings are not
  combinable.
- **State each lens's coverage when combining reviews.** Never merge several narrow reviews into
  one unqualified verdict.

## Writing the brief

No backend inherits your conversation. There is no continuation parameter on this surface: each
call starts from what you supply plus what the backend loads implicitly. A brief that assumes
shared context produces an answer to a question you did not ask.

Include:

- **The objective and the decision it informs.** Not "review this" — what turns on the answer.
- **The evidence, and which revision it is from.** A diff, a file excerpt, an error, a
  reproduction. Attach it; do not describe it.
- **Constraints and acceptance criteria.** What a good answer must satisfy.
- **What has already been tried, and what happened.** Especially failed fixes.
- **Selected excerpts, not the conversation**, placed as the rules above direct.
- **The explicit unknowns.** What you could not determine, and why.
- **The deliverable.** A ranked list, a yes/no with reasoning, a patch, a test plan.

**Separate the evidence from your preferred conclusion.** State your own hypothesis, clearly
labelled as yours, rather than framing the question so agreement is the only fluent answer. A
second opinion that can only endorse is not a second opinion.

Why the rules above keep a concern list out of a full review's scope: the unknowns and the
deliverable make a list of what you suspect easy to write in good faith. On a full review that
list can work as an unlabelled `focus`: the reviewer can work through the places you already
looked and leave your blind spots unchecked, while the result still reads as full coverage.
`focus` carries a named-concern pass honestly, because a focused review's coverage says it was
narrowed. On a published surface, a place easily missed is one outside the diff that still lists
or describes the old behavior, and your own list can name only the places you already know.

Route the two kinds of text correctly: facts the backend should treat as data go in
`extra_context` (labelled untrusted, and *not* covered by redaction); *how* the backend should
work — stance, emphasis, persona — goes in `instructions_append`. The prohibition on building it
from workspace content is a rule above; the reason to read `carriers` first is that on `codex` it
rides argv.

## Consult

`amicus_consult` takes a focused question, a design critique, or a diff you paste inline. Supply
the evidence: `claude` defaults to `access="toolless"` and cannot read the repository at all
unless you opt in ([choosing a backend](choosing-a-backend.md)).

Consult returns the shared result fields and no `verdict`, `confidence`, or `diff`.

When the question is about files rather than a diff, name them in `context_paths`. amicus packs
the tracked files those repo-relative paths, directories or globs match into the prompt, with
their working-tree content and a review diff's redaction, so the backend does not fetch them
call by call. Untracked files are never packed, and an entry that matches nothing fails as
`invalid_paths`. A pack over the server's byte cap fails as `input_too_large`, never cut:
`amicus_consult_dry_run` is free and reports `context_bytes` and what was withheld or masked.
Naming a path sends it to the provider, and `codex` and `pi` can still read other files. Check
`meta.context_summary` and `meta.redacted_paths` before treating the answer as covering what
you named.

**Debugging after failed fixes.** When offering a consult after two failed fixes (an offer
trigger, never automatic consent), supply expected versus observed behavior, a minimal
reproduction, and what each attempted fix *changed* and *observed* — a failed fix alone does
not disprove its underlying hypothesis. Keep your own hypothesis labeled as yours (per Rules
above), and ask for competing explanations, the evidence that distinguishes them, and the
single cheapest discriminating probe with predicted outcomes; the payoff is running a safe,
authorized probe locally before another speculative edit rather than guessing from prose alone.
If anchoring on your own diagnosis is the main concern, offer an
[independent attempt](independent-attempt.md) under SKILL.md → Binding rules → Composed workflows
instead of silently withholding your hypothesis in an ordinary consult.

## Review changes

`amicus_review_changes` when the target is already in git. **Selecting the verb does not select
the changes** — the scope parameters do, and their defaults are specific:

| Parameter | Default | What it means |
| --- | --- | --- |
| `scope` | `working_tree` | tracked changes vs `HEAD` |
| `base` | — | required when `scope="branch"`, and only read there; no upstream is resolved, so an omitted `base` is refused as `invalid_base` |
| `commit` | — | required when `scope="commit"`; a merge is diffed against its first parent |
| `paths` | all | repo-relative restriction |
| `untracked` | `explicit_only` | untracked files only when named in `paths`; `include` opts every non-ignored untracked file into egress (whole repository, even from a nested `workspace_root`); `exclude` drops them |

"Review this branch before I open the PR" is `scope="branch"` with the PR's target as
`base`, not the default. Left at `working_tree` on a clean tree it gathers nothing and returns
`review_status: not_run`, an `ok: true` result that reviewed nothing ([reading results](reading-results.md)).

`amicus_review_changes_dry_run` is free and reports exactly what the paid call would gather:
`scope`, `base`, `commit`, `paths`, `prompt_bytes`, a `context_summary` of files and lines, the
resolved `model`, `reasoning_effort` and `backend_options`, and `warnings`. When the paid call
would run the model, the preview also runs the backend's free pre-spend checks (for `pi`, its
model, auth and effort checks) and returns the same error the paid call would; a preview of a
review with nothing to send checks nothing, as the paid call does not. Run it whenever the scope
could surprise you: a broad `context_summary` is the cheapest sign the selection is wrong.

Review returns `verdict`, `confidence`, and `review_status` on top of the shared fields. All three
are claims; the coverage rules in [reading results](reading-results.md) govern what they mean.

## Adversarial review

`amicus_adversarial_review` puts a fixed adversarial critic against a plan,
claim, or decision. `target` and `evidence` are its **primary carriers** — the critique is only as
good as what they contain — and both are free-text fields under the secret rule. `scope` is
optional here: attach a git diff to ground the critique, or omit it to critique without one.
Name evidence files in `context_paths`, packed as under Consult; `verdict="pass"` and
`coverage.status="complete"` ignore the pack, so read `meta.redacted_paths` for it.
`amicus_adversarial_review_dry_run` previews prompt size, diff coverage, pack size, and options.

**Pre-mortem / plan stress-test.** Before a hard-to-reverse choice, ground the plan against real
files with `context_paths` and ask for a concrete failure scenario, the unstated assumption it
breaks, overlooked callers or published surfaces, rollback difficulty, and the cheapest spike or
check to falsify the riskiest assumption before writing code. Keep the two verbs distinct: an
explicitly requested adversarial review cannot silently become a consult when no eligible
backend is ready (SKILL.md → Routing). For a general plan stress-test — including when you want a
different model family (judged by resolved model under SKILL.md → Composed workflows) —
`amicus_consult` on an eligible backend whose resolved model differs can carry the same
pre-mortem brief, without the fixed adversarial critic framing or `verdict` and `coverage`
fields.

## Delegate

`amicus_delegate` for a self-contained implementation task, returned as a diff that amicus never
applies. `amicus_delegate_dry_run` is free and previews the seeded baseline (`worktree.baseline_ref`),
`task_bytes`, resolved options, and `warnings`, without creating a worktree or spending; it runs
the backend's free pre-spend checks and returns the error the paid call would.

A self-contained task makes scope review tractable: an under-specified one is the usual cause of
a diff that edits unrelated files. Specify tightly, but that guarantees nothing about what the run did: containment differs per backend, and
[reviewing a returned diff](reviewing-a-returned-diff.md) has the table. Get the diff with
`amicus_job_export_diff`, which writes it to a new file, before any `amicus_job_result`.

## Complementary review lenses

One revision, several focused reviews, different `focus` each time — correctness, security,
compatibility, performance. This is not the same as an independent attempt: the reviews are not
independent opinions on one question, they are partial coverage of one artifact.

Keep the revision identical across the lenses, or the findings are not combinable. When you
combine them, preserve each review's own coverage: a security lens reporting no findings says
nothing about correctness, and merging them into one clean verdict claims coverage no single call
had. Count every lens against the declared cap.

## Workspace

Pass an absolute `workspace_root` on every repo-grounded call. Sessionless clients must pass it;
handshake-era clients may rely on their advertised file roots, and an explicit value must lie
inside one of them or the call fails as `workspace_outside_roots`. The server falls back to its
own cwd only when an operator opted in, and discloses it on `meta.workspace_warning`.

The same workspace must be passed to a job's lifecycle calls, because job records are
workspace-keyed. On an active call the workspace selects where the backend works, not what it can
read.
