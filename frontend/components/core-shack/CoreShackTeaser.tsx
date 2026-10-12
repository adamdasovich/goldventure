"use client";

import { useEffect, useState } from "react";
import { ArrowRight, X } from "lucide-react";
import { Modal } from "@/components/ui/Modal";
import { exchangeLabel } from "@/lib/companySeo";
import { type CoreShackCard as CoreShackCardData } from "@/lib/coreShack";
import { trackCoreShack } from "@/lib/analytics";
import CoreShackCard from "./CoreShackCard";

interface CoreShackTeaserProps {
  card: CoreShackCardData;
}

/**
 * The homepage form of the Core Shack: two lines, not a panel. The paid
 * label, the company and its price, the headline, two live chips, and one
 * button that opens the full card (with the dossier) in the site's modal.
 * The full card keeps its own page at /core-shack.
 */
export default function CoreShackTeaser({ card }: CoreShackTeaserProps) {
  const [open, setOpen] = useState(false);
  const c = card.company;
  const exch = exchangeLabel(c.exchange);
  const tickerLine = c.ticker ? (exch ? `${exch}: ${c.ticker}` : c.ticker) : "";
  const chips = card.stats.slice(0, 2);

  useEffect(() => {
    trackCoreShack("impression", {
      feature_id: card.id,
      company: c.name,
      surface: "teaser",
    });
  }, [card.id, c.name]);

  const expand = () => {
    trackCoreShack("expand", { feature_id: card.id, company: c.name });
    setOpen(true);
  };

  return (
    <>
      <div
        role="region"
        aria-label="The Core Shack, paid placement"
        className="flex flex-col gap-2 rounded-xl border border-gold-500/40 bg-slate-900/70 px-4 py-3 shadow-[0_0_40px_-20px_rgba(212,161,42,0.35)] sm:flex-row sm:items-center sm:gap-4"
      >
        {/* Label + company */}
        <div className="flex min-w-0 flex-1 items-center gap-3">
          {c.logo ? (
            // eslint-disable-next-line @next/next/no-img-element
            <img
              src={c.logo}
              alt=""
              className="h-9 w-9 shrink-0 rounded-md bg-white/90 object-contain p-0.5"
              loading="lazy"
            />
          ) : (
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-md bg-linear-to-br from-gold-500 to-copper-600 font-display text-base font-bold text-black">
              {c.name.charAt(0)}
            </div>
          )}
          <div className="min-w-0">
            <div className="flex flex-wrap items-baseline gap-x-2 text-sm">
              <span className="font-mono text-[10px] font-semibold uppercase tracking-[0.18em] text-gold-400">
                Core Shack · Paid
              </span>
              <span className="truncate font-semibold text-white">
                {c.name}
              </span>
              {tickerLine && (
                <span className="font-mono text-xs text-slate-400">
                  {tickerLine}
                </span>
              )}
              {card.price.close !== null && (
                <span className="font-mono text-xs text-slate-400">
                  {card.price.currency} {card.price.close.toFixed(2)}
                  {card.price.change_percent !== null && (
                    <span
                      className={
                        card.price.change_percent >= 0
                          ? "text-emerald-400"
                          : "text-red-400"
                      }
                    >
                      {" "}
                      {card.price.change_percent >= 0 ? "▲" : "▼"}
                      {Math.abs(card.price.change_percent).toFixed(1)}%
                    </span>
                  )}
                </span>
              )}
            </div>
            <p className="truncate font-display text-[15px] italic text-gold-300">
              {card.headline}
            </p>
          </div>
        </div>

        {/* Two live chips, desktop only */}
        {chips.length > 0 && (
          <dl className="hidden shrink-0 items-center gap-2 md:flex">
            {chips.map((s) => (
              <div
                key={s.key}
                className="rounded-md border border-slate-700/60 bg-slate-800/50 px-2.5 py-1 text-right"
              >
                <dt className="font-mono text-[9px] uppercase tracking-widest text-slate-500">
                  {s.label}
                </dt>
                <dd className="text-sm font-semibold leading-tight text-slate-100">
                  {s.value}
                </dd>
              </div>
            ))}
          </dl>
        )}

        <button
          type="button"
          onClick={expand}
          className="inline-flex min-h-11 shrink-0 items-center justify-center gap-1.5 rounded-lg border border-gold-500/60 bg-gold-500/10 px-4 py-2 text-sm font-semibold text-gold-200 transition-colors hover:bg-gold-500/20"
        >
          Open the dossier
          <ArrowRight className="h-4 w-4" />
        </button>
      </div>

      {open && (
        <Modal
          onClose={() => setOpen(false)}
          size="2xl"
          labelledBy="core-shack-modal-title"
        >
          <div className="relative">
            <h2 id="core-shack-modal-title" className="sr-only">
              The Core Shack: {c.name}
            </h2>
            <button
              type="button"
              onClick={() => setOpen(false)}
              aria-label="Close"
              className="absolute -top-2 right-0 z-10 rounded-lg bg-slate-900/90 p-2 text-slate-400 hover:text-white"
            >
              <X className="h-5 w-5" />
            </button>
            <div className="pt-8">
              <CoreShackCard card={card} surface="modal" />
            </div>
          </div>
        </Modal>
      )}
    </>
  );
}
