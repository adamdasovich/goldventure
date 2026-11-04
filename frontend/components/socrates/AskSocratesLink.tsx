"use client";

import Link from "next/link";
import type { ReactNode } from "react";
import { askSocratesHref } from "@/lib/socrates";
import { trackSocrates } from "@/lib/analytics";

interface AskSocratesLinkProps {
  /** The question, prefilled on /ask-socrates; the reader presses Ask. */
  question: string;
  /** Scopes the dialogue to this company. */
  companyId?: number | null;
  /** Where the link sits, for `socrates_open` (news_row, financing_row,
   *  insider_row, index_page, tool_page, briefing_card, ...). */
  via: string;
  /** The page, for `socrates_open`, as the mascot and the map card send it
   *  ("home" on the homepage); omitted elsewhere. */
  surface?: string;
  /** "chip": a small bordered pill for rows and cards. "inline": a text
   *  link for prose and headers. */
  variant?: "chip" | "inline";
  className?: string;
  /** Defaults to "Ask Socrates". */
  children?: ReactNode;
}

/* 44px tall on a phone: the mobile suite's touch-target goal (WCAG 2.5.5,
   Apple's HIG; 2.5.8 is the 24px floor). Its widest viewport is a 667px
   landscape phone, past sm, so the floor comes off only from md. Exported for a pill that shares a row with
   these chips but is not a question (the homepage hero's news link), so the
   row keeps one height when this changes. */
export const CHIP_SHAPE =
  "inline-flex min-h-11 md:min-h-9 items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-medium transition-colors";

/**
 * "Ask Socrates" next to a fact a reader might question: a release, a
 * financing, an insider trade, an index move, a tool's result. One
 * component so every contextual entry point looks and is measured the
 * same way; the question is a prefill, never a send.
 */
export default function AskSocratesLink({
  question,
  companyId,
  via,
  surface,
  variant = "chip",
  className = "",
  children,
}: AskSocratesLinkProps) {
  const base =
    variant === "chip"
      ? `${CHIP_SHAPE} border-gold-500/40 text-gold-300 hover:border-gold-400 hover:bg-gold-500/10 hover:text-gold-200`
      : "inline-flex items-center gap-1 text-sm font-medium text-gold-400 underline-offset-2 transition-colors hover:text-gold-300 hover:underline";
  return (
    <Link
      href={askSocratesHref(question, companyId)}
      onClick={() =>
        trackSocrates("open", {
          via,
          ...(surface ? { surface } : {}),
          ...(companyId ? { company_id: companyId } : {}),
        })
      }
      title={question}
      className={`${base} ${className}`}
    >
      <svg
        className="h-3.5 w-3.5 shrink-0"
        fill="none"
        stroke="currentColor"
        viewBox="0 0 24 24"
        aria-hidden="true"
      >
        <path
          strokeLinecap="round"
          strokeLinejoin="round"
          strokeWidth={2}
          d="M8 10h.01M12 10h.01M16 10h.01M9 16H5a2 2 0 01-2-2V6a2 2 0 012-2h14a2 2 0 012 2v8a2 2 0 01-2 2h-5l-5 5v-5z"
        />
      </svg>
      {children ?? "Ask Socrates"}
    </Link>
  );
}
