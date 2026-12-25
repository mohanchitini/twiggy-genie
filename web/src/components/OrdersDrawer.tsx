"use client";

import { History, X } from "lucide-react";
import type { Order } from "@/lib/types";
import OrderTimeline from "./OrderTimeline";

interface OrdersDrawerProps {
  orders: Order[];
  cancellingId: string | null;
  onCancel: (orderId: string) => void;
  onClose: () => void;
}

export default function OrdersDrawer({
  orders,
  cancellingId,
  onCancel,
  onClose,
}: OrdersDrawerProps) {
  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-black/40 backdrop-blur-xs">
      <div className="flex h-full w-full max-w-md flex-col bg-[var(--bg)] shadow-2xl">
        <div className="flex items-center justify-between border-b border-[var(--border)] bg-[var(--surface)] px-5 py-4">
          <div className="flex items-center gap-2.5">
            <History className="h-5 w-5 text-[var(--accent)]" />
            <h2 className="text-base font-bold">Order History</h2>
            <span className="rounded-full bg-[var(--surface-muted)] px-2 py-0.5 text-xs font-semibold text-[var(--ink-muted)]">
              {orders.length}
            </span>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-xl p-2 text-[var(--ink-muted)] hover:bg-[var(--surface-muted)]"
            aria-label="Close order history"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto p-4 space-y-3">
          {orders.length === 0 ? (
            <div className="rounded-2xl border border-dashed border-[var(--border)] bg-[var(--surface)] p-8 text-center text-sm text-[var(--ink-muted)]">
              No orders yet. Start a chat with Genie to place your first order!
            </div>
          ) : (
            orders.map((order) => (
              <OrderTimeline
                key={order.order_id}
                order={order}
                cancelling={cancellingId === order.order_id}
                onCancel={onCancel}
              />
            ))
          )}
        </div>
      </div>
    </div>
  );
}
