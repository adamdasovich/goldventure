"use client";

import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { Search, X } from "lucide-react";
import { companyHref } from "@/lib/companyUrl";
import { displayTicker, tickerLine } from "@/lib/companySeo";
import type { FeedRelease } from "@/lib/newsFeed";
import ReleaseList from "./ReleaseList";

/**
 * "By company" on /news: type a name or ticker, pick a company, and its
 * releases from the window are listed in place.
 *
 * The index (one row per company that issued a release in the window) is
 * built on the server from the 30-day feed the page already fetches. The
 * releases themselves are NOT shipped with the page: the 30-day feed runs to
 * hundreds of rows with summaries, and the page already carries every row
 * twice (HTML and RSC payload). They are fetched from the company's archive
 * endpoint on selection and cut to the window here.
 */

export type CompanyIndexEntry = {
  id: number;
  name: string;
  slug: string | null;
  ticker_symbol: string | null;
  exchange: string | null;
  /** Releases in the window. */
  count: number;
};

type ArchiveRow = Omit<FeedRelease, "company" | "commodities">;

const API_BASE_URL =
  process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000/api";

const MAX_MATCHES = 12;

function norm(s: string | null | undefined) {
  return (s || "").trim().toLowerCase();
}

export default function CompanyReleaseSearch({
  companies,
  days,
  since,
}: {
  companies: CompanyIndexEntry[];
  days: number;
  /** ISO date; releases before it are outside the window. */
  since: string;
}) {
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState<CompanyIndexEntry | null>(null);
  const [releases, setReleases] = useState<FeedRelease[] | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  const matches = useMemo(() => {
    const q = norm(query);
    if (!q) return [];
    return companies
      .filter((c) => {
        const raw = norm(c.ticker_symbol);
        const shown = norm(displayTicker(c));
        return (
          norm(c.name).includes(q) ||
          (raw !== "" && raw.includes(q)) ||
          (shown !== "" && shown.includes(q))
        );
      })
      .slice(0, MAX_MATCHES);
  }, [companies, query]);

  useEffect(() => {
    if (!selected) {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- clearing the selection empties the result list the fetch below fills
      setReleases(null);
      setError("");
      return;
    }
    let cancelled = false;
    setLoading(true);
    setError("");
    fetch(`${API_BASE_URL}/companies/${selected.id}/news-archive/`)
      .then((res) => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return res.json();
      })
      .then((data) => {
        if (cancelled) return;
        const rows: ArchiveRow[] = Array.isArray(data?.releases)
          ? data.releases
          : [];
        setReleases(
          rows
            .filter((r) => r.release_date && r.release_date >= since)
            .map((r) => ({ ...r, company: selected, commodities: [] })),
        );
      })
      .catch(() => {
        if (!cancelled) setError("Could not load this company's releases.");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [selected, since]);

  const pick = (c: CompanyIndexEntry) => {
    setSelected(c);
    setQuery(c.name);
  };

  const clear = () => {
    setSelected(null);
    setQuery("");
  };

  const showMatches = query.trim() !== "" && !selected;

  return (
    <div>
      <div className="relative max-w-md">
        <Search
          className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-500"
          aria-hidden="true"
        />
        <input
          type="search"
          value={query}
          onChange={(e) => {
            setQuery(e.target.value);
            if (selected) setSelected(null);
          }}
          placeholder="Company name or ticker"
          aria-label="Search companies by name or ticker"
          autoComplete="off"
          className="w-full min-h-11 rounded-lg border border-slate-700 bg-slate-900/60 py-2.5 pl-9 pr-10 text-sm text-slate-200 placeholder:text-slate-500 focus:border-gold-500/50 focus:outline-none focus:ring-1 focus:ring-gold-500/40"
        />
        {query && (
          <button
            type="button"
            onClick={clear}
            aria-label="Clear search"
            className="absolute right-1 top-1/2 -translate-y-1/2 p-2 text-slate-500 hover:text-gold-400"
          >
            <X className="h-4 w-4" />
          </button>
        )}
      </div>

      {showMatches && (
        <div className="mt-2 max-w-md">
          {matches.length === 0 ? (
            <p className="text-sm text-slate-500 px-1 py-2">
              No company with a release in the past {days} days matches
              &ldquo;{query.trim()}&rdquo;.
            </p>
          ) : (
            <ul className="rounded-lg border border-slate-700 bg-slate-900/80 divide-y divide-slate-800 overflow-hidden">
              {matches.map((c) => {
                const ticker = tickerLine(c);
                return (
                  <li key={c.id}>
                    <button
                      type="button"
                      onClick={() => pick(c)}
                      className="flex w-full items-center justify-between gap-3 px-3 py-2.5 min-h-11 text-left text-sm hover:bg-gold-500/10 transition-colors"
                    >
                      <span className="text-slate-200">
                        {c.name}
                        {ticker && (
                          <span className="ml-2 font-mono text-xs text-slate-500">
                            {ticker}
                          </span>
                        )}
                      </span>
                      <span className="shrink-0 text-xs text-slate-500">
                        {c.count} release{c.count === 1 ? "" : "s"}
                      </span>
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </div>
      )}

      {selected && (
        <div className="mt-6">
          <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 mb-4">
            <p className="text-sm text-slate-400">
              {loading ? (
                <>Loading releases from {selected.name}&hellip;</>
              ) : error ? (
                <span className="text-red-400">{error}</span>
              ) : (
                <>
                  {releases?.length ?? 0} release
                  {(releases?.length ?? 0) === 1 ? "" : "s"} from{" "}
                  <Link
                    href={companyHref(selected)}
                    className="text-slate-300 hover:text-gold-400 font-medium"
                  >
                    {selected.name}
                  </Link>{" "}
                  in the past {days} days
                </>
              )}
            </p>
            <Link
              href={`${companyHref(selected)}/news`}
              className="text-sm text-gold-400 hover:text-gold-300"
            >
              Full archive &rarr;
            </Link>
          </div>
          {!loading && !error && releases && (
            <ReleaseList releases={releases} />
          )}
        </div>
      )}
    </div>
  );
}
