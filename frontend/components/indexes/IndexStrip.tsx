"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import {
  changeClass,
  fmtLevel,
  fmtPct,
  indexesAPI,
  SHORT_NAMES,
  type IndexSummary,
} from "@/lib/indexes";

/**
 * The five index levels in one row, under the metals ticker on the
 * homepage. Renders nothing until the API answers, and nothing at all when
 * no index has a value yet.
 */
export default function IndexStrip() {
  const [rows, setRows] = useState<IndexSummary[]>([]);

  useEffect(() => {
    let cancelled = false;
    indexesAPI
      .list()
      .then((data) => {
        if (!cancelled) setRows(data.indexes.filter((i) => i.latest));
      })
      .catch(() => {
        /* the strip is decoration; a failed fetch leaves the page as it was */
      });
    return () => {
      cancelled = true;
    };
  }, []);

  if (rows.length === 0) return null;

  return (
    <div className="flex items-center gap-x-5 gap-y-1 overflow-x-auto whitespace-nowrap text-xs sm:text-sm">
      <Link
        href="/indexes"
        className="font-mono text-[11px] uppercase tracking-widest text-gold-500 hover:text-gold-400"
      >
        JMI indexes
      </Link>
      {rows.map((i) => (
        <Link
          key={i.code}
          href={`/indexes/${i.code}`}
          className="inline-flex items-baseline gap-1.5 text-slate-300 hover:text-white"
          title={`${i.name}, ${i.latest!.date}`}
        >
          <span className="text-slate-400">
            {SHORT_NAMES[i.code] ?? i.name}
          </span>
          <span className="tabular-nums">{fmtLevel(i.latest!.level)}</span>
          <span className={`tabular-nums ${changeClass(i.latest!.day_change)}`}>
            {fmtPct(i.latest!.day_change, 2)}
          </span>
        </Link>
      ))}
    </div>
  );
}
