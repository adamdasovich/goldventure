"use client";

import { useEffect, useRef, useState } from "react";
import { useAuth } from "@/contexts/AuthContext";
import { watchlistAPI } from "@/lib/api";
import { savedViewsAPI } from "@/lib/savedViews";
import { takePendingAction } from "@/lib/pendingAction";
import { trackForums, trackWatch } from "@/lib/analytics";
import {
  announceForumJoined,
  clearForumCache,
  setForumMembership,
} from "@/lib/forums";
import { announceWatchAdded, setWatchedLocally } from "@/hooks/useWatch";
import WatchEmailPrompt from "@/components/WatchEmailPrompt";

/**
 * Carries out a Watch or a forum Join the account wall interrupted, on the
 * page load that follows sign-in or registration, wherever that page is. (A
 * pending Socrates question is sent by the surface that held it; see
 * useSocrates.)
 * Also hosts the Saturday-email offer that follows any first Watch.
 */
export default function PendingActions() {
  const { accessToken, isLoading } = useAuth();
  const ran = useRef(false);
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    if (ran.current || isLoading || !accessToken) return;
    ran.current = true;
    const action = takePendingAction(
      (a) =>
        a.kind === "watch" || a.kind === "forum_join" || a.kind === "save_view",
    );
    if (action?.kind === "save_view") {
      // A tool page kept through sign-up (components/SaveViewButton.tsx).
      (async () => {
        try {
          await savedViewsAPI.save({
            path: action.view,
            title: action.title,
            tool: action.tool,
          });
          setNotice("Saved to your dashboard.");
          window.setTimeout(() => setNotice(null), 5000);
        } catch {
          /* the button can be pressed again */
        }
      })();
      return;
    }
    if (action?.kind === "forum_join") {
      // A forum Join from /forums (lib/forums.ts). Idempotent on the
      // server, so a forum already joined elsewhere is no harm.
      (async () => {
        try {
          const res = await setForumMembership(action.companyId, true);
          clearForumCache();
          announceForumJoined({
            companyId: action.companyId,
            members: res.members,
          });
          trackForums("pending_joined", { company_id: action.companyId });
          setNotice(`You joined the ${action.companyName ?? "company"} forum.`);
          window.setTimeout(() => setNotice(null), 5000);
        } catch {
          /* the button simply still reads Join */
        }
      })();
      return;
    }
    if (!action || action.kind !== "watch") return;
    (async () => {
      try {
        // The company may already be on the list (watched on another
        // device); the check decides only whether to offer the email. The
        // write sets "watched" explicitly, so it can never remove it.
        const list = await watchlistAPI.get(accessToken);
        const already = (list.companies || []).some(
          (c) => c.id === action.companyId,
        );
        if (!already) {
          const res = await watchlistAPI.toggle(
            action.companyId,
            accessToken,
            true,
          );
          if (!res.watched) return;
        }
        setWatchedLocally(action.companyId, true);
        trackWatch("pending_added", { company_id: action.companyId });
        setNotice(
          `${action.companyName ?? "The company"} is on your watchlist.`,
        );
        window.setTimeout(() => setNotice(null), 5000);
        if (!already) {
          announceWatchAdded({
            companyId: action.companyId,
            companyName: action.companyName,
          });
        }
      } catch {
        /* the star simply stays empty; nothing else depends on it */
      }
    })();
  }, [accessToken, isLoading]);

  return (
    <>
      {notice && (
        <div
          role="status"
          className="fixed right-4 top-[calc(5rem+env(safe-area-inset-top))] z-50 max-w-[calc(100vw-2rem)] rounded-lg border border-gold-500/40 bg-slate-900/95 px-4 py-2.5 text-sm text-gold-200 shadow-xl animate-fade-in"
        >
          {notice}
        </div>
      )}
      <WatchEmailPrompt />
    </>
  );
}
