"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import {
  ArrowLeft,
  CheckCircle2,
  Copy,
  Plus,
  RefreshCw,
  ShieldAlert,
  Users,
} from "lucide-react";
import { API_BASE_URL, getStoredToken } from "@/lib/api";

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
  requires_extra_confirmation: boolean;
}

interface GroupPreview {
  group_id: string;
  confirmation_id: string;
  restaurant: GroupRestaurant;
  items: Array<{
    member_id: string;
    added_by: string;
    dish_id: string;
    dish_name: string;
    unit_price: number;
    quantity: number;
    line_total: number;
  }>;
  subtotal: number;
  total: number;
  eta_minutes: number;
  expires_at: string;
  requires_extra_confirmation: boolean;
  high_value_threshold: number;
}

interface CreateGroupResp {
  group: GroupView;
  share_token: string;
  share_path: string;
  host_member_id: string;
  host_member_token: string;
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

export default function GroupHostPage() {
  const [token, setToken] = useState<string | null>(null);
  const [booted, setBooted] = useState(false);

  const [groups, setGroups] = useState<GroupView[]>([]);
  const [restaurants, setRestaurants] = useState<GroupRestaurant[]>([]);
  const [ttlMinutes, setTtlMinutes] = useState(60);
  const [restaurantId, setRestaurantId] = useState("");
  const [creating, setCreating] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const [shareTokens, setShareTokens] = useState<Record<string, string>>({});
  const [hostMemberTokens, setHostMemberTokens] = useState<Record<string, string>>(
    {},
  );
  const [hostDishInputs, setHostDishInputs] = useState<Record<string, string>>({});
  const [previews, setPreviews] = useState<Record<string, GroupPreview>>({});
  const [highValueAck, setHighValueAck] = useState<Record<string, boolean>>({});
  const [busyGroupId, setBusyGroupId] = useState<string | null>(null);

  useEffect(() => {
    setToken(getStoredToken());
    try {
      const savedShares = localStorage.getItem("twiggy_group_shares");
      if (savedShares) setShareTokens(JSON.parse(savedShares));
      localStorage.removeItem("twiggy_group_host_tokens");
      const savedMem = sessionStorage.getItem("twiggy_group_host_tokens");
      if (savedMem) setHostMemberTokens(JSON.parse(savedMem));
    } catch {
      // Ignore corrupt storage entries.
    }
    setBooted(true);
  }, []);

  const loadGroups = useCallback(async (authToken: string) => {
    setLoading(true);
    try {
      const resp = await fetch(`${API_BASE_URL}/api/groups`, {
        headers: { Authorization: `Bearer ${authToken}` },
        cache: "no-store",
      });
      const data = await resp.json();
      if (!resp.ok) {
        setError(readDetailError(data, "Could not load group orders."));
        return;
      }
      setGroups(data as GroupView[]);
    } catch {
      setError("Network error while loading group orders.");
    } finally {
      setLoading(false);
    }
  }, []);

  const loadRestaurants = useCallback(async (authToken: string) => {
    try {
      const resp = await fetch(`${API_BASE_URL}/api/restaurants?limit=50`, {
        headers: { Authorization: `Bearer ${authToken}` },
        cache: "no-store",
      });
      if (!resp.ok) return;
      const data = (await resp.json()) as { restaurants?: GroupRestaurant[] };
      if (Array.isArray(data.restaurants)) {
        setRestaurants(data.restaurants);
      }
    } catch {
      // Keep the empty option so group creation still works if loading fails.
    }
  }, []);

  useEffect(() => {
    if (token) {
      void loadGroups(token);
      void loadRestaurants(token);
    }
  }, [token, loadGroups, loadRestaurants]);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!token) return;
    setError(null);
    setNotice(null);
    setCreating(true);
    try {
      const body: { ttl_minutes: number; restaurant_id?: string } = {
        ttl_minutes: ttlMinutes,
      };
      if (restaurantId.trim()) body.restaurant_id = restaurantId.trim();
      const resp = await fetch(`${API_BASE_URL}/api/groups`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify(body),
      });
      const data = await resp.json();
      if (!resp.ok) {
        setError(readDetailError(data, "Could not create group order."));
        return;
      }
      const created = data as CreateGroupResp;
      const gid = created.group.group_id;
      const nextShares = { ...shareTokens, [gid]: created.share_token };
      const nextMem = { ...hostMemberTokens, [gid]: created.host_member_token };
      setShareTokens(nextShares);
      setHostMemberTokens(nextMem);
      localStorage.setItem("twiggy_group_shares", JSON.stringify(nextShares));
      try {
        localStorage.removeItem("twiggy_group_host_tokens");
        sessionStorage.setItem("twiggy_group_host_tokens", JSON.stringify(nextMem));
      } catch {
        // Ignore storage errors.
      }
      setRestaurantId("");
      setNotice("Group order created. Copy the share link below for your guests.");
      await loadGroups(token);
    } catch {
      setError("Network error while creating group order.");
    } finally {
      setCreating(false);
    }
  };

  const handleCopyLink = async (shareToken: string) => {
    const url = `${window.location.origin}/group/${shareToken}`;
    try {
      await navigator.clipboard.writeText(url);
      setNotice(`Copied share link: ${url}`);
    } catch {
      setNotice(`Share link: ${url}`);
    }
  };

  const handleHostAddDish = async (groupId: string) => {
    const memTok = hostMemberTokens[groupId];
    const dishId = (hostDishInputs[groupId] || "").trim().toUpperCase();
    if (!memTok || !dishId) return;
    setError(null);
    setNotice(null);
    setBusyGroupId(groupId);
    try {
      const resp = await fetch(`${API_BASE_URL}/api/groups/${groupId}/items`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${memTok}`,
        },
        body: JSON.stringify({ dish_id: dishId, quantity: 1 }),
      });
      const data = await resp.json();
      if (!resp.ok) {
        setError(readDetailError(data, "Could not add dish."));
        return;
      }
      setHostDishInputs((prev) => ({ ...prev, [groupId]: "" }));
      setPreviews((prev) => {
        const next = { ...prev };
        delete next[groupId];
        return next;
      });
      setNotice(`Added ${dishId} to the group cart.`);
      if (token) await loadGroups(token);
    } catch {
      setError("Network error while adding dish.");
    } finally {
      setBusyGroupId(null);
    }
  };

  const handlePreview = async (groupId: string) => {
    if (!token) return;
    setError(null);
    setNotice(null);
    setBusyGroupId(groupId);
    try {
      const resp = await fetch(`${API_BASE_URL}/api/groups/${groupId}/preview`, {
        method: "POST",
        headers: { Authorization: `Bearer ${token}` },
      });
      const data = await resp.json();
      if (!resp.ok) {
        setError(readDetailError(data, "Preview failed."));
        return;
      }
      setPreviews((prev) => ({ ...prev, [groupId]: data as GroupPreview }));
      setHighValueAck((prev) => ({ ...prev, [groupId]: false }));
      setNotice("Preview verified against every member's diet and allergens.");
    } catch {
      setError("Network error while previewing group order.");
    } finally {
      setBusyGroupId(null);
    }
  };

  const handlePlace = async (groupId: string) => {
    if (!token) return;
    const prev = previews[groupId];
    if (!prev) return;
    setError(null);
    setNotice(null);
    setBusyGroupId(groupId);
    try {
      const resp = await fetch(`${API_BASE_URL}/api/groups/${groupId}/place`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({
          confirmation_id: prev.confirmation_id,
          confirm_high_value: Boolean(highValueAck[groupId]),
        }),
      });
      const data = await resp.json();
      if (!resp.ok) {
        setError(readDetailError(data, "Could not place group order."));
        return;
      }
      const orderId = (data as { id?: string; order_id?: string }).id || (data as { order_id?: string }).order_id;
      setNotice(`Group order placed! Order ID: ${orderId || "confirmed"}`);
      setPreviews((p) => {
        const next = { ...p };
        delete next[groupId];
        return next;
      });
      await loadGroups(token);
    } catch {
      setError("Network error while placing group order.");
    } finally {
      setBusyGroupId(null);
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
              aria-label="Back to Genie"
            >
              <ArrowLeft className="h-4 w-4" />
            </Link>
            <div>
              <div className="flex items-center gap-2">
                <Users className="h-5 w-5 text-[var(--accent)]" />
                <h1 className="text-lg font-extrabold tracking-tight">
                  Group Orders
                </h1>
              </div>
              <p className="text-xs text-[var(--ink-muted)]">
                Share an expiring link · every guest&apos;s diet &amp; allergens are
                checked per item · only the host can preview and place
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            {token && (
              <button
                type="button"
                onClick={() => void loadGroups(token)}
                disabled={loading}
                className="inline-flex items-center gap-1.5 rounded-xl border border-[var(--border)] px-3 py-2 text-xs font-semibold hover:bg-[var(--surface-muted)]"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
                Refresh
              </button>
            )}
            <Link
              href="/ops"
              className="rounded-xl border border-[var(--border)] px-3 py-2 text-xs font-semibold hover:bg-[var(--surface-muted)]"
            >
              /ops
            </Link>
          </div>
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
            <span className="break-all">{notice}</span>
          </div>
        )}

        {booted && !token ? (
          <section className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-8 text-center space-y-3">
            <h2 className="text-base font-bold">Sign in as a host first</h2>
            <p className="text-xs text-[var(--ink-muted)]">
              Hosts must be signed in to create, preview, and place group orders.
              Guests can open a share link directly without an account.
            </p>
            <Link
              href="/"
              className="inline-flex items-center gap-2 rounded-xl bg-[var(--accent)] px-4 py-2 text-xs font-bold text-white"
            >
              Go to Sign In
            </Link>
          </section>
        ) : (
          <>
            <form
              onSubmit={handleCreate}
              className="flex flex-wrap items-end gap-3 rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-4"
            >
              <div>
                <label className="block text-[11px] font-semibold text-[var(--ink-muted)] mb-1">
                  Link expires in (minutes)
                </label>
                <input
                  type="number"
                  min={1}
                  max={1440}
                  value={ttlMinutes}
                  onChange={(e) => setTtlMinutes(Number(e.target.value) || 60)}
                  className="w-32 rounded-xl border border-[var(--border)] bg-[var(--bg)] px-3 py-2 text-sm"
                />
              </div>
              <div>
                <label
                  htmlFor="group-restaurant-select"
                  className="block text-[11px] font-semibold text-[var(--ink-muted)] mb-1"
                >
                  Restaurant (optional)
                </label>
                <select
                  id="group-restaurant-select"
                  value={restaurantId}
                  onChange={(e) => setRestaurantId(e.target.value)}
                  className="min-w-[220px] rounded-xl border border-[var(--border)] bg-[var(--bg)] px-3 py-2 text-sm"
                >
                  <option value="">Any restaurant (optional)</option>
                  {restaurants.map((r) => (
                    <option key={r.id} value={r.id}>
                      {r.name} ({r.id})
                    </option>
                  ))}
                </select>
              </div>
              <button
                type="submit"
                disabled={creating}
                className="inline-flex items-center gap-1.5 rounded-xl bg-[var(--accent)] px-4 py-2 text-sm font-bold text-white disabled:opacity-60"
              >
                <Plus className="h-4 w-4" />
                {creating ? "Creating…" : "New Group Order"}
              </button>
            </form>

            <div className="space-y-4">
              {groups.length === 0 ? (
                <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-8 text-center text-sm text-[var(--ink-muted)]">
                  No group orders yet. Create one above to get an expiring share link.
                </div>
              ) : (
                groups.map((g) => {
                  const shareTok = shareTokens[g.group_id];
                  const hostMemTok = hostMemberTokens[g.group_id];
                  const preview = previews[g.group_id];
                  const isOpen = g.status === "OPEN";
                  return (
                    <section
                      key={g.group_id}
                      className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-5 space-y-4"
                    >
                      <div className="flex flex-wrap items-start justify-between gap-3">
                        <div>
                          <div className="flex items-center gap-2">
                            <span className="font-mono-code text-xs font-bold">
                              {g.group_id}
                            </span>
                            <span
                              className={`rounded-full px-2 py-0.5 text-[10px] font-bold uppercase ${
                                isOpen
                                  ? "bg-[var(--safe-bg)] text-[var(--safe)]"
                                  : "bg-[var(--surface-muted)] text-[var(--ink-muted)]"
                              }`}
                            >
                              {g.status}
                            </span>
                            {g.restaurant && (
                              <span className="text-xs text-[var(--ink-muted)]">
                                · {g.restaurant.name} ({g.restaurant.id})
                              </span>
                            )}
                          </div>
                          <p className="mt-1 text-xs text-[var(--ink-muted)]">
                            Expires: {new Date(g.expires_at).toLocaleString()}
                            {g.order_id ? ` · Order: ${g.order_id}` : ""}
                          </p>
                        </div>

                        {shareTok && isOpen && (
                          <div className="flex items-center gap-2">
                            <Link
                              href={`/group/${shareTok}`}
                              className="rounded-xl border border-[var(--border)] px-3 py-1.5 text-xs font-semibold hover:bg-[var(--surface-muted)]"
                            >
                              Open Share Page
                            </Link>
                            <button
                              type="button"
                              onClick={() => void handleCopyLink(shareTok)}
                              className="inline-flex items-center gap-1 rounded-xl bg-[#1C1917] px-3 py-1.5 text-xs font-bold text-white"
                            >
                              <Copy className="h-3.5 w-3.5" />
                              Copy Link
                            </button>
                          </div>
                        )}
                      </div>

                      {/* Members */}
                      <div>
                        <h3 className="text-xs font-bold uppercase tracking-wider text-[var(--ink-muted)] mb-2">
                          Members ({g.members.length})
                        </h3>
                        <div className="flex flex-wrap gap-2">
                          {g.members.map((m) => (
                            <div
                              key={m.member_id}
                              className="rounded-xl border border-[var(--border)] bg-[var(--bg)] px-3 py-1.5 text-xs"
                            >
                              <span className="font-bold">{m.display_name}</span>
                              {m.is_host && (
                                <span className="ml-1.5 rounded bg-[#FFF1E6] px-1.5 py-0.5 text-[10px] font-bold text-[var(--accent)]">
                                  Host
                                </span>
                              )}
                              <span className="ml-1.5 text-[var(--ink-muted)]">
                                · {m.diet}
                                {m.allergens.length > 0
                                  ? ` · no ${m.allergens.join(", ")}`
                                  : ""}
                              </span>
                            </div>
                          ))}
                        </div>
                      </div>

                      {/* Items */}
                      <div>
                        <h3 className="text-xs font-bold uppercase tracking-wider text-[var(--ink-muted)] mb-2">
                          Group Cart Items ({g.items.length}) — Total ₹{g.total}
                        </h3>
                        {g.items.length === 0 ? (
                          <p className="text-xs text-[var(--ink-muted)]">
                            No items added yet.
                          </p>
                        ) : (
                          <div className="divide-y divide-[var(--border)] rounded-xl border border-[var(--border)] bg-[var(--bg)]">
                            {g.items.map((item) => (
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
                                <div className="font-mono-code">
                                  {item.quantity} × ₹{item.unit_price} = ₹
                                  {item.line_total}
                                </div>
                              </div>
                            ))}
                          </div>
                        )}
                      </div>

                      {/* Host quick-add */}
                      {isOpen && hostMemTok && (
                        <div className="flex flex-wrap items-center gap-2 pt-1">
                          <input
                            type="text"
                            placeholder="Add Dish ID (e.g. D0001)"
                            value={hostDishInputs[g.group_id] || ""}
                            onChange={(e) =>
                              setHostDishInputs((prev) => ({
                                ...prev,
                                [g.group_id]: e.target.value,
                              }))
                            }
                            className="w-48 rounded-xl border border-[var(--border)] bg-[var(--bg)] px-3 py-1.5 text-xs font-mono-code"
                          />
                          <button
                            type="button"
                            disabled={busyGroupId === g.group_id}
                            onClick={() => void handleHostAddDish(g.group_id)}
                            className="rounded-xl border border-[var(--border)] px-3 py-1.5 text-xs font-semibold hover:bg-[var(--surface-muted)]"
                          >
                            Add as Host
                          </button>
                          <button
                            type="button"
                            disabled={busyGroupId === g.group_id || g.items.length === 0}
                            onClick={() => void handlePreview(g.group_id)}
                            className="ml-auto rounded-xl bg-[#1C1917] px-4 py-1.5 text-xs font-bold text-white disabled:opacity-50"
                          >
                            Preview Group Order
                          </button>
                        </div>
                      )}

                      {/* Host-only Preview & Confirm */}
                      {isOpen && preview && (
                        <div className="rounded-xl border border-[var(--accent)] bg-[#FFF8F2] p-4 space-y-3">
                          <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                            <span className="font-bold text-[var(--accent)]">
                              Verified Preview ({preview.confirmation_id})
                            </span>
                            <span className="text-[var(--ink-muted)]">
                              ETA ~{preview.eta_minutes} min · Total ₹{preview.total}
                            </span>
                          </div>
                          <ul className="space-y-1 text-xs">
                            {preview.items.map((it) => (
                              <li
                                key={`${it.member_id}-${it.dish_id}`}
                                className="flex justify-between"
                              >
                                <span>
                                  {it.quantity}× {it.dish_name}
                                </span>
                                <span className="font-mono-code">₹{it.line_total}</span>
                              </li>
                            ))}
                          </ul>
                          {preview.requires_extra_confirmation && (
                            <label className="flex items-start gap-2 rounded-lg border border-[#FCD34D] bg-[#FFFBEB] p-2.5 text-xs text-[#92400E]">
                              <input
                                type="checkbox"
                                checked={Boolean(highValueAck[g.group_id])}
                                onChange={(e) =>
                                  setHighValueAck((prev) => ({
                                    ...prev,
                                    [g.group_id]: e.target.checked,
                                  }))
                                }
                                className="mt-0.5"
                              />
                              <span>
                                High-value order (&gt; ₹{preview.high_value_threshold}
                                ): I confirm placing this group order for ₹
                                {preview.total}.
                              </span>
                            </label>
                          )}
                          <button
                            type="button"
                            disabled={
                              busyGroupId === g.group_id ||
                              (preview.requires_extra_confirmation &&
                                !highValueAck[g.group_id])
                            }
                            onClick={() => void handlePlace(g.group_id)}
                            className="rounded-xl bg-[var(--accent)] px-4 py-2 text-xs font-bold text-white disabled:opacity-50"
                          >
                            Confirm &amp; Place Group Order (Host Only)
                          </button>
                        </div>
                      )}
                    </section>
                  );
                })
              )}
            </div>
          </>
        )}
      </div>
    </div>
  );
}
