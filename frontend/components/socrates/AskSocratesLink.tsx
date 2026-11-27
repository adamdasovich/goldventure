"use client";

import Link from "next/link";
import type { MouseEvent, ReactNode } from "react";
import { useAssistant } from "@/contexts/AssistantContext";
import { useAuth } from "@/contexts/AuthContext";
import { askSocratesHref } from "@/lib/socrates";
import { chipAsksAtOnce, chipAsksInDock, isPlainClick } from "@/lib/chipAsk";
import { askCompanyDock } from "@/lib/companyDock";
import { getPageCompany } from "@/lib/pageCompany";
import { trackSocrates } from "@/lib/analytics";

interface AskQuestionLinkProps {
  /** The question: prefilled on /ask-socrates for a member, asked in the
   *  pop-up for a visitor with no session. */
  question: string;
  /** Scopes the dialogue to this company. */
  companyId?: number | null;
  /** The company's name, for the pop-up's "Socrates on: ..." chip. Without
   *  it a signed-out click asks unscoped (the question names the company). */
  companyName?: string | null;
  /** Where the link sits, for `socrates_open` (news_row, financing_row,
   *  insider_row, index_page, tool_page, briefing_card, ...). */
  via: string;
  /** The page, for `socrates_open`, as the mascot and the map card send it
   *  ("home" on the homepage); omitted elsewhere. */
  surface?: string;
  className?: string;
  /** The tooltip; the question itself when omitted. */
  title?: string;
  children: ReactNode;
}

/**
 * A link that puts one question to Socrates, in whatever shape the caller
 * gives it. What a click does depends on who clicks (lib/chipAsk.ts):
 *
 * - A member goes to /ask-socrates with the question in the box, and
 *   presses Ask: a click never spends one of the day's three by itself.
 * - A visitor with no session stays on the page: the pop-up opens with the
 *   question as asked and the account card under it, and the question is
 *   kept for after sign-up (2026-11-26). Before, they landed on a filled
 *   box that said nothing about an account and met the card only on
 *   pressing Ask. On a company's profile, a chip about that company asks
 *   in the page's dock instead (chipAsksInDock).
 *
 * The address is the same for both, so a new tab, a crawler and a browser
 * without scripts get the prefilled page, which never sends.
 */
export function AskQuestionLink({
  question,
  companyId,
  companyName,
  via,
  surface,
  className,
  title,
  children,
}: AskQuestionLinkProps) {
  const { accessToken, isLoading } = useAuth();
  const { open, warm } = useAssistant();

  const onClick = (e: MouseEvent<HTMLAnchorElement>) => {
    if (chipAsksAtOnce(isLoading, Boolean(accessToken)) && isPlainClick(e)) {
      e.preventDefault();
      if (chipAsksInDock(getPageCompany()?.id, companyId)) {
        // A company's profile: its own dock, as the Overview box does.
        trackSocrates("open", {
          surface: "dock",
          via,
          company_id: companyId ?? undefined,
        });
        askCompanyDock(question);
        return;
      }
      // open() sends `socrates_open` with this `via` itself.
      open(
        question,
        via,
        companyId && companyName ? { companyId, companyName } : null,
      );
      return;
    }
    trackSocrates("open", {
      via,
      ...(surface ? { surface } : {}),
      ...(companyId ? { company_id: companyId } : {}),
    });
  };

  return (
    <Link
      href={askSocratesHref(question, companyId)}
      onClick={onClick}
      /* Before the click: what the account card shows (lib/accountCardData). */
      onPointerEnter={warm}
      onTouchStart={warm}
      onFocus={warm}
      title={title ?? question}
      className={className}
    >
      {children}
    </Link>
  );
}

interface AskSocratesLinkProps extends Omit<
  AskQuestionLinkProps,
  "children" | "title"
> {
  /** "chip": a small bordered pill for rows and cards. "inline": a text
   *  link for prose and headers. */
  variant?: "chip" | "inline";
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
 * same way. For a member the question is a prefill, never a send; a
 * visitor with no session gets it asked in the pop-up, which shows the
 * account card (AskQuestionLink above).
 */
export default function AskSocratesLink({
  variant = "chip",
  className = "",
  children,
  ...link
}: AskSocratesLinkProps) {
  const base =
    variant === "chip"
      ? `${CHIP_SHAPE} border-gold-500/40 text-gold-300 hover:border-gold-400 hover:bg-gold-500/10 hover:text-gold-200`
      : "inline-flex items-center gap-1 text-sm font-medium text-gold-400 underline-offset-2 transition-colors hover:text-gold-300 hover:underline";
  return (
    <AskQuestionLink {...link} className={`${base} ${className}`}>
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
    </AskQuestionLink>
  );
}
