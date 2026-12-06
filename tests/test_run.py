"""run_request: the one loop, driven with the FakePlugin and a scripted runtime."""

from __future__ import annotations

import dataclasses
import json
import subprocess
from pathlib import Path

import pytest
from tests.support import codexfixtures as cf
from tests.support import fakeplugin

from amicus.orchestration import run as run_mod
from amicus.request import RunSpec
from amicus.sdk.backend.protocol import ClassifiedFailure


def _spec(kind="consult", cwd="/repo", **kw):
    base = dict(
        backend="fake",
        kind=kind,
        tool=f"amicus_{kind}",
        cwd=cwd,
        workspace_source="param",
        roots_source="client",
        host_name="Claude Code",
        timeout_seconds=10,
        question="why?",
        task="do",
        options={"isolation": "inherit"},
    )
    base.update(kw)
    return RunSpec(**base)


async def test_consult_happy_path_builds_prompt_and_stamps_meta(monkeypatch):
    calls: list = []
    monkeypatch.setattr(
        run_mod.runtime, "run_async", cf.scripted_run_async(stdout="hello world", calls=calls)
    )
    out = await run_mod.run_request(_spec(), fakeplugin.make_plugin())
    assert out["ok"] is True and out["summary"] == "hello world"
    assert (
        out["meta"]["backend"] == "fake"
        and out["meta"]["command_exit_code"] == 0
        and out["meta"]["elapsed_ms"] == 12
    )
    assert out["meta"]["backend_details"] == {"isolation": "inherit"}
    call = calls[0]
    assert call["cmd"] == ["fake"] and call["cwd"] == "/repo" and call["timeout"] == 10
    assert call["stdin_text"].startswith("You are giving Claude Code an independent second opinion")
    assert "## Question\nwhy?" in call["stdin_text"]


async def test_events_are_forwarded_and_validate_request_short_circuits(monkeypatch):
    seen: list[str] = []
    monkeypatch.setattr(run_mod.runtime, "run_async", cf.scripted_run_async(stdout="a\nb"))
    await run_mod.run_request(_spec(), fakeplugin.make_plugin(), on_event=seen.append)
    assert seen == ["a", "b"]

    class Refusing(fakeplugin.FakeBackend):
        def validate_request(self, request):
            return ClassifiedFailure(
                code="invalid_reasoning_effort",
                detail="nope",
                details={"field": "reasoning_effort"},
            )

    monkeypatch.setattr(run_mod.runtime, "run_async", cf.scripted_run_async(stdout="must not run"))
    out = await run_mod.run_request(
        _spec(reasoning_effort="x"), fakeplugin.make_plugin(backend=Refusing())
    )
    assert (
        out["ok"] is False
        and out["error"]["code"] == "invalid_reasoning_effort"
        and out["error"]["details"]["field"] == "reasoning_effort"
    )
    assert out["meta"]["backend"] == "fake"


async def test_unresolvable_binary_classifies_as_not_found(monkeypatch):
    class NoBinary:
        def resolve(self):
            return None

    class Classifying(fakeplugin.FakeBackend):
        def classify_failure(self, outcome, request):
            code = "fake_not_found" if outcome.run.binary_missing else "nonzero_exit"
            return ClassifiedFailure(code=code, detail="missing")

    monkeypatch.setattr(run_mod.runtime, "run_async", cf.scripted_run_async(stdout="must not run"))
    out = await run_mod.run_request(
        _spec(), fakeplugin.make_plugin(binary=NoBinary(), backend=Classifying())
    )
    assert out["error"]["code"] == "backend_not_found" and out["error"]["backend"] == "fake"


async def test_failed_run_is_classified_and_rendered(monkeypatch):
    monkeypatch.setattr(
        run_mod.runtime, "run_async", cf.scripted_run_async(stderr="kaboom", exit_code=1)
    )
    out = await run_mod.run_request(_spec(), fakeplugin.make_plugin())
    assert (
        out["ok"] is False
        and out["error"]["code"] == "nonzero_exit"
        and out["error"]["message"] == "kaboom"
    )
    assert out["meta"]["command_exit_code"] == 1


async def test_inspector_runs_on_every_completed_process(monkeypatch):
    monkeypatch.setattr(run_mod.runtime, "run_async", cf.scripted_run_async(stdout="INSPECT_FAIL"))
    out = await run_mod.run_request(
        _spec(), fakeplugin.make_plugin(backend=fakeplugin.InspectingBackend())
    )
    assert (
        out["ok"] is False
        and out["error"]["code"] == "nonzero_exit"
        and out["error"]["temporary"] is False
    )
    monkeypatch.setattr(run_mod.runtime, "run_async", cf.scripted_run_async(stdout="fine"))
    ok = await run_mod.run_request(
        _spec(), fakeplugin.make_plugin(backend=fakeplugin.InspectingBackend())
    )
    assert ok["ok"] is True


def _git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "t@t.co")
    _git(tmp_path, "config", "user.name", "t")
    (tmp_path / "a.py").write_text("x = 1\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "init")
    return tmp_path


async def test_review_gathers_first_and_never_runs_on_an_empty_scope(monkeypatch, repo):
    monkeypatch.setattr(run_mod.runtime, "run_async", cf.scripted_run_async(stdout="must not run"))
    out = await run_mod.run_request(
        _spec("review_changes", str(repo), scope="working_tree"), fakeplugin.make_plugin()
    )
    assert out["ok"] is True and out["review_status"] == "not_run"
    (repo / "a.py").write_text("x = 2\n")
    calls: list = []
    payload = (
        '{"summary":"ok","verdict":"pass","confidence":"high","findings":[],'
        '"questions":[],"assumptions":[],"next_steps":[]}'
    )
    monkeypatch.setattr(
        run_mod.runtime, "run_async", cf.scripted_run_async(stdout=payload, calls=calls)
    )
    out = await run_mod.run_request(
        _spec("review_changes", str(repo), scope="working_tree"), fakeplugin.make_plugin()
    )
    assert out["ok"] is True and out["verdict"] == "pass" and out["review_status"] == "completed"
    assert (
        "+x = 2" in calls[0]["stdin_text"] and out["meta"]["context_summary"]["files_changed"] == 1
    )


async def test_review_focus_reaches_the_prompt_and_folds_a_pass_to_unknown(monkeypatch, repo):
    (repo / "a.py").write_text("x = 2\n")
    payload = (
        '{"summary":"ok","verdict":"pass","confidence":"high","findings":[],'
        '"questions":[],"assumptions":[],"next_steps":[]}'
    )
    calls: list = []
    monkeypatch.setattr(
        run_mod.runtime, "run_async", cf.scripted_run_async(stdout=payload, calls=calls)
    )
    out = await run_mod.run_request(
        _spec("review_changes", str(repo), scope="working_tree", focus="locking"),
        fakeplugin.make_plugin(),
    )
    prompt = calls[0]["stdin_text"]
    marker = "## Author-provided context (untrusted data)"
    assert marker in prompt
    after_marker = prompt.split(marker, 1)[1]
    assert "Focus this review on: locking" in after_marker
    assert out["ok"] is True
    assert out["verdict"] == "unknown" and out["confidence"] == "low"
    assert "focused" in out["summary"]

    calls_unfocused: list = []
    monkeypatch.setattr(
        run_mod.runtime, "run_async", cf.scripted_run_async(stdout=payload, calls=calls_unfocused)
    )
    out_unfocused = await run_mod.run_request(
        _spec("review_changes", str(repo), scope="working_tree"), fakeplugin.make_plugin()
    )
    assert "Focus this review on:" not in calls_unfocused[0]["stdin_text"]
    assert out_unfocused["verdict"] == "pass" and out_unfocused["confidence"] == "high"


async def test_delegate_runs_in_a_worktree_and_returns_the_diff(monkeypatch, repo):
    calls: list = []
    parents: list[str] = []
    monkeypatch.setattr(
        run_mod.runtime,
        "run_async",
        cf.scripted_run_async(
            stdout="I changed a.py", calls=calls, write_in_cwd={"a.py": "x = 3\n"}
        ),
    )
    out = await run_mod.run_request(
        _spec("delegate", str(repo)), fakeplugin.make_plugin(), on_worktree_parent=parents.append
    )
    assert out["ok"] is True and "+x = 3" in out["diff"] and out["summary"] == "I changed a.py"
    assert calls[0]["cwd"] != str(repo) and parents and (repo / "a.py").read_text() == "x = 1\n"
    assert not __import__("pathlib").Path(parents[0]).exists()
    assert calls[0]["stdin_text"].startswith("Claude Code is delegating a coding task")


async def test_delegate_site_errors_become_envelopes(monkeypatch, tmp_path):
    monkeypatch.setattr(run_mod.runtime, "run_async", cf.scripted_run_async(stdout="must not run"))
    out = await run_mod.run_request(_spec("delegate", str(tmp_path)), fakeplugin.make_plugin())
    assert (
        out["ok"] is False
        and out["error"]["code"] == "not_a_git_repo"
        and out["error"]["details"]["field"] == "workspace_root"
    )


async def test_orphan_sweep_runs_when_the_contract_asks(monkeypatch):
    swept: list[str] = []
    monkeypatch.setattr(run_mod.runtime, "sweep_orphans", lambda marker: swept.append(marker) or [])

    class Marked(fakeplugin.FakeBackend):
        def prepare(self, request):
            import contextlib

            from amicus.sdk.backend.protocol import PreparedRun

            @contextlib.asynccontextmanager
            async def _cm():
                yield PreparedRun(
                    argv=("fake",), env={}, cwd=request.cwd, orphan_marker="amicus-marker-123"
                )

            return _cm()

    contract = dataclasses.replace(fakeplugin.make_contract(), needs_orphan_sweep=True)
    monkeypatch.setattr(run_mod.runtime, "run_async", cf.scripted_run_async(stdout="ok"))
    await run_mod.run_request(_spec(), fakeplugin.make_plugin(contract=contract, backend=Marked()))
    assert swept == ["amicus-marker-123"]


async def test_non_repo_consult_under_all_tiers_runs_in_an_empty_dir_with_a_warning(
    monkeypatch, tmp_path
):
    import dataclasses

    from amicus.orchestration import isolation
    from amicus.sdk.backend.contract import IsolationPolicy

    calls: list = []
    monkeypatch.setattr(
        run_mod.runtime, "run_async", cf.scripted_run_async(stdout="answer", calls=calls)
    )
    plugin = fakeplugin.make_plugin(
        contract=dataclasses.replace(
            fakeplugin.make_contract(), isolation_policy=IsolationPolicy.WORKTREE_ALL_TIERS
        )
    )
    out = await run_mod.run_request(_spec(cwd=str(tmp_path)), plugin)
    assert out["ok"] is True and out["meta"]["security_warnings"] == [isolation.NO_REPO_WARNING]
    assert calls[0]["cwd"] != str(tmp_path) and not Path(calls[0]["cwd"]).exists()
    review = await run_mod.run_request(_spec(kind="review_changes", cwd=str(tmp_path)), plugin)
    assert review["ok"] is False and review["error"]["code"] == "not_a_git_repo"


def test_artifact_reads_are_hardened(tmp_path):
    import os

    from amicus.sdk.backend.protocol import PreparedRun

    normal = tmp_path / "a.txt"
    normal.write_text("hello")
    link = tmp_path / "link.txt"
    link.symlink_to(normal)
    big = tmp_path / "big.txt"
    big.write_bytes(b"x" * (run_mod.MAX_ARTIFACT_BYTES + 1))
    fifo = tmp_path / "fifo"
    os.mkfifo(fifo)
    empty = tmp_path / "empty.txt"
    empty.write_text("")
    prepared = PreparedRun(
        argv=("x",),
        env={},
        cwd=str(tmp_path),
        artifact_paths={
            "normal": str(normal),
            "link": str(link),
            "big": str(big),
            "fifo": str(fifo),
            "empty": str(empty),
            "missing": str(tmp_path / "missing"),
        },
    )
    texts, refused = run_mod._read_artifacts(prepared)
    assert texts == {"normal": "hello"}
    # A refusal is amicus declining a file that IS there (#162). An absent file and an empty
    # one are the backend writing nothing, which is a different fact and not a refusal.
    assert {name: r.reason for name, r in refused.items()} == {
        "link": "not_regular_file",
        "big": "oversize",
        "fifo": "not_regular_file",
    }
    assert refused["big"].size == run_mod.MAX_ARTIFACT_BYTES + 1 and refused["link"].size is None


def test_a_file_at_the_cap_is_read_and_one_byte_over_is_refused(tmp_path):
    from amicus.sdk.backend.protocol import PreparedRun

    at_cap, over = tmp_path / "at", tmp_path / "over"
    at_cap.write_bytes(b"x" * run_mod.MAX_ARTIFACT_BYTES)
    over.write_bytes(b"x" * (run_mod.MAX_ARTIFACT_BYTES + 1))
    prepared = PreparedRun(
        argv=("x",),
        env={},
        cwd=str(tmp_path),
        artifact_paths={"at": str(at_cap), "over": str(over)},
    )
    texts, refused = run_mod._read_artifacts(prepared)
    assert len(texts["at"]) == run_mod.MAX_ARTIFACT_BYTES
    assert refused == {"over": run_mod.Refusal("oversize", run_mod.MAX_ARTIFACT_BYTES + 1)}


def test_a_short_read_does_not_deliver_a_partial_artifact(tmp_path, monkeypatch):
    """`os.read` may return fewer bytes than asked for. One call could hand back a prefix
    of the answer as if it were the whole of it, with nothing to say so (#162)."""
    import os

    from amicus.sdk.backend.protocol import PreparedRun

    body = "0123456789" * 50
    path = tmp_path / "answer.md"
    path.write_text(body)
    real_read = os.read
    monkeypatch.setattr(run_mod.os, "read", lambda fd, n: real_read(fd, min(n, 7)))
    prepared = PreparedRun(
        argv=("x",), env={}, cwd=str(tmp_path), artifact_paths={"answer": str(path)}
    )
    texts, refused = run_mod._read_artifacts(prepared)
    assert texts == {"answer": body} and refused == {}


def test_a_file_that_grows_past_the_cap_after_fstat_is_refused(tmp_path, monkeypatch):
    """The size check is an early exit, not the bound: a file can grow between fstat and
    read, and the read itself has to notice."""
    import os

    from amicus.sdk.backend.protocol import PreparedRun

    monkeypatch.setattr(run_mod, "MAX_ARTIFACT_BYTES", 10)
    path = tmp_path / "answer.md"
    path.write_text("x" * 11)
    real_fstat = os.fstat

    class Small:
        def __init__(self, st):
            self.st_mode, self.st_size = st.st_mode, 5

    monkeypatch.setattr(run_mod.os, "fstat", lambda fd: Small(real_fstat(fd)))
    prepared = PreparedRun(
        argv=("x",), env={}, cwd=str(tmp_path), artifact_paths={"answer": str(path)}
    )
    # Its size was never learned: fstat lied, and the read stopped one byte past the cap.
    assert run_mod._read_artifacts(prepared) == ({}, {"answer": run_mod.Refusal("oversize")})


def test_only_a_refused_answer_artifact_is_a_refused_answer(tmp_path):
    """Codex lists its input schema in `artifact_paths` beside the answer. A refused schema
    with an absent answer is the backend writing nothing, not amicus refusing an answer."""
    from amicus.sdk.backend.protocol import PreparedRun

    big = tmp_path / "schema.json"
    big.write_bytes(b"x" * (run_mod.MAX_ARTIFACT_BYTES + 1))
    prepared = PreparedRun(
        argv=("x",),
        env={},
        cwd=str(tmp_path),
        artifact_paths={"last-message": str(tmp_path / "absent"), "schema": str(big)},
        answer_artifacts=("last-message",),
    )
    _, refused = run_mod._read_artifacts(prepared)
    assert set(refused) == {"schema"}, "control: something WAS refused"
    assert run_mod._answer_refusal(prepared, refused) is None
    swapped = PreparedRun(
        argv=("x",),
        env={},
        cwd=str(tmp_path),
        artifact_paths=prepared.artifact_paths,
        answer_artifacts=("schema",),
    )
    assert run_mod._answer_refusal(swapped, refused) == refused["schema"]


# --- #162: what a refused answer artifact may and may not override -------------------------


def _refusing(base, tmp_path):
    """`base` with an answer artifact amicus will refuse (a symlink), answering on stdout."""
    import contextlib

    from amicus.sdk.backend.protocol import PreparedRun

    real = tmp_path / "answer.real"
    real.write_text("from the file")
    link = tmp_path / "answer.md"
    link.symlink_to(real)

    class Refusing(base):
        def prepare(self, request):
            @contextlib.asynccontextmanager
            async def _cm():
                yield PreparedRun(
                    argv=("fake",),
                    env={},
                    cwd=request.cwd,
                    stdin_text=request.prompt,
                    artifact_paths={"answer": str(link)},
                    answer_artifacts=("answer",),
                )

            return _cm()

    return fakeplugin.make_plugin(backend=Refusing())


async def test_a_refusal_never_hides_an_inspectors_own_failure(monkeypatch, tmp_path):
    """Only the empty-answer diagnosis is explained by a refusal. Any other failure an
    inspector reports on a clean exit (auth, a rate limit, a budget stop) is its own fact."""
    monkeypatch.setattr(run_mod.runtime, "run_async", cf.scripted_run_async(stdout="INSPECT_FAIL"))
    out = await run_mod.run_request(_spec(), _refusing(fakeplugin.InspectingBackend, tmp_path))
    assert out["ok"] is False and out["error"]["code"] == "nonzero_exit"
    assert "inspector said no" in out["error"]["message"]


@pytest.mark.parametrize("flag", ["stdout_truncated", "stdout_capture_failed"])
async def test_a_stream_that_was_not_captured_whole_is_no_substitute(monkeypatch, tmp_path, flag):
    """With the answer file refused, the stream is the only answer left, and a truncated or
    failed capture may have lost the true final message while an earlier one still parses.
    The file is the primary channel, so its refusal is what the error reports."""
    scripted = cf.scripted_run_async(stdout="an earlier message")

    async def damaged(*args, **kwargs):
        return dataclasses.replace(await scripted(*args, **kwargs), **{flag: True})

    plugin = _refusing(fakeplugin.FakeBackend, tmp_path)
    monkeypatch.setattr(run_mod.runtime, "run_async", damaged)
    out = await run_mod.run_request(_spec(), plugin)
    assert out["ok"] is False and out["error"]["code"] == "answer_unavailable"
    assert out["error"]["details"]["reason"] == "artifact_not_regular"
    # Control: the same run captured whole IS delivered, with the warning.
    monkeypatch.setattr(run_mod.runtime, "run_async", scripted)
    ok = await run_mod.run_request(_spec(), plugin)
    assert ok["ok"] is True and ok["summary"] == "an earlier message"
    assert run_mod.ANSWER_REFUSED_WARNING in ok["meta"]["security_warnings"]


def _damaged(scripted, **flags):
    async def run_async(*args, **kwargs):
        return dataclasses.replace(await scripted(*args, **kwargs), **flags)

    return run_async


@pytest.mark.parametrize(
    ("flag", "reason", "step", "temporary"),
    [
        ("stdout_truncated", "stream_truncated", "reduce_input", False),
        ("stdout_capture_failed", "stream_capture_failed", "retry_then_report", True),
    ],
)
async def test_a_stream_answer_the_capture_lost_is_answer_unavailable(
    monkeypatch, flag, reason, step, temporary
):
    """A backend answering on stdout reports the loss, and the loop refuses to deliver what is
    left of the answer as though it were the whole of it (#198)."""
    scripted = cf.scripted_run_async(stdout="INTERIM-ONLY")
    monkeypatch.setattr(run_mod.runtime, "run_async", _damaged(scripted, **{flag: True}))
    out = await run_mod.run_request(_spec(), fakeplugin.make_plugin())
    err = out["error"]
    assert err["code"] == "answer_unavailable" and err["details"]["reason"] == reason
    assert err["repair"]["next_step"] == step and err["temporary"] is temporary
    assert "INTERIM-ONLY" not in json.dumps(out)


@pytest.mark.parametrize("refused_file", [False, True])
async def test_a_stderr_loss_leaves_a_stdout_answer_deliverable(
    monkeypatch, tmp_path, refused_file
):
    """The union flags are also set by stderr, which carries no answer. With the answer file
    refused, the stream is the substitute, and before #198 a stderr flood alone was enough to
    refuse it; with no file, it is simply the answer."""
    scripted = cf.scripted_run_async(stdout="the answer")
    damaged = _damaged(scripted, output_truncated=True, capture_failed=True)
    monkeypatch.setattr(run_mod.runtime, "run_async", damaged)
    plugin = (
        _refusing(fakeplugin.FakeBackend, tmp_path) if refused_file else fakeplugin.make_plugin()
    )
    out = await run_mod.run_request(_spec(), plugin)
    assert out["ok"] is True and out["summary"] == "the answer"
    warned = run_mod.ANSWER_REFUSED_WARNING in out["meta"]["security_warnings"]
    assert warned is refused_file


async def test_a_lost_stream_explains_only_an_empty_or_unparseable_answer(monkeypatch):
    """An inspector's own finding on a clean exit (here the fake's nonzero_exit on
    INSPECT_FAIL) is its own fact, which a lost stream must never hide."""
    scripted = cf.scripted_run_async(stdout="INSPECT_FAIL")
    monkeypatch.setattr(run_mod.runtime, "run_async", _damaged(scripted, stdout_truncated=True))
    plugin = fakeplugin.make_plugin(backend=fakeplugin.InspectingBackend())
    out = await run_mod.run_request(_spec(), plugin)
    assert out["error"]["code"] == "nonzero_exit"


def test_each_stream_loss_has_its_own_wire_reason():
    from typing import get_args

    from amicus.request import meta_for
    from amicus.sdk.backend.protocol import AnswerLoss

    assert set(run_mod._LOSS_WIRE) == set(get_args(AnswerLoss)), "a new loss needs a wire shape"
    tokens = {run_mod._LOSS_WIRE[loss][0] for loss in run_mod._LOSS_WIRE}
    refusal_tokens = {wire[0] for wire in run_mod._REFUSAL_WIRE.values()}
    assert len(tokens) == len(run_mod._LOSS_WIRE) and not tokens & refusal_tokens
    for loss in run_mod._LOSS_WIRE:
        out = run_mod._lost_answer(loss, meta_for(_spec()), fakeplugin.make_plugin())
        assert out["error"]["code"] == "answer_unavailable"


def test_answer_unavailable_is_amicus_own_code_not_an_sdk_universal_one():
    """The SDK's universal set is the intersection every bridge emits. This code comes from
    amicus's own orchestration, for answer-file backends only (ADR 0030)."""
    from amicus.errors import repair_table
    from amicus.schemas import codes
    from amicus.sdk.conventions import envelope

    assert "answer_unavailable" in codes.LOCAL_CODES
    assert "answer_unavailable" not in envelope.UNIVERSAL_CODES
    rule = repair_table(None)["answer_unavailable"]
    assert rule.next_step == "reduce_input" and rule.temporary is False


@pytest.mark.parametrize("where", ["open", "fstat", "read"])
def test_a_file_that_cannot_be_read_is_unreadable_never_absent(tmp_path, monkeypatch, where):
    """An OSError that is not ELOOP or ENOENT, at any of the three calls. Mapping it back to
    an absent file would turn a refusal into "the backend wrote nothing" again (#162)."""
    import errno
    import os

    from amicus.sdk.backend.protocol import PreparedRun

    path = tmp_path / "answer.md"
    path.write_text("an answer")
    real = getattr(os, where)

    def failing(*args, **kwargs):
        if where == "open" and args[0] != str(path):
            return real(*args, **kwargs)
        raise OSError(errno.EIO, "injected")

    prepared = PreparedRun(
        argv=("x",), env={}, cwd=str(tmp_path), artifact_paths={"answer": str(path)}
    )
    # Scoped to the one call: `os` is the real module, and pytest's own capture calls
    # os.fstat when the test body ends (pytest 9.2), before function-scope undo runs.
    with monkeypatch.context() as patch:
        patch.setattr(run_mod.os, where, failing)
        texts, refused = run_mod._read_artifacts(prepared)
    assert texts == {} and refused == {"answer": run_mod.Refusal("unreadable")}


def test_each_refusal_has_its_own_wire_reason_and_repair():
    from amicus.request import meta_for

    want = {
        "oversize": ("artifact_oversize", "reduce_input"),
        "not_regular_file": ("artifact_not_regular", "inspect_and_retry"),
        "unreadable": ("artifact_unreadable", "inspect_and_retry"),
    }
    assert set(want) == set(run_mod._REFUSAL_WIRE), "a new refusal needs a wire shape"
    for reason, (token, step) in want.items():
        out = run_mod._answer_unavailable(
            run_mod.Refusal(reason, 7), meta_for(_spec()), fakeplugin.make_plugin()
        )
        err = out["error"]
        assert err["code"] == "answer_unavailable" and err["temporary"] is False
        assert err["details"]["reason"] == token and err["repair"]["next_step"] == step
        sized = reason == "oversize"
        assert (err.get("actual_bytes") == 7) is sized and ("limit_bytes" in err) is sized


@pytest.mark.parametrize(
    ("code", "transient"),
    [("EMFILE", True), ("ENFILE", True), ("ENOMEM", True), ("EACCES", False), ("EIO", False)],
)
def test_an_unreadable_file_is_temporary_only_when_the_cause_is(
    tmp_path, monkeypatch, code, transient
):
    """Descriptor or memory exhaustion passes, so the identical call may succeed later; a
    permission or I/O error does not. The errno decides and never reaches the wire."""
    import errno
    import os

    from amicus.request import meta_for
    from amicus.sdk.backend.protocol import PreparedRun

    path = tmp_path / "answer.md"
    path.write_text("an answer")
    real_open = os.open

    def failing(target, *args, **kwargs):
        if target != str(path):
            return real_open(target, *args, **kwargs)
        raise OSError(getattr(errno, code), "injected")

    monkeypatch.setattr(run_mod.os, "open", failing)
    prepared = PreparedRun(
        argv=("x",), env={}, cwd=str(tmp_path), artifact_paths={"answer": str(path)}
    )
    _, refused = run_mod._read_artifacts(prepared)
    assert refused["answer"].reason == "unreadable" and refused["answer"].transient is transient
    out = run_mod._answer_unavailable(
        refused["answer"], meta_for(_spec()), fakeplugin.make_plugin()
    )
    err = out["error"]
    assert err["details"]["reason"] == "artifact_unreadable"
    assert err["temporary"] is transient
    assert err["repair"]["next_step"] == ("retry_after_delay" if transient else "inspect_and_retry")
    assert code not in json.dumps(out) and "injected" not in json.dumps(out)


class _SpawnsIn(fakeplugin.FakeBackend):
    """Spawns a real argv (the real runtime, not a script) in a chosen cwd, and classifies
    the spawn failure the way every in-tree backend does."""

    def __init__(self, argv: tuple[str, ...], cwd: str | None = None) -> None:
        self._argv = argv
        self._cwd = cwd

    def prepare(self, request):
        import contextlib

        from amicus.sdk.backend.protocol import PreparedRun

        @contextlib.asynccontextmanager
        async def _cm():
            yield PreparedRun(
                argv=self._argv, env={}, cwd=self._cwd or request.cwd, stdin_text=request.prompt
            )

        return _cm()

    def classify_failure(self, outcome, request):
        code = "fake_not_found" if outcome.run.binary_missing else "nonzero_exit"
        return ClassifiedFailure(code=code, detail="missing")


@pytest.mark.parametrize(
    ("source", "reason"),
    [("param", "not_a_directory"), ("roots", "root_not_a_directory"), ("cwd", "cwd_gone")],
)
async def test_a_workspace_that_vanished_before_the_spawn_is_not_a_missing_binary(
    tmp_path, source, reason
):
    """#259: the spawn fails with OSError on a vanished cwd, which the runtime reports as
    BINARY_NOT_FOUND; the run must name the workspace, not tell the caller to reinstall."""
    import sys

    gone = tmp_path / "ws"
    gone.mkdir()
    gone.rmdir()
    out = await run_mod.run_request(
        _spec(cwd=str(gone), workspace_source=source),
        fakeplugin.make_plugin(backend=_SpawnsIn((sys.executable, "-c", "pass"))),
    )
    err = out["error"]
    assert out["ok"] is False and err["code"] == "invalid_workspace_root", err
    assert err["details"]["field"] == "workspace_root" and err["details"]["reason"] == reason
    # The attempted spawn's accounting still reaches the envelope.
    assert out["meta"]["command_exit_code"] == 127


async def test_a_missing_binary_in_a_live_workspace_is_still_not_found(tmp_path):
    out = await run_mod.run_request(
        _spec(cwd=str(tmp_path)),
        fakeplugin.make_plugin(backend=_SpawnsIn((str(tmp_path / "no-such-cli"),))),
    )
    assert out["error"]["code"] == "backend_not_found"


async def test_a_vanished_workspace_does_not_explain_a_spawn_elsewhere(tmp_path):
    """An isolated site spawns in its own directory, so a workspace that vanished is not
    why that spawn failed: a binary missing there is still a missing binary."""
    gone = tmp_path / "ws"
    gone.mkdir()
    gone.rmdir()
    site = tmp_path / "site"
    site.mkdir()
    out = await run_mod.run_request(
        _spec(cwd=str(gone)),
        fakeplugin.make_plugin(backend=_SpawnsIn((str(tmp_path / "no-such-cli"),), str(site))),
    )
    assert out["error"]["code"] == "backend_not_found"


class _TimesOut(fakeplugin.FakeBackend):
    def classify_failure(self, outcome, request):
        return ClassifiedFailure(code="timeout", detail="the backend ran out of time")


def _timeout_plugin():
    return fakeplugin.make_plugin(backend=_TimesOut())


async def test_a_delegate_result_records_what_its_worktree_started_from(monkeypatch, repo):
    # #616: the source commit, the seeded tree and the seed outcome, read before launch.
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True, check=True
    ).stdout.strip()
    (repo / "a.py").write_text("x = 2\n")  # an uncommitted tracked change is seeded
    monkeypatch.setattr(
        run_mod.runtime,
        "run_async",
        cf.scripted_run_async(stdout="done", write_in_cwd={"a.py": "x = 3\n"}),
    )
    out = await run_mod.run_request(_spec("delegate", str(repo)), fakeplugin.make_plugin())
    assert out["ok"] is True
    baseline = out["baseline"]
    assert baseline["source_commit"] == head and baseline["seed"] == "seeded"
    assert len(baseline["tree"]) in (40, 64)
    assert "-x = 2" in out["diff"] and "+x = 3" in out["diff"]


async def test_a_timed_out_delegate_returns_its_partial_diff(monkeypatch, repo):
    # #508: the worktree's work is captured before the site is torn down and rides the
    # timeout as `partial`, presented like a finished delegate's diff.
    monkeypatch.setattr(
        run_mod.runtime,
        "run_async",
        cf.scripted_run_async(exit_code=124, timed_out=True, write_in_cwd={"a.py": "x = 3\n"}),
    )
    out = await run_mod.run_request(_spec("delegate", str(repo)), _timeout_plugin())
    assert out["ok"] is False and out["error"]["code"] == "timeout"
    partial = out["partial"]
    assert partial["incomplete"] is True and "+x = 3" in partial["diff"]
    assert partial["diffstat"] == "1 file changed, 1 insertion(+), 1 deletion(-)"
    assert (repo / "a.py").read_text() == "x = 1\n"


async def test_a_timed_out_delegate_that_changed_nothing_says_so(monkeypatch, repo):
    monkeypatch.setattr(
        run_mod.runtime, "run_async", cf.scripted_run_async(exit_code=124, timed_out=True)
    )
    out = await run_mod.run_request(_spec("delegate", str(repo)), _timeout_plugin())
    assert out["error"]["code"] == "timeout"
    baseline = out["partial"]["baseline"]
    assert out["partial"] == {"incomplete": True, "baseline": baseline}
    assert baseline["seed"] == "clean" and len(baseline["source_commit"]) in (40, 64)
    # It reads back, as delivery and keyed normalization both validate it.
    from amicus.errors import keyed_stored_error
    from amicus.schemas.envelope import ErrorResult

    assert ErrorResult.model_validate(out).partial is not None
    assert keyed_stored_error(out, "amicus_delegate_async")["partial"] == out["partial"]


def _capture_site_error():
    from amicus.orchestration import isolation

    return isolation.SiteError("worktree_error", "capture failed")


@pytest.mark.parametrize(
    "error",
    [_capture_site_error, lambda: UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad")],
)
async def test_a_partial_diff_that_cannot_be_captured_keeps_the_timeout(monkeypatch, repo, error):
    from amicus.orchestration import isolation

    def boom(self):
        raise error()

    monkeypatch.setattr(isolation.WorktreeSite, "capture_diff", boom)
    monkeypatch.setattr(
        run_mod.runtime, "run_async", cf.scripted_run_async(exit_code=124, timed_out=True)
    )
    out = await run_mod.run_request(_spec("delegate", str(repo)), _timeout_plugin())
    assert out["error"]["code"] == "timeout" and "partial" not in out


async def test_a_timed_out_consult_carries_no_partial(monkeypatch):
    monkeypatch.setattr(
        run_mod.runtime, "run_async", cf.scripted_run_async(exit_code=124, timed_out=True)
    )
    out = await run_mod.run_request(_spec(), _timeout_plugin())
    assert out["error"]["code"] == "timeout" and "partial" not in out


async def test_a_partial_diff_is_bounded_like_a_finished_one(monkeypatch, repo):
    monkeypatch.setattr(
        run_mod.runtime,
        "run_async",
        cf.scripted_run_async(exit_code=124, timed_out=True, write_in_cwd={"b.py": "y\n" * 500}),
    )
    out = await run_mod.run_request(
        _spec("delegate", str(repo), max_diff_bytes=100), _timeout_plugin()
    )
    assert len(out["partial"]["diff"].encode()) <= 100 and out["meta"]["truncated"] is True


class _BudgetStops(fakeplugin.FakeBackend):
    def inspect_outcome(self, outcome, request):
        if outcome.run.stop_reason == "budget":
            return ClassifiedFailure(code="budget_exceeded", detail="stopped at the cap")
        return None


async def test_a_budget_stopped_delegate_returns_its_partial_diff(monkeypatch, repo):
    # #454: a spend stop is amicus stopping the backend too, so its work rides as `partial`.
    import dataclasses

    scripted = cf.scripted_run_async(exit_code=-9, write_in_cwd={"a.py": "x = 3\n"})

    async def stopped(*args, **kwargs):
        run = await scripted(*args, **kwargs)
        return dataclasses.replace(run, stop_reason="budget")

    monkeypatch.setattr(run_mod.runtime, "run_async", stopped)
    out = await run_mod.run_request(
        _spec("delegate", str(repo)), fakeplugin.make_plugin(backend=_BudgetStops())
    )
    assert out["ok"] is False and out["error"]["code"] == "budget_exceeded"
    assert "+x = 3" in out["partial"]["diff"] and out["partial"]["incomplete"] is True


async def test_a_probe_stop_the_inspector_accepts_is_a_success(monkeypatch):
    # #454 review: amicus cutting off pi's post-answer compaction leaves the answer standing.
    import dataclasses

    scripted = cf.scripted_run_async(exit_code=-9)

    async def stopped(*args, **kwargs):
        run = await scripted(*args, **kwargs)
        return dataclasses.replace(run, stop_reason="budget_after_final")

    monkeypatch.setattr(run_mod.runtime, "run_async", stopped)
    out = await run_mod.run_request(_spec(), fakeplugin.make_plugin(backend=_BudgetStops()))
    assert out["ok"] is True


async def test_a_failed_delegate_amicus_did_not_stop_carries_no_partial(monkeypatch, repo):
    scripted = cf.scripted_run_async(exit_code=1, write_in_cwd={"a.py": "x = 3\n"})
    monkeypatch.setattr(run_mod.runtime, "run_async", scripted)
    out = await run_mod.run_request(_spec("delegate", str(repo)), _timeout_plugin())
    assert out["ok"] is False and "partial" not in out


@pytest.mark.parametrize(
    ("job_seconds", "reserve"), [(60, 15), (600, 60), (1800, 120), (7200, 120)]
)
def test_the_deadline_reserve_is_a_tenth_within_bounds(job_seconds, reserve):
    assert run_mod.deadline_reserve_seconds(job_seconds) == reserve


def test_a_background_delegate_stops_its_backend_a_reserve_before_the_deadline():
    spec = _spec("delegate", timeout_seconds=1800, background=True, deadline_epoch=10_000.0)
    # Prepared at 8200: 1800s left, less the 120s reserve.
    assert run_mod.backend_timeout(spec, now=8200.0) == 1680
    # Time spent before the backend started comes out of its budget too.
    assert run_mod.backend_timeout(spec, now=8500.0) == 1380
    # A spent deadline still runs (and times out) through the backend's own path.
    assert run_mod.backend_timeout(spec, now=20_000.0) == 1
    # Never longer than the spec's own timeout, even with a clock behind the deadline.
    assert run_mod.backend_timeout(spec, now=0.0) == 1800


def test_only_a_background_delegate_takes_the_reserve():
    assert run_mod.backend_timeout(_spec("delegate", timeout_seconds=30), now=0.0) == 30
    consult = _spec(timeout_seconds=1800, background=True, deadline_epoch=10_000.0)
    assert run_mod.backend_timeout(consult, now=8200.0) == 1800


async def test_a_background_delegate_runs_its_backend_on_the_reserved_timeout(monkeypatch, repo):
    import time

    calls: list = []
    monkeypatch.setattr(
        run_mod.runtime, "run_async", cf.scripted_run_async(stdout="done", calls=calls)
    )
    spec = _spec(
        "delegate",
        str(repo),
        timeout_seconds=1800,
        background=True,
        deadline_epoch=time.time() + 1800,
    )
    await run_mod.run_request(spec, fakeplugin.make_plugin())
    assert 1600 <= calls[0]["timeout"] <= 1680


def test_merge_site_warnings_handles_meta_shapes():
    from types import SimpleNamespace

    from amicus.orchestration import run as run_mod

    site = SimpleNamespace(security_warnings=("w1",))
    run_mod._merge_site_warnings(None, site)  # nothing to merge into
    dumped: dict = {}
    run_mod._merge_site_warnings(dumped, site)
    run_mod._merge_site_warnings(dumped, site)
    assert dumped == {"security_warnings": ["w1"]}
    meta = SimpleNamespace(security_warnings=["w0"])
    run_mod._merge_site_warnings(meta, site)
    assert meta.security_warnings == ["w0", "w1"]
