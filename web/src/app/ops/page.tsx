"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import {
  Activity,
  ArrowLeft,
  DollarSign,
  Lock,
  ShieldAlert,
  Timer,
  Wrench,
} from "lucide-react";
import {
  API_BASE_URL,
  getStoredAdminToken,
  login,
  setStoredAdminToken,
} from "@/lib/api";

interface OpsSummary {
  mode: "demo" | "admin";
  generated_at: string;
  total_orders: number;
  orders_by_status: Record<string, number>;
  tool_calls: {
    total: number;
    ok: number;
    errors: number;
    error_rate_pct: number;
    latency_p50_ms: number;
    latency_p95_ms: number;
    by_tool: Record<string, number>;
  };
  guardrail_blocks: {
    total: number;
    by_code: Record<string, number>;
  };
  llm: {
    calls: number;
    prompt_tokens: number;
    completion_tokens: number;
    estimated_cost_usd: number;
    by_provider: Record<string, number>;
  };
  simulator: {
    paused: boolean;
    step_seconds: number;
  };
  recent_events?: Array<{
    id: number;
    event_type: string;
    tool_name: string | null;
    status: string | null;
    error_code: string | null;
    latency_ms: number | null;
    created_at: string;
  }>;
}

export default function OpsPage() {
  const [summary, setSummary] = useState<OpsSummary | null>(null);
  const [adminToken, setAdminToken] = useState<string | null>(null);
  const [adminBooted, setAdminBooted] = useState(false);
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [authError, setAuthError] = useState<string | null>(null);
  const [showAdminLogin, setShowAdminLogin] = useState(false);

  useEffect(() => {
    setAdminToken(getStoredAdminToken());
    setAdminBooted(true);
  }, []);

  useEffect(() => {
    if (!adminBooted) return;
    const controller = new AbortController();
    let cancelled = false;
    const url = adminToken
      ? `${API_BASE_URL}/api/ops/stream`
      : `${API_BASE_URL}/api/ops/demo/stream`;

    const connect = async () => {
      while (!cancelled && !controller.signal.aborted) {
        try {
          const resp = await fetch(url, {
            headers: {
              Accept: "text/event-stream",
              ...(adminToken ? { Authorization: `Bearer ${adminToken}` } : {}),
            },
            signal: controller.signal,
            cache: "no-store",
          });
          if (resp.status === 401 || resp.status === 403) {
            setAuthError("Admin access required.");
            setStoredAdminToken(null);
            setAdminToken(null);
            return;
          }
          const reader = resp.body?.getReader();
          if (!reader) return;
          const decoder = new TextDecoder();
          let buffer = "";
          while (true) {
            const { done, value } = await reader.read();
            if (done) break;
            buffer += decoder.decode(value, { stream: true });
            let idx: number;
            while ((idx = buffer.indexOf("\n\n")) !== -1) {
              const block = buffer.slice(0, idx);
              buffer = buffer.slice(idx + 2);
              const dataLine = block
                .split(/\r?\n/)
                .find((l) => l.startsWith("data:"));
              if (dataLine) {
                setSummary(JSON.parse(dataLine.slice(5).trim()) as OpsSummary);
              }
            }
          }
        } catch {
          if (cancelled || controller.signal.aborted) return;
        }
        await new Promise((r) => setTimeout(r, 4000));
      }
    };
    void connect();
    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [adminBooted, adminToken]);

  const handleAdminSignIn = async (e: React.FormEvent) => {
    e.preventDefault();
    setAuthError(null);
    try {
      const resp = await login(email.trim(), password);
      if (!resp.profile.is_admin) {
        setAuthError("This account does not have admin privileges.");
        return;
      }
      setStoredAdminToken(resp.token);
      setAdminToken(resp.token);
      setShowAdminLogin(false);
    } catch {
      setAuthError("Invalid admin credentials.");
    }
  };

  return (
    <div className="min-h-screen bg-[var(--bg)] text-[var(--ink)] p-4 sm:p-8">
      <div className="mx-auto max-w-6xl space-y-6">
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
                <Activity className="h-5 w-5 text-[var(--accent)]" />
                <h1 className="text-lg font-extrabold tracking-tight">
                  Twiggy Genie /ops
                </h1>
                <span
                  className={`rounded-full px-2.5 py-0.5 text-[10px] font-bold uppercase ${
                    summary?.mode === "admin"
                      ? "bg-[var(--safe-bg)] text-[var(--safe)]"
                      : "bg-[#FFF1E6] text-[var(--accent)]"
                  }`}
                >
                  {summary?.mode === "admin"
                    ? "Admin Live"
                    : "Public Demo (Aggregates Only)"}
                </span>
              </div>
              <p className="text-xs text-[var(--ink-muted)]">
                Read-only monitoring · zero personal data or tokens in demo view
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            {adminToken ? (
              <button
                type="button"
                onClick={() => {
                  setStoredAdminToken(null);
                  setAdminToken(null);
                }}
                className="rounded-xl border border-[var(--border)] px-3 py-2 text-xs font-semibold hover:bg-[var(--surface-muted)]"
              >
                Switch to Demo View
              </button>
            ) : (
              <button
                type="button"
                onClick={() => setShowAdminLogin((v) => !v)}
                className="inline-flex items-center gap-1.5 rounded-xl bg-[#1C1917] px-3 py-2 text-xs font-bold text-white hover:bg-[#292524]"
              >
                <Lock className="h-3.5 w-3.5" />
                Admin Sign In
              </button>
            )}
          </div>
        </header>

        {showAdminLogin && !adminToken && (
          <form
            onSubmit={handleAdminSignIn}
            className="flex flex-wrap items-end gap-3 rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-4"
          >
            <div>
              <label className="block text-[11px] font-semibold text-[var(--ink-muted)] mb-1">
                Admin email
              </label>
              <input
                type="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                required
                className="rounded-xl border border-[var(--border)] bg-[var(--bg)] px-3 py-2 text-sm"
              />
            </div>
            <div>
              <label className="block text-[11px] font-semibold text-[var(--ink-muted)] mb-1">
                Password
              </label>
              <input
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
                className="rounded-xl border border-[var(--border)] bg-[var(--bg)] px-3 py-2 text-sm"
              />
            </div>
            <button
              type="submit"
              className="rounded-xl bg-[var(--accent)] px-4 py-2 text-sm font-bold text-white"
            >
              Sign in
            </button>
            {authError && (
              <span className="text-xs font-medium text-[var(--danger)]">
                {authError}
              </span>
            )}
          </form>
        )}

        {!summary ? (
          <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-10 text-center text-sm text-[var(--ink-muted)]">
            Connecting to live metrics stream…
          </div>
        ) : (
          <>
            {/* Top KPI Cards */}
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-4">
                <div className="flex items-center gap-2 text-xs font-semibold text-[var(--ink-muted)]">
                  <Wrench className="h-4 w-4 text-[var(--accent)]" />
                  Tool Calls
                </div>
                <div className="mt-2 text-2xl font-extrabold">
                  {summary.tool_calls.total}
                </div>
                <div className="mt-1 text-xs text-[var(--ink-muted)]">
                  Errors: {summary.tool_calls.errors} (
                  {summary.tool_calls.error_rate_pct}%)
                </div>
              </div>

              <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-4">
                <div className="flex items-center gap-2 text-xs font-semibold text-[var(--ink-muted)]">
                  <ShieldAlert className="h-4 w-4 text-[var(--danger)]" />
                  Guardrail Blocks
                </div>
                <div className="mt-2 text-2xl font-extrabold">
                  {summary.guardrail_blocks.total}
                </div>
                <div className="mt-1 text-xs text-[var(--ink-muted)]">
                  Fail-closed refusals logged
                </div>
              </div>

              <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-4">
                <div className="flex items-center gap-2 text-xs font-semibold text-[var(--ink-muted)]">
                  <Timer className="h-4 w-4 text-[var(--safe)]" />
                  Tool Latency
                </div>
                <div className="mt-2 text-2xl font-extrabold">
                  {summary.tool_calls.latency_p50_ms}ms
                </div>
                <div className="mt-1 text-xs text-[var(--ink-muted)]">
                  p95: {summary.tool_calls.latency_p95_ms}ms
                </div>
              </div>

              <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-4">
                <div className="flex items-center gap-2 text-xs font-semibold text-[var(--ink-muted)]">
                  <DollarSign className="h-4 w-4 text-[var(--accent)]" />
                  LLM Cost (est.)
                </div>
                <div className="mt-2 text-2xl font-extrabold">
                  ${summary.llm.estimated_cost_usd.toFixed(4)}
                </div>
                <div className="mt-1 text-xs text-[var(--ink-muted)]">
                  {summary.llm.calls} calls ·{" "}
                  {(
                    summary.llm.prompt_tokens + summary.llm.completion_tokens
                  ).toLocaleString()}{" "}
                  tok
                </div>
              </div>
            </div>

            {/* Breakdown Cards */}
            <div className="grid gap-4 lg:grid-cols-3">
              <section className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-4">
                <h2 className="text-sm font-bold mb-3">
                  Orders by Status ({summary.total_orders})
                </h2>
                <div className="space-y-2 text-xs">
                  {Object.entries(summary.orders_by_status).map(([st, cnt]) => (
                    <div key={st} className="flex justify-between">
                      <span className="font-mono-code text-[var(--ink-muted)]">
                        {st}
                      </span>
                      <span className="font-bold">{cnt}</span>
                    </div>
                  ))}
                </div>
              </section>

              <section className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-4">
                <h2 className="text-sm font-bold mb-3">Tool Calls by Name</h2>
                <div className="space-y-2 text-xs">
                  {Object.entries(summary.tool_calls.by_tool).length === 0 ? (
                    <p className="text-[var(--ink-muted)]">No tool calls yet.</p>
                  ) : (
                    Object.entries(summary.tool_calls.by_tool).map(
                      ([name, cnt]) => (
                        <div key={name} className="flex justify-between">
                          <span className="font-mono-code text-[var(--ink-muted)]">
                            {name}
                          </span>
                          <span className="font-bold">{cnt}</span>
                        </div>
                      ),
                    )
                  )}
                </div>
              </section>

              <section className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-4">
                <h2 className="text-sm font-bold mb-3">
                  Guardrail Blocks by Code
                </h2>
                <div className="space-y-2 text-xs">
                  {Object.entries(summary.guardrail_blocks.by_code).length ===
                  0 ? (
                    <p className="text-[var(--ink-muted)]">No blocks yet.</p>
                  ) : (
                    Object.entries(summary.guardrail_blocks.by_code).map(
                      ([code, cnt]) => (
                        <div key={code} className="flex justify-between">
                          <span className="font-mono-code text-[var(--danger)]">
                            {code}
                          </span>
                          <span className="font-bold">{cnt}</span>
                        </div>
                      ),
                    )
                  )}
                </div>
              </section>
            </div>

            {summary.mode === "admin" && summary.recent_events && (
              <section className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-4 overflow-x-auto">
                <h2 className="text-sm font-bold mb-3">
                  Recent Events (Admin Only)
                </h2>
                <table className="w-full text-left text-xs">
                  <thead>
                    <tr className="border-b border-[var(--border)] text-[var(--ink-muted)]">
                      <th className="py-2 pr-3">Time</th>
                      <th className="py-2 pr-3">Event</th>
                      <th className="py-2 pr-3">Tool</th>
                      <th className="py-2 pr-3">Status</th>
                      <th className="py-2 pr-3">Error Code</th>
                      <th className="py-2">Latency</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[var(--border)] font-mono-code">
                    {summary.recent_events.map((ev) => (
                      <tr key={ev.id}>
                        <td className="py-2 pr-3 text-[var(--ink-muted)]">
                          {new Date(ev.created_at).toLocaleTimeString()}
                        </td>
                        <td className="py-2 pr-3">{ev.event_type}</td>
                        <td className="py-2 pr-3">{ev.tool_name || "—"}</td>
                        <td className="py-2 pr-3">{ev.status || "—"}</td>
                        <td className="py-2 pr-3 text-[var(--danger)]">
                          {ev.error_code || "—"}
                        </td>
                        <td className="py-2">
                          {ev.latency_ms != null ? `${ev.latency_ms}ms` : "—"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </section>
            )}
          </>
        )}
      </div>
    </div>
  );
}
