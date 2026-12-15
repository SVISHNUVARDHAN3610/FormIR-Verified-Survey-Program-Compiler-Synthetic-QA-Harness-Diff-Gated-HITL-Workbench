"""Shared FastAPI dependency providers."""

from fastapi import Request

from ..services import WorkbenchService


def get_service(request: Request) -> WorkbenchService:
    return request.app.state.service
