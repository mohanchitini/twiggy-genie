"use client";

import {
  CheckCircle2,
  ChefHat,
  Clock,
  PackageCheck,
  Truck,
  XCircle,
} from "lucide-react";
import type { Order } from "@/lib/types";

const STEPS = [
  { key: "PLACED", label: "Placed", icon: Clock },
  { key: "ACCEPTED", label: "Accepted", icon: CheckCircle2 },
  { key: "PREPARING", label: "Preparing", icon: ChefHat },
  { key: "OUT_FOR_DELIVERY", label: "On the way", icon: Truck },
  { key: "DELIVERED", label: "Delivered", icon: PackageCheck },
] as const;

interface OrderTimelineProps {
  order: Order;
  cancelling?: boolean;
  onCancel?: (orderId: string) => void;
}

export default function OrderTimeline({
  order,
  cancelling = false,
  onCancel,
}: OrderTimelineProps) {
  const isCancelled = order.status === "CANCELLED";
  const currentIndex = STEPS.findIndex((s) => s.key === order.status);

  return (
    <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-4 space-y-4">
      <div className="flex items-start justify-between gap-2">
        <div>
          <div className="flex items-center gap-2">
            <span className="text-sm font-bold">{order.restaurant.name}</span>
            <span
              className={`rounded-full px-2.5 py-0.5 text-[10px] font-bold uppercase tracking-wider ${
                isCancelled
                  ? "bg-[var(--danger-bg)] text-[var(--danger)]"
                  : order.status === "DELIVERED"
                    ? "bg-[var(--safe-bg)] text-[var(--safe)]"
                    : "bg-[#FFF1E6] text-[var(--accent)]"
              }`}
            >
              {order.status.replaceAll("_", " ")}
            </span>
          </div>
          <div className="font-mono-code mt-0.5 text-[11px] text-[var(--ink-muted)]">
            {order.order_id}
          </div>
        </div>
        <div className="text-right">
          <div className="text-sm font-extrabold">₹{order.total}</div>
          <div className="text-[11px] text-[var(--ink-muted)]">
            ETA ~{order.eta_minutes}m
          </div>
        </div>
      </div>

      {/* Stepper */}
      {isCancelled ? (
        <div className="flex items-center gap-2 rounded-xl border border-[#FECACA] bg-[var(--danger-bg)] px-3 py-2.5 text-xs font-semibold text-[var(--danger)]">
          <XCircle className="h-4 w-4 shrink-0" />
          Order cancelled
        </div>
      ) : (
        <div className="space-y-2.5">
          {STEPS.map((step, idx) => {
            const Icon = step.icon;
            const done = idx <= currentIndex;
            const active = idx === currentIndex;
            const historyEntry = order.status_history.find(
              (h) => h.status === step.key,
            );
            return (
              <div key={step.key} className="flex items-center gap-3">
                <div
                  className={`flex h-7 w-7 shrink-0 items-center justify-center rounded-full border transition ${
                    active
                      ? "border-[var(--accent)] bg-[var(--accent)] text-white shadow-sm"
                      : done
                        ? "border-[var(--safe)] bg-[var(--safe-bg)] text-[var(--safe)]"
                        : "border-[var(--border)] bg-[var(--bg)] text-[var(--ink-muted)]/60"
                  }`}
                >
                  <Icon className="h-3.5 w-3.5" />
                </div>
                <div className="flex-1 min-w-0">
                  <div
                    className={`text-xs font-semibold ${
                      done ? "text-[var(--ink)]" : "text-[var(--ink-muted)]"
                    }`}
                  >
                    {step.label}
                  </div>
                </div>
                {historyEntry && (
                  <span className="font-mono-code text-[10px] text-[var(--ink-muted)]">
                    {new Date(historyEntry.changed_at).toLocaleTimeString([], {
                      hour: "2-digit",
                      minute: "2-digit",
                      second: "2-digit",
                    })}
                  </span>
                )}
              </div>
            );
          })}
        </div>
      )}

      {/* Items */}
      <div className="border-t border-[var(--border)] pt-3 space-y-1">
        {order.items.map((item) => (
          <div
            key={item.dish_id}
            className="flex justify-between text-xs text-[var(--ink-muted)]"
          >
            <span>
              {item.quantity}x {item.dish_name}{" "}
              <span className="font-mono-code text-[10px]">({item.dish_id})</span>
            </span>
            <span className="font-medium text-[var(--ink)]">
              ₹{item.line_total}
            </span>
          </div>
        ))}
      </div>

      {order.can_cancel && onCancel && (
        <button
          type="button"
          disabled={cancelling}
          onClick={() => onCancel(order.order_id)}
          className="w-full rounded-xl border border-[#FECACA] bg-[var(--danger-bg)] px-3 py-2 text-xs font-bold text-[var(--danger)] hover:bg-[#FEE2E2] disabled:opacity-50"
        >
          {cancelling ? "Cancelling..." : "Cancel order"}
        </button>
      )}
    </div>
  );
}
