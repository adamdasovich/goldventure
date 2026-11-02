"use client";

import { useEffect, useRef, useState } from "react";
import { companyAPI, type SocratesCompanyBrief } from "@/lib/api";

interface CompanyScopeProps {
  /** The search text (the part after the "@"). */
  query: string;
  onPick: (company: SocratesCompanyBrief) => void;
  onDismiss: () => void;
  /** "above" when the composer is at the bottom of its column (the default);
   *  "below" when it sits at the top, where a list opening upward lands
   *  outside the column's overflow and is clipped. */
  placement?: "above" | "below";
}

/**
 * The "@company" typeahead on the composer. Typing "@" at the start of
 * the composer opens it; picking a company scopes the conversation to it
 * (the company endpoint and a scope pill), like mentioning someone in chat.
 */
export default function CompanyScope({
  query,
  onPick,
  onDismiss,
  placement = "above",
}: CompanyScopeProps) {
  const [rows, setRows] = useState<SocratesCompanyBrief[]>([]);
  const [highlight, setHighlight] = useState(0);
  const [loading, setLoading] = useState(false);
  const seq = useRef(0);

  useEffect(() => {
    const q = query.trim();
    const mine = ++seq.current;
    const t = setTimeout(() => {
      setLoading(true);
      companyAPI
        .getAll({ search: q || undefined, page_size: 8 })
        .then((r) => {
          if (mine !== seq.current) return;
          setRows(
            (r.results ?? []).map((c) => ({
              id: c.id,
              name: c.name,
              slug: c.slug,
              ticker: c.ticker_symbol,
              exchange: c.exchange,
            })),
          );
          setHighlight(0);
        })
        .catch(() => {
          if (mine === seq.current) setRows([]);
        })
        .finally(() => {
          if (mine === seq.current) setLoading(false);
        });
    }, 220);
    return () => clearTimeout(t);
  }, [query]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "ArrowDown") {
        e.preventDefault();
        setHighlight((h) => Math.min(h + 1, Math.max(rows.length - 1, 0)));
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        setHighlight((h) => Math.max(h - 1, 0));
      } else if (e.key === "Enter" && rows[highlight]) {
        e.preventDefault();
        e.stopPropagation();
        onPick(rows[highlight]);
      } else if (e.key === "Escape") {
        onDismiss();
      }
    };
    // Capture phase so the composer's own Enter handler does not send "@abc".
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [rows, highlight, onPick, onDismiss]);

  return (
    <div
      role="listbox"
      aria-label="Scope to a company"
      className={`absolute left-0 right-0 z-20 overflow-hidden rounded-xl border border-gold-500/40 bg-slate-900 shadow-2xl shadow-black/60 ${
        placement === "below" ? "top-full mt-2" : "bottom-full mb-2"
      }`}
    >
      <div className="flex items-center justify-between border-b border-slate-700 px-3 py-2 text-[11px] uppercase tracking-widest text-slate-500">
        <span>Scope the dialogue to a company</span>
        <span>↑↓ Enter · Esc</span>
      </div>
      {loading && rows.length === 0 ? (
        <div className="px-3 py-3 text-sm text-slate-500">Searching…</div>
      ) : rows.length === 0 ? (
        <div className="px-3 py-3 text-sm text-slate-500">
          No company matches &ldquo;{query}&rdquo;.
        </div>
      ) : (
        <ul className="max-h-64 overflow-y-auto py-1">
          {rows.map((c, i) => (
            <li key={c.id}>
              <button
                type="button"
                role="option"
                aria-selected={i === highlight}
                onMouseEnter={() => setHighlight(i)}
                onClick={() => onPick(c)}
                className={`flex w-full items-center justify-between gap-3 px-3 py-2 text-left text-sm ${
                  i === highlight
                    ? "bg-gold-500/10 text-gold-200"
                    : "text-slate-200 hover:bg-slate-800"
                }`}
              >
                <span className="truncate">{c.name}</span>
                <span className="shrink-0 font-mono text-xs text-slate-500">
                  {c.ticker}
                  {c.exchange ? ` · ${String(c.exchange).toUpperCase()}` : ""}
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
