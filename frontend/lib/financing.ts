/**
 * Financing forms: the vocabulary both review forms share.
 *
 * "Create New Financing" and "Add Closed Financing from Flag" are the same
 * wizard (components/financing/FinancingWizard) in two modes; the lists
 * here used to be copied into each modal and drifted apart.
 */

export const API_URL =
  process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000/api";

// Aligned to Financing.FINANCING_TYPES on the backend. 'flow_through' is no
// longer a type: it is an offering STRUCTURE (see STRUCTURE_KINDS).
export const FINANCING_TYPES = [
  {
    value: "private_placement",
    label: "Private Placement",
    description: "Non-public offering to select investors",
  },
  {
    value: "bought_deal",
    label: "Bought Deal",
    description: "Underwriter commits to full financing",
  },
  {
    value: "rights_offering",
    label: "Rights Offering",
    description: "Existing shareholders can purchase new shares",
  },
  {
    value: "warrant_exercise",
    label: "Warrant Exercise",
    description: "Existing warrant holders exercise their warrants",
  },
  {
    value: "debt",
    label: "Debt Financing",
    description: "Loan, credit facility or convertible debenture",
  },
  {
    value: "royalty_stream",
    label: "Royalty/Stream",
    description: "Upfront payment for future production royalties",
  },
  {
    value: "other",
    label: "Other",
    description: "Other type of financing (incl. public offering)",
  },
] as const;

export type FinancingType = (typeof FINANCING_TYPES)[number]["value"];

/** Types sold as securities: these carry one or more offering structures. */
export const EQUITY_TYPES: ReadonlySet<string> = new Set([
  "private_placement",
  "bought_deal",
  "rights_offering",
]);

export const STRUCTURE_KINDS = [
  {
    value: "wc_shares",
    label: "Working Capital Shares",
    short: "WC Shares",
    description: "Hard-dollar common shares",
    units: false,
    flowThrough: false,
  },
  {
    value: "wc_units",
    label: "Working Capital Units",
    short: "WC Units",
    description: "Hard-dollar units: one share plus warrant(s)",
    units: true,
    flowThrough: false,
  },
  {
    value: "ft_shares",
    label: "Flow-Through Shares",
    short: "FT Shares",
    description: "Tax-advantaged exploration shares",
    units: false,
    flowThrough: true,
  },
  {
    value: "ft_units",
    label: "Flow-Through Units",
    short: "FT Units",
    description: "Flow-through share plus warrant(s)",
    units: true,
    flowThrough: true,
  },
  {
    value: "ft_shares_s2",
    label: "Flow-Through Shares - Series II",
    short: "FT Shares II",
    description:
      "Second flow-through series at its own price (a charity or premium flow-through tranche)",
    units: false,
    flowThrough: true,
  },
  {
    value: "ft_units_s2",
    label: "Flow-Through Units - Series II",
    short: "FT Units II",
    description:
      "Second flow-through unit series at its own price (a charity or premium flow-through tranche)",
    units: true,
    flowThrough: true,
  },
  {
    value: "ft_shares_s3",
    label: "Flow-Through Shares - Series III",
    short: "FT Shares III",
    description:
      "Third flow-through series at its own price (a second charity flow-through class)",
    units: false,
    flowThrough: true,
  },
  {
    value: "ft_units_s3",
    label: "Flow-Through Units - Series III",
    short: "FT Units III",
    description:
      "Third flow-through unit series at its own price (a second charity flow-through class)",
    units: true,
    flowThrough: true,
  },
] as const;

export type StructureKind = (typeof STRUCTURE_KINDS)[number]["value"];

export const KIND_INFO: Record<
  StructureKind,
  (typeof STRUCTURE_KINDS)[number]
> = Object.fromEntries(STRUCTURE_KINDS.map((k) => [k.value, k])) as Record<
  StructureKind,
  (typeof STRUCTURE_KINDS)[number]
>;

export const KIND_ORDER: Record<StructureKind, number> = Object.fromEntries(
  STRUCTURE_KINDS.map((k, i) => [k.value, i]),
) as Record<StructureKind, number>;

export const WARRANT_RATIOS = [
  { value: "0.5", label: "1/2 warrant per unit" },
  { value: "1", label: "1 warrant per unit (full warrant)" },
  { value: "2", label: "2 warrants per unit" },
];

/** What the form holds for one structure: strings, as typed. */
export interface StructureTerms {
  kind: StructureKind;
  amount: string;
  price: string;
  securities_count: string;
  warrants_per_unit: string;
  warrant_strike_price: string;
  warrant_expiry_date: string;
}

/** One structure as the API returns it. */
export interface FinancingStructureRecord {
  id: number;
  kind: StructureKind;
  kind_display: string;
  is_units: boolean;
  is_flow_through: boolean;
  amount: string;
  price: string | null;
  securities_count: number | null;
  warrants_per_unit: string | null;
  warrant_strike_price: string | null;
  warrant_expiry_date: string | null;
  sort_order: number;
}

export interface FinancingAmendmentRecord {
  id: number;
  kind: string;
  kind_display: string;
  previous_amount: string | null;
  new_amount: string | null;
  effective_date: string;
  press_release_url: string;
  notes: string;
  source_news_flag: number | null;
  source_news_title: string | null;
  created_by: string | null;
  created_at: string;
}

export interface FinancingRecord {
  id: number;
  company: number;
  company_name: string;
  financing_type: string;
  financing_type_display: string;
  status: string;
  is_life: boolean;
  announced_date: string;
  closing_date: string | null;
  amount_raised_usd: string;
  original_amount: string | null;
  /** Sum of tranche closings so far; null until a first tranche is recorded. */
  amount_closed_to_date: string | null;
  price_per_share: string | null;
  shares_issued: number | null;
  has_warrants: boolean;
  warrant_strike_price: string | null;
  warrant_expiry_date: string | null;
  structures: FinancingStructureRecord[];
  amendments: FinancingAmendmentRecord[];
  use_of_proceeds: string;
  lead_agent: string;
  press_release_url: string;
  notes: string;
  is_closed: boolean;
  closed_at: string | null;
  source_news_flag: number | null;
}

export function emptyTerms(kind: StructureKind): StructureTerms {
  return {
    kind,
    amount: "",
    price: "",
    securities_count: "",
    // Left blank on purpose: the reviewer picks the ratio the release states.
    warrants_per_unit: "",
    warrant_strike_price: "",
    warrant_expiry_date: "",
  };
}

export function recordToTerms(s: FinancingStructureRecord): StructureTerms {
  return {
    kind: s.kind,
    amount: formatApiAmount(s.amount),
    price: s.price ? trimZeros(s.price) : "",
    securities_count: s.securities_count
      ? formatCurrency(String(s.securities_count))
      : "",
    warrants_per_unit: s.warrants_per_unit
      ? trimZeros(s.warrants_per_unit)
      : "",
    warrant_strike_price: s.warrant_strike_price
      ? trimZeros(s.warrant_strike_price)
      : "",
    warrant_expiry_date: s.warrant_expiry_date || "",
  };
}

export function termsToPayload(terms: StructureTerms[]) {
  return terms.map((t, i) => {
    const units = KIND_INFO[t.kind].units;
    return {
      kind: t.kind,
      amount: parseAmount(t.amount),
      price: t.price ? parseFloat(t.price) : null,
      securities_count: t.securities_count
        ? parseInt(t.securities_count.replace(/,/g, ""), 10)
        : null,
      warrants_per_unit:
        units && t.warrants_per_unit ? parseFloat(t.warrants_per_unit) : null,
      warrant_strike_price:
        units && t.warrant_strike_price
          ? parseFloat(t.warrant_strike_price)
          : null,
      warrant_expiry_date:
        units && t.warrant_expiry_date ? t.warrant_expiry_date : null,
      sort_order: i,
    };
  });
}

/** "1234567.5" -> "1,234,567.5" (digits and one dot only). */
export function formatCurrency(value: string): string {
  const num = String(value ?? "").replace(/[^0-9.]/g, "");
  if (!num) return "";
  const parts = num.split(".");
  parts[0] = parts[0].replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  // Never drop a trailing "." or ".0" here: this runs on every keystroke,
  // and "1." is on its way to "1.5".
  return parts.slice(0, 2).join(".");
}

/** A backend "1000000.00" formatted for an input: 1,000,000. */
export function formatApiAmount(
  value: string | number | null | undefined,
): string {
  if (value === null || value === undefined || value === "") return "";
  return formatCurrency(trimZeros(String(value)));
}

export function parseAmount(value: string): number {
  const n = parseFloat(String(value ?? "").replace(/,/g, ""));
  return isNaN(n) ? 0 : n;
}

export function trimZeros(value: string): string {
  return String(value).replace(/(\.\d*?[1-9])0+$|\.0+$/, "$1");
}

/**
 * The whole securities an amount buys at a price, for the review form's
 * count field. Worked in integers (cents over millionths of a dollar): in
 * floating point 902,916 / 0.28 is 3,224,699.9999999995, and the floor of
 * that put a count one short of its release on file (Newmont's 3,224,700
 * units of Metallic Minerals, Kenorland's 7,746,096 shares and three more,
 * found 2026-12-10). Exact for amounts under C$9 billion.
 */
export function calcSecurities(amount: string, price: string): string {
  const a = parseAmount(amount);
  const p = parseFloat(String(price ?? "").replace(/,/g, ""));
  if (!a || !p || p <= 0) return "";
  const cents = Math.round(a * 100);
  const millionths = Math.round(p * 1_000_000);
  if (millionths <= 0) return "";
  return Math.floor((cents * 10_000) / millionths).toLocaleString();
}

export function sumAmounts(terms: StructureTerms[]): number {
  return terms.reduce((acc, t) => acc + parseAmount(t.amount), 0);
}

/** Financing amounts are in the round's own currency: CAD for the TSX,
 *  TSX-V and CSE issuers. The same rule as `_money` in
 *  backend/core/tasks_alerts.py (the alerts email). */
const CAD_EXCHANGES = ["tsx", "tsxv", "cse"];

export function amountPrefix(exchange?: string | null): string {
  return CAD_EXCHANGES.includes((exchange ?? "").toLowerCase()) ? "C$" : "$";
}

/** 4.5M / 1.25M / 3M / 750K / 950 / 1.2B, no currency: up to two
 *  decimals with trailing zeros dropped, so a C$1.25M tranche is not
 *  rounded away and a C$4.5M round does not read C$4.50M. The one
 *  front-end scale for financing amounts (the profile timeline, the
 *  dashboard panel). */
export function scaledAmount(v: number): string {
  const trim = (x: number) => x.toFixed(2).replace(/\.?0+$/, "");
  if (v >= 1_000_000_000) return `${trim(v / 1_000_000_000)}B`;
  if (v >= 1_000_000) return `${trim(v / 1_000_000)}M`;
  if (v >= 1_000) return `${Math.round(v / 1_000)}K`;
  return Math.round(v).toLocaleString("en-US");
}

/** "C$4.5M" / "C$750K" / "C$950"; "Amount not stated" when absent. */
export function shortAmount(
  raw: string | number | null | undefined,
  exchange?: string | null,
): string {
  const v = raw == null ? NaN : typeof raw === "number" ? raw : parseFloat(raw);
  if (!Number.isFinite(v) || v <= 0) return "Amount not stated";
  return `${amountPrefix(exchange)}${scaledAmount(v)}`;
}

export function moneyLabel(value: number | string | null | undefined): string {
  const n =
    typeof value === "number" ? value : parseAmount(String(value ?? ""));
  if (!n) return "---";
  return `C$${n.toLocaleString(undefined, { maximumFractionDigits: 2 })}`;
}

/** Local calendar date: toISOString() is UTC and rolls over at ~8 PM ET. */
export function localToday(): string {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

export function sortKinds(kinds: StructureKind[]): StructureKind[] {
  return [...kinds].sort((a, b) => KIND_ORDER[a] - KIND_ORDER[b]);
}

/** A later step of a round announced earlier (matches Jev's 'update' stage). */
export const UPSIZE_RE = /\b(upsiz|increas|expand|amend|oversubscri|up-siz)/i;
export const CLOSING_RE = /\b(clos(e|es|ed|ing)|complet(e|es|ed|ion))\b/i;

/**
 * Financing type from Jev's verdict first, then the title keywords. Types
 * Jev or the keyword list still name but the model no longer offers are
 * folded into the type they belong to.
 */
export function inferFinancingType(
  keywords: string[],
  jevType?: string | null,
): FinancingType {
  const fold = (t: string): FinancingType | null => {
    if (t === "flow_through") return "private_placement";
    if (t === "convertible") return "debt";
    if (t === "public_offering") return "other";
    return (
      (FINANCING_TYPES.find((x) => x.value === t)?.value as FinancingType) ||
      null
    );
  };
  if (jevType && jevType !== "none") {
    const folded = fold(jevType);
    if (folded) return folded;
  }
  const k = keywords.map((x) => x.toLowerCase());
  const has = (...needles: string[]) =>
    k.some((x) => needles.every((n) => x.includes(n)));
  if (has("bought deal")) return "bought_deal";
  if (has("warrant", "exercise")) return "warrant_exercise";
  if (has("rights offering")) return "rights_offering";
  if (has("convertible") || has("debenture") || has("debt") || has("loan"))
    return "debt";
  if (has("public offering") || has("prospectus")) return "other";
  return "private_placement";
}

/** Structures to pre-tick from the release title and keywords. */
export function inferStructureKinds(
  keywords: string[],
  title: string,
  jevType?: string | null,
): StructureKind[] {
  const text = `${title} ${keywords.join(" ")}`.toLowerCase();
  const flow =
    /flow[\s-]*through|\bfts?\b/.test(text) || jevType === "flow_through";
  const units = /\bunits?\b/.test(text);
  const hard =
    /non[\s-]*flow[\s-]*through|hard[\s-]*dollar|working capital|common shares?/.test(
      text,
    );
  const kinds: StructureKind[] = [];
  if (flow) kinds.push(units ? "ft_units" : "ft_shares");
  if (!flow || hard) kinds.push(units ? "wc_units" : "wc_shares");
  return sortKinds(kinds);
}

/** What Claude read out of the release (core/financing_extraction.py). */
export type ExtractionStage =
  "announcement" | "upsize" | "tranche_closing" | "final_closing" | "other";

export interface ExtractedStructure {
  kind: StructureKind;
  amount: string | null;
  price: string | null;
  securities_count: number | null;
  warrants_per_unit: string | null;
  warrant_strike_price: string | null;
  warrant_expiry_date: string | null;
}

export interface ExtractedTerms {
  stage: ExtractionStage;
  financing_type: string;
  is_life: boolean;
  currency: string;
  total_amount: string | null;
  structures: ExtractedStructure[];
  announced_date: string | null;
  closing_date: string | null;
  lead_agent: string;
  use_of_proceeds: string;
  upsize_previous_amount: string | null;
  tranche: {
    number: number | null;
    is_final: boolean;
    amount_this_tranche: string | null;
    amount_to_date: string | null;
    more_to_come: boolean | null;
  };
  confidence: number;
  notes: string;
  warnings: string[];
  source?: string;
  model?: string;
  extracted_at?: string;
}

export const STAGE_LABELS: Record<ExtractionStage, string> = {
  announcement: "Announcement",
  upsize: "Upsize",
  tranche_closing: "Tranche closing",
  final_closing: "Final closing",
  other: "Other",
};

export function extractedToTerms(s: ExtractedStructure): StructureTerms {
  const units = KIND_INFO[s.kind]?.units ?? false;
  return {
    kind: s.kind,
    amount: formatApiAmount(s.amount),
    price: s.price ? trimZeros(s.price) : "",
    securities_count: s.securities_count
      ? formatApiAmount(s.securities_count)
      : "",
    // No default: an unstated ratio stays blank and the form insists on it.
    warrants_per_unit:
      units && s.warrants_per_unit ? trimZeros(s.warrants_per_unit) : "",
    warrant_strike_price:
      units && s.warrant_strike_price ? trimZeros(s.warrant_strike_price) : "",
    warrant_expiry_date:
      units && s.warrant_expiry_date ? s.warrant_expiry_date : "",
  };
}

/** One line from an API error body: {error, detail: {field: msg}} or DRF field errors. */
export function apiErrorMessage(
  data: unknown,
  fallback = "Request failed",
): string {
  if (!data) return fallback;
  if (typeof data === "string") return data;
  if (typeof data !== "object") return fallback;
  const body = data as Record<string, unknown>;
  const detail = body.detail ?? body;
  if (typeof detail === "string") return detail;
  if (detail && typeof detail === "object") {
    const parts: string[] = [];
    for (const [key, val] of Object.entries(
      detail as Record<string, unknown>,
    )) {
      if (key === "error") continue;
      const msg = Array.isArray(val)
        ? val.join(" ")
        : typeof val === "object"
          ? JSON.stringify(val)
          : String(val);
      parts.push(key === "non_field_errors" ? msg : `${key}: ${msg}`);
    }
    if (parts.length) return parts.join("; ");
  }
  return typeof body.error === "string" ? body.error : fallback;
}
