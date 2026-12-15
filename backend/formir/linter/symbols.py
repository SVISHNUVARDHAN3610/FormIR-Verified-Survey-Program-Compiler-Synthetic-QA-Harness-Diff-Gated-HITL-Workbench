"""Source order, lexical scopes and option domains."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

from formir.dsl.ast_models import Code, Loop, Option, Question, Statement, SurveyAST


@dataclass(frozen=True)
class Binding:
    node: Statement
    index: int
    loops: tuple[Loop, ...]

    @property
    def scope(self) -> tuple[str, ...]:
        return tuple(loop.node_id for loop in self.loops)


def walk(statements: tuple[Statement, ...], loops=()) -> Iterator[tuple[Statement, tuple[Loop, ...]]]:
    """Yield each syntactic statement once in program order."""

    for node in statements:
        yield node, loops
        if isinstance(node, Loop):
            yield from walk(node.body, (*loops, node))


class SymbolTable:
    def __init__(self, survey: SurveyAST):
        self.bindings = tuple(
            Binding(node, index, loops)
            for index, (node, loops) in enumerate(walk(survey.statements))
        )
        self.questions: dict[str, Binding] = {}
        self.by_node: dict[str, Binding] = {}
        self.loop_variables = {
            binding.node.variable for binding in self.bindings if isinstance(binding.node, Loop)
        }
        for binding in self.bindings:
            node_id = binding.node.node_id
            self.by_node.setdefault(node_id, binding)
            if isinstance(binding.node, Question):
                self.questions.setdefault(node_id, binding)

    def local_question(self, question_id: str, context: Binding) -> Binding | None:
        binding = self.questions.get(question_id)
        if binding is None or context.scope[: len(binding.scope)] != binding.scope:
            return None
        return binding

    @staticmethod
    def local_loop(variable: str, context: Binding) -> Loop | None:
        return next((loop for loop in reversed(context.loops) if loop.variable == variable), None)

    def options(self, question_id: str) -> tuple[Option, ...]:
        seen = set()
        current = self.questions.get(question_id)
        while current is not None and current.node.node_id not in seen:
            question = current.node
            seen.add(question.node_id)
            if question.options_from is None:
                return question.options
            current = self.questions.get(question.options_from.source_id)
        return ()

    def codes(self, question_id: str) -> tuple[Code, ...]:
        return tuple(option.code for option in self.options(question_id))
