"use client";

import { useAssistant } from "@/contexts/AssistantContext";
import { CAPABILITIES_LABEL } from "@/lib/socratesCapabilities";

interface AskAssistantButtonProps {
  className?: string;
  /**
   * Icon only between lg and xl. The site header's row is 1044px of items
   * at the 1024px breakpoint (an iPad in landscape); the label is the
   * cheapest 100px to give back there. From xl the words are on two lines:
   * a signed-in member's row had 12px to spare at 1280px with "Ask
   * Socrates" on one (a 15-letter name, 2026-12-01), and the longer words on
   * one line would have run 72px past it. Without `compact` (the store's
   * header) the two lines show at every width.
   */
  compact?: boolean;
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

function ChatIcon({ className }: { className: string }) {
  return (
    <svg
      className={className}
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
  );
}

/**
 * "See what Socrates can do" (2026-12-01, the owner's words; it read "Ask
 * Socrates"): opens the site-wide assistant on what he can do
 * (lib/socratesCapabilities.ts) as his own message, with the example chips
 * and the box under it. Nothing is asked to show it. Small enough to drop
 * into any header.
 */
export default function AskAssistantButton({
  className = "",
  compact = false,
  phone = false,
  via = "header",
  onOpen,
}: AskAssistantButtonProps) {
  const { openCapabilities } = useAssistant();
  const onClick = () => {
    openCapabilities(via);
    onOpen?.();
  };

  const base =
    "inline-flex items-center whitespace-nowrap font-medium cursor-pointer transition-colors";

  /* The padding and the gap are set per variant below, never twice
     unprefixed: two utilities for one property have no order to rely on. */
  const styles =
    "min-h-11 lg:min-h-0 rounded-lg border border-gold-500/50 bg-gold-500/10 text-gold-300 text-sm hover:bg-gold-500/20";

  if (phone) {
    /* Below sm the pill is small type beside a 40px logo, inside a 44px
       target (the mobile suite's goal) drawn by nothing: 11px on two lines
       ("What he / can do" under 360px, "See what / Socrates can do" from
       there), one line of 12px from 440px. From sm the pill is the whole
       44px and the words one line of 14px. Words only: the chat bubble
       beside them came off on 2026-12-01 (the owner). */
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

  /* Two lines of 12px, words only (the chat bubble beside them came off on
     2026-12-01), padding trimmed: the site header's from xl, the store's at
     every width, whose row already ran 22px past a 768px screen (one line
     ran 108px). Between lg and xl the site header's button is the bubble
     alone (`compact`): the row there has no room for words, a visitor's
     already 10px into its padding at 1024px. */
  const spacing = compact ? "px-3 py-1.5 xl:px-2.5 xl:py-1" : "px-2.5 py-1";

  return (
    <button
      type="button"
      onClick={onClick}
      className={`${base} ${styles} ${spacing} ${className}`}
      aria-label={CAPABILITIES_LABEL}
      title={CAPABILITIES_LABEL}
    >
      {compact && <ChatIcon className="h-4 w-4 shrink-0 xl:hidden" />}
      <span
        className={`${compact ? "hidden xl:flex" : "flex"} flex-col text-left text-xs leading-[14px]`}
      >
        <span>See what</span>
        <span>Socrates can do</span>
      </span>
    </button>
  );
}
