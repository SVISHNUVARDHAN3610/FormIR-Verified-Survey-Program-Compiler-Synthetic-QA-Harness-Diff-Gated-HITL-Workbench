"""Structural control-flow graph, with condition labels on guarded edges."""

from dataclasses import dataclass

from formir.dsl.ast_models import Banner, Loop, Question, Quota, Statement, SurveyAST, Terminate
from formir.dsl.serializer import format_expression

Edge = tuple[str, str, str]


@dataclass(frozen=True)
class ControlFlowGraph:
    nodes: frozenset[str]
    edges: frozenset[Edge]


def build_cfg(survey: SurveyAST) -> ControlFlowGraph:
    nodes = {"$entry", "$complete", "$screened_out", "$quota_full"}
    edges: set[Edge] = set()

    def block(statements: tuple[Statement, ...], final: str) -> str:
        successor = final
        for node in reversed(statements):
            if isinstance(node, Banner):
                continue
            identifier = node.node_id
            nodes.add(identifier)
            if isinstance(node, Loop):
                return_point = f"{identifier}:next"
                nodes.add(return_point)
                entry = block(node.body, return_point)
                text = f"{node.source.source_id}.selected"
                if node.top_k is not None:
                    text = f"top({node.top_k}, {text})"
                if node.max_iter is not None:
                    text += f" max_iter {node.max_iter}"
                if node.show_if is not None:
                    text += f" show_if {format_expression(node.show_if)}"
                edges.add((identifier, entry, f"iterate:{text}"))
                edges.add((identifier, successor, f"empty:{text}"))
                edges.add((return_point, entry, f"repeat:{text}"))
                edges.add((return_point, successor, "exit_loop"))
            elif isinstance(node, Terminate):
                condition = format_expression(node.condition)
                edges.add((identifier, "$screened_out", f"terminate:{condition}"))
                edges.add((identifier, successor, f"continue:{condition}"))
            elif isinstance(node, Quota):
                condition = format_expression(node.match)
                edges.add((identifier, "$quota_full", f"full:{condition}:{node.target}"))
                edges.add((identifier, successor, f"match:{condition}"))
                edges.add((identifier, successor, f"no_match:{condition}"))
            elif isinstance(node, Question) and node.show_if is not None:
                condition = format_expression(node.show_if)
                edges.add((identifier, successor, f"show:{condition}"))
                edges.add((identifier, successor, f"skip:{condition}"))
            else:
                edges.add((identifier, successor, "next"))
            successor = identifier
        return successor

    edges.add(("$entry", block(survey.statements, "$complete"), "start"))
    return ControlFlowGraph(frozenset(nodes), frozenset(edges))
