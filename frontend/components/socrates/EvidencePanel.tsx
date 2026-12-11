"use client";

import { useEffect, useRef } from "react";
import Link from "next/link";
import {
  BookOpen,
  Briefcase,
  Building2,
  CalendarDays,
  ClipboardList,
  FileText,
  Globe,
  Link as LinkIcon,
  MapPin,
  Newspaper,
  Rss,
  Search,
  TrendingUp,
  Users,
  Wrench,
} from "lucide-react";
import {
  CITES_NOT_RECOMMENDS,
  SOURCE_KIND_LABEL,
  type SocratesSource,
} from "@/lib/socrates";
import { trackSocrates } from "@/lib/analytics";
import { fmtDate } from "@/lib/format";
import { isInternalHref } from "@/lib/internalHref";
import WatchButton from "@/components/WatchButton";
import { ReceiptCard } from "./ReceiptCard";
import type { SocratesReceipt } from "@/lib/receipts";

interface EvidencePanelProps {
  sources: SocratesSource[];
  /** 'Checked the news archive and SEDI filings.' */
  receipt?: string;
  /** True while an answer is streaming: the panel says it is filling. */
  working?: boolean;
  compact?: boolean;
  className?: string;
  /** The receipt of the marker the reader pressed in the answer, shown at
   *  the head of the panel ("Show me the receipts"). */
  cited?: SocratesReceipt | null;
  onCloseCited?: () => void;
}

const ICONS: Record<string, React.ComponentType<{ className?: string }>> = {
  release: Newspaper,
  article: Rss,
  report: FileText,
  insiders: Users,
  guide: BookOpen,
  glossary: BookOpen,
  company: Building2,
  link: LinkIcon,
  checked: Search,
  tool: Wrench,
  index: TrendingUp,
  listing: MapPin,
  weekly: ClipboardList,
  event: CalendarDays,
  web: Globe,
  provider: Briefcase,
};

/**
 * A source's date is a bare day (`str(date)[:10]` in the backend's
 * `_source`), printed as written in every time zone. Formatted in the
 * reader's zone with no `timeZone`, the published answer page (rendered on
 * the UTC server) printed "Dec 4" and a browser west of Greenwich "Dec 3":
 * React #418 for every reader outside UTC (2026-12-11).
 */
function sourceDate(d: string | null) {
  if (!d) return "";
  return fmtDate(d) || d;
}

/**
 * What Socrates read, as cards. Fills while he works (sources stream in
 * per tool result) and stays as the record of the conversation. The
 * receipt line under it counts what was consulted, so a reader can see
 * at a glance whether an answer rests on one release or on the filings.
 */
export default function EvidencePanel({
  sources,
  receipt,
  working = false,
  compact = false,
  className = "",
  cited,
  onCloseCited,
}: EvidencePanelProps) {
  // A Watch button is not a source.
  const sourceCount = sources.filter((s) => s.kind !== "action").length;
  // The receipt stands at the head of the list: bring it into view when a
  // marker is pressed with the list scrolled down to the sources.
  const listRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (cited) listRef.current?.scrollTo({ top: 0 });
  }, [cited]);
  return (
    <aside
      aria-label="Evidence"
      className={`flex flex-col ${compact ? "" : "rounded-2xl border border-slate-700/60 bg-slate-900/60"} ${className}`}
    >
      {!compact && (
        <div className="flex items-center justify-between border-b border-slate-700/60 px-4 py-3">
          <h2 className="font-mono text-[11px] uppercase tracking-widest text-slate-400">
            Evidence
          </h2>
          <span className="text-xs text-slate-500">
            {working
              ? "filling…"
              : sourceCount
                ? `${sourceCount} source${sourceCount === 1 ? "" : "s"}`
                : ""}
          </span>
        </div>
      )}
      <div
        ref={listRef}
        className={`${compact ? "" : "p-3"} flex-1 overflow-y-auto`}
      >
        {cited && (
          <ReceiptCard
            key={cited.n}
            receipt={cited}
            onClose={onCloseCited}
            className="mb-3 rounded-xl border border-gold-500/40 bg-slate-900/60 p-3 animate-fade-in"
          />
        )}
        {sources.length === 0 ? (
          <p className="px-1 py-2 text-sm leading-relaxed text-slate-500">
            {working
              ? "Socrates is reading…"
              : "What Socrates reads for an answer lands here."}
          </p>
        ) : (
          <ul className="space-y-1.5">
            {sources.map((s, i) => {
              // A button the reader presses: Watch on a company's dossier
              // (action_rows in claude_integration/socrates.py).
              if (s.kind === "action" && s.action === "watch" && s.company_id) {
                return (
                  <li
                    key={`watch-${s.company_id}-${i}`}
                    className="flex items-center gap-2.5 rounded-lg px-2 py-2"
                  >
                    <WatchButton
                      companyId={s.company_id}
                      companyName={s.title}
                      surface="socrates"
                    />
                    <span className="min-w-0 flex-1 truncate text-xs text-slate-500">
                      {s.title}
                      {s.subtitle ? ` · ${s.subtitle}` : ""}
                    </span>
                  </li>
                );
              }
              const Icon = ICONS[s.kind] ?? LinkIcon;
              const label = SOURCE_KIND_LABEL[s.kind] ?? s.kind;
              const inner = (
                <>
                  <Icon className="mt-0.5 h-4 w-4 shrink-0 text-gold-400/80" />
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-sm text-slate-100">
                      {s.title}
                    </span>
                    <span className="block truncate text-xs text-slate-500">
                      {label}
                      {s.subtitle ? ` · ${s.subtitle}` : ""}
                      {s.date ? ` · ${sourceDate(s.date)}` : ""}
                    </span>
                  </span>
                </>
              );
              const cls =
                "flex items-start gap-2.5 rounded-lg px-2 py-2 transition-colors hover:bg-slate-800/70";
              const onClick = () =>
                trackSocrates("source_click", { kind: s.kind });
              if (!s.url) {
                return (
                  <li key={`${s.title}-${i}`} className={cls}>
                    {inner}
                  </li>
                );
              }
              return (
                <li key={`${s.url}-${i}`}>
                  {isInternalHref(s.url) ? (
                    <Link href={s.url} className={cls} onClick={onClick}>
                      {inner}
                    </Link>
                  ) : (
                    <a
                      href={s.url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className={cls}
                      onClick={onClick}
                    >
                      {inner}
                    </a>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </div>
      {(receipt || !compact) && (
        <div className="border-t border-slate-700/60 px-4 py-2.5 text-xs leading-relaxed text-slate-500">
          {receipt ? <p>{receipt}</p> : null}
          {!compact && <p className="mt-1 italic">{CITES_NOT_RECOMMENDS}</p>}
        </div>
      )}
    </aside>
  );
}
