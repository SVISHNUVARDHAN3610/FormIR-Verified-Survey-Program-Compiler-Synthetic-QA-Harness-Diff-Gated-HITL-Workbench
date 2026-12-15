"""Check reporting and runtime invariants against the execution ledger."""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence

from formir.dsl.ast_models import Loop, Question, Quota, SurveyAST, Terminate
from formir.dsl.expressions import evaluate, selected_codes

from .crosstab import cell_key, cut_memberships, option_domains, selected, walk
from .generator import valid_answer
from .models import ConservationReport, CrossTab, ExecutionRecord, QuotaState, SimulationConfig


def _audit_completed(
    program: SurveyAST, record: ExecutionRecord, domains: dict,
) -> list[str]:
    """Rebuild the eligible visits from answers instead of trusting the VM visit log."""
    observed = {(item.question_id, item.path): item for item in record.observations}
    expected = set()
    expected_quotas = set()
    issues = []

    def follow(statements, answers, bindings, path):
        for node in statements:
            if isinstance(node, (Question, Loop)) and node.show_if is not None:
                if not evaluate(node.show_if, answers, bindings):
                    continue
            if isinstance(node, Question):
                key = node.node_id, path
                expected.add(key)
                item = observed.get(key)
                if item is None:
                    continue
                options = node.options
                if node.options_from is not None:
                    source = node.options_from.source_id
                    codes = selected_codes(answers.get(source))
                    options = tuple(option for option in domains[source] if option.code in codes)
                if item.eligible_codes != tuple(option.code for option in options):
                    issues.append(f"Attempt {record.respondent_id} has an incorrect mask at {node.node_id}")
                answers[node.node_id] = item.answer
            elif isinstance(node, Loop):
                source = node.source.source_id
                selected_codes_set = set(selected_codes(answers.get(source)))
                in_order = tuple(option for option in domains[source] if option.code in selected_codes_set)
                count = min(
                    (limit for limit in (len(in_order), node.top_k, node.max_iter) if limit is not None),
                )
                for item in in_order[:count]:
                    follow(node.body, dict(answers), {**bindings, node.variable: item}, (*path, item.code))
            elif isinstance(node, Terminate) and evaluate(node.condition, answers, bindings):
                issues.append(f"Attempt {record.respondent_id} completed despite {node.node_id}")
                return
            elif isinstance(node, Quota) and evaluate(node.match, answers, bindings):
                expected_quotas.add(node.node_id)

    answers = {}
    follow(program.statements, answers, {}, ())
    if expected != observed.keys() or record.answers != answers:
        issues.append(f"Attempt {record.respondent_id} has unexpected or missing filtered or loop visits")
    if set(record.quotas) != expected_quotas or len(record.quotas) != len(expected_quotas):
        issues.append(f"Attempt {record.respondent_id} has inconsistent quota reservations")
    return issues


def verify_conservation(
    program: SurveyAST,
    config: SimulationConfig,
    records: Sequence[ExecutionRecord],
    quotas: Sequence[QuotaState],
    crosstab: CrossTab,
) -> ConservationReport:
    violations: list[str] = []
    if len(records) != config.n or len({record.respondent_id for record in records}) != config.n:
        violations.append("Respondent attempts must match the requested unique cohort size")
    questions = {
        node.node_id: node for node in walk(program.statements) if isinstance(node, Question)
    }
    domains = option_domains(program)
    quotas_by_id = {quota.quota_id: quota for quota in quotas}
    occupied: Counter[str] = Counter()
    excluded: Counter[str] = Counter()
    expected_bases = dict.fromkeys(questions, 0)
    by_question_cut = {}
    for record in records:
        if record.issue is not None or record.status == "invalid":
            violations.append(f"Attempt {record.respondent_id}: {record.issue or 'invalid execution'}")
        if record.status == "quota_full":
            quota = quotas_by_id.get(record.exit_node)
            if quota is None or occupied[quota.quota_id] != quota.target:
                violations.append(f"Attempt {record.respondent_id} incorrectly hit a full quota")
            elif quota is not None:
                excluded[quota.quota_id] += 1
        if record.status == "completed":
            occupied.update(record.quotas)
            cuts = cut_memberships(program, record)
            violations.extend(_audit_completed(program, record, domains))
        else:
            cuts = ()
        observed = {(item.question_id, item.path) for item in record.observations}
        visited = {(node_id, path) for node_id, path in record.paths if node_id in questions}
        if len(observed) != len(record.observations) or observed != visited:
            violations.append(f"Attempt {record.respondent_id} has inconsistent question or loop visits")
        for item in record.observations:
            if "${" in item.prompt:
                violations.append(f"Unresolved interpolation in {item.question_id} for attempt {record.respondent_id}")
            question = questions.get(item.question_id)
            if question is None:
                violations.append(f"Unknown question {item.question_id} in attempt {record.respondent_id}")
                continue
            eligible = tuple(option for option in domains[item.question_id] if option.code in item.eligible_codes)
            if not valid_answer(question, eligible, item.answer):
                violations.append(f"Out-of-domain answer in {item.question_id} for attempt {record.respondent_id}")
            if record.status == "completed":
                expected_bases[item.question_id] += 1
                for cut in cuts:
                    by_question_cut.setdefault((item.question_id, cut), []).append(item)
    if expected_bases != crosstab.question_bases:
        violations.append("Question bases do not conserve the eligible completion and loop counts")
    identifiers = set()
    for cell in crosstab.cells:
        key = cell_key(cell.question_id, cell.cut_id, cell.option_code, cell.grid_row)
        if cell.cell_id != key or key in identifiers:
            violations.append(f"Invalid or duplicate cross-tab identifier {cell.cell_id}")
        identifiers.add(key)
        question = questions.get(cell.question_id)
        if question is None:
            violations.append(f"Unknown question {cell.question_id} in cross-tab {cell.cell_id}")
            continue
        cohort = by_question_cut.get((cell.question_id, cell.cut_id), [])
        if question.options_from:
            cohort = [item for item in cohort if cell.option_code in item.eligible_codes]
        if cell.grid_row is not None:
            cohort = [item for item in cohort if isinstance(item.answer, dict) and cell.grid_row in item.answer]
        base = len(cohort)
        count = sum(selected(item, cell.option_code, cell.grid_row) for item in cohort)
        percentage = count * 100 / base if base else None
        if (cell.base, cell.count, cell.percentage) != (base, count, percentage):
            violations.append(f"Cross-tab cell {cell.cell_id} does not conserve its cohort")
    allowed_cuts = {"all"} | {
        f"{node.node_id}.{cut.name}"
        for node in walk(program.statements)
        if node.kind == "banner"
        for cut in node.cuts
    }
    expected_ids = set()
    for question in questions.values():
        node_id = question.node_id
        if question.grid is not None:
            keys = {(row.code, column.code) for row in question.grid.rows for column in question.grid.columns}
        elif question.question_type == "numeric":
            keys = {(None, item.answer) for item in by_question_cut.get((node_id, "all"), [])}
        else:
            keys = {(None, option.code) for option in domains[node_id]}
        expected_ids.update(cell_key(node_id, cut, code, row) for cut in allowed_cuts for row, code in keys)
    if identifiers != expected_ids:
        violations.append("Cross-tab cells do not cover the expected reporting domains")
    for quota in quotas:
        if not (
            quota.occupied == occupied[quota.quota_id] <= quota.target
            and quota.excluded == excluded[quota.quota_id]
        ):
            violations.append(f"Quota {quota.quota_id} violates its cap or attempt accounting")
    return ConservationReport(ok=not violations, violations=tuple(violations))
