"""FastAPI route modules."""

from fastapi import APIRouter

from .compile import router as compile_router
from .demos import router as demos_router
from .evals import router as evals_router
from .health import router as health_router
from .proposals import router as proposals_router
from .runs import router as runs_router

api_router = APIRouter()
api_router.include_router(health_router)
api_router.include_router(demos_router)
api_router.include_router(compile_router)
api_router.include_router(runs_router)
api_router.include_router(proposals_router)
api_router.include_router(evals_router)
