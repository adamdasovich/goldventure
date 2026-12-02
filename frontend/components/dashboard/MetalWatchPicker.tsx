"use client";

import { useState } from "react";
import Link from "next/link";
import { Check } from "lucide-react";
import { companyHref } from "@/lib/companyUrl";
import WatchButton from "@/components/WatchButton";
import { Button } from "@/components/ui/Button";
import ChipGroup, { type ChipClasses } from "@/components/ui/ChipGroup";
import { useWatchMany, useWatchedIds } from "@/hooks/useWatch";
import { dashboardExtrasAPI, type SuggestedCompany } from "@/lib/accountApi";

/** Project.COMMODITY_TYPES keys the suggestions endpoint accepts. */
export const METALS: { key: string; label: string }[] = [
  { key: "gold", label: "Gold" },
  { key: "silver", label: "Silver" },
  { key: "copper", label: "Copper" },
  { key: "lithium", label: "Lithium" },
  { key: "uranium", label: "Uranium" },
  { key: "nickel", label: "Nickel" },
  { key: "rare_earths", label: "Rare earths" },
];

/* Larger than the shared chip, with the Button's 44px floor up to `lg`. */
const METAL_CHIP: ChipClasses = {
  base: "min-h-11 lg:min-h-9 rounded-full border px-4 text-sm transition-colors",
  on: "border-gold-500 bg-gold-500/15 text-gold-300",
  off: "border-slate-600 text-slate-300 hover:border-gold-500/50 hover:text-gold-300",
};

interface Props {
  /** For the `watch_*` events (start_here, first_offer_nudge). */
  surface: string;
  /** A metal was picked (not unpicked). */
  onMetalPicked?: (key: string) => void;
  /** A star or "Watch all" here changed the watchlist; `companies` are the
   *  ones touched. Start here re-reads the briefing after it. */
  onWatchChange?: (
    companies: { id: number; name: string }[],
    added: boolean,
  ) => void;
  className?: string;
}

/**
 * Pick metals, then watch the largest listed names for each: Start here's
 * step 2, shared since 2026-12-02 with the watchlist step that follows the
 * first-question offer (components/socrates/WatchlistNudge.tsx), because
 * most new accounts never open the dashboard. Each metal's list has its own
 * "Watch all": 31 of the 35 accounts opened Nov 3-26 watched nothing, and a
 * star a company was the only way to add one.
 */
export default function MetalWatchPicker({
  surface,
  onMetalPicked,
  onWatchChange,
  className = "",
}: Props) {
  const watchedIds = useWatchedIds();
  const many = useWatchMany(surface);
  const [metals, setMetals] = useState<string[]>([]);
  const [suggestions, setSuggestions] = useState<
    Record<string, SuggestedCompany[] | "loading" | "error">
  >({});

  const toggleMetal = (key: string) => {
    const on = metals.includes(key);
    setMetals((m) => (on ? m.filter((k) => k !== key) : [...m, key]));
    if (on) return;
    onMetalPicked?.(key);
    if (suggestions[key] && suggestions[key] !== "error") return;
    setSuggestions((s) => ({ ...s, [key]: "loading" }));
    dashboardExtrasAPI
      .suggestions(key)
      .then((res) => setSuggestions((s) => ({ ...s, [key]: res.companies })))
      .catch(() => setSuggestions((s) => ({ ...s, [key]: "error" })));
  };

  return (
    <div className={className}>
      <ChipGroup
        className="flex flex-wrap gap-2"
        role="group"
        aria-label="Metals"
        classes={METAL_CHIP}
        options={METALS}
        value={metals}
        onSelect={toggleMetal}
      />

      {metals.map((key) => {
        const label = METALS.find((m) => m.key === key)?.label ?? key;
        const rows = suggestions[key];
        const loadedRows = Array.isArray(rows) ? rows : [];
        const unwatched = loadedRows.filter((c) => !watchedIds.has(c.id));
        return (
          <div key={key} className="mt-4">
            <div className="flex min-h-11 flex-wrap items-center justify-between gap-2 lg:min-h-9">
              <p className="text-xs uppercase tracking-widest text-gold-400/80">
                {label}
              </p>
              {loadedRows.length > 1 &&
                (unwatched.length === 0 ? (
                  <span className="inline-flex items-center gap-1.5 text-xs text-gold-300">
                    <Check className="h-3.5 w-3.5" aria-hidden="true" />
                    All {loadedRows.length} watched
                  </span>
                ) : (
                  <Button
                    variant="secondary"
                    size="sm"
                    disabled={many.busy}
                    onClick={async () => {
                      const picked = unwatched.map((c) => ({
                        id: c.id,
                        name: c.name,
                      }));
                      const added = await many.watchAll(picked);
                      if (added > 0) onWatchChange?.(picked, true);
                    }}
                    data-testid={`watch-all-${key}`}
                  >
                    Watch all {unwatched.length}
                  </Button>
                ))}
            </div>
            {rows === "loading" || rows === undefined ? (
              <p className="mt-2 text-sm text-slate-500">Loading…</p>
            ) : rows === "error" ? (
              <p className="mt-2 text-sm text-slate-500">
                Couldn&apos;t load suggestions. Pick the metal again to retry.
              </p>
            ) : rows.length === 0 ? (
              <p className="mt-2 text-sm text-slate-500">
                No listed companies for this metal yet.
              </p>
            ) : (
              <ul className="mt-2 grid grid-cols-1 gap-x-4 sm:grid-cols-2">
                {rows.map((c) => (
                  <li
                    key={c.id}
                    className="flex min-w-0 items-center gap-1 border-b border-slate-800/80"
                  >
                    <span
                      onClickCapture={() => {
                        // Capture phase: the star stops propagation.
                        onWatchChange?.(
                          [{ id: c.id, name: c.name }],
                          !watchedIds.has(c.id),
                        );
                      }}
                    >
                      <WatchButton
                        companyId={c.id}
                        companyName={c.name}
                        surface={surface}
                        variant="star"
                        className="min-h-11 min-w-11 lg:min-h-9 lg:min-w-9"
                      />
                    </span>
                    <Link
                      href={companyHref(c)}
                      className="flex min-h-11 min-w-0 flex-1 items-center gap-2 text-sm text-slate-200 hover:text-gold-400"
                    >
                      <span className="truncate">{c.name}</span>
                      {c.ticker && c.ticker !== c.name && (
                        <span className="shrink-0 text-xs text-slate-500">
                          {c.ticker}
                        </span>
                      )}
                    </Link>
                  </li>
                ))}
              </ul>
            )}
          </div>
        );
      })}
    </div>
  );
}
