"""Publish complete evaluation artifacts and read the latest validated summary."""

from __future__ import annotations

from datetime import datetime
from html import escape
from pathlib import Path
import re
from typing import TypeVar
from uuid import uuid4

from pydantic import TypeAdapter, ValidationError

from .models import AblationRow, CaseResult, EvalReport, FaultResult, Rate

_RUN_ID = re.compile(r"[\w-]{1,128}", re.ASCII)
_ABLATIONS = TypeAdapter(tuple[AblationRow, ...])
Model = TypeVar("Model", CaseResult, FaultResult)


def _text(value: object) -> str:
    return escape(" ".join(str(value).splitlines()), quote=False).replace("|", "&#124;")


def _percentage(rate: Rate) -> str:
    if rate.value is None:
        return f"Unavailable ({rate.numerator}/{rate.denominator})"
    return f"{rate.value:.1%} ({rate.numerator}/{rate.denominator})"


def _kappa(agreement) -> str:
    if agreement.kappa is None:
        return agreement.reason or "Unavailable"
    return f"{agreement.kappa:.3f} ({agreement.pairs} pairs)"


def _table(headings, rows):
    yield "| " + " | ".join(headings) + " |"
    yield "| " + " | ".join("---" for _ in headings) + " |"
    for row in rows:
        yield "| " + " | ".join(map(_text, row)) + " |"


def render_markdown(report: EvalReport) -> str:
    manifest = report.manifest
    mode = (
        "Fixture-based validation. These results describe a deterministic offline run."
        if manifest.mode == "fixture"
        else "Live provider evaluation."
    )
    lines = [
        "# FormIR evaluation",
        "",
        mode,
        "",
        f"- Run identifier `{_text(manifest.run_id)}`",
        f"- Completed at `{_text(manifest.finished_at)}`",
        f"- Provider and model `{_text(manifest.provider)}` / `{_text(manifest.model)}`",
        f"- Golden cases {manifest.cases}",
        f"- Dataset SHA-256 `{_text(manifest.dataset_sha256)}`",
        "",
        "## Ablation results",
        "",
    ]
    variants = tuple(row.name for row in report.ablations)
    metrics = tuple(dict.fromkeys(key for row in report.ablations for key in row.metrics))
    rows = [
        (
            metric.replace("_", " ").capitalize(),
            *(
                _percentage(row.metrics[metric]) if metric in row.metrics else "Unavailable"
                for row in report.ablations
            ),
        )
        for metric in metrics
    ]
    rows.extend(
        (
            ("Cases", *(row.cases for row in report.ablations)),
            ("Mean latency (ms)", *(f"{row.mean_latency_ms:.2f}" for row in report.ablations)),
            ("Tokens", *(row.tokens if row.tokens is not None else "Unavailable" for row in report.ablations)),
        )
    )
    lines.extend(_table(("Metric", *variants), rows))
    fault_summary = report.fault_injection
    lines.extend(
        ("", "## Cascading error containment", "", f"Overall CECR {_percentage(fault_summary.overall_cecr)}.", "")
    )
    lines.extend(
        _table(
            ("Fault", "Repaired", "Quarantined", "Escaped", "Inconclusive", "Inapplicable", "CECR"),
            (
                (
                    row.fault,
                    row.repaired,
                    row.quarantined,
                    row.escaped,
                    row.inconclusive,
                    row.inapplicable,
                    _percentage(row.cecr),
                )
                for row in fault_summary.classes
            ),
        )
    )
    lines.extend(("", "## Judge agreement", ""))
    lines.extend(
        _table(
            ("Dimension", "Cohen's kappa with human labels", "Synthetic calibration fixtures"),
            (
                (row.dimension, _kappa(row.human), _kappa(row.synthetic_fixture))
                for row in report.calibration.dimensions
            ),
        )
    )
    return "\n".join((*lines, ""))


def _write_jsonl(path: Path, rows: tuple[Model, ...]) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        for item in rows:
            stream.write(item.model_dump_json() + "\n")


def _write_text(path: Path, value: str) -> None:
    path.write_text(value, encoding="utf-8", newline="\n")


def write_report(
    results_dir: Path,
    report: EvalReport,
    cases: tuple[CaseResult, ...],
    faults: tuple[FaultResult, ...],
) -> Path:
    """Write the report files, then publish the run directory."""

    run_id = report.manifest.run_id
    if _RUN_ID.fullmatch(run_id) is None:
        raise ValueError("Evaluation run identifier is invalid")
    results_dir.mkdir(parents=True, exist_ok=True)
    destination = results_dir / run_id
    if destination.exists():
        raise FileExistsError(f"Evaluation run {run_id} already exists")
    staging = results_dir / f".formir-eval-{uuid4().hex}"
    staging.mkdir()
    try:
        _write_text(staging / "manifest.json", report.manifest.model_dump_json(indent=2) + "\n")
        _write_jsonl(staging / "cases.jsonl", cases)
        _write_text(staging / "ablations.json", _ABLATIONS.dump_json(report.ablations, indent=2).decode() + "\n")
        _write_text(staging / "fault_injection.json", report.fault_injection.model_dump_json(indent=2) + "\n")
        _write_text(staging / "calibration.json", report.calibration.model_dump_json(indent=2) + "\n")
        _write_text(staging / "summary.json", report.model_dump_json(indent=2) + "\n")
        _write_text(staging / "summary.md", render_markdown(report))
        # Detailed fault outcomes remain available alongside case records.
        _write_jsonl(staging / "faults.jsonl", faults)
        staging.rename(destination)
    finally:
        if staging.exists():
            for artifact in staging.iterdir():
                artifact.unlink()
            staging.rmdir()
    return destination


def load_latest_report(results_path: Path) -> EvalReport | None:
    """Select the newest valid published report by its UTC completion timestamp."""

    if not results_path.is_dir():
        return None
    latest = None
    latest_key = None
    for published in results_path.iterdir():
        if published.name.startswith(".") or not published.is_dir():
            continue
        try:
            report = EvalReport.model_validate_json((published / "summary.json").read_bytes())
            if report.manifest.run_id != published.name:
                continue
            finished = datetime.fromisoformat(report.manifest.finished_at)
            if finished.tzinfo is None:
                continue
        except (OSError, ValidationError, ValueError):
            continue
        key = (finished, report.manifest.run_id)
        if latest_key is None or key > latest_key:
            latest_key = key
            latest = report
    return latest
