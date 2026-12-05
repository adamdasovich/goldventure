"use client";

import { useState } from "react";
import { createPortal } from "react-dom";
import { X } from "lucide-react";
import { useDialog } from "@/components/ui/Modal";
import { trackTermsMark } from "@/lib/analytics";
import type { TermsMark as TermsMarkData } from "@/lib/termsMark";

/**
 * The Unimpressed mark on one financing's terms (the personality layer doc,
 * section 1; backend core/terms_mark.py). The mascot's face in grey line art,
 * one eyebrow raised, 16 px, on a neutral chip: never red, which reads as an
 * alarm and a verdict. Hover shows the doc's tooltip (the label, the facts
 * that fired, the release); a tap opens the same facts with their figures,
 * the release and the published method. It sits on a round, never beside a
 * company's name. Every word is the server's.
 */

export function UnimpressedFace({ className = "" }: { className?: string }) {
  return (
    <svg
      viewBox="0 0 24 24"
      width={16}
      height={16}
      fill="none"
      stroke="currentColor"
      strokeWidth={1.5}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      className={className}
    >
      {/* Bald dome to the cheeks, then the beard to the chin. */}
      <path d="M6.5 12.5C6.5 7.3 9 4 12 4s5.5 3.3 5.5 8.5" />
      <path d="M6.5 12.5c.2 4.8 2.6 8.5 5.5 8.5s5.3-3.7 5.5-8.5" />
      {/* The hair that is left, above each ear. */}
      <path d="M6.7 9.6c-.9.2-1.3 1-1 1.9" />
      <path d="M17.3 9.6c.9.2 1.3 1 1 1.9" />
      {/* One brow level, one raised. */}
      <path d="M8.8 9.7h2.2" />
      <path d="M13 8.9c.7-.9 1.7-1.1 2.4-.6" />
      <circle cx="9.9" cy="11.5" r=".65" fill="currentColor" stroke="none" />
      <circle cx="14.1" cy="11.5" r=".65" fill="currentColor" stroke="none" />
      {/* The beard's edge, cheek to cheek, and a flat mouth inside it. */}
      <path d="M6.7 13.6c1.6 1.2 3.4 1.6 5.3 1.6s3.7-.4 5.3-1.6" />
      <path d="M10.6 17.3h2.8" />
    </svg>
  );
}

function TermsMarkSheet({
  mark,
  onClose,
}: {
  mark: TermsMarkData;
  onClose: () => void;
}) {
  const { panelRef, onKeyDown } = useDialog({ onClose });
  if (typeof document === "undefined") return null;
  const [opening, ...rules] = mark.method;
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
        aria-labelledby="terms-mark-heading"
        tabIndex={-1}
        data-testid="terms-mark-sheet"
        className="max-h-[80dvh] w-full overflow-y-auto overscroll-contain rounded-t-2xl border border-slate-700 bg-slate-900 p-4 pb-[calc(1rem+env(safe-area-inset-bottom))] shadow-2xl outline-none sm:max-h-[calc(100dvh-2rem)] sm:max-w-lg sm:rounded-2xl sm:pb-4"
      >
        <div className="mb-3 flex items-start justify-between gap-3">
          <div className="flex min-w-0 items-start gap-2.5">
            <span className="mt-0.5 inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-full border border-slate-600 bg-slate-800 text-slate-300">
              <UnimpressedFace />
            </span>
            <div className="min-w-0">
              <p className="font-mono text-[10px] uppercase tracking-widest text-slate-500">
                On this round&apos;s terms
              </p>
              <h3
                id="terms-mark-heading"
                className="mt-0.5 text-sm font-semibold leading-snug text-slate-100"
              >
                {mark.label}
              </h3>
              <p className="mt-0.5 text-xs text-slate-400">{mark.round}</p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Close"
            className="-mr-2 -mt-1 inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-lg text-slate-400 transition-colors hover:bg-slate-800/60 hover:text-white"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
        <ul className="space-y-2" data-testid="terms-mark-triggers">
          {mark.triggers.map((t) => (
            <li
              key={t.key}
              className="rounded-lg border border-slate-700/60 bg-slate-800/40 p-2.5 text-sm"
            >
              <p className="font-medium text-slate-100">{t.text}</p>
              <p className="mt-1 leading-relaxed text-slate-400">{t.detail}</p>
              {t.links && t.links.length > 0 && (
                <p className="mt-1.5 flex flex-wrap gap-x-3 gap-y-1">
                  {t.links.map((l) => (
                    <a
                      key={l.url}
                      href={l.url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex min-h-11 items-center text-xs text-gold-300 underline-offset-2 hover:text-gold-200 hover:underline md:min-h-0"
                    >
                      {l.label}
                    </a>
                  ))}
                </p>
              )}
            </li>
          ))}
        </ul>
        {mark.release.url && (
          <a
            href={mark.release.url}
            target="_blank"
            rel="noopener noreferrer"
            className="mt-3 inline-flex min-h-11 items-center rounded-lg border border-slate-700 px-3 text-sm text-gold-300 hover:border-gold-500/50 hover:text-gold-200"
          >
            {mark.release.text} &rarr;
          </a>
        )}
        <section className="mt-4 border-t border-slate-800 pt-3 text-xs leading-relaxed text-slate-500">
          <h4 className="mb-1.5 font-mono text-[10px] uppercase tracking-widest text-slate-400">
            How the mark works
          </h4>
          <p>{opening}</p>
          <ul className="mt-1.5 list-disc space-y-1 pl-4">
            {rules.map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ul>
        </section>
      </div>
    </div>,
    document.body,
  );
}

export default function TermsMark({
  mark,
  surface,
  className = "",
}: {
  mark: TermsMarkData | null | undefined;
  surface: string;
  className?: string;
}) {
  const [open, setOpen] = useState(false);
  if (!mark) return null;
  return (
    <>
      <button
        type="button"
        data-testid="terms-mark"
        onClick={() => {
          trackTermsMark(surface, mark.triggers.map((t) => t.key).join(","));
          setOpen(true);
        }}
        aria-label={mark.aria}
        title={mark.tooltip}
        className={`inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-full border border-slate-600 bg-slate-800/60 text-slate-400 transition-colors hover:border-slate-400 hover:text-slate-200 md:h-8 md:w-8 ${className}`}
      >
        <UnimpressedFace />
      </button>
      {open && <TermsMarkSheet mark={mark} onClose={() => setOpen(false)} />}
    </>
  );
}
