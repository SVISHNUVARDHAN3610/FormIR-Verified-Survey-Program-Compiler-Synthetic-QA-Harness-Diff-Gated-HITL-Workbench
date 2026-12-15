"""Offline integration tests for stage transitions, patching, and grounding."""

from datetime import datetime
from hashlib import sha256
from types import SimpleNamespace

import pytest

from pydantic import SecretStr

from formir.config import Settings
from formir.dsl.parser import parse
from formir.harness.demos import list_demos, load_demo
from formir.harness.findings import build_offline_findings, verify_findings
from formir.harness.gates import gate_one
from formir.harness.models import FindingClaim, RepairResponse, Replace, SpecDraft, SynthesisResponse
from formir.harness.patcher import PatchScopeError, apply_patch
from formir.harness.pipeline import PipelineHooks, PipelineOptions, run_pipeline
from formir.harness.providers import (
    AnthropicProvider,
    FixtureProvider,
    OpenAICompatibleProvider,
    OpenAIProvider,
    ProviderError,
    provider_available,
    provider_for_settings,
)
from formir.harness.skills_loader import load_skills
from formir.harness.stages.decompose import decompose
from formir.harness.tracing import MemoryTracer, NullTracer
from formir.paths import project_root
from formir.vm.models import CrossTab, CrossTabCell, SimulationConfig
from formir.vm.runtime import simulate

RAW = (
    "Q1. Do you ride a bus to work? 1 No, 2 Yes.\n"
    "[TERMINATE] End the interview when Q1 is 1.\n"
    "Q2. On how many weekdays do you take the bus? Answer 1 to 5 if Q1 is 2."
)
IR = """survey "Bus commute" {
  q Q1 single "Do you ride a bus to work?" { 1 "No" 2 "Yes" }
  terminate_if Q1 == 1
  q Q2 numeric(1..5) "On how many weekdays do you take the bus?" show_if Q1 == 2
}"""
WRONG_CODE_IR = IR.replace("show_if Q1 == 2", "show_if Q1 == 9")
NODES = [
    {"id": "s1", "kind": "question", "question_id": "Q1", "verbatim": RAW.splitlines()[0]},
    {"id": "s2", "kind": "terminate", "verbatim": RAW.splitlines()[1]},
    {"id": "s3", "kind": "question", "question_id": "Q2", "verbatim": RAW.splitlines()[2]},
]
ANCHORS = [
    {"node_id": "Q1", "spec_node_id": "s1"},
    {"node_id": "terminate:1", "spec_node_id": "s2"},
    {"node_id": "Q2", "spec_node_id": "s3"},
]
SIMULATION = SimulationConfig(n=30)


def fixture(*, ir=IR, nodes=None, anchors=None, repairs=(), synthesis=build_offline_findings):
    return FixtureProvider({
        "decompose": [{"nodes": NODES if nodes is None else nodes}],
        "compile": [{"formir": ir, "node_anchors": ANCHORS if anchors is None else anchors}],
        "repair": repairs,
        "synthesize": [synthesis],
    })


def compile_offline(provider, **kwargs):
    return run_pipeline(
        RAW, provider=provider, simulation=SIMULATION,
        settings=Settings(), tracer=kwargs.pop("tracer", NullTracer()), **kwargs,
    )


def test_verified_stages_and_events_have_consistent_provenance():
    provider = fixture()
    tracer = MemoryTracer()
    published = []
    run = compile_offline(provider, tracer=tracer, on_event=published.append)
    assert run.status == "verified"
    assert run.simulation.conservation.ok
    assert sum(run.simulation.outcomes.values()) == SIMULATION.n
    assert run.simulation.outcomes["terminated"] > 0
    assert [stage.status for stage in run.stages] == ["passed"] * 4
    assert [gate.status for gate in run.gates] == ["passed"] * 3
    assert provider.calls == ["decompose", "compile", "synthesize"]
    assert run.findings and run.findings[0].cell_ids[0] in {cell.cell_id for cell in run.simulation.crosstab.cells}
    assert published == tracer.events and tracer.artifacts[run.trace_id] == run
    assert tracer.events[0].event == "run_started" and tracer.events[-1].status == "verified"
    assert all(event.trace_id == run.trace_id for event in tracer.events)
    assert all(datetime.fromisoformat(event.timestamp).tzinfo for event in tracer.events)
    assert tracer.events[0].skill_hashes == {skill.filename: skill.sha256 for skill in load_skills()}


def test_skills_hash_the_actual_utf8_bytes():
    for skill in load_skills():
        source = (project_root() / "skills" / skill.filename).read_bytes()
        assert skill.text == source.decode("utf-8")
        assert skill.sha256 == sha256(source).hexdigest()


@pytest.mark.parametrize("marker", ("[TERMINATE]", "[PIPE]", "[QUOTA]", "[LOOP]", "Q9"))
def test_gate_one_checks_each_marked_occurrence(marker):
    provider = FixtureProvider({"decompose": [{"nodes": [NODES[0]]}]})
    source = NODES[0]["verbatim"] + "\n" + marker + " is missing."
    spec = decompose(source, provider)
    diagnostics = gate_one(source, spec).diagnostics
    assert any(item.counterexample and item.counterexample["marker"] == marker for item in diagnostics)


def test_anchor_offsets_preserve_unicode_crlf_and_repeat_occurrences():
    question = "Q1. Café ☕ and train 🚆?"
    source = "\r\n".join((question, question))
    provider = FixtureProvider({"decompose": [{"nodes": [
        {"id": "a", "kind": "question", "question_id": "Q1", "verbatim": question, "start_offset": 0},
        {"id": "b", "kind": "question", "question_id": "Q1", "verbatim": question, "start_offset": len(question) + 1},
    ]}]})
    spec = decompose(source, provider)
    assert gate_one(source, spec).status == "passed"
    assert [(node.span.line, node.span.col) for node in spec.nodes] == [(1, 1), (2, 1)]
    assert spec.nodes[1].span.start_offset == len(question) + 1


def test_decompose_recovers_wrong_model_start_offset_and_normalizes_crlf():
    provider = fixture(nodes=[
        {**NODES[0], "start_offset": 1},
        {**NODES[1], "start_offset": 12},
        {**NODES[2], "start_offset": 999},
    ])
    run = compile_offline(provider)
    assert run.status == "verified"
    assert run.gates[0].status == "passed"
    assert run.spec_ast is not None
    assert run.spec_ast.nodes[0].span.start_offset == 0

    question = "Q1. Repeat prompt?"
    crlf_multiline = f"{question}\r\n{question}\r\n{question}"
    repeat_provider = FixtureProvider({"decompose": [{"nodes": [
        {"id": "a", "kind": "question", "question_id": "Q1", "verbatim": question, "start_offset": 0},
        {
            "id": "b",
            "kind": "question",
            "question_id": "Q1",
            "verbatim": f"{question}\n{question}",
            "start_offset": len(question) + 3,
        },
    ]}]})
    spec = decompose(crlf_multiline, repeat_provider)
    assert gate_one(crlf_multiline, spec).status == "passed"
    assert spec.nodes[1].span.start_offset == len(question) + 1


def test_gate_one_rejects_incorrect_explicit_offsets():
    def corrupt_span(spec):
        first = spec.nodes[0]
        bad_span = first.span.model_copy(update={"start_offset": 1, "end_offset": 1 + len(first.verbatim)})
        return spec.model_copy(update={"nodes": (first.model_copy(update={"span": bad_span}), *spec.nodes[1:])})

    provider = fixture()
    run = compile_offline(provider, hooks=PipelineHooks(after_stage_1=corrupt_span))
    assert run.status == "quarantined" and run.proposal.blocked_gate == 1
    assert run.proposal.proposed_ir is None
    assert {"H01_SOURCE_MISSING", "H02_SOURCE_ANCHOR"} <= {item.code for item in run.diagnostics}
    assert provider.calls == ["decompose"]


def test_gate_one_containment_can_be_compared_in_an_ablation():
    hooks = PipelineHooks(after_stage_1=lambda spec: spec.model_copy(update={"nodes": (spec.nodes[0], spec.nodes[2])}))
    with_gate = compile_offline(fixture(), hooks=hooks)
    without_gate = compile_offline(fixture(), hooks=hooks, options=PipelineOptions(gates=False, repair=False))
    assert with_gate.proposal.blocked_gate == 1
    assert without_gate.status == "verified"
    assert all(gate.status == "skipped" for gate in without_gate.gates)


def test_gate_two_checks_screener_survives_compilation():
    provider = fixture(ir=IR.replace("terminate_if Q1 == 1", ""), anchors=ANCHORS[::2])
    run = compile_offline(provider)
    assert run.status == "quarantined" and run.proposal.blocked_gate == 2
    assert run.gates[0].status == "passed"
    assert run.simulation is None and run.findings == ()
    assert any(item.code == "H03_COMPILER_ANCHOR" and item.related_spans for item in run.diagnostics)
    assert provider.calls == ["decompose", "compile"]


def test_compiler_can_escalate_missing_essential_data_without_inventing_a_draft():
    provider = FixtureProvider({
        "decompose": [{"nodes": NODES}],
        "compile": [{
            "formir": None, "node_anchors": [],
            "ambiguities": [{
                "node_id": "s2", "message": "Screening policy missing",
                "interpretations": ["Ask for a cutoff", "Use the unfiltered sample"],
            }],
        }],
    })
    run = compile_offline(provider)
    assert run.proposal.blocked_gate == 2 and run.proposal.proposed_ir is None
    assert run.proposal.ambiguities[0].span == run.spec_ast.nodes[1].span
    assert provider.calls == ["decompose", "compile"]


def test_stage_two_repairs_only_the_failing_statement():
    operation = {"op": "replace", "target_id": "Q2", "replacement": IR.splitlines()[3].strip()}
    provider = fixture(ir=WRONG_CODE_IR, repairs=({"operations": [operation], "rationale": "Raw Q2 specifies code 2."},))
    run = compile_offline(provider)
    assert run.status == "verified" and run.patches[0].status == "applied"
    assert run.patches[0].patch.affected_node_ids == ("Q2",)
    assert "E02_UNDEF_REF" in {item.code for item in run.patches[0].diagnostics_before}
    assert "Q1 == 9" in run.original_ir and "Q1 == 9" not in run.formir
    assert run.patches[0].diagnostics_after == ()
    assert provider.calls == ["decompose", "compile", "repair", "synthesize"]


def test_scope_and_three_attempt_cap_reject_changes_to_healthy_nodes():
    operation = {"op": "replace", "target_id": "Q1", "replacement": IR.splitlines()[1].strip()}
    provider = fixture(ir=WRONG_CODE_IR, repairs=({"operations": [operation], "rationale": "Replace Q1."},) * 4)
    run = compile_offline(provider)
    assert run.status == "quarantined" and run.proposal.blocked_gate == 2
    assert [attempt.status for attempt in run.patches] == ["rejected"] * 3
    assert all("failing diagnostic" in attempt.reason for attempt in run.patches)
    assert run.formir == run.original_ir and run.simulation is None
    assert provider.calls.count("repair") == 3


def test_typed_patch_rejects_multiple_statements_and_loop_body_rewrites():
    source = """survey "Loops" {
      q Q1 multi(0, 2) "Which?" { 1 "A" 2 "B" }
      loop b over Q1.selected { q Q2 numeric(1..5) "Rate" }
    }"""
    program = parse(source)
    for replacement in (
        'loop b over top(2, Q1.selected) { q Q2 numeric(1..5) "Different" }',
        'loop b over top(2, Q1.selected) { q Q2 numeric(1..5) "Rate" } terminate_if true',
    ):
        response = RepairResponse(
            operations=(Replace(op="replace", target_id="loop:b", replacement=replacement),),
            rationale="Bound the loop",
        )
        with pytest.raises(PatchScopeError):
            apply_patch(
                source, program, response, allowed=frozenset({"loop:b"}),
                anchored_targets=frozenset({"loop:b"}), revision=1,
            )


def test_gate_three_rechecks_records_before_synthesis(monkeypatch):
    def bad_simulation(*args, **kwargs):
        sample = simulate(*args, **kwargs)
        first = sample.records[0]
        corrupt = first.observations[0].model_copy(update={"prompt": "${Q1.selected}"})
        record = first.model_copy(update={"observations": (corrupt, *first.observations[1:])})
        return sample.model_copy(update={"records": (record, *sample.records[1:])})

    monkeypatch.setattr("formir.harness.pipeline.simulate", bad_simulation)
    provider = fixture()
    run = compile_offline(provider)
    assert run.proposal.blocked_gate == 3
    assert run.findings == () and run.simulation is None
    assert any(item.code == "H05_CONSERVATION" for item in run.diagnostics)
    assert provider.calls == ["decompose", "compile"]


def test_false_stage_four_number_never_becomes_a_finding():
    def fake_claim(payload):
        cell = payload["cells"][0]
        return {"findings": [{"metric": "count", "cell_id": cell["cell_id"], "value": 5000}]}

    run = compile_offline(fixture(synthesis=fake_claim))
    assert run.status == "failed"
    assert run.diagnostics[0].code == "H07_NUMERIC_GROUNDING"
    assert run.findings == () and run.simulation is not None
    assert run.gates[2].status == "passed"


def test_percentage_difference_uses_unrounded_cells_and_checks_ids():
    cells = (
        CrossTabCell(cell_id="a", question_id="Q1", cut_id="all", option_code=1, count=2, base=3, percentage=200 / 3),
        CrossTabCell(cell_id="b", question_id="Q1", cut_id="all", option_code=2, count=1, base=3, percentage=100 / 3),
    )
    response = SynthesisResponse(findings=(FindingClaim(
        metric="percentage_point_difference", cell_id="a", comparison_cell_id="b", value=33.33, decimals=2,
    ),))
    result = verify_findings(response, CrossTab(question_bases={"Q1": 3}, cells=cells))
    assert result[0].cell_ids == ("a", "b") and "+33.33 percentage points" in result[0].text


def test_missing_live_configuration_reports_sanitized_failure():
    run = run_pipeline(RAW, settings=Settings(), tracer=NullTracer())
    assert run.status == "failed" and run.diagnostics[0].code == "H06_PROVIDER"
    assert run.stages[1].status == "skipped"


def test_handwritten_formir_bypasses_llm_and_raw_anchor_gate():
    run = run_pipeline(IR, input_kind="formir", simulation=SIMULATION, settings=Settings(), tracer=NullTracer())
    assert run.status == "verified" and run.mode == "offline"
    assert run.gates[0].status == "skipped" and run.spec_ast is None
    assert run.findings


def test_malformed_provider_payload_can_never_reach_compiler():
    provider = FixtureProvider({"decompose": [{"nodes": [{"unexpected": "ignored"}]}]})
    run = compile_offline(provider)
    assert run.status == "failed" and run.diagnostics[0].code == "H06_PROVIDER"
    assert provider.calls == ["decompose"]


@pytest.mark.parametrize("demo_id", [demo.id for demo in list_demos()])
def test_demo_replays_the_real_pipeline(demo_id):
    demo = load_demo(demo_id)
    run = run_pipeline(demo_id, input_kind="demo", simulation=SIMULATION, settings=Settings(), tracer=NullTracer())
    assert run.status == demo.expected_status and run.source == demo.source
    if demo_id == "lint_repaired":
        assert len(run.patches) == 1 and run.patches[0].status == "applied"
    elif demo_id == "ambiguous_quarantined":
        assert run.proposal.blocked_gate == 2 and run.proposal.ambiguities[0].span
        assert run.simulation is None
    else:
        assert all(gate.status == "passed" for gate in run.gates)


@pytest.mark.parametrize("adapter,sdk_attribute", [(OpenAIProvider, "responses"), (AnthropicProvider, "messages")])
def test_provider_adapters_use_a_structured_response_and_hide_transport_errors(adapter, sdk_attribute):
    submitted = []

    def parse_response(**kwargs):
        submitted.append(kwargs)
        result = SpecDraft(nodes=())
        return SimpleNamespace(output_parsed=result, parsed_output=result, status="completed")

    client = SimpleNamespace(**{sdk_attribute: SimpleNamespace(parse=parse_response)})
    provider = adapter(client, "test-model")
    result = provider.generate("decompose", system="Test instructions", payload={"source": RAW}, response_model=SpecDraft)
    assert result == SpecDraft(nodes=())
    assert submitted[0].get("text_format", submitted[0].get("output_format")) is SpecDraft

    def fail(**kwargs):
        raise RuntimeError("private transport detail")

    getattr(client, sdk_attribute).parse = fail
    with pytest.raises(ProviderError, match="structured generation failed") as caught:
        provider.generate("decompose", system="", payload={}, response_model=SpecDraft)
    assert "private" not in str(caught.value)


def test_openai_compatible_provider_availability_and_factory(monkeypatch):
    assert not provider_available(Settings(
        llm_provider="openai_compatible",
        llm_model="gpt-4o-mini",
        llm_api_key=SecretStr("local"),
    ))
    assert not provider_available(Settings(
        llm_provider="openai_compatible",
        llm_model="llama3.1",
        llm_base_url="http://127.0.0.1:11434/v1",
    ))
    assert provider_available(Settings(
        llm_provider="openai_compatible",
        llm_model="llama3.1",
        llm_base_url="http://127.0.0.1:11434/v1",
        llm_api_key=SecretStr("ollama"),
    ))
    assert provider_available(Settings(
        llm_provider="openai_compatible",
        llm_model="openrouter/auto",
        llm_base_url="https://openrouter.ai/api/v1",
        openai_api_key=SecretStr("sk-or-fallback"),
    ))

    init_calls = []

    class FakeSDKClient:
        def __init__(self, **kwargs):
            init_calls.append(kwargs)

    monkeypatch.setattr("openai.OpenAI", FakeSDKClient)
    monkeypatch.setattr("anthropic.Anthropic", FakeSDKClient)

    compat = provider_for_settings(Settings(
        llm_provider="openai_compatible",
        llm_model="llama3.1",
        llm_base_url="http://127.0.0.1:11434/v1",
        llm_api_key=SecretStr("local"),
    ))
    assert isinstance(compat, OpenAICompatibleProvider)
    assert compat.name == "openai_compatible"
    assert compat.mode == "live"
    assert init_calls[-1]["base_url"] == "http://127.0.0.1:11434/v1"
    assert init_calls[-1]["api_key"] == "local"

    provider_for_settings(Settings(
        llm_provider="openai",
        llm_model="gpt-4.1",
        llm_base_url="https://gateway.example/v1",
        openai_api_key=SecretStr("sk-test"),
    ))
    assert init_calls[-1]["base_url"] == "https://gateway.example/v1"

    provider_for_settings(Settings(
        llm_provider="anthropic",
        llm_model="claude-3-7-sonnet",
        llm_base_url="https://anthropic-proxy.example",
        anthropic_api_key=SecretStr("sk-ant-test"),
    ))
    assert init_calls[-1]["base_url"] == "https://anthropic-proxy.example"


def test_openai_compatible_provider_parse_and_json_fallback_and_usage():
    parse_calls = []
    create_calls = []

    def parse_ok(**kwargs):
        parse_calls.append(kwargs)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(parsed=SpecDraft(nodes=()), refusal=None, content=None))],
            usage=SimpleNamespace(prompt_tokens=12, completion_tokens=8, total_tokens=20),
        )

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(parse=parse_ok, create=None)))
    provider = OpenAICompatibleProvider(client, "test-compat")
    result = provider.generate("decompose", system="System prompt", payload={"source": RAW}, response_model=SpecDraft)
    assert result == SpecDraft(nodes=())
    assert parse_calls[0]["response_format"] is SpecDraft
    assert parse_calls[0]["max_tokens"] == 8192
    assert provider.usage == {"input_tokens": 12, "output_tokens": 8, "total_tokens": 20}

    def parse_unsupported(**kwargs):
        raise ValueError("json_schema response_format is unsupported")

    def create_json(**kwargs):
        create_calls.append(kwargs)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content='{"nodes": []}'))],
            usage=SimpleNamespace(prompt_tokens=15, completion_tokens=5, total_tokens=20),
        )

    fallback_client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(parse=parse_unsupported, create=create_json))
    )
    fallback_provider = OpenAICompatibleProvider(fallback_client, "ollama/llama3.1")
    fallback_result = fallback_provider.generate(
        "decompose", system="System prompt", payload={"source": RAW}, response_model=SpecDraft
    )
    assert fallback_result == SpecDraft(nodes=())
    assert create_calls[0]["response_format"] == {"type": "json_object"}
    assert "nodes" in create_calls[0]["messages"][0]["content"]
    assert fallback_provider.usage == {"input_tokens": 15, "output_tokens": 5, "total_tokens": 20}

    def create_fail(**kwargs):
        raise RuntimeError("private compat transport error")

    broken_client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(parse=parse_unsupported, create=create_fail))
    )
    broken_provider = OpenAICompatibleProvider(broken_client, "broken-compat")
    with pytest.raises(ProviderError, match="structured generation failed") as caught:
        broken_provider.generate("decompose", system="", payload={}, response_model=SpecDraft)
    assert "private compat" not in str(caught.value)
