"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { X } from "lucide-react";
import { savedViewsAPI, type SavedView } from "@/lib/savedViews";
import { trackDashboard } from "@/lib/analytics";

/**
 * The member's saved tool views on the dashboard (2026-12-02): each a tool
 * page as they set it up, opened with one click. Renders nothing until one
 * is saved ("Save this view" on every tool page).
 */
export default function SavedViews() {
  const [views, setViews] = useState<SavedView[] | null>(null);

  useEffect(() => {
    let live = true;
    savedViewsAPI
      .list()
      .then((r) => {
        if (live) setViews(r.results);
      })
      .catch(() => {
        if (live) setViews([]);
      });
    return () => {
      live = false;
    };
  }, []);

  if (!views || views.length === 0) return null;

  const remove = async (id: number) => {
    const before = views;
    setViews(views.filter((v) => v.id !== id));
    try {
      await savedViewsAPI.remove(id);
    } catch {
      setViews(before);
    }
  };

  return (
    <section
      aria-labelledby="saved-views-title"
      className="glass-card mb-8 rounded-2xl border border-slate-700/60 p-5 sm:p-6"
    >
      <h2 id="saved-views-title" className="text-lg font-semibold text-white">
        Saved views
      </h2>
      <ul className="mt-3 divide-y divide-slate-800">
        {views.map((v) => (
          <li key={v.id} className="flex min-h-11 items-center gap-2">
            <Link
              href={v.path}
              onClick={() =>
                trackDashboard("panel_click", {
                  panel: "saved_view",
                  tool: v.tool,
                })
              }
              className="min-w-0 flex-1 truncate py-2 text-sm text-slate-200 hover:text-gold-400"
            >
              {v.title}
            </Link>
            <button
              type="button"
              onClick={() => remove(v.id)}
              aria-label={`Remove ${v.title}`}
              className="inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-lg text-slate-500 hover:text-rose-300 lg:h-9 lg:w-9"
            >
              <X className="h-4 w-4" aria-hidden="true" />
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}
