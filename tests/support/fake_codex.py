#!/usr/bin/env python3
"""A stand-in `codex` executable for end-to-end tests without spend (stdlib only).

Probes: `--version` prints `codex-cli 0.153.4` (FAKE_CODEX_VERSION overrides the number);
`login status` prints `Logged in using ChatGPT`; `exec --help` lists every ALWAYS_SEND flag
plus `--model`. An `exec` run reads the prompt from stdin when the last token is `-`, writes
FAKE_CODEX_ANSWER (default: a structured review/consult JSON) to the `--output-last-message`
path, optionally writes a file under `--cd` (FAKE_CODEX_WRITE=relative/path, holding
FAKE_CODEX_WRITE_CONTENT, default `changed` and a newline; parent directories are created),
prints FAKE_CODEX_EVENTS (default: a session + token_count JSONL) to stdout and
FAKE_CODEX_STDERR to stderr, sleeps FAKE_CODEX_SLEEP seconds, waits (up to 60 s) for the
file FAKE_CODEX_WAIT_FOR names to exist when that is set, and exits FAKE_CODEX_EXIT
(default 0). FAKE_CODEX_ARGV_FILE gets one JSON line per invocation; FAKE_CODEX_STDIN_FILE
receives the prompt. FAKE_CODEX_ANSWER_MODE (oversize | symlink | absent) shapes the answer
FILE; see `_write_answer`.

The managed-requirements probe (#672) prints FAKE_CODEX_STARTUP_CONFIG (default: no
requirements), sleeps FAKE_CODEX_STARTUP_SLEEP seconds and exits FAKE_CODEX_STARTUP_EXIT
(default 0). Neither is written to FAKE_CODEX_ARGV_FILE; FAKE_CODEX_PROBE_FILE gets one JSON
line per probe, holding its argv and cwd.

The resolved-feature probe (#812, #815), `features list`, prints one row per feature amicus
disables, each `false` unless FAKE_CODEX_FEATURES (a JSON object of name to state) says
otherwise, and one row whose stage holds a space; FAKE_CODEX_FEATURES_STDOUT replaces the
whole listing, and FAKE_CODEX_FEATURES_PAD_BYTES puts that many bytes of filler ahead of it,
generated here because Linux refuses to exec with an environment string over 128 KiB. It
prints FAKE_CODEX_FEATURES_STDERR to stderr, sleeps FAKE_CODEX_FEATURES_SLEEP seconds and
exits FAKE_CODEX_FEATURES_EXIT (default 0). FAKE_CODEX_FEATURES_FILE gets one JSON line per
probe, as FAKE_CODEX_PROBE_FILE does."""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

_ALWAYS = (
    "--sandbox --cd --json --output-last-message --skip-git-repo-check --ephemeral "
    "--ignore-user-config --ignore-rules --add-dir --output-schema --disable --strict-config"
)
_DEFAULT_ANSWER = json.dumps(
    {
        "summary": "Looks fine",
        "verdict": "pass",
        "confidence": "high",
        "findings": [],
        "questions": [],
        "assumptions": [],
        "next_steps": [],
    }
)
_DEFAULT_STARTUP_CONFIG = json.dumps(
    {"appServerVersion": "0.153.4", "configRequirements": {"requirements": None}}
)
_LISTED_FEATURES = ("goals", "memories", "remote_plugin", "sleep_tool")


def _features_listing() -> str:
    raw = os.environ.get("FAKE_CODEX_FEATURES_STDOUT")
    if raw is not None:
        return raw
    states = dict.fromkeys(_LISTED_FEATURES, False) | json.loads(
        os.environ.get("FAKE_CODEX_FEATURES", "{}")
    )
    rows = [f"{name:<40} {'stable':<18} {str(on).lower()}" for name, on in sorted(states.items())]
    # A stage can hold a space, and a reader must not take it for the state.
    rows.append(f"{'shell_tool':<40} {'under development':<18} true")
    return "\n".join(rows) + "\n"


_DEFAULT_EVENTS = (
    '{"type":"session.created","session_id":"sess-fake"}\n'
    '{"type":"token_count","usage":{"input_tokens":100,"output_tokens":20,"cached_input_tokens":80}}\n'
)


def _write_answer(path: Path) -> None:
    """FAKE_CODEX_ANSWER_MODE shapes the file rather than its text (#162): `oversize` writes
    FAKE_CODEX_ANSWER_BYTES of filler, generated here because an environment variable
    cannot carry a megabyte; `symlink` leaves a link to a real answer beside it; `absent`
    writes nothing."""
    mode = os.environ.get("FAKE_CODEX_ANSWER_MODE", "")
    answer = os.environ.get("FAKE_CODEX_ANSWER", _DEFAULT_ANSWER)
    if mode == "absent":
        return
    if mode == "oversize":
        path.write_bytes(b"x" * int(os.environ["FAKE_CODEX_ANSWER_BYTES"]))
        return
    if mode == "symlink":
        real = path.with_name(path.name + ".real")
        real.write_text(answer, encoding="utf-8")
        path.unlink(missing_ok=True)
        path.symlink_to(real)
        return
    path.write_text(answer, encoding="utf-8")


def _features_probe(argv: list[str]) -> int:
    features_file = os.environ.get("FAKE_CODEX_FEATURES_FILE")
    if features_file:
        with Path(features_file).open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"argv": argv, "cwd": str(Path.cwd()), "pid": os.getpid()}) + "\n")
    time.sleep(float(os.environ.get("FAKE_CODEX_FEATURES_SLEEP", "0")))
    sys.stdout.write("x" * int(os.environ.get("FAKE_CODEX_FEATURES_PAD_BYTES", "0")))
    sys.stdout.write(_features_listing())
    sys.stderr.write(os.environ.get("FAKE_CODEX_FEATURES_STDERR", ""))
    return int(os.environ.get("FAKE_CODEX_FEATURES_EXIT", "0"))


def main() -> int:
    argv = sys.argv[1:]
    if argv[:1] == ["--version"]:
        version_file = os.environ.get("FAKE_CODEX_VERSION_FILE")
        if version_file:
            with Path(version_file).open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({"pid": os.getpid()}) + "\n")
        time.sleep(float(os.environ.get("FAKE_CODEX_VERSION_SLEEP", "0")))
        override = os.environ.get("FAKE_CODEX_VERSION")
        print(f"codex-cli {override}" if override else "codex-cli 0.153.4")
        return 0
    if argv[:2] == ["login", "status"]:
        print("Logged in using ChatGPT")
        return 0
    if argv[:2] == ["exec", "--help"]:
        # One option row per flag, in codex's own layout (six-space indent, description on
        # the next line), so a reader that wants DECLARED options finds them (#188).
        rows = [f"      {flag}\n          (fake)" for flag in f"{_ALWAYS} --model".split()]
        print("Usage: codex exec [OPTIONS] [PROMPT]\n\nOptions:\n" + "\n".join(rows))
        return 0
    if "--print-startup-config" in argv:
        probe_file = os.environ.get("FAKE_CODEX_PROBE_FILE")
        if probe_file:
            with Path(probe_file).open("a", encoding="utf-8") as fh:
                fh.write(
                    json.dumps({"argv": argv, "cwd": str(Path.cwd()), "pid": os.getpid()}) + "\n"
                )
        time.sleep(float(os.environ.get("FAKE_CODEX_STARTUP_SLEEP", "0")))
        print(os.environ.get("FAKE_CODEX_STARTUP_CONFIG", _DEFAULT_STARTUP_CONFIG))
        return int(os.environ.get("FAKE_CODEX_STARTUP_EXIT", "0"))
    if argv[-2:] == ["features", "list"]:
        return _features_probe(argv)
    argv_file = os.environ.get("FAKE_CODEX_ARGV_FILE")
    if argv_file:
        with Path(argv_file).open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(argv) + "\n")
    prompt = sys.stdin.read() if argv and argv[-1] == "-" else ""
    stdin_file = os.environ.get("FAKE_CODEX_STDIN_FILE")
    if stdin_file:
        with Path(stdin_file).open("w", encoding="utf-8") as fh:
            fh.write(prompt)
    time.sleep(float(os.environ.get("FAKE_CODEX_SLEEP", "0")))
    gate = os.environ.get("FAKE_CODEX_WAIT_FOR")
    if gate:
        # A test releases the run by creating this file, so completion can be ordered
        # after an event the test observes rather than raced against a stopwatch.
        give_up = time.monotonic() + 60
        while not Path(gate).exists() and time.monotonic() < give_up:
            time.sleep(0.01)
    cwd = argv[argv.index("--cd") + 1] if "--cd" in argv else Path.cwd()
    target = os.environ.get("FAKE_CODEX_WRITE")
    if target:
        path = Path(cwd) / target
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as fh:
            content_file = os.environ.get("FAKE_CODEX_WRITE_CONTENT_FILE")
            content = (
                Path(content_file).read_text(encoding="utf-8")
                if content_file
                else os.environ.get("FAKE_CODEX_WRITE_CONTENT", "changed\n")
            )
            fh.write(content)
    if "--output-last-message" in argv:
        _write_answer(Path(argv[argv.index("--output-last-message") + 1]))
    sys.stdout.write(os.environ.get("FAKE_CODEX_EVENTS", _DEFAULT_EVENTS))
    sys.stderr.write(os.environ.get("FAKE_CODEX_STDERR", ""))
    return int(os.environ.get("FAKE_CODEX_EXIT", "0"))


if __name__ == "__main__":
    raise SystemExit(main())
