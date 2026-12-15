"""Export the FastAPI contract and generate the frontend TypeScript types."""

import argparse
import json
import os
from pathlib import Path
import subprocess
from uuid import uuid4

from formir.config import Settings
from formir.paths import project_root


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--schema", type=Path, help="Write the JSON schema only to this path")
    args = parser.parse_args()
    from formir.api.main import create_app

    contents = json.dumps(create_app(settings=Settings()).openapi(), ensure_ascii=True, indent=2) + "\n"
    if args.schema:
        args.schema.write_text(contents, encoding="utf-8")
        return 0

    root = project_root()
    frontend = root / "frontend"
    binary = frontend / "node_modules" / ".bin" / ("openapi-typescript.cmd" if os.name == "nt" else "openapi-typescript")
    if not binary.is_file():
        parser.error("Install the frontend dependencies before generating TypeScript types")
    destination = frontend / "src" / "types" / "api.generated.ts"
    destination.parent.mkdir(parents=True, exist_ok=True)
    data = root / "data"
    data.mkdir(parents=True, exist_ok=True)
    schema = data / f"openapi-{uuid4().hex}.json"
    try:
        schema.write_text(contents, encoding="utf-8")
        subprocess.run([str(binary), str(schema), "--output", str(destination)], cwd=frontend, check=True)
    finally:
        schema.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
