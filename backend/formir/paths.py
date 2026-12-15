"""Repository and runtime paths, independent of the shell working directory."""

from __future__ import annotations

import os
from pathlib import Path


def project_root() -> Path:
    override = os.environ.get("FORMIR_ROOT")
    return Path(override).expanduser().resolve() if override else Path(__file__).resolve().parents[2]


def state_root() -> Path:
    override = os.environ.get("FORMIR_STATE_DIR")
    return Path(override).expanduser().resolve() if override else project_root()
