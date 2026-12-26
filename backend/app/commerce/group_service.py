"""Group ordering service reusing existing guardrails and confirmation logic.

- Share links expire and are stored SHA-256 hashed.
- Each member (guest or host) has their own diet & allergens and opaque bearer token.
- Every item added, previewed, and placed is checked against the member who added it.
- Only the host can preview and place a group order.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.auth.security import generate_bearer_token, hash_token
from app.commerce.errors import CommerceError
from app.commerce.service import _require_profile, _serialize_order
from app.commerce.simulator import simulator_controller
from app.commerce.utils import ensure_restaurant_open, estimate_eta_minutes
from app.config import get_settings
from app.db import utcnow
from app.guardrails.errors import GuardrailError
from app.guardrails.service import (
    effective_allergens,
    evaluate_dish_safety,
    log_guardrail_block,
    normalize_diet,
    project_dish_for_agent,
    project_restaurant_for_agent,
    requires_high_value_confirmation,
    sanitize_untrusted_text,
)
from app.models import (
    DIET_VALUES,
    Confirmation,
    Dish,
    Event,
    GroupCart,
    GroupCartItem,
    GroupMember,
    Order,
    OrderItem,
    OrderStatusHistory,
    Restaurant,
    User,
    new_id,
)


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _ensure_group_open(group: GroupCart, now: datetime | None = None) -> None:
    ref = _ensure_utc(now) if now is not None else utcnow()
    if group.status == "PLACED":
        raise CommerceError(
            status_code=409,
            code="GROUP_ALREADY_PLACED",
            message="This group order has already been placed.",
            suggested_next_step="Create a new group order to add more items.",
        )
    if group.status != "OPEN":
        raise CommerceError(
            status_code=400,
            code="GROUP_CLOSED",
            message="This group order is no longer open.",
            suggested_next_step="Ask the host for a new group order link.",
        )
    if _ensure_utc(group.expires_at) <= ref:
        raise CommerceError(
            status_code=400,
            code="GROUP_EXPIRED",
            message="This group order link has expired.",
            suggested_next_step="Ask the host to create a fresh group order link.",
        )


def _group_cart_hash(
    *,
    host_user_id: str,
    group_id: str,
    restaurant_id: str,
    items: list[dict[str, Any]],
    address_snapshot: dict[str, Any],
    total: int,
) -> str:
    canonical_items = sorted(
        (
            {
                "member_id": str(item["member_id"]),
                "dish_id": str(item["dish_id"]),
                "quantity": int(item["quantity"]),
                "unit_price": int(item["unit_price"]),
            }
            for item in items
        ),
        key=lambda x: (x["member_id"], x["dish_id"]),
    )
    payload = {
        "host_user_id": host_user_id,
        "group_id": group_id,
        "restaurant_id": restaurant_id,
        "items": canonical_items,
        "address": str(address_snapshot.get("address", "")),
        "lat": round(float(address_snapshot.get("lat", 0.0)), 6),
        "lng": round(float(address_snapshot.get("lng", 0.0)), 6),
        "city": str(address_snapshot.get("city", "")),
        "total": int(total),
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def serialize_group(session: Session, group: GroupCart) -> dict[str, Any]:
    rest = session.get(Restaurant, group.restaurant_id) if group.restaurant_id else None
    members = sorted(group.members, key=lambda m: _ensure_utc(m.created_at))
    member_map = {m.id: m for m in members}

    items_out: list[dict[str, Any]] = []
    subtotal = 0
    max_prep = 0
    for ci in sorted(group.items, key=lambda i: (i.member_id, i.dish_id)):
        dish = ci.dish or session.get(Dish, ci.dish_id)
        member = member_map.get(ci.member_id) or session.get(GroupMember, ci.member_id)
        if dish is None or member is None:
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
                "member_id": member.id,
                "added_by": member.display_name,
            }
        )

    is_expired = _ensure_utc(group.expires_at) <= utcnow()
    effective_status = "EXPIRED" if group.status == "OPEN" and is_expired else group.status
    return {
        "group_id": group.id,
        "status": effective_status,
        "restaurant": project_restaurant_for_agent(rest) if rest is not None else None,
        "expires_at": _ensure_utc(group.expires_at).isoformat(),
        "order_id": group.order_id,
        "members": [
            {
                "member_id": m.id,
                "display_name": m.display_name,
                "diet": m.diet,
                "allergens": list(m.allergens or []),
                "is_host": m.is_host,
            }
            for m in members
        ],
        "items": items_out,
        "subtotal": subtotal,
        "total": subtotal,
        "requires_extra_confirmation": requires_high_value_confirmation(
            subtotal, get_settings().high_value_threshold
        ),
    }


def create_group_cart(
    session: Session,
    host_user: User,
    *,
    ttl_minutes: int = 60,
    restaurant_id: str | None = None,
) -> dict[str, Any]:
    """Create a group cart with an expiring hashed share link and host member record."""
    profile = _require_profile(session, host_user)
    if restaurant_id:
        rest = session.get(Restaurant, restaurant_id.strip())
        if rest is None:
            raise CommerceError(
                status_code=404,
                code="RESTAURANT_NOT_FOUND",
                message=f"Restaurant '{restaurant_id}' was not found.",
                suggested_next_step="Pick a valid restaurant ID.",
            )
        ensure_restaurant_open(rest)
        restaurant_id = rest.id

    bounded_ttl = max(1, min(int(ttl_minutes), 1440))
    share_token = generate_bearer_token()
    host_member_token = generate_bearer_token()
    now = utcnow()

    group = GroupCart(
        id=new_id("grp"),
        host_user_id=host_user.id,
        share_token_hash=hash_token(share_token),
        restaurant_id=restaurant_id,
        status="OPEN",
        expires_at=now + timedelta(minutes=bounded_ttl),
        created_at=now,
        updated_at=now,
    )
    session.add(group)
    session.flush()

    host_member = GroupMember(
        id=new_id("gm"),
        group_cart_id=group.id,
        guest_token_hash=hash_token(host_member_token),
        display_name=sanitize_untrusted_text(host_user.name, max_len=80) or "Host",
        diet=profile.diet,
        allergens=effective_allergens(profile.allergens),
        is_host=True,
    )
    session.add(host_member)
    session.commit()
    session.expire(group)

    loaded = session.scalar(
        select(GroupCart)
        .options(
            joinedload(GroupCart.members),
            joinedload(GroupCart.items).joinedload(GroupCartItem.dish),
        )
        .where(GroupCart.id == group.id)
        .execution_options(populate_existing=True)
    )
    assert loaded is not None
    return {
        "group": serialize_group(session, loaded),
        "share_token": share_token,
        "share_path": f"/group/{share_token}",
        "host_member_id": host_member.id,
        "host_member_token": host_member_token,
    }


def list_host_groups(session: Session, host_user: User) -> list[dict[str, Any]]:
    groups = list(
        session.scalars(
            select(GroupCart)
            .options(
                joinedload(GroupCart.members),
                joinedload(GroupCart.items).joinedload(GroupCartItem.dish),
            )
            .where(GroupCart.host_user_id == host_user.id)
            .order_by(GroupCart.created_at.desc())
            .limit(20)
        ).unique()
    )
    return [serialize_group(session, g) for g in groups]


def get_group_by_share_token(session: Session, share_token: str) -> dict[str, Any]:
    digest = hash_token(share_token.strip())
    group = session.scalar(
        select(GroupCart)
        .options(
            joinedload(GroupCart.members),
            joinedload(GroupCart.items).joinedload(GroupCartItem.dish),
        )
        .where(GroupCart.share_token_hash == digest)
    )
    if group is None:
        raise CommerceError(
            status_code=404,
            code="GROUP_NOT_FOUND",
            message="Group order link is invalid.",
            suggested_next_step="Ask the host to share a valid link.",
        )
    _ensure_group_open(group)
    return serialize_group(session, group)


def get_group_share_menu(
    session: Session,
    share_token: str,
    *,
    restaurant_id: str | None = None,
) -> dict[str, Any]:
    """Return sanitized open restaurants/menu scoped to an unexpired share link.

    Never exposes user emails, addresses, tokens, or untrusted raw descriptions.
    """
    digest = hash_token(share_token.strip())
    group = session.scalar(select(GroupCart).where(GroupCart.share_token_hash == digest))
    if group is None:
        raise CommerceError(
            status_code=404,
            code="GROUP_NOT_FOUND",
            message="Group order link is invalid.",
            suggested_next_step="Ask the host to share a valid link.",
        )
    _ensure_group_open(group)

    target_rest_id = group.restaurant_id or (restaurant_id.strip() if restaurant_id else None)
    if not target_rest_id:
        host = session.get(User, group.host_user_id)
        host_city = _require_profile(session, host).city if host is not None else None
        q = select(Restaurant).where(Restaurant.is_open.is_(True))
        if host_city:
            q = q.where(Restaurant.city == host_city)
        rests = list(session.scalars(q.order_by(Restaurant.rating.desc()).limit(25)))
        return {
            "group_id": group.id,
            "restaurant": None,
            "restaurants": [project_restaurant_for_agent(r) for r in rests],
            "dishes": [],
        }

    rest = session.get(Restaurant, target_rest_id)
    if rest is None:
        raise CommerceError(
            status_code=404,
            code="RESTAURANT_NOT_FOUND",
            message=f"Restaurant '{target_rest_id}' was not found.",
            suggested_next_step="Pick a valid restaurant.",
        )
    dishes = list(
        session.scalars(
            select(Dish)
            .where(Dish.restaurant_id == rest.id)
            .order_by(Dish.price.asc(), Dish.id.asc())
        )
    )
    return {
        "group_id": group.id,
        "restaurant": project_restaurant_for_agent(rest),
        "restaurants": [],
        "dishes": [project_dish_for_agent(d) for d in dishes],
    }


def join_group_cart(
    session: Session,
    share_token: str,
    *,
    display_name: str,
    diet: str,
    allergens: list[str] | None = None,
) -> dict[str, Any]:
    """Allow a guest to join via an unexpired share link with their own diet & allergens."""
    digest = hash_token(share_token.strip())
    group = session.scalar(
        select(GroupCart)
        .options(
            joinedload(GroupCart.members),
            joinedload(GroupCart.items).joinedload(GroupCartItem.dish),
        )
        .where(GroupCart.share_token_hash == digest)
    )
    if group is None:
        raise CommerceError(
            status_code=404,
            code="GROUP_NOT_FOUND",
            message="Group order link is invalid.",
            suggested_next_step="Ask the host for a valid group link.",
        )
    _ensure_group_open(group)

    norm_diet = normalize_diet(diet)
    if norm_diet not in DIET_VALUES:
        raise CommerceError(
            status_code=422,
            code="INVALID_DIET",
            message=f"Unsupported diet '{diet}'.",
            suggested_next_step="Choose veg, jain, eggetarian, or nonveg.",
        )
    clean_name = sanitize_untrusted_text(display_name, max_len=80)
    if not clean_name:
        raise CommerceError(
            status_code=422,
            code="INVALID_NAME",
            message="Display name is required.",
            suggested_next_step="Enter your name before joining.",
        )

    guest_token = generate_bearer_token()
    member = GroupMember(
        id=new_id("gm"),
        group_cart_id=group.id,
        guest_token_hash=hash_token(guest_token),
        display_name=clean_name,
        diet=norm_diet,
        allergens=effective_allergens(allergens),
        is_host=False,
    )
    session.add(member)
    session.commit()
    session.expire(group)

    loaded = session.scalar(
        select(GroupCart)
        .options(
            joinedload(GroupCart.members),
            joinedload(GroupCart.items).joinedload(GroupCartItem.dish),
        )
        .where(GroupCart.id == group.id)
        .execution_options(populate_existing=True)
    )
    assert loaded is not None
    return {
        "member_id": member.id,
        "guest_token": guest_token,
        "display_name": member.display_name,
        "diet": member.diet,
        "allergens": list(member.allergens or []),
        "group": serialize_group(session, loaded),
    }


def add_group_item(
    session: Session,
    member_token: str,
    group_id: str,
    dish_id: str,
    quantity: int,
) -> dict[str, Any]:
    """Add/update/remove (qty=0) an item strictly checked against the calling member's profile."""
    if quantity < 0:
        raise CommerceError(
            status_code=400,
            code="INVALID_QUANTITY",
            message="Quantity must be 0 or greater.",
            suggested_next_step="Use quantity=0 to remove an item.",
        )

    digest = hash_token(member_token.strip())
    member = session.scalar(
        select(GroupMember).where(
            GroupMember.guest_token_hash == digest,
            GroupMember.group_cart_id == group_id.strip(),
        )
    )
    if member is None:
        raise CommerceError(
            status_code=401,
            code="INVALID_MEMBER_TOKEN",
            message="Invalid guest/member token for this group order.",
            suggested_next_step="Join the group order using the share link first.",
        )

    group = session.scalar(
        select(GroupCart)
        .options(
            joinedload(GroupCart.members),
            joinedload(GroupCart.items).joinedload(GroupCartItem.dish),
        )
        .where(GroupCart.id == group_id.strip())
    )
    if group is None:
        raise CommerceError(
            status_code=404,
            code="GROUP_NOT_FOUND",
            message="Group order not found.",
            suggested_next_step="Verify the group link.",
        )
    _ensure_group_open(group)

    if quantity == 0:
        existing = next(
            (i for i in group.items if i.member_id == member.id and i.dish_id == dish_id),
            None,
        )
        if existing is not None:
            session.delete(existing)
            session.flush()
            remaining = [
                i for i in group.items if not (i.member_id == member.id and i.dish_id == dish_id)
            ]
            if not remaining:
                group.restaurant_id = None
        group.updated_at = utcnow()
        session.commit()
    else:
        dish = session.get(Dish, dish_id.strip())
        if dish is None:
            raise CommerceError(
                status_code=404,
                code="DISH_NOT_FOUND",
                message=f"Dish '{dish_id}' was not found.",
                suggested_next_step="Pick a valid dish ID.",
            )
        rest = session.get(Restaurant, dish.restaurant_id)
        if rest is None:
            raise CommerceError(
                status_code=404,
                code="RESTAURANT_NOT_FOUND",
                message="Restaurant for this dish was not found.",
                suggested_next_step="Pick another dish.",
            )
        ensure_restaurant_open(rest)

        if group.restaurant_id and group.restaurant_id != dish.restaurant_id:
            raise CommerceError(
                status_code=409,
                code="GROUP_RESTAURANT_CONFLICT",
                message=(
                    f"This group order is for restaurant '{group.restaurant_id}', "
                    f"not '{dish.restaurant_id}'."
                ),
                suggested_next_step="Choose a dish from the group's restaurant.",
            )

        # Enforce strictly the calling member's own diet & allergens!
        try:
            evaluate_dish_safety(
                dish,
                effective_diet=member.diet,
                excluded_allergens=member.allergens,
                db_session=session,
                tool_name="group.add_item",
            )
        except GuardrailError as exc:
            raise CommerceError(
                status_code=400,
                code=exc.code,
                message=f"Blocked for {member.display_name}: {exc.message}",
                suggested_next_step=exc.suggested_next_step,
                details={**exc.details, "member_id": member.id},
            ) from exc

        group.restaurant_id = dish.restaurant_id
        group.updated_at = utcnow()
        existing = next(
            (i for i in group.items if i.member_id == member.id and i.dish_id == dish.id),
            None,
        )
        if existing is not None:
            existing.quantity = int(quantity)
        else:
            session.add(
                GroupCartItem(
                    id=new_id("gci"),
                    group_cart_id=group.id,
                    member_id=member.id,
                    dish_id=dish.id,
                    quantity=int(quantity),
                )
            )
        session.commit()

    session.expire(group)
    refreshed = session.scalar(
        select(GroupCart)
        .options(
            joinedload(GroupCart.members),
            joinedload(GroupCart.items).joinedload(GroupCartItem.dish),
        )
        .where(GroupCart.id == group.id)
        .execution_options(populate_existing=True)
    )
    assert refreshed is not None
    return serialize_group(session, refreshed)


def _validate_group_for_checkout(
    session: Session,
    host_user: User,
    group: GroupCart,
    *,
    tool_name: str,
) -> tuple[Restaurant, list[dict[str, Any]], int, int, dict[str, Any], str]:
    if group.host_user_id != host_user.id:
        raise CommerceError(
            status_code=403,
            code="HOST_ONLY",
            message="Only the group order host can preview or place this order.",
            suggested_next_step="Ask the host to review and place the group order.",
        )
    _ensure_group_open(group)

    items = list(
        session.scalars(
            select(GroupCartItem).where(GroupCartItem.group_cart_id == group.id)
        )
    )
    if not items or not group.restaurant_id:
        raise CommerceError(
            status_code=400,
            code="EMPTY_CART",
            message="This group order has no items yet.",
            suggested_next_step="Add at least one dish before previewing.",
        )

    rest = session.get(Restaurant, group.restaurant_id)
    if rest is None:
        raise CommerceError(
            status_code=404,
            code="RESTAURANT_NOT_FOUND",
            message="Restaurant no longer exists.",
            suggested_next_step="Start a new group order.",
        )
    ensure_restaurant_open(rest)

    profile = _require_profile(session, host_user)
    snapshot_items: list[dict[str, Any]] = []
    subtotal = 0
    max_prep = 0

    for ci in sorted(items, key=lambda i: (i.member_id, i.dish_id)):
        member = session.get(GroupMember, ci.member_id)
        dish = session.get(Dish, ci.dish_id)
        if member is None or dish is None:
            raise CommerceError(
                status_code=404,
                code="ITEM_INVALID",
                message="A group cart item or member no longer exists.",
                suggested_next_step="Remove the invalid item and retry.",
            )
        # Re-check EVERY item against the member who added it!
        try:
            evaluate_dish_safety(
                dish,
                effective_diet=member.diet,
                excluded_allergens=member.allergens,
                db_session=session,
                user_id=host_user.id,
                tool_name=tool_name,
            )
        except GuardrailError as exc:
            raise CommerceError(
                status_code=400,
                code=exc.code,
                message=f"Re-check failed for {member.display_name}: {exc.message}",
                suggested_next_step=exc.suggested_next_step,
                details={**exc.details, "member_id": member.id, "added_by": member.display_name},
            ) from exc

        unit_price = int(dish.price)
        line_total = unit_price * int(ci.quantity)
        subtotal += line_total
        max_prep = max(max_prep, int(dish.prep_minutes))
        snapshot_items.append(
            {
                "member_id": member.id,
                "added_by": member.display_name,
                "dish_id": dish.id,
                "dish_name": f"{project_dish_for_agent(dish)['name']} (for {member.display_name})",
                "unit_price": unit_price,
                "quantity": int(ci.quantity),
                "line_total": line_total,
            }
        )

    address_snapshot = {
        "address": profile.address,
        "city": profile.city,
        "lat": profile.lat,
        "lng": profile.lng,
    }
    eta_minutes = estimate_eta_minutes(max_prep, rest.lat, rest.lng, profile.lat, profile.lng)
    cart_hash = _group_cart_hash(
        host_user_id=host_user.id,
        group_id=group.id,
        restaurant_id=rest.id,
        items=snapshot_items,
        address_snapshot=address_snapshot,
        total=subtotal,
    )
    return rest, snapshot_items, subtotal, eta_minutes, address_snapshot, cart_hash


def preview_group_order(session: Session, host_user: User, group_id: str) -> dict[str, Any]:
    """Host-only preview re-checking every item against the guest who added it."""
    group = session.get(GroupCart, group_id.strip())
    if group is None:
        raise CommerceError(
            status_code=404,
            code="GROUP_NOT_FOUND",
            message="Group order not found.",
            suggested_next_step="Check the group ID.",
        )

    rest, snapshot_items, total, eta_minutes, address_snapshot, cart_hash = (
        _validate_group_for_checkout(session, host_user, group, tool_name="group.preview_order")
    )
    settings = get_settings()
    extra = requires_high_value_confirmation(total, settings.high_value_threshold)
    now = utcnow()
    conf = Confirmation(
        id=new_id("cnf"),
        user_id=host_user.id,
        restaurant_id=rest.id,
        cart_hash=cart_hash,
        address_snapshot=address_snapshot,
        items_snapshot=snapshot_items,
        subtotal=total,
        delivery_fee=0,
        tax=0,
        total=total,
        eta_minutes=eta_minutes,
        requires_extra_confirmation=extra,
        expires_at=now + timedelta(minutes=settings.confirmation_ttl_minutes),
        created_at=now,
    )
    session.add(conf)
    session.commit()
    session.refresh(conf)
    return {
        "group_id": group.id,
        "confirmation_id": conf.id,
        "restaurant": project_restaurant_for_agent(rest, eta_minutes=eta_minutes),
        "items": snapshot_items,
        "subtotal": total,
        "total": total,
        "eta_minutes": eta_minutes,
        "address": address_snapshot,
        "expires_at": _ensure_utc(conf.expires_at).isoformat(),
        "requires_extra_confirmation": extra,
        "high_value_threshold": settings.high_value_threshold,
    }


def place_group_order(
    session: Session,
    host_user: User,
    group_id: str,
    confirmation_id: str | None,
    *,
    confirm_high_value: bool = False,
) -> dict[str, Any]:
    """Host-only transactional placement locking Confirmation and GroupCart rows."""
    if not confirmation_id or not confirmation_id.strip():
        raise CommerceError(
            status_code=400,
            code="CONFIRMATION_MISSING",
            message="confirmation_id is required to place the group order.",
            suggested_next_step="Call preview first and pass its confirmation_id.",
        )

    now = utcnow()
    # Lock rows cleanly WITHOUT joinedload (Postgres FOR UPDATE outer-join rule).
    group = session.scalar(
        select(GroupCart).where(GroupCart.id == group_id.strip()).with_for_update()
    )
    if group is None:
        raise CommerceError(
            status_code=404,
            code="GROUP_NOT_FOUND",
            message="Group order not found.",
            suggested_next_step="Check the group ID.",
        )
    if group.host_user_id != host_user.id:
        session.rollback()
        raise CommerceError(
            status_code=403,
            code="HOST_ONLY",
            message="Only the group order host can place this order.",
            suggested_next_step="Ask the host to place the group order.",
        )

    conf = session.scalar(
        select(Confirmation).where(Confirmation.id == confirmation_id.strip()).with_for_update()
    )
    if conf is None:
        session.rollback()
        raise CommerceError(
            status_code=404,
            code="CONFIRMATION_NOT_FOUND",
            message="Confirmation not found.",
            suggested_next_step="Preview the group order again.",
        )
    if conf.user_id != host_user.id:
        session.rollback()
        raise CommerceError(
            status_code=403,
            code="CONFIRMATION_FORBIDDEN",
            message="This confirmation does not belong to the host.",
            suggested_next_step="Preview the group order as the host.",
        )
    if conf.used_at is not None:
        session.rollback()
        raise CommerceError(
            status_code=409,
            code="CONFIRMATION_USED",
            message="This confirmation has already been used.",
            suggested_next_step="Check your order history.",
        )
    if _ensure_utc(conf.expires_at) <= now:
        session.rollback()
        raise CommerceError(
            status_code=400,
            code="CONFIRMATION_EXPIRED",
            message="This confirmation has expired.",
            suggested_next_step="Preview the group order again.",
        )

    try:
        rest, snapshot_items, total, eta_minutes, address_snapshot, current_hash = (
            _validate_group_for_checkout(session, host_user, group, tool_name="group.place_order")
        )
    except CommerceError:
        session.rollback()
        raise

    if current_hash != conf.cart_hash or conf.restaurant_id != rest.id:
        session.rollback()
        raise CommerceError(
            status_code=409,
            code="CONFIRMATION_STALE",
            message="The group cart or delivery address changed after preview.",
            suggested_next_step="Preview the group order again.",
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
                f"Group order total Rs {total} exceeds Rs {settings.high_value_threshold} "
                "and requires extra confirmation."
            ),
            suggested_next_step="Confirm again with confirm_high_value=true.",
            details={"total": total, "threshold": settings.high_value_threshold},
        )
        log_guardrail_block(session, err, user_id=host_user.id, tool_name="group.place_order")
        raise CommerceError(
            status_code=400,
            code=err.code,
            message=err.message,
            suggested_next_step=err.suggested_next_step,
            details=err.details,
        )

    conf.used_at = now
    order = Order(
        id=new_id("ord"),
        user_id=host_user.id,
        restaurant_id=rest.id,
        confirmation_id=conf.id,
        status="PLACED",
        address_snapshot=address_snapshot,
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

    for item in snapshot_items:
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
            note="Group order placed by host",
            changed_at=now,
        )
    )
    session.add(
        Event(
            event_type="order.placed",
            user_id=host_user.id,
            order_id=order.id,
            tool_name="group.place_order",
            status="PLACED",
            payload={"order_id": order.id, "group_id": group.id, "total": total},
            created_at=now,
        )
    )
    group.status = "PLACED"
    group.order_id = order.id
    group.updated_at = now
    session.commit()

    loaded = session.scalar(
        select(Order)
        .options(joinedload(Order.items), joinedload(Order.status_history))
        .where(Order.id == order.id)
    )
    assert loaded is not None
    return _serialize_order(session, loaded)
