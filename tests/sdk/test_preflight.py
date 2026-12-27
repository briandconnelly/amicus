"""HelpProbe: parsing, fail-open behavior, caching, and the advisory diagnostic."""

from __future__ import annotations

from amicus.sdk.conventions import preflight
from amicus.sdk.core import runtime


def _probe(**kwargs) -> preflight.HelpProbe:
    defaults = {
        "help_argv": ("fakecli", "--help"),
        "always_send_flags": ("--prompt", "--output-format"),
    }
    defaults.update(kwargs)
    return preflight.HelpProbe(**defaults)


def _stub_run(monkeypatch, stdout="", stderr="", missing=False):
    calls = []

    def fake(cmd, timeout_seconds):
        calls.append(cmd)
        err = runtime.BINARY_NOT_FOUND if missing else stderr
        return runtime.CommandRun(stdout, err, 127 if missing else 0, 1, False)

    monkeypatch.setattr(runtime, "run_sync_capture", fake)
    return calls


HELP_TEXT = """
Usage: fakecli [options]
  --prompt <text>       the prompt
  --output-format <f>   stream-json
  --model <alias>       optional model
"""


def test_parse_supported_extracts_long_flags():
    flags = preflight.parse_supported(HELP_TEXT)
    assert {"--prompt", "--output-format", "--model"} <= flags


def test_flag_support_parses_help(monkeypatch):
    _stub_run(monkeypatch, stdout=HELP_TEXT)
    fs = _probe().flag_support()
    assert fs.help_parsed
    assert preflight.is_supported("--model", fs)
    assert not preflight.is_supported("--nonexistent", fs)


def test_probe_failure_fails_open(monkeypatch):
    _stub_run(monkeypatch, missing=True)
    fs = _probe().flag_support()
    assert not fs.help_parsed
    # Fail OPEN: every flag treated as supported when the probe could not run.
    assert preflight.is_supported("--anything-at-all", fs)


def test_stderr_help_is_also_parsed(monkeypatch):
    # Some CLIs print help to stderr.
    _stub_run(monkeypatch, stdout="", stderr=HELP_TEXT)
    fs = _probe().flag_support()
    assert fs.help_parsed
    assert preflight.is_supported("--prompt", fs)


def test_cache_hit_avoids_reprobe(monkeypatch):
    calls = _stub_run(monkeypatch, stdout=HELP_TEXT)
    p = _probe()
    p.flag_support()
    p.flag_support()
    assert len(calls) == 1


def test_force_bypasses_cache(monkeypatch):
    calls = _stub_run(monkeypatch, stdout=HELP_TEXT)
    p = _probe()
    p.flag_support()
    p.flag_support(force=True)
    assert len(calls) == 2


def test_ttl_expiry_reprobes(monkeypatch):
    calls = _stub_run(monkeypatch, stdout=HELP_TEXT)
    p = _probe(cache_ttl_seconds=0.0)
    p.flag_support()
    p.flag_support()
    assert len(calls) == 2


def test_reset_cache(monkeypatch):
    calls = _stub_run(monkeypatch, stdout=HELP_TEXT)
    p = _probe()
    p.flag_support()
    p.reset_cache()
    p.flag_support()
    assert len(calls) == 2


def test_two_probes_do_not_share_cache(monkeypatch):
    calls = _stub_run(monkeypatch, stdout=HELP_TEXT)
    _probe().flag_support()
    _probe(help_argv=("othercli", "--help")).flag_support()
    assert len(calls) == 2


def test_missing_expected_flags_diagnostic(monkeypatch):
    _stub_run(monkeypatch, stdout="Usage: fakecli\n  --prompt <text>\n")
    p = _probe()
    fs = p.flag_support()
    assert p.missing_expected_flags(fs) == ["--output-format"]


def test_missing_expected_flags_empty_when_probe_failed(monkeypatch):
    _stub_run(monkeypatch, missing=True)
    p = _probe()
    assert p.missing_expected_flags(p.flag_support()) == []


def test_flag_support_fails_open_when_the_cli_cannot_be_executed(tmp_path, monkeypatch):
    """The in-repo caller of the broken contract (#16).

    _probe_help promises '"" on any failure (callers fail open)'. A CLI on PATH that
    cannot be executed — here a directory with the binary's name — used to escape
    run_sync_capture as a raised PermissionError and take flag_support with it.
    """
    entry = tmp_path / "path"
    (entry / "fakecli").mkdir(parents=True)
    monkeypatch.setenv("PATH", str(entry))
    assert _probe().flag_support() == preflight.FlagSupport(
        supported=frozenset(), help_parsed=False
    )


def test_probe_cwd_is_resolved_on_every_probe_and_absent_by_default(monkeypatch):
    seen = []

    def fake(cmd, timeout_seconds, **kwargs):
        seen.append(kwargs)
        return runtime.CommandRun(HELP_TEXT, "", 0, 1, False)

    monkeypatch.setattr(runtime, "run_sync_capture", fake)
    dirs = iter(["/neutral/a", "/neutral/b"])
    p = _probe(probe_cwd=lambda: next(dirs))
    p.flag_support()
    p.flag_support(force=True)
    _probe().flag_support()
    assert seen == [{"cwd": "/neutral/a"}, {"cwd": "/neutral/b"}, {}]


def test_a_timed_out_probe_fails_open_rather_than_reading_its_marker_as_help(monkeypatch):
    """A timeout's stderr is a marker, not help: parsed, it would read as a CLI with no flags
    and refuse every policy-checked model as model_flag_unsupported (amicus #547)."""

    def fake(cmd, timeout_seconds):
        return runtime.CommandRun("", runtime.TIMED_OUT, -9, 10_000, True)

    monkeypatch.setattr(runtime, "run_sync_capture", fake)
    fs = _probe().flag_support()
    assert not fs.help_parsed and preflight.is_supported("--model", fs)


# clap's layout, as codex prints it: rows indented by two or six columns, each description on
# the line below at ten. `--effort` is declared once and mentioned in another's description.
CLAP_HELP = """Usage: fakecli exec [OPTIONS] [PROMPT]

Options:
  -c, --config <key=value>
          Deprecated. Prefer a dedicated flag such as --verbosity

      --effort <LEVEL>
          Reasoning effort for the conversation

      --remote <ADDR>
          Use --model and --effort to update those defaults

  -m, --model <MODEL>
          Model the agent should use
"""


def test_parse_declared_reads_option_rows_and_not_descriptions():
    declared = preflight.parse_declared(CLAP_HELP)
    assert declared == {"--config", "--effort", "--remote", "--model"}
    # Control: the tolerant reader does take the mention.
    assert "--verbosity" in preflight.parse_supported(CLAP_HELP)
    assert "--verbosity" not in declared
    # A one-line layout, description beside the flag, declares its flags too.
    assert preflight.parse_declared(HELP_TEXT) == {"--prompt", "--output-format", "--model"}
    assert preflight.parse_declared("") == frozenset()


def test_is_declared_fails_closed_where_is_supported_fails_open(monkeypatch):
    _stub_run(monkeypatch, stdout=CLAP_HELP)
    parsed = _probe().flag_support()
    assert parsed.declared == preflight.parse_declared(CLAP_HELP)
    assert preflight.is_declared("--effort", parsed)
    # Mentioned, not declared: supported by the tolerant reading, never declared.
    assert preflight.is_supported("--verbosity", parsed)
    assert not preflight.is_declared("--verbosity", parsed)
    _stub_run(monkeypatch, missing=True)
    unknown = _probe().flag_support()
    assert not unknown.help_parsed
    assert preflight.is_supported("--effort", unknown)
    assert not preflight.is_declared("--effort", unknown)
    # A FlagSupport built without the field declares nothing.
    bare = preflight.FlagSupport(supported=frozenset({"--effort"}), help_parsed=True)
    assert not preflight.is_declared("--effort", bare)


def _write_cli(path, body: str) -> None:
    path.write_text(body)
    path.chmod(0o755)


def test_replacing_the_executable_drops_the_cache_before_the_ttl(tmp_path, monkeypatch):
    """A CLI swapped in place, upgrade or downgrade, is probed again on the next call: a
    flag chosen from the old help would be sent to a binary that never had it."""
    exe = tmp_path / "fakecli"
    _write_cli(exe, "#!/bin/sh\n# one\n")
    calls = _stub_run(monkeypatch, stdout=CLAP_HELP)
    probe = _probe(help_argv=(str(exe), "--help"), cache_ttl_seconds=3600.0)
    assert preflight.is_declared("--effort", probe.flag_support())
    probe.flag_support()
    assert len(calls) == 1, "control: an unchanged executable is served from the cache"
    # Downgrade: a different file at the same path, whose help declares no --effort.
    exe.unlink()
    _write_cli(exe, "#!/bin/sh\n# two, and longer\n")
    _stub_run(monkeypatch, stdout=HELP_TEXT)
    downgraded = probe.flag_support()
    assert not preflight.is_declared("--effort", downgraded)
    assert preflight.is_declared("--model", downgraded)
    # A symlink retargeted to another install is a change too.
    other = tmp_path / "other"
    _write_cli(other, "#!/bin/sh\n# three\n")
    link = tmp_path / "linked"
    link.symlink_to(exe)
    linked = _probe(help_argv=(str(link), "--help"), cache_ttl_seconds=3600.0)
    calls = _stub_run(monkeypatch, stdout=HELP_TEXT)
    linked.flag_support()
    link.unlink()
    link.symlink_to(other)
    linked.flag_support()
    assert len(calls) == 2


def test_an_executable_that_cannot_be_found_still_caches_by_ttl(monkeypatch):
    calls = _stub_run(monkeypatch, stdout=HELP_TEXT)
    probe = _probe(help_argv=("/nonexistent/fakecli", "--help"))
    probe.flag_support()
    probe.flag_support()
    assert len(calls) == 1


def test_a_resolver_names_the_executable_on_every_probe(tmp_path, monkeypatch):
    """A backend that looks its CLI up afresh for each run probes whatever that lookup
    returns now, and a change of answer drops the cache."""
    first, second = tmp_path / "b" / "fakecli", tmp_path / "a" / "fakecli"
    for exe in (first, second):
        exe.parent.mkdir()
        _write_cli(exe, f"#!/bin/sh\n# {exe.parent.name}\n")
    chosen = [str(first)]
    probe = _probe(
        help_argv=(str(first), "exec", "--help"),
        binary=lambda: chosen[0],
        cache_ttl_seconds=3600.0,
    )
    calls = _stub_run(monkeypatch, stdout=CLAP_HELP)
    assert preflight.is_declared("--effort", probe.flag_support())
    probe.flag_support()
    assert calls == [[str(first), "exec", "--help"]]
    # An older install now wins the lookup: it is the one probed, at once.
    chosen[0] = str(second)
    calls = _stub_run(monkeypatch, stdout=HELP_TEXT)
    assert not preflight.is_declared("--effort", probe.flag_support())
    assert calls == [[str(second), "exec", "--help"]]
    # Control: with no resolver the probe stays on the path it was given.
    fixed = _probe(help_argv=(str(first), "--help"), cache_ttl_seconds=3600.0)
    calls = _stub_run(monkeypatch, stdout=HELP_TEXT)
    fixed.flag_support()
    fixed.flag_support()
    assert calls == [[str(first), "--help"]]


def test_one_probe_reads_the_help_of_the_executable_it_identified(tmp_path, monkeypatch):
    """A resolver whose answer changes between two lookups inside one call must not leave
    one executable's help cached under the other's identity: the help would then be served,
    for as long as the first executable keeps winning, to runs that start a binary that
    never printed it."""
    newer, older = tmp_path / "newer" / "fakecli", tmp_path / "older" / "fakecli"
    for exe in (newer, older):
        exe.parent.mkdir()
        _write_cli(exe, f"#!/bin/sh\n# {exe.parent.name}\n")
    answers = iter([str(newer), str(older), str(newer), str(newer)])
    asked = []

    def resolve():
        asked.append(next(answers))
        return asked[-1]

    probed = []

    def fake(cmd, timeout_seconds):
        probed.append(cmd[0])
        return runtime.CommandRun(CLAP_HELP if cmd[0] == str(newer) else HELP_TEXT, "", 0, 1, False)

    monkeypatch.setattr(runtime, "run_sync_capture", fake)
    probe = _probe(
        help_argv=(str(newer), "exec", "--help"), binary=resolve, cache_ttl_seconds=3600.0
    )
    first = probe.flag_support()
    assert asked == [str(newer)] and probed == [str(newer)]
    assert preflight.is_declared("--effort", first)
    # The lookup now answers the other install: its own help, not the cached one.
    assert not preflight.is_declared("--effort", probe.flag_support())
    assert probed == [str(newer), str(older)]
    # And back: the first executable is never served the second one's help.
    assert preflight.is_declared("--effort", probe.flag_support())
    probe.flag_support()
    assert probed == [str(newer), str(older), str(newer)], "control: then it is cached"


def test_a_declared_flag_need_not_be_a_supported_one():
    """The two grammars differ, so ``declared`` is not a subset of ``supported``: claude's
    help declares camel-case flags the tolerant grammar never returns whole."""
    help_text = (
        "Options:\n"
        "  --allowedTools, --allowed-tools <tools...>  Tool names to allow\n"
        "  --model <model>                             Model for the session\n"
    )
    declared, supported = preflight.parse_declared(help_text), preflight.parse_supported(help_text)
    assert {"--allowedTools", "--allowed-tools", "--model"} <= declared
    assert "--allowedTools" not in supported and "--allowed-tools" in supported


def test_a_named_executable_is_probed_in_place_of_a_fresh_lookup(tmp_path, monkeypatch):
    """A caller that already resolved the binary it will start gets that binary's help,
    whatever the resolver would answer now."""
    resolved, other = tmp_path / "resolved" / "fakecli", tmp_path / "other" / "fakecli"
    for exe in (resolved, other):
        exe.parent.mkdir()
        _write_cli(exe, f"#!/bin/sh\n# {exe.parent.name}\n")
    calls = _stub_run(monkeypatch, stdout=CLAP_HELP)
    probe = _probe(
        help_argv=(str(other), "exec", "--help"),
        binary=lambda: str(other),
        cache_ttl_seconds=3600.0,
    )
    probe.flag_support(executable=str(resolved))
    assert [cmd[0] for cmd in calls] == [str(resolved)]
    assert calls[0][1:] == ["exec", "--help"]
    probe.flag_support(executable=str(resolved))
    assert len(calls) == 1, "control: cached under the named executable's identity"
    probe.flag_support()
    assert [cmd[0] for cmd in calls] == [str(resolved), str(other)]
