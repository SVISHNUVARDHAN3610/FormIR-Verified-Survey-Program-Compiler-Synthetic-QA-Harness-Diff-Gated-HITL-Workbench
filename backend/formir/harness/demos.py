"""Versioned demo inputs and deterministic provider responses."""

from pathlib import Path
from typing import Literal

import yaml

from formir.paths import project_root

from .findings import build_offline_findings
from .models import Contract
from .providers import FixtureProvider

DEMO_IDS = ("clean", "lint_repaired", "ambiguous_quarantined")


class Demo(Contract):
    id: str
    title: str
    description: str
    source: str
    expected_status: Literal["verified", "quarantined"]
    responses: dict[str, list[dict]]

    def provider(self) -> FixtureProvider:
        return FixtureProvider({**self.responses, "synthesize": [build_offline_findings]})


def load_demo(demo_id: str, *, root: Path | None = None) -> Demo:
    if demo_id not in DEMO_IDS:
        raise ValueError("Unknown FormIR demo")
    root = project_root() / "demos" if root is None else root
    result = Demo.model_validate(yaml.safe_load((root / f"{demo_id}.yaml").read_text(encoding="utf-8")))
    if result.id != demo_id:
        raise ValueError("Demo fixture ID does not match its filename")
    return result


def list_demos(*, root: Path | None = None) -> tuple[Demo, ...]:
    return tuple(load_demo(demo_id, root=root) for demo_id in DEMO_IDS)
