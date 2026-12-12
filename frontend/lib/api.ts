import type { SocratesReceipt } from "@/lib/receipts";
import type { AssayBand } from "@/lib/adjectiveAssay";
import type { SignupOffer } from "./signupOffer";
import type {
  Company,
  Project,
  ResourceEstimate,
  Financing,
  ChatRequest,
  ChatResponse,
  SocratesSource,
  CompanyResource,
  SpeakingEvent,
  // Store types
  StoreCategory,
  StoreProductList,
  StoreProductDetail,
  StoreProductImage,
  StoreProductVariant,
  StoreCart,
  StoreOrder,
  StoreShippingRate,
  StoreRecentPurchase,
  StoreProductInquiry,
  ShippingAddress,
  AddToCartRequest,
  UpdateCartItemRequest,
  StoreCheckoutRequest,
  StoreCheckoutResponse,
  CalculateShippingResponse,
} from "@/types/api";

import { applyTierGate } from "@/lib/tierGate";

const API_BASE_URL =
  process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000/api";

/** Error thrown by apiFetch, carrying the HTTP status so callers can react to
 *  auth failures (401) without string-matching backend error text.
 *  `limitReached` is true only for the backend's daily-quota rejection (its
 *  429 body carries limit_reached: true) — a provider-side 429 relayed
 *  mid-stream does not set it, so the two are distinguishable. */
export class ApiError extends Error {
  status: number;
  limitReached: boolean;
  /** Machine-readable tag some endpoints add (e.g. "invalid_token" from the
   *  password-reset confirm), so callers can branch without matching text. */
  code?: string;
  /** The parsed error body ({} when it was not JSON), for callers that read
   *  more than one line from it -- the financing lifecycle's
   *  {error: 'validation', detail: {field: msg}} through apiErrorMessage,
   *  or DRF's per-field errors. */
  body?: unknown;
  constructor(
    message: string,
    status: number,
    limitReached = false,
    code?: string,
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.limitReached = limitReached;
    this.code = code;
  }
}

// ---------------------------------------------------------------------------
// Session refresh — the ONE refresh path.
//
// The backend blacklists a refresh token the moment it is rotated, so exactly
// one refresh per token can succeed. Until 2026-10-24 AuthContext and this
// module each ran their own single-flight; when the two raced, the loser got
// a 401 for a session that had just been renewed and logged the user out.
// AuthContext now calls refreshAccessToken() and mirrors the result into
// React state (it also listens to SESSION_EVENT, so a refresh triggered by a
// data fetch reaches it too).
//
// Result semantics (relied on by lib/chatStream.ts and the mount path):
//   string     the new access token
//   null       the session is over: the refresh token was rejected and no
//              other tab replaced it. localStorage has been cleared.
//   undefined  nothing was decided (server 5xx/429, network failure): the
//              caller keeps the session and retries later.
// ---------------------------------------------------------------------------

export type RefreshResult = string | null | undefined;

/** Fired on `window` after this module changes the stored session: `detail`
 *  is the new access token, or null when the session was cleared. */
export const SESSION_EVENT = "jmi:session";
// localStorage key a tab writes while it is refreshing.
const REFRESH_CLAIM_KEY = "jmi_refresh_claim";

let refreshInFlight: Promise<RefreshResult> | null = null;

function announceSession(token: string | null) {
  try {
    window.dispatchEvent(new CustomEvent(SESSION_EVENT, { detail: token }));
  } catch {
    // CustomEvent unavailable: AuthContext's own call still gets the result.
  }
}

/** Remove the stored session (tokens + user). Fires SESSION_EVENT with null. */
export function clearStoredSession() {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.removeItem("accessToken");
    window.localStorage.removeItem("refreshToken");
    window.localStorage.removeItem("user");
  } catch {
    // storage unavailable
  }
  announceSession(null);
}

export function refreshAccessToken(): Promise<RefreshResult> {
  if (typeof window === "undefined") return Promise.resolve(null);
  // Concurrent callers share the in-flight refresh — never the CURRENT
  // token, which is exactly the one the caller holds because it just 401ed.
  if (refreshInFlight) return refreshInFlight;

  const refreshToken = window.localStorage.getItem("refreshToken");
  if (!refreshToken) return Promise.resolve(null);

  // Cross-tab claim: each tab records that it is refreshing. A loser whose
  // 401 arrives while another tab's claim is on record (or was placed in
  // the last ten seconds) waits for that tab's tokens; a tab that was the
  // only one refreshing gives up at once, so a genuinely dead session is
  // reported without a six-second pause.
  const claim = `${Date.now()}-${Math.random()}`;
  let otherTabRefreshing = false;
  try {
    const prior = localStorage.getItem(REFRESH_CLAIM_KEY);
    const priorAt = prior ? parseInt(prior, 10) : NaN;
    otherTabRefreshing =
      Number.isFinite(priorAt) && Date.now() - priorAt < 10_000;
    localStorage.setItem(REFRESH_CLAIM_KEY, claim);
  } catch {
    // storage unavailable: behave as a single tab
  }
  const releaseClaim = () => {
    try {
      if (localStorage.getItem(REFRESH_CLAIM_KEY) === claim) {
        localStorage.removeItem(REFRESH_CLAIM_KEY);
      }
    } catch {
      // ignore
    }
  };

  const doRefresh = async (): Promise<RefreshResult> => {
    try {
      // The backend route is /api/token/refresh/ (config/urls.py).
      const response = await fetch(`${API_BASE_URL}/token/refresh/`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ refresh: refreshToken }),
      });

      if (response.status >= 500 || response.status === 429) {
        // The server, not the token, failed. Keep the session; the next
        // interval tick or 401-driven call retries with the same token.
        releaseClaim();
        return undefined;
      }
      if (!response.ok) {
        throw new Error("Refresh token expired");
      }

      const data = await response.json().catch(() => ({}));
      const newAccessToken: unknown = data.access;
      if (typeof newAccessToken !== "string" || !newAccessToken) {
        throw new Error("Refresh returned no access token");
      }

      localStorage.setItem("accessToken", newAccessToken);
      // Token rotation: store the new refresh token too.
      if (typeof data.refresh === "string" && data.refresh) {
        localStorage.setItem("refreshToken", data.refresh);
      }
      releaseClaim();
      announceSession(newAccessToken);
      return newAccessToken;
    } catch (err) {
      if (err instanceof TypeError) {
        // fetch() itself failed (offline, DNS, aborted): nothing is known
        // about the token, so keep the session and retry later.
        releaseClaim();
        return undefined;
      }
      // Two tabs refreshing with the same token (both restored at once,
      // both 50-minute timers firing together): the loser gets a 401 for a
      // session that is alive in the other tab. If another tab has claimed
      // a refresh, give it up to ~6 s to finish writing and adopt the tokens
      // it stored; otherwise one immediate re-read covers a winner that
      // already finished.
      const adoptOtherTab = (): string | null => {
        const storedRefresh = localStorage.getItem("refreshToken");
        const storedAccess = localStorage.getItem("accessToken");
        if (storedRefresh && storedRefresh !== refreshToken && storedAccess) {
          return storedAccess;
        }
        return null;
      };
      let claimedByOther = otherTabRefreshing;
      try {
        claimedByOther ||= localStorage.getItem(REFRESH_CLAIM_KEY) !== claim;
      } catch {
        // ignore
      }
      const attempts = claimedByOther ? 12 : 1;
      for (let i = 0; i < attempts; i++) {
        if (i > 0) await new Promise((r) => setTimeout(r, 500));
        const adopted = adoptOtherTab();
        if (adopted) {
          announceSession(adopted);
          return adopted;
        }
      }
      releaseClaim();
      // The session is over. Clear it WITHOUT a redirect: this path fires
      // from background refreshes, data fetches and page-mount checks, and
      // yanking the user to the homepage would discard their deep link.
      clearStoredSession();
      return null;
    }
  };

  refreshInFlight = doRefresh().finally(() => {
    refreshInFlight = null;
  });
  return refreshInFlight;
}

// Build a query string, skipping undefined/null values. Passing a partial
// params object straight into URLSearchParams serialized missing keys as the
// literal string "undefined", which DRF then filtered on.
function toQuery(params?: Record<string, unknown>): string {
  if (!params) return "";
  const search = new URLSearchParams();
  Object.entries(params).forEach(([key, value]) => {
    if (value !== undefined && value !== null)
      search.append(key, String(value));
  });
  return search.toString();
}

/** `fetch` options plus `anonymous`: send no Authorization header at all
 *  (public endpoints that must not see a stale token). */
export interface ApiFetchOptions extends RequestInit {
  anonymous?: boolean;
}

const RETRIABLE_ANONYMOUSLY = new Set(["GET", "HEAD"]);

function readStoredToken(): string | null {
  if (typeof window === "undefined") return null;
  try {
    return window.localStorage.getItem("accessToken");
  } catch {
    return null;
  }
}

/** True when a session token is stored, i.e. the visitor is signed in as far
 *  as this tab knows. Synchronous, so usable before AuthContext has hydrated
 *  `user` from storage (its `isAuthenticated` is false on the first render
 *  after a hard load). Says nothing about whether the token is still valid:
 *  apiFetch refreshes an expired one on the first 401. */
export function hasStoredSession(): boolean {
  return readStoredToken() !== null;
}

// Generic fetch wrapper with error handling
export async function apiFetch<T>(
  endpoint: string,
  options?: ApiFetchOptions,
): Promise<T> {
  const url = `${API_BASE_URL}${endpoint}`;
  const { anonymous, ...init } = options ?? {};

  // The caller's headers, minus any Authorization: auth is decided below so
  // the retry after a refresh can replace it.
  const callerHeaders: Record<string, string> = {};
  let explicitToken: string | null = null;
  new Headers(init.headers ?? {}).forEach((value, key) => {
    if (key.toLowerCase() === "authorization") {
      const m = /^Bearer\s+(.+)$/i.exec(value.trim());
      if (m) explicitToken = m[1];
      return;
    }
    callerHeaders[key] = value;
  });

  // Attach the stored session token unless the caller passed its own or
  // asked for an anonymous call. Tier-gated endpoints return a truncated
  // teaser to anonymous callers, so a signed-in user has to be identifiable
  // here — otherwise a paying subscriber gets the free preview.
  const token: string | null = anonymous
    ? null
    : (explicitToken ?? readStoredToken());

  const send = (auth: string | null) =>
    fetch(url, {
      ...init,
      cache: "no-store", // Disable Next.js cache
      headers: {
        "Content-Type": "application/json",
        "Cache-Control": "no-cache, no-store, must-revalidate",
        Pragma: "no-cache",
        Expires: "0",
        ...callerHeaders,
        ...(auth ? { Authorization: `Bearer ${auth}` } : {}),
      },
    });

  let response = await send(token);

  // DRF authenticates before it checks permissions, so a stale token 401s
  // even on endpoints that allow anonymous access. FIRST refresh and retry
  // authenticated — whether the token came from storage or the caller (the
  // ~60 call sites that pass `accessToken` explicitly hold the same token
  // and used to skip this path, so a page open past the hour went dark).
  // The anonymous retry is the last resort for public reads only: a POST
  // or DELETE re-sent without credentials would either fail again or act
  // as a different (anonymous) principal.
  if (response.status === 401 && token) {
    const newToken = await refreshAccessToken();
    if (newToken) {
      response = await send(newToken);
    }
    const method = (init.method ?? "GET").toUpperCase();
    if (response.status === 401 && RETRIABLE_ANONYMOUSLY.has(method)) {
      response = await send(null);
    }
  }

  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    const statusMessages: Record<number, string> = {
      400: "Bad request",
      401: "Unauthorized - please log in again",
      403: "Permission denied",
      404: "Not found",
      500: "Server error",
    };
    const defaultMessage =
      statusMessages[response.status] || `API Error: ${response.status}`;
    const apiError = new ApiError(
      error.error || error.detail || defaultMessage,
      response.status,
      error.limit_reached === true,
      typeof error.code === "string" ? error.code : undefined,
    );
    apiError.body = error;
    throw apiError;
  }

  // Handle 204 No Content responses (e.g., DELETE operations)
  if (response.status === 204) {
    return undefined as T;
  }

  return response.json();
}

/** The raw Response of an authenticated request, for file downloads that
 *  must be read as a stream rather than parsed as JSON. Same stored token
 *  and the same refresh-and-retry on a 401 as apiFetch; the caller reads
 *  the status and the body. */
export async function authorizedFetch(
  endpoint: string,
  init: RequestInit = {},
): Promise<Response> {
  const url = `${API_BASE_URL}${endpoint}`;
  const send = (auth: string | null) =>
    fetch(url, {
      ...init,
      cache: "no-store",
      headers: {
        ...(init.headers as Record<string, string> | undefined),
        ...(auth ? { Authorization: `Bearer ${auth}` } : {}),
      },
    });
  const token = readStoredToken();
  let response = await send(token);
  if (response.status === 401 && token) {
    const fresh = await refreshAccessToken();
    if (fresh) response = await send(fresh);
  }
  return response;
}

// Company API
export const companyAPI = {
  getAll: (params?: {
    search?: string;
    ticker?: string;
    commodity?: string;
    page?: number;
    page_size?: number;
  }) => {
    const cleanParams: Record<string, string> = {};
    if (params?.search) cleanParams.search = params.search;
    if (params?.ticker) cleanParams.ticker = params.ticker;
    if (params?.commodity) cleanParams.commodity = params.commodity;
    if (params?.page) cleanParams.page = String(params.page);
    if (params?.page_size) cleanParams.page_size = String(params.page_size);
    const query = new URLSearchParams(cleanParams).toString();
    return apiFetch<{
      results: Company[];
      count: number;
      next: string | null;
      previous: string | null;
    }>(`/companies/${query ? `?${query}` : ""}`);
  },

  getById: (id: number) => apiFetch<Company>(`/companies/${id}/`),

  /** Name / former name / ticker matches with five columns, for a picker:
   *  `search` on the list returns the full serializer for every row. */
  lookup: (q: string, limit = 8) =>
    apiFetch<{
      results: {
        id: number;
        name: string;
        slug: string | null;
        ticker_symbol: string | null;
        exchange: string | null;
      }[];
    }>(
      `/companies/lookup/?${new URLSearchParams({
        ...(q ? { q } : {}),
        limit: String(limit),
      }).toString()}`,
    ),

  getProjects: (companyId: number) =>
    apiFetch<Project[]>(`/companies/${companyId}/projects/`),

  updateDescription: (
    companyId: number,
    description: string,
    accessToken: string,
  ) =>
    apiFetch<{ success: boolean; description: string; message: string }>(
      `/companies/${companyId}/update_description/`,
      {
        method: "PATCH",
        headers: {
          Authorization: `Bearer ${accessToken}`,
        },
        body: JSON.stringify({ description }),
      },
    ),

  /** Set the Presentation / Fact Sheet link in the company header. */
  updateDocumentLink: (
    companyId: number,
    documentType: HeaderDocumentType,
    url: string,
    accessToken: string,
  ) =>
    apiFetch<{
      success: boolean;
      document_type: HeaderDocumentType;
      url: string;
      message: string;
    }>(`/companies/${companyId}/update_document_link/`, {
      method: "PATCH",
      headers: {
        Authorization: `Bearer ${accessToken}`,
      },
      body: JSON.stringify({ document_type: documentType, url }),
    }),

  canEdit: (companyId: number, accessToken?: string) =>
    apiFetch<CompanyEditAccess>(`/companies/${companyId}/can_edit/`, {
      headers: accessToken ? { Authorization: `Bearer ${accessToken}` } : {},
    }),
};

export type HeaderDocumentType = "presentation" | "fact_sheet";

/** Who may edit a company page, as the server decides it. Never derive this
 *  from user.company_id on the client: editing also needs the company to hold
 *  an active company subscription, which the client cannot see. */
export interface CompanyEditAccess {
  can_edit: boolean;
  reason: "superuser" | "company_representative" | null;
  /** Approved for this company, paid or not. */
  is_representative: boolean;
  subscription_active: boolean;
  /** Approved but not paying — the one state a subscribe prompt belongs on. */
  requires_subscription: boolean;
  /** Approved, not paying, but a live subscription exists: the card failed.
   *  Send them to the billing portal — checking out again bills them twice. */
  payment_needs_attention: boolean;
}

// Project API
export const projectAPI = {
  getAll: (params?: { company?: number; commodity?: string }) => {
    const query = toQuery(params);
    return apiFetch<{ results: Project[] }>(
      `/projects/${query ? `?${query}` : ""}`,
    );
  },

  getById: (id: number) => apiFetch<Project>(`/projects/${id}/`),

  create: (
    data: {
      company: number;
      name: string;
      project_stage: string;
      primary_commodity: string;
      country: string;
      province_state?: string;
      description?: string;
    },
    accessToken: string,
  ) =>
    apiFetch<Project>("/projects/", {
      method: "POST",
      headers: {
        Authorization: `Bearer ${accessToken}`,
      },
      body: JSON.stringify(data),
    }),

  delete: (id: number, accessToken: string) =>
    apiFetch<void>(`/projects/${id}/`, {
      method: "DELETE",
      headers: {
        Authorization: `Bearer ${accessToken}`,
      },
    }),

  update: (
    id: number,
    data: {
      name?: string;
      project_stage?: string;
      primary_commodity?: string;
      country?: string;
      province_state?: string;
      description?: string;
      is_flagship?: boolean;
    },
    accessToken: string,
  ) =>
    apiFetch<Project>(`/projects/${id}/`, {
      method: "PATCH",
      headers: {
        Authorization: `Bearer ${accessToken}`,
      },
      body: JSON.stringify(data),
    }),
};

// Resource API
export const resourceAPI = {
  getAll: () => apiFetch<{ results: ResourceEstimate[] }>("/resources/"),

  getById: (id: number) => apiFetch<ResourceEstimate>(`/resources/${id}/`),
};

// Financing API
export const financingAPI = {
  getAll: () => apiFetch<{ results: Financing[] }>("/financings/"),

  getById: (id: number) => apiFetch<Financing>(`/financings/${id}/`),

  delete: (accessToken: string, id: number) =>
    fetch(`${API_BASE_URL}/financings/${id}/`, {
      method: "DELETE",
      headers: { Authorization: `Bearer ${accessToken}` },
    }).then((res) => {
      if (!res.ok) throw new Error("Failed to delete financing");
      // DELETE returns 204 No Content - don't try to parse JSON
      return;
    }),
};

/** Callbacks fired as a chat stream progresses. */
export interface ChatStreamCallbacks {
  /** A tool is running server-side ("Searching technical reports"). */
  onStatus?: (status: string) => void;
  /** A fragment of the answer text arrived. */
  onText?: (delta: string) => void;
  /** A tool result produced clickable sources (Evidence panel). */
  onSources?: (items: SocratesSource[], tool: string) => void;
}

/** Terminal event of a chat stream. */
export interface ChatStreamResult {
  usage?: { input_tokens: number; output_tokens: number; total_tokens: number };
  usage_remaining?: {
    messages_today: number;
    message_limit: number;
    tokens_today: number;
    token_limit: number;
    /** When the count turns over (ISO, Toronto's midnight), and the same as
     *  seconds from the server's now. Absent from servers before
     *  2026-11-27. */
    resets_at?: string;
    resets_in?: number;
  };
  follow_up?: string | null;
  sources?: SocratesSource[];
  /** Markers in the answer's text (lib/receipts.ts). Absent from servers
   *  before 2026-12-04 and with receipts switched off. */
  receipts?: SocratesReceipt[];
  tools_called?: string[];
  dialogue_id?: number | null;
  dialogue?: SocratesDialogueBrief | null;
  /** True on the answer that was this account's first ever. */
  first_question?: boolean;
  /** False when the question was given back (the answer was never
   *  written). Absent from servers before 2026-12-04. */
  counted?: boolean;
  /** Why it was given back: "unwritten", or "not_on_file" (the answer's
   *  only finding was a company not on file; since 2026-12-08); "" when it
   *  counted. Absent from older servers. */
  given_back?: string;
  /** "thesis" when the question was answered as one (Cross-Examine My
   *  Thesis, 2026-12-05); "" otherwise. */
  mode?: string;
  /** The company names his tools could not find on the platform (backend
   *  core/company_requests.py). Often empty; absent from servers before
   *  2026-12-07. Not stored with a saved dialogue. */
  not_on_file?: string[];
}

/** The saved dialogue's flags, returned with every answer. */
export interface SocratesDialogueBrief {
  id: number;
  title: string;
  listed_in_agora: boolean;
  /** The owner lets the editor publish it. Absent before 2026-11-22. */
  publish_consent?: boolean;
  /** The editor has asked to publish it and the owner has not answered.
   *  Absent before 2026-12-07. */
  publish_requested?: boolean;
  /** It opens with a thesis (Cross-Examine My Thesis, 2026-12-05). */
  thesis?: boolean;
  /** "Show my reasons if published": off, a public page leaves them out. */
  thesis_reasons_public?: boolean;
  is_public: boolean;
  public_slug: string | null;
  /** "Ask this every Saturday". Absent from servers before 2026-11-03. */
  recurring_weekly?: boolean;
}

/**
 * POST to an SSE chat endpoint and dispatch its events. Resolves with the
 * final "done" event after the stream ends; text arrives incrementally via
 * callbacks. Throws ApiError (with status) if the request is rejected before
 * streaming starts, or if the server sends an error event mid-stream.
 */
/** One `data:` frame of the chat stream as the server emits it: a text,
 *  status, sources or error event, or the terminal `done` event. */
type ChatStreamEvent = ChatStreamResult & {
  type?: string;
  text?: string;
  items?: SocratesSource[];
  tool?: string;
  error?: string;
  code?: number;
  /** On an error event: a tool round had been announced before it. */
  after_tools?: boolean;
};

async function streamChat(
  endpoint: string,
  request: ChatRequest,
  accessToken: string,
  callbacks: ChatStreamCallbacks,
  signal?: AbortSignal,
): Promise<ChatStreamResult> {
  const response = await fetch(`${API_BASE_URL}${endpoint}`, {
    method: "POST",
    cache: "no-store",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${accessToken}`,
    },
    body: JSON.stringify(request),
    signal,
  });

  if (!response.ok || !response.body) {
    const error = await response.json().catch(() => ({}));
    const apiError = new ApiError(
      error.error || error.detail || `API Error: ${response.status}`,
      response.status,
      error.limit_reached === true,
    );
    // The daily-quota refusal carries the count as it stands
    // (usage_remaining), which lib/chatStream.ts hands to the cap panel.
    apiError.body = error;
    throw apiError;
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let doneEvent: ChatStreamResult = {};

  // Leaving the stream without reading it to the end (an error event, an
  // abort, a thrown callback) would keep the connection open until the
  // server finished generating; cancel() tells it to stop.
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });

      // SSE frames are separated by a blank line; the tail may be partial.
      // The spec allows CRLF framing (and an intermediary may reframe), so
      // split on either. Multiple data: lines per frame concatenate.
      const frames = buffer.split(/\r?\n\r?\n/);
      buffer = frames.pop() ?? "";

      for (const frame of frames) {
        const data = frame
          .split(/\r?\n/)
          .filter((line) => line.startsWith("data:"))
          .map((line) => line.slice(5).replace(/^ /, ""))
          .join("\n");
        if (!data) continue;
        let event: ChatStreamEvent;
        try {
          event = JSON.parse(data);
        } catch {
          continue;
        }
        if (event.type === "text" && typeof event.text === "string") {
          callbacks.onText?.(event.text);
        } else if (event.type === "status" && typeof event.text === "string") {
          callbacks.onStatus?.(event.text);
        } else if (event.type === "sources" && Array.isArray(event.items)) {
          callbacks.onSources?.(event.items, String(event.tool || ""));
        } else if (event.type === "error") {
          // `code` is the status the server chose for the failure (its
          // _provider_error): 429 provider rate limit, 529 overloaded, 402
          // the AI account is out of credit, 500 for anything else.
          const failed = new ApiError(
            event.error || "Streaming failed",
            typeof event.code === "number" ? event.code : 500,
          );
          // `counted` and `after_tools` ride on the event (servers from
          // 2026-12-04): lib/chatStream.ts reads them off the body.
          failed.body = event;
          throw failed;
        } else if (event.type === "done") {
          doneEvent = event;
        }
      }
    }
  } catch (error) {
    reader.cancel().catch(() => {});
    throw error;
  }

  return doneEvent;
}

// Claude Chat API - calls Django backend directly (nginx proxies /api/ to backend)
export const claudeAPI = {
  chat: (
    request: ChatRequest,
    accessToken?: string,
    signal?: AbortSignal,
  ): Promise<ChatResponse> =>
    apiFetch<ChatResponse>("/claude/chat/", {
      method: "POST",
      headers: accessToken ? { Authorization: `Bearer ${accessToken}` } : {},
      body: JSON.stringify(request),
      signal,
    }),

  chatStream: (
    request: ChatRequest,
    accessToken: string,
    callbacks: ChatStreamCallbacks,
    signal?: AbortSignal,
  ): Promise<ChatStreamResult> =>
    streamChat("/claude/chat/stream/", request, accessToken, callbacks, signal),

  companyChatStream: (
    companyId: number,
    request: ChatRequest,
    accessToken: string,
    callbacks: ChatStreamCallbacks,
    signal?: AbortSignal,
  ): Promise<ChatStreamResult> =>
    streamChat(
      `/companies/${companyId}/chat/stream/`,
      request,
      accessToken,
      callbacks,
      signal,
    ),

  companyChat: (
    companyId: number,
    request: ChatRequest,
    accessToken?: string,
    signal?: AbortSignal,
  ) =>
    apiFetch<ChatResponse>(`/companies/${companyId}/chat/`, {
      method: "POST",
      headers: accessToken ? { Authorization: `Bearer ${accessToken}` } : {},
      body: JSON.stringify(request),
      signal,
    }),

  getTools: () =>
    apiFetch<{ tools: unknown[]; count: number }>("/claude/tools/").then(
      applyTierGate,
    ),
};

// Ask Socrates: saved dialogues, the Agora feed, published answers, the
// question of the day and the glossary term list (backend core/views/socrates.py)
export interface SocratesCompanyBrief {
  id: number;
  name: string;
  slug?: string | null;
  ticker?: string | null;
  exchange?: string | null;
}

export interface SocratesDialogueRow {
  id: number;
  title: string;
  company: SocratesCompanyBrief | null;
  listed_in_agora: boolean;
  publish_consent?: boolean;
  /** The editor's "Ask to publish", not yet answered by the owner. */
  publish_requested?: boolean;
  thesis?: boolean;
  thesis_reasons_public?: boolean;
  is_public: boolean;
  public_slug: string | null;
  recurring_weekly?: boolean;
  turn_count: number;
  created_at: string;
  updated_at: string;
}

export interface SocratesTurnRow {
  id: number;
  role: "user" | "assistant";
  content: string;
  mode: string;
  sources: SocratesSource[];
  receipts?: SocratesReceipt[];
  follow_up: string | null;
  tools_called: string[];
  created_at: string;
}

export interface SocratesDialogueDetail extends SocratesDialogueRow {
  turns: SocratesTurnRow[];
  /** Whether the owner's Saturday email is on, where a Saturday re-ask's
   *  answer is mailed. Absent from servers before 2026-11-27. */
  saturday_email?: boolean;
}

/** The reminder a reader at the cap asked for (backend core/socrates_cap.py). */
export interface SocratesReminderState {
  /** The Toronto day the questions are back, YYYY-MM-DD. */
  due_date: string;
  send_at: string;
  question: string;
}

/** GET socrates/usage/: today's count when a surface opens. */
export interface SocratesUsage {
  usage_remaining: NonNullable<ChatStreamResult["usage_remaining"]>;
  reminder: SocratesReminderState | null;
  saturday_email: boolean;
  /** The reader has asked to be told when unlimited questions are
   *  available (absent from an API older than 2026-12-02). */
  unlimited_interest?: boolean;
}

export interface SocratesAgoraRow {
  question: string;
  company: string | null;
  asked_at: string;
}

export interface SocratesQuestionOfTheDay {
  question?: string;
  company?: SocratesCompanyBrief;
  release?: { title: string; date: string; url: string | null; type: string };
  date?: string;
}

export interface SocratesGlossaryRow {
  term: string;
  definition: string;
  category: string;
  /** The term on its category page, built by the server; the database
      category key is not the page's slug. Absent from a cached older row. */
  url?: string;
}

export interface SocratesPublicRow {
  slug: string;
  title: string;
  company: SocratesCompanyBrief | null;
  /** When the first question was put: the answer's figures are as of then.
   *  Absent from a list cached before 2026-11-22. */
  asked_at?: string;
  published_at: string | null;
  updated_at: string;
  /** The opening of the first answer, plain text, at most 60 words; and
   *  the companies the answer is about (its own, else the one its question
   *  names). Both since 2026-11-27, absent from an older API. */
  excerpt?: string;
  company_ids?: number[];
}

/** POST socrates/company-request/watch/: "Email me when {name} is added".
 *  `on_file` when the company has been added since the answer. */
export interface SocratesCompanyWatch {
  watching: boolean;
  on_file?: boolean;
  label?: string;
}

/** GET socrates/related/: a published answer to the question being typed. */
export interface SocratesRelatedRow {
  slug: string;
  title: string;
  asked_at: string;
}

/** A company on file, as GET socrates/company-match/ names it. */
export interface SocratesMatchedCompany {
  id: number;
  name: string;
  slug: string;
  ticker: string;
  exchange: string;
}

/** GET socrates/company-match/ (2026-12-08): the companies on file a short
 *  text in the box names, or that nothing on file answers to a text that
 *  reads as a bare name (`not_covered`, with the closest name on file). */
export interface SocratesCompanyMatch {
  matches: SocratesMatchedCompany[];
  not_covered: boolean;
  closest: SocratesMatchedCompany | null;
}

/** A published answer as its public page reads it
 *  (`socrates/public/<slug>/`): the turns shown at publication. */
export interface PublicAnswerDetail {
  slug: string;
  title: string;
  asked_at: string;
  turns: { role: "user" | "assistant"; content: string }[];
}

export const socratesAPI = {
  /** One published answer (the homepage hero's A/B arm, home1). */
  publicAnswer: (slug: string) =>
    apiFetch<PublicAnswerDetail>(
      `/socrates/public/${encodeURIComponent(slug)}/`,
    ),
  listDialogues: () =>
    apiFetch<{ results: SocratesDialogueRow[] }>("/socrates/dialogues/"),
  getDialogue: (id: number) =>
    apiFetch<SocratesDialogueDetail>(`/socrates/dialogues/${id}/`),
  updateDialogue: (
    id: number,
    patch: {
      title?: string;
      listed_in_agora?: boolean;
      /** Lets the editor publish the dialogue; off takes its page down. */
      publish_consent?: boolean;
      /** "No thanks" to the editor's request to publish: it is not shown
       *  again and consent stays as it is. */
      publish_request?: "declined";
      /** A thesis's "Show my reasons if published". */
      thesis_reasons_public?: boolean;
      /** "Ask this every Saturday" (answered into the Saturday email). */
      recurring_weekly?: boolean;
      /** With `recurring_weekly: true`, also switches the owner's Saturday
       *  email on: the cap screen's one tap, whose button says the answer
       *  comes by email. */
      saturday_email?: boolean;
      /** false takes the dialogue's public page down; only the editor
       *  publishes (true is a 400). */
      is_public?: false;
    },
  ) =>
    apiFetch<SocratesDialogueDetail>(`/socrates/dialogues/${id}/`, {
      method: "PATCH",
      body: JSON.stringify(patch),
    }),
  /** Today's count, the pending reminder and the Saturday-email switch. */
  usage: () => apiFetch<SocratesUsage>("/socrates/usage/"),
  /** "Email me when I can ask again": one email the morning the questions
   *  are back. A 400 unless the caller is at the cap. */
  requestReminder: (body: {
    question?: string;
    dialogue_id?: number | null;
    company_id?: number | null;
  }) =>
    apiFetch<{ reminder: SocratesReminderState }>("/socrates/reminder/", {
      method: "POST",
      body: JSON.stringify(body),
    }),
  cancelReminder: () =>
    apiFetch<void>("/socrates/reminder/", { method: "DELETE" }),
  /** "Tell me when unlimited questions are available" (cap panel). */
  unlimitedInterest: () =>
    apiFetch<{ unlimited_interest: boolean }>("/socrates/unlimited-interest/", {
      method: "POST",
    }),
  deleteDialogue: (id: number) =>
    apiFetch<void>(`/socrates/dialogues/${id}/`, { method: "DELETE" }),
  /** "Email me when {name} is added": one email when a company his tools
   *  could not find is on file, with the question that asked for it. A 400
   *  for a name no answer failed on. */
  watchCompanyRequest: (name: string, question: string) =>
    apiFetch<SocratesCompanyWatch>("/socrates/company-request/watch/", {
      method: "POST",
      body: JSON.stringify({ name, question }),
    }),
  unwatchCompanyRequest: (name: string) =>
    apiFetch<SocratesCompanyWatch>("/socrates/company-request/watch/", {
      method: "DELETE",
      body: JSON.stringify({ name }),
    }),
  /** A published answer to the words in the box, if there is one (at most
   *  one row, usually none; nothing for under three words). Public. */
  related: (q: string, companyId?: number | null, signal?: AbortSignal) =>
    apiFetch<{ results: SocratesRelatedRow[] }>(
      `/socrates/related/?${toQuery({ q, company_id: companyId })}`,
      { anonymous: true, signal },
    ),
  companyMatch: (q: string, companyId?: number | null, signal?: AbortSignal) =>
    apiFetch<SocratesCompanyMatch>(
      `/socrates/company-match/?${toQuery({ q, company_id: companyId })}`,
      { anonymous: true, signal },
    ),
  agora: () => apiFetch<{ results: SocratesAgoraRow[] }>("/socrates/agora/"),
  questionOfTheDay: () =>
    apiFetch<SocratesQuestionOfTheDay>("/socrates/question-of-the-day/"),
  glossaryTerms: () =>
    apiFetch<{ results: SocratesGlossaryRow[] }>("/socrates/glossary-terms/"),
  /** Published answers, newest first; `companyId` keeps one company's. */
  publicList: (companyId?: number) =>
    apiFetch<{ results: SocratesPublicRow[] }>(
      companyId
        ? `/socrates/public/?company=${companyId}`
        : "/socrates/public/",
      { anonymous: true },
    ),
};

// Metals Pricing API
export interface MetalPrice {
  metal: string;
  symbol: string;
  price: number | null;
  change_percent: number;
  unit: string;
  currency: string;
  last_updated: string;
  category?: "precious" | "base" | "critical";
  source?: string;
  error?: string;
}

export interface MetalPricesResponse {
  metals: MetalPrice[];
  timestamp: string;
  cached: boolean;
}

export interface HistoricalDataPoint {
  date: string;
  open: number;
  high: number;
  low: number;
  close: number;
}

export interface MetalHistoricalResponse {
  symbol: string;
  data: HistoricalDataPoint[];
  days: number;
  timestamp: string;
}

export const metalsAPI = {
  getPrices: () => apiFetch<MetalPricesResponse>("/metals/prices/"),

  getHistorical: (symbol: string, days?: number) => {
    const query = days ? `?days=${encodeURIComponent(String(days))}` : "";
    return apiFetch<MetalHistoricalResponse>(
      `/metals/historical/${symbol}/${query}`,
    );
  },
};

// Investor Tools API
//
// Every tool returns its own payload shape and each tool page narrows it to
// its own interface (`as DilutionData` etc.), so the client stays untyped
// here on purpose: a shared structural type would have to be edited for every
// backend change and would still be cast away at the call site.
// eslint-disable-next-line @typescript-eslint/no-explicit-any -- per-tool payloads are narrowed by each tool page in app/investor-tools
export type ToolPayload = any;

// Imported here rather than at the top: this block is its only user, and the
// import travels with it.
import { trackTool } from "@/lib/analytics";

/**
 * One tool request: `tool_run` with the tool's slug from
 * app/investor-tools/tools.ts (not always the endpoint's name:
 * stock-comparison is the stock-comparator tool), then the fetch and the
 * tier-gate check. Every tool page goes through toolsAPI, so counting here
 * covers all of them. The picker tools' first request, with no params,
 * only loads the company list; they pass `{ count: false }` for it.
 */
interface RunToolOptions {
  /** false: not a run (the picker's company-list load on opening). */
  count?: boolean;
}

function runTool(
  slug: string,
  endpoint: string,
  params: Record<string, string> = {},
  { count = true }: RunToolOptions = {},
) {
  const companyId = params.company_id;
  if (count) {
    trackTool("run", {
      tool: slug,
      ...(companyId && /^\d+$/.test(companyId)
        ? { company_id: Number(companyId) }
        : {}),
    });
  }
  const q = new URLSearchParams(params).toString();
  return apiFetch<ToolPayload>(`/tools/${endpoint}/${q ? `?${q}` : ""}`).then(
    applyTierGate,
  );
}

/** One toolsAPI entry: the tool's slug, and its endpoint where the two
 *  differ (stock-comparator calls stock-comparison). */
const tool =
  (slug: string, endpoint = slug) =>
  (params: Record<string, string> = {}, opts?: RunToolOptions) =>
    runTool(slug, endpoint, params, opts);

export const toolsAPI = {
  gradeRanker: tool("grade-ranker"),
  peerComparison: tool("peer-comparison"),
  financingFlow: tool("financing-flow"),
  sectorPulse: tool("sector-pulse"),
  drillScanner: tool("drill-scanner"),
  catalystCalendar: tool("catalyst-calendar"),
  portfolioXray: tool("portfolio-xray"),
  propertyValuation: tool("property-valuation"),
  stockComparison: tool("stock-comparator", "stock-comparison"),
  resourceGrowth: tool("resource-growth"),
  dilutionTracker: tool("dilution-tracker"),
  unusualActivity: tool("unusual-activity"),
  catalystImpact: tool("catalyst-impact"),
  dueDiligence: tool("due-diligence"),
  metalCorrelation: tool("metal-correlation"),
  liquidityScreener: tool("liquidity-screener"),
  signalToNoise: tool("signal-to-noise"),
  warrantRadar: tool("warrant-radar"),
  insiderPlacements: tool("insider-placements"),
};

// Watchlist API (company watchlist powering the dashboard daily briefing)
export interface WatchlistCompanyBrief {
  id: number;
  name: string;
  ticker: string;
  exchange: string;
}

export interface WatchlistResponse {
  watchlist_name: string;
  company_count: number;
  companies: WatchlistCompanyBrief[];
}

export const watchlistAPI = {
  get: (accessToken: string) =>
    apiFetch<WatchlistResponse>("/watchlist/", {
      headers: { Authorization: `Bearer ${accessToken}` },
    }),
  /** Flip membership, or with `watched` set it to that value (idempotent:
   *  safe when the current state is not known yet). */
  toggle: (companyId: number, accessToken: string, watched?: boolean) =>
    apiFetch<{ company_id: number; watched: boolean }>("/watchlist/toggle/", {
      method: "POST",
      headers: { Authorization: `Bearer ${accessToken}` },
      body: JSON.stringify(
        watched === undefined
          ? { company_id: companyId }
          : { company_id: companyId, watched },
      ),
    }),
};

// Dashboard API
export const dashboardAPI = {
  // The briefing's shape is owned by components/dashboard/DailyBriefing.tsx,
  // which narrows the response to its own `Briefing` interface.
  dailyBriefing: (accessToken: string) =>
    apiFetch<unknown>("/dashboard/daily-briefing/", {
      headers: { Authorization: `Bearer ${accessToken}` },
    }),
  setBriefingEmail: (enabled: boolean, accessToken: string) =>
    apiFetch<{ email_briefing_enabled: boolean }>(
      "/dashboard/briefing-email/",
      {
        method: "POST",
        headers: { Authorization: `Bearer ${accessToken}` },
        body: JSON.stringify({ enabled }),
      },
    ),
  setWeeklyReportEmail: (enabled: boolean, accessToken: string) =>
    apiFetch<{ email_weekly_industry_report_enabled: boolean }>(
      "/dashboard/weekly-report-email/",
      {
        method: "POST",
        headers: { Authorization: `Bearer ${accessToken}` },
        body: JSON.stringify({ enabled }),
      },
    ),
};

// News Releases API
export interface NewsRelease {
  id: number;
  company: number;
  company_name?: string;
  project?: number | null;
  title: string;
  release_type: string;
  release_date: string;
  summary: string;
  full_text: string;
  url: string;
  is_material: boolean;
  created_at: string;
  updated_at: string;
  /** The Adjective Assay's band (lib/adjectiveAssay.ts), or null. */
  assay?: AssayBand | null;
}

export interface NewsReleasesResponse {
  financial: NewsRelease[];
  non_financial: NewsRelease[];
  last_updated: string | null;
  financial_count: number;
  non_financial_count: number;
  /** 90 when no release on file is that recent (or there is none); null
   *  otherwise. Absent from servers before 2026-12-04, as the three below. */
  quiet_days?: number | null;
  /** Where the company's releases on file begin and end. */
  first_release_date?: string | null;
  last_release_date?: string | null;
  /** The next MD&A's regulatory deadline, given with `quiet_days` where the
   *  company's year-end is known. */
  next_mda_due?: string | null;
}

export interface ScrapeNewsResponse {
  status: string;
  message: string;
  financial_count: number;
  non_financial_count: number;
  last_scraped: string;
  error?: string;
}

export const newsAPI = {
  getNewsReleases: (companyId: number) =>
    apiFetch<NewsReleasesResponse>(`/companies/${companyId}/news-releases/`),

  scrapeNews: (companyId: number) =>
    apiFetch<ScrapeNewsResponse>(`/companies/${companyId}/scrape-news/`, {
      method: "POST",
    }),
};

// Company Portal - Resources API
export const companyResourceAPI = {
  getAll: (
    accessToken: string,
    params?: { company?: number; category?: string; is_public?: boolean },
  ) => {
    const query = toQuery(params);
    return apiFetch<{ results: CompanyResource[] }>(
      `/company-portal/resources/${query ? `?${query}` : ""}`,
      {
        headers: { Authorization: `Bearer ${accessToken}` },
      },
    );
  },

  getById: (accessToken: string, id: number) =>
    apiFetch<CompanyResource>(`/company-portal/resources/${id}/`, {
      headers: { Authorization: `Bearer ${accessToken}` },
    }),

  create: (accessToken: string, formData: FormData) =>
    fetch(`${API_BASE_URL}/company-portal/resources/`, {
      method: "POST",
      headers: { Authorization: `Bearer ${accessToken}` },
      body: formData, // FormData for file uploads - don't set Content-Type
    }).then((res) => {
      if (!res.ok) throw new Error("Failed to create resource");
      return res.json() as Promise<CompanyResource>;
    }),

  update: (accessToken: string, id: number, formData: FormData) =>
    fetch(`${API_BASE_URL}/company-portal/resources/${id}/`, {
      method: "PATCH",
      headers: { Authorization: `Bearer ${accessToken}` },
      body: formData,
    }).then((res) => {
      if (!res.ok) throw new Error("Failed to update resource");
      return res.json() as Promise<CompanyResource>;
    }),

  delete: (accessToken: string, id: number) =>
    fetch(`${API_BASE_URL}/company-portal/resources/${id}/`, {
      method: "DELETE",
      headers: { Authorization: `Bearer ${accessToken}` },
    }).then((res) => {
      if (!res.ok) throw new Error("Failed to delete resource");
      // DELETE returns 204 No Content - don't try to parse JSON
      return;
    }),

  getMyResources: (accessToken: string) =>
    apiFetch<{ results: CompanyResource[] }>(
      `/company-portal/resources/my_resources/`,
      {
        headers: { Authorization: `Bearer ${accessToken}` },
      },
    ),

  // NOTE: a getByCategory helper targeting /resources/by_category/ was
  // removed — no such action exists on the backend ViewSet (it 404'd);
  // use getAll with the `category` query param instead.
};

// Company Portal - Speaking Events API
export const speakingEventAPI = {
  getAll: (params?: {
    company?: number;
    event_type?: string;
    is_published?: boolean;
  }) => {
    const query = toQuery(params);
    return apiFetch<{ results: SpeakingEvent[] }>(
      `/company-portal/events/${query ? `?${query}` : ""}`,
    );
  },

  getById: (id: number) =>
    apiFetch<SpeakingEvent>(`/company-portal/events/${id}/`),

  create: (accessToken: string, data: Partial<SpeakingEvent>) =>
    apiFetch<SpeakingEvent>(`/company-portal/events/`, {
      method: "POST",
      headers: { Authorization: `Bearer ${accessToken}` },
      body: JSON.stringify(data),
    }),

  update: (accessToken: string, id: number, data: Partial<SpeakingEvent>) =>
    apiFetch<SpeakingEvent>(`/company-portal/events/${id}/`, {
      method: "PATCH",
      headers: { Authorization: `Bearer ${accessToken}` },
      body: JSON.stringify(data),
    }),

  delete: (accessToken: string, id: number) =>
    apiFetch<void>(`/company-portal/events/${id}/`, {
      method: "DELETE",
      headers: { Authorization: `Bearer ${accessToken}` },
    }),

  getMyEvents: (accessToken: string) =>
    apiFetch<{ results: SpeakingEvent[] }>(
      `/company-portal/events/my_events/`,
      {
        headers: { Authorization: `Bearer ${accessToken}` },
      },
    ),

  getUpcoming: () =>
    apiFetch<{ results: SpeakingEvent[] }>(`/company-portal/events/upcoming/`),

  // Publish/unpublish: no publish/unpublish actions exist on the backend
  // ViewSet (the old helpers 404'd on first use) — PATCH is_published instead.
  setPublished: (accessToken: string, id: number, isPublished: boolean) =>
    apiFetch<SpeakingEvent>(`/company-portal/events/${id}/`, {
      method: "PATCH",
      headers: { Authorization: `Bearer ${accessToken}` },
      body: JSON.stringify({ is_published: isPublished }),
    }),
};

// Company Portal - Access Request API
import type {
  CompanyAccessRequest,
  CompanyAccessRequestCreate,
  MyRequestResponse,
  AccessRequestChoices,
} from "@/types/api";

export const accessRequestAPI = {
  // Get current user's pending request or status
  getMyRequest: (accessToken: string) =>
    apiFetch<CompanyAccessRequest | MyRequestResponse>(
      `/company-portal/access-requests/my_request/`,
      {
        headers: { Authorization: `Bearer ${accessToken}` },
      },
    ),

  // Get all user's requests
  getAll: (accessToken: string) =>
    apiFetch<{ results: CompanyAccessRequest[] }>(
      `/company-portal/access-requests/`,
      {
        headers: { Authorization: `Bearer ${accessToken}` },
      },
    ),

  // Create a new access request
  create: (accessToken: string, data: CompanyAccessRequestCreate) =>
    apiFetch<CompanyAccessRequest>(`/company-portal/access-requests/`, {
      method: "POST",
      headers: { Authorization: `Bearer ${accessToken}` },
      body: JSON.stringify(data),
    }),

  // Cancel a pending request
  cancel: (accessToken: string, requestId: number) =>
    apiFetch<void>(`/company-portal/access-requests/${requestId}/`, {
      method: "DELETE",
      headers: { Authorization: `Bearer ${accessToken}` },
    }),

  // Get dropdown choices
  getChoices: (accessToken: string) =>
    apiFetch<AccessRequestChoices>(`/company-portal/access-requests/choices/`, {
      headers: { Authorization: `Bearer ${accessToken}` },
    }),

  // Admin: Get all pending requests
  getPending: (accessToken: string) =>
    apiFetch<{ results: CompanyAccessRequest[]; count: number }>(
      `/company-portal/access-requests/pending/`,
      {
        headers: { Authorization: `Bearer ${accessToken}` },
      },
    ),

  // Admin: Review (approve/reject) a request
  review: (
    accessToken: string,
    requestId: number,
    action: "approve" | "reject",
    notes?: string,
  ) =>
    apiFetch<{ message: string; request: CompanyAccessRequest }>(
      `/company-portal/access-requests/${requestId}/review/`,
      {
        method: "POST",
        headers: { Authorization: `Bearer ${accessToken}` },
        body: JSON.stringify({ action, notes: notes || "" }),
      },
    ),
};

// ============================================================================
// STORE API
// ============================================================================

export interface StoreProductFilters {
  category?: string;
  product_type?: "physical" | "digital";
  badge?: string;
  min_price?: number;
  max_price?: number;
  ordering?: "price_cents" | "-price_cents" | "-created_at" | "-total_sold";
  search?: string;
}

export const storeAPI = {
  // Categories
  categories: {
    getAll: () => apiFetch<{ results: StoreCategory[] }>("/store/categories/"),

    getBySlug: (slug: string) =>
      apiFetch<StoreCategory>(`/store/categories/${slug}/`),
  },

  // Products
  products: {
    getAll: (filters?: StoreProductFilters) => {
      const params = new URLSearchParams();
      if (filters) {
        // The backend reads `sort` (price_asc|price_desc|popular|newest) and
        // `type`, NOT DRF-style `ordering`/`product_type` — those were sent
        // before, silently ignored, and the store's sort dropdown and
        // physical/digital filter did nothing.
        const orderingToSort: Record<string, string> = {
          price_cents: "price_asc",
          "-price_cents": "price_desc",
          "-total_sold": "popular",
          "-created_at": "newest",
        };
        Object.entries(filters).forEach(([key, value]) => {
          if (value === undefined) return;
          if (key === "ordering") {
            params.append("sort", orderingToSort[String(value)] ?? "newest");
          } else if (key === "product_type") {
            params.append("type", String(value));
          } else {
            params.append(key, String(value));
          }
        });
      }
      const query = params.toString();
      return apiFetch<{ results: StoreProductList[]; count: number }>(
        `/store/products/${query ? `?${query}` : ""}`,
      );
    },

    getBySlug: (slug: string) =>
      apiFetch<StoreProductDetail>(`/store/products/${slug}/`),

    // Backend `featured` action returns a BARE array, not {results: ...}
    getFeatured: () =>
      apiFetch<StoreProductList[]>("/store/products/featured/"),

    getByCategory: (categorySlug: string) =>
      apiFetch<{ results: StoreProductList[] }>(
        `/store/products/?category=${encodeURIComponent(categorySlug)}`,
      ),

    // Detail routes are keyed by SLUG (StoreProductViewSet.lookup_field):
    // passing the numeric id 404'd on every share/inquiry
    share: (
      accessToken: string,
      productSlug: string,
      sharedTo: "forum" | "inquiry" | "direct_message",
      destinationId: string,
    ) =>
      apiFetch<{ id: number; message: string }>(
        `/store/products/${productSlug}/share/`,
        {
          method: "POST",
          headers: { Authorization: `Bearer ${accessToken}` },
          body: JSON.stringify({
            shared_to: sharedTo,
            destination_id: destinationId,
          }),
        },
      ),

    inquire: (
      accessToken: string,
      productSlug: string,
      message: string,
      phone?: string,
      preferredContact?: "email" | "phone",
    ) =>
      apiFetch<StoreProductInquiry>(`/store/products/${productSlug}/inquire/`, {
        method: "POST",
        headers: { Authorization: `Bearer ${accessToken}` },
        body: JSON.stringify({
          message,
          phone,
          preferred_contact: preferredContact || "email",
        }),
      }),
  },

  // Cart
  cart: {
    get: (accessToken?: string) => {
      const headers: Record<string, string> = {};
      if (accessToken) headers["Authorization"] = `Bearer ${accessToken}`;
      return apiFetch<StoreCart>("/store/cart/", { headers });
    },

    add: (accessToken: string | undefined, item: AddToCartRequest) => {
      const headers: Record<string, string> = {};
      if (accessToken) headers["Authorization"] = `Bearer ${accessToken}`;
      return apiFetch<{ success: boolean; cart: StoreCart }>(
        "/store/cart/add/",
        {
          method: "POST",
          headers,
          body: JSON.stringify(item),
        },
      ).then((res) => res.cart);
    },

    updateItem: (
      accessToken: string | undefined,
      itemId: number,
      data: UpdateCartItemRequest,
    ) => {
      const headers: Record<string, string> = {};
      if (accessToken) headers["Authorization"] = `Bearer ${accessToken}`;
      return apiFetch<{ success: boolean; cart: StoreCart }>(
        `/store/cart/items/${itemId}/`,
        {
          method: "PUT",
          headers,
          body: JSON.stringify(data),
        },
      ).then((res) => res.cart);
    },

    removeItem: (accessToken: string | undefined, itemId: number) => {
      const headers: Record<string, string> = {};
      if (accessToken) headers["Authorization"] = `Bearer ${accessToken}`;
      return apiFetch<{ success: boolean; cart: StoreCart }>(
        `/store/cart/items/${itemId}/`,
        {
          method: "DELETE",
          headers,
        },
      ).then((res) => res.cart);
    },

    clear: (accessToken: string | undefined) => {
      const headers: Record<string, string> = {};
      if (accessToken) headers["Authorization"] = `Bearer ${accessToken}`;
      return apiFetch<{ success: boolean; cart: StoreCart }>(
        "/store/cart/clear/",
        {
          method: "POST",
          headers,
        },
      ).then((res) => res.cart);
    },
  },

  // Orders
  orders: {
    getAll: (accessToken: string) =>
      apiFetch<{ results: StoreOrder[] }>("/store/orders/", {
        headers: { Authorization: `Bearer ${accessToken}` },
      }),

    getById: (accessToken: string, orderId: number) =>
      apiFetch<StoreOrder>(`/store/orders/${orderId}/`, {
        headers: { Authorization: `Bearer ${accessToken}` },
      }),
  },

  // Shipping
  shipping: {
    getRates: (country?: string) => {
      const query = country ? `?country=${encodeURIComponent(country)}` : "";
      return apiFetch<StoreShippingRate[]>(`/store/shipping-rates/${query}`);
    },

    calculate: (accessToken: string | undefined, country: string) => {
      const headers: Record<string, string> = {};
      if (accessToken) headers["Authorization"] = `Bearer ${accessToken}`;
      // POST with a body: the backend action is methods=['post'] and reads
      // request.data — the old GET-with-query-param form was a guaranteed 405
      return apiFetch<CalculateShippingResponse>(
        `/store/shipping-rates/calculate/`,
        {
          method: "POST",
          headers,
          body: JSON.stringify({ country }),
        },
      );
    },
  },

  // Checkout
  checkout: (accessToken: string, data: StoreCheckoutRequest) =>
    apiFetch<StoreCheckoutResponse>("/store/checkout/", {
      method: "POST",
      headers: { Authorization: `Bearer ${accessToken}` },
      body: JSON.stringify(data),
    }),

  // Ticker (recent purchases)
  ticker: {
    getRecent: (limit?: number) => {
      const query = limit ? `?limit=${limit}` : "";
      return apiFetch<{ results: StoreRecentPurchase[] }>(
        `/store/ticker/${query}`,
      );
    },
  },
};

// ============================================================================
// Store Admin API
// ============================================================================

export interface StoreProductAdmin {
  id: number;
  name: string;
  slug: string;
  description: string;
  short_description: string;
  category: number | null;
  category_name?: string;
  price_cents: number;
  price_dollars?: number;
  compare_at_price_cents: number | null;
  compare_at_price_dollars?: number | null;
  product_type: "physical" | "digital";
  sku: string | null;
  inventory_count: number;
  weight_grams: number;
  is_active: boolean;
  is_featured: boolean;
  badges: string[];
  provenance_info: string;
  authentication_docs: string[];
  min_price_for_inquiry: number;
  total_sold: number;
  primary_image?: string;
  variant_count?: number;
  image_count?: number;
  images?: StoreProductImage[];
  variants?: StoreProductVariant[];
  digital_assets?: StoreDigitalAsset[];
  created_at: string;
  updated_at: string;
}

export interface StoreDigitalAsset {
  id: number;
  file_url: string;
  file_name: string;
  file_size_bytes: number;
  file_size_mb: number;
  download_limit: number;
  expiry_hours: number;
  created_at: string;
}

export interface StoreCategoryAdmin {
  id: number;
  name: string;
  slug: string;
  description: string;
  display_order: number;
  icon: string;
  is_active: boolean;
  product_count: number;
  created_at: string;
  updated_at: string;
}

export interface StoreOrderAdmin {
  id: number;
  user: number | null;
  user_email: string;
  user_name: string;
  status: string;
  subtotal_cents: number;
  subtotal_dollars: number;
  shipping_cents: number;
  shipping_dollars: number;
  tax_cents: number;
  tax_dollars: number;
  total_cents: number;
  total_dollars: number;
  shipping_address: ShippingAddress | null;
  customer_email: string;
  tracking_number: string | null;
  shipped_at: string | null;
  delivered_at: string | null;
  paid_at: string | null;
  items: {
    id: number;
    product_name: string;
    variant_name: string;
    quantity: number;
    price_cents: number;
    price_dollars: number;
  }[];
  created_at: string;
  updated_at: string;
}

export interface StoreOrderStats {
  total_orders: number;
  pending_orders: number;
  processing_orders: number;
  shipped_orders: number;
  delivered_orders: number;
  total_revenue_cents: number;
  total_revenue_dollars: number;
  last_30_days_orders: number;
  last_30_days_revenue_cents: number;
  last_30_days_revenue_dollars: number;
}

// Helper type for paginated responses
interface PaginatedResponse<T> {
  count: number;
  next: string | null;
  previous: string | null;
  results: T[];
}

export const storeAdminAPI = {
  // Categories
  categories: {
    getAll: async (accessToken: string): Promise<StoreCategoryAdmin[]> => {
      const response = await apiFetch<PaginatedResponse<StoreCategoryAdmin>>(
        "/admin/store/categories/",
        {
          headers: { Authorization: `Bearer ${accessToken}` },
        },
      );
      return response.results;
    },

    getById: (accessToken: string, id: number) =>
      apiFetch<StoreCategoryAdmin>(`/admin/store/categories/${id}/`, {
        headers: { Authorization: `Bearer ${accessToken}` },
      }),

    create: (accessToken: string, data: Partial<StoreCategoryAdmin>) =>
      apiFetch<StoreCategoryAdmin>("/admin/store/categories/", {
        method: "POST",
        headers: { Authorization: `Bearer ${accessToken}` },
        body: JSON.stringify(data),
      }),

    update: (
      accessToken: string,
      id: number,
      data: Partial<StoreCategoryAdmin>,
    ) =>
      apiFetch<StoreCategoryAdmin>(`/admin/store/categories/${id}/`, {
        method: "PUT",
        headers: { Authorization: `Bearer ${accessToken}` },
        body: JSON.stringify(data),
      }),

    delete: (accessToken: string, id: number) =>
      apiFetch<void>(`/admin/store/categories/${id}/`, {
        method: "DELETE",
        headers: { Authorization: `Bearer ${accessToken}` },
      }),
  },

  // Products
  products: {
    getAll: async (
      accessToken: string,
      params?: {
        search?: string;
        category?: number;
        is_active?: boolean;
        type?: string;
        in_stock?: boolean;
      },
    ): Promise<StoreProductAdmin[]> => {
      const query = new URLSearchParams();
      if (params?.search) query.set("search", params.search);
      if (params?.category) query.set("category", String(params.category));
      if (params?.is_active !== undefined)
        query.set("is_active", String(params.is_active));
      if (params?.type) query.set("type", params.type);
      if (params?.in_stock !== undefined)
        query.set("in_stock", String(params.in_stock));
      const queryString = query.toString();
      const response = await apiFetch<PaginatedResponse<StoreProductAdmin>>(
        `/admin/store/products/${queryString ? `?${queryString}` : ""}`,
        {
          headers: { Authorization: `Bearer ${accessToken}` },
        },
      );
      return response.results;
    },

    getById: (accessToken: string, id: number) =>
      apiFetch<StoreProductAdmin>(`/admin/store/products/${id}/`, {
        headers: { Authorization: `Bearer ${accessToken}` },
      }),

    create: (accessToken: string, data: Partial<StoreProductAdmin>) =>
      apiFetch<StoreProductAdmin>("/admin/store/products/", {
        method: "POST",
        headers: { Authorization: `Bearer ${accessToken}` },
        body: JSON.stringify(data),
      }),

    update: (
      accessToken: string,
      id: number,
      data: Partial<StoreProductAdmin>,
    ) =>
      apiFetch<StoreProductAdmin>(`/admin/store/products/${id}/`, {
        method: "PUT",
        headers: { Authorization: `Bearer ${accessToken}` },
        body: JSON.stringify(data),
      }),

    patch: (
      accessToken: string,
      id: number,
      data: Partial<StoreProductAdmin>,
    ) =>
      apiFetch<StoreProductAdmin>(`/admin/store/products/${id}/`, {
        method: "PATCH",
        headers: { Authorization: `Bearer ${accessToken}` },
        body: JSON.stringify(data),
      }),

    delete: (accessToken: string, id: number) =>
      apiFetch<void>(`/admin/store/products/${id}/`, {
        method: "DELETE",
        headers: { Authorization: `Bearer ${accessToken}` },
      }),

    duplicate: (accessToken: string, id: number) =>
      apiFetch<StoreProductAdmin>(`/admin/store/products/${id}/duplicate/`, {
        method: "POST",
        headers: { Authorization: `Bearer ${accessToken}` },
      }),

    // Images
    addImage: (
      accessToken: string,
      productId: number,
      data: Partial<StoreProductImage>,
    ) =>
      apiFetch<StoreProductImage>(
        `/admin/store/products/${productId}/images/`,
        {
          method: "POST",
          headers: { Authorization: `Bearer ${accessToken}` },
          body: JSON.stringify(data),
        },
      ),

    // Variants
    addVariant: (
      accessToken: string,
      productId: number,
      data: Partial<StoreProductVariant>,
    ) =>
      apiFetch<StoreProductVariant>(
        `/admin/store/products/${productId}/variants/`,
        {
          method: "POST",
          headers: { Authorization: `Bearer ${accessToken}` },
          body: JSON.stringify(data),
        },
      ),

    // Digital Assets
    addDigitalAsset: (
      accessToken: string,
      productId: number,
      data: Partial<StoreDigitalAsset>,
    ) =>
      apiFetch<StoreDigitalAsset>(
        `/admin/store/products/${productId}/digital_assets/`,
        {
          method: "POST",
          headers: { Authorization: `Bearer ${accessToken}` },
          body: JSON.stringify(data),
        },
      ),
  },

  // Images
  images: {
    update: (
      accessToken: string,
      id: number,
      data: Partial<StoreProductImage>,
    ) =>
      apiFetch<StoreProductImage>(`/admin/store/images/${id}/`, {
        method: "PUT",
        headers: { Authorization: `Bearer ${accessToken}` },
        body: JSON.stringify(data),
      }),

    delete: (accessToken: string, id: number) =>
      apiFetch<void>(`/admin/store/images/${id}/`, {
        method: "DELETE",
        headers: { Authorization: `Bearer ${accessToken}` },
      }),
  },

  // Variants
  variants: {
    update: (
      accessToken: string,
      id: number,
      data: Partial<StoreProductVariant>,
    ) =>
      apiFetch<StoreProductVariant>(`/admin/store/variants/${id}/`, {
        method: "PUT",
        headers: { Authorization: `Bearer ${accessToken}` },
        body: JSON.stringify(data),
      }),

    delete: (accessToken: string, id: number) =>
      apiFetch<void>(`/admin/store/variants/${id}/`, {
        method: "DELETE",
        headers: { Authorization: `Bearer ${accessToken}` },
      }),
  },

  // Digital Assets
  digitalAssets: {
    update: (
      accessToken: string,
      id: number,
      data: Partial<StoreDigitalAsset>,
    ) =>
      apiFetch<StoreDigitalAsset>(`/admin/store/digital-assets/${id}/`, {
        method: "PUT",
        headers: { Authorization: `Bearer ${accessToken}` },
        body: JSON.stringify(data),
      }),

    delete: (accessToken: string, id: number) =>
      apiFetch<void>(`/admin/store/digital-assets/${id}/`, {
        method: "DELETE",
        headers: { Authorization: `Bearer ${accessToken}` },
      }),
  },

  // Orders
  orders: {
    getAll: async (
      accessToken: string,
      params?: { status?: string; search?: string },
    ): Promise<StoreOrderAdmin[]> => {
      const query = new URLSearchParams();
      if (params?.status) query.set("status", params.status);
      if (params?.search) query.set("search", params.search);
      const queryString = query.toString();
      const response = await apiFetch<PaginatedResponse<StoreOrderAdmin>>(
        `/admin/store/orders/${queryString ? `?${queryString}` : ""}`,
        {
          headers: { Authorization: `Bearer ${accessToken}` },
        },
      );
      return response.results;
    },

    getById: (accessToken: string, id: number) =>
      apiFetch<StoreOrderAdmin>(`/admin/store/orders/${id}/`, {
        headers: { Authorization: `Bearer ${accessToken}` },
      }),

    update: (accessToken: string, id: number, data: Partial<StoreOrderAdmin>) =>
      apiFetch<StoreOrderAdmin>(`/admin/store/orders/${id}/`, {
        method: "PATCH",
        headers: { Authorization: `Bearer ${accessToken}` },
        body: JSON.stringify(data),
      }),

    getStats: (accessToken: string) =>
      apiFetch<StoreOrderStats>("/admin/store/orders/stats/", {
        headers: { Authorization: `Bearer ${accessToken}` },
      }),
  },
};

// ============================================================================
// Platform Subscription API
// ============================================================================

export interface PlatformTier {
  id: "explorer" | "prospector" | "miner";
  name: string;
  tagline: string;
  monthly_price_cents: number;
  annual_price_cents: number;
  monthly_price: string;
  annual_price: string;
  annual_savings?: string;
  trial_days: number;
  features: Record<string, unknown>;
}

// ============================================================================
// Company Plan — a mining company paying to edit its own page
// ============================================================================

/** GET /company/plan/ — public pricing. Not a platform tier. */
export interface CompanyPlan {
  id: "company";
  name: string;
  tagline: string;
  audience: "company";
  monthly_price_cents: number;
  annual_price_cents: number;
  monthly_price: string;
  annual_price: string;
  annual_savings: string;
  trial_days: number;
  currency: string;
}

/** GET /company/subscription/ — the caller's own company plan. */
export interface CompanySubscriptionStatus {
  company: { id: number; name: string; slug: string } | null;
  is_representative: boolean;
  can_edit: boolean;
  requires_subscription: boolean;
  has_subscription: boolean;
  is_active: boolean;
  status: string | null;
  plan_type: string | null;
  price_cents: number;
  trial_end: string | null;
  current_period_end: string | null;
  cancel_at_period_end: boolean;
  has_billing_account: boolean;
  trial_eligible: boolean;
}

export const companyPlanAPI = {
  getPlan: () => apiFetch<CompanyPlan>("/company/plan/"),

  getSubscription: (accessToken: string) =>
    apiFetch<CompanySubscriptionStatus>("/company/subscription/", {
      headers: { Authorization: `Bearer ${accessToken}` },
    }),

  createCheckout: (accessToken: string, interval: string, baseUrl?: string) =>
    apiFetch<{ checkout_url: string; session_id: string }>(
      "/company/checkout/",
      {
        method: "POST",
        headers: { Authorization: `Bearer ${accessToken}` },
        body: JSON.stringify({ interval, base_url: baseUrl }),
      },
    ),

  /** Reconcile a completed checkout instead of waiting on the webhook. */
  confirmCheckout: (accessToken: string, sessionId: string) =>
    apiFetch<{ status: string; is_active: boolean }>(
      "/company/checkout/confirm/",
      {
        method: "POST",
        headers: { Authorization: `Bearer ${accessToken}` },
        body: JSON.stringify({ session_id: sessionId }),
      },
    ),

  getBillingPortal: (accessToken: string, returnUrl?: string) =>
    apiFetch<{ portal_url: string }>("/company/billing-portal/", {
      method: "POST",
      headers: { Authorization: `Bearer ${accessToken}` },
      body: JSON.stringify({ return_url: returnUrl }),
    }),
};

/** GET /platform/subscription/ — the caller's own plan, as the server sees it. */
export interface PlatformSubscriptionStatus {
  tier: string;
  effective_tier: string;
  /** False once this customer has had a paid subscription: one trial each. */
  trial_eligible: boolean;
  /** False for a comp grant, which has no Stripe customer and so no portal. */
  has_billing_account: boolean;
  status: string;
  is_active: boolean;
  plan_interval: string | null;
  price_cents: number;
  trial_end: string | null;
  current_period_end: string | null;
  cancel_at_period_end: boolean;
  features: Record<string, unknown>;
}

export const platformAPI = {
  getTiers: () => apiFetch<{ tiers: PlatformTier[] }>("/platform/tiers/"),

  /** Public. What a brand-new registration actually grants right now — the
   *  grant sits behind an env var, so copy has to ask rather than assume. */
  getSignupOffer: () => apiFetch<SignupOffer>("/platform/signup-offer/"),

  /**
   * Reconcile a completed checkout instead of waiting on the webhook.
   * Returns 202 while Stripe still reports the session as unpaid.
   */
  confirmCheckout: (accessToken: string, sessionId: string) =>
    apiFetch<{ status: string; tier?: string; effective_tier?: string }>(
      "/platform/checkout/confirm/",
      {
        method: "POST",
        headers: { Authorization: `Bearer ${accessToken}` },
        body: JSON.stringify({ session_id: sessionId }),
      },
    ),

  getSubscription: (accessToken: string) =>
    apiFetch<PlatformSubscriptionStatus>("/platform/subscription/", {
      headers: { Authorization: `Bearer ${accessToken}` },
    }),

  createCheckout: (
    accessToken: string,
    tier: string,
    interval: string,
    baseUrl?: string,
  ) =>
    apiFetch<{ checkout_url: string; session_id: string }>(
      "/platform/checkout/",
      {
        method: "POST",
        headers: { Authorization: `Bearer ${accessToken}` },
        body: JSON.stringify({ tier, interval, base_url: baseUrl }),
      },
    ),

  getBillingPortal: (accessToken: string, returnUrl?: string) =>
    apiFetch<{ portal_url: string }>("/platform/billing-portal/", {
      method: "POST",
      headers: { Authorization: `Bearer ${accessToken}` },
      body: JSON.stringify({ return_url: returnUrl }),
    }),
};

// Re-export types for convenience
export type {
  Company,
  Project,
  ResourceEstimate,
  Financing,
  ChatRequest,
  ChatResponse,
  ChatMessage,
  CompanyResource,
  SpeakingEvent,
  CompanySubscription,
  SubscriptionInvoice,
  CheckoutSessionResponse,
  BillingPortalResponse,
  CompanyAccessRequest,
  CompanyAccessRequestCreate,
  MyRequestResponse,
  AccessRequestChoices,
  // Store types
  StoreCategory,
  StoreProductList,
  StoreProductDetail,
  StoreProductImage,
  StoreProductVariant,
  StoreCart,
  StoreCartItem,
  StoreOrder,
  StoreOrderItem,
  StoreShippingRate,
  StoreRecentPurchase,
  StoreProductShare,
  StoreProductInquiry,
  ProductBadge,
  OrderStatus,
  InquiryStatus,
  ShippingAddress,
  AddToCartRequest,
  UpdateCartItemRequest,
  StoreCheckoutRequest,
  StoreCheckoutResponse,
  CalculateShippingResponse,
} from "@/types/api";

// Forgot password (core/views/password_reset.py). Both are anonymous; the
// request endpoint answers the same whether or not the address has an account.
export const passwordResetAPI = {
  request: (email: string) =>
    apiFetch<{ message: string }>("/auth/password-reset/", {
      method: "POST",
      body: JSON.stringify({ email }),
    }),
  confirm: (uid: string, token: string, password: string) =>
    apiFetch<{ message: string }>("/auth/password-reset/confirm/", {
      method: "POST",
      body: JSON.stringify({ uid, token, password }),
    }),
};
