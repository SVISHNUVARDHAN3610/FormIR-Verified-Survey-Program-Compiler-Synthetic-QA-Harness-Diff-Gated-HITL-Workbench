"""Deterministic FormIR formatter."""

from __future__ import annotations

import json

from formir.dsl.ast_models import (
    Answered,
    Banner,
    Comparison,
    Expression,
    Logical,
    Loop,
    Negation,
    Option,
    Question,
    Quota,
    Reference,
    Statement,
    SurveyAST,
    Terminate,
    Value,
)


def _literal(value: str | int | bool) -> str:
    return json.dumps(value, ensure_ascii=False)


def _operand(operand: Reference | Value) -> str:
    if isinstance(operand, Value):
        return _literal(operand.value)
    if operand.attribute is None:
        return operand.source_id
    return f"{operand.source_id}.{operand.attribute}"


def format_expression(expression: Expression) -> str:
    if isinstance(expression, Logical):
        left = format_expression(expression.left)
        right = format_expression(expression.right)
        return f"({left} {expression.operator} {right})"
    if isinstance(expression, Negation):
        return f"not ({format_expression(expression.operand)})"
    if isinstance(expression, Answered):
        return f"answered({expression.source_id})"
    if isinstance(expression, Comparison):
        right = expression.right
        if isinstance(right, tuple):
            formatted = "[" + ", ".join(_operand(value) for value in right) + "]"
        else:
            formatted = _operand(right)
        return f"{_operand(expression.left)} {expression.operator} {formatted}"
    return _literal(expression.value)


def _option(option: Option) -> str:
    suffix = " @exclusive" if option.exclusive else ""
    return f"{_literal(option.code)} {_literal(option.label)}{suffix}"


def _guard(node: Question | Loop) -> str:
    return f" show_if {format_expression(node.show_if)}" if node.show_if else ""


def _question(node: Question, indent: str) -> list[str]:
    kind = node.question_type
    if kind == "numeric":
        kind = f"numeric({node.minimum}..{node.maximum})"
    elif kind == "multi":
        kind = f"multi({node.minimum}, {node.maximum})"
    header = f"{indent}q {node.node_id} {kind} {_literal(node.prompt)}"
    if not (node.options or node.options_from or node.grid):
        return [header + _guard(node)]
    body = [f"{indent}  {_option(option)}" for option in node.options]
    if node.options_from:
        body.append(f"{indent}  options_from {node.options_from.source_id}.selected")
    if node.grid:
        for name, options in (("rows", node.grid.rows), ("columns", node.grid.columns)):
            if options:
                body.append(f"{indent}  {name} {{")
                body.extend(f"{indent}    {_option(option)}" for option in options)
                body.append(f"{indent}  }}")
        if not node.grid.required:
            body.append(f"{indent}  required false")
    return [header + " {", *body, indent + "}" + _guard(node)]


def _statement(node: Statement, level: int) -> list[str]:
    indent = "  " * level
    if isinstance(node, Question):
        return _question(node, indent)
    if isinstance(node, Terminate):
        return [f"{indent}terminate_if {format_expression(node.condition)}"]
    if isinstance(node, Quota):
        return [
            f"{indent}quota {node.node_id} {{",
            f"{indent}  match {format_expression(node.match)}",
            f"{indent}  target {node.target}",
            f"{indent}  on_full {node.on_full}",
            f"{indent}}}",
        ]
    if isinstance(node, Loop):
        source = f"{node.source.source_id}.selected"
        if node.top_k is not None:
            source = f"top({node.top_k}, {source})"
        if node.max_iter is not None:
            source += f" max_iter {node.max_iter}"
        body = [line for child in node.body for line in _statement(child, level + 1)]
        return [
            f"{indent}loop {node.variable} over {source} {{",
            *body,
            f"{indent}}}{_guard(node)}",
        ]
    if isinstance(node, Banner):
        return [
            f"{indent}banner {node.node_id} {{",
            *(
                f"{indent}  cut {cut.name} when {format_expression(cut.condition)}"
                for cut in node.cuts
            ),
            f"{indent}}}",
        ]
    raise TypeError(f"Unsupported statement {type(node).__name__}")


def serialize(survey: SurveyAST) -> str:
    body = [line for node in survey.statements for line in _statement(node, 1)]
    return "\n".join([f"survey {_literal(survey.title)} {{", *body, "}", ""])
