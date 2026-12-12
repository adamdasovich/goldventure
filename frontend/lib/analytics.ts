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

/**
 * The owner's own visits. A browser that has held a superuser session tags
 * everything it sends to GA4 from then on, signed in or not: `traffic_type:
 * internal`, which GA4's Internal Traffic data filter reads, and
 * `internal_traffic: 1`, an event-scoped custom dimension a report can
 * exclude. Without it the owner's questions were 69 of the 114 answers in
 * the 28 days to 2026-11-25, in every Socrates count. The flag lives in
 * localStorage; components/GoogleAnalytics.tsx reads it before the first
 * event of each page load, and this covers a session that arrives without
 * one. To untag a browser: sign out, then
 * localStorage.removeItem("jmi_internal").
 */
export const INTERNAL_TRAFFIC_KEY = "jmi_internal";

export function markInternalTraffic(): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(INTERNAL_TRAFFIC_KEY, "1");
  } catch {
    // Storage blocked: this page load is still tagged below.
  }
  callGtag("set", { traffic_type: "internal", internal_traffic: 1 });
}

/** Free-account registration completed. `userType` is what the visitor
 *  picked at sign-up (investor, prospector, mining_company, broker). */
export function trackSignUp(method = "email", userType?: string): void {
  const params: GtagParams = { method };
  if (userType) params.user_type = userType;
  track("sign_up", params, process.env.NEXT_PUBLIC_ADS_SIGNUP_SEND_TO);
}

/**
 * The registration form itself (components/auth/RegisterModal.tsx,
 * 2026-12-02): `sign_up_form_shown`, `sign_up_form_error` (`reason`: role,
 * password, server) and `sign_up_form_closed` (closed without an account).
 * Each carries `trigger`, what the account wall interrupted (socrates,
 * watch, forum_join, none). Until then GA4 saw `sign_up` and the click that
 * led to the form, and nothing between: the form's own drop-off was a
 * guess.
 */
export type SignUpFormEvent = "shown" | "error" | "closed";

export function trackSignUpForm(
  name: SignUpFormEvent,
  params: GtagParams = {},
): void {
  track(`sign_up_form_${name}`, params);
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
  /* A marker in an answer was pressed ("Show me the receipts"); `kind` is
     what it pointed at: passage, document, record or computed. */
  | "receipt_open"
  | "dialogue_open"
  /* The page prefills the composer on a pick instead of sending, so these
     are not questions asked; the funnel counts "question" separately. */
  | "qotd_prefill"
  | "agora_prefill"
  /* The page's six example chips, which sent nothing until 2026-11-26:
     a member's pick filled the box (`label`). */
  | "example_prefill"
  /* A visitor with no session picked a suggestion on the page and it was
     asked at once, which shows the account card (lib/chipAsk.ts). `via`:
     page_example (with `label`), page_qotd, page_agora. The site's other
     chips say the same with `socrates_open` (their own `via`, surface
     modal) or `box_ask`; `signin_prompt` follows each. */
  | "chip_ask"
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
  /* Cross-Examine My Thesis (2026-12-05). `thesis_open`: the profile's
     "Cross-examine my thesis" put "I'm looking at {company} because " in
     the dock (`company_id`). `thesis_answer`: the server answered a
     question as a thesis (`surface`). `thesis_reasons_public`: the owner
     switched "Show my reasons if published" (`on`). */
  | "thesis_open"
  | "thesis_answer"
  | "thesis_reasons_public"
  /* An owner took their dialogue's public page down from the menu. */
  | "public_page_taken_down"
  /* The answer that took an account's lifetime count from 0 to 1. The
     server says so on the final event, so it is sent once per account:
     the account has now tried Socrates. */
  | "first_question"
  /* The server gave the question back (`counted` false on the final
     event): `kind` unwritten (he wrote nothing; since 2026-12-02) or
     not_on_file (the only finding was a company not on file; since
     2026-12-08). `surface` too. */
  | "question_returned"
  /* The first-question offer a new account gets on the page load after its
     registration (components/socrates/FirstQuestionOffer.tsx): the pop-up
     opened by itself, its question was sent, or it was closed with nothing
     asked. `key` is the rule that chose the question (companies, company,
     tool, default). Not "open": no launcher was pressed. */
  | "first_offer_shown"
  | "first_offer_sent"
  | "first_offer_closed"
  /* The question boxes on /companies, the guides and a company's Overview
     tab (components/socrates/AskBox.tsx). `box_ask`: a question was put
     through one, typed or by a chip that sends; `box_prefill`: a chip
     filled the box and nothing was sent. Both carry `via` (which box) and,
     for a chip, `label`; the guides add `guide`. */
  | "box_ask"
  | "box_prefill"
  /* The reader with no question left today (components/socrates/CapPanel,
     CapActions; lib/quota.ts). `cap_shown`: the cap panel stood in a
     surface that was open (`surface`). `cap_kept`: a question asked at the
     cap was kept instead of sent. `cap_refused`: the server refused one,
     the count having been used somewhere this page had not heard of.
     `cap_reminder` / `_cancel`: "Email me when I can ask again".
     `cap_saturday`: the one tap for "Ask this every Saturday" (`on`).
     `kept_use`: back with questions, the kept one was put in the box.
     The Watch button under the last answer sends `watch_*` with surface
     socrates_cap. */
  | "cap_shown"
  | "cap_kept"
  | "cap_refused"
  | "cap_reminder"
  | "cap_reminder_cancel"
  | "cap_saturday"
  /* "Tell me when unlimited is available" on the cap panel (beta only):
     the demand count the paid tier waits on (2026-12-02). */
  | "cap_upgrade_interest"
  /* A published answer's share row (/ask-socrates/q/<slug>): `method`
     copy_link, copy_takeaway, x, native; `slug`. */
  | "answer_share"
  /* The publish-consent prompt under a sourced answer: `on` 1 / 0
     (0 = "Not this one"). */
  | "consent_prompt"
  /* "Email me when it is added" under an answer that named a company his
     tools could not find (components/socrates/NotOnFileNotice.tsx,
     2026-12-07), and its Cancel. `surface` only: never the company's name
     or the question. */
  | "notify_added"
  | "notify_added_cancel"
  /* The editor's request to publish a dialogue, answered on the full
     page's banner: `answer` allow / decline. */
  | "publish_request"
  /* "He has answered this" under the question box: a published answer to
     the words in the box was shown (once per answer and surface) or
     opened. `surface` only. */
  | "related_shown"
  | "related_click"
  /* The companies on file a short text in the box names
     (components/socrates/CompanyMatchLine.tsx, 2026-12-08):
     `company_match_shown` once per surface, `company_match_click` when a
     profile link is opened (`kind` closest for the closest name), and
     `not_covered_shown` for "No company by that name is covered on this
     site". `surface` only: never the words typed or a company's name. */
  | "company_match_shown"
  | "company_match_click"
  | "not_covered_shown"
  | "kept_use"
  | "fart";

export function trackSocrates(
  name: SocratesEvent,
  params: GtagParams = {},
): void {
  track(`socrates_${name}`, params);
}

/** The JMI index cards on guides and commodity pages: `indexes_<name>`.
 *  `embed_open` / `embed_copy` (2026-12-04): the "Embed this chart" and
 *  "Member badge" boxes, with `kind` (chart, badge) and `target` (the index
 *  code or the company id). */
export type IndexesEvent =
  "card_click" | "card_impression" | "embed_open" | "embed_copy";

export function trackIndexes(
  name: IndexesEvent,
  params: GtagParams = {},
): void {
  track(`indexes_${name}`, params);
}

/** A share of the "What moved the JMI" card from its page
 *  (/indexes/<code>/moved, 2026-12-04): `jmi_card_share` with `method`
 *  (copy_link, x, native) and `code`, the name the personality layer's
 *  measures read. */
export function trackCardShare(method: string, code: string): void {
  track("jmi_card_share", { method, code });
}

/** A share of a company's Dilution Receipt (2026-12-04): `receipt_share`
 *  with `method` (copy_link, x, native) and the company id. */
export function trackReceiptShare(method: string, companyId: string): void {
  track("receipt_share", { method, company_id: companyId });
}

/** The Adjective Assay on a release row (2026-12-05): `assay_open` with
 *  the band (0 to 3) and the surface (news, profile_news, archive). */
export function trackAssay(band: number, surface: string): void {
  track("assay_open", { band, surface });
}

/** The Unimpressed mark opened on a financing (2026-12-05): `terms_mark_open`
 *  with the surface and the triggers that fired, comma-joined. */
export function trackTermsMark(surface: string, triggers: string): void {
  track("terms_mark_open", { surface, triggers });
}

/** A share of a published Release and the Record (2026-12-05):
 *  `record_share` with `method` and the release id. */
export function trackRecordShare(method: string, releaseId: string): void {
  track("record_share", { method, release_id: releaseId });
}

/** Phrase of the Week (2026-12-05): `phrase_rows_open` when a reader opens
 *  the rows behind a figure, with the figure's key. */
export function trackPhraseRows(figure: string): void {
  track("phrase_rows_open", { figure });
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
  | "email_prompt_dismiss"
  /* The other email taken from the prompt's "done" view, after the first
     (`email`: saturday or alerts; 2026-12-08). `accept` carries `email`
     too since then, `shown` carries `added`, `active` (companies in the
     preview with anything recorded, -1 with no preview) and `offer`
     (both, saturday, alerts), and `dismiss` carries `stage`. */
  | "email_prompt_second"
  /* The watchlist step after the first-question pop-up closes, for a new
     member with nothing watched (components/socrates/WatchlistNudge.tsx,
     2026-12-02): shown, closed with `watched` (how many were added). */
  | "nudge_shown"
  | "nudge_closed";

export function trackWatch(name: WatchEvent, params: GtagParams = {}): void {
  track(`watch_${name}`, params);
}

/**
 * The forums' index (/forums): `forums_<name>`. `join` / `leave` carry
 * `company_id` and `list` (active, suggested, mine, search); `signin_prompt`
 * is a signed-out Join, kept and carried out after sign-in
 * (`pending_joined`); `search` carries `results` (the count, never the
 * words typed).
 */
export type ForumsEvent =
  "join" | "leave" | "signin_prompt" | "pending_joined" | "search";

export function trackForums(name: ForumsEvent, params: GtagParams = {}): void {
  track(`forums_${name}`, params);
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
export type ToolEvent =
  | "view"
  | "run"
  | "chip"
  | "related"
  | "ask_socrates"
  /* "Save this view" (components/SaveViewButton.tsx, 2026-12-02):
     `signed_in` 1, or 0 when the account wall came first. */
  | "save_view";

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

/**
 * An A/B event (lib/experiments.ts): the test and the arm are in the event's
 * name (`ab_exposure_prof1_b`), so GA4 reports it with no custom dimension
 * registered; `manage.py ab_readout` reads them. Not sent from a browser
 * that has held a superuser session (the flag above): the owner's own looks
 * at a variant are not visitors.
 */
export function trackAb(eventName: string): void {
  if (typeof window === "undefined") return;
  try {
    if (window.localStorage.getItem(INTERNAL_TRAFFIC_KEY) === "1") return;
  } catch {
    // Storage blocked: send it.
  }
  track(eventName, {});
}
