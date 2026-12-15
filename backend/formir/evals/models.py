"""Versioned evaluation inputs, case outcomes, and dashboard reports."""

from typing import Literal

from pydantic import Field, model_validator

from formir.harness.models import Contract, RunStatus
from formir.vm.models import Code, SimulationConfig

Variant = Literal["raw_llm", "+skills", "+lint_repair", "+stage_gates"]
FaultClass = Literal["dropped_screener", "wrong_option_code", "empty_pipe", "contradictory_quota"]
FaultStatus = Literal["repaired", "quarantined", "escaped", "inconclusive", "inapplicable"]
Dimension = Literal["spec_fidelity", "ambiguity_escalation", "patch_minimality", "numeric_grounding"]
Invariant = Literal["conservation", "no_unresolved_pipes", "no_downstream_artifacts"]


class CellAssertion(Contract):
    question_id: str
    cut_id: str = "all"
    option_code: Code | None = None
    grid_row: Code | None = None
    expected_count: int | None = Field(default=None, ge=0)
    expected_base: int | None = Field(default=None, ge=0)
    count_equals_base: bool = False

    @model_validator(mode="after")
    def has_assertion(self):
        if self.expected_count is None and self.expected_base is None and not self.count_equals_base:
            raise ValueError("Specify an expected count, base, or full-base count")
        return self


class AmbiguityAssertion(Contract):
    marker: str = Field(min_length=1)
    message: str = Field(min_length=1)
    interpretations: tuple[str, ...] = Field(min_length=2)


class GoldenExpected(Contract):
    outcome: Literal["verified", "quarantined"]
    required_nodes: tuple[str, ...] = ()
    required_diagnostics: tuple[str, ...] = ()
    forbidden_diagnostics: tuple[str, ...] = ()
    invariants: tuple[Invariant, ...] = ()
    crosstab_assertions: tuple[CellAssertion, ...] = ()
    ambiguity_assertions: tuple[AmbiguityAssertion, ...] = ()


class GoldenCase(Contract):
    schema_version: Literal[1] = 1
    id: str = Field(pattern=r"^T[1-4]_[0-9]{2}$")
    tier: int = Field(ge=1, le=4)
    title: str = Field(min_length=1)
    raw_spec: str = Field(min_length=1)
    reference_ir: str = ""
    expected: GoldenExpected
    simulation: SimulationConfig = SimulationConfig()

    @model_validator(mode="after")
    def correct_identity(self):
        if not self.id.startswith(f"T{self.tier}_"):
            raise ValueError("Case ID must match its tier")
        if self.expected.outcome == "verified" and not self.reference_ir.strip():
            raise ValueError("Verified cases require a reference program")
        return self


class Score(Contract):
    score: int = Field(ge=1, le=5)
    evidence: str = Field(min_length=1)


class JudgeScores(Contract):
    spec_fidelity: Score
    ambiguity_escalation: Score
    patch_minimality: Score
    numeric_grounding: Score


class HumanLabel(Contract):
    schema_version: Literal[1] = 1
    case_id: str
    variant: Variant
    dimension: Dimension
    score: int = Field(ge=1, le=5)
    label_source: Literal["human", "synthetic_fixture"]
    judge_fixture_score: int | None = Field(default=None, ge=1, le=5)

    @model_validator(mode="after")
    def fixture_provenance(self):
        if (self.judge_fixture_score is not None) != (self.label_source == "synthetic_fixture"):
            raise ValueError("Only synthetic calibration records supply a fixture judge score")
        return self


class Agreement(Contract):
    pairs: int
    observed_agreement: float | None
    kappa: float | None
    reason: str | None = None


class CalibrationRow(Contract):
    dimension: Dimension
    human: Agreement
    synthetic_fixture: Agreement


class CalibrationSummary(Contract):
    dimensions: tuple[CalibrationRow, ...]


class Rate(Contract):
    numerator: int
    denominator: int
    value: float | None


class CaseResult(Contract):
    case_id: str
    variant: Variant
    status: RunStatus
    expected_status: Literal["verified", "quarantined"]
    passed: bool
    parsed: bool
    semantic_verified: bool
    invariant_checks: tuple[bool, ...]
    crosstab_checks: tuple[bool, ...]
    ambiguity_expected: bool
    ambiguity_escalated: bool
    repairs_attempted: int
    repairs_successful: bool | None
    patch_minimal: bool | None
    numeric_grounded: bool | None
    diagnostic_codes: tuple[str, ...]
    latency_ms: int
    tokens: int | None
    judge: JudgeScores | None = None


class AblationRow(Contract):
    name: Variant
    cases: int
    metrics: dict[str, Rate]
    mean_latency_ms: float
    tokens: int | None


class FaultResult(Contract):
    case_id: str
    fault: FaultClass
    status: FaultStatus
    expected_diagnostic: str
    gate: int | None = None
    defense: str | None = None


class FaultRow(Contract):
    fault: FaultClass
    repaired: int
    quarantined: int
    escaped: int
    inconclusive: int
    inapplicable: int
    cecr: Rate


class FaultSummary(Contract):
    classes: tuple[FaultRow, ...]
    overall_cecr: Rate


class DatasetSimulation(Contract):
    seed: int
    n: int


class EvalManifest(Contract):
    run_id: str
    finished_at: str
    mode: Literal["fixture", "live"]
    provider: str
    model: str
    judge_enabled: bool
    dataset_sha256: str
    skill_sha256: dict[str, str]
    cases: int
    simulations: tuple[DatasetSimulation, ...]


class EvalReport(Contract):
    schema_version: Literal[1] = 1
    manifest: EvalManifest
    ablations: tuple[AblationRow, ...]
    fault_injection: FaultSummary
    calibration: CalibrationSummary
