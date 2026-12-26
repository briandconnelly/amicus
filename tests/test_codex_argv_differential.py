"""Differential: amicus's staged argv, prompts and developer turn == codex-in-claude's
(captured by scripts/capture_codex_differentials.py), temp paths, the one deliberate
host-neutral phrase, amicus's own `--disable goals` (#222, which the sibling predates), its
`--disable memories` and `web_search` pin (#805, likewise) and its `approval_policy` pin
(#650, likewise) aside."""

from __future__ import annotations

import tomllib

import pytest
from tests.support import codexfixtures as cf

from amicus.backends.codex import contract
from amicus.orchestration.prompts import (
    build_consult_prompt,
    build_delegate_prompt,
    build_review_prompt,
    framings,
)
from amicus.schemas import instructions as ins
from amicus.sdk.backend.protocol import RunRequest

SIBLING_HOST = "Claude Code"
# Features amicus disables that the captured sibling argv does not; each must appear exactly
# once, straight after the sibling's own disables, and is then compared away.
AMICUS_ONLY_DISABLED_FEATURES = ("goals", "memories", "memory_tool")


def _strip_amicus_only_disables(argv: list[str]) -> list[str]:
    out = list(argv)
    for feature in AMICUS_ONLY_DISABLED_FEATURES:
        pairs = [
            i
            for i in range(len(out) - 1)
            if out[i] == contract.DISABLE_FEATURE_FLAG and out[i + 1] == feature
        ]
        assert len(pairs) == 1, f"--disable {feature} must appear exactly once: {out}"
        i = pairs[0]
        # Each sits straight after the sibling's last disable, the earlier ones removed.
        assert out[i - 2 : i] == [contract.DISABLE_FEATURE_FLAG, contract.SLEEP_TOOL_FEATURE]
        del out[i : i + 2]
    return out


WEB_SEARCH_PIN = f'{contract.WEB_SEARCH_CONFIG_KEY}="{contract.WEB_SEARCH_PINNED_MODE}"'


def _strip_web_search_pin(argv: list[str]) -> list[str]:
    """Remove the amicus-only web search pin, which must appear once, as a `-c` here because
    the fixture's help declares no `--web-search`, straight after the approval pin."""
    out = list(argv)
    pairs = [i for i in range(len(out) - 1) if out[i] == "-c" and out[i + 1] == WEB_SEARCH_PIN]
    assert len(pairs) == 1, f"the web search pin must appear exactly once: {out}"
    i = pairs[0]
    assert out[i - 2 : i] == ["-c", APPROVAL_PIN], "the web search pin follows the approval pin"
    del out[i : i + 2]
    return out


APPROVAL_PIN = f"{contract.APPROVAL_POLICY_CONFIG_KEY}={contract.APPROVAL_POLICY_PINNED_VALUE}"


def _strip_approval_pin(argv: list[str]) -> list[str]:
    """Remove the amicus-only approval pin, which must appear once straight after the
    disables, and the `--strict-config` it alone brought: a run with no other `-c` override
    was not strict in the sibling."""
    out = list(argv)
    pairs = [i for i in range(len(out) - 1) if out[i] == "-c" and out[i + 1] == APPROVAL_PIN]
    assert len(pairs) == 1, f"the approval pin must appear exactly once: {out}"
    i = pairs[0]
    assert out[i - 2] == contract.DISABLE_FEATURE_FLAG, "the pin follows the disables"
    del out[i : i + 2]
    if "-c" not in out and "--config" not in out:
        out.remove(contract.STRICT_CONFIG_FLAG)
    return out


def _decode_di(argv: list[str]) -> tuple[list[str], str | None]:
    """Strip the developer_instructions token (compared separately) and return its value."""
    out: list[str] = []
    value = None
    skip = False
    for i, tok in enumerate(argv):
        if skip:
            skip = False
            continue
        if (
            tok == "-c"
            and i + 1 < len(argv)
            and argv[i + 1].startswith(f"{contract.DEVELOPER_INSTRUCTIONS_CONFIG_KEY}=")
        ):
            value = tomllib.loads(f"v = {argv[i + 1].partition('=')[2]}")["v"]
            skip = True
            continue
        out.append(tok)
    return out, value


# Captured cases amicus deliberately no longer stages. The sibling sent an explicit empty
# effort to codex, which every supported minor refuses at startup (`reasoning_effort must
# not be empty`); amicus refuses it before spawning anything (#803). The capture is kept.
REFUSED_BEFORE_STAGING = {"consult_empty_effort": "reasoning_effort is empty"}


@pytest.mark.parametrize("case", sorted(cf.FIXTURE["argv"]))
async def test_staged_argv_matches_the_sibling(pinned_codex_bin, monkeypatch, case):
    entry = cf.FIXTURE["argv"][case]
    req = entry["request"]
    if case in REFUSED_BEFORE_STAGING:
        assert req["reasoning_effort"] == "", "the capture is the empty-effort case"
        assert 'model_reasoning_effort=""' in entry["argv"]
        _, backend = cf.make_backend()
        request = RunRequest(
            kind=req["kind"], prompt="p", cwd="/repo", timeout_seconds=60, reasoning_effort=""
        )
        with pytest.raises(ValueError, match=REFUSED_BEFORE_STAGING[case]):
            async with backend.prepare(request):
                pass
        return
    environ = {}
    if req.get("extra_args"):
        environ["AMICUS_CODEX_EXTRA_ARGS"] = " ".join(req["extra_args"])
    _, backend = cf.make_backend(environ, flags=cf.NO_MODEL if entry["dropped"] else cf.ALL_FLAGS)
    request = RunRequest(
        kind=req["kind"],
        prompt="p",
        cwd="/repo",
        timeout_seconds=60,
        schema={"type": "object"} if req["schema"] else None,
        model=req.get("model"),
        reasoning_effort=req.get("reasoning_effort"),
        isolation=req.get("isolation"),
        instructions_append=req.get("developer_instructions"),
    )
    async with backend.prepare(request) as prepared:
        ours, our_di = _decode_di(
            _strip_approval_pin(
                _strip_web_search_pin(_strip_amicus_only_disables(cf.normalize_argv(prepared.argv)))
            )
        )
        assert list(prepared.dropped_flags) == entry["dropped"]
    theirs, their_di = _decode_di(entry["argv"])
    assert ours == theirs
    if their_di is not None:
        assert our_di == their_di.replace(SIBLING_HOST, "another coding agent")


def test_user_turn_framings_are_byte_identical_for_the_sibling_host():
    f = framings(SIBLING_HOST)
    p = cf.FIXTURE["prompts"]
    assert build_consult_prompt(f.consult, "Why?", "some context") == p["consult"]
    assert (
        build_review_prompt(f.review, "DIFF TEXT", "working_tree", "author intent") == p["review"]
    )
    assert build_delegate_prompt(f.delegate, "Do the thing.") == p["delegate"]


def test_developer_turn_differs_only_by_the_host_phrase():
    theirs = cf.FIXTURE["prompts"]["developer_instructions"]
    assert ins.compose("Focus on locking.") == theirs.replace(SIBLING_HOST, "another coding agent")
