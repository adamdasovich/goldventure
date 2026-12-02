"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useAuth } from "@/contexts/AuthContext";
import { isWatchlistLoaded, useWatchedIds } from "@/hooks/useWatch";
import { loadSinceLastVisit } from "@/lib/sinceLastVisit";
import { trackDashboard } from "@/lib/analytics";
import { WatchlistPickerModal } from "@/components/socrates/WatchlistNudge";

/**
 * One line for a signed-in member at the top of the homepage (2026-12-02):
 * the homepage is built for visitors, and a member who came back saw the
 * same hero as a stranger. With companies watched it says what is new since
 * the last briefing (the header pill's count, lib/sinceLastVisit.ts) and
 * links the dashboard; with none it offers the metal picker. Nothing for a
 * visitor, so the hero's measured layout is untouched for them.
 */
export default function MemberBriefingLine() {
  const { user, isLoading } = useAuth();
  const watched = useWatchedIds();
  const [count, setCount] = useState<number | null>(null);
  const [picker, setPicker] = useState(false);
  const signedIn = !!user;

  useEffect(() => {
    if (!signedIn) return;
    let live = true;
    loadSinceLastVisit().then((n) => {
      if (live) setCount(n);
    });
    return () => {
      live = false;
    };
  }, [signedIn]);

  if (isLoading || !signedIn || !isWatchlistLoaded()) return null;

  const empty = watched.size === 0;
  if (!empty && count === null) return null;

  const line = empty
    ? "Watch the companies you follow and this site briefs you on them."
    : count && count > 0
      ? `${count} new ${count === 1 ? "release, financing or insider trade" : "releases, financings and insider trades"} at your companies since your last briefing.`
      : // Also a member who has never opened the dashboard (no "last
        // briefing" to count from): the line must not claim one.
        `Your briefing follows your ${watched.size} ${watched.size === 1 ? "company" : "companies"}.`;

  return (
    <div
      data-testid="member-briefing-line"
      className="border-b border-slate-700/30 bg-slate-900/60 px-4 sm:px-6 lg:px-8"
    >
      {/* Below sm the band's "What the JMI indexes measure" target hangs
          12px into whatever follows it (HomeClient): the line starts under
          it so the two targets never overlap. */}
      <div className="mx-auto flex max-w-7xl flex-wrap items-center gap-x-3 gap-y-0 py-1 text-sm max-sm:pt-3">
        <span className="text-slate-300">{line}</span>
        {empty ? (
          <button
            type="button"
            onClick={() => {
              trackDashboard("hint_click", { hint: "home_member_line_pick" });
              setPicker(true);
            }}
            className="inline-flex min-h-11 items-center font-medium text-gold-400 hover:text-gold-300 md:min-h-8"
          >
            Pick your metals &rarr;
          </button>
        ) : (
          <Link
            href="/dashboard"
            onClick={() =>
              trackDashboard("hint_click", {
                hint: "home_member_line",
                count: count ?? 0,
              })
            }
            className="inline-flex min-h-11 items-center font-medium text-gold-400 hover:text-gold-300 md:min-h-8"
          >
            Open your briefing &rarr;
          </Link>
        )}
      </div>
      {picker && (
        <WatchlistPickerModal
          surface="home_member_line"
          heading="The companies you follow"
          onClose={() => setPicker(false)}
        />
      )}
    </div>
  );
}
