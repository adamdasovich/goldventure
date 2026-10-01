"use client";

/**
 * Financial Statements tab on the company profile: the annual and quarterly
 * filings the financial-documents pipeline catalogued from the company's
 * website (core/tasks_financials.py), and cash / working capital read from
 * the latest balance sheet it processed.
 *
 * Fetches /api/companies/<id>/financial-statements/ with the signed-in token
 * so the Prospector gate applies (free during the beta). Below that tier the
 * latest periods keep their links and the figures show as locked.
 */

import { useEffect, useMemo, useState } from "react";
import InsiderUnlockBanner from "@/components/insiders/InsiderUnlockBanner";
import { useAuth } from "@/contexts/AuthContext";
import {
  fetchTabJson,
  formatDay,
  formatStatementMoney,
  type CompanyFinancialStatements,
  type FinancialFiling,
  type LatestBalanceSheet,
} from "@/lib/companyTabs";

interface Props {
  companyId: string | number;
  companyName: string;
}

// Years open on first view; older ones behind a toggle.
const OPEN_YEARS = 2;

// Order of the documents within one period.
const KIND_ORDER: Record<string, number> = {
  annual_fs: 0,
  interim_fs: 0,
  annual_mda: 1,
  interim_mda: 1,
  annual_report: 2,
  aif: 3,
  other_financial: 4,
};

function docLabel(f: FinancialFiling): string {
  switch (f.doc_kind) {
    case "annual_fs":
    case "interim_fs":
      return f.includes_mda
        ? "Financial statements & MD&A"
        : "Financial statements";
    case "annual_mda":
    case "interim_mda":
      return "MD&A";
    case "annual_report":
      return "Annual report";
    case "aif":
      return "Annual information form";
    default:
      return f.doc_kind_label || "Other";
  }
}

interface PeriodRow {
  key: string;
  label: string;
  sub: string;
  docs: FinancialFiling[];
}

interface YearGroup {
  key: string;
  label: string;
  periods: PeriodRow[];
}

function groupFilings(filings: FinancialFiling[]): YearGroup[] {
  const years = new Map<string, Map<string, PeriodRow>>();
  for (const f of filings) {
    const year =
      f.fiscal_year ?? (f.period_end ? Number(f.period_end.slice(0, 4)) : null);
    const yearKey = year ? String(year) : "undated";
    if (!years.has(yearKey)) years.set(yearKey, new Map());
    const periods = years.get(yearKey)!;
    // The server's key (core/views/company_tabs.py), which the Prospector
    // gate counts by too: one row per label, split by period end only when
    // the label names two periods (a year-end change).
    const periodKey = f.period_key;
    if (!periods.has(periodKey)) {
      const label = f.is_annual
        ? `Annual${f.fiscal_year ? ` · FY${f.fiscal_year}` : ""}`
        : f.period_label === "unknown period"
          ? "Undated"
          : f.period_label;
      periods.set(periodKey, {
        key: periodKey,
        label,
        sub: f.period_end ? `Period ended ${formatDay(f.period_end)}` : "",
        docs: [],
      });
    }
    const row = periods.get(periodKey)!;
    // The statement may carry the date its undated MD&A lacks, or the reverse.
    if (!row.sub && f.period_end)
      row.sub = `Period ended ${formatDay(f.period_end)}`;
    row.docs.push(f);
  }
  const out: YearGroup[] = [];
  for (const [key, periods] of years) {
    const rows = Array.from(periods.values());
    for (const r of rows) {
      r.docs.sort(
        (a, b) => (KIND_ORDER[a.doc_kind] ?? 9) - (KIND_ORDER[b.doc_kind] ?? 9),
      );
    }
    out.push({
      key,
      label: key === "undated" ? "Undated" : `Fiscal ${key}`,
      periods: rows,
    });
  }
  // The API sends newest first; keep that, with undated filings last.
  return out.sort((a, b) =>
    a.key === "undated"
      ? 1
      : b.key === "undated"
        ? -1
        : Number(b.key) - Number(a.key),
  );
}

export default function FinancialStatementsPanel({
  companyId,
  companyName,
}: Props) {
  const { isLoading: authLoading, accessToken } = useAuth();
  const [data, setData] = useState<CompanyFinancialStatements | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [showAll, setShowAll] = useState(false);

  useEffect(() => {
    if (authLoading) return;
    const controller = new AbortController();
    (async () => {
      setLoading(true);
      setError(null);
      try {
        const payload = await fetchTabJson<CompanyFinancialStatements>(
          `/companies/${companyId}/financial-statements/`,
          controller.signal,
        );
        if (!controller.signal.aborted) setData(payload);
      } catch (err) {
        if (err instanceof Error && err.name === "AbortError") return;
        setError("Financial statements could not be loaded right now.");
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    })();
    return () => controller.abort();
  }, [companyId, accessToken, authLoading]);

  const years = useMemo(() => groupFilings(data?.filings ?? []), [data]);
  const visibleYears = showAll ? years : years.slice(0, OPEN_YEARS);
  const hiddenYears = years.length - visibleYears.length;

  return (
    <div
      id="tab-panel-financials"
      role="tabpanel"
      aria-labelledby="tab-financials"
      className="mb-12"
    >
      <div className="mb-6">
        <h2 className="text-3xl font-bold text-gold-400 mb-2">
          Financial Statements
        </h2>
        <p className="text-slate-400">
          {companyName}&apos;s annual and quarterly filings: audited and interim
          financial statements, MD&amp;A and annual reports.
        </p>
      </div>

      {loading && (
        <div className="space-y-3" aria-hidden="true">
          <div className="h-24 rounded-xl border border-slate-800 bg-slate-900/50 motion-safe:animate-pulse" />
          {Array.from({ length: 4 }).map((_, i) => (
            <div
              key={i}
              className="h-14 rounded-lg border border-slate-800 bg-slate-900/50 motion-safe:animate-pulse"
            />
          ))}
        </div>
      )}
      {error && !loading && (
        <p className="text-red-300 py-8 text-center">{error}</p>
      )}

      {data && !loading && data.filings.length === 0 && (
        <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-8 text-center text-slate-400">
          No financial filings found on {companyName}&apos;s website yet.
          Filings are also on{" "}
          <a
            href="https://www.sedarplus.ca/"
            target="_blank"
            rel="noopener noreferrer"
            className="text-gold-300 hover:text-gold-200 underline underline-offset-2"
          >
            SEDAR+
          </a>
          .
        </div>
      )}

      {data && !loading && data.filings.length > 0 && (
        <>
          {data.latest_balance_sheet && (
            <BalanceSheetStrip
              latest={data.latest_balance_sheet}
              locked={data.is_locked}
            />
          )}

          {data.is_locked && data.locked_count > 0 && (
            <InsiderUnlockBanner
              heading={`${data.locked_count} older filing${
                data.locked_count === 1 ? "" : "s"
              } and the balance-sheet figures`}
              plural={data.locked_count !== 1}
              body="Every annual and quarterly filing with its PDF, and cash and working capital from the latest statements, for every company on the platform."
            />
          )}

          <div className="space-y-8">
            {visibleYears.map((year) => (
              <section key={year.key} aria-labelledby={`fy-${year.key}`}>
                <h3
                  id={`fy-${year.key}`}
                  className="text-sm font-semibold uppercase tracking-wide text-slate-400 mb-2"
                >
                  {year.label}
                </h3>
                <ul className="divide-y divide-slate-800 rounded-xl border border-slate-800 bg-slate-900/50">
                  {year.periods.map((period) => (
                    <li
                      key={period.key}
                      className="flex flex-col sm:flex-row sm:items-center gap-2 sm:gap-6 px-4 py-3"
                    >
                      <div className="sm:w-48 shrink-0">
                        <div className="font-medium text-white">
                          {period.label}
                        </div>
                        {period.sub && (
                          <div className="text-xs text-slate-500">
                            {period.sub}
                          </div>
                        )}
                      </div>
                      <div className="flex flex-wrap gap-2">
                        {period.docs.map((doc) => (
                          <DocChip key={doc.id} doc={doc} />
                        ))}
                      </div>
                    </li>
                  ))}
                </ul>
              </section>
            ))}
          </div>

          {years.length > OPEN_YEARS && (
            <button
              type="button"
              onClick={() => setShowAll((v) => !v)}
              aria-expanded={showAll}
              className="mt-4 min-h-11 px-4 rounded-lg border border-slate-700 text-sm text-slate-300 hover:text-white hover:bg-slate-800/60 focus:outline-none focus-visible:ring-2 focus-visible:ring-gold-400"
            >
              {showAll
                ? "Show recent years only"
                : `Show ${hiddenYears} earlier year${hiddenYears === 1 ? "" : "s"}`}
            </button>
          )}

          <p className="mt-6 text-xs text-slate-500 border-t border-slate-800 pt-4">
            Links open the PDF on {companyName}&apos;s website. The platform
            checks the site for new filings around each filing deadline.
          </p>
        </>
      )}
    </div>
  );
}

function DocChip({ doc }: { doc: FinancialFiling }) {
  const label = docLabel(doc);
  if (doc.is_locked || !doc.source_url) {
    return (
      <span
        className="inline-flex min-h-11 sm:min-h-9 items-center gap-1.5 rounded-lg border border-slate-800 px-3 text-sm text-slate-500"
        title="Part of Prospector"
      >
        <svg
          aria-hidden="true"
          viewBox="0 0 20 20"
          className="w-3.5 h-3.5 fill-current"
        >
          <path d="M10 2a4 4 0 0 0-4 4v2H5a1 1 0 0 0-1 1v8a1 1 0 0 0 1 1h10a1 1 0 0 0 1-1V9a1 1 0 0 0-1-1h-1V6a4 4 0 0 0-4-4zm-2 6V6a2 2 0 1 1 4 0v2H8z" />
        </svg>
        {label}
      </span>
    );
  }
  return (
    <a
      href={doc.source_url}
      target="_blank"
      rel="noopener noreferrer"
      className="inline-flex min-h-11 sm:min-h-9 items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800/40 px-3 text-sm text-slate-200 hover:border-gold-500/50 hover:text-gold-200 transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-gold-400"
    >
      <svg
        aria-hidden="true"
        viewBox="0 0 20 20"
        className="w-4 h-4 fill-current text-slate-400"
      >
        <path d="M5 2a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V7.4a1 1 0 0 0-.3-.7l-4.4-4.4a1 1 0 0 0-.7-.3H5zm6 1.5L15.5 8H12a1 1 0 0 1-1-1V3.5z" />
      </svg>
      {label}
      <span className="sr-only"> (PDF, opens in a new tab)</span>
    </a>
  );
}

function BalanceSheetStrip({
  latest,
  locked,
}: {
  latest: LatestBalanceSheet;
  locked: boolean;
}) {
  const tiles = [
    { label: "Cash", value: latest.cash },
    { label: "Working capital", value: latest.working_capital },
    { label: "Current assets", value: latest.total_current_assets },
    { label: "Current liabilities", value: latest.total_current_liabilities },
  ].filter((t) => locked || t.value !== null);
  if (!tiles.length) return null;
  const asAt = latest.period_end
    ? formatDay(latest.period_end)
    : latest.period_label;

  return (
    <div className="mb-8 rounded-xl border border-slate-800 bg-slate-900/60 p-4">
      <div className="flex flex-wrap items-baseline justify-between gap-2 mb-3">
        <h3 className="text-sm font-semibold uppercase tracking-wide text-slate-400">
          Balance sheet at {asAt}
        </h3>
        {latest.source_url ? (
          <a
            href={latest.source_url}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex min-h-11 sm:min-h-0 items-center text-xs text-slate-500 hover:text-slate-300 underline underline-offset-2"
          >
            {latest.doc_kind_label}, {latest.period_label}
          </a>
        ) : (
          <span className="text-xs text-slate-500">
            {latest.doc_kind_label}, {latest.period_label}
          </span>
        )}
      </div>
      <dl className="grid grid-cols-2 lg:grid-cols-4 gap-3">
        {tiles.map((t) => (
          <div key={t.label} className="rounded-lg bg-slate-800/40 px-3 py-2">
            <dt className="text-xs text-slate-500">{t.label}</dt>
            <dd
              className={`text-xl font-semibold ${
                !locked && t.value !== null && t.value < 0
                  ? "text-rose-300"
                  : "text-white"
              }`}
            >
              {locked ? "•••" : formatStatementMoney(t.value, latest.currency)}
            </dd>
          </div>
        ))}
      </dl>
      <p className="mt-3 text-xs text-slate-500">
        {locked
          ? "The figures are part of Prospector."
          : "Read automatically from the filing; open it to confirm before relying on a figure."}
      </p>
    </div>
  );
}
