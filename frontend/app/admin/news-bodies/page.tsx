"use client";

/**
 * Admin: release bodies. Which recent releases have no text, why, and the
 * levers: retry one with a browser, retry a company, run the nightly sweep.
 * Reads /api/admin/news-bodies/ (core/views/news_bodies.py).
 */

import React, { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useAuth } from "@/contexts/AuthContext";
import { Button } from "@/components/ui/Button";
import { authHeader } from "@/lib/insidersAdmin";

interface Coverage {
  bucket: string;
  releases: number;
  with_text: number;
  with_summary: number;
  with_chunks: number;
}
interface StatusRow {
  status: string;
  label: string;
  count: number;
}
interface CompanyRow {
  company_id: number;
  company__name: string;
  company__ticker_symbol: string;
  missing: number;
  final: number;
  exhausted: number;
}
interface ReleaseRow {
  id: number;
  company_id: number;
  company: string;
  date: string;
  title: string;
  url: string;
  status: string;
  label: string;
  attempts: number;
  checked_at: string | null;
}
interface Board {
  days: number;
  window_releases: number;
  window_with_text: number;
  missing: number;
  retryable: number;
  coverage: Coverage[];
  by_status: StatusRow[];
  companies: CompanyRow[];
  releases: ReleaseRow[];
}

const pct = (a: number, b: number) =>
  b ? `${Math.round((100 * a) / b)}%` : "–";

export default function NewsBodiesAdminPage() {
  const { user } = useAuth();
  const [board, setBoard] = useState<Board | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [companyFilter, setCompanyFilter] = useState<number | null>(null);
  const [days, setDays] = useState(30);

  const apiBase = process.env.NEXT_PUBLIC_API_URL;
  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await fetch(`${apiBase}/admin/news-bodies/?days=${days}`, {
        headers: authHeader(),
        cache: "no-store",
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setBoard(await res.json());
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load");
    } finally {
      setLoading(false);
    }
  }, [apiBase, days]);

  useEffect(() => {
    load();
  }, [load]);

  const post = async (
    path: string,
    body: Record<string, unknown>,
    key: string,
  ) => {
    setBusy(key);
    setNotice(null);
    try {
      const res = await fetch(`${apiBase}/admin/news-bodies/${path}`, {
        method: "POST",
        headers: { ...authHeader(), "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
      setNotice(
        data.enqueued !== undefined
          ? `${data.enqueued} fetch${data.enqueued === 1 ? "" : "es"} enqueued on the scrape queue; reload in a minute.`
          : `Sweep started for ${data.days} days.`,
      );
    } catch (err) {
      setNotice(err instanceof Error ? err.message : "Request failed");
    } finally {
      setBusy(null);
    }
  };

  if (!user?.is_superuser) {
    return (
      <p className="p-6 text-sm text-gray-500">Superuser access required.</p>
    );
  }

  const releases = (board?.releases ?? []).filter(
    (r) => !companyFilter || r.company_id === companyFilter,
  );

  return (
    <div className="p-6 space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold">Release bodies</h1>
          <p className="text-sm text-gray-500">
            Releases are stored with a title and a link; the body is fetched the
            moment the row exists, with a browser for pages a plain request
            cannot read. This board shows what is still missing and why.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <select
            className="rounded border px-2 py-1 text-sm"
            value={days}
            onChange={(e) => setDays(Number(e.target.value))}
          >
            {[7, 30, 90, 365].map((d) => (
              <option key={d} value={d}>
                last {d} days
              </option>
            ))}
          </select>
          <Button size="sm" variant="secondary" onClick={load} disabled={loading}>
            Reload
          </Button>
          <Button
            size="sm"
            onClick={() => post("sweep/", { days }, "sweep")}
            disabled={busy !== null}
          >
            {busy === "sweep" ? "Starting…" : "Run the sweep now"}
          </Button>
        </div>
      </div>

      {error && <p className="text-sm text-red-600">{error}</p>}
      {notice && <p className="text-sm text-amber-700">{notice}</p>}

      {board && (
        <>
          <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
            <Tile
              label={`Releases, ${board.days} days`}
              value={board.window_releases}
            />
            <Tile
              label="With text"
              value={`${board.window_with_text} (${pct(board.window_with_text, board.window_releases)})`}
            />
            <Tile label="Missing text" value={board.missing} />
            <Tile label="Still retryable" value={board.retryable} />
          </div>

          <section className="grid gap-6 md:grid-cols-2">
            <div>
              <h2 className="mb-2 text-sm font-semibold uppercase tracking-wide text-gray-500">
                Coverage by age
              </h2>
              <table className="w-full text-sm">
                <thead>
                  <tr className="text-left text-gray-500">
                    <th className="py-1">Age</th>
                    <th>Releases</th>
                    <th>Text</th>
                    <th>Summary</th>
                    <th>Vectors</th>
                  </tr>
                </thead>
                <tbody>
                  {board.coverage.map((c) => (
                    <tr key={c.bucket} className="border-t">
                      <td className="py-1">{c.bucket}</td>
                      <td>{c.releases}</td>
                      <td>{pct(c.with_text, c.releases)}</td>
                      <td>{pct(c.with_summary, c.releases)}</td>
                      <td>{pct(c.with_chunks, c.releases)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div>
              <h2 className="mb-2 text-sm font-semibold uppercase tracking-wide text-gray-500">
                Outcomes in the window
              </h2>
              <table className="w-full text-sm">
                <tbody>
                  {board.by_status.map((s) => (
                    <tr key={s.status} className="border-t">
                      <td className="py-1">{s.label || s.status}</td>
                      <td className="text-right">{s.count}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          <section>
            <h2 className="mb-2 text-sm font-semibold uppercase tracking-wide text-gray-500">
              Companies with text-less releases
              {companyFilter && (
                <button
                  className="ml-3 text-xs font-normal text-blue-600"
                  onClick={() => setCompanyFilter(null)}
                >
                  clear filter
                </button>
              )}
            </h2>
            <div className="max-h-80 overflow-auto rounded border">
              <table className="w-full text-sm">
                <thead className="sticky top-0 bg-white">
                  <tr className="text-left text-gray-500">
                    <th className="px-2 py-1">Company</th>
                    <th>Missing</th>
                    <th>Final</th>
                    <th>Exhausted</th>
                    <th></th>
                  </tr>
                </thead>
                <tbody>
                  {board.companies.map((c) => (
                    <tr
                      key={c.company_id}
                      className="border-t hover:bg-gray-50"
                    >
                      <td className="px-2 py-1">
                        <button
                          className="text-left hover:underline"
                          onClick={() => setCompanyFilter(c.company_id)}
                        >
                          {c.company__name}
                          {c.company__ticker_symbol
                            ? ` (${c.company__ticker_symbol})`
                            : ""}
                        </button>
                      </td>
                      <td>{c.missing}</td>
                      <td>{c.final}</td>
                      <td>{c.exhausted}</td>
                      <td className="pr-2 text-right">
                        <Button
                          size="sm"
                          variant="secondary"
                          disabled={busy !== null}
                          onClick={() =>
                            post(
                              "fetch/",
                              { company_id: c.company_id, days: 90 },
                              `c${c.company_id}`,
                            )
                          }
                        >
                          {busy === `c${c.company_id}`
                            ? "…"
                            : "Retry with browser"}
                        </Button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          <section>
            <h2 className="mb-2 text-sm font-semibold uppercase tracking-wide text-gray-500">
              Releases without text ({releases.length})
            </h2>
            <div className="max-h-[32rem] overflow-auto rounded border">
              <table className="w-full text-sm">
                <thead className="sticky top-0 bg-white">
                  <tr className="text-left text-gray-500">
                    <th className="px-2 py-1">Date</th>
                    <th>Company</th>
                    <th>Title</th>
                    <th>Outcome</th>
                    <th>Tries</th>
                    <th></th>
                  </tr>
                </thead>
                <tbody>
                  {releases.map((r) => (
                    <tr key={r.id} className="border-t hover:bg-gray-50">
                      <td className="whitespace-nowrap px-2 py-1">{r.date}</td>
                      <td className="whitespace-nowrap">{r.company}</td>
                      <td>
                        <Link
                          href={r.url}
                          target="_blank"
                          className="hover:underline"
                        >
                          {r.title}
                        </Link>
                      </td>
                      <td className="whitespace-nowrap">
                        {r.label || r.status}
                      </td>
                      <td>{r.attempts}</td>
                      <td className="pr-2 text-right">
                        <Button
                          size="sm"
                          variant="secondary"
                          disabled={busy !== null}
                          onClick={() =>
                            post("fetch/", { release_id: r.id }, `r${r.id}`)
                          }
                        >
                          {busy === `r${r.id}` ? "…" : "Fetch"}
                        </Button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        </>
      )}
    </div>
  );
}

function Tile({ label, value }: { label: string; value: number | string }) {
  return (
    <div className="rounded border bg-white p-3">
      <div className="text-xs uppercase tracking-wide text-gray-500">
        {label}
      </div>
      <div className="text-xl font-semibold">{value}</div>
    </div>
  );
}
