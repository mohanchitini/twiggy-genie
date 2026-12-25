"use client";

import {
  AlertTriangle,
  Clock,
  Minus,
  Plus,
  ShieldCheck,
  ShoppingBag,
  Trash2,
} from "lucide-react";
import type { CartSnapshot, SessionConstraints } from "@/lib/types";

interface CartPanelProps {
  cart: CartSnapshot | null;
  sessionConstraints: SessionConstraints | null;
  busy: boolean;
  onChangeQty: (dishId: string, newQty: number) => void;
  onClearCart: () => void;
  onPreview: () => void;
}

export default function CartPanel({
  cart,
  sessionConstraints,
  busy,
  onChangeQty,
  onClearCart,
  onPreview,
}: CartPanelProps) {
  const items = cart?.items || [];
  const total = cart?.total || 0;
  const diet =
    sessionConstraints?.diet_override || cart?.constraints?.effective_diet;
  const allergens = [
    ...new Set([
      ...(cart?.constraints?.excluded_allergens || []),
      ...(sessionConstraints?.excluded_allergens || []),
    ]),
  ];
  const hardCap =
    sessionConstraints?.max_total ?? cart?.constraints?.max_total ?? null;

  return (
    <div className="space-y-4">
      {/* Active Constraints Banner (persists even when cart is empty!) */}
      {(diet || allergens.length > 0 || hardCap !== null) && (
        <div className="rounded-2xl border border-[#BBF7D0] bg-[var(--safe-bg)] p-3.5">
          <div className="flex items-center gap-1.5 text-[11px] font-bold uppercase tracking-wider text-[var(--safe)] mb-2">
            <ShieldCheck className="h-3.5 w-3.5" />
            Active conversation guardrails
          </div>
          <div className="flex flex-wrap gap-1.5">
            {diet && (
              <span className="rounded-full bg-white px-2.5 py-0.5 text-[11px] font-semibold text-[var(--safe)] border border-[#BBF7D0]">
                Diet: {diet}
              </span>
            )}
            {allergens.map((a) => (
              <span
                key={a}
                className="rounded-full bg-white px-2.5 py-0.5 text-[11px] font-semibold text-[var(--danger)] border border-[#FECACA]"
              >
                No {a.replace("_", " ")}
              </span>
            ))}
            {hardCap !== null && (
              <span className="rounded-full bg-white px-2.5 py-0.5 text-[11px] font-semibold text-[var(--ink)] border border-[var(--border)]">
                Hard cap: ≤ ₹{hardCap}
              </span>
            )}
          </div>
        </div>
      )}

      {items.length === 0 ? (
        <div className="rounded-2xl border border-dashed border-[var(--border)] bg-[var(--bg)] p-6 text-center">
          <ShoppingBag className="mx-auto h-6 w-6 text-[var(--ink-muted)]/70 mb-2" />
          <p className="text-sm font-medium text-[var(--ink)]">
            Your cart is empty
          </p>
          <p className="mt-1 text-xs text-[var(--ink-muted)]">
            Ask Genie for dishes and your live server-priced cart updates here.
          </p>
        </div>
      ) : (
        <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] overflow-hidden">
          {cart?.restaurant && (
            <div className="flex items-start justify-between gap-2 border-b border-[var(--border)] bg-[var(--surface-muted)]/60 px-4 py-3">
              <div>
                <div className="text-sm font-bold">{cart.restaurant.name}</div>
                <div className="text-xs text-[var(--ink-muted)]">
                  {cart.restaurant.cuisine} · {cart.restaurant.id}
                </div>
              </div>
              <button
                type="button"
                onClick={onClearCart}
                disabled={busy}
                className="rounded-lg p-1.5 text-[var(--ink-muted)] hover:bg-white hover:text-[var(--danger)] disabled:opacity-50"
                title="Empty cart"
              >
                <Trash2 className="h-4 w-4" />
              </button>
            </div>
          )}

          <div className="divide-y divide-[var(--border)]">
            {items.map((item) => (
              <div key={item.dish_id} className="px-4 py-3">
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <div className="text-sm font-semibold leading-snug">
                      {item.name}
                    </div>
                    <div className="mt-0.5 flex flex-wrap items-center gap-1.5 text-[11px] text-[var(--ink-muted)]">
                      <span className="font-mono-code">{item.dish_id}</span>
                      <span>·</span>
                      <span>₹{item.unit_price}</span>
                      {item.spice_level > 0 && (
                        <>
                          <span>·</span>
                          <span>Spice {item.spice_level}/5</span>
                        </>
                      )}
                    </div>
                  </div>
                  <div className="text-sm font-bold shrink-0">
                    ₹{item.line_total}
                  </div>
                </div>
                <div className="mt-2.5 flex items-center gap-2">
                  <div className="inline-flex items-center rounded-xl border border-[var(--border)] bg-[var(--bg)]">
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => onChangeQty(item.dish_id, item.quantity - 1)}
                      className="px-2.5 py-1 hover:text-[var(--accent)] disabled:opacity-40"
                      aria-label={`Decrease ${item.name}`}
                    >
                      <Minus className="h-3.5 w-3.5" />
                    </button>
                    <span className="px-2 text-xs font-bold tabular-nums">
                      {item.quantity}
                    </span>
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => onChangeQty(item.dish_id, item.quantity + 1)}
                      className="px-2.5 py-1 hover:text-[var(--accent)] disabled:opacity-40"
                      aria-label={`Increase ${item.name}`}
                    >
                      <Plus className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </div>
              </div>
            ))}
          </div>

          <div className="border-t border-[var(--border)] bg-[var(--bg)]/60 px-4 py-3.5 space-y-2">
            {cart?.warnings?.map((w, idx) => (
              <div
                key={idx}
                className="flex items-start gap-2 rounded-xl border border-[#FDE68A] bg-[var(--warn-bg)] px-3 py-2 text-xs text-[var(--warn)]"
              >
                <AlertTriangle className="h-3.5 w-3.5 shrink-0 mt-0.5" />
                <span>{w.message}</span>
              </div>
            ))}

            {cart?.requires_extra_confirmation && (
              <div className="flex items-start gap-2 rounded-xl border border-[#FECACA] bg-[var(--danger-bg)] px-3 py-2 text-xs text-[var(--danger)]">
                <AlertTriangle className="h-3.5 w-3.5 shrink-0 mt-0.5" />
                <span>
                  High-value order (&gt; ₹2,000) — requires double confirmation.
                </span>
              </div>
            )}

            <div className="flex items-center justify-between text-sm">
              <span className="text-[var(--ink-muted)]">Server total</span>
              <span className="text-base font-extrabold">₹{total}</span>
            </div>
            {cart?.eta_minutes && (
              <div className="flex items-center gap-1.5 text-xs text-[var(--ink-muted)]">
                <Clock className="h-3.5 w-3.5" />
                Estimated arrival: ~{cart.eta_minutes} min
              </div>
            )}
            <button
              type="button"
              disabled={busy}
              onClick={onPreview}
              className="mt-1 w-full rounded-xl bg-[var(--accent)] px-4 py-2.5 text-sm font-bold text-white shadow-sm hover:bg-[var(--accent-hover)] disabled:opacity-60"
            >
              Preview Order
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
