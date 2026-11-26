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
}

/** Opens the site-wide assistant. Small enough to drop into any header. */
export default function AskAssistantButton({
  className = "",
  compact = false,
}: AskAssistantButtonProps) {
  const { open } = useAssistant();

  const base =
    "inline-flex items-center gap-1.5 whitespace-nowrap font-medium cursor-pointer transition-colors";

  const styles =
    "px-3 py-1.5 min-h-11 lg:min-h-0 rounded-lg border border-gold-500/50 bg-gold-500/10 text-gold-300 text-sm hover:bg-gold-500/20";

  return (
    <button
      type="button"
      onClick={() => open(undefined, "header")}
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
