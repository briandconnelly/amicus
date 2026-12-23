# pi routes and models

This file binds weighing, proposing or making a paid call whose route is `pi`, reporting what a
`pi` call cost, and looking up an amicus call's generation at its provider. `pi` runs any provider's model it lists by exact
`provider/id`, so picking the model also picks the provider the call sends to.

## Rules

SKILL.md → Binding rules → Required reading sends you here before weighing, proposing or making
a paid call whose route is `pi`, before reporting what a `pi` call cost, and before looking up
an amicus call's generation at its provider. [choosing a backend](choosing-a-backend.md) → Rules still governs the order of eligible
routes, the limit to text the user supplied, asking once per route choice, and the tie-break;
they are not restated here. These are this file's own:

- **Before a model-only request falls back to `pi`, name `pi`, the exact model, the provider
  its prefix names (which may be a router), what the call will send, and its containment, and
  wait for the user's authorization, even when it is the only eligible route.** Containment
  means pi has no OS sandbox and its read tools can reach outside the workspace; for a delegate,
  add shell and writes with no network block. Authorization is the user's explicit choice of
  that route — naming `pi` with the provider, giving the exact `provider/id`, or accepting the
  disclosed proposal — and covers that call as disclosed. Reuse it only where the user made it
  standing, for this session unless they said longer, and ask again when the provider, the verb
  or what is sent changes. Approval for a consult does not cover a delegate. An earlier call
  through `pi`, an installed backend or a configured model is not authorization.
- **Disclose what a `pi` proposal will send as the text of every free-text field the call
  passes, the brief active-workflows → Rules requires included, and dispatch exactly that
  text once authorized.** A brief is provider-bound text the host wrote, so a proposal that
  says only the user's question is sent while a brief wraps it misstates the call; a brief
  changed after authorization is a change in what is sent. Never add that nothing else is
  sent: what pi reads with its own tools goes to the same provider.
- **For `pi`, pass `model` as an exact `provider/id` that `amicus_models(backend="pi")` lists,
  or, when that listing is `truncated`, one past its cut that you know exactly, unless
  `AMICUS_PI_MODEL` is set and is the model you mean.** pi checks the exact model and its
  `reasoning_effort` pre-spend either way, and refuses one it cannot resolve.
- **For a `pi` model whose row lists only `off`, pass `reasoning_effort: "off"` explicitly.**
  It is a non-thinking model: amicus refuses any other value pre-spend, and omitting it inherits
  `AMICUS_PI_REASONING_EFFORT`.
- **Put the project's constraints in a `pi` brief yourself.** pi runs with
  `--no-context-files`, so it loads no `AGENTS.md`.
- **Never trial a candidate `pi` model outside amicus**, through a provider's inference API
  or any other tool that runs a model.
- **Never put the user's text into a provider's catalog or search tool.**
- **Never use the content route of OpenRouter's `openrouter-generations` skill for an amicus
  call.** It returns the stored prompt, which is the prompt amicus sent, and printing it puts
  a prompt input into the host's transcript.
- **Take a candidate's price from its row's `pricing` or from its provider's catalog, and its
  other terms from that catalog, each as read in this session, never from memory**, and say
  which facts you could not establish rather than supplying them.
- **Read `context_tokens` and `max_output_tokens` as a screen with headroom, never as proof a
  call fits, and never read a `null` as evidence that it does.**
- **Before a capped `pi` call, warn the user when the cap may not be measurable, and offer
  the alternatives before spending.** A call is capped when it passes `max_budget_usd` or
  `amicus_backends` reports a `max_budget_usd` default for `pi`. Warn when an earlier call on
  the same model returned `cost_source: "estimate"` or a `null` `cost_usd`: on the `provider`
  basis the run may stop as unverifiable after one model call. Offer `budget_basis:
  "estimate"`, a model whose provider reports its cost (OpenRouter does), or no cap.
- **Pass `backend_options.budget_basis: "estimate"` only when the user chose it for the call
  or a standing instruction allows it, and never to get past an unverifiable stop.** It makes
  pi's cap trust pi's own price table, a weaker guarantee than the provider-reported cost the
  default `provider` basis requires.
- **Report a `meta.usage.cost_usd` whose `cost_source` is `"estimate"` as including estimated
  figures, never as what was billed.** It can mix provider-reported and price-table costs on
  either basis and on uncapped runs.

## Choosing among pi's listed models

`amicus_models(backend="pi")` can list several hundred rows, and amicus does not rank them. When
the user named a model, SKILL.md → Binding rules → Routing has already chosen the route, and says when it needs the user's authorization; this section is
for the request that names none ("a cheap second opinion", "something that is not you").

What the listing establishes, and what it does not:

| Question | Source |
| --- | --- |
| Which exact `provider/id` pi can call, the efforts amicus accepts for it, and the levels pi's catalog says it maps | the row's `slug`, `supported_reasoning_efforts` and `advertised_reasoning_efforts` |
| Roughly how much the model accepts and can return | the row's `context_tokens` and `max_output_tokens` |
| Where the prompt goes | the `provider/` prefix, which may be a router rather than the model's vendor, unless pi's `models.json` overrides that provider's `baseUrl` |
| What pi's catalog says the model costs | the row's `pricing`, in USD per million tokens |
| Rate limits, retention terms, how good the model is at the task | the provider's own catalog; amicus carries none of it |

- **Token limits may be approximate on `pi`.** They are pi's exact figures when its catalog
  answered amicus's second probe, and a row does not say whether it did. Otherwise they are
  read from a display pi prints rounded, so a value in the
  thousands is within about 50 tokens of pi's own figure and one in the millions within about
  50,000. What a call sends is more than the text supplied: amicus's framing, the gathered
  diff, files pi reads for itself, and the answer all count against the same limits.
  `amicus_review_changes_dry_run` and `amicus_consult_dry_run` report a call's `prompt_bytes`
  for free, in bytes rather than tokens. `null` is unknown, neither zero nor unlimited, and other backends report `null`
  today.
- **A row's `pricing` is a snapshot of pi's cached catalog, not a quote.** `input`, `output`,
  `cache_read` and `cache_write` are USD per million tokens. Each entry of `tiers` replaces
  them for the whole request once its input, counting cached tokens read and written as well
  as uncached ones, exceeds that entry's `input_tokens_above`, the highest such entry
  applying. `null` is unknown, never free: pi reports an unpriced model
  and a free one alike, and other backends report `null`. What a call cost is
  `meta.usage.cost_usd`; `meta.usage.cost_source` says whether the provider reported it
  (`provider`) or pi priced it from this same table (`estimate`). pi asks for the model's whole
  `max_output_tokens` on every call, so a prepaid provider refuses a call unless the balance
  covers that many tokens at the output rate that applies to the request: `pricing.output`,
  or a tier's `output` when the input exceeds its threshold.
- **What pi's cap can measure depends on its basis.** On the default `provider` basis, a call
  whose provider reported no cost leaves the spend unmeasured, so a capped run is stopped as
  unverifiable before any further model call; a run that finishes in one call still returns its
  answer. On `estimate`, such a call counts at pi's own price instead, and only a call with
  neither a provider figure nor a positive pi price stops the run. A `null` `pricing` row
  means pi may price the model at zero, which counts as unknown, or only that the catalog
  carried no usable price: either way it is no evidence that an estimate will be available.
  An earlier call's `cost_source: "estimate"` or `null` `cost_usd` on the same model is the
  best warning available, since the provider then reported no cost for at least one call.
- **An effort a row lists is advertised, not guaranteed.** A thinking model's
  `supported_reasoning_efforts` is pi's whole vocabulary, the set amicus accepts pre-spend.
  `advertised_reasoning_efforts` narrows it to the levels pi's catalog says the model maps,
  read by pi's own rule and never checked pre-spend: `[]` means the model maps none, so pass no
  `reasoning_effort`, and `null` means unknown, so fall back to `supported_reasoning_efforts`.
  It is a snapshot of pi's catalog, not a provider's answer. Where the model lacks the level
  passed, pi runs another, searching upward from it and then downward, and the result says so
  on `meta.security_warnings`. An omitted `reasoning_effort` inherits
  `AMICUS_PI_REASONING_EFFORT`, else pi's own default, which no amicus surface reports. An
  explicit one avoids that unreported default. It selects a level; it caps neither tokens nor
  cost.
- **Narrow the listing with `query` rather than reading it whole.** For "a model under a
  price with at least this much context", call
  `amicus_models(backend="pi", query={"slug_prefix": "openrouter/", "max_output_price": 2,
  "min_context_tokens": 128000, "sort_by": "output_price", "limit": 10})`. A price bound
  compares the highest rate across the base rate and every tier, an unknown price or context
  never passes a bound, and `selection` counts what each test excluded. The result is a
  catalog filter and ranks nothing by quality. A filtered or limited result never shows a
  model unavailable: a model can be unpriced, cut by `limit` (`omitted_by_limit`), or past the
  scan (`truncated`), and pi still checks an exact `provider/id` before spending.
- **Find a named model with `slug_contains`, then copy its slug exactly.** A model's name sits
  in the middle of a `provider/id` slug, so a prefix guess misses it:
  `amicus_models(backend="pi", query={"slug_contains": "kimi-k3"})` lists rows such as
  `openrouter/moonshotai/kimi-k3`, whose `slug` is the exact value for `model` or
  `AMICUS_PI_MODEL`. `query` is an object and each filter in it is non-empty: for the
  unfiltered listing omit `query`, never pass an empty `slug_prefix` or a bare string.
- **A catalog describes; it does not rank.** A provider's listing gives advertised
  specifications and prices, which can separate candidates against what the task needs (a
  narrow mechanical review needs less than an architectural question). It does not establish
  how well a model does the task, and it can leave several candidates tied. Whether a paid
  call may settle a tie is governed by choosing-a-backend.md → Rules, which forbids it.
- **Rank by quality from a source that reads metadata, never one that runs inference.** For
  an `openrouter/` model, OpenRouter's published agent skills ([`OpenRouterTeam/skills`](https://github.com/OpenRouterTeam/skills)) include
  `openrouter-benchmarks`, which ranks models from third-party benchmark scores, and
  `openrouter-models`, which adds provider latency, uptime and supported parameters; both read
  catalog data and send no prompt. A ranking proposes candidates only: keep one only where
  `amicus_models(backend="pi")` lists its id as `openrouter/<id>`, and quote prices from this
  session's output, never from memory. Prefer a candidate that supports tool calls, since pi
  gives the model read tools, and write tools on a delegate.
- **What a call cost is `meta.usage.cost_usd` first.** `null` there is unknown, not zero, and
  `cost_source: "estimate"` marks a price-table figure, not a billed one. On pi,
  `model_calls`, `tool_calls`, `compactions` and `peak_input_tokens` show the agent loop's
  shape: input far above output with many model calls is the loop resending its context. For
  totals, OpenRouter's `openrouter-analytics` skill reports usage and spend from a management
  key, which a regular key cannot use; a total covers whatever the chosen filters select, which
  includes other traffic on the same account or key, so attribute it to amicus calls only where
  a filter isolates them. For one generation's cost, latency or routing, use the metadata route
  of OpenRouter's `openrouter-generations` skill.
- **Trialling a candidate is not a free comparison.** A call to a provider's own inference
  API or tool spends outside the cap declared for the decision, and sends text to a
  destination no `amicus_backends` disclosure covers.
- **The listing does not say which ids are aliases.** A provider may list a floating alias
  that follows its newest model beside version-specific ids, and nothing in a row marks which
  kind a slug is; the provider's documentation does. A version-specific id reduces drift but
  does not guarantee the same weights or a repeatable answer.
- **Checking an id is free.** pi refuses a model it cannot resolve before spending
  (`invalid_model`), so an exact listed slug, or a dry run that names it, is the evidence the
  exact-`provider/id` rule above asks for.
- **A free-tier id is a different route.** Its rate limits and retention terms can differ
  from the paid id's, so where both remain it is a choice between routes that differ in spend
  or exposure, which SKILL.md → Binding rules → Routing puts to the user.
- **Whether a candidate is a second opinion at all** is SKILL.md → Binding rules → Composed
  workflows: by resolved model, never by vendor or backend id.
