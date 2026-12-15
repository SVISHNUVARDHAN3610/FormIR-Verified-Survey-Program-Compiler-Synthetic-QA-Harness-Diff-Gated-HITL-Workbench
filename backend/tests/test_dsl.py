import json

import pytest
from hypothesis import given, strategies as st
from pydantic import ValidationError

from formir.dsl import ParseError, parse, serialize
from formir.dsl.ast_models import Loop, Question, SurveyAST
from formir.dsl.expressions import evaluate

SAMPLE = """survey "Tea and coffee" {
  q Q1 single "Age" { "u18" "Under 18" 2 "Adult" }
  terminate_if Q1 == "u18"
  q Q2 multi(0, 2) "Which drinks?" {
    1 "Tea" 2 "Coffee" 99 "None of the above" @exclusive
  }
  q Q3 single "Favorite of ${Q2.selected}" {
    options_from Q2.selected
  } show_if (Q2 contains 1 or Q2 contains 2)
  q Q4 grid "Rate these" {
    rows { 1 "Taste" 2 "Price" }
    columns { 1 "Excellent" 2 "Poor" }
    required false
  }
  loop b over top(2, Q2.selected) max_iter 1 {
    q Q5 numeric(-5..10) "Rate ${b.label}" show_if b.code != 99
  } show_if answered(Q2)
  quota Adults { match Q1 in [2] target 500 on_full terminate }
  banner AgeGroup { cut Adult when not (Q1 != 2) }
}
"""


def _semantic(value):
    if isinstance(value, dict):
        return {key: _semantic(child) for key, child in value.items() if key != "span"}
    if isinstance(value, (tuple, list)):
        return tuple(map(_semantic, value))
    return value


def test_all_constructs_round_trip_and_canonical_text_is_stable():
    ast = parse(SAMPLE)
    assert ast.schema_version == 1
    assert ast.title == "Tea and coffee"
    assert ast.statements[2].options[-1].exclusive
    assert ast.statements[3].options_from.source_id == "Q2"
    assert ast.statements[4].grid.required is False
    loop = ast.statements[5]
    assert isinstance(loop, Loop)
    assert (loop.top_k, loop.max_iter, loop.body[0].minimum) == (2, 1, -5)
    canonical = serialize(ast)
    assert _semantic(ast.model_dump()) == _semantic(parse(canonical).model_dump())
    assert serialize(parse(canonical)) == canonical


def test_source_ranges_cover_exact_unicode_and_escaped_source():
    source = r'''survey "☕" {
  q Q1 single "Cafe\u0301" { 1 "Coffee" }
  q Q2 numeric(1..2) "\uD83D\uDE00 then ${Q1.selected}"
}'''.replace("\n", "\r\n")
    ast = parse(source)
    node = ast.statements[1]
    assert isinstance(node, Question)
    assert node.prompt.startswith("😀")
    span = node.pipes[0].span
    assert source[span.start_offset : span.end_offset] == "${Q1.selected}"
    assert span.line == 3
    assert span.col == source.splitlines()[2].index("${") + 1
    assert source[node.span.start_offset : node.span.end_offset].startswith("q Q2")
    assert source[ast.span.start_offset : ast.span.end_offset] == source


@pytest.mark.parametrize(
    "source",
    [
        "",
        "survey",
        'survey "bad" { q Q1 bogus "Question" }',
        'survey "bad" { q Q1 multi(3) "Question" }',
        'survey "bad" { q Q1 numeric(1..3) "${what}" }',
        'survey "bad" { q Q1 single "Question" { options_from Q2.selected options_from Q3.selected } }',
    ],
)
def test_parse_errors_are_located(source):
    with pytest.raises(ParseError) as caught:
        parse(source)
    assert 0 <= caught.value.span.start_offset <= caught.value.span.end_offset <= len(source)
    assert caught.value.line >= 1
    assert caught.value.col >= 1


def test_pydantic_discriminated_ast_is_strict_and_json_serializable():
    ast = parse(SAMPLE)
    assert SurveyAST.model_validate_json(ast.model_dump_json()) == ast
    bad = ast.model_dump()
    bad["unexpected"] = True
    with pytest.raises(ValidationError):
        SurveyAST.model_validate(bad)
    bad = ast.model_dump()
    bad["statements"][0]["options"][1]["code"] = []
    with pytest.raises(ValidationError):
        SurveyAST.model_validate(bad)
    with pytest.raises(ValidationError):
        ast.title = "Edited"


def test_expression_precedence_and_missing_answer_behavior():
    program = parse(
        '''survey "Conditions" {
          terminate_if Q1 != 4 or Q2 >= 2 and not (Q3 contains "x")
        }'''
    )
    condition = program.statements[0].condition
    assert not evaluate(condition, {})
    assert not evaluate(condition, {"Q1": 4, "Q2": 2, "Q3": ("x", "y")})
    assert evaluate(condition, {"Q1": 3, "Q2": 0, "Q3": ("x",)})
    assert evaluate(condition, {"Q1": 4, "Q2": 2, "Q3": ("y",)})


@given(
    st.integers(min_value=-10000, max_value=10000),
    st.integers(min_value=0, max_value=10000),
    st.text(alphabet=st.characters(blacklist_categories=("Cs",)), max_size=24)
    .filter(lambda text: "${" not in text),
)
def test_numeric_program_round_trips_over_generated_ranges(lower, width, prompt):
    source = (
        f'survey "Round trip" {{ q Q1 numeric({lower}..{lower + width}) '
        + json.dumps(prompt)
        + " }"
    )
    first = parse(source)
    second = parse(serialize(first))
    assert _semantic(first.model_dump()) == _semantic(second.model_dump())
