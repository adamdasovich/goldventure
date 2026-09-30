"use client";

/**
 * The Insiders entry in a company header's stat strip: 90-day net insider
 * dollars for entitled users, the 30-day buy/sell count for everyone else,
 * linking to the Insiders tab. Fetches the summary-only endpoint itself.
 */

import { useEffect, useState } from "react";
import HeaderStat from "@/components/company/HeaderStat";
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

  const loading = !data && !failed;
  let label = "Insiders";
  let value: React.ReactNode = null;
  let tone = "text-white";
  let sub = "";
  if (failed || !data || data.total_filings === 0) {
    sub = data && data.total_filings === 0 ? "No SEDI filings on TMX" : "";
  } else if (locked || net === null) {
    const b = w30?.buys.count ?? 0;
    const s = w30?.sells.count ?? 0;
    label = "Insiders (30d)";
    value = (
      <>
        <span className="text-emerald-400">{b}</span>
        <span className="text-slate-500 mx-1">/</span>
        <span className="text-rose-400">{s}</span>
      </>
    );
    sub = "buys / sells";
  } else {
    label = "Insiders (90d)";
    tone =
      net > 0 ? "text-emerald-400" : net < 0 ? "text-rose-400" : "text-white";
    value = `${net > 0 ? "+" : ""}${formatMoney(net)}`;
    const filings = (w90?.buys.count ?? 0) + (w90?.sells.count ?? 0);
    sub = `net, ${filings} filing${filings === 1 ? "" : "s"}`;
  }
  const cluster = data?.summary.cluster;
  if (cluster && data && data.total_filings > 0) {
    sub =
      `Cluster buy: ${cluster.insiders} insiders in ten days` +
      (sub ? ` · ${sub}` : "");
  }
  const conviction = data?.summary.conviction;
  if (conviction && data && data.total_filings > 0) {
    sub =
      `Conviction ${conviction.score}/100, ${conviction.label.toLowerCase()}` +
      (sub ? ` · ${sub}` : "");
  }

  return (
    <HeaderStat
      label={label}
      value={value}
      sub={sub ? `${sub} →` : "Open the Insiders tab →"}
      tone={tone}
      loading={loading}
      onClick={onOpen}
      title="Open the Insiders tab"
    />
  );
}
