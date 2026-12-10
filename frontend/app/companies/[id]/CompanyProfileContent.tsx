import { Fragment } from "react";
import Link from "next/link";
import { companyHref } from "@/lib/companyUrl";
import { hasTermPage } from "@/lib/glossaryTermExtras";
import { exchangeLabel, tickerLine, usListingLine } from "@/lib/companySeo";
import { usdCapOf } from "@/lib/usDollars";
import { STAGE_LABELS } from "@/lib/projectStages";
import { listingPrefix, titleCase } from "@/lib/companyFormat";
import { isHttpUrl } from "@/lib/newsReleases";
import type { RelatedCompanies } from "@/lib/relatedCompanies";
import {
  projectHref,
  type CompanyReport,
  type DrillResults,
  type SimilarCompany,
} from "@/lib/companyExtrasApi";
import CompanyBenchmark from "@/components/indexes/CompanyBenchmark";
import CompanyToolsRow from "@/components/company/CompanyToolsRow";
import DrillResultsOnFile from "@/components/company/DrillResultsOnFile";
import FinancingTimeline, {
  hasFinancingTimeline,
  type TimelineAmendment,
} from "@/components/company/FinancingTimeline";
import ReportsOnFile from "@/components/company/ReportsOnFile";
import SimilarCompanies from "@/components/company/SimilarCompanies";
import ServiceProvidersPanel from "@/components/services/ServiceProvidersPanel";
import { toolLiteralNote, toolTitle } from "@/app/investor-tools/tools";

/**
 * Server-rendered reference section for a company profile.
 *
 * The profile page fetches company, project and news data on the server and
 * then hands all of it to a client component, so a crawler received the name,
 * a short description and nothing else: 248 words with a single <h2> on a page
 * backed by 6 projects, 5 financings and 25 press releases.
 *
 * Company profiles are the platform's largest surface -- 385 pages -- and the
 * queries that actually convert are "AUMB stock", "1911 Gold news", not the
 * site's own name. This renders the facts into HTML.
 *
 * Deliberately NOT a copy of the interactive tabs above it. The tabs are for
 * browsing; this is a factual summary: derived prose, a key-facts table,
 * aggregate financing history, and headline links. Repeating the same tables
 * twice would pad the page without helping a reader.
 */

type Project = {
  id: number;
  name: string;
  project_stage?: string | null;
  primary_commodity?: string | null;
  country?: string | null;
  province_state?: string | null;
  is_flagship?: boolean;
  resource_count?: number | null;
};

type Financing = {
  id: number;
  financing_type?: string | null;
  announced_date?: string | null;
  closing_date?: string | null;
  is_closed?: boolean;
  amount_raised_usd?: string | number | null;
  original_amount?: string | number | null;
  price_per_share?: string | number | null;
  has_warrants?: boolean;
  amendments?: TimelineAmendment[] | null;
};

type NewsItem = {
  id: number;
  title: string;
  release_date?: string | null;
  url?: string | null;
  release_type?: string | null;
};

export type ResourceRow = {
  id: number;
  project: number;
  project_name?: string | null;
  category?: string | null;
  standard?: string | null;
  tonnes?: string | number | null;
  gold_grade_gpt?: string | number | null;
  gold_ounces?: string | number | null;
  silver_grade_gpt?: string | number | null;
  silver_ounces?: string | number | null;
  copper_grade_pct?: string | number | null;
  effective_date?: string | null;
  report_url?: string | null;
};

type Company = {
  id: number;
  name: string;
  shares_outstanding?: number | string | null;
  slug?: string | null;
  ticker_symbol?: string | null;
  exchange?: string | null;
  description?: string | null;
  headquarters_city?: string | null;
  headquarters_country?: string | null;
  market_cap_usd?: string | number | null;
  /** Last stored close in the listing currency. */
  current_price?: string | number | null;
  us_symbol?: string | null;
  us_market?: string | null;
  website?: string | null;
  financings?: Financing[];
  news_count?: number | null;
};

const CATEGORY_LABELS: Record<string, string> = {
  proven: "Proven reserve",
  probable: "Probable reserve",
  measured: "Measured",
  mni: "Measured & indicated",
  indicated: "Indicated",
  inferred: "Inferred",
};
const CATEGORY_ORDER = [
  "proven",
  "probable",
  "measured",
  "mni",
  "indicated",
  "inferred",
];

const STANDARD_LABELS: Record<string, string> = {
  ni43101: "NI 43-101",
  jorc: "JORC",
  samrec: "SAMREC",
};

function num(v?: string | number | null): number | null {
  const n = typeof v === "string" ? parseFloat(v) : v;
  return n === null || n === undefined || Number.isNaN(n) ? null : n;
}

/** 24,000,000 → "24.0 Mt"; 850,000 → "850 kt"; ounces → "1.2 Moz" / "450 koz". */
function fmtTonnes(v?: string | number | null) {
  const n = num(v);
  if (n === null || n <= 0) return null;
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)} Mt`;
  if (n >= 1_000) return `${Math.round(n / 1_000)} kt`;
  return `${Math.round(n)} t`;
}
function fmtOunces(v?: string | number | null) {
  const n = num(v);
  if (n === null || n <= 0) return null;
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(2)} Moz`;
  if (n >= 1_000) return `${Math.round(n / 1_000)} koz`;
  return `${Math.round(n)} oz`;
}
function fmtGrade(v?: string | number | null, unit = "g/t") {
  const n = num(v);
  if (n === null || n <= 0) return null;
  return `${n >= 10 ? n.toFixed(1) : n.toFixed(2)} ${unit}`;
}

// Stage labels live in lib/projectStages.ts (shared with the interactive
// table). The old map used "prefeasibility" and "feasibility", which the
// model never stores, so the most advanced profiles read "at the pfs stage".

// Commodity slugs that have a landing page worth linking to.
const FACET_SLUGS: Record<string, string> = {
  gold: "gold",
  silver: "silver",
  copper: "copper",
  lithium: "lithium",
  nickel: "nickel",
  uranium: "uranium",
  cobalt: "cobalt",
  graphite: "graphite",
  ree: "rare-earths",
};

/**
 * Glossary terms a reader of this profile is likely to need, chosen from what
 * the page actually shows: financings bring private placements and warrants,
 * resources bring the resource categories, and each commodity brings its own
 * vocabulary. Every anchor is checked against hasTermPage so a link never
 * lands on a term that only lives on a category page.
 */
const COMMODITY_TERMS: Record<string, string[]> = {
  gold: ["grade-g-t", "orogenic-gold", "cut-off-grade"],
  silver: [
    "silver-grade-g-t",
    "silver-ounce-equivalent-ageq",
    "epithermal-silver-deposit",
  ],
  copper: ["porphyry-copper-deposit", "copper-equivalent-cueq"],
  lithium: ["spodumene", "lithium-brine", "battery-grade-lithium"],
  nickel: ["class-1-nickel", "nickel-sulphate"],
  uranium: ["uranium-u3o8"],
  cobalt: ["cobalt-sulphate", "cobalt-hydroxide"],
  graphite: ["graphite-natural-vs-synthetic"],
  ree: ["ree-rare-earth-elements", "ndpr-oxide", "magnetic-rare-earths"],
  zinc: ["polymetallic-deposit", "base-metals"],
  tungsten: ["tungsten", "critical-minerals"],
  antimony: ["antimony", "critical-minerals"],
  vanadium: ["vanadium"],
  molybdenum: ["molybdenum"],
  pgm: ["precious-metals-basket"],
};

const TERM_LABELS: Record<string, string> = {
  "ni-43-101": "NI 43-101",
  "junior-mining-company": "Junior mining company",
  "tsxv-tsx-venture-exchange": "TSX Venture Exchange",
  "private-placement": "Private placement",
  warrant: "Warrant",
  "flow-through-shares": "Flow-through shares",
  "mineral-resource": "Mineral resource",
  "inferred-resource": "Inferred resource",
  "indicated-resource": "Indicated resource",
  "grade-g-t": "Grade (g/t)",
  "orogenic-gold": "Orogenic gold",
  "cut-off-grade": "Cut-off grade",
  "silver-grade-g-t": "Silver grade (g/t)",
  "silver-ounce-equivalent-ageq": "Silver-equivalent (AgEq)",
  "epithermal-silver-deposit": "Epithermal silver deposit",
  "porphyry-copper-deposit": "Porphyry copper deposit",
  "copper-equivalent-cueq": "Copper-equivalent (CuEq)",
  spodumene: "Spodumene",
  "lithium-brine": "Lithium brine",
  "battery-grade-lithium": "Battery-grade lithium",
  "class-1-nickel": "Class 1 nickel",
  "nickel-sulphate": "Nickel sulphate",
  "uranium-u3o8": "Uranium (U3O8)",
  "cobalt-sulphate": "Cobalt sulphate",
  "cobalt-hydroxide": "Cobalt hydroxide",
  "graphite-natural-vs-synthetic": "Natural vs synthetic graphite",
  "ree-rare-earth-elements": "Rare earth elements",
  "ndpr-oxide": "NdPr oxide",
  "magnetic-rare-earths": "Magnetic rare earths",
  "polymetallic-deposit": "Polymetallic deposit",
  "base-metals": "Base metals",
  tungsten: "Tungsten",
  "critical-minerals": "Critical minerals",
  antimony: "Antimony",
  vanadium: "Vanadium",
  molybdenum: "Molybdenum",
  "precious-metals-basket": "Precious metals basket",
};

function glossaryTerms(
  company: Company,
  projects: Project[],
  financings: Financing[],
  commodities: string[],
): { anchor: string; label: string }[] {
  const anchors: string[] = ["ni-43-101", "junior-mining-company"];
  if ((company.exchange || "").toLowerCase() === "tsxv")
    anchors.push("tsxv-tsx-venture-exchange");
  if (financings.length) {
    anchors.push("private-placement");
    if (financings.some((f) => f.has_warrants)) anchors.push("warrant");
    if (financings.some((f) => /flow/i.test(f.financing_type || "")))
      anchors.push("flow-through-shares");
  }
  if (projects.some((p) => (p.resource_count ?? 0) > 0))
    anchors.push("mineral-resource", "inferred-resource", "indicated-resource");
  for (const c of commodities.slice(0, 2))
    anchors.push(...(COMMODITY_TERMS[c] || []));

  const seen = new Set<string>();
  const out: { anchor: string; label: string }[] = [];
  for (const anchor of anchors) {
    if (seen.has(anchor) || !hasTermPage(anchor)) continue;
    seen.add(anchor);
    out.push({
      anchor,
      label: TERM_LABELS[anchor] || anchor.replace(/-/g, " "),
    });
    if (out.length >= 8) break;
  }
  return out;
}

function fmtMoney(v?: string | number | null, prefix = "$") {
  const n = typeof v === "string" ? parseFloat(v) : v;
  if (!n || Number.isNaN(n)) return null;
  if (n >= 1_000_000_000) return `${prefix}${(n / 1_000_000_000).toFixed(2)}B`;
  if (n >= 1_000_000) return `${prefix}${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1_000) return `${prefix}${(n / 1_000).toFixed(0)}K`;
  return `${prefix}${Math.round(n).toLocaleString()}`;
}

/** Month + year, for prose where an exact day reads as clutter. */
function fmtMonthYear(iso?: string | null) {
  if (!iso) return "";
  const d = new Date(iso.length === 10 ? `${iso}T00:00:00Z` : iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleDateString("en-US", {
    year: "numeric",
    month: "long",
    timeZone: "UTC",
  });
}

function fmtDate(iso?: string | null) {
  if (!iso) return "";
  const d = new Date(iso.length === 10 ? `${iso}T00:00:00Z` : iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleDateString("en-US", {
    year: "numeric",
    month: "short",
    day: "numeric",
    timeZone: "UTC",
  });
}

/**
 * Two or three sentences assembled from fields we hold.
 *
 * Exists because 173 of the profiles carry a description under 300 characters.
 * Against 385 near-identical templates that reads as thin and near-duplicate,
 * which is exactly what "crawled - currently not indexed" describes. Every
 * clause is conditional on real data; nothing is asserted that we do not hold.
 */
function buildSummary(
  company: Company,
  projects: Project[],
  financings: Financing[],
  news: NewsItem[],
): string[] {
  const out: string[] = [];
  // "TSXV: AUMB; OTCQX: AUMBF": the US symbol beside the home listing.
  const home =
    company.ticker_symbol && company.exchange
      ? `${exchangeLabel(company.exchange)}: ${company.ticker_symbol}`
      : null;
  const usLine = home ? usListingLine(company) : "";
  const listed = home && usLine ? `${home}; ${usLine}` : home;

  // De-snaked here because these go straight into prose ("a multi_metal-
  // focused company" read as a bug on the live page).
  const commodities = Array.from(
    new Set(
      projects
        .map((p) =>
          (p.primary_commodity || "").toLowerCase().replace(/_/g, " "),
        )
        .filter(Boolean),
    ),
  );
  const countries = Array.from(
    new Set(projects.map((p) => (p.country || "").trim()).filter(Boolean)),
  );
  const stages = Array.from(
    new Set(
      projects.map((p) => (p.project_stage || "").trim()).filter(Boolean),
    ),
  );

  // Sentence 1 — what it is and where.
  let s1 = `${company.name}${listed ? ` (${listed})` : ""} is a mineral exploration company`;
  if (commodities.length === 1) {
    s1 = `${company.name}${listed ? ` (${listed})` : ""} is a ${commodities[0]}-focused mineral exploration company`;
  } else if (commodities.length > 1) {
    const head = commodities.slice(0, 3).join(", ");
    s1 = `${company.name}${listed ? ` (${listed})` : ""} is a mineral exploration company with projects spanning ${head}`;
  }
  if (countries.length === 1) s1 += ` with ground in ${countries[0]}`;
  else if (countries.length > 1)
    s1 += ` with ground in ${countries.slice(0, 3).join(", ")}`;
  out.push(s1 + ".");

  // Sentence 2 — portfolio shape.
  if (projects.length) {
    const flagship = projects.find((p) => p.is_flagship);
    const withResources = projects.filter((p) => (p.resource_count ?? 0) > 0);
    let s2 = `The company holds ${projects.length} project${projects.length === 1 ? "" : "s"} on file`;
    if (flagship) s2 += `, led by ${flagship.name}`;
    if (withResources.length)
      s2 += `, of which ${withResources.length} carr${withResources.length === 1 ? "ies" : "y"} a reported mineral resource`;
    else if (stages.length)
      s2 += `, at the ${STAGE_LABELS[stages[0]] || stages[0].replace(/_/g, " ")} stage`;
    out.push(s2 + ".");
  }

  // Sentence 3 — funding, only where we have it.
  const dated = financings.filter((f) => f.announced_date);
  if (dated.length) {
    const total = dated.reduce((acc, f) => {
      const n =
        typeof f.amount_raised_usd === "string"
          ? parseFloat(f.amount_raised_usd)
          : f.amount_raised_usd;
      return acc + (n && !Number.isNaN(n) ? n : 0);
    }, 0);
    const latest = dated
      .slice()
      .sort((a, b) => (a.announced_date! < b.announced_date! ? 1 : -1))[0];
    let s3 = `${dated.length} financing${dated.length === 1 ? "" : "s"} ${dated.length === 1 ? "is" : "are"} on record`;
    if (total > 0)
      s3 += `, totalling approximately ${fmtMoney(total, listingPrefix(company.exchange))}`;
    if (latest?.announced_date)
      s3 += `, most recently in ${fmtMonthYear(latest.announced_date)}`;
    out.push(s3 + ".");
  }

  // Sentence 4 — disclosure activity. A dormant shell and an active explorer
  // look identical from a description alone; the release cadence separates them.
  const datedNews = news.filter((n) => n.release_date);
  if (datedNews.length) {
    const newest = datedNews
      .slice()
      .sort((a, b) => (a.release_date! < b.release_date! ? 1 : -1))[0];
    const financialCount = datedNews.filter(
      (n) => n.release_type === "financing",
    ).length;
    let s4 = `${datedNews.length} press release${datedNews.length === 1 ? "" : "s"} ${datedNews.length === 1 ? "is" : "are"} tracked here`;
    if (financialCount) s4 += `, ${financialCount} of them financing-related`;
    if (newest?.release_date)
      s4 += `, with the most recent dated ${fmtDate(newest.release_date)}`;
    out.push(s4 + ".");
  }

  return out;
}

export default function CompanyProfileContent({
  company,
  projects,
  news,
  resources = [],
  related,
  insiderSummary,
  hasInsiderFilings = false,
  reports = [],
  similar = [],
  drillResults = null,
}: {
  company: Company;
  projects: Project[];
  news: NewsItem[];
  resources?: ResourceRow[];
  related?: RelatedCompanies;
  /** 30-day open-market insider trade counts from SEDI, when filings exist. */
  insiderSummary?: {
    buys: number;
    sells: number;
    latest: string | null;
  } | null;
  /** Any SEDI filing on file, at any date (the summary covers 30 days). */
  hasInsiderFilings?: boolean;
  /** Processed technical reports (GET /companies/<id>/reports/). */
  reports?: CompanyReport[];
  /** Nearest companies by profile vector (GET /companies/<id>/similar/). */
  similar?: SimilarCompany[];
  /** Drill results on file (GET /companies/<id>/drill-results/). */
  drillResults?: DrillResults | null;
}) {
  const financings = company.financings || [];
  const summary = buildSummary(company, projects, financings, news);

  const commodities = Array.from(
    new Set(
      projects
        .map((p) =>
          (p.primary_commodity || "").toLowerCase().replace(/_/g, " "),
        )
        .filter(Boolean),
    ),
  );
  const jurisdictions = Array.from(
    new Set(
      projects
        .map((p) =>
          [p.province_state, p.country].filter(Boolean).join(", ").trim(),
        )
        .filter(Boolean),
    ),
  );

  const facts: [string, string][] = [];
  if (company.ticker_symbol)
    facts.push([
      "Listing",
      company.exchange
        ? `${exchangeLabel(company.exchange)}: ${company.ticker_symbol}`
        : company.ticker_symbol,
    ]);
  if (company.ticker_symbol && usListingLine(company))
    facts.push(["US trading symbol", usListingLine(company)]);
  // Price × shares in the listing currency, like the header strip. The
  // stored market_cap_usd is a USD conversion; everything else here is C$.
  const shares = num(company.shares_outstanding);
  const px = num(company.current_price);
  const mc =
    shares && shares > 0 && px && px > 0
      ? fmtMoney(px * shares, listingPrefix(company.exchange))
      : null;
  // US dollars beside it, at the rate the stored figures were written at.
  const mcUsd = mc && shares && px ? usdCapOf(px * shares, company) : "";
  if (mc)
    facts.push(["Market capitalisation", mcUsd ? `${mc} (${mcUsd})` : mc]);
  if (shares && shares > 0)
    facts.push([
      "Shares outstanding",
      shares >= 1_000_000
        ? `${(shares / 1_000_000).toFixed(1)}M`
        : shares.toLocaleString("en-US"),
    ]);
  if (projects.length)
    facts.push(["Projects on file", String(projects.length)]);
  if (commodities.length)
    facts.push(["Commodities", commodities.map(titleCase).join(", ")]);
  if (jurisdictions.length)
    facts.push(["Jurisdictions", jurisdictions.slice(0, 4).join(" · ")]);
  const hq = [company.headquarters_city, company.headquarters_country]
    .filter(Boolean)
    .join(", ");
  if (hq) facts.push(["Head office", hq]);
  if (financings.length)
    facts.push(["Financings on record", String(financings.length)]);
  if (insiderSummary)
    facts.push([
      "Insider trades (30 days)",
      `${insiderSummary.buys} buy${insiderSummary.buys === 1 ? "" : "s"}, ${insiderSummary.sells} sell${insiderSummary.sells === 1 ? "" : "s"} on the open market` +
        (insiderSummary.latest
          ? ` · last filing ${insiderSummary.latest}`
          : ""),
    ]);

  // Resource rows in display order: by project, reserves before resources,
  // then confidence. Columns only appear when at least one row fills them.
  // Repeated ingestion has left some estimates stored twice; identical
  // (project, category, tonnes, date) rows are one estimate, shown once.
  const seenRows = new Set<string>();
  const resourceRows = resources
    .filter((r) => num(r.tonnes))
    .filter((r) => {
      const key = [
        r.project,
        r.category,
        num(r.tonnes),
        r.effective_date,
        num(r.gold_grade_gpt),
        num(r.silver_grade_gpt),
        num(r.copper_grade_pct),
      ].join("|");
      if (seenRows.has(key)) return false;
      seenRows.add(key);
      return true;
    })
    .slice()
    .sort(
      (a, b) =>
        (a.project_name || "").localeCompare(b.project_name || "") ||
        CATEGORY_ORDER.indexOf(a.category || "") -
          CATEGORY_ORDER.indexOf(b.category || "") ||
        ((a.effective_date || "") < (b.effective_date || "") ? 1 : -1),
    )
    .slice(0, 24);
  const showGold = resourceRows.some(
    (r) => num(r.gold_grade_gpt) || num(r.gold_ounces),
  );
  const showSilver = resourceRows.some(
    (r) => num(r.silver_grade_gpt) || num(r.silver_ounces),
  );
  const showCopper = resourceRows.some((r) => num(r.copper_grade_pct));
  const resourceProjects = new Set(
    resourceRows.map((r) => r.project_name || r.project),
  );

  const terms = glossaryTerms(company, projects, financings, commodities);
  const peers = related?.companies || [];
  const peerHeading = related?.commodity
    ? `More ${titleCase(related.commodity)} companies`
    : "More junior mining companies";

  const recentNews = news
    .filter((n) => n.title)
    .slice()
    .sort((a, b) => ((a.release_date || "") < (b.release_date || "") ? 1 : -1))
    .slice(0, 10);

  return (
    <div className="bg-slate-900 border-t border-slate-800">
      <div className="max-w-5xl mx-auto px-4 sm:px-6 lg:px-8 pt-8 pb-14 flex flex-col gap-12">
        {/* ---------- summary ---------- */}
        <section id="company-overview">
          <h2 className="text-2xl font-bold text-gold-400 mb-4">
            About {company.name}
          </h2>
          <div className="flex flex-col gap-4 text-slate-300 leading-relaxed">
            {summary.map((s, i) => (
              <p key={i}>{s}</p>
            ))}
            {company.description && (
              <p className="text-slate-400">{company.description}</p>
            )}
          </div>
        </section>

        {/* ---------- key facts ---------- */}
        {facts.length > 0 && (
          <section id="key-facts">
            <h2 className="text-2xl font-bold text-gold-400 mb-4">Key facts</h2>
            <div className="overflow-x-auto">
              <table className="w-full text-sm border border-slate-700 rounded-lg overflow-hidden">
                <tbody>
                  {facts.map(([k, v]) => (
                    <tr
                      key={k}
                      className="border-b border-slate-800 last:border-0"
                    >
                      <th
                        scope="row"
                        className="text-left font-medium text-slate-400 px-4 py-2.5 w-56 align-top"
                      >
                        {k}
                      </th>
                      <td className="text-slate-200 px-4 py-2.5 tabular-nums">
                        {v}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        )}

        {/* ---------- against its index (client; nothing for a non-member) ---------- */}
        <CompanyBenchmark companyId={company.id} companyName={company.name} />

        {/* ---------- investor tools that have data on this company ---------- */}
        <CompanyToolsRow
          companyId={company.id}
          companyName={company.name}
          profileHref={companyHref(company)}
          hasFinancings={financings.length > 0}
          hasResources={resourceRows.length > 0}
          hasInsiderFilings={hasInsiderFilings}
          hasReports={reports.length > 0}
        />

        {/* ---------- projects ---------- */}
        {projects.length > 0 && (
          <section id="projects-summary">
            <h2 className="text-2xl font-bold text-gold-400 mb-4">Projects</h2>
            <div className="overflow-x-auto">
              <table className="w-full text-sm border border-slate-700 rounded-lg overflow-hidden">
                <thead>
                  <tr className="bg-slate-800/60 text-slate-400">
                    <th className="text-left font-medium px-4 py-2.5">
                      Project
                    </th>
                    <th className="text-left font-medium px-4 py-2.5">
                      Commodity
                    </th>
                    <th className="text-left font-medium px-4 py-2.5">
                      Location
                    </th>
                    <th className="text-left font-medium px-4 py-2.5">Stage</th>
                  </tr>
                </thead>
                <tbody>
                  {projects.map((p) => (
                    <tr key={p.id} className="border-t border-slate-800">
                      <td className="px-4 py-2.5 text-slate-200">
                        <Link
                          href={projectHref(company, p.id)}
                          className="hover:text-gold-400 hover:underline"
                        >
                          {p.name}
                        </Link>
                        {p.is_flagship && (
                          <span className="ml-2 text-[10px] uppercase tracking-wider text-gold-400">
                            flagship
                          </span>
                        )}
                      </td>
                      <td className="px-4 py-2.5 text-slate-300">
                        {titleCase(p.primary_commodity) || "—"}
                      </td>
                      <td className="px-4 py-2.5 text-slate-300">
                        {[p.province_state, p.country]
                          .filter(Boolean)
                          .join(", ") || "—"}
                      </td>
                      <td className="px-4 py-2.5 text-slate-300">
                        {p.project_stage
                          ? titleCase(
                              STAGE_LABELS[p.project_stage] ||
                                p.project_stage.replace(/_/g, " "),
                            )
                          : "—"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        )}

        {/* ---------- resource estimates ---------- */}
        {resourceRows.length > 0 && (
          <section id="resource-estimates">
            <h2 className="text-2xl font-bold text-gold-400 mb-4">
              Mineral resource estimates
            </h2>
            <p className="text-slate-400 text-sm mb-4">
              {resourceRows.length} reported estimate
              {resourceRows.length === 1 ? "" : "s"} across{" "}
              {resourceProjects.size} project
              {resourceProjects.size === 1 ? "" : "s"}. Categories are as
              disclosed by the company; inferred material carries the lowest
              confidence and cannot support a reserve.
            </p>
            <div className="overflow-x-auto">
              <table className="w-full text-sm border border-slate-700 rounded-lg overflow-hidden">
                <thead>
                  <tr className="bg-slate-800/60 text-slate-400">
                    <th className="text-left font-medium px-4 py-2.5">
                      Project
                    </th>
                    <th className="text-left font-medium px-4 py-2.5">
                      Category
                    </th>
                    <th className="text-right font-medium px-4 py-2.5">
                      Tonnes
                    </th>
                    {showGold && (
                      <>
                        <th className="text-right font-medium px-4 py-2.5">
                          Au g/t
                        </th>
                        <th className="text-right font-medium px-4 py-2.5">
                          Au oz
                        </th>
                      </>
                    )}
                    {showSilver && (
                      <>
                        <th className="text-right font-medium px-4 py-2.5">
                          Ag g/t
                        </th>
                        <th className="text-right font-medium px-4 py-2.5">
                          Ag oz
                        </th>
                      </>
                    )}
                    {showCopper && (
                      <th className="text-right font-medium px-4 py-2.5">
                        Cu %
                      </th>
                    )}
                    <th className="text-left font-medium px-4 py-2.5">
                      Effective
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {resourceRows.map((r) => (
                    <tr key={r.id} className="border-t border-slate-800">
                      <td className="px-4 py-2.5 text-slate-200">
                        {r.project_name || "—"}
                      </td>
                      <td className="px-4 py-2.5 text-slate-300">
                        {CATEGORY_LABELS[r.category || ""] ||
                          titleCase(r.category) ||
                          "—"}
                        {r.standard && STANDARD_LABELS[r.standard] && (
                          <span className="ml-2 text-[10px] uppercase tracking-wider text-slate-500">
                            {STANDARD_LABELS[r.standard]}
                          </span>
                        )}
                      </td>
                      <td className="px-4 py-2.5 text-slate-200 text-right tabular-nums whitespace-nowrap">
                        {fmtTonnes(r.tonnes) || "—"}
                      </td>
                      {showGold && (
                        <>
                          <td className="px-4 py-2.5 text-slate-300 text-right tabular-nums whitespace-nowrap">
                            {fmtGrade(r.gold_grade_gpt) || "—"}
                          </td>
                          <td className="px-4 py-2.5 text-slate-300 text-right tabular-nums whitespace-nowrap">
                            {fmtOunces(r.gold_ounces) || "—"}
                          </td>
                        </>
                      )}
                      {showSilver && (
                        <>
                          <td className="px-4 py-2.5 text-slate-300 text-right tabular-nums whitespace-nowrap">
                            {fmtGrade(r.silver_grade_gpt) || "—"}
                          </td>
                          <td className="px-4 py-2.5 text-slate-300 text-right tabular-nums whitespace-nowrap">
                            {fmtOunces(r.silver_ounces) || "—"}
                          </td>
                        </>
                      )}
                      {showCopper && (
                        <td className="px-4 py-2.5 text-slate-300 text-right tabular-nums whitespace-nowrap">
                          {fmtGrade(r.copper_grade_pct, "%") || "—"}
                        </td>
                      )}
                      <td className="px-4 py-2.5 text-slate-300 whitespace-nowrap">
                        {fmtDate(r.effective_date) || "—"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <p className="text-slate-400 text-sm mt-3">
              How the categories differ:{" "}
              <Link
                href="/guides/inferred-vs-indicated-vs-measured-resources"
                className="text-gold-400 hover:underline"
              >
                Inferred vs Indicated vs Measured
              </Link>
              . Track how these numbers have moved between reports with{" "}
              <Link
                href={`/investor-tools/resource-growth?company_id=${company.id}`}
                className="text-gold-400 hover:underline"
              >
                {toolTitle("resource-growth")}
              </Link>
              {toolLiteralNote("resource-growth")}.
            </p>
          </section>
        )}

        {/* ---------- drill results the releases state (2026-12-10) ---------- */}
        <DrillResultsOnFile data={drillResults} />

        {/* ---------- processed technical reports ---------- */}
        <ReportsOnFile reports={reports} company={company} />

        {/* ---------- firms its releases name (directory, Phase 2) ---------- */}
        <ServiceProvidersPanel companyId={company.id} name={company.name} />

        {/* ---------- financing history ---------- */}
        {financings.length > 0 && (
          <section id="financing-summary">
            <h2 className="text-2xl font-bold text-gold-400 mb-4">
              Financing history
            </h2>
            <div className="overflow-x-auto">
              <table className="w-full text-sm border border-slate-700 rounded-lg overflow-hidden">
                <thead>
                  <tr className="bg-slate-800/60 text-slate-400">
                    <th className="text-left font-medium px-4 py-2.5">
                      Announced
                    </th>
                    <th className="text-left font-medium px-4 py-2.5">Type</th>
                    <th className="text-left font-medium px-4 py-2.5">
                      Amount
                    </th>
                    <th className="text-left font-medium px-4 py-2.5">
                      Warrants
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {financings
                    .slice()
                    .sort((a, b) =>
                      (a.announced_date || "") < (b.announced_date || "")
                        ? 1
                        : -1,
                    )
                    .slice(0, 12)
                    .map((f) => (
                      <Fragment key={f.id}>
                        <tr className="border-t border-slate-800">
                          <td className="px-4 py-2.5 text-slate-300 whitespace-nowrap">
                            {fmtDate(f.announced_date) || "—"}
                          </td>
                          <td className="px-4 py-2.5 text-slate-300">
                            {f.financing_type
                              ? titleCase(f.financing_type.replace(/_/g, " "))
                              : "—"}
                          </td>
                          <td className="px-4 py-2.5 text-slate-200 tabular-nums">
                            {fmtMoney(
                              f.amount_raised_usd,
                              listingPrefix(company.exchange),
                            ) || "—"}
                          </td>
                          <td className="px-4 py-2.5 text-slate-300">
                            {f.has_warrants ? "Yes" : "—"}
                          </td>
                        </tr>
                        {/* The round's upsizes, tranches and closing, under
                            its row; the Amount column is where it ended up. */}
                        {hasFinancingTimeline(f) && (
                          <tr>
                            <td colSpan={4} className="px-4 pb-3 pt-0">
                              <FinancingTimeline
                                financing={f}
                                prefix={listingPrefix(company.exchange)}
                              />
                            </td>
                          </tr>
                        )}
                      </Fragment>
                    ))}
                </tbody>
              </table>
            </div>
            <p className="text-slate-400 text-sm mt-3">
              Warrants attached to past raises are future dilution at a fixed
              price.{" "}
              <Link
                href={`/investor-tools/warrant-radar?company_id=${company.id}`}
                className="text-gold-400 hover:underline"
              >
                {toolTitle("warrant-radar")}
              </Link>
              {toolLiteralNote("warrant-radar")} tracks the resulting overhang,
              and{" "}
              <Link
                href={`/investor-tools/dilution-tracker?company_id=${company.id}`}
                className="text-gold-400 hover:underline"
              >
                {toolTitle("dilution-tracker")}
              </Link>
              {toolLiteralNote("dilution-tracker")} shows how the share count
              has grown.
            </p>
          </section>
        )}

        {/* ---------- recent news ---------- */}
        {recentNews.length > 0 && (
          <section id="recent-news">
            <h2 className="text-2xl font-bold text-gold-400 mb-4">
              Recent news releases
            </h2>
            <ul className="flex flex-col gap-3">
              {recentNews.map((n) => (
                <li key={n.id} className="flex flex-col sm:flex-row sm:gap-4">
                  <span className="text-slate-500 text-sm whitespace-nowrap sm:w-32 shrink-0">
                    {fmtDate(n.release_date)}
                  </span>
                  {isHttpUrl(n.url) ? (
                    <a
                      href={n.url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex min-h-11 md:min-h-6 lg:min-h-0 items-center text-slate-300 hover:text-gold-400 leading-snug"
                    >
                      {n.title}
                    </a>
                  ) : (
                    <span className="text-slate-300 leading-snug">
                      {n.title}
                    </span>
                  )}
                </li>
              ))}
            </ul>
            {/* The archive page lists everything, not just these ten. The
                count comes from the detail endpoint's news_count; the news
                array here is capped at 20 and cannot say how many exist. */}
            <p className="mt-5">
              <Link
                href={`${companyHref(company)}/news`}
                className="text-gold-400 hover:text-gold-300 text-sm font-medium"
              >
                {(company.news_count ?? 0) > recentNews.length
                  ? `All ${company.news_count} ${company.name} news releases →`
                  : `${company.name} news release archive →`}
              </Link>
            </p>
          </section>
        )}

        {/* ---------- related ---------- */}
        <section id="related">
          <h2 className="text-2xl font-bold text-gold-400 mb-4">Related</h2>
          <div className="flex flex-wrap gap-3">
            {commodities
              .filter((c) => FACET_SLUGS[c])
              .slice(0, 4)
              .map((c) => (
                <Link
                  key={c}
                  href={`/companies/commodity/${FACET_SLUGS[c]}`}
                  className="inline-flex min-h-11 items-center px-4 py-2 rounded-lg border border-gold-500/30 text-gold-300 hover:bg-gold-500/10 transition-colors text-sm"
                >
                  All {titleCase(c)} companies →
                </Link>
              ))}
            <Link
              href="/companies"
              className="inline-flex min-h-11 items-center px-4 py-2 rounded-lg border border-slate-600 text-slate-300 hover:bg-slate-700/40 transition-colors text-sm"
            >
              Company directory →
            </Link>
            <Link
              href="/open-financings"
              className="inline-flex min-h-11 items-center px-4 py-2 rounded-lg border border-slate-600 text-slate-300 hover:bg-slate-700/40 transition-colors text-sm"
            >
              Open financings →
            </Link>
            <Link
              href="/guides/how-to-read-ni-43-101-report"
              className="inline-flex min-h-11 items-center px-4 py-2 rounded-lg border border-slate-600 text-slate-300 hover:bg-slate-700/40 transition-colors text-sm"
            >
              Reading an NI 43-101 →
            </Link>
          </div>
          {peers.length > 0 && (
            <div className="mt-8">
              <h3 className="text-lg font-semibold text-slate-200 mb-3">
                {peerHeading}
              </h3>
              <ul className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-x-6 gap-y-2 text-sm">
                {peers.map((c) => {
                  const line = tickerLine(c);
                  return (
                    <li key={c.id}>
                      <Link
                        href={companyHref(c)}
                        className="text-gold-300 hover:underline"
                      >
                        {c.name}
                      </Link>
                      {line && (
                        <span className="text-slate-500"> · {line}</span>
                      )}
                    </li>
                  );
                })}
              </ul>
            </div>
          )}
          {/* A company already linked in the ring above is not listed twice. */}
          <SimilarCompanies
            companies={similar.filter((s) => !peers.some((p) => p.id === s.id))}
          />
          {terms.length > 0 && (
            <div className="mt-8">
              <h3 className="text-lg font-semibold text-slate-200 mb-3">
                Terms used on this page
              </h3>
              <ul className="flex flex-wrap gap-x-5 gap-y-2 text-sm">
                {terms.map((t) => (
                  <li key={t.anchor}>
                    <Link
                      href={`/glossary/${t.anchor}`}
                      className="text-slate-300 hover:text-gold-300 hover:underline"
                    >
                      {t.label}
                    </Link>
                  </li>
                ))}
              </ul>
            </div>
          )}
          {company.website && (
            <p className="text-slate-400 text-sm mt-5">
              Company website:{" "}
              <a
                href={company.website}
                target="_blank"
                rel="noopener noreferrer nofollow"
                className="text-gold-400 hover:underline"
              >
                {company.website.replace(/^https?:\/\//, "").replace(/\/$/, "")}
              </a>
            </p>
          )}
        </section>
      </div>
    </div>
  );
}
