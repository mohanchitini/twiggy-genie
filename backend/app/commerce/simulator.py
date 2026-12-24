"""Restart-safe, DB-timestamp driven order lifecycle simulator."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings
from app.db import utcnow
from app.models import Event, Order, OrderStatusHistory, new_id

logger = logging.getLogger(__name__)

ORDER_PIPELINE = (
    "PLACED",
    "ACCEPTED",
    "PREPARING",
    "OUT_FOR_DELIVERY",
    "DELIVERED",
)
CANCELLABLE_STATUSES = frozenset({"PLACED", "ACCEPTED"})
TERMINAL_STATUSES = frozenset({"DELIVERED", "CANCELLED"})


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def next_status(current: str) -> str | None:
    if current in TERMINAL_STATUSES:
        return None
    try:
        idx = ORDER_PIPELINE.index(current)
    except ValueError:
        return None
    if idx + 1 >= len(ORDER_PIPELINE):
        return None
    return ORDER_PIPELINE[idx + 1]


def advance_order_if_due(
    session: Session,
    order: Order,
    *,
    now: datetime | None = None,
    step_seconds: int | None = None,
) -> bool:
    """Advance an order through all elapsed DB-timestamp steps; returns True if changed."""
    if order.status in TERMINAL_STATUSES or order.next_transition_at is None:
        return False
    ref = _ensure_utc(now) or utcnow()
    step = max(
        1,
        step_seconds if step_seconds is not None else get_settings().simulator_step_seconds,
    )
    changed = False

    while order.status not in TERMINAL_STATUSES and order.next_transition_at is not None:
        due_at = _ensure_utc(order.next_transition_at)
        if due_at is None or due_at > ref:
            break
        nxt = next_status(order.status)
        if nxt is None:
            order.next_transition_at = None
            break

        order.status = nxt
        order.updated_at = ref
        if nxt == "DELIVERED":
            order.next_transition_at = None
        else:
            order.next_transition_at = due_at + timedelta(seconds=step)

        session.add(
            OrderStatusHistory(
                id=new_id("osh"),
                order_id=order.id,
                status=nxt,
                note="Auto-advanced by order simulator",
                changed_at=due_at,
            )
        )
        session.add(
            Event(
                event_type="order.status_changed",
                user_id=order.user_id,
                order_id=order.id,
                status=nxt,
                payload={"order_id": order.id, "status": nxt},
                created_at=due_at,
            )
        )
        changed = True

    if changed:
        session.add(order)
        session.commit()
        session.refresh(order)
    return changed


def tick_due_orders(
    session: Session,
    *,
    now: datetime | None = None,
    step_seconds: int | None = None,
) -> int:
    """Advance all orders whose next_transition_at timestamp has elapsed."""
    ref = _ensure_utc(now) or utcnow()
    due_orders = list(
        session.scalars(
            select(Order).where(
                Order.next_transition_at.is_not(None),
                Order.next_transition_at <= ref,
                Order.status.notin_(list(TERMINAL_STATUSES)),
            )
        )
    )
    advanced = 0
    for order in due_orders:
        if advance_order_if_due(session, order, now=ref, step_seconds=step_seconds):
            advanced += 1
    return advanced


class SimulatorController:
    """Mutable runtime controller for the background order-status simulator."""

    def __init__(self, step_seconds: int | None = None) -> None:
        self.paused: bool = False
        self.step_seconds: int = (
            step_seconds if step_seconds is not None else get_settings().simulator_step_seconds
        )

    def configure(
        self, *, paused: bool | None = None, step_seconds: int | None = None
    ) -> dict[str, int | bool]:
        if paused is not None:
            self.paused = paused
        if step_seconds is not None:
            self.step_seconds = max(1, int(step_seconds))
        return {"paused": self.paused, "step_seconds": self.step_seconds}

    def status(self) -> dict[str, int | bool]:
        return {"paused": self.paused, "step_seconds": self.step_seconds}

    async def run_loop(self, session_factory: sessionmaker[Session]) -> None:
        while True:
            try:
                if not self.paused:
                    with session_factory() as session:
                        tick_due_orders(session, step_seconds=self.step_seconds)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Order simulator tick failed")
            sleep_for = max(5, min(30, self.step_seconds))
            await asyncio.sleep(sleep_for)


simulator_controller = SimulatorController()
