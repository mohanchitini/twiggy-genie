"""REST routes delegating strictly to the commerce domain service."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.auth.dependencies import get_current_user
from app.commerce.errors import CommerceError
from app.commerce.schemas import AddToCartRequest, PlaceOrderRequest
from app.commerce.service import (
    add_to_cart,
    cancel_order,
    clear_cart,
    get_menu,
    get_usual_order,
    list_orders,
    place_order,
    preview_order,
    search_restaurants,
    track_order,
    view_cart,
)
from app.commerce.suggestions import get_contextual_suggestions
from app.db import get_db
from app.models import User

router = APIRouter(prefix="/api", tags=["commerce"])


def _handle_error(exc: CommerceError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.to_dict())


@router.get("/restaurants")
def api_search_restaurants(
    city: str | None = None,
    cuisine: str | None = None,
    diet: str | None = None,
    veg_only: bool = False,
    max_price: int | None = Query(default=None, gt=0),
    min_rating: float | None = Query(default=None, ge=0, le=5),
    max_eta: int | None = Query(default=None, gt=0),
    spice_min: int | None = Query(default=None, ge=0, le=5),
    spice_max: int | None = Query(default=None, ge=0, le=5),
    text: str | None = None,
    allergen: list[str] | None = Query(default=None),  # noqa: B008
    include_closed: bool = False,
    limit: int = Query(default=20, ge=1, le=50),
    user: User = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_db),  # noqa: B008
) -> dict[str, Any]:
    try:
        return search_restaurants(
            session,
            user,
            city=city,
            cuisine=cuisine,
            diet=diet,
            veg_only=veg_only,
            max_price=max_price,
            min_rating=min_rating,
            max_eta=max_eta,
            spice_min=spice_min,
            spice_max=spice_max,
            text=text,
            excluded_allergens=allergen,
            include_closed=include_closed,
            limit=limit,
        )
    except CommerceError as exc:
        raise _handle_error(exc) from exc


@router.get("/restaurants/{restaurant_id}/menu")
def api_get_menu(
    restaurant_id: str,
    diet: str | None = None,
    allergen: list[str] | None = Query(default=None),  # noqa: B008
    max_price: int | None = Query(default=None, gt=0),
    spice_min: int | None = Query(default=None, ge=0, le=5),
    spice_max: int | None = Query(default=None, ge=0, le=5),
    text: str | None = None,
    include_blocked: bool = False,
    user: User = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_db),  # noqa: B008
) -> dict[str, Any]:
    try:
        return get_menu(
            session,
            user,
            restaurant_id,
            diet=diet,
            excluded_allergens=allergen,
            max_price=max_price,
            spice_min=spice_min,
            spice_max=spice_max,
            text=text,
            include_blocked=include_blocked,
        )
    except CommerceError as exc:
        raise _handle_error(exc) from exc


@router.get("/cart")
def api_view_cart(
    user: User = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_db),  # noqa: B008
) -> dict[str, Any]:
    try:
        return view_cart(session, user)
    except CommerceError as exc:
        raise _handle_error(exc) from exc


@router.post("/cart/items")
def api_add_to_cart(
    payload: AddToCartRequest,
    user: User = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_db),  # noqa: B008
) -> dict[str, Any]:
    try:
        return add_to_cart(
            session,
            user,
            payload.dish_id,
            payload.quantity,
            excluded_allergens=payload.excluded_allergens,
            max_total=payload.max_total,
            diet=payload.diet,
            tool_name="rest.add_to_cart",
        )
    except CommerceError as exc:
        raise _handle_error(exc) from exc


@router.delete("/cart")
def api_clear_cart(
    user: User = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_db),  # noqa: B008
) -> dict[str, Any]:
    try:
        return clear_cart(session, user)
    except CommerceError as exc:
        raise _handle_error(exc) from exc


@router.post("/cart/preview")
def api_preview_order(
    user: User = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_db),  # noqa: B008
) -> dict[str, Any]:
    try:
        return preview_order(session, user, tool_name="rest.preview_order")
    except CommerceError as exc:
        raise _handle_error(exc) from exc


@router.get("/orders")
def api_list_orders(
    limit: int = Query(default=25, ge=1, le=100),
    user: User = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_db),  # noqa: B008
) -> list[dict[str, Any]]:
    return list_orders(session, user, limit=limit)


@router.post("/orders", status_code=201)
def api_place_order(
    payload: PlaceOrderRequest,
    user: User = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_db),  # noqa: B008
) -> dict[str, Any]:
    try:
        return place_order(
            session,
            user,
            payload.confirmation_id,
            confirm_high_value=payload.confirm_high_value,
            tool_name="rest.place_order",
        )
    except CommerceError as exc:
        raise _handle_error(exc) from exc


@router.get("/suggestions")
def api_suggestions(
    limit: int = Query(default=3, ge=1, le=3),
    user: User = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_db),  # noqa: B008
) -> dict[str, Any]:
    return get_contextual_suggestions(session, user, limit=limit)


@router.get("/orders/usual")
def api_usual_order(
    restaurant: str | None = None,
    user: User = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_db),  # noqa: B008
) -> dict[str, Any]:
    return get_usual_order(session, user, restaurant_query=restaurant)


@router.get("/orders/{order_id}")
def api_track_order(
    order_id: str,
    user: User = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_db),  # noqa: B008
) -> dict[str, Any]:
    try:
        return track_order(session, user, order_id)
    except CommerceError as exc:
        raise _handle_error(exc) from exc


@router.post("/orders/{order_id}/cancel")
def api_cancel_order(
    order_id: str,
    user: User = Depends(get_current_user),  # noqa: B008
    session: Session = Depends(get_db),  # noqa: B008
) -> dict[str, Any]:
    try:
        return cancel_order(session, user, order_id)
    except CommerceError as exc:
        raise _handle_error(exc) from exc
