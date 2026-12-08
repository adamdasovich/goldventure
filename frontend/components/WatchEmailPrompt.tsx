"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useAuth } from "@/contexts/AuthContext";
import { dashboardAPI } from "@/lib/api";
import {
  notificationsAPI,
  type EmailWeekPreview as Preview,
} from "@/lib/accountApi";
import { trackWatch } from "@/lib/analytics";
import { WATCH_ADDED_EVENT, type WatchAddedDetail } from "@/hooks/useWatch";
import { useAnyDialogOpen } from "@/components/ui/Modal";
import EmailWeekPreview from "@/components/EmailWeekPreview";

const DISMISSED_KEY = "jmi-watch-email-prompt";
/* "Watch all" adds a metal's list one company at a time: one offer for the
   whole burst, its preview read after the last add. */
const BURST_MS = 700;
const DONE_CLOSE_MS = 4000;

/** Fired after the Saturday email is switched on here, so a dashboard open
 *  in the same tab shows its switch on without a reload. */
export const BRIEFING_EMAIL_ENABLED_EVENT = "jmi:briefing-email-enabled";
/** The same for the evening alerts digest (Start here's switch). */
export const ALERTS_EMAIL_ENABLED_EVENT = "jmi:alerts-email-enabled";

type Email = "saturday" | "alerts";

interface Offer {
  first: WatchAddedDetail;
  /** Companies added in the burst that opened the offer. */
  added: number;
  saturdayOn: boolean;
  alertsOn: boolean;
  /** Null when the preview could not be read: the offer shows without it. */
  preview: Preview | null;
}

const ALERTS_LINE =
  "one email the evening a release, a financing or a new report is recorded at them. Nothing on a quiet day.";

/**
 * The email offer made when a reader watches a company: the point where
 * the emails have something in them. Since 2026-12-08 both emails are on
 * for new accounts (the owner's decision; the sign-up form says so), so
 * this reaches only an account that has one or both off, and offers what
 * is off.
 *
 * Since 2026-12-08 it opens on the past seven days at the reader's watched
 * companies (components/EmailWeekPreview.tsx) and offers each email as its
 * own one-click choice: "Send me this on Saturdays" and "Evening alerts".
 * Taking one offers the other, again as its own click. Until then the
 * evening digest was an unticked box under the Saturday button, so it
 * could only be had with the Saturday email: 0 of 193 readers had it on,
 * and 1 of the 10 accounts opened Dec 2 to Dec 8 switched any email on
 * while 5 of them watched five companies or more.
 *
 * Asked once per browser: "Not now" or any choice is remembered.
 */
export default function WatchEmailPrompt() {
  const { accessToken } = useAuth();
  const [offer, setOffer] = useState<Offer | null>(null);
  const [state, setState] = useState<"ask" | "saving" | "error">("ask");
  const [took, setTook] = useState<Email[]>([]);
  const dialogOpen = useAnyDialogOpen();
  const bothOn = useRef(false);
  const showing = useRef(false);
  const shownTracked = useRef(false);
  const burst = useRef<{ first: WatchAddedDetail; added: number } | null>(null);
  const timer = useRef<number | null>(null);

  useEffect(() => {
    showing.current = offer !== null;
  }, [offer]);

  useEffect(() => {
    const load = () => {
      timer.current = null;
      const b = burst.current;
      burst.current = null;
      if (!b) return;
      /* The session's flags are a snapshot from sign-in; the dashboard,
         Start here or the settings page may have changed them since. Ask
         the server, with the preview, once per burst. */
      Promise.all([
        notificationsAPI.get(),
        notificationsAPI.preview().catch(() => null),
      ])
        .then(([s, preview]) => {
          if (s.email_briefing_enabled && s.email_alerts_enabled) {
            bothOn.current = true;
            return;
          }
          /* A reader who turned the Friday email off (its unsubscribe, the
             unsubscribe-all link or the switch) has said no to email: no
             offer for them (the owner, 2026-12-08). */
          if (s.email_weekly_industry_report_enabled === false) {
            bothOn.current = true;
            return;
          }
          shownTracked.current = false;
          setTook([]);
          setState("ask");
          setOffer({
            first: b.first,
            added: b.added,
            saturdayOn: s.email_briefing_enabled,
            alertsOn: s.email_alerts_enabled === true,
            preview,
          });
        })
        .catch(() => {
          /* unknown: do not interrupt the reader with a maybe-wrong offer */
        });
    };
    const onAdded = (e: Event) => {
      const detail = (e as CustomEvent<WatchAddedDetail>).detail;
      if (!accessToken || bothOn.current || showing.current) return;
      try {
        if (localStorage.getItem(DISMISSED_KEY)) return;
      } catch {
        /* storage blocked: ask anyway */
      }
      burst.current = burst.current
        ? { ...burst.current, added: burst.current.added + 1 }
        : { first: detail, added: 1 };
      if (timer.current !== null) window.clearTimeout(timer.current);
      timer.current = window.setTimeout(load, BURST_MS);
    };
    window.addEventListener(WATCH_ADDED_EVENT, onAdded);
    return () => {
      window.removeEventListener(WATCH_ADDED_EVENT, onAdded);
      if (timer.current !== null) window.clearTimeout(timer.current);
    };
  }, [accessToken]);

  // Held while a dialog is open (the Socrates pop-up, the watchlist picker):
  // drawn under its overlay it showed blurred and could not be used, so it
  // appears the moment the dialog closes instead (owner, 2026-12-02).
  // "Shown" is counted when it is drawn, not when it was decided.
  const visible = offer !== null && !dialogOpen;
  useEffect(() => {
    if (!visible || !offer || shownTracked.current) return;
    shownTracked.current = true;
    trackWatch("email_prompt_shown", {
      company_id: offer.first.companyId,
      added: offer.added,
      active: offer.preview ? offer.preview.active : -1,
      offer: offer.saturdayOn ? "alerts" : offer.alertsOn ? "saturday" : "both",
    });
  }, [visible, offer]);

  if (!offer || !visible) return null;

  const remember = () => {
    try {
      localStorage.setItem(DISMISSED_KEY, "1");
    } catch {
      /* asked again next time */
    }
  };

  const saturday = offer.saturdayOn || took.includes("saturday");
  const alerts = offer.alertsOn || took.includes("alerts");
  const saving = state === "saving";

  const turnOn = async (email: Email) => {
    if (!accessToken) return;
    const second = took.length > 0;
    setState("saving");
    try {
      if (email === "saturday") {
        await dashboardAPI.setBriefingEmail(true, accessToken);
        window.dispatchEvent(new Event(BRIEFING_EMAIL_ENABLED_EVENT));
      } else {
        await notificationsAPI.update({ email_alerts_enabled: true });
        window.dispatchEvent(new Event(ALERTS_EMAIL_ENABLED_EVENT));
      }
      trackWatch(second ? "email_prompt_second" : "email_prompt_accept", {
        company_id: offer.first.companyId,
        email,
      });
      remember();
      const nowTook = [...took, email];
      setTook(nowTook);
      setState("ask");
      const both =
        (offer.saturdayOn || nowTook.includes("saturday")) &&
        (offer.alertsOn || nowTook.includes("alerts"));
      if (both) {
        bothOn.current = true;
        window.setTimeout(() => setOffer(null), DONE_CLOSE_MS);
      }
    } catch {
      setState("error");
    }
  };

  const dismiss = () => {
    trackWatch("email_prompt_dismiss", {
      company_id: offer.first.companyId,
      stage: took.length ? "second" : "first",
    });
    remember();
    setOffer(null);
  };

  const title =
    offer.added > 1
      ? `${offer.added} companies added to your watchlist.`
      : offer.first.companyName
        ? `${offer.first.companyName} is on your watchlist.`
        : "Added to your watchlist.";
  const hasPreview = !!offer.preview && offer.preview.watched > 0;
  const errorLine = state === "error" && (
    <p className="mt-2 text-xs text-red-300">
      That did not save. Try again, or use{" "}
      <Link
        href="/account/notifications"
        className="text-gold-400 hover:text-gold-300"
      >
        notification settings
      </Link>
      .
    </p>
  );
  const primary =
    "inline-flex min-h-11 items-center rounded-lg bg-gold-500 px-4 text-sm font-semibold text-slate-950 transition-colors hover:bg-gold-400 disabled:opacity-60";
  const secondary =
    "inline-flex min-h-11 items-center rounded-lg border border-gold-500/50 px-4 text-sm font-semibold text-gold-300 transition-colors hover:bg-gold-500/10 disabled:opacity-60";
  const quiet =
    "inline-flex min-h-11 items-center rounded-lg px-3 text-sm text-slate-400 transition-colors hover:text-slate-200";

  return (
    <div
      role="dialog"
      aria-live="polite"
      aria-label="Watchlist emails"
      data-testid="watch-email-prompt"
      className="fixed bottom-[calc(1rem+env(safe-area-inset-bottom))] left-4 z-50 max-h-[calc(100dvh-2rem)] w-[min(24rem,calc(100vw-2rem))] overflow-y-auto rounded-xl border border-gold-500/40 bg-slate-900/95 p-4 shadow-2xl shadow-black/60 backdrop-blur animate-slide-in-up"
    >
      {took.length > 0 ? (
        <>
          <p className="text-sm text-slate-200">
            {saturday && alerts
              ? "Done: Saturday mornings, and an email the evening something is recorded at them."
              : took[0] === "saturday"
                ? "Done: your watchlist arrives Saturday mornings."
                : "Done: an email the evening something is recorded at them."}
          </p>
          {!(saturday && alerts) && (
            <>
              <p className="mt-2 text-sm leading-relaxed text-slate-300">
                {saturday
                  ? `Evening alerts too? ${ALERTS_LINE.charAt(0).toUpperCase()}${ALERTS_LINE.slice(1)}`
                  : "The Saturday email too? The week at your companies, in one email."}
              </p>
              {errorLine}
              <div className="mt-3 flex flex-wrap gap-2">
                <button
                  type="button"
                  onClick={() => turnOn(saturday ? "alerts" : "saturday")}
                  disabled={saving}
                  className={secondary}
                >
                  {saving
                    ? "Saving…"
                    : saturday
                      ? "Yes, evenings too"
                      : "Yes, Saturdays too"}
                </button>
                <button type="button" onClick={dismiss} className={quiet}>
                  No thanks
                </button>
              </div>
            </>
          )}
          <p className="mt-2 text-xs text-slate-500">
            Change it any time in{" "}
            <Link
              href="/account/notifications"
              className="text-gold-400 hover:text-gold-300"
            >
              notification settings
            </Link>
            .
          </p>
        </>
      ) : (
        <>
          <p className="text-sm font-semibold text-white">{title}</p>
          {hasPreview && offer.preview ? (
            <EmailWeekPreview preview={offer.preview} className="mt-2" />
          ) : (
            !saturday && (
              <p className="mt-1 text-sm leading-relaxed text-slate-300">
                Get a briefing on your watched companies every Saturday morning:
                price moves, releases, financings and insider trades.
              </p>
            )
          )}
          {saturday && (
            <p className="mt-2 text-sm leading-relaxed text-slate-300">
              Your Saturday email is on. Evening alerts too? {ALERTS_LINE}
            </p>
          )}
          {errorLine}
          <div className="mt-3 flex flex-wrap gap-2">
            {!saturday && (
              <button
                type="button"
                onClick={() => turnOn("saturday")}
                disabled={saving}
                className={primary}
              >
                {saving
                  ? "Saving…"
                  : hasPreview
                    ? "Send me this on Saturdays"
                    : "Email me on Saturdays"}
              </button>
            )}
            {!alerts && (
              <button
                type="button"
                onClick={() => turnOn("alerts")}
                disabled={saving}
                className={saturday ? primary : secondary}
              >
                Evening alerts
              </button>
            )}
            <button type="button" onClick={dismiss} className={quiet}>
              Not now
            </button>
          </div>
          {!saturday && !alerts && (
            <p className="mt-2 text-xs leading-relaxed text-slate-500">
              Evening alerts: {ALERTS_LINE}
            </p>
          )}
        </>
      )}
    </div>
  );
}
