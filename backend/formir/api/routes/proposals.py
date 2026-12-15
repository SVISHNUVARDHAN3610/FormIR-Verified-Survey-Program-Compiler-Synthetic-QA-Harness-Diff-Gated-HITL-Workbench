"""HITL proposal review, verification, approval, and rejection endpoints."""

from fastapi import APIRouter, Depends, Query

from formir.vm.models import BlastRadiusReport

from ..schemas import (
    ErrorResponse, ProposalDetail, ProposalPage, ProposalStatus, RejectRequest, VerifyRequest,
    VerifyResponse,
)
from ..services import WorkbenchService
from .deps import get_service

router = APIRouter(prefix="/proposals", tags=["proposals"])


@router.get("", response_model=ProposalPage)
def list_proposals(
    status: ProposalStatus | None = Query(default=None),
    run_id: str | None = Query(default=None),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    service: WorkbenchService = Depends(get_service),
) -> ProposalPage:
    return service.list_proposals(status=status, run_id=run_id, limit=limit, offset=offset)


@router.get(
    "/{proposal_id}",
    response_model=ProposalDetail,
    responses={404: {"model": ErrorResponse}},
)
def get_proposal(proposal_id: str, service: WorkbenchService = Depends(get_service)) -> ProposalDetail:
    return service.get_proposal(proposal_id)


@router.get(
    "/{proposal_id}/blast-radius",
    response_model=BlastRadiusReport,
    responses={404: {"model": ErrorResponse}},
)
def get_blast_radius(proposal_id: str, service: WorkbenchService = Depends(get_service)) -> BlastRadiusReport:
    return service.get_blast_radius(proposal_id)


@router.post(
    "/{proposal_id}/verify",
    response_model=VerifyResponse,
    responses={404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}, 422: {"model": ErrorResponse}},
)
def verify_proposal(
    proposal_id: str,
    request: VerifyRequest,
    service: WorkbenchService = Depends(get_service),
) -> VerifyResponse:
    return service.verify_proposal(proposal_id, request)


@router.post(
    "/{proposal_id}/approve",
    response_model=ProposalDetail,
    responses={404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}, 422: {"model": ErrorResponse}},
)
def approve_proposal(
    proposal_id: str,
    request: VerifyRequest,
    service: WorkbenchService = Depends(get_service),
) -> ProposalDetail:
    return service.approve_proposal(proposal_id, request)


@router.post(
    "/{proposal_id}/reject",
    response_model=ProposalDetail,
    responses={404: {"model": ErrorResponse}, 409: {"model": ErrorResponse}, 422: {"model": ErrorResponse}},
)
def reject_proposal(
    proposal_id: str,
    request: RejectRequest,
    service: WorkbenchService = Depends(get_service),
) -> ProposalDetail:
    return service.reject_proposal(proposal_id, request)
