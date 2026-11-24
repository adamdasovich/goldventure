// Lightweight gtag conversion helpers.
//
// GA4 (and, if NEXT_PUBLIC_GOOGLE_ADS_ID is set, the Google Ads tag) is loaded
// once by components/GoogleAnalytics.tsx. These fire the standard GA4 events —
// `sign_up` and `purchase` — which Google Ads imports as conversions after you
// link the GA4 property. If you also create native Google Ads conversion
// actions, drop their "send-to" labels (AW-XXXXXXX/LABEL) into the two env vars
// below and they fire directly too. Everything no-ops safely when gtag is absent.

type GtagParams = Record<string, unknown>;

function callGtag(...args: unknown[]): void {
  if (typeof window === "undefined") return;
  const w = window as unknown as { gtag?: (...a: unknown[]) => void };
  if (typeof w.gtag === "function") w.gtag(...args);
}

function track(
  eventName: string,
  params: GtagParams,
  adsSendTo?: string,
): void {
  callGtag("event", eventName, params);
  if (adsSendTo) {
    callGtag("event", "conversion", { send_to: adsSendTo, ...params });
  }
}

/** Free-account registration completed. `userType` is what the visitor
 *  picked at sign-up (investor, prospector, mining_company, broker). */
export function trackSignUp(method = "email", userType?: string): void {
  const params: GtagParams = { method };
  if (userType) params.user_type = userType;
  track("sign_up", params, process.env.NEXT_PUBLIC_ADS_SIGNUP_SEND_TO);
}

/** Paid subscription completed (Stripe checkout returned success). */
export function trackSubscribe(
  tier?: string,
  value?: number,
  currency = "CAD",
): void {
  const params: GtagParams = { currency };
  if (typeof value === "number") params.value = value;
  if (tier) {
    params.items = [{ item_id: tier, item_name: `${tier} subscription` }];
  }
  track("purchase", params, process.env.NEXT_PUBLIC_ADS_SUBSCRIBE_SEND_TO);
}

/**
 * Ask Socrates usage. One GA4 event family, `socrates_<name>`, so the
 * funnel (open → question → source click / follow-up / cross-examine) reads
 * as one report. No-ops without gtag, like the two above.
 */
export type SocratesEvent =
  /* A click toward Socrates (mascot, chip, hero label, map card). */
  | "open"
  /* /ask-socrates loaded, however the reader got there. Not "open": the
     click that led here already fired that, and counting both halved the
     open -> question rate. */
  | "page_load"
  | "question"
  | "follow_up"
  | "cross_examine"
  | "source_click"
  | "dialogue_open"
  /* The page prefills the composer on a pick instead of sending, so these
     are not questions asked; the funnel counts "question" separately. */
  | "qotd_prefill"
  | "agora_prefill"
  | "guide_prompt"
  /* A signed-out visitor pressed Ask and got the account card: the gap
     between `open` and `question` that was invisible before. */
  | "signin_prompt"
  /* A question kept through sign-up and sent after the reload. */
  | "pending_sent"
  /* One of the /platform panel's preset questions. */
  | "preset"
  /* The published-answers library, and one answer opened from it. */
  | "answers_open"
  | "answer_click"
  /* A reader switched "Allow the editor to publish this dialogue" (`on`). */
  | "publish_consent"
  /* An owner took their dialogue's public page down from the menu. */
  | "public_page_taken_down"
  | "fart";

export function trackSocrates(
  name: SocratesEvent,
  params: GtagParams = {},
): void {
  track(`socrates_${name}`, params);
}

/** The JMI index cards on guides and commodity pages: `indexes_<name>`. */
export type IndexesEvent = "card_click" | "card_impression";

export function trackIndexes(
  name: IndexesEvent,
  params: GtagParams = {},
): void {
  track(`indexes_${name}`, params);
}

/** The Core Shack (the paid featured-company card): `core_shack_<name>`. */
export type CoreShackEvent =
  | "impression"
  | "expand"
  | "cta_click"
  | "ask_socrates"
  | "profile"
  | "watch"
  | "source_click";

export function trackCoreShack(
  name: CoreShackEvent,
  params: GtagParams = {},
): void {
  track(`core_shack_${name}`, params);
}

/**
 * The company watchlist: `watch_<name>`. `surface` says where the star was
 * (profile, directory, insiders, financings, news, tool, start_here,
 * core_shack); `signin_prompt` is a signed-out click, kept and carried out
 * after sign-in (`pending_added`); the email pair is the Saturday-briefing
 * offer shown at the first Watch.
 */
export type WatchEvent =
  | "add"
  | "remove"
  | "signin_prompt"
  | "pending_added"
  | "email_prompt_shown"
  | "email_prompt_accept"
  | "email_prompt_dismiss";

export function trackWatch(name: WatchEvent, params: GtagParams = {}): void {
  track(`watch_${name}`, params);
}

/**
 * The dashboard: `dashboard_<name>`. `start_here_step` carries `step`
 * (metals / watch / email / ask); `email_toggle` carries `email`
 * (briefing / weekly_report / alerts) and `enabled`.
 */
export type DashboardEvent =
  | "view"
  | "start_here_step"
  | "start_here_done"
  | "email_toggle"
  | "panel_click"
  | "hint_click";

export function trackDashboard(
  name: DashboardEvent,
  params: GtagParams = {},
): void {
  track(`dashboard_${name}`, params);
}

/**
 * The investor tools: `tool_<name>`, always with `tool` (the slug from
 * app/investor-tools/tools.ts). `run` is a data request the tool made,
 * `chip` a CompanyActions link, `related` a Related-tools card,
 * `ask_socrates` the tool page's Socrates link.
 */
export type ToolEvent = "view" | "run" | "chip" | "related" | "ask_socrates";

export function trackTool(name: ToolEvent, params: GtagParams = {}): void {
  track(`tool_${name}`, params);
}

/** Platform map cards and the Tools menu: `map_click` / `tools_menu_click`,
 *  with `key` (the card or the route). */
export function trackMapClick(key: string, params: GtagParams = {}): void {
  track("map_click", { key, ...params });
}

/** The homepage hero's links that are not Socrates questions: `hero_click`
 *  with `key` (e.g. "news"). */
export function trackHeroClick(key: string, params: GtagParams = {}): void {
  track("hero_click", { key, ...params });
}

export function trackToolsMenuClick(
  key: string,
  params: GtagParams = {},
): void {
  track("tools_menu_click", { key, ...params });
}

/**
 * The data exports page: `export_<name>`, with `export` (the catalog key).
 * `download` carries `has_params` (anything other than the defaults was
 * chosen); `refused` carries `code`
 * (export_daily_max, export_burst, ...); `signin_prompt` is a signed-out
 * visitor pressing Download.
 */
export type ExportEvent =
  "view" | "select" | "download" | "refused" | "signin_prompt" | "rerun";

export function trackExport(name: ExportEvent, params: GtagParams = {}): void {
  track(`export_${name}`, params);
}

/** Account notification settings: `notifications_<name>`. */
export type NotificationsEvent = "view" | "save";

export function trackNotifications(
  name: NotificationsEvent,
  params: GtagParams = {},
): void {
  track(`notifications_${name}`, params);
}
