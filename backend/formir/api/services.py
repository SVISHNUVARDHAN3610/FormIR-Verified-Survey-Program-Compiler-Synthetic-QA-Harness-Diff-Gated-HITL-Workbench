"""Application services connecting FastAPI routes to the compiler, VM, and SQLite."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from formir.config import Settings
from formir.dsl.ast_models import SourceSpan, SurveyAST
from formir.dsl.parser import ParseError, parse
from formir.dsl.serializer import serialize
from formir.evals.promote_failure import RegressionEvidence, promote_failure
from formir.evals.reporting import load_latest_report
from formir.harness.demos import DEMO_IDS, list_demos
from formir.harness.findings import build_offline_findings
from formir.harness.gates import gate_three
from formir.harness.models import GateResult, Run, StageResult, TraceEvent
from formir.harness.pipeline import GATES, STAGES, run_pipeline
from formir.harness.providers import FixtureProvider, provider_available
from formir.harness.stages.simulate import summarize
from formir.harness.stages.synthesize import synthesize
from formir.harness.tracing import tracer_for_settings
from formir.linter.diagnostics import Diagnostic, error
from formir.linter.engine import lint
from formir.paths import project_root, state_root
from formir.vm.blast_radius import blast_radius
from formir.vm.models import BlastRadiusReport, SimulationConfig, SimulationResult
from formir.vm.runtime import InvalidProgram, simulate

from .database import Database
from .events import RunBroadcaster, format_sse
from .repository import MissingResource, Repository, RevisionConflict
from .schemas import (
    CompileRequest, CompileResponse, DemoResponse, EvalResponse, HealthResponse, PromotionStatus,
    ProposalDetail, ProposalPage, ProposalStatus, RejectRequest, VerifyRequest, VerifyResponse,
)


class VerificationFailed(ValueError):
    """Raised when an edited FormIR candidate fails deterministic verification."""

    def __init__(self, detail: str, diagnostics: tuple[Diagnostic, ...] = ()):
        super().__init__(detail)
        self.detail = detail
        self.diagnostics = diagnostics


class InvalidInputError(ValueError):
    """Raised when a compile request references an unknown demo or invalid input."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _unavailable_blast(config: SimulationConfig, reason: str) -> BlastRadiusReport:
    return BlastRadiusReport(config=config, unavailable=(reason,))


class WorkbenchService:
    def __init__(
        self,
        *,
        settings: Settings,
        root: Path | None = None,
        runtime_root: Path | None = None,
        db_path: Path | None = None,
    ) -> None:
        self.settings = settings
        self.root = (root or project_root()).resolve()
        self.runtime_root = (runtime_root or state_root()).resolve()
        resolved_db = db_path if db_path is not None else self.runtime_root / "data" / "formir.db"
        self.database = Database(resolved_db)
        self.repository = Repository(self.database)
        self.broadcaster = RunBroadcaster()
        self._executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="formir-run")
        self._closed = False

    def startup(self) -> None:
        self.database.initialize()
        for stored in self.repository.incomplete_runs():
            if stored.run.status == "queued":
                self._submit(stored.run.id)
            else:
                diag = (error("H08_INTERRUPTED", "Compilation was interrupted by a server restart", SourceSpan()),)
                failed = stored.run.model_copy(update={"status": "failed", "diagnostics": diag})
                event = TraceEvent(
                    run_id=failed.id, trace_id=failed.trace_id, timestamp=_now(),
                    event="run_finished", status="failed", diagnostic_codes=("H08_INTERRUPTED",),
                )
                self.repository.finish(failed, event)
        for rejected in self.repository.incomplete_promotions():
            try:
                stored = self.repository.get_run(rejected.run_id)
            except MissingResource:
                continue
            self._promote_rejected(
                rejected, stored.run.trace_id, reason=rejected.decision_reason or "Rejected in review",
            )

    def shutdown(self) -> None:
        self._closed = True
        self._executor.shutdown(wait=True)

    def health(self) -> HealthResponse:
        storage_ok = self.database.healthy()
        return HealthResponse(
            status="ok" if storage_ok else "unavailable",
            storage="ready" if storage_ok else "unavailable",
            provider_available=provider_available(self.settings),
        )

    def demos(self) -> tuple[DemoResponse, ...]:
        items = list_demos(root=self.root / "demos")
        return tuple(
            DemoResponse(
                id=item.id, title=item.title, description=item.description,
                raw_spec=item.source, expected_outcome=item.expected_status,
            )
            for item in items
        )

    def compile(self, request: CompileRequest) -> CompileResponse:
        if request.input_kind == "demo" and request.demo_id not in DEMO_IDS:
            raise InvalidInputError("Unknown FormIR demo")
        run_id = str(uuid4())
        trace_id = str(uuid4())
        source = request.demo_id if request.input_kind == "demo" else (request.raw_spec or "")
        initial = Run(
            id=run_id,
            trace_id=trace_id,
            status="queued",
            mode="live" if request.input_kind == "raw_spec" and provider_available(self.settings) else "offline",
            input_kind=request.input_kind,
            source=source,
            stages=tuple(StageResult(id=stage) for stage in STAGES),
            gates=tuple(GateResult(id=gate) for gate in GATES),
        )
        self.repository.enqueue(request, initial)
        self._submit(run_id)
        return CompileResponse(
            run_id=run_id, trace_id=trace_id, status="queued", events_url=f"/runs/{run_id}/events",
        )

    def _submit(self, run_id: str) -> None:
        if not self._closed:
            self._executor.submit(self._execute_run, run_id)

    def _execute_run(self, run_id: str) -> None:
        stored = self.repository.start(run_id)
        if stored is None:
            return
        terminal_event: TraceEvent | None = None

        def handle_event(event: TraceEvent) -> None:
            nonlocal terminal_event
            if event.event == "run_finished":
                terminal_event = event
                return
            self.repository.record_event(event)
            self.broadcaster.publish(run_id)

        tracer = tracer_for_settings(self.settings, root=self.runtime_root / "traces")
        source = stored.request.demo_id if stored.request.input_kind == "demo" else (stored.request.raw_spec or "")
        try:
            finished = run_pipeline(
                source,
                input_kind=stored.request.input_kind,
                simulation=stored.request.simulation(),
                tracer=tracer,
                settings=self.settings,
                on_event=handle_event,
                run_id=stored.run.id,
                trace_id=stored.run.trace_id,
            )
            if terminal_event is None:
                terminal_event = TraceEvent(
                    run_id=finished.id, trace_id=finished.trace_id, timestamp=_now(),
                    event="run_finished", status=finished.status,
                    diagnostic_codes=tuple(item.code for item in finished.diagnostics),
                )
        except Exception:
            diag = (error("H09_PIPELINE_ERROR", "Compilation failed with an internal error", SourceSpan()),)
            finished = stored.run.model_copy(update={"status": "failed", "diagnostics": diag})
            terminal_event = TraceEvent(
                run_id=finished.id, trace_id=finished.trace_id, timestamp=_now(),
                event="run_finished", status="failed", diagnostic_codes=("H09_PIPELINE_ERROR",),
            )
            tracer.finish(finished)
        self.repository.finish(finished, terminal_event)
        self.broadcaster.publish(run_id)

    def get_run(self, run_id: str) -> Run:
        return self.repository.get_run(run_id).run

    async def stream_events(self, run_id: str, *, after: int = 0) -> AsyncIterator[str]:
        cursor = max(after, 0)
        self.repository.event_batch(run_id, cursor)
        token = self.broadcaster.subscribe(run_id)
        _, signal = token
        try:
            while True:
                signal.clear()
                batch, terminal = self.repository.event_batch(run_id, cursor)
                for item in batch:
                    cursor = item.id
                    yield format_sse(
                        event_id=item.id,
                        event_name="pipeline",
                        data=item.event.model_dump_json(),
                    )
                if terminal and not batch:
                    break
                if terminal and any(item.event.event == "run_finished" for item in batch):
                    break
                try:
                    await asyncio.wait_for(signal.wait(), timeout=15.0)
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            self.broadcaster.unsubscribe(run_id, token)

    def list_proposals(
        self, *, status: ProposalStatus | None = None, run_id: str | None = None, limit: int = 20, offset: int = 0,
    ) -> ProposalPage:
        return self.repository.list_proposals(status=status, run_id=run_id, limit=limit, offset=offset)

    def get_proposal(self, proposal_id: str) -> ProposalDetail:
        proposal, _ = self.repository.get_proposal(proposal_id)
        return proposal

    def get_blast_radius(self, proposal_id: str) -> BlastRadiusReport:
        proposal, cached = self.repository.get_proposal(proposal_id)
        if cached is not None:
            return cached
        stored = self.repository.get_run(proposal.run_id)
        sim_config = stored.request.simulation()
        return self._compute_blast(proposal.original_ir, proposal.proposed_ir, sim_config)

    @staticmethod
    def _compute_blast(
        original_ir: str | None, candidate_ir: str | None, sim_config: SimulationConfig,
    ) -> BlastRadiusReport:
        if not original_ir:
            return _unavailable_blast(sim_config, "baseline: unavailable")
        if not candidate_ir:
            return _unavailable_blast(sim_config, "candidate: unavailable")
        return blast_radius(original_ir, candidate_ir, sim_config)

    @staticmethod
    def _verify_candidate(
        candidate_ir: str | None, sim_config: SimulationConfig,
    ) -> tuple[bool, tuple[Diagnostic, ...], SurveyAST | None, SimulationResult | None]:
        if not candidate_ir or not candidate_ir.strip():
            return False, (error("H03_COMPILER_ANCHOR", "FormIR candidate cannot be empty", SourceSpan()),), None, None
        diagnostics = tuple(lint(candidate_ir))
        if any(item.severity == "error" for item in diagnostics):
            return False, diagnostics, None, None
        try:
            program = parse(candidate_ir)
            sample = simulate(program, sim_config)
        except ParseError as exc:
            return False, (exc.diagnostic,), None, None
        except InvalidProgram as exc:
            return False, exc.diagnostics, None, None
        gate3 = gate_three(program, sample)
        combined = (*diagnostics, *gate3.diagnostics)
        if gate3.status != "passed":
            return False, combined, program, sample
        return True, combined, program, sample

    def verify_proposal(self, proposal_id: str, request: VerifyRequest) -> VerifyResponse:
        proposal, _ = self.repository.get_proposal(proposal_id)
        if proposal.status != "pending":
            raise RevisionConflict("This proposal already has a decision")
        if proposal.revision != request.expected_revision:
            raise RevisionConflict("The proposal revision changed. Reload the current proposal.")
        stored = self.repository.get_run(proposal.run_id)
        sim_config = stored.request.simulation()
        candidate_ir = request.edited_ir if request.edited_ir is not None else proposal.proposed_ir
        verified, diagnostics, _, _ = self._verify_candidate(candidate_ir, sim_config)
        blast = self._compute_blast(proposal.original_ir, candidate_ir, sim_config)
        updated = proposal.model_copy(update={
            "revision": request.expected_revision + 1,
            "proposed_ir": candidate_ir,
            "diagnostics": diagnostics,
            "verified": verified,
        })
        saved = self.repository.save_verification(updated, request.expected_revision, blast)
        return VerifyResponse(proposal=saved, verified=verified, blast_radius=blast)

    def approve_proposal(self, proposal_id: str, request: VerifyRequest) -> ProposalDetail:
        proposal, _ = self.repository.get_proposal(proposal_id)
        if proposal.status != "pending":
            raise RevisionConflict("This proposal already has a decision")
        if proposal.revision != request.expected_revision:
            raise RevisionConflict("The proposal revision changed. Reload the current proposal.")
        stored = self.repository.get_run(proposal.run_id)
        sim_config = stored.request.simulation()
        candidate_ir = request.edited_ir if request.edited_ir is not None else proposal.proposed_ir
        verified, diagnostics, program, sample = self._verify_candidate(candidate_ir, sim_config)
        if not verified or program is None or sample is None:
            raise VerificationFailed(
                "Candidate FormIR failed deterministic verification and cannot be approved", diagnostics,
            )
        blast = self._compute_blast(proposal.original_ir, candidate_ir, sim_config)
        canonical = serialize(program)
        findings = synthesize(sample.crosstab, FixtureProvider({"synthesize": [build_offline_findings]}))
        updated_stages = tuple(
            StageResult(id=stage.id, status="passed", duration_ms=stage.duration_ms)
            if stage.id in {"compile", "simulate", "synthesize"} else stage
            for stage in stored.run.stages
        )
        updated_gates = tuple(
            GateResult(id=gate.id, status="passed")
            if gate.id in {2, 3} or (gate.id == 1 and gate.status != "skipped") else gate
            for gate in stored.run.gates
        )
        approved_run = stored.run.model_copy(update={
            "status": "verified",
            "formir": canonical,
            "stages": updated_stages,
            "gates": updated_gates,
            "diagnostics": diagnostics,
            "simulation": summarize(sample),
            "findings": findings,
        })
        updated_proposal = proposal.model_copy(update={
            "revision": request.expected_revision + 1,
            "status": "approved",
            "verified": True,
            "proposed_ir": candidate_ir,
            "applied_ir": canonical,
            "diagnostics": diagnostics,
        })
        return self.repository.save_verification(
            updated_proposal, request.expected_revision, blast, approved_run=approved_run,
        )

    def reject_proposal(self, proposal_id: str, request: RejectRequest) -> ProposalDetail:
        proposal, _ = self.repository.get_proposal(proposal_id)
        stored = self.repository.get_run(proposal.run_id)
        reason = request.reason.strip()
        rejected = self.repository.reject(proposal_id, request.expected_revision, reason)
        return self._promote_rejected(rejected, stored.run.trace_id, reason=reason)

    def _promote_rejected(self, proposal: ProposalDetail, trace_id: str, *, reason: str) -> ProposalDetail:
        try:
            evidence = RegressionEvidence.from_proposal(proposal, reason=reason)
            result = promote_failure(
                trace_id, root=self.runtime_root, rejected=evidence, settings=self.settings,
            )
            status = PromotionStatus(
                status="promoted",
                regression_path=result.regression_path,
                skill_patch_path=result.skill_patch_path,
            )
        except OSError:
            status = PromotionStatus(status="failed", error="Could not write regression artifacts")
        except Exception:
            status = PromotionStatus(status="failed", error="Regression promotion failed")
        return self.repository.finish_promotion(proposal.id, status)

    def latest_eval(self) -> EvalResponse:
        report = load_latest_report(self.root / "evals" / "results")
        return EvalResponse(status="ready" if report is not None else "unavailable", report=report)
