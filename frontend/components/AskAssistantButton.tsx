"use client";

import { useAssistant } from "@/contexts/AssistantContext";

interface AskAssistantButtonProps {
  className?: string;
  /**
   * Icon only between lg and xl. The site header's row is 1044px of items
   * at the 1024px breakpoint (an iPad in landscape); the label is the
   * cheapest 100px to give back there.
   */
  compact?: boolean;
  /**
   * The phone header's button (below lg). Until 2026-11-26 Socrates was
   * only inside the menu there, and phones bring 59% of ad clicks. The
   * words in full from 360px, "Ask" on narrower phones: at 320px the logo,
   * this button and the menu trigger leave room for no more.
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

/** Opens the site-wide assistant. Small enough to drop into any header. */
export default function AskAssistantButton({
  className = "",
  compact = false,
  phone = false,
  via = "header",
  onOpen,
}: AskAssistantButtonProps) {
  const { open } = useAssistant();

  const base =
    "inline-flex items-center gap-1.5 whitespace-nowrap font-medium cursor-pointer transition-colors";

  const styles =
    "px-3 py-1.5 min-h-11 lg:min-h-0 rounded-lg border border-gold-500/50 bg-gold-500/10 text-gold-300 text-sm hover:bg-gold-500/20";

  if (phone) {
    /* Below sm (2026-12-01) the pill is 30px of 12px type, beside a 40px
       logo it had outgrown at 44px of 14px; the button around it is still a
       44px target (the mobile suite's goal), drawn by nothing. From sm the
       pill is the whole 44px, as before. */
    return (
      <button
        type="button"
        onClick={() => {
          open(undefined, via);
          onOpen?.();
        }}
        className={`group inline-flex min-h-11 cursor-pointer items-center ${className}`}
        aria-label="Ask Socrates"
        title="Ask Socrates"
      >
        <span className="inline-flex items-center gap-1 whitespace-nowrap rounded-lg border border-gold-500/50 bg-gold-500/10 px-2.5 py-1.5 text-xs font-medium text-gold-300 transition-colors group-hover:bg-gold-500/20 sm:min-h-11 sm:gap-1.5 sm:px-3 sm:text-sm">
          <svg
            className="h-3.5 w-3.5 shrink-0 sm:h-4 sm:w-4"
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
          <span className="min-[360px]:hidden">Ask</span>
          <span className="hidden min-[360px]:inline">Ask Socrates</span>
        </span>
      </button>
    );
  }

  return (
    <button
      type="button"
      onClick={() => {
        open(undefined, via);
        onOpen?.();
      }}
      className={`${base} ${styles} ${className}`}
      aria-label="Ask Socrates"
      title="Ask Socrates"
    >
      <svg
        className="h-4 w-4 shrink-0"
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
      <span className={compact ? "hidden xl:inline" : ""}>Ask Socrates</span>
    </button>
  );
}
