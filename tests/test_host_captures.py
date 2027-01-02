"""The host captures (M5 and #841): captured hosts connected to amicus with AMICUS_TASKS=1
and called the free amicus_backends; the connection line amicus logged is the evidence behind
which protocol era and task support each host version negotiates."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from mcp.types.version import MODERN_PROTOCOL_VERSIONS

CAPTURES = Path("docs/host-captures")
HOSTS = ["claude-code", "codex"]
LEGACY_CAPTURES = [
    ("claude-code", "2.1.263"),
    ("codex", "0.153.4"),
]
MODERN_TASK_CAPTURES = [
    ("codex", "0.180.0"),
]
LINE = re.compile(
    r"tools/call amicus_backends: protocol=(?P<protocol>\S+) client=(?P<client>\S+) "
    r"tasks_negotiated=(?P<tasks>True|False)$"
)


def _backends_matches(version_dir: Path) -> list[re.Match[str]]:
    assert (version_dir / "FINDINGS.md").exists()
    matches = [
        m
        for m in (
            LINE.search(line) for line in (version_dir / "connection.log").read_text().splitlines()
        )
        if m
    ]
    assert matches, f"{version_dir}: no tools/call line for amicus_backends in connection.log"
    return matches


def test_every_host_capture_dir_is_classified():
    found = {(host, p.name) for host in HOSTS for p in (CAPTURES / host).iterdir() if p.is_dir()}
    expected = set(LEGACY_CAPTURES) | set(MODERN_TASK_CAPTURES)
    assert found == expected


@pytest.mark.parametrize(("host", "version"), LEGACY_CAPTURES)
def test_each_legacy_host_capture_shows_a_handshake_era_plain_call(host: str, version: str):
    for m in _backends_matches(CAPTURES / host / version):
        assert m["protocol"] not in MODERN_PROTOCOL_VERSIONS, m.group(0)
        assert m["tasks"] == "False", m.group(0)
        assert not m["client"].startswith("unknown/"), m.group(0)


@pytest.mark.parametrize(("host", "version"), MODERN_TASK_CAPTURES)
def test_each_modern_host_capture_shows_tasks_negotiated(host: str, version: str):
    for m in _backends_matches(CAPTURES / host / version):
        assert m["protocol"] in MODERN_PROTOCOL_VERSIONS, m.group(0)
        assert m["tasks"] == "True", m.group(0)
        assert not m["client"].startswith("unknown/"), m.group(0)


def test_the_capture_regex_accepts_a_known_positive_and_rejects_a_modern_tasked_line():
    good = (
        "2026-09-07 12:00:00,000 DEBUG amicus.middleware: tools/call amicus_backends: "
        "protocol=2025-06-18 client=claude-code/2.1.263 tasks_negotiated=False"
    )
    m = LINE.search(good)
    assert m and m["protocol"] not in MODERN_PROTOCOL_VERSIONS and m["tasks"] == "False"
    modern = (
        "tools/call amicus_backends: protocol=2026-07-28 client=unknown/unknown "
        "tasks_negotiated=True"
    )
    m2 = LINE.search(modern)
    assert m2 and m2["protocol"] in MODERN_PROTOCOL_VERSIONS and m2["tasks"] == "True"
