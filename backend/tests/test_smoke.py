"""Pytest wrapper ensuring the full offline smoke workflow passes."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from formir.paths import project_root


def test_end_to_end_offline_smoke(tmp_path: Path) -> None:
    script_path = project_root() / "scripts" / "smoke_test.py"
    spec = importlib.util.spec_from_file_location("formir_smoke_test", script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.run_smoke(tmp_path)
