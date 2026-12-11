"""ruff with the project's rules (pyproject.toml [tool.ruff], review step 2.5): only bug-finding rules (F, B, ASYNC,
E9), so the code must stay clean and a new warning is a real one. Runs in the upload gate too (github_sync)."""
import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

HUB = Path(__file__).resolve().parent.parent


@pytest.mark.skipif(importlib.util.find_spec("ruff") is None, reason="ruff not installed (uv sync --group dev)")
def test_ruff_is_clean():
    p = subprocess.run([sys.executable, "-m", "ruff", "check", "--output-format", "concise", "."], cwd=HUB,
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    assert p.returncode == 0, "ruff found problems (fix them, or `# noqa: CODE (why)` if intended):\n" + p.stdout[-3000:]
