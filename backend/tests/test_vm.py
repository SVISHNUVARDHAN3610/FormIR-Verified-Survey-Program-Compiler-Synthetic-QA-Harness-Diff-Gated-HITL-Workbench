import pytest

from formir.dsl.parser import parse
from formir.vm.blast_radius import blast_radius
from formir.vm.conservation import verify_conservation
from formir.vm.models import AnswerOverride, RespondentPlan, SimulationConfig
from formir.vm.runtime import InvalidProgram, run_population, simulate

PROGRAM = """survey "Brand use" {
  q Q1 single "Eligibility" {
    0 "Screen out"
    1 "Eligible"
  }
  terminate_if Q1 == 0
  q Q2 multi(1, 2) "Brands" {
    1 "Alpha"
    2 "Beta"
    99 "None of the above" @exclusive
  }
  q Q3 single "Choose from ${Q2.selected}" {
    options_from Q2.selected
  } show_if not (Q2 contains 99)
  loop brand over top(2, Q2.selected) {
    q Q4 numeric(1..3) "Rate ${brand.label}"
  } show_if not (Q2 contains 99)
  quota Eligible {
    match Q1 == 1
    target 7
    on_full terminate
  }
  banner Age {
    cut Adult when Q1 == 1
  }
}"""


def test_seeded_population_conserves_attempts_quota_masks_and_loop_bases():
    first = simulate(PROGRAM, SimulationConfig(n=90, seed=8))
    second = simulate(PROGRAM, SimulationConfig(n=90, seed=8))
    assert first.model_dump() == second.model_dump()
    assert first.conservation.ok
    assert len(first.records) == 90
    complete = [record for record in first.records if record.status == "completed"]
    assert len(complete) == first.quotas[0].occupied == 7
    assert {record.status for record in first.records} == {"completed", "terminated", "quota_full"}
    assert [cell.base for cell in first.crosstab.cells
            if cell.cut_id == "Age.Adult" and cell.question_id == "Q1"] == [7, 7]
    for node in ("Q3", "Q4"):
        assert first.crosstab.question_bases[node] == sum(
            item.question_id == node for record in complete for item in record.observations
        )
    assert not any("${" in item.prompt for record in first.records for item in record.observations)
    assert not any(record.status == "invalid" for record in first.records)


def test_masked_option_base_uses_option_eligibility():
    ast = parse(PROGRAM)
    cohort = tuple(
        RespondentPlan(respondent_id=index, overrides=(
            AnswerOverride(question_id="Q1", answer=1),
            AnswerOverride(question_id="Q2", answer=chosen),
            AnswerOverride(question_id="Q3", answer=picked),
        ))
        for index, (chosen, picked) in enumerate((((1,), 1), ((2,), 2), ((1, 2), 1)))
    )
    result = run_population(ast, SimulationConfig(n=3), cohort)
    cells = {cell.option_code: cell for cell in result.crosstab.cells
             if cell.question_id == "Q3" and cell.cut_id == "all"}
    assert result.crosstab.question_bases["Q3"] == 3
    assert (cells[1].count, cells[1].base) == (2, 2)
    assert (cells[2].count, cells[2].base) == (1, 2)
    assert (cells[99].count, cells[99].base, cells[99].percentage) == (0, 0, None)
    assert result.crosstab.question_bases["Q4"] == 4
    assert result.conservation.ok


def test_nested_loops_and_optional_grid_row_bases():
    ast = parse("""survey "Nested" {
      q Q1 multi(2, 2) "Brands" {1 "One" 2 "Two"}
      loop outer over top(2, Q1.selected) {
        loop inner over Q1.selected max_iter 1 {
          q Q2 grid "${outer.label} and ${inner.label}" {
            rows {1 "Quality" 2 "Value"}
            columns {1 "Low" 2 "High"}
            required false
          }
        }
      }
    }""")
    cohort = (RespondentPlan(respondent_id=0, overrides=(
        AnswerOverride(question_id="Q2", path=(1, 1), answer={1: 2}),
        AnswerOverride(question_id="Q2", path=(2, 1), answer={2: 1}),
    )),)
    result = run_population(ast, SimulationConfig(n=1), cohort)
    assert [item.prompt for item in result.records[0].observations[1:]] == ["One and One", "Two and One"]
    assert result.crosstab.question_bases["Q2"] == 2
    assert [cell.base for cell in result.crosstab.cells if cell.question_id == "Q2"] == [1, 1, 1, 1]
    assert result.conservation.ok


def test_failed_attempt_does_not_commit_upstream_quota_reservation():
    program = """survey "Quota" {
      q Q1 single "Start" { 1 "Eligible" 2 "Ineligible" }
      quota Entry { match true target 1 on_full terminate }
      terminate_if Q1 == 2
    }"""
    cohort = tuple(
        RespondentPlan(respondent_id=index, overrides=(AnswerOverride(question_id="Q1", answer=answer),))
        for index, answer in enumerate((2, 1, 1))
    )
    result = run_population(parse(program), SimulationConfig(n=3), cohort)
    assert [record.status for record in result.records] == ["terminated", "completed", "quota_full"]
    assert result.quotas[0].occupied == result.quotas[0].excluded == 1
    assert result.conservation.ok


def test_conservation_detects_changed_base_and_unresolved_pipe():
    ast = parse(PROGRAM)
    result = simulate(ast, SimulationConfig(n=10))
    records = list(result.records)
    record = records[0]
    first = record.observations[0].model_copy(update={"prompt": "${Q1.selected}"})
    records[0] = record.model_copy(update={"observations": (first, *record.observations[1:])})
    changed = result.crosstab.model_copy(update={"question_bases": {"Q1": 999}})
    report = verify_conservation(ast, result.config, records, result.quotas, changed)
    assert not report.ok
    assert any("interpolation" in entry for entry in report.violations)
    assert any("bases" in entry for entry in report.violations)


def test_blast_radius_is_zero_for_identity_and_reports_exact_changes():
    config = SimulationConfig(n=100, seed=15)
    same = blast_radius(PROGRAM, PROGRAM, config)
    assert same.unavailable == same.cfg_added == same.cfg_removed == ()
    assert same.question_bases == same.cell_bases == same.cell_counts == ()
    change = blast_radius(PROGRAM, PROGRAM.replace("target 7", "target 9"), config)
    assert change.unavailable == ()
    q1 = next(delta for delta in change.question_bases if delta.id == "Q1")
    assert (q1.before, q1.after, q1.delta) == (7, 9, 2)
    altered = PROGRAM.replace('  banner Age {', '  q Q5 numeric(1..2) "Extra"\n  banner Age {')
    assert blast_radius(PROGRAM, altered, config).cfg_added


def test_invalid_baseline_displays_solver_flip_without_synthetic_values():
    invalid = PROGRAM.replace("match Q1 == 1", "match Q1 == 0")
    report = blast_radius(invalid, PROGRAM, SimulationConfig(n=10))
    assert report.question_bases is None
    status = next(quota for quota in report.quota_changes if quota.quota_id == "Eligible")
    assert (status.before.lower(), status.after.lower()) == ("unsat", "sat")
    with pytest.raises(InvalidProgram):
        simulate(invalid)


def test_constraint_guidance_reaches_rare_termination_and_full_quota():
    program = """survey "Rare cohort" {
      q Q1 numeric(1..1000000000) "Probe"
      terminate_if Q1 == 904872635
      quota Rare { match Q1 == 999999999 target 2 on_full terminate }
    }"""
    result = simulate(program, SimulationConfig(n=15, seed=4))
    assert result.conservation.ok
    assert ("Rare", "full") in result.coverage.observed
    assert result.quotas[0].occupied == 2
    assert any(record.status == "terminated" for record in result.records)
    assert not result.coverage.uncovered


def test_conservation_recomputes_loop_visits_and_checks_missing_cells():
    ast = parse(PROGRAM)
    record = run_population(ast, SimulationConfig(n=1), (
        RespondentPlan(respondent_id=0, overrides=(
            AnswerOverride(question_id="Q1", answer=1),
            AnswerOverride(question_id="Q2", answer=(1, 2)),
        )),
    ))
    actual = record.records[0]
    drop = ("Q4", (1,))
    shortened = actual.model_copy(update={
        "observations": tuple(item for item in actual.observations if (item.question_id, item.path) != drop),
        "paths": tuple(path for path in actual.paths if path != drop),
    })
    missing = record.crosstab.model_copy(update={"cells": record.crosstab.cells[:-1]})
    violations = verify_conservation(ast, record.config, (shortened,), record.quotas, missing).violations
    assert any("missing filtered or loop visits" in entry for entry in violations)
    assert any("expected reporting domains" in entry for entry in violations)


def test_question_and_loop_variable_with_same_name_resolve_by_attribute():
    result = simulate("""survey "Shadowing" {
      q Q1 multi(2, 2) "Brands" {1 "One" 2 "Two"}
      loop Q1 over top(1, Q1.selected) {
        q Q2 numeric(1..2) "From ${Q1.selected}, rate ${Q1.label}"
      }
    }""", SimulationConfig(n=3))
    assert all(
        record.observations[1].prompt == "From One, Two, rate One" for record in result.records
    )
