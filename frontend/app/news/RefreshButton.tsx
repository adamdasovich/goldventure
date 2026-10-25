"use client";

import { useRouter } from "next/navigation";
import { useState, useTransition } from "react";
import { RefreshCw } from "lucide-react";
import { refreshNews } from "./actions";

/** Same control as the homepage feed's Refresh; this page is server-rendered
 *  so it purges the cache through a server action, then re-renders. */
export default function RefreshButton() {
  const router = useRouter();
  const [pending, startTransition] = useTransition();
  // The action skips a refresh that ran within the last minute (rate limit);
  // the page is then at most a minute old, and the note says so.
  const [skipped, setSkipped] = useState(false);

  const handleRefresh = () => {
    startTransition(async () => {
      const ran = await refreshNews();
      setSkipped(!ran);
      router.refresh();
    });
  };

  return (
    <span className="inline-flex items-center gap-2">
      <button
        type="button"
        onClick={handleRefresh}
        disabled={pending}
        className="inline-flex items-center gap-1 px-3 py-2.5 min-h-11 text-sm text-slate-400 hover:text-gold-400 transition-colors disabled:opacity-50"
      >
        <RefreshCw className={`w-4 h-4 ${pending ? "animate-spin" : ""}`} />
        Refresh
      </button>
      {skipped && !pending && (
        <span className="text-xs text-slate-500">refreshed a moment ago</span>
      )}
    </span>
  );
}
