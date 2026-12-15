"""Shared expression evaluation rules for the reference runtime."""

from __future__ import annotations

import operator
from collections.abc import Iterator, Mapping

from formir.dsl.ast_models import (
    Answered,
    Code,
    Comparison,
    Expression,
    Logical,
    Negation,
    Option,
    Reference,
    Value,
)

_MISSING = object()
_COMPARATORS = {
    "==": operator.eq,
    "!=": operator.ne,
    ">": operator.gt,
    ">=": operator.ge,
    "<": operator.lt,
    "<=": operator.le,
}


def references(expression: Expression) -> Iterator[Reference]:
    if isinstance(expression, Comparison):
        if isinstance(expression.left, Reference):
            yield expression.left
        if isinstance(expression.right, Reference):
            yield expression.right
    elif isinstance(expression, Answered):
        yield Reference(source_id=expression.source_id, span=expression.span)
    elif isinstance(expression, Negation):
        yield from references(expression.operand)
    elif isinstance(expression, Logical):
        yield from references(expression.left)
        yield from references(expression.right)


def selected_codes(answer) -> tuple[Code, ...]:
    if isinstance(answer, (tuple, list)):
        return tuple(answer)
    if type(answer) in {str, int}:
        return (answer,)
    return ()


def _operand(operand, answers, loop_items):
    if isinstance(operand, Value):
        return operand.value
    source = operand.source_id
    attribute = operand.attribute
    if attribute in {"code", "label"}:
        item = loop_items.get(source)
        if isinstance(item, Option):
            return getattr(item, attribute)
        if isinstance(item, Mapping):
            return item.get(attribute, _MISSING)
        return _MISSING
    answer = answers.get(source, _MISSING)
    if attribute == "selected" and answer is not _MISSING:
        return selected_codes(answer)
    return answer


def _same_type_equal(left, right) -> bool:
    return type(left) is type(right) and left == right


def evaluate(
    expression: Expression,
    answers: Mapping,
    loop_items: Mapping | None = None,
) -> bool:
    """A missing operand makes its comparison false, including inequality."""

    context = loop_items if loop_items is not None else {}
    if isinstance(expression, Value):
        return expression.value is True
    if isinstance(expression, Answered):
        return expression.source_id in answers and answers[expression.source_id] is not None
    if isinstance(expression, Negation):
        return not evaluate(expression.operand, answers, context)
    if isinstance(expression, Logical):
        left = evaluate(expression.left, answers, context)
        if expression.operator == "and":
            return left and evaluate(expression.right, answers, context)
        return left or evaluate(expression.right, answers, context)
    left = _operand(expression.left, answers, context)
    if left is _MISSING or left is None:
        return False
    if expression.operator == "in":
        return any(_same_type_equal(left, value.value) for value in expression.right)
    right = _operand(expression.right, answers, context)
    if right is _MISSING or right is None:
        return False
    if expression.operator == "contains":
        return isinstance(left, (tuple, list)) and any(
            _same_type_equal(value, right) for value in left
        )
    if expression.operator == "==":
        return _same_type_equal(left, right)
    if expression.operator == "!=":
        return not _same_type_equal(left, right)
    if type(left) is int and type(right) is int:
        return _COMPARATORS[expression.operator](left, right)
    return False
