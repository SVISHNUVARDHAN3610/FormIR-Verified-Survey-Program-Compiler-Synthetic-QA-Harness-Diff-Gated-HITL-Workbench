"""Lark parser and conversion to the public, source-located AST."""

from __future__ import annotations

import json
import re
from bisect import bisect_right
from collections import Counter
from importlib.resources import files

from lark import Lark, Transformer, UnexpectedInput, v_args
from lark.exceptions import VisitError

from formir.dsl.ast_models import (
    Answered,
    Banner,
    BannerCut,
    Comparison,
    GridSpec,
    Logical,
    Loop,
    Negation,
    Option,
    OptionsFrom,
    PipeReference,
    Question,
    Quota,
    Reference,
    SourceSpan,
    SurveyAST,
    Terminate,
    Value,
)

PIPE_PATTERN = re.compile(r"\$\{([A-Za-z_][A-Za-z_0-9]*)\.(selected|label|code)\}")
_GRAMMAR = Lark(
    files("formir.dsl").joinpath("grammar.lark").read_text(encoding="utf-8"),
    parser="lalr",
    propagate_positions=True,
    maybe_placeholders=False,
)


class ParseError(ValueError):
    def __init__(self, message: str, span: SourceSpan):
        super().__init__(message)
        self.span = span
        self.line = span.line
        self.col = span.col


class SourceLocations:
    def __init__(self, source: str):
        self.source = source
        self.lines = [0, *(m.end() for m in re.finditer("\n", source))]

    def range(self, start: int, end: int) -> SourceSpan:
        line = bisect_right(self.lines, start)
        end_line = bisect_right(self.lines, end)
        return SourceSpan(
            start_offset=start,
            end_offset=end,
            line=line,
            col=start - self.lines[line - 1] + 1,
            end_line=end_line,
            end_col=end - self.lines[end_line - 1] + 1,
        )

    def located(self, metadata) -> SourceSpan:
        return self.range(metadata.start_pos, metadata.end_pos)


def _decoded_offsets(raw: str) -> list[int]:
    """Find the source position corresponding to each decoded JSON character."""

    index = 1
    offsets = []
    while index < len(raw) - 1:
        offsets.append(index)
        if raw[index] != "\\":
            index += 1
        elif raw[index + 1] != "u":
            index += 2
        elif (
            0xD800 <= int(raw[index + 2 : index + 6], 16) <= 0xDBFF
            and raw[index + 6 : index + 8] == "\\u"
            and 0xDC00 <= int(raw[index + 8 : index + 12], 16) <= 0xDFFF
        ):
            index += 12
        else:
            index += 6
    offsets.append(index)
    return offsets


@v_args(meta=True)
class _BuildAST(Transformer):
    def __init__(self, source: str):
        super().__init__()
        self.locations = SourceLocations(source)
        self.generated_ids: Counter[str] = Counter()

    def _pipes(self, prompt, token):
        offsets = _decoded_offsets(str(token))
        matches = list(PIPE_PATTERN.finditer(prompt))
        starts = {match.start() for match in matches}
        for marker in re.finditer(r"\$\{", prompt):
            if marker.start() not in starts:
                pos = token.start_pos + offsets[marker.start()]
                raise ParseError(
                    "Expected a pipe such as ${Q1.selected} or ${b.label}",
                    self.locations.range(pos, pos + 1),
                )
        return tuple(
            PipeReference(
                source_id=match[1],
                attribute=match[2],
                span=self.locations.range(
                    token.start_pos + offsets[match.start()],
                    token.start_pos + offsets[match.end()],
                ),
            )
            for match in matches
        )

    def start(self, meta, children):
        title, *statements = children
        return SurveyAST(
            title=json.loads(title),
            statements=tuple(statements),
            span=self.locations.located(meta),
        )

    def question(self, meta, children):
        identifier, (kind, minimum, maximum), prompt_token, *extras = children
        prompt = json.loads(prompt_token)
        options = []
        clauses = {}
        for key, value in extras:
            if key == "body":
                for member in value:
                    if isinstance(member, Option):
                        options.append(member)
                        continue
                    clause, content = member
                    if clause in clauses:
                        raise ParseError(
                            f"Duplicate {clause} clause",
                            self.locations.located(meta),
                        )
                    clauses[clause] = content
            else:
                clauses[key] = value
        grid = None
        if any(key in clauses for key in ("rows", "columns", "required")):
            grid = GridSpec(
                rows=clauses.get("rows", ()),
                columns=clauses.get("columns", ()),
                required=clauses.get("required", True),
                span=self.locations.located(meta),
            )
        return Question(
            node_id=str(identifier),
            question_type=kind,
            prompt=prompt,
            options=tuple(options),
            minimum=minimum,
            maximum=maximum,
            options_from=clauses.get("options_from"),
            show_if=clauses.get("show_if"),
            grid=grid,
            pipes=self._pipes(prompt, prompt_token),
            span=self.locations.located(meta),
        )

    def single_type(self, meta, children):
        return "single", None, None

    def multi_type(self, meta, children):
        return "multi", int(children[0]), int(children[1])

    def numeric_type(self, meta, children):
        return "numeric", int(children[0]), int(children[1])

    def grid_type(self, meta, children):
        return "grid", None, None

    def question_body(self, meta, children):
        return "body", children

    def option(self, meta, children):
        code, label, *exclusive = children
        return Option(
            code=code.value,
            label=json.loads(label),
            exclusive=bool(exclusive),
            span=self.locations.located(meta),
        )

    def exclusive(self, meta, children):
        return True

    def options_from(self, meta, children):
        return "options_from", children[0]

    def grid_rows(self, meta, children):
        return "rows", tuple(children)

    def grid_columns(self, meta, children):
        return "columns", tuple(children)

    def grid_required(self, meta, children):
        return "required", children[0].value

    def guard(self, meta, children):
        return "show_if", children[0]

    def terminate(self, meta, children):
        self.generated_ids["terminate"] += 1
        return Terminate(
            node_id=f"terminate:{self.generated_ids['terminate']}",
            condition=children[0],
            span=self.locations.located(meta),
        )

    def quota(self, meta, children):
        node_id, match, target = children
        return Quota(
            node_id=str(node_id),
            match=match,
            target=int(target),
            on_full="terminate",
            span=self.locations.located(meta),
        )

    def loop(self, meta, children):
        variable, (top_k, source), *parts = children
        max_iter = None
        show_if = None
        if parts and isinstance(parts[0], int):
            max_iter = parts.pop(0)
        if parts and isinstance(parts[-1], tuple):
            _, show_if = parts.pop()
        key = f"loop:{variable}"
        self.generated_ids[key] += 1
        occurrence = self.generated_ids[key]
        return Loop(
            node_id=key if occurrence == 1 else f"{key}:{occurrence}",
            variable=str(variable),
            source=source,
            top_k=top_k,
            max_iter=max_iter,
            body=tuple(parts),
            show_if=show_if,
            span=self.locations.located(meta),
        )

    def bounded_source(self, meta, children):
        return int(children[0]), children[1]

    def direct_source(self, meta, children):
        return None, children[0]

    def max_iter(self, meta, children):
        return int(children[0])

    def selection(self, meta, children):
        return OptionsFrom(source_id=str(children[0]), span=self.locations.located(meta))

    def banner(self, meta, children):
        node_id, *cuts = children
        return Banner(
            node_id=str(node_id), cuts=tuple(cuts), span=self.locations.located(meta)
        )

    def cut(self, meta, children):
        name, condition = children
        return BannerCut(
            name=str(name), condition=condition, span=self.locations.located(meta)
        )

    def either(self, meta, children):
        return Logical(
            operator="or", left=children[0], right=children[1], span=self.locations.located(meta)
        )

    def both(self, meta, children):
        return Logical(
            operator="and", left=children[0], right=children[1], span=self.locations.located(meta)
        )

    def negate(self, meta, children):
        return Negation(operand=children[0], span=self.locations.located(meta))

    def grouped(self, meta, children):
        return children[0]

    def answered(self, meta, children):
        return Answered(source_id=str(children[0]), span=self.locations.located(meta))

    def compare(self, meta, children):
        left, operator, right = children
        return Comparison(
            operator=str(operator), left=left, right=right, span=self.locations.located(meta)
        )

    def contains(self, meta, children):
        return Comparison(
            operator="contains",
            left=children[0],
            right=children[1],
            span=self.locations.located(meta),
        )

    def in_list(self, meta, children):
        return Comparison(
            operator="in",
            left=children[0],
            right=tuple(children[1:]),
            span=self.locations.located(meta),
        )

    def boolean_expression(self, meta, children):
        return children[0]

    def ref(self, meta, children):
        identifier, *attribute = children
        return Reference(
            source_id=str(identifier),
            attribute=str(attribute[0]) if attribute else None,
            span=self.locations.located(meta),
        )

    def int_value(self, meta, children):
        return Value(value=int(children[0]), span=self.locations.located(meta))

    def string_value(self, meta, children):
        return Value(value=json.loads(children[0]), span=self.locations.located(meta))

    def true_value(self, meta, children):
        return Value(value=True, span=self.locations.located(meta))

    def false_value(self, meta, children):
        return Value(value=False, span=self.locations.located(meta))


def parse(source: str) -> SurveyAST:
    """Parse a FormIR program or raise a source-located error."""

    try:
        tree = _GRAMMAR.parse(source)
        return _BuildAST(source).transform(tree)
    except UnexpectedInput as error:
        eof = getattr(getattr(error, "token", None), "type", None) == "$END"
        start = len(source) if eof else max(0, error.pos_in_stream)
        span = SourceLocations(source).range(start, min(start + 1, len(source)))
        expected = sorted(getattr(error, "expected", ()) or getattr(error, "allowed", ()))
        outcome = "Unexpected end of input" if eof else "Invalid FormIR syntax"
        if expected:
            outcome += ". Expected " + ", ".join(expected)
        raise ParseError(outcome, span) from None
    except VisitError as error:
        if isinstance(error.orig_exc, ParseError):
            raise error.orig_exc from None
        raise
