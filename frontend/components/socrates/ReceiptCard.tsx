"use client";

import Link from "next/link";
import { createPortal } from "react-dom";
import { ExternalLink, X } from "lucide-react";
import { useDialog } from "@/components/ui/Modal";
import { isInternalHref } from "@/lib/internalHref";
import {
  RECEIPTS_LABEL,
  refDetails,
  type ReceiptRef,
  type SocratesReceipt,
} from "@/lib/receipts";

/**
 * What one marker in an answer points at ("Show me the receipts", the
 * personality layer, 2026-12-04; backend claude_integration/receipts.py).
 *
 * Every word of a reference is the server's: the label ("From this
 * document", "From the record", "Computed"), the title, the passage and
 * where "open" goes. A passage shows the cited text set off from a little
 * of what stands before and after it.
 *
 * ReceiptCard is the content; ReceiptSheet wraps it as a dialog: a sheet
 * from the bottom of a phone's screen, a card in the middle of a wider one.
 * The full page shows the card in its Evidence panel instead when the panel
 * is in view.
 */

function Reference({ r }: { r: ReceiptRef }) {
  const details = refDetails(r);
  const open = r.open_url || r.url;
  const linkClass =
    "inline-flex min-h-11 items-center gap-1.5 text-sm font-medium text-gold-400 hover:text-gold-300";
  return (
    <div
      data-testid="receipt-ref"
      data-kind={r.kind}
      className="rounded-lg border border-slate-700/60 bg-slate-800/40 p-3"
    >
      {r.label && (
        <p className="mb-1 font-mono text-[10px] uppercase tracking-widest text-gold-500">
          {r.label}
        </p>
      )}
      {r.title && (
        <p className="text-sm font-semibold leading-snug text-slate-100">
          {r.title}
        </p>
      )}
      {details && <p className="mt-0.5 text-xs text-slate-400">{details}</p>}
      {r.kind === "passage" && r.quote && (
        <blockquote
          data-testid="receipt-passage"
          className="mt-2 whitespace-pre-line border-l-2 border-gold-500/50 pl-3 text-sm leading-relaxed"
        >
          {r.before && <span className="text-slate-500">{r.before} </span>}
          <mark className="rounded-sm bg-gold-500/15 px-0.5 text-slate-100">
            {r.quote}
          </mark>
          {r.after && <span className="text-slate-500"> {r.after}</span>}
        </blockquote>
      )}
      {open &&
        (isInternalHref(open) ? (
          <Link href={open} className={`mt-1 ${linkClass}`}>
            {r.open_label || "Open"}
          </Link>
        ) : (
          <a
            href={open}
            target="_blank"
            rel="noopener noreferrer"
            className={`mt-1 ${linkClass}`}
          >
            {r.open_label || "Open"}
            <ExternalLink className="h-3.5 w-3.5" aria-hidden="true" />
          </a>
        ))}
    </div>
  );
}

export function ReceiptCard({
  receipt,
  onClose,
  headingId,
  className = "",
}: {
  receipt: SocratesReceipt;
  onClose?: () => void;
  headingId?: string;
  className?: string;
}) {
  return (
    <div data-testid="receipt-card" className={className}>
      <div className="mb-3 flex items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="font-mono text-[10px] uppercase tracking-widest text-slate-500">
            {RECEIPTS_LABEL}
          </p>
          <h3
            id={headingId}
            className="font-display text-base font-semibold text-gold-400"
          >
            Receipt {receipt.n}
          </h3>
        </div>
        {onClose && (
          <button
            type="button"
            onClick={onClose}
            aria-label="Close the receipt"
            className="-mr-2 -mt-1 inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-lg text-slate-400 transition-colors hover:bg-slate-800/60 hover:text-white"
          >
            <X className="h-4 w-4" />
          </button>
        )}
      </div>
      <div className="space-y-2">
        {receipt.refs.map((r, i) => (
          <Reference key={`${r.kind}-${i}`} r={r} />
        ))}
      </div>
    </div>
  );
}

export function ReceiptSheet({
  receipt,
  onClose,
}: {
  receipt: SocratesReceipt;
  onClose: () => void;
}) {
  const { panelRef, onKeyDown } = useDialog({ onClose });
  /* Through a portal: the dock's card and the pop-up's overlay each carry a
     backdrop filter, which makes them the containing block of a fixed child,
     and the sheet would open inside their box. Above the pop-up (z-50). */
  if (typeof document === "undefined") return null;
  return createPortal(
    <div
      className="fixed inset-0 z-[60] flex items-end justify-center bg-black/70 sm:items-center sm:p-4"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
      onKeyDown={onKeyDown}
    >
      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="receipt-heading"
        tabIndex={-1}
        data-testid="receipt-sheet"
        className="max-h-[75dvh] w-full overflow-y-auto overscroll-contain rounded-t-2xl border border-slate-700 bg-slate-900 p-4 pb-[calc(1rem+env(safe-area-inset-bottom))] shadow-2xl outline-none sm:max-h-[calc(100dvh-2rem)] sm:max-w-lg sm:rounded-2xl sm:pb-4"
      >
        <ReceiptCard
          receipt={receipt}
          onClose={onClose}
          headingId="receipt-heading"
        />
      </div>
    </div>,
    document.body,
  );
}
