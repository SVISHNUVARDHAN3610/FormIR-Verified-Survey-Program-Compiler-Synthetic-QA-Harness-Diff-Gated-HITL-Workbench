"""Structured lint diagnostics shared by the CLI, harness and API."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, JsonValue

from formir.dsl.ast_models import SourceSpan


class Diagnostic(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    code: str
    severity: Literal["error", "warning", "info"] = "error"
    line: int
    col: int
    node_id: str | None
    message: str
    counterexample: dict[str, JsonValue] | None = None
    span: SourceSpan | None = None
    related_spans: tuple[SourceSpan, ...] = ()


def error(
    code: str,
    message: str,
    span: SourceSpan,
    node_id: str | None = None,
    *,
    counterexample: dict[str, JsonValue] | None = None,
    related_spans: tuple[SourceSpan, ...] = (),
) -> Diagnostic:
    return Diagnostic(
        code=code,
        line=span.line,
        col=span.col,
        node_id=node_id,
        message=message,
        counterexample=counterexample,
        span=span,
        related_spans=related_spans,
    )
