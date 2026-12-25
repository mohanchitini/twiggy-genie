"use client";

import { useState } from "react";
import {
  Flame,
  ShieldCheck,
  Sparkles,
  UtensilsCrossed,
  ArrowRight,
  Loader2,
} from "lucide-react";
import { ApiError, login, signup } from "@/lib/api";
import {
  type AuthResponse,
  type DietType,
  SUPPORTED_CITIES,
  TRACKED_ALLERGENS,
} from "@/lib/types";

const DIET_OPTIONS: Array<{ value: DietType; label: string }> = [
  { value: "veg", label: "Veg" },
  { value: "jain", label: "Jain" },
  { value: "eggetarian", label: "Eggetarian" },
  { value: "nonveg", label: "Non-Veg" },
];

interface AuthScreenProps {
  onAuthenticated: (resp: AuthResponse) => void;
}

export default function AuthScreen({ onAuthenticated }: AuthScreenProps) {
  const [mode, setMode] = useState<"login" | "signup">("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [name, setName] = useState("");
  const [city, setCity] = useState<string>("Bengaluru");
  const [address, setAddress] = useState("");
  const [diet, setDiet] = useState<DietType>("veg");
  const [allergens, setAllergens] = useState<string[]>([]);
  const [budget, setBudget] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const toggleAllergen = (a: string) => {
    setAllergens((prev) =>
      prev.includes(a) ? prev.filter((item) => item !== a) : [...prev, a],
    );
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setLoading(true);
    try {
      const resp =
        mode === "login"
          ? await login(email.trim(), password)
          : await signup({
              email: email.trim(),
              password,
              name: name.trim() || "Twiggy Diner",
              city,
              address: address.trim() || undefined,
              diet,
              allergens,
              budget: budget.trim() ? Number(budget.trim()) : null,
            });
      onAuthenticated(resp);
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.message);
      } else {
        setError("Could not reach the Twiggy Genie backend. Please try again.");
      }
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="min-h-screen bg-[var(--bg)] flex flex-col lg:flex-row">
      {/* Left Brand / Editorial Hero */}
      <div className="relative overflow-hidden lg:w-[48%] bg-[#1C1917] text-[#FAF7F2] px-7 py-10 sm:px-12 lg:px-16 lg:py-16 flex flex-col justify-between">
        <div
          className="pointer-events-none absolute -top-24 -right-24 h-80 w-80 rounded-full opacity-25 blur-3xl"
          style={{
            background:
              "radial-gradient(circle, #E85D04 0%, rgba(232,93,4,0) 70%)",
          }}
        />
        <div
          className="pointer-events-none absolute -bottom-24 -left-16 h-72 w-72 rounded-full opacity-20 blur-3xl"
          style={{
            background:
              "radial-gradient(circle, #15803D 0%, rgba(21,128,61,0) 70%)",
          }}
        />

        <div className="relative z-10 flex items-center gap-3">
          <div className="flex h-11 w-11 items-center justify-center rounded-2xl bg-[var(--accent)] text-white shadow-lg shadow-[#E85D04]/30">
            <Flame className="h-6 w-6" />
          </div>
          <div>
            <div className="text-xl font-extrabold tracking-tight">
              Twiggy Genie
            </div>
            <div className="text-xs uppercase tracking-[0.2em] text-[#D6CCBC]">
              MCP Food Concierge
            </div>
          </div>
        </div>

        <div className="relative z-10 my-10 lg:my-0">
          <div className="inline-flex items-center gap-2 rounded-full border border-white/15 bg-white/5 px-3.5 py-1.5 text-xs font-medium text-[#FDBA74] mb-6">
            <Sparkles className="h-3.5 w-3.5" />
            Live across Bengaluru · Mumbai · Delhi · Hyderabad · Pune · Chennai
          </div>
          <h1 className="text-3xl sm:text-5xl font-extrabold leading-[1.08] tracking-tight">
            Crave it. Say it.
            <br />
            <span className="text-[#FB923C]">Ordered safely.</span>
          </h1>
          <p className="mt-5 max-w-md text-sm sm:text-base text-[#D6CCBC] leading-relaxed">
            Chat naturally with Genie to discover dishes, customize your cart,
            and place confirmed orders — powered strictly by MCP tools with
            code-enforced safety checks.
          </p>

          <div className="mt-8 grid gap-3 sm:grid-cols-2 max-w-lg">
            <div className="rounded-2xl border border-white/10 bg-white/[0.04] p-4">
              <ShieldCheck className="h-5 w-5 text-[#4ADE80] mb-2" />
              <div className="text-sm font-semibold">Fail-closed safety</div>
              <p className="mt-1 text-xs text-[#A8A29E] leading-relaxed">
                Allergens, diet, budget caps &amp; prompt injections enforced in
                code, never just prompts.
              </p>
            </div>
            <div className="rounded-2xl border border-white/10 bg-white/[0.04] p-4">
              <UtensilsCrossed className="h-5 w-5 text-[#FB923C] mb-2" />
              <div className="text-sm font-semibold">Zero surprise orders</div>
              <p className="mt-1 text-xs text-[#A8A29E] leading-relaxed">
                Every order requires a server preview and your explicit click or
                &ldquo;yes&rdquo; — twice above ₹2,000.
              </p>
            </div>
          </div>
        </div>

        <div className="relative z-10 text-xs text-[#A8A29E]">
          120 restaurants · 3,000 dishes · Stateless Streamable HTTP MCP
        </div>
      </div>

      {/* Right Auth Form */}
      <div className="flex-1 flex items-center justify-center p-6 sm:p-10 lg:p-14">
        <div className="w-full max-w-md rounded-3xl border border-[var(--border)] bg-[var(--surface)] p-6 sm:p-8 shadow-[0_20px_50px_-24px_rgba(28,25,23,0.18)]">
          <div className="flex rounded-2xl bg-[var(--surface-muted)] p-1 mb-6">
            <button
              type="button"
              onClick={() => {
                setMode("login");
                setError(null);
              }}
              className={`flex-1 rounded-xl py-2.5 text-sm font-semibold transition ${
                mode === "login"
                  ? "bg-white text-[var(--ink)] shadow-sm"
                  : "text-[var(--ink-muted)] hover:text-[var(--ink)]"
              }`}
            >
              Sign in
            </button>
            <button
              type="button"
              onClick={() => {
                setMode("signup");
                setError(null);
              }}
              className={`flex-1 rounded-xl py-2.5 text-sm font-semibold transition ${
                mode === "signup"
                  ? "bg-white text-[var(--ink)] shadow-sm"
                  : "text-[var(--ink-muted)] hover:text-[var(--ink)]"
              }`}
            >
              Create account
            </button>
          </div>

          <h2 className="text-xl font-bold tracking-tight">
            {mode === "login" ? "Welcome back" : "Set up your food profile"}
          </h2>
          <p className="mt-1 text-sm text-[var(--ink-muted)]">
            {mode === "login"
              ? "Sign in to access Genie, your cart, and order history."
              : "Your diet & allergen profile is enforced automatically on every dish."}
          </p>

          {error && (
            <div className="mt-4 rounded-xl border border-[#FECACA] bg-[var(--danger-bg)] px-3.5 py-2.5 text-sm text-[var(--danger)]">
              {error}
            </div>
          )}

          <form onSubmit={handleSubmit} className="mt-5 space-y-4">
            {mode === "signup" && (
              <div>
                <label className="block text-xs font-semibold text-[var(--ink-muted)] mb-1">
                  Name
                </label>
                <input
                  type="text"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="Aarav Sharma"
                  required
                  className="w-full rounded-xl border border-[var(--border)] bg-[var(--bg)] px-3.5 py-2.5 text-sm outline-none focus:border-[var(--accent)] focus:ring-2 focus:ring-[var(--accent)]/15"
                />
              </div>
            )}

            <div>
              <label className="block text-xs font-semibold text-[var(--ink-muted)] mb-1">
                Email
              </label>
              <input
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="you@example.com"
                required
                className="w-full rounded-xl border border-[var(--border)] bg-[var(--bg)] px-3.5 py-2.5 text-sm outline-none focus:border-[var(--accent)] focus:ring-2 focus:ring-[var(--accent)]/15"
              />
            </div>

            <div>
              <label className="block text-xs font-semibold text-[var(--ink-muted)] mb-1">
                Password
              </label>
              <input
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder={mode === "signup" ? "Minimum 8 characters" : "••••••••"}
                minLength={mode === "signup" ? 8 : 1}
                required
                className="w-full rounded-xl border border-[var(--border)] bg-[var(--bg)] px-3.5 py-2.5 text-sm outline-none focus:border-[var(--accent)] focus:ring-2 focus:ring-[var(--accent)]/15"
              />
            </div>

            {mode === "signup" && (
              <>
                <div className="grid grid-cols-2 gap-3">
                  <div>
                    <label className="block text-xs font-semibold text-[var(--ink-muted)] mb-1">
                      City
                    </label>
                    <select
                      value={city}
                      onChange={(e) => setCity(e.target.value)}
                      className="w-full rounded-xl border border-[var(--border)] bg-[var(--bg)] px-3 py-2.5 text-sm outline-none focus:border-[var(--accent)]"
                    >
                      {SUPPORTED_CITIES.map((c) => (
                        <option key={c} value={c}>
                          {c}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div>
                    <label className="block text-xs font-semibold text-[var(--ink-muted)] mb-1">
                      Default budget (₹, soft)
                    </label>
                    <input
                      type="number"
                      min={1}
                      value={budget}
                      onChange={(e) => setBudget(e.target.value)}
                      placeholder="Optional"
                      className="w-full rounded-xl border border-[var(--border)] bg-[var(--bg)] px-3 py-2.5 text-sm outline-none focus:border-[var(--accent)]"
                    />
                  </div>
                </div>

                <div>
                  <label className="block text-xs font-semibold text-[var(--ink-muted)] mb-1">
                    Delivery address (optional)
                  </label>
                  <input
                    type="text"
                    value={address}
                    onChange={(e) => setAddress(e.target.value)}
                    placeholder={`Default central address in ${city}`}
                    className="w-full rounded-xl border border-[var(--border)] bg-[var(--bg)] px-3.5 py-2.5 text-sm outline-none focus:border-[var(--accent)]"
                  />
                </div>

                <div>
                  <label className="block text-xs font-semibold text-[var(--ink-muted)] mb-1.5">
                    Dietary preference
                  </label>
                  <div className="grid grid-cols-4 gap-1.5">
                    {DIET_OPTIONS.map((opt) => (
                      <button
                        key={opt.value}
                        type="button"
                        onClick={() => setDiet(opt.value)}
                        className={`rounded-xl border px-2 py-2 text-xs font-semibold transition ${
                          diet === opt.value
                            ? "border-[var(--safe)] bg-[var(--safe-bg)] text-[var(--safe)]"
                            : "border-[var(--border)] bg-[var(--bg)] text-[var(--ink-muted)] hover:border-[#C8BFB0]"
                        }`}
                      >
                        {opt.label}
                      </button>
                    ))}
                  </div>
                </div>

                <div>
                  <label className="block text-xs font-semibold text-[var(--ink-muted)] mb-1.5">
                    Allergens to exclude
                  </label>
                  <div className="flex flex-wrap gap-1.5">
                    {TRACKED_ALLERGENS.map((a) => {
                      const active = allergens.includes(a);
                      return (
                        <button
                          key={a}
                          type="button"
                          onClick={() => toggleAllergen(a)}
                          className={`rounded-full border px-3 py-1 text-xs font-medium capitalize transition ${
                            active
                              ? "border-[var(--danger)] bg-[var(--danger-bg)] text-[var(--danger)]"
                              : "border-[var(--border)] bg-[var(--bg)] text-[var(--ink-muted)] hover:border-[#C8BFB0]"
                          }`}
                        >
                          {a.replace("_", " ")}
                        </button>
                      );
                    })}
                  </div>
                </div>
              </>
            )}

            <button
              type="submit"
              disabled={loading}
              className="mt-2 flex w-full items-center justify-center gap-2 rounded-xl bg-[var(--accent)] px-4 py-3 text-sm font-bold text-white shadow-md shadow-[#E85D04]/25 transition hover:bg-[var(--accent-hover)] disabled:opacity-60"
            >
              {loading ? (
                <>
                  <Loader2 className="h-4 w-4 animate-spin" />
                  {mode === "login" ? "Signing in..." : "Creating account..."}
                </>
              ) : (
                <>
                  {mode === "login" ? "Sign in to Genie" : "Start ordering"}
                  <ArrowRight className="h-4 w-4" />
                </>
              )}
            </button>
          </form>
        </div>
      </div>
    </div>
  );
}
