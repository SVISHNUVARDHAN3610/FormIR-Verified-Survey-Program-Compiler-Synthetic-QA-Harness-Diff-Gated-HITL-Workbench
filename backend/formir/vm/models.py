"""Stable data contracts for simulation and review."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Code = int | str
Answer = Code | tuple[Code, ...] | dict[Code, Code]
InstancePath = tuple[Code, ...]


class VMModel(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)


class SimulationConfig(VMModel):
    n: int = Field(default=1000, ge=1)
    seed: int = 42


class AnswerOverride(VMModel):
    question_id: str
    path: InstancePath = ()
    answer: Answer


class RespondentPlan(VMModel):
    respondent_id: int
    overrides: tuple[AnswerOverride, ...] = ()


class Observation(VMModel):
    question_id: str
    path: InstancePath
    answer: Answer
    prompt: str
    eligible_codes: tuple[Code, ...] = ()


class ExecutionRecord(VMModel):
    respondent_id: int
    status: Literal["completed", "terminated", "quota_full", "invalid"]
    exit_node: str | None = None
    observations: tuple[Observation, ...] = ()
    answers: dict[str, Answer] = Field(default_factory=dict)
    visited: tuple[str, ...] = ()
    paths: tuple[tuple[str, InstancePath], ...] = ()
    branches: tuple[tuple[str, str], ...] = ()
    quotas: tuple[str, ...] = ()
    issue: str | None = None


class QuotaState(VMModel):
    quota_id: str
    target: int
    occupied: int
    excluded: int


class CoverageReport(VMModel):
    reachable: tuple[tuple[str, str], ...]
    observed: tuple[tuple[str, str], ...]
    uncovered: tuple[tuple[str, str], ...]


class CrossTabCell(VMModel):
    cell_id: str
    question_id: str
    cut_id: str
    option_code: Code
    grid_row: Code | None = None
    count: int
    base: int
    percentage: float | None


class CrossTab(VMModel):
    question_bases: dict[str, int]
    cells: tuple[CrossTabCell, ...]


class ConservationReport(VMModel):
    ok: bool
    violations: tuple[str, ...]


class SimulationResult(VMModel):
    config: SimulationConfig
    records: tuple[ExecutionRecord, ...]
    quotas: tuple[QuotaState, ...]
    coverage: CoverageReport
    crosstab: CrossTab
    conservation: ConservationReport


class QuotaDelta(VMModel):
    quota_id: str
    before: str | None
    after: str | None


class BaseDelta(VMModel):
    id: str
    before: int
    after: int
    delta: int


class BlastRadiusReport(VMModel):
    config: SimulationConfig
    cfg_added: tuple[tuple[str, str, str], ...]
    cfg_removed: tuple[tuple[str, str, str], ...]
    quota_changes: tuple[QuotaDelta, ...]
    question_bases: tuple[BaseDelta, ...] | None
    cell_bases: tuple[BaseDelta, ...] | None
    cell_counts: tuple[BaseDelta, ...] | None
    unavailable: tuple[str, ...] = ()
