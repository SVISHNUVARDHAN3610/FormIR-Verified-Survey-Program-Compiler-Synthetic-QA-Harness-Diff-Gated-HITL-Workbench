import pytest

from formir.dsl import parse
from formir.linter.engine import analyze, lint


def survey(body):
    return f'survey "Verification" {{\n{body}\n}}'


@pytest.mark.parametrize(
    ("code", "body"),
    [
        ("E01_SYNTAX", 'q Q1 multi(0) "Invalid"'),
        ("E02_UNDEF_REF", "terminate_if answered(Q45)"),
        ("E02_UNDEF_REF", 'q Q1 single "Pick" { 1 "Some" } terminate_if Q1 == 2'),
        (
            "E03_FORWARD_PIPE",
            'q Q1 numeric(1..3) "About ${Q2.selected}" q Q2 single "Pick" {1 "A"}',
        ),
        (
            "E04_UNREACHABLE_NODE",
            'q Q1 numeric(0..4) "Age" terminate_if Q1 <= 4 q Q2 numeric(1..3) "Gone"',
        ),
        (
            "E04_UNREACHABLE_NODE",
            'q Q1 numeric(0..4) "Age" q Q2 numeric(1..3) "Hidden" show_if Q1 > 4',
        ),
        (
            "E05_PIPE_EMPTY_RISK",
            'q Q1 multi(0, 1) "Pick" {1 "A"} q Q2 numeric(1..3) "About ${Q1.selected}"',
        ),
        (
            "E06_LOOP_SCOPE_LEAK",
            '''q Q1 single "Pick" {1 "A"}
               loop b over Q1.selected {q Q2 numeric(1..3) "About ${b.label}"}
               q Q3 numeric(1..3) "Leaked ${b.label}"''',
        ),
        (
            "E07_UNBOUNDED_LOOP",
            'q Q1 multi(1, 1) "Pick" {1 "A"} loop b over Q1.selected {q Q2 numeric(1..3) "Rate"}',
        ),
        (
            "E08_QUOTA_UNSAT",
            '''q Q1 numeric(1..10) "Age"
               terminate_if Q1 <= 5
               quota Young { match Q1 <= 5 target 100 on_full terminate }''',
        ),
        (
            "E09_EXCLUSIVE_CONFLICT",
            'q Q1 multi(0, 2) "Pick" {1 "A" 99 "None of the above"}',
        ),
        (
            "E09_EXCLUSIVE_CONFLICT",
            'q Q1 multi(2, 2) "Pick" {1 "A" 2 "B" 99 "None" @exclusive}',
        ),
        (
            "E10_BASE_DRIFT",
            '''q Q1 single "Age" {1 "Minor" 2 "Adult"}
               terminate_if Q1 == 1
               banner Age { cut Minor when Q1 == 1 }''',
        ),
    ],
)
def test_diagnostics_cover_all_ten_codes(code, body):
    diagnostics = lint(survey(body))
    match = next(diagnostic for diagnostic in diagnostics if diagnostic.code == code)
    assert match.line > 0 and match.col > 0
    assert match.message
    assert match.severity == "error"


def test_safe_nested_loops_with_shadowed_binding_and_guarded_pipes():
    body = '''q Q1 multi(0, 2) "Drinks" { 1 "Tea" 2 "Coffee" }
      q Q2 single "Favorite from ${Q1.selected}" { options_from Q1.selected }
        show_if Q1 contains 1 or Q1 contains 2
      loop b over top(1, Q1.selected) {
        q Q3 multi(1, 2) "Possible mixers for ${b.label}" { "a" "Milk" "b" "Sugar" }
        loop b over Q3.selected max_iter 2 {
          q Q4 numeric(1..5) "Rate ${b.label}" show_if b.code in ["a", "b"]
        }
      }
      quota Tested { match answered(Q1) target 5 on_full terminate }
      banner Q { cut Test when Q1 contains 1 }'''
    result = analyze(parse(survey(body)))
    assert result.valid
    assert result.quota_status == {"Tested": "sat"}
    assert result.quota_witnesses
    assert result.branch_status["Q2:skip"] == "sat"
    assert any(
        question == "Q4" and length == 2
        for question, length in ((node, len(path)) for node, path in result.witnesses["Q4:show"])
    )


def test_pipe_and_mask_counterexamples_report_exact_reachable_answers():
    result = lint(
        survey('''q Q1 multi(0, 2) "Pick" {1 "A" 2 "B"}
          q Q2 single "From ${Q1.selected}" { options_from Q1.selected }''')
    )
    failures = [diagnostic for diagnostic in result if diagnostic.code == "E05_PIPE_EMPTY_RISK"]
    assert len(failures) == 2
    assert all(failure.counterexample["answers"]["Q1"] == [] for failure in failures)


def test_quota_proof_reports_constraint_line_and_status():
    ast = parse(survey('''q Q1 numeric(10..20) "Age"
      quota No { match Q1 == 9 target 1 on_full terminate }
      quota Yes { match Q1 == 17 target 1 on_full terminate }'''))
    result = analyze(ast)
    assert result.quota_status == {"No": "unsat", "Yes": "sat"}
    failed = next(diagnostic for diagnostic in result.diagnostics if diagnostic.code == "E08_QUOTA_UNSAT")
    assert failed.counterexample["solver_status"] == "unsat"
    assert ast.statements[0].span in failed.related_spans
    assert result.quota_witnesses["Yes"][("Q1", ())] == 17


def test_guarded_loop_branch_targets_agree_with_interpreter():
    ast = parse(survey('''q Q1 multi(0, 1) "Pick" {1 "A"}
      loop item over top(1, Q1.selected) {
        q Q2 numeric(1..2) "Rate ${item.label}"
      } show_if Q1 contains 1'''))
    result = analyze(ast)
    assert result.branch_status["loop:item:show"] == "sat"
    assert result.branch_status["loop:item:skip"] == "sat"
    assert result.branch_status["loop:item:iterate"] == "sat"
    assert result.branch_status["loop:item:empty"] == "unsat"


def test_repeated_symbolic_models_are_stable_across_analyses():
    ast = parse(survey('''q Q1 multi(0, 3) "Pick" { 1 "A" 2 "B" 3 "C" }
      loop a over top(2, Q1.selected) {
        q Q2 single "About ${a.label}" {1 "Yes" 2 "No"}
      }
      quota Yes { match Q1 contains 3 target 8 on_full terminate }'''))
    first = analyze(ast)
    analyze(parse(survey('q Noise numeric(-5000..5000) "Other context"')))
    second = analyze(ast)
    assert first.witnesses == second.witnesses
    assert first.quota_witnesses == second.quota_witnesses


def test_resource_limits_block_and_report_inconclusive():
    ast = parse(survey('''q Q1 multi(1, 2) "Pick" {1 "A" 2 "B"}
      loop b over top(1, Q1.selected) {q Q2 numeric(1..3) "Rate"}'''))
    result = analyze(ast, instance_limit=2)
    assert not result.valid
    assert result.diagnostics[0].code == "E12_PROOF_INCONCLUSIVE"
    assert result.diagnostics[0].counterexample == {"solver_status": "unknown"}


def test_cfg_captures_changed_guard_even_when_write_order_is_identical():
    old = parse(survey('q Q1 numeric(1..3) "Age" terminate_if Q1 == 1'))
    new = parse(survey('q Q1 numeric(1..3) "Age" terminate_if Q1 == 2'))
    old_edges, new_edges = analyze(old).cfg.edges, analyze(new).cfg.edges
    assert ("terminate:1", "$screened_out", "terminate:Q1 == 1") in old_edges - new_edges
    assert ("terminate:1", "$screened_out", "terminate:Q1 == 2") in new_edges - old_edges
