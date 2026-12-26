"""REST endpoints for group ordering (separate from the 8-tool MCP contract)."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.auth.dependencies import extract_bearer_token, get_current_user
from app.commerce.errors import CommerceError
from app.commerce.group_service import (
    add_group_item,
    create_group_cart,
    get_group_by_share_token,
    get_group_share_menu,
    join_group_cart,
    list_host_groups,
    place_group_order,
    preview_group_order,
)
from app.db import get_db
from app.models import User

router = APIRouter(prefix="/api/groups", tags=["groups"])

DietType = Literal["veg", "jain", "eggetarian", "nonveg"]


class CreateGroupRequest(BaseModel):
    ttl_minutes: int = Field(default=60, ge=1, le=1440)
    restaurant_id: str | None = None


class JoinGroupRequest(BaseModel):
    display_name: str = Field(min_length=1, max_length=80)
    diet: DietType = "veg"
    allergens: list[str] = Field(default_factory=list)


class GroupItemRequest(BaseModel):
    dish_id: str = Field(min_length=1, max_length=32)
    quantity: int = Field(ge=0, le=50)


class PlaceGroupOrderRequest(BaseModel):
    confirmation_id: str = Field(min_length=1, max_length=128)
    confirm_high_value: bool = False


def _err(exc: CommerceError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.to_dict())


@router.post("", status_code=status.HTTP_201_CREATED)
def api_create_group(
    payload: CreateGroupRequest,
    user: User = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_db),  # noqa: B008
) -> dict[str, Any]:
    try:
        return create_group_cart(
            session,
            user,
            ttl_minutes=payload.ttl_minutes,
            restaurant_id=payload.restaurant_id,
        )
    except CommerceError as exc:
        raise _err(exc) from exc


@router.get("")
def api_list_groups(
    user: User = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_db),  # noqa: B008
) -> list[dict[str, Any]]:
    return list_host_groups(session, user)


@router.get("/share/{share_token}")
def api_view_group_share(
    share_token: str,
    session: Session = Depends(get_db),  # noqa: B008
) -> dict[str, Any]:
    try:
        return get_group_by_share_token(session, share_token)
    except CommerceError as exc:
        raise _err(exc) from exc


@router.get("/share/{share_token}/menu")
def api_view_group_share_menu(
    share_token: str,
    restaurant_id: str | None = None,
    session: Session = Depends(get_db),  # noqa: B008
) -> dict[str, Any]:
    try:
        return get_group_share_menu(session, share_token, restaurant_id=restaurant_id)
    except CommerceError as exc:
        raise _err(exc) from exc


@router.post("/share/{share_token}/join", status_code=status.HTTP_201_CREATED)
def api_join_group(
    share_token: str,
    payload: JoinGroupRequest,
    session: Session = Depends(get_db),  # noqa: B008
) -> dict[str, Any]:
    try:
        return join_group_cart(
            session,
            share_token,
            display_name=payload.display_name,
            diet=payload.diet,
            allergens=payload.allergens,
        )
    except CommerceError as exc:
        raise _err(exc) from exc


@router.post("/{group_id}/items")
def api_add_group_item(
    group_id: str,
    payload: GroupItemRequest,
    request: Request,
    session: Session = Depends(get_db),  # noqa: B008
) -> dict[str, Any]:
    member_token = extract_bearer_token(request)
    if not member_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "code": "AUTH_REQUIRED",
                "message": "Provide your member Bearer token from joining the group.",
            },
        )
    try:
        return add_group_item(
            session,
            member_token,
            group_id,
            payload.dish_id,
            payload.quantity,
        )
    except CommerceError as exc:
        raise _err(exc) from exc


@router.post("/{group_id}/preview")
def api_preview_group(
    group_id: str,
    user: User = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_db),  # noqa: B008
) -> dict[str, Any]:
    try:
        return preview_group_order(session, user, group_id)
    except CommerceError as exc:
        raise _err(exc) from exc


@router.post("/{group_id}/place", status_code=status.HTTP_201_CREATED)
def api_place_group(
    group_id: str,
    payload: PlaceGroupOrderRequest,
    user: User = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_db),  # noqa: B008
) -> dict[str, Any]:
    try:
        return place_group_order(
            session,
            user,
            group_id,
            payload.confirmation_id,
            confirm_high_value=payload.confirm_high_value,
        )
    except CommerceError as exc:
        raise _err(exc) from exc
