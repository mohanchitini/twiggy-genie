"use client";

import { use, useCallback, useEffect, useState } from "react";
import Link from "next/link";
import {
  ArrowLeft,
  CheckCircle2,
  Plus,
  RefreshCw,
  ShieldAlert,
  Trash2,
  Users,
} from "lucide-react";
import { API_BASE_URL } from "@/lib/api";

const DIET_OPTIONS = ["veg", "jain", "eggetarian", "nonveg"] as const;
const ALLERGEN_OPTIONS = [
  "dairy",
  "gluten",
  "soy",
  "peanut",
  "tree_nut",
  "egg",
  "shellfish",
] as const;

interface GroupMember {
  member_id: string;
  display_name: string;
  diet: string;
  allergens: string[];
  is_host: boolean;
}

interface GroupItem {
  dish_id: string;
  name: string;
  unit_price: number;
  quantity: number;
  line_total: number;
  member_id: string;
  added_by: string;
}

interface GroupRestaurant {
  id: string;
  name: string;
  city: string;
  cuisine: string;
  rating: number;
  is_open: boolean;
}

interface GroupView {
  group_id: string;
  status: string;
  restaurant: GroupRestaurant | null;
  expires_at: string;
  order_id: string | null;
  members: GroupMember[];
  items: GroupItem[];
  subtotal: number;
  total: number;
}

interface MenuDish {
  id: string;
  restaurant_id: string;
  name: string;
  veg_type: string;
  jain_friendly: boolean;
  spice_level: number;
  allergens: string[] | null;
  price: number;
  prep_minutes: number;
  rating: number;
}

interface ShareMenuResp {
  group_id: string;
  restaurant: GroupRestaurant | null;
  restaurants: GroupRestaurant[];
  dishes: MenuDish[];
}

interface StoredGuestSession {
  member_id: string;
  guest_token: string;
  display_name: string;
  diet: string;
  allergens: string[];
}

function readDetailError(data: unknown, fallback: string): string {
  if (data && typeof data === "object" && "detail" in data) {
    const detail = (data as { detail?: unknown }).detail;
    if (detail && typeof detail === "object") {
      const d = detail as { code?: string; message?: string };
      return `${d.code ? `[${d.code}] ` : ""}${d.message || fallback}`;
    }
    if (typeof detail === "string") return detail;
  }
  return fallback;
}

export default function GroupGuestPage({
  params,
}: {
  params: Promise<{ token: string }>;
}) {
  const { token } = use(params);
  const storageKey = `twiggy_group_guest_${token.slice(0, 16)}`;

  const [group, setGroup] = useState<GroupView | null>(null);
  const [menu, setMenu] = useState<ShareMenuResp | null>(null);
  const [selectedRestId, setSelectedRestId] = useState<string>("");
  const [guest, setGuest] = useState<StoredGuestSession | null>(null);

  const [displayName, setDisplayName] = useState("");
  const [diet, setDiet] = useState<(typeof DIET_OPTIONS)[number]>("veg");
  const [allergens, setAllergens] = useState<string[]>([]);
  const [customAllergen, setCustomAllergen] = useState("");

  const [loading, setLoading] = useState(true);
  const [joining, setJoining] = useState(false);
  const [busyDishId, setBusyDishId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    try {
      const saved = localStorage.getItem(storageKey);
      if (saved) setGuest(JSON.parse(saved) as StoredGuestSession);
    } catch {
      // Ignore invalid storage entry.
    }
  }, [storageKey]);

  const loadGroupAndMenu = useCallback(
    async (restOverride?: string) => {
      setLoading(true);
      try {
        const gResp = await fetch(`${API_BASE_URL}/api/groups/share/${token}`, {
          cache: "no-store",
        });
        const gData = await gResp.json();
        if (!gResp.ok) {
          setGroup(null);
          setMenu(null);
          setError(readDetailError(gData, "This group link is invalid or expired."));
          return;
        }
        const gv = gData as GroupView;
        setGroup(gv);

        const qRest = gv.restaurant?.id || restOverride || "";
        const mUrl = qRest
          ? `${API_BASE_URL}/api/groups/share/${token}/menu?restaurant_id=${encodeURIComponent(qRest)}`
          : `${API_BASE_URL}/api/groups/share/${token}/menu`;
        const mResp = await fetch(mUrl, { cache: "no-store" });
        if (mResp.ok) {
          const mData = (await mResp.json()) as ShareMenuResp;
          setMenu(mData);
          if (mData.restaurant?.id) setSelectedRestId(mData.restaurant.id);
        }
      } catch {
        setError("Network error while loading group order.");
      } finally {
        setLoading(false);
      }
    },
    [token],
  );

  useEffect(() => {
    void loadGroupAndMenu();
  }, [loadGroupAndMenu]);

  const toggleAllergen = (a: string) => {
    setAllergens((prev) =>
      prev.includes(a) ? prev.filter((x) => x !== a) : [...prev, a],
    );
  };

  const handleJoin = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setNotice(null);
    const mergedAllergens = [...allergens];
    const extra = customAllergen
      .split(",")
      .map((s) => s.trim().toLowerCase())
      .filter(Boolean);
    for (const item of extra) {
      if (!mergedAllergens.includes(item)) mergedAllergens.push(item);
    }

    setJoining(true);
    try {
      const resp = await fetch(
        `${API_BASE_URL}/api/groups/share/${token}/join`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            display_name: displayName.trim(),
            diet,
            allergens: mergedAllergens,
          }),
        },
      );
      const data = await resp.json();
      if (!resp.ok) {
        setError(readDetailError(data, "Could not join group order."));
        return;
      }
      const sess: StoredGuestSession = {
        member_id: data.member_id,
        guest_token: data.guest_token,
        display_name: data.display_name,
        diet: data.diet,
        allergens: data.allergens,
      };
      setGuest(sess);
      localStorage.setItem(storageKey, JSON.stringify(sess));
      setGroup(data.group as GroupView);
      setNotice(
        `Joined as ${sess.display_name} (${sess.diet}${
          sess.allergens.length > 0 ? `, no ${sess.allergens.join(", ")}` : ""
        }).`,
      );
    } catch {
      setError("Network error while joining group order.");
    } finally {
      setJoining(false);
    }
  };

  const handleSetQty = async (dishId: string, quantity: number) => {
    if (!group || !guest) return;
    setError(null);
    setNotice(null);
    setBusyDishId(dishId);
    try {
      const resp = await fetch(
        `${API_BASE_URL}/api/groups/${group.group_id}/items`,
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            Authorization: `Bearer ${guest.guest_token}`,
          },
          body: JSON.stringify({ dish_id: dishId, quantity }),
        },
      );
      const data = await resp.json();
      if (!resp.ok) {
        setError(readDetailError(data, "Item blocked by safety checks."));
        return;
      }
      setGroup(data as GroupView);
      setNotice(
        quantity === 0 ? `Removed ${dishId}.` : `Updated ${dishId} (qty ${quantity}).`,
      );
      if (quantity === 0 && !(data as GroupView).restaurant) {
        void loadGroupAndMenu();
      }
    } catch {
      setError("Network error while updating item.");
    } finally {
      setBusyDishId(null);
    }
  };

  return (
    <div className="min-h-screen bg-[var(--bg)] text-[var(--ink)] p-4 sm:p-8">
      <div className="mx-auto max-w-5xl space-y-6">
        <header className="flex flex-wrap items-center justify-between gap-3 rounded-3xl border border-[var(--border)] bg-[var(--surface)] px-5 py-4">
          <div className="flex items-center gap-3">
            <Link
              href="/"
              className="rounded-xl border border-[var(--border)] p-2 hover:bg-[var(--surface-muted)]"
              aria-label="Home"
            >
              <ArrowLeft className="h-4 w-4" />
            </Link>
            <div>
              <div className="flex items-center gap-2">
                <Users className="h-5 w-5 text-[var(--accent)]" />
                <h1 className="text-lg font-extrabold tracking-tight">
                  Join Group Order
                </h1>
              </div>
              <p className="text-xs text-[var(--ink-muted)]">
                Enter your diet &amp; allergens · every dish you add is checked
                against your profile · only the host can place the order
              </p>
            </div>
          </div>

          <button
            type="button"
            onClick={() => void loadGroupAndMenu(selectedRestId)}
            disabled={loading}
            className="inline-flex items-center gap-1.5 rounded-xl border border-[var(--border)] px-3 py-2 text-xs font-semibold hover:bg-[var(--surface-muted)]"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
            Refresh
          </button>
        </header>

        {error && (
          <div className="flex items-center gap-2 rounded-2xl border border-[#FECACA] bg-[var(--danger-bg)] px-4 py-3 text-xs font-medium text-[var(--danger)]">
            <ShieldAlert className="h-4 w-4 shrink-0" />
            <span>{error}</span>
          </div>
        )}

        {notice && (
          <div className="flex items-center gap-2 rounded-2xl border border-[#BBF7D0] bg-[var(--safe-bg)] px-4 py-3 text-xs font-medium text-[var(--safe)]">
            <CheckCircle2 className="h-4 w-4 shrink-0" />
            <span>{notice}</span>
          </div>
        )}

        {loading && !group ? (
          <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-8 text-center text-sm text-[var(--ink-muted)]">
            Loading group order…
          </div>
        ) : !group ? (
          <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-8 text-center space-y-3">
            <p className="text-sm font-bold">This share link cannot be opened.</p>
            <p className="text-xs text-[var(--ink-muted)]">
              Ask the host to generate a fresh group order link.
            </p>
          </div>
        ) : (
          <>
            {/* Group status & items */}
            <section className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-5 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="text-xs">
                  <span className="font-mono-code font-bold">{group.group_id}</span>
                  {group.restaurant && (
                    <span className="ml-2 text-[var(--ink-muted)]">
                      · {group.restaurant.name} ({group.restaurant.id})
                    </span>
                  )}
                </div>
                <span className="text-xs text-[var(--ink-muted)]">
                  Expires {new Date(group.expires_at).toLocaleString()}
                </span>
              </div>

              <div className="flex flex-wrap gap-2">
                {group.members.map((m) => (
                  <div
                    key={m.member_id}
                    className="rounded-xl border border-[var(--border)] bg-[var(--bg)] px-3 py-1 text-xs"
                  >
                    <span className="font-bold">{m.display_name}</span>
                    {m.is_host && (
                      <span className="ml-1 text-[10px] font-bold text-[var(--accent)]">
                        (Host)
                      </span>
                    )}
                    <span className="ml-1 text-[var(--ink-muted)]">· {m.diet}</span>
                  </div>
                ))}
              </div>

              <div className="pt-1">
                <h2 className="text-xs font-bold uppercase tracking-wider text-[var(--ink-muted)] mb-2">
                  Current Cart ({group.items.length} items · ₹{group.total})
                </h2>
                {group.items.length === 0 ? (
                  <p className="text-xs text-[var(--ink-muted)]">
                    No items in the group cart yet.
                  </p>
                ) : (
                  <div className="divide-y divide-[var(--border)] rounded-xl border border-[var(--border)] bg-[var(--bg)]">
                    {group.items.map((item) => {
                      const isMine = guest?.member_id === item.member_id;
                      return (
                        <div
                          key={`${item.member_id}-${item.dish_id}`}
                          className="flex flex-wrap items-center justify-between gap-2 px-3 py-2 text-xs"
                        >
                          <div>
                            <span className="font-semibold">{item.name}</span>{" "}
                            <span className="font-mono-code text-[var(--ink-muted)]">
                              ({item.dish_id})
                            </span>{" "}
                            <span className="rounded-full bg-[var(--surface-muted)] px-2 py-0.5 text-[10px] font-semibold">
                              for {item.added_by}
                            </span>
                          </div>
                          <div className="flex items-center gap-2">
                            <span className="font-mono-code">
                              {item.quantity} × ₹{item.unit_price} = ₹
                              {item.line_total}
                            </span>
                            {isMine && (
                              <button
                                type="button"
                                disabled={busyDishId === item.dish_id}
                                onClick={() => void handleSetQty(item.dish_id, 0)}
                                className="rounded-lg p-1 text-[var(--danger)] hover:bg-[var(--danger-bg)]"
                                aria-label="Remove my item"
                              >
                                <Trash2 className="h-3.5 w-3.5" />
                              </button>
                            )}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>
              <p className="text-[11px] text-[var(--ink-muted)]">
                Only the host can preview and place this group order.
              </p>
            </section>

            {/* Join Form (if not joined yet) */}
            {!guest ? (
              <form
                onSubmit={handleJoin}
                className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-5 space-y-4"
              >
                <h2 className="text-sm font-bold">
                  Join with your diet &amp; allergens
                </h2>
                <div className="grid gap-3 sm:grid-cols-2">
                  <div>
                    <label className="block text-[11px] font-semibold text-[var(--ink-muted)] mb-1">
                      Your name
                    </label>
                    <input
                      type="text"
                      required
                      maxLength={80}
                      value={displayName}
                      onChange={(e) => setDisplayName(e.target.value)}
                      placeholder="e.g. Priya"
                      className="w-full rounded-xl border border-[var(--border)] bg-[var(--bg)] px-3 py-2 text-sm"
                    />
                  </div>
                  <div>
                    <label className="block text-[11px] font-semibold text-[var(--ink-muted)] mb-1">
                      Diet
                    </label>
                    <select
                      value={diet}
                      onChange={(e) =>
                        setDiet(e.target.value as (typeof DIET_OPTIONS)[number])
                      }
                      className="w-full rounded-xl border border-[var(--border)] bg-[var(--bg)] px-3 py-2 text-sm"
                    >
                      {DIET_OPTIONS.map((d) => (
                        <option key={d} value={d}>
                          {d}
                        </option>
                      ))}
                    </select>
                  </div>
                </div>

                <div>
                  <span className="block text-[11px] font-semibold text-[var(--ink-muted)] mb-1.5">
                    Allergens to block
                  </span>
                  <div className="flex flex-wrap gap-2">
                    {ALLERGEN_OPTIONS.map((a) => {
                      const active = allergens.includes(a);
                      return (
                        <button
                          key={a}
                          type="button"
                          onClick={() => toggleAllergen(a)}
                          className={`rounded-full border px-3 py-1 text-xs font-semibold transition ${
                            active
                              ? "border-[var(--danger)] bg-[var(--danger-bg)] text-[var(--danger)]"
                              : "border-[var(--border)] bg-[var(--bg)] text-[var(--ink-muted)]"
                          }`}
                        >
                          {a}
                        </button>
                      );
                    })}
                  </div>
                  <input
                    type="text"
                    value={customAllergen}
                    onChange={(e) => setCustomAllergen(e.target.value)}
                    placeholder="Other allergens (comma-separated, e.g. sesame)"
                    className="mt-2 w-full rounded-xl border border-[var(--border)] bg-[var(--bg)] px-3 py-1.5 text-xs"
                  />
                </div>

                <button
                  type="submit"
                  disabled={joining}
                  className="rounded-xl bg-[var(--accent)] px-4 py-2 text-sm font-bold text-white disabled:opacity-60"
                >
                  {joining ? "Joining…" : "Join Group Order"}
                </button>
              </form>
            ) : (
              /* Browse menu & add items checked against guest's own diet & allergens */
              <section className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-5 space-y-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <h2 className="text-sm font-bold">
                      Add dishes as {guest.display_name}
                    </h2>
                    <p className="text-xs text-[var(--ink-muted)]">
                      Checked against: <strong>{guest.diet}</strong>
                      {guest.allergens.length > 0
                        ? ` · blocking ${guest.allergens.join(", ")}`
                        : " · no allergens set"}
                    </p>
                  </div>
                  {!group.restaurant && menu && menu.restaurants.length > 0 && (
                    <select
                      value={selectedRestId}
                      onChange={(e) => {
                        const rid = e.target.value;
                        setSelectedRestId(rid);
                        void loadGroupAndMenu(rid);
                      }}
                      className="rounded-xl border border-[var(--border)] bg-[var(--bg)] px-3 py-1.5 text-xs"
                    >
                      <option value="">Choose a restaurant…</option>
                      {menu.restaurants.map((r) => (
                        <option key={r.id} value={r.id}>
                          {r.name} ({r.cuisine})
                        </option>
                      ))}
                    </select>
                  )}
                </div>

                {menu?.dishes && menu.dishes.length > 0 ? (
                  <div className="grid gap-3 sm:grid-cols-2">
                    {menu.dishes.map((dish) => {
                      const existing = group.items.find(
                        (i) =>
                          i.member_id === guest.member_id &&
                          i.dish_id === dish.id,
                      );
                      const nextQty = (existing?.quantity || 0) + 1;
                      return (
                        <div
                          key={dish.id}
                          className="flex flex-col justify-between gap-2 rounded-xl border border-[var(--border)] bg-[var(--bg)] p-3 text-xs"
                        >
                          <div>
                            <div className="flex items-start justify-between gap-2">
                              <span className="font-bold">{dish.name}</span>
                              <span className="font-mono-code font-bold">
                                ₹{dish.price}
                              </span>
                            </div>
                            <div className="mt-1 flex flex-wrap gap-1.5 text-[10px] text-[var(--ink-muted)]">
                              <span className="font-mono-code">{dish.id}</span>
                              <span>· {dish.veg_type}</span>
                              {dish.jain_friendly && <span>· jain</span>}
                              <span>· spice {dish.spice_level}</span>
                              <span>
                                · allergens:{" "}
                                {dish.allergens === null
                                  ? "unknown"
                                  : dish.allergens.length === 0
                                    ? "none listed"
                                    : dish.allergens.join(", ")}
                              </span>
                            </div>
                          </div>
                          <button
                            type="button"
                            disabled={busyDishId === dish.id}
                            onClick={() => void handleSetQty(dish.id, nextQty)}
                            className="inline-flex w-fit items-center gap-1 rounded-lg bg-[#1C1917] px-3 py-1.5 text-[11px] font-bold text-white disabled:opacity-50"
                          >
                            <Plus className="h-3 w-3" />
                            {existing
                              ? `Add another (${existing.quantity} in cart)`
                              : "Add for me"}
                          </button>
                        </div>
                      );
                    })}
                  </div>
                ) : (
                  <p className="text-xs text-[var(--ink-muted)]">
                    Select a restaurant above to view dishes.
                  </p>
                )}
              </section>
            )}
          </>
        )}
      </div>
    </div>
  );
}
