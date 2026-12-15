"""Health endpoint."""

from fastapi import APIRouter, Depends

from ..schemas import HealthResponse
from ..services import WorkbenchService
from .deps import get_service

router = APIRouter()


@router.get("/health", response_model=HealthResponse, tags=["system"])
def health(service: WorkbenchService = Depends(get_service)) -> HealthResponse:
    return service.health()
