"""Bounded symbolic interview execution using Z3.

Each answer has a presence condition. Quota capacity depends on prior
respondents and is enforced by the VM, while eligibility is symbolic here.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from itertools import count
from typing import Literal

import z3

from formir.dsl.ast_models import (
    Answered,
    Banner,
    Code,
    Comparison,
    Logical,
    Loop,
    Negation,
    Option,
    Question,
    Quota,
    Reference,
    SourceSpan,
    SurveyAST,
    Terminate,
    Value,
)
from formir.linter.symbols import SymbolTable

Status = Literal["sat", "unsat", "unknown"]
InstanceKey = tuple[str, tuple[Code, ...]]
Answer = Code | tuple[Code, ...] | dict[Code, Code]
Witness = dict[InstanceKey, Answer]


def _cardinality(context, items) -> z3.ArithRef:
    terms = [z3.If(item, 1, 0) for item in items]
    return z3.Sum(terms) if terms else z3.IntVal(0, ctx=context)


def _any(context, items) -> z3.BoolRef:
    items = list(items)
    return z3.Or(*items) if items else z3.BoolVal(False, ctx=context)


@dataclass(frozen=True)
class Operand:
    present: z3.BoolRef
    choices: tuple[tuple[Code | bool, z3.BoolRef], ...] = ()
    number: z3.ArithRef | None = None
    selection: dict[Code, z3.BoolRef] | None = None


@dataclass(frozen=True)
class AnswerVariable:
    key: InstanceKey
    question: Question
    present: z3.BoolRef
    choices: dict[Code, z3.BoolRef] = field(default_factory=dict)
    number: z3.ArithRef | None = None
    grid: dict[Code, dict[Code, z3.BoolRef]] = field(default_factory=dict)

    def operand(self, attribute: str | None) -> Operand:
        if attribute == "selected" or self.question.question_type == "multi":
            return Operand(present=self.present, selection=self.choices)
        return Operand(
            present=self.present,
            choices=tuple(self.choices.items()),
            number=self.number,
        )

    def read(self, model: z3.ModelRef) -> Answer | None:
        def chosen(value):
            return z3.is_true(model.eval(value, model_completion=True))

        if not chosen(self.present):
            return None
        kind = self.question.question_type
        if kind == "numeric":
            return model.eval(self.number, model_completion=True).as_long()
        if kind == "grid":
            return {
                row: code
                for row, choices in self.grid.items()
                for code, variable in choices.items()
                if chosen(variable)
            }
        selected = tuple(code for code, variable in self.choices.items() if chosen(variable))
        return selected[0] if kind == "single" else selected


@dataclass
class Targets:
    reachable: dict[str, list[z3.BoolRef]] = field(default_factory=lambda: defaultdict(list))
    branches: dict[str, list[z3.BoolRef]] = field(default_factory=lambda: defaultdict(list))
    pipes: dict[tuple[str, SourceSpan, str], list[z3.BoolRef]] = field(
        default_factory=lambda: defaultdict(list)
    )
    quotas: dict[str, list[z3.BoolRef]] = field(default_factory=lambda: defaultdict(list))
    cuts: dict[tuple[str, str], z3.BoolRef] = field(default_factory=dict)
    domains: dict[str, list[z3.BoolRef]] = field(default_factory=lambda: defaultdict(list))


@dataclass(frozen=True)
class Proof:
    status: Status
    witness: Witness | None = None
    core: tuple[SourceSpan, ...] = ()
    explanation: str | None = None


class AnalysisLimit(ValueError):
    """The program expands beyond the finite analysis budget."""


def _identity(value: Code | bool, context: z3.Context) -> Operand:
    yes = z3.BoolVal(True, ctx=context)
    if type(value) is int:
        return Operand(yes, number=z3.IntVal(value, ctx=context))
    return Operand(yes, choices=((value, yes),))


def _equal(left: Operand, right: Operand) -> z3.BoolRef:
    if left.number is not None and right.number is not None:
        return left.number == right.number
    if left.number is not None:
        return _any(
            left.present.ctx,
            (
                z3.And(test, left.number == code)
                for code, test in right.choices
                if type(code) is int
            ),
        )
    if right.number is not None:
        return _equal(right, left)
    return _any(
        left.present.ctx,
        (
            z3.And(left_test, right_test)
            for left_code, left_test in left.choices
            for right_code, right_test in right.choices
            if type(left_code) is type(right_code) and left_code == right_code
        ),
    )


def _operand(node: Value | Reference, answers, variables, context) -> Operand:
    if isinstance(node, Value):
        return _identity(node.value, context)
    if node.attribute in {"code", "label"}:
        return _identity(getattr(variables[node.source_id], node.attribute), context)
    return answers[node.source_id].operand(node.attribute)


def _compare(expression: Comparison, answers, variables, context) -> z3.BoolRef:
    left = _operand(expression.left, answers, variables, context)
    operator = expression.operator
    if operator == "in":
        match = _any(
            context,
            (_equal(left, _identity(item.value, context)) for item in expression.right),
        )
        return z3.And(left.present, match)
    right = _operand(expression.right, answers, variables, context)
    if operator == "contains":
        match = _any(
            context,
            (
                z3.And(selected, _equal(_identity(code, context), right))
                for code, selected in left.selection.items()
            ),
        )
    elif operator in {"==", "!="}:
        match = _equal(left, right)
        if operator == "!=":
            match = z3.Not(match)
    elif operator == "<":
        match = left.number < right.number
    elif operator == "<=":
        match = left.number <= right.number
    elif operator == ">":
        match = left.number > right.number
    else:
        match = left.number >= right.number
    return z3.And(left.present, right.present, match)


def _condition(expression, answers, variables, context) -> z3.BoolRef:
    if expression is None:
        return z3.BoolVal(True, ctx=context)
    if isinstance(expression, Value):
        return z3.BoolVal(expression.value, ctx=context)
    if isinstance(expression, Answered):
        return answers[expression.source_id].present
    if isinstance(expression, Negation):
        return z3.Not(_condition(expression.operand, answers, variables, context))
    if isinstance(expression, Logical):
        left = _condition(expression.left, answers, variables, context)
        right = _condition(expression.right, answers, variables, context)
        return z3.And(left, right) if expression.operator == "and" else z3.Or(left, right)
    return _compare(expression, answers, variables, context)


class SymbolicExecution:
    def __init__(
        self,
        survey: SurveyAST,
        symbols: SymbolTable,
        *,
        timeout_ms: int = 1500,
        instance_limit: int = 2048,
    ):
        self.symbols = symbols
        # A fresh context makes symbolic names and model construction independent
        # of analyses previously performed in this process.
        self.context = z3.Context()
        self.solver = z3.Solver(ctx=self.context)
        self.true = z3.BoolVal(True, ctx=self.context)
        self.solver.set(timeout=timeout_ms, random_seed=0)
        self._serial = count()
        self._origins: dict[str, SourceSpan] = {}
        self._answers: list[AnswerVariable] = []
        self._instance_limit = instance_limit
        self._instances = 0
        self.targets = Targets()
        root_answers = {}
        self.complete = self._process(survey.statements, self.true, root_answers, {}, ())
        for node in survey.statements:
            if isinstance(node, Banner):
                for cut in node.cuts:
                    self.targets.cuts[node.node_id, cut.name] = z3.And(
                        self.complete, _condition(cut.condition, root_answers, {}, self.context)
                    )

    def _bool(self, prefix):
        return z3.Bool(f"{prefix}_{next(self._serial)}", ctx=self.context)

    def _tracked(self, condition, span):
        name = f"constraint_{next(self._serial)}"
        self.solver.assert_and_track(condition, z3.Bool(name, ctx=self.context))
        self._origins[name] = span

    def _runtime_choice(self, question, shown, answers, path):
        options = self.symbols.options(question.node_id)
        mask = (
            answers[question.options_from.source_id].choices
            if question.options_from
            else {option.code: self.true for option in options}
        )
        minimum = question.minimum if question.question_type == "multi" else 1
        maximum = question.maximum if question.question_type == "multi" else 1
        ordinary = [mask[option.code] for option in options if not option.exclusive]
        exclusive = [mask[option.code] for option in options if option.exclusive]
        enough = _cardinality(self.context, ordinary) >= minimum
        if minimum <= 1 <= maximum:
            enough = z3.Or(enough, *exclusive)
        self.targets.domains[question.node_id].append(z3.And(shown, z3.Not(enough)))
        active = z3.And(shown, enough)
        selected = {option.code: self._bool("choice") for option in options}
        for code, value in selected.items():
            self._tracked(z3.Implies(value, z3.And(active, mask[code])), question.span)
        cardinality = _cardinality(self.context, selected.values())
        self._tracked(
            z3.Implies(active, z3.And(cardinality >= minimum, cardinality <= maximum)),
            question.span,
        )
        for option in options:
            if option.exclusive:
                self._tracked(z3.Implies(selected[option.code], cardinality == 1), option.span)
        return AnswerVariable((question.node_id, path), question, active, choices=selected)

    def _question(self, question, flow, answers, variables, path):
        guard = _condition(question.show_if, answers, variables, self.context)
        shown = z3.And(flow, guard)
        self.targets.reachable[question.node_id].append(shown)
        self.targets.branches[f"{question.node_id}:show"].append(shown)
        if question.show_if is not None:
            self.targets.branches[f"{question.node_id}:skip"].append(z3.And(flow, z3.Not(guard)))
        for pipe in question.pipes:
            if pipe.attribute == "selected":
                source = answers[pipe.source_id]
                self.targets.pipes[question.node_id, pipe.span, pipe.source_id].append(
                    z3.And(shown, z3.Not(_any(self.context, source.choices.values())))
                )
        if question.question_type in {"single", "multi"}:
            variable = self._runtime_choice(question, shown, answers, path)
        elif question.question_type == "numeric":
            number = z3.Int(f"number_{next(self._serial)}", ctx=self.context)
            self._tracked(
                z3.Implies(shown, z3.And(number >= question.minimum, number <= question.maximum)),
                question.span,
            )
            variable = AnswerVariable((question.node_id, path), question, shown, number=number)
        else:
            grid = {}
            for row in question.grid.rows:
                cells = {column.code: self._bool("grid") for column in question.grid.columns}
                for value in cells.values():
                    self._tracked(z3.Implies(value, shown), question.span)
                size = _cardinality(self.context, cells.values())
                target = size == 1 if question.grid.required else size <= 1
                self._tracked(z3.Implies(shown, target), question.span)
                grid[row.code] = cells
            variable = AnswerVariable((question.node_id, path), question, shown, grid=grid)
        answers[question.node_id] = variable
        self._answers.append(variable)
        return z3.And(flow, z3.Or(z3.Not(guard), variable.present))

    def _loop(self, loop, flow, answers, variables, path):
        guard = _condition(loop.show_if, answers, variables, self.context)
        options = self.symbols.options(loop.source.source_id)
        selected = answers[loop.source.source_id].choices
        bounds = [bound for bound in (loop.top_k, loop.max_iter) if bound is not None]
        limit = min(bounds) if bounds else 1
        previous = []
        enabled_items = []
        self.targets.reachable[loop.node_id].append(z3.And(flow, guard))
        loop_entry = flow
        for option in options:
            selection = selected[option.code]
            enabled = z3.And(guard, selection, _cardinality(self.context, previous) < limit)
            enabled_items.append(enabled)
            previous.append(selection)
            local_variables = {**variables, loop.variable: option}
            completed = self._process(
                loop.body,
                z3.And(flow, enabled),
                dict(answers),
                local_variables,
                (*path, option.code),
            )
            flow = z3.Or(z3.And(flow, z3.Not(enabled)), completed)
        any_item = _any(self.context, enabled_items)
        if loop.show_if is not None:
            self.targets.branches[f"{loop.node_id}:show"].append(z3.And(loop_entry, guard))
            self.targets.branches[f"{loop.node_id}:skip"].append(
                z3.And(loop_entry, z3.Not(guard))
            )
        self.targets.branches[f"{loop.node_id}:iterate"].append(z3.And(loop_entry, any_item))
        self.targets.branches[f"{loop.node_id}:empty"].append(
            z3.And(loop_entry, guard, z3.Not(any_item))
        )
        return flow

    def _process(self, statements, flow, answers, variables, path):
        for node in statements:
            if isinstance(node, Banner):
                continue
            self._instances += 1
            if self._instances > self._instance_limit:
                raise AnalysisLimit(
                    f"Symbolic expansion exceeds {self._instance_limit} statement instances"
                )
            if isinstance(node, Question):
                flow = self._question(node, flow, answers, variables, path)
            elif isinstance(node, Loop):
                flow = self._loop(node, flow, answers, variables, path)
            elif isinstance(node, Terminate):
                condition = _condition(node.condition, answers, variables, self.context)
                self.targets.reachable[node.node_id].append(flow)
                self.targets.branches[f"{node.node_id}:terminate"].append(z3.And(flow, condition))
                flow = z3.And(flow, z3.Not(condition))
                self.targets.branches[f"{node.node_id}:continue"].append(flow)
            elif isinstance(node, Quota):
                match = _condition(node.match, answers, variables, self.context)
                self.targets.reachable[node.node_id].append(flow)
                eligible = z3.And(flow, match)
                self.targets.quotas[node.node_id].append(eligible)
                self.targets.branches[f"{node.node_id}:match"].append(eligible)
                self.targets.branches[f"{node.node_id}:no_match"].append(
                    z3.And(flow, z3.Not(match))
                )
        return flow

    def check(self, possibilities, *, witness=False, completed=False) -> Proof:
        formula = _any(self.context, possibilities) if isinstance(possibilities, list) else possibilities
        if completed:
            formula = z3.And(formula, self.complete)
        self.solver.push()
        self.solver.add(formula)
        try:
            result = self.solver.check()
            if result == z3.sat:
                if not witness:
                    return Proof("sat")
                model = self.solver.model()
                answers = {
                    variable.key: answer
                    for variable in self._answers
                    if (answer := variable.read(model)) is not None
                }
                return Proof("sat", witness=answers)
            if result == z3.unsat:
                return Proof(
                    "unsat",
                    core=tuple(
                        sorted(
                            {self._origins[str(tag)] for tag in self.solver.unsat_core()},
                            key=lambda span: (span.start_offset, span.end_offset),
                        )
                    ),
                )
            return Proof("unknown", explanation=self.solver.reason_unknown())
        finally:
            self.solver.pop()
