"""Core Twiggy commerce domain service.

Single source of truth for search, menu, cart, confirmation, order placement,
tracking, and cancellation. REST, MCP, and Genie all call these functions.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, joinedload

from app.commerce.errors import CommerceError
from app.commerce.simulator import (
    CANCELLABLE_STATUSES,
    advance_order_if_due,
    simulator_controller,
)
from app.commerce.utils import (
    compute_cart_hash,
    ensure_restaurant_open,
    estimate_eta_minutes,
    is_open_by_hours,
)
from app.config import get_settings
from app.db import utcnow
from app.guardrails.errors import GuardrailError
from app.guardrails.service import (
    check_budget,
    check_dish_allergens,
    check_dish_diet,
    effective_allergens,
    effective_max_total,
    evaluate_dish_safety,
    log_guardrail_block,
    project_dish_for_agent,
    project_restaurant_for_agent,
    requires_high_value_confirmation,
    stricter_diet,
    validate_diet_update,
    validate_max_total_update,
)
from app.models import (
    Cart,
    CartItem,
    Confirmation,
    Dish,
    Event,
    Order,
    OrderItem,
    OrderStatusHistory,
    Profile,
    Restaurant,
    User,
    new_id,
)


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _require_profile(session: Session, user: User) -> Profile:
    profile = user.profile or session.get(Profile, user.id)
    if profile is None:
        raise CommerceError(
            status_code=404,
            code="PROFILE_NOT_FOUND",
            message="User profile is missing.",
            suggested_next_step="Complete your profile with address, city, and diet.",
        )
    return profile


def _get_or_create_cart(session: Session, user_id: str) -> Cart:
    cart = session.scalar(
        select(Cart)
        .options(joinedload(Cart.items).joinedload(CartItem.dish))
        .where(Cart.user_id == user_id)
    )
    if cart is None:
        cart = Cart(
            id=new_id("crt"),
            user_id=user_id,
            restaurant_id=None,
            excluded_allergens=[],
            diet_override=None,
            max_total=None,
        )
        session.add(cart)
        session.flush()
    return cart


def _raise_from_guardrail(exc: GuardrailError, status_code: int = 400) -> CommerceError:
    return CommerceError(
        status_code=status_code,
        code=exc.code,
        message=exc.message,
        suggested_next_step=exc.suggested_next_step,
        details=exc.details,
    )


def _effective_constraints(
    profile: Profile,
    cart: Cart | None,
    *,
    excluded_allergens: list[str] | None = None,
    diet: str | None = None,
    max_total: int | None = None,
    session_excluded_allergens: list[str] | None = None,
    session_diet_override: str | None = None,
    session_max_total: int | None = None,
    enforce_no_loosening: bool = False,
) -> tuple[str, list[str], int | None]:
    existing_diet = cart.diet_override if cart is not None else None
    existing_max = cart.max_total if cart is not None else None
    cart_allergens = cart.excluded_allergens if cart is not None else []

    if enforce_no_loosening:
        # Explicit request updates may only tighten constraints already set on cart/session.
        base_diet = stricter_diet(profile.diet, session_diet_override)
        base_diet = stricter_diet(base_diet, existing_diet)
        if diet is not None:
            merged_diet = validate_diet_update(base_diet, diet) or base_diet
        else:
            merged_diet = base_diet

        base_max = effective_max_total(session_max_total, existing_max)
        merged_max = validate_max_total_update(base_max, max_total)
    else:
        merged_diet = stricter_diet(profile.diet, session_diet_override)
        merged_diet = stricter_diet(merged_diet, existing_diet)
        merged_diet = stricter_diet(merged_diet, diet)
        merged_max = effective_max_total(session_max_total, existing_max, max_total)

    merged_allergens = effective_allergens(
        profile.allergens,
        session_excluded_allergens,
        cart_allergens,
        excluded_allergens,
    )
    return merged_diet, merged_allergens, merged_max


def _dish_passes_silently(dish: Dish, diet: str, allergens: list[str]) -> bool:
    try:
        check_dish_diet(dish, diet)
        check_dish_allergens(dish, allergens)
        return True
    except GuardrailError:
        return False


def search_restaurants(
    session: Session,
    user: User,
    *,
    city: str | None = None,
    cuisine: str | None = None,
    diet: str | None = None,
    veg_only: bool = False,
    max_price: int | None = None,
    min_rating: float | None = None,
    max_eta: int | None = None,
    spice_min: int | None = None,
    spice_max: int | None = None,
    text: str | None = None,
    excluded_allergens: list[str] | None = None,
    session_excluded_allergens: list[str] | None = None,
    session_diet_override: str | None = None,
    include_closed: bool = False,
    limit: int = 20,
) -> dict[str, Any]:
    """Search restaurants using profile & session guardrails; never exposes descriptions."""
    profile = _require_profile(session, user)
    cart = session.scalar(select(Cart).where(Cart.user_id == user.id))

    req_diet = diet
    if veg_only:
        req_diet = stricter_diet(req_diet or "nonveg", "veg")
    try:
        eff_diet, eff_allergens, _ = _effective_constraints(
            profile,
            cart,
            excluded_allergens=excluded_allergens,
            diet=req_diet,
            session_excluded_allergens=session_excluded_allergens,
            session_diet_override=session_diet_override,
        )
    except GuardrailError as exc:
        raise _raise_from_guardrail(exc) from exc

    target_city = (city or profile.city).strip()
    stmt = (
        select(Restaurant)
        .options(joinedload(Restaurant.dishes))
        .where(Restaurant.city.ilike(target_city))
    )
    if cuisine:
        stmt = stmt.where(Restaurant.cuisine.ilike(f"%{cuisine.strip()}%"))
    if min_rating is not None:
        stmt = stmt.where(Restaurant.rating >= min_rating)
    if not include_closed:
        stmt = stmt.where(Restaurant.is_open.is_(True))

    restaurants = list(session.scalars(stmt).unique())
    needle = text.strip().lower() if text and text.strip() else None
    results: list[dict[str, Any]] = []
    now = utcnow()
    enforce_hours = get_settings().enforce_open_hours

    for rest in restaurants:
        open_by_hours = is_open_by_hours(rest.open_hours, now_utc=now)
        if enforce_hours and not include_closed and not open_by_hours:
            continue

        rest_name_match = needle is None or needle in rest.name.lower() or (
            needle in rest.cuisine.lower()
        )
        matching_dishes: list[Dish] = []
        best_eta: int | None = None

        for dish in rest.dishes:
            if not _dish_passes_silently(dish, eff_diet, eff_allergens):
                continue
            if max_price is not None and dish.price > max_price:
                continue
            if spice_min is not None and dish.spice_level < spice_min:
                continue
            if spice_max is not None and dish.spice_level > spice_max:
                continue
            if needle is not None and not rest_name_match and needle not in dish.name.lower():
                continue

            eta = estimate_eta_minutes(
                dish.prep_minutes, rest.lat, rest.lng, profile.lat, profile.lng
            )
            if max_eta is not None and eta > max_eta:
                continue
            matching_dishes.append(dish)
            if best_eta is None or eta < best_eta:
                best_eta = eta

        if not matching_dishes:
            continue

        entry = project_restaurant_for_agent(
            rest, eta_minutes=best_eta, currently_open_by_hours=open_by_hours
        )
        entry["matching_dish_count"] = len(matching_dishes)
        entry["min_matching_price"] = min(d.price for d in matching_dishes)
        results.append(entry)

    results.sort(key=lambda r: (-r["rating"], r["eta_minutes"] or 999))
    capped = results[: max(1, min(limit, 50))]
    return {
        "city": target_city,
        "effective_diet": eff_diet,
        "excluded_allergens": eff_allergens,
        "count": len(capped),
        "restaurants": capped,
    }


def get_menu(
    session: Session,
    user: User,
    restaurant_id: str,
    *,
    diet: str | None = None,
    excluded_allergens: list[str] | None = None,
    max_price: int | None = None,
    spice_min: int | None = None,
    spice_max: int | None = None,
    text: str | None = None,
    include_blocked: bool = False,
    session_excluded_allergens: list[str] | None = None,
    session_diet_override: str | None = None,
) -> dict[str, Any]:
    """Return allowlisted restaurant metadata and menu dishes (no description)."""
    profile = _require_profile(session, user)
    cart = session.scalar(select(Cart).where(Cart.user_id == user.id))
    rest = session.scalar(
        select(Restaurant)
        .options(joinedload(Restaurant.dishes))
        .where(Restaurant.id == restaurant_id.strip())
    )
    if rest is None:
        raise CommerceError(
            status_code=404,
            code="RESTAURANT_NOT_FOUND",
            message=f"Restaurant '{restaurant_id}' was not found.",
            suggested_next_step="Call search_restaurants to find valid restaurant IDs.",
            details={"restaurant_id": restaurant_id},
        )

    try:
        eff_diet, eff_allergens, _ = _effective_constraints(
            profile,
            cart,
            excluded_allergens=excluded_allergens,
            diet=diet,
            session_excluded_allergens=session_excluded_allergens,
            session_diet_override=session_diet_override,
        )
    except GuardrailError as exc:
        raise _raise_from_guardrail(exc) from exc

    needle = text.strip().lower() if text and text.strip() else None
    dishes_out: list[dict[str, Any]] = []
    min_eta: int | None = None

    for dish in sorted(rest.dishes, key=lambda d: (d.price, d.id)):
        if max_price is not None and dish.price > max_price:
            continue
        if spice_min is not None and dish.spice_level < spice_min:
            continue
        if spice_max is not None and dish.spice_level > spice_max:
            continue
        if needle is not None and needle not in dish.name.lower():
            continue

        eta = estimate_eta_minutes(
            dish.prep_minutes, rest.lat, rest.lng, profile.lat, profile.lng
        )
        blocked_error: dict[str, Any] | None = None
        try:
            check_dish_diet(dish, eff_diet)
            check_dish_allergens(dish, eff_allergens)
        except GuardrailError as exc:
            if not include_blocked:
                continue
            blocked_error = exc.to_dict()

        proj = project_dish_for_agent(dish, restaurant_name=rest.name, eta_minutes=eta)
        if include_blocked:
            proj["allowed"] = blocked_error is None
            if blocked_error is not None:
                proj["blocked_reason"] = blocked_error
        dishes_out.append(proj)
        if min_eta is None or eta < min_eta:
            min_eta = eta

    rest_proj = project_restaurant_for_agent(
        rest,
        eta_minutes=min_eta,
        currently_open_by_hours=is_open_by_hours(rest.open_hours),
    )
    return {
        "restaurant": rest_proj,
        "effective_diet": eff_diet,
        "excluded_allergens": eff_allergens,
        "count": len(dishes_out),
        "dishes": dishes_out,
    }


def _build_cart_snapshot(
    session: Session,
    user: User,
    cart: Cart,
    *,
    session_excluded_allergens: list[str] | None = None,
    session_diet_override: str | None = None,
    session_max_total: int | None = None,
) -> dict[str, Any]:
    profile = _require_profile(session, user)
    eff_diet, eff_allergens, eff_max = _effective_constraints(
        profile,
        cart,
        session_excluded_allergens=session_excluded_allergens,
        session_diet_override=session_diet_override,
        session_max_total=session_max_total,
    )

    items_out: list[dict[str, Any]] = []
    subtotal = 0
    max_prep = 0
    rest_proj: dict[str, Any] | None = None
    eta_minutes: int | None = None
    rest: Restaurant | None = None

    if cart.restaurant_id:
        rest = session.get(Restaurant, cart.restaurant_id)
        if rest is not None:
            rest_proj = project_restaurant_for_agent(
                rest, currently_open_by_hours=is_open_by_hours(rest.open_hours)
            )

    for ci in sorted(cart.items, key=lambda item: item.dish_id):
        dish = ci.dish or session.get(Dish, ci.dish_id)
        if dish is None:
            continue
        line_total = int(dish.price) * int(ci.quantity)
        subtotal += line_total
        max_prep = max(max_prep, int(dish.prep_minutes))
        items_out.append(
            {
                "dish_id": dish.id,
                "name": project_dish_for_agent(dish)["name"],
                "unit_price": int(dish.price),
                "quantity": int(ci.quantity),
                "line_total": line_total,
                "veg_type": dish.veg_type,
                "jain_friendly": dish.jain_friendly,
                "spice_level": dish.spice_level,
                "allergens": list(dish.allergens) if isinstance(dish.allergens, list) else None,
            }
        )

    if rest is not None and items_out:
        eta_minutes = estimate_eta_minutes(
            max_prep, rest.lat, rest.lng, profile.lat, profile.lng
        )
        if rest_proj is not None:
            rest_proj["eta_minutes"] = eta_minutes

    delivery_fee = 0
    tax = 0
    total = subtotal + delivery_fee + tax
    warnings: list[dict[str, Any]] = []
    if profile.budget is not None and total > profile.budget:
        warnings.append(
            {
                "code": "PROFILE_BUDGET_WARNING",
                "message": (
                    f"Cart total Rs {total} is above your default profile budget "
                    f"of Rs {profile.budget}."
                ),
                "total": total,
                "profile_budget": profile.budget,
            }
        )

    threshold = get_settings().high_value_threshold
    return {
        "cart_id": cart.id,
        "restaurant": rest_proj,
        "items": items_out,
        "subtotal": subtotal,
        "delivery_fee": delivery_fee,
        "tax": tax,
        "total": total,
        "eta_minutes": eta_minutes,
        "constraints": {
            "effective_diet": eff_diet,
            "excluded_allergens": eff_allergens,
            "max_total": eff_max,
            "profile_budget": profile.budget,
        },
        "requires_extra_confirmation": requires_high_value_confirmation(total, threshold),
        "warnings": warnings,
    }


def view_cart(
    session: Session,
    user: User,
    *,
    session_excluded_allergens: list[str] | None = None,
    session_diet_override: str | None = None,
    session_max_total: int | None = None,
) -> dict[str, Any]:
    """Return the user's current cart with live server-computed prices and constraints."""
    cart = _get_or_create_cart(session, user.id)
    session.commit()
    return _build_cart_snapshot(
        session,
        user,
        cart,
        session_excluded_allergens=session_excluded_allergens,
        session_diet_override=session_diet_override,
        session_max_total=session_max_total,
    )


def clear_cart(
    session: Session,
    user: User,
    *,
    session_excluded_allergens: list[str] | None = None,
    session_diet_override: str | None = None,
    session_max_total: int | None = None,
) -> dict[str, Any]:
    """Remove all cart items while preserving tightening safety constraints."""
    cart = _get_or_create_cart(session, user.id)
    session.execute(delete(CartItem).where(CartItem.cart_id == cart.id))
    cart.restaurant_id = None
    cart.updated_at = utcnow()
    session.commit()
    session.refresh(cart)
    return _build_cart_snapshot(
        session,
        user,
        cart,
        session_excluded_allergens=session_excluded_allergens,
        session_diet_override=session_diet_override,
        session_max_total=session_max_total,
    )


def add_to_cart(
    session: Session,
    user: User,
    dish_id: str,
    quantity: int,
    *,
    excluded_allergens: list[str] | None = None,
    max_total: int | None = None,
    diet: str | None = None,
    session_excluded_allergens: list[str] | None = None,
    session_diet_override: str | None = None,
    session_max_total: int | None = None,
    session_id: str | None = None,
    tool_name: str = "add_to_cart",
) -> dict[str, Any]:
    """Add, update, or remove (quantity=0) a dish with server-enforced guardrails."""
    if quantity < 0:
        raise CommerceError(
            status_code=400,
            code="INVALID_QUANTITY",
            message="Quantity must be 0 or a positive integer.",
            suggested_next_step="Pass quantity=0 to remove or >= 1 to add/update.",
            details={"quantity": quantity},
        )

    profile = _require_profile(session, user)
    cart = _get_or_create_cart(session, user.id)

    try:
        eff_diet, eff_allergens, eff_max = _effective_constraints(
            profile,
            cart,
            excluded_allergens=excluded_allergens,
            diet=diet,
            max_total=max_total,
            session_excluded_allergens=session_excluded_allergens,
            session_diet_override=session_diet_override,
            session_max_total=session_max_total,
            enforce_no_loosening=True,
        )
    except GuardrailError as exc:
        log_guardrail_block(
            session, exc, user_id=user.id, session_id=session_id, tool_name=tool_name
        )
        raise _raise_from_guardrail(exc) from exc

    # Quantity 0 removes item cleanly even if restaurant closed later.
    # Tightening constraints persist on the cart even when emptied.
    if quantity == 0:
        existing_item = next((i for i in cart.items if i.dish_id == dish_id), None)
        if existing_item is not None:
            session.delete(existing_item)
            session.flush()
            remaining = [i for i in cart.items if i.dish_id != dish_id]
            if not remaining:
                cart.restaurant_id = None
        cart.excluded_allergens = effective_allergens(
            cart.excluded_allergens, excluded_allergens, session_excluded_allergens
        )
        if diet is not None or session_diet_override is not None:
            cart.diet_override = eff_diet
        if eff_max is not None:
            cart.max_total = eff_max
        cart.updated_at = utcnow()
        session.commit()
        session.refresh(cart)
        return _build_cart_snapshot(
            session,
            user,
            cart,
            session_excluded_allergens=session_excluded_allergens,
            session_diet_override=session_diet_override,
            session_max_total=session_max_total,
        )

    dish = session.get(Dish, dish_id.strip())
    if dish is None:
        raise CommerceError(
            status_code=404,
            code="DISH_NOT_FOUND",
            message=f"Dish '{dish_id}' was not found.",
            suggested_next_step="Call get_menu to see valid dish IDs.",
            details={"dish_id": dish_id},
        )
    rest = session.get(Restaurant, dish.restaurant_id)
    if rest is None:
        raise CommerceError(
            status_code=404,
            code="RESTAURANT_NOT_FOUND",
            message=f"Restaurant '{dish.restaurant_id}' for dish '{dish.id}' was not found.",
            suggested_next_step="Choose a dish from an available restaurant.",
        )

    ensure_restaurant_open(rest)

    # Single-restaurant cart enforcement
    if cart.items and cart.restaurant_id and cart.restaurant_id != dish.restaurant_id:
        raise CommerceError(
            status_code=409,
            code="CART_RESTAURANT_CONFLICT",
            message=(
                f"Your cart already has items from restaurant '{cart.restaurant_id}'. "
                f"Cannot add dish from '{dish.restaurant_id}'."
            ),
            suggested_next_step=(
                "Remove existing items (quantity=0) or clear your cart before switching."
            ),
            details={
                "cart_restaurant_id": cart.restaurant_id,
                "dish_restaurant_id": dish.restaurant_id,
            },
        )

    # Fail-closed diet & allergen guardrails
    try:
        evaluate_dish_safety(
            dish,
            effective_diet=eff_diet,
            excluded_allergens=eff_allergens,
            db_session=session,
            user_id=user.id,
            session_id=session_id,
            tool_name=tool_name,
        )
    except GuardrailError as exc:
        raise _raise_from_guardrail(exc) from exc

    # Recompute projected total before persisting to enforce hard max_total cap.
    projected_total = 0
    found = False
    for ci in cart.items:
        if ci.dish_id == dish.id:
            projected_total += int(dish.price) * int(quantity)
            found = True
        else:
            other = ci.dish or session.get(Dish, ci.dish_id)
            if other is not None:
                projected_total += int(other.price) * int(ci.quantity)
    if not found:
        projected_total += int(dish.price) * int(quantity)

    try:
        check_budget(projected_total, hard_max_total=eff_max)
    except GuardrailError as exc:
        log_guardrail_block(
            session, exc, user_id=user.id, session_id=session_id, tool_name=tool_name
        )
        raise _raise_from_guardrail(exc) from exc

    # Persist tightened constraints & cart mutation atomically
    cart.restaurant_id = dish.restaurant_id
    cart.excluded_allergens = effective_allergens(
        cart.excluded_allergens, excluded_allergens, session_excluded_allergens
    )
    if diet is not None or session_diet_override is not None:
        cart.diet_override = eff_diet
    if eff_max is not None:
        cart.max_total = eff_max
    cart.updated_at = utcnow()

    existing_item = next((i for i in cart.items if i.dish_id == dish.id), None)
    if existing_item is not None:
        existing_item.quantity = int(quantity)
    else:
        cart.items.append(
            CartItem(
                id=new_id("cit"),
                cart_id=cart.id,
                dish_id=dish.id,
                quantity=int(quantity),
            )
        )

    session.commit()
    session.refresh(cart)
    return _build_cart_snapshot(
        session,
        user,
        cart,
        session_excluded_allergens=session_excluded_allergens,
        session_diet_override=session_diet_override,
        session_max_total=session_max_total,
    )


def _validate_cart_for_checkout(
    session: Session,
    user: User,
    cart: Cart,
    *,
    session_excluded_allergens: list[str] | None = None,
    session_diet_override: str | None = None,
    session_max_total: int | None = None,
    session_id: str | None = None,
    tool_name: str,
) -> tuple[Profile, Restaurant, list[dict[str, Any]], int, int, str, dict[str, Any] | None]:
    profile = _require_profile(session, user)
    if not cart.items or not cart.restaurant_id:
        raise CommerceError(
            status_code=400,
            code="EMPTY_CART",
            message="Your cart is empty.",
            suggested_next_step="Search restaurants and add at least one dish first.",
        )

    rest = session.get(Restaurant, cart.restaurant_id)
    if rest is None:
        raise CommerceError(
            status_code=404,
            code="RESTAURANT_NOT_FOUND",
            message="The restaurant in your cart no longer exists.",
            suggested_next_step="Clear your cart and choose another restaurant.",
        )
    ensure_restaurant_open(rest)

    eff_diet, eff_allergens, eff_max = _effective_constraints(
        profile,
        cart,
        session_excluded_allergens=session_excluded_allergens,
        session_diet_override=session_diet_override,
        session_max_total=session_max_total,
    )

    items_snapshot: list[dict[str, Any]] = []
    subtotal = 0
    max_prep = 0
    for ci in sorted(cart.items, key=lambda item: item.dish_id):
        dish = session.get(Dish, ci.dish_id)
        if dish is None:
            raise CommerceError(
                status_code=404,
                code="DISH_NOT_FOUND",
                message=f"Dish '{ci.dish_id}' in your cart no longer exists.",
                suggested_next_step="Remove the unavailable dish from your cart.",
            )
        try:
            evaluate_dish_safety(
                dish,
                effective_diet=eff_diet,
                excluded_allergens=eff_allergens,
                db_session=session,
                user_id=user.id,
                session_id=session_id,
                tool_name=tool_name,
            )
        except GuardrailError as exc:
            raise _raise_from_guardrail(exc) from exc

        unit_price = int(dish.price)
        line_total = unit_price * int(ci.quantity)
        subtotal += line_total
        max_prep = max(max_prep, int(dish.prep_minutes))
        items_snapshot.append(
            {
                "dish_id": dish.id,
                "dish_name": project_dish_for_agent(dish)["name"],
                "unit_price": unit_price,
                "quantity": int(ci.quantity),
                "line_total": line_total,
            }
        )

    total = subtotal  # delivery_fee = 0, tax = 0 per PLAN.md
    try:
        budget_warning = check_budget(
            total, hard_max_total=eff_max, profile_budget=profile.budget
        )
    except GuardrailError as exc:
        log_guardrail_block(
            session, exc, user_id=user.id, session_id=session_id, tool_name=tool_name
        )
        raise _raise_from_guardrail(exc) from exc

    eta_minutes = estimate_eta_minutes(max_prep, rest.lat, rest.lng, profile.lat, profile.lng)
    address_snapshot = {
        "address": profile.address,
        "city": profile.city,
        "lat": profile.lat,
        "lng": profile.lng,
    }
    cart_hash = compute_cart_hash(
        user_id=user.id,
        restaurant_id=rest.id,
        items=items_snapshot,
        address_snapshot=address_snapshot,
        total=total,
    )
    return profile, rest, items_snapshot, total, eta_minutes, cart_hash, budget_warning


def preview_order(
    session: Session,
    user: User,
    *,
    session_excluded_allergens: list[str] | None = None,
    session_diet_override: str | None = None,
    session_max_total: int | None = None,
    session_id: str | None = None,
    tool_name: str = "preview_order",
) -> dict[str, Any]:
    """Validate cart and create a 10-minute Confirmation bound to user, prices, and address."""
    cart = _get_or_create_cart(session, user.id)
    profile, rest, items_snapshot, total, eta_minutes, cart_hash, budget_warning = (
        _validate_cart_for_checkout(
            session,
            user,
            cart,
            session_excluded_allergens=session_excluded_allergens,
            session_diet_override=session_diet_override,
            session_max_total=session_max_total,
            session_id=session_id,
            tool_name=tool_name,
        )
    )

    settings = get_settings()
    extra = requires_high_value_confirmation(total, settings.high_value_threshold)
    now = utcnow()
    expires_at = now + timedelta(minutes=settings.confirmation_ttl_minutes)
    address_snapshot = {
        "address": profile.address,
        "city": profile.city,
        "lat": profile.lat,
        "lng": profile.lng,
    }

    conf = Confirmation(
        id=new_id("cnf"),
        user_id=user.id,
        restaurant_id=rest.id,
        cart_hash=cart_hash,
        address_snapshot=address_snapshot,
        items_snapshot=items_snapshot,
        subtotal=total,
        delivery_fee=0,
        tax=0,
        total=total,
        eta_minutes=eta_minutes,
        requires_extra_confirmation=extra,
        expires_at=expires_at,
        used_at=None,
        created_at=now,
    )
    session.add(conf)
    session.commit()
    session.refresh(conf)

    return {
        "confirmation_id": conf.id,
        "restaurant": project_restaurant_for_agent(rest, eta_minutes=eta_minutes),
        "items": items_snapshot,
        "subtotal": total,
        "delivery_fee": 0,
        "tax": 0,
        "total": total,
        "eta_minutes": eta_minutes,
        "address": address_snapshot,
        "expires_at": _ensure_utc(conf.expires_at).isoformat(),
        "requires_extra_confirmation": extra,
        "high_value_threshold": settings.high_value_threshold,
        "budget_warning": budget_warning,
    }


def _serialize_order(session: Session, order: Order) -> dict[str, Any]:
    rest = session.get(Restaurant, order.restaurant_id)
    items = sorted(order.items, key=lambda i: i.dish_id)
    history = sorted(order.status_history, key=lambda h: _ensure_utc(h.changed_at))
    return {
        "order_id": order.id,
        "confirmation_id": order.confirmation_id,
        "status": order.status,
        "restaurant": (
            project_restaurant_for_agent(rest, eta_minutes=order.eta_minutes)
            if rest is not None
            else {"id": order.restaurant_id}
        ),
        "items": [
            {
                "dish_id": i.dish_id,
                "dish_name": i.dish_name,
                "unit_price": i.unit_price,
                "quantity": i.quantity,
                "line_total": i.line_total,
            }
            for i in items
        ],
        "subtotal": order.subtotal,
        "delivery_fee": order.delivery_fee,
        "tax": order.tax,
        "total": order.total,
        "eta_minutes": order.eta_minutes,
        "address": order.address_snapshot,
        "can_cancel": order.status in CANCELLABLE_STATUSES,
        "status_history": [
            {
                "status": h.status,
                "note": h.note,
                "changed_at": _ensure_utc(h.changed_at).isoformat(),
            }
            for h in history
        ],
        "created_at": _ensure_utc(order.created_at).isoformat(),
        "updated_at": _ensure_utc(order.updated_at).isoformat(),
    }


def place_order(
    session: Session,
    user: User,
    confirmation_id: str | None,
    *,
    confirm_high_value: bool = False,
    session_excluded_allergens: list[str] | None = None,
    session_diet_override: str | None = None,
    session_max_total: int | None = None,
    session_id: str | None = None,
    tool_name: str = "place_order",
) -> dict[str, Any]:
    """Place an order transactionally using a row-locked Confirmation."""
    if not confirmation_id or not confirmation_id.strip():
        raise CommerceError(
            status_code=400,
            code="CONFIRMATION_MISSING",
            message="confirmation_id is required to place an order.",
            suggested_next_step="Call preview_order first and pass its confirmation_id.",
        )

    conf_id = confirmation_id.strip()
    now = utcnow()
    # Acquire pessimistic row lock on Postgres (no-op on SQLite) so concurrent
    # double place_order requests strictly serialize in the database.
    conf = session.scalar(
        select(Confirmation).where(Confirmation.id == conf_id).with_for_update()
    )
    if conf is None:
        raise CommerceError(
            status_code=404,
            code="CONFIRMATION_NOT_FOUND",
            message=f"Confirmation '{conf_id}' was not found.",
            suggested_next_step="Call preview_order to generate a fresh confirmation_id.",
        )
    if conf.user_id != user.id:
        raise CommerceError(
            status_code=403,
            code="CONFIRMATION_FORBIDDEN",
            message="This confirmation does not belong to the authenticated user.",
            suggested_next_step="Call preview_order with your own account.",
        )
    if conf.used_at is not None:
        raise CommerceError(
            status_code=409,
            code="CONFIRMATION_USED",
            message="This confirmation has already been used to place an order.",
            suggested_next_step="Call track_order for the existing order or start a new cart.",
        )
    if _ensure_utc(conf.expires_at) <= now:
        raise CommerceError(
            status_code=400,
            code="CONFIRMATION_EXPIRED",
            message="This confirmation has expired.",
            suggested_next_step="Call preview_order again to obtain a fresh confirmation_id.",
        )

    cart = _get_or_create_cart(session, user.id)
    try:
        profile, rest, items_snapshot, total, eta_minutes, current_hash, _ = (
            _validate_cart_for_checkout(
                session,
                user,
                cart,
                session_excluded_allergens=session_excluded_allergens,
                session_diet_override=session_diet_override,
                session_max_total=session_max_total,
                session_id=session_id,
                tool_name=tool_name,
            )
        )
    except CommerceError:
        session.rollback()
        raise

    if current_hash != conf.cart_hash or conf.restaurant_id != rest.id:
        session.rollback()
        raise CommerceError(
            status_code=409,
            code="CONFIRMATION_STALE",
            message=(
                "Your cart, prices, or delivery address changed after the preview was created."
            ),
            suggested_next_step="Call preview_order again to review the updated order.",
        )

    settings = get_settings()
    needs_extra = conf.requires_extra_confirmation or requires_high_value_confirmation(
        total, settings.high_value_threshold
    )
    if needs_extra and not confirm_high_value:
        session.rollback()
        err = GuardrailError(
            code="HIGH_VALUE_CONFIRMATION_REQUIRED",
            message=(
                f"Order total Rs {total} exceeds Rs {settings.high_value_threshold} "
                "and requires explicit extra confirmation."
            ),
            suggested_next_step=(
                "Confirm again with confirm_high_value=true after verifying the total."
            ),
            details={"total": total, "threshold": settings.high_value_threshold},
        )
        log_guardrail_block(
            session, err, user_id=user.id, session_id=session_id, tool_name=tool_name
        )
        raise _raise_from_guardrail(err, status_code=400)

    # Consume confirmation & create order inside the same locked transaction.
    conf.used_at = now
    order = Order(
        id=new_id("ord"),
        user_id=user.id,
        restaurant_id=rest.id,
        confirmation_id=conf.id,
        status="PLACED",
        address_snapshot={
            "address": profile.address,
            "city": profile.city,
            "lat": profile.lat,
            "lng": profile.lng,
        },
        subtotal=total,
        delivery_fee=0,
        tax=0,
        total=total,
        eta_minutes=eta_minutes,
        next_transition_at=now + timedelta(seconds=max(1, simulator_controller.step_seconds)),
        created_at=now,
        updated_at=now,
    )
    session.add(order)
    session.flush()

    for item in items_snapshot:
        session.add(
            OrderItem(
                id=new_id("oit"),
                order_id=order.id,
                dish_id=item["dish_id"],
                dish_name=item["dish_name"],
                unit_price=item["unit_price"],
                quantity=item["quantity"],
                line_total=item["line_total"],
            )
        )

    session.add(
        OrderStatusHistory(
            id=new_id("osh"),
            order_id=order.id,
            status="PLACED",
            note="Order placed",
            changed_at=now,
        )
    )
    session.add(
        Event(
            event_type="order.placed",
            user_id=user.id,
            session_id=session_id,
            order_id=order.id,
            tool_name=tool_name,
            status="PLACED",
            payload={"order_id": order.id, "restaurant_id": rest.id, "total": total},
            created_at=now,
        )
    )

    # Empty cart items, preserving tightening constraints on the cart row.
    session.execute(delete(CartItem).where(CartItem.cart_id == cart.id))
    cart.restaurant_id = None
    cart.updated_at = now

    session.commit()
    order_loaded = session.scalar(
        select(Order)
        .options(joinedload(Order.items), joinedload(Order.status_history))
        .where(Order.id == order.id)
    )
    assert order_loaded is not None
    return _serialize_order(session, order_loaded)


def track_order(session: Session, user: User, order_id: str) -> dict[str, Any]:
    """Fetch an order scoped to user.id, lazily advancing elapsed simulator steps."""
    order = session.scalar(
        select(Order)
        .options(joinedload(Order.items), joinedload(Order.status_history))
        .where(Order.id == order_id.strip(), Order.user_id == user.id)
    )
    if order is None:
        raise CommerceError(
            status_code=404,
            code="ORDER_NOT_FOUND",
            message=f"Order '{order_id}' was not found.",
            suggested_next_step="Check your order history for valid order IDs.",
        )
    advance_order_if_due(session, order, step_seconds=simulator_controller.step_seconds)
    order = session.scalar(
        select(Order)
        .options(joinedload(Order.items), joinedload(Order.status_history))
        .where(Order.id == order.id)
    )
    assert order is not None
    return _serialize_order(session, order)


def list_orders(session: Session, user: User, limit: int = 25) -> list[dict[str, Any]]:
    """List orders scoped to user.id, advancing any elapsed simulator steps."""
    orders = list(
        session.scalars(
            select(Order)
            .options(joinedload(Order.items), joinedload(Order.status_history))
            .where(Order.user_id == user.id)
            .order_by(Order.created_at.desc())
            .limit(max(1, min(limit, 100)))
        ).unique()
    )
    for order in orders:
        advance_order_if_due(session, order, step_seconds=simulator_controller.step_seconds)
    return [_serialize_order(session, o) for o in orders]


def cancel_order(session: Session, user: User, order_id: str) -> dict[str, Any]:
    """Cancel an order owned by user.id only when in PLACED or ACCEPTED state."""
    # Lock the orders row WITHOUT joinedload: Postgres forbids FOR UPDATE on outer joins.
    order = session.scalar(
        select(Order)
        .where(Order.id == order_id.strip(), Order.user_id == user.id)
        .with_for_update()
    )
    if order is None:
        raise CommerceError(
            status_code=404,
            code="ORDER_NOT_FOUND",
            message=f"Order '{order_id}' was not found.",
            suggested_next_step="Check your order history for valid order IDs.",
        )
    advance_order_if_due(session, order, step_seconds=simulator_controller.step_seconds)
    if order.status not in CANCELLABLE_STATUSES:
        raise CommerceError(
            status_code=409,
            code="CANCEL_NOT_ALLOWED",
            message=f"Order in status '{order.status}' can no longer be cancelled.",
            suggested_next_step="Cancellation is only allowed in PLACED or ACCEPTED status.",
            details={"order_id": order.id, "status": order.status},
        )

    now = utcnow()
    order.status = "CANCELLED"
    order.next_transition_at = None
    order.updated_at = now
    session.add(
        OrderStatusHistory(
            id=new_id("osh"),
            order_id=order.id,
            status="CANCELLED",
            note="Cancelled by user",
            changed_at=now,
        )
    )
    session.add(
        Event(
            event_type="order.cancelled",
            user_id=user.id,
            order_id=order.id,
            status="CANCELLED",
            payload={"order_id": order.id},
            created_at=now,
        )
    )
    session.commit()
    order_loaded = session.scalar(
        select(Order)
        .options(joinedload(Order.items), joinedload(Order.status_history))
        .where(Order.id == order.id)
    )
    assert order_loaded is not None
    return _serialize_order(session, order_loaded)


def get_usual_order(
    session: Session,
    user: User,
    *,
    restaurant_query: str | None = None,
    session_excluded_allergens: list[str] | None = None,
    session_diet_override: str | None = None,
    tool_name: str = "usual_order",
) -> dict[str, Any]:
    """Compute 'your usual from X' from past non-cancelled orders, re-checked live."""
    profile = _require_profile(session, user)
    cart = session.scalar(select(Cart).where(Cart.user_id == user.id))
    eff_diet, eff_allergens, _ = _effective_constraints(
        profile,
        cart,
        session_excluded_allergens=session_excluded_allergens,
        session_diet_override=session_diet_override,
    )

    past_orders = list(
        session.scalars(
            select(Order)
            .options(joinedload(Order.items))
            .where(Order.user_id == user.id, Order.status != "CANCELLED")
            .order_by(Order.created_at.desc())
            .limit(100)
        ).unique()
    )
    if not past_orders:
        return {
            "found": False,
            "message": "No past orders yet — once you place an order, your usual appears here.",
        }

    needle = (
        restaurant_query.strip().lower()
        if restaurant_query and restaurant_query.strip()
        else None
    )
    rest_cache: dict[str, Restaurant] = {}
    counts: dict[str, list[Order]] = {}
    for ord_row in past_orders:
        rest = rest_cache.get(ord_row.restaurant_id)
        if rest is None:
            fetched = session.get(Restaurant, ord_row.restaurant_id)
            if fetched is None:
                continue
            rest = fetched
            rest_cache[ord_row.restaurant_id] = rest
        if needle and needle != rest.id.lower() and needle not in rest.name.lower():
            continue
        counts.setdefault(rest.id, []).append(ord_row)

    if not counts:
        return {
            "found": False,
            "message": f"No past orders matched '{restaurant_query}'.",
        }

    # Pick the most frequently ordered restaurant (tie-broken by most recent order).
    chosen_rid, chosen_orders = max(
        counts.items(),
        key=lambda kv: (len(kv[1]), _ensure_utc(kv[1][0].created_at)),
    )
    rest = rest_cache[chosen_rid]
    latest_order = chosen_orders[0]

    # Rank dishes by order frequency, preserving latest quantity for each dish.
    dish_freq: dict[str, int] = {}
    dish_qty: dict[str, int] = {}
    for ord_row in chosen_orders:
        for oi in ord_row.items:
            dish_freq[oi.dish_id] = dish_freq.get(oi.dish_id, 0) + 1
            dish_qty.setdefault(oi.dish_id, int(oi.quantity))

    top_dish_ids = [
        did
        for did, _ in sorted(dish_freq.items(), key=lambda kv: (-kv[1], kv[0]))[:3]
    ]

    is_open_for_order = True
    closed_reason: dict[str, Any] | None = None
    try:
        ensure_restaurant_open(rest)
    except CommerceError as exc:
        is_open_for_order = False
        closed_reason = exc.to_dict()

    items_safe: list[dict[str, Any]] = []
    items_blocked: list[dict[str, Any]] = []
    estimated_total = 0
    max_prep = 0

    for did in top_dish_ids:
        dish = session.get(Dish, did)
        qty = dish_qty[did]
        if dish is None:
            items_blocked.append(
                {
                    "dish_id": did,
                    "name": did,
                    "quantity": qty,
                    "reason": {
                        "code": "DISH_NOT_FOUND",
                        "message": "This dish is no longer on the menu.",
                    },
                }
            )
            continue

        proj = project_dish_for_agent(dish)
        try:
            evaluate_dish_safety(
                dish,
                effective_diet=eff_diet,
                excluded_allergens=eff_allergens,
                db_session=session,
                user_id=user.id,
                tool_name=tool_name,
            )
        except GuardrailError as exc:
            items_blocked.append(
                {
                    "dish_id": dish.id,
                    "name": proj["name"],
                    "quantity": qty,
                    "unit_price": int(dish.price),
                    "reason": exc.to_dict(),
                }
            )
            continue

        line_total = int(dish.price) * qty
        estimated_total += line_total
        max_prep = max(max_prep, int(dish.prep_minutes))
        items_safe.append(
            {
                "dish_id": dish.id,
                "name": proj["name"],
                "quantity": qty,
                "unit_price": int(dish.price),
                "line_total": line_total,
                "veg_type": dish.veg_type,
                "jain_friendly": dish.jain_friendly,
                "spice_level": dish.spice_level,
            }
        )

    eta_minutes = (
        estimate_eta_minutes(max_prep, rest.lat, rest.lng, profile.lat, profile.lng)
        if items_safe
        else None
    )
    return {
        "found": True,
        "restaurant": project_restaurant_for_agent(
            rest,
            eta_minutes=eta_minutes,
            currently_open_by_hours=is_open_by_hours(rest.open_hours),
        ),
        "order_count": len(chosen_orders),
        "last_ordered_at": _ensure_utc(latest_order.created_at).isoformat(),
        "effective_diet": eff_diet,
        "excluded_allergens": eff_allergens,
        "is_open_for_order": is_open_for_order,
        "closed_reason": closed_reason,
        "items_safe": items_safe,
        "items_blocked": items_blocked,
        "estimated_total": estimated_total,
        "can_reorder": is_open_for_order and len(items_safe) > 0,
    }
