"""Offline golden, ablation, containment, calibration, and promotion checks."""

from __future__ import annotations

import json
from pathlib import Path
from uuid import uuid4

import pytest
import yaml

from formir.evals.dataset import fixture_provider, load_dataset
from formir.evals.fault_injection import FAULTS, InjectedFault, classify, summarize_faults
from formir.evals.judge import calibrate_kappa, load_labels
from formir.evals.models import EvalReport, FaultResult, HumanLabel
from formir.evals.promote_failure import RegressionCase, RegressionEvidence, promote_failure, replay_regression
from formir.evals.reporting import load_latest_report
from formir.evals.runner import run_evals
from formir.harness.pipeline import run_pipeline
from formir.harness.tracing import JsonlTracer, NullTracer
from formir.linter.engine import lint

ROOT = Path(__file__).resolve().parents[2]
PIPE = """survey "Intake" {
  q Q1 multi(0, 2) "Select services" { 1 "Intake" 2 "Repair" }
  q Q2 numeric(1..5) "Rate ${Q1.selected}"
}
"""


def test_exact_golden_distribution_and_artifact_invariants():
    cases, _ = load_dataset(ROOT / "evals" / "golden")
    assert [case.tier for case in cases].count(1) == 10
    assert [case.tier for case in cases].count(2) == 10
    assert [case.tier for case in cases].count(3) == 10
    assert [case.tier for case in cases].count(4) == 10
    assert all(case.expected.crosstab_assertions for case in cases if case.expected.outcome == "verified")
    assert all(case.expected.ambiguity_assertions for case in cases if case.expected.outcome == "quarantined")
    assert len({case.raw_spec for case in cases}) == 40


@pytest.fixture(scope="module")
def dry_run(tmp_path_factory):
    output = tmp_path_factory.mktemp("eval-results")
    return output, run_evals(ROOT, dry_run=True, output=output)


def test_offline_ablation_outputs_are_measured_and_provenanced(dry_run):
    output, report = dry_run
    assert report.manifest.mode == "fixture"
    assert report.manifest.cases == 40
    assert len(report.manifest.dataset_sha256) == 64
    assert len(report.manifest.skill_sha256) == 3
    assert report.manifest.judge_enabled is False
    assert [row.name for row in report.ablations] == ["raw_llm", "+skills", "+lint_repair", "+stage_gates"]
    assert all(row.cases == 40 for row in report.ablations)
    full = report.ablations[-1]
    assert full.metrics["golden_case_pass"].numerator == 40
    assert full.metrics["crosstab_assertions"].denominator >= 30
    assert full.metrics["crosstab_assertions"].value == 1
    assert full.metrics["ambiguity_recall"].numerator == 10
    assert full.metrics["repair_success"].numerator >= 1
    assert report.ablations[0].metrics["repair_success"].value is None
    assert all(row.cecr.denominator > 0 for row in report.fault_injection.classes)


def test_dry_run_machine_readable_and_markdown_reports(dry_run):
    output, report = dry_run
    directory = output / report.manifest.run_id
    expected = {"manifest.json", "cases.jsonl", "ablations.json", "fault_injection.json",
                "calibration.json", "summary.json", "summary.md"}
    assert expected.issubset(path.name for path in directory.iterdir())
    assert EvalReport.model_validate_json((directory / "summary.json").read_text(encoding="utf-8")) == report
    assert load_latest_report(output) == report
    assert "Fixture-based validation" in (directory / "summary.md").read_text(encoding="utf-8")
    assert len((directory / "cases.jsonl").read_text(encoding="utf-8").splitlines()) == 160


@pytest.mark.parametrize("fault", list(FAULTS))
def test_named_fault_is_detected_on_an_applicable_fixture(fault):
    cases, _ = load_dataset(ROOT / "evals" / "golden")
    for case in cases:
        if case.expected.outcome != "verified":
            continue
        injection = InjectedFault(fault)
        run = run_pipeline(
            case.raw_spec, provider=fixture_provider(case), simulation=case.simulation,
            hooks=injection.hooks, tracer=NullTracer(),
        )
        if injection.applied:
            classified = classify(case.id, injection, run)
            assert classified.gate == (1 if fault == "dropped_screener" else 2)
            assert classified.status == "quarantined"
            assert run.simulation is None
            return
    pytest.fail(f"No fixture exercised {fault}")


def test_cecr_tracks_escapes_and_inconclusive_without_inapplicable():
    fault = "dropped_screener"
    rows = [
        FaultResult(case_id=str(index), fault=fault, status=status, expected_diagnostic=FAULTS[fault])
        for index, status in enumerate(("repaired", "quarantined", "escaped", "inconclusive", "inapplicable"))
    ]
    result = summarize_faults(rows)
    assert result.overall_cecr.model_dump() == {"numerator": 2, "denominator": 4, "value": 0.5}
    assert result.classes[0].inapplicable == 1
    assert result.classes[1].cecr.value is None


def test_calibration_matches_by_case_variant_dimension_and_labels_provenance():
    labels = load_labels(ROOT / "evals" / "human_labels.jsonl")
    assert len(labels) == 20
    fixture = calibrate_kappa(labels, {})
    assert {row.human.pairs for row in fixture.dimensions} == {0}
    assert sum(row.synthetic_fixture.pairs for row in fixture.dimensions) == 20
    dimension = "spec_fidelity"
    human = tuple(
        HumanLabel(case_id=case_id, variant="raw_llm", dimension=dimension, score=score, label_source="human")
        for case_id, score in (("one", 1), ("two", 5))
    )
    def calibration(first, second):
        keys = {("one", "raw_llm", dimension): first, ("two", "raw_llm", dimension): second}
        return calibrate_kappa(human, keys).dimensions[0].human
    assert calibration(1, 5).kappa == 1
    assert calibration(5, 1).kappa == -1
    degenerate = calibrate_kappa(human[:1], {("one", "raw_llm", dimension): 1}).dimensions[0].human
    assert degenerate.kappa is None
    assert degenerate.observed_agreement == 1


def _read_regression(path: Path) -> RegressionCase:
    return RegressionCase.model_validate_json(json.dumps(yaml.safe_load(path.read_text(encoding="utf-8"))))


def test_initial_regressions_reproduce_diagnostics():
    for path in (ROOT / "evals" / "regressions").glob("REG_00*.yaml"):
        assert replay_regression(_read_regression(path)) is True


def test_promote_failed_trace_shrinks_and_is_idempotent(tmp_path):
    source = PIPE.replace('  q Q1', '  q Q0 numeric(1..1) "Unrelated"\n  q Q1')
    run = run_pipeline(source, input_kind="formir", tracer=JsonlTracer(tmp_path / "traces"))
    result = promote_failure(run.trace_id, root=tmp_path)
    rerun = promote_failure(run.trace_id, root=tmp_path)
    case = _read_regression(Path(result.regression_path))
    assert result.created and not rerun.created
    assert rerun.regression_path == result.regression_path
    assert "Unrelated" not in case.evidence.formir
    assert replay_regression(case)
    assert "piping_and_loops.md" in Path(result.skill_patch_path).read_text(encoding="utf-8")
    assert not (tmp_path / "skills").exists()


def test_promote_rejected_evidence_redacts_and_recovers_draft(tmp_path):
    trace_id = str(uuid4())
    secret = "sk-proj-fixture-not-a-real-key"
    evidence = RegressionEvidence(
        source=f"Rejected input with OpenAI key {secret}.", formir=PIPE, diagnostics=tuple(lint(PIPE)),
        rejection_reason="The proposed wording changes the original meaning.", proposal_id="rejected-proposal",
    )
    promotion = promote_failure(trace_id, root=tmp_path, rejected=evidence)
    assert secret not in Path(promotion.regression_path).read_text(encoding="utf-8")
    draft = Path(promotion.skill_patch_path)
    draft.unlink()
    repeat = promote_failure(trace_id, root=tmp_path, rejected=evidence)
    assert not repeat.created and draft.is_file()
    with pytest.raises(ValueError, match="Invalid trace identifier"):
        promote_failure("../../outside", root=tmp_path, rejected=evidence)
