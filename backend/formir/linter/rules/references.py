"""Question and lexical loop-reference validation."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from formir.dsl.ast_models import (
    Answered,
    Banner,
    Code,
    Comparison,
    Expression,
    Logical,
    Loop,
    Negation,
    OptionsFrom,
    PipeReference,
    Question,
    Quota,
    Reference,
    SourceSpan,
    Terminate,
    Value,
)
from formir.linter.diagnostics import Diagnostic, error
from formir.linter.symbols import Binding, SymbolTable

INVALID = "E11_INVALID_MODEL"
UNDEF = "E02_UNDEF_REF"
SCOPE = "E06_LOOP_SCOPE_LEAK"
FORWARD = "E03_FORWARD_PIPE"


@dataclass(frozen=True)
class _Type:
    kind: Literal["scalar", "numeric", "selection", "grid", "bool"]
    codes: tuple[Code, ...] | None = None


class ReferenceChecks:
    def __init__(self, symbols: SymbolTable, binding: Binding):
        self.symbols = symbols
        self.binding = binding
        self.node = binding.node
        self.diagnostics: list[Diagnostic] = []

    def _add(self, code: str, message: str, span: SourceSpan):
        self.diagnostics.append(error(code, message, span, self.node.node_id))

    def _question(self, ref: str, span: SourceSpan, *, piping=False, reporting=False):
        target = self.symbols.local_question(ref, self.binding)
        if target is None:
            self._add(UNDEF, f"Question {ref} is not defined in this scope", span)
            return None
        if not reporting and target.index >= self.binding.index:
            code = FORWARD if piping else INVALID
            self._add(code, f"Question {ref} must precede this reference", span)
            return None
        return target.node

    def _selected(self, ref: OptionsFrom | PipeReference):
        question = self._question(ref.source_id, ref.span, piping=True)
        if question is not None and question.question_type not in {"single", "multi"}:
            self._add(INVALID, f"{ref.source_id}.selected requires a choice question", ref.span)

    def _loop(self, variable: str, span: SourceSpan):
        loop = self.symbols.local_loop(variable, self.binding)
        if loop is None:
            code = SCOPE if variable in self.symbols.loop_variables else UNDEF
            self._add(code, f"Loop variable {variable} is not defined in this scope", span)
        return loop

    def _operand(self, operand: Value | Reference, *, reporting: bool) -> _Type | None:
        if isinstance(operand, Value):
            if type(operand.value) is bool:
                return _Type("bool")
            if type(operand.value) is int:
                return _Type("numeric")
            return _Type("scalar")
        ref = operand.source_id
        attribute = operand.attribute
        if attribute in {"code", "label"}:
            loop = self._loop(ref, operand.span)
            if loop is None:
                return None
            codes = self.symbols.codes(loop.source.source_id) if attribute == "code" else None
            return _Type("scalar", codes)
        question = self._question(ref, operand.span, reporting=reporting)
        if question is None:
            return None
        if attribute == "selected" and question.question_type not in {"single", "multi"}:
            self._add(INVALID, f"{ref}.selected requires a choice question", operand.span)
            return None
        if attribute == "selected" or question.question_type == "multi":
            return _Type("selection", self.symbols.codes(ref))
        if question.question_type == "numeric":
            return _Type("numeric")
        if question.question_type == "grid":
            return _Type("grid")
        return _Type("scalar", self.symbols.codes(ref))

    def _check_code(self, operand: Value | Reference, domain: _Type) -> None:
        if not isinstance(operand, Value) or domain.codes is None:
            return
        if not any(type(code) is type(operand.value) and code == operand.value for code in domain.codes):
            self._add(UNDEF, f"Unknown option code {operand.value!r}", operand.span)

    def _comparison(self, expression: Comparison, *, reporting: bool) -> None:
        left = self._operand(expression.left, reporting=reporting)
        operands = expression.right if isinstance(expression.right, tuple) else (expression.right,)
        right = [self._operand(value, reporting=reporting) for value in operands]
        if left is None or any(value is None for value in right):
            return
        operator = expression.operator
        if operator == "contains":
            if left.kind != "selection" or len(right) != 1 or right[0].kind not in {"scalar", "numeric"}:
                self._add(INVALID, "contains requires a selection and an option code", expression.span)
                return
        elif operator == "in":
            if not isinstance(expression.right, tuple) or left.kind not in {"scalar", "numeric", "bool"}:
                self._add(INVALID, "in requires a scalar and a literal list", expression.span)
                return
        elif operator in {"<", "<=", ">", ">="}:
            if len(right) != 1 or left.kind != "numeric" or right[0].kind != "numeric":
                self._add(INVALID, "Ordering comparisons require numeric values", expression.span)
                return
        elif len(right) != 1 or any(
            item.kind in {"selection", "grid"} for item in (left, right[0])
        ):
            self._add(INVALID, "Equality comparisons require scalar values", expression.span)
            return
        for operand in operands:
            self._check_code(operand, left)
        if operator in {"==", "!="}:
            self._check_code(expression.left, right[0])

    def _expression(self, expression: Expression, *, reporting=False) -> None:
        if isinstance(expression, Comparison):
            self._comparison(expression, reporting=reporting)
        elif isinstance(expression, Answered):
            self._question(expression.source_id, expression.span, reporting=reporting)
        elif isinstance(expression, Negation):
            self._expression(expression.operand, reporting=reporting)
        elif isinstance(expression, Logical):
            self._expression(expression.left, reporting=reporting)
            self._expression(expression.right, reporting=reporting)
        elif type(expression.value) is not bool:
            self._add(INVALID, "A condition must be Boolean", expression.span)

    def run(self) -> list[Diagnostic]:
        node = self.node
        if isinstance(node, (Question, Loop)) and node.show_if is not None:
            self._expression(node.show_if)
        if isinstance(node, Question):
            if node.options_from is not None:
                self._selected(node.options_from)
            for ref in node.pipes:
                if ref.attribute == "selected":
                    self._selected(ref)
                else:
                    self._loop(ref.source_id, ref.span)
        elif isinstance(node, Loop):
            self._selected(node.source)
        elif isinstance(node, Terminate):
            self._expression(node.condition)
        elif isinstance(node, Quota):
            self._expression(node.match)
        elif isinstance(node, Banner):
            for cut in node.cuts:
                self._expression(cut.condition, reporting=True)
        return self.diagnostics
