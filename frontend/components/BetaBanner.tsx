"use client";

import { useEffect, useRef, useState } from "react";
import { BETA_FREE_ACCESS } from "@/lib/beta";

const DISMISS_KEY = "beta-banner-dismissed-at";
const REDISPLAY_AFTER_MS = 7 * 24 * 60 * 60 * 1000; // resurface after a week
/** Set on <html> while the banner shows; a page that fills the viewport
 *  (/ask-socrates from lg) subtracts it. Removed on dismiss. */
const HEIGHT_VAR = "--beta-banner-h";

/**
 * Site-wide open-beta ribbon, mounted once in ClientLayout while
 * BETA_FREE_ACCESS is on. Sits above the sticky header in document flow, so it
 * scrolls away and never competes with the nav. Dismissal is remembered per
 * browser for a week. See BETA_MODE.md.
 */
export default function BetaBanner() {
  const [visible, setVisible] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const root = document.documentElement;
    const el = ref.current;
    if (!visible || !el) {
      root.style.removeProperty(HEIGHT_VAR);
      return;
    }
    const set = () =>
      root.style.setProperty(HEIGHT_VAR, `${el.offsetHeight}px`);
    set();
    const ro = new ResizeObserver(set);
    ro.observe(el);
    return () => {
      ro.disconnect();
      root.style.removeProperty(HEIGHT_VAR);
    };
  }, [visible]);

  useEffect(() => {
    if (!BETA_FREE_ACCESS) return;
    try {
      const dismissedAt = Number(localStorage.getItem(DISMISS_KEY) || 0);
      if (!dismissedAt || Date.now() - dismissedAt > REDISPLAY_AFTER_MS) {
        // eslint-disable-next-line react-hooks/set-state-in-effect -- the dismissal lives in localStorage, read after mount so the server HTML (no banner) matches the first client render
        setVisible(true);
      }
    } catch {
      setVisible(true);
    }
  }, []);

  if (!visible) return null;

  const dismiss = () => {
    setVisible(false);
    try {
      localStorage.setItem(DISMISS_KEY, String(Date.now()));
    } catch {
      // Private windows without storage just see it again next visit.
    }
  };

  return (
    <div
      ref={ref}
      role="region"
      aria-label="Beta announcement"
      className="relative bg-gradient-to-r from-gold-600 via-gold-500 to-gold-600 text-slate-900"
    >
      {/* min-h-11 (44px) so the dismiss button below can be a full-size
          touch target without hanging out of the banner. */}
      <div className="mx-auto flex min-h-11 max-w-7xl items-center justify-center gap-2 px-12 py-1 text-center text-xs font-semibold sm:text-sm">
        <span aria-hidden="true">⛏️</span>
        <span>
          Open Beta — full access is free for everyone. No card, no catch.
        </span>
      </div>
      <button
        type="button"
        onClick={dismiss}
        aria-label="Dismiss beta announcement"
        className="absolute right-1 top-1/2 flex h-11 w-11 -translate-y-1/2 items-center justify-center rounded text-slate-800 transition-colors hover:bg-slate-900/10"
      >
        <svg
          className="h-4 w-4"
          fill="none"
          stroke="currentColor"
          viewBox="0 0 24 24"
          aria-hidden="true"
        >
          <path
            strokeLinecap="round"
            strokeLinejoin="round"
            strokeWidth={2}
            d="M6 18L18 6M6 6l12 12"
          />
        </svg>
      </button>
    </div>
  );
}
