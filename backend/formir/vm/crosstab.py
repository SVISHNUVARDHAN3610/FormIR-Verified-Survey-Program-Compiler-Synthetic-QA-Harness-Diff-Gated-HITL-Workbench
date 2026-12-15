"""Aggregate completed respondents and eligible loop iterations."""

from __future__ import annotations

import json
from collections.abc import Iterator, Sequence

from formir.dsl.ast_models import Banner, Loop, Option, Question, Statement, SurveyAST
from formir.dsl.expressions import evaluate

from .models import Code, CrossTab, CrossTabCell, ExecutionRecord, Observation


def walk(statements: Sequence[Statement]) -> Iterator[Statement]:
    for statement in statements:
        yield statement
        if isinstance(statement, Loop):
            yield from walk(statement.body)


def option_domains(program: SurveyAST) -> dict[str, tuple[Option, ...]]:
    domains: dict[str, tuple[Option, ...]] = {}
    for node in walk(program.statements):
        if isinstance(node, Question):
            domains[node.node_id] = (
                domains.get(node.options_from.source_id, ()) if node.options_from else node.options
            )
    return domains


def cut_memberships(program: SurveyAST, record: ExecutionRecord) -> tuple[str, ...]:
    return ("all",) + tuple(
        f"{banner.node_id}.{cut.name}"
        for banner in walk(program.statements)
        if isinstance(banner, Banner)
        for cut in banner.cuts
        if evaluate(cut.condition, record.answers)
    )


def cell_key(question_id: str, cut_id: str, code: Code, grid_row: Code | None) -> str:
    return json.dumps([question_id, cut_id, grid_row, code], separators=(",", ":"), ensure_ascii=False)


def selected(observation: Observation, code: Code, grid_row: Code | None) -> bool:
    answer = observation.answer
    if isinstance(answer, dict):
        return answer.get(grid_row) == code
    if isinstance(answer, tuple):
        return code in answer
    return answer == code


def _row_options(
    question: Question, domain: tuple[Option, ...], observations: Sequence[Observation],
) -> tuple[tuple[Code | None, Code], ...]:
    if question.grid is not None:
        return tuple(
            (row.code, column.code)
            for row in question.grid.rows
            for column in question.grid.columns
        )
    if question.question_type == "numeric":
        # Report observed numeric values to keep large integer domains sparse.
        return tuple((None, value) for value in sorted({int(item.answer) for item in observations}))
    return tuple((None, option.code) for option in domain)


def compute_crosstab(program: SurveyAST, records: Sequence[ExecutionRecord]) -> CrossTab:
    cuts = ("all",) + tuple(
        f"{banner.node_id}.{cut.name}"
        for banner in walk(program.statements)
        if isinstance(banner, Banner)
        for cut in banner.cuts
    )
    observations: dict[tuple[str, str], list[Observation]] = {}
    for record in records:
        if record.status == "completed":
            for cut_id in cut_memberships(program, record):
                for item in record.observations:
                    observations.setdefault((item.question_id, cut_id), []).append(item)

    domains = option_domains(program)
    bases: dict[str, int] = {}
    cells: list[CrossTabCell] = []
    for question in walk(program.statements):
        if not isinstance(question, Question):
            continue
        question_id = question.node_id
        total = observations.get((question_id, "all"), [])
        bases[question_id] = len(total)
        row_options = _row_options(question, domains[question_id], total)
        for cut_id in cuts:
            cohort = observations.get((question_id, cut_id), [])
            for row, code in row_options:
                eligible = [
                    item for item in cohort
                    if question.options_from is None or code in item.eligible_codes
                    if row is None or isinstance(item.answer, dict) and row in item.answer
                ]
                count = sum(selected(item, code, row) for item in eligible)
                base = len(eligible)
                cells.append(CrossTabCell(
                    cell_id=cell_key(question_id, cut_id, code, row),
                    question_id=question_id,
                    cut_id=cut_id,
                    option_code=code,
                    grid_row=row,
                    count=count,
                    base=base,
                    percentage=100 * count / base if base else None,
                ))
    return CrossTab(question_bases=bases, cells=tuple(cells))
