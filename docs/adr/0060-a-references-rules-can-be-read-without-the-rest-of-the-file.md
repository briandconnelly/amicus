# ADR 0060: a reference's rules can be read without the rest of the file

**Status:** Accepted (2026-12-26)

Amends [ADR 0048](0048-the-skill-body-carries-what-binds-every-use.md), which stands except where this record says otherwise.

## Context

ADR 0048 made a reference's `Rules` block binding through a Required reading rule in `SKILL.md`, and left the block where it was: a section of a file.
Issue #819 measured what that costs.
A host that opens a reference to read its block loads the whole file, and between half and two thirds of what a route loaded lay outside the blocks it was bound to: 49.5 KB against 24.8 KB for a plain consult through its result, and 100.4 KB against 34.7 KB for a delegate.
Issue #820 asked for a way to read the block without the explanation under it, and listed three options: split each reference into a rules file and an explanation file, keep one file with the block first and a stated end, or leave the layout.

Two facts shaped the choice.
Every reference already opened with its `Rules` block, so the block was a prefix of its file in all eleven.
And several blocks were not self-contained: a rule sent the host to text below it.
A Codex critique of the first draft of this change found three of those beyond the one #819 had named, and each held when checked against the files.
`active-workflows.md` sends every paid call to a brief checklist in the next section.
`reading-results.md` sent a host to its last section for the check each kind of claim needs.
`independent-attempt.md` requires reclassification when a trigger defined four sections down holds, `server-down-fallback.md` allows only a command defined further down, `blind-comparison.md` refers to its order-swapped second call, and `reviewing-a-returned-diff.md` requires four checks and a response contract that are most of the file.

## Decision

**A reference stays one file, and opens with its `Rules` block.**
Splitting each reference in two was rejected.
It doubles the number of files, moves every link and every test anchor, and makes a host that needs the explanation read two files where it read one.
It also would not have removed the dependencies above: a rules file whose rules name a checklist still needs the checklist.

**`SKILL.md` states, for each reference, the line through which a host must read.**
The list is under Semantics, in "Where a reference's rules end", and one sentence under Binding rules → Required reading gives it force: a host that can read a line range may stop at that line, and reads on when a rule it acts on names text below it; any other host reads the file.
The line is the last line of the `Rules` block, or of the section the block's rules send a host on to where that section adjoins it.
For `active-workflows.md` that is the brief checklist, and for `reading-results.md` it is the verification table, which moved up to follow the block so that it could be.
A reference whose rules need text further down than one adjoining section is listed as `all`, and is read whole: the four named above.

**The lines are in the body's Semantics section, not in Required reading.**
A line moves whenever a rule in its block is edited.
`tests/test_measure_skill_reading.py` holds a digest of Required reading so that an edit to it forces the measured routes to be read again, and a line number is not a change to any route.

**A per-file line was chosen over one bound for all files, and over a marker alone.**
One bound for all files costs less in the body, but it has to sit at the longest range, 79 lines when this was written, so it loads more than twice the stated range of `sync-vs-async.md` and has to move whenever the longest block grows by a line.
A marker line at the end of each block tells a host where it should have stopped only after it has read that far, and a host that reads by line count needs the count first.

**A host with no ranged read is unaffected, except in size.**
The skill served over MCP resources (ADR 0055) is fetched a file at a time, with no ranged read, and such a host reads each reference whole, as before.
The body grew by 656 bytes for the sentence and the list, which that host pays on every route.

## Consequences

`scripts/measure_skill_reading.py` gained a third counting, `ranged`: `SKILL.md` plus each named reference up to its stated line.
Through its result, a plain consult reads 29.1 KB that way against 50.1 KB as whole files, and a delegate 54.7 KB against 101.1 KB; `docs/SKILL-READING.md` records every route beside the figures from before this change.
The delegate keeps most of its size because `reviewing-a-returned-diff.md` is read whole.
Whether a host that can read a range does stop at the line has not been measured.

`tests/test_skill_contract.py` holds what makes the short read safe.
Every reference must open with its `Rules` block.
Each stated line must equal the last line of the section it is meant to cover, so an edit to a block fails until the line is corrected, with the right number in the failure.
The references read whole are a fixed set, and for every other reference the number of lines in its block that say "below" or "next section" is pinned, so a new one fails until someone has read it and either moved the line to cover what it names or listed the reference as `all`.
That guard is narrower than the property it protects.
It sees those two phrasings and no other, so a rule that names a later section by its heading passes it, and an edit that leaves a block's line count unchanged does not trip the stated-line test either.
What holds the property in those cases is review: a change to a `Rules` block is read for whether it sends a host below the stated line.
Two of the three pointers pinned for `reading-results.md` lead past its stated line, to the field explanations and to why `diffstat` is not a checksum; both are explanation that no rule needs in order to be followed, and the third, to the verification table, is inside it.

No rule was cut, moved between files or reworded, except that `reading-results.md` now says "the next section" where it said "the last section below".
The body ceiling rose from 19,100 to 19,800 bytes and the plain-consult ceiling from 49,500 to 50,200, each set just above the size it guards, which is 19,748 bytes for the body and 50,130 for a plain consult; both still count whole files, which is what a host without a ranged read loads.
ADR 0048's rule that a block binds only through a Required reading rule at least as wide as every rule in it is unchanged, and so is the test that every block is named by one.
