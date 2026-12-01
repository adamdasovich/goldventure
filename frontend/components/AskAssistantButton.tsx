"use client";

import { useAssistant } from "@/contexts/AssistantContext";
import { CAPABILITIES_LABEL } from "@/lib/socratesCapabilities";

interface AskAssistantButtonProps {
  className?: string;
  /**
   * The phone header's button (below lg). Until 2026-11-26 Socrates was
   * only inside the menu there, and phones bring 59% of ad clicks. Below
   * 440px the words are on two lines: beside the logo and the menu trigger
   * the button has 97px at 320px, 137px at 360px, 167px at 390px, and the
   * words on one line need 189px.
   */
  phone?: boolean;
  /** Which launcher this is, for GA4 `socrates_open`. */
  via?: string;
  /**
   * Runs as the assistant opens. The phone header closes its menu with it:
   * the menu's own "Ask Socrates" row did (dropped 2026-11-26 for this
   * button), and a panel left open is what the reader comes back to when
   * the assistant closes.
   */
  onOpen?: () => void;
}

/**
 * "See what Socrates can do" (2026-12-01, the owner's words; it read "Ask
 * Socrates"): opens the site-wide assistant on what he can do
 * (lib/socratesCapabilities.ts) as his own message, with the example chips
 * and the box under it. Nothing is asked to show it. Words only: the chat
 * bubble that stood beside them, and alone in the desktop header between lg
 * and xl, came off the same day (the owner). Small enough to drop into any
 * header.
 */
export default function AskAssistantButton({
  className = "",
  phone = false,
  via = "header",
  onOpen,
}: AskAssistantButtonProps) {
  const { openCapabilities } = useAssistant();
  const onClick = () => {
    openCapabilities(via);
    onOpen?.();
  };

  if (phone) {
    /* Below sm the pill is small type beside a 40px logo, inside a 44px
       target (the mobile suite's goal) drawn by nothing: 11px on two lines
       ("What he / can do" under 360px, "See what / Socrates can do" from
       there), one line of 12px from 440px. From sm the pill is the whole
       44px and the words one line of 14px. */
    return (
      <button
        type="button"
        onClick={onClick}
        className={`group inline-flex min-h-11 cursor-pointer items-center ${className}`}
        aria-label={CAPABILITIES_LABEL}
        title={CAPABILITIES_LABEL}
      >
        <span className="inline-flex items-center whitespace-nowrap rounded-lg border border-gold-500/50 bg-gold-500/10 px-2.5 py-1 text-[11px] font-medium leading-[13px] text-gold-300 transition-colors group-hover:bg-gold-500/20 min-[440px]:py-1.5 min-[440px]:text-xs sm:min-h-11 sm:px-3 sm:text-sm">
          <span className="flex flex-col text-left min-[360px]:hidden">
            <span>What he</span>
            <span>can do</span>
          </span>
          <span className="hidden flex-col text-left min-[360px]:flex min-[440px]:hidden">
            <span>See what</span>
            <span>Socrates can do</span>
          </span>
          <span className="hidden min-[440px]:inline">
            {CAPABILITIES_LABEL}
          </span>
        </span>
      </button>
    );
  }

  /* The desktop header's (from lg) and the store's (every width): two lines
     of 12px, 115px. One line does not fit: a signed-in member's desktop row
     had 12px to spare at 1280px beside "Ask Socrates" (a 15-letter name),
     and the store's row already ran 22px past a 768px screen. Between lg and
     xl the site header makes the room (SiteHeader: DESKTOP_TIGHT). */
  return (
    <button
      type="button"
      onClick={onClick}
      className={`inline-flex min-h-11 cursor-pointer items-center whitespace-nowrap rounded-lg border border-gold-500/50 bg-gold-500/10 px-2.5 py-1 text-sm font-medium text-gold-300 transition-colors hover:bg-gold-500/20 lg:min-h-0 ${className}`}
      aria-label={CAPABILITIES_LABEL}
      title={CAPABILITIES_LABEL}
    >
      <span className="flex flex-col text-left text-xs leading-[14px]">
        <span>See what</span>
        <span>Socrates can do</span>
      </span>
    </button>
  );
}
