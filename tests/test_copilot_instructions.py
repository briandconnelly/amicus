""".github/copilot-instructions.md is rendered from REVIEW.md, so every reviewer, Copilot
included, works from the same guidance; the committed copy must match the rendering."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "render_copilot_instructions.py"


def _check() -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--check"],
        capture_output=True,
        text=True,
        cwd=ROOT,
        check=False,
    )


def test_copilot_instructions_match_review_md():
    proc = _check()
    assert proc.returncode == 0, (
        f"{proc.stdout}{proc.stderr}\nrun `uv run python scripts/render_copilot_instructions.py "
        "--write` and commit .github/copilot-instructions.md"
    )


def test_check_fails_on_drift(tmp_path, monkeypatch):
    import importlib.util

    spec = importlib.util.spec_from_file_location("render_copilot_instructions", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    source, copy = tmp_path / "REVIEW.md", tmp_path / "copy.md"
    source.write_text("# guidance\n", encoding="utf-8")
    monkeypatch.setattr(module, "SOURCE", source)
    monkeypatch.setattr(module, "COPY", copy)
    assert module.main(["--write"]) == 0
    assert module.main(["--check"]) == 0
    source.write_text("# guidance, edited\n", encoding="utf-8")
    assert module.main(["--check"]) == 1
