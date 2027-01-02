# Choosing a backend

`backend` is required on every paid amicus tool and has no default — pick it deliberately for each
call. It names a **harness**, the CLI that runs the call, not a model: `codex` runs OpenAI models,
`claude` runs Anthropic models, and `pi` runs any provider's model it lists by exact `provider/id`. Three questions decide a
call: **which harness and model the request means**, **is that route eligible**, and **can it
actually see the evidence the task needs**.

## Rules

SKILL.md → Binding rules → Required reading sends you here before comparing eligible routes
when more than one is left, or weighing a candidate model; before using a provider's catalog or
search tool; before deciding whether a standing route still applies;
and before proposing or making a call that needs the backend to read files, sets `backend_options`, or that the user
limited to the text you supply. Eligibility, the routing procedure and model-diversity claims
are governed by SKILL.md → Binding rules → Discovery, Routing and Composed workflows, the
`access` and `config_mode` decision by Scope and inputs, and data exposure by Data
exposure; they are not restated here. These are this file's own:

- **When the user limits a call to the text you supply, no route can promise it: offer the
  one that comes closest, name what it still loads, and call only once the user accepts
  that; otherwise make no call.** A provider can receive four things: the free-text fields
  you pass, the diff or files amicus gathers (a review's scope, a consult's `context_paths`),
  what the backend reads with its own tools, and what its CLI loads unasked. Where the closest
  route is not ready, say that no route is, and let the user widen the limit or drop the call.
- **Under that limit, never offer `codex` or `pi`.** `codex` and `pi` always carry read
  tools, so neither is offered under that limit, whatever the user approved.
- **Under that limit, offer `claude` only with `access: "toolless"` and `config_mode`
  `"safe"` or `"bare"` together, on a call that gathers nothing.** `claude` comes closest,
  with those settings: under `inherit` or `scoped` it loads the workspace's `CLAUDE.md` and
  settings, hooks included.
- **Name what that route still loads.** Even under `safe` or `bare`, the hooks of managed
  plugins still run, under `safe` admin-managed settings still apply too, and a hook can add
  content, so say so. `implicit_context` on `amicus_backends(detail="full")` states that
  residue for each mode; where a deployment's report omits it, this rule holds against that
  report.
- **Under that limit, pass only the text the user approved, in one field:** this overrides
  active-workflows → Rules, "Write a brief that stands on its own" and "State what you
  believe", so write no brief, and show verbatim, for approval, any word you would add.
- **Order the eligible routes for a request that names neither a harness nor a model, and
  take the first:**
  1. a route whose model family is established as different from the model you are running
     as, before one whose family is the same or unverified;
  2. then a route that runs its harness's own default model — the harness's default, or its
     `AMICUS_*_MODEL` such as `AMICUS_PI_MODEL` — before one that needs a model you pick;
  3. then, as the tie-break, the order `amicus_backends` lists the backends in, and, among
     models on one harness, the first exact slug in `amicus_models` slug order.

  Eligible means ready, supporting the verb, not excluded by the user or the project, and
  meeting any constraint the task states (price, context, tool support); a quality ranking
  may propose candidates but never reorders them. The order names the route to recommend;
  when the routes still left differ in spend, exposure, containment or verb, ask once,
  recommending it.
- **Establish a route's model family only from evidence of its resolved model**, such as a
  `pi` `provider/id` whose prefix names the vendor; a harness alone does not establish it,
  because an operator can point `codex` at another provider. A route that needs a model you
  pick has no resolved model before you pick one: rank it as unverified in the first step,
  whatever `amicus_models` lists, and do not search a listing for a different family unless
  the request asks for one, which makes it a constraint the task states. Record an unverified
  family as unverified.
- **Ask which route to take once per choice, not once per request.** Where the user made
  their answer standing ("use codex for second opinions"), or a project instruction names a
  route for such requests, take that route without asking again, for this session unless
  they said longer, and say that you are. Ask again when the harness, the model, the
  provider, the containment or the verb would differ from what they chose, or when the call
  would send a kind of content they did not choose, such as repository files where they
  approved a question; a new question of the same kind is covered. On a `pi` route the authorization rule in
  pi-routes-and-models.md → Rules governs instead, and it is stricter: it asks again when what
  is sent changes. An answer given for one request is not standing, and a standing route is not consent to a
  call the user did not ask for, which SKILL.md → Binding rules → Spend governs.
- **Never spend a paid call to break a tie** between backends, or between models on one
  backend, that are equally suitable.
- **Never put the user's text into a provider's catalog or search tool.**
- **Take a candidate's price from its row's `pricing` or from its provider's catalog, and its
  other terms from that catalog, each as read in this session, never from memory**, and say
  which facts you could not establish rather than supplying them.
- **Read `context_tokens` and `max_output_tokens` as a screen with headroom, never as proof a
  call fits, and never read a `null` as evidence that it does.**

## Worked routes

SKILL.md → Binding rules → Routing is the procedure; this table only applies it.
Worked examples, each after `amicus_backends(detail="full")`:

| Request | Route |
| --- | --- |
| "collaborate with codex" | `codex`; its default model unless one is named |
| "ask kimi" | the removed `kimi` harness; explain its removal and offer `pi` with an exact listed model, proceeding only when the user chooses it |
| "get GPT's opinion" | `codex` when it is ready; otherwise propose `pi` with a listed OpenAI `provider/id`, naming its provider and containment, and proceed only once the user authorizes it |
| "collaborate with codex" while `codex` is not ready | say so and offer `pi` with a listed OpenAI `provider/id`, proceeding only on the user's choice |
| "use Opus" | `claude` when it is ready and supports the verb, deciding `access` up front for read-only verbs (a `claude` consult defaults to `toolless` and cannot read the repository; `delegate` uses fixed restricted edit-only mode with no shell and rejects `access`); otherwise propose `pi` with a listed Anthropic `provider/id`, naming its provider and containment, and proceed only once the user authorizes it, even when it is the only eligible route |
| "have Claude adversarially review this" while `claude` is not ready | say so and offer `pi` with a listed Anthropic `provider/id` (naming its provider and containment) or another eligible backend, proceeding only on the user's choice rather than switching harness or verb silently |
| "use `<provider>/<id>`" (an exact `provider/id`) | `pi` with that `model`, once `amicus_models(backend="pi")` lists it; its egress is the provider the prefix names, which may be a router rather than the model's vendor, or the endpoint pi's `models.json` sets for it |
| "ask pi to use `<provider>/<id>`" | `pi`, the named harness, with that `model`: the two selectors agree |
| "ask codex to use `<provider>/<id>`", `codex` is ready and supports the verb, and `amicus_models(backend="codex")` lists that exact id | `codex`, as the named harness, with that `model` |
| "ask codex to use `<provider>/<id>`", and that listing does not show the id | no call yet: say the `codex` listing does not confirm the pair; where `amicus_models(backend="pi")` lists that exact id and `pi` supports the verb, offer `pi` with it, naming its provider and containment, and proceed only on the user's choice; where it does not, report that no confirmed route exists |
| "get a second opinion", with `codex`, `claude` and `pi` ready, `AMICUS_PI_MODEL` unset, and you running as an Anthropic model | recommend `codex` on its default model. Neither default model is reported, so no family is established, and `pi` has no resolved model until one is picked, whatever `amicus_models(backend="pi")` lists, so step 1 separates nothing; `codex` and `claude` both run their default model while `pi` would need one you pick, so step 2 leaves those two; and `codex` is listed first, so the tie-break decides. Say so, and record diversity as unverified. `claude` and `pi` still differ in exposure or containment, so ask once, recommending `codex` |
| "use Kimi K3" | no native harness, so propose `pi` with a listed `provider/id` for that model, naming its provider and containment, and proceed only once the user authorizes it |

## What `amicus_backends` reports

Per backend: `enabled` (turned on for this deployment), `available` (the plugin loaded),
`status.installed`, `status.authenticated`, `status.warnings`, `features` (the gated verbs it
supports plus its extra capabilities — see below), `effects` (`paid_calls_destructive`,
`job_reads_read_only`), `options` (backend-specific knobs and their allowed values),
`egress`/`carriers` (how prompt inputs travel), `readonly_honesty` (what this backend's read-only
tier does and does not bound), `implicit_context` (what the CLI auto-loads regardless of your
prompt), and `deprecation` (a marker on a deprecated backend, `null` otherwise, at every detail).
The four before `deprecation` are on `detail="full"` only: the default `summary` leaves those keys out of
every entry and lists them in the top-level `omitted_fields`, so an absent key means "not
requested", while a `null` on `full` means no loaded plugin declares one (the backend declares
none, or its plugin did not load). `summary` is enough for a readiness re-check once the full
report has been read.

`AMICUS_BACKENDS` decides which backends exist in this deployment; it does not decide which to
prefer.

`model_policy` on each `amicus_backends` entry reports the operator's `AMICUS_DENY_MODELS`.
When its `state` is `active`, an explicit `model` wins and is checked against `deny_patterns`;
an omitted `model` falls back to the backend's configured `AMICUS_*_MODEL` default, which is
checked too, and a call with neither is refused, since the CLI's own default cannot be checked.
`default_denied: true` means the configured default itself is refused, so pass an explicit model
that `amicus_models` lists. `amicus_models` omits denied rows and counts
them in `hidden_by_policy`. The policy checks the selector amicus sends, not the model a CLI
or router resolves it to.

## What `features` contains

`features` is not the list of verbs a backend answers. It names the gated verbs the backend
declares, plus capabilities that are not verbs at all:

- `delegate` and `adversarial_review` — the gated verbs. A call routing one to a backend outside
  the tool's `backend` enum, in-tree or not, is rejected pre-spend as `invalid_arguments` with
  `details.allowed_values` (the enum is the accepted set); `feature_unsupported` is only a
  defensive check, returned if the named backend's declared features lack the verb, which no
  backend a tool's enum accepts does today.
- `usage_accounting` — the backend's CLI reports token usage, carried as `meta.usage`.
- `model_validation` and `empty_response_detection` — the backend can refuse an unknown `model`
  (`invalid_model`) and report a reply with no content (`empty_response`).

`consult` and `review_changes` are baseline on every backend and never appear in `features`. A
host that looks for them there concludes, wrongly, that no backend supports them ([#84](https://github.com/briandconnelly/amicus/issues/84)).

The gates:

- `amicus_consult` / `amicus_review_changes`: `codex`, `claude`, `pi`; never gated.
- `amicus_delegate`: `codex`, `claude`, `pi` (gated by the `delegate` feature, which every
  in-tree backend declares; `claude` runs in restricted edit-only mode with no shell).
- `amicus_adversarial_review`: `codex`, `claude`, `pi` (gated by the `adversarial_review`
  feature, which every in-tree backend declares).

These gates belong to harnesses, not models.

## What each backend can inspect

A backend answers from what it can read. These differ enough to change which one is right for a
task, and one default surprises people:

| | Reads the repo during a call? | Default |
| --- | --- | --- |
| `codex` | Yes — under codex's `--sandbox read-only` OS sandbox | read-only sandbox |
| `pi` | Yes — `--tools read,grep,find,ls`, so no shell, edit or write tool; pi has no OS sandbox, and at startup it renames a workspace's `.pi/commands/` to `.pi/prompts/` when the latter does not exist, even on a consult or review | read-only tool allowlist; needs an exact `provider/id` model |
| `claude` | **Reviews and delegates, by default.** On read-only verbs, `amicus_review_changes` defaults to `access="readonly"` (`Read`, `Grep`, `Glob`), while consult and adversarial review default to `access="toolless"` (**no tools at all**); `amicus_delegate` always runs restricted edit-only (`Read`, `Grep`, `Glob`, `Edit`, `Write`, no shell) and ignores `access` | `access="readonly"` for reviews and `"toolless"` for consult/adversarial review (rejected on delegate); `config_mode="inherit"` for consult, review, and delegate, and `"safe"` for adversarial review (`"bare"` when the operator's mode is `bare`) |

**A `claude` consult told to "look at the file and tell me what's wrong" has, by default, no
tool with which to look.** Three choices, in order of reach: supply the evidence inline
(`question`, `extra_context`); pack known tracked files via `context_paths` while keeping
`access="toolless"` (best-effort secret-redacted and previewable with `amicus_consult_dry_run`
— see [active workflows](active-workflows.md)); or pass `backend_options: {"access": "readonly"}`
deliberately, which grants `Read`, `Grep`, `Glob`. Packing via `context_paths` still gathers
workspace content (and under `inherit`/`scoped` the CLI still loads implicit context), so it
does not satisfy the supplied-text-only restriction above.

An operator who sets `AMICUS_CLAUDE_ACCESS` sets the default for every read-only verb, reviews
included (it is ignored on `amicus_delegate`), so read the resolved value on `amicus_backends`
(`default` or `default_by_verb`) rather than assuming a review can read the repository.

`toolless` is not isolation. It removes the model's tools; it does not stop the CLI loading
context on its own. Under the default `config_mode="inherit"` claude still
reads the workspace's `CLAUDE.md`, `.claude/settings.json` and `.claude/settings.local.json`,
hooks included (`scoped` reads `.claude/settings.json` but not the local file) — and hooks run
outside the tool allowlist. What the backend receives is therefore your prompt *plus* whatever
that mode loads, which `implicit_context` states per backend. `safe` and `bare` drop the
workspace's hooks but not the hooks of an organization's managed plugins, and `safe` keeps
admin-managed settings.

Read-only bounds *modification*, never *reach*, on any of the three. Codex's sandbox bounds
writes, not reads; pi can read files outside the workspace; Claude's `readonly` accepts absolute
paths too and, having read a file itself, bypasses the diff redaction entirely. The workspace
selects where a backend works, not what it can read — `readonly_honesty` on `amicus_backends(detail="full")` is
each backend's own statement of that limit.

## How your text reaches each backend

Amicus's own transport is the same for all three: free-text fields never touch its logs, and for
an async job they reach the worker over stdin. How a field reaches the *backend CLI* is the
backend's own choice, and `carriers` on `amicus_backends(detail="full")` is authoritative. Today:

| | Prompt carrier | `instructions_append` | Exposure to note |
| --- | --- | --- | --- |
| `codex` | stdin | **argv**, as the `-c developer_instructions` override | Visible to any local process listing for the run's duration — never put a secret here |
| `claude` | stdin | stdin | argv carries only fixed text and flags |
| `pi` | stdin | stdin | argv carries only a fixed system prompt, the model, the effort and flags. With `--no-session` pi wrote no session file on 1.5.0, so there is no store of its own to disclose |

Most backends also load context you did not supply — `AGENTS.md`, skills, and on `claude` under
`inherit`/`scoped`, workspace hooks that run outside the tool allowlist, and under every mode
the hooks of an organization's managed plugins. `pi` is the exception
for project context: it runs with `--no-context-files --no-skills --no-extensions --no-mcp`, so
it loads no `AGENTS.md`, while its user-level settings, its `models.json` (whose `!command`
values pi runs) and its credentials still load; put the project's constraints in the brief.
`implicit_context` on `amicus_backends(detail="full")` is the authoritative per-backend
statement.

## Judgment call: which backend for a consult or review

Beyond the feature gate and the evidence question, amicus does not rank backends. Weigh:

- **Model diversity, carefully.** Different backend IDs do **not** establish different model
  families, and the same backend id can run different models: compare the resolved `provider/id`
  on `pi`, and the model each harness reports otherwise. `pi` running an Anthropic model beside
  `claude` is one family through two harnesses. `amicus_models` exposes model ids and display labels,
  never verified provider identity. When you have reliable, non-sensitive information about the
  underlying models, weigh family diversity alongside task fit; when you do not, record the
  diversity as **unverified** rather than assuming it. Separate attempts and complementary review
  scopes are still useful without it — they just do not establish independence or correctness on
  their own.
- **Pi's model is yours to name.** A call's `model`, an exact `provider/id`, wins; an omitted
  `model` uses `AMICUS_PI_MODEL`; and a call with neither is refused before it spends. amicus
  never falls back to pi's own default. Until `AMICUS_PI_MODEL` is set, `status.authenticated` is unknown (`null`) rather than
  false, and a call with a listed `model` is still eligible. The model's provider prefix, a
  router included, decides where the prompt goes, and `amicus_models` lists only models of
  providers pi holds credentials for. An unknown id is `invalid_model`, refused pre-spend because pi
  would send it anyway. A provider API key reaches pi only if
  the host forwards it to the amicus server; credentials saved by pi's `/login` need nothing.
- **Task shape.** A broad architectural question benefits from strong general reasoning; a narrow
  mechanical review benefits more from speed and cost. `amicus_models` lists each backend's
  advertised models and reasoning-effort sets, and on `pi` their approximate token limits
  ([pi routes and models](pi-routes-and-models.md) → Choosing among pi's listed models).
- **What is usable right now.** A backend that is enabled but unauthenticated, rate limited, or
  reporting `status.warnings` is not a good choice however well suited it looks.
- **Effects.** Approval friction follows the worst *enabled* backend, not the one you pick for
  this call ([options and errors](options-and-errors.md)). Picking a different
  `backend` does not change it, and `effects` is a static per-backend declaration rather than a
  statement about your call.

These are what to weigh when the request names the work but not the route. When it names
neither a harness nor a model, the ordering rule under Rules above sets the order, which
ends in a stable tie-break, so two hosts of the same model family, reading the same discovery
under the same constraints, resolve the same route and can say which step chose it.
