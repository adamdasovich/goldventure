"use client";

import { Fragment, useCallback, useEffect, useState } from "react";

import { Button } from "@/components/ui/Button";
import { formatBytes } from "@/lib/dataExportsApi";
import {
  exportsAdminAPI,
  type LogPage,
  type LogQuery,
  type LogRow,
} from "@/lib/dataExportsAdminApi";

/**
 * The export log, searchable (GET /api/admin/exports/logs/): by person,
 * export, result, IP, Toronto date range and filtered / unfiltered. A row
 * opens to show its filters, user agent and finish time. `userId` comes in
 * from the page (a user row's "Logs", or ?user= from an alert email).
 */

const STATUSES: { value: LogRow["status"]; label: string }[] = [
  { value: "ok", label: "Served" },
  { value: "throttled", label: "Too many a minute" },
  { value: "busy", label: "Another running" },
  { value: "capped", label: "Maximum" },
  { value: "blocked", label: "Suspended" },
  { value: "error", label: "Failed" },
];

const TONE: Record<LogRow["status"], string> = {
  ok: "text-emerald-400",
  throttled: "text-amber-400",
  busy: "text-amber-400",
  capped: "text-amber-400",
  blocked: "text-red-400",
  error: "text-red-400",
};

const INPUT =
  "w-full rounded-md border border-slate-600 bg-slate-800 px-3 py-2 text-base text-slate-100 sm:text-sm";

export function formatMs(ms: number | null | undefined): string {
  if (ms === null || ms === undefined) return "–";
  return ms >= 1000 ? `${(ms / 1000).toFixed(1)} s` : `${ms} ms`;
}

export function formatWhen(iso: string): string {
  return new Date(iso).toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
    second: "2-digit",
  });
}

export default function LogSearch({
  catalog,
  userId,
  onClearUser,
  onSuspend,
  refreshKey,
}: {
  catalog: { key: string; title: string }[];
  userId: number | null;
  onClearUser: () => void;
  onSuspend: (user: { id: number; email: string }) => void;
  refreshKey: number;
}) {
  const [draft, setDraft] = useState<LogQuery>({});
  const [applied, setApplied] = useState<LogQuery>({});
  const [statuses, setStatuses] = useState<string[]>([]);
  const [page, setPage] = useState(1);
  const [data, setData] = useState<LogPage | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState<number | null>(null);

  // A new user filter from the page restarts at page one with the spinner,
  // in the same render (the effect below only starts the request).
  const [seenUser, setSeenUser] = useState(userId);
  if (seenUser !== userId) {
    setSeenUser(userId);
    setPage(1);
    setLoading(true);
  }

  const fetchPage = useCallback(
    () =>
      exportsAdminAPI
        .logs({
          ...applied,
          status: statuses.join(","),
          user: userId ? String(userId) : undefined,
          page,
        })
        .then((d) => {
          setData(d);
          setError(null);
        })
        .catch((e) =>
          setError(e instanceof Error ? e.message : "Failed to load"),
        )
        .finally(() => setLoading(false)),
    [applied, statuses, userId, page],
  );

  useEffect(() => {
    fetchPage();
  }, [fetchPage, refreshKey]);

  const search = (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setPage(1);
    setApplied({ ...draft });
  };

  const toggleStatus = (s: string) => {
    setLoading(true);
    setPage(1);
    setStatuses((prev) =>
      prev.includes(s) ? prev.filter((x) => x !== s) : [...prev, s],
    );
  };

  const go = (p: number) => {
    setLoading(true);
    setPage(p);
  };

  return (
    <div className="space-y-4">
      <form onSubmit={search} className="grid gap-3 md:grid-cols-4">
        <input
          className={INPUT}
          placeholder="Email or name"
          aria-label="Email or name"
          value={draft.q ?? ""}
          onChange={(e) => setDraft({ ...draft, q: e.target.value })}
        />
        <select
          className={INPUT}
          aria-label="Export"
          value={draft.export ?? ""}
          onChange={(e) => setDraft({ ...draft, export: e.target.value })}
        >
          <option value="">Every export</option>
          {catalog.map((c) => (
            <option key={c.key} value={c.key}>
              {c.title}
            </option>
          ))}
          <option value="tool">Investor tool tables</option>
        </select>
        <input
          className={INPUT}
          placeholder="IP address"
          aria-label="IP address"
          value={draft.ip ?? ""}
          onChange={(e) => setDraft({ ...draft, ip: e.target.value })}
        />
        <select
          className={INPUT}
          aria-label="Filtered or not"
          value={draft.filtered ?? ""}
          onChange={(e) => setDraft({ ...draft, filtered: e.target.value })}
        >
          <option value="">Filtered or not</option>
          <option value="0">Unfiltered only</option>
          <option value="1">Filtered only</option>
        </select>
        <label className="text-xs text-slate-400">
          From
          <input
            type="date"
            className={`${INPUT} mt-1`}
            value={draft.since ?? ""}
            onChange={(e) => setDraft({ ...draft, since: e.target.value })}
          />
        </label>
        <label className="text-xs text-slate-400">
          To
          <input
            type="date"
            className={`${INPUT} mt-1`}
            value={draft.until ?? ""}
            onChange={(e) => setDraft({ ...draft, until: e.target.value })}
          />
        </label>
        <div className="flex items-end gap-2 md:col-span-2">
          <Button type="submit" size="sm">
            Search
          </Button>
          <Button
            type="button"
            variant="ghost"
            size="sm"
            onClick={() => {
              setDraft({});
              setLoading(true);
              setPage(1);
              setApplied({});
              setStatuses([]);
            }}
          >
            Clear
          </Button>
        </div>
      </form>

      <div className="flex flex-wrap items-center gap-2">
        {STATUSES.map((s) => {
          const on = statuses.includes(s.value);
          return (
            <button
              key={s.value}
              type="button"
              aria-pressed={on}
              onClick={() => toggleStatus(s.value)}
              className={`min-h-[44px] rounded-full border px-3 text-xs sm:min-h-[30px] ${
                on
                  ? "border-gold-500 bg-gold-500/15 text-gold-300"
                  : "border-slate-600 text-slate-400 hover:border-slate-400"
              }`}
            >
              {s.label}
            </button>
          );
        })}
        {userId && (
          <button
            type="button"
            onClick={onClearUser}
            className="min-h-[44px] rounded-full border border-gold-500 px-3 text-xs text-gold-300 sm:min-h-[30px]"
          >
            User #{userId} ✕
          </button>
        )}
      </div>

      {error && <p className="text-sm text-red-400">{error}</p>}
      {loading && !data && (
        <p className="text-sm text-slate-400">Loading the log…</p>
      )}

      {data && (
        <>
          <p className="text-xs text-slate-500">
            {data.count.toLocaleString()} row{data.count === 1 ? "" : "s"}
            {loading ? " · updating…" : ""}
          </p>
          <div className="overflow-x-auto rounded-lg border border-slate-700">
            <table className="w-full min-w-[860px] text-left text-sm">
              <thead className="bg-slate-800/80 text-xs uppercase tracking-wide text-slate-400">
                <tr>
                  <th className="px-3 py-2 font-medium">When</th>
                  <th className="px-3 py-2 font-medium">User</th>
                  <th className="px-3 py-2 font-medium">Export</th>
                  <th className="px-3 py-2 font-medium">Result</th>
                  <th className="px-3 py-2 text-right font-medium">Rows</th>
                  <th className="px-3 py-2 text-right font-medium">Size</th>
                  <th className="px-3 py-2 text-right font-medium">Time</th>
                  <th className="px-3 py-2 font-medium">IP</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800">
                {data.results.map((r) => (
                  <Fragment key={r.id}>
                    <tr
                      className="cursor-pointer hover:bg-slate-800/40"
                      onClick={() => setOpen(open === r.id ? null : r.id)}
                    >
                      <td className="whitespace-nowrap px-3 py-2 text-slate-400">
                        {formatWhen(r.started_at)}
                      </td>
                      <td className="px-3 py-2 text-slate-200">
                        {r.user.email}
                      </td>
                      <td className="px-3 py-2 text-slate-300">
                        {r.title}
                        {r.filtered && (
                          <span className="ml-1 text-xs text-slate-500">
                            filtered
                          </span>
                        )}
                        {r.full_text && (
                          <span className="ml-1 text-xs text-slate-500">
                            full text
                          </span>
                        )}
                      </td>
                      <td className={`px-3 py-2 text-xs ${TONE[r.status]}`}>
                        {r.status_label}
                        {r.status === "ok" && !r.finished_at && " (running)"}
                      </td>
                      <td className="px-3 py-2 text-right tabular-nums text-slate-300">
                        {r.status === "ok" ? r.rows.toLocaleString() : ""}
                      </td>
                      <td className="px-3 py-2 text-right tabular-nums text-slate-300">
                        {r.bytes ? formatBytes(r.bytes) : ""}
                      </td>
                      <td className="px-3 py-2 text-right tabular-nums text-slate-400">
                        {r.status === "ok" && !r.export_key.startsWith("tool:")
                          ? formatMs(r.duration_ms)
                          : ""}
                      </td>
                      <td className="px-3 py-2 font-mono text-xs text-slate-400">
                        {r.ip ?? ""}
                      </td>
                    </tr>
                    {open === r.id && (
                      <tr className="bg-slate-800/30">
                        <td
                          colSpan={8}
                          className="px-3 py-3 text-xs text-slate-400"
                        >
                          <div className="grid gap-2 md:grid-cols-2">
                            <div>
                              <span className="text-slate-500">Filters: </span>
                              <code className="break-all text-slate-300">
                                {JSON.stringify(r.filters)}
                              </code>
                            </div>
                            <div>
                              <span className="text-slate-500">
                                User agent:{" "}
                              </span>
                              {r.user_agent || "–"}
                            </div>
                            {r.detail && (
                              <div>
                                <span className="text-slate-500">Detail: </span>
                                {r.detail}
                              </div>
                            )}
                            <div>
                              <span className="text-slate-500">Finished: </span>
                              {r.finished_at
                                ? formatWhen(r.finished_at)
                                : "not yet"}
                            </div>
                          </div>
                          {!r.user.is_staff && (
                            <div className="mt-3">
                              <Button
                                size="sm"
                                variant="secondary"
                                onClick={() =>
                                  onSuspend({
                                    id: r.user.id,
                                    email: r.user.email,
                                  })
                                }
                              >
                                Suspend this user
                              </Button>
                            </div>
                          )}
                        </td>
                      </tr>
                    )}
                  </Fragment>
                ))}
                {!data.results.length && (
                  <tr>
                    <td
                      colSpan={8}
                      className="px-3 py-6 text-center text-slate-500"
                    >
                      Nothing matches.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
          {data.pages > 1 && (
            <div className="flex items-center gap-3 text-sm text-slate-400">
              <Button
                variant="ghost"
                size="sm"
                disabled={data.page <= 1}
                onClick={() => go(data.page - 1)}
              >
                Previous
              </Button>
              Page {data.page} of {data.pages}
              <Button
                variant="ghost"
                size="sm"
                disabled={data.page >= data.pages}
                onClick={() => go(data.page + 1)}
              >
                Next
              </Button>
            </div>
          )}
        </>
      )}
    </div>
  );
}
