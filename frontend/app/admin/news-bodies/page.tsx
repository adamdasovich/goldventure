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
  /* The paste box: a release no fetch can reach (a Q4-hosted site that
     refuses the server, a feed's paraphrased headline the site does not
     carry). The admin reads it in a browser and pastes the text here; the
     URL can be corrected at the same time. */
  const [pasteFor, setPasteFor] = useState<ReleaseRow | null>(null);
  const [pasteText, setPasteText] = useState("");
  const [pasteUrl, setPasteUrl] = useState("");

  const apiBase = process.env.NEXT_PUBLIC_API_URL;
  // Changing the window shows the spinner and clears the old error in the
  // same render; the effect below only starts the request (the page starts
  // in the loading state).
  const [fetchedDays, setFetchedDays] = useState(days);
  if (fetchedDays !== days) {
    setFetchedDays(days);
    setLoading(true);
    setError(null);
  }

  // The request itself: state is set only in its handlers. load() below
  // adds the spinner for the refresh button and the actions.
  const fetchBoard = useCallback(
    () =>
      fetch(`${apiBase}/admin/news-bodies/?days=${days}`, {
        headers: authHeader(),
        cache: "no-store",
      })
        .then(async (res) => {
          if (!res.ok) throw new Error(`HTTP ${res.status}`);
          setBoard(await res.json());
        })
        .catch((err) => {
          setError(err instanceof Error ? err.message : "Failed to load");
        })
        .finally(() => setLoading(false)),
    [apiBase, days],
  );

  const load = () => {
    setLoading(true);
    setError(null);
    return fetchBoard();
  };

  useEffect(() => {
    fetchBoard();
  }, [fetchBoard]);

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
          : data.stored
            ? `Stored ${data.chars.toLocaleString("en-US")} characters for release ${data.release_id}, chunked and embedded.`
            : `Sweep started for ${data.days} days.`,
      );
      if (data.stored) {
        setPasteFor(null);
        setPasteText("");
        setPasteUrl("");
        load();
      }
    } catch (err) {
      setNotice(err instanceof Error ? err.message : "Request failed");
    } finally {
      setBusy(null);
    }
  };

  if (!user?.is_superuser) {
    return (
      <p className="p-6 text-sm text-slate-400">Superuser access required.</p>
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
          <p className="text-sm text-slate-400">
            Releases are stored with a title and a link; the body is fetched the
            moment the row exists, with a browser for pages a plain request
            cannot read. This board shows what is still missing and why.
          </p>
        </div>
        <div className="flex items-center gap-2">
          <select
            className="rounded-lg border border-slate-600 bg-slate-900 px-2 py-1 text-sm text-slate-100 focus:border-gold-500 focus:outline-none"
            value={days}
            onChange={(e) => setDays(Number(e.target.value))}
          >
            {[7, 30, 90, 365].map((d) => (
              <option key={d} value={d}>
                last {d} days
              </option>
            ))}
          </select>
          <Button
            size="sm"
            variant="secondary"
            onClick={load}
            disabled={loading}
          >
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

      {error && <p className="text-sm text-red-400">{error}</p>}
      {notice && <p className="text-sm text-amber-400">{notice}</p>}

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
              <h2 className="mb-2 text-sm font-semibold uppercase tracking-wide text-slate-400">
                Coverage by age
              </h2>
              <table className="w-full text-sm">
                <thead>
                  <tr className="text-left text-slate-400">
                    <th className="py-1">Age</th>
                    <th>Releases</th>
                    <th>Text</th>
                    <th>Summary</th>
                    <th>Vectors</th>
                  </tr>
                </thead>
                <tbody>
                  {board.coverage.map((c) => (
                    <tr key={c.bucket} className="border-t border-slate-700/60">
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
              <h2 className="mb-2 text-sm font-semibold uppercase tracking-wide text-slate-400">
                Outcomes in the window
              </h2>
              <table className="w-full text-sm">
                <tbody>
                  {board.by_status.map((s) => (
                    <tr key={s.status} className="border-t border-slate-700/60">
                      <td className="py-1">{s.label || s.status}</td>
                      <td className="text-right">{s.count}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          <section>
            <h2 className="mb-2 text-sm font-semibold uppercase tracking-wide text-slate-400">
              Companies with text-less releases
              {companyFilter && (
                <button
                  className="ml-3 text-xs font-normal text-gold-400"
                  onClick={() => setCompanyFilter(null)}
                >
                  clear filter
                </button>
              )}
            </h2>
            <div className="max-h-80 overflow-auto rounded-lg border border-slate-700/60">
              <table className="w-full text-sm">
                <thead className="sticky top-0 bg-slate-800">
                  <tr className="text-left text-slate-400">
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
                      className="border-t border-slate-700/60 hover:bg-slate-700/40"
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
            <h2 className="mb-2 text-sm font-semibold uppercase tracking-wide text-slate-400">
              Releases without text ({releases.length})
            </h2>
            <div className="max-h-[32rem] overflow-auto rounded-lg border border-slate-700/60">
              <table className="w-full text-sm">
                <thead className="sticky top-0 bg-slate-800">
                  <tr className="text-left text-slate-400">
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
                    <tr
                      key={r.id}
                      className="border-t border-slate-700/60 hover:bg-slate-700/40"
                    >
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
                      <td className="whitespace-nowrap pr-2 text-right">
                        <Button
                          size="sm"
                          variant="secondary"
                          disabled={busy !== null}
                          onClick={() =>
                            post("fetch/", { release_id: r.id }, `r${r.id}`)
                          }
                        >
                          {busy === `r${r.id}` ? "…" : "Fetch"}
                        </Button>{" "}
                        <Button
                          size="sm"
                          variant="secondary"
                          disabled={busy !== null}
                          onClick={() => {
                            setPasteFor(r);
                            setPasteText("");
                            setPasteUrl(r.url);
                          }}
                        >
                          Paste
                        </Button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          {pasteFor && (
            <section className="rounded-lg border border-slate-700/60 bg-slate-800/60 p-4">
              <h2 className="mb-1 text-sm font-semibold uppercase tracking-wide text-slate-400">
                Paste the body of a release
              </h2>
              <p className="mb-3 text-sm text-slate-300">
                {pasteFor.company} · {pasteFor.date} ·{" "}
                <span className="font-medium">{pasteFor.title}</span>
                <br />
                For a page the server cannot read: open it in your browser, copy
                the release text, paste it here. It is stored, chunked and
                embedded like a fetched body. Correct the URL if the stored one
                is wrong.
              </p>
              <label className="mb-2 block text-xs text-slate-400">
                URL
                <input
                  type="url"
                  value={pasteUrl}
                  onChange={(e) => setPasteUrl(e.target.value)}
                  className="mt-1 w-full rounded-lg border border-slate-600 bg-slate-900 px-2 py-1 text-sm text-slate-100 focus:border-gold-500 focus:outline-none"
                />
              </label>
              <textarea
                value={pasteText}
                onChange={(e) => setPasteText(e.target.value)}
                rows={12}
                placeholder="The release text, at least 200 characters"
                className="w-full rounded-lg border border-slate-600 bg-slate-900 px-2 py-1 font-mono text-xs text-slate-100 focus:border-gold-500 focus:outline-none"
              />
              <div className="mt-2 flex items-center gap-2">
                <Button
                  size="sm"
                  disabled={busy !== null || pasteText.trim().length < 200}
                  onClick={() =>
                    post(
                      "paste/",
                      {
                        release_id: pasteFor.id,
                        text: pasteText,
                        url: pasteUrl.trim() || undefined,
                      },
                      `p${pasteFor.id}`,
                    )
                  }
                >
                  {busy === `p${pasteFor.id}` ? "Storing…" : "Store this body"}
                </Button>
                <Button
                  size="sm"
                  variant="secondary"
                  onClick={() => setPasteFor(null)}
                >
                  Cancel
                </Button>
                <span className="text-xs text-slate-400">
                  {pasteText.trim().length.toLocaleString("en-US")} characters
                </span>
              </div>
            </section>
          )}
        </>
      )}
    </div>
  );
}

function Tile({ label, value }: { label: string; value: number | string }) {
  return (
    <div className="rounded-lg border border-slate-700/60 bg-slate-800/60 p-3">
      <div className="text-xs uppercase tracking-wide text-slate-400">
        {label}
      </div>
      <div className="text-xl font-semibold">{value}</div>
    </div>
  );
}
