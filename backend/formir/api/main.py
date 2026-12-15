"""FastAPI application factory, lifecycle management, and exception handlers."""

from __future__ import annotations

from collections.abc import Sequence
from contextlib import asynccontextmanager
import os
from pathlib import Path

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from formir.config import ConfigurationError, Settings, load_settings

from .repository import MissingResource, RevisionConflict
from .routes import api_router
from .schemas import ErrorResponse
from .services import InvalidInputError, VerificationFailed, WorkbenchService

DEFAULT_CORS_ORIGINS = ("http://127.0.0.1:3000", "http://localhost:3000")


def _cors_origins(configured: Sequence[str] | None) -> list[str]:
    if configured is not None:
        return [origin.strip() for origin in configured if origin.strip()]
    env_value = os.environ.get("FORMIR_CORS_ORIGINS")
    if env_value:
        return [origin.strip() for origin in env_value.split(",") if origin.strip()]
    return list(DEFAULT_CORS_ORIGINS)


def _error_response(status_code: int, detail: str, diagnostics=()) -> JSONResponse:
    payload = ErrorResponse(detail=detail, diagnostics=tuple(diagnostics))
    return JSONResponse(status_code=status_code, content=payload.model_dump(mode="json"))


def create_app(
    settings: Settings | None = None,
    *,
    root: Path | None = None,
    runtime_root: Path | None = None,
    db_path: Path | None = None,
    cors_origins: Sequence[str] | None = None,
) -> FastAPI:
    if settings is None:
        try:
            settings = load_settings()
        except ConfigurationError:
            settings = Settings()

    service = WorkbenchService(
        settings=settings,
        root=root,
        runtime_root=runtime_root,
        db_path=db_path,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        service.startup()
        try:
            yield
        finally:
            service.shutdown()

    application = FastAPI(
        title="FormIR Workbench API",
        version="0.1.0",
        lifespan=lifespan,
    )
    application.state.service = service

    application.add_middleware(
        CORSMiddleware,
        allow_origins=_cors_origins(cors_origins),
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", "Last-Event-ID"],
    )

    @application.exception_handler(MissingResource)
    async def handle_missing(_request: Request, exc: MissingResource) -> JSONResponse:
        return _error_response(status.HTTP_404_NOT_FOUND, str(exc))

    @application.exception_handler(RevisionConflict)
    async def handle_conflict(_request: Request, exc: RevisionConflict) -> JSONResponse:
        return _error_response(status.HTTP_409_CONFLICT, str(exc))

    @application.exception_handler(VerificationFailed)
    async def handle_verification_failed(_request: Request, exc: VerificationFailed) -> JSONResponse:
        return _error_response(status.HTTP_422_UNPROCESSABLE_CONTENT, exc.detail, exc.diagnostics)

    @application.exception_handler(InvalidInputError)
    async def handle_invalid_input(_request: Request, exc: InvalidInputError) -> JSONResponse:
        return _error_response(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc))

    @application.exception_handler(RequestValidationError)
    async def handle_validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
        messages = [err.get("msg", "Invalid request") for err in exc.errors()]
        detail = "; ".join(messages) if messages else "Invalid request"
        return _error_response(status.HTTP_422_UNPROCESSABLE_CONTENT, detail)

    @application.exception_handler(Exception)
    async def handle_unexpected(_request: Request, _exc: Exception) -> JSONResponse:
        return _error_response(status.HTTP_500_INTERNAL_SERVER_ERROR, "Internal server error")

    application.include_router(api_router)
    return application


app = create_app()
