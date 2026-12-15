"""Published request and response contracts for compilation and review."""

from typing import Literal

from pydantic import Field, model_validator

from formir.evals.models import EvalReport
from formir.harness.models import Contract, InputKind, Proposal, Run, TraceEvent
from formir.linter.diagnostics import Diagnostic
from formir.vm.models import BlastRadiusReport, SimulationConfig

MAX_SOURCE = 120_000
MAX_SAMPLE = 10_000
ProposalStatus = Literal["pending", "approved", "rejected"]


class CompileRequest(Contract):
    input_kind: InputKind
    raw_spec: str | None = Field(default=None, max_length=MAX_SOURCE)
    demo_id: str | None = Field(default=None, max_length=64)
    seed: int = Field(default=42, ge=-(2**53 - 1), le=2**53 - 1)
    n: int = Field(default=1000, ge=1, le=MAX_SAMPLE)

    @model_validator(mode="after")
    def validate_input(self):
        if self.input_kind == "demo":
            if not self.demo_id or self.raw_spec is not None:
                raise ValueError("Demo requests require only a demo identifier")
        elif not self.raw_spec or not self.raw_spec.strip() or self.demo_id is not None:
            raise ValueError("Provide the source text for the selected input mode")
        return self

    def simulation(self) -> SimulationConfig:
        return SimulationConfig(n=self.n, seed=self.seed)


class CompileResponse(Contract):
    run_id: str
    trace_id: str
    status: Literal["queued"] = "queued"
    events_url: str


class HealthResponse(Contract):
    status: Literal["ok", "unavailable"]
    storage: Literal["ready", "unavailable"]
    provider_available: bool


class DemoResponse(Contract):
    id: str
    title: str
    description: str
    raw_spec: str
    expected_outcome: Literal["verified", "quarantined"]


class VerifyRequest(Contract):
    expected_revision: int = Field(ge=1)
    edited_ir: str | None = Field(default=None, min_length=1, max_length=MAX_SOURCE)


class RejectRequest(Contract):
    expected_revision: int = Field(ge=1)
    reason: str = Field(min_length=1, max_length=2000)

    @model_validator(mode="after")
    def validate_reason(self):
        if not self.reason.strip():
            raise ValueError("Provide a reason for rejecting the proposal")
        return self


class PromotionStatus(Contract):
    status: Literal["pending", "promoted", "failed"]
    regression_path: str | None = None
    skill_patch_path: str | None = None
    error: str | None = None


class ProposalDetail(Proposal):
    verified: bool = False
    promotion: PromotionStatus | None = None
    applied_ir: str | None = None
    decision_reason: str | None = None


class ProposalPage(Contract):
    items: tuple[ProposalDetail, ...]
    total: int
    limit: int
    offset: int


class VerifyResponse(Contract):
    proposal: ProposalDetail
    verified: bool
    blast_radius: BlastRadiusReport


class EvalResponse(Contract):
    status: Literal["ready", "unavailable"]
    report: EvalReport | None = None


class ErrorResponse(Contract):
    detail: str
    diagnostics: tuple[Diagnostic, ...] = ()


class StoredRun(Contract):
    request: CompileRequest
    run: Run


class StoredEvent(Contract):
    id: int
    event: TraceEvent
