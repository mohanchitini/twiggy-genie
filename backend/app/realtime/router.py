"""Authenticated Server-Sent Events stream for user-scoped live order updates."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse

from app.auth.dependencies import get_current_user
from app.commerce.service import list_orders
from app.db import get_session_factory
from app.models import User

router = APIRouter(prefix="/api/events", tags=["realtime"])

STREAM_POLL_SECONDS = 3.0
HEARTBEAT_SECONDS = 15.0
DEFAULT_MAX_STREAM_SECONDS = 180.0


def _sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


@router.get("/stream")
async def stream_user_order_events(
    request: Request,
    once: bool = Query(default=False),
    user: User = Depends(get_current_user),  # noqa: B008
) -> StreamingResponse:
    """Stream live order status changes strictly for the authenticated user.

    Clients authenticate via `Authorization: Bearer <token>` (never query params).
    """
    user_id = user.id
    session_factory = get_session_factory()

    async def event_gen() -> AsyncIterator[str]:
        started = time.monotonic()
        last_heartbeat = started
        last_statuses: dict[str, str] = {}

        # Send initial snapshot so clients synchronize immediately.
        with session_factory() as s:
            u = s.get(User, user_id)
            orders = list_orders(s, u, limit=25) if u is not None else []
        for o in orders:
            last_statuses[o["order_id"]] = o["status"]
        yield _sse("order.snapshot", {"orders": orders})

        if once:
            return

        while time.monotonic() - started < DEFAULT_MAX_STREAM_SECONDS:
            if await request.is_disconnected():
                return

            await asyncio.sleep(STREAM_POLL_SECONDS)
            if await request.is_disconnected():
                return

            with session_factory() as s:
                u = s.get(User, user_id)
                current_orders = list_orders(s, u, limit=25) if u is not None else []

            emitted = False
            for o in current_orders:
                oid = o["order_id"]
                status = o["status"]
                if last_statuses.get(oid) != status:
                    last_statuses[oid] = status
                    yield _sse("order.status", o)
                    emitted = True

            now = time.monotonic()
            if not emitted and now - last_heartbeat >= HEARTBEAT_SECONDS:
                last_heartbeat = now
                yield ": ping\n\n"

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
