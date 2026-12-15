"""Strict, source-located data contracts for FormIR v1."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

Code = int | str


class ASTModel(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")


class SourceSpan(ASTModel):
    start_offset: int = Field(default=0, ge=0)
    end_offset: int = Field(default=0, ge=0)
    line: int = Field(default=1, ge=1)
    col: int = Field(default=1, ge=1)
    end_line: int = Field(default=1, ge=1)
    end_col: int = Field(default=1, ge=1)


class Located(ASTModel):
    span: SourceSpan = SourceSpan()


class Reference(Located):
    kind: Literal["ref"] = "ref"
    source_id: str
    attribute: Literal["selected", "code", "label"] | None = None


class Value(Located):
    kind: Literal["value"] = "value"
    value: Code | bool


Operand = Annotated[Reference | Value, Field(discriminator="kind")]


class Comparison(Located):
    kind: Literal["comparison"] = "comparison"
    operator: Literal["==", "!=", ">", ">=", "<", "<=", "contains", "in"]
    left: Operand
    right: Operand | tuple[Value, ...]


class Answered(Located):
    kind: Literal["answered"] = "answered"
    source_id: str


class Negation(Located):
    kind: Literal["not"] = "not"
    operand: Expression


class Logical(Located):
    kind: Literal["logical"] = "logical"
    operator: Literal["and", "or"]
    left: Expression
    right: Expression


Expression = Annotated[
    Comparison | Answered | Negation | Logical | Value, Field(discriminator="kind")
]


class PipeReference(Located):
    source_id: str
    attribute: Literal["selected", "code", "label"]


class OptionsFrom(Located):
    source_id: str
    attribute: Literal["selected"] = "selected"


class Option(Located):
    code: Code
    label: str
    exclusive: bool = False


class GridSpec(Located):
    rows: tuple[Option, ...]
    columns: tuple[Option, ...]
    required: bool = True


class StatementNode(Located):
    node_id: str


class Question(StatementNode):
    kind: Literal["question"] = "question"
    question_type: Literal["single", "multi", "numeric", "grid"]
    prompt: str
    options: tuple[Option, ...] = ()
    options_from: OptionsFrom | None = None
    minimum: int | None = None
    maximum: int | None = None
    grid: GridSpec | None = None
    show_if: Expression | None = None
    pipes: tuple[PipeReference, ...] = ()


class Terminate(StatementNode):
    kind: Literal["terminate"] = "terminate"
    condition: Expression


class Quota(StatementNode):
    kind: Literal["quota"] = "quota"
    match: Expression
    target: int
    on_full: Literal["terminate"]


class Loop(StatementNode):
    kind: Literal["loop"] = "loop"
    variable: str
    source: OptionsFrom
    top_k: int | None = None
    max_iter: int | None = None
    body: tuple[Statement, ...]
    show_if: Expression | None = None


class BannerCut(Located):
    name: str
    condition: Expression


class Banner(StatementNode):
    kind: Literal["banner"] = "banner"
    cuts: tuple[BannerCut, ...]


Statement = Annotated[
    Question | Terminate | Quota | Loop | Banner, Field(discriminator="kind")
]


class SurveyAST(Located):
    schema_version: Literal[1] = 1
    title: str
    statements: tuple[Statement, ...]


Logical.model_rebuild()
Negation.model_rebuild()
Loop.model_rebuild()
