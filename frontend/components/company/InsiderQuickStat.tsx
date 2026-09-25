"use client";

/**
 * The fifth "quick stat" tile on a company profile: 90-day net insider
 * dollars for entitled users, the 30-day buy/sell count for everyone else,
 * linking to the Insiders tab. Fetches the summary-only endpoint itself.
 */

import { useEffect, useState } from "react";
import { Card, CardContent } from "@/components/ui/Card";
import { useAuth } from "@/contexts/AuthContext";
import {
  fetchInsiderJson,
  formatMoney,
  num,
  type CompanyInsiderActivity,
} from "@/lib/insiders";

export default function InsiderQuickStat({
  companyId,
  onOpen,
}: {
  companyId: string | number;
  onOpen: () => void;
}) {
  const { accessToken, isLoading: authLoading } = useAuth();
  const [data, setData] = useState<CompanyInsiderActivity | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    if (authLoading) return;
    const controller = new AbortController();
    fetchInsiderJson<CompanyInsiderActivity>(
      `/companies/${companyId}/insider-activity/?summary=1`,
      controller.signal,
    )
      .then((d) => {
        if (!controller.signal.aborted) setData(d);
      })
      .catch((err) => {
        if (err instanceof Error && err.name === "AbortError") return;
        if (!controller.signal.aborted) setFailed(true);
      });
    return () => controller.abort();
  }, [companyId, accessToken, authLoading]);

  const w90 = data?.summary.windows?.["90"] ?? null;
  const w30 = data?.summary.windows?.["30"] ?? null;
  const net = w90 ? num(w90.net_value) : null;
  const locked = Boolean(data?.is_locked);

  let main: React.ReactNode;
  let sub = "";
  if (!data && !failed) {
    main = <div className="text-2xl font-bold text-slate-500 animate-pulse">---</div>;
  } else if (failed || !data || data.total_filings === 0) {
    main = <div className="text-2xl font-bold text-slate-500">N/A</div>;
    sub = data && data.total_filings === 0 ? "No SEDI filings on TMX" : "";
  } else if (locked || net === null) {
    const b = w30?.buys.count ?? 0;
    const s = w30?.sells.count ?? 0;
    main = (
      <div className="text-2xl font-bold text-white">
        <span className="text-emerald-400">{b}</span>
        <span className="text-slate-500 mx-1">/</span>
        <span className="text-rose-400">{s}</span>
      </div>
    );
    sub = "buys / sells, 30 days";
  } else {
    main = (
      <div
        className={`text-2xl font-bold ${net > 0 ? "text-emerald-400" : net < 0 ? "text-rose-400" : "text-white"}`}
      >
        {net > 0 ? "+" : ""}
        {formatMoney(net)}
      </div>
    );
    sub = `net insider trades, 90 days · ${(w90?.buys.count ?? 0) + (w90?.sells.count ?? 0)} filing${(w90?.buys.count ?? 0) + (w90?.sells.count ?? 0) === 1 ? "" : "s"}`;
  }
  const cluster = data?.summary.cluster;
  if (cluster && data && data.total_filings > 0) {
    sub = `Cluster buy: ${cluster.insiders} insiders within ten days` + (sub ? ` · ${sub}` : "");
  }
  const conviction = data?.summary.conviction;
  if (conviction && data && data.total_filings > 0) {
    sub = `Conviction ${conviction.score}/100, ${conviction.label.toLowerCase()}` + (sub ? ` · ${sub}` : "");
  }

  return (
    <Card variant="glass-card">
      <CardContent className="py-4">
        <button
          type="button"
          onClick={onOpen}
          className="w-full text-left focus:outline-none focus-visible:ring-2 focus-visible:ring-gold-400 rounded"
          title="Open the Insiders tab"
        >
          <div className="text-sm text-slate-400 mb-1">Insiders</div>
          {main}
          {sub && <div className="text-xs text-slate-500 mt-0.5">{sub}</div>}
        </button>
      </CardContent>
    </Card>
  );
}
