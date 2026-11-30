/**
 * JMI market indexes: types, API and formatting shared by /indexes, the
 * index detail pages, the homepage strip and the company benchmark line.
 * Backend: core/views/indexes.py, rules in core/index_calc.py.
 */

import { apiFetch } from "@/lib/api";

export type IndexStatus = "published" | "carried" | "held";

export interface IndexLatest {
  date: string;
  level: number;
  status: IndexStatus;
  note: string;
  day_change: number | null;
  month_change: number | null;
  since_base: number | null;
  members: number;
  fresh_weight: number;
  carried: number;
  reconstructed: boolean;
  small_sample: boolean;
  weighting: "cap" | "equal";
}

export interface IndexSummary {
  code: string;
  name: string;
  commodity: string;
  cap_weight: number;
  base_date: string;
  base_value: number;
  live_from: string | null;
  metal_symbol: string;
  is_published: boolean;
  latest: IndexLatest | null;
}

export interface IndexHistoryPoint {
  date: string;
  level: number;
  status: IndexStatus;
}

export interface IndexHistory {
  code: string;
  name: string;
  base_date: string;
  base_value: number;
  live_from: string | null;
  values: IndexHistoryPoint[];
  events: { date: string; kind: string }[];
  metal: {
    symbol: string;
    name: string;
    unit: string;
    values: { date: string; price: number }[];
  } | null;
}

export interface IndexConstituentRow {
  company_id: number;
  name: string;
  ticker: string;
  exchange: string;
  path: string;
  commodity: string;
  weight: number;
  price: number;
  price_date: string;
  change_percent: number | null;
  market_cap: number;
  capped: boolean;
  member_since: string;
}

export interface IndexConstituents {
  code: string;
  name: string;
  as_of: string;
  count: number;
  weighting: "cap" | "equal";
  cap_weight: number;
  constituents: IndexConstituentRow[];
}

export interface IndexEventRow {
  date: string;
  kind: string;
  level: number | null;
  detail: Record<string, unknown>;
}

export interface BenchmarkWindow {
  label: string;
  from: string;
  company: number;
  index: number;
}

export interface Benchmark {
  index_code: string;
  index_name: string;
  as_of: string;
  small_sample: boolean;
  members: number;
  windows: BenchmarkWindow[];
}

export const INDEX_CODES = [
  "jmi",
  "jmi-gold",
  "jmi-silver",
  "jmi-copper",
  "jmi-lithium",
] as const;

export const SHORT_NAMES: Record<string, string> = {
  jmi: "JMI",
  "jmi-gold": "Gold",
  "jmi-silver": "Silver",
  "jmi-copper": "Copper",
  "jmi-lithium": "Lithium",
};

export interface ReviewDate {
  reference: string;
  effective: string;
}

export interface IndexList {
  indexes: IndexSummary[];
  next_reviews: ReviewDate[];
}

export const indexesAPI = {
  list: () => apiFetch<IndexList>("/indexes/"),
  history: (code: string, days = 365, overlay = true) =>
    apiFetch<IndexHistory>(
      `/indexes/${code}/history/?days=${days}${overlay ? "&overlay=1" : ""}`,
    ),
  constituents: (code: string) =>
    apiFetch<IndexConstituents>(`/indexes/${code}/constituents/`),
  events: (code: string) =>
    apiFetch<{ code: string; events: IndexEventRow[] }>(
      `/indexes/${code}/events/`,
    ),
  benchmark: (companyId: number) =>
    apiFetch<{ benchmark: Benchmark | null }>(
      `/companies/${companyId}/benchmark/`,
    ),
};

export function fmtLevel(level: number | null | undefined): string {
  if (level === null || level === undefined) return "–";
  return level.toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
}

export function fmtPct(
  v: number | null | undefined,
  digits = 1,
  signed = true,
): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "–";
  const pct = v * 100;
  const sign = signed && pct > 0 ? "+" : "";
  return `${sign}${pct.toFixed(digits)}%`;
}

export function fmtCap(v: number): string {
  if (v >= 1e9) return `C$${(v / 1e9).toFixed(2)}B`;
  if (v >= 1e6) return `C$${(v / 1e6).toFixed(1)}M`;
  return `C$${Math.round(v / 1e3)}K`;
}

export function changeClass(v: number | null | undefined): string {
  if (v === null || v === undefined) return "text-slate-400";
  if (v > 0) return "text-green-400";
  if (v < 0) return "text-red-400";
  return "text-slate-300";
}

/** One line a user can read under a status that is not "published". */
export function statusLabel(status: IndexStatus): string | null {
  if (status === "carried")
    return "Carried: fewer than 90% of members had a fresh close";
  if (status === "held") return "Held for review";
  return null;
}

// ---------------------------------------------------------------------------
// Composition (/indexes/<code>/composition/) and the superuser review
// ---------------------------------------------------------------------------

export interface CompositionRow {
  key: string;
  members: number;
  weight: number;
}

export interface IndexComposition {
  code: string;
  name: string;
  as_of: string;
  members: number;
  by_commodity: CompositionRow[];
  by_exchange: CompositionRow[];
  by_cap_band: CompositionRow[];
  concentration: {
    top1: number;
    top5: number;
    top10: number;
    effective_n: number;
    capped: number;
    largest: { company_id: number; name: string; weight: number };
    median_cap: number;
    total_cap: number;
  } | null;
}

export interface ReviewProposal {
  name: string;
  reference_date?: string;
  effective_date?: string | null;
  members: number;
  weighting: "cap" | "equal";
  too_small: boolean;
  adds: { company_id: number; name: string; ticker: string; weight: number }[];
  drops: { company_id: number; name: string; reason: string }[];
  commodity_changes: {
    company_id: number;
    name: string;
    from: string;
    to: string;
    how: string;
  }[];
}

export interface AdminReview {
  as_of: string;
  universe: number;
  eligible: number;
  ineligible_by_reason: Record<string, number>;
  flagged_share_counts: {
    company_id: number;
    company_slug?: string | null;
    name: string;
    ticker: string;
    exchange: string;
    shares: number | null;
    price: number | null;
    flags: string[];
  }[];
  unassigned: {
    company_id: number;
    company_slug?: string | null;
    name: string;
    ticker: string;
    commodity_how: string;
    cap: number | null;
  }[];
  overrides: {
    company_id: number;
    name: string;
    index_commodity: string;
    flagship: string | null;
    flagship_commodity: string | null;
    disagrees: boolean;
  }[];
  frozen: {
    index: string;
    company_id: number;
    company_slug?: string | null;
    name: string;
    ticker: string;
    held_price: number;
    held_since: string | null;
  }[];
  commodities: string[];
  proposal: Record<string, ReviewProposal>;
  proposal_source: "stored" | "live";
  latest: Record<
    string,
    {
      date: string;
      level: number;
      status: IndexStatus;
      note: string;
      members: number;
      fresh_weight: number;
      carried: number;
      held: { name: string; reason?: string }[];
    } | null
  >;
  definitions: {
    code: string;
    live_from: string | null;
    is_published: boolean;
  }[];
}

export const indexesAdminAPI = {
  review: (recompute = false) =>
    apiFetch<AdminReview>(
      `/admin/indexes/review/${recompute ? "?recompute=1" : ""}`,
    ),
  setOverride: (company_id: number, index_commodity: string) =>
    apiFetch<{ company_id: number; index_commodity: string }>(
      "/admin/indexes/review/",
      {
        method: "POST",
        body: JSON.stringify({
          action: "override",
          company_id,
          index_commodity,
        }),
      },
    ),
  acceptPrice: (company_id: number) =>
    apiFetch<{ company_id: number }>("/admin/indexes/review/", {
      method: "POST",
      body: JSON.stringify({ action: "accept_price", company_id }),
    }),
  acceptCount: (company_id: number) =>
    apiFetch<{ company_id: number }>("/admin/indexes/review/", {
      method: "POST",
      body: JSON.stringify({ action: "accept_count", company_id }),
    }),
};

export const indexesCompositionAPI = {
  get: (code: string) =>
    apiFetch<IndexComposition>(`/indexes/${code}/composition/`),
};

// ---------------------------------------------------------------------------
// Methodology (/indexes/methodology/): the rule thresholds, read from
// core/index_calc.py's constants so the page cannot drift from the code.
// ---------------------------------------------------------------------------

export interface IndexMethodology {
  as_of: string;
  source: string;
  exchanges: string[];
  currency: string;
  base: { date: string; value: number };
  market_cap: {
    entry_min: number;
    entry_max: number;
    stay_min: number;
    stay_max: number;
  };
  price: { entry_min: number; stay_min: number };
  history: { closes: number; feed_start: string; young_feed_fraction: number };
  continuity: { window: number; entry_min: number; stay_min: number };
  liquidity: {
    from: string;
    days: number;
    entry_min: number;
    stay_min: number;
    active: boolean;
  };
  weighting: {
    master_cap: number | null;
    sub_index_cap: number | null;
    equal_weight_below: number | null;
    min_members: number | null;
  };
  checks: {
    coverage_min: number;
    index_move_max: number;
    freeze_ratio: number;
    stale_remove_days: number;
    fresh_window_days: number;
  };
  reviews: {
    months: number[];
    reference_friday: number;
    effective_friday: number;
    next: ReviewDate[];
  };
  reconstructed: {
    from: string;
    live_from: string | null;
    history_required_at_base: number;
    continuity_required_at_base: number;
    continuity_required_incumbent_at_base: number;
    history_full_rule_from: string | null;
    continuity_full_rule_from: string | null;
    /** Days before live_from the master index carried (the feed was down). null = unknown (fallback). */
    carried_days: string[] | null;
  };
  cap_bands: { label: string; min: number; max: number | null }[];
  indexes: {
    code: string;
    name: string;
    cap_weight: number;
    equal_weight_below: number;
    min_members: number;
    base_date: string;
    base_value: number;
    live_from: string | null;
  }[];
}

export const indexesMethodologyAPI = {
  get: () => apiFetch<IndexMethodology>("/indexes/methodology/"),
};
