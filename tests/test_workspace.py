"""ADR 0003: explicit workspace_root → handshake-era roots → invalid_workspace_root; the
server cwd only under the operator opt-in, always disclosed."""

from __future__ import annotations

import logging
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import anyio
import pytest
from fastmcp import Client, Context, FastMCP
from mcp.shared.exceptions import MCPError, NoBackChannelError
from mcp.types import ClientCapabilities, Implementation, InitializeRequestParams
from mcp_types import CONNECTION_CLOSED, METHOD_NOT_FOUND, REQUEST_TIMEOUT

from amicus import obs
from amicus.orchestration import workspace as ws
from amicus.schemas.params import WORKSPACE_REASONS, WORKSPACE_SCOPE


def test_explicit_root_wins_and_is_checked_against_roots(tmp_path):
    inside = tmp_path / "repo"
    inside.mkdir()
    res = ws.resolve(str(inside), [str(tmp_path)], allow_cwd=False)
    assert (res.path, res.source, res.error_code) == (
        str(inside.resolve()),
        "param",
        None,
    )
    outside = ws.resolve(str(inside), ["/somewhere/else"], allow_cwd=False)
    assert outside.error_code == "workspace_outside_roots" and outside.path is None
    assert ws.resolve("relative/path", [], allow_cwd=False).error_code == "invalid_workspace_root"
    assert (
        ws.resolve(str(tmp_path / "missing"), [], allow_cwd=False).error_code
        == "invalid_workspace_root"
    )


def test_roots_then_refusal_then_opt_in_cwd(tmp_path):
    res = ws.resolve(None, [str(tmp_path)], allow_cwd=False)
    assert (res.path, res.source) == (str(tmp_path.resolve()), "roots")
    refused = ws.resolve(None, [], allow_cwd=False)
    assert refused.error_code == "invalid_workspace_root" and (
        "workspace_root" in (refused.error_detail or "")
    )
    # The repair carries the SHARED scope clause, so it cannot widen the rule back to
    # "every call" on its own and send the caller into a tool that rejects the parameter
    # (issue #40). What is pinned is that it renders from the one source, not its prose.
    assert WORKSPACE_SCOPE in (refused.error_detail or "")
    allowed = ws.resolve(None, [], allow_cwd=True, server_cwd=str(tmp_path))
    assert (allowed.path, allowed.source) == (str(tmp_path.resolve()), "cwd")
    assert ws.workspace_warning_for("cwd", "/x") and (
        ws.workspace_warning_for("param", "/x") is None
    )


class _Session:
    def __init__(self, caps, roots=None, raise_on_list=False, name=None):
        self.client_capabilities = caps
        self._roots = roots or []
        self._raise = raise_on_list
        self.client_params = (
            InitializeRequestParams(
                protocol_version="2025-11-25",
                capabilities=ClientCapabilities(),
                client_info=Implementation(name=name, version="1.0"),
            )
            if name
            else None
        )

    async def list_roots(self):
        if self._raise:
            raise RuntimeError("no back-channel")
        return SimpleNamespace(roots=[SimpleNamespace(uri=u) for u in self._roots])


class _Ctx:
    def __init__(self, session):
        self._session = session

    @property
    def session(self):
        if self._session is None:
            raise RuntimeError("no session")
        return self._session


async def test_roots_from_ctx_states():
    assert await ws.roots_from_ctx(None) == ([], "not_negotiated")
    assert await ws.roots_from_ctx(_Ctx(None)) == ([], "not_negotiated")
    assert await ws.roots_from_ctx(_Ctx(_Session(SimpleNamespace(roots=None)))) == (
        [],
        "not_negotiated",
    )
    assert await ws.roots_from_ctx(
        _Ctx(_Session(SimpleNamespace(roots=True), raise_on_list=True))
    ) == ([], "probe_failed")
    roots, source = await ws.roots_from_ctx(
        _Ctx(
            _Session(
                SimpleNamespace(roots=True),
                roots=[
                    "file:///repo%20a",
                    "file://host/x",
                    "file:///",
                    "https://x",
                    "file:///ok",
                ],
            )
        )
    )
    assert (roots, source) == (["/repo a", "/ok"], "client")


def test_client_name_from_ctx():
    assert ws.client_name_from_ctx(None) is None
    assert ws.client_name_from_ctx(_Ctx(None)) is None
    assert ws.client_name_from_ctx(_Ctx(_Session(None))) is None
    assert ws.client_name_from_ctx(_Ctx(_Session(None, name="claude-code"))) == "claude-code"


async def test_client_name_reaches_the_host_framing_from_a_real_client():
    """Regression: the SDK v2 field is `client_info` (snake_case). Reading `clientInfo`
    silently yielded None on every real connection, so host framing was always neutral."""
    from fastmcp import Client, FastMCP
    from fastmcp.server.middleware import Middleware

    from amicus.orchestration import prompts

    seen: list[str | None] = []

    class _Probe(Middleware):
        async def on_call_tool(self, context, call_next):
            seen.append(ws.client_name_from_ctx(context.fastmcp_context))
            return await call_next(context)

    app = FastMCP(name="scratch")
    app.add_middleware(_Probe())

    @app.tool(name="t", output_schema={"type": "object", "additionalProperties": True})
    async def t() -> dict:
        return {"ok": True}

    async with Client(
        app, mode="legacy", client_info={"name": "claude-code", "version": "2.1.263"}
    ) as c:
        await c.call_tool("t", {})
    assert seen == ["claude-code"]
    assert prompts.host_display_name(seen[0], None) == prompts.HOST_DISPLAY_NAMES["claude-code"]


def _patched_path(cwd):
    """A Path whose cwd() is `cwd`, bound to the resolver module only: patching
    pathlib.Path itself would also break pytest's own traceback rendering. The base is
    the concrete class (PosixPath here): subclassing `Path` itself is a 3.12+ feature."""
    return type("_Path", (type(Path()),), {"cwd": classmethod(lambda _cls: cwd())})


def _never():
    raise AssertionError("Path.cwd() was consulted on a branch it cannot decide")


def test_the_cwd_is_read_only_when_it_decides_the_outcome(tmp_path, monkeypatch):
    """Issue #170: an explicit root, a client root and the refusal never consult the
    process cwd, so a deleted cwd cannot fail a call that named its workspace."""
    monkeypatch.setattr(ws, "Path", _patched_path(_never))
    inside = tmp_path / "repo"
    inside.mkdir()
    assert ws.resolve(str(inside), [], allow_cwd=True).source == "param"
    assert ws.resolve(str(inside), [str(tmp_path)], allow_cwd=True).source == "param"
    assert (
        ws.resolve(str(inside), ["/somewhere/else"], allow_cwd=True).error_code
        == "workspace_outside_roots"
    )
    assert ws.resolve("relative/path", [], allow_cwd=True).error_code == "invalid_workspace_root"
    assert (
        ws.resolve(str(tmp_path / "missing"), [], allow_cwd=True).error_code
        == "invalid_workspace_root"
    )
    assert ws.resolve(None, [str(tmp_path)], allow_cwd=True).source == "roots"
    refused = ws.resolve(None, [], allow_cwd=False)
    assert refused.error_code == "invalid_workspace_root" and WORKSPACE_SCOPE in (
        refused.error_detail or ""
    )
    injected = ws.resolve(None, [], allow_cwd=True, server_cwd=str(tmp_path))
    assert (injected.path, injected.source) == (str(tmp_path.resolve()), "cwd")


def _gone():
    raise FileNotFoundError(2, "No such file or directory")


def test_a_deleted_cwd_is_reported_not_raised_when_the_cwd_is_needed(tmp_path, monkeypatch):
    """Issue #170: the one branch that needs the cwd reports its absence as a
    non-temporary invalid_workspace_root that names the ways out, instead of raising
    into the guard's retryable internal_error."""
    monkeypatch.setattr(ws, "Path", _patched_path(_gone))
    res = ws.resolve(None, [], allow_cwd=True)
    assert (res.path, res.source, res.error_code) == (None, None, "invalid_workspace_root")
    detail = res.error_detail or ""
    assert "no longer exists" in detail and "workspace_root" in detail and "restart" in detail
    assert WORKSPACE_SCOPE in detail
    # Positive control on the instrument: the same call with a live cwd resolves from it.
    monkeypatch.setattr(ws, "Path", _patched_path(lambda: tmp_path))
    live = ws.resolve(None, [], allow_cwd=True)
    assert (live.path, live.source) == (str(tmp_path.resolve()), "cwd")


def test_every_refusal_carries_a_published_reason_token(tmp_path, monkeypatch):
    """Issue #214: the refusals share a code or two, so each names its cause as a
    WORKSPACE_REASONS token, and every published token is one some refusal emits, so the
    vocabulary cannot drift. The prose stays in error_detail, which names no token."""
    root = tmp_path / "root"
    root.mkdir()
    other = tmp_path / "other"
    other.mkdir()
    cases = {
        "no_workspace": ws.resolve_workspace(None, [], None),
        "not_absolute": ws.resolve_workspace("relative/path", [], None),
        "not_a_directory": ws.resolve_workspace(str(tmp_path / "nope"), [], None),
        "outside_roots": ws.resolve_workspace(str(other), [str(root)], None),
        "root_not_a_directory": ws.resolve_workspace(None, [str(tmp_path / "gone")], None),
    }
    monkeypatch.setattr(ws, "Path", _patched_path(_gone))
    cases["cwd_gone"] = ws.resolve(None, [], allow_cwd=True)
    for reason, res in cases.items():
        assert (res.path, res.reason) == (None, reason), reason
        assert res.error_detail and reason not in res.error_detail, reason
    assert set(cases) == set(WORKSPACE_REASONS)
    # Control: a resolution that succeeds carries no reason at all.
    assert ws.resolve_workspace(str(root), [str(root)], None).reason is None


def test_vanished_reason_names_the_source_that_supplied_the_directory():
    """#248: a workspace that resolved and then vanished is reported with the token whose
    correction fits its source; the cwd opt-in is the server's own directory, not a
    workspace_root the caller passed, so it is cwd_gone rather than not_a_directory."""
    assert ws.vanished_reason("roots") == "root_not_a_directory"
    assert ws.vanished_reason("param") == "not_a_directory"
    assert ws.vanished_reason("cwd") == "cwd_gone"
    assert {ws.vanished_reason(s) for s in ("roots", "param", "cwd")} <= set(WORKSPACE_REASONS)


def _git(cwd, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, env=env)


def _repo_with_worktree(tmp_path):
    main = tmp_path / "main"
    main.mkdir()
    _git(main, "init", "-q")
    _git(
        main,
        "-c",
        "user.email=t@t.co",
        "-c",
        "user.name=t",
        "commit",
        "-q",
        "--allow-empty",
        "-m",
        "i",
    )
    wt = tmp_path / "wt"
    _git(main, "worktree", "add", "-q", "--detach", str(wt), "HEAD")
    return main.resolve(), wt.resolve()


def test_a_linked_worktree_names_its_rooted_checkout(tmp_path):
    """#267: a workspace_root refused as outside the roots, but in a linked worktree of a
    checkout inside them, names that checkout, from the worktree or any directory in it."""
    main, wt = _repo_with_worktree(tmp_path)
    (wt / "sub").mkdir()
    assert ws.linked_worktree_checkout(str(wt), [str(main)]) == str(main)
    assert ws.linked_worktree_checkout(str(wt / "sub"), [str(main)]) == str(main)
    # The checkout must lie inside a root, not merely exist.
    assert ws.linked_worktree_checkout(str(wt), [str(tmp_path / "elsewhere")]) is None
    # A main checkout and a plain directory are not linked worktrees.
    assert ws.linked_worktree_checkout(str(main), [str(main)]) is None
    assert ws.linked_worktree_checkout(str(tmp_path), [str(main)]) is None


def test_a_forged_worktree_link_is_not_believed(tmp_path):
    """The link must hold both ways: a `.git` file naming the rooted repo's worktree gitdir
    does not make a directory that gitdir's worktree, and malformed links fail closed."""
    main, wt = _repo_with_worktree(tmp_path)
    forged = tmp_path / "forged"
    forged.mkdir()
    (forged / ".git").write_text((wt / ".git").read_text())
    assert ws.linked_worktree_checkout(str(forged), [str(main)]) is None
    gitdir = Path((wt / ".git").read_text().removeprefix("gitdir:").strip())
    for name, body in (("commondir", b"\xff\xfe"), ("commondir", b"../.." + b" " * 5000)):
        (gitdir / name).write_bytes(body)
        assert ws.linked_worktree_checkout(str(wt), [str(main)]) is None, body[:4]
    # A common dir that is missing, or is a bare repository's, names no checkout.
    (main / "bare.git").mkdir()
    for common in ("../../../nowhere/.git", "../../../bare.git"):
        (gitdir / "commondir").write_text(common)
        assert ws.linked_worktree_checkout(str(wt), [str(tmp_path)]) is None, common
    (gitdir / "commondir").write_text("../..\n")
    assert ws.linked_worktree_checkout(str(wt), [str(main)]) == str(main)  # control
    # git reads a .git file only through its `gitdir:` prefix.
    link = (wt / ".git").read_text()
    (wt / ".git").write_text(link.removeprefix("gitdir:"))
    assert ws.linked_worktree_checkout(str(wt), [str(main)]) is None
    (wt / ".git").write_text(link)
    (wt / ".git").unlink()
    (wt / ".git").symlink_to(forged / ".git")
    assert ws.linked_worktree_checkout(str(wt), [str(main)]) is None


def test_a_gitdir_outside_the_common_worktrees_directory_is_not_believed(tmp_path):
    """Copilot on #285: a directory can hold its own metadata with a matching backlink and
    a `commondir` naming a rooted checkout's `.git`, and share no commits with it. git keeps
    a linked worktree's gitdir at `<common>/worktrees/<name>`, so nothing else qualifies."""
    main, wt = _repo_with_worktree(tmp_path)
    forged = tmp_path / "forged"
    meta = forged / "meta"
    meta.mkdir(parents=True)
    (forged / ".git").write_text(f"gitdir: {meta}\n")
    (meta / "gitdir").write_text(f"{forged / '.git'}\n")
    (meta / "commondir").write_text(f"{main / '.git'}\n")
    assert ws.linked_worktree_checkout(str(forged), [str(main)]) is None
    assert ws.linked_worktree_checkout(str(wt), [str(main)]) == str(main)  # control


def test_a_symlink_loop_in_a_link_fails_closed(tmp_path):
    """Copilot on #285: Path.resolve() raises RuntimeError on a symlink loop on Python 3.11
    and 3.12, which would turn the refusal into an internal error instead of no hint."""
    main, _wt = _repo_with_worktree(tmp_path)
    loop = tmp_path / "loop"
    loop.mkdir()
    (loop / "a").symlink_to(loop / "b")
    (loop / "b").symlink_to(loop / "a")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / ".git").write_text(f"gitdir: {loop / 'a' / 'x'}\n")
    assert ws.linked_worktree_checkout(str(outside), [str(main)]) is None


def test_a_resolution_error_anywhere_yields_no_hint(tmp_path, monkeypatch):
    """Every resolution failure, whatever the Python version raises for it, is no hint."""
    main, wt = _repo_with_worktree(tmp_path)
    real = Path.resolve

    def boom(self, *a, **kw):
        if self.name in {"commondir", ".."} or str(self).endswith(".."):
            raise RuntimeError("Symlink loop")
        return real(self, *a, **kw)

    monkeypatch.setattr(Path, "resolve", boom)
    assert ws.linked_worktree_checkout(str(wt), [str(main)]) is None


async def test_roots_probe_on_a_2026_connection_is_not_negotiated():
    """#653: a 2026-07-28 connection forbids server-initiated requests, so `roots/list`
    raises `NoBackChannelError` even when the client advertises roots. That is the
    protocol, not a failed probe; a 2025-11-25 client on the same app still answers."""
    app = FastMCP("roots-era-probe")

    @app.tool
    async def probe(ctx: Context) -> dict:
        roots, source = await ws.roots_from_ctx(ctx)
        return {"roots": roots, "source": source}

    async with Client(app, roots=["file:///repo"], mode="legacy") as legacy:
        assert legacy.protocol_version == "2025-11-25"
        out = (await legacy.call_tool("probe", {})).structured_content
        assert out == {"roots": ["/repo"], "source": "client"}
    async with Client(app, roots=["file:///repo"]) as modern:
        assert modern.protocol_version == "2026-07-28"
        out = (await modern.call_tool("probe", {})).structured_content
        assert out == {"roots": [], "source": "not_negotiated"}


# --- #666 / #667: the roots probe's deadline and its failure log ----------------------------

_HOSTILE = "evil\n2026-01-01 WARNING amicus: forged /Users/secret"


class _ProbeSession(_Session):
    """Advertises roots; each list_roots call runs the next behaviour in ``plan``."""

    def __init__(self, plan, name=None):
        super().__init__(SimpleNamespace(roots=True), name=name)
        self._plan = list(plan)

    async def list_roots(self):
        step = self._plan.pop(0)
        if step == "hang":
            await anyio.sleep_forever()
        if isinstance(step, BaseException):
            raise step
        return SimpleNamespace(roots=[SimpleNamespace(uri=u) for u in step])


@pytest.fixture
def probe_log(monkeypatch):
    """Capture the probe logger's formatted records through the production formatter."""
    monkeypatch.setattr(ws, "_WARNED_PROBE_FAILURES", set())
    records: list[logging.LogRecord] = []
    handler = logging.Handler(level=logging.DEBUG)
    handler.emit = records.append
    logger = logging.getLogger(ws.__name__)
    old_level = logger.level
    logger.setLevel(logging.DEBUG)
    logger.addHandler(handler)
    formatter = obs.PolicyFormatter("%(levelname)s %(message)s")
    yield lambda: [formatter.format(r) for r in records]
    logger.removeHandler(handler)
    logger.setLevel(old_level)


async def test_a_failed_probe_logs_fixed_labels_and_nothing_the_peer_wrote(probe_log):
    session = _ProbeSession([RuntimeError(_HOSTILE)], name=_HOSTILE)
    assert await ws.roots_from_ctx(_Ctx(session)) == ([], "probe_failed")
    (line,) = probe_log()
    assert line.startswith("WARNING ")
    assert "reason=exception" in line and "error_type=RuntimeError" in line
    assert "client=unknown" in line
    assert "evil" not in line and "forged" not in line and "/Users" not in line


@pytest.mark.parametrize(
    ("code", "label"),
    [
        (METHOD_NOT_FOUND, "method_not_found"),
        (REQUEST_TIMEOUT, "request_timeout"),
        (CONNECTION_CLOSED, "connection_closed"),
        (-31999, "mcp_error"),
    ],
)
async def test_an_mcp_error_logs_its_code_as_a_fixed_label(probe_log, code, label):
    exc = MCPError(code=code, message=_HOSTILE, data={"path": "/Users/secret"})
    session = _ProbeSession([exc], name="claude-code")
    assert await ws.roots_from_ctx(_Ctx(session)) == ([], "probe_failed")
    (line,) = probe_log()
    assert f"reason={label}" in line and "client=Claude Code" in line
    assert "evil" not in line and "secret" not in line


async def test_a_repeated_failure_warns_once_then_logs_at_debug(probe_log):
    session = _ProbeSession([RuntimeError("x"), RuntimeError("y")])
    await ws.roots_from_ctx(_Ctx(session))
    await ws.roots_from_ctx(_Ctx(session))
    assert [line.split()[0] for line in probe_log()] == ["WARNING", "DEBUG"]


async def test_no_capability_no_back_channel_and_empty_roots_log_nothing(probe_log):
    assert await ws.roots_from_ctx(_Ctx(_Session(SimpleNamespace(roots=None)))) == (
        [],
        "not_negotiated",
    )
    no_channel = _ProbeSession([NoBackChannelError("roots/list")])
    assert await ws.roots_from_ctx(_Ctx(no_channel)) == ([], "not_negotiated")
    assert await ws.roots_from_ctx(_Ctx(_ProbeSession([[]]))) == ([], "client")
    assert probe_log() == []


async def test_a_peer_that_never_replies_fails_the_probe_within_the_deadline(
    probe_log, monkeypatch
):
    monkeypatch.setattr(ws, "ROOTS_PROBE_TIMEOUT_SECONDS", 0.05)
    with anyio.fail_after(5):
        assert await ws.roots_from_ctx(_Ctx(_ProbeSession(["hang"]))) == ([], "probe_failed")
    (line,) = probe_log()
    assert "reason=deadline_exceeded" in line


async def test_a_transport_timeout_is_not_reported_as_the_probe_deadline(probe_log):
    session = _ProbeSession([TimeoutError()])
    assert await ws.roots_from_ctx(_Ctx(session)) == ([], "probe_failed")
    (line,) = probe_log()
    assert "reason=transport_timeout" in line and "error_type=TimeoutError" in line


async def test_cancellation_from_outside_the_probe_propagates(probe_log):
    returned = []
    with anyio.move_on_after(0.05) as scope:
        returned.append(await ws.roots_from_ctx(_Ctx(_ProbeSession(["hang"]))))
    assert scope.cancelled_caught and returned == []
    assert probe_log() == []


async def test_a_later_probe_on_the_same_session_can_succeed(probe_log, monkeypatch):
    monkeypatch.setattr(ws, "ROOTS_PROBE_TIMEOUT_SECONDS", 0.05)
    session = _ProbeSession(["hang", ["file:///repo"]])
    assert await ws.roots_from_ctx(_Ctx(session)) == ([], "probe_failed")
    assert await ws.roots_from_ctx(_Ctx(session)) == (["/repo"], "client")
