"use client";

import { Button } from "@/components/ui/Button";
import { formatBytes, type ExportHistoryRow } from "@/lib/dataExportsApi";

/**
 * The signed-in user's last 50 export requests (GET /api/exports/history/),
 * refused ones included so a limit reads as a limit rather than a missing
 * file. "Run again" loads the same filters into the form; it does not
 * download by itself, since every download counts against the day.
 */

const STATUS_TONE: Record<ExportHistoryRow["status"], string> = {
  ok: "text-emerald-400",
  throttled: "text-amber-400",
  busy: "text-amber-400",
  capped: "text-amber-400",
  blocked: "text-red-400",
  error: "text-red-400",
};

function summarize(filters: Record<string, unknown>): string {
  const parts = Object.entries(filters)
    .filter(([k, v]) => k !== "view" && v !== false && v !== "" && v !== null)
    .map(([k, v]) => {
      const text = Array.isArray(v)
        ? v.join(", ")
        : v === true
          ? "yes"
          : String(v);
      return `${k.replace(/_/g, " ")}: ${text.length > 40 ? `${text.slice(0, 40)}…` : text}`;
    });
  return parts.join(" · ") || "No filters";
}

function when(iso: string): string {
  return new Date(iso).toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

export default function ExportHistory({
  rows,
  loading,
  onRerun,
}: {
  rows: ExportHistoryRow[];
  loading: boolean;
  onRerun: (row: ExportHistoryRow) => void;
}) {
  if (loading) {
    return <p className="text-sm text-slate-400">Loading your exports…</p>;
  }
  if (!rows.length) {
    return (
      <p className="text-sm text-slate-400">
        Nothing yet. Files you download appear here.
      </p>
    );
  }
  return (
    <div className="overflow-x-auto rounded-lg border border-slate-700">
      <table className="w-full min-w-[640px] text-left text-sm">
        <thead className="bg-slate-800/80 text-xs uppercase tracking-wide text-slate-400">
          <tr>
            <th className="px-3 py-2 font-medium">When</th>
            <th className="px-3 py-2 font-medium">Export</th>
            <th className="px-3 py-2 font-medium">Filters</th>
            <th className="px-3 py-2 text-right font-medium">Rows</th>
            <th className="px-3 py-2 text-right font-medium">Size</th>
            <th className="px-3 py-2 font-medium">Result</th>
            <th className="px-3 py-2" />
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-800">
          {rows.map((r) => (
            <tr key={r.id} className="align-top">
              <td className="whitespace-nowrap px-3 py-2 text-slate-400">
                {when(r.started_at)}
              </td>
              <td className="px-3 py-2 text-slate-200">{r.title}</td>
              <td className="px-3 py-2 text-xs text-slate-400">
                {r.export_key.startsWith("tool:")
                  ? "Investor tool table"
                  : summarize(r.filters)}
              </td>
              <td className="px-3 py-2 text-right tabular-nums text-slate-300">
                {r.status === "ok" ? r.rows.toLocaleString() : ""}
              </td>
              <td className="px-3 py-2 text-right tabular-nums text-slate-300">
                {r.status === "ok" && r.bytes ? formatBytes(r.bytes) : ""}
              </td>
              <td className={`px-3 py-2 text-xs ${STATUS_TONE[r.status]}`}>
                {r.status_label}
                {r.detail && (
                  <span className="block text-slate-500">{r.detail}</span>
                )}
              </td>
              <td className="px-3 py-2 text-right">
                {!r.export_key.startsWith("tool:") && (
                  <Button variant="ghost" size="sm" onClick={() => onRerun(r)}>
                    Run again
                  </Button>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
