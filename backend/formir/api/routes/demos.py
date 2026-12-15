"""Offline demo catalog endpoint."""

from fastapi import APIRouter, Depends

from ..schemas import DemoResponse
from ..services import WorkbenchService
from .deps import get_service

router = APIRouter()


@router.get("/demos", response_model=list[DemoResponse], tags=["demos"])
def demos(service: WorkbenchService = Depends(get_service)) -> list[DemoResponse]:
    return list(service.demos())
