export type DietType = "veg" | "jain" | "eggetarian" | "nonveg";

export const SUPPORTED_CITIES = [
  "Bengaluru",
  "Mumbai",
  "Delhi",
  "Hyderabad",
  "Pune",
  "Chennai",
] as const;

export const TRACKED_ALLERGENS = [
  "dairy",
  "gluten",
  "soy",
  "peanut",
  "tree_nut",
  "egg",
  "shellfish",
] as const;

export interface Profile {
  user_id: string;
  email: string;
  name: string;
  is_admin: boolean;
  address: string;
  lat: number;
  lng: number;
  city: string;
  diet: DietType;
  allergens: string[];
  budget: number | null;
}

export interface AuthResponse {
  token: string;
  expires_at: string;
  profile: Profile;
}

export interface RestaurantSummary {
  id: string;
  name: string;
  city: string;
  cuisine: string;
  rating: number;
  open_hours: string;
  is_open: boolean;
  price_band: number;
  eta_minutes?: number;
}

export interface CartItem {
  dish_id: string;
  name: string;
  unit_price: number;
  quantity: number;
  line_total: number;
  veg_type: string;
  jain_friendly: boolean;
  spice_level: number;
  allergens: string[] | null;
}

export interface CartConstraints {
  effective_diet: DietType;
  excluded_allergens: string[];
  max_total: number | null;
  profile_budget: number | null;
}

export interface WarningNotice {
  code: string;
  message: string;
  total?: number;
  profile_budget?: number;
}

export interface CartSnapshot {
  cart_id?: string;
  restaurant?: RestaurantSummary | null;
  items: CartItem[];
  subtotal?: number;
  delivery_fee?: number;
  tax?: number;
  total: number;
  eta_minutes?: number | null;
  constraints?: CartConstraints;
  requires_extra_confirmation?: boolean;
  warnings?: WarningNotice[];
}

export interface PreviewItem {
  dish_id: string;
  dish_name: string;
  unit_price: number;
  quantity: number;
  line_total: number;
}

export interface PreviewData {
  confirmation_id: string;
  restaurant: RestaurantSummary;
  items: PreviewItem[];
  subtotal: number;
  delivery_fee: number;
  tax: number;
  total: number;
  eta_minutes: number;
  address: { address: string; city: string; lat: number; lng: number };
  expires_at: string;
  requires_extra_confirmation: boolean;
  high_value_threshold: number;
  budget_warning: WarningNotice | null;
}

export interface OrderStatusEntry {
  status: string;
  note: string | null;
  changed_at: string;
}

export interface Order {
  order_id: string;
  confirmation_id: string;
  status:
    | "PLACED"
    | "ACCEPTED"
    | "PREPARING"
    | "OUT_FOR_DELIVERY"
    | "DELIVERED"
    | "CANCELLED";
  restaurant: RestaurantSummary;
  items: PreviewItem[];
  subtotal: number;
  delivery_fee: number;
  tax: number;
  total: number;
  eta_minutes: number;
  address: { address: string; city: string; lat: number; lng: number };
  can_cancel: boolean;
  status_history: OrderStatusEntry[];
  created_at: string;
  updated_at: string;
}

export interface ToolTraceEntry {
  id: string;
  name: string;
  arguments: Record<string, unknown>;
  result?: {
    ok: boolean;
    data?: unknown;
    error?: {
      code: string;
      message: string;
      suggested_next_step?: string;
    };
  };
  latency_ms?: number;
  pending?: boolean;
}

export interface PendingConfirmationState {
  confirmation_id: string;
  total: number;
  requires_extra_confirmation: boolean;
  step: number;
  preview?: PreviewData;
}

export interface SessionConstraints {
  diet_override: DietType | null;
  excluded_allergens: string[];
  max_total: number | null;
}

export interface ChatSessionSummary {
  session_id: string;
  title: string | null;
  constraints: SessionConstraints;
  pending_confirmation: {
    confirmation_id: string;
    total: number;
    requires_extra_confirmation: boolean;
    awaiting_high_value_confirm: boolean;
  } | null;
  created_at: string;
  updated_at: string;
}

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  metadata?: {
    tool_trace?: Array<{
      name: string;
      arguments: Record<string, unknown>;
      result?: ToolTraceEntry["result"];
      latency_ms?: number;
    }>;
    preview?: PreviewData | null;
    high_value_step?: number;
  } | null;
  created_at: string;
}

export interface ChatSessionDetail extends ChatSessionSummary {
  messages: ChatMessage[];
}

export interface StreamEvent {
  event: string;
  data: Record<string, unknown>;
}

export interface UsualOrderItem {
  dish_id: string;
  name: string;
  quantity: number;
  unit_price?: number;
  line_total?: number;
  reason?: {
    code: string;
    message: string;
    suggested_next_step?: string;
  };
}

export interface UsualOrderResponse {
  found: boolean;
  message?: string;
  restaurant?: RestaurantSummary;
  order_count?: number;
  last_ordered_at?: string;
  is_open_for_order?: boolean;
  closed_reason?: { code: string; message: string } | null;
  items_safe?: UsualOrderItem[];
  items_blocked?: UsualOrderItem[];
  estimated_total?: number;
  can_reorder?: boolean;
}

export interface SuggestionItem {
  dish_id: string;
  name: string;
  restaurant_id: string;
  restaurant_name: string;
  cuisine: string;
  price: number;
  spice_level: number;
  veg_type: string;
  jain_friendly: boolean;
  allergens: string[];
  rating: number;
  eta_minutes: number;
}

export interface SuggestionsResponse {
  reason: string;
  time_slot: string;
  weather_used: boolean;
  weather: {
    condition: "rainy" | "cool" | "hot" | "pleasant";
    temperature_c: number | null;
    precipitation_mm: number;
    weather_code: number | null;
  } | null;
  city: string;
  effective_diet: DietType;
  excluded_allergens: string[];
  max_price_applied: number | null;
  suggestions: SuggestionItem[];
}
