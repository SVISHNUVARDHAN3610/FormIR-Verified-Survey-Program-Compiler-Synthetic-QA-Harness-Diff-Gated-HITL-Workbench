"""Translate solver witnesses to seed-independent respondent overrides."""

from __future__ import annotations

from itertools import islice

from formir.dsl.ast_models import Quota, SurveyAST

from .crosstab import walk
from .models import AnswerOverride


def branch_goals(analysis) -> tuple[tuple[str, str], ...]:
    goals = set()
    for key in analysis.witnesses:
        node_id, branch = key.rsplit(":", 1)
        goals.add((node_id, branch))
        if branch == "match" and node_id in analysis.quota_witnesses:
            goals.add((node_id, "full"))
    return tuple(sorted(goals))


def _overrides(answers) -> tuple[AnswerOverride, ...]:
    return tuple(
        AnswerOverride(question_id=question, path=path, answer=answer)
        for (question, path), answer in answers.items()
    )


def guided_answers(analysis) -> tuple[tuple[AnswerOverride, ...], ...]:
    return tuple(_overrides(answers) for _, answers in sorted(analysis.witnesses.items()))


def quota_boundaries(program: SurveyAST, analysis, budget: int):
    quotas = sorted(
        (node for node in walk(program.statements) if isinstance(node, Quota)),
        key=lambda node: (node.target, node.node_id),
    )

    def fillings():
        remaining = budget
        for quota in quotas:
            if quota.target + 1 > remaining:
                continue
            witness = analysis.quota_witnesses.get(quota.node_id)
            if witness is not None:
                overrides = _overrides(witness)
                for _ in range(quota.target + 1):
                    yield overrides
                remaining -= quota.target + 1

    return tuple(islice(fillings(), budget))
