"use client";

import { useEffect, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { X } from "lucide-react";
import { useDialog } from "@/components/ui/Modal";
import { apiFetch } from "@/lib/api";
import { trackAssay } from "@/lib/analytics";
import {
  ASSAY_NAME,
  SEGMENT_CLASSES,
  groupHits,
  hitNote,
  points,
  weightWords,
  type AssayBand,
  type AssayReceipt,
} from "@/lib/adjectiveAssay";

/**
 * The Adjective Assay on a release row (the personality layer, doc section
 * 5; backend core/adjective_assay.py): a short bar in four segments, grey
 * through amber, the marker at the score, the band's word beside it. A tap
 * opens what was counted: each promotional hit in its sentence (amber), the
 * evidence with a sample of its figures (grey), and the method. The score
 * is the text's, never the company's.
 */

function Bar({
  assay,
  className = "",
}: {
  assay: AssayBand;
  className?: string;
}) {
  return (
    <span
      aria-hidden="true"
      className={`relative inline-flex h-1.5 w-16 shrink-0 gap-px overflow-visible rounded-full ${className}`}
    >
      {SEGMENT_CLASSES.map((c, i) => (
        <span
          key={c}
          className={`h-full flex-1 ${c} ${i === 0 ? "rounded-l-full" : ""} ${i === SEGMENT_CLASSES.length - 1 ? "rounded-r-full" : ""} ${i === assay.band ? "" : "opacity-40"}`}
        />
      ))}
      <span
        className="absolute -top-1 h-3.5 w-0.5 -translate-x-1/2 rounded-full bg-white"
        style={{ left: `${Math.min(100, Math.max(0, assay.pos * 100))}%` }}
      />
    </span>
  );
}

function Highlighted({
  sentence,
  spans,
}: {
  sentence: string;
  spans: [number, number][];
}) {
  const parts: ReactNode[] = [];
  let last = 0;
  spans.forEach(([s, e], i) => {
    parts.push(sentence.slice(last, s));
    parts.push(
      <mark
        key={i}
        className="rounded-sm bg-amber-500/20 px-0.5 text-amber-200"
      >
        {sentence.slice(s, e)}
      </mark>,
    );
    last = e;
  });
  parts.push(sentence.slice(last));
  return <>{parts}</>;
}

function Counted({ data }: { data: AssayReceipt }) {
  const evidence: string[] = [];
  if (data.figures)
    evidence.push(
      `${data.figures} figure${data.figures === 1 ? "" : "s"} with a unit`,
    );
  if (data.table_rows)
    evidence.push(
      `${data.table_rows} table row${data.table_rows === 1 ? "" : "s"}`,
    );
  if (data.qualified_person)
    evidence.push("a named Qualified Person (NI 43-101)");
  if (data.lab) evidence.push(`a named assay lab (${data.lab})`);
  if (data.qaqc) evidence.push("a QA/QC paragraph");
  return (
    <div className="space-y-4 text-sm">
      <p className="text-slate-300">
        Promotion {points(data.promotion)} against evidence{" "}
        {points(data.evidence)}
        {data.score !== null ? `: a score of ${data.score} out of 100` : ""}
        {data.band ? `, "${data.band.label}" among the releases on file.` : "."}
        {!data.scored &&
          " Too little counted in all to give this release a score: the sample is below what the assay reads."}
      </p>
      <section>
        <h4 className="mb-2 font-mono text-[10px] uppercase tracking-widest text-amber-400">
          Promotion counted
        </h4>
        {data.hits.length === 0 ? (
          <p className="text-slate-400">
            No promotional word or phrase counted.
          </p>
        ) : (
          <ul className="space-y-2" data-testid="assay-hits">
            {groupHits(data.hits).map((g, i) => (
              <li
                key={i}
                className="rounded-lg border border-slate-700/60 bg-slate-800/40 p-2.5"
              >
                <p className="leading-relaxed text-slate-300">
                  <Highlighted sentence={g.sentence} spans={g.spans} />
                </p>
                <p className="mt-1 text-xs text-slate-500">
                  {g.hits
                    .map((h) => {
                      const note = hitNote(h);
                      return `${g.hits.length > 1 ? `${h.label}: ` : ""}${weightWords(h.weight)}${note ? `, ${note}` : ""}`;
                    })
                    .join("; ")}
                </p>
              </li>
            ))}
          </ul>
        )}
      </section>
      <section>
        <h4 className="mb-2 font-mono text-[10px] uppercase tracking-widest text-slate-400">
          Evidence counted
        </h4>
        {evidence.length === 0 ? (
          <p className="text-slate-400">
            No figure with a unit, table, Qualified Person or lab counted.
          </p>
        ) : (
          <p className="text-slate-300">{evidence.join("; ")}.</p>
        )}
        {data.figure_samples.length > 0 && (
          <p
            className="mt-2 flex flex-wrap gap-1.5"
            data-testid="assay-figures"
          >
            {data.figure_samples.map((f, i) => (
              <span
                key={i}
                className="rounded bg-slate-700/60 px-1.5 py-0.5 font-mono text-xs text-slate-300"
              >
                {f}
              </span>
            ))}
            {data.figures > data.figure_samples.length && (
              <span className="px-1 py-0.5 text-xs text-slate-500">
                and {data.figures - data.figure_samples.length} more
              </span>
            )}
          </p>
        )}
      </section>
      <p className="border-t border-slate-800 pt-3 text-xs leading-relaxed text-slate-500">
        {data.method}
      </p>
    </div>
  );
}

function AssaySheet({
  releaseId,
  title,
  onClose,
}: {
  releaseId: number;
  title: string;
  onClose: () => void;
}) {
  const { panelRef, onKeyDown } = useDialog({ onClose });
  const [data, setData] = useState<AssayReceipt | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let live = true;
    apiFetch<AssayReceipt>(`/news-releases/${releaseId}/assay/`, {
      anonymous: true,
    })
      .then((d) => live && setData(d))
      .catch(() => live && setFailed(true));
    return () => {
      live = false;
    };
  }, [releaseId]);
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
        aria-labelledby="assay-heading"
        tabIndex={-1}
        data-testid="assay-sheet"
        className="max-h-[80dvh] w-full overflow-y-auto overscroll-contain rounded-t-2xl border border-slate-700 bg-slate-900 p-4 pb-[calc(1rem+env(safe-area-inset-bottom))] shadow-2xl outline-none sm:max-h-[calc(100dvh-2rem)] sm:max-w-lg sm:rounded-2xl sm:pb-4"
      >
        <div className="mb-3 flex items-start justify-between gap-3">
          <div className="min-w-0">
            <p className="font-mono text-[10px] uppercase tracking-widest text-slate-500">
              {ASSAY_NAME}: what was counted
            </p>
            <h3
              id="assay-heading"
              className="mt-0.5 text-sm font-semibold leading-snug text-slate-100"
            >
              {title}
            </h3>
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
        {data ? (
          <>
            <Counted data={data} />
            {/* The Release and the Record (core/release_record.py): the
                release's claims quoted beside the figures on file. */}
            <a
              href={`/release-record/${releaseId}`}
              className="mt-3 inline-flex min-h-11 items-center rounded-lg border border-slate-700 px-3 text-sm text-gold-300 hover:border-gold-500/50 hover:text-gold-200"
            >
              The release and the record &rarr;
            </a>
          </>
        ) : failed ? (
          <p className="text-sm text-slate-400">
            The count could not be loaded. Try again in a moment.
          </p>
        ) : (
          <p className="text-sm text-slate-500">Counting…</p>
        )}
      </div>
    </div>,
    document.body,
  );
}

export default function AssayBar({
  releaseId,
  title,
  assay,
  surface,
  className = "",
}: {
  releaseId: number;
  title: string;
  assay: AssayBand | null | undefined;
  surface: string;
  className?: string;
}) {
  const [open, setOpen] = useState(false);
  if (!assay) return null;
  return (
    <>
      <button
        type="button"
        data-testid="assay-bar"
        onClick={() => {
          trackAssay(assay.band, surface);
          setOpen(true);
        }}
        aria-label={`${ASSAY_NAME}: ${assay.label}. Show what was counted`}
        title="Show what was counted"
        className={`inline-flex min-h-11 items-center gap-2 rounded-full border border-slate-700 px-3 py-1 text-xs text-slate-400 transition-colors hover:border-slate-500 hover:text-slate-200 md:min-h-9 ${className}`}
      >
        <Bar assay={assay} />
        <span>
          <span className="text-slate-500">Assay:</span> {assay.label}
        </span>
      </button>
      {open && (
        <AssaySheet
          releaseId={releaseId}
          title={title}
          onClose={() => setOpen(false)}
        />
      )}
    </>
  );
}
