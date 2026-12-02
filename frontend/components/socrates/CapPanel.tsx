"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { Check } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { BETA_FREE_ACCESS } from "@/lib/beta";
import {
  capHeadline,
  reminderLine,
  resetLine,
  type KeptQuestion,
} from "@/lib/capCopy";
import type { ReminderState } from "@/lib/quota";

interface CapPanelProps {
  /** The day's limit ("three"). */
  limit: number;
  /** When the count turns over on this device's clock, ms since the epoch;
   *  null if unknown. The countdown runs to it. */
  resetsAt: number | null;
  /** That moment as the server names it: the time shown "where you are". */
  resetsClock: number | null;
  kept: KeptQuestion | null;
  reminder: ReminderState | null;
  onRemind: () => Promise<void>;
  onCancelReminder: () => Promise<void>;
  /** The free tier outside the beta: a paid plan is the other way on. */
  canUpgrade: boolean;
  /** "Tell me when unlimited questions are available" was pressed. */
  unlimitedInterest: boolean;
  onAskForUnlimited: () => Promise<void>;
}

/** The time, refreshed often enough for a countdown in minutes. */
function useNow(stepMs: number): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), stepMs);
    return () => clearInterval(t);
  }, [stepMs]);
  return now;
}

/** `at` on the reader's own clock ("9:00 PM"), or null when that is
 *  midnight: they are on Toronto's time and "midnight" says it. */
function localClock(at: number | null): string | null {
  if (at == null) return null;
  const d = new Date(at);
  if (d.getHours() === 0 && d.getMinutes() === 0) return null;
  return d.toLocaleTimeString(undefined, {
    hour: "numeric",
    minute: "2-digit",
  });
}

/**
 * What stands where the question box was once the day's questions are
 * used: when they are back, on the reader's own clock, the question that
 * is kept for then, and one thing to press, an email when they are back.
 *
 * It replaces a gold strip ("He returns after midnight") over a disabled
 * box, which together took about 200px of a phone's pop-up and offered
 * nothing to do (lib/capCopy.ts has what was measured).
 */
export default function CapPanel({
  limit,
  resetsAt,
  resetsClock,
  kept,
  reminder,
  onRemind,
  onCancelReminder,
  canUpgrade,
  unlimitedInterest,
  onAskForUnlimited,
}: CapPanelProps) {
  const now = useNow(30_000);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);

  const act = async (run: () => Promise<void>, sorry: string) => {
    if (busy) return;
    setBusy(true);
    setFailed(null);
    try {
      await run();
    } catch {
      setFailed(sorry);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div data-testid="cap-panel" role="status" className="px-0.5 py-1">
      <p className="text-[15px] font-semibold text-white">
        {capHeadline(limit)}
      </p>
      <p className="mt-0.5 text-sm leading-relaxed text-slate-300">
        {resetLine(limit, resetsAt, now, localClock(resetsClock))}
      </p>
      {kept && (
        <p
          data-testid="cap-kept"
          className="mt-2 line-clamp-2 text-sm leading-relaxed text-slate-400"
        >
          Kept for then:{" "}
          <span className="text-slate-200">&ldquo;{kept.question}&rdquo;</span>
        </p>
      )}
      <div className="mt-3 flex flex-col gap-2 sm:flex-row sm:items-center">
        {reminder ? (
          /* One row: the tick, the line (which wraps), Cancel at its end.
             As three wrapping items it stood 100px tall on a phone. */
          <p
            data-testid="cap-reminder-set"
            className="flex min-h-11 w-full items-center gap-2 text-sm leading-snug text-gold-300"
          >
            <Check className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span className="min-w-0 flex-1">
              {reminderLine(reminder.dueDate)}
            </span>
            <button
              type="button"
              disabled={busy}
              onClick={() =>
                act(onCancelReminder, "Could not cancel it. Try again.")
              }
              className="min-h-11 shrink-0 px-2 text-slate-400 underline-offset-2 transition-colors hover:text-gold-300 hover:underline disabled:opacity-60"
            >
              Cancel
            </button>
          </p>
        ) : (
          <Button
            variant="primary"
            disabled={busy}
            onClick={() => act(onRemind, "Could not set it. Try again.")}
            data-testid="cap-remind"
          >
            Email me when I can ask again
          </Button>
        )}
        {canUpgrade && !BETA_FREE_ACCESS && (
          <Link href="/pricing">
            <Button variant="secondary" size="sm">
              Upgrade
            </Button>
          </Link>
        )}
        {/* During the beta there is no plan to buy: the same slot counts
            who wants more than three a day (2026-12-02), the demand the
            paid tier waits on. */}
        {BETA_FREE_ACCESS &&
          (unlimitedInterest ? (
            <p
              data-testid="cap-unlimited-noted"
              className="flex min-h-11 items-center gap-2 text-sm leading-snug text-slate-300"
            >
              <Check
                className="h-4 w-4 shrink-0 text-gold-300"
                aria-hidden="true"
              />
              You&apos;ll hear when unlimited questions are available.
            </p>
          ) : (
            <Button
              variant="secondary"
              size="sm"
              disabled={busy}
              onClick={() =>
                act(onAskForUnlimited, "Could not note it. Try again.")
              }
              data-testid="cap-unlimited"
            >
              Tell me when unlimited is available
            </Button>
          ))}
      </div>
      {failed && (
        <p role="alert" className="mt-1 text-xs text-red-300">
          {failed}
        </p>
      )}
    </div>
  );
}
