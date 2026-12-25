"use client";

import { useState } from "react";
import {
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Loader2,
  ShieldAlert,
  Terminal,
} from "lucide-react";
import type { ToolTraceEntry } from "@/lib/types";

interface ToolTracePanelProps {
  entries: ToolTraceEntry[];
  compact?: boolean;
}

export default function ToolTracePanel({
  entries,
  compact = false,
}: ToolTracePanelProps) {
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});

  if (entries.length === 0) {
    return (
      <div className="rounded-2xl border border-dashed border-[var(--border)] bg-[var(--bg)] p-6 text-center">
        <Terminal className="mx-auto h-6 w-6 text-[var(--ink-muted)]/70 mb-2" />
        <p className="text-sm font-medium text-[var(--ink)]">No tool calls yet</p>
        <p className="mt-1 text-xs text-[var(--ink-muted)]">
          Every MCP call Genie makes (search, menu, cart, preview, confirm) will
          appear here with arguments, result, and latency.
        </p>
      </div>
    );
  }

  return (
    <div className="space-y-2.5">
      {entries.map((entry) => {
        const isOpen = !!expanded[entry.id];
        const ok = entry.result?.ok;
        const errCode = entry.result?.error?.code;
        const isBlocked =
          errCode &&
          (errCode.includes("ALLERGEN") ||
            errCode.includes("DIET") ||
            errCode.includes("BUDGET") ||
            errCode.includes("HIGH_VALUE") ||
            errCode.includes("TOOL_NOT_ALLOWED"));

        return (
          <div
            key={entry.id}
            className={`overflow-hidden rounded-2xl border bg-[var(--surface)] transition ${
              entry.pending
                ? "border-[var(--accent)]/40"
                : ok
                  ? "border-[var(--border)]"
                  : isBlocked
                    ? "border-[#FECACA]"
                    : "border-[#FDE68A]"
            }`}
          >
            <button
              type="button"
              onClick={() =>
                setExpanded((prev) => ({ ...prev, [entry.id]: !prev[entry.id] }))
              }
              className="flex w-full items-center justify-between gap-2 px-3.5 py-2.5 text-left hover:bg-[var(--bg)]/70"
            >
              <div className="flex min-w-0 items-center gap-2">
                {isOpen ? (
                  <ChevronDown className="h-3.5 w-3.5 shrink-0 text-[var(--ink-muted)]" />
                ) : (
                  <ChevronRight className="h-3.5 w-3.5 shrink-0 text-[var(--ink-muted)]" />
                )}
                <span className="font-mono-code truncate text-xs font-semibold text-[var(--ink)]">
                  {entry.name}
                </span>
              </div>
              <div className="flex shrink-0 items-center gap-2">
                {typeof entry.latency_ms === "number" && (
                  <span className="font-mono-code text-[10px] text-[var(--ink-muted)]">
                    {entry.latency_ms}ms
                  </span>
                )}
                {entry.pending ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin text-[var(--accent)]" />
                ) : ok ? (
                  <span className="inline-flex items-center gap-1 rounded-full bg-[var(--safe-bg)] px-2 py-0.5 text-[10px] font-bold text-[var(--safe)]">
                    <CheckCircle2 className="h-3 w-3" />
                    OK
                  </span>
                ) : (
                  <span
                    className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-bold ${
                      isBlocked
                        ? "bg-[var(--danger-bg)] text-[var(--danger)]"
                        : "bg-[var(--warn-bg)] text-[var(--warn)]"
                    }`}
                  >
                    <ShieldAlert className="h-3 w-3" />
                    {errCode || "ERR"}
                  </span>
                )}
              </div>
            </button>

            {isOpen && (
              <div
                className={`border-t border-[var(--border)] bg-[var(--bg)] px-3.5 py-2.5 space-y-2 ${
                  compact ? "text-[11px]" : "text-xs"
                }`}
              >
                <div>
                  <div className="text-[10px] font-bold uppercase tracking-wider text-[var(--ink-muted)] mb-1">
                    Arguments
                  </div>
                  <pre className="font-mono-code overflow-x-auto rounded-lg bg-[#1C1917] p-2.5 text-[11px] text-[#FAF7F2]">
                    {JSON.stringify(entry.arguments, null, 2)}
                  </pre>
                </div>
                {entry.result && (
                  <div>
                    <div className="text-[10px] font-bold uppercase tracking-wider text-[var(--ink-muted)] mb-1">
                      Result
                    </div>
                    <pre className="font-mono-code max-h-52 overflow-auto rounded-lg bg-white border border-[var(--border)] p-2.5 text-[11px] text-[var(--ink)]">
                      {JSON.stringify(entry.result, null, 2)}
                    </pre>
                  </div>
                )}
              </div>
            )}
          </div>
        );
      })}
    </div>
  );
}
