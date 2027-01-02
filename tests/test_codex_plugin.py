"""The plugin factory through the real registry path, and the amicus-side declarations."""

from __future__ import annotations

from tests.support import codexfixtures as cf

from amicus import backends as in_tree
from amicus import registry
from amicus.backends import codex as codex_pkg
from amicus.backends.codex import contract


def test_registry_loads_the_in_tree_codex_plugin(pinned_codex_bin):
    reg = registry.BackendRegistry.load(("codex",), entry_points=())
    assert reg.ids == ("codex",) and reg.unavailable == {}
    plugin = reg.get("codex")
    assert plugin is not None and plugin.contract is contract.CONTRACT
    assert plugin.effects == in_tree.KNOWN_EFFECTS["codex"]
    assert plugin.contract.display_name == in_tree.KNOWN_DISPLAY_NAMES["codex"]
    assert plugin.env.prefix == contract.CONTRACT.env_prefix
    assert "user_config_rejected" in plugin.local_codes
    assert "codex exec" not in plugin.egress and "codex exec" not in plugin.carriers
    assert "OpenAI" in plugin.egress and "developer_instructions" in plugin.carriers


def test_options_carry_defaults_and_applicability(pinned_codex_bin):
    plugin, _ = cf.make_backend(
        {"AMICUS_CODEX_ISOLATION": "ignore-rules", "AMICUS_CODEX_MODEL": "m"}
    )
    by_name = {o.name: o for o in plugin.options}
    assert by_name["isolation"].default == "ignore-rules"
    assert by_name["isolation"].applies_to == frozenset(
        {"consult", "review_changes", "adversarial_review", "delegate"}
    )
    assert by_name["model"].default == "m" and by_name["reasoning_effort"].default is None


def test_plugin_factory_reads_the_process_env_by_default(pinned_codex_bin, monkeypatch):
    monkeypatch.setenv("AMICUS_CODEX_BIN", "/CODEX")
    monkeypatch.setenv("AMICUS_CODEX_MODEL", "from-env")
    plugin = codex_pkg.plugin()
    assert {o.name: o.default for o in plugin.options}["model"] == "from-env"
    assert plugin.help_probe.help_argv == ("/CODEX", "exec", "--help")


def test_egress_leaves_each_disclosure_to_its_own_field(pinned_codex_bin):
    """#445: egress no longer repeats the read-scope and implicit-context facts, which the
    entry publishes as readonly_honesty and implicit_context; each still has that home. The
    workspace-write fact has no other home in the entry, so it stays in egress."""
    plugin = registry.BackendRegistry.load(("codex",), entry_points=()).get("codex")
    assert plugin is not None
    assert contract.READ_SCOPE_FACT in plugin.contract.readonly_honesty_statement
    assert plugin.contract.implicit_context_disclosure == contract.IMPLICIT_CONTEXT_DISCLOSURE
    for moved in (contract.READ_SCOPE_FACT, contract.IMPLICIT_CONTEXT_DISCLOSURE):
        assert moved not in plugin.egress
    assert contract.WORKSPACE_WRITE_SCOPE_FACT in plugin.egress


def test_the_help_probe_follows_the_executable_a_run_would_start(tmp_path, monkeypatch):
    """`codex` is looked up on PATH for every run, so the help its flags are chosen from must
    be looked up the same way: an older install appearing earlier on PATH after the plugin
    loaded would otherwise be sent the newer one's `--effort` (#803)."""
    from amicus.backends.codex import binary
    from amicus.sdk.core import runtime

    newer, older = tmp_path / "b" / "codex", tmp_path / "a" / "codex"
    helps = {
        str(newer): "Options:\n      --effort <LEVEL>\n          Reasoning effort\n",
        str(older): "Options:\n  -m, --model <MODEL>\n          Model\n",
    }
    for exe in (newer, older):
        exe.parent.mkdir()
        exe.write_text("#!/bin/sh\n")
        exe.chmod(0o755)
    found = [str(newer)]
    monkeypatch.setattr(binary, "resolve_codex_bin", lambda: found[0])
    probed: list[str] = []

    def fake(cmd, timeout_seconds, **_kwargs):
        probed.append(cmd[0])
        return runtime.CommandRun(helps[cmd[0]], "", 0, 1, False)

    monkeypatch.setattr(runtime, "run_sync_capture", fake)
    plugin = codex_pkg.plugin({})
    assert plugin.binary.resolve() == str(newer)
    assert contract.EFFORT_FLAG in plugin.help_probe.flag_support().declared
    found[0] = str(older)
    assert plugin.binary.resolve() == str(older)
    assert contract.EFFORT_FLAG not in plugin.help_probe.flag_support().declared
    assert probed == [str(newer), str(older)]
