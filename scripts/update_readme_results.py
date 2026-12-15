"""Validate evaluation provenance and update the README benchmark section."""

from __future__ import annotations

import argparse
from pathlib import Path
import re

from formir.evals.reporting import load_latest_report, render_markdown
from formir.paths import project_root

START_MARKER = "<!-- FORMIR_EVAL_RESULTS_START -->"
END_MARKER = "<!-- FORMIR_EVAL_RESULTS_END -->"
PATTERN = re.compile(
    rf"{re.escape(START_MARKER)}.*?{re.escape(END_MARKER)}",
    re.DOTALL,
)
EMPTY_BLOCK = "No live evaluation results have been generated yet."


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, help="Results directory (defaults to evals/results)")
    parser.add_argument("--readme", type=Path, help="README path (defaults to README.md)")
    options = parser.parse_args(argv)

    root = project_root()
    results_dir = options.results or (root / "evals" / "results")
    readme_path = options.readme or (root / "README.md")
    text = readme_path.read_text(encoding="utf-8")
    if PATTERN.search(text) is None:
        raise SystemExit("README.md is missing FORMIR_EVAL_RESULTS markers")

    report = load_latest_report(results_dir)
    if report is None or report.manifest.mode != "live":
        replacement = f"{START_MARKER}\n{EMPTY_BLOCK}\n{END_MARKER}"
        status = "No live evaluation report found; preserved empty benchmark notice."
    else:
        rendered = render_markdown(report).strip()
        replacement = f"{START_MARKER}\n{rendered}\n{END_MARKER}"
        status = f"Updated README.md with live evaluation report {report.manifest.run_id}."

    updated = PATTERN.sub(lambda _match: replacement, text, count=1)
    readme_path.write_text(updated, encoding="utf-8", newline="\n")
    print(status)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
