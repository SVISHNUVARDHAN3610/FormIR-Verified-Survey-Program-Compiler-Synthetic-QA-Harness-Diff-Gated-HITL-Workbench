"""Compare CFG and solver decisions, then execute both sides on one cohort."""

from __future__ import annotations

from collections.abc import Mapping

from formir.dsl.ast_models import SurveyAST
from formir.dsl.parser import ParseError, parse
from formir.linter.engine import analyze

from .generator import population
from .guidance import branch_goals, guided_answers, quota_boundaries
from .models import BaseDelta, BlastRadiusReport, QuotaDelta, SimulationConfig
from .runtime import run_population


def _deltas(before: Mapping[str, int], after: Mapping[str, int]) -> tuple[BaseDelta, ...]:
    return tuple(
        BaseDelta(id=key, before=before.get(key, 0), after=after.get(key, 0),
                  delta=after.get(key, 0) - before.get(key, 0))
        for key in sorted(before.keys() | after.keys())
        if before.get(key, 0) != after.get(key, 0)
    )


def _side(program: SurveyAST | str):
    try:
        ast = parse(program) if isinstance(program, str) else program
    except ParseError:
        return None, None
    return ast, analyze(ast)


def _edges(analysis) -> set[tuple[str, str, str]]:
    return set(analysis.cfg.edges) if analysis is not None else set()


def blast_radius(
    old_ir: SurveyAST | str, proposed_ir: SurveyAST | str,
    config: SimulationConfig | None = None,
) -> BlastRadiusReport:
    config = config or SimulationConfig()
    old, before = _side(old_ir)
    proposed, after = _side(proposed_ir)
    missing = []
    for label, analysis in (("baseline", before), ("candidate", after)):
        if analysis is None:
            missing.append(f"{label}: syntax invalid")
        elif any(item.severity == "error" for item in analysis.diagnostics):
            missing.append(f"{label}: semantic verification failed")
    before_quotas = before.quota_status if before is not None else {}
    after_quotas = after.quota_status if after is not None else {}
    base_changes = cell_changes = count_changes = None
    if not missing:
        witnesses = (*guided_answers(before), *guided_answers(after))
        budget = max(config.n - len(witnesses), 0)
        first_boundaries = quota_boundaries(old, before, budget)
        second_boundaries = quota_boundaries(proposed, after, budget - len(first_boundaries))
        cohort = population(config, witnesses, (*first_boundaries, *second_boundaries))
        first = run_population(old, config, cohort, branch_goals(before))
        second = run_population(proposed, config, cohort, branch_goals(after))
        if first.conservation.ok and second.conservation.ok:
            base_changes = _deltas(first.crosstab.question_bases, second.crosstab.question_bases)
            cell_changes = _deltas(
                {cell.cell_id: cell.base for cell in first.crosstab.cells},
                {cell.cell_id: cell.base for cell in second.crosstab.cells},
            )
            count_changes = _deltas(
                {cell.cell_id: cell.count for cell in first.crosstab.cells},
                {cell.cell_id: cell.count for cell in second.crosstab.cells},
            )
        else:
            missing.append("Base conservation failed")
    return BlastRadiusReport(
        config=config,
        cfg_added=tuple(sorted(_edges(after) - _edges(before))) if before and after else (),
        cfg_removed=tuple(sorted(_edges(before) - _edges(after))) if before and after else (),
        quota_changes=tuple(
            QuotaDelta(quota_id=key, before=before_quotas.get(key), after=after_quotas.get(key))
            for key in sorted(before_quotas.keys() | after_quotas.keys())
            if before_quotas.get(key) != after_quotas.get(key)
        ),
        question_bases=base_changes, cell_bases=cell_changes, cell_counts=count_changes,
        unavailable=tuple(missing),
    )
