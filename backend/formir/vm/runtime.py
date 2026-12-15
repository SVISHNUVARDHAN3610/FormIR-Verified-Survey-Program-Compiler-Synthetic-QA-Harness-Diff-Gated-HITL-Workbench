"""Execute verified FormIR against stable, constraint-guided respondents."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field

from formir.dsl.ast_models import Banner, Loop, Option, Question, Quota, Statement, SurveyAST, Terminate
from formir.dsl.expressions import evaluate
from formir.dsl.parser import ParseError, parse
from formir.linter.engine import analyze, lint

from .conservation import verify_conservation
from .crosstab import compute_crosstab, option_domains, walk
from .generator import choose_answer, population
from .models import (
    Answer, Code, CoverageReport, ExecutionRecord, InstancePath, Observation,
    QuotaState, RespondentPlan, SimulationConfig, SimulationResult,
)

PIPE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\.(selected|label|code)\}")


class InvalidProgram(ValueError):
    def __init__(self, diagnostics):
        super().__init__("FormIR did not pass semantic verification")
        self.diagnostics = tuple(diagnostics)


def prepare(program: SurveyAST | str):
    try:
        ast = parse(program) if isinstance(program, str) else program
    except ParseError:
        raise InvalidProgram(lint(program)) from None
    analysis = analyze(ast)
    if any(diagnostic.severity == "error" for diagnostic in analysis.diagnostics):
        raise InvalidProgram(analysis.diagnostics)
    return ast, analysis


@dataclass
class _Interview:
    plan: RespondentPlan
    seed: int
    domains: dict[str, tuple[Option, ...]]
    occupancy: Counter[str]
    observations: list[Observation] = field(default_factory=list)
    visited: list[str] = field(default_factory=list)
    paths: list[tuple[str, InstancePath]] = field(default_factory=list)
    branches: list[tuple[str, str]] = field(default_factory=list)
    reservations: dict[str, None] = field(default_factory=dict)
    status: str = "completed"
    exit_node: str | None = None
    issue: str | None = None

    def _selection(self, answers: dict[str, Answer], source_id: str) -> tuple[Option, ...]:
        answer = answers.get(source_id)
        if isinstance(answer, tuple):
            codes = answer
        elif isinstance(answer, (int, str)):
            codes = (answer,)
        else:
            codes = ()
        return tuple(item for item in self.domains.get(source_id, ()) if item.code in codes)

    def _render(self, text: str, answers: dict[str, Answer], bindings: dict[str, Option]) -> str:
        def replace(match: re.Match[str]) -> str:
            name, attribute = match.groups()
            if attribute in {"code", "label"}:
                item = bindings.get(name)
                if item is None:
                    return match[0]
                return str(item.code) if attribute == "code" else item.label
            options = self._selection(answers, name)
            return ", ".join(item.label for item in options) if options else match[0]

        return PIPE.sub(replace, text)

    def run_block(
        self, statements: Sequence[Statement], answers: dict[str, Answer],
        bindings: dict[str, Option], path: InstancePath,
    ) -> None:
        for node in statements:
            if self.status != "completed":
                return
            node_id = node.node_id
            if isinstance(node, (Question, Loop)) and node.show_if is not None:
                visible = evaluate(node.show_if, answers, bindings)
                self.branches.append((node_id, "show" if visible else "skip"))
                if not visible:
                    continue
            elif isinstance(node, Question):
                self.branches.append((node_id, "show"))
            self.visited.append(node_id)
            self.paths.append((node_id, path))
            if isinstance(node, Question):
                self._question(node, answers, bindings, path)
            elif isinstance(node, Terminate):
                terminated = evaluate(node.condition, answers, bindings)
                self.branches.append((node_id, "terminate" if terminated else "continue"))
                if terminated:
                    self.status, self.exit_node = "terminated", node_id
            elif isinstance(node, Quota):
                self._quota(node, answers, bindings)
            elif isinstance(node, Loop):
                options = self._selection(answers, node.source.source_id)
                bounds = [bound for bound in (node.top_k, node.max_iter) if bound is not None]
                iterations = options[:min(bounds)] if bounds else options
                self.branches.append((node_id, "iterate" if iterations else "empty"))
                for item in iterations:
                    self.run_block(node.body, dict(answers), {**bindings, node.variable: item}, (*path, item.code))
                    if self.status != "completed":
                        break
            elif isinstance(node, Banner):
                continue

    def _question(self, node: Question, answers, bindings, path) -> None:
        options = (
            self._selection(answers, node.options_from.source_id) if node.options_from else node.options
        )
        prompt = self._render(node.prompt, answers, bindings)
        try:
            answer = choose_answer(node, options, self.plan, self.seed, path)
        except ValueError as error:
            self.status, self.exit_node, self.issue = "invalid", node.node_id, str(error)
            return
        answers[node.node_id] = answer
        self.observations.append(Observation(
            question_id=node.node_id, path=path, answer=answer, prompt=prompt,
            eligible_codes=tuple(item.code for item in options),
        ))

    def _quota(self, node: Quota, answers, bindings) -> None:
        if not evaluate(node.match, answers, bindings):
            self.branches.append((node.node_id, "no_match"))
        elif node.node_id not in self.reservations and self.occupancy[node.node_id] >= node.target:
            self.branches.append((node.node_id, "full"))
            self.status, self.exit_node = "quota_full", node.node_id
        else:
            self.branches.append((node.node_id, "match"))
            self.reservations[node.node_id] = None

    def execute(self, program: SurveyAST) -> ExecutionRecord:
        answers: dict[str, Answer] = {}
        self.run_block(program.statements, answers, {}, ())
        return ExecutionRecord(
            respondent_id=self.plan.respondent_id, status=self.status, exit_node=self.exit_node,
            observations=tuple(self.observations), answers=answers, visited=tuple(self.visited),
            paths=tuple(self.paths), branches=tuple(self.branches), quotas=tuple(self.reservations),
            issue=self.issue,
        )


def run_population(
    program: SurveyAST,
    config: SimulationConfig,
    cohort: Sequence[RespondentPlan],
    reachable: Sequence[tuple[str, str]] = (),
) -> SimulationResult:
    domains = option_domains(program)
    occupancy: Counter[str] = Counter()
    excluded: Counter[str] = Counter()
    records = []
    for plan in cohort:
        record = _Interview(plan, config.seed, domains, occupancy).execute(program)
        records.append(record)
        if record.status == "completed":
            occupancy.update(record.quotas)
        elif record.status == "quota_full" and record.exit_node is not None:
            excluded[record.exit_node] += 1
    quotas = tuple(
        QuotaState(quota_id=node.node_id, target=node.target,
                   occupied=occupancy[node.node_id], excluded=excluded[node.node_id])
        for node in walk(program.statements) if isinstance(node, Quota)
    )
    crosstab = compute_crosstab(program, records)
    seen = {branch for record in records for branch in record.branches}
    coverage = CoverageReport(
        reachable=tuple(sorted(set(reachable))),
        observed=tuple(sorted(seen)),
        uncovered=tuple(sorted(set(reachable) - seen)),
    )
    return SimulationResult(
        config=config, records=tuple(records), quotas=quotas, coverage=coverage, crosstab=crosstab,
        conservation=verify_conservation(program, config, records, quotas, crosstab),
    )


def simulate(program: SurveyAST | str, config: SimulationConfig | None = None) -> SimulationResult:
    from .guidance import branch_goals, guided_answers, quota_boundaries

    config = config or SimulationConfig()
    ast, analysis = prepare(program)
    witnesses = guided_answers(analysis)
    boundaries = quota_boundaries(ast, analysis, max(config.n - len(witnesses), 0))
    cohort = population(config, witnesses, boundaries)
    return run_population(ast, config, cohort, branch_goals(analysis))
