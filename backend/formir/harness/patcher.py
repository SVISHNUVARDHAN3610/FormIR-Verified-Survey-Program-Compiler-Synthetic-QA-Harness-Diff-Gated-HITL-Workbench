"""Apply provider-suggested edits only to diagnostics' AST targets."""

from __future__ import annotations

from dataclasses import dataclass

from formir.dsl.ast_models import Loop, Statement, SurveyAST, Terminate
from formir.dsl.parser import ParseError, parse
from formir.linter.diagnostics import Diagnostic
from formir.linter.symbols import walk

from .models import Insert, PatchAttempt, PatchSet, Remove, RepairResponse, Replace, SpecAST
from .prompts import repair_prompt
from .providers import GenerationProvider, ProviderError
from .skills_loader import Skill

MAX_REPAIRS = 3


class PatchScopeError(ValueError):
    """A patch does not preserve the approved AST edit boundaries."""


@dataclass(frozen=True)
class LocatedEdit:
    start: int
    end: int
    content: str


def _without_locations(value):
    if isinstance(value, dict):
        return {
            key: _without_locations(item)
            for key, item in value.items()
            if key != "span"
            and not (key == "node_id" and value.get("kind") in {"loop", "terminate"})
        }
    if isinstance(value, (list, tuple)):
        return tuple(_without_locations(item) for item in value)
    return value


def _replacement(source: str) -> Statement:
    try:
        parsed = parse(f'survey "Patch" {{\n{source}\n}}')
    except ParseError:
        raise PatchScopeError("Patch content is not a valid FormIR statement") from None
    if len(parsed.statements) != 1:
        raise PatchScopeError("Patch content must contain exactly one statement")
    return parsed.statements[0]


def _edit_for(operation, node: Statement, anchored_targets: frozenset[str]) -> LocatedEdit:
    start, end = node.span.start_offset, node.span.end_offset
    if isinstance(operation, Remove):
        if node.node_id in anchored_targets or isinstance(node, Loop) and node.body:
            raise PatchScopeError("A repair cannot remove source-backed behavior or a loop body")
        return LocatedEdit(start, end, "")

    replacement = _replacement(operation.replacement)
    if isinstance(operation, Insert):
        if isinstance(replacement, (Loop, Terminate)):
            raise PatchScopeError("Generated statement IDs are immutable during automatic repair")
        if operation.op == "insert_before":
            return LocatedEdit(start, start, operation.replacement + "\n")
        return LocatedEdit(end, end, "\n" + operation.replacement)

    if replacement.kind != node.kind:
        raise PatchScopeError("Replacement must preserve the target statement kind")
    if isinstance(node, Loop):
        old_body = _without_locations(node.model_dump()["body"])
        new_body = _without_locations(replacement.model_dump()["body"])
        if node.variable != replacement.variable or old_body != new_body:
            raise PatchScopeError("Replacing a loop must preserve its variable and body")
    elif not isinstance(node, Terminate) and replacement.node_id != node.node_id:
        raise PatchScopeError("Replacement must preserve the target statement ID")
    return LocatedEdit(start, end, operation.replacement)


def apply_patch(
    source: str, program: SurveyAST, response: RepairResponse,
    *, allowed: frozenset[str], anchored_targets: frozenset[str], revision: int,
) -> tuple[str, PatchSet]:
    """Turn edits on existing AST nodes into one atomic candidate replacement."""
    nodes = {node.node_id: node for node, _ in walk(program.statements)}
    targets = set()
    edits = []
    for operation in response.operations:
        target = operation.target_id
        if target not in allowed or target not in nodes:
            raise PatchScopeError("Patch targets a node without a failing diagnostic")
        if target in targets:
            raise PatchScopeError("Patch contains repeated node targets")
        targets.add(target)
        edits.append(_edit_for(operation, nodes[target], anchored_targets))
    edits.sort(key=lambda edit: (edit.start, edit.end))
    if any(left.end > right.start for left, right in zip(edits, edits[1:])):
        raise PatchScopeError("Patch edits overlap in the AST")
    updated = source
    for edit in reversed(edits):
        updated = updated[:edit.start] + edit.content + updated[edit.end:]
    try:
        parse(updated)
    except ParseError:
        raise PatchScopeError("The assembled patch does not parse") from None
    return updated, PatchSet(
        base_revision=revision, operations=response.operations,
        rationale=response.rationale, affected_node_ids=tuple(sorted(targets)),
    )


def run_repairs(
    source: str, diagnostics: tuple[Diagnostic, ...], provider: GenerationProvider,
    skills: tuple[Skill, ...], spec: SpecAST, anchored_targets: frozenset[str],
    verify,
) -> tuple[str, tuple[Diagnostic, ...], tuple[PatchAttempt, ...]]:
    attempts = []
    seen = set()
    for iteration in range(1, MAX_REPAIRS + 1):
        allowed = frozenset(
            diagnostic.node_id for diagnostic in diagnostics
            if diagnostic.severity == "error" and diagnostic.code.startswith("E") and diagnostic.node_id
        )
        if not allowed or any(item.code.startswith("H") for item in diagnostics):
            break
        try:
            program = parse(source)
        except ParseError:
            break
        seen.add(_without_locations_key(program))
        patch = None
        try:
            result = provider.generate(
                "repair", system=repair_prompt(skills), response_model=RepairResponse,
                payload={
                    "candidate": source,
                    "diagnostics": [item.model_dump(mode="json") for item in diagnostics],
                    "allowed_target_ids": sorted(allowed),
                    "source_evidence": spec.model_dump(mode="json"),
                },
            )
            candidate, patch = apply_patch(
                source, program, result, allowed=allowed, anchored_targets=anchored_targets,
                revision=1 + sum(attempt.status == "applied" for attempt in attempts),
            )
            if _without_locations_key(parse(candidate)) in seen:
                raise PatchScopeError("Repair repeated an earlier AST revision")
            revised_diagnostics = verify(candidate)
            previous_errors = {(item.code, item.node_id) for item in diagnostics if item.severity == "error"}
            if any(
                item.severity == "error" and (item.code, item.node_id) not in previous_errors
                and (item.node_id not in patch.affected_node_ids or item.code.startswith("H"))
                for item in revised_diagnostics
            ):
                raise PatchScopeError("Repair introduces new errors outside its authorized scope")
        except (PatchScopeError, ProviderError) as exc:
            attempts.append(PatchAttempt(
                iteration=iteration, status="rejected", patch=patch, diagnostics_before=diagnostics,
                reason=str(exc),
            ))
            continue
        attempts.append(PatchAttempt(
            iteration=iteration, status="applied", patch=patch,
            diagnostics_before=diagnostics, diagnostics_after=revised_diagnostics,
        ))
        source, diagnostics = candidate, revised_diagnostics
        if not any(item.severity == "error" for item in diagnostics):
            break
    return source, diagnostics, tuple(attempts)


def _without_locations_key(program: SurveyAST) -> str:
    from formir.dsl.serializer import serialize

    return serialize(program)
