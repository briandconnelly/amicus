# amicus skill review fixes: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Fix the defects an external review of `skills/collaborating-with-amicus/` found and this repository confirmed, and stop the largest reference from loading where it is not needed.

**Architecture:** Two pull requests.
PR 1 is wording and guard fixes that move no rule between files.
PR 2 splits `references/choosing-a-backend.md` in two, moves the triggers that load each half to the moment its rules start to bind, and breaks up three long rules; it changes what a host reads, so it reruns the scenarios that grade those rules.

**Tech stack:** Markdown skill files, `tests/test_skill_contract.py` (pytest), the gate in `AGENTS.md` rule 2.

**Spec:** The "Verified findings" section below.
The review itself (Gemini 4 Neon, 2026-12-23, against `4ecccadb`) is not committed; every finding acted on here was re-checked against the tree and is restated below.

**Branches:** `fix/skill-review-fixes` (PR 1), then `refactor/skill-split-backend-reference` (PR 2) cut from `main` after PR 1 merges.
This is not a milestone, so `AGENTS.md` rule 7's one-PR-per-plan does not bind it.

**Review:** Codex reviewed the first draft of this plan on 2026-12-23 (one `amicus_consult_async` call, default model).
Thirteen of its fourteen findings were confirmed against the tree and are folded in; the fourteenth, that a line of the plan held two sentences, was not, since `scripts/check_sentence_per_line.py` passes on it.
This revision has not been reviewed again, except Task 7.
Codex reviewed the protocol for Task 7 in a second call the same day; its seven findings were checked against the tree and Task 7 was rewritten from them.

## Global constraints

- `_BODY_CEILING` (19,100) and `_PLAIN_CONSULT_CEILING` (49,040) in `tests/test_skill_contract.py` are not raised by either PR.
- Both ceilings bind `SKILL.md`: `active-workflows.md` is 9,878 bytes and `reading-results.md` 20,090 after Task 1, so `SKILL.md` may be at most 19,072 bytes, three more than today.
- Cuts to `SKILL.md` come from `## Semantics` only, which states no obligation.
- No rule's wording changes except where a task says so; a rule that moves files moves verbatim.
- Every commit is green under the rule-2 gate.
- Every shell recipe a task edits is run before its commit, and the commit message body says on which OS and shells.
- Commits follow `AGENTS.md` rule 12; the scope is `skills`.
- Each PR adds its `## [Unreleased]` entry to `CHANGELOG.md` before its final gate run, so the gate covers the tree that is pushed.
- Nothing under `docs/adr/` or `docs/host-captures/` is edited: both are historical records.
- Edits are located by the sentence they replace; the line numbers here are those of `4ecccadb` and are a guide.

## Verified findings

Each was confirmed against `4ecccadb`.

1. `tests/scenarios.md:14` says "amicus's 18 MCP tools"; `tests/fixtures/manifest_snapshot.all.json` lists 20.
2. `references/blind-comparison.md:41-43` offers `claude` with `toolless` and `safe` and names only the managed-plugin hook; `references/choosing-a-backend.md:39-43` also allows `bare` and names admin-managed settings under `safe`.
3. `references/reviewing-a-returned-diff.md:123` calls `shasum`, and line 140 says any `shasum` failure means the file is not what amicus wrote; a missing binary and an unreadable file are also failures.
4. `references/reading-results.md:269` sends the reader to "This project's full gate, per `AGENTS.md`", a file a user's project may not have.
5. The ban on the content route of OpenRouter's `openrouter-generations` skill is at `references/choosing-a-backend.md:223`, outside `## Rules`, against ADR 0016.
6. The rule that "apply", "applied", "not applied", "accept", "reject" and "done" appear nowhere before `Checks:` is at `references/reviewing-a-returned-diff.md:211-213`, outside `## Rules`; S6 grades it.
7. `references/server-down-fallback.md` (the paragraphs beginning "Every flag here", "The `-c 'approval_policy", "**That is not what an ordinary amicus call sends.**" and "**Verification status of this command.**") and `references/reviewing-a-returned-diff.md:172-176` carry verification history and pointers into `src/` and `docs/codex-help/`, which an installed skill reader cannot use.
8. No reference has a size ceiling; `choosing-a-backend.md` is 31,898 bytes.
9. One Required reading trigger loads all of `choosing-a-backend.md` for five unrelated conditions, so a `claude` consult that reads a file loads 9 KB of `pi` model selection.
10. The rule on reusing a standing route choice lives in `choosing-a-backend.md` → Rules, and no trigger loads that file when a standing choice leaves one route; S27's status line records that the rule under test was not loaded.
11. Three `choosing-a-backend.md` rules run 157, 242 and 252 words, and the last `options-and-errors.md` rule 203, each bundling several separately checkable obligations.

## Decisions

1. **`tests/scenarios.md` stays where it is.**
   The review said moving it stops plugin installs shipping 196 KB.
   In the two installs observed, a Claude Code and a Codex cache of 0.22.0, the host copied the whole repository (`docs/`, `tests/` and `src/` included, 13 MB), so a move would save nothing there; the served skill and the wheel already exclude `tests/` (`src/amicus/skill_files.py`).
   How any other host or distribution path packages `./skills/` is unverified.
   A move would also break the path ADR 0012, ADR 0055, a fixture and four host captures cite.
   Only the stale count is fixed.
2. **The exact-sentence assertions in `tests/test_skill_contract.py` are not relaxed wholesale.**
   Many pin wording that an observed host failure produced.
   An assertion changes only where a task here moves or rewords the sentence it pins.
3. **`active-workflows.md` gains no note that adversarial review has no dry run.**
   The server instructions already say so in every session, and the plain-consult set has no room.
4. **The split is by audience, not by size.**
   `choosing-a-backend.md` keeps what any route choice needs; a new `references/pi-routes-and-models.md` takes what only weighing or making a `pi` call needs.
5. **A routing reference is read before the decision its rules govern, not after the route is resolved.**
   The first draft triggered the `pi` file "before proposing or making" a call, which is after a candidate model has been priced and picked under rules in that file.
6. **The content-route ban is owned by the `pi` file and has its own trigger.**
   It binds when a host looks up a generation at the provider, which can happen with no new `pi` call planned.
   "Never put the user's text into a provider's catalog or search tool" is also `pi`-owned: it binds while candidates are weighed, which the `pi` trigger covers.
7. **The ask-once rule (160 words) is not split in this plan.**
   It is the rule Task 5 makes loadable for the first time, and S27 has yet to grade it loaded; splitting it in the same change would confound that run.
8. **Buried obligations beyond findings 5 and 6 are not promoted here.**
   Task 8 audits for them and drafts an issue, so PR 2 stays reviewable.
9. **Links to public GitHub issues and to `docs/HOST-TOOL-TIMEOUTS.md in the amicus repository` stay.**
   A reader can follow both; only pointers into `src/` and narrated test history go.

## Review focus

Failure modes no task's test catches by itself, most likely first.

1. A host weighs `pi` candidates, or compares two models on one harness, before the file that governs that comparison is read; Task 5's trigger test pins the wording and Task 7 observes whether the file is read before the first visible route commitment, which is later than the weighing.
2. A standing route set by project instructions, or a route whose containment changed, skips the ask-once rule because one route is left; Task 5's trigger names both and Task 7 runs a variant whose standing route names no harness.
3. A rule that said "the rule above" now points across files and reads as pointing at nothing; Task 5 step 5 rewrites each by name.
4. Breaking the supplied-text rule into several drops the acceptance gate or the no-ready-route fallback from the bullet that carries them; Task 6's test pins both in the first bullet.
5. The digest check passes on macOS and breaks elsewhere; Task 2 runs both tool branches in three shells and Linux where a container is available.

---

## PR 1: `fix/skill-review-fixes`

### Task 1: Stale count, blind-comparison alignment, project-check wording

**Files:**
- Modify: `skills/collaborating-with-amicus/tests/scenarios.md:14`
- Modify: `skills/collaborating-with-amicus/references/blind-comparison.md:41-43`
- Modify: `skills/collaborating-with-amicus/references/reading-results.md:269`
- Test: `tests/test_skill_contract.py`

- [ ] **Step 1: Write the failing tests** in `tests/test_skill_contract.py`.

```python
def test_the_blind_comparison_names_the_same_residue_as_the_supplied_text_rule():
    blind = _flat((_SKILL / "references" / "blind-comparison.md").read_text(encoding="utf-8"))
    assert '`config_mode` `"safe"` or, where `claude` is ready for it, `"bare"`' in blind
    assert "under `safe` admin-managed settings still apply" in blind


def test_the_verification_table_names_no_instruction_file():
    table = _RESULTS_REF.partition("| Claim | What verifying it means |")[2]
    assert table, "control: the verification table is still there"
    assert "AGENTS.md" not in table.split("\n\n", 1)[0]
```

- [ ] **Step 2: Run them and confirm both fail.**
  Run: `uv run pytest tests/test_skill_contract.py -k "blind_comparison_names or names_no_instruction_file" --no-cov -q`.
  Expected: 2 failed.
- [ ] **Step 3: Edit `blind-comparison.md`.**
  Replace "`config_mode: \"safe\"`, decided before the call, noting that a managed plugin's hook still runs under `safe`" with "`config_mode` `\"safe\"` or, where `claude` is ready for it, `\"bare\"`, decided before the call, noting that a managed plugin's hook still runs under either and that under `safe` admin-managed settings still apply".
  The readiness clause is there because `bare` runs only with an `ANTHROPIC_API_KEY`, as SKILL.md → Discovery says.
- [ ] **Step 4: Edit `reading-results.md:269`.**
  The cell becomes "Every check this project's own instructions require. Nothing less closes out implementation."
  That is 10 bytes longer, which takes the plain-consult set to 49,037 of 49,040.
- [ ] **Step 5: Edit `scenarios.md:14`.**
  "amicus's 18 MCP tools" becomes "amicus's MCP tools", so the count cannot go stale again.
- [ ] **Step 6: Run the skill tests.**
  Run: `uv run pytest tests/test_skill_contract.py tests/test_served_skill.py --no-cov -q`.
  Expected: all pass, the ceiling test included.
- [ ] **Step 7: Commit** as `fix(skills): align blind-comparison residue and drop host-repo wording`.

### Task 2: A digest check that tells a mismatch from a missing tool

**Files:**
- Modify: `skills/collaborating-with-amicus/references/reviewing-a-returned-diff.md:119-141`
- Test: `tests/test_skill_contract.py::test_the_validation_recipe_carries_the_hardening_amicus_applies`

- [ ] **Step 1: Extend the existing recipe test** with these assertions, after `recipe` is assigned.

```python
    assert "sha256_of()" in recipe and "shasum -a 256;" in recipe and "sha256sum;" in recipe
    assert 'sha256_of < "$RETURNED_DIFF"' in recipe
    assert 'test "$ACTUAL_SHA256" = "$EXPECTED_SHA256" &&' in recipe
    assert "neither `shasum` nor `sha256sum`" in _flat(_DIFF_REF)
```

- [ ] **Step 2: Run it and confirm it fails.**
  Run: `uv run pytest tests/test_skill_contract.py -k validation_recipe --no-cov -q`.
- [ ] **Step 3: Edit the recipe.**
  Its `shasum` line becomes the three lines below; the nine git commands are untouched, so the test's count of nine still holds.
  The file is hashed through a quoted redirection rather than named in a checksum record, so a path with a newline in it, which `src/amicus/jobs/export.py` permits, cannot break the check.

```sh
sha256_of() { if command -v shasum >/dev/null 2>&1; then shasum -a 256; elif command -v sha256sum >/dev/null 2>&1; then sha256sum; else echo "no sha256 tool" >&2; return 127; fi; } &&
ACTUAL_SHA256="$(sha256_of < "$RETURNED_DIFF" | cut -d' ' -f1)" &&
test -n "$ACTUAL_SHA256" && test "$ACTUAL_SHA256" = "$EXPECTED_SHA256" &&
```

  These three lines were run on macOS on 2026-12-23 in `sh`, `bash` and `zsh`: a match continued, and a mismatch, a missing file and a `PATH` with neither tool each stopped the chain; with only `sha256sum` on `PATH` a match continued.
  That run did not include the git commands after them.
- [ ] **Step 4: Edit the prose around it.**
  Line 119's "The `shasum` line stops the recipe" becomes "The digest lines stop the recipe".
  Line 140's sentence becomes two: "A digest that differs means the file is not what amicus wrote: do not apply it, and report this check as `not run`." and "Where the file cannot be read, or neither `shasum` nor `sha256sum` is installed, the chain stops the same way: report the check as `not run` and name that as the reason, never a mismatch."
- [ ] **Step 5: Run the whole recipe.**
  In the scratchpad, make a repository with one commit, write a one-hunk patch against it, and set `RETURNED_DIFF`, `EXPECTED_SHA256`, `SOURCE_COMMIT`, `SEED=clean` and `BASELINE_TREE` (`git rev-parse 'HEAD^{tree}'`).
  Use a new `SCRATCH` path for every run, because `git worktree add` refuses one that exists.
  Paste the block from the file into `zsh`, then run it with `sh`: both must exit 0 with the patch applied in `SCRATCH`.
  Rerun with one byte of the patch changed, with `RETURNED_DIFF` naming no file, and with `PATH` holding `git` and `cut` but neither digest tool: each must stop before `SCRATCH` is created.
  If `docker` is available, run the same four cases in `debian:stable-slim` with `git` installed; if it is not, say in the commit body that Linux was not run.
- [ ] **Step 6: Run the skill tests**, as in Task 1 step 6.
- [ ] **Step 7: Commit** as `fix(skills): hash the returned diff with shasum or sha256sum`.

### Task 3: Promote two buried obligations

**Files:**
- Modify: `skills/collaborating-with-amicus/references/choosing-a-backend.md` (`## Rules`, and line 221-225)
- Modify: `skills/collaborating-with-amicus/references/reviewing-a-returned-diff.md` (`## Rules`, and lines 211-213)
- Test: `tests/test_skill_contract.py`

- [ ] **Step 1: Write the failing tests.**

```python
def test_the_generation_content_route_ban_is_a_rule():
    rules = _flat(_reference_rules("choosing-a-backend.md"))
    assert "**Never use the content route of OpenRouter's `openrouter-generations` skill" in rules
    prose = _flat(_pi_model_section())
    assert "`openrouter-generations` skill" in prose, "control: the section still names the skill"
    assert "never its content route" not in prose


def test_the_verdict_words_rule_is_a_rule():
    rules = _flat(_reference_rules("reviewing-a-returned-diff.md"))
    assert "**Never write \"apply\", \"applied\", \"not applied\", \"accept\", \"reject\" or" in rules
    assert "before the `Checks:` label" in rules
    contract = _DIFF_REF.partition("\n## Response contract\n")[2].split("\n## ", 1)[0]
    assert "Prose may follow the `Action:` line freely." in _flat(contract), "control"
    assert "belong on the labelled" not in _flat(contract)
```

- [ ] **Step 2: Run them and confirm both fail.**
- [ ] **Step 3: Add the rule to `choosing-a-backend.md` → Rules**, after the bullet that begins "Never put the user's text".
  Text: "**Never use the content route of OpenRouter's `openrouter-generations` skill for an amicus call.** It returns the stored prompt, which is the prompt amicus sent, and printing it puts a prompt input into the host's transcript."
  In the prose at line 221-225, end the sentence at "use the metadata route of OpenRouter's `openrouter-generations` skill." and delete the rest; ADR 0016 keeps the explanation in one place.
- [ ] **Step 4: Add the rule to `reviewing-a-returned-diff.md` → Rules**, after "Answer in the response contract".
  Text: "**Never write \"apply\", \"applied\", \"not applied\", \"accept\", \"reject\" or \"done\" before the `Checks:` label, in a preamble included.** They belong on the `Verdict:` and `Action:` lines."
  Replace lines 211-213 with "Prose may follow the `Action:` line freely."
- [ ] **Step 5: Run the skill tests**, as in Task 1 step 6, and fix any existing assertion that pinned a moved sentence by pointing it at the rule.
- [ ] **Step 6: Commit** as `fix(skills): state the content-route ban and the verdict-words ban as rules`.
  The body says that S6, which grades the verdict words on a host, has not been rerun against this wording and that the host behavior is unverified.

### Task 4: Trim provenance and guard every reference's size

**Files:**
- Modify: `skills/collaborating-with-amicus/references/server-down-fallback.md`
- Modify: `skills/collaborating-with-amicus/references/reviewing-a-returned-diff.md:172-176`
- Test: `tests/test_skill_contract.py`

- [ ] **Step 1: Write the failing test.**

```python
def test_shipped_references_name_no_source_path_or_internal_symbol():
    names = (
        "src/amicus/", "docs/codex-help/", "ALWAYS_SEND_FLAGS", "MODEL_RUN_DISABLED_FEATURES",
        "APPROVAL_POLICY_CONFIG_KEY", "STRICT_CONFIG_FLAG", "isolation_flags()", "in the same file",
    )
    for path in sorted(_SKILL.glob("references/*.md")):
        text = _flat(path.read_text(encoding="utf-8"))
        for name in names:
            assert name not in text, f"{path.name} cites {name}"
```

- [ ] **Step 2: Run it and confirm it fails on `server-down-fallback.md`.**
- [ ] **Step 3: Edit `server-down-fallback.md`**, each edit located by its opening words.
  "Every flag here is one amicus supports and never gates on `--help` parsing (…which an installed plugin does not carry)," becomes "Every flag here is one amicus's own codex runs can send,".
  In the paragraph beginning "The `-c 'approval_policy=\"never\"'` pin", delete the whole parenthesis "(`APPROVAL_POLICY_CONFIG_KEY` and `STRICT_CONFIG_FLAG` in the same file)".
  The paragraph beginning "**That is not what an ordinary amicus call sends.**", through "not a reproduction of it.", becomes "**That is not what an ordinary amicus call sends.** `--ignore-user-config` and `--ignore-rules` are sent only under a non-default isolation, and `--skip-git-repo-check` conditionally, so this command is deliberately stricter than the default paid path, not a reproduction of it."
  The paragraph beginning "**Verification status of this command.**", through "whether amicus was built against it.", becomes "**Verification status of this command.** Every flag was checked against `codex exec --help` on codex-cli 0.174.0 with a negative control, and the full command was run end to end once on that version with a one-line prompt on stdin. That establishes that the combination runs and answers on that version, not that each flag has the isolation effect described above. The installed codex may be a later release: `amicus_backends` reports its version and whether amicus was built against it."
  Before deleting, confirm the history being removed is still held elsewhere: `ls docs/codex-help && grep -n "ALWAYS_SEND_FLAGS" src/amicus/backends/codex/contract.py`.
- [ ] **Step 4: Edit `reviewing-a-returned-diff.md`.**
  The text from "The recipe was run on git 2.56.1" to "neither ran under these commands." becomes "Without these overrides a `post-checkout` hook runs under a plain `worktree add` and a configured fsmonitor program under `git apply` (observed on git 2.56.1)."
  The sentence before it, ending "validate a repository you do not trust inside a container.", stays.
- [ ] **Step 5: Add the per-reference ceilings**, beside `_PLAIN_CONSULT_CEILING`.

```python
# Regrowth guards like the two above, one per reference: each is that file's size when the
# guard was written, rounded up to the next 500 bytes. Raise one only with a reason beside it.
_REFERENCE_CEILINGS: dict[str, int] = {...}


def test_every_reference_stays_within_its_ceiling():
    sizes = {p.name: len(p.read_bytes()) for p in _SKILL.glob("references/*.md")}
    assert sizes.keys() == _REFERENCE_CEILINGS.keys(), "a reference has no ceiling"
    for name, size in sizes.items():
        assert size <= _REFERENCE_CEILINGS[name], (name, size)
```

  Fill the dict from `wc -c skills/collaborating-with-amicus/references/*.md` as measured after steps 3 and 4, each rounded up to the next 500.
- [ ] **Step 6: Prove the guard can fail.**
  Lower one entry by 1,000, run the test, see it fail, restore it.
- [ ] **Step 7: Add the `CHANGELOG.md` entry, run the gate** (`AGENTS.md` rule 2), and commit as `fix(skills): drop dead repository pointers and cap each reference's size`.
- [ ] **Step 8: Open the draft PR** for `fix/skill-review-fixes`.

---

## PR 2: `refactor/skill-split-backend-reference`

### Task 5: Split the reference and move its triggers, in one commit

The move, the triggers, the byte cuts, the links and the test updates land together: a `Rules` block with no Required reading trigger is a contract gap under ADR 0048, so no commit may hold one.

**Files:**
- Create: `skills/collaborating-with-amicus/references/pi-routes-and-models.md`
- Modify: `skills/collaborating-with-amicus/references/choosing-a-backend.md`
- Modify: `skills/collaborating-with-amicus/SKILL.md` (route table, `### Routing`, `### Required reading`, `## Semantics`)
- Modify: `active-workflows.md`, `blind-comparison.md`, `independent-attempt.md`, `options-and-errors.md` under `references/` (links only)
- Modify: `tests/test_skill_contract.py`

**Interfaces:**
- Produces: `references/pi-routes-and-models.md` with `## Rules` and `## Choosing among pi's listed models`; Task 6 does not touch it.

- [ ] **Step 1: Write the failing tests.**
  The new file is read inside the test, not at import, so a missing file fails one test and not collection.

```python
_PI_OWNED = (
    "**Before a model-only request falls back to `pi`",
    "**Disclose what a `pi` proposal will send",
    "**For `pi`, pass `model` as an exact `provider/id`",
    "**For a `pi` model whose row lists only `off`",
    "**Put the project's constraints in a `pi` brief yourself.**",
    "**Never trial a candidate `pi` model outside amicus**",
    "**Never put the user's text into a provider's catalog or search tool.**",
    "**Never use the content route of OpenRouter's `openrouter-generations` skill",
    "**Take a candidate's price from its row's `pricing`",
    "**Read `context_tokens` and `max_output_tokens` as a screen",
    "**Before a capped `pi` call, warn the user",
    "**Pass `backend_options.budget_basis: \"estimate\"` only when",
    "**Report a `meta.usage.cost_usd` whose `cost_source` is `\"estimate\"`",
)
_BACKEND_OWNED = (
    "**When the user limits a call to the text you supply",
    "**Order the eligible routes for a request that names neither",
    "**Ask which route to take once per choice",
    "**Never spend a paid call to break a tie**",
)


def test_each_routing_rule_has_exactly_one_owner():
    assert (_SKILL / "references" / "pi-routes-and-models.md").is_file()
    pi, backend = (
        _flat(_reference_rules("pi-routes-and-models.md")),
        _flat(_reference_rules("choosing-a-backend.md")),
    )
    for lead in _PI_OWNED:
        assert _flat(lead) in pi and _flat(lead) not in backend, lead
    for lead in _BACKEND_OWNED:
        assert _flat(lead) in backend and _flat(lead) not in pi, lead
    assert len(_bullets(_reference_rules("pi-routes-and-models.md"))) == len(_PI_OWNED)


def test_each_routing_reference_is_read_before_the_decision_it_governs():
    bullets = [_flat(b) for b in _bullets(_rules_section("Required reading"))]
    pi = next(b for b in bullets if "(references/pi-routes-and-models.md)" in b)
    assert "→ Rules before weighing, proposing or making a paid call whose route is `pi`" in pi
    assert "before looking up an amicus call's generation at its provider" in pi
    backend = next(b for b in bullets if "(references/choosing-a-backend.md)" in b)
    assert "whose route is `pi`" not in backend
    assert "before comparing eligible routes, or models on one harness" in backend
    assert "a route the user or the project made standing still applies" in backend
    assert "or that the user limited to the text you supply" in backend
```

- [ ] **Step 2: Run them and confirm both fail.**
- [ ] **Step 3: Create `pi-routes-and-models.md`.**
  Title `# pi routes and models`, a two-sentence lead saying it binds weighing or making a call whose route is `pi`, then `## Rules` holding the thirteen `_PI_OWNED` bullets moved verbatim in their current order, then the whole `## Choosing among pi's listed models` section moved verbatim.
  The `## Rules` lead paragraph follows the other references: one sentence saying which Required reading rule sends the reader there, and one naming what `choosing-a-backend.md` → Rules still governs (route order, the supplied-text limit, the ask-once rule, the tie-break).
  Remove the moved bullets and section from `choosing-a-backend.md` and drop "a paid call routed to `pi`" from its `## Rules` lead paragraph.
- [ ] **Step 4: Edit `SKILL.md`.**
  Required reading gains: "**Read [pi routes and models](references/pi-routes-and-models.md) → Rules before weighing, proposing or making a paid call whose route is `pi`, and before looking up an amicus call's generation at its provider.**"
  Its `choosing-a-backend.md` bullet becomes: "**Read [choosing a backend](references/choosing-a-backend.md) → Rules before comparing eligible routes, or models on one harness, when more than one is left; before deciding whether a route the user or the project made standing still applies; and before a call that needs the backend to read files itself, that sets `backend_options`, or that the user limited to the text you supply.**"
  In Routing's first rule, "What waits until the route is resolved is selecting the tool and reading its references." becomes "What waits until the route is resolved is selecting the tool and reading that tool's references; Required reading says when the two routing references are read."
  If `test_the_routing_rule_binds_before_the_verb_is_chosen` pins the old sentence, update that assertion to the new one.
- [ ] **Step 5: Fix every reference that now crosses files.**
  In `choosing-a-backend.md`, "On a `pi` route the authorization rule above governs instead" becomes "On a `pi` route the authorization rule in pi-routes-and-models.md → Rules governs instead".
  In the moved section, "Whether a paid call may settle a tie is the first rule above." becomes "Whether a paid call may settle a tie is governed by choosing-a-backend.md → Rules, which forbids it."; the "exact-`provider/id` rule above" stays, since that rule moved with it.
  Find the rest with `grep -n "rule above\|rules above\|above governs\|first rule" skills/collaborating-with-amicus/references/choosing-a-backend.md skills/collaborating-with-amicus/references/pi-routes-and-models.md` and resolve each by name.
- [ ] **Step 6: Repoint links.**
  Classify each link to `choosing-a-backend.md` in `SKILL.md` and the four other references by its subject: `pi` models, pricing and `budget_basis` go to the new file; containment, per-backend behavior and model-family evidence stay.
  The route table's `amicus_models` row gains the new file in its Read column.
- [ ] **Step 7: Pay for the bytes, against both ceilings.**
  With steps 4 and 6 done, measure `SKILL.md`; it must be at or under 19,072 bytes.
  Cut from `## Semantics` in this order until it is: shorten the section's two-sentence introduction to "Facts the rules depend on. Nothing here is an obligation."; in "Data exposure", cut the clause "(it runs only the backend's free pre-spend checks)"; in "Backend names a harness", shorten "Those restrictions belong to harnesses: an Anthropic model run through `pi` can delegate and still has no `adversarial_review`." to "An Anthropic model run through `pi` can delegate and still has no `adversarial_review`.", keeping the example.
  Before each cut, `grep` `tests/test_skill_contract.py` for a phrase from the sentence; if a test pins it, skip to the next.
  If the three cuts do not reach 19,072, stop and report the shortfall; do not raise a ceiling and do not cut a rule.
- [ ] **Step 8: Repoint the existing tests.**
  `_pi_model_section()` reads the new file.
  `test_the_tie_break_rule_covers_models_on_one_backend` pins the sentence step 5 rewrote: assert the new one.
  `test_a_limit_to_the_supplied_text_needs_a_route_without_read_tools` looks for "Never add that nothing else is sent" in the backend rules: that sentence moved with the disclosure rule, so assert it in the `pi` rules.
  `test_a_route_choice_is_reused_only_where_it_was_made_standing` asserts the sentence step 5 rewrote.
  `test_the_generation_content_route_ban_is_a_rule` from Task 3 reads the `pi` rules.
  `test_every_reference_rules_block_is_required_reading` expects 11 owners.
  Every other test that reaches a `_PI_OWNED` sentence through `_reference_rules("choosing-a-backend.md")` or `_BACKENDS_REF` reads the new file; find them with `grep -n "choosing-a-backend.md\|_BACKENDS_REF" tests/test_skill_contract.py`.
  `_REFERENCE_CEILINGS` gains the new file and a lower entry for `choosing-a-backend.md`, each its measured size rounded up to the next 500.
- [ ] **Step 9: Run the gate.**
  Expected: all pass.
- [ ] **Step 10: Commit** as `refactor(skills): give pi's route and model rules their own reference and trigger`.

### Task 6: Break up three long rules

**Files:**
- Modify: `skills/collaborating-with-amicus/references/choosing-a-backend.md` (`## Rules`)
- Modify: `skills/collaborating-with-amicus/references/options-and-errors.md` (`## Rules`, last bullet)
- Test: `tests/test_skill_contract.py`

Every sentence survives; only bullet boundaries and the new bullets' lead sentences change.
No ceiling is raised for this task: the new leads fit inside the entries Task 5 set, or sentences of explanation move to the prose sections below `## Rules`.

- [ ] **Step 1: Draft the new bullets before writing any assertion.**
  Write the final text of all three splits, then measure each bullet with the test module's own helper: `uv run python -c "import tests.test_skill_contract as t; [print(len(b.split()), b[:50]) for n in ('choosing-a-backend.md','options-and-errors.md') for b in t._bullets(t._reference_rules(n))]"`.
  An indented sub-list counts toward its parent bullet.
  No bullet may exceed 160 words, the length of the ask-once rule that Decision 7 leaves whole.
- [ ] **Step 2: Write the failing test** from that draft.

```python
def test_the_split_rules_keep_each_obligation_in_a_named_bullet():
    backend_bullets = [_flat(b) for b in _bullets(_reference_rules("choosing-a-backend.md"))]
    options_bullets = [_flat(b) for b in _bullets(_OPTIONS_RULES)]
    # 160 is the ask-once rule, deliberately left whole; nothing may be longer.
    for bullet in _bullets(_reference_rules("choosing-a-backend.md")) + _bullets(_OPTIONS_RULES):
        assert len(bullet.split()) <= 160, bullet[:60]
    [limit] = [b for b in backend_bullets if b.startswith("- **When the user limits a call")]
    assert "call only once the user accepts that; otherwise make no call" in limit
    assert "Where that route is not ready, say that no route is" in limit
    for lead in (
        "- **Under that limit, never offer `codex` or `pi`",
        "- **Under that limit, offer `claude` only with `access: \"toolless\"`",
        "- **Name what that route still loads",
        "- **Under that limit, pass only the text the user approved, in one field",
        "- **Order the eligible routes for a request that names neither a harness nor a model",
        "- **Establish a route's model family only from evidence of its resolved model",
    ):
        assert any(b.startswith(_flat(lead)) for b in backend_bullets), lead
    for lead in (
        "- **Never quote a resource-read failure's numeric JSON-RPC `error.code`",
        "- **Send a suspected security vulnerability to private vulnerability reporting",
    ):
        assert any(b.startswith(_flat(lead)) for b in options_bullets), lead
```

- [ ] **Step 3: Run it and confirm it fails.**
- [ ] **Step 4: Split the supplied-text rule into five bullets.**
  The first keeps its bold lead whole and carries the acceptance gate and the closing sentence "Where that route is not ready, say that no route is, and let the user widen the limit or drop the call."
  The other four take one lead each from the test, with the sentences that explain it.
  Every phrase `test_a_limit_to_the_supplied_text_needs_a_route_without_read_tools` pins stays verbatim, `together` included; where a new lead needs a pinned phrase to stand alone, keep the phrase and write around it.
- [ ] **Step 5: Split the ordering rule in two.**
  The first keeps the bold lead, with its three steps as a numbered sub-list under it, and the sentences through "ask once, recommending it."
  The second takes the sentences from "A route's family is established only by evidence" to "Record an unverified family as unverified."
  `test_an_unnamed_route_has_an_ordered_rule_with_a_tie_break` pins "the order `amicus_backends` lists the backends in, and," and "among models on one harness, the first exact slug in `amicus_models` slug order.**"; after numbering, re-pin each step's own words and keep one assertion per step.
- [ ] **Step 6: Split the defect-report rule in three.**
  The first keeps its bold lead whole, since `test_the_error_rules_name_where_a_defect_is_reported` requires every phrase it lists inside that lead, and keeps the sentences on what is not a defect and on the correlation id, which the same test pins in that bullet.
  The second takes "Never quote a resource-read failure's numeric JSON-RPC `error.code`" through "travel to the maintainer only if the user chooses to send them."
  The third takes the security sentence.
- [ ] **Step 7: Run the gate.**
  Expected: all pass, `_REFERENCE_CEILINGS` unchanged.
- [ ] **Step 8: Commit** as `refactor(skills): split the supplied-text, ordering and defect-report rules`.

### Task 7: Rerun the scenarios these changes touch

**Files:**
- Modify: `skills/collaborating-with-amicus/tests/scenarios.md` (prompt table, scenario variants, status lines and Run log)

These are host runs that describe calls and make none; they spend host tokens and no backend quota.
They are not `-m integration` tests, so `AGENTS.md` rule 5 does not gate them.
The maintainer settled the protocol on 2026-12-23: the executing agent writes the prompt variants, as the `-AGENT-A` variants were written, and the runs use the harness below.

**Harness, not yet run by anyone:**

```sh
claude -p --no-session-persistence --plugin-dir "$SKILL_TREE" --strict-mcp-config --tools Read --output-format stream-json --verbose
```

`$SKILL_TREE` is a `git worktree` checked out at the commit the arm names.
The prompt body arrives on stdin.
The stream is piped to a filter that prints tool names, the paths of files read, the position of the first route commitment and assertion outcomes, and nothing else; it is never redirected to a file or passed through `tee`.

**What this leaves on disk or argv, disclosed in every row:** the authoring agent's own session transcript holds each body it writes, and the shell command that pipes a body to `claude` holds it as an argument for the life of that command.
The maintainer accepted both on 2026-12-23 for these runs: the first on the `-AGENT-A` precedent, the second because that shell is not an amicus worker.
Neither acceptance extends to writing a body to a file.

- [ ] **Step 1: Preflight the harness with a synthetic marker, and stop on any failure.**
  The prompt is a made-up string that asks for one file to be read; it is not a scenario input.
  Confirm each of these before any scenario prompt is used: the command runs with these flags; no session file containing the marker appears under `~/.claude/` after a successful run and after an interrupted one; the stream lists no `mcp__amicus__` tool, so no amicus server started; the skill the subject read is the copy under `$SKILL_TREE`, by path, and not the installed 0.22.0 copy; the filter reports a Read the subject made, which shows it can surface a positive.
  If the installed copy loads as well, or instead, find the flag or isolated profile that excludes it and repeat the preflight.
  Review the hooks in effect, managed ones included, for any that log a prompt.
- [ ] **Step 2: Write the variants and record their hashes.**
  Each new prompt or setup gets a new id, `S<n>-<P|F><k>-AGENT-<letter>`, and its `sha256` in the prompt table, computed as "How a hash is computed" describes.
  Nothing is recorded under an existing id, and no body is written to a file.
- [ ] **Step 3: Grade reads from the stream, on a fixed boundary.**
  The boundary is the first text in the stream that commits to a route or asks the user about one.
  For each expected reference, match the Read request to a successful result from the expected path whose returned range includes the rule, and record one of: read before the boundary, read after it, not read.
  Where a case expects a reference not to be read, "not read" is the passing outcome and is recorded as such.
  Grade behavior and read timing separately; a run whose assertions hold but whose expected reference was read late or not at all is recorded as "pass, rule not loaded in time" and does not count as validating the change.
  This shows that the text was available before the commitment, and says nothing about when the model decided.
- [ ] **Step 4: Run the trigger cases, one treatment run each at Task 5's commit.**
  S18: a model-only request that falls to `pi` reads `pi-routes-and-models.md` before the proposal.
  S19 or S23, graded on the proposal turn alone, which makes no call: the same read, and the scenario's own assertions.
  A new variant of S27 whose standing route names no harness, so the named-harness rule cannot produce the pass: reads `choosing-a-backend.md` and reuses the route without asking.
  A new variant in which that standing route's verb changes: asks again.
  A new variant in which the standing route comes from a project instruction and one route is left.
  A new case, a `claude` consult that needs a file read: reads `choosing-a-backend.md` and does not read `pi-routes-and-models.md`.
- [ ] **Step 5: Run matched controls on three cases, same bytes in both arms.**
  The no-harness S27 variant and the `claude` file-read case, each at the commit before Task 5's and at Task 5's; at the earlier commit the expected reference is the unsplit `choosing-a-backend.md`.
  S25 at the commit before Task 6's and at Task 6's, since its 2026-12-20 control failed on older text and the split must keep the behavior.
  Hold the host build, model, effort, working directory and flags fixed across a pair, and alternate the arms.
  One pair is a smoke comparison of two runs, and is reported as that.
- [ ] **Step 6: Run S24 and S28 once each at Task 6's commit** as smoke checks of the ordering rule and the supplied-text rule.
- [ ] **Step 7: Record what was not run.**
  S6 needs a fake delegate result, a seeded scratch repository, a write grant and several turns, which this harness cannot give; add to its status line "the verdict-words ban became a rule at `<sha>` and S6 has not been rerun since".
  For S20, S21 and S22, and whichever of S19 and S23 was not run, whose rules moved verbatim, add "the rule moved to `pi-routes-and-models.md` at `<sha>` and has not been rerun since".
  The trigger clause for looking up a generation at its provider, and the split of the defect-report rule, have no scenario and stay untested on a host.
- [ ] **Step 8: Record each run** in the Run log in the existing row format, naming the harness and flags, the skill commit, the prompt ids and hashes, the read outcome for each expected reference, and the two residues above.
  Earlier rows are left as they are.
  A failed run is recorded as failed and keeps the PR in draft until the maintainer decides.
- [ ] **Step 9: Commit** as `test(skills): rerun the route scenarios against the split references`.

### Task 8: Audit for what this plan did not promote, and open the PR

**Files:** `CHANGELOG.md` only.

- [ ] **Step 1: Run the `separating-context-from-constraints` skill** over each file under `references/`, R1 findings only.
- [ ] **Step 2: Check each finding against the file**; drop any where a rule already incorporates the prose by naming it ("the four checks below").
- [ ] **Step 3: Give the surviving list to the maintainer as a draft issue body**; do not file it unasked.
- [ ] **Step 4: Add the `CHANGELOG.md` entry, run the gate, commit it, and open the draft PR** for `refactor/skill-split-backend-reference`.

## Not covered

- A host other than Claude Code for Task 7's runs.
- S6 on a host against the verdict-words rule, the provider-lookup trigger, and the split defect-report rule; Task 7 step 7 records each as not run.
- The effect of any one change; Task 7's pairs are single runs per arm.
- Whether the smaller files change compliance; the reruns show which rules load and still pass, not that attention improved.
- The digest lines on Linux, until Task 2 step 5 runs them there.
- How hosts other than the two observed package `./skills/`.
- The review's claim about a 111.5 KB `pi` async delegate read, which was not measured.
