#!/usr/bin/env python
"""Measure how much of an MCP server's `instructions` codex shows the model, at zero spend (#837).

`initialize` gives a host the whole text, and says nothing about what the host then shows the
model. This reads that off the wire instead, stage by stage:

    * a fake Responses server on 127.0.0.1 stands in for the model, exactly as in
      `capture_codex_wire_tools.py`: codex runs in a scratch HOME and CODEX_HOME that must
      report logged out, with an environment that keeps PATH and nothing else, and the same
      server is the run's refusing proxy. No request leaves the machine for a model;
    * the MCP server is this script itself (`--serve`), registered under the name `amicus`.
      Its instructions, tool description, parameter description and output-schema description
      are rulers: text whose characters spell their own offset, so a cut's position reads off
      what survives, and a whole copy is told from a cut one by exact comparison;
    * the fake model's turns are scripted. On a code-mode model it runs `exec` with JavaScript
      that inspects `ALL_TOOLS`; on a classic model it issues a `tool_search` call. Either way
      the next request carries what codex answered, and that is what gets measured.

Stages: `first` is the first request, before any tool use; `lookup` is the request after the
model looks the server's tools up; `direct` calls a tool with no lookup first.

`--amicus-bin PATH` adds two runs against a real `amicus-mcp` (started `--no-serve-skill`)
on the code-mode model: one counts, tool by tool, the descriptions that hold the server's
whole instructions, and one prints every description at once, to see whether codex cuts the
answer. Only free discovery happens: no amicus tool is called.

Positive control. "The first request holds no whole copy of the instructions" is a negative,
and the same detector must be able to say yes: it does, on the `lookup` stage of the same
model. If `lookup` does not find a whole copy either, the report says the negative is
unverified instead of reporting it.

Nothing of a request is kept but numbers and booleans.
The only prompt is a literal of `check_backend_compat.py`, over stdin (AGENTS.md rule 18).
The scripted turns assume the tool-call shapes codex 0.180.0 accepts; a run that does not
reach the expected number of requests, or whose scripted action left no sign that it worked,
is reported as such, never read as an absence.

Usage:
    uv run python scripts/probe_codex_instructions_visibility.py [--bin codex]
        [--code-model SLUG] [--classic-model SLUG] [--amicus-bin PATH] [--out FILE]

Exit codes:
    0  every run reached its expected stage and its scripted action worked
    1  at least one run did not
    2  stopped before running: the binary's bundled catalog could not be read
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
import threading
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any
from urllib.parse import urlsplit

from pydantic import Field

from amicus.backends.codex import contract as codex_contract

if TYPE_CHECKING:  # pragma: no cover
    from collections.abc import Callable, Iterator
    from types import ModuleType


def _load_compat() -> ModuleType:
    """`check_backend_compat.py`, for its scratch-home isolation and login guard, loaded by
    path because `scripts/` is not a package."""
    if "check_backend_compat" in sys.modules:
        return sys.modules["check_backend_compat"]
    path = Path(__file__).with_name("check_backend_compat.py")
    spec = importlib.util.spec_from_file_location("check_backend_compat", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["check_backend_compat"] = module
    spec.loader.exec_module(module)
    return module


LOOPBACK = "127.0.0.1"
SERVER_NAME = "amicus"
NAMESPACE = f"mcp__{SERVER_NAME}"
TOOL = "probe_free"
END_MARKER = "END OF RULER INSTRUCTIONS"
DESC_END, PARAM_END, OUT_MARK, RESULT_MARK = "DESC_END", "PARAM_END", "OUT_MARK", "RESULT_MARK"
INSTRUCTIONS_LENGTH = 4400
ELLIPSIS = "..."

# --- the rulers ------------------------------------------------------------------------------


def ruler(length: int, tag: str = "") -> str:
    """`length` characters with no whitespace, where the four digits at offset i spell i.
    A `tag` replaces the first characters, so two rulers are told apart."""
    body = "".join(f"{i:04d}" for i in range(0, length + 4, 4))[:length]
    return (tag + body[len(tag) :])[:length]


def instructions(length: int, newline_at: int | None = None, multibyte: int = 0) -> str:
    """The served instructions: a ruler, then a blank line, then END_MARKER. `newline_at`
    puts one newline at that offset, and `multibyte` makes the first characters two-byte."""
    text = ruler(length)
    if multibyte:
        text = "é" * multibyte + text[multibyte:]
    if newline_at is not None:
        text = text[:newline_at] + "\n" + text[newline_at + 1 :]
    return f"{text}\n\n{END_MARKER}"


TOOL_DESCRIPTION = ruler(1800, "D") + DESC_END
PARAM_DESCRIPTION = ruler(600, "P") + PARAM_END
OUTPUT_DESCRIPTION = OUT_MARK + ruler(200, "O")


def serve(length: int, newline_at: int | None, multibyte: int) -> None:  # pragma: no cover
    """The ruler MCP server, over stdio. Imported lazily: only this mode needs FastMCP."""
    from fastmcp import FastMCP  # noqa: PLC0415

    output_schema = {
        "type": "object",
        "properties": {
            "ok": {"type": "boolean"},
            "findings": {
                "type": "array",
                "items": {"type": "string"},
                "description": OUTPUT_DESCRIPTION,
            },
        },
        "required": ["ok", "findings"],
    }
    app = FastMCP(name=SERVER_NAME, instructions=instructions(length, newline_at, multibyte))

    @app.tool(name=TOOL, description=TOOL_DESCRIPTION, output_schema=output_schema)
    def probe_free(
        detail: Annotated[str, Field(description=PARAM_DESCRIPTION)] = "summary",
    ) -> dict[str, Any]:
        return {"ok": True, "findings": [RESULT_MARK, detail]}

    del probe_free
    app.run()


# --- reading a request -----------------------------------------------------------------------


def strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from strings(item)


def namespace_description(body: Any) -> str | None:
    """The description on the server's line of codex's deferred-namespace list, or None when
    the request has no such line. A line with no description gives ""."""
    prefix = f"- {NAMESPACE}"
    for text in strings(body):
        if "Deferred tool namespaces" not in text:
            continue
        for line in text.splitlines():
            if line == prefix:
                return ""
            if line.startswith(prefix + ": "):
                return line[len(prefix) + 2 :]
    return None


def holds(texts: list[str], needle: str) -> bool:
    """Whether `needle` appears whole in any text, as itself or as the body of a JSON string:
    a code-mode lookup prints `JSON.stringify` output, where a newline is the two characters
    backslash and n."""
    escaped = json.dumps(needle, ensure_ascii=False)[1:-1]
    return any(needle in text or escaped in text for text in texts)


def first_facts(body: Any, served: str) -> dict[str, Any]:
    """What the first request shows of `served`."""
    shown = namespace_description(body)
    texts = list(strings(body))
    facts: dict[str, Any] = {
        "namespace_line": shown is not None,
        "whole_copy_anywhere": holds(texts, served),
        # The last line of what was served, whichever server served it.
        "end_marker_anywhere": holds(texts, served.splitlines()[-1]),
    }
    if shown is not None:
        kept = shown.removesuffix(ELLIPSIS)
        facts |= {
            "shown_chars": len(shown),
            "shown_bytes": len(shown.encode()),
            "ellipsis": shown.endswith(ELLIPSIS) and shown != served.split("\n", 1)[0],
            "kept_chars": len(kept),
            "kept_is_prefix": served.startswith(kept),
        }
    return facts


def presence(body_or_item: Any, served: str) -> dict[str, bool]:
    """Which of the server's texts appear, whole, anywhere in a request or one of its items."""
    texts = list(strings(body_or_item))
    return {
        "instructions_whole": holds(texts, served),
        "tool_description_whole": holds(texts, TOOL_DESCRIPTION),
        "param_description_whole": holds(texts, PARAM_DESCRIPTION),
        "output_description_whole": holds(texts, OUTPUT_DESCRIPTION),
        "tool_result": holds(texts, RESULT_MARK),
    }


def later_facts(after: str, body: Any, served: str) -> dict[str, Any]:
    """What a request after the first shows. Presence is read off the whole request, so a
    text codex carries outside its answer (in `tools`, in `instructions`, in an earlier input
    item) is still found; lengths, the count and the truncation note are read off the last
    input item, which is codex's answer to the scripted call."""
    items = body.get("input") if isinstance(body, dict) else None
    last = items[-1] if isinstance(items, list) and items else None
    texts = list(strings(last))
    if after == "count":
        return count_facts(texts, served)
    if after == "entry":
        return entry_facts(texts)
    answer_chars = sum(len(t) for t in texts)
    if after == "dump":
        return {
            "answer_chars": answer_chars,
            "truncated_by_host": any(TRUNCATION_NOTE in t for t in texts),
            "tools_listed": any(f"{NAMESPACE}__" in t for t in texts),
        }
    return presence(body, served) | {"answer_chars": answer_chars}


def count_facts(texts: list[str], served: str) -> dict[str, Any]:
    """COUNT_JS's answer, reduced: how many tool descriptions there are, how many hold the
    whole instructions, and how long they are."""
    for text in texts:
        start = text.find("[[")
        if start < 0:
            continue
        try:
            rows = json.loads(text[start:])
        except ValueError:
            continue
        lengths = [int(row[0]) for row in rows]
        return {
            "tools": len(rows),
            "with_whole_instructions": sum(1 for row in rows if row[1] is True),
            "description_chars_total": sum(lengths),
            "description_chars_max": max(lengths, default=0),
            "instructions_chars": len(served),
        }
    return {"tools": None}


def entry_facts(texts: list[str]) -> dict[str, Any]:
    """ENTRY_JS's answer, reduced: what one `ALL_TOOLS` entry is made of, and where in it the
    parameter description sits relative to the instructions."""
    for text in texts:
        start = text.find("[")
        if start < 0:
            continue
        try:
            fields, only, outside, instructions_at, param_at = json.loads(text[start:])
        except ValueError:
            continue
        return {
            "fields": int(fields),
            "only_name_and_description": only is True,
            "param_description_outside_description": outside is True,
            "instructions_before_param_description": 0 <= instructions_at < param_at,
        }
    return {"fields": None}


# --- the fake model --------------------------------------------------------------------------

_USAGE = {
    "input_tokens": 0,
    "input_tokens_details": None,
    "output_tokens": 0,
    "output_tokens_details": None,
    "total_tokens": 0,
}
FINAL_ITEM = {
    "type": "message",
    "role": "assistant",
    "id": "msg_amicus_probe",
    "content": [{"type": "output_text", "text": "OK"}],
}


def exec_item(javascript: str) -> dict[str, Any]:
    """A code-mode model's `exec` call, in the shape codex 0.180.0 accepts."""
    return {
        "type": "custom_tool_call",
        "id": "ctc_amicus_probe",
        "call_id": "call_amicus_probe",
        "name": "exec",
        "namespace": "functions",
        "input": javascript,
        "status": "completed",
    }


def tool_search_item(query: str) -> dict[str, Any]:
    """A classic model's client-executed `tool_search` call, as codex 0.180.0 accepts it."""
    return {
        "type": "tool_search_call",
        "id": "ts_amicus_probe",
        "call_id": "call_amicus_probe",
        "execution": "client",
        "status": "completed",
        "arguments": {"query": query, "limit": 8},
    }


# The JavaScript prints every description the server's tools carry, as a real lookup would.
LOOKUP_JS = f"text(JSON.stringify(ALL_TOOLS.filter(t => t.name.startsWith('{NAMESPACE}__'))))"
# Counted inside the sandbox, so the answer stays small however long the descriptions are.
COUNT_JS = (
    "const I = %s; text(JSON.stringify(ALL_TOOLS"
    f".filter(t => t.name.startsWith('{NAMESPACE}__'))"
    ".map(t => [t.description.length, t.description.includes(I)])))"
)
# What one entry is made of: whether a parameter can be read without the description that
# carries the instructions. Answered as numbers and booleans, so no field's text is kept.
ENTRY_JS = (
    f"const t = ALL_TOOLS.filter(t => t.name.startsWith('{NAMESPACE}__'))[0];"
    " const k = Object.keys(t);"
    " const rest = JSON.stringify(k.filter(x => x !== 'description').map(x => t[x]));"
    " text(JSON.stringify([k.length,"
    " k.length === 2 && k.includes('name') && k.includes('description'),"
    f" rest.includes('{PARAM_END}'),"
    f" t.description.indexOf('{END_MARKER}'), t.description.indexOf('{PARAM_END}')]))"
)
TRUNCATION_NOTE = "Warning: truncated output"
DIRECT_JS = f"const r = await tools.{NAMESPACE}__{TOOL}({{}}); text(JSON.stringify(r));"


def _turn(item: dict[str, Any], number: int) -> bytes:
    events = (
        {"type": "response.created", "response": {"id": f"resp_{number}"}},
        {"type": "response.output_item.done", "item": item},
        {"type": "response.completed", "response": {"id": f"resp_{number}", "usage": _USAGE}},
    )
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()


class FakeModel:
    """A loopback Responses endpoint and refusing proxy for one run. `script` is the item the
    model answers each request with, in order, then FINAL_ITEM; `reduce` turns each request
    into the facts kept, and the request itself is dropped."""

    def __init__(self, script: list[dict[str, Any]], reduce: Callable[[int, Any], Any]) -> None:
        self.facts: list[Any] = []
        self.outbound: set[str] = set()
        facts, outbound, lock = self.facts, self.outbound, threading.Lock()

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                pass

            def _empty(self, status: int) -> None:
                self.send_response(status)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def _refuse(self, host: str) -> None:
                with lock:
                    outbound.add(host)
                self._empty(403)

            def do_CONNECT(self) -> None:
                self._refuse(self.path.rsplit(":", 1)[0])

            def _proxied(self) -> bool:
                """A plain-HTTP request sent through this server as a proxy names an absolute
                URI. It is outbound, whatever its path, and never a model turn."""
                if self.path.startswith(("http://", "https://")):
                    self._refuse(urlsplit(self.path).hostname or "?")
                    return True
                return False

            def do_GET(self) -> None:
                if not self._proxied():
                    self._empty(404)

            def do_POST(self) -> None:
                if self._proxied():
                    return
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                if not urlsplit(self.path).path.endswith("/responses"):
                    self._empty(404)
                    return
                try:
                    body = json.loads(raw)
                except ValueError:
                    body = None
                with lock:
                    number = len(facts) + 1
                    facts.append(reduce(number, body))
                del raw, body  # nothing of the request outlives its reduction
                item = script[number - 1] if number <= len(script) else FINAL_ITEM
                out = _turn(item, number)
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

        self._server = ThreadingHTTPServer((LOOPBACK, 0), Handler)
        self.url = f"http://{LOOPBACK}:{self._server.server_address[1]}"
        self._thread = threading.Thread(
            target=self._server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
        )

    def __enter__(self) -> FakeModel:
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._server.shutdown()
        self._server.server_close()

    def proxy_env(self) -> dict[str, str]:
        loopback = f"{LOOPBACK},localhost"
        env = {name: self.url for name in ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY")}
        env |= {name.lower(): value for name, value in env.items()}
        return env | {"NO_PROXY": loopback, "no_proxy": loopback}


# --- one run ---------------------------------------------------------------------------------


@dataclass
class Case:
    """One codex run: which instructions the server serves, which model, and the script."""

    name: str
    model: str
    length: int = INSTRUCTIONS_LENGTH
    newline_at: int | None = None
    multibyte: int = 0
    script: list[dict[str, Any]] = field(default_factory=list)
    # A real server instead of the ruler: its command, and the instructions it serves.
    command: str | None = None
    real_instructions: str = ""
    after: str = "presence"  # how the requests after the first are reduced
    # The fact every request after the first must hold for the scripted action to have
    # worked. Without it a failed call that codex reports back to the model, and the model
    # answers, would read as a stage reached with nothing there.
    proof: str | None = None

    @property
    def served(self) -> str:
        if self.command is not None:
            return self.real_instructions
        return instructions(self.length, self.newline_at, self.multibyte)

    @property
    def expected_requests(self) -> int:
        return len(self.script) + 1


def config_toml(case: Case, url: str, catalog: Path) -> str:
    command = case.command or sys.executable
    serve_args = [str(Path(__file__).resolve()), "--serve", "--length", str(case.length)]
    if case.newline_at is not None:
        serve_args += ["--newline-at", str(case.newline_at)]
    if case.multibyte:
        serve_args += ["--multibyte", str(case.multibyte)]
    if case.command is not None:
        serve_args = ["--no-serve-skill"]
    return (
        f'model = "{case.model}"\n'
        'model_provider = "amicus_probe"\n'
        f"model_catalog_json = {json.dumps(str(catalog))}\n\n"
        "[model_providers.amicus_probe]\n"
        'name = "amicus instructions probe"\n'
        f'base_url = "{url}/v1"\n'
        'wire_api = "responses"\n'
        "request_max_retries = 0\n"
        "stream_max_retries = 0\n\n"
        f"[mcp_servers.{SERVER_NAME}]\n"
        f"command = {json.dumps(command)}\n"
        f"args = {json.dumps(serve_args)}\n"
        # Without it `codex exec` refuses an MCP call that would need interactive approval.
        'default_tools_approval_mode = "approve"\n'
    )


def run_case(binary: str, case: Case, catalog_text: str) -> dict[str, Any]:
    compat = _load_compat()
    served = case.served

    def reduce(number: int, body: Any) -> Any:
        if number == 1:
            return first_facts(body, served)
        return later_facts(case.after, body, served)

    with compat.Scratch() as scratch, FakeModel(case.script, reduce) as model:
        guard = scratch.run([binary, *codex_contract.LOGIN_STATUS_ARGS])
        if not compat.logged_out(guard):
            return {"case": case.name, "status": "not-run", "detail": "login guard did not pass"}
        catalog = scratch.tmp / "catalog.json"
        catalog.write_text(catalog_text)
        (scratch.codex_home / "config.toml").write_text(config_toml(case, model.url, catalog))
        scratch.env |= model.proxy_env()
        run = scratch.run(
            [binary, "exec", "--skip-git-repo-check", "--json", "--sandbox", "read-only", "-"],
            stdin_text=compat.SYNTHETIC_PROMPT,
        )
        facts, outbound = list(model.facts), sorted(model.outbound)
    # A first request with no namespace line means the ruler server never came up, and then
    # nothing the run shows is about the server.
    reached = (
        len(facts) == case.expected_requests
        and run.exit_code == 0
        and not run.timed_out
        and bool(facts[0]["namespace_line"])
    )
    acted = worked(case, facts[1:])
    result: dict[str, Any] = {} if acted or not reached else {"detail": f"no {case.proof}"}
    return result | {
        "case": case.name,
        "model": case.model,
        "served_chars": len(served),
        "status": "ok" if reached and acted else "incomplete",
        "requests": len(facts),
        "expected_requests": case.expected_requests,
        "exit_code": run.exit_code,
        "outbound": outbound,
        "first": facts[0] if facts else None,
        "after": facts[1:],
    }


def worked(case: Case, after: list[dict[str, Any]]) -> bool:
    """Whether every request after the first holds the case's proof that its scripted action
    worked. This is separate from what the action then showed: a lookup that worked and
    carried no instructions is a measurement, and one that failed is not."""
    return case.proof is None or all(fact.get(case.proof) for fact in after)


def amicus_cases(code_model: str, command: str, served: str) -> list[Case]:
    return [
        Case(
            "amicus-count",
            code_model,
            script=[exec_item(COUNT_JS % json.dumps(served))],
            command=command,
            real_instructions=served,
            after="count",
            proof="tools",
        ),
        Case(
            "amicus-dump",
            code_model,
            script=[exec_item(LOOKUP_JS)],
            command=command,
            real_instructions=served,
            after="dump",
            proof="tools_listed",
        ),
    ]


def cases(code_model: str, classic_model: str) -> list[Case]:
    cut = [
        Case("cut-ascii", code_model, length=1000),
        Case("cut-multibyte", code_model, length=1000, multibyte=100),
        Case("cut-newline-at-100", code_model, length=1000, newline_at=100),
        Case("cut-newline-at-300", code_model, length=1000, newline_at=300),
        *(Case(f"cut-length-{n}", code_model, length=n) for n in (247, 250, 251)),
        Case("first-classic", classic_model),
    ]
    looked_up = "tool_description_whole"
    search = tool_search_item(f"{SERVER_NAME} probe")
    entry = Case(
        "entry-code-mode", code_model, script=[exec_item(ENTRY_JS)], after="entry", proof="fields"
    )
    staged = [
        entry,
        Case("lookup-code-mode", code_model, script=[exec_item(LOOKUP_JS)], proof=looked_up),
        Case("direct-code-mode", code_model, script=[exec_item(DIRECT_JS)], proof="tool_result"),
        Case("lookup-classic", classic_model, script=[search], proof=looked_up),
    ]
    return cut + staged


# --- report ----------------------------------------------------------------------------------


def describe(results: list[dict[str, Any]]) -> list[str]:
    lines: list[str] = []
    for r in results:
        head = f"{r['case']} [{r.get('model', '?')}] {r['status']}"
        if r["status"] != "ok":
            listed = (r.get("first") or {}).get("namespace_line")
            lines.append(
                f"{head}: {r.get('requests')} of {r.get('expected_requests')} requests, "
                f"exit {r.get('exit_code')}, namespace line={listed} {r.get('detail', '')}".rstrip()
            )
            continue
        first = r["first"]
        lines.append(
            f"{head}: served {r['served_chars']}, first request shows {first['shown_chars']} "
            f"chars ({first['shown_bytes']} bytes), kept {first['kept_chars']}, "
            f"ellipsis={first['ellipsis']}, prefix={first['kept_is_prefix']}, "
            f"whole copy={first['whole_copy_anywhere']}"
        )
        lines += [
            f"    request {n}: " + ", ".join(f"{k}={v}" for k, v in sorted(after.items()))
            for n, after in enumerate(r["after"], start=2)
        ]
    by_case = {r["case"]: r for r in results if r["status"] == "ok"}
    for stage, model_case in (
        ("lookup-code-mode", "cut-ascii"),
        ("lookup-classic", "first-classic"),
    ):
        lookup, first = by_case.get(stage), by_case.get(model_case)
        if first is None:
            continue
        if first["first"]["whole_copy_anywhere"]:
            lines.append(
                f"control [{first['model']}]: the first request holds a whole copy, so there "
                "is no absence to verify"
            )
            continue
        seen = bool(lookup and lookup["after"] and lookup["after"][0]["instructions_whole"])
        lines.append(
            f"control [{first['model']}]: the detector found a whole copy at lookup, so its "
            "absence from the first request is a measurement"
            if seen
            else f"control [{first['model']}]: no whole copy was found at lookup either, so "
            "its absence from the first request is UNVERIFIED"
        )
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("--serve", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--length", type=int, default=INSTRUCTIONS_LENGTH, help=argparse.SUPPRESS)
    parser.add_argument("--newline-at", type=int, default=None, help=argparse.SUPPRESS)
    parser.add_argument("--multibyte", type=int, default=0, help=argparse.SUPPRESS)
    parser.add_argument("--bin", default="codex")
    parser.add_argument("--code-model", default="gpt-6.3-astra")
    parser.add_argument("--classic-model", default="gpt-5.5")
    parser.add_argument("--amicus-bin", help="a real amicus-mcp to add the amicus runs for")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    if args.serve:  # pragma: no cover
        serve(args.length, args.newline_at, args.multibyte)
        return 0
    compat = _load_compat()
    with compat.Scratch() as scratch:
        version = scratch.run([args.bin, "--version"]).stdout.strip()
        bundled = scratch.run([args.bin, "debug", "models", "--bundled"])
    try:
        models = json.loads(bundled.stdout)["models"]
        modes = {m["slug"]: m.get("tool_mode") for m in models}
    except (ValueError, KeyError, TypeError):
        print(f"could not read the bundled catalog of {args.bin}", file=sys.stderr)
        return 2
    print(f"{version}")
    for slug in (args.code_model, args.classic_model):
        print(f"model {slug}: tool_mode={modes.get(slug, 'not in the bundled catalog')}")
    todo = cases(args.code_model, args.classic_model)
    if args.amicus_bin:
        from amicus.server import CAPABILITY_SUMMARY  # noqa: PLC0415

        todo += amicus_cases(args.code_model, args.amicus_bin, CAPABILITY_SUMMARY)
    results = [run_case(args.bin, case, bundled.stdout) for case in todo]
    print("\n".join(describe(results)))
    if args.out:
        args.out.write_text(json.dumps({"version": version, "results": results}, indent=2) + "\n")
    return 0 if all(r["status"] == "ok" for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
