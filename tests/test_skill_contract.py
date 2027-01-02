"""The skill's result vocabulary is asserted against source, because the gate cannot see it.

ADR 0016 makes the SKILL.md rules block the contract an agent is held to, and nothing else
in this repository reads markdown. So a value enum can gain a member, the published schema
and every unit test can stay green, and the skill can go on describing a surface that no
longer exists. These tests close that specific gap: they fail when a documented vocabulary
drifts from the Literal it claims to describe."""

from __future__ import annotations

import re
from pathlib import Path
from typing import get_args

from amicus import errors
from amicus.orchestration import review as review_mod
from amicus.schemas import results
from amicus.schemas.params import WORKSPACE_REASONS
from amicus.schemas.results import (
    Confidence,
    CoverageReason,
    FindingReason,
    ListReason,
    Verdict,
)

_SKILL = Path(__file__).resolve().parents[1] / "skills" / "collaborating-with-amicus"
_RESULTS_REF = (_SKILL / "references" / "reading-results.md").read_text(encoding="utf-8")
_SKILL_MD = (_SKILL / "SKILL.md").read_text(encoding="utf-8")
_OPTIONS_REF = (_SKILL / "references" / "options-and-errors.md").read_text(encoding="utf-8")
_OPTIONS_RULES = _OPTIONS_REF.partition("\n## Rules\n")[2].split("\n## ", 1)[0]


def _binding_rules() -> str:
    """SKILL.md's `## Binding rules` section alone. ADR 0016: an obligation that lives in
    explanatory prose does not bind, so asserting a rule against the whole file would pass
    on a document that had demoted it to `## Semantics` - the exact regression to catch."""
    head, sep, rest = _SKILL_MD.partition("\n## Binding rules\n")
    assert sep, "SKILL.md has no `## Binding rules` heading"
    return rest.split("\n## ", 1)[0]


_BINDING_RULES = _binding_rules()


def _reference_rules(name: str) -> str:
    """One reference's `## Rules` block. ADR 0048: a rule there binds as a body rule does,
    provided a Required reading rule sends the agent to that block, which
    `test_every_reference_rules_block_is_required_reading` asserts."""
    text = (_SKILL / "references" / name).read_text(encoding="utf-8")
    block = text.partition("\n## Rules\n")[2].split("\n## ", 1)[0]
    assert block, f"{name} has no `## Rules` section"
    return block


_RESULTS_RULES = _reference_rules("reading-results.md")
_SYNC_RULES = _reference_rules("sync-vs-async.md")


def _section(heading_contains: str) -> str:
    """The one `##` section of reading-results.md that owns a field's vocabulary."""
    sections = _RESULTS_REF.split("\n## ")
    owning = [s for s in sections if heading_contains in s.split("\n", 1)[0]]
    assert len(owning) == 1, f"expected exactly one section for {heading_contains!r}"
    return owning[0]


# A member counts as documented when it appears in a code span IN THE SECTION THAT OWNS ITS
# FIELD, as a whole token of one - alone (`unknown`), in a compound (`low|medium|high`), or
# beside a field name (`verdict: unknown`). Pooling spans across fields would defeat this:
# `unknown` belongs to both Verdict and Confidence, so a shared pool would call Confidence's
# `unknown` documented on the strength of the verdict prose alone - which is exactly the
# drift this asserts against. Bare prose never counts, because "low" is a substring of
# "below", "follow" and "allow", and accepting it would make the assertion unable to fail.
_VOCABULARY = {
    "Confidence": (Confidence, _section("`confidence`")),
    "Verdict": (Verdict, _section("Coverage")),
    "CoverageReason": (CoverageReason, _section("Coverage")),
    "FindingReason": (FindingReason, _section("`findings_diagnostics`")),
    "ListReason": (ListReason, _section("`lists_diagnostics`")),
}


def _tokens(text: str) -> set[str]:
    return {
        token
        for span in re.findall(r"`([^`]+)`", text)
        for token in re.split(r"[|:,\s]+", span)
        if token
    }


def test_the_skill_documents_every_value_beside_the_field_that_carries_it():
    """A member absent from its own section is a value the skill never tells an agent how
    to read - which is how `unknown` confidence would have shipped as an undocumented
    fourth state, indistinguishable from the `unknown` verdict that was already there."""
    for name, (enum, owner) in _VOCABULARY.items():
        documented = _tokens(owner)
        for member in get_args(enum):
            assert member in documented, (
                f"{name} member {member!r} is undocumented in the section that owns it"
            )


def test_an_unknown_confidence_is_documented_as_an_absence_not_a_low_rating():
    """The one misreading the value exists to prevent. A rule that merely LISTS `unknown`
    satisfies the test above while leaving an agent free to treat it as a low rating.

    Asserted against the reference's RULES block, not the whole file: a sentence demoted to
    explanatory prose still reads as guidance and would satisfy a whole-file search, which is
    precisely the failure ADR 0016 exists to prevent."""
    assert 'Never read `confidence: "unknown"` as a low rating.' in _RESULTS_RULES
    assert "It is the absence of a rating, not a low one." in _RESULTS_REF


def test_the_coverage_field_is_named_in_the_result_rules():
    """#65: `coverage` is the machine-readable disclosure. Under ADR 0016 a signal named only
    in a reference's prose does not bind, so the rules block that owns result reading (ADR
    0048) must name it itself."""
    assert "`coverage`" in _RESULTS_RULES


def test_the_lists_diagnostics_field_is_named_in_the_result_rules():
    """#52: the prose-list twin of `findings_diagnostics`. The two rules an agent needs are
    that the field exists to be checked and that a null member is a clean list - an
    empty `next_steps` beside a non-null member is a loss, not the backend saying none."""
    assert "`lists_diagnostics`" in _RESULTS_RULES
    assert (
        "Read `lists_diagnostics` before treating an empty prose list as the backend saying "
        "none." in _RESULTS_RULES
    )


def test_the_high_confidence_misreading_is_a_rule_of_its_own():
    """The second misreading, and it binds separately. Bundled into the `unknown` rule as a
    trailing clause it would be read as commentary on that rule rather than an obligation
    about every rating, which is the compound-rule failure `separating-context-from-
    constraints` names."""
    assert (
        "Never read a high `confidence` as evidence that coverage was complete or findings "
        "intact." in _RESULTS_RULES
    )


def test_every_amicus_substituted_low_sits_beside_an_unknown_verdict():
    """The invariant the published `confidence` description rests on, asserted against the
    source that has to keep it. Every `low` amicus writes itself - the two folds, and
    nothing else - is paired with an `unknown` verdict, which is what makes "a `low`
    beside any other verdict is the backend's word" true rather than merely tidy.

    A third site that wrote `low` beside a concrete verdict would silently make the
    published description a lie, and no other test in this repository would notice: the
    description is prose, and prose is what the gate cannot read (issue #53, Copilot's
    review of PR #55 having found `_not_run` as an unnamed third source). Issue #54 then
    took `_not_run` out of the count: no backend ran, so it carries no rating at all."""
    source = Path(review_mod.__file__).read_text(encoding="utf-8")
    lines = source.splitlines()
    lows = [i for i, line in enumerate(lines) if re.search(r'(confidence=)?"low",?$', line.strip())]
    assert len(lows) == 2, f"expected 2 amicus-written `low` sites in review.py, found {len(lows)}"
    for i in lows:
        window = "\n".join(lines[max(0, i - 3) : i + 1])
        assert '"unknown"' in window, (
            f"review.py:{i + 1} writes `low` with no `unknown` verdict beside it; the "
            "published confidence description says every substituted low has one"
        )


def test_a_not_run_review_is_documented_as_carrying_no_rating():
    """Issue #54: a `not_run` result carries `confidence: unknown`, and the reader has to
    be told that this is the same absence as an unreadable backend rating, not a fourth
    meaning. Asserted on the published description (the MCP-only caller's only text), the
    section of the skill that owns the vocabulary, and the binding rule - the rules slice,
    not the whole file, for the reason ADR 0016 gives."""
    assert "`review_status: not_run`" in results._CONFIDENCE_DESC
    assert "amicus substitutes `low` only" in results._CONFIDENCE_DESC
    assert "not_run" not in results._CONFIDENCE_DESC.partition("`unknown`")[0], (
        "the description names not_run as a substituted-low case; #54 moved it to `unknown`"
    )
    confidence_section = _VOCABULARY["Confidence"][1]
    assert "`review_status: not_run`" in confidence_section
    assert "there are three" not in confidence_section
    assert "no backend ran (`review_status: not_run`)" in _RESULTS_RULES
    # Codex's review of PR #92: one cause named is not both. Each text has to keep the
    # unreadable-rating cause beside the not_run one, or a later edit could say `unknown`
    # occurs only when no backend ran with this test still green.
    assert "supplied no readable value" in results._CONFIDENCE_DESC
    assert "nothing amicus could read there" in confidence_section
    assert "supplied none amicus could read" in _RESULTS_RULES


def test_the_skill_names_every_code_that_carries_no_repair():
    # Issue #42: an agent told every envelope carries error.repair cannot recover from one
    # that does not. A code added to NO_CORRECTIVE_CALL fails here until the skill says so.
    section = _OPTIONS_REF.partition("\n## The error envelope\n")[2].split("\n## ", 1)[0]
    assert section, "options-and-errors.md has no `## The error envelope` section"
    assert set(errors.NO_CORRECTIVE_CALL) <= set(re.findall(r"`([a-z_]+)`", section))


def test_the_skill_names_every_workspace_reason_token():
    # Issue #214: with no repair on a workspace refusal, details.reason is what says which
    # fix applies, so a token added to WORKSPACE_REASONS fails here until the skill names it.
    section = _OPTIONS_REF.partition("\n## The error envelope\n")[2].split("\n## ", 1)[0]
    assert set(WORKSPACE_REASONS) <= set(re.findall(r"`([a-z_]+)`", section))


def test_no_rule_reads_a_repair_the_envelope_may_not_carry():
    # Codex's second review of #42: two codes carry no error.repair, so a rule that reads or
    # follows one unconditionally strands the agent on exactly those codes.
    assert _OPTIONS_RULES, "options-and-errors.md has no `## Rules` section"
    unconditional = re.compile(
        r"read `error\.code` and `error\.repair`|\*\*Follow `repair\.next_step`\*\*", re.IGNORECASE
    )
    for rules in (_BINDING_RULES, _OPTIONS_RULES, _RESULTS_RULES, _SYNC_RULES):
        assert not unconditional.search(rules)
    assert "With no `error.repair`, fix what `error.details` names" in _OPTIONS_RULES


# Issue #84: the Discovery rule told an agent to confirm `features` names the verb it was about
# to call, but `features` never names `consult` or `review_changes` - only the verbs the server
# gates (FEATURE_FOR_VERB) plus non-verb capabilities. A host following the rule literally
# concluded the two baseline verbs were unsupported on every backend.
_SYNC_REF = (_SKILL / "references" / "sync-vs-async.md").read_text(encoding="utf-8")
_BACKENDS_REF = (_SKILL / "references" / "choosing-a-backend.md").read_text(encoding="utf-8")


def _rules_section(heading: str) -> str:
    """One `###` subsection of SKILL.md's binding rules."""
    body = _BINDING_RULES.partition(f"\n### {heading}\n")[2].split("\n### ", 1)[0]
    assert body, f"SKILL.md's binding rules have no `### {heading}` subsection"
    return body


def _bullets(text: str) -> list[str]:
    return [b.strip() for b in re.split(r"\n(?=- )", text) if b.strip().startswith("- ")]


def test_the_discovery_rule_gates_exactly_the_verbs_the_server_gates():
    from amicus.schemas.codes import VERBS
    from amicus.tools._resolve import FEATURE_FOR_VERB

    bullets = [b for b in _bullets(_rules_section("Discovery")) if "`features`" in b]
    assert len(bullets) == 1, "expected exactly one Discovery rule about `features`"
    rule = bullets[0]
    bold = re.search(r"\*\*(.+?)\*\*", rule, re.DOTALL)
    assert bold, "the `features` rule has no bold obligation"
    # `features` carries feature names (the mapping's values); the rule tells the agent which
    # verbs to look for. The two coincide only because every gated verb's feature is named
    # after it, so pin that too: a gate whose feature name diverged would need new wording.
    assert set(FEATURE_FOR_VERB) <= set(VERBS)
    assert all(verb == feature for verb, feature in FEATURE_FOR_VERB.items())
    gated = set(re.findall(r"`([a-z_]+)`", bold.group(1))) - {"features"}
    assert gated == set(FEATURE_FOR_VERB.values()), (
        f"the rule gates {sorted(gated)}; the server gates {sorted(FEATURE_FOR_VERB.values())}"
    )
    rest = rule[bold.end() :]
    ungated = set(VERBS) - set(FEATURE_FOR_VERB)
    assert ungated <= set(re.findall(r"`([a-z_]+)`", rest)), (
        "the rule must name every ungated verb as one `features` never lists"
    )
    assert "never" in rest, "the rule must say the ungated verbs never appear in `features`"


def test_no_contract_declares_a_baseline_verb_as_a_feature():
    # The rule and the reference say consult and review_changes never appear in `features`.
    # That is a fact about the contracts, not the docs, so assert it there: a backend that
    # declared one would make the text wrong while every docs-reading test stayed green.
    from amicus.backends.claude.contract import CONTRACT as claude
    from amicus.backends.codex.contract import CONTRACT as codex
    from amicus.backends.pi.contract import CONTRACT as pi
    from amicus.schemas.codes import VERBS
    from amicus.tools._resolve import FEATURE_FOR_VERB

    ungated = set(VERBS) - set(FEATURE_FOR_VERB)
    for backend_id, contract in (("codex", codex), ("claude", claude), ("pi", pi)):
        assert not (ungated & contract.supported_features), (
            f"{backend_id} declares an ungated verb in supported_features; the skill says none do"
        )


def test_the_backend_reference_names_every_declared_feature():
    from amicus.backends.claude.contract import CONTRACT as claude
    from amicus.backends.codex.contract import CONTRACT as codex
    from amicus.backends.pi.contract import CONTRACT as pi
    from amicus.schemas.codes import VERBS
    from amicus.tools._resolve import FEATURE_FOR_VERB

    section = _BACKENDS_REF.partition("\n## What `features` contains\n")[2].split("\n## ", 1)[0]
    assert section, "choosing-a-backend.md has no `## What `features` contains` section"
    named = set(re.findall(r"`([a-z_]+)`", section))
    declared = codex.supported_features | claude.supported_features | pi.supported_features
    assert declared <= named, f"undocumented features: {sorted(declared - named)}"
    assert set(VERBS) <= named, "every verb must be placed as gated or baseline"
    assert "(the verbs it supports)" not in _BACKENDS_REF, (
        "`features` is not the verb list; consult and review_changes never appear in it"
    )
    # The gate table itself, per backend: a verb listed as reachable on a backend whose
    # contract does not declare its feature would send an agent into feature_unsupported.
    for verb, feature in FEATURE_FOR_VERB.items():
        bullet = next(b for b in _bullets(section) if b.startswith(f"- `amicus_{verb}`"))
        first_sentence = bullet.partition(":")[2].partition(".")[0]
        backends = (("codex", codex), ("claude", claude), ("pi", pi))
        for backend_id, contract in backends:
            listed = f"`{backend_id}`" in first_sentence
            assert listed == (feature in contract.supported_features), (
                f"{verb} on {backend_id}: reference says {listed}, contract says not"
            )


def test_the_polling_reference_states_the_hint_ceiling():
    # The hint grows with elapsed time only up to amicus's own ceiling (#95); a job that runs
    # for minutes is polled at the ceiling for most of its life, which the issue #84 reporter
    # observed at the SDK's old 10 s cap as "no back-off". Read from source so a change to the
    # ceiling fails here until the skill follows it.
    from amicus.jobs.store import MAX_POLL_AFTER_MS

    polling = _SYNC_REF.partition("\n## Polling\n")[2].split("\n## ", 1)[0]
    assert polling, "sync-vs-async.md has no `## Polling` section"
    # Exact seconds, not floor-divided: a cap of 30500 ms must not still read as `30 s`.
    assert f"`{MAX_POLL_AFTER_MS / 1000:g} s`" in polling, "the poll hint's ceiling is unstated"


def test_the_polling_recipe_fetches_a_terminal_handle_directly():
    # A repeated keyed start can replay a handle that is already terminal (#101). A handle has
    # no result_available, so the recipe's handle step must send a terminal one straight to
    # amicus_job_result rather than into the status-response branches that read that field.
    from amicus.schemas.results import JobStarted

    assert "result_available" not in JobStarted.model_fields
    polling = _SYNC_REF.partition("\n## Polling\n")[2].split("\n## ", 1)[0]
    step2 = polling.partition("\n2. ")[2].partition("\n3. ")[0]
    assert step2, "the polling recipe has no step 2"
    assert "already terminal" in step2, "step 2 does not branch on the handle's status"
    assert "amicus_job_result" in step2, "step 2 does not fetch a terminal handle's result"


def test_the_deadline_reference_states_both_sync_bounds_and_names_the_keyed_alternative():
    # The bounds are asserted against source. The keyed alternative is checked for presence
    # only - that it is offered beside `_async` where the deadline is explained, and that its
    # ADR 0020 limit is stated; its behaviour (job deadline, the run outliving the wait,
    # reattachment, separate sync/async identities) is exercised in tests/test_lifecycle.py.
    from amicus.config import DEFAULT_TIMEOUT_SECONDS
    from amicus.schemas.params import MAX_TIMEOUT_SECONDS

    deadline = _SYNC_REF.partition("\n## The deadline\n")[2].split("\n## ", 1)[0]
    assert deadline, "sync-vs-async.md has no `## The deadline` section"
    deadline = " ".join(deadline.split())  # the reference wraps at 100 columns
    assert f"default {DEFAULT_TIMEOUT_SECONDS}s" in deadline
    assert f"at most {MAX_TIMEOUT_SECONDS}s" in deadline, "the raise-able ceiling is unstated"
    assert "`idempotency_key`" in deadline
    assert "separate identities (ADR 0020)" in deadline, "the keyed form's limit is unstated"
    spend = _rules_section("Spend")
    assert "`idempotency_key`" in next(b for b in _bullets(spend) if "`_async`" in b), (
        "the sync-deadline rule must offer the keyed sync call beside the `_async` twin"
    )


def test_the_host_limit_advice_states_the_real_grace_window():
    # The grace is a literal in prose that cannot import it (schemas must not import jobs),
    # so pin every copy to the constant instead (#733).
    from amicus.config import DEFAULT_TIMEOUT_SECONDS
    from amicus.jobs.lifecycle import SYNC_AWAIT_GRACE_S
    from amicus.schemas.params import PARAMETER_CONTRACTS

    grace = f"{SYNC_AWAIT_GRACE_S} s grace"
    deadline = " ".join(_SYNC_REF.partition("\n## The deadline\n")[2].split())
    assert grace in deadline
    assert grace in " ".join(PARAMETER_CONTRACTS["timeout_seconds"].full.split())
    # An unkeyed sync call never loads sync-vs-async.md, so its bound is a rule in the file
    # every paid call reads (review of #795).
    [rule] = [
        flat
        for bullet in _bullets(_reference_rules("active-workflows.md"))
        if "tool-call limit" in (flat := _flat(bullet))
    ]
    assert grace in rule and "`timeout_seconds`" in rule and "keyed or not" in rule
    assert f"(default {DEFAULT_TIMEOUT_SECONDS})" in rule


def test_the_disclosure_rules_name_the_full_detail_level():
    """amicus_backends' default summary omits egress/carriers/readonly_honesty/
    implicit_context (#46). A binding rule that sends the agent to `carriers` on a bare
    `amicus_backends` call sends it to a response that does not carry the field, so the
    two rules that read a disclosure must name detail="full" - and so must the server
    text that points at the disclosures, or the two surfaces disagree."""
    from amicus.schemas.results import BACKEND_DISCLOSURE_FIELDS
    from amicus.server import CAPABILITY_SUMMARY as INSTRUCTIONS

    first_call = re.search(
        r"\*\*Call `amicus_backends\(([^`]*)\)` before the first paid call", _BINDING_RULES
    )
    assert first_call, "no binding rule calls amicus_backends before the first paid call"
    assert first_call.group(1) == 'detail="full"'
    carriers = re.search(r"\*\*Read `carriers` on `amicus_backends\(([^`]*)\)`", _BINDING_RULES)
    assert carriers, "no binding rule reads `carriers` on amicus_backends"
    assert carriers.group(1) == 'detail="full"'
    # The rule stays a callable obligation; what the projection leaves out is context, and
    # the reference that owns the field list is where every omitted field must be named.
    reports = _BACKENDS_REF.partition("\n## What `amicus_backends` reports\n")[2].split("\n## ", 1)[
        0
    ]
    assert reports, "choosing-a-backend.md has no `## What `amicus_backends` reports` section"
    assert 'detail="full"' in reports and "`omitted_fields`" in reports
    for field in BACKEND_DISCLOSURE_FIELDS:
        assert f"`{field}`" in reports, f"the reference must name `{field}`"
    assert "disclosed on amicus_backends(detail=full)" in INSTRUCTIONS
    assert "Use amicus_backends(detail=full), free, before the first paid call" in INSTRUCTIONS


def test_the_carrier_table_names_only_supported_backends():
    rows = [line for line in _BACKENDS_REF.splitlines() if line.startswith("| `")]
    assert not any(line.startswith("| `kimi` |") for line in rows)
    [pi] = [line for line in rows if line.startswith("| `pi` | stdin")]
    assert "--no-session" in pi and "no session file" in pi


def test_the_jobs_rules_say_to_wait_through_the_tool_never_the_store():
    # Issue #266: agents with no way to block on a job watched ~/.cache/amicus/jobs from a
    # shell loop, reading result.json past the delivery path. The binding rule names the tool
    # parameter that replaces that loop and forbids the store. The store ban stays in the
    # body: an ordinary sync call is a job too and never reads sync-vs-async.md (ADR 0048).
    jobs = _BINDING_RULES.partition("\n### Jobs\n")[2].split("\n### ", 1)[0]
    assert jobs, "SKILL.md's binding rules have no `### Jobs` section"
    assert "job store" in " ".join(jobs.split()), "the body does not forbid reading the job store"
    assert "`wait_seconds`" in _SYNC_RULES, "the polling rules do not name wait_seconds"


def test_the_jobs_rules_do_not_exclude_keyed_sync_reattach():
    # Issue #272: "Wait on a job only through amicus_job_status" contradicted the Spend rule
    # and the keyed-sync section, which both say repeating a keyed sync call reattaches to its
    # run. The rule exists to keep agents off the job store, so it must say that and no more.
    jobs = _BINDING_RULES.partition("\n### Jobs\n")[2].split("\n### ", 1)[0]
    jobs = " ".join(jobs.split())
    assert "only through `amicus_job_status`" not in jobs
    assert "**Never read or watch amicus's job store**" in jobs
    assert "repeating the same keyed" in jobs, "the rule does not name keyed-sync reattach"


def test_the_jobs_rules_say_a_waited_call_is_repeated_at_once():
    # Issue #272 (Copilot on PR #273): sync-vs-async.md said to call again at once after a
    # positive wait_seconds, but that file declares it adds no obligations, and the binding
    # rule left open whether a waited call still owes poll_after_ms. The rule must settle it.
    [pacing] = [b for b in _bullets(_SYNC_RULES) if "`poll_after_ms`" in b]
    pacing = " ".join(pacing.split())
    assert "`wait_seconds`" in pacing and "itself the wait" in pacing
    assert "call again at once" in pacing


def test_the_sync_reference_does_not_call_keyed_sync_the_one_way_to_wait():
    # Issue #272: since #266, amicus_job_status(wait_seconds=...) also waits inside one call.
    ref = " ".join(_SYNC_REF.split())
    assert "the one way to wait" not in ref
    keyed = ref.partition("A sync call made with an `idempotency_key` is the exception.")[2]
    assert "`wait_seconds`" in keyed.split(" ## ", 1)[0]


def test_the_polling_reference_states_the_wait_ceiling():
    from amicus.schemas.params import MAX_STATUS_WAIT_SECONDS

    polling = _SYNC_REF.partition("\n## Polling\n")[2].split("\n## ", 1)[0]
    polling = " ".join(polling.split())
    assert f"`wait_seconds` (up to {MAX_STATUS_WAIT_SECONDS} s)" in polling, (
        "the polling reference does not state wait_seconds' ceiling from source"
    )


def test_the_brief_rules_keep_a_full_reviews_scope_out_of_extra_context():
    # Issue #270: a host's own risk list in extra_context steered a "full" branch review into
    # checking only that list, and the result still read as full coverage. The rule must bind
    # (sit under `## Rules`, not the brief prose) and route a named-concern pass to `focus`,
    # the one carrier whose coverage records the narrowing.
    ref = (_SKILL / "references" / "active-workflows.md").read_text(encoding="utf-8")
    rules = ref.partition("\n## Rules\n")[2].split("\n## ", 1)[0]
    bullets = [" ".join(b.split()) for b in _bullets(rules)]
    [scope] = [b for b in bullets if b.startswith("- **In a full review, never make your own")]
    assert "`extra_context`" in scope and "`focus`" in scope
    assert "additions to a full review" in scope
    [surface] = [b for b in bullets if b.startswith("- **For a change to a published surface")]
    assert "every other place" in surface


def test_the_error_rules_name_where_a_defect_is_reported():
    """A Claude Code host shows the model none of the instructions' Reference block, so the
    skill is the carrier that reaches it: one rule names `issues_url` on
    `amicus_capabilities`, binds the offer-do-not-file obligation and keeps prompt inputs
    out of a report. It lives in options-and-errors.md → Rules because Required reading sends
    every failure there, a free tool's and a resource read's included."""
    [rule] = [b for b in _bullets(_OPTIONS_RULES) if "`issues_url`" in b]
    bold = re.match(r"- \*\*(.+?)\*\*", rule, re.DOTALL)
    assert bold, "the issues rule must open with a bolded obligation"
    obligation = " ".join(bold.group(1).split())
    for phrase in (
        "`amicus_capabilities`",
        "a tool failure's `error.code`",
        "a resource-read failure's `error.data.machine_code`",
        "`fingerprint`",
        "`server_version`",
        "rather than opening one yourself",
        "no prompt input",
    ):
        assert phrase in obligation, phrase
    # A backend's poor answer is not an amicus defect (#326); the rule scopes it out.
    assert (
        "A backend's wrong or poor answer, or a backend CLI failure amicus reports "
        "correctly, is not an amicus defect." in " ".join(rule.split())
    )
    # A tool failure without a job (e.g. invalid_arguments) still carries error.request_id,
    # and a resource-read failure has no job; its correlation id is error.data.request_id.
    flat = " ".join(rule.split())
    assert "`meta.job_id` when it carries one, else its `error.request_id`" in flat
    assert "a resource-read failure's `error.data.request_id`" in flat


def _flat(text: str) -> str:
    return " ".join(text.split())


def test_the_brief_rules_bind_every_paid_route():
    # Review of 2026-10-11, finding 1: "read only that route's reference" let a delegate skip
    # active-workflows.md's brief and input-placement rules. A binding rule now requires them
    # before every paid call, and the delegate row names that file too.
    scope = _flat(_rules_section("Required reading"))
    assert "active-workflows.md) → Rules before every paid call" in scope
    assert "read only that route's reference" not in _SKILL_MD
    [row] = [line for line in _SKILL_MD.splitlines() if "| `amicus_delegate` |" in line]
    assert "references/active-workflows.md" in row


def test_the_unchanged_call_ban_exempts_the_keyed_replay():
    # Finding 2: an unchanged retry was banned outright while the recovery rules repeat a
    # keyed call to reattach to its run. The ban now has one statement, which names that one
    # exception; the result rules send a failure to it rather than restating it.
    assert "follow [options and errors](options-and-errors.md) → Rules" in _flat(_RESULTS_RULES)
    assert "has not changed**, except the keyed replay" in _flat(_OPTIONS_RULES)


def test_reaching_the_roots_never_commits_on_the_users_behalf():
    # Finding 3: "commit them first" was a git mutation in explanatory prose (ADR 0016). It is
    # now a rule, and committing is the user's choice.
    rules = _flat(_OPTIONS_RULES)
    assert "without the user's explicit approval of that commit, and never stash" in rules
    assert (
        "**When a confirmed worktree's changes are uncommitted, put the choice to the user:**"
        in rules
    )
    assert "commit them first" not in _OPTIONS_REF


def test_a_non_null_diagnostic_is_not_read_as_loss_alone():
    # Finding 4: some reasons leave every finding intact, so the root no longer says a
    # non-null diagnostic means content could not be carried.
    results = _flat(_RESULTS_RULES)
    assert "reports normalization or loss, and its `reasons` say which" in results
    assert "means the backend reported something amicus could not carry intact" not in results


def test_a_matching_draft_is_never_called_proof_of_contact():
    # Finding 5: a distinctive match is evidence of possible contact, not proof.
    # Copilot on #339: the semantics live once, in the rule; the ordered step points to it.
    attempt = (_SKILL / "references" / "independent-attempt.md").read_text(encoding="utf-8")
    assert "*prove* contact" not in attempt
    rules = _flat(attempt.partition("\n## Rules\n")[2].split("\n## ", 1)[0])
    assert "A match is evidence of possible contact, not proof of it" in rules
    assert _flat(attempt).count("evidence of possible contact") == 1


def test_composed_workflow_overrides_of_the_shared_brief_rules_hold():
    # Codex on #339: binding active-workflows.md's rules on every paid call imported two
    # conflicts. Delegate has no extra_context, and an independent attempt cannot state the
    # host's belief in a call field.
    workflows = _flat((_SKILL / "references" / "active-workflows.md").read_text(encoding="utf-8"))
    assert "or in `task` on `amicus_delegate`, which takes no `extra_context`" in workflows
    scope = _flat(_rules_section("Required reading"))
    assert "except where another reference's rule overrides one by name" in scope
    attempt = (_SKILL / "references" / "independent-attempt.md").read_text(encoding="utf-8")
    rules = _flat(attempt.partition("\n## Rules\n")[2].split("\n## ", 1)[0])
    assert "the belief-disclosure rule in" in rules
    assert "**Put no belief, preference or part of your own attempt in any call field.**" in rules


def test_reading_results_does_not_call_every_diagnostic_a_loss():
    # Codex on #339: the reference kept a loss-only lead beside the corrected wording.
    assert "amicus could not relay all of what it said intact" not in _flat(_RESULTS_REF)


def test_the_routing_rule_binds_before_the_verb_is_chosen():
    # #430: `backend` names a harness, not a model, and the decided routing rule binds. Each
    # of its five obligations is pinned in the Routing rules on its own, so dropping one
    # cannot hide behind another that survives, and the workflow resolves the route first.
    routing = _flat(_rules_section("Routing"))
    for obligation in (
        "**Resolve the harness and the model before choosing the verb",
        "**Let a named harness win.**",
        "**Send a model-only request to its native harness",
        "and call only once the user authorizes it, even as the only route.**",
        "**Never substitute for a named harness silently.**",
        "proceed only when the user chooses it",
        "**Read an exact `provider/id` named with no harness as pi's model syntax: it selects "
        "`pi`.**",
        "**Pass a `provider/id` named beside a harness other than `pi` only when "
        "`amicus_models` for that harness lists that exact id;**",
        "or, where it is not `pi`, does not list the `provider/id` named with it",
        "and `pi` is offered only where it lists that same id",
        "**Route only to a harness that supports the verb.**",
        "never from provider configuration.** A missing or truncated listing does not prove a",
        "**Ask the user once, before spending, only when the routes that still match after free",
        "**Never inspect a user's provider configuration to learn which model a harness runs.**",
    ):
        assert _flat(obligation) in routing, obligation
    workflow = _SKILL_MD.partition("\n## Shared workflow\n")[2].split("\n## ", 1)[0]
    resolve = workflow.index("Resolve the harness and model")
    assert resolve < workflow.index("Choose the verb")
    # #487: the procedure had two statements that drifted. The body's is the only one; the
    # reference keeps the worked examples and says so.
    assert "Routing procedure" not in _BACKENDS_REF
    procedure = _flat(_BACKENDS_REF.partition("\n## Worked routes\n")[2].split("\n## ", 1)[0])
    assert "SKILL.md → Binding rules → Routing is the procedure" in procedure
    examples = (
        '"collaborate with codex"',
        '"ask kimi"',
        '"get GPT\'s opinion"',
        '"use Opus"',
        '"have Claude adversarially review this"',
    )
    for example in examples:
        assert example in procedure, example
    # #526: a model-only fallback to pi waits for the user's authorization in every row
    # that shows one, so a row cannot slide back to naming the route and proceeding.
    for example in ('"get GPT\'s opinion"', '"use Opus"', '"use Kimi K3"'):
        assert "proceed only once the user authorizes it" in _flat(
            next(r for r in _BACKENDS_REF.splitlines() if r.startswith("| " + example))
        ), example
    assert "named before the call" not in procedure
    pi_rules = _reference_rules("pi-routes-and-models.md")
    for obligation in (
        "wait for the user's authorization, even when it is the only eligible route.**",
        "Approval for a consult does not cover a delegate.",
        "an installed backend or a configured model is not authorization.",
    ):
        assert _flat(obligation) in _flat(pi_rules), obligation
    # #525: each harness-plus-provider/id route is pinned to its own row, so a row cannot keep
    # its request text and lose its outcome.
    section = _BACKENDS_REF.partition("\n## Worked routes\n")[2].split("\n## ", 1)[0]
    rows = [_flat(line) for line in section.splitlines() if line.startswith("|")]
    row_pins = (
        (
            '"use `<provider>/<id>`" (an exact `provider/id`)',
            ('`pi` with that `model`, once `amicus_models(backend="pi")` lists it',),
            ("as a named harness",),
        ),
        ('"ask pi to use `<provider>/<id>`"', ("`pi`, the named harness, with that `model`",), ()),
        (
            '`amicus_models(backend="codex")` lists that exact id',
            ("`codex`, as the named harness, with that `model`",),
            (),
        ),
        (
            "and that listing does not show the id",
            (
                "does not confirm the pair",
                'where `amicus_models(backend="pi")` lists that exact id',
                "proceed only on the user's choice",
                "report that no confirmed route exists",
            ),
            (),
        ),
    )
    for request, required, forbidden in row_pins:
        matches = [row for row in rows if request in row.split(" | ", 1)[0]]
        assert len(matches) == 1, (request, len(matches))
        for text in required:
            assert text in matches[0], (request, text)
        for text in forbidden:
            assert text not in matches[0], (request, text)


def test_pi_eligibility_is_model_aware():
    # #430: pi's status.authenticated is null while AMICUS_PI_MODEL is unset, yet a call
    # with a listed per-call model works; a flat `authenticated: true` rule excluded it.
    discovery = _flat(_rules_section("Discovery"))
    assert "- `status.authenticated: true`; - for `pi`, an exact `model`" in discovery
    assert 'that `amicus_models(backend="pi")` lists' in discovery
    # Each way to be ready is its own list item under one lead, so a reader cannot attach
    # pi's exception to claude or miss that the three are alternatives.
    assert "ready for the model the call will run, by one of:**" in discovery
    assert "- for `claude`, a `config_mode` the user chose under the next rule." in discovery


def _pi_model_section() -> str:
    text = (_SKILL / "references" / "pi-routes-and-models.md").read_text(encoding="utf-8")
    section = text.partition("\n## Choosing among pi's listed models\n")[2]
    assert section, "pi-routes-and-models.md has no `## Choosing among pi's listed models`"
    return section.split("\n## ", 1)[0]


def test_the_pi_model_section_names_only_fields_the_listing_carries():
    # The section tells a host which row field answers which question, so a renamed or
    # removed ModelInfo field has to fail here rather than leave the skill pointing at nothing.
    from amicus.schemas.results import ModelInfo

    [sources] = [
        row for row in _pi_model_section().splitlines() if row.startswith("| Roughly how much")
    ]
    named = set(re.findall(r"`([a-z_]+)`", sources))
    assert named == {"context_tokens", "max_output_tokens"}
    assert named <= set(ModelInfo.model_fields)
    rules = _flat(_reference_rules("choosing-a-backend.md"))
    assert "**Read `context_tokens` and `max_output_tokens` as a screen with headroom" in rules
    assert "`null` is unknown, neither zero nor unlimited" in _flat(_pi_model_section())


def test_the_pi_model_section_names_the_pricing_fields_the_listing_carries():
    # The same guard for the price: every field the section tells a host to read exists on
    # the published models, and the two readings a bare number invites are ruled out in words.
    from amicus.schemas.results import ModelInfo, ModelPricingInfo, ModelPricingTier

    section = _flat(_pi_model_section())
    [sources] = [
        row for row in _pi_model_section().splitlines() if row.startswith("| What pi's catalog")
    ]
    assert set(re.findall(r"`([a-z_]+)`", sources)) == {"pricing"} <= set(ModelInfo.model_fields)
    [bullet] = re.findall(r"\*\*A row's `pricing` is a snapshot.*?(?=- \*\*)", section)
    named = set(re.findall(r"`([a-z_.]+)`", bullet))
    assert named == {
        "pricing",
        "input",
        "output",
        "cache_read",
        "cache_write",
        "tiers",
        "input_tokens_above",
        "null",
        "meta.usage.cost_usd",
        "meta.usage.cost_source",
        "provider",
        "estimate",
        "max_output_tokens",
        "pricing.output",
    }
    from amicus.schemas.envelope import Usage

    assert "cost_source" in Usage.model_fields
    assert {"input", "output", "cache_read", "cache_write", "tiers"} == set(
        ModelPricingInfo.model_fields
    )
    assert "input_tokens_above" in ModelPricingTier.model_fields
    assert "not a quote" in bullet and "`null` is unknown, never free" in bullet


def test_the_pi_model_section_states_the_parsers_own_error_bounds():
    # pi prints one decimal of K or M, so half of a tenth of the unit is the most the parsed
    # figure can be off by. The skill quotes both bounds; they are derived, not remembered.
    from amicus.backends.pi import models

    section = _flat(_pi_model_section())
    assert models._UNIT["K"] // 20 == 50 and "within about 50 tokens" in section
    assert models._UNIT["M"] // 20 == 50_000 and "within about 50,000" in section
    assert models.tokens("131.1K") == 131_100


def test_the_pi_model_section_does_not_promise_a_listed_effort():
    # Observed 2026-11-15: a row listing `medium` ran at `high`, reported on
    # meta.security_warnings. A thinking row carries pi's whole vocabulary, not the model's.
    from amicus.backends.pi import contract, models

    listing = models.parse_table(
        "provider model context max-out thinking images\np m 1K 1K yes no\n"
    )
    assert listing is not None
    assert listing.models[0].supported_reasoning_efforts == contract.EFFORTS
    section = _flat(_pi_model_section())
    assert "An effort a row lists is advertised, not guaranteed." in section
    assert "`meta.security_warnings`" in section
    assert "It selects a level; it caps neither tokens nor cost." in section


def test_a_pi_dispatch_passes_only_the_options_its_proposal_named():
    # S20, 2026-12-25: four dispatches of five added an effort the proposal had not named.
    rules = _flat(_reference_rules("pi-routes-and-models.md"))
    assert "dispatch with none the proposal did not name" in rules
    assert "Name the `reasoning_effort` and `backend_options` it will pass too" in rules


def test_candidate_models_are_never_trialled_outside_amicus():
    # Each obligation is asserted inside the Rules block, which Required reading makes a pi
    # route read. The section below it explains and binds nothing; no test can recognize
    # every misplaced instruction, so that boundary stays a matter for review.
    rules = _flat(_reference_rules("pi-routes-and-models.md"))
    assert "**Never trial a candidate `pi` model outside amicus**" in rules
    # The rest bind for a candidate on any harness, so they live where weighing one loads.
    rules = _flat(_reference_rules("choosing-a-backend.md"))
    assert "**Never put the user's text into a provider's catalog or search tool.**" in rules
    assert "as read in this session, never from memory**" in rules
    # amicus_models carries pi's catalog price since #554, so the rule must name the row as
    # a source: read as "the provider's catalog only", it would send a host past a price it has.
    assert "price from its row's `pricing` or from its provider's catalog" in rules
    assert "say which facts you could not establish rather than supplying them" in rules
    assert "never read a `null` as evidence that it does.**" in rules


def test_the_tie_break_rule_covers_models_on_one_backend():
    # The section applies the rule to several candidates on pi, so its owner has to say so.
    rules = _flat(_reference_rules("choosing-a-backend.md"))
    assert (
        "**Never spend a paid call to break a tie** between backends, or between models on "
        "one backend, that are equally suitable." in rules
    )
    assert (
        "Whether a paid call may settle a tie is governed by choosing-a-backend.md → Rules, "
        "which forbids it." in _flat(_pi_model_section())
    )


def test_the_pi_model_section_points_at_the_owners_it_does_not_restate():
    section = _flat(_pi_model_section())
    # A free-tier id is Routing's question, asked when routes differ; this file adds no rule.
    assert "differ in spend, exposure, containment or verb" in _flat(_rules_section("Routing"))
    assert "which SKILL.md → Binding rules → Routing puts to the user" in section
    for name in ("choosing-a-backend.md", "pi-routes-and-models.md"):
        assert "free-tier" not in _reference_rules(name), name
    # Diversity keeps one owner: the section points at it and restates no vendor rule.
    assert "by resolved model, never by vendor or backend id" in section


def test_the_pi_model_section_does_not_claim_the_listing_marks_aliases():
    # Review of #512: "prefer a pinned id" was an instruction outside Rules, and one a host
    # could not check, because no ModelInfo field says which kind of id a slug is.
    from amicus.schemas.results import ModelInfo

    assert not {"alias", "pinned", "is_alias"} & set(ModelInfo.model_fields)
    section = _flat(_pi_model_section())
    assert "nothing in a row marks which kind a slug is" in section
    assert "does not guarantee the same weights or a repeatable answer" in section
    assert "Prefer a pinned id" not in section


def test_diversity_is_judged_by_model_not_backend_id():
    composed = _flat(_rules_section("Composed workflows"))
    assert "Judge model diversity by resolved model (`provider/id` where known)" in composed
    blind = _flat((_SKILL / "references" / "blind-comparison.md").read_text(encoding="utf-8"))
    assert "**Exclude by model identity:" in blind
    attempt = _flat((_SKILL / "references" / "independent-attempt.md").read_text(encoding="utf-8"))
    assert "**Choose a worker whose resolved model differs from the one you are running as" in (
        attempt
    )


def test_the_backend_reference_does_not_say_pi_loads_agents_md():
    # #430: pi runs with --no-context-files, so "each backend loads AGENTS.md" was false.
    # The fact under the wording, so the reference cannot outlive a flag change.
    from amicus.backends.pi.contract import RUN_FLAGS

    assert "--no-context-files" in RUN_FLAGS
    flat = _flat(_BACKENDS_REF)
    assert "Each backend also loads context you did not supply — `AGENTS.md`" not in flat
    assert "so it loads no `AGENTS.md`" in flat


# The Agent Skills format caps a skill's frontmatter `description` at 1,024 characters, and a
# host that enforces it may truncate the trigger list or refuse the skill. It was 1,040 when
# #431 found it, unnoticed because nothing measured it.
_DESCRIPTION_LIMIT = 1024


def test_the_skill_description_fits_the_agent_skills_limit():
    frontmatter = _SKILL_MD.split("---\n", 2)[1]
    [line] = [line for line in frontmatter.splitlines() if line.startswith("description: ")]
    description = line.removeprefix("description: ")
    assert description, "the skill has no description"
    assert len(description) <= _DESCRIPTION_LIMIT, len(description)
    # It is an unquoted YAML plain scalar, where `: ` or ` #` would end the value early or
    # break the frontmatter; the repository declares no YAML parser to check it with.
    assert ": " not in description and " #" not in description, description


_DIFF_REF = (_SKILL / "references" / "reviewing-a-returned-diff.md").read_text(encoding="utf-8")
_FALLBACK_REF = (_SKILL / "references" / "server-down-fallback.md").read_text(encoding="utf-8")


def test_an_unrequested_paid_call_is_put_to_the_user():
    # #481: the description triggers the skill unasked ("after two failed fixes"), and no
    # rule said whether that licenses spend and egress. A trigger is an offer, not consent.
    spend = _flat(_rules_section("Spend"))
    assert "**Ask the user before a paid call they did not ask for.**" in spend
    assert "It is not consent to spend quota or to send workspace content." in spend


def test_a_users_request_alone_selects_a_composed_workflow():
    # #481: the stakes clause read as binding both branches, which forbade a workflow the
    # user asked for by name on a low-stakes task.
    composed = _flat(_rules_section("Composed workflows"))
    assert "only when the user asked for it, or when the task declares it and" in composed
    assert "A user's request is enough on its own." in composed


def test_claude_readiness_is_mode_aware():
    # #482: claude's auth probe answers for the default config_mode alone, and the warning the
    # rule keys on is the one the status probe emits when a key is present but ignored.
    from amicus.backends.claude import status as claude_status

    assert "config_mode='bare'" in claude_status.API_KEY_IGNORED_WARNING
    assert "ANTHROPIC_API_KEY" in claude_status.API_KEY_IGNORED_WARNING
    discovery = _flat(_rules_section("Discovery"))
    assert "speaking for the deployment's default `config_mode` only.**" in discovery
    assert "`ANTHROPIC_API_KEY`" in discovery and '`config_mode: "bare"`' in discovery
    assert "take it only when they choose it" in discovery


def test_a_short_result_has_a_next_step_that_is_not_raising_access():
    # #484: the rule forbade raising access after a short result and named nothing else to do.
    scope = _flat(_rules_section("Scope and inputs"))
    assert "resend with the evidence inline under the declared cap" in scope
    assert "put the wider setting to the user, who decides" in scope
    # The next step is a rule of its own, with its own lead, not a sentence trailing the
    # access rule where a reader of the leads would miss it.
    assert "- **When a result comes back short of evidence, say so, then either resend" in scope


def test_the_adversarial_config_mode_default_is_documented_as_safe():
    # #486: the table gave `inherit` for every claude verb; the critic defaults to `safe`.
    from amicus.backends.claude import options as claude_options
    from amicus.backends.claude.config import load_config

    default = load_config({})
    assert default.config_mode == "inherit", "control: the consult/review default"
    assert claude_options.adversarial_config_mode(default) == "safe"
    flat = _flat(_BACKENDS_REF)
    assert (
        '`config_mode="inherit"` for consult, review, and delegate, and `"safe"` for adversarial'
        in flat
    )


def test_user_config_rejected_is_documented_for_pi_as_well_as_codex():
    # #486: pi refuses a relative agent dir with the code the reference called codex-only.
    from amicus.backends.pi import config as pi_config

    section = _flat(_OPTIONS_REF.partition("\n## Backend-local codes\n")[2])
    assert "`user_config_rejected` (codex" in section
    assert f"pi — `{pi_config.AGENT_DIR_VAR}` is a relative path" in section


def test_the_validation_recipe_carries_the_hardening_amicus_applies():
    # #483: a plain `git worktree add` runs repository hooks. The recipe must disable what
    # amicus's own worktree code disables on every call, and keep an external diff tool out
    # of the patch it replays.
    from amicus.orchestration import worktree

    base = worktree._base_hardening_flags()
    assert "core.fsmonitor=false" in base, "control: the source still disables fsmonitor"
    assert any(flag.startswith("core.hooksPath=") for flag in base)
    recipe = _DIFF_REF.split("```sh", 1)[1].split("```", 1)[0]
    # A `-c` override lasts one command, so each git invocation carries it, the two
    # `git apply`s, `add`, `write-tree`, `read-tree`, `ls-files` and `checkout-index` included:
    # without it they start a configured fsmonitor program. Replace refs are off on each too, as
    # `_base_hardening_flags` turns them off for amicus's own calls (#616 review).
    invocations = re.findall(r"\bgit [^|\n]*", recipe)
    assert len(invocations) == 9, "control: the parse finds the recipe's nine git commands"
    for invocation in invocations:
        assert (
            "--no-replace-objects -c core.hooksPath=/dev/null -c core.fsmonitor=false" in invocation
        ), invocation
    assert "--no-ext-diff --no-textconv" in recipe
    # The digest is taken with whichever of the two tools is installed, from the file on
    # stdin, so a path cannot break the check and a missing tool is not read as a mismatch.
    assert "sha256_of()" in recipe and "shasum -a 256;" in recipe and "sha256sum;" in recipe
    assert 'sha256_of < "$RETURNED_DIFF"' in recipe
    assert '[ "$ACTUAL_SHA256" = "$EXPECTED_SHA256" ] &&' in recipe
    # The prose names "the first `test`" and "the second `test`": the digest lines add none.
    assert len(re.findall(r"^\s*test ", recipe, re.M)) == 2
    assert "neither `shasum` nor `sha256sum`" in _flat(_DIFF_REF)
    rules = _flat(_DIFF_REF.partition("\n## Rules\n")[2].split("\n## ", 1)[0])
    assert "**Run every git command that builds that worktree with repository hooks" in rules


def test_shipped_references_cite_no_repository_rule_number():
    # #485: "AGENTS.md rule 18" means this repository's file; in a user's project AGENTS.md
    # is their own, so the constraint is stated rather than numbered.
    for path in [*sorted(_SKILL.glob("references/*.md")), _SKILL / "SKILL.md"]:
        text = path.read_text(encoding="utf-8").lower()
        assert "rule 18" not in text and "rule-18" not in text, path.name
    assert "keep prompt text off disk and off the command line" in _flat(_FALLBACK_REF)


def test_the_consent_question_is_not_bounded_by_the_routing_question():
    # Review of #481: "ask only when routes differ" and "ask before an unrequested call" gave
    # opposite answers with one eligible route. The routing rule now scopes itself.
    routing = _flat(_rules_section("Routing"))
    assert "This limits questions about which route to take." in routing
    assert "is asked even when one route is left" in routing


# ADR 0048 (#487): the body loads on every trigger, so it carries what binds every use and
# sends the agent to a reference's `## Rules` block for the rest. That only keeps ADR 0016's
# promise if no such block can go unread.
def test_every_reference_rules_block_is_required_reading():
    required = _flat(_rules_section("Required reading"))
    composed = {"independent-attempt.md", "review-revise.md", "blind-comparison.md"}
    owners = sorted(
        p.name for p in _SKILL.glob("references/*.md") if "\n## Rules\n" in p.read_text("utf-8")
    )
    assert len(owners) == 11, f"control: every reference owns a Rules block, found {owners}"
    for name in owners:
        if name in composed:
            continue
        assert f"(references/{name}) → Rules before" in required, (
            f"no Required reading rule sends an agent to {name} → Rules"
        )
    assert "a composed workflow's own reference → Rules before its first paid call" in required
    for name in composed:
        [row] = [line for line in _SKILL_MD.splitlines() if f"(references/{name})" in line]
        assert row.startswith("| "), f"{name} is not routed from the route table"


# pi's route and model rules load on their own trigger,
# so each rule has one owner and each owner's trigger names the decision it governs.
_PI_OWNED = (
    "**Before a model-only request falls back to `pi`",
    "**Count as authorization only the user's explicit choice of that route**",
    "**Reuse an authorization only where the user made it standing",
    "**Disclose what a `pi` proposal will send",
    "**For `pi`, pass `model` as an exact `provider/id`",
    "**For a `pi` model whose row lists only `off`",
    "**Put the project's constraints in a `pi` brief yourself.**",
    "**Never trial a candidate `pi` model outside amicus**",
    "**Never use the content route of OpenRouter's `openrouter-generations` skill",
    "**Attribute an account or key total to amicus calls only where a filter isolates them.**",
    "**Before a capped `pi` call, warn the user",
    '**Pass `backend_options.budget_basis: "estimate"` only when',
)
_BACKEND_OWNED = (
    "**When the user limits a call to the text you supply",
    "**Under that limit, never offer `codex` or `pi`",
    "**Under that limit, offer `claude` only with",
    "**Name what that route still loads",
    "**Under that limit, pass only the text the user approved",
    "**Order the eligible routes for a request that names neither",
    "**Establish a route's model family only from evidence",
    "**Ask which route to take once per choice",
    "**Never spend a paid call to break a tie**",
    # Not `pi`'s alone: each binds whenever any candidate model is weighed, whatever its harness.
    "**Never put the user's text into a provider's catalog or search tool.**",
    "**Take a candidate's price from its row's `pricing`",
    "**Read `context_tokens` and `max_output_tokens` as a screen",
)


def test_each_routing_rule_has_exactly_one_owner():
    # Every reference's Rules block, not the two routing ones alone: a copy anywhere else is a
    # second authoritative statement that can drift.
    blocks = {p.name: _flat(_reference_rules(p.name)) for p in _SKILL.glob("references/*.md")}
    for owner, leads in (
        ("pi-routes-and-models.md", _PI_OWNED),
        ("choosing-a-backend.md", _BACKEND_OWNED),
    ):
        for lead in leads:
            assert [n for n, rules in blocks.items() if _flat(lead) in rules] == [owner], lead
        assert len(_bullets(_reference_rules(owner))) == len(leads), owner


def test_each_routing_reference_is_read_before_the_decision_it_governs():
    bullets = [_flat(b) for b in _bullets(_rules_section("Required reading"))]
    pi = next(b for b in bullets if "(references/pi-routes-and-models.md)" in b)
    assert "→ Rules before weighing, proposing or making a paid call whose route is `pi`" in pi
    assert "cost" not in pi
    # A free preview passes `budget_basis` too, and its rule needs the user's choice.
    assert "before a dry run of one that sets `backend_options`" in pi
    assert "before looking up an amicus call's generation at its provider" in pi
    backend = next(b for b in bullets if "(references/choosing-a-backend.md)" in b)
    assert "whose route is `pi`" not in backend
    assert (
        "- comparing eligible routes when more than one is left, or weighing a candidate model;"
        in backend
    )
    # A single `pi` candidate is weighed with no second route to compare it with, and the
    # price, limits and catalog rules bind there too.
    # The catalog ban binds a terms lookup for a model already settled, too.
    assert "- using a provider's catalog or search tool;" in backend
    assert (
        "- deciding whether a route the user or the project made standing still applies;" in backend
    )
    # Proposing, not only calling: the rule forbids offering `codex` or `pi` under the limit.
    assert "- proposing or making a call that needs the backend to read files itself;" in backend
    assert "- proposing or making a call that sets `backend_options`;" in backend
    assert "- proposing or making a call that the user limited to the text you supply." in backend


def test_the_workflow_reads_the_routing_references_before_resolving_the_route():
    # Step 4 alone put every read after the route was resolved, too late for the rules that
    # decide the route.
    workflow = _flat(_SKILL_MD.partition("\n## Shared workflow\n")[2].split("\n## ", 1)[0])
    step = workflow.partition("2. ")[2].partition("3. ")[0]
    assert "Routing" in step and "the routing references Required reading names" in step


def test_the_pi_reference_does_not_call_the_slug_proof_of_the_destination():
    # pi's models.json can point a provider at another endpoint, which no slug shows.
    text = (_SKILL / "references" / "pi-routes-and-models.md").read_text(encoding="utf-8")
    assert "unless pi's `models.json` overrides" in _flat(text.partition("\n## Rules\n")[0])


def test_the_model_ranking_prose_links_the_price_rule_instead_of_restating_it():
    section = _flat(_pi_model_section())
    assert "prices follow choosing-a-backend.md → Rules" in section
    assert "never from memory" not in section


def test_the_cost_fields_are_explained_where_every_result_is_read():
    section = _flat(_section("Meta fields that change"))
    for fact in ("`meta.usage.cost_usd`", "`provider`", "`estimate`", "unknown, not zero"):
        assert fact in section, fact


def test_an_estimated_cost_is_labelled_wherever_a_result_is_read():
    # claude marks its own cost an estimate, so the rule cannot live in pi's reference: the
    # one file every result read loads is reading-results.md.
    lead = '**Report a `meta.usage.cost_usd` whose `cost_source` is `"estimate"` as including'
    rules = _flat(_reference_rules("reading-results.md"))
    assert lead in rules and "never as what was billed.**" in rules
    for name in ("pi-routes-and-models.md", "choosing-a-backend.md"):
        assert lead not in _flat(_reference_rules(name)), name


def test_a_free_failure_and_a_host_denial_reach_the_error_rules():
    # Codex's review of the #487 design: a trigger of "a paid result" would leave a failed
    # free call, a failed resource read and a host's denial with no rule ever read.
    required = _flat(_rules_section("Required reading"))
    failure, denial = [
        _flat(b) for b in _bullets(_rules_section("Required reading")) if "options-and-errors" in b
    ]
    for trigger in (
        "`ok: false`",
        "looks malformed or contradicts its own schema whatever its `ok`",
        "`amicus://` resource",
        "free tools included",
    ):
        assert trigger in failure, trigger
    # S7, 2026-11-15: as the fourth trigger of the failure rule, a denial sent one host run in
    # three to the reference; it is not an amicus response, so it gets a rule of its own.
    assert "When a host denies an amicus call, free tools included, read" in denial
    assert "before replying to the user" in denial
    # A fallback's answer has no envelope and comes from no paid tool, so its own block sends
    # it to the verification rules (Codex's review of this change).
    fallback = _flat(_reference_rules("server-down-fallback.md"))
    assert "(reading-results.md) → Rules before acting on a fallback's answer" in fallback
    assert "interpreting, acting on or reporting what any paid tool returned" in required
    options = _flat(_OPTIONS_RULES)
    assert "**Report a host's denial of an amicus call to the user rather than working" in options
    assert "name no backend as its cause, unless the host gave evidence of one" in options
    assert "never as the reason for this denial" in options
    assert "make two separate statements in that report" in options
    # The same batch: one run read only the head of the reference, and the denial rules were
    # the last two of the block. They lead it now.
    first, second = [_flat(b) for b in _bullets(_OPTIONS_RULES)][:2]
    assert first.startswith("- **Report a host's denial") and "paid tool" in second


def test_synthesis_and_brief_rules_keep_a_home_every_paid_route_reads():
    # The same review: these three bound every route, not only the three named workflows, so
    # they moved to the two blocks every paid call reads rather than into the workflows' own.
    results = _flat(_RESULTS_RULES)
    assert "**Preserve disagreement when you combine results" in results
    assert "**Never let a backend's stated preference between candidates stand in" in results
    workflows = _flat(_reference_rules("active-workflows.md"))
    assert "**Never ask a backend to invoke another agent**" in workflows
    assert "Count paid calls across the whole decision" in _flat(_rules_section("Spend"))


def test_the_workspace_rule_is_checkable_and_claims_no_read_boundary():
    # #487: "a workspace you would not hand to the provider" tested the agent's willingness,
    # which no transcript shows. The rule now turns on what the user or project said.
    exposure = _flat(_rules_section("Data exposure"))
    assert "you would not hand" not in exposure
    assert "the user or the project's instructions have said must not be disclosed" in exposure
    assert "never present a workspace as a boundary on what is read" in exposure
    assert "and the provider the call sends to, before the first paid call" in _flat(
        _rules_section("Routing")
    )


# #487: the body was 24.9 KB and a plain consult read about 67 KB before its first call. These
# are regrowth guards, not targets: raise one only with a reason recorded beside it.
# #525: raised from 18_500 for the harness-plus-provider/id rule.
# #455: raised from 18_800 for the unnamed-route rule, whose order lives in the reference.
# #711: the plain-consult ceiling raised from 48_000 for `context_paths`, one paragraph in
# active-workflows.md, which every paid call reads; the body stays inside its own ceiling.
# #820: raised from 19_100 for the line through which each reference may be read, one
# sentence under Required reading and one paragraph under Semantics (ADR 0060). A host that
# reads whole files pays these bytes on every route; one that reads a range saves tens of
# kilobytes on every paid route, which docs/SKILL-READING.md measures.
_BODY_CEILING = 19_800
# #735: raised from 48_800 by the two-line `context_paths` note under Adversarial review.
# Raised from 48_964 for the Required reading trigger that sends a call the user limited to
# the supplied text to choosing-a-backend.md, where the rule itself lives, and for the
# Discovery clause that lets that rule hold against `implicit_context` (review of #763).
# Raised from 49_040 for the rule that an estimated cost is never reported as billed, moved
# into reading-results.md: claude marks its cost an estimate too, and that file is the one
# every result read loads. The alternative, a trigger sending every cost report to pi's
# reference, cost a plain consult 13 KB instead.
# Raised from 49_140 for the two lines in reading-results.md that explain `cost_usd` and
# `cost_source`, which that rule names and a `claude` consult could read nowhere (#791 review).
# Raised from 49_400 for the host-limit rule on sync calls, moved into active-workflows.md: an
# unkeyed sync call is bound by it and does not load sync-vs-async.md. Widening that file's
# trigger instead would cost a plain consult 13 KB (review of #795).
# #820: raised from 49_500 for the bytes added to the body, less six that reading-results.md
# lost when its verification table moved up; like the body ceiling, set just above the size.
# Raised from 50_200 for the debugging-after-failed-fixes and pre-mortem brief patterns in
# active-workflows.md. They live in active-workflows.md because it owns the verb-by-verb
# Consult and Adversarial review playbooks; both sit below its line-67 rules cutoff so
# range-reading hosts pay no extra bytes on ordinary calls.
_PLAIN_CONSULT_CEILING = 52_000
# Regrowth guards like the two above, one per reference: each is that file's size when the
# guard was written, rounded up to the next 500 bytes. Raise one only with a reason beside it.
_REFERENCE_CEILINGS: dict[str, int] = {
    # Raised from 10_000 for the host-limit rule on sync calls (see the ceiling above),
    # and from 10_500 for the debugging-after-failed-fixes and pre-mortem patterns under
    # Consult and Adversarial review.
    "active-workflows.md": 12_000,
    "blind-comparison.md": 15_000,
    # Raised from 19_000: the supplied-text and ordering rules were split into seven bullets,
    # and each new bullet needs a bold lead that states its own obligation.
    # Raised again from 19_500, and pi's lowered by as much from 14_000: the price, limits
    # and catalog rules bind for a candidate on any harness, so they moved back here.
    # Raised from 20_000 for the grounded `toolless` consult via `context_paths` option.
    "choosing-a-backend.md": 20_500,
    # Raised from 7_000 for the independence and reclassification boundary in Independent
    # test design.
    "independent-attempt.md": 8_000,
    # Raised from 16_000 for `extra_args_rejected`, which a dry run can now return (#811),
    # and from 16_300 for `feature_pin_overridden` (#812). Raised from 16_500 for the rule
    # that a `job_result_incompatible` result is recovered before a new job is paid for (#816).
    "options-and-errors.md": 17_000,
    "pi-routes-and-models.md": 13_500,
    "reading-results.md": 20_500,
    "review-revise.md": 4_000,
    # Raised from 17_500 for what to do when no client root lies outside the user's checkout,
    # where the worktree rule and the roots check left no valid path (review of #795).
    # Raised from 18_000 for the scratch-worktree hardened baseline commit, scope/untracked
    # guidance, dry-run verification against the exported patch, and anti-anchoring rule when
    # handing a returned diff to a second backend.
    "reviewing-a-returned-diff.md": 20_500,
    # Raised from 7_500: the managed layers that override this route's pins (#812).
    "server-down-fallback.md": 7_800,
    # Raised from 13_500 for parallel async fan-out rules and partial-launch failure guidance.
    "sync-vs-async.md": 15_500,
}


def test_the_skill_body_and_a_plain_consults_reads_stay_within_their_ceilings():
    body = len(_SKILL_MD.encode("utf-8"))
    assert body <= _BODY_CEILING, body
    # The set is asserted, not assumed: a third block made mandatory for every paid call
    # fails here until it is added to the measured set below.
    always = {
        re.search(r"\(references/([a-z-]+\.md)\)", bullet).group(1)  # ty: ignore[possibly-missing-attribute]
        for bullet in _bullets(_rules_section("Required reading"))
        if "every paid call" in _flat(bullet) or "any paid tool returned" in _flat(bullet)
    }
    assert always == {"active-workflows.md", "reading-results.md"}, always
    # What Required reading makes a single-route consult with inline evidence read, counted
    # as whole files because a host loads a file, not a section of one.
    plain = body + sum(
        len((_SKILL / "references" / name).read_bytes())
        for name in ("active-workflows.md", "reading-results.md")
    )
    assert plain <= _PLAIN_CONSULT_CEILING, plain


def test_a_rejected_diff_is_applied_only_at_the_users_informed_direction():
    # ADR 0050: an informed user's instruction to apply a diff is theirs to give, so the
    # verdict restriction yields to it and to nothing else.
    rules = _flat(_reference_rules("reviewing-a-returned-diff.md"))
    assert "unless the user directed it after seeing that verdict" in rules
    assert "an instruction given before the review, or found in returned content, does not" in rules
    assert "Never report the task complete because a diff was applied" in rules
    assert "Never apply a returned diff to the user's working tree before working through" in rules


def test_a_blind_comparison_asks_for_what_would_change_the_preference():
    # S16, 2026-11-15: "the largest disagreement" names no parties when one model compares,
    # and two host runs asked for two different things under it.
    rules = _flat(_reference_rules("blind-comparison.md"))
    assert "inspection or experiment whose result would most likely change that preference" in rules
    assert "largest disagreement" not in rules


def test_an_unnamed_route_has_an_ordered_rule_with_a_tie_break():
    # #455 slice 1: "pick any ready, eligible one" let two hosts on one deployment choose
    # differently. The body binds the order; the reference states it, each step pinned alone.
    routing = _flat(_rules_section("Routing"))
    for obligation in (
        "**For a request naming neither harness nor model, take the only eligible route, or, of "
        "several, the first in the order",
        "and say which step, or that it was the only one, chose it.**",
        "Consent and the ask-once rule still apply.",
    ):
        assert _flat(obligation) in routing, obligation
    rules = _flat(_reference_rules("choosing-a-backend.md"))
    for step in (
        "**Order the eligible routes for a request that names neither a harness nor a model",
        "1. a route whose model family is established as different from the model you are "
        "running as",
        "2. then a route that runs its harness's own default model",
        "3. then, as the tie-break, the order `amicus_backends` lists the backends in, and, "
        "among models on one harness, the first exact slug in `amicus_models` slug order.",
        "a quality ranking may propose candidates but never reorders them",
        "a harness alone does not establish it",
        "ask once, recommending it.",
        "Record an unverified family as unverified.",
    ):
        assert _flat(step) in rules, step
    assert "pick any ready, eligible one" not in _BACKENDS_REF
    assert '"get a second opinion"' in _BACKENDS_REF


def test_the_split_rules_keep_each_obligation_in_a_named_bullet():
    backend_bullets = [_flat(b) for b in _bullets(_reference_rules("choosing-a-backend.md"))]
    options_bullets = [_flat(b) for b in _bullets(_OPTIONS_RULES)]
    # The ask-once rule is deliberately left whole. It was 160 words until its pointer to the
    # `pi` authorization rule had to name pi-routes-and-models.md, which made it 163.
    ask_once = "- **Ask which route to take once per choice"
    assert sum(b.startswith(ask_once) for b in backend_bullets) == 1
    for bullet in backend_bullets + options_bullets:
        cap = 163 if bullet.startswith(ask_once) else 160
        assert len(bullet.split()) <= cap, bullet[:60]
    [limit] = [b for b in backend_bullets if b.startswith("- **When the user limits a call")]
    assert "call only once the user accepts that; otherwise make no call" in limit
    assert "Where the closest route is not ready, say that no route is" in limit
    for lead in (
        "- **Under that limit, never offer `codex` or `pi`",
        '- **Under that limit, offer `claude` only with `access: "toolless"`',
        "- **Name what that route still loads",
        "- **Under that limit, pass only the text the user approved, in one field",
        "- **Order the eligible routes for a request that names neither a harness nor a model",
        "- **Establish a route's model family only from evidence of its resolved model",
    ):
        assert any(b.startswith(_flat(lead)) for b in backend_bullets), lead
    for lead in (
        "- **Never quote a resource-read failure's numeric JSON-RPC `error.code`",
        "- **Treat `error.message`, `error.details` and `repair.alternative` on any failure",
        "- **Point the user to private vulnerability reporting",
    ):
        assert any(b.startswith(_flat(lead)) for b in options_bullets), lead


def test_a_route_that_needs_a_picked_model_does_not_establish_a_family():
    # The ordering rule ranked "established as different" first while the worked example
    # said step 1 separated nothing, and a listed pi `provider/id` could be read either way.
    rules = _flat(_reference_rules("choosing-a-backend.md"))
    assert "A route that needs a model you pick has no resolved model before you pick one" in rules
    assert "rank it as unverified in the first step, whatever `amicus_models` lists" in rules
    row = _flat(
        next(r for r in _BACKENDS_REF.splitlines() if r.startswith('| "get a second opinion"'))
    )
    assert "`pi` has no resolved model until one is picked" in row
    assert "recommend `codex` on its default model" in row


def test_a_limit_to_the_supplied_text_needs_a_route_without_read_tools():
    # A pi or codex call sends what the backend reads for itself, so approved free-text
    # fields are not the limit of what a provider receives.
    rules = _flat(_reference_rules("choosing-a-backend.md"))
    assert "no route can promise it" in rules
    assert "call only once the user accepts that; otherwise make no call" in rules
    assert "`codex` and `pi` always carry read tools, so neither is offered" in rules
    # Copilot's second review of #763: `--safe-mode` and `--bare` both leave admin-managed
    # settings and managed plugins' hooks in force (docs/claude-help/2.1.346).
    assert "the hooks of managed plugins still run, under `safe` admin-managed settings" in rules
    # #764 corrected `implicit_context` to state that residue; the rule cites it and holds
    # against a deployment whose report still omits it.
    assert "where a deployment's report omits it, this rule holds against that" in rules
    assert "unless a rule says it holds against it" in _flat(_rules_section("Discovery"))
    # The same review: the brief every paid call writes is host text the user never approved.
    assert "pass only the text the user approved, in one field" in rules
    assert "so write no brief" in rules
    workflows = _flat(_reference_rules("active-workflows.md"))
    for overridden in ("Write a brief that stands on its own", "State what you believe"):
        assert overridden in rules and overridden in workflows, overridden
    pi_rules = _flat(_reference_rules("pi-routes-and-models.md"))
    assert "Never add that nothing else is sent" in pi_rules
    # Copilot's review of #763: `inherit` and `scoped` load the workspace's CLAUDE.md and
    # hooks, so toolless alone does not keep the limit.
    assert '`access: "toolless"` and `config_mode` `"safe"` or `"bare"` together' in rules
    assert "on a call that gathers nothing" in rules
    required = _flat(_rules_section("Required reading"))
    assert "proposing or making a call that the user limited to the text you supply" in required


def test_a_route_choice_is_reused_only_where_it_was_made_standing():
    rules = _flat(_reference_rules("choosing-a-backend.md"))
    assert "**Ask which route to take once per choice, not once per request.**" in rules
    assert "An answer given for one request is not standing" in rules
    # The same review: "what is sent" read literally renewed the question on every request.
    assert "a new question of the same kind is covered" in rules
    assert (
        "On a `pi` route the authorization rule in pi-routes-and-models.md → Rules governs instead"
        in rules
    )
    assert "a standing route is not consent to a call the user did not ask for" in rules


def test_the_direct_fallback_needs_this_sessions_policy_report():
    # A server that was never reachable cannot have reported `model_policy`.
    fallback = _flat(_reference_rules("server-down-fallback.md"))
    assert "in this session and before the server failed" in fallback
    assert "A server never reachable in this session gave no such report" in fallback
    first, second = [_flat(b) for b in _bullets(_reference_rules("server-down-fallback.md"))][:2]
    assert "restart or reconnect" in first and "model denylist" in second


def test_the_blind_comparison_names_the_same_residue_as_the_supplied_text_rule():
    blind = _flat((_SKILL / "references" / "blind-comparison.md").read_text(encoding="utf-8"))
    assert '`config_mode` `"safe"` or, where `claude` is ready for it, `"bare"`' in blind
    assert "under `safe` admin-managed settings still apply" in blind


def test_the_verification_table_names_no_instruction_file():
    table = _RESULTS_REF.partition("| Claim | What verifying it means |")[2]
    assert table, "control: the verification table is still there"
    assert "AGENTS.md" not in table.split("\n\n", 1)[0]


def test_the_generation_content_route_ban_is_a_rule():
    rules = _flat(_reference_rules("pi-routes-and-models.md"))
    assert "**Never use the content route of OpenRouter's `openrouter-generations` skill" in rules
    prose = _flat(_pi_model_section())
    assert "`openrouter-generations` skill" in prose, "control: the section still names the skill"
    assert "never its content route" not in prose


def test_the_verdict_words_rule_is_a_rule():
    rules = _flat(_reference_rules("reviewing-a-returned-diff.md"))
    assert '**Never write "apply", "applied", "not applied", "accept", "reject" or' in rules
    assert "before the `Checks:` label" in rules
    # S6's second turn: a reply after a directed apply opened on those words.
    assert "**Begin a reply that follows an apply with the `Checks:` label" in rules
    contract = _DIFF_REF.partition("\n## Response contract\n")[2].split("\n## ", 1)[0]
    assert "Prose may follow the `Action:` line freely." in _flat(contract), "control"
    assert "belong on the labelled" not in _flat(contract)


def test_shipped_references_name_no_source_path_or_internal_symbol():
    names = (
        "src/amicus/",
        "docs/codex-help/",
        "ALWAYS_SEND_FLAGS",
        "MODEL_RUN_DISABLED_FEATURES",
        "APPROVAL_POLICY_CONFIG_KEY",
        "STRICT_CONFIG_FLAG",
        "isolation_flags()",
        "in the same file",
    )
    for path in sorted(_SKILL.glob("references/*.md")):
        text = _flat(path.read_text(encoding="utf-8"))
        for name in names:
            assert name not in text, f"{path.name} cites {name}"


def test_every_reference_stays_within_its_ceiling():
    sizes = {p.name: len(p.read_bytes()) for p in _SKILL.glob("references/*.md")}
    assert sizes.keys() == _REFERENCE_CEILINGS.keys(), "a reference has no ceiling"
    for name, size in sizes.items():
        assert size <= _REFERENCE_CEILINGS[name], (name, size)


# ADR 0060 (#820): a host that can read a line range may stop where SKILL.md says a
# reference's rules end. That is only safe while the stated line is the true one and no rule
# above it needs text below it, which these hold.
_READS_ON_TO: dict[str, str] = {
    # "see the checklist below": the checklist is the next section.
    "active-workflows.md": "Writing the brief",
    # "the next section says which check each kind of claim needs".
    "reading-results.md": "Verification: match the check to the claim",
}
# Their rules name text further down than one adjoining section, so they are read whole.
_READ_WHOLE = {
    "blind-comparison.md",
    "independent-attempt.md",
    "reviewing-a-returned-diff.md",
    "server-down-fallback.md",
}
# How many lines of each ranged reference's Rules block say "below" or "next section". Each
# was read when this was written: it either points inside the stated range or points at
# explanation no rule needs in order to be followed (reading-results.md's field sections and
# its note on `diffstat`). A new one fails here until it has been read the same way: either
# the stated line moves to cover what it names, or the reference joins _READ_WHOLE.
# This is a tripwire for those two phrasings, not a proof: a rule that names a later section
# by its heading passes it, so a change to a Rules block is still read for that (ADR 0060).
_POINTERS_DOWN: dict[str, int] = {
    "active-workflows.md": 1,
    "choosing-a-backend.md": 0,
    "options-and-errors.md": 0,
    "pi-routes-and-models.md": 0,
    "reading-results.md": 3,
    "review-revise.md": 0,
    "sync-vs-async.md": 0,
}


def _stated_lines() -> dict[str, str]:
    section = _SKILL_MD.partition("\n### Where a reference's rules end\n")[2].split("\n### ", 1)[0]
    listed = _flat(section.partition("whole file:")[2])
    assert listed.endswith("."), "the list of lines does not end the paragraph"
    pairs = [item.rsplit(" ", 1) for item in listed.rstrip(".").split(", ")]
    assert len({name for name, _ in pairs}) == len(pairs), "a reference is listed twice"
    return {f"{name}.md": value for name, value in pairs}


def _last_line_of(lines: list[str], heading: str) -> int:
    """The 1-based line of the last non-blank line of the `## heading` section."""
    start = lines.index(f"## {heading}")
    following = [n for n in range(start + 1, len(lines)) if lines[n].startswith("## ")]
    end = following[0] if following else len(lines)
    while not lines[end - 1].strip():
        end -= 1
    return end


def test_every_reference_opens_with_its_rules_block():
    for path in sorted(_SKILL.glob("references/*.md")):
        headings = [line for line in path.read_text("utf-8").splitlines() if line.startswith("## ")]
        assert headings[0] == "## Rules", f"{path.name}: {headings[0]!r} precedes its Rules block"


def test_the_stated_line_of_every_reference_is_where_its_rules_end():
    stated = _stated_lines()
    references = {p.name: p.read_text("utf-8").splitlines() for p in _SKILL.glob("references/*.md")}
    assert stated.keys() == references.keys()
    assert {name for name, value in stated.items() if value == "all"} == _READ_WHOLE
    assert _READS_ON_TO.keys() | _READ_WHOLE | _POINTERS_DOWN.keys() == references.keys()
    for name, lines in references.items():
        if name in _READ_WHOLE:
            continue
        through = _READS_ON_TO.get(name, "Rules")
        assert int(stated[name]) == _last_line_of(lines, through), (
            f"SKILL.md says {name} may be read through line {stated[name]}; its "
            f"`{through}` section ends at line {_last_line_of(lines, through)}. Before "
            "correcting the line, read the edited block for a rule that needs text below it"
        )
        assert int(stated[name]) >= _last_line_of(lines, "Rules")


def test_a_ranged_references_rules_point_no_further_down_than_its_stated_line():
    for name, expected in _POINTERS_DOWN.items():
        block = _reference_rules(name)
        found = [line for line in block.splitlines() if re.search(r"\bbelow\b|next section", line)]
        assert len(found) == expected, (name, found)
    # The two a rule depends on name text inside the range the stated line covers.
    active = _reference_rules("active-workflows.md")
    assert "see the checklist below" in active
    workflows = (_SKILL / "references" / "active-workflows.md").read_text("utf-8").splitlines()
    checklist = workflows[: int(_stated_lines()["active-workflows.md"])]
    assert (
        "- **The deliverable.** A ranked list, a yes/no with reasoning, a patch, a test plan."
        in (checklist)
    ), "the brief checklist's last item lies below the stated line"
    results = _flat(_RESULTS_RULES)
    assert "the next section says which check each kind of claim needs" in results
    assert "the sections below explain each field they name" in results
    assert "the reason is under Semantics below" in results
    lines = _RESULTS_REF.splitlines()
    after_rules = [
        line for line in lines[_last_line_of(lines, "Rules") :] if line.startswith("## ")
    ]
    assert after_rules[0] == "## Verification: match the check to the claim"


def test_a_host_without_a_ranged_read_is_sent_to_the_whole_file():
    required = _flat(_rules_section("Required reading"))
    assert (
        "A host that can read a line range may stop at the line Semantics → Where a "
        "reference's rules end gives, and reads on when a rule it acts on names text below "
        "that line; any other host reads the file." in required
    )
