"""Read-only aggregate metrics for the /ops monitoring dashboard.

The public demo view exposes AGGREGATES ONLY — zero PII, zero user/session/order
IDs, zero tokens, zero emails/addresses, and zero raw tool payloads.
"""

from __future__ import annotations

import math
from collections import Counter
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.commerce.simulator import simulator_controller
from app.db import utcnow
from app.models import ORDER_STATUS_VALUES, Event, Order


def _percentile(sorted_values: list[int], pct: float) -> int:
    if not sorted_values:
        return 0
    idx = min(len(sorted_values) - 1, max(0, math.ceil(pct * len(sorted_values)) - 1))
    return int(sorted_values[idx])


def build_ops_summary(session: Session, *, include_recent_events: bool = False) -> dict[str, Any]:
    """Compute live read-only operational aggregates from Postgres tables."""
    # Orders by status
    order_rows = session.execute(
        select(Order.status, func.count()).group_by(Order.status)
    ).all()
    orders_by_status = {status: 0 for status in ORDER_STATUS_VALUES}
    total_orders = 0
    for status, cnt in order_rows:
        orders_by_status[str(status)] = int(cnt)
        total_orders += int(cnt)

    # Tool calls metrics
    tool_events = session.execute(
        select(Event.tool_name, Event.status, Event.latency_ms).where(
            Event.event_type == "tool.called"
        )
    ).all()
    tool_total = len(tool_events)
    tool_errors = 0
    latencies: list[int] = []
    by_tool: Counter[str] = Counter()
    for tool_name, status, latency_ms in tool_events:
        if tool_name:
            by_tool[str(tool_name)] += 1
        if status != "ok":
            tool_errors += 1
        if isinstance(latency_ms, (int, float)):
            latencies.append(int(latency_ms))
    latencies.sort()
    error_rate_pct = round((tool_errors / tool_total) * 100, 1) if tool_total else 0.0

    # Guardrail blocks by code
    gb_rows = session.execute(
        select(Event.error_code, func.count())
        .where(Event.event_type == "guardrail.blocked")
        .group_by(Event.error_code)
    ).all()
    gb_by_code: dict[str, int] = {}
    gb_total = 0
    for code, cnt in gb_rows:
        key = str(code or "UNKNOWN")
        gb_by_code[key] = int(cnt)
        gb_total += int(cnt)

    # LLM usage & cost
    llm_rows = list(
        session.scalars(select(Event.payload).where(Event.event_type == "llm.usage"))
    )
    prompt_tokens = 0
    completion_tokens = 0
    cost_usd = 0.0
    by_provider: Counter[str] = Counter()
    for payload in llm_rows:
        if not isinstance(payload, dict):
            continue
        prompt_tokens += int(payload.get("prompt_tokens", 0) or 0)
        completion_tokens += int(payload.get("completion_tokens", 0) or 0)
        cost_usd += float(payload.get("estimated_cost_usd", 0.0) or 0.0)
        provider = str(payload.get("provider") or "unknown")
        by_provider[provider] += 1

    summary: dict[str, Any] = {
        "mode": "admin" if include_recent_events else "demo",
        "generated_at": utcnow().isoformat(),
        "total_orders": total_orders,
        "orders_by_status": orders_by_status,
        "tool_calls": {
            "total": tool_total,
            "ok": tool_total - tool_errors,
            "errors": tool_errors,
            "error_rate_pct": error_rate_pct,
            "latency_p50_ms": _percentile(latencies, 0.50),
            "latency_p95_ms": _percentile(latencies, 0.95),
            "by_tool": dict(by_tool.most_common()),
        },
        "guardrail_blocks": {
            "total": gb_total,
            "by_code": dict(sorted(gb_by_code.items(), key=lambda kv: -kv[1])),
        },
        "llm": {
            "calls": len(llm_rows),
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "estimated_cost_usd": round(cost_usd, 6),
            "by_provider": dict(by_provider),
        },
        "simulator": simulator_controller.status(),
    }

    if include_recent_events:
        # Admin view: recent operational feed (still excludes bearer tokens/secrets).
        recent = list(
            session.scalars(
                select(Event)
                .where(
                    Event.event_type.in_(
                        ["tool.called", "guardrail.blocked", "order.placed", "order.cancelled"]
                    )
                )
                .order_by(Event.created_at.desc())
                .limit(30)
            )
        )
        summary["recent_events"] = [
            {
                "id": ev.id,
                "event_type": ev.event_type,
                "tool_name": ev.tool_name,
                "status": ev.status,
                "error_code": ev.error_code,
                "latency_ms": ev.latency_ms,
                "created_at": ev.created_at.isoformat(),
            }
            for ev in recent
        ]

    return summary
