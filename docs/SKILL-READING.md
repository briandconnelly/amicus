# What each route of the skill makes a host read

This records how many bytes of `skills/collaborating-with-amicus/` a host loads for one call, by route, and what was decided from the figures (issue #819).
It is a dated measurement, not a contract: `scripts/measure_skill_reading.py` prints the current figures, and `tests/test_skill_contract.py` holds the ceilings that stop the sizes growing unnoticed.

## Why it was measured

The 2026-12-26 critical review counted the skill at 2,311 lines and about 160 KB, and concluded that a host reads 40 to 80 KB to make one call.
The total is right: `SKILL.md` and its 11 references came to 164,019 bytes when this was measured.
The conclusion had not been checked since ADR 0048 restructured the skill so that a route reads `SKILL.md` plus the `Rules` blocks its route names.

## How it is measured

`SKILL.md` → Binding rules → Required reading names, for each kind of call, the reference whose `Rules` block must have been read, and the moment by which.
The script turns that into bytes at two moments.
"Before the call" is what must be read before the route's first paid call, or before the free lookup for the discovery-only route.
"Through the result" adds what must be read before the result is interpreted, acted on or reported.

Each moment is counted two ways, because a `Rules` block is a section of a file and cannot be fetched on its own.
"Files" is `SKILL.md` plus every named reference, whole: what a host that opens a reference to read its block loads.
"Blocks" is `SKILL.md` whole plus only the `## Rules` block of each named reference: no host loads exactly this, and a rule may send a host to text outside its block, so it is the lower bound.
A reference is counted once for a route, however many rules send a host to it.

Each route is one concrete situation in which the call succeeds.
A failed call, a host's denial or a malformed response adds `options-and-errors.md` (16,781 bytes whole, 5,911 for its block) to whichever route met it.
The three composed workflows and the server-down fallback each add their own reference on top of the route their calls take, and are not routes here.

## The figures

Measured on 2026-12-26 on the branch that fixed #816, in bytes, with kilobytes of 1,000 bytes in parentheses.

| Route | Before the call: files | Before the call: blocks | Through the result: files | Through the result: blocks |
| --- | ---: | ---: | ---: | ---: |
| discovery only | 19,092 (19.1 KB) | 19,092 (19.1 KB) | 19,092 (19.1 KB) | 19,092 (19.1 KB) |
| plain consult | 29,157 (29.2 KB) | 21,064 (21.1 KB) | 49,480 (49.5 KB) | 24,779 (24.8 KB) |
| `_async` consult | 42,645 (42.6 KB) | 22,714 (22.7 KB) | 62,968 (63.0 KB) | 26,429 (26.4 KB) |
| review | 29,157 (29.2 KB) | 21,064 (21.1 KB) | 49,480 (49.5 KB) | 24,779 (24.8 KB) |
| delegate | 62,388 (62.4 KB) | 28,205 (28.2 KB) | 100,438 (100.4 KB) | 34,720 (34.7 KB) |
| consult, backend reads files | 48,900 (48.9 KB) | 26,555 (26.6 KB) | 69,223 (69.2 KB) | 30,270 (30.3 KB) |
| keyed sync consult | 59,426 (59.4 KB) | 28,625 (28.6 KB) | 79,749 (79.7 KB) | 32,340 (32.3 KB) |
| pi consult | 62,376 (62.4 KB) | 30,863 (30.9 KB) | 82,699 (82.7 KB) | 34,578 (34.6 KB) |
| pi delegate | 75,864 (75.9 KB) | 32,513 (32.5 KB) | 113,914 (113.9 KB) | 39,028 (39.0 KB) |

The first five routes are the ones issue #819 names.
The plain consult is sync and unkeyed, on one named ready harness, with its evidence supplied inline; the review is the same call shape through `amicus_review_changes`.
The delegate is `amicus_delegate_async` on codex, whose result is taken with `amicus_job_export_diff`.
A delegate's backend always reads its worktree itself, which is one of the conditions that send a host to `choosing-a-backend.md`, so that reference is on every delegate route.
The other four are the conditions that add a reference to one of those: a backend that must read the repository itself or a choice among routes, an `idempotency_key`, and a `pi` route whose model the host weighs and proposes.

## What the figures say

A plain consult reads 49.5 KB through its result, counted as whole files.
ADR 0048 recorded 67.2 KB for the same route before the restructuring and 46.4 KB after it, on the same convention, so the route is 3.1 KB above where the restructuring left it and 17.7 KB below where it started.
Before its first paid call, that route reads 29.2 KB.

Whether the review's 40 to 80 KB holds depends on the moment it is read at, so it is taken at each, as whole files.
Before the first call, two of the five routes the issue names fall inside it, the `_async` consult at 42.6 KB and the delegate at 62.4 KB, and three fall below it: the discovery-only route at 19.1 KB and the plain consult and the review at 29.2 KB each.
Through the result, three fall inside it, the plain consult and the review at 49.5 KB and the `_async` consult at 63.0 KB, while the discovery-only route stays below it and the delegate is above it at 100.4 KB.
Of the four added routes, all are inside the range before the call, and two are above it through the result: the `pi` consult at 82.7 KB and the `pi` delegate at 113.9 KB.
So the range understates the delegate routes and overstates what the most common call reads before it is made.

`SKILL.md` is 19.1 KB of every route, which is 39% of a plain consult's whole-file read and 77% of its block-only read.

The gap between the two countings is the larger finding.
The `Rules` blocks a plain consult is bound to come to 5.7 KB, and a delegate's to 15.6 KB, on top of the body.
Counted as whole files the same routes add 30.4 KB and 81.3 KB, so between half and two thirds of what a route loads lies outside the blocks it is bound to.
That gap is an upper bound on what a separately retrievable block could save, not the saving itself, because a rule can bind a host to text outside its block.
The delegate route is the clear case: the rules of `reviewing-a-returned-diff.md` require the four checks and the response contract, and both are defined below the block.
How much of each gap is required in that way was not measured.

The review also claimed that more binding rules lower compliance with the important ones.
Nothing here measures that: these are byte counts, and no figure in this document is evidence for or against it.

## Decision

No route's rules are cut.
The rules that prevent a paid or unsafe mistake stay whatever they cost: the ones against double spend, calling a backend that is not ready, carrier exposure, reading a result that covered nothing as complete, reading the job store, and applying a diff that was not reviewed.
The block-only figures show those rules are not where the size is.

No reduction is made to the plain consult or review route.
It is within 3.1 KB of ADR 0048's result, and the ceiling in `tests/test_skill_contract.py` already refuses further growth.
Duplicated prose was looked for first, as the issue asked, by searching for runs of ten words shared between the three files on that path: the only match was the one-line pointer back to Required reading that `active-workflows.md` and `reading-results.md` both open their `Rules` block with.
That search sees verbatim repetition only, so a paraphrase of one rule in another file would not show in it, and none is claimed absent.

One reduction is worth designing, and it is tracked as issue #820: let a host read a reference's `Rules` block without loading the explanation under it.
That issue is now resolved, and "After issue #820" below records how and what it measured.
It is the only change found that moves a route by tens of kilobytes rather than hundreds of bytes, and it removes no rule.
It is a follow-up rather than part of this record because it changes the layout ADR 0048 set and the tests that hold it, which is a decision of its own.

## After issue #820: a ranged read

Issue #820 is resolved by [ADR 0060](adr/0060-a-references-rules-can-be-read-without-the-rest-of-the-file.md).
A reference stays one file that opens with its `Rules` block, and `SKILL.md` states for each reference the line through which a host must read.
A host that can read a line range may stop there; a host that cannot reads the file, as before.

That adds a third counting.
"Ranged" is `SKILL.md` plus each named reference up to its stated line, or whole where `SKILL.md` lists it as `all`.
It is what a host loads when it stops where the skill says it may.
It sits between the other two: above "blocks" because a stated line also covers each reference's opening lines and, for `active-workflows.md` and `reading-results.md`, the one section their rules send a host on to, and below "files" wherever a reference is not read whole.

Measured on 2026-12-26 on the branch that resolved #820, in bytes, with kilobytes of 1,000 bytes in parentheses.
The figures in "The figures" above are the ones from before that change, and are kept for comparison.

| Route | Before the call: files | Before the call: ranged | Before the call: blocks | Through the result: files | Through the result: ranged | Through the result: blocks |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| discovery only | 19,748 (19.7 KB) | 19,748 (19.7 KB) | 19,748 (19.7 KB) | 19,748 (19.7 KB) | 19,748 (19.7 KB) | 19,748 (19.7 KB) |
| plain consult | 29,813 (29.8 KB) | 24,140 (24.1 KB) | 21,720 (21.7 KB) | 50,130 (50.1 KB) | 29,126 (29.1 KB) | 25,429 (25.4 KB) |
| _async consult | 43,301 (43.3 KB) | 26,021 (26.0 KB) | 23,370 (23.4 KB) | 63,618 (63.6 KB) | 31,007 (31.0 KB) | 27,079 (27.1 KB) |
| review | 29,813 (29.8 KB) | 24,140 (24.1 KB) | 21,720 (21.7 KB) | 50,130 (50.1 KB) | 29,126 (29.1 KB) | 25,429 (25.4 KB) |
| delegate | 63,044 (63.0 KB) | 32,007 (32.0 KB) | 28,861 (28.9 KB) | 101,088 (101.1 KB) | 54,720 (54.7 KB) | 35,370 (35.4 KB) |
| consult, backend reads files | 49,556 (49.6 KB) | 30,126 (30.1 KB) | 27,211 (27.2 KB) | 69,873 (69.9 KB) | 35,112 (35.1 KB) | 30,920 (30.9 KB) |
| keyed sync consult | 60,082 (60.1 KB) | 32,127 (32.1 KB) | 29,281 (29.3 KB) | 80,399 (80.4 KB) | 37,113 (37.1 KB) | 32,990 (33.0 KB) |
| pi consult | 63,032 (63.0 KB) | 34,767 (34.8 KB) | 31,519 (31.5 KB) | 83,349 (83.3 KB) | 39,753 (39.8 KB) | 35,228 (35.2 KB) |
| pi delegate | 76,520 (76.5 KB) | 36,648 (36.6 KB) | 33,169 (33.2 KB) | 114,564 (114.6 KB) | 59,361 (59.4 KB) | 39,678 (39.7 KB) |

Through its result, a plain consult or a review reads 29.1 KB ranged, against 49.5 KB as whole files before the change and 50.1 KB as whole files after it.
The `_async` consult reads 31.0 KB against 63.0 KB before, the delegate 54.7 KB against 100.4 KB, and the `pi` delegate 59.4 KB against 113.9 KB.
Before the first paid call, a plain consult reads 24.1 KB ranged against 29.2 KB before.

The whole-file figures rose by 656 bytes on the discovery-only route and before the call on every paid route, which is what the sentence under Required reading and the list of lines under Semantics added to `SKILL.md`.
Through the result they rose by 650 bytes, because every paid route reads `reading-results.md` there and that file is six bytes smaller.
A host with no ranged read pays that and saves nothing; the skill served over MCP resources is fetched a file at a time, so such a host is in that position.
Outside `SKILL.md`, no reference grew: `reading-results.md` had one section moved up and one phrase reworded, and is six bytes smaller.

The delegate routes keep the most, because `reviewing-a-returned-diff.md` is read whole: its rules require the four checks and the response contract, which are most of the file.
Three of the four references no route reads are whole-file too, for the same kind of reason: `blind-comparison.md`, `independent-attempt.md` and `server-down-fallback.md`.
So the "upper bound" this page warned about held: of the 65.7 KB between a delegate's files and its blocks before the change, the ranged read recovers 45.7 KB.

Whether a host that can read a range does stop at the stated line was not measured: these are byte counts of what the skill permits, not observations of a host.

## Re-measuring

```sh
uv run python scripts/measure_skill_reading.py
```

The routes are a hand reading of Required reading, stated in the script's `ROUTES`, so a change to Required reading means revisiting them.
`tests/test_measure_skill_reading.py` fails when the text of Required reading changes at all, until the routes have been read against the new wording and the digest the script holds is updated.
It also fails when a reference is on no route and not declared off-route, when a route's reading at either moment differs from the set the test writes out for it, or when the plain consult's figure disagrees with the sum `tests/test_skill_contract.py` holds under its ceiling.
The stated lines are held by `tests/test_skill_contract.py`: each must equal the last line of the section it covers, so an edit to a `Rules` block fails there until the line in `SKILL.md` is corrected, and the ranged figures move with it.
