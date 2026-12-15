"""Run status and Server-Sent Events streaming endpoints."""

from fastapi import APIRouter, Depends, Header, Query
from fastapi.responses import StreamingResponse

from formir.harness.models import Run, TraceEvent

from ..schemas import ErrorResponse
from ..services import WorkbenchService
from .deps import get_service

router = APIRouter(prefix="/runs", tags=["runs"])


@router.get(
    "/{run_id}",
    response_model=Run,
    responses={404: {"model": ErrorResponse}},
)
def get_run(run_id: str, service: WorkbenchService = Depends(get_service)) -> Run:
    return service.get_run(run_id)


@router.get(
    "/{run_id}/events",
    responses={
        200: {
            "description": "Server-Sent Events stream of pipeline TraceEvent objects",
            "model": TraceEvent,
            "content": {"text/event-stream": {"schema": {"type": "string"}}},
        },
        404: {"model": ErrorResponse},
    },
)
async def stream_run_events(
    run_id: str,
    after: int = Query(default=0, ge=0),
    last_event_id: str | None = Header(default=None, alias="Last-Event-ID"),
    service: WorkbenchService = Depends(get_service),
) -> StreamingResponse:
    cursor = after
    if last_event_id is not None:
        try:
            cursor = max(cursor, int(last_event_id))
        except ValueError:
            pass
    # Validate run existence eagerly before opening the streaming response.
    service.get_run(run_id)
    return StreamingResponse(
        service.stream_events(run_id, after=cursor),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
