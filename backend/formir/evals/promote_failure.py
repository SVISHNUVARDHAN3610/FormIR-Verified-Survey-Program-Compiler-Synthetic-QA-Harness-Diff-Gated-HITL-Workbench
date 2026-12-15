"""Promote a failed run or a rejected proposal into reviewed regression artifacts."""

from __future__ import annotations

import json
from hashlib import sha256
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

import yaml

from formir.config import ConfigurationError, Settings, load_settings
from formir.dsl.parser import ParseError, parse
from formir.dsl.serializer import serialize
from formir.harness.gates import gate_one, gate_two
from formir.harness.models import Ambiguity, Contract, InputKind, NodeAnchor, Proposal, SpecAST
from formir.harness.tracing import _Redactor, load_trace_artifact
from formir.linter.diagnostics import Diagnostic
from formir.linter.engine import lint
from formir.paths import project_root

SKILL_BY_CODE = {
    "E03_FORWARD_PIPE": "piping_and_loops.md",
    "E05_PIPE_EMPTY_RISK": "piping_and_loops.md",
    "E06_LOOP_SCOPE_LEAK": "piping_and_loops.md",
    "E07_UNBOUNDED_LOOP": "piping_and_loops.md",
    "E08_QUOTA_UNSAT": "quotas_and_base_sizes.md",
    "E10_BASE_DRIFT": "quotas_and_base_sizes.md",
    "H05_CONSERVATION": "quotas_and_base_sizes.md",
    "H07_NUMERIC_GROUNDING": "quotas_and_base_sizes.md",
}

SKILL_GUIDANCE = {
    "E03_FORWARD_PIPE": "Require the producer to precede every reachable use of its value.",
    "E05_PIPE_EMPTY_RISK": "Check for unanswered and empty selections on every path reaching the consumer.",
    "E06_LOOP_SCOPE_LEAK": "Restrict each loop variable to its own body and nested scopes.",
    "E07_UNBOUNDED_LOOP": "Require an explicit finite iteration bound for selections.",
    "E08_QUOTA_UNSAT": "Check quota membership against the path and answer domains before offering a repair.",
    "E10_BASE_DRIFT": "Check that each reporting cut has a path to a quota-admissible completion.",
    "H05_CONSERVATION": "Verify eligible completed respondents and loop observations independently.",
    "H07_NUMERIC_GROUNDING": "Recompute each quantitative claim using the counts and bases in its cited cells.",
}


class RegressionEvidence(Contract):
    source: str
    formir: str | None = None
    diagnostics: tuple[Diagnostic, ...] = ()
    rejection_reason: str | None = None
    proposal_id: str | None = None
    input_kind: InputKind = "raw_spec"
    spec_ast: SpecAST | None = None
    node_anchors: tuple[NodeAnchor, ...] = ()
    ambiguities: tuple[Ambiguity, ...] = ()

    @classmethod
    def from_proposal(cls, proposal: Proposal, *, reason: str) -> RegressionEvidence:
        return cls(
            source=proposal.source, formir=proposal.proposed_ir or proposal.original_ir,
            diagnostics=proposal.diagnostics, rejection_reason=reason, proposal_id=proposal.id,
            spec_ast=SpecAST(nodes=proposal.anchors, ambiguities=proposal.ambiguities) if proposal.anchors else None,
            node_anchors=proposal.node_anchors, ambiguities=proposal.ambiguities,
        )


class RegressionCase(Contract):
    schema_version: Literal[1] = 1
    id: str
    trace_id: str | None = None
    replay: Literal["lint", "gate_one", "gate_two", "manual_review"]
    expected_diagnostic: str | None = None
    evidence: RegressionEvidence


class PromotionResult(Contract):
    regression_path: str
    skill_patch_path: str
    created: bool


def replay_regression(case: RegressionCase) -> bool | None:
    evidence = case.evidence
    if case.replay == "lint" and evidence.formir is not None:
        diagnostics = lint(evidence.formir)
    elif case.replay == "gate_one" and evidence.spec_ast is not None:
        diagnostics = gate_one(evidence.source, evidence.spec_ast).diagnostics
    elif case.replay == "gate_two" and evidence.spec_ast is not None and evidence.formir is not None:
        diagnostics = gate_two(
            evidence.formir, evidence.spec_ast, evidence.node_anchors, ambiguities=evidence.ambiguities,
        ).diagnostics
    else:
        return None
    return any(item.code == case.expected_diagnostic for item in diagnostics)


def _reduce(formir: str, expected: Diagnostic) -> str:
    try:
        program = parse(formir)
    except ParseError:
        return formir

    def reproduces(source: str) -> bool:
        return any(
            item.code == expected.code and (expected.node_id is None or item.node_id == expected.node_id)
            for item in lint(source)
        )

    index = 0
    while index < len(program.statements):
        remaining = (*program.statements[:index], *program.statements[index + 1:])
        if not remaining:
            break
        candidate = program.model_copy(update={"statements": remaining})
        if reproduces(serialize(candidate)):
            program = candidate
        else:
            index += 1
    return serialize(program)


def _relevant_source(evidence: RegressionEvidence, node_id: str | None, reduced: str) -> str:
    if evidence.input_kind == "formir":
        return reduced
    if evidence.spec_ast is None or node_id is None:
        return evidence.source
    linked = {anchor.spec_node_id for anchor in evidence.node_anchors if anchor.node_id == node_id}
    excerpts = [
        node.verbatim for node in evidence.spec_ast.nodes if node.question_id == node_id or node.id in linked
    ]
    return "\n".join(excerpts) if excerpts else evidence.source


def _extract(case_id: str, trace_id: str, evidence: RegressionEvidence) -> RegressionCase:
    formir = evidence.formir
    for observed in evidence.diagnostics:
        if formir is not None:
            diagnostic = next((item for item in lint(formir) if item.code == observed.code), None)
            if diagnostic is not None:
                reduced = _reduce(formir, diagnostic)
                return RegressionCase(
                    id=case_id, trace_id=trace_id, replay="lint", expected_diagnostic=diagnostic.code,
                    evidence=RegressionEvidence(
                        source=_relevant_source(evidence, diagnostic.node_id, reduced),
                        formir=reduced, diagnostics=(observed,),
                        rejection_reason=evidence.rejection_reason, proposal_id=evidence.proposal_id,
                        input_kind=evidence.input_kind,
                    ),
                )
        if evidence.spec_ast and observed.code in {"H01_SOURCE_MISSING", "H02_SOURCE_ANCHOR", "H03_COMPILER_ANCHOR", "H04_AMBIGUOUS"}:
            case = RegressionCase(
                id=case_id, trace_id=trace_id,
                replay="gate_one" if observed.code.startswith(("H01", "H02")) else "gate_two",
                expected_diagnostic=observed.code, evidence=evidence,
            )
            if replay_regression(case):
                return case
    return RegressionCase(
        id=case_id, trace_id=trace_id, replay="manual_review",
        expected_diagnostic=evidence.diagnostics[0].code if evidence.diagnostics else None, evidence=evidence,
    )


def _atomic_write(target: Path, text: str) -> None:
    temporary = target.with_name(f".{target.name}.{uuid4().hex}.tmp")
    try:
        temporary.write_text(text, encoding="utf-8")
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)


def _draft(case: RegressionCase) -> str:
    code = case.expected_diagnostic
    skill = SKILL_BY_CODE.get(code, "skip_logic.md")
    guidance = SKILL_GUIDANCE.get(code, "Keep source interpretation anchored and escalate contradictory instructions.")
    return (
        f"# Proposed addition to {skill}\n\n"
        f"Review together with regression `{case.id}` and diagnostic `{code or 'unclassified'}`.\n\n"
        "## Suggested text\n\n"
        f"{guidance}\n"
    )


def promote_failure(
    trace_id: str, *, root: Path | None = None, trace_dir: Path | None = None,
    rejected: RegressionEvidence | None = None, settings: Settings | None = None,
) -> PromotionResult:
    try:
        trace_id = str(UUID(trace_id))
    except (AttributeError, ValueError, TypeError):
        raise ValueError("Invalid trace identifier") from None
    root = project_root() if root is None else root
    if rejected is None:
        run = load_trace_artifact(trace_id, root=trace_dir if trace_dir is not None else root / "traces")
        if run.status not in {"failed", "quarantined"}:
            raise ValueError("The trace must be failed, quarantined, or linked to a rejected proposal")
        rejected = RegressionEvidence(
            source=run.source, formir=run.formir or run.original_ir, diagnostics=run.diagnostics,
            input_kind=run.input_kind, spec_ast=run.spec_ast, node_anchors=run.node_anchors,
            ambiguities=run.proposal.ambiguities if run.proposal is not None else (),
        )
    if settings is None:
        local = root / "local.env"
        try:
            settings = load_settings(local if local.is_file() else None)
        except ConfigurationError:
            settings = Settings()
    safe = _Redactor(settings).clean(rejected.model_dump(mode="json"))
    evidence = RegressionEvidence.model_validate_json(json.dumps(safe))
    key = sha256(f"{trace_id}:{evidence.proposal_id or ''}".encode()).hexdigest()[:16]
    case_id = f"REG_{key}"
    regression_dir = root / "evals" / "regressions"
    skills_dir = root / "evals" / "skill_patches"
    regression_dir.mkdir(parents=True, exist_ok=True)
    skills_dir.mkdir(parents=True, exist_ok=True)
    regression = regression_dir / f"{case_id}.yaml"
    patch = skills_dir / f"{case_id}.md"
    created = not regression.exists()
    if created:
        case = _extract(case_id, trace_id, evidence)
        _atomic_write(regression, yaml.safe_dump(case.model_dump(mode="json"), sort_keys=False, allow_unicode=True))
    elif not patch.exists():
        case = RegressionCase.model_validate_json(json.dumps(yaml.safe_load(regression.read_text(encoding="utf-8"))))
    if not patch.exists():
        _atomic_write(patch, _draft(case))
    return PromotionResult(regression_path=str(regression), skill_patch_path=str(patch), created=created)
