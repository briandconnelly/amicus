"""Seven resources: five static bodies, two templates with completion."""

from __future__ import annotations

import json

import pytest
from fastmcp import Client
from mcp import MCPError
from mcp_types import ResourceTemplateReference
from tests.support import fakeplugin

from amicus import config, server
from amicus.registry import BackendRegistry
from amicus.schemas.fingerprint import TRIAGE_META_KEY
from amicus.tools import resources


def _app(registry=None):
    return server.create_app(config.settings({}), registry or BackendRegistry({}, {}))


async def test_static_resources_list_and_read_as_json_with_triage_and_lifecycle_meta():
    async with Client(_app()) as c:
        listed = {str(r.uri): r for r in await c.list_resources()}
        assert (
            set(listed)
            == set(resources.STATIC_RESOURCE_URIS)
            == {
                "amicus://capabilities",
                "amicus://error-envelope",
                "amicus://result-meta",
                "amicus://params",
                "amicus://instructions",
            }
        )
        for uri, rec in listed.items():
            meta = rec.meta or {}
            assert "dev.bconnelly.amicus/lifecycle" in meta, uri
            [block] = await c.read_resource(uri)
            body = json.loads(block.text)
            assert isinstance(body, dict)
            if uri == "amicus://capabilities":
                # Volatile: the body is built per read, so no size is claimed (#48).
                # Absence is the signal; `volatile` carries the reason.
                assert rec.size is None, uri
                assert meta[TRIAGE_META_KEY] == {"volatile": True}
            else:
                # Static: the native `size` is the byte length of exactly the text a
                # read returns, and the private triage block is gone (#48).
                assert rec.size == len(block.text.encode()), uri
                assert rec.size > 0
                assert TRIAGE_META_KEY not in meta, uri
        assert listed["amicus://error-envelope"].mime_type == "application/schema+json"
        assert listed["amicus://params"].mime_type == "application/json"


async def test_templates_are_listed_and_readable():
    reg = BackendRegistry({"codex": fakeplugin.make_plugin("codex")}, {})
    async with Client(_app(reg)) as c:
        listed = {t.uri_template: t for t in await c.list_resource_templates()}
        assert set(listed) == set(resources.TEMPLATE_URIS)
        for template in listed.values():
            # A template's body depends on its argument: volatile, never sized (#48).
            assert (template.meta or {})[TRIAGE_META_KEY] == {"volatile": True}
        [entry] = await c.read_resource("amicus://backends/codex")
        entry_body = json.loads(entry.text)
        assert entry_body["available"] is True
        # The resource is the full entry: a single-backend read is the on-demand path to
        # the disclosures the tool's default summary omits.
        assert {"egress", "carriers", "readonly_honesty", "implicit_context"} <= set(entry_body)
        [models] = await c.read_resource("amicus://models/codex")
        assert json.loads(models.text)["models"][0]["slug"] == "fake-1"
        [pi] = await c.read_resource("amicus://backends/pi")
        assert json.loads(pi.text)["available"] is False
        # Unlike the amicus_models TOOL (backend_unavailable envelope), the resource
        # keeps the informational available:false payload for a known-but-unloaded
        # backend. That is a choice, not a missing carrier: a resource read's error does
        # carry error.data.repair (resource_not_found for an unknown id).
        [pi_models] = await c.read_resource("amicus://models/pi")
        pi_models_body = json.loads(pi_models.text)
        assert pi_models_body["ok"] is True
        assert pi_models_body["available"] is False
        assert pi_models_body["models"] == []
        assert pi_models_body["source"] == "none"
        with pytest.raises(MCPError) as exc:
            await c.read_resource("amicus://backends/gemini")
        assert exc.value.error.data["machine_code"] == "resource_not_found"
        with pytest.raises(MCPError) as exc:
            await c.read_resource("amicus://models/gemini")
        assert exc.value.error.data["machine_code"] == "resource_not_found"


def test_resource_not_found_falls_back_to_the_handshake_code_outside_a_request():
    err = resources._resource_not_found("amicus://backends/gemini")
    assert err.error.code == -32002
    assert err.error.data["machine_code"] == "resource_not_found"
    assert err.error.data["resource_uri"] == "amicus://backends/gemini"


async def test_completion_for_the_backend_template_variable():
    async with Client(_app()) as c:
        ref = ResourceTemplateReference(uri="amicus://backends/{backend}")
        assert (await c.complete(ref, {"name": "backend", "value": "c"})).values == [
            "codex",
            "claude",
        ]
        ref = ResourceTemplateReference(uri="amicus://models/{backend}")
        assert (await c.complete(ref, {"name": "backend", "value": ""})).values == [
            "codex",
            "claude",
            "pi",
        ]
        assert (await c.complete(ref, {"name": "other", "value": ""})).values == []
    assert resources.complete_backend(object(), None, None) is None


async def test_capabilities_resource_matches_the_tool():
    async with Client(_app()) as c:
        via_tool = (await c.call_tool("amicus_capabilities", {})).structured_content
        [block] = await c.read_resource("amicus://capabilities")
    via_resource = json.loads(block.text)
    assert via_resource["surface_digest"] == via_tool["surface_digest"]
    assert via_resource["error_codes"] == via_tool["error_codes"]


async def test_template_descriptions_are_one_line_and_name_no_internals():
    """#250: the wire carries a written description, not a wrapped docstring; the old
    models text also claimed a resource read has no repair carrier, which error.data.repair
    on resource_not_found disproves."""
    async with Client(_app()) as c:
        by_uri = {t.uri_template: t.description for t in await c.list_resource_templates()}
    assert by_uri == {
        "amicus://backends/{backend}": resources.BACKEND_TEMPLATE_DESC,
        "amicus://models/{backend}": resources.MODELS_TEMPLATE_DESC,
    }
    for text in by_uri.values():
        assert "\n" not in text and "BACKEND_IDS" not in text and "repair carrier" not in text


@pytest.mark.parametrize("uri", ["amicus://backends/gemini", "amicus://models/gemini"])
async def test_a_template_miss_repairs_to_the_backend_lookup(uri):
    """`[6.repair-callable]`: resources/list names the five static URIs and no backend id,
    so the generic list_resources repair cannot supply the value a template miss lacks.
    The primary repair is the lookup that returns it, as a complete call (ADR 0021)."""
    async with Client(_app()) as c:
        with pytest.raises(MCPError) as exc:
            await c.read_resource(uri)
    repair = exc.value.error.data["repair"]
    assert repair["tool"] == "amicus_backends"
    assert repair["arguments"] == {}
    assert repair["next_step"] == "use_allowed_value"
    assert "completion/complete" in repair["alternative"]
    assert "resources/list" not in repair["alternative"]


async def test_an_unregistered_uri_keeps_the_generic_list_repair():
    """Control for the template repair: a URI no template matches has no backend to look
    up, so it still points at the resource catalog and names no tool."""
    async with Client(_app()) as c:
        with pytest.raises(MCPError) as exc:
            await c.read_resource("amicus://nope")
    repair = exc.value.error.data["repair"]
    assert repair["next_step"] == "list_resources"
    assert "tool" not in repair
    assert "resources/list" in repair["alternative"]
