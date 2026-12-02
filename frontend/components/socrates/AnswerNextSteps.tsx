"use client";

import { useState } from "react";
import { Check, Eye } from "lucide-react";
import WatchButton from "@/components/WatchButton";
import { Button } from "@/components/ui/Button";
import { isWatchlistLoaded, useWatchMany } from "@/hooks/useWatch";
import { trackSocrates } from "@/lib/analytics";

/**
 * Under the latest answer, before the cap (2026-12-02, the growth review):
 * the step that turns a first question into a reason to come back.
 *
 * - Watch. Of the 35 accounts opened Nov 3-26, 14 asked Socrates something
 *   and 4 watched a company; the briefing, the Saturday email and the alerts
 *   all start from a watchlist. An answer about one company offers "Watch
 *   {company}"; an answer that links several by name offers "Watch these
 *   N". Only while the reader watches fewer than WATCH_PROMPT_BELOW
 *   companies: past that they know where the star is. CapActions keeps its
 *   own Watch at the cap.
 * - Publish consent. 0 of 49 readers' dialogues had it on (2026-11-22): the
 *   switch sits in the full page's menu. Asked once per browser, under a
 *   sourced answer of a saved dialogue, and only where no Watch is offered,
 *   so an answer never carries both. The editor still publishes each one by
 *   hand (core/socrates_publishing.py); this only widens what he can pick.
 */

export const WATCH_PROMPT_BELOW = 5;
export const CONSENT_ASKED_KEY = "jmi_publish_consent_asked";

export function consentAlreadyAsked(): boolean {
  try {
    return Boolean(localStorage.getItem(CONSENT_ASKED_KEY));
  } catch {
    return true; // no storage: it would ask under every answer
  }
}

function markConsentAsked() {
  try {
    localStorage.setItem(CONSENT_ASKED_KEY, "1");
  } catch {
    /* asked; storage is the browser's to keep */
  }
}

interface Props {
  surface: string;
  /** The one company the answer is about. */
  company: { id: number; name: string } | null;
  /** The companies an answer about several links (lib/capCopy). */
  companies: { id: number; name: string }[];
  /** The consent prompt may show (saved dialogue, sourced answer, consent
   *  off, not the editor's own account). */
  consentEligible: boolean;
  onConsent: (on: boolean) => Promise<void>;
}

export default function AnswerNextSteps({
  surface,
  company,
  companies,
  consentEligible,
  onConsent,
}: Props) {
  const many = useWatchMany("first_answer");
  const watched = many.watchedIds;
  const [addedMany, setAddedMany] = useState<number | null>(null);
  const [consentState, setConsentState] = useState<
    "idle" | "busy" | "allowed" | "declined" | "failed"
  >("idle");
  // Decided when the answer arrives (this mounts with it), so pressing a
  // button never makes the row vanish before its own "done" shows: the
  // watchlist as it stood then, and whether consent was asked before.
  const [atMount] = useState<Set<number> | null>(() =>
    isWatchlistLoaded() ? new Set(watched) : null,
  );
  const [askedBefore] = useState(consentAlreadyAsked);

  const before = atMount ?? watched;
  const watchlistSmall =
    many.signedIn &&
    (atMount !== null || isWatchlistLoaded()) &&
    before.size < WATCH_PROMPT_BELOW;
  const unwatched = companies.filter((c) => !before.has(c.id));
  const showOne = watchlistSmall && company !== null && !before.has(company.id);
  const showMany = watchlistSmall && !company && unwatched.length >= 2;
  const consentOpen =
    consentState === "idle"
      ? consentEligible && !askedBefore
      : consentState !== "declined";
  const showConsent = !showOne && !showMany && consentOpen;

  if (!showOne && !showMany && !showConsent) return null;

  const consent = async (on: boolean) => {
    markConsentAsked();
    trackSocrates("consent_prompt", { surface, on: on ? 1 : 0 });
    if (!on) {
      setConsentState("declined");
      return;
    }
    setConsentState("busy");
    try {
      await onConsent(true);
      setConsentState("allowed");
    } catch {
      setConsentState("failed");
    }
  };

  return (
    <div data-testid="answer-next-steps" className="mt-2 space-y-1">
      {showOne && company && (
        <div className="flex min-h-11 flex-wrap items-center gap-x-3 gap-y-1 px-2">
          <WatchButton
            companyId={company.id}
            companyName={company.name}
            surface="first_answer"
            withName
            className="min-h-11 lg:min-h-9"
          />
          <span className="text-xs text-slate-500">
            Its news, financings and filings in your briefing.
          </span>
        </div>
      )}

      {showMany &&
        (addedMany !== null ? (
          <p className="flex min-h-11 items-center gap-2 px-2 text-sm text-gold-300">
            <Check className="h-4 w-4 shrink-0" aria-hidden="true" />
            Watching {addedMany} more{" "}
            {addedMany === 1 ? "company" : "companies"}. Your briefing follows
            them.
          </p>
        ) : (
          <div className="flex flex-col gap-1 px-2 py-1 sm:flex-row sm:items-center sm:gap-3">
            <Button
              variant="secondary"
              size="sm"
              disabled={many.busy}
              onClick={async () =>
                setAddedMany(
                  await many.watchAll(
                    unwatched.filter((c) => !watched.has(c.id)),
                  ),
                )
              }
              data-testid="answer-watch-many"
              className="shrink-0"
            >
              <Eye className="mr-1.5 h-4 w-4" aria-hidden="true" />
              Watch these {unwatched.length}
            </Button>
            <span className="line-clamp-2 text-xs leading-relaxed text-slate-500">
              {unwatched.map((c) => c.name).join(", ")}
            </span>
          </div>
        ))}

      {showConsent &&
        (consentState === "allowed" ? (
          <p className="flex min-h-11 items-center gap-2 px-2 text-sm text-gold-300">
            <Check className="h-4 w-4 shrink-0" aria-hidden="true" />
            Thank you. The editor may publish it; you can switch it off in the
            dialogue&apos;s menu.
          </p>
        ) : (
          <div
            data-testid="consent-prompt"
            className="rounded-lg border border-slate-700/70 bg-slate-800/40 px-3 py-2.5"
          >
            <p className="text-sm text-slate-200">
              Other investors may have the same question. Allow the editor to
              publish this dialogue?
            </p>
            <p className="mt-0.5 text-xs leading-relaxed text-slate-500">
              Your name and account are never shown. He reads every dialogue
              before publishing, and you can take the page down at any time.
            </p>
            <div className="mt-2 flex flex-wrap gap-2">
              <Button
                variant="secondary"
                size="sm"
                disabled={consentState === "busy"}
                onClick={() => consent(true)}
              >
                Allow
              </Button>
              <button
                type="button"
                disabled={consentState === "busy"}
                onClick={() => consent(false)}
                className="min-h-11 px-2 text-sm text-slate-400 underline-offset-2 hover:text-gold-300 hover:underline lg:min-h-9"
              >
                Not this one
              </button>
            </div>
            {consentState === "failed" && (
              <p role="alert" className="mt-1 text-xs text-red-300">
                Could not save it. The dialogue&apos;s menu has the same switch.
              </p>
            )}
          </div>
        ))}
    </div>
  );
}
