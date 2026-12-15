"""Construct repeatable populations and select domain-valid responses."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from random import Random

from formir.dsl.ast_models import Option, Question

from .models import Answer, AnswerOverride, InstancePath, RespondentPlan, SimulationConfig


def population(
    config: SimulationConfig,
    witnesses: Iterable[tuple[AnswerOverride, ...]] = (),
    boundary_plans: Iterable[tuple[AnswerOverride, ...]] = (),
) -> tuple[RespondentPlan, ...]:
    distinct = {}
    for witness in witnesses:
        if witness:
            key = tuple(
                (item.question_id, item.path,
                 tuple(item.answer.items()) if isinstance(item.answer, dict) else item.answer)
                for item in witness
            )
            distinct.setdefault(key, witness)
    guided = [*distinct.values(), *boundary_plans]
    return tuple(
        RespondentPlan(
            respondent_id=index,
            overrides=guided[index] if index < len(guided) else (),
        )
        for index in range(config.n)
    )


def _random(seed: int, respondent_id: int, question_id: str, path: InstancePath) -> Random:
    key = json.dumps([seed, respondent_id, question_id, path], ensure_ascii=False).encode("utf-8")
    return Random(int.from_bytes(hashlib.sha256(key).digest()))


def valid_answer(question: Question, options: tuple[Option, ...], answer: Answer) -> bool:
    match question.question_type:
        case "numeric":
            return (
                type(answer) is int
                and question.minimum is not None
                and question.maximum is not None
                and question.minimum <= answer <= question.maximum
            )
        case "grid":
            assert question.grid is not None
            rows = {row.code for row in question.grid.rows}
            columns = {column.code for column in question.grid.columns}
            return isinstance(answer, dict) and answer.keys() <= rows and (
                not question.grid.required or answer.keys() == rows
            ) and all(
                value in columns for value in answer.values()
            )
        case "single":
            return isinstance(answer, (int, str)) and any(
                item.code == answer for item in options
            )
        case "multi":
            if not isinstance(answer, tuple) or len(set(answer)) != len(answer):
                return False
            assert question.minimum is not None and question.maximum is not None
            eligible = {item.code: item for item in options}
            return (
                question.minimum <= len(answer) <= question.maximum
                and all(code in eligible for code in answer)
                and (len(answer) <= 1 or not any(eligible[code].exclusive for code in answer))
            )
        case _:
            return False


def choose_answer(
    question: Question,
    options: tuple[Option, ...],
    plan: RespondentPlan,
    seed: int,
    path: InstancePath,
) -> Answer:
    for override in plan.overrides:
        if (
            override.question_id == question.node_id
            and override.path == path
            and valid_answer(question, options, override.answer)
        ):
            if isinstance(override.answer, tuple):
                return tuple(option.code for option in options if option.code in override.answer)
            return override.answer
    rng = _random(seed, plan.respondent_id, question.node_id, path)
    match question.question_type:
        case "numeric":
            assert question.minimum is not None and question.maximum is not None
            return rng.randint(question.minimum, question.maximum)
        case "grid":
            assert question.grid is not None
            return {
                row.code: rng.choice(question.grid.columns).code
                for row in question.grid.rows
                if question.grid.required or rng.choice((False, True))
            }
        case "single":
            if not options:
                raise ValueError("The single-choice question has an empty option domain")
            return rng.choice(options).code
        case "multi":
            assert question.minimum is not None and question.maximum is not None
            ordinary = [option.code for option in options if not option.exclusive]
            exclusive = [option.code for option in options if option.exclusive]
            upper = min(question.maximum, len(ordinary))
            choices = list(range(question.minimum, upper + 1))
            if question.minimum <= 1 <= question.maximum and exclusive:
                choices.append(-1)
            if not choices:
                raise ValueError("The multi-select question has no admissible selection")
            size = rng.choice(choices)
            if size == -1:
                return (rng.choice(exclusive),)
            selected = set(rng.sample(ordinary, size))
            return tuple(option.code for option in options if option.code in selected)
    raise ValueError("Unsupported question type")
