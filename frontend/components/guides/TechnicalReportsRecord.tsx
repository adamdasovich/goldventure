import Link from "next/link";
import { companyHref } from "@/lib/companyUrl";
import { fmtDate } from "@/lib/format";

const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

type RecentReport = {
  document_id: number;
  title: string;
  type: string;
  type_label: string;
  project: string | null;
  date: string;
  company: {
    id: number;
    name: string;
    slug: string | null;
    ticker: string | null;
    exchange: string | null;
  };
};

type TechnicalReportsSummary = {
  as_of: string;
  since: string;
  reports_on_file: number;
  companies_on_file: number;
  reports_in_window: number;
  companies_in_window: number;
  in_window_by_type: { type: string; label: string; reports: number }[];
  recent: RecentReport[];
};

async function fetchSummary(): Promise<TechnicalReportsSummary | null> {
  try {
    const r = await fetch(`${API_BASE_URL}/report-stats/technical-reports/`, {
      next: { revalidate: 21600 },
    });
    if (!r.ok) return null;
    return (await r.json()) as TechnicalReportsSummary;
  } catch {
    return null;
  }
}

const EXCHANGE: Record<string, string> = {
  tsxv: "TSXV",
  tsx: "TSX",
  cse: "CSE",
  asx: "ASX",
};

/** The types as the sentence names them ("106 NI 43-101 reports"). */
const TYPE_PLURAL: Record<string, string> = {
  ni43101: "NI 43-101 reports",
  pea: "preliminary economic assessments",
  technical_report: "other technical reports",
};

function plural(n: number, one: string, many: string): string {
  return `${n.toLocaleString("en-US")} ${n === 1 ? one : many}`;
}

/**
 * The NI 43-101 guide's "in the record" section: the technical reports the
 * site holds, from `report-stats/technical-reports/` (backend
 * core/technical_report_stats.py, the year in review's counting). Figures
 * and links only: the guide's technical text is the reviewed text, and
 * nothing here adds to it. Nothing when the API does not answer.
 */
export default async function TechnicalReportsRecord() {
  const s = await fetchSummary();
  if (!s || s.reports_on_file === 0) return null;
  const types = s.in_window_by_type
    .map((t) => `${t.reports} ${TYPE_PLURAL[t.type] ?? t.label}`)
    .join(", ");
  return (
    <section id="in-the-record" className="mb-16">
      <h2 className="text-3xl font-bold text-gold-400 mb-4">
        NI 43-101 reports in the record
      </h2>
      <p className="text-slate-300 mb-4 leading-relaxed">
        The site holds{" "}
        {plural(s.reports_on_file, "technical report", "technical reports")} (NI
        43-101 reports and preliminary economic assessments) for{" "}
        {plural(s.companies_on_file, "company", "companies")}, each searchable
        from the company&apos;s profile.{" "}
        {plural(s.reports_in_window, "report", "reports")} at{" "}
        {plural(s.companies_in_window, "company", "companies")} carry a date in
        the 12 months to {fmtDate(s.as_of)}
        {types ? ` (${types})` : ""}. A report stored twice is counted once.
      </p>
      <h3 className="text-xl font-bold text-slate-200 mb-2">
        The newest reports on file
      </h3>
      <ul className="space-y-3 text-slate-300 mb-4 list-none pl-0">
        {s.recent.map((r) => {
          const exch = r.company.exchange
            ? EXCHANGE[r.company.exchange.toLowerCase()] ||
              r.company.exchange.toUpperCase()
            : null;
          return (
            <li
              key={r.document_id}
              className="border-b border-slate-700/50 pb-3 last:border-b-0"
            >
              <Link
                href={companyHref(r.company)}
                className="font-semibold text-gold-400 hover:underline"
              >
                {r.company.name}
              </Link>
              {exch && r.company.ticker
                ? ` (${exch}: ${r.company.ticker})`
                : ""}
              {": "}
              {r.type_label}
              {r.project ? ` on the ${r.project}` : ""}, dated {fmtDate(r.date)}
              .
            </li>
          );
        })}
      </ul>
      <p className="text-sm text-slate-400 mb-0 leading-relaxed">
        The{" "}
        <Link
          href="/investor-tools/ni43-101-analyzer"
          className="text-gold-400 hover:underline"
        >
          NI 43-101 Analyzer
        </Link>{" "}
        reads a report on file for its resource table, assumptions and risks,
        and each company&apos;s profile lists the reports it holds.
      </p>
    </section>
  );
}
