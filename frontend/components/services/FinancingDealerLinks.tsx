"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { DIRECTORY_PUBLIC, directoryAPI } from "@/lib/serviceDirectory";

/**
 * Under a round's "Lead Agent" text: the dealers it names that have a
 * directory profile, each linked (backend financings/<id>/dealers/).
 * Renders nothing when none is matched.
 */
export default function FinancingDealerLinks({
  financingId,
}: {
  financingId: number;
}) {
  const [rows, setRows] = useState<
    { id: number; name: string; path: string; role: string }[]
  >([]);

  useEffect(() => {
    if (!DIRECTORY_PUBLIC) return;
    let cancelled = false;
    directoryAPI
      .financingDealers(financingId)
      .then((r) => {
        if (!cancelled) setRows(r.results);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [financingId]);

  if (rows.length === 0) return null;
  return (
    <p className="mt-1 text-xs text-slate-400">
      In the directory:{" "}
      {rows.map((r, i) => (
        <span key={r.id}>
          {i > 0 && ", "}
          <Link href={r.path} className="text-gold-300 hover:underline">
            {r.name}
          </Link>{" "}
          <span className="text-slate-500">({r.role.toLowerCase()})</span>
        </span>
      ))}
    </p>
  );
}
