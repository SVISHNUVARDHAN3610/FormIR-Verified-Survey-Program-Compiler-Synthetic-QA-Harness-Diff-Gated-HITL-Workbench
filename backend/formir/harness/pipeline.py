"""Four stages with explicit verification and quarantined artifacts."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from time import perf_counter
from uuid import uuid4

from formir.config import Settings, load_settings
from formir.dsl.ast_models import SourceSpan
from formir.dsl.parser import parse
from formir.dsl.serializer import serialize
from formir.linter.diagnostics import Diagnostic, error
from formir.vm.models import SimulationConfig
from formir.vm.runtime import InvalidProgram, simulate

from .demos import load_demo
from .findings import NumericGroundingError
from .gates import attach_ambiguities, gate_one, gate_three, gate_two
from .models import (
    Ambiguity, GateId, GateResult, InputKind, Proposal, Run, RunStatus, SpecAST, StageId, StageResult,
    StepStatus, TraceEvent,
)
from .patcher import run_repairs
from .providers import GenerationProvider, ProviderError, provider_for_settings
from .skills_loader import load_skills
from .stages.compile import compile_candidate
from .stages.decompose import decompose
from .stages.simulate import summarize
from .stages.synthesize import synthesize
from .tracing import Tracer, tracer_for_settings

STAGES: tuple[StageId, ...] = ("decompose", "compile", "simulate", "synthesize")
GATES: tuple[GateId, ...] = (1, 2, 3)


@dataclass(frozen=True)
class PipelineOptions:
    skills: bool = True
    repair: bool = True
    gates: bool = True


@dataclass(frozen=True)
class PipelineHooks:
    after_stage_1: Callable[[SpecAST], SpecAST] | None = None
    after_stage_2: Callable[[str], str] | None = None


class _RunState:
    def __init__(
        self, run: Run, tracer: Tracer, on_event: Callable[[TraceEvent], None] | None,
        simulation: SimulationConfig, provider: GenerationProvider | None, skill_hashes: dict[str, str],
    ):
        self.run = run
        self.tracer = tracer
        self.on_event = on_event
        self.simulation = simulation
        self.provider = provider
        self.skill_hashes = skill_hashes
        self.started: dict[StageId, float] = {}

    def update(self, **values) -> None:
        self.run = self.run.model_copy(update=values)

    def emit(
        self, event: str, status: str, *,
        stage: StageId | None = None, gate: GateId | None = None,
        duration_ms: int | None = None, diagnostics: tuple[Diagnostic, ...] = (),
    ) -> None:
        trace_event = TraceEvent(
            run_id=self.run.id, trace_id=self.run.trace_id, event=event, status=status,
            timestamp=datetime.now(timezone.utc).isoformat(), stage=stage, gate=gate,
            duration_ms=duration_ms, diagnostic_codes=tuple(item.code for item in diagnostics),
            provider=getattr(self.provider, "name", None), model=getattr(self.provider, "model", None),
            usage=dict(getattr(self.provider, "usage", {})), skill_hashes=self.skill_hashes,
            seed=self.simulation.seed, n=self.simulation.n,
        )
        self.tracer.emit(trace_event)
        if self.on_event is not None:
            self.on_event(trace_event)

    def stage(
        self, stage: StageId, status: StepStatus, diagnostics: tuple[Diagnostic, ...] = (),
    ) -> None:
        duration = None
        if status == "running":
            self.started[stage] = perf_counter()
        elif stage in self.started:
            duration = round((perf_counter() - self.started.pop(stage)) * 1000)
        item = StageResult(id=stage, status=status, diagnostics=diagnostics, duration_ms=duration)
        self.update(stages=tuple(item if entry.id == stage else entry for entry in self.run.stages))
        self.emit(
            "stage_started" if status == "running" else "stage_finished", status,
            stage=stage, duration_ms=duration, diagnostics=diagnostics,
        )

    def gate(self, item: GateResult) -> None:
        self.update(gates=tuple(item if entry.id == item.id else entry for entry in self.run.gates))
        self.emit("gate_finished", item.status, gate=item.id, diagnostics=item.diagnostics)

    def finish(self, status: RunStatus, diagnostics: tuple[Diagnostic, ...] = ()) -> Run:
        for stage in self.run.stages:
            if stage.status == "pending":
                self.stage(stage.id, "skipped")
        for gate in self.run.gates:
            if gate.status == "pending":
                self.gate(GateResult(id=gate.id, status="skipped"))
        self.update(status=status, diagnostics=diagnostics)
        self.tracer.finish(self.run)
        self.emit("run_finished", status, diagnostics=diagnostics)
        return self.run

    def fail(self, stage: StageId, code: str, message: str) -> Run:
        diagnostics = (error(code, message, SourceSpan()),)
        self.stage(stage, "failed", diagnostics)
        return self.finish("failed", diagnostics)

    def quarantine(self, gate: GateResult, ambiguities: tuple[Ambiguity, ...] = ()) -> Run:
        self.update(proposal=Proposal(
            id=str(uuid4()), run_id=self.run.id, source=self.run.source,
            original_ir=self.run.original_ir, proposed_ir=self.run.formir,
            anchors=self.run.spec_ast.nodes if self.run.spec_ast else (),
            node_anchors=self.run.node_anchors, ambiguities=ambiguities,
            diagnostics=gate.diagnostics, patches=self.run.patches, blocked_gate=gate.id,
        ))
        return self.finish("quarantined", gate.diagnostics)


def run_pipeline(
    source: str, *, provider: GenerationProvider | None = None, input_kind: InputKind = "raw_spec",
    simulation: SimulationConfig | None = None, options: PipelineOptions | None = None,
    hooks: PipelineHooks | None = None, tracer: Tracer | None = None, settings: Settings | None = None,
    on_event: Callable[[TraceEvent], None] | None = None, run_id: str | None = None,
    trace_id: str | None = None,
) -> Run:
    """Compile raw spec text, a registered demo ID, or directly supplied FormIR."""
    options = options or PipelineOptions()
    hooks = hooks or PipelineHooks()
    simulation = simulation or SimulationConfig()
    if input_kind == "demo":
        demo = load_demo(source)
        source = demo.source
        provider = provider if provider is not None else demo.provider()
    if input_kind != "formir":
        source = source.replace("\r\n", "\n")
    if settings is None and (tracer is None or input_kind == "raw_spec" and provider is None):
        settings = load_settings()
    tracer = tracer if tracer is not None else tracer_for_settings(settings or Settings())
    skills = load_skills() if options.skills and input_kind != "formir" else ()
    provider_failure = None
    if input_kind == "raw_spec" and provider is None:
        try:
            provider = provider_for_settings(settings or Settings())
        except ProviderError as exc:
            provider_failure = str(exc)
    state = _RunState(
        Run(
            id=run_id or str(uuid4()), trace_id=trace_id or str(uuid4()), status="running",
            mode=getattr(provider, "mode", "offline"), input_kind=input_kind, source=source,
            stages=tuple(StageResult(id=stage) for stage in STAGES),
            gates=tuple(GateResult(id=gate) for gate in GATES),
        ),
        tracer, on_event, simulation, provider, {skill.filename: skill.sha256 for skill in skills},
    )
    state.emit("run_started", "running")
    spec = None
    if input_kind == "formir":
        state.stage("decompose", "skipped")
        state.gate(GateResult(id=1, status="skipped"))
    else:
        state.stage("decompose", "running")
        if provider_failure is not None:
            return state.fail("decompose", "H06_PROVIDER", provider_failure)
        try:
            spec = decompose(source, provider)
            if hooks.after_stage_1 is not None:
                spec = hooks.after_stage_1(spec)
        except ProviderError as exc:
            return state.fail("decompose", "H06_PROVIDER", str(exc))
        state.update(spec_ast=spec)
        state.stage("decompose", "passed")
        gate = gate_one(source, spec) if options.gates else GateResult(id=1, status="skipped")
        state.gate(gate)
        if gate.status == "quarantined":
            return state.quarantine(gate, spec.ambiguities)

    state.stage("compile", "running")
    anchors = ()
    ambiguities = ()
    if spec is None:
        candidate = source
    else:
        try:
            draft = compile_candidate(spec, provider, skills)
        except ProviderError as exc:
            return state.fail("compile", "H06_PROVIDER", str(exc))
        candidate, anchors = draft.formir, draft.node_anchors
        ambiguities = (*spec.ambiguities, *attach_ambiguities(spec, draft.ambiguities))
    if candidate is None:
        diagnostics = (error("H03_COMPILER_ANCHOR", "A grounded FormIR draft could not be compiled", SourceSpan()),)
        state.update(node_anchors=anchors)
        if not options.gates:
            state.stage("compile", "failed", diagnostics)
            return state.finish("failed", diagnostics)
        gate = GateResult(id=2, status="quarantined", diagnostics=diagnostics)
        state.stage("compile", "quarantined", diagnostics)
        state.gate(gate)
        return state.quarantine(gate, ambiguities)
    if hooks.after_stage_2 is not None:
        candidate = hooks.after_stage_2(candidate)
    state.update(original_ir=candidate, formir=candidate, node_anchors=anchors)

    def verify(text: str) -> GateResult:
        return gate_two(text, spec if options.gates else None, anchors, ambiguities=ambiguities if options.gates else ())

    checked = verify(candidate) if options.gates or options.repair and spec is not None else None
    if checked is not None and options.repair and spec is not None and checked.status != "passed":
        candidate, _, patches = run_repairs(
            candidate, checked.diagnostics, provider, skills, spec,
            frozenset(anchor.node_id for anchor in anchors), lambda text: verify(text).diagnostics,
        )
        if patches:
            state.update(formir=candidate, patches=patches)
            checked = verify(candidate)
            for attempt in patches:
                state.emit("repair_attempt", attempt.status, stage="compile", diagnostics=attempt.diagnostics_before)
    gate = checked if options.gates and checked is not None else GateResult(id=2, status="skipped")
    if gate.status == "quarantined":
        state.stage("compile", "quarantined", gate.diagnostics)
        state.gate(gate)
        return state.quarantine(gate, ambiguities)
    state.stage("compile", "passed", gate.diagnostics)
    state.gate(gate)

    state.stage("simulate", "running")
    try:
        sample = simulate(candidate, simulation)
    except InvalidProgram as exc:
        state.stage("simulate", "failed", exc.diagnostics)
        return state.finish("failed", exc.diagnostics)
    program = parse(candidate)
    state.update(formir=serialize(program))
    checked_sample = gate_three(program, sample)
    gate = checked_sample if options.gates else GateResult(id=3, status="skipped")
    if checked_sample.status == "quarantined":
        state.stage("simulate", "quarantined" if options.gates else "failed", checked_sample.diagnostics)
        state.gate(gate)
        if options.gates:
            return state.quarantine(gate)
        return state.finish("failed", checked_sample.diagnostics)
    state.update(simulation=summarize(sample))
    state.stage("simulate", "passed")
    state.gate(gate)

    state.stage("synthesize", "running")
    try:
        findings = synthesize(sample.crosstab, provider)
    except ProviderError as exc:
        return state.fail("synthesize", "H06_PROVIDER", str(exc))
    except NumericGroundingError as exc:
        return state.fail("synthesize", "H07_NUMERIC_GROUNDING", str(exc))
    state.update(findings=findings)
    state.stage("synthesize", "passed")
    return state.finish("verified")
