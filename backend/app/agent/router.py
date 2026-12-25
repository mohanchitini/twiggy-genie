"""FastAPI SSE and session endpoints for Genie chat."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.agent.orchestrator import GenieOrchestrator
from app.auth.dependencies import extract_bearer_token, get_current_user
from app.db import get_db, get_session_factory
from app.models import ChatSession, User, new_id

router = APIRouter(prefix="/api/chat", tags=["chat"])


class ChatMessageRequest(BaseModel):
    session_id: str | None = None
    message: str = Field(min_length=1, max_length=2000)


class ConfirmOrderRequest(BaseModel):
    decision: Literal["yes", "no"] = "yes"


def _format_sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


def _default_orchestrator() -> GenieOrchestrator:
    return GenieOrchestrator(session_factory=get_session_factory())


def _serialize_session(cs: ChatSession, *, include_messages: bool = False) -> dict[str, Any]:
    out: dict[str, Any] = {
        "session_id": cs.id,
        "title": cs.title,
        "constraints": {
            "diet_override": cs.session_diet_override,
            "excluded_allergens": list(cs.session_excluded_allergens or []),
            "max_total": cs.session_max_total,
        },
        "pending_confirmation": (
            {
                "confirmation_id": cs.pending_confirmation_id,
                "total": cs.pending_total,
                "requires_extra_confirmation": cs.requires_extra_confirmation,
                "awaiting_high_value_confirm": cs.awaiting_high_value_confirm,
            }
            if cs.preview_shown and cs.pending_confirmation_id
            else None
        ),
        "created_at": cs.created_at.isoformat(),
        "updated_at": cs.updated_at.isoformat(),
    }
    if include_messages:
        msgs = sorted(cs.messages, key=lambda m: m.created_at)
        out["messages"] = [
            {
                "id": m.id,
                "role": m.role,
                "content": m.content,
                "metadata": m.metadata_json,
                "created_at": m.created_at.isoformat(),
            }
            for m in msgs
        ]
    return out


@router.post("/sessions", status_code=status.HTTP_201_CREATED)
def create_chat_session(
    user: User = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_db),  # noqa: B008
) -> dict[str, Any]:
    cs = ChatSession(
        id=new_id("ses"),
        user_id=user.id,
        title="New Order",
        session_excluded_allergens=[],
    )
    session.add(cs)
    session.commit()
    session.refresh(cs)
    return _serialize_session(cs)


@router.get("/sessions")
def list_chat_sessions(
    user: User = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_db),  # noqa: B008
) -> list[dict[str, Any]]:
    rows = list(
        session.scalars(
            select(ChatSession)
            .where(ChatSession.user_id == user.id)
            .order_by(ChatSession.updated_at.desc())
            .limit(30)
        )
    )
    return [_serialize_session(cs) for cs in rows]


@router.get("/sessions/{session_id}")
def get_chat_session(
    session_id: str,
    user: User = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_db),  # noqa: B008
) -> dict[str, Any]:
    cs = session.scalar(
        select(ChatSession)
        .options(joinedload(ChatSession.messages))
        .where(ChatSession.id == session_id, ChatSession.user_id == user.id)
    )
    if cs is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "SESSION_NOT_FOUND", "message": "Chat session not found."},
        )
    return _serialize_session(cs, include_messages=True)


@router.post("/message")
async def post_chat_message(
    payload: ChatMessageRequest,
    request: Request,
    user: User = Depends(get_current_user),  # noqa: B008
    orchestrator: GenieOrchestrator = Depends(_default_orchestrator),  # noqa: B008
) -> StreamingResponse:
    raw_token = extract_bearer_token(request) or ""

    async def event_gen() -> AsyncIterator[str]:
        async for evt in orchestrator.stream_turn(
            user=user,
            bearer_token=raw_token,
            session_id=payload.session_id,
            user_text=payload.message,
        ):
            yield _format_sse(evt["event"], evt["data"])

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/sessions/{session_id}/confirm")
async def post_confirm_order(
    session_id: str,
    payload: ConfirmOrderRequest,
    request: Request,
    user: User = Depends(get_current_user),  # noqa: B008
    orchestrator: GenieOrchestrator = Depends(_default_orchestrator),  # noqa: B008
) -> StreamingResponse:
    raw_token = extract_bearer_token(request) or ""

    async def event_gen() -> AsyncIterator[str]:
        async for evt in orchestrator.confirm_order_action(
            user=user,
            session_id=session_id,
            bearer_token=raw_token,
            decision=payload.decision,
        ):
            yield _format_sse(evt["event"], evt["data"])

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
