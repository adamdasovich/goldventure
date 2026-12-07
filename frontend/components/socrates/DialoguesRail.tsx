"use client";

import { useState } from "react";
import { ChevronDown, History, MessageSquarePlus, Trash2 } from "lucide-react";
import type { SocratesDialogueRow } from "@/lib/api";

/** Rows shown before "All dialogues" is pressed. */
const RECENT = 3;

interface DialoguesRailProps {
  /** The caller's dialogues; the page fetches them once and hands them to
   *  every rail it renders (the desktop column and the phone drawer). */
  rows: SocratesDialogueRow[];
  loaded: boolean;
  activeId: number | null;
  signedIn: boolean;
  onOpen: (id: number) => void;
  onNew: () => void;
  onDelete: (id: number) => Promise<void>;
  className?: string;
}

function when(iso: string) {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const days = (Date.now() - d.getTime()) / 86_400_000;
  if (days < 1)
    return d.toLocaleTimeString(undefined, {
      hour: "numeric",
      minute: "2-digit",
    });
  if (days < 7) return d.toLocaleDateString(undefined, { weekday: "short" });
  return d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

/**
 * Saved conversations. "Dialogues", because they are with Socrates and
 * because the word is exactly right: a dialogue is a question, an answer,
 * and the next question the answer provoked.
 */
export default function DialoguesRail({
  rows,
  loaded,
  activeId,
  signedIn,
  onOpen,
  onNew,
  onDelete,
  className = "",
}: DialoguesRailProps) {
  const [busy, setBusy] = useState<number | null>(null);
  const [showAll, setShowAll] = useState(false);

  /* The three most recent, plus the open one if it is older than those (a
     ?dialogue= link to an old dialogue), so the active row is never hidden. */
  const recent = rows.slice(0, RECENT);
  const active = rows.find((r) => r.id === activeId);
  if (active && !recent.includes(active)) recent.push(active);
  /* And every dialogue the editor has asked to publish (2026-12-07): the
     request is shown nowhere but on its row and over its conversation, and
     asking does not move a dialogue up the list. */
  for (const r of rows) {
    if (r.publish_requested && !recent.includes(r)) recent.push(r);
  }
  const shown = showAll ? rows : recent;
  const hidden = rows.length - recent.length;

  const remove = async (id: number) => {
    if (!window.confirm("Delete this dialogue? Socrates forgets it entirely."))
      return;
    setBusy(id);
    try {
      await onDelete(id);
    } finally {
      setBusy(null);
    }
  };

  return (
    <nav aria-label="Dialogues" className={`flex flex-col ${className}`}>
      <div className="flex items-center justify-between px-1 pb-2">
        <h2 className="font-mono text-[11px] uppercase tracking-widest text-slate-400">
          Dialogues
        </h2>
        <button
          type="button"
          onClick={onNew}
          className="inline-flex min-h-9 items-center gap-1.5 rounded-lg border border-gold-500/40 px-2.5 py-1 text-xs font-medium text-gold-300 transition-colors hover:bg-gold-500/10"
        >
          <MessageSquarePlus className="h-3.5 w-3.5" />
          New
        </button>
      </div>
      <div className="flex-1 overflow-y-auto">
        {!signedIn ? (
          <p className="px-2 py-3 text-xs leading-relaxed text-slate-500">
            Sign in and your dialogues are kept here, so you can pick one up
            where you left it.
          </p>
        ) : !loaded ? (
          <p className="px-2 py-3 text-xs text-slate-500">Loading…</p>
        ) : rows.length === 0 ? (
          <p className="px-2 py-3 text-xs leading-relaxed text-slate-500">
            No dialogues yet. The first question starts one.
          </p>
        ) : (
          <ul className="space-y-0.5">
            {shown.map((r) => (
              <li key={r.id} className="group relative">
                <button
                  type="button"
                  onClick={() => onOpen(r.id)}
                  className={`block w-full rounded-lg px-2.5 py-2 pr-9 text-left transition-colors ${
                    r.id === activeId
                      ? "bg-gold-500/10 text-gold-200"
                      : "text-slate-300 hover:bg-slate-800/70"
                  }`}
                >
                  <span className="block truncate text-sm">
                    {r.title || "Untitled dialogue"}
                  </span>
                  <span className="block truncate text-[11px] text-slate-500">
                    {/* The editor has asked to publish this dialogue and
                        it is not answered yet (the banner over it says
                        what). First on the line: the line is cut at its
                        end, and a long company name would cut this off. */}
                    {r.publish_requested && (
                      <>
                        <span
                          aria-hidden="true"
                          className="mr-1 inline-block h-1.5 w-1.5 rounded-full bg-gold-400 align-middle"
                        />
                        <span className="text-gold-300">request</span>
                        {" · "}
                      </>
                    )}
                    {r.company ? `${r.company.name} · ` : ""}
                    {when(r.updated_at)}
                    {r.is_public ? " · published" : ""}
                  </span>
                </button>
                <button
                  type="button"
                  aria-label="Delete dialogue"
                  disabled={busy === r.id}
                  onClick={() => remove(r.id)}
                  className="absolute right-1 top-1/2 -translate-y-1/2 rounded-md p-1.5 text-slate-600 opacity-0 transition-opacity hover:text-red-400 group-hover:opacity-100 focus:opacity-100 disabled:opacity-40"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              </li>
            ))}
            {hidden > 0 && (
              <li className="pt-1">
                <button
                  type="button"
                  onClick={() => setShowAll((s) => !s)}
                  aria-expanded={showAll}
                  className="flex min-h-10 w-full items-center gap-2 rounded-lg border border-dashed border-slate-700 px-2.5 py-2 text-left text-xs font-medium text-slate-400 transition-colors hover:border-gold-500/40 hover:bg-gold-500/5 hover:text-gold-300"
                >
                  {showAll ? (
                    <ChevronDown className="h-3.5 w-3.5 shrink-0 rotate-180" />
                  ) : (
                    <History className="h-3.5 w-3.5 shrink-0" />
                  )}
                  <span className="min-w-0 flex-1 truncate">
                    {showAll
                      ? "Show recent only"
                      : `All dialogues (${rows.length})`}
                  </span>
                </button>
              </li>
            )}
          </ul>
        )}
      </div>
    </nav>
  );
}
