"use client";

import { useEffect, useState } from "react";
import { Bookmark, BookmarkCheck } from "lucide-react";
import { useAuth } from "@/contexts/AuthContext";
import { useAuthModal } from "@/contexts/AuthModalContext";
import { savePendingAction } from "@/lib/pendingAction";
import { currentView, currentViewLabel, savedViewsAPI } from "@/lib/savedViews";
import { trackTool } from "@/lib/analytics";

/**
 * "Save this view" on a tool page (2026-12-02): the page as the reader has
 * set it up (its filters are in the address) goes on their dashboard's
 * Saved views. A visitor with no session is asked to sign up and the view
 * is saved after, as a Watch is (lib/pendingAction `save_view`,
 * components/PendingActions.tsx).
 */
export default function SaveViewButton({
  tool,
  title,
}: {
  tool: string;
  title: string;
}) {
  const { accessToken } = useAuth();
  const { openRegister } = useAuthModal();
  const [state, setState] = useState<"idle" | "busy" | "saved" | "error">(
    "idle",
  );
  const [message, setMessage] = useState<string | null>(null);

  useEffect(() => {
    if (state !== "saved" && state !== "error") return;
    const t = setTimeout(() => {
      setState("idle");
      setMessage(null);
    }, 4000);
    return () => clearTimeout(t);
  }, [state]);

  const save = async () => {
    const view = currentView();
    // The title says which tool and, where the tool has named what it
    // shows (a company, the filters), which view of it.
    const named = currentViewLabel();
    const label = named
      ? `${title}: ${named}`
      : view.includes("?")
        ? `${title} (filtered)`
        : title;
    if (!accessToken) {
      savePendingAction({ kind: "save_view", view, title: label, tool });
      trackTool("save_view", { tool, signed_in: 0 });
      openRegister();
      return;
    }
    setState("busy");
    try {
      await savedViewsAPI.save({ path: view, title: label, tool });
      trackTool("save_view", { tool, signed_in: 1 });
      setState("saved");
      setMessage("Saved to your dashboard.");
    } catch (e) {
      setState("error");
      setMessage(e instanceof Error && e.message ? e.message : "Not saved.");
    }
  };

  return (
    <span className="inline-flex flex-col items-center gap-1">
      <button
        type="button"
        onClick={save}
        disabled={state === "busy"}
        className="inline-flex min-h-11 items-center gap-1.5 rounded-lg px-3 text-sm text-slate-300 transition-colors hover:text-gold-300 disabled:opacity-60 lg:min-h-9"
      >
        {state === "saved" ? (
          <BookmarkCheck className="h-4 w-4 text-gold-300" aria-hidden="true" />
        ) : (
          <Bookmark className="h-4 w-4" aria-hidden="true" />
        )}
        Save this view
      </button>
      <span aria-live="polite" className="text-xs text-slate-400">
        {message}
      </span>
    </span>
  );
}
