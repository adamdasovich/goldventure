"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { metalsAPI } from "@/lib/api";
import { fmtLevel, indexesAPI } from "@/lib/indexes";

interface TickerItem {
  key: string;
  kind: "index" | "metal";
  /** "JMI Gold" / "Gold" */
  label: string;
  /** "771.58" for an index level, "$4,120/oz" for a metal */
  value: string;
  change: number | null;
  href: string;
  title: string;
}

/**
 * The homepage banner: the five JMI index levels and every metal spot
 * price in one scrolling strip, on the same CSS track as the old stock
 * ticker. An index and a metal that share a name (JMI Gold, gold) are told
 * apart by a tag on the chip ("INDEX" in gold, "SPOT" in grey), by the
 * value's form (a level with no currency sign against a price with its
 * unit) and by the link target.
 */
export default function IndexTicker() {
  const [items, setItems] = useState<TickerItem[]>([]);

  const load = useCallback(async (): Promise<TickerItem[]> => {
    const [indexes, metals] = await Promise.allSettled([
      indexesAPI.list(),
      metalsAPI.getPrices(),
    ]);
    const out: TickerItem[] = [];
    if (indexes.status === "fulfilled") {
      for (const i of indexes.value.indexes) {
        if (!i.latest) continue;
        out.push({
          key: `index-${i.code}`,
          kind: "index",
          label: i.name.replace(/ Junior Mining Index$/, ""),
          value: fmtLevel(i.latest.level),
          change:
            i.latest.day_change === null ? null : i.latest.day_change * 100,
          href: `/indexes/${i.code}`,
          title: `${i.name}, ${i.latest.date}: level ${fmtLevel(i.latest.level)}, ${i.latest.members} members`,
        });
      }
    }
    if (metals.status === "fulfilled") {
      for (const m of metals.value.metals) {
        if (m.price === null || m.price === undefined || m.error) continue;
        const price =
          m.price >= 100
            ? `$${m.price.toLocaleString("en-US", { maximumFractionDigits: 0 })}`
            : `$${m.price.toFixed(2)}`;
        out.push({
          key: `metal-${m.symbol}`,
          kind: "metal",
          label: m.metal,
          value: `${price}/${m.unit}`,
          change: m.change_percent,
          href: "/metals",
          title: `${m.metal} spot, ${m.currency} per ${m.unit}`,
        });
      }
    }
    return out;
  }, []);

  useEffect(() => {
    let cancelled = false;
    const refresh = () =>
      load()
        .then((out) => {
          if (!cancelled && out.length > 0) setItems(out);
        })
        .catch(() => {
          /* the strip keeps what it has */
        });
    refresh();
    const interval = setInterval(refresh, 300000);
    return () => {
      cancelled = true;
      clearInterval(interval);
    };
  }, [load]);

  if (items.length === 0) return null;

  // Duplicated so the loop is seamless, as the old ticker did.
  const content = [...items, ...items];

  return (
    <div
      className="ticker-wrap overflow-hidden"
      aria-label="Indexes and metal prices"
    >
      <div className="ticker-track flex items-center gap-8">
        {content.map((item, i) => (
          <Link
            key={`${item.key}-${i}`}
            href={item.href}
            title={item.title}
            className="group inline-flex min-h-11 shrink-0 items-center md:min-h-0"
          >
            <span className="flex shrink-0 items-center gap-2">
              <span
                className={`rounded px-1 py-px font-mono text-[9px] uppercase tracking-widest ${
                  item.kind === "index"
                    ? "bg-gold-500/15 text-gold-400"
                    : "bg-slate-700/60 text-slate-400"
                }`}
              >
                {item.kind === "index" ? "Index" : "Spot"}
              </span>
              <span
                className={`text-xs font-semibold transition-colors group-hover:text-gold-300 ${
                  item.kind === "index" ? "text-gold-400" : "text-slate-300"
                }`}
              >
                {item.label}
              </span>
              <span className="text-sm font-bold tabular-nums text-slate-200">
                {item.value}
              </span>
              {item.change !== null && (
                <span
                  className={`flex items-center gap-0.5 text-xs font-medium ${
                    item.change >= 0 ? "text-emerald-400" : "text-red-400"
                  }`}
                  title="Change since the previous close"
                >
                  {item.change >= 0 ? "▲" : "▼"}
                  {Math.abs(item.change).toFixed(2)}%
                  <span className="ml-0.5 text-[10px] text-slate-500">1d</span>
                </span>
              )}
              <span className="ml-2 text-slate-700">&middot;</span>
            </span>
          </Link>
        ))}
      </div>
    </div>
  );
}
