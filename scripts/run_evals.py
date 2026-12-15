"""Run FormIR evaluations and publish their reports."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

from formir.config import ConfigurationError
from formir.evals.runner import run_evals
from formir.harness.providers import ProviderError
from formir.paths import project_root


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="Use deterministic offline fixtures.")
    parser.add_argument("--judge", action="store_true", help="Request rubric ratings for each case.")
    parser.add_argument("--output", type=Path, help="Parent directory for generated reports.")
    options = parser.parse_args(argv)
    try:
        report = run_evals(
            project_root(), dry_run=options.dry_run, output=options.output, judge=options.judge
        )
    except (ConfigurationError, ProviderError) as exc:
        print(f"Evaluation failed. {exc}", file=sys.stderr)
        return 1
    except (OSError, ValueError):
        print("Evaluation failed while reading inputs or writing the report.", file=sys.stderr)
        return 1
    print(f"Published evaluation report {report.manifest.run_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
