"""Read-only /ops endpoints: admin-protected live view and PII-free aggregate demo view."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.auth.dependencies import get_admin_user
from app.db import get_db, get_session_factory
from app.models import User
from app.ops.service import build_ops_summary

router = APIRouter(prefix="/api/ops", tags=["ops"])

OPS_STREAM_INTERVAL_SECONDS = 5.0
OPS_MAX_STREAM_SECONDS = 180.0


def _sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


def _stream_summary(
    request: Request,
    *,
    include_recent_events: bool,
    once: bool,
) -> StreamingResponse:
    factory = get_session_factory()

    async def event_gen() -> AsyncIterator[str]:
        started = time.monotonic()
        with factory() as s:
            yield _sse(
                "ops.summary",
                build_ops_summary(s, include_recent_events=include_recent_events),
            )
        if once:
            return
        while time.monotonic() - started < OPS_MAX_STREAM_SECONDS:
            if await request.is_disconnected():
                return
            await asyncio.sleep(OPS_STREAM_INTERVAL_SECONDS)
            if await request.is_disconnected():
                return
            with factory() as s:
                yield _sse(
                    "ops.summary",
                    build_ops_summary(s, include_recent_events=include_recent_events),
                )

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/summary")
def admin_ops_summary(
    _: User = Depends(get_admin_user),  # noqa: B008
    session: Session = Depends(get_db),  # noqa: B008
) -> dict[str, Any]:
    """Read-only admin summary with aggregate metrics + recent anonymized event feed."""
    return build_ops_summary(session, include_recent_events=True)


@router.get("/stream")
async def admin_ops_stream(
    request: Request,
    once: bool = Query(default=False),
    _: User = Depends(get_admin_user),  # noqa: B008
) -> StreamingResponse:
    """Admin-only SSE live stream of read-only operational metrics."""
    return _stream_summary(request, include_recent_events=True, once=once)


@router.get("/demo/summary")
def demo_ops_summary(
    session: Session = Depends(get_db),  # noqa: B008
) -> dict[str, Any]:
    """Public read-only demo view exposing strictly aggregate counts (zero PII or tokens)."""
    return build_ops_summary(session, include_recent_events=False)


@router.get("/demo/stream")
async def demo_ops_stream(
    request: Request,
    once: bool = Query(default=False),
) -> StreamingResponse:
    """Public read-only SSE stream exposing strictly aggregate counts (zero PII or tokens)."""
    return _stream_summary(request, include_recent_events=False, once=once)
