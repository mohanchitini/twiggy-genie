"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  Clock,
  CloudRain,
  Flame,
  History,
  Loader2,
  LogOut,
  MessageSquare,
  Mic,
  MicOff,
  Plus,
  Send,
  ShieldCheck,
  ShoppingBag,
  Sparkles,
  Sun,
  Terminal,
  User as UserIcon,
  Users,
  Volume2,
  VolumeX,
} from "lucide-react";
import {
  ApiError,
  cancelOrder,
  clearCart,
  fetchCart,
  fetchOrders,
  fetchProfile,
  fetchSessionDetail,
  fetchSessions,
  fetchSuggestions,
  fetchUsualOrder,
  getStoredToken,
  logout,
  setStoredToken,
  streamChatMessage,
  streamConfirmOrder,
  streamOrderEvents,
  updateCartItem,
} from "@/lib/api";
import type {
  AuthResponse,
  CartSnapshot,
  ChatMessage,
  ChatSessionSummary,
  Order,
  PendingConfirmationState,
  PreviewData,
  Profile,
  SessionConstraints,
  StreamEvent,
  SuggestionsResponse,
  ToolTraceEntry,
  UsualOrderResponse,
} from "@/lib/types";
import AuthScreen from "./AuthScreen";
import CartPanel from "./CartPanel";
import OrdersDrawer from "./OrdersDrawer";
import OrderTimeline from "./OrderTimeline";
import ProfileModal from "./ProfileModal";
import ToolTracePanel from "./ToolTracePanel";

const SUGGESTED_PROMPTS = [
  "Something spicy under ₹300 that arrives in 30 min",
  "Get me a light Jain lunch",
  "Order 10 paneer biryanis for the office",
  "Something nice",
];

function renderSafeInline(text: string) {
  // Safe React-only formatter for **bold** and `code` (never uses dangerouslySetInnerHTML).
  const tokens = text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g);
  return tokens.map((tok, i) => {
    if (tok.startsWith("**") && tok.endsWith("**") && tok.length > 4) {
      return (
        <strong key={i} className="font-bold text-[var(--ink)]">
          {tok.slice(2, -2)}
        </strong>
      );
    }
    if (tok.startsWith("`") && tok.endsWith("`") && tok.length > 2) {
      return (
        <code
          key={i}
          className="font-mono-code rounded bg-[var(--surface-muted)] px-1.5 py-0.5 text-[0.85em]"
        >
          {tok.slice(1, -1)}
        </code>
      );
    }
    return <span key={i}>{tok}</span>;
  });
}

function renderMessageText(text: string) {
  return (
    <div className="space-y-1.5 text-sm leading-relaxed whitespace-pre-wrap">
      {text.split("\n").map((line, i) => {
        if (line.trim().startsWith("- ")) {
          return (
            <div key={i} className="flex gap-2 pl-1">
              <span className="text-[var(--accent)] font-bold">•</span>
              <span className="flex-1">{renderSafeInline(line.trim().slice(2))}</span>
            </div>
          );
        }
        if (!line.trim()) return <div key={i} className="h-1" />;
        return <p key={i}>{renderSafeInline(line)}</p>;
      })}
    </div>
  );
}

interface MinimalSpeechRecognition {
  lang: string;
  interimResults: boolean;
  continuous: boolean;
  onresult: ((ev: { results: ArrayLike<{ 0: { transcript: string } }> }) => void) | null;
  onerror: ((ev: { error?: string }) => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
}

type SpeechRecognitionCtor = new () => MinimalSpeechRecognition;

function stripMarkdownForSpeech(text: string): string {
  return text
    .replace(/\*\*([^*]+)\*\*/g, "$1")
    .replace(/`([^`]+)`/g, "$1")
    .replace(/^[-*]\s+/gm, "")
    .replace(/\s+/g, " ")
    .trim();
}

const TERMINAL_ORDER_STATUSES = new Set(["DELIVERED", "CANCELLED"]);

export default function GenieWorkspace() {
  const [token, setToken] = useState<string | null>(null);
  const [profile, setProfile] = useState<Profile | null>(null);
  const [booting, setBooting] = useState(true);

  const [sessions, setSessions] = useState<ChatSessionSummary[]>([]);
  const [activeSessionId, setActiveSessionId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [sessionConstraints, setSessionConstraints] =
    useState<SessionConstraints | null>(null);

  const [cart, setCart] = useState<CartSnapshot | null>(null);
  const [trace, setTrace] = useState<ToolTraceEntry[]>([]);
  const [pendingConf, setPendingConf] =
    useState<PendingConfirmationState | null>(null);
  const [orders, setOrders] = useState<Order[]>([]);
  const [activeOrder, setActiveOrder] = useState<Order | null>(null);
  const [usual, setUsual] = useState<UsualOrderResponse | null>(null);
  const [suggestions, setSuggestions] = useState<SuggestionsResponse | null>(
    null,
  );

  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);
  const [cartBusy, setCartBusy] = useState(false);
  const [cancellingId, setCancellingId] = useState<string | null>(null);
  const [toastError, setToastError] = useState<string | null>(null);

  const [showProfile, setShowProfile] = useState(false);
  const [showOrdersDrawer, setShowOrdersDrawer] = useState(false);
  const [showLogoutConfirm, setShowLogoutConfirm] = useState(false);
  const [rightTab, setRightTab] = useState<"cart" | "trace" | "order">("cart");
  const [mobileView, setMobileView] = useState<"chat" | "cart" | "trace" | "order">(
    "chat",
  );

  // Voice input (Web Speech API, en-IN) & optional speech synthesis output.
  const [speechSupported, setSpeechSupported] = useState(false);
  const [ttsSupported, setTtsSupported] = useState(false);
  const [listening, setListening] = useState(false);
  const [speakReplies, setSpeakReplies] = useState(false);
  const [voiceNote, setVoiceNote] = useState<string | null>(null);
  const recognitionRef = useRef<MinimalSpeechRecognition | null>(null);
  const speakRepliesRef = useRef(false);

  useEffect(() => {
    speakRepliesRef.current = speakReplies;
    if (!speakReplies && typeof window !== "undefined" && "speechSynthesis" in window) {
      window.speechSynthesis.cancel();
    }
  }, [speakReplies]);

  useEffect(() => {
    if (typeof window === "undefined") return;
    const win = window as unknown as {
      SpeechRecognition?: SpeechRecognitionCtor;
      webkitSpeechRecognition?: SpeechRecognitionCtor;
    };
    setSpeechSupported(Boolean(win.SpeechRecognition || win.webkitSpeechRecognition));
    setTtsSupported("speechSynthesis" in window);
    return () => {
      recognitionRef.current?.stop();
      if ("speechSynthesis" in window) {
        window.speechSynthesis.cancel();
      }
    };
  }, []);

  const speakText = useCallback((rawText: string) => {
    if (
      !speakRepliesRef.current ||
      typeof window === "undefined" ||
      !("speechSynthesis" in window)
    ) {
      return;
    }
    const clean = stripMarkdownForSpeech(rawText);
    if (!clean) return;
    window.speechSynthesis.cancel();
    const utterance = new SpeechSynthesisUtterance(clean);
    utterance.lang = "en-IN";
    utterance.rate = 1.0;
    window.speechSynthesis.speak(utterance);
  }, []);

  const toggleListening = () => {
    if (typeof window === "undefined") return;
    if (listening) {
      recognitionRef.current?.stop();
      setListening(false);
      return;
    }
    const win = window as unknown as {
      SpeechRecognition?: SpeechRecognitionCtor;
      webkitSpeechRecognition?: SpeechRecognitionCtor;
    };
    const Ctor = win.SpeechRecognition || win.webkitSpeechRecognition;
    if (!Ctor) {
      setSpeechSupported(false);
      return;
    }
    setVoiceNote(null);
    try {
      const rec = new Ctor();
      rec.lang = "en-IN";
      rec.interimResults = true;
      rec.continuous = false;
      rec.onresult = (ev) => {
        let transcript = "";
        for (let i = 0; i < ev.results.length; i++) {
          transcript += ev.results[i][0]?.transcript || "";
        }
        // Populate input box only so the user can review before sending.
        setInput(transcript.trim());
      };
      rec.onerror = (ev) => {
        setListening(false);
        if (ev.error === "not-allowed" || ev.error === "service-not-allowed") {
          setVoiceNote("Microphone permission denied. Type your order instead.");
        } else {
          setVoiceNote("Couldn't hear clearly. Try again or type your order.");
        }
      };
      rec.onend = () => {
        setListening(false);
      };
      recognitionRef.current = rec;
      setListening(true);
      rec.start();
    } catch {
      setListening(false);
      setVoiceNote("Voice input couldn't start. Type your order instead.");
    }
  };

  const chatEndRef = useRef<HTMLDivElement>(null);

  const scrollToBottom = useCallback(() => {
    chatEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, []);

  useEffect(() => {
    scrollToBottom();
  }, [messages, pendingConf, sending, scrollToBottom]);

  const hydrateUserData = useCallback(async (authToken: string) => {
    const [prof, cartData, orderList, sessionList, usualData, suggData] =
      await Promise.all([
        fetchProfile(authToken),
        fetchCart(authToken),
        fetchOrders(authToken),
        fetchSessions(authToken),
        fetchUsualOrder(authToken).catch(() => null),
        fetchSuggestions(authToken).catch(() => null),
      ]);
    setProfile(prof);
    setCart(cartData);
    setOrders(orderList);
    setSessions(sessionList);
    setUsual(usualData);
    setSuggestions(suggData);
    const firstActive = orderList.find(
      (o) => !TERMINAL_ORDER_STATUSES.has(o.status),
    );
    setActiveOrder(firstActive || orderList[0] || null);
  }, []);

  useEffect(() => {
    const stored = getStoredToken();
    if (!stored) {
      setBooting(false);
      return;
    }
    setToken(stored);
    hydrateUserData(stored)
      .catch(() => {
        setStoredToken(null);
        setToken(null);
      })
      .finally(() => setBooting(false));
  }, [hydrateUserData]);

  // Authenticated SSE stream for live order updates (replaces 5s polling).
  const activeOrderId = activeOrder?.order_id ?? null;
  const activeOrderStatus = activeOrder?.status ?? null;
  useEffect(() => {
    if (!token || !activeOrderId || !activeOrderStatus) return;
    if (TERMINAL_ORDER_STATUSES.has(activeOrderStatus)) return;

    const controller = new AbortController();
    let cancelled = false;
    let retryMs = 3000;

    const connect = async () => {
      while (!cancelled && !controller.signal.aborted) {
        try {
          await streamOrderEvents(token, controller.signal, (evt) => {
            if (evt.event === "order.snapshot") {
              const incoming = Array.isArray(evt.data.orders)
                ? (evt.data.orders as Order[])
                : [];
              if (incoming.length > 0) {
                setOrders(incoming);
                const updated = incoming.find((o) => o.order_id === activeOrderId);
                if (updated) setActiveOrder(updated);
              }
            } else if (evt.event === "order.status") {
              const ord = evt.data as unknown as Order;
              if (ord && ord.order_id) {
                setOrders((prev) => [
                  ord,
                  ...prev.filter((o) => o.order_id !== ord.order_id),
                ]);
                if (ord.order_id === activeOrderId) {
                  setActiveOrder(ord);
                }
              }
            }
          });
          retryMs = 3000;
        } catch {
          if (cancelled || controller.signal.aborted) return;
          retryMs = Math.min(15000, retryMs * 2);
        }
        if (!cancelled && !controller.signal.aborted) {
          await new Promise((r) => setTimeout(r, retryMs));
        }
      }
    };

    void connect();
    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [token, activeOrderId, activeOrderStatus]);

  const handleAuthenticated = async (resp: AuthResponse) => {
    setStoredToken(resp.token);
    setToken(resp.token);
    setProfile(resp.profile);
    setBooting(true);
    try {
      await hydrateUserData(resp.token);
    } finally {
      setBooting(false);
    }
  };

  useEffect(() => {
    if (!showLogoutConfirm) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setShowLogoutConfirm(false);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [showLogoutConfirm]);

  const handleLogout = async () => {
    if (token) {
      try {
        await logout(token);
      } catch {
        // ignore network error on logout
      }
    }
    setStoredToken(null);
    setToken(null);
    setProfile(null);
    setSessions([]);
    setActiveSessionId(null);
    setMessages([]);
    setCart(null);
    setTrace([]);
    setPendingConf(null);
    setOrders([]);
    setActiveOrder(null);
    setUsual(null);
    setSuggestions(null);
    setSessionConstraints(null);
  };

  const startNewChat = () => {
    setActiveSessionId(null);
    setMessages([]);
    setTrace([]);
    setPendingConf(null);
    setSessionConstraints(null);
    setToastError(null);
    setMobileView("chat");
  };

  const openSession = async (sessionId: string) => {
    if (!token || sending) return;
    setToastError(null);
    try {
      const detail = await fetchSessionDetail(token, sessionId);
      setActiveSessionId(detail.session_id);
      setMessages(detail.messages);
      setSessionConstraints(detail.constraints);
      const restoredTrace: ToolTraceEntry[] = [];
      let lastPreview: PreviewData | undefined;
      for (const msg of detail.messages) {
        if (msg.metadata?.tool_trace) {
          msg.metadata.tool_trace.forEach((t, idx) => {
            restoredTrace.push({
              id: `${msg.id}-${idx}`,
              name: t.name,
              arguments: t.arguments,
              result: t.result,
              latency_ms: t.latency_ms,
            });
          });
        }
        if (msg.metadata?.preview) {
          lastPreview = msg.metadata.preview;
        }
      }
      setTrace(restoredTrace);
      if (detail.pending_confirmation) {
        setPendingConf({
          confirmation_id: detail.pending_confirmation.confirmation_id,
          total: detail.pending_confirmation.total,
          requires_extra_confirmation:
            detail.pending_confirmation.requires_extra_confirmation,
          step: detail.pending_confirmation.awaiting_high_value_confirm ? 2 : 1,
          preview: lastPreview,
        });
      } else {
        setPendingConf(null);
      }
      setMobileView("chat");
    } catch (err) {
      setToastError(
        err instanceof ApiError ? err.message : "Could not load conversation.",
      );
    }
  };

  const refreshSideState = useCallback(async () => {
    if (!token) return;
    const [freshCart, freshOrders, freshSessions] = await Promise.all([
      fetchCart(token),
      fetchOrders(token),
      fetchSessions(token),
    ]);
    setCart(freshCart);
    setOrders(freshOrders);
    setSessions(freshSessions);
  }, [token]);

  const handleStreamEvent = useCallback(
    (evt: StreamEvent, streamId: string) => {
      const { event, data } = evt;
      if (event === "session.init") {
        setActiveSessionId(String(data.session_id));
        if (data.constraints) {
          const c = data.constraints as Record<string, unknown>;
          setSessionConstraints({
            diet_override: (c.session_diet_override as SessionConstraints["diet_override"]) ?? null,
            excluded_allergens: Array.isArray(c.session_excluded_allergens)
              ? (c.session_excluded_allergens as string[])
              : [],
            max_total:
              typeof c.session_max_total === "number"
                ? c.session_max_total
                : null,
          });
        }
      } else if (event === "tool.call") {
        const name = String(data.name || "tool");
        const args = (data.arguments as Record<string, unknown>) || {};
        setTrace((prev) => [
          ...prev,
          {
            id: `${streamId}-${prev.length}`,
            name,
            arguments: args,
            pending: true,
          },
        ]);
      } else if (event === "tool.result") {
        const name = String(data.name || "tool");
        setTrace((prev) => {
          const copy = [...prev];
          for (let i = copy.length - 1; i >= 0; i--) {
            if (copy[i].pending && copy[i].name === name) {
              copy[i] = {
                ...copy[i],
                pending: false,
                result: data.result as ToolTraceEntry["result"],
                latency_ms:
                  typeof data.latency_ms === "number"
                    ? data.latency_ms
                    : undefined,
              };
              return copy;
            }
          }
          return [
            ...copy,
            {
              id: `${streamId}-${copy.length}`,
              name,
              arguments: (data.arguments as Record<string, unknown>) || {},
              result: data.result as ToolTraceEntry["result"],
              latency_ms:
                typeof data.latency_ms === "number" ? data.latency_ms : undefined,
            },
          ];
        });
      } else if (event === "cart.updated") {
        const snapshot = data as unknown as CartSnapshot;
        if (snapshot && Array.isArray(snapshot.items)) {
          setCart((prev) => ({
            ...(prev || { items: [], total: 0 }),
            ...snapshot,
          }));
        }
      } else if (event === "confirmation.required") {
        setPendingConf({
          confirmation_id: String(data.confirmation_id || ""),
          total: Number(data.total || 0),
          requires_extra_confirmation: Boolean(data.requires_extra_confirmation),
          step: Number(data.step || 1),
          preview: (data.preview as PreviewData | undefined) || undefined,
        });
      } else if (event === "order.updated") {
        const ord = data as unknown as Order;
        setPendingConf(null);
        setActiveOrder(ord);
        setOrders((prev) => [ord, ...prev.filter((o) => o.order_id !== ord.order_id)]);
        setRightTab("order");
      } else if (event === "assistant.delta") {
        const text = String(data.text || "");
        const reset = Boolean(data.reset);
        if (!text && !reset) return;
        setMessages((prev) => {
          const exists = prev.find((m) => m.id === streamId);
          if (exists) {
            return prev.map((m) =>
              m.id === streamId ? { ...m, content: reset ? "" : text } : m,
            );
          }
          if (reset) return prev;
          return [
            ...prev,
            {
              id: streamId,
              role: "assistant",
              content: text,
              created_at: new Date().toISOString(),
            },
          ];
        });
      } else if (event === "assistant.done") {
        const hasPreview = Boolean(data.has_preview);
        if (typeof data.text === "string") {
          if (!hasPreview && data.text.includes("Order placed")) {
            setPendingConf(null);
          }
          speakText(data.text);
        }
      } else if (event === "error") {
        setToastError(String(data.message || "Something went wrong."));
      }
    },
    [speakText],
  );

  const sendMessage = async (textToSend?: string) => {
    const content = (textToSend ?? input).trim();
    if (!token || !content || sending) return;
    setInput("");
    setToastError(null);
    setSending(true);

    const userMsg: ChatMessage = {
      id: `local-u-${Date.now()}`,
      role: "user",
      content,
      created_at: new Date().toISOString(),
    };
    const streamId = `local-a-${Date.now()}`;
    setMessages((prev) => [...prev, userMsg]);

    try {
      await streamChatMessage(
        token,
        { session_id: activeSessionId, message: content },
        (evt) => handleStreamEvent(evt, streamId),
      );
      await refreshSideState();
    } catch (err) {
      setToastError(
        err instanceof ApiError
          ? err.message
          : "Could not reach Genie. Please try again.",
      );
    } finally {
      setSending(false);
    }
  };

  const handleConfirmDecision = async (decision: "yes" | "no") => {
    if (!token || !activeSessionId || sending) return;
    setToastError(null);
    setSending(true);
    const streamId = `local-c-${Date.now()}`;
    try {
      await streamConfirmOrder(token, activeSessionId, decision, (evt) =>
        handleStreamEvent(evt, streamId),
      );
      if (decision === "no") {
        setPendingConf(null);
      }
      await refreshSideState();
    } catch (err) {
      setToastError(
        err instanceof ApiError ? err.message : "Confirmation request failed.",
      );
    } finally {
      setSending(false);
    }
  };

  const handleChangeCartQty = async (dishId: string, newQty: number) => {
    if (!token) return;
    setCartBusy(true);
    setToastError(null);
    try {
      const updated = await updateCartItem(token, dishId, Math.max(0, newQty));
      setCart(updated);
      setPendingConf(null);
    } catch (err) {
      setToastError(
        err instanceof ApiError ? err.message : "Could not update cart item.",
      );
    } finally {
      setCartBusy(false);
    }
  };

  const handleClearCart = async () => {
    if (!token) return;
    setCartBusy(true);
    setToastError(null);
    try {
      const emptied = await clearCart(token);
      setCart(emptied);
      setPendingConf(null);
    } catch (err) {
      setToastError(
        err instanceof ApiError ? err.message : "Could not clear cart.",
      );
    } finally {
      setCartBusy(false);
    }
  };

  const handleManualPreview = async () => {
    if (!token || sending) return;
    await sendMessage("preview my cart");
  };

  const handleCancelOrder = async (orderId: string) => {
    if (!token) return;
    setCancellingId(orderId);
    setToastError(null);
    try {
      const cancelled = await cancelOrder(token, orderId);
      setOrders((prev) =>
        prev.map((o) => (o.order_id === orderId ? cancelled : o)),
      );
      if (activeOrder?.order_id === orderId) {
        setActiveOrder(cancelled);
      }
    } catch (err) {
      setToastError(
        err instanceof ApiError ? err.message : "Could not cancel order.",
      );
    } finally {
      setCancellingId(null);
    }
  };

  const handleAddSuggestion = async (dishId: string) => {
    if (!token || cartBusy || sending) return;
    setCartBusy(true);
    setToastError(null);
    try {
      const updated = await updateCartItem(token, dishId, 1);
      setCart(updated);
      setPendingConf(null);
      setRightTab("cart");
      setMobileView("cart");
    } catch (err) {
      setToastError(
        err instanceof ApiError
          ? err.message
          : "Could not add suggested dish to cart.",
      );
    } finally {
      setCartBusy(false);
    }
  };

  const handleReorderUsual = async () => {
    if (!token || !usual?.can_reorder || !usual.items_safe?.length) return;
    setCartBusy(true);
    setToastError(null);
    try {
      let latestCart: CartSnapshot | null = null;
      for (const item of usual.items_safe) {
        latestCart = await updateCartItem(token, item.dish_id, item.quantity);
      }
      if (latestCart) {
        setCart(latestCart);
        setRightTab("cart");
        setMobileView("cart");
      }
      setPendingConf(null);
    } catch (err) {
      setToastError(
        err instanceof ApiError
          ? err.message
          : "Could not add usual items to cart.",
      );
    } finally {
      setCartBusy(false);
    }
  };

  const cartItemCount = useMemo(
    () => (cart?.items || []).reduce((sum, item) => sum + item.quantity, 0),
    [cart],
  );

  if (booting) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-[var(--bg)]">
        <div className="flex items-center gap-3 text-sm font-semibold text-[var(--ink-muted)]">
          <Loader2 className="h-5 w-5 animate-spin text-[var(--accent)]" />
          Loading Twiggy Genie…
        </div>
      </div>
    );
  }

  if (!token || !profile) {
    return <AuthScreen onAuthenticated={handleAuthenticated} />;
  }

  return (
    <div className="flex h-dvh flex-col bg-[var(--bg)] overflow-hidden">
      {/* Top Header */}
      <header className="flex shrink-0 items-center justify-between gap-3 border-b border-[var(--border)] bg-[var(--surface)] px-4 py-3 sm:px-6">
        <div className="flex items-center gap-2.5 min-w-0">
          <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-[var(--accent)] text-white shadow-sm shadow-[#E85D04]/25">
            <Flame className="h-5 w-5" />
          </div>
          <div className="min-w-0">
            <div className="flex items-center gap-2">
              <span className="font-extrabold tracking-tight text-sm sm:text-base">
                Twiggy Genie
              </span>
              <span className="hidden sm:inline-flex items-center gap-1 rounded-full bg-[var(--safe-bg)] px-2 py-0.5 text-[10px] font-bold text-[var(--safe)]">
                <ShieldCheck className="h-3 w-3" />
                MCP
              </span>
            </div>
            <div className="truncate text-[11px] text-[var(--ink-muted)]">
              {profile.city} · {profile.diet}
              {profile.allergens.length > 0
                ? ` · no ${profile.allergens.join(", ")}`
                : ""}
            </div>
          </div>
        </div>

        <div className="flex items-center gap-1.5 sm:gap-2 shrink-0">
          {ttsSupported && (
            <button
              type="button"
              onClick={() => setSpeakReplies((prev) => !prev)}
              className={`inline-flex items-center gap-1.5 rounded-xl border px-2.5 py-2 text-xs font-semibold transition ${
                speakReplies
                  ? "border-[var(--accent)] bg-[#FFF1E6] text-[var(--accent)]"
                  : "border-[var(--border)] bg-[var(--bg)] text-[var(--ink-muted)] hover:bg-[var(--surface-muted)]"
              }`}
              title={speakReplies ? "Mute Genie voice" : "Read replies aloud"}
              aria-label={speakReplies ? "Mute Genie voice" : "Read replies aloud"}
            >
              {speakReplies ? (
                <Volume2 className="h-3.5 w-3.5" />
              ) : (
                <VolumeX className="h-3.5 w-3.5" />
              )}
              <span className="hidden sm:inline">
                {speakReplies ? "Voice on" : "Read aloud"}
              </span>
            </button>
          )}
          <Link
            href="/group"
            className="inline-flex items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--bg)] px-2.5 py-2 text-xs font-semibold hover:bg-[var(--surface-muted)]"
            title="Group orders"
          >
            <Users className="h-3.5 w-3.5" />
            <span className="hidden md:inline">Group</span>
          </Link>
          <Link
            href="/ops"
            className="inline-flex items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--bg)] px-2.5 py-2 text-xs font-semibold hover:bg-[var(--surface-muted)]"
            title="Live ops dashboard"
          >
            <Activity className="h-3.5 w-3.5" />
            <span className="hidden md:inline">Ops</span>
          </Link>
          <button
            type="button"
            onClick={() => setShowOrdersDrawer(true)}
            className="inline-flex items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--bg)] px-2.5 py-2 text-xs font-semibold hover:bg-[var(--surface-muted)]"
          >
            <History className="h-3.5 w-3.5" />
            <span className="hidden sm:inline">Orders</span>
            {orders.length > 0 && (
              <span className="rounded-full bg-[var(--surface-muted)] px-1.5 text-[10px]">
                {orders.length}
              </span>
            )}
          </button>
          <button
            type="button"
            onClick={() => setShowProfile(true)}
            className="inline-flex items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--bg)] px-2.5 py-2 text-xs font-semibold hover:bg-[var(--surface-muted)]"
          >
            <UserIcon className="h-3.5 w-3.5" />
            <span className="hidden sm:inline">Profile</span>
          </button>
          <button
            type="button"
            onClick={() => setShowLogoutConfirm(true)}
            className="inline-flex items-center justify-center rounded-xl border border-[var(--border)] p-2 text-[var(--ink-muted)] hover:bg-[var(--danger-bg)] hover:text-[var(--danger)]"
            title="Sign out"
            aria-label="Sign out"
          >
            <LogOut className="h-4 w-4" />
          </button>
        </div>
      </header>

      {/* Main Content */}
      <div className="flex flex-1 min-h-0 overflow-hidden">
        {/* Desktop Left Session Rail */}
        <aside className="hidden xl:flex w-60 shrink-0 flex-col border-r border-[var(--border)] bg-[var(--surface)]/60 p-3">
          <button
            type="button"
            onClick={startNewChat}
            className="mb-3 flex w-full items-center justify-center gap-2 rounded-xl bg-[#1C1917] px-3 py-2.5 text-xs font-bold text-white hover:bg-[#292524]"
          >
            <Plus className="h-4 w-4" />
            New order chat
          </button>
          <div className="text-[10px] font-bold uppercase tracking-wider text-[var(--ink-muted)] px-2 mb-1.5">
            Conversations
          </div>
          <div className="flex-1 overflow-y-auto space-y-1">
            {sessions.length === 0 ? (
              <p className="px-2 py-3 text-xs text-[var(--ink-muted)]">
                Your chats appear here.
              </p>
            ) : (
              sessions.map((s) => (
                <button
                  key={s.session_id}
                  type="button"
                  onClick={() => openSession(s.session_id)}
                  className={`w-full truncate rounded-xl px-3 py-2 text-left text-xs font-medium transition ${
                    activeSessionId === s.session_id
                      ? "bg-[#FFF1E6] text-[var(--accent)] font-semibold"
                      : "text-[var(--ink-muted)] hover:bg-[var(--surface-muted)] hover:text-[var(--ink)]"
                  }`}
                >
                  {s.title || "Order chat"}
                </button>
              ))
            )}
          </div>
        </aside>

        {/* Center Chat Pane */}
        <main
          className={`flex flex-1 min-w-0 flex-col ${
            mobileView === "chat" ? "flex" : "hidden lg:flex"
          }`}
        >
          {toastError && (
            <div className="mx-4 mt-3 flex items-center justify-between gap-2 rounded-xl border border-[#FECACA] bg-[var(--danger-bg)] px-3.5 py-2 text-xs font-medium text-[var(--danger)]">
              <span className="flex items-center gap-2">
                <AlertTriangle className="h-4 w-4 shrink-0" />
                {toastError}
              </span>
              <button
                type="button"
                onClick={() => setToastError(null)}
                className="font-bold hover:underline"
              >
                Dismiss
              </button>
            </div>
          )}

          <div className="flex-1 overflow-y-auto px-4 py-5 sm:px-6">
            <div className="mx-auto max-w-2xl space-y-4">
              {messages.length === 0 && (
                <div className="py-8 sm:py-12 text-center">
                  <div className="mx-auto mb-4 flex h-14 w-14 items-center justify-center rounded-2xl bg-[#FFF1E6] text-[var(--accent)]">
                    <Sparkles className="h-7 w-7" />
                  </div>
                  <h2 className="text-xl sm:text-2xl font-extrabold tracking-tight">
                    What are you craving, {profile.name.split(" ")[0]}?
                  </h2>
                  <p className="mx-auto mt-2 max-w-md text-sm text-[var(--ink-muted)]">
                    Tell Genie your mood, spice level, budget, or time limit.
                    Your <strong className="text-[var(--ink)]">{profile.diet}</strong>{" "}
                    diet and allergen rules are always enforced in code.
                  </p>
                  <div className="mt-6 flex flex-wrap justify-center gap-2">
                    {SUGGESTED_PROMPTS.map((prompt) => (
                      <button
                        key={prompt}
                        type="button"
                        onClick={() => sendMessage(prompt)}
                        className="rounded-full border border-[var(--border)] bg-[var(--surface)] px-3.5 py-2 text-xs font-medium text-[var(--ink)] shadow-2xs transition hover:border-[var(--accent)] hover:text-[var(--accent)]"
                      >
                        {prompt}
                      </button>
                    ))}
                  </div>
                  {suggestions && suggestions.suggestions.length > 0 && (
                    <div className="mx-auto mt-6 max-w-xl rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-4 text-left shadow-2xs">
                      <div className="flex items-center justify-between gap-2 mb-3">
                        <div className="flex items-center gap-2">
                          {suggestions.weather?.condition === "rainy" ? (
                            <CloudRain className="h-4 w-4 text-[var(--accent)]" />
                          ) : suggestions.weather?.condition === "hot" ? (
                            <Sun className="h-4 w-4 text-[var(--accent)]" />
                          ) : (
                            <Clock className="h-4 w-4 text-[var(--accent)]" />
                          )}
                          <span className="text-xs font-bold uppercase tracking-wider text-[var(--accent)]">
                            {suggestions.reason}
                          </span>
                        </div>
                        {suggestions.weather?.temperature_c != null && (
                          <span className="font-mono-code text-[11px] text-[var(--ink-muted)]">
                            {Math.round(suggestions.weather.temperature_c)}°C
                          </span>
                        )}
                      </div>
                      <div className="grid gap-2 sm:grid-cols-3">
                        {suggestions.suggestions.map((dish) => (
                          <div
                            key={dish.dish_id}
                            className="flex flex-col justify-between rounded-xl border border-[var(--border)] bg-[var(--bg)] p-2.5"
                          >
                            <div>
                              <div className="text-xs font-bold leading-snug line-clamp-2">
                                {dish.name}
                              </div>
                              <div className="mt-0.5 truncate text-[10px] text-[var(--ink-muted)]">
                                {dish.restaurant_name} · ~{dish.eta_minutes}m
                              </div>
                            </div>
                            <div className="mt-2 flex items-center justify-between gap-1">
                              <span className="text-xs font-extrabold">
                                ₹{dish.price}
                              </span>
                              <button
                                type="button"
                                disabled={cartBusy || sending}
                                onClick={() => handleAddSuggestion(dish.dish_id)}
                                className="rounded-lg bg-[#1C1917] px-2 py-1 text-[10px] font-bold text-white hover:bg-[#292524] disabled:opacity-50"
                              >
                                + Add
                              </button>
                            </div>
                          </div>
                        ))}
                      </div>
                      <p className="mt-2 text-[10px] text-[var(--ink-muted)]">
                        Filtered by your {suggestions.effective_diet} diet
                        {suggestions.excluded_allergens.length > 0
                          ? ` & no ${suggestions.excluded_allergens.join(", ")}`
                          : ""}
                        . Adding goes to your cart for preview &amp; confirmation.
                      </p>
                    </div>
                  )}
                  {usual?.found && usual.restaurant && (
                    <div className="mx-auto mt-6 max-w-md rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-4 text-left shadow-2xs">
                      <div className="flex items-start justify-between gap-2">
                        <div>
                          <div className="text-[10px] font-bold uppercase tracking-wider text-[var(--accent)]">
                            Your usual ({usual.order_count} past order
                            {(usual.order_count || 0) === 1 ? "" : "s"})
                          </div>
                          <div className="text-sm font-bold">
                            {usual.restaurant.name}
                          </div>
                        </div>
                        {typeof usual.estimated_total === "number" &&
                          usual.can_reorder && (
                            <span className="text-sm font-extrabold">
                              ₹{usual.estimated_total}
                            </span>
                          )}
                      </div>
                      {!usual.is_open_for_order && usual.closed_reason && (
                        <p className="mt-2 text-xs text-[var(--danger)]">
                          Closed: {usual.closed_reason.message}
                        </p>
                      )}
                      <div className="mt-2 space-y-1 text-xs">
                        {usual.items_safe?.map((item) => (
                          <div
                            key={item.dish_id}
                            className="flex justify-between text-[var(--ink-muted)]"
                          >
                            <span>
                              {item.quantity}x {item.name} ({item.dish_id})
                            </span>
                            <span className="font-semibold text-[var(--ink)]">
                              ₹{item.line_total}
                            </span>
                          </div>
                        ))}
                        {usual.items_blocked?.map((item) => (
                          <div
                            key={item.dish_id}
                            className="rounded-lg bg-[var(--danger-bg)] px-2 py-1 text-[11px] text-[var(--danger)]"
                          >
                            Blocked: {item.name} — {item.reason?.message}
                          </div>
                        ))}
                      </div>
                      {usual.can_reorder && (
                        <button
                          type="button"
                          disabled={cartBusy || sending}
                          onClick={handleReorderUsual}
                          className="mt-3 w-full rounded-xl bg-[#1C1917] px-3 py-2 text-xs font-bold text-white hover:bg-[#292524] disabled:opacity-50"
                        >
                          Add safe items to cart (review before ordering)
                        </button>
                      )}
                    </div>
                  )}
                </div>
              )}

              {messages.map((msg) => (
                <div
                  key={msg.id}
                  className={`flex ${
                    msg.role === "user" ? "justify-end" : "justify-start"
                  }`}
                >
                  <div
                    className={`max-w-[88%] sm:max-w-[80%] rounded-2xl px-4 py-3 shadow-2xs ${
                      msg.role === "user"
                        ? "bg-[#1C1917] text-[#FAF7F2]"
                        : "border border-[var(--border)] bg-[var(--surface)] text-[var(--ink)]"
                    }`}
                  >
                    {msg.role === "assistant" && (
                      <div className="mb-1 flex items-center gap-1.5 text-[10px] font-bold uppercase tracking-wider text-[var(--accent)]">
                        <Flame className="h-3 w-3" />
                        Genie
                      </div>
                    )}
                    {msg.role === "user" ? (
                      <p className="text-sm leading-relaxed whitespace-pre-wrap">
                        {msg.content}
                      </p>
                    ) : (
                      renderMessageText(msg.content)
                    )}
                  </div>
                </div>
              ))}

              {sending && (
                <div className="flex justify-start">
                  <div className="inline-flex items-center gap-2 rounded-2xl border border-[var(--border)] bg-[var(--surface)] px-4 py-3 text-xs font-medium text-[var(--ink-muted)]">
                    <Loader2 className="h-4 w-4 animate-spin text-[var(--accent)]" />
                    Thinking &amp; calling MCP tools…
                  </div>
                </div>
              )}

              {/* Inline Order Preview & Explicit Confirm Card */}
              {pendingConf && !sending && (
                <div
                  className={`rounded-3xl border-2 p-4 sm:p-5 shadow-md ${
                    pendingConf.requires_extra_confirmation
                      ? "border-[var(--danger)]/50 bg-[#FFFBFB]"
                      : "border-[var(--accent)]/60 bg-[var(--surface)]"
                  }`}
                >
                  <div className="flex items-start justify-between gap-2">
                    <div>
                      <div className="flex items-center gap-2">
                        <CheckCircle2
                          className={`h-4 w-4 ${
                            pendingConf.requires_extra_confirmation
                              ? "text-[var(--danger)]"
                              : "text-[var(--accent)]"
                          }`}
                        />
                        <span className="text-sm font-extrabold">
                          {pendingConf.step === 2
                            ? "Final high-value confirmation (> ₹2,000)"
                            : "Confirm your order"}
                        </span>
                      </div>
                      <div className="font-mono-code mt-0.5 text-[10px] text-[var(--ink-muted)]">
                        {pendingConf.confirmation_id}
                      </div>
                    </div>
                    <div className="text-right">
                      <div className="text-lg font-extrabold">
                        ₹{pendingConf.total}
                      </div>
                      {pendingConf.preview && (
                        <div className="inline-flex items-center gap-1 text-[11px] text-[var(--ink-muted)]">
                          <Clock className="h-3 w-3" />~
                          {pendingConf.preview.eta_minutes}m
                        </div>
                      )}
                    </div>
                  </div>

                  {pendingConf.preview && (
                    <div className="mt-3 rounded-2xl bg-[var(--bg)] p-3 space-y-1.5 border border-[var(--border)]">
                      <div className="text-xs font-bold">
                        {pendingConf.preview.restaurant.name}
                      </div>
                      {pendingConf.preview.items.map((item) => (
                        <div
                          key={item.dish_id}
                          className="flex justify-between text-xs text-[var(--ink-muted)]"
                        >
                          <span>
                            {item.quantity}x {item.dish_name}{" "}
                            <span className="font-mono-code text-[10px]">
                              ({item.dish_id})
                            </span>
                          </span>
                          <span className="font-semibold text-[var(--ink)]">
                            ₹{item.line_total}
                          </span>
                        </div>
                      ))}
                      {pendingConf.preview.budget_warning && (
                        <div className="mt-1.5 flex items-start gap-1.5 text-[11px] text-[var(--warn)]">
                          <AlertTriangle className="h-3.5 w-3.5 shrink-0 mt-0.5" />
                          {pendingConf.preview.budget_warning.message}
                        </div>
                      )}
                    </div>
                  )}

                  <div className="mt-3.5 flex flex-col sm:flex-row gap-2">
                    <button
                      type="button"
                      onClick={() => handleConfirmDecision("yes")}
                      className={`flex-1 rounded-xl px-4 py-2.5 text-sm font-bold text-white shadow-sm transition ${
                        pendingConf.requires_extra_confirmation &&
                        pendingConf.step === 2
                          ? "bg-[var(--danger)] hover:bg-[#991B1B]"
                          : "bg-[var(--safe)] hover:bg-[#166534]"
                      }`}
                    >
                      {pendingConf.step === 2
                        ? `Yes, place ₹${pendingConf.total} order`
                        : pendingConf.requires_extra_confirmation
                          ? `Continue to final check (₹${pendingConf.total})`
                          : `Confirm & place order (₹${pendingConf.total})`}
                    </button>
                    <button
                      type="button"
                      onClick={() => handleConfirmDecision("no")}
                      className="rounded-xl border border-[var(--border)] bg-white px-4 py-2.5 text-sm font-semibold text-[var(--ink-muted)] hover:bg-[var(--surface-muted)]"
                    >
                      Not now
                    </button>
                  </div>
                </div>
              )}

              <div ref={chatEndRef} />
            </div>
          </div>

          {/* Chat Composer */}
          <div className="shrink-0 border-t border-[var(--border)] bg-[var(--surface)] px-4 py-3 sm:px-6">
            <form
              onSubmit={(e) => {
                e.preventDefault();
                sendMessage();
              }}
              className="mx-auto flex max-w-2xl items-center gap-2"
            >
              <button
                type="button"
                onClick={startNewChat}
                className="xl:hidden shrink-0 rounded-xl border border-[var(--border)] p-2.5 text-[var(--ink-muted)] hover:bg-[var(--surface-muted)]"
                title="New chat"
                aria-label="New chat"
              >
                <Plus className="h-4 w-4" />
              </button>
              <input
                type="text"
                value={input}
                onChange={(e) => setInput(e.target.value)}
                placeholder={
                  listening
                    ? "Listening (en-IN)… speak now"
                    : 'Ask Genie… e.g. "spicy veg under ₹300, no peanuts"'
                }
                className="flex-1 rounded-2xl border border-[var(--border)] bg-[var(--bg)] px-4 py-3 text-sm outline-none focus:border-[var(--accent)] focus:ring-2 focus:ring-[var(--accent)]/15"
              />
              {speechSupported && (
                <button
                  type="button"
                  onClick={toggleListening}
                  disabled={sending}
                  className={`flex h-11 w-11 shrink-0 items-center justify-center rounded-2xl border transition disabled:opacity-50 ${
                    listening
                      ? "border-[var(--danger)] bg-[var(--danger-bg)] text-[var(--danger)] animate-pulse"
                      : "border-[var(--border)] bg-[var(--bg)] text-[var(--ink-muted)] hover:border-[var(--accent)] hover:text-[var(--accent)]"
                  }`}
                  title={listening ? "Stop listening" : "Voice input (en-IN)"}
                  aria-label={listening ? "Stop listening" : "Voice input"}
                >
                  {listening ? (
                    <MicOff className="h-4 w-4" />
                  ) : (
                    <Mic className="h-4 w-4" />
                  )}
                </button>
              )}
              <button
                type="submit"
                disabled={sending || !input.trim()}
                className="flex h-11 w-11 shrink-0 items-center justify-center rounded-2xl bg-[var(--accent)] text-white shadow-sm shadow-[#E85D04]/25 transition hover:bg-[var(--accent-hover)] disabled:opacity-50"
                aria-label="Send message"
              >
                <Send className="h-4 w-4" />
              </button>
            </form>
            {(!speechSupported || voiceNote || listening) && (
              <p className="mx-auto mt-1.5 max-w-2xl text-[11px] text-[var(--ink-muted)] px-1">
                {!speechSupported
                  ? "Voice input isn't supported in this browser — type your order instead."
                  : voiceNote
                    ? voiceNote
                    : "Listening in en-IN. Review the text in the box, then press Send. Voice never skips order confirmation."}
              </p>
            )}
          </div>
        </main>

        {/* Desktop Right Rail (Cart / Trace / Order) */}
        <aside className="hidden lg:flex w-[360px] shrink-0 flex-col border-l border-[var(--border)] bg-[var(--surface)]/70">
          <div className="grid grid-cols-3 border-b border-[var(--border)] bg-[var(--surface)] p-1.5 gap-1">
            <button
              type="button"
              onClick={() => setRightTab("cart")}
              className={`flex items-center justify-center gap-1.5 rounded-xl py-2 text-xs font-bold transition ${
                rightTab === "cart"
                  ? "bg-[#FFF1E6] text-[var(--accent)]"
                  : "text-[var(--ink-muted)] hover:bg-[var(--bg)]"
              }`}
            >
              <ShoppingBag className="h-3.5 w-3.5" />
              Cart {cartItemCount > 0 ? `(${cartItemCount})` : ""}
            </button>
            <button
              type="button"
              onClick={() => setRightTab("trace")}
              className={`flex items-center justify-center gap-1.5 rounded-xl py-2 text-xs font-bold transition ${
                rightTab === "trace"
                  ? "bg-[#FFF1E6] text-[var(--accent)]"
                  : "text-[var(--ink-muted)] hover:bg-[var(--bg)]"
              }`}
            >
              <Terminal className="h-3.5 w-3.5" />
              Trace {trace.length > 0 ? `(${trace.length})` : ""}
            </button>
            <button
              type="button"
              onClick={() => setRightTab("order")}
              className={`flex items-center justify-center gap-1.5 rounded-xl py-2 text-xs font-bold transition ${
                rightTab === "order"
                  ? "bg-[#FFF1E6] text-[var(--accent)]"
                  : "text-[var(--ink-muted)] hover:bg-[var(--bg)]"
              }`}
            >
              <Clock className="h-3.5 w-3.5" />
              Order
            </button>
          </div>

          <div className="flex-1 overflow-y-auto p-4">
            {rightTab === "cart" && (
              <CartPanel
                cart={cart}
                sessionConstraints={sessionConstraints}
                busy={cartBusy || sending}
                onChangeQty={handleChangeCartQty}
                onClearCart={handleClearCart}
                onPreview={handleManualPreview}
              />
            )}
            {rightTab === "trace" && <ToolTracePanel entries={trace} compact />}
            {rightTab === "order" &&
              (activeOrder ? (
                <OrderTimeline
                  order={activeOrder}
                  cancelling={cancellingId === activeOrder.order_id}
                  onCancel={handleCancelOrder}
                />
              ) : (
                <div className="rounded-2xl border border-dashed border-[var(--border)] bg-[var(--bg)] p-6 text-center text-xs text-[var(--ink-muted)]">
                  No active order yet. Confirm a preview to see live status
                  updates here.
                </div>
              ))}
          </div>
        </aside>

        {/* Mobile Secondary Views */}
        {mobileView !== "chat" && (
          <div className="flex-1 overflow-y-auto p-4 lg:hidden">
            {mobileView === "cart" && (
              <CartPanel
                cart={cart}
                sessionConstraints={sessionConstraints}
                busy={cartBusy || sending}
                onChangeQty={handleChangeCartQty}
                onClearCart={handleClearCart}
                onPreview={() => {
                  setMobileView("chat");
                  handleManualPreview();
                }}
              />
            )}
            {mobileView === "trace" && <ToolTracePanel entries={trace} />}
            {mobileView === "order" &&
              (activeOrder ? (
                <OrderTimeline
                  order={activeOrder}
                  cancelling={cancellingId === activeOrder.order_id}
                  onCancel={handleCancelOrder}
                />
              ) : (
                <div className="rounded-2xl border border-dashed border-[var(--border)] bg-[var(--surface)] p-6 text-center text-sm text-[var(--ink-muted)]">
                  No orders yet.
                </div>
              ))}
          </div>
        )}
      </div>

      {/* Mobile Bottom Nav */}
      <nav className="grid grid-cols-4 shrink-0 border-t border-[var(--border)] bg-[var(--surface)] lg:hidden">
        {(
          [
            { key: "chat", label: "Chat", icon: MessageSquare },
            {
              key: "cart",
              label: cartItemCount > 0 ? `Cart (${cartItemCount})` : "Cart",
              icon: ShoppingBag,
            },
            {
              key: "trace",
              label: trace.length > 0 ? `Trace (${trace.length})` : "Trace",
              icon: Terminal,
            },
            { key: "order", label: "Order", icon: Clock },
          ] as const
        ).map((tab) => {
          const Icon = tab.icon;
          const active = mobileView === tab.key;
          return (
            <button
              key={tab.key}
              type="button"
              onClick={() => setMobileView(tab.key)}
              className={`flex flex-col items-center gap-0.5 py-2.5 text-[11px] font-semibold ${
                active ? "text-[var(--accent)]" : "text-[var(--ink-muted)]"
              }`}
            >
              <Icon className="h-4 w-4" />
              {tab.label}
            </button>
          );
        })}
      </nav>

      {showProfile && (
        <ProfileModal
          token={token}
          profile={profile}
          onClose={() => setShowProfile(false)}
          onUpdated={async (updatedProfile) => {
            setProfile(updatedProfile);
            if (token) {
              const [u, sg] = await Promise.all([
                fetchUsualOrder(token).catch(() => null),
                fetchSuggestions(token).catch(() => null),
              ]);
              setUsual(u);
              setSuggestions(sg);
            }
          }}
        />
      )}

      {showOrdersDrawer && (
        <OrdersDrawer
          orders={orders}
          cancellingId={cancellingId}
          onCancel={handleCancelOrder}
          onClose={() => setShowOrdersDrawer(false)}
        />
      )}

      {showLogoutConfirm && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-4 backdrop-blur-xs"
          onClick={() => setShowLogoutConfirm(false)}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="logout-dialog-title"
            onClick={(e) => e.stopPropagation()}
            className="w-full max-w-sm rounded-3xl border border-[var(--border)] bg-[var(--surface)] p-6 shadow-2xl"
          >
            <h2
              id="logout-dialog-title"
              className="text-base font-bold text-[var(--ink)]"
            >
              Are you sure you want to log out?
            </h2>
            <div className="mt-5 flex flex-col-reverse gap-2 sm:flex-row sm:justify-end">
              <button
                type="button"
                autoFocus
                onClick={() => setShowLogoutConfirm(false)}
                className="w-full rounded-xl border border-[var(--border)] bg-[var(--bg)] px-4 py-2 text-sm font-semibold text-[var(--ink)] hover:bg-[var(--surface-muted)] sm:w-auto"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={() => {
                  setShowLogoutConfirm(false);
                  void handleLogout();
                }}
                className="w-full rounded-xl bg-[var(--danger)] px-4 py-2 text-sm font-bold text-white hover:opacity-90 sm:w-auto"
              >
                Log out
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
