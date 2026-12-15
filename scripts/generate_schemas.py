"""Generate portable input and dashboard schemas from the Python contracts."""

import json

from formir.evals.models import EvalReport, GoldenCase, HumanLabel
from formir.paths import project_root


def main() -> int:
    destination = project_root() / "evals" / "schemas"
    destination.mkdir(parents=True, exist_ok=True)
    for name, model in (
        ("golden", GoldenCase), ("human_label", HumanLabel), ("report", EvalReport),
    ):
        contents = json.dumps(model.model_json_schema(), ensure_ascii=True, indent=2)
        (destination / f"{name}.schema.json").write_text(contents + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
