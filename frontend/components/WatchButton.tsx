"use client";

import { useWatch } from "@/hooks/useWatch";

interface WatchButtonProps {
  companyId: number;
  companyName?: string;
  /** Where the star sits, for the `watch_*` events. Defaults to "profile". */
  surface?: string;
  /** Called when an unauthenticated user clicks — parent opens a login
   *  modal. Without it the registration form opens. The click is saved and
   *  carried out after sign-in either way (lib/pendingAction.ts). */
  onRequireLogin?: () => void;
  /** "link": star and word, for the profile header's link row. "star": the
   *  star alone, for list rows and cards. */
  variant?: "link" | "star";
  /** The "link" variant names the company ("Watch Aston Bay"), for places
   *  where nothing beside the button says which one. */
  withName?: boolean;
  /** Appended to the button's label and tooltip, to say what watching
   *  brings where the row is about one thing (a financing row: its upsize,
   *  tranches and close come in the briefing and alerts; 2026-12-02). */
  watchNote?: string;
  className?: string;
}

const STAR_PATH =
  "M11.48 3.5a.562.562 0 011.04 0l2.125 5.11a.563.563 0 00.475.346l5.518.442c.5.04.703.663.322.988l-4.204 3.602a.563.563 0 00-.182.557l1.285 5.385a.562.562 0 01-.84.611l-4.725-2.885a.563.563 0 00-.586 0L6.982 20.54a.562.562 0 01-.84-.61l1.285-5.386a.562.562 0 00-.182-.557l-4.204-3.602a.563.563 0 01.322-.988l5.518-.442a.563.563 0 00.475-.345L11.48 3.5z";

/**
 * "Watch" toggle — adds/removes a company from the user's watchlist, which
 * powers the dashboard briefing, the Saturday email and the alerts digest.
 *
 * The "link" variant is styled as a text link so it sits in the company
 * header's link row (Website · Presentation · ...) rather than as a button
 * among links; the filled star and gold colour carry the watched state.
 * State is shared (hooks/useWatch.ts), so a star on a list row and the
 * profile header agree.
 */
export default function WatchButton({
  companyId,
  companyName,
  surface = "profile",
  onRequireLogin,
  variant = "link",
  withName = false,
  watchNote,
  className = "",
}: WatchButtonProps) {
  const { watched, toggle, busy, signedIn } = useWatch(companyId, {
    surface,
    companyName,
    onRequireLogin,
  });
  const on = watched === true;
  const base = !signedIn
    ? `Sign in to watch ${companyName ?? "this company"}`
    : on
      ? `Remove ${companyName ?? "this company"} from your watchlist`
      : `Add ${companyName ?? "this company"} to your watchlist`;
  const label = watchNote && !on ? `${base}: ${watchNote}` : base;

  const star = (
    <svg
      className="w-4 h-4 shrink-0"
      viewBox="0 0 24 24"
      fill={on ? "currentColor" : "none"}
      stroke="currentColor"
      strokeWidth={1.8}
      aria-hidden="true"
    >
      <path strokeLinecap="round" strokeLinejoin="round" d={STAR_PATH} />
    </svg>
  );

  if (variant === "star") {
    return (
      <button
        type="button"
        onClick={(e) => {
          // Rows are often links; the star must not follow them.
          e.preventDefault();
          e.stopPropagation();
          void toggle();
        }}
        disabled={busy}
        aria-pressed={on ? "true" : "false"}
        aria-label={label}
        title={label}
        // 44px below md (the mobile suite's touch-target floor; its widest
        // viewport is a 667px landscape phone), 36px in a desktop row.
        className={`inline-flex h-11 w-11 md:h-9 md:w-9 shrink-0 items-center justify-center rounded-lg transition-colors disabled:opacity-60 focus:outline-none focus-visible:ring-2 focus-visible:ring-gold-400 ${
          on
            ? "text-gold-400 hover:text-gold-300"
            : "text-slate-500 hover:text-gold-400"
        } ${className}`}
      >
        {star}
      </button>
    );
  }

  return (
    <button
      type="button"
      onClick={() => void toggle()}
      disabled={busy}
      aria-pressed={on ? "true" : "false"}
      title={label}
      className={`inline-flex items-center gap-1.5 text-sm font-medium transition-colors disabled:opacity-60 focus:outline-none focus-visible:ring-2 focus-visible:ring-gold-400 rounded ${
        // A company's name can be longer than a phone is wide.
        withName && companyName ? "text-left" : "whitespace-nowrap"
      } ${
        on
          ? "text-gold-400 hover:text-gold-300"
          : "text-slate-300 hover:text-gold-400"
      } ${className}`}
    >
      {star}
      {on ? "Watching" : "Watch"}
      {withName && companyName ? ` ${companyName}` : ""}
    </button>
  );
}
