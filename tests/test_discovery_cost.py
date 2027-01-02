"""Wire-size ratchet for tools/list, per profile.

The least-capable realistic client preloads every tool definition, so the serialized
catalog is a per-session token tax. The budget is a ceiling equal to the last deliberate
measurement, so any growth fails; the measurement is kept beside it so a failure message
shows the drift. Raising a budget is a reviewed decision — say why in the PR body, and in
the ledger in docs/DISCOVERY-BUDGET.md, which also records past measurement methods.

What this ratchet does and does not cover, scoped against captured host evidence rather
than assumed. It bounds the TOKEN COST of discovery. It is not a measure of first-call
success, and a green run here is no evidence that an agent picks the right tool.

The preloading client this budget is written for is real but is not universal. Codex CLI
0.153.4 preloads the catalog, so the tax is paid per session there. Claude Code 2.1.263
does not: it defers MCP tool definitions behind a ToolSearch lookup, so the wire size is a
smaller tax on that host than the budget assumes
(docs/host-captures/install-smoke/claude-code/2.1.263/notes.md). The budget stays the
worst-case ceiling for the clients that do preload.

What is measured: the `tools/list` result body a real `amicus.server` stdio subprocess
writes for a legacy handshake-era (2025-11-25) client, byte for byte (`manifest.tools_list_wire`
takes the `result` text straight off the response line, never re-serialized). That body is the
plain result, with no cache envelope and no serverInfo `_meta`; the modern 2026-07-28 body (now
negotiated by Codex CLI 0.180.0, docs/host-captures/codex/0.180.0/) adds those (~150 bytes) and
orders keys differently, and is not measured. The ratchet stays in bytes so CI
never depends on a tokenizer. The token figures are reference-encoding counts
of that same wire text from `python -m amicus.manifest --measure --tokens` (tiktoken
0.14.0; `uv sync --group measure`), NOT the count any host or backend bills: neither
encoding is Claude Code's or Codex CLI's tokenizer.
"""

from __future__ import annotations

import pytest
from tests.conftest import spawned_server_env

from amicus import manifest

MEASURED: dict[str, int] = {
    "all": 149733,
    "codex": 149741,
    "codex-pi": 149733,
    "claude": 149733,
}
# The budget is a literal, not MEASURED rounded up to the next kilobyte as it was until
# 2026-09-14. The rounding left up to 1 KB of growth per bucket that no PR had to own, and
# three such accumulations are recorded (448 and 12 bytes in docs/DISCOVERY-BUDGET.md, and
# the 97 bytes between the schema-29 measurement and 114780, the consume-result wording of
# #94 that landed after it), each noticed only when the next deliberate raise re-measured.
# Any growth now fails until a PR raises BUDGET and says why; a shrink passes and shows as
# drift against MEASURED. Raising one means re-measuring and moving both.
BUDGET: dict[str, int] = {
    "all": 149733,
    "codex": 149741,
    "codex-pi": 149733,
    "claude": 149733,
}


@pytest.mark.parametrize("profile", sorted(manifest.PROFILES))
def test_tools_list_wire_size_budget(profile):
    size = manifest.tools_list_bytes(profile, env=spawned_server_env())
    assert size <= BUDGET[profile], (
        f"[{profile}] tools/list is {size} bytes (target {MEASURED[profile]}), over the "
        f"{BUDGET[profile]} budget. Compact a description or schema, or raise the budget "
        "deliberately."
    )


def test_measured_values_are_real():
    assert all(n > 0 for n in MEASURED.values())


@pytest.mark.parametrize("profile", sorted(manifest.PROFILES))
def test_the_budget_admits_no_unreviewed_growth(profile):
    """The negative control for the ratchet: one byte over the last deliberate measurement
    is over budget. A budget above MEASURED is exactly the unreviewed headroom the old
    rounding gave away, so raising one means re-measuring and moving both."""
    assert BUDGET[profile] == MEASURED[profile], (
        f"[{profile}] BUDGET {BUDGET[profile]} leaves {BUDGET[profile] - MEASURED[profile]} "
        f"bytes of headroom over MEASURED {MEASURED[profile]}"
    )
    assert MEASURED[profile] + 1 > BUDGET[profile]
