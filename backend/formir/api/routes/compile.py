"""Compilation submission endpoint."""

from fastapi import APIRouter, Depends, status

from ..schemas import CompileRequest, CompileResponse, ErrorResponse
from ..services import WorkbenchService
from .deps import get_service

router = APIRouter()


@router.post(
    "/compile",
    response_model=CompileResponse,
    status_code=status.HTTP_202_ACCEPTED,
    responses={422: {"model": ErrorResponse}},
    tags=["runs"],
)
def compile_spec(
    request: CompileRequest,
    service: WorkbenchService = Depends(get_service),
) -> CompileResponse:
    return service.compile(request)
