"use client";

/**
 * The directory / card badge: 90-day open-market insider direction and net
 * dollars. Renders nothing for a company with no such trade, so quiet rows
 * stay quiet.
 */

import { formatMoney, num, type InsiderActivitySummary } from "@/lib/insiders";

export default function InsiderActivityBadge({
  activity,
  compact = false,
}: {
  activity: InsiderActivitySummary | null | undefined;
  compact?: boolean;
}) {
  if (!activity || !activity.direction) return null;
  const net = num(activity.net_value) ?? 0;
  const buying = activity.direction === "buying";
  const selling = activity.direction === "selling";
  const tone = buying
    ? "bg-emerald-500/15 text-emerald-300 border-emerald-500/30"
    : selling
      ? "bg-rose-500/15 text-rose-300 border-rose-500/30"
      : "bg-slate-700/40 text-slate-300 border-slate-600/40";
  const arrow = buying ? "▲" : selling ? "▼" : "◆";
  // All of the dollars were in another currency: show the direction, not C$0.
  const foreignOnly = net === 0 && (activity.foreign_count ?? 0) > 0;
  const title = `${activity.buy_count} insider buy${activity.buy_count === 1 ? "" : "s"}, ${activity.sell_count} sell${activity.sell_count === 1 ? "" : "s"} on the open market in the last ${activity.days} days · ${foreignOnly ? "priced in another currency" : `net ${formatMoney(net)}`}${activity.conviction_score != null ? ` · conviction ${activity.conviction_score}/100` : ""}`;
  return (
    <span
      className={`inline-flex items-center gap-1 rounded-md border px-1.5 py-0.5 text-xs font-medium whitespace-nowrap ${tone}`}
      title={title}
    >
      <span aria-hidden="true">{arrow}</span>
      {compact || foreignOnly ? "Insiders" : `Insiders ${formatMoney(Math.abs(net))}`}
    </span>
  );
}
