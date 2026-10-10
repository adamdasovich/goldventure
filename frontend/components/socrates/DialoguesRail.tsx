"use client";

import { useEffect, useState } from "react";
import { MessageSquarePlus, Trash2 } from "lucide-react";
import { socratesAPI, type SocratesDialogueRow } from "@/lib/api";

interface DialoguesRailProps {
  activeId: number | null;
  /** Bumped by the conversation when a dialogue is created or deleted. */
  version: number;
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
  activeId,
  version,
  signedIn,
  onOpen,
  onNew,
  onDelete,
  className = "",
}: DialoguesRailProps) {
  const [rows, setRows] = useState<SocratesDialogueRow[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [busy, setBusy] = useState<number | null>(null);

  useEffect(() => {
    if (!signedIn) {
      setRows([]);
      setLoaded(true);
      return;
    }
    let cancelled = false;
    socratesAPI
      .listDialogues()
      .then((r) => {
        if (!cancelled) setRows(r.results ?? []);
      })
      .catch(() => {
        if (!cancelled) setRows([]);
      })
      .finally(() => {
        if (!cancelled) setLoaded(true);
      });
    return () => {
      cancelled = true;
    };
  }, [signedIn, version]);

  const remove = async (id: number) => {
    if (!window.confirm("Delete this dialogue? Socrates forgets it entirely."))
      return;
    setBusy(id);
    try {
      await onDelete(id);
      setRows((prev) => prev.filter((r) => r.id !== id));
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
            {rows.map((r) => (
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
          </ul>
        )}
      </div>
    </nav>
  );
}
