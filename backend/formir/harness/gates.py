"""Verify source anchors, compiler correspondence, and VM evidence."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable

from formir.dsl.ast_models import Question, SourceSpan, SurveyAST
from formir.dsl.parser import ParseError, SourceLocations, parse
from formir.linter.diagnostics import Diagnostic, error
from formir.linter.engine import lint
from formir.linter.symbols import walk
from formir.vm.conservation import verify_conservation
from formir.vm.models import SimulationResult

from .models import Ambiguity, AmbiguityDraft, GateResult, NodeAnchor, SpecAST

MARKER = re.compile(r"\[(TERMINATE|PIPE|QUOTA|LOOP)\]|\bQ[0-9]+\b")
QUESTION_HEADING = re.compile(r"^[ \t]*(Q[0-9]+)(?=$|[ \t.:)\-])", re.MULTILINE)


def attach_ambiguities(
    nodes: SpecAST, drafts: Iterable[AmbiguityDraft],
) -> tuple[Ambiguity, ...]:
    anchors = {node.id: node.span for node in nodes.nodes}
    return tuple(Ambiguity(**draft.model_dump(), span=anchors.get(draft.node_id)) for draft in drafts)


def gate_one(source: str, spec: SpecAST) -> GateResult:
    source = source.replace("\r\n", "\n")
    diagnostics = []
    locations = SourceLocations(source)
    if not any(node.kind == "question" for node in spec.nodes):
        diagnostics.append(error("H01_SOURCE_MISSING", "No questionnaire question was anchored", SourceSpan()))
    ids = Counter(node.id for node in spec.nodes)
    valid = []
    for node in spec.nodes:
        span = node.span
        if ids[node.id] > 1:
            diagnostics.append(error(
                "H02_SOURCE_ANCHOR", "Spec node ID is repeated", span or SourceSpan(), node.id,
            ))
        if (
            not span
            or not 0 <= span.start_offset < span.end_offset <= len(source)
            or source[span.start_offset:span.end_offset] != node.verbatim
            or span != locations.range(span.start_offset, span.end_offset)
        ):
            diagnostics.append(error(
                "H02_SOURCE_ANCHOR", "Spec node does not have an exact verbatim source anchor",
                span or SourceSpan(), node.id,
            ))
        else:
            valid.append(node)
    question_headings = {match.start(1) for match in QUESTION_HEADING.finditer(source)}
    for marker in MARKER.finditer(source):
        cover = [
            node for node in valid
            if node.kind != "note"
            and node.span.start_offset <= marker.start()
            and marker.end() <= node.span.end_offset
        ]
        if marker[1]:
            cover = [node for node in cover if node.kind == marker[1].lower()]
        elif marker.start() in question_headings:
            cover = [node for node in cover if node.kind == "question" and node.question_id == marker[0]]
        if not cover:
            diagnostics.append(error(
                "H01_SOURCE_MISSING", "Source marker has no matching SpecAST node",
                locations.range(*marker.span()),
                counterexample={"marker": marker[0], "start_offset": marker.start()},
            ))
    for ambiguity in spec.ambiguities:
        if ambiguity.node_id not in ids or len(set(ambiguity.interpretations)) < 2:
            diagnostics.append(error(
                "H02_SOURCE_ANCHOR", "Ambiguity must identify a source node and distinct interpretations",
                ambiguity.span or SourceSpan(), ambiguity.node_id,
            ))
    return GateResult(id=1, status="quarantined" if diagnostics else "passed", diagnostics=tuple(diagnostics))


def _source_correspondence(
    program: SurveyAST, spec: SpecAST, anchors: Iterable[NodeAnchor],
) -> list[Diagnostic]:
    source_by_id = {node.id: node for node in spec.nodes}
    statements = {node.node_id: node for node, _ in walk(program.statements)}
    supported_raw = set()
    supported_ir = set()
    diagnostics = []
    for anchor in anchors:
        source = source_by_id.get(anchor.spec_node_id)
        node = statements.get(anchor.node_id)
        pipe_match = (
            source and source.kind == "pipe" and isinstance(node, Question)
            and bool(node.pipes or node.options_from)
        )
        question_match = (
            source and node and node.kind == "question" and source.kind == "question"
            and (source.question_id is None or source.question_id == node.node_id)
        )
        rule_match = (
            source and node and source.kind == node.kind
            and node.kind in {"terminate", "quota", "loop", "banner"}
        )
        if pipe_match or question_match or rule_match:
            supported_raw.add(source.id)
            if not pipe_match:
                supported_ir.add(node.node_id)
        else:
            diagnostics.append(error(
                "H03_COMPILER_ANCHOR", "FormIR statement and source anchor do not correspond",
                node.span if node else SourceSpan(), anchor.node_id,
                counterexample={"spec_node_id": anchor.spec_node_id},
            ))
    for source in spec.nodes:
        if source.kind != "note" and source.id not in supported_raw:
            diagnostics.append(error(
                "H03_COMPILER_ANCHOR", "Source node is missing from compiled FormIR",
                SourceSpan(), source.question_id,
                related_spans=(source.span,) if source.span else (),
                counterexample={"spec_node_id": source.id, "kind": source.kind},
            ))
    for node in statements.values():
        if node.node_id not in supported_ir:
            diagnostics.append(error(
                "H03_COMPILER_ANCHOR", "Compiled statement has no matching source evidence",
                node.span, node.node_id,
            ))
    return diagnostics


def gate_two(
    candidate: str | SurveyAST, spec: SpecAST | None = None,
    anchors: Iterable[NodeAnchor] = (), *, ambiguities: Iterable[Ambiguity] = (),
) -> GateResult:
    diagnostics = list(lint(candidate))
    try:
        program = parse(candidate) if isinstance(candidate, str) else candidate
    except ParseError:
        program = None
    if program is not None and spec is not None:
        diagnostics.extend(_source_correspondence(program, spec, anchors))
    for ambiguity in ambiguities:
        diagnostics.append(error(
            "H04_AMBIGUOUS", "The source permits multiple material interpretations",
            SourceSpan(), ambiguity.node_id,
            related_spans=(ambiguity.span,) if ambiguity.span else (),
            counterexample={"interpretations": list(ambiguity.interpretations)},
        ))
    return GateResult(
        id=2, status="quarantined" if any(item.severity == "error" for item in diagnostics) else "passed",
        diagnostics=tuple(diagnostics),
    )


def gate_three(program: SurveyAST, sample: SimulationResult) -> GateResult:
    recomputed = verify_conservation(program, sample.config, sample.records, sample.quotas, sample.crosstab)
    violations = set(sample.conservation.violations) | set(recomputed.violations)
    if not sample.conservation.ok and not violations:
        violations.add("VM reported failed conservation checks")
    diagnostics = tuple(
        error("H05_CONSERVATION", issue, SourceSpan())
        for issue in sorted(violations)
    )
    return GateResult(id=3, status="quarantined" if diagnostics else "passed", diagnostics=diagnostics)
