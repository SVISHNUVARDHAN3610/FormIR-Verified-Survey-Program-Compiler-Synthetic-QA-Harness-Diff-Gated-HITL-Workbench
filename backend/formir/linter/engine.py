"""Composition of the parser, static lint rules and solver checks."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from formir.dsl.ast_models import SurveyAST, Terminate
from formir.dsl.parser import ParseError, parse
from formir.linter.cfg import ControlFlowGraph, build_cfg
from formir.linter.diagnostics import Diagnostic, error
from formir.linter.solver import AnalysisLimit, Proof, Status, SymbolicExecution, Witness
from formir.linter.symbols import SymbolTable
from formir.linter.rules.structure import validate

@dataclass(frozen=True)
class Analysis:
    cfg: ControlFlowGraph
    diagnostics: list[Diagnostic] = field(default_factory=list)
    quota_status: dict[str, Status] = field(default_factory=dict)
    witnesses: dict[str, Witness] = field(default_factory=dict)
    branch_status: dict[str, Status] = field(default_factory=dict)
    quota_witnesses: dict[str, Witness] = field(default_factory=dict)

    @property
    def valid(self) -> bool:
        return all(diagnostic.severity != "error" for diagnostic in self.diagnostics)


def _json_witness(witness: Witness | None):
    if witness is None:
        return None
    answers = {}
    for (question, path), answer in witness.items():
        suffix = json.dumps(path, ensure_ascii=False, separators=(",", ":")) if path else ""
        if isinstance(answer, tuple):
            answer = list(answer)
        elif isinstance(answer, dict):
            # Arrays retain the distinction between number codes and strings.
            answer = [{"row": row, "column": column} for row, column in answer.items()]
        answers[question + suffix] = answer
    return {"answers": answers}


def _ordered(diagnostics):
    return sorted(
        diagnostics,
        key=lambda item: (item.line, item.col, item.code, item.node_id or "", item.message),
    )


def _proof_diagnostic(code, message, node_id, span, proof, upstream=()):
    related = tuple(
        sorted(
            set(proof.core).union(upstream).difference({span}),
            key=lambda item: (item.start_offset, item.end_offset),
        )
    )
    return error(
        code,
        message,
        span,
        node_id,
        related_spans=related,
        counterexample=(
            _json_witness(proof.witness)
            if proof.status == "sat"
            else {
                "solver_status": proof.status,
                "reason": proof.explanation,
                "constraint_lines": sorted({item.line for item in related}),
            }
        ),
    )


def _run_symbolic(survey, symbols, cfg, timeout_ms, instance_limit):
    executor = SymbolicExecution(
        survey, symbols, timeout_ms=timeout_ms, instance_limit=instance_limit
    )
    targets = executor.targets
    diagnostics = []

    def run(possibilities, label, node_id, span, *, witness=False, completed=False):
        proof = executor.check(possibilities, witness=witness, completed=completed)
        if proof.status == "unknown":
            diagnostics.append(
                _proof_diagnostic(
                    "E12_PROOF_INCONCLUSIVE",
                    f"Z3 could not decide {label}",
                    node_id,
                    span,
                    proof,
                )
            )
        return proof

    def upstream_terminations(node_id):
        binding = symbols.by_node[node_id]
        return tuple(
            earlier.node.span
            for earlier in symbols.bindings[: binding.index]
            if isinstance(earlier.node, Terminate)
        )

    for node_id, possibilities in targets.reachable.items():
        node = symbols.by_node[node_id].node
        proof = run(possibilities, "node reachability", node_id, node.span)
        if proof.status == "unsat":
            diagnostics.append(
                _proof_diagnostic(
                    "E04_UNREACHABLE_NODE",
                    "This node is unreachable under its guard and upstream logic",
                    node_id,
                    node.span,
                    proof,
                    upstream_terminations(node_id),
                )
            )

    for (node_id, span, source), possibilities in targets.pipes.items():
        proof = run(possibilities, "pipe safety", node_id, span, witness=True)
        if proof.status == "sat":
            diagnostics.append(
                _proof_diagnostic(
                    "E05_PIPE_EMPTY_RISK",
                    f"${{{source}.selected}} can be empty on a reachable path",
                    node_id,
                    span,
                    proof,
                )
            )

    for node_id, possibilities in targets.domains.items():
        node = symbols.by_node[node_id].node
        source = node.options_from
        span = source.span if source else node.span
        proof = run(possibilities, "option availability", node_id, span, witness=True)
        if proof.status == "sat":
            diagnostics.append(
                _proof_diagnostic(
                    "E05_PIPE_EMPTY_RISK" if source else "E11_INVALID_MODEL",
                    "The dynamic option mask can leave too few options to answer"
                    if source
                    else "The choice domain cannot satisfy this question's selection bounds",
                    node_id,
                    span,
                    proof,
                )
            )

    quotas = {}
    quota_witnesses = {}
    for node_id, possibilities in targets.quotas.items():
        node = symbols.by_node[node_id].node
        proof = run(possibilities, "quota eligibility", node_id, node.span)
        quotas[node_id] = proof.status
        if proof.status == "unsat":
            diagnostics.append(
                _proof_diagnostic(
                    "E08_QUOTA_UNSAT",
                    "Quota match contradicts answer domains or upstream termination logic",
                    node_id,
                    node.span,
                    proof,
                    upstream_terminations(node_id),
                )
            )
        elif proof.status == "sat":
            completion = run(
                possibilities,
                "quota-eligible completion",
                node_id,
                node.span,
                witness=True,
                completed=True,
            )
            if completion.witness is not None:
                quota_witnesses[node_id] = completion.witness

    for (node_id, cut_name), condition in targets.cuts.items():
        banner = symbols.by_node[node_id].node
        cut = next(cut for cut in banner.cuts if cut.name == cut_name)
        proof = run(condition, "reporting cohort reachability", node_id, cut.span)
        if proof.status == "unsat":
            exclusions = tuple(
                binding.node.span for binding in symbols.bindings
                if isinstance(binding.node, Terminate)
            )
            diagnostics.append(
                _proof_diagnostic(
                    "E10_BASE_DRIFT",
                    f"Banner cut {cut_name} has no eligible completed respondents",
                    node_id,
                    cut.span,
                    proof,
                    exclusions,
                )
            )

    witnesses = {}
    branch_status = {}
    for target, possibilities in targets.branches.items():
        node_id, _, _ = target.rpartition(":")
        node = symbols.by_node[node_id].node
        proof = run(possibilities, f"branch {target}", node_id, node.span, witness=True)
        branch_status[target] = proof.status
        if proof.witness is not None:
            witnesses[target] = proof.witness
    return Analysis(cfg, _ordered(diagnostics), quotas, witnesses, branch_status, quota_witnesses)


def analyze(
    survey: SurveyAST,
    *,
    timeout_ms: int = 1500,
    instance_limit: int = 2048,
) -> Analysis:
    """Return the CFG, quota statuses, diagnostics and branch witnesses."""

    symbols = SymbolTable(survey)
    cfg = build_cfg(survey)
    diagnostics = validate(symbols)
    if diagnostics:
        return Analysis(cfg, _ordered(diagnostics))
    try:
        return _run_symbolic(survey, symbols, cfg, timeout_ms, instance_limit)
    except AnalysisLimit as exc:
        diagnostic = error(
            "E12_PROOF_INCONCLUSIVE",
            str(exc),
            survey.span,
            counterexample={"solver_status": "unknown"},
        )
        return Analysis(cfg, [diagnostic])


def lint(source: str | SurveyAST, *, timeout_ms: int = 1500) -> list[Diagnostic]:
    """Accept either raw FormIR or a typed AST and return sorted diagnostics."""

    try:
        survey = parse(source) if isinstance(source, str) else source
    except ParseError as exc:
        return [error("E01_SYNTAX", str(exc), exc.span)]
    return analyze(survey, timeout_ms=timeout_ms).diagnostics
