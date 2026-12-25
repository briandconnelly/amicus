"""What every paid tool's own description must say, whichever profile registered it, and
what a pre-dispatch refusal says about the backend the call named."""

from __future__ import annotations

import pytest
from fastmcp import Client

from amicus import config, manifest, server
from amicus.registry import BackendRegistry
from amicus.schemas.params import TOOL_VERB
from amicus.tools import _resolve

SYNC_PAID = sorted(name for name, (_, is_async) in TOOL_VERB.items() if not is_async)
ASYNC_PAID = sorted(name for name, (_, is_async) in TOOL_VERB.items() if is_async)


async def _descriptions(env: dict[str, str]) -> dict[str, str]:
    app = server.create_app(config.settings(env), BackendRegistry({}, {}))
    async with Client(app) as c:
        return {t.name: t.description or "" for t in await c.list_tools()}


@pytest.mark.parametrize("profile", sorted(manifest.PROFILES))
async def test_every_paid_tool_says_whose_effects_its_annotations_describe(profile):
    """ADR 0001 annotates for the worst enabled backend under `[3.ap-mode-annotations]`,
    which asks a combined tool to say so in its description. A host can show one tool's
    definition alone, so amicus_capabilities.annotations_reading is not enough."""
    descriptions = await _descriptions(manifest.PROFILES[profile])
    assert len(TOOL_VERB) == 8, "control: the eight paid tools"
    for name in TOOL_VERB:
        assert _resolve.ANNOTATIONS_SCOPE in descriptions[name], name
    assert "worst enabled backend" in _resolve.ANNOTATIONS_SCOPE
    assert _resolve.ANNOTATIONS_SCOPE not in descriptions["amicus_backends"]


async def test_a_task_capable_tool_says_so_only_when_tasks_are_enabled():
    """`[7.declare-duration]`: task creation is server-directed, so the description says
    when the tool may answer with a task. Only the sync tools are registered for tasks, and
    only under AMICUS_TASKS=1, so the sentence is on exactly those."""
    plain = await _descriptions({})
    tasked = await _descriptions({"AMICUS_TASKS": "1", "AMICUS_TASKS_BACKEND_URL": "memory://"})
    assert len(SYNC_PAID) == 4 and len(ASYNC_PAID) == 4, "control"
    for name in SYNC_PAID:
        assert _resolve.TASK_RETURN in tasked[name], name
        assert _resolve.TASK_RETURN not in plain[name], name
    for name in ASYNC_PAID:
        assert _resolve.TASK_RETURN not in tasked[name], name
    for fact in ("io.modelcontextprotocol/tasks", "resultType: task", "`ok`"):
        assert fact in _resolve.TASK_RETURN, fact


@pytest.mark.parametrize(
    "arguments",
    [
        {"backend": "codex", "question": "   "},
        {"backend": "codex", "question": "hi", "backend_options": {"access": "readonly"}},
    ],
    ids=["blank_input", "option_violation"],
)
async def test_a_pre_dispatch_refusal_names_the_backend_the_call_selected(arguments):
    """The instructions say to read error.backend on a tool failure. These two refusals
    carried the backend on meta.backend and null on error.backend."""
    async with Client(manifest.app_for_profile("all")) as c:
        result = await c.call_tool("amicus_consult", arguments, raise_on_error=False)
        control = await c.call_tool(
            "amicus_capabilities", {"detail": "verbose"}, raise_on_error=False
        )
    envelope = result.structured_content
    assert envelope["error"]["code"] == "invalid_arguments"
    assert envelope["meta"]["backend"] == "codex"
    assert envelope["error"]["backend"] == "codex"
    assert envelope["error"]["repair"]["tool"] == "amicus_consult"
    # Control: a refusal on a tool that selects no backend still reports none.
    assert control.structured_content["error"]["backend"] is None


async def test_no_tool_promises_a_task_when_the_tasks_extension_did_not_load(monkeypatch):
    """AMICUS_TASKS=1 without the fastmcp[tasks] extra is a config error and no extension:
    the server advertises none, so a description promising a task would be false. The
    sentence follows what was activated, not what was asked for."""
    import builtins

    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name.startswith("fastmcp_tasks"):
            raise ImportError("no fastmcp_tasks")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", fake_import)
    app = server.create_app(config.settings({"AMICUS_TASKS": "1"}), BackendRegistry({}, {}))
    monkeypatch.undo()
    assert server.state_of(app).tasks_active is False, "control: the extension did not load"
    async with Client(app) as c:
        descriptions = {t.name: t.description or "" for t in await c.list_tools()}
    for name in SYNC_PAID:
        assert _resolve.TASK_RETURN not in descriptions[name], name
