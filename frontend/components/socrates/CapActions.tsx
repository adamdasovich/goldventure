"use client";

import { useState } from "react";
import { CalendarClock, Check } from "lucide-react";
import WatchButton from "@/components/WatchButton";
import { ApiError } from "@/lib/api";

interface CapActionsProps {
  /** The conversation's first question, which the Saturday re-ask asks
   *  again; null when the conversation is not saved (nothing to re-ask). */
  saturdayQuestion: string | null;
  saturdayOn: boolean;
  onSaturday: (on: boolean) => Promise<void>;
  /** The one company the answer is about, if it is about one. */
  company: { id: number; name: string } | null;
}

/**
 * Under the day's last answer: two things a reader with no question left
 * can still set going. Both existed and neither was offered here: "Ask
 * this every Saturday" sat in the full page's menu, switched on by nobody
 * in its first three weeks, and its answer is mailed only with the
 * Saturday email on, which 6 of 179 accounts had (2026-11-27). So the
 * button says what it does, by email, and one tap switches both on; the
 * words on it are the consent.
 */
export default function CapActions({
  saturdayQuestion,
  saturdayOn,
  onSaturday,
  company,
}: CapActionsProps) {
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);

  if (!saturdayQuestion && !company) return null;

  const saturday = async (on: boolean) => {
    if (busy) return;
    setBusy(true);
    setFailed(null);
    try {
      await onSaturday(on);
    } catch (e) {
      // The server's own words for its one refusal (three Saturday
      // questions at most).
      setFailed(
        e instanceof ApiError && e.status === 400
          ? e.message
          : "Could not change it. Try again.",
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <div data-testid="cap-actions" className="mt-2 space-y-1">
      {saturdayQuestion &&
        (saturdayOn ? (
          <p
            data-testid="cap-saturday-on"
            className="flex min-h-11 items-center gap-2 rounded-lg px-2 text-sm leading-snug text-gold-300"
          >
            <Check className="h-4 w-4 shrink-0" aria-hidden="true" />
            <span className="min-w-0 flex-1">
              Asked again every Saturday. The answer comes by email.
            </span>
            <button
              type="button"
              disabled={busy}
              onClick={() => saturday(false)}
              className="min-h-11 shrink-0 px-2 text-slate-400 underline-offset-2 transition-colors hover:text-gold-300 hover:underline disabled:opacity-60"
            >
              Turn off
            </button>
          </p>
        ) : (
          <button
            type="button"
            disabled={busy}
            onClick={() => saturday(true)}
            data-testid="cap-saturday"
            className="flex min-h-11 w-full items-start gap-2 rounded-lg px-2 py-2 text-left transition-colors hover:bg-slate-800/60 disabled:cursor-wait disabled:opacity-60"
          >
            <CalendarClock
              className="mt-0.5 h-4 w-4 shrink-0 text-gold-400"
              aria-hidden="true"
            />
            <span className="min-w-0">
              <span className="block text-sm font-medium text-slate-200">
                Ask this every Saturday
              </span>
              <span className="block text-xs leading-relaxed text-slate-500">
                Socrates asks &ldquo;
                <span className="text-slate-400">{saturdayQuestion}</span>
                &rdquo; again each Saturday morning and emails you the answer.
                It counts as one of that day&rsquo;s questions.
              </span>
            </span>
          </button>
        ))}
      {failed && (
        <p role="alert" className="px-2 text-xs text-red-300">
          {failed}
        </p>
      )}
      {company && (
        <div className="flex min-h-11 items-center px-2">
          <WatchButton
            companyId={company.id}
            companyName={company.name}
            surface="socrates_cap"
            withName
            className="min-h-11 lg:min-h-9"
          />
        </div>
      )}
    </div>
  );
}
