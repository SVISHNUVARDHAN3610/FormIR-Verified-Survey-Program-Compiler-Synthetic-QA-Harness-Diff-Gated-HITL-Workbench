"""Structural and domain checks that precede symbolic execution."""

from collections import Counter
import re

from formir.dsl.ast_models import Banner, Loop, Option, Question, Quota
from formir.linter.diagnostics import Diagnostic, error
from formir.linter.rules.references import INVALID, ReferenceChecks
from formir.linter.symbols import SymbolTable

_NONE_LABELS = {
    "none",
    "none of these",
    "none of the above",
    "not applicable",
    "neither",
    "no option applies",
}


def _none_option(option: Option) -> bool:
    normalized = " ".join(re.findall(r"[a-z]+", option.label.casefold()))
    return normalized in _NONE_LABELS


def _duplicate_codes(options):
    return any(count > 1 for count in Counter(option.code for option in options).values())


def validate(symbols: SymbolTable) -> list[Diagnostic]:
    diagnostics = []
    seen = set()
    for binding in symbols.bindings:
        node = binding.node

        def add(message, code=INVALID, span=None):
            diagnostics.append(error(code, message, span or node.span, node.node_id))

        if node.node_id in seen:
            add(f"Duplicate node identifier {node.node_id}")
        seen.add(node.node_id)

        if isinstance(node, Question):
            if node.question_type in {"multi", "numeric"}:
                lower, upper = node.minimum, node.maximum
                if lower is None or upper is None or lower > upper:
                    add("Question has invalid minimum and maximum bounds")
                elif node.question_type == "multi" and lower < 0:
                    add("Multi-select minimum cannot be negative")
            if node.question_type in {"multi", "single"}:
                if not node.options and node.options_from is None:
                    add("Choice question requires options or an options_from source")
                if node.options and node.options_from:
                    add("Static options and options_from cannot be combined")
                if _duplicate_codes(node.options):
                    add("Option codes must be unique within a question")
                if node.grid is not None:
                    add("Only a grid question can contain grid definitions")
                for option in node.options:
                    if _none_option(option) and not option.exclusive:
                        add(
                            f'Option {option.code!r} "{option.label}" needs @exclusive',
                            "E09_EXCLUSIVE_CONFLICT",
                            option.span,
                        )
                if node.question_type == "multi" and (node.minimum or 0) > 1:
                    for option in symbols.options(node.node_id):
                        if option.exclusive:
                            add(
                                f"Exclusive option {option.code!r} conflicts with a minimum above 1",
                                "E09_EXCLUSIVE_CONFLICT",
                                option.span if node.options else node.options_from.span,
                            )
            elif node.options or node.options_from:
                add("Only single and multi questions accept choice options")
            if node.question_type == "grid":
                grid = node.grid
                if grid is None or not grid.rows or not grid.columns:
                    add("A grid requires explicit rows and columns")
                elif _duplicate_codes(grid.rows) or _duplicate_codes(grid.columns):
                    add("Grid codes must be unique within each dimension")
                elif any(option.exclusive for option in (*grid.rows, *grid.columns)):
                    add("@exclusive only applies to single and multi options")
            if node.question_type == "numeric" and node.grid is not None:
                add("Only a grid question can contain grid definitions")

        if isinstance(node, Loop):
            bound = node.top_k if node.top_k is not None else node.max_iter
            source = symbols.local_question(node.source.source_id, binding)
            # A single-choice source is bounded by its domain.
            if bound is None and (source is None or source.node.question_type != "single"):
                add("A multi-select loop requires top(k, ...) or max_iter", "E07_UNBOUNDED_LOOP")
            if any(value is not None and value <= 0 for value in (node.top_k, node.max_iter)):
                add("Loop bounds must be positive", "E07_UNBOUNDED_LOOP")
            if not node.body:
                add("Loop body must contain at least one statement")
        elif isinstance(node, Quota):
            if node.target <= 0:
                add("Quota target must be positive")
        elif isinstance(node, Banner):
            if binding.loops:
                add("Banners must be declared outside loops")
            if len({cut.name for cut in node.cuts}) != len(node.cuts):
                add("Cut names must be unique within a banner")
        diagnostics.extend(ReferenceChecks(symbols, binding).run())
    return diagnostics
