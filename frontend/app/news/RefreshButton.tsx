"use client";

import { useRouter } from "next/navigation";
import { useTransition } from "react";
import { RefreshCw } from "lucide-react";
import { refreshNews } from "./actions";

/** Same control as the homepage feed's Refresh; this page is server-rendered
 *  so it purges the cache through a server action, then re-renders. */
export default function RefreshButton() {
  const router = useRouter();
  const [pending, startTransition] = useTransition();

  const handleRefresh = () => {
    startTransition(async () => {
      await refreshNews();
      router.refresh();
    });
  };

  return (
    <button
      type="button"
      onClick={handleRefresh}
      disabled={pending}
      className="inline-flex items-center gap-1 px-3 py-2.5 min-h-11 text-sm text-slate-400 hover:text-gold-400 transition-colors disabled:opacity-50"
    >
      <RefreshCw className={`w-4 h-4 ${pending ? "animate-spin" : ""}`} />
      Refresh
    </button>
  );
}
