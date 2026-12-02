"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { Modal } from "@/components/ui/Modal";
import { Button } from "@/components/ui/Button";
import MetalWatchPicker from "@/components/dashboard/MetalWatchPicker";
import { useAuth } from "@/contexts/AuthContext";
import { isWatchlistLoaded, useWatchedIds } from "@/hooks/useWatch";
import { trackWatch } from "@/lib/analytics";
import { FIRST_OFFER_CLOSED_EVENT } from "@/lib/firstQuestion";

const SHOWN_KEY = "jmi_watchlist_nudge_shown";

/**
 * The metal picker in a dialog: pick metals, watch their largest names
 * (components/dashboard/MetalWatchPicker.tsx). Opened by the nudge below
 * and by the homepage's line for a member with nothing watched
 * (components/home/MemberBriefingLine.tsx). `surface` names the opener in
 * the `watch_*` events.
 */
export function WatchlistPickerModal({
  surface,
  heading,
  onClose,
}: {
  surface: string;
  heading: string;
  onClose: (watched: number) => void;
}) {
  const watched = useWatchedIds();
  const addedHere = useRef(0);
  const close = () => {
    trackWatch("nudge_closed", { surface, watched: addedHere.current });
    onClose(addedHere.current);
  };

  return (
    <Modal onClose={close} size="2xl" labelledBy="watchlist-picker-title">
      <div className="glass-card rounded-2xl border border-gold-500/30 p-5 sm:p-6">
        <h2
          id="watchlist-picker-title"
          className="text-xl font-semibold text-white"
        >
          {heading}
        </h2>
        <p className="mt-1 text-sm leading-relaxed text-slate-400">
          Your daily briefing, the Saturday email and the alerts all follow your
          watchlist. Pick a metal to see its largest listed names.
        </p>
        <MetalWatchPicker
          surface={surface}
          className="mt-4"
          onWatchChange={(companies, added) => {
            if (added) addedHere.current += companies.length;
          }}
        />
        <div className="mt-5 flex flex-wrap items-center justify-between gap-3 border-t border-slate-800 pt-4">
          <Link
            href="/dashboard"
            onClick={close}
            className="inline-flex min-h-11 items-center text-sm text-gold-400 hover:text-gold-300 lg:min-h-9"
          >
            See your briefing on the dashboard &rarr;
          </Link>
          <Button variant="primary" size="sm" onClick={close}>
            {watched.size > 0 ? "Done" : "Later"}
          </Button>
        </div>
      </div>
    </Modal>
  );
}

/**
 * The watchlist step a new member gets wherever they landed (2026-12-02).
 *
 * Registration from any page but the front-door ones reloads the page the
 * visitor was on (contexts/AuthContext.tsx); 22 of the 26 sign-ups GA4 saw
 * in the 28 days to 2026-11-25 did, so Start here on the dashboard, which
 * holds the Watch step, was seldom seen, and 31 of 35 new accounts watched
 * nothing. When the first-question pop-up closes (asked or not), a member
 * whose watchlist is still empty gets the same metal picker as Start here,
 * with "Watch all" per metal. Once per browser; not on /dashboard, where
 * Start here is already on the page.
 */
export default function WatchlistNudge() {
  const { accessToken } = useAuth();
  const watched = useWatchedIds();
  const [open, setOpen] = useState(false);

  useEffect(() => {
    const onClosed = () => {
      if (!accessToken) return;
      if (window.location.pathname.startsWith("/dashboard")) return;
      // Not loaded yet reads as empty: a new account's list is empty.
      if (isWatchlistLoaded() && watched.size > 0) return;
      try {
        if (localStorage.getItem(SHOWN_KEY)) return;
        localStorage.setItem(SHOWN_KEY, "1");
      } catch {
        return; // no storage: it could show on every close
      }
      setOpen(true);
      trackWatch("nudge_shown", { surface: "first_offer_nudge" });
    };
    window.addEventListener(FIRST_OFFER_CLOSED_EVENT, onClosed);
    return () => window.removeEventListener(FIRST_OFFER_CLOSED_EVENT, onClosed);
  }, [accessToken, watched]);

  if (!open) return null;
  return (
    <WatchlistPickerModal
      surface="first_offer_nudge"
      heading="One more step: the companies you follow"
      onClose={() => setOpen(false)}
    />
  );
}
