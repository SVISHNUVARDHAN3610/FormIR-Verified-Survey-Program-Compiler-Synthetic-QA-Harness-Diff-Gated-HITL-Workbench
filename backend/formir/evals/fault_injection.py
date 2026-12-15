"""Controlled Stage 1 and Stage 2 mutations with checked CECR accounting."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass

from formir.dsl.ast_models import Comparison, Logical, Negation, Question, Quota, Reference, Value
from formir.dsl.parser import ParseError, parse
from formir.dsl.serializer import serialize
from formir.harness.models import Run
from formir.harness.pipeline import PipelineHooks
from formir.linter.engine import lint

from .metrics import rate
from .models import FaultClass, FaultResult, FaultRow, FaultSummary, FaultStatus


FAULTS: dict[FaultClass, str] = {
    "dropped_screener": "H01_SOURCE_MISSING",
    "wrong_option_code": "E02_UNDEF_REF",
    "empty_pipe": "E05_PIPE_EMPTY_RISK",
    "contradictory_quota": "E08_QUOTA_UNSAT",
}


@dataclass
class InjectedFault:
    fault: FaultClass
    applied: bool = False
    before: str | None = None
    changed: str | None = None

    def decompose(self, spec):
        target = next((node for node in spec.nodes if node.kind == "terminate" and "[TERMINATE]" in node.verbatim), None)
        if target is None:
            return spec
        self.applied = True
        return spec.model_copy(update={"nodes": tuple(node for node in spec.nodes if node.id != target.id)})

    def compile(self, source: str) -> str:
        if any(item.severity == "error" for item in lint(source)):
            return source
        program = parse(source)
        if self.fault == "wrong_option_code":
            candidate = _wrong_code(program)
        elif self.fault == "empty_pipe":
            candidate = _empty_pipe(program)
        else:
            candidate = _quota(program)
        if candidate is not None and FAULTS[self.fault] in {item.code for item in lint(candidate)}:
            self.applied = True
            self.before = serialize(program)
            self.changed = candidate
            return candidate
        return source

    @property
    def hooks(self) -> PipelineHooks:
        if self.fault == "dropped_screener":
            return PipelineHooks(after_stage_1=self.decompose)
        return PipelineHooks(after_stage_2=self.compile)


def _alter(expression, question_ids):
    if isinstance(expression, Comparison):
        left = expression.left
        if (
            isinstance(left, Reference) and left.source_id in question_ids
            and expression.operator in {"contains", "==", "!=", "in"}
        ):
            unknown = Value(value="__formir_unknown_code__")
            return expression.model_copy(update={"right": (unknown,) if expression.operator == "in" else unknown})
    if isinstance(expression, Negation):
        revised = _alter(expression.operand, question_ids)
        if revised is not None:
            return expression.model_copy(update={"operand": revised})
    if isinstance(expression, Logical):
        for side in ("left", "right"):
            revised = _alter(getattr(expression, side), question_ids)
            if revised is not None:
                return expression.model_copy(update={side: revised})
    return None


def _replace(program, index, replacement):
    return serialize(program.model_copy(update={
        "statements": (*program.statements[:index], replacement, *program.statements[index + 1:]),
    }))


def _wrong_code(program):
    question_ids = {
        node.node_id for node in program.statements
        if isinstance(node, Question) and node.question_type in {"single", "multi"}
    }
    for index, node in enumerate(program.statements):
        for field in ("show_if", "condition", "match"):
            revised = _alter(getattr(node, field, None), question_ids)
            if revised is not None:
                return _replace(program, index, node.model_copy(update={field: revised}))
    return None


def _empty_pipe(program):
    previous = []
    for index, question in enumerate(program.statements):
        if not isinstance(question, Question):
            continue
        candidates = [
            question.model_copy(update={
                "prompt": question.prompt + " Selected responses: ${" + upstream.node_id + ".selected}",
            }) for upstream in previous
        ]
        if question.show_if is not None and (question.pipes or question.options_from):
            candidates.append(question.model_copy(update={"show_if": None}))
        if question.question_type == "multi" and question.minimum:
            candidates.append(question.model_copy(update={"minimum": 0}))
        for replacement in candidates:
            source = _replace(program, index, replacement)
            if any(item.code == FAULTS["empty_pipe"] for item in lint(source)):
                return source
        if question.question_type in {"single", "multi"} and (question.show_if is not None or question.minimum == 0):
            previous.append(question)
    return None


def _quota(program):
    for index, node in enumerate(program.statements):
        if isinstance(node, Quota):
            return _replace(program, index, node.model_copy(update={"match": Value(value=False)}))
    return None


def classify(case_id: str, fault: InjectedFault, run: Run) -> FaultResult:
    expected = FAULTS[fault.fault]
    gate = next(
        (item.id for item in run.gates if any(diagnostic.code == expected for diagnostic in item.diagnostics)), None,
    )
    defense = None
    status: FaultStatus = "inapplicable"
    if fault.applied:
        try:
            restored = run.formir is not None and serialize(parse(run.formir)) == fault.before
        except ParseError:
            restored = False
        if restored and run.status == "verified" and any(attempt.status == "applied" for attempt in run.patches):
            status, defense = "repaired", "ast_repair"
        elif run.simulation is not None or run.findings:
            status = "escaped"
        elif run.status == "quarantined" and gate is not None:
            status, defense = "quarantined", f"gate_{gate}"
        elif any(item.code == expected for item in run.diagnostics):
            status, defense = "quarantined", "independent_vm_check"
        else:
            status = "inconclusive"
    return FaultResult(case_id=case_id, fault=fault.fault, status=status, expected_diagnostic=expected, gate=gate, defense=defense)


def _cecr(counts: Counter):
    contained = counts["repaired"] + counts["quarantined"]
    return rate(contained, contained + counts["escaped"] + counts["inconclusive"])


def summarize_faults(results: Iterable[FaultResult]) -> FaultSummary:
    results = tuple(results)
    classes = []
    for fault in FAULTS:
        counts = Counter(row.status for row in results if row.fault == fault)
        classes.append(FaultRow(
            fault=fault, repaired=counts["repaired"], quarantined=counts["quarantined"],
            escaped=counts["escaped"], inconclusive=counts["inconclusive"],
            inapplicable=counts["inapplicable"], cecr=_cecr(counts),
        ))
    return FaultSummary(classes=tuple(classes), overall_cecr=_cecr(Counter(row.status for row in results)))
