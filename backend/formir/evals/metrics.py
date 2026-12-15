"""Independent assertions and rate calculations over pipeline outputs."""

from __future__ import annotations

from collections.abc import Iterable

from formir.dsl.parser import ParseError, parse
from formir.harness.findings import NumericGroundingError, verify_findings
from formir.harness.models import Run, SynthesisResponse
from formir.linter.engine import lint
from formir.linter.symbols import walk

from .models import AblationRow, CaseResult, CellAssertion, GoldenCase, JudgeScores, Rate, Variant


def rate(numerator: int, denominator: int) -> Rate:
    return Rate(numerator=numerator, denominator=denominator, value=numerator / denominator if denominator else None)


def _fraction(checks: Iterable[bool]) -> Rate:
    values = tuple(checks)
    return rate(sum(values), len(values))


def _cell(assertion: CellAssertion, run: Run) -> bool:
    if run.simulation is None:
        return False
    cells = [
        cell for cell in run.simulation.crosstab.cells
        if cell.question_id == assertion.question_id and cell.cut_id == assertion.cut_id
        and cell.grid_row == assertion.grid_row
        and (assertion.option_code is None or cell.option_code == assertion.option_code)
    ]
    if not cells:
        return False
    return all(
        (assertion.expected_count is None or cell.count == assertion.expected_count)
        and (assertion.expected_base is None or cell.base == assertion.expected_base)
        and (not assertion.count_equals_base or cell.count == cell.base)
        for cell in cells
    )


def _invariant(name: str, run: Run) -> bool:
    if name == "no_downstream_artifacts":
        return run.simulation is None and not run.findings
    if run.simulation is None:
        return False
    if name == "conservation":
        return run.simulation.conservation.ok
    return not any("unresolved" in violation.lower() for violation in run.simulation.conservation.violations)


def _minimality(run: Run) -> bool | None:
    applied = tuple(attempt for attempt in run.patches if attempt.status == "applied")
    if not applied:
        return False if run.patches else None
    for attempt in applied:
        authorized = {diagnostic.node_id for diagnostic in attempt.diagnostics_before}
        targets = set(attempt.patch.affected_node_ids) if attempt.patch else set()
        if not targets or not targets.issubset(authorized):
            return False
    return True


def _grounding(run: Run) -> bool | None:
    if any(item.code == "H07_NUMERIC_GROUNDING" for item in run.diagnostics):
        return False
    if not run.simulation or not any(stage.id == "synthesize" and stage.status == "passed" for stage in run.stages):
        return None
    try:
        verify_findings(SynthesisResponse(findings=tuple(item.claim for item in run.findings)), run.simulation.crosstab)
    except NumericGroundingError:
        return False
    return True


def assess_case(
    case: GoldenCase, variant: Variant, run: Run, *, latency_ms: int, tokens: int | None, judge: JudgeScores | None,
) -> CaseResult:
    expected = case.expected
    program = None
    if run.formir is not None:
        try:
            program = parse(run.formir)
        except ParseError:
            pass
    semantic = program is not None and not any(diagnostic.severity == "error" for diagnostic in lint(program))
    statements = {node.node_id for node, _ in walk(program.statements)} if program else set()
    diagnostics = {item.code for item in run.diagnostics}
    invariants = tuple(_invariant(name, run) for name in expected.invariants)
    crosstabs = tuple(_cell(assertion, run) for assertion in expected.crosstab_assertions)
    proposal = run.proposal
    ambiguities = proposal.ambiguities if proposal else ()
    ambiguity_matches = all(
        any(
            ambiguity.span is not None
            and assertion.marker in run.source[ambiguity.span.start_offset:ambiguity.span.end_offset]
            and len(set(ambiguity.interpretations)) >= 2
            for ambiguity in ambiguities
        )
        for assertion in expected.ambiguity_assertions
    )
    escalated = bool(ambiguities and run.status == "quarantined")
    passed = (
        run.status == expected.outcome
        and set(expected.required_nodes).issubset(statements)
        and set(expected.required_diagnostics).issubset(diagnostics)
        and diagnostics.isdisjoint(expected.forbidden_diagnostics)
        and all(invariants) and all(crosstabs) and ambiguity_matches
    )
    return CaseResult(
        case_id=case.id, variant=variant, status=run.status, expected_status=expected.outcome,
        passed=passed, parsed=program is not None, semantic_verified=semantic,
        invariant_checks=invariants, crosstab_checks=crosstabs,
        ambiguity_expected=bool(expected.ambiguity_assertions), ambiguity_escalated=escalated,
        repairs_attempted=len(run.patches),
        repairs_successful=semantic and any(item.status == "applied" for item in run.patches) if run.patches else None,
        patch_minimal=_minimality(run), numeric_grounded=_grounding(run),
        diagnostic_codes=tuple(sorted(diagnostics)), latency_ms=latency_ms, tokens=tokens, judge=judge,
    )


def aggregate(variant: Variant, cases: Iterable[CaseResult]) -> AblationRow:
    sample = tuple(row for row in cases if row.variant == variant)
    metrics = {
        "parse_success": _fraction(row.parsed for row in sample),
        "semantic_verification": _fraction(row.semantic_verified for row in sample),
        "golden_case_pass": _fraction(row.passed for row in sample),
        "golden_invariants": _fraction(check for row in sample for check in row.invariant_checks),
        "crosstab_assertions": _fraction(check for row in sample for check in row.crosstab_checks),
        "ambiguity_precision": _fraction(row.ambiguity_expected for row in sample if row.ambiguity_escalated),
        "ambiguity_recall": _fraction(row.ambiguity_escalated for row in sample if row.ambiguity_expected),
        "repair_success": _fraction(row.repairs_successful for row in sample if row.repairs_successful is not None),
        "patch_minimality": _fraction(row.patch_minimal for row in sample if row.patch_minimal is not None),
        "numeric_grounding": _fraction(row.numeric_grounded for row in sample if row.numeric_grounded is not None),
    }
    usage = [row.tokens for row in sample if row.tokens is not None]
    return AblationRow(
        name=variant, cases=len(sample), metrics=metrics,
        mean_latency_ms=sum(row.latency_ms for row in sample) / len(sample),
        tokens=sum(usage) if usage else None,
    )
