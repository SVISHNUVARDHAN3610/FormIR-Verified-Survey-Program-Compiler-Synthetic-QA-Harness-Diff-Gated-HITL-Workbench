"""Execute the four ablations with identical inputs and independent assertions."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter
from uuid import uuid4

from formir.config import load_settings
from formir.dsl.parser import parse
from formir.harness.pipeline import PipelineOptions, run_pipeline
from formir.harness.providers import FixtureProvider, ProviderError, provider_for_settings
from formir.harness.skills_loader import load_skills
from formir.harness.tracing import NullTracer, tracer_for_settings
from formir.paths import project_root, state_root
from formir.linter.symbols import walk

from .dataset import fixture_provider, load_dataset
from .fault_injection import FAULTS, InjectedFault, classify, summarize_faults
from .judge import DIMENSIONS, calibrate_kappa, judge_case, load_labels
from .metrics import aggregate, assess_case
from .models import DatasetSimulation, EvalManifest, EvalReport, GoldenCase, Variant
from .reporting import write_report

ABLATIONS: dict[Variant, PipelineOptions] = {
    "raw_llm": PipelineOptions(skills=False, repair=False, gates=False),
    "+skills": PipelineOptions(skills=True, repair=False, gates=False),
    "+lint_repair": PipelineOptions(skills=True, repair=True, gates=False),
    "+stage_gates": PipelineOptions(skills=True, repair=True, gates=True),
}


def _repair_fixture(clean: str):
    references = {
        node.node_id: clean[node.span.start_offset:node.span.end_offset]
        for node, _ in walk(parse(clean).statements)
    }

    def repair(payload: dict) -> dict:
        changed = payload["candidate"]
        statements = (
            (node, changed[node.span.start_offset:node.span.end_offset])
            for node, _ in walk(parse(changed).statements)
        )
        operations = [
            {"op": "replace", "target_id": node.node_id, "replacement": references[node.node_id]}
            for node, current in statements
            if node.node_id in payload["allowed_target_ids"] and node.node_id in references
            and current.strip() != references[node.node_id].strip()
        ]
        return {"operations": operations, "rationale": "Restore the source-grounded statement for this fixture."}

    return repair


def _baseline_fixture(case: GoldenCase):
    if case.id == "T1_02":
        # One controlled compiler mistake exercises the repair switch in all four
        # fixture ablations without changing any independent golden assertions.
        broken = case.reference_ir.replace("show_if Q1 == 1", "show_if Q1 == 901")
        return fixture_provider(case, candidate_ir=broken, repairs=(_repair_fixture(case.reference_ir),))
    return fixture_provider(case)


def _tokens(provider) -> int | None:
    totals = getattr(provider, "usage", {})
    if "total_tokens" in totals:
        return totals["total_tokens"]
    return sum(totals.get(key, 0) for key in ("input_tokens", "output_tokens")) if totals else None


def _configuration(root: Path, dry_run: bool):
    if dry_run:
        return None, NullTracer()
    settings = load_settings(root / "local.env")
    runtime = state_root() if root == project_root() else root
    return settings, tracer_for_settings(settings, root=runtime / "traces")


def run_evals(
    root: Path, *, dry_run: bool, output: Path | None = None, judge: bool = False,
) -> EvalReport:
    dataset, dataset_hash = load_dataset(root / "evals" / "golden")
    labels = load_labels(root / "evals" / "human_labels.jsonl")
    skills = load_skills(root / "skills")
    settings, tracer = _configuration(root, dry_run)
    live_provider = provider_for_settings(settings) if settings is not None else None
    provider_name = live_provider.name if live_provider is not None else FixtureProvider.name
    model_name = live_provider.model if live_provider is not None else FixtureProvider.model
    judge_enabled = bool(judge and live_provider is not None)
    results = []
    ratings = {}
    full_runs = {}

    for variant, options in ABLATIONS.items():
        for case in dataset:
            provider = live_provider if live_provider is not None else _baseline_fixture(case)
            before = _tokens(provider)
            started = perf_counter()
            run = run_pipeline(case.raw_spec, provider=provider, simulation=case.simulation, options=options, tracer=tracer)
            elapsed = round((perf_counter() - started) * 1000)
            after = _tokens(provider)
            scores = None
            if judge_enabled:
                try:
                    scores = judge_case(provider, case, run)
                except ProviderError:
                    # Missing judge scores stay unmatched during calibration.
                    pass
            if scores is not None:
                for dimension in DIMENSIONS:
                    ratings[(case.id, variant, dimension)] = getattr(scores, dimension).score
            results.append(assess_case(
                case, variant, run, latency_ms=elapsed,
                tokens=None if after is None else after - (before or 0), judge=scores,
            ))
            if variant == "+stage_gates":
                full_runs[case.id] = run

    faults = []
    for case in dataset:
        if case.expected.outcome != "verified" or full_runs[case.id].status != "verified":
            continue
        for fault in FAULTS:
            injection = InjectedFault(fault)
            if live_provider is None:
                repair = _repair_fixture(case.reference_ir)
                provider = fixture_provider(case, repairs=(repair, repair, repair))
            else:
                provider = live_provider
            run = run_pipeline(
                case.raw_spec, provider=provider, simulation=case.simulation,
                options=ABLATIONS["+stage_gates"], hooks=injection.hooks, tracer=tracer,
            )
            faults.append(classify(case.id, injection, run))

    report = EvalReport(
        manifest=EvalManifest(
            run_id=str(uuid4()), finished_at=datetime.now(timezone.utc).isoformat(),
            mode="fixture" if dry_run else "live", provider=provider_name, model=model_name,
            judge_enabled=judge_enabled, dataset_sha256=dataset_hash,
            skill_sha256={item.filename: item.sha256 for item in skills},
            cases=len(dataset), simulations=tuple(
                DatasetSimulation(seed=seed, n=n)
                for seed, n in sorted({(case.simulation.seed, case.simulation.n) for case in dataset})
            ),
        ),
        ablations=tuple(aggregate(variant, results) for variant in ABLATIONS),
        fault_injection=summarize_faults(faults), calibration=calibrate_kappa(labels, ratings),
    )
    runtime = state_root() if root == project_root() else root
    write_report(output if output is not None else runtime / "evals" / "results", report, tuple(results), tuple(faults))
    return report
