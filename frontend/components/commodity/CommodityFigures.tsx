import Link from "next/link";
import { companyHref } from "@/lib/companyUrl";
import { exchangeLabel } from "@/lib/companySeo";
import { fmtDate } from "@/lib/format";
import { releaseHref } from "@/lib/newsReleases";
import { NEWS_FACET_SLUGS } from "@/lib/commodityCompare";

const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

type CompanyRef = {
  id: number;
  name: string;
  slug: string | null;
  ticker: string | null;
  exchange: string | null;
  website: string | null;
};

type CommoditySummary = {
  as_of: string;
  companies: number;
  by_exchange: Record<string, number>;
  with_resources: number;
  rounds_since: string;
  equity_rounds: number;
  equity_total: number;
  debt_rounds: number;
  debt_total: number;
  newest_releases: {
    id: number;
    title: string;
    date: string | null;
    url: string | null;
    company: CompanyRef;
  }[];
  newest_rounds: {
    id: number;
    type: string;
    closing_date: string;
    amount: number;
    release_url: string | null;
    company: CompanyRef;
  }[];
  largest: {
    project_id: number;
    project: string;
    company: CompanyRef;
    contained: number;
    unit: string;
    grade: number | null;
    grade_unit: string;
    report_date: string | null;
  }[];
  largest_metal: string | null;
};

/** The metals whose largest resources the API ranks. */
const CONTAINED = new Set(["gold", "silver", "copper"]);

async function fetchSummary(
  query: string[],
  metal: string,
  exchange?: string,
): Promise<CommoditySummary | null> {
  const params = new URLSearchParams({ commodity: query.join(",") });
  if (CONTAINED.has(metal)) params.set("metal", metal);
  if (exchange) params.set("exchange", exchange);
  try {
    const r = await fetch(`${API_BASE_URL}/commodity-stats/?${params}`, {
      next: { revalidate: 3600 },
    });
    if (!r.ok) return null;
    return (await r.json()) as CommoditySummary;
  } catch {
    return null;
  }
}

const TYPE_LABELS: Record<string, string> = {
  private_placement: "Private placement",
  bought_deal: "Bought deal",
  rights_offering: "Rights offering",
};

function cad(x: number): string {
  if (x >= 1_000_000)
    return `C$${(x / 1_000_000).toLocaleString("en-US", { minimumFractionDigits: 1, maximumFractionDigits: 1 })} million`;
  return `C$${Math.round(x / 1000).toLocaleString("en-US")}K`;
}

function contained(x: number, unit: string): string {
  if (unit === "t Cu")
    return x >= 1_000_000
      ? `${(x / 1_000_000).toFixed(2)} Mt Cu`
      : `${Math.round(x / 1000).toLocaleString("en-US")} kt Cu`;
  const metal = unit.replace("oz ", "");
  return x >= 1_000_000
    ? `${(x / 1_000_000).toFixed(2)} Moz ${metal}`
    : `${Math.round(x / 1000).toLocaleString("en-US")} koz ${metal}`;
}

function listing(c: CompanyRef): string {
  return c.ticker && c.exchange
    ? ` (${exchangeLabel(c.exchange)}: ${c.ticker})`
    : "";
}

function exchangeLine(by: Record<string, number>): string {
  const named = ["tsxv", "tsx", "cse", "asx"]
    .filter((e) => by[e])
    .map((e) => `${by[e]} on the ${exchangeLabel(e)}`);
  const rest = Object.entries(by)
    .filter(([e]) => !["tsxv", "tsx", "cse", "asx"].includes(e))
    .reduce((n, [, v]) => n + v, 0);
  if (rest) named.push(`${rest} elsewhere or unlisted`);
  return named.join(", ");
}

/**
 * A commodity page's figures from `commodity-stats/` (backend
 * core/commodity_stats.py): the list by exchange, resource estimates on
 * file, rounds closed in 90 days (equity apart from debt), the largest
 * resources (gold, silver, copper), the newest releases and rounds.
 * Rendered on the server; nothing when the API does not answer (SEO plan
 * of 2026-12-09, commodity pages).
 *
 * With `exchange` (a commodity x exchange page) the figures are those of
 * the list's companies listed there, and the line that splits the list by
 * exchange is left out.
 */
export default async function CommodityFigures({
  query,
  slug,
  label,
  exchange,
}: {
  query: string[];
  slug: string;
  label: string;
  exchange?: string;
}) {
  const s = await fetchSummary(query, slug, exchange);
  if (!s || s.companies === 0) return null;
  const metal = label.toLowerCase();
  const group = exchange
    ? `${exchangeLabel(exchange)} ${metal} companies`
    : `${metal} list`;
  return (
    <section
      id="in-figures"
      className="max-w-6xl mx-auto px-4 sm:px-6 lg:px-8 pt-10"
    >
      <h2 className="text-2xl font-bold text-gold-400 mb-4">
        The {group} in figures
      </h2>
      <ul className="list-disc pl-6 space-y-2 text-slate-300 max-w-3xl">
        {!exchange && (
          <li>
            {s.companies} companies: {exchangeLine(s.by_exchange)}.
          </li>
        )}
        <li>
          {s.with_resources} of {exchange ? `the ${s.companies}` : "them"} have
          a resource estimate on file for a {metal} project.
        </li>
        <li>
          In the 90 days to {fmtDate(s.as_of)} they closed {s.equity_rounds}{" "}
          equity {s.equity_rounds === 1 ? "round" : "rounds"}
          {s.equity_rounds ? ` for ${cad(s.equity_total)}` : ""}
          {s.debt_rounds
            ? `; ${s.debt_rounds === 1 ? "1 debt financing" : `${s.debt_rounds} debt financings`} for ${cad(s.debt_total)} ${s.debt_rounds === 1 ? "is" : "are"} counted apart`
            : ""}
          .
        </li>
      </ul>

      <div className="mt-8 grid grid-cols-1 lg:grid-cols-3 gap-8">
        {s.largest.length > 0 && (
          <div>
            <h3 className="text-lg font-semibold text-slate-100 mb-1">
              Largest {metal} resources on file
            </h3>
            <p className="text-xs text-slate-500 mb-3">
              Contained metal in Measured, Indicated and Inferred, each
              project&apos;s newest estimate, one project a company.
            </p>
            <ol className="list-decimal pl-5 space-y-2 text-sm text-slate-300">
              {s.largest.map((r) => (
                <li key={r.project_id}>
                  <Link
                    href={`${companyHref(r.company)}/projects/${r.project_id}`}
                    className="text-gold-300 hover:underline"
                  >
                    {r.project}
                  </Link>
                  , {r.company.name}: {contained(r.contained, r.unit)}
                  {r.grade ? ` at ${r.grade} ${r.grade_unit}` : ""}
                </li>
              ))}
            </ol>
          </div>
        )}
        {s.newest_releases.length > 0 && (
          <div>
            <h3 className="text-lg font-semibold text-slate-100 mb-3">
              Newest releases
            </h3>
            <ul className="space-y-2 text-sm text-slate-300">
              {s.newest_releases.map((r) => {
                const href = releaseHref(r.url, r.company.website);
                return (
                  <li key={r.id}>
                    <Link
                      href={companyHref(r.company)}
                      className="text-gold-300 hover:underline"
                    >
                      {r.company.name}
                    </Link>
                    {r.date ? `, ${fmtDate(r.date)}` : ""}:{" "}
                    {href ? (
                      <a
                        href={href}
                        target="_blank"
                        rel="noopener noreferrer nofollow"
                        className="hover:text-gold-300"
                      >
                        {r.title}
                      </a>
                    ) : (
                      r.title
                    )}
                  </li>
                );
              })}
            </ul>
            {NEWS_FACET_SLUGS.has(slug) && (
              <Link
                href={`/news/${slug}`}
                className="inline-flex min-h-11 items-center text-sm text-gold-400 hover:underline"
              >
                {label} mining news →
              </Link>
            )}
          </div>
        )}
        {s.newest_rounds.length > 0 && (
          <div>
            <h3 className="text-lg font-semibold text-slate-100 mb-3">
              Newest rounds closed
            </h3>
            <ul className="space-y-2 text-sm text-slate-300">
              {s.newest_rounds.map((f) => (
                <li key={f.id}>
                  <Link
                    href={companyHref(f.company)}
                    className="text-gold-300 hover:underline"
                  >
                    {f.company.name}
                  </Link>
                  {listing(f.company)}: {TYPE_LABELS[f.type] ?? "Equity round"},{" "}
                  {cad(f.amount)}, closed {fmtDate(f.closing_date)}
                </li>
              ))}
            </ul>
            <Link
              href="/closed-financings"
              className="inline-flex min-h-11 items-center text-sm text-gold-400 hover:underline"
            >
              Closed financings →
            </Link>
          </div>
        )}
      </div>
    </section>
  );
}
