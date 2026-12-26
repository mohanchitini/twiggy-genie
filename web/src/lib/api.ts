import type {
  AuthResponse,
  CartSnapshot,
  ChatSessionDetail,
  ChatSessionSummary,
  DietType,
  Order,
  PreviewData,
  Profile,
  StreamEvent,
  SuggestionsResponse,
  UsualOrderResponse,
} from "./types";

export const API_BASE_URL = (
  process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000"
).replace(/\/+$/, "");

const TOKEN_STORAGE_KEY = "twiggy_genie_token";
const ADMIN_TOKEN_STORAGE_KEY = "twiggy_ops_admin_token";

function clearLegacyLocalKey(key: string): void {
  try {
    window.localStorage.removeItem(key);
  } catch {
    // ignore storage errors
  }
}

export function getStoredToken(): string | null {
  if (typeof window === "undefined") return null;
  clearLegacyLocalKey(TOKEN_STORAGE_KEY);
  try {
    return window.sessionStorage.getItem(TOKEN_STORAGE_KEY);
  } catch {
    return null;
  }
}

export function setStoredToken(token: string | null): void {
  if (typeof window === "undefined") return;
  clearLegacyLocalKey(TOKEN_STORAGE_KEY);
  try {
    if (token) window.sessionStorage.setItem(TOKEN_STORAGE_KEY, token);
    else window.sessionStorage.removeItem(TOKEN_STORAGE_KEY);
  } catch {
    // ignore storage errors
  }
}

export function getStoredAdminToken(): string | null {
  if (typeof window === "undefined") return null;
  clearLegacyLocalKey(ADMIN_TOKEN_STORAGE_KEY);
  try {
    return window.sessionStorage.getItem(ADMIN_TOKEN_STORAGE_KEY);
  } catch {
    return null;
  }
}

export function setStoredAdminToken(token: string | null): void {
  if (typeof window === "undefined") return;
  clearLegacyLocalKey(ADMIN_TOKEN_STORAGE_KEY);
  try {
    if (token) window.sessionStorage.setItem(ADMIN_TOKEN_STORAGE_KEY, token);
    else window.sessionStorage.removeItem(ADMIN_TOKEN_STORAGE_KEY);
  } catch {
    // ignore storage errors
  }
}

export class ApiError extends Error {
  status: number;
  code?: string;
  suggestedNextStep?: string;

  constructor(
    status: number,
    message: string,
    code?: string,
    suggestedNextStep?: string,
  ) {
    super(message);
    this.status = status;
    this.code = code;
    this.suggestedNextStep = suggestedNextStep;
  }
}

async function requestJson<T>(
  path: string,
  token: string | null,
  init: RequestInit = {},
): Promise<T> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(init.headers as Record<string, string> | undefined),
  };
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }
  const resp = await fetch(`${API_BASE_URL}${path}`, {
    ...init,
    headers,
    cache: "no-store",
  });
  if (!resp.ok) {
    let message = `Request failed (${resp.status})`;
    let code: string | undefined;
    let nextStep: string | undefined;
    try {
      const body = await resp.json();
      const detail = body?.detail;
      if (typeof detail === "string") {
        message = detail;
      } else if (detail && typeof detail === "object") {
        message = detail.message || message;
        code = detail.code;
        nextStep = detail.suggested_next_step;
      }
    } catch {
      // keep fallback message
    }
    throw new ApiError(resp.status, message, code, nextStep);
  }
  return (await resp.json()) as T;
}

export function signup(payload: {
  email: string;
  password: string;
  name: string;
  city: string;
  address?: string;
  diet: DietType;
  allergens: string[];
  budget?: number | null;
}): Promise<AuthResponse> {
  return requestJson<AuthResponse>("/api/auth/signup", null, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function login(email: string, password: string): Promise<AuthResponse> {
  return requestJson<AuthResponse>("/api/auth/login", null, {
    method: "POST",
    body: JSON.stringify({ email, password }),
  });
}

export function logout(token: string): Promise<{ ok: boolean }> {
  return requestJson<{ ok: boolean }>("/api/auth/logout", token, {
    method: "POST",
  });
}

export function fetchProfile(token: string): Promise<Profile> {
  return requestJson<Profile>("/api/profile", token);
}

export function updateProfile(
  token: string,
  payload: Partial<{
    name: string;
    address: string;
    city: string;
    diet: DietType;
    allergens: string[];
    budget: number | null;
  }>,
): Promise<Profile> {
  return requestJson<Profile>("/api/profile", token, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

export function fetchCart(token: string): Promise<CartSnapshot> {
  return requestJson<CartSnapshot>("/api/cart", token);
}

export function updateCartItem(
  token: string,
  dish_id: string,
  quantity: number,
): Promise<CartSnapshot> {
  return requestJson<CartSnapshot>("/api/cart/items", token, {
    method: "POST",
    body: JSON.stringify({ dish_id, quantity }),
  });
}

export function clearCart(token: string): Promise<CartSnapshot> {
  return requestJson<CartSnapshot>("/api/cart", token, {
    method: "DELETE",
  });
}

export function previewCartOrder(token: string): Promise<PreviewData> {
  return requestJson<PreviewData>("/api/cart/preview", token, {
    method: "POST",
  });
}

export function fetchOrders(token: string): Promise<Order[]> {
  return requestJson<Order[]>("/api/orders", token);
}

export function fetchOrder(token: string, orderId: string): Promise<Order> {
  return requestJson<Order>(`/api/orders/${encodeURIComponent(orderId)}`, token);
}

export function fetchUsualOrder(
  token: string,
  restaurant?: string,
): Promise<UsualOrderResponse> {
  const qs = restaurant ? `?restaurant=${encodeURIComponent(restaurant)}` : "";
  return requestJson<UsualOrderResponse>(`/api/orders/usual${qs}`, token);
}

export function fetchSuggestions(token: string): Promise<SuggestionsResponse> {
  return requestJson<SuggestionsResponse>("/api/suggestions", token);
}

export function cancelOrder(token: string, orderId: string): Promise<Order> {
  return requestJson<Order>(
    `/api/orders/${encodeURIComponent(orderId)}/cancel`,
    token,
    { method: "POST" },
  );
}

export function fetchSessions(token: string): Promise<ChatSessionSummary[]> {
  return requestJson<ChatSessionSummary[]>("/api/chat/sessions", token);
}

export function fetchSessionDetail(
  token: string,
  sessionId: string,
): Promise<ChatSessionDetail> {
  return requestJson<ChatSessionDetail>(
    `/api/chat/sessions/${encodeURIComponent(sessionId)}`,
    token,
  );
}

export function createSession(token: string): Promise<ChatSessionSummary> {
  return requestJson<ChatSessionSummary>("/api/chat/sessions", token, {
    method: "POST",
  });
}

async function consumeSseResponse(
  resp: Response,
  onEvent: (evt: StreamEvent) => void,
): Promise<void> {
  if (!resp.ok) {
    let message = `Stream failed (${resp.status})`;
    try {
      const body = await resp.json();
      message = body?.detail?.message || body?.detail || message;
    } catch {
      // ignore
    }
    throw new ApiError(resp.status, message);
  }
  const reader = resp.body?.getReader();
  if (!reader) {
    throw new ApiError(500, "No response stream available.");
  }

  const decoder = new TextDecoder();
  let buffer = "";

  const flushBlock = (block: string) => {
    let eventName = "message";
    const dataLines: string[] = [];
    for (const rawLine of block.split(/\r?\n/)) {
      if (rawLine.startsWith("event:")) {
        eventName = rawLine.slice(6).trim();
      } else if (rawLine.startsWith("data:")) {
        dataLines.push(rawLine.slice(5).trim());
      }
    }
    if (dataLines.length === 0) return;
    const rawData = dataLines.join("\n");
    try {
      const parsed = JSON.parse(rawData) as Record<string, unknown>;
      onEvent({ event: eventName, data: parsed });
    } catch {
      onEvent({ event: eventName, data: { text: rawData } });
    }
  };

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let idx: number;
    while ((idx = buffer.indexOf("\n\n")) !== -1) {
      const block = buffer.slice(0, idx);
      buffer = buffer.slice(idx + 2);
      if (block.trim()) flushBlock(block);
    }
  }
  if (buffer.trim()) flushBlock(buffer);
}

export async function streamChatMessage(
  token: string,
  payload: { session_id: string | null; message: string },
  onEvent: (evt: StreamEvent) => void,
): Promise<void> {
  const resp = await fetch(`${API_BASE_URL}/api/chat/message`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${token}`,
      Accept: "text/event-stream",
    },
    body: JSON.stringify(payload),
  });
  await consumeSseResponse(resp, onEvent);
}

export async function streamConfirmOrder(
  token: string,
  sessionId: string,
  decision: "yes" | "no",
  onEvent: (evt: StreamEvent) => void,
): Promise<void> {
  const resp = await fetch(
    `${API_BASE_URL}/api/chat/sessions/${encodeURIComponent(sessionId)}/confirm`,
    {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${token}`,
        Accept: "text/event-stream",
      },
      body: JSON.stringify({ decision }),
    },
  );
  await consumeSseResponse(resp, onEvent);
}

export async function streamOrderEvents(
  token: string,
  signal: AbortSignal,
  onEvent: (evt: StreamEvent) => void,
): Promise<void> {
  const resp = await fetch(`${API_BASE_URL}/api/events/stream`, {
    method: "GET",
    headers: {
      Authorization: `Bearer ${token}`,
      Accept: "text/event-stream",
    },
    signal,
    cache: "no-store",
  });
  await consumeSseResponse(resp, onEvent);
}
