"""`scripts/probe_codex_instructions_visibility.py` (#837): its rulers, its reading of a
request and its report. No codex is run here; the script's own runs are a maintainer's
measurement, recorded under `docs/host-captures/codex/`."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

_SCRIPT = Path(__file__).parent.parent / "scripts" / "probe_codex_instructions_visibility.py"
_spec = importlib.util.spec_from_file_location("probe_codex_instructions_visibility", _SCRIPT)
assert _spec is not None and _spec.loader is not None
probe = importlib.util.module_from_spec(_spec)
sys.modules["probe_codex_instructions_visibility"] = probe
_spec.loader.exec_module(probe)


def _first_request(description: str | None) -> dict:
    line = f"- {probe.NAMESPACE}" + ("" if description is None else f": {description}")
    text = f"<tools>\nDeferred tool namespaces:\n- goals: Tools.\n{line}\n</tools>"
    return {"input": [{"type": "message", "content": [{"type": "input_text", "text": text}]}]}


def test_ruler_spells_its_own_offsets() -> None:
    text = probe.ruler(1000)
    assert len(text) == 1000
    assert not any(c.isspace() for c in text)
    assert text[244:248] == "0244"
    assert probe.ruler(10, "D").startswith("D")
    assert len(probe.ruler(10, "D")) == 10


def test_instructions_variants_keep_their_length() -> None:
    plain = probe.instructions(300)
    assert plain.endswith(f"\n\n{probe.END_MARKER}")
    assert plain.index("\n") == 300
    assert probe.instructions(300, newline_at=100).index("\n") == 100
    multibyte = probe.instructions(300, multibyte=100)
    assert len(multibyte) == len(plain)
    assert len(multibyte.encode()) == len(plain.encode()) + 100


def test_namespace_description_reads_the_servers_line() -> None:
    assert probe.namespace_description(_first_request("abc...")) == "abc..."
    assert probe.namespace_description(_first_request(None)) == ""
    assert probe.namespace_description({"input": []}) is None


def test_first_facts_measure_a_cut_and_a_whole_first_line() -> None:
    served = probe.instructions(1000)
    cut = probe.first_facts(_first_request(served[:247] + "..."), served)
    assert cut["shown_chars"] == 250
    assert cut["kept_chars"] == 247
    assert cut["ellipsis"] is True
    assert cut["kept_is_prefix"] is True
    assert cut["whole_copy_anywhere"] is False
    short = probe.instructions(250)
    whole = probe.first_facts(_first_request(short.split("\n", 1)[0]), short)
    assert whole["shown_chars"] == 250
    assert whole["ellipsis"] is False
    absent = probe.first_facts({"input": []}, served)
    assert absent["namespace_line"] is False
    assert "shown_chars" not in absent


def test_a_whole_copy_is_found_plain_and_json_escaped() -> None:
    served = probe.instructions(400)
    assert probe.presence({"description": served}, served)["instructions_whole"] is True
    printed = json.dumps([{"description": f"tool text\n\n{served}"}])
    assert "\n" not in printed
    assert probe.presence({"output": printed}, served)["instructions_whole"] is True
    assert probe.presence({"output": served[:-1]}, served)["instructions_whole"] is False


def test_count_facts_reduce_the_counting_answer() -> None:
    answer = "Script completed\nOutput:\n" + json.dumps([[5000, True], [7000, True], [90, False]])
    facts = probe.count_facts([answer], "x" * 4217)
    assert facts == {
        "tools": 3,
        "with_whole_instructions": 2,
        "description_chars_total": 12090,
        "description_chars_max": 7000,
        "instructions_chars": 4217,
    }
    assert probe.count_facts(["no array here"], "x") == {"tools": None}


def test_config_registers_the_ruler_server_or_a_real_one(tmp_path: Path) -> None:
    case = probe.Case("c", "some-model", length=300, newline_at=100, multibyte=5)
    text = probe.config_toml(case, "http://127.0.0.1:1", tmp_path / "catalog.json")
    assert f"[mcp_servers.{probe.SERVER_NAME}]" in text
    assert '"--serve", "--length", "300", "--newline-at", "100", "--multibyte", "5"' in text
    assert 'base_url = "http://127.0.0.1:1/v1"' in text
    real = probe.amicus_cases("some-model", "/opt/amicus-mcp", "served text")[0]
    text = probe.config_toml(real, "http://127.0.0.1:1", tmp_path / "catalog.json")
    assert 'command = "/opt/amicus-mcp"' in text
    assert 'args = ["--no-serve-skill"]' in text
    assert real.served == "served text"


def test_every_default_case_expects_its_scripted_turns() -> None:
    todo = probe.cases("code", "classic")
    assert {c.model for c in todo} == {"code", "classic"}
    assert all(c.expected_requests == len(c.script) + 1 for c in todo)
    assert {c.name for c in todo} >= {"lookup-code-mode", "lookup-classic", "direct-code-mode"}


def _ok(case: str, model: str, whole_at_lookup: bool | None) -> dict:
    first = {
        "namespace_line": True,
        "whole_copy_anywhere": False,
        "shown_chars": 250,
        "shown_bytes": 250,
        "kept_chars": 247,
        "ellipsis": True,
        "kept_is_prefix": True,
    }
    after = [] if whole_at_lookup is None else [{"instructions_whole": whole_at_lookup}]
    return {
        "case": case,
        "model": model,
        "status": "ok",
        "served_chars": 4427,
        "first": first,
        "after": after,
    }


def test_the_report_says_when_the_negative_is_unverified() -> None:
    verified = probe.describe(
        [_ok("cut-ascii", "code", None), _ok("lookup-code-mode", "code", True)]
    )
    assert any("is a measurement" in line for line in verified)
    unverified = probe.describe(
        [_ok("cut-ascii", "code", None), _ok("lookup-code-mode", "code", False)]
    )
    assert any("UNVERIFIED" in line for line in unverified)
    missing = probe.describe([_ok("cut-ascii", "code", None)])
    assert any("UNVERIFIED" in line for line in missing)


def test_the_report_names_a_run_that_did_not_reach_its_stage() -> None:
    lines = probe.describe(
        [
            {
                "case": "lookup-classic",
                "model": "classic",
                "status": "incomplete",
                "requests": 1,
                "expected_requests": 2,
                "exit_code": 1,
                "first": {"namespace_line": False},
            }
        ]
    )
    assert lines == [
        "lookup-classic [classic] incomplete: 1 of 2 requests, exit 1, namespace line=False"
    ]
