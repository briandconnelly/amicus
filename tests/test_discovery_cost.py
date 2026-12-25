"""Wire-size ratchet for tools/list, per profile.

The least-capable realistic client preloads every tool definition, so the serialized
catalog is a per-session token tax. The budget is a ceiling equal to the last deliberate
measurement, so any growth fails; the measurement is kept beside it so a failure message
shows the drift. Raising a budget is a reviewed decision — say why in the PR body, and in
a paragraph below.

What this ratchet does and does not cover, scoped against captured host evidence rather
than assumed. It bounds the TOKEN COST of discovery. It is not a measure of first-call
success, and a green run here is no evidence that an agent picks the right tool.

The preloading client this budget is written for is real but is not universal. Codex CLI
0.153.4 preloads the catalog, so the tax is paid per session there. Claude Code 2.1.263
does not: it defers MCP tool definitions behind a ToolSearch lookup, so the wire size is a
smaller tax on that host than the budget assumes
(docs/host-captures/install-smoke/claude-code/2.1.263/notes.md). The budget stays the
worst-case ceiling for the clients that do preload.

Measured 2026-09-12 at schema-18 (18 tools; every model result carries
findings_diagnostics, both review tools publish what `confidence` means, the published
stability tier is inside the closed set, both review tools and the dry run carry
`coverage`, and the repeated parameter prose is compressed): see MEASURED.

What is measured: the `tools/list` result body a real `amicus.server` stdio subprocess
writes for a handshake-era (2025-11-25) client, byte for byte (`manifest.tools_list_wire`
takes the `result` text straight off the response line, never re-serialized). That era is
the one both captured hosts negotiate, so this is the body they receive: the plain result,
with no cache envelope and no serverInfo `_meta`; the 2026-07-28 body adds those (~150
bytes) and orders keys differently, and is not measured. Until schema-17 the instrument
re-encoded the bare tool records in-process with ASCII escaping, which was ~130 bytes off
and, being a re-serialization, ordered keys differently from the wire; the pre-change
figure below is on the current instrument, so the two are comparable. The ratchet stays in
bytes so CI never depends on a tokenizer. The token figures are reference-encoding counts
of that same wire text from `python -m amicus.manifest --measure --tokens` (tiktoken
0.14.0; `uv sync --group measure`), NOT the count any host or backend bills: neither
encoding is Claude Code's or Codex CLI's tokenizer. They replace the byte/4 proxy this
file used to assert, which was arithmetically the byte assertion again (ceil(size/4) <=
ceil(budget/4) whenever size <= budget) and measured nothing.

The schema-8 -> schema-9 raise (+5160 bytes) is deliberate, and most of it is prose. The
`findings_diagnostics` object itself costs ~1250 bytes across four paid tools' output
schemas, which the published schemas inline rather than $ref. The rest is the semantics
of the field, kept through _strip_schema_noise on purpose: `dropped: 0` does not mean
nothing was lost, and `dropped: null` means the count was unknowable. An MCP-only caller
has no skill file to read, so a field whose whole purpose is to prevent a misreading has
to carry that meaning on the wire or it will be misread (issue #38).

The schema-9 -> schema-10 raise (+1130 bytes) is the same trade on a smaller field. Adding
`unknown` to the confidence enum costs a dozen bytes; the rest is one description carried
byte-identically on both review tools, which is the duplication issue #41 is about. It is
kept because `confidence` is now two things - the backend's own rating, and the `low` amicus
substitutes where it also withholds the verdict - and it has two misreadings to prevent, both
of which invert the value: `unknown` read as a low rating, and a high rating read as evidence
that coverage was complete (issue #53).

The schema-11 -> schema-12 raise (+106 bytes) buys interpretability, not prose. 63 of it is
the tier name itself: nine tools carried `alpha`, seven bytes shorter than the `experimental`
that replaced it, and a tier outside the closed set is one an agent cannot filter on at all
(issue #43). The other 43 are `amicus_capabilities`'s output schema, which now publishes
`stability` as the three-value enum instead of a bare string, so a caller reads the legal set
off the schema rather than inferring it from one observed value.

The schema-15 -> schema-16 raise (+6560 bytes over the last MEASURED, 151 of which predates
it on main) is the `coverage` object, on exactly the three tools that return it: +2065 each
for amicus_review_changes and amicus_adversarial_review, and +2279 for amicus_dry_run, which
also gained `focus` and `max_input_bytes`. About 2660 bytes is structure - the object, its
RedactionSummary and their constraints, inlined per tool - and about 3750 is prose, after
compaction had already removed 3806 bytes. What remains guards specific misreadings: that
`complete` means every line was examined, that `focused` or `tree_changed_during_gather`
withheld something, that the tree-change signal's absence proves the tree held still, and
that a null `redaction` beside `redacted` means nothing was redacted (issue #65).

The schema-16 -> schema-17 DROP (-10474 bytes on the `all` profile: 105485 -> 95011; o200k_base
26046 -> 23800 tokens, cl100k_base 25151 -> 22915) is issue #41. Almost all of it is
repetition rather than removed meaning; the rest is narrowing, not removal. Each tool's schema
is self-contained on the wire, so the six parameter contracts in schemas/params.py were paid
once per tool that declares them (workspace_root fifteen times, reasoning_effort and
backend_options ten each): their inline summaries are now one line plus the amicus://params
pointer, and the elaboration moved into the `full` text there, which was already the
authoritative contract. The selection-time facts each summary must keep are pinned in
tests/test_params.py. `default: null`, which pydantic stamps on every optional parameter and
which said nothing beyond the parameter's absence from `required`, is stripped at list time
(compaction.py; ~2 KB). The two pointer descriptions on every outputSchema are one clause
each. The narrowing: the four async tools' `follow_up` is a JobFollowUp with `const`
next_step/tool instead of the whole RepairStep enum, which is not repetition but the
withdrawal of advertised values the field never carried. Nothing the earlier paragraphs chose
to keep was touched: the findings_diagnostics, confidence and coverage prose is intact.

The schema-17 -> schema-18 raise (+1744 bytes on the `all` profile: 95011 -> 96755) buys a
parameter, not prose. `idempotency_key` reached the four sync paid tools (#66): four more
copies of the same one-line summary plus its schema property are about 1000 bytes, the
irreducible cost of the per-tool summary shape #41 chose. The rest is the keyed-wait
qualification on `timeout_seconds` and the two server-instructions sentences that used to say
categorically that a sync timeout terminates the run and that cancelling a task cancels its
job; both are now false for a keyed call, and a description that stays categorical would
misdirect the agent that reads it; the `timeout_seconds` sentence also says that for a keyed
call it bounds only the wait, because the run gets the job deadline. Three error codes were
added to each sync tool's catalog, which lives in amicus_capabilities and not on this wire.

The schema-21 -> schema-22 raise (+1517 bytes on the `all` profile: 96886 -> 98403) buys a
concise default on the two free discovery tools (#46), and is paid back on the first call to
either: the default amicus_capabilities result fell from 27,842 to 14,864 bytes and the default
amicus_backends result from 17,250 to 4,000, both carriers. On this wire it is two new
parameters, amicus_backends' `detail` and amicus_capabilities' `include_tool_details`, each
with the one-line description that says what the projection leaves out; the four disclosure
fields on amicus_backends' outputSchema, which now carry one short description each so a
reader of the schema knows an absent key means "not requested" and a null means no loaded
plugin declares one;
the new `omitted_fields` property that names the projection in-band; and the two tool
descriptions, which now say to read detail=full before the first paid call.

The schema-22 -> schema-23 raise (+5825 bytes on the `all` profile: 98403 -> 104228) is
`lists_diagnostics` on the three tools whose prose lists are parsed from backend output
(#52), the same trade #38 made for `findings_diagnostics` and about the same size. About 1750
bytes is prose: one description per tool, carried on the field rather than on each member's
`reasons`, where the first draft inlined it nine times for 2400 bytes more. The rest is
structure - the object, its three nullable members and their `dropped`/`reasons` shape, inlined
per tool. The prose guards the misreadings the field exists to prevent: that a null member
beside an empty list means the backend said none, and that `dropped: 0` under
`number_stringified` means nothing was lost. amicus_delegate does not carry the field, so it
pays nothing. 644 of the bytes are one clause on both diagnostics' descriptions, on every
tool that carries them, naming the case Copilot's review found undocumented: on a `not_run`
review no backend ran, both are null, and `review_status` is the signal.

The schema-26 -> schema-27 raise (+9042 bytes on the `all` profile: 104676 -> 113718) is the
deprecation window for `amicus_dry_run`, and it is temporary (#98, ADR 0028). The review preview
now ships under its own name, `amicus_review_changes_dry_run`, and the old name stays listed as
a deprecated alias until 0.5.0, so almost all of the bytes are the alias's record. It keeps the
whole record: the same input schema, so callers keep working; the same outputSchema byte for
byte, because [3.output-schema] binds every data-bearing tool; and the replacement's description
behind a one-sentence deprecation lead, because a host may never show `_meta` to the model and
the sentence saying a preview does not bound what the backend reads has to survive on either
name. A lean alias without the outputSchema would have cost about 4 KB less and was rejected
for that reason. The bytes come back when the alias is removed. The 448 bytes between the last
MEASURED and 104676 predate this change: they accumulated on main inside the old budget.

The schema-28 -> schema-29 raise (+953 bytes on the `all` profile: 113730 -> 114683) makes the
job hint honest about terminal jobs (#101). A replayed keyed `_async` start can hand back a job
that has already finished, whose `poll_after_ms` is now null. All 953 bytes are tool records.
The field gains a null branch on the four `_async` outputSchemas, 28 bytes each. It gains a
one-line description, 112 bytes on each of the six outputSchemas that carry it: the four
`_async` tools, amicus_job_status and amicus_job_cancel. Without it, a schema-only reader sees
an integer-or-null with no rule for the null. The four `_async` descriptions gain 29 bytes each
and amicus_job_status's gains 53, so that every instruction to wait on the hint says it applies
only while the job runs. The 12 bytes between the last MEASURED and 113730 predate this change:
they accumulated on main inside the old budget.

The schema-31 -> schema-32 raise (+832 bytes on every profile: all 114780 -> 115612) delivers a
review whose answer amicus could not read instead of discarding it (#139). It adds the
`unstructured` value to `review_status` and says what it means where a caller reads that field
and the diagnostics beside it, on amicus_review_changes and amicus_adversarial_review. About 530
bytes are the enum value and one sentence each on `findings_diagnostics` and `lists_diagnostics`
saying what they report when nothing was parsed. About 300 are a one-sentence `review_status`
description naming where the unparsed answer is, cut from a 606-byte draft that also restated
`completed` and `not_run`.

The schema-32 -> schema-33 raise (+704 bytes on every profile: all 115612 -> 116316) stops
`max_budget_usd` from reading as a ceiling (#158). All 704 bytes are the option's description,
64 bytes longer on each of the eleven input schemas that inline `backend_options`: "per-call
best-effort spend cap" becomes "per-call stop threshold ... checked only between model calls, so
the estimated cost can exceed it". A recorded budget stop carried the cost 4.972 times past the
threshold on one tiny call, and a caller who reads the field as a cap budgets on it; the
sentence that prevents that has to be on the wire, since the field is where it is read. It states
the mechanism and no overshoot bound.

The schema-33 -> schema-34 move (-7 bytes on every profile: all 116316 -> 116309) is the
`amicus_backends` description saying "env warnings" where it said "legacy-env warnings" (#176):
the sibling env names are no longer read, so there is no legacy-env warning to name, and the
retired-name warning the tombstones add is an env warning like any other. Nothing else on the
wire moves. MEASURED and BUDGET both move down by the 7 bytes, so the budget keeps no headroom.

The schema-34 -> schema-35 raise (+2976 bytes on every profile: all 116309 -> 119285) is the
retention disclosure of #163 (ADR 0035): 321 bytes of `tools/_resolve.RECORD_RETENTION` on each
of the eight paid tools, sync and async, saying the job record keeps the backend's whole answer,
best-effort secret-redacted and able to quote the caller's inputs, whatever `detail` delivered
it, and what ends it (expiry, removed lazily on a later job call; the cap; consume); plus 68
bytes on each of the six `detail` parameters saying `detail` shapes delivery only. The record
has kept the answer since M2; what was missing was the sentence where the spend is. MEASURED
and BUDGET both move by the 2976 bytes, so the budget keeps no headroom.

The schema-35 -> schema-36 raise (+888 bytes, 119285 -> 120173 on "all") is #140's new
`findings_diagnostics` reason, `backend_artifact_reference_removed`: the enum value and one
sentence of `_REASONS_DESC`, inlined once per tool that carries findings, sync and async. A
first draft cost 1344; the sentence was cut to what a caller needs (what was cleared, that
nothing openable was lost) and a second mention in `dropped`'s description was removed.
MEASURED and BUDGET both move by the 888 bytes, so the budget keeps no headroom.

The schema-37 -> schema-38 raise (+1456 bytes, 120173 -> 121629 on "all") is #103 and #178,
each measured alone on the wire rather than estimated. #103 gives the async handle a second
`follow_up` shape, `JobResultFollowUp`, so a terminal handle can say fetch rather than poll:
1384 bytes, 346 on each of the four `_async` tools, for a shape with no description at all. It
has to be a second correlated shape rather than two widened literals, which would admit a
mismatched step/tool pair, so that is the floor. #178's corrected `idempotency_key` summary is
9 bytes longer on each of the eight paid tools (72). schema-37 itself moved nothing here:
error codes do not ride tools/list.
MEASURED and BUDGET both move by the 1456 bytes, so the budget keeps no headroom.

The schema-38 -> schema-39 DROP (-9076 bytes, 121629 -> 112553 on "all") is #204: the
deprecated `amicus_dry_run` alias is removed at the end of its window. It carried the review
preview's whole input schema and outputSchema a second time, plus its deprecation marker and
the deprecation sentence at the head of its description, which is the temporary cost the
schema-27 paragraph above said would come back at removal (ADR 0028). Measured on the wire,
not computed. MEASURED and BUDGET both move down by the 9076 bytes, so the budget keeps no
headroom.

The schema-39 -> schema-40 DROP (-2 bytes, 112553 -> 112551 on "all") is #213:
`amicus_job_consume_result` and `amicus_job_cancel` now carry `destructiveHint: true`, one
byte shorter than `false` on each. The `annotations_reading` sentence that explains it is
on `amicus_capabilities`'s result, not on tools/list. Measured on the wire. MEASURED and
BUDGET both move down by the 2 bytes, so the budget keeps no headroom.

The schema-43 -> schema-44 raise (+132 bytes on every profile: all 112551 -> 112683) is #244:
the job cap no longer evicts a result nobody has fetched, and the retention sentences say so.
`tools/_resolve.RECORD_RETENTION` gains "once returned" on each of the eight paid tools (14
bytes each, 112), and the three `amicus_job_*` read tools' retention sentence now says unfetched
results fill the cap and it refuses paid calls (job_cap_reached), 20 bytes over the old text in
all, after "read results promptly" was dropped as implied. A first draft cost 1338 bytes. The
new `job_cap_reached` code moves nothing here: error codes do not ride tools/list. Measured on
the wire. MEASURED and BUDGET both move by the 132 bytes, so the budget keeps no headroom.

The schema-44 -> schema-45 raise (+134 bytes on every profile: all 112683 -> 112817) is #245
and #246: #245's `timeout` contract change rides error envelopes, not tools/list, so it moves
nothing here. #246 narrows each paid tool's `backend` enum to the set the verb actually accepts
(ADR 0040). Two contributors, each measured alone (the other reverted, per profile; the same
delta on every profile): amicus_delegate, amicus_delegate_async and amicus_delegate_dry_run
drop `claude` from their `backend` enum and reword its description to name the omission
("codex | kimi (claude stays review-only)"), +27 bytes net across the three tools.
amicus_adversarial_review and amicus_adversarial_review_async narrow their `backend` enum to
`claude` alone, reword its description ("claude, the only backend with adversarial_review in
v1"), and gain a clause in the tool description itself ("listed in every profile,
backend_unavailable unless claude is enabled"), +107 bytes net across the two tools; the
clause's first wording ("listed in every profile, and backend_unavailable while claude is not
in AMICUS_BACKENDS") cost 18 bytes more and was shortened under the same schema-45 number.
27 + 107 = 134. Measured on the wire. MEASURED and BUDGET both move by the 134 bytes, so the
budget keeps no headroom.

The schema-45 -> schema-46 move (#248) changes nothing here: the new `root_not_a_directory`
token is in the `workspace_root` contract at `amicus://params`, a resource body, not
tools/list. Measured on the wire: all 112817, codex-pi 112825, claude 112817, as before.

The schema-47 drop (-396 bytes on every profile: all 112817 -> 112421) is #250: every tool
record lost FastMCP's `_meta.fastmcp` block, which `server._install_meta_strip` removes after
FastMCP adds it, 22 bytes on each of the 18 tools. Measured alone (the strip disabled, every
other #250 change kept): 112817 on `all`, so the strip is the whole move; the stability tier,
the template descriptions, the static read TTL and the dropped `logging` capability ride
resources, capabilities or the handshake, not tools/list. Measured on the wire. MEASURED and
BUDGET both move down by the 396 bytes, so the budget keeps no headroom.

The schema-48 raise (+954 bytes on every profile: all 112421 -> 113375) is #249, paging
amicus_job_list by cursor (ADR 0042). Two contributors, the first measured alone (the 0.6.0
description restored, the schema kept: 113172): the tool description replaces "truncated:
true, no cursor" with how to pass next_cursor as has_more's continuation and names the
per-workspace cap AMICUS_JOB_MAX_COUNT with its per-process overshoot, +203 bytes; the schema,
+751 bytes: the `cursor` input property, and the `has_more` and `next_cursor` output
properties and a description on `truncated` naming it has_more's 0.6.0 alias, each described.
203 + 751 = 954. Measured on the wire. MEASURED and BUDGET both move by the 954 bytes, so the
budget keeps no headroom.

The schema-49 drop (-1270 bytes on every profile: all 113375 -> 112105) is #247's reduction
that needs no deprecation window: `timeout_seconds` and `detail` keep a one-line summary
with an `amicus://params` pointer, and their keyed-call and retention elaboration moves to
the resource's `full` text. Two contributors, the first measured alone (the old
`timeout_seconds` description restored, `detail` kept: 113021): `timeout_seconds` -916 bytes
across its four copies (229 each), `detail` -354 bytes across its six copies (59 each).
916 + 354 = 1270. Measured on the wire. MEASURED and BUDGET both move down by the 1270
bytes, so the budget keeps no headroom.

The schema-51 raise (+241 bytes on every profile: all 112105 -> 112346) is #266, letting
amicus_job_status wait for a running job. All of it is one property on that tool's input
schema: `wait_seconds`, 240 bytes on the wire (its 153-byte description, its integer type,
default and 0-50 bounds) plus the comma that joins it to `workspace_root`. The description
says to wait there and never on amicus's job store, which is the misuse the issue measured in
ten sessions; a bare integer with bounds would not have said why it exists. Measured on the
wire. MEASURED and BUDGET both move by the 241 bytes, so the budget keeps no headroom.

The schema-52 raise (+551 bytes on every profile: all 112346 -> 112897) is #272. Two
contributors, the first measured alone (the field unchanged: 112447). amicus_job_status's
description gains ", or pass a positive wait_seconds, which is itself the wait: call again at
once if it returns running", 101 bytes. The poll_after_ms field description gains ", unless
that poll passes a positive wait_seconds, which is itself the wait", 75 bytes on each of its
six copies (the four async starts, amicus_job_status and amicus_job_cancel), 450 bytes.
101 + 450 = 551. Both texts told an agent only to wait poll_after_ms before the next poll,
and an agent that does so after a call that already waited sleeps up to 30 s more for
nothing; the skill said to call again at once, so the two disagreed. Measured on the wire.
MEASURED and BUDGET both move by the 551 bytes, so the budget keeps no headroom.

The schema-53 raise (+405 bytes on every profile: all 112897 -> 113302) is #268. The `focus`
description gains its 500-character cap in prose and says supporting detail belongs in
extra_context, 81 bytes on each of its five copies (amicus_review_changes,
amicus_adversarial_review, their _async twins and amicus_review_changes_dry_run), 405 bytes.
The cap was only a maxLength, and an agent sent a 2,364-character review brief as focus and was
refused without being told where the brief belonged. The invalid_arguments repair hint it adds
is on the error envelope, not tools/list. Measured on the wire. MEASURED and BUDGET both move
by the 405 bytes, so the budget keeps no headroom.

The schema-54 raise (+454 bytes on every profile: all 113302 -> 113756) is #306. The
`detail` contract's `summary` and the `review_status` description say an unstructured review
carries raw_response.text at either detail, where each used to point at detail=full. Measured
on the wire. MEASURED and BUDGET both move by the 454 bytes, so the budget keeps no headroom.

The schema-55 raise (+419 bytes on every profile: all 113756 -> 114175) is the issues pointer.
All of it is one property on amicus_capabilities's output schema: `issues_url`, 418 bytes on
the wire (its string type and its 371-byte description) plus the comma that joins it to its
neighbour. The description is kept rather than stripped because it carries the obligations
that make the pointer safe to act on - offer it to the user rather than file, and put no
prompt input in a report - and a bare URL would have read as "file an issue". The Reference
sentence in the server instructions and the skill rule are not on tools/list. Measured on the
wire. MEASURED and BUDGET both move by the 419 bytes, so the budget keeps no headroom.

The schema-56 raise (+214 bytes on every profile: all 114175 -> 114389) is #326. All of it is
the `issues_url` description: a defect report now names the symbolic error code (a tool
failure's error.code, a resource-read failure's error.data.machine_code) rather than
error.code, which a resource read carries as an era-bound number; a backend's poor answer or a
correctly reported backend CLI failure is scoped out; and the report is said to be public.
Measured on the wire. MEASURED and BUDGET both move by the 214 bytes, so the budget keeps no
headroom.

The schema-57 raise (+205 bytes on every profile: all 114389 -> 114594) is #338. The three
diagnostics descriptions opened by calling every non-null reason a loss, though
severity_normalized and number_stringified lose nothing. `_REASONS_DESC` now leads "Why findings
were changed or not carried intact" (+10 bytes), `_DIAGNOSTICS_DESC` "What amicus changed or
could not carry intact in the backend's findings" and adds "`reasons` says which" (+33), each on
four copies, and `_LISTS_DESC` gains "changed or" (+11) on three: 4 x 43 + 3 x 11 = 205.
"Changed" rather than "normalized", because backend_artifact_reference_removed clears a `file`
and its `line`, which is not lossless. Measured on the wire. MEASURED and BUDGET both move by
the 205 bytes, so the budget keeps no headroom.

The schema-58 raise (+142 bytes on every profile: all 114594 -> 114736) is #351. All of it is
the `issues_url` description, which now names the correlation id a maintainer needs to find
the job record: when present, a tool failure's meta.job_id, else its error.request_id, and a
resource-read failure's error.data.request_id. The skill's rule already named it; the
description and the Reference sentence had not been updated to match. "When present", because
a pre-job failure carries no job id and a framework error that bypasses amicus's middleware
carries neither. Measured on the wire. MEASURED and BUDGET both move by the 142 bytes, so the
budget keeps no headroom.
The schema-59 raise (+210 bytes on every profile: all 114736 -> 114946) is #414. All of it is
amicus_models's outputSchema, which gains `truncated` and `truncation_hint`. A kimi catalog past
the entry bound was listed cut with nothing saying so, so an absent alias read as an invalid
one. The `truncated` description is kept rather than stripped because it carries that
reading: an absent slug may still be valid. A first draft of it cost 51 bytes more. Measured on
the wire. MEASURED and BUDGET both move by the 210 bytes, so the budget keeps no headroom.

The schema-60 raise (+114 bytes on every profile: all 114946 -> 115060) is M9, the pi backend
(#423), and none of it is new prose. Every `backend` parameter gains `pi`: on each of the
eleven tools that declare one (the five consult and review tools, the three delegate tools,
amicus_backends, amicus_models and amicus_job_list) its enum gains `,"pi"` (5 bytes) and its
description names it (` | pi`, 5 bytes), 110 bytes; amicus_delegate's description says
"Codex, Kimi and Pi" where it said "Codex and Kimi", 4 bytes. 110 + 4 = 114, measured per tool
record. The adversarial review tools stay claude-only and do not move. The server
instructions also name pi, but they ride the handshake, not tools/list. Measured on the wire.
MEASURED and BUDGET both move by the 114 bytes, so the budget keeps no headroom.

The schema-61 raise (+452 bytes on every profile: all 115060 -> 115512) is the kimi
deprecation (#423). All of it is one property on amicus_backends's output schema: each
backend entry's `deprecation`, 452 bytes on the wire (`"deprecation":` and its joining comma,
15; the inline marker schema with its four fields and its null branch, 314; and its kept
description with its key, 123). The description says null means not deprecated and that every
envelope naming the backend in meta.backend carries the same marker as meta.deprecation; a
first draft of it cost 134 bytes more. meta.deprecation itself rides the opaque result-meta
pointer, so it adds nothing to tools/list. Measured on the wire. MEASURED and BUDGET both move
by the 452 bytes, so the budget keeps no headroom.

The schema-62 raise (+440 bytes on every profile: all 115512 -> 115952) is #430, which makes
the surfaces say that `backend` names a harness, not a model, now that pi runs any provider's
model. The `model` description gains pi's rule (an exact provider/id, required unless
AMICUS_PI_MODEL is set) and drops "(advisory)", +25 bytes on each of the ten tools that
declare it, 250. Every `backend` description says "Harness to run" and marks kimi deprecated,
40 net: +6 on the six tools taking the four-backend enum, +4 on the three delegate tools, +13 on
the two optional filters (amicus_backends, amicus_job_list), and -17 on the two adversarial
review tools, whose wording got shorter. Three tool descriptions grow, 150: amicus_consult
discloses pi's startup rename of .pi/commands/ to .pi/prompts/ (72), amicus_models says what
pi's listing holds (71), and amicus_delegate says amicus does not apply the diff and that kimi
and pi have no OS sandbox or network block (7). 250 + 40 + 150 = 440, measured per tool record.
The server instructions change too, but ride the handshake, not tools/list. Measured on the
wire. MEASURED and BUDGET both move by the 440 bytes, so the budget keeps no headroom.

The schema-65 raise (+88 bytes on every profile: all 115952 -> 116040) is #446. The
amicus_job_result description said "The record is retained, so a re-read is free." although a
successful fetch stamps the result delivered, which lets the per-workspace cap evict it for a
later paid call (ADR 0038); it now says "A re-read is free until the record expires or, once
this tool has returned it, the per-workspace cap evicts it for a later paid call." One
description, +88 bytes. The same change's server-instructions, annotations_reading and
amicus_backends egress edits ride the handshake and tool results, not tools/list. Measured on
the wire. MEASURED and BUDGET both move by the 88 bytes, so the budget keeps no headroom.

The schema-66 raise (+123 bytes on every profile: all 116040 -> 116163) is #440. All of it is
one kept description on amicus_capabilities's output schema: `error_codes` says that a code on
no tool_details row is resource-only (resource_not_found) or reserved, returned by no tool
today, because the catalog keeps six codes no tool path emits and an agent had no way to tell
them from undocumented ones. A first draft of it cost 55 bytes more. The rows themselves are in
detail=full results, and the self-repair and meta changes of the same PR ride the error
envelope and amicus://result-meta, not tools/list. Measured on the wire. MEASURED and BUDGET
both move by the 123 bytes, so the budget keeps no headroom.

The schema-67 move (#426) adds no byte to any tool record and moves no profile's size; it moves
which profile carries which size. kimi now declares its paid calls destructive, because it has
no sandbox and a worktree changes its cwd, not its reach, so the codex-pi profile's eight
active tools carry `destructiveHint: true` and it drops to the `all` and `claude` size,
116171 -> 116163, one byte per active tool. The new `codex` profile is the one whose paid tools
still say `false`, and it measures 116171, the size codex-pi had. The annotations_reading
sentence that names Kimi rides amicus_capabilities's result, not tools/list. Measured on the
wire. MEASURED and BUDGET both move with it, so the budget keeps no headroom.

The schema-68 DROP (-101 bytes on every profile: all 116163 -> 116062) is #478. The `base` and
`scope` descriptions said an omitted `base` meant the upstream, which nothing resolves; they now
say `base` is required for scope=branch, in fewer bytes, on every tool that carries them.
Measured on the wire. MEASURED and BUDGET both move down by the 101 bytes, so the budget keeps
no headroom.

The schema-69 growth (+196 bytes on every profile: all 116062 -> 116258) is #503. Agents in
past sessions sent wait_seconds over its cap and scope=commit without `commit`, so the
wait_seconds and amicus_job_status descriptions now state the 0-50 bound and the scope and
commit descriptions state that scope=commit requires `commit`. Measured on the wire. MEASURED
and BUDGET both move up by the 196 bytes, so the budget keeps no headroom.

The schema-70 growth (+174 bytes on every profile: all 116258 -> 116432) is #508. The
amicus_delegate_async description now says the backend stops a short reserve before the job
deadline, that the timeout error carries its incomplete diff as `partial`, and that slow
verification such as a full test suite belongs outside the task, which is what ran a past
delegate into the deadline. The `partial` field itself rides only error results, which no
outputSchema carries. Measured on the wire. MEASURED and BUDGET both move up by the 174 bytes,
so the budget keeps no headroom.

The schema-71 growth (+322 bytes on every profile: all 116432 -> 116754) is the token limits on
amicus_models. All of it is that tool's outputSchema: ModelInfo gains `context_tokens` and
`max_output_tokens`, two nullable integers, each with a kept description (87 and 70 bytes of
text). pi's listing already printed both columns and amicus discarded them, so a caller could
not tell from amicus whether a prompt fits a model. The descriptions are kept rather than
stripped because pi's figures are parsed from a rounded display: an integer that does not say
so reads as exact. A first draft cost 59 bytes more, 32 of them a clause in the tool
description that the schema already carries. Measured on the wire. MEASURED and BUDGET both
move up by the 322 bytes, so the budget keeps no headroom.

The schema-72 raise (+100 bytes on every profile: all 116754 -> 116854) is #511. ModelInfo's
`supported_reasoning_efforts` gains a kept description, 115 bytes with its key, saying pi lists
its own vocabulary rather than the model's levels and may run another; the field name alone
read as the model's real set, and a caller that chose a cheaper listed effort could be billed
for a higher one. The reasoning_effort summary and the amicus_models description each shrink a
little, as they drop "each model's set" and "advertised". Measured on the wire. MEASURED and
BUDGET both move up by the 100 bytes, so the budget keeps no headroom.

The schema-78 raise (+535 bytes on every profile: all 116854 -> 117389) is #554, pi's catalog
prices on amicus_models. All of it is that tool's outputSchema: ModelInfo gains a nullable
`pricing` object of four rates and a `tiers` array of five-field objects, both closed, and one
kept description of 264 bytes. A host could not tell from amicus what a pi model costs, nor
whether a prepaid provider would refuse a call. The description is kept because the two
readings a bare number invites are both wrong: the figures are a snapshot of pi's cached
catalog rather than a quote, and null is unknown rather than free. Tiers are carried in full
because a base rate alone understates a long request, and 34 of the bytes say that a tier's
threshold counts cache reads and writes, as pi's does: without them a caller comparing the
uncached input alone picks the wrong tier. A first draft cost 27 bytes more, a clause in the
tool description that the schema already carries. Measured on the wire. MEASURED and BUDGET
both move up by the 535 bytes, so the budget keeps no headroom.

The schema-79 raise (+386 bytes on every profile: all 117389 -> 117775) is #559, the reasoning
levels pi's catalog advertises on amicus_models. Most of it is that tool's outputSchema:
ModelInfo gains `advertised_reasoning_efforts`, a nullable string list with a kept description
saying it is pi only, a snapshot, never checked against the provider, that pi can still run
another level and warns, and that null is unknown while [] is none; without it a list reads as
a guarantee, and [] and null read alike. `supported_reasoning_efforts`'s description now says
pi's list is the vocabulary amicus accepts pre-spend, and the amicus_models description names
both sets. The reasoning_effort summary, carried on ten tools, says "per-model sets" in a byte
fewer than "advisory values", so it no longer describes one advisory set; a first draft that
named both sets there cost 160 bytes more. Measured on the wire. MEASURED and BUDGET both move
up by the 386 bytes, so the budget keeps no headroom.

The schema-80 raise (+1817 bytes on every profile: all 117775 -> 119592) is #560, the
optional `query` on amicus_models (ADR 0053). It is all that tool's record. The input schema
gains `query`, a closed nullable object of six members with their bounds and a one-line
summary pointing at amicus://params, where the full contract lives: about 720 bytes, as one
object rather than six flat arguments that would each carry a description. The outputSchema
gains `selection`, a closed nullable object of six counts and `price_basis`, with one kept
description saying the counts are disjoint, in what order a row is tested, and that unknown
never passes a bound: about 770 bytes. A first draft, with kept descriptions on two members
as well and a longer tool description, cost 461 bytes more. The rest is the
tool description, which says what `query` does, that `truncated` speaks of the scan and
omitted_by_limit of the limit, and that a short result is no evidence a model is unavailable,
and `truncated`'s kept description, which says the same for a query. Measured on the wire.
MEASURED and BUDGET both move up by the 1817 bytes, so the budget keeps no headroom.

The schema-81 raise (+2325 bytes on every profile: all 119592 -> 121917) is #556, the new
amicus_job_export_diff (ADR 0054). Its record is 2271 bytes: an outputSchema of 722 bytes,
the same opaque JOB_RESULT_SCHEMA amicus_job_result publishes; an inputSchema of 800 bytes
for job_id, workspace_root and `path`, whose one-line summary says it must be absolute, a
new file and never overwritten, and points at amicus://params for the refusal reasons; and a
426-character description carrying the facts the plan requires (one new file on the server's
filesystem, nothing applied, the diff a proposal, the digest, whether it is whole, the file
outside retention). A first draft of that description cost 178 bytes more. The other 54
bytes are amicus_delegate_async's description naming the export beside amicus_job_result.
Measured on the wire. MEASURED and BUDGET both move up by the 2325 bytes, so the budget
keeps no headroom.

The schema-85 raise (+133 bytes on every profile: all 121917 -> 122050) is #619. All of it is
the new `slug_contains` member of amicus_models's `query` object in its inputSchema: the same
nullable, length-bounded, control-character-free string schema `slug_prefix` carries, with no
description, since the query's semantics live at amicus://params. Agents could not find a
model named in the middle of a provider/id slug with a prefix alone. Measured on the wire.
MEASURED and BUDGET both move up by the 133 bytes, so the budget keeps no headroom.

The schema-86 raise (+346 bytes on every profile: all 122050 -> 122396) is #616. All of it is
the required `baseline` object amicus_delegate's outputSchema now carries: source_commit and
tree, each a git object-id pattern, and seed, a three-value enum whose description says what
each outcome means, with the object's own description saying what a host compares it against
and that a tree id identifies uncommitted content. A stopped run's `partial` carries the same
object, but on the error schema, which tools/list does not publish. Without the seed text a
host could not tell a head_only_fallback from a clean tree, which is the outcome that tells it
to skip the replay. Measured on the wire. MEASURED and BUDGET both move up by the 346 bytes,
so the budget keeps no headroom.

The schema-88 raise (+407 bytes on every profile: all 122396 -> 122803) is #682, #684 and #686.
Four descriptions say what the gather now does: `scope` says a merge commit is diffed against
its first parent, `untracked` says `include` is repository-wide even from a nested
workspace_root, and the export path description and amicus_job_export_diff's own say that
meta.omitted_paths also names files withheld for an overlong line and that an export's
omissions are read there. Each is a behavior a caller cannot see from the call: a nested
workspace sends files outside its subdirectory, and a merge's patch is not the combined diff.
Measured on the wire. MEASURED and BUDGET both move up by the 407 bytes, so the budget keeps
no headroom.

The schema-89 raise (+69 bytes on every profile: all 122803 -> 122872) is #692. All of it is
one sentence on amicus_capabilities's `issues_url` description in its outputSchema, sending a
suspected vulnerability to private reporting per SECURITY.md rather than the public tracker
the field names; a first draft cost 171 bytes. The matching server-instructions sentence does
not ride tools/list. Without it an agent following the field files a vulnerability in public.
Measured on the wire. MEASURED and BUDGET both move up by the 69 bytes, so the budget keeps no
headroom.

The schema-90 raise (+216 bytes on every profile: all 122872 -> 123088) is #697, and all of
it is disclosure an _async twin owed and did not carry. 72 bytes are one sentence on
amicus_consult_async: pi may rename the workspace's .pi/commands/ to .pi/prompts/ at startup.
amicus_consult has said so since schema-62, at the same 72 bytes, and its twin runs the same
backend path, so a caller that read only the twin was never told. The other 144 are the
empty-scope sentence on the two review twins (59 and 83 bytes, plus the joining space each):
a scope that gathers nothing returns review_status=not_run with no spend. That is decided
before any backend runs, so it is as true of the job a twin starts, and
amicus_review_changes_async said only that starting a job commits to spend. The sync
descriptions are byte for byte what they were. All eight are now assembled from named parts
so that tests/test_twin_disclosures.py can compare the twins, which costs nothing on the
wire. Measured on the wire. MEASURED and BUDGET both move up by the 216 bytes, so the budget
keeps no headroom.

The schema-93 raise (+1910 bytes on every profile: all 123088 -> 124998) is #716, pi's
`backend_options.budget_basis`, and it is 191 bytes on each of the ten tools that carry the
closed `backend_options` object, which every tool inlines rather than referencing. The new
property, its two-value enum with a null branch, and a one-line description that sends the
detail to amicus://params are most of it; the rest is the `backend_options` summary naming the
key, which stays inside its 200-byte ceiling only by shortening "A key or value the backend
rejects" to "A rejected key or value". A first draft of the property description, which
explained both bases inline, cost 3300 bytes, and that explanation now lives in the params
contract. Measured on the wire. MEASURED and BUDGET both move up by the 1910 bytes, so the
budget keeps no headroom.

A further 410 bytes under the same schema-93 number (all 124998 -> 125408), 41 on each of the
ten tools, widen that property description with "(falls back to pi's price table, weaker)", so
an agent reading only the schema sees that `estimate` trades away part of the cap's guarantee
rather than reading it as a free upgrade. Measured on the wire. MEASURED and BUDGET both move
up by the 410 bytes, so the budget keeps no headroom.

The schema-94 raise (+757 bytes on every profile: all 125408 -> 126165) is #724, which lets a
job read wait up to 600 s and fetch in the same call. Most of it, about 580 bytes, is the
`wait_seconds` property newly carried by amicus_job_result and amicus_job_export_diff, roughly
290 bytes each; amicus_job_consume_result deliberately takes none, since a consume outliving its
client would delete a result nobody received. The rest is that property's description naming
the 50 s value that fits a 60 s timeout and a clause on the status, result and export
descriptions. A first draft, which explained the progress keepalive in every copy of the
property and put the wait on consume too, cost about 1600 bytes; the keepalive is now stated
once, in the polling reference. Measured on the wire. MEASURED and BUDGET both move up by the
757 bytes, so the budget keeps no headroom.

The schema-95 raise (+271 bytes on every profile: all 126165 -> 126436) is the #724 follow-up:
the four `_async` tool descriptions now name the one-call path #724 added, rather than only
poll-then-fetch. The consult, review and adversarial-review twins each gain ", or give
amicus_job_result a wait_seconds to wait and read in one call" (71 bytes each), and the delegate
twin gains "; either takes a wait_seconds to wait and read in one call" (58 bytes) after naming
both of its read tools. Measured on the wire. MEASURED and BUDGET both move up by the 271 bytes,
so the budget keeps no headroom.

The schema-96 raise (+7793 bytes on every profile: all 126436 -> 134229) is #711, a consult's
`context_paths` and its preview (ADR 0057). 6955 of it is one new tool, amicus_consult_dry_run,
and the comma that joins it: an input schema that repeats a consult's own parameters, the
closed `backend_options` object included, as every tool's does; an outputSchema of fourteen
fields with the redaction breakdown inlined; and four kept descriptions, 330 bytes in all, for
the readings a bare number invites (that `context_bytes` is the redacted size the cap is checked
against, that the cap rejects rather than cuts, that the counts include withheld files, and
that a null `redaction` covers both "nothing redacted" and "nothing packed"). A first draft of
those four cost 186 bytes more. The preview is a tool of its own because the size of a tree is
the one thing a caller cannot know before a packed consult, and the paid call's only answer to
an oversized one is a refusal. The other 838 are 419 on each consult twin: the `context_paths`
property with its bounds and a one-line summary that sends the detail to amicus://params (336),
and the egress sentence naming the packed files (83). A sentence on amicus_consult alone that
explained when to pack was dropped, 172 bytes, as the property summary already says it.
Measured on the wire. MEASURED and BUDGET both move up by the 7793 bytes, so the budget keeps
no headroom.

The schema-99 raise (+778 bytes on every profile: all 134229 -> 135007) is #735, `context_paths`
on both adversarial tools (ADR 0058). 672 of it is the same bounded property a consult twin
carries, 336 on each; the other 106 is the sync tool's description, which now names the packed
files among what it attacks with and splits its egress sentence into raw caller text and the
redacted diff and files. The async twin keeps "Same egress and feature gate." and adds nothing,
and there is no adversarial preview tool. Measured on the wire. MEASURED and BUDGET both move up
by the 778 bytes, so the budget keeps no headroom.

The schema-101 raise (+525 bytes on every profile: all 135007 -> 135532) is the recovery path
for a cut copy of the server instructions (ADR 0027, 2026-12-14 amendment). The instructions
told an agent whose copy was cut to call amicus_capabilities, whose payload did not carry the
text. All 525 bytes are on that one tool: the `include_instructions` input property and its
description, the `instructions` output property and its description, which is kept because it
says when the field is present, and one clause of the tool description. The text itself is
not in tools/list. Measured on the wire. MEASURED and BUDGET both move up by the 525 bytes, so
the budget keeps no headroom.

The schema-102 raise (+1311 bytes on every profile: all 135532 -> 136843) makes each paid
tool's disclosures stand on its own description, which is what a host shows at an approval
prompt. It is 1559 bytes of additions less 248 saved. The additions: the three `_async` twins
that said "Same egress." or "Same egress and feature gate." now state both in full, as their
sync tools do; the review, adversarial and delegate descriptions say that a backend with read
access reads files itself, outside what amicus gathered and redacted, which only the consult
said; both review egress lists name `focus`, which was sent and unlisted; the three sync
tools that did not name their twin for a long call now do; the adversarial twin gains the job
deadline and the commits-to-spend sentence the other three twins carry; and both
amicus_review_changes tools carry pi's `.pi/commands/` rename, which pi's contract says a
review causes. The saving is `tools/_resolve.RECORD_RETENTION`, 335 bytes down to 304 on each
of the eight paid tools, by punctuation alone: it keeps every term ADR 0035 names (the whole
answer whatever `detail` delivered, best-effort redaction, that it can quote inputs, the three
ways a record goes, and that an expired record waits for a later job call because there is no
daemon). A first cut dropped that last clause to save 47 bytes a tool, and review of the
change put it back: without it the sentence reads as though the answer is gone at the TTL. The
adversarial feature gate also loses "in v1" and "listed in every profile". Measured on the
wire. MEASURED and BUDGET both move up by the 1311 bytes, so the budget keeps no headroom.

The schema-103 drop (-358 bytes on every profile: all 136843 -> 136485) is parameter wording.
The `workspace_root` summary, carried by every tool that declares the parameter, says "pass
it on every call" in place of "a sessionless (2026-07-28) client must pass it", a condition an
agent cannot check; that is the saving. Against it: the `timeout_seconds` summary on the four
sync tools states the built-in 300 s default, the amicus_models and amicus_job_consume_result
descriptions spell out three fragments that needed the output schema to decode, and the
delegate tools' `detail` and the adversarial tools' `model` have their own shorter text, which
no longer describes an unstructured review or pi's model rule on tools that cannot reach
either. Measured on the wire. MEASURED and BUDGET both move down by the 358 bytes, so the
budget keeps no headroom.

The schema-104 raise (+2340 bytes on every profile: all 136485 -> 138825) makes a tool
definition found alone enough to choose and use it. A host that loads tools on demand shows one
definition with neither the server instructions nor the tool's siblings, and an external review
of the surface (2026-12-20) found what such a reader was missing. 1980 bytes are descriptions
and 360 are two parameter summaries. The four `_async` twins opened "Async twin of ..." and said
how to poll before what the work was, so each now carries its sync tool's task sentence word for
word and says how the handle is read in a part of its own (+202 to +430 a twin, the consult's
most, because it also gains what follows). All eight paid tools carry one first-use sentence
naming amicus_backends(detail=full), 63 bytes each with its joining space, which only the
instructions and amicus_backends itself said. Both consults name amicus_adversarial_review for a
deliberate challenge, and in place of a leading "Read-only" with pi's `.pi/commands/` rename
some 900 characters later they say which control read-only is on each backend and what it does
not bound, in the sentence before the rename. That sentence runs to about 150 bytes because the
short form, "the model gets no write access", was false: codex inherits the user's MCP servers,
which run outside its sandbox, and review of this change caught it. amicus_job_export_diff says
that exporting a stopped run's partial diff still returns that run's error (+177); amicus_models
and amicus_capabilities lead with the decision each supports (+30, +90), and amicus_backends
does so in 11 bytes fewer. The `idempotency_key` summary, on the eight paid tools, says the sync
and `_async` tools never share a key and that a replay needs matching effective arguments, sync
`detail` and `timeout_seconds` aside (+17 each); the `timeout_seconds` summary, on the four sync
tools, says a keyed call's value bounds only the wait and the job keeps its own deadline (+56
each). Nothing was removed to pay for it: `RECORD_RETENTION`, a quarter of the paid text, was
cut to its ADR 0035 terms at schema-102 and is unchanged. Measured on the wire. MEASURED and
BUDGET both move up by the 2340 bytes, so the budget keeps no headroom.

The schema-106 cut (-724 bytes on every profile: all 138825 -> 138101) is two changes. The
`backend_options` object carried the `BackendOptions` docstring as its own description, one
sentence restating the parameter description that sits beside it, on each of the eleven tools
that take the parameter (-92 each, -1012); it is a comment now, and the parameter description
is unchanged. Against that, the opaque success branch amicus_job_result,
amicus_job_consume_result and amicus_job_export_diff publish now requires `meta` and points
it at amicus://result-meta, as every paid tool's own success branch does (+96 each, +288):
every success envelope carries `meta`, and a client validating a delivered result could not
learn that from the schema. Measured on the wire. MEASURED and BUDGET both move down by the
724 bytes, so the budget keeps no headroom.

The schema-107 raise (+672 bytes on every profile: all 138101 -> 138773) is two disclosures a
checklist audit found missing from the definitions themselves. Each of the eight paid tools
says that its annotations describe the worst enabled backend, not the one `backend` selects
(+79 each, +632): ADR 0001 annotates that way under `[3.ap-mode-annotations]`, which asks a
combined tool to say so in its description, and until now only
amicus_capabilities.annotations_reading did, a call a host that shows one definition alone
never makes. amicus_job_list's `cursor` description gains the pointer to its new
amicus://params contract (+40), where lifetime, restart and best-effort consistency are
declared (`[8.cursor-lifetime]`); the contract itself is off the catalog. Nothing was removed
to pay for it: the consolidations that would are ADR 0043 and ADR 0045, both still Proposed.
Not in this figure: where the tasks extension loaded, the four sync paid tools also say when
they answer with a task (+196 each), which no measured profile enables. Measured on the wire.
MEASURED and BUDGET both move up by the 672 bytes, so the budget keeps no headroom.
"""

from __future__ import annotations

import pytest
from tests.conftest import spawned_server_env

from amicus import manifest

MEASURED: dict[str, int] = {
    "all": 138773,
    "codex": 138781,
    "codex-pi": 138773,
    "claude": 138773,
}
# The budget is a literal, not MEASURED rounded up to the next kilobyte as it was until
# 2026-09-14. The rounding left up to 1 KB of growth per bucket that no PR had to own, and
# this file records three such accumulations (448 and 12 bytes in the paragraphs above, and
# the 97 bytes between the schema-29 measurement and 114780, the consume-result wording of
# #94 that landed after it), each noticed only when the next deliberate raise re-measured.
# Any growth now fails until a PR raises BUDGET and says why; a shrink passes and shows as
# drift against MEASURED. Raising one means re-measuring and moving both.
BUDGET: dict[str, int] = {
    "all": 138773,
    "codex": 138781,
    "codex-pi": 138773,
    "claude": 138773,
}


@pytest.mark.parametrize("profile", sorted(manifest.PROFILES))
def test_tools_list_wire_size_budget(profile):
    size = manifest.tools_list_bytes(profile, env=spawned_server_env())
    assert size <= BUDGET[profile], (
        f"[{profile}] tools/list is {size} bytes (target {MEASURED[profile]}), over the "
        f"{BUDGET[profile]} budget. Compact a description or schema, or raise the budget "
        "deliberately."
    )


def test_measured_values_are_real():
    assert all(n > 0 for n in MEASURED.values())


@pytest.mark.parametrize("profile", sorted(manifest.PROFILES))
def test_the_budget_admits_no_unreviewed_growth(profile):
    """The negative control for the ratchet: one byte over the last deliberate measurement
    is over budget. A budget above MEASURED is exactly the unreviewed headroom the old
    rounding gave away, so raising one means re-measuring and moving both."""
    assert BUDGET[profile] == MEASURED[profile], (
        f"[{profile}] BUDGET {BUDGET[profile]} leaves {BUDGET[profile] - MEASURED[profile]} "
        f"bytes of headroom over MEASURED {MEASURED[profile]}"
    )
    assert MEASURED[profile] + 1 > BUDGET[profile]
