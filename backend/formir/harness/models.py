"""Strict contracts for provider responses, stage artifacts, and traces."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from formir.dsl.ast_models import SourceSpan
from formir.linter.diagnostics import Diagnostic
from formir.vm.models import ConservationReport, CoverageReport, CrossTab, QuotaState, SimulationConfig

SpecKind = Literal["question", "terminate", "pipe", "quota", "loop", "banner", "note"]
StageId = Literal["decompose", "compile", "simulate", "synthesize"]
GateId = Literal[1, 2, 3]
StepStatus = Literal["pending", "running", "passed", "quarantined", "failed", "skipped"]
RunStatus = Literal["queued", "running", "verified", "quarantined", "failed"]
InputKind = Literal["raw_spec", "formir", "demo"]


class Contract(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True, extra="forbid", hide_input_in_errors=True)


class SpecNodeDraft(Contract):
    id: str = Field(min_length=1)
    kind: SpecKind
    verbatim: str = Field(min_length=1)
    start_offset: int | None = Field(default=None, ge=0)
    question_id: str | None = None
    intent: str | None = None


class AmbiguityDraft(Contract):
    node_id: str
    message: str = Field(min_length=1)
    interpretations: tuple[str, ...] = Field(min_length=2)


class SpecDraft(Contract):
    nodes: tuple[SpecNodeDraft, ...]
    ambiguities: tuple[AmbiguityDraft, ...] = ()


class SpecNode(Contract):
    id: str
    kind: SpecKind
    verbatim: str
    span: SourceSpan | None = None
    question_id: str | None = None
    intent: str | None = None


class Ambiguity(AmbiguityDraft):
    span: SourceSpan | None = None


class SpecAST(Contract):
    schema_version: Literal[1] = 1
    nodes: tuple[SpecNode, ...]
    ambiguities: tuple[Ambiguity, ...] = ()


class NodeAnchor(Contract):
    node_id: str
    spec_node_id: str


class CompileResponse(Contract):
    formir: str | None = Field(min_length=1)
    node_anchors: tuple[NodeAnchor, ...]
    ambiguities: tuple[AmbiguityDraft, ...] = ()


class Replace(Contract):
    op: Literal["replace"]
    target_id: str
    replacement: str = Field(min_length=1)


class Remove(Contract):
    op: Literal["remove"]
    target_id: str


class Insert(Contract):
    op: Literal["insert_before", "insert_after"]
    target_id: str
    replacement: str = Field(min_length=1)


PatchOperation = Annotated[Replace | Remove | Insert, Field(discriminator="op")]


class RepairResponse(Contract):
    # Both provider APIs accept the anyOf emitted for this ordinary union.
    operations: tuple[Replace | Remove | Insert, ...] = Field(min_length=1)
    rationale: str = Field(min_length=1)


class PatchSet(Contract):
    base_revision: int
    operations: tuple[PatchOperation, ...]
    rationale: str
    affected_node_ids: tuple[str, ...]


class PatchAttempt(Contract):
    iteration: int
    status: Literal["applied", "rejected"]
    patch: PatchSet | None = None
    diagnostics_before: tuple[Diagnostic, ...] = ()
    diagnostics_after: tuple[Diagnostic, ...] = ()
    reason: str | None = None


class GateResult(Contract):
    id: GateId
    status: StepStatus = "pending"
    diagnostics: tuple[Diagnostic, ...] = ()


class StageResult(Contract):
    id: StageId
    status: StepStatus = "pending"
    diagnostics: tuple[Diagnostic, ...] = ()
    duration_ms: int | None = None


class SimulationSummary(Contract):
    config: SimulationConfig
    crosstab: CrossTab
    conservation: ConservationReport
    coverage: CoverageReport
    quotas: tuple[QuotaState, ...]
    outcomes: dict[str, int]


Metric = Literal["count", "base", "percentage", "count_difference", "percentage_point_difference"]


class FindingClaim(Contract):
    metric: Metric
    cell_id: str
    comparison_cell_id: str | None = None
    value: int | float = Field(allow_inf_nan=False)
    decimals: int = Field(default=0, ge=0, le=2)


class SynthesisResponse(Contract):
    findings: tuple[FindingClaim, ...] = Field(max_length=8)


class Finding(Contract):
    text: str
    cell_ids: tuple[str, ...]
    claim: FindingClaim


class Proposal(Contract):
    id: str
    run_id: str
    status: Literal["pending", "approved", "rejected"] = "pending"
    revision: int = 1
    source: str
    original_ir: str | None
    proposed_ir: str | None
    anchors: tuple[SpecNode, ...] = ()
    node_anchors: tuple[NodeAnchor, ...] = ()
    ambiguities: tuple[Ambiguity, ...] = ()
    diagnostics: tuple[Diagnostic, ...] = ()
    patches: tuple[PatchAttempt, ...] = ()
    blocked_gate: GateId


class Run(Contract):
    id: str
    trace_id: str
    status: RunStatus
    mode: Literal["live", "offline"]
    input_kind: InputKind
    source: str
    spec_ast: SpecAST | None = None
    original_ir: str | None = None
    formir: str | None = None
    node_anchors: tuple[NodeAnchor, ...] = ()
    stages: tuple[StageResult, ...]
    gates: tuple[GateResult, ...]
    diagnostics: tuple[Diagnostic, ...] = ()
    patches: tuple[PatchAttempt, ...] = ()
    simulation: SimulationSummary | None = None
    findings: tuple[Finding, ...] = ()
    proposal: Proposal | None = None


class TraceEvent(Contract):
    run_id: str
    trace_id: str
    timestamp: str
    event: str
    status: str
    stage: StageId | None = None
    gate: GateId | None = None
    duration_ms: int | None = None
    diagnostic_codes: tuple[str, ...] = ()
    skill_hashes: dict[str, str] = Field(default_factory=dict)
    provider: str | None = None
    model: str | None = None
    usage: dict[str, int] = Field(default_factory=dict)
    seed: int | None = None
    n: int | None = None
