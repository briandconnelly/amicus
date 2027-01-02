"""`scripts/probe_codex_instructions_visibility.py` (#837): its rulers, its reading of a
request and its report. No codex is run here; the script's own runs are a maintainer's
measurement, recorded under `docs/host-captures/codex/`."""

from __future__ import annotations

import http.client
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


def test_the_end_marker_looked_for_is_the_served_texts_last_line() -> None:
    served = "first line\n\nEND OF SOME SERVER INSTRUCTIONS"
    marker_only = {"input": [{"text": "x END OF SOME SERVER INSTRUCTIONS"}]}
    assert probe.first_facts(marker_only, served)["end_marker_anywhere"] is True
    rulers = {"input": [{"text": probe.END_MARKER}]}
    assert probe.first_facts(rulers, served)["end_marker_anywhere"] is False


def test_first_facts_keep_no_text_of_the_request() -> None:
    served = probe.instructions(1000)
    facts = probe.first_facts(_first_request(served[:247] + "..."), served)
    assert all(isinstance(value, (bool, int)) for value in facts.values())


def test_later_facts_find_a_text_outside_the_last_input_item() -> None:
    served = probe.instructions(400)
    answer = {"type": "custom_tool_call_output", "output": "Script completed"}
    in_tools = {"tools": [{"description": served}], "input": [answer]}
    assert probe.later_facts("presence", in_tools, served)["instructions_whole"] is True
    earlier = {"input": [{"additional_tools": [{"description": served}]}, answer]}
    assert probe.later_facts("presence", earlier, served)["instructions_whole"] is True
    nowhere = probe.later_facts("presence", {"input": [answer]}, served)
    assert nowhere["instructions_whole"] is False
    assert nowhere["answer_chars"] == len("custom_tool_call_output") + len("Script completed")
    assert probe.later_facts("presence", None, served)["answer_chars"] == 0


def test_later_facts_read_a_dump_off_the_answer() -> None:
    answer = {"output": f'[{{"name":"{probe.NAMESPACE}__t"}}] {probe.TRUNCATION_NOTE}'}
    facts = probe.later_facts("dump", {"input": [{"output": "earlier"}, answer]}, "served")
    assert facts["truncated_by_host"] is True
    assert facts["tools_listed"] is True
    assert facts["answer_chars"] == len(answer["output"])
    failed = probe.later_facts("dump", {"input": [{"output": "Script failed"}]}, "served")
    assert failed["tools_listed"] is False


def test_a_scripted_action_that_left_no_proof_did_not_work() -> None:
    by_name = {c.name: c for c in probe.cases("code", "classic")}
    direct = by_name["direct-code-mode"]
    assert probe.worked(direct, [{"tool_result": True, "instructions_whole": False}]) is True
    assert probe.worked(direct, [{"tool_result": False, "instructions_whole": False}]) is False
    lookup = by_name["lookup-classic"]
    assert probe.worked(lookup, [{"tool_description_whole": False}]) is False
    count, dump = probe.amicus_cases("code", "/opt/amicus-mcp", "served")
    assert probe.worked(count, [{"tools": None}]) is False
    assert probe.worked(count, [{"tools": 21}]) is True
    assert probe.worked(dump, [{"tools_listed": False}]) is False
    assert probe.worked(by_name["cut-ascii"], []) is True


def _request(url: str, method: str, target: str, body: bytes | None = None) -> int:
    connection = http.client.HTTPConnection(url.removeprefix("http://"), timeout=10)
    try:
        connection.request(method, target, body=body)
        response = connection.getresponse()
        response.read()
        return response.status
    finally:
        connection.close()


def test_the_fake_model_refuses_a_proxied_request_and_records_its_host() -> None:
    reduced: list[int] = []
    with probe.FakeModel([], lambda number, _body: reduced.append(number)) as model:
        proxied = "http://example.invalid/v1/responses"
        assert _request(model.url, "POST", proxied, b"{}") == 403
        assert _request(model.url, "GET", "http://other.invalid/x") == 403
        assert reduced == []
        assert _request(model.url, "GET", "/v1/models") == 404
        assert _request(model.url, "POST", "/v1/responses", b"{}") == 200
        assert reduced == [1]
        assert model.outbound == {"example.invalid", "other.invalid"}


def test_entry_facts_reduce_the_entry_answer() -> None:
    answer = "Script completed\nOutput:\n" + json.dumps([2, True, False, 6212, 6928])
    assert probe.later_facts("entry", {"input": [{"output": answer}]}, "served") == {
        "fields": 2,
        "only_name_and_description": True,
        "param_description_outside_description": False,
        "instructions_before_param_description": True,
    }
    absent = probe.entry_facts([json.dumps([3, False, True, -1, 40])])
    assert absent["instructions_before_param_description"] is False
    assert absent["param_description_outside_description"] is True
    assert probe.entry_facts(["Script failed"]) == {"fields": None}
    assert probe.entry_facts(["[not json"]) == {"fields": None}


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
    assert {c.name for c in todo} >= {
        "lookup-code-mode",
        "lookup-classic",
        "direct-code-mode",
        "entry-code-mode",
    }


def _ok(case: str, model: str, whole_at_lookup: bool | None, whole_first: bool = False) -> dict:
    first = {
        "namespace_line": True,
        "whole_copy_anywhere": whole_first,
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


def test_the_report_claims_no_absence_when_the_first_request_holds_a_whole_copy() -> None:
    lines = probe.describe(
        [_ok("cut-ascii", "code", None, whole_first=True), _ok("lookup-code-mode", "code", True)]
    )
    control = [line for line in lines if line.startswith("control")]
    assert control == [
        "control [code]: the first request holds a whole copy, so there is no absence to verify"
    ]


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
