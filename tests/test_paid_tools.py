"""The eight paid tools: schemas from the matrix, pre-spend validation, forced errors."""

from __future__ import annotations

import pytest
from fastmcp import Client
from jsonschema import Draft202012Validator
from tests.support import fakeplugin

from amicus import config, server, tools
from amicus.registry import BackendRegistry, UnavailableBackend
from amicus.schemas import params
from amicus.tools import _resolve, discovery

VALID = {
    "amicus_consult": {"backend": "codex", "question": "q"},
    "amicus_consult_async": {"backend": "codex", "question": "q"},
    "amicus_review_changes": {"backend": "codex"},
    "amicus_review_changes_async": {"backend": "codex"},
    "amicus_adversarial_review": {"backend": "claude", "target": "t"},
    "amicus_adversarial_review_async": {"backend": "claude", "target": "t"},
    "amicus_delegate": {"backend": "codex", "task": "t"},
    "amicus_delegate_async": {"backend": "codex", "task": "t"},
}


def _app(env: dict | None = None, registry: BackendRegistry | None = None):
    # None -> create_app's own BackendRegistry.load(settings.enabled_backends), which
    # tries to import the not-yet-shipped in-tree backend packages. The codex package exists
    # but its plugin factory lands in Task 6, so the registry records it as load_failed;
    # claude loads since M4 and pi since M9. This is the realistic
    # intermediate state this milestone is in.
    return server.create_app(config.settings(env or {}), registry)


def _no_backends_registry() -> BackendRegistry:
    # codex shipped its plugin factory in M1 (Task 6), so the real load path now loads it
    # for real; an explicit no-plugins registry keeps this test proving the
    # backend_unavailable envelope rather than exercising the real codex plugin's own path.
    return BackendRegistry(
        {},
        {
            "codex": UnavailableBackend("codex", "import_failed", "x"),
            "claude": UnavailableBackend("claude", "import_failed", "x"),
        },
    )


def _fake_registry() -> BackendRegistry:
    return BackendRegistry(
        {
            "codex": fakeplugin.make_plugin("codex", features=frozenset({"delegate"})),
            "claude": fakeplugin.make_plugin("claude", features=frozenset({"adversarial_review"})),
        },
        {},
    )


async def _tools(app):
    async with Client(app) as c:
        return {t.name: t for t in await c.list_tools()}


async def test_eight_paid_tools_exist_with_matrix_params_and_closed_schemas():
    by_name = await _tools(_app())
    assert set(params.TOOL_VERB) <= set(by_name)
    for name in params.TOOL_VERB:
        schema = by_name[name].input_schema
        assert set(schema["properties"]) == params.expected_params(name), name
        assert set(schema.get("required", [])) == params.expected_required(name), name
        assert schema["additionalProperties"] is False
        assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
        assert by_name[name].output_schema is not None
        desc = by_name[name].description or ""
        assert desc.startswith(_resolve.PAID_MARKER), name


async def test_backend_enums_are_per_verb_and_match_tool_details():
    """#246 (ADR 0040): a tool's `backend` enum is exactly the set the verb accepts, and it
    equals the `backends` its amicus_capabilities row publishes."""
    by_name = await _tools(_app())
    expected = {
        "amicus_consult": ["codex", "claude", "pi"],
        "amicus_consult_async": ["codex", "claude", "pi"],
        "amicus_review_changes": ["codex", "claude", "pi"],
        "amicus_review_changes_async": ["codex", "claude", "pi"],
        "amicus_review_changes_dry_run": ["codex", "claude", "pi"],
        "amicus_delegate": ["codex", "claude", "pi"],
        "amicus_delegate_async": ["codex", "claude", "pi"],
        "amicus_delegate_dry_run": ["codex", "claude", "pi"],
        "amicus_adversarial_review": ["codex", "claude", "pi"],
        "amicus_adversarial_review_async": ["codex", "claude", "pi"],
    }
    for name, enum in expected.items():
        prop = by_name[name].input_schema["properties"]["backend"]
        assert prop["enum"] == enum, name
        assert enum == discovery.TOOL_DETAILS[name]["backends"], name
    # The lookup tools keep the whole set: they answer for any known backend.
    assert by_name["amicus_models"].input_schema["properties"]["backend"]["enum"] == [
        "codex",
        "claude",
        "pi",
    ]


@pytest.mark.parametrize("name", sorted(VALID))
async def test_without_a_loaded_backend_every_paid_tool_reports_backend_unavailable(name):
    app = _app(registry=_no_backends_registry())
    async with Client(app) as c:
        res = await c.call_tool(name, VALID[name], raise_on_error=False)
        tool = next(t for t in await c.list_tools() if t.name == name)
    assert res.is_error
    err = res.structured_content["error"]
    assert err["code"] == "backend_unavailable"
    assert err["backend"] == VALID[name]["backend"]
    assert err["repair"]["tool"] == "amicus_backends"
    assert "unavailable" in err["message"]
    assert res.structured_content["meta"]["backend"] == VALID[name]["backend"]
    Draft202012Validator(tool.output_schema).validate(res.structured_content)


async def test_live_tool_error_request_id_mirrors_meta_request_id():
    app = _app()
    async with Client(app) as c:
        res = await c.call_tool("amicus_consult", VALID["amicus_consult"], raise_on_error=False)
    assert res.is_error
    sc = res.structured_content
    assert sc["error"]["request_id"] == sc["meta"]["request_id"]


ASYNC_TOOLS = tuple(n for n in VALID if n.endswith("_async"))


@pytest.mark.parametrize("name", sorted(ASYNC_TOOLS))
async def test_async_twins_refuse_pre_spend_without_a_workspace(name):
    app = _app(registry=_fake_registry())
    async with Client(app) as c:
        res = await c.call_tool(name, VALID[name], raise_on_error=False)
        tool = next(t for t in await c.list_tools() if t.name == name)
    err = res.structured_content["error"]
    assert err["code"] == "invalid_workspace_root", err
    Draft202012Validator(tool.output_schema).validate(res.structured_content)


async def test_sync_tools_need_a_workspace_from_a_sessionless_client():
    app = _app(registry=_fake_registry())
    async with Client(app) as c:
        res = await c.call_tool("amicus_consult", VALID["amicus_consult"], raise_on_error=False)
    err = res.structured_content["error"]
    assert err["code"] == "invalid_workspace_root" and err["details"]["field"] == "workspace_root"
    assert res.structured_content["meta"]["roots_source"] == "not_negotiated"


async def test_unknown_argument_repair_is_callable_only_without_a_prompt_input():
    # Issue #42 on the shipped surface: a review that sent no prompt input gets the corrected
    # call back; a consult cannot, because rule 18 never echoes its required question.
    app = _app(registry=_fake_registry())
    async with Client(app) as c:
        review = await c.call_tool(
            "amicus_review_changes",
            {"backend": "codex", "scope": "working_tree", "bogus": 1},
            raise_on_error=False,
        )
        backends = await c.call_tool("amicus_backends", {"bogus": 1}, raise_on_error=False)
        consult = await c.call_tool(
            "amicus_consult", {**VALID["amicus_consult"], "bogus": 1}, raise_on_error=False
        )
        schema = next(
            t for t in await c.list_tools() if t.name == "amicus_review_changes"
        ).output_schema
    repair = review.structured_content["error"]["repair"]
    assert repair["tool"] == "amicus_review_changes"
    assert repair["arguments"] == {"backend": "codex", "scope": "working_tree"}
    Draft202012Validator(schema).validate(review.structured_content)
    assert backends.structured_content["error"]["repair"]["arguments"] == {}
    consult_repair = consult.structured_content["error"]["repair"]
    assert consult_repair["tool"] == "amicus_consult" and "arguments" not in consult_repair


async def test_a_backend_outside_the_verbs_enum_is_rejected_at_the_boundary():
    """#246: an unknown backend on delegate or adversarial_review fails as invalid_arguments
    with the verb's own allowed_values before any resolution. feature_unsupported stays
    reachable only through a plugin that lacks the feature (tests/test_prepare.py)."""
    app = _app(registry=_fake_registry())
    calls = (
        ("amicus_delegate", {"backend": "bogus", "task": "t"}, ["codex", "claude", "pi"]),
        ("amicus_delegate_async", {"backend": "bogus", "task": "t"}, ["codex", "claude", "pi"]),
        ("amicus_delegate_dry_run", {"backend": "bogus", "task": "t"}, ["codex", "claude", "pi"]),
        (
            "amicus_adversarial_review",
            {"backend": "bogus", "target": "t"},
            ["codex", "claude", "pi"],
        ),
        (
            "amicus_adversarial_review_async",
            {"backend": "bogus", "target": "t"},
            ["codex", "claude", "pi"],
        ),
    )
    async with Client(app) as c:
        for name, args, allowed in calls:
            err = (await c.call_tool(name, args, raise_on_error=False)).structured_content["error"]
            assert err["code"] == "invalid_arguments", name
            assert err["details"]["field"] == "backend", name
            assert err["details"]["allowed_values"] == allowed, name


async def test_backend_options_are_validated_before_availability():
    app = _app()  # no backends loaded: options still fail first, zero spend, honest order
    async with Client(app) as c:
        res = await c.call_tool(
            "amicus_consult",
            {"backend": "codex", "question": "q", "backend_options": {"config_mode": "safe"}},
            raise_on_error=False,
        )
        bad_value = await c.call_tool(
            "amicus_review_changes",
            {"backend": "codex", "backend_options": {"isolation": "ignore-skills"}},
            raise_on_error=False,
        )
        unknown_key = await c.call_tool(
            "amicus_consult",
            {"backend": "codex", "question": "q", "backend_options": {"sandbox": "x"}},
            raise_on_error=False,
        )
    err = res.structured_content["error"]
    assert err["code"] == "invalid_arguments"
    assert err["details"]["field"] == "backend_options.config_mode"
    assert err["details"]["reason"].endswith("; remove it")
    assert err["repair"]["tool"] == "amicus_consult"
    err = bad_value.structured_content["error"]
    assert err["code"] == "invalid_arguments"
    assert err["details"]["field"] == "backend_options.isolation"
    err = unknown_key.structured_content["error"]
    assert (
        err["code"] == "invalid_arguments" and err["details"]["field"] == "backend_options.sandbox"
    )


@pytest.mark.parametrize(
    "tool_name",
    ["amicus_delegate", "amicus_delegate_async", "amicus_delegate_dry_run"],
)
async def test_claude_delegate_rejects_access_option_at_tool_boundary(tool_name):
    app = _app()  # no backends loaded: rejected pre-spend before availability or job creation
    async with Client(app) as c:
        res = await c.call_tool(
            tool_name,
            {"backend": "claude", "task": "t", "backend_options": {"access": "readonly"}},
            raise_on_error=False,
        )
    assert res.is_error
    err = res.structured_content["error"]
    assert err["code"] == "invalid_arguments"
    assert err["details"]["field"] == "backend_options.access"
    assert err["repair"]["tool"] == tool_name


async def test_blank_inputs_are_refused_pre_spend():
    app = _app(registry=_fake_registry())
    async with Client(app) as c:
        q = await c.call_tool(
            "amicus_consult", {"backend": "codex", "question": "  "}, raise_on_error=False
        )
        t = await c.call_tool(
            "amicus_delegate_async", {"backend": "codex", "task": "\n"}, raise_on_error=False
        )
    assert q.structured_content["error"]["details"]["field"] == "question"
    assert q.structured_content["error"]["repair"]["tool"] == "amicus_consult"
    assert t.structured_content["error"]["details"]["field"] == "task"
    assert t.structured_content["error"]["repair"]["tool"] == "amicus_delegate_async"


async def test_blank_target_is_refused_pre_spend_for_adversarial_review():
    app = _app(registry=_fake_registry())
    async with Client(app) as c:
        sync = await c.call_tool(
            "amicus_adversarial_review",
            {"backend": "claude", "target": "  "},
            raise_on_error=False,
        )
        asy = await c.call_tool(
            "amicus_adversarial_review_async",
            {"backend": "claude", "target": "  "},
            raise_on_error=False,
        )
    sync_err = sync.structured_content["error"]
    assert sync_err["code"] == "invalid_arguments"
    assert sync_err["details"]["field"] == "target"
    assert sync_err["repair"]["tool"] == "amicus_adversarial_review"
    async_err = asy.structured_content["error"]
    assert async_err["code"] == "invalid_arguments"
    assert async_err["details"]["field"] == "target"
    assert async_err["repair"]["tool"] == "amicus_adversarial_review_async"


async def test_unknown_backend_is_a_boundary_invalid_arguments():
    async with Client(_app()) as c:
        res = await c.call_tool(
            "amicus_consult", {"backend": "gemini", "question": "q"}, raise_on_error=False
        )
    err = res.structured_content["error"]
    assert err["code"] == "invalid_arguments"
    assert err["details"]["field"] == "backend"
    assert err["details"]["allowed_values"] == ["codex", "claude", "pi"]
    # #503: agents name a model's vendor as the backend; point them at pi.
    assert 'amicus_models(backend="pi")' in err["repair"]["alternative"]


async def test_unknown_backend_on_adversarial_review_gets_pi_hint():
    async with Client(_app()) as c:
        res = await c.call_tool(
            "amicus_adversarial_review", {"backend": "gemini", "target": "t"}, raise_on_error=False
        )
    err = res.structured_content["error"]
    assert err["code"] == "invalid_arguments"
    assert err["details"]["allowed_values"] == ["codex", "claude", "pi"]
    assert 'amicus_models(backend="pi")' in err["repair"]["alternative"]


@pytest.mark.parametrize(
    ("env", "destructive"),
    [
        ({}, True),
        ({"AMICUS_BACKENDS": "codex"}, False),
        ({"AMICUS_BACKENDS": "codex,pi"}, True),
        ({"AMICUS_BACKENDS": "claude"}, True),
    ],
)
async def test_paid_annotations_follow_the_worst_enabled_backend(env, destructive):
    by_name = await _tools(_app(env))
    for name in params.TOOL_VERB:
        ann = by_name[name].annotations
        assert ann is not None
        assert ann.read_only_hint is False and ann.open_world_hint is True
        assert ann.destructive_hint is destructive, name
        assert ann.idempotent_hint is False


async def test_pair_parity_sync_minus_sync_only_equals_async_minus_async_only():
    by_name = await _tools(_app())
    for sync_name, async_name in tools.PAIRS:
        s = by_name[sync_name].input_schema
        a = by_name[async_name].input_schema
        s_props = {k: v for k, v in s["properties"].items() if k not in params.SYNC_ONLY_PARAMS}
        a_props = {k: v for k, v in a["properties"].items() if k not in params.ASYNC_ONLY_PARAMS}
        assert s_props == a_props, (sync_name, async_name)
        assert set(s.get("required", [])) == set(a.get("required", []))


async def test_guard_turns_an_unexpected_exception_into_internal_error(monkeypatch):
    def boom(**kwargs):
        raise RuntimeError("kaboom")

    monkeypatch.setattr(_resolve, "resolve_paid_call", boom)
    app = _app(registry=_fake_registry())
    async with Client(app) as c:
        res = await c.call_tool(
            "amicus_consult", {"backend": "codex", "question": "q"}, raise_on_error=False
        )
    err = res.structured_content["error"]
    assert err["code"] == "internal_error" and "kaboom" not in err["message"]
    assert "RuntimeError" in err["message"]
    assert res.structured_content["meta"]["backend"] == "codex"


async def test_lifecycle_meta_on_every_paid_tool():
    by_name = await _tools(_app())
    # Both inherit the server-wide tier: the per-tool override table is empty (#43).
    assert by_name["amicus_consult"].meta["dev.bconnelly.amicus/lifecycle"] == {
        "stability": "experimental"
    }
    assert by_name["amicus_consult_async"].meta["dev.bconnelly.amicus/lifecycle"] == {
        "stability": "experimental"
    }


async def test_every_paid_tool_declares_a_non_empty_idempotency_key():
    """Issue #66: the sync tools take the key too, and an empty key is not a dedup identity
    on either member of a pair (the siblings reject it as well)."""
    by_name = await _tools(_app())
    for name in params.TOOL_VERB:
        prop = by_name[name].input_schema["properties"]["idempotency_key"]
        assert prop["anyOf"][0] == {"type": "string", "minLength": 1, "maxLength": 200}, name


@pytest.mark.parametrize("name", ["amicus_consult", "amicus_consult_async"])
async def test_an_empty_idempotency_key_is_refused_pre_spend(name):
    app = _app(registry=_fake_registry())
    async with Client(app) as c:
        res = await c.call_tool(name, {**VALID[name], "idempotency_key": ""}, raise_on_error=False)
    err = res.structured_content["error"]
    assert res.is_error and err["code"] == "invalid_arguments"
    assert err["details"]["field"] == "idempotency_key"


@pytest.mark.parametrize(
    "tool,args",
    [
        ("amicus_consult", {"question": "q"}),
        ("amicus_consult_async", {"question": "q"}),
        ("amicus_review_changes", {}),
        ("amicus_review_changes_async", {}),
        ("amicus_review_changes_dry_run", {}),
        ("amicus_delegate", {"task": "t"}),
        ("amicus_delegate_async", {"task": "t"}),
        ("amicus_delegate_dry_run", {"task": "t"}),
    ],
)
async def test_removed_kimi_backend_is_rejected_before_spend(tool, args):
    async with Client(_app()) as c:
        result = await c.call_tool(tool, {"backend": "kimi", **args}, raise_on_error=False)
    error = result.structured_content["error"]
    assert error["code"] == "invalid_arguments"
    assert error["details"]["field"] == "backend"
    assert "kimi" not in error["details"]["allowed_values"]
