import type { FinancingRecord } from "@/lib/financing";

// Company Types
export interface Company {
  id: number;
  name: string;
  slug?: string;
  ticker_symbol: string;
  exchange: string;
  description: string;
  website: string;
  headquarters_city: string;
  headquarters_country: string;
  ceo_name: string;
  is_active: boolean;
  created_at: string;
  updated_at: string;
  project_count?: number;
  presentation_url?: string | null;
  fact_sheet_url?: string | null;
  technical_report_url?: string | null;
  logo_url?: string | null;
  /** USD (backfill_market_cap); decimal string from DRF. The profile page
   *  shows price × shares in the listing currency instead. */
  market_cap_usd?: string | number | null;
  shares_outstanding?: number | null;
  /** Last stored close in the listing currency (daily price fetch). */
  current_price?: string | number | null;
  /** The US trading symbol and its market key (otcqx, otcqb, pink, otc,
   *  nyse_american, nyse, nasdaq), read from the company's own releases
   *  (backend core/us_listing.py); "" when none is stated. */
  us_symbol?: string | null;
  us_market?: string | null;
  /** 90-day open-market insider summary (list endpoint only); null when quiet. */
  insider_activity?: import("@/lib/insiders").InsiderActivitySummary | null;
  /** Detail endpoint only: whether the Management tab has anyone to show. */
  has_management?: boolean;
  /** Detail endpoint only: whether the Financial Statements tab has filings. */
  has_financial_filings?: boolean;
}

// Project Types
export interface Project {
  id: number;
  company: number;
  company_name?: string;
  company_ticker?: string;
  name: string;
  project_stage: string;
  primary_commodity: string;
  country: string;
  province_state: string;
  latitude: number | null;
  longitude: number | null;
  description: string;
  ownership_percentage: number;
  acquisition_date: string | null;
  last_drill_program: string | null;
  is_flagship: boolean;
  is_active: boolean;
  created_at: string;
  updated_at: string;
  resource_count?: number;
  total_resources_oz?: number;
}

// Resource Estimate Types
export interface ResourceEstimate {
  id: number;
  project: number;
  project_name?: string;
  category: "measured" | "indicated" | "inferred";
  commodity: string;
  tonnage: number;
  grade: number;
  grade_unit: string;
  contained_metal: number;
  metal_unit: string;
  report_date: string;
  is_current: boolean;
  created_at: string;
  updated_at: string;
}

// Economic Study Types
export interface EconomicStudy {
  id: number;
  project: number;
  project_name?: string;
  study_type: "scoping" | "pea" | "prefeasibility" | "feasibility";
  date_published: string;
  npv_5: number;
  npv_8: number;
  irr: number;
  payback_period: number;
  capex_initial: number;
  capex_sustaining: number;
  opex_per_tonne: number;
  mine_life_years: number;
  is_current: boolean;
  created_at: string;
  updated_at: string;
}

// Financing Types — what FinancingSerializer (core/serializers/companies.py)
// sends. The lifecycle types (structures, amendments) live in lib/financing.
export type Financing = FinancingRecord & {
  created_at: string;
  updated_at: string;
};

// Market Data Types
export interface MarketData {
  id: number;
  company: number;
  company_name?: string;
  ticker?: string;
  date: string;
  close_price: number;
  volume: number;
  market_cap: number;
  shares_outstanding: number;
  created_at: string;
}

// Claude Chat Types
export interface ChatMessage {
  role: "user" | "assistant";
  content: string;
}

export interface ToolCall {
  tool: string;
  input: Record<string, unknown>;
  result: unknown;
}

/** One clickable source behind an answer (the Evidence panel). */
export interface SocratesSource {
  kind:
    | "release"
    | "article"
    | "report"
    | "insiders"
    | "guide"
    | "glossary"
    | "company"
    | "link"
    | "checked"
    | string;
  title: string;
  url: string | null;
  date: string | null;
  subtitle: string;
  document_id?: number;
  /** kind "action": what the button does ("watch") and on which company
      (claude_integration/socrates.py action_rows). */
  action?: string;
  company_id?: number;
}

export interface ChatResponse {
  message: string;
  tool_calls: { tool: string }[];
  usage: {
    input_tokens: number;
    output_tokens: number;
    total_tokens?: number;
  };
  /** The Socratic follow-up question, rendered as a chip. */
  follow_up?: string | null;
  /** False when the question was given back (the answer was never
   *  written). Absent from servers before 2026-12-04. */
  counted?: boolean;
  /** Why it was given back ("unwritten", "not_on_file"); "" when it
   *  counted. Absent from servers before 2026-12-08. */
  given_back?: string;
  sources?: SocratesSource[];
  /** Markers in the answer's text (lib/receipts.ts). */
  receipts?: import("@/lib/receipts").SocratesReceipt[];
  /** The saved dialogue this exchange was appended to (null when not saved). */
  dialogue_id?: number | null;
  dialogue?: {
    id: number;
    title: string;
    listed_in_agora: boolean;
    is_public: boolean;
    public_slug: string | null;
  } | null;
  usage_remaining?: {
    messages_today: number;
    message_limit: number;
    tokens_today: number;
    token_limit: number;
  };
  /** True on the answer that was this account's first ever. */
  first_question?: boolean;
  /** The mode the question was answered in: "thesis" when the server read
   *  it as one (core/socrates_thesis.py). Absent before 2026-12-05. */
  mode?: string;
  /** The company names his tools could not find on the platform. Absent
   *  before 2026-12-07. */
  not_on_file?: string[];
}

/** What a send asks for. "thesis" is never sent: the server decides it
 *  from the words and says so on the answer (`mode`). */
export type ChatMode = "" | "cross_examine" | "thesis";

export interface ChatRequest {
  message: string;
  conversation_history?: ChatMessage[];
  /** "cross_examine" asks Socrates what the evidence does not support. */
  mode?: ChatMode;
  /** Append to this saved dialogue; omitted = start a new one. */
  dialogue_id?: number | null;
  /** false = do not keep the turns server-side. */
  save?: boolean;
}

// Company Portal Types
export interface CompanyResource {
  id: number;
  company: number;
  company_name?: string;
  project?: number;
  project_name?: string;
  resource_type:
    "image" | "video" | "document" | "presentation" | "spreadsheet" | "other";
  category:
    | "hero"
    | "gallery"
    | "investor_presentation"
    | "technical_report"
    | "map"
    | "logo"
    | "news_image"
    | "other";
  title: string;
  description?: string;
  file?: string;
  file_url?: string;
  external_url?: string;
  thumbnail_url?: string;
  file_size?: number;
  file_format?: string;
  mime_type?: string;
  is_public: boolean;
  is_featured: boolean;
  display_order: number;
  uploaded_by?: number;
  uploaded_by_name?: string;
  created_at: string;
  updated_at: string;
}

export interface SpeakingEvent {
  id: number;
  company: number;
  company_name?: string;
  event_type:
    | "conference"
    | "webinar"
    | "investor_day"
    | "site_visit"
    | "earnings_call"
    | "presentation"
    | "interview"
    | "other";
  title: string;
  description?: string;
  event_date: string;
  event_end_date?: string;
  timezone: string;
  location?: string;
  venue_name?: string;
  is_virtual: boolean;
  virtual_link?: string;
  registration_url?: string;
  presentation_url?: string;
  speakers?: string;
  is_published: boolean;
  is_featured: boolean;
  created_by?: number;
  created_by_name?: string;
  created_at: string;
  updated_at: string;
}

export type SubscriptionStatus =
  | "trialing"
  | "active"
  | "past_due"
  | "canceled"
  | "unpaid"
  | "incomplete"
  | "incomplete_expired"
  | "paused";

export interface CompanySubscription {
  id: number;
  company: number;
  company_name?: string;
  stripe_customer_id?: string;
  stripe_subscription_id?: string;
  status: SubscriptionStatus;
  current_period_start?: string;
  current_period_end?: string;
  trial_start?: string;
  trial_end?: string;
  cancel_at_period_end: boolean;
  canceled_at?: string;
  created_at: string;
  updated_at: string;
  is_active: boolean;
  days_until_trial_end?: number;
}

export interface SubscriptionInvoice {
  id: number;
  subscription: number;
  stripe_invoice_id?: string;
  amount_due: number;
  amount_paid: number;
  currency: string;
  status: "draft" | "open" | "paid" | "uncollectible" | "void";
  invoice_date: string;
  due_date?: string;
  paid_at?: string;
  invoice_pdf?: string;
  hosted_invoice_url?: string;
  created_at: string;
}

export interface CheckoutSessionResponse {
  checkout_url: string;
  session_id: string;
}

export interface BillingPortalResponse {
  portal_url: string;
}

// Company Access Request Types
export type AccessRequestStatus =
  "pending" | "approved" | "rejected" | "cancelled";
export type AccessRequestRole =
  "ir_manager" | "ceo" | "cfo" | "marketing" | "communications" | "other";

export interface CompanyAccessRequest {
  id: number;
  user: number;
  user_name?: string;
  user_email?: string;
  company: number;
  company_name?: string;
  company_ticker?: string;
  status: AccessRequestStatus;
  status_display?: string;
  role: AccessRequestRole;
  role_display?: string;
  job_title: string;
  justification: string;
  work_email: string;
  reviewer?: number;
  reviewer_name?: string;
  review_notes?: string;
  reviewed_at?: string;
  created_at: string;
  updated_at: string;
}

export interface CompanyAccessRequestCreate {
  company: number;
  role: AccessRequestRole;
  job_title: string;
  justification: string;
  work_email: string;
}

export interface MyRequestResponse {
  has_pending_request: boolean;
  has_company: boolean;
  company_name?: string;
}

export interface AccessRequestChoices {
  roles: { value: string; label: string }[];
  statuses: { value: string; label: string }[];
}

// ============================================================================
// STORE MODULE TYPES
// ============================================================================

export interface StoreCategory {
  id: number;
  name: string;
  slug: string;
  description: string;
  display_order: number;
  icon: string;
  is_active: boolean;
  product_count: number;
  created_at: string;
}

export interface StoreProductImage {
  id: number;
  image_url: string;
  alt_text: string;
  display_order: number;
  is_primary: boolean;
}

export interface StoreProductVariant {
  id: number;
  name: string;
  sku: string;
  price_cents_override: number | null;
  inventory_count: number;
  is_active: boolean;
  display_order: number;
  effective_price_cents: number;
  effective_price_dollars: number;
}

export type ProductBadge =
  | "rare"
  | "limited_edition"
  | "community_favorite"
  | "new_arrival"
  | "instant_download";

export interface StoreProductList {
  id: number;
  name: string;
  slug: string;
  short_description: string;
  price_cents: number;
  price_dollars: number;
  compare_at_price_cents: number | null;
  compare_at_price_dollars: number | null;
  product_type: "physical" | "digital";
  inventory_count: number;
  is_featured: boolean;
  badges: ProductBadge[];
  total_sold: number;
  is_on_sale: boolean;
  in_stock: boolean;
  category_name: string;
  category_slug: string;
  primary_image: StoreProductImage | null;
  created_at: string;
}

export interface StoreProductDetail extends StoreProductList {
  description: string;
  sku: string;
  weight_grams: number;
  is_active: boolean;
  provenance_info: string;
  authentication_docs: string[];
  requires_inquiry: boolean;
  category: StoreCategory;
  images: StoreProductImage[];
  variants: StoreProductVariant[];
  updated_at: string;
}

export interface StoreCartItem {
  id: number;
  product: StoreProductList;
  variant: StoreProductVariant | null;
  quantity: number;
  unit_price_cents: number;
  line_total_cents: number;
  line_total_dollars: number;
  added_at: string;
}

export interface StoreCart {
  id: number;
  user: number | null;
  items: StoreCartItem[];
  item_count: number;
  subtotal_cents: number;
  subtotal_dollars: number;
  has_physical_items: boolean;
  has_digital_items: boolean;
  created_at: string;
  updated_at: string;
}

export interface StoreOrderItem {
  id: number;
  product_name: string;
  variant_name: string;
  quantity: number;
  price_cents: number;
  price_dollars: number;
  line_total_cents: number;
  line_total_dollars: number;
  digital_download_url: string;
  download_count: number;
  download_expires_at: string | null;
}

export type OrderStatus =
  | "pending"
  | "paid"
  | "processing"
  | "shipped"
  | "delivered"
  | "refunded"
  | "cancelled";

export interface StoreOrder {
  id: number;
  status: OrderStatus;
  status_display: string;
  subtotal_cents: number;
  subtotal_dollars: number;
  shipping_cents: number;
  shipping_dollars: number;
  tax_cents: number;
  tax_dollars: number;
  total_cents: number;
  total_dollars: number;
  currency: string;
  shipping_address: ShippingAddress;
  shipping_rate_name: string;
  tracking_number: string;
  items: StoreOrderItem[];
  created_at: string;
  paid_at: string | null;
  shipped_at: string | null;
  delivered_at: string | null;
}

export interface ShippingAddress {
  name: string;
  line1: string;
  line2?: string;
  city: string;
  state: string;
  postal_code: string;
  country: string;
}

export interface StoreShippingRate {
  id: number;
  name: string;
  description: string;
  price_cents: number;
  price_dollars: number;
  estimated_days_min: number;
  estimated_days_max: number;
  delivery_estimate: string;
  countries: string[];
}

export interface StoreRecentPurchase {
  id: number;
  product_name: string;
  product_slug: string;
  product_image: string | null;
  location: string;
  amount_dollars: number;
  is_anonymous: boolean;
  created_at: string;
}

export interface StoreProductShare {
  id: number;
  user: number;
  username: string;
  product: number;
  product_name: string;
  shared_to: "forum" | "inquiry" | "direct_message";
  destination_id: string;
  created_at: string;
}

export type InquiryStatus =
  "new" | "contacted" | "negotiating" | "sold" | "closed";

export interface StoreProductInquiry {
  id: number;
  user: number;
  user_email: string;
  product: number;
  product_name: string;
  status: InquiryStatus;
  status_display: string;
  message: string;
  phone: string;
  preferred_contact: "email" | "phone";
  created_at: string;
  updated_at: string;
}

export interface AddToCartRequest {
  product_id: number;
  variant_id?: number;
  quantity?: number;
}

export interface UpdateCartItemRequest {
  quantity: number;
}

export interface StoreCheckoutRequest {
  shipping_address?: ShippingAddress;
  shipping_rate_id?: number;
  success_url: string;
  cancel_url: string;
}

export interface StoreCheckoutResponse {
  checkout_url: string;
  session_id: string;
}

export interface CalculateShippingResponse {
  total_weight_grams: number;
  rates: StoreShippingRate[];
}
