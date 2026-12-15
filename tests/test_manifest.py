"""Guard: the manifest snapshot covers the full agent-visible surface, per profile."""

from __future__ import annotations

import dataclasses
import json
import re
import sys
import time
import types
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client
from tests.conftest import ENV_PREFIXES, NEVER_SPAWN_PI, spawned_server_env
from tests.support import fakeplugin
from tests.support.fingerprint_pins import REGEN_COMMAND, REGEN_STEPS, load_pins

import amicus.backends.claude as claude_pkg
import amicus.backends.codex as codex_pkg
import amicus.backends.pi as pi_pkg
from amicus import errors, manifest, server
from amicus.backends import IN_TREE
from amicus.schemas.codes import ERROR_CODES
from amicus.schemas.envelope import InvalidArgument, Meta
from amicus.schemas.fingerprint import FINGERPRINT_COVERS, FINGERPRINT_COVERS_DESC
from amicus.schemas.params import WORKSPACE_PREREQUISITE, WORKSPACELESS_TOOLS
from amicus.sdk.backend.protocol import ClassifiedFailure, RepairHint

FIXTURES = Path(__file__).parent / "fixtures"

# sha256 of each profile's canonical manifest JSON, committed in tests/fixtures/
# fingerprint_pins.json; regenerate per the failure message.
EXPECTED_MANIFEST_HASH: dict[str, str] = load_pins()["manifest_hash"]

_CACHING_SPEC_LIST_METHODS = (
    "tools/list",
    "resources/list",
    "resources/templates/list",
    "prompts/list",
)


def test_canonicalize():
    assert manifest._canonicalize({"_meta": {"fastmcp": {"tags": []}, "app": {"k": 1}}}) == {
        "_meta": {"app": {"k": 1}}
    }
    assert manifest._canonicalize({"_meta": {"fastmcp": {"tags": []}}}) == {}
    canon = manifest._canonicalize(
        {"enum": ["c", "a"], "required": ["z", "a"], "type": ["string", "null"]}
    )
    assert canon == {"enum": ["a", "c"], "required": ["a", "z"], "type": ["null", "string"]}
    src = {"anyOf": [{"type": "string"}, {"type": "null"}]}
    assert manifest._canonicalize(src)["anyOf"] == src["anyOf"]


async def test_build_manifest_covers_full_surface():
    m = await manifest.build_manifest(manifest.app_for_profile("all"))
    assert {t["name"] for t in m["tools"]} == set(m["capabilities"]["active_tools"]) | set(
        m["capabilities"]["free_tools"]
    ) | set(m["capabilities"]["job_tools"])
    assert len(m["tools"]) == 20
    for section in (
        "resources",
        "resource_templates",
        "initialize",
        "discover",
        "error_envelope",
        "result_meta",
        "params",
        "capabilities",
        "repair_rules",
    ):
        assert m[section], section
    assert m["prompts"] == []


async def test_fingerprint_covers_accounts_for_every_section():
    section_tokens = {
        "tools": {
            "tool_names",
            "tool_input_schemas",
            "tool_output_schemas",
            "tool_descriptions",
            "tool_annotations",
            "tool_lifecycle_meta",
            "error_codes",
            "value_enums",
        },
        "resources": {"resource_metadata"},
        "resource_templates": {"resource_templates"},
        "prompts": {"prompts"},
        "initialize": {"initialize_response"},
        "discover": {"discover_response"},
        "modern_result_envelopes": {"modern_result_envelopes"},
        "error_envelope": {"error_envelope_schema"},
        "result_meta": {"result_meta_schema"},
        "params": {"parameter_contracts"},
        # The instructions text again, as the resource a cut-off client reads it from.
        "instructions_resource": {"initialize_response"},
        "capabilities": {
            "capabilities_payload",
            "capability_guarantees",
            "capabilities_result_schema",
        },
        "repair_rules": {"repair_rules"},
    }
    m = await manifest.build_manifest(manifest.app_for_profile("all"))
    assert set(section_tokens) == set(m)
    assert set().union(*section_tokens.values()) == set(FINGERPRINT_COVERS)


async def test_manifest_drops_exactly_the_declared_capability_fields():
    app = manifest.app_for_profile("all")
    m = await manifest.build_manifest(app)
    async with Client(app) as c:
        live = (await c.call_tool("amicus_capabilities", {"detail": "full"})).structured_content
    dropped = set(live) - set(m["capabilities"])
    assert dropped == manifest.RELEASE_VARIABLE_EXCLUDE | manifest.SELF_REFERENTIAL_EXCLUDE
    assert set(live) >= manifest.RELEASE_VARIABLE_EXCLUDE | manifest.SELF_REFERENTIAL_EXCLUDE


def test_release_variable_exclusions_are_disclosed():
    clause = re.search(
        r"Release identity is excluded: (.+?) change every release", FINGERPRINT_COVERS_DESC
    )
    assert clause
    disclosed = {n.strip() for n in clause.group(1).split(",")}
    assert disclosed == manifest.RELEASE_VARIABLE_EXCLUDE | {"serverInfo.version"}
    assert "surface_digest" in FINGERPRINT_COVERS_DESC


async def test_static_resource_bodies_are_parsed():
    m = await manifest.build_manifest(manifest.app_for_profile("all"))
    for section in ("error_envelope", "result_meta", "params"):
        parsed = [b["text"] for b in m[section] if isinstance(b.get("text"), dict)]
        assert parsed, section
    assert any("backend" in b.get("properties", {}) for b in [x["text"] for x in m["result_meta"]])


async def test_initialize_and_discover_are_captured_without_versions():
    m = await manifest.build_manifest(manifest.app_for_profile("all"))
    assert m["initialize"]["serverInfo"]["name"] == "amicus"
    assert "version" not in m["initialize"]["serverInfo"]
    assert m["discover"]["supportedVersions"] == ["2026-07-28"]
    assert "version" not in m["discover"]["_meta"]["io.modelcontextprotocol/serverInfo"]
    # Equal since ADR 0018: the two eras derive `listChanged` from different inputs and
    # `_filter_capabilities` forces both to the honest `false`. Transport parity against the
    # real stdio wire is asserted in `tests/test_cache_hints.py`, which is where the
    # in-memory manifest could otherwise pin a value no client receives.
    assert m["initialize"]["capabilities"] == m["discover"]["capabilities"]


async def test_modern_result_envelopes_are_pinned_at_the_declared_cache_policy():
    """The list methods carry the catalog TTL; `resources/read` is unhinted as a method and
    the three static reads carry the TTL per URI (ADR 0018, ADR 0041); the manifest pins the
    emitted values so a framework change is reviewed, not silent."""
    m = await manifest.build_manifest(manifest.app_for_profile("all"))
    env = m["modern_result_envelopes"]
    assert set(env) == set(_CACHING_SPEC_LIST_METHODS) | {"resources/read", "tools/call"}
    cached = {
        "resultType": "complete",
        "ttlMs": server.CATALOG_CACHE_TTL_MS,
        "cacheScope": server.CATALOG_CACHE_SCOPE,
    }
    for method in _CACHING_SPEC_LIST_METHODS:
        assert method in server.CACHED_CATALOG_METHODS, method
        assert env[method] == cached, method
    assert "resources/read" in server.UNCACHED_CACHEABLE_METHODS
    assert set(env["resources/read"]) == set(manifest.STATIC_RESOURCE_URIS)
    assert set(manifest.STATIC_RESOURCE_URIS) == server.STATIC_READ_TTL_URIS
    for uri, fields in env["resources/read"].items():
        assert fields == cached, uri
    assert env["tools/call"]["resultType"] == "complete"
    listed = {r["uri"] for r in m["resources"]}
    assert listed == set(manifest.STATIC_RESOURCE_URIS) | set(manifest.DYNAMIC_RESOURCE_URIS)


async def test_list_items_are_era_neutral():
    app = manifest.app_for_profile("all")
    async with Client(app, mode="legacy") as legacy, Client(app) as modern:
        for lister in ("list_tools", "list_resources", "list_resource_templates"):
            a = [manifest._canonicalize(manifest._dump(x)) for x in await getattr(legacy, lister)()]
            b = [manifest._canonicalize(manifest._dump(x)) for x in await getattr(modern, lister)()]
            assert a == b, lister
        assert await modern.list_tools()


@pytest.mark.parametrize("profile", sorted(manifest.PROFILES))
async def test_manifest_matches_golden(profile):
    app = manifest.app_for_profile(profile)
    current = manifest.manifest_json(await manifest.build_manifest(app))
    fixture = FIXTURES / f"manifest_snapshot.{profile}.json"
    assert fixture.exists(), (
        f"no snapshot for profile {profile!r}: `{REGEN_COMMAND}` writes every profile's "
        "snapshot; commit them in their own commit"
    )
    assert current == fixture.read_text(encoding="utf-8"), (
        f"agent-visible surface changed for {profile!r}: {REGEN_STEPS}."
    )
    assert await manifest.manifest_hash(app) == EXPECTED_MANIFEST_HASH[profile], (
        f"manifest hash for {profile!r} disagrees with tests/fixtures/fingerprint_pins.json: "
        f"{REGEN_STEPS}."
    )


async def test_profiles_differ_where_annotations_differ():
    a = await manifest.build_manifest(manifest.app_for_profile("codex"))
    b = await manifest.build_manifest(manifest.app_for_profile("claude"))
    consult_a = next(t for t in a["tools"] if t["name"] == "amicus_consult")
    consult_b = next(t for t in b["tools"] if t["name"] == "amicus_consult")
    assert consult_a["annotations"]["destructiveHint"] is False
    assert consult_b["annotations"]["destructiveHint"] is True


async def test_codex_pi_profile_is_destructive():
    """pi has no sandbox, so a profile that enables it is destructive (#426)."""
    m = await manifest.build_manifest(manifest.app_for_profile("codex-pi"))
    consult = next(t for t in m["tools"] if t["name"] == "amicus_consult")
    assert consult["annotations"]["destructiveHint"] is True


def _in_tree_plugins() -> dict[str, Any]:
    return {
        "codex": codex_pkg.plugin({}),
        "claude": claude_pkg.plugin({}),
        "pi": pi_pkg.plugin({"AMICUS_PI_BIN": NEVER_SPAWN_PI}),
    }


def test_repair_rules_pin_every_code_for_every_in_tree_backend():
    """Issue #252: the section names the plugin-less table and one table per in-tree
    backend, each covering the whole catalog, whichever profile is built."""
    rules = manifest.repair_rules()
    assert set(rules) == {"default", manifest.CONTEXTUAL_RULES_KEY} | set(IN_TREE)
    assert set(_in_tree_plugins()) == set(IN_TREE)
    rules.pop(manifest.CONTEXTUAL_RULES_KEY)
    for table in rules.values():
        assert set(table) >= set(ERROR_CODES)
        for entry in table.values():
            assert set(entry) == {"temporary", "repair"}


def test_repair_contract_is_what_make_error_renders():
    """The pin is only worth its name if it equals the envelope an agent receives: every
    code, with and without each in-tree plugin, against `make_error` with no override.
    Controls: the loop reaches a repair-less code and a lookup-completed argument, so the
    two transformations `repair_contract` restates were both exercised."""
    seen_no_repair = seen_arguments = False
    for plugin in (None, *_in_tree_plugins().values()):
        for code, entry in errors.repair_contract(plugin).items():
            extra = (
                {"invalid_arguments": [InvalidArgument(field="x", reason="r")]}
                if code == "invalid_arguments"
                else {}
            )
            info = errors.make_error(code, "m", plugin=plugin, **extra)
            rendered = (
                None
                if info.repair is None
                else {
                    "next_step": info.repair.next_step,
                    "tool": info.repair.tool,
                    "arguments": info.repair.arguments,
                }
            )
            assert entry == {"temporary": info.temporary, "repair": rendered}, (plugin, code)
            seen_no_repair |= rendered is None
            seen_arguments |= bool(rendered and rendered["arguments"])
    assert seen_no_repair and seen_arguments


def _rules_in_fixture(profile: str) -> dict[str, Any]:
    return json.loads((FIXTURES / f"manifest_snapshot.{profile}.json").read_text())["repair_rules"]


@pytest.mark.parametrize("profile", sorted(manifest.PROFILES))
async def test_flipping_one_codes_temporary_fails_the_golden(monkeypatch, profile):
    """Mutation control for #252: commit 1149fd6 flipped `timeout`'s `temporary` and no
    snapshot moved. A flip in the shared table must now move every table in the section;
    positive control first, so a mismatch cannot be blamed on a stale fixture."""
    assert _rules_in_fixture(profile) == manifest.repair_rules()
    rule = errors._LOCAL_RULES["answer_unavailable"]
    monkeypatch.setitem(
        errors._LOCAL_RULES,
        "answer_unavailable",
        dataclasses.replace(rule, temporary=not rule.temporary),
    )
    mutated = await manifest.build_manifest(manifest.app_for_profile(profile))
    fixture = (FIXTURES / f"manifest_snapshot.{profile}.json").read_text(encoding="utf-8")
    assert manifest.manifest_json(mutated) != fixture
    for backend_id, table in mutated["repair_rules"].items():
        if backend_id == manifest.CONTEXTUAL_RULES_KEY:
            continue
        assert table["answer_unavailable"]["temporary"] is not rule.temporary, backend_id


def test_a_plugin_only_flip_moves_only_that_backend(monkeypatch):
    """The per-plugin tables are read from what the factory passes, not the shared table:
    flipping codex's own `user_config_rejected` moves the codex table and no other."""
    before = manifest.repair_rules()
    rule = codex_pkg.LOCAL_CODES["user_config_rejected"]
    monkeypatch.setitem(
        codex_pkg.LOCAL_CODES,
        "user_config_rejected",
        dataclasses.replace(rule, temporary=not rule.temporary),
    )
    after = manifest.repair_rules()
    assert {k for k in before if before[k] != after[k]} == {"codex"}


def test_repair_prose_is_deliberately_outside_the_pin(monkeypatch):
    """ADR 0044 leaves `alternative` out: rewording a repair moves no fingerprint. The
    control is that the same mutation route does move the pin for a machine field."""
    before = manifest.repair_rules()
    rule = errors._LOCAL_RULES["answer_unavailable"]
    monkeypatch.setitem(
        errors._LOCAL_RULES,
        "answer_unavailable",
        dataclasses.replace(rule, alternative=rule.alternative + " Reworded."),
    )
    assert manifest.repair_rules() == before
    monkeypatch.setitem(
        errors._LOCAL_RULES,
        "answer_unavailable",
        dataclasses.replace(rule, next_step="inspect_and_retry"),
    )
    assert manifest.repair_rules() != before


def test_the_contextual_policy_is_pinned_and_states_what_render_does():
    """#444: the per-call self-repair rule is in the pinned section, and it states what the
    renderers do. The step it names triggers a repair naming the failing tool, from the
    table and from a backend's own hint; another step does not; a code it exempts carries no
    repair at all; and only a call that names the failing tool beside them keeps arguments."""
    policy = manifest.repair_rules()[manifest.CONTEXTUAL_RULES_KEY]["self_repair"]
    assert policy == {
        "when_next_step": "correct_arguments",
        "tool": "the_failing_tool",
        "arguments": "only_a_unique_echo_safe_corrected_call",
        "no_repair_codes": sorted(errors.NO_CORRECTIVE_CALL),
    }
    step = policy["when_next_step"]
    plugin = fakeplugin.make_plugin("codex")
    for code in sorted(ERROR_CODES):
        rule = errors.repair_table(plugin)[code]
        extra = (
            {"invalid_arguments": [InvalidArgument(field="x", reason="r")]}
            if code == "invalid_arguments"
            else {}
        )
        info = errors.make_error(code, "m", plugin=plugin, failing_tool="probe_tool", **extra)
        if code in policy["no_repair_codes"]:
            assert info.repair is None, code
        elif rule.next_step == step:
            assert (info.repair.tool, info.repair.arguments) == ("probe_tool", None), code
        else:
            assert info.repair is None or info.repair.tool != "probe_tool", code
    hinted = errors.render_failure(
        plugin,
        ClassifiedFailure(
            code="invalid_arguments",
            detail="d",
            repair=RepairHint(next_step=step, tool="amicus_models", arguments={"backend": "codex"}),
        ),
        Meta(),
        tool="probe_tool",
    )["error"]["repair"]
    assert hinted["tool"] == "probe_tool" and "arguments" not in hinted
    kept = errors.make_error(
        "invalid_arguments",
        "m",
        invalid_arguments=[InvalidArgument(field="x", reason="r")],
        repair_tool="probe_tool",
        repair_arguments={"mode": "ok"},
        failing_tool="probe_tool",
    )
    assert kept.repair is not None and kept.repair.arguments == {"mode": "ok"}


def test_render_returns_canonical_json():
    out = manifest.render("all")
    assert out.startswith("{") and out.endswith("\n")


def test_result_body_is_the_exact_line_text_or_an_error():
    line = '{"jsonrpc":"2.0","id":2,"result":{"b":1,"a":[1, 2],"é":"\\u00e9"}}\n'
    assert manifest._result_body(line, 2) == '{"b":1,"a":[1, 2],"é":"\\u00e9"}'
    with pytest.raises(ValueError, match="id 3"):
        manifest._result_body(line, 3)  # another request's response
    with pytest.raises(ValueError, match="id 2"):
        manifest._result_body("", 2)  # the server died: EOF
    with pytest.raises(ValueError, match="id 2"):
        manifest._result_body('{"jsonrpc":"2.0","id":2,"error":{"code":-32600}}\n', 2)


def test_measurement_env_strips_every_namespace_the_server_reads(monkeypatch):
    """The CLI's default subprocess environment: `AMICUS_` and each retired sibling
    namespace are stripped, so the profile decides the configuration and an exported
    retired name is neither opened (it no longer can be, #176) nor reported as stale by
    the measurement. Positive control: the unrelated variable survives, so an over-eager
    filter would fail here too."""
    monkeypatch.setenv("CODEX_IN_CLAUDE_LOG_FILE", "/nonexistent/amicus-test-leak.log")
    monkeypatch.setenv("MOONBRIDGE_LOG_FILE", "/nonexistent/amicus-test-leak.log")
    monkeypatch.setenv("CLAUDE_IN_CODEX_TIMEOUT_SECONDS", "1")
    monkeypatch.setenv("AMICUS_ALLOW_CWD_WORKSPACE", "1")
    monkeypatch.setenv("AMICUS_TEST_UNRELATED_KEEP", "yes")
    monkeypatch.setenv("UNRELATED_KEEP", "yes")
    env = manifest.measurement_env()
    assert not any(k.startswith(ENV_PREFIXES) for k in env), sorted(
        k for k in env if k.startswith(ENV_PREFIXES)
    )
    assert env["UNRELATED_KEEP"] == "yes"
    assert manifest.config.ENV_PREFIXES == ENV_PREFIXES


async def test_tools_list_wire_is_the_handshake_era_stdio_body():
    """The instrument is a real stdio subprocess, read at the era both captured hosts
    negotiate, and its text is the catalog: every tool record equals the in-memory
    manifest's (canonicalized both sides), so a byte or token count over it is a count
    of what those hosts receive (issue #41)."""
    text = manifest.tools_list_wire("all", env=spawned_server_env())
    body = json.loads(text)
    # Handshake era: the plain result. No cache envelope, no serverInfo `_meta`.
    assert set(body) == {"tools"}, sorted(body)
    assert ": " not in text[:200] and ", " not in text[:200], "not compact"
    wire_tools = {t["name"]: manifest._canonicalize(t) for t in body["tools"]}
    in_memory = await manifest.build_manifest(manifest.app_for_profile("all"))
    assert wire_tools == {t["name"]: t for t in in_memory["tools"]}
    assert manifest.tools_list_bytes("all", env=spawned_server_env()) == len(text.encode("utf-8"))


async def test_tools_list_bytes_discriminates_one_byte_per_active_tool():
    """Control: the instrument can see a change, and sees exactly its size. The claude
    and codex profiles differ only in `destructiveHint` on the active tools (`true`
    against `false`: one byte each), so the two counts differ by the active-tool count."""
    env = spawned_server_env()
    active = (await manifest.build_manifest(manifest.app_for_profile("all")))["capabilities"][
        "active_tools"
    ]
    assert len(active) == 8
    difference = manifest.tools_list_bytes("codex", env=env) - manifest.tools_list_bytes(
        "claude", env=env
    )
    assert difference == len(active)


def test_tools_list_wire_bounds_a_stalled_server(monkeypatch):
    """A child that starts but never answers must not hang the CLI or the gate: each
    response read has a deadline, the error names the phase, and the child is gone."""
    monkeypatch.setattr(
        manifest, "_SERVER_ARGV", (sys.executable, "-c", "import time; time.sleep(60)")
    )
    started = time.monotonic()
    with pytest.raises(TimeoutError, match=r"no initialize response within 0\.5s"):
        manifest.tools_list_wire("all", env=spawned_server_env(), timeout=0.5)
    assert time.monotonic() - started < 15


def test_tokens_without_measure_is_refused():
    """`--tokens` qualifies the measurement; alone it would render the manifest and exit 0,
    which would look like a measurement that produced no counts."""
    with pytest.raises(SystemExit) as excinfo:
        manifest.main(["--tokens"])
    assert excinfo.value.code == 2


class _FakeEncoding:
    def __init__(self, name: str) -> None:
        self.name = name

    def encode(self, text: str) -> list[int]:
        # Deterministic and encoding-dependent, so the test can tell the two apart.
        n = len(text) // (2 if self.name == "o200k_base" else 3)
        return list(range(n))


def test_token_counts_uses_each_reference_encoding(monkeypatch):
    """The plumbing, with tiktoken faked: the real encodings need the network on first
    use, which the gate must never depend on. `--tokens` output is recorded by hand."""
    fake = types.SimpleNamespace(get_encoding=_FakeEncoding)
    monkeypatch.setitem(sys.modules, "tiktoken", fake)
    text = "x" * 60
    assert manifest.token_counts(text) == {"o200k_base": 30, "cl100k_base": 20}
    assert list(manifest.token_counts(text)) == list(manifest.TOKEN_ENCODINGS)


def test_token_counts_refuses_rather_than_omits(monkeypatch):
    """No partial or silent result: a missing tiktoken, or an encoding that cannot be
    loaded, is a non-zero exit that names the remedy."""
    monkeypatch.setitem(sys.modules, "tiktoken", None)  # makes `import tiktoken` fail
    with pytest.raises(SystemExit, match="uv sync --group measure"):
        manifest.token_counts("x")

    def refuse(name: str) -> _FakeEncoding:
        raise OSError("offline")

    monkeypatch.setitem(sys.modules, "tiktoken", types.SimpleNamespace(get_encoding=refuse))
    with pytest.raises(SystemExit, match=r"o200k_base.*OSError.*TIKTOKEN_CACHE_DIR"):
        manifest.token_counts("x")


def _minimal_args(schema: dict) -> dict:
    """One accepted value for each required property, from the schema itself."""
    args = {}
    for field in schema.get("required", ()):
        prop = schema["properties"][field]
        enum = prop.get("enum")
        args[field] = enum[0] if enum else "x"
    return args


async def test_the_workspace_prerequisite_is_bound_to_the_schemas(tmp_path):
    """Issue #40: both published surfaces told a sessionless client to pass
    workspace_root on EVERY call, while three tools declare none and reject one
    (every inputSchema is additionalProperties: false), so the agent that followed
    the prerequisite failed its first call.

    What this pins is the tool set, not the prose: WORKSPACELESS_TOOLS must be
    exactly the tools whose schema omits the parameter, each must really reject
    one, and every surface stating the prerequisite must carry the single shared
    sentence rendered from that tuple. One sentence is then the only thing a
    reviewer has to read, and it cannot disagree with the schemas or with itself."""
    app = manifest.app_for_profile("all")
    m = await manifest.build_manifest(app)
    takes = {t["name"] for t in m["tools"] if "workspace_root" in t["inputSchema"]["properties"]}
    exempt = {t["name"] for t in m["tools"]} - takes
    assert exempt and takes, "schema probe found nothing to distinguish; the claims are vacuous"
    assert set(WORKSPACELESS_TOOLS) == exempt

    schemas = {t["name"]: t["inputSchema"] for t in m["tools"]}
    async with Client(app) as c:
        for name in sorted(exempt):
            # Every other required argument supplied, so the ONLY thing left to reject is
            # workspace_root: a bare call to amicus_models errors on its missing `backend`
            # and would pass this probe even if unknown arguments started being accepted.
            args = _minimal_args(schemas[name]) | {"workspace_root": str(tmp_path)}
            res = await c.call_tool(name, args, raise_on_error=False)
            err = (res.structured_content or {}).get("error", {})
            assert err.get("code") == "invalid_arguments", (name, err)
            assert err.get("details", {}).get("field") == "workspace_root", (name, err)
        # Positive control on the same instrument: a tool that DOES declare the parameter
        # accepts it, so the assertions above report the exemption, not a broken probe.
        control = await c.call_tool(
            "amicus_job_list", {"workspace_root": str(tmp_path)}, raise_on_error=False
        )
        assert not control.is_error, control.structured_content

    # Named by token, not substring: a future amicus_models_v2 that takes a workspace
    # must not satisfy the exemption by containing amicus_models.
    named = set(re.findall(r"amicus_[a-z_]+", WORKSPACE_PREREQUISITE))
    assert named == exempt

    surfaces = {
        "instructions": m["initialize"]["instructions"],
        "prerequisites": " ".join(m["capabilities"]["prerequisites"]),
    }
    stated = WORKSPACE_PREREQUISITE.rstrip(".")
    for where, text in surfaces.items():
        assert WORKSPACE_PREREQUISITE in text, where
        # and nowhere else on that surface, so no second sentence can contradict it. A
        # sentence ends at a period before any whitespace, a newline included: the
        # instructions are a list (#49), and a ". " split would weld a rule to its neighbour.
        sentences = (s.strip().removeprefix("- ") for s in re.split(r"(?<=\.)\s+", text))
        stray = [s.rstrip(".") for s in sentences if "workspace_root" in s]
        assert stray == [stated], (where, stray)
