"""Evaluation provenance and report endpoint."""

from fastapi import APIRouter, Depends

from ..schemas import EvalResponse
from ..services import WorkbenchService
from .deps import get_service

router = APIRouter(prefix="/evals", tags=["evals"])


@router.get("/latest", response_model=EvalResponse)
def latest_eval(service: WorkbenchService = Depends(get_service)) -> EvalResponse:
    return service.latest_eval()
