"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useAuth } from "@/contexts/AuthContext";
import { dashboardAPI } from "@/lib/api";
import { notificationsAPI } from "@/lib/accountApi";
import { trackWatch } from "@/lib/analytics";
import { WATCH_ADDED_EVENT, type WatchAddedDetail } from "@/hooks/useWatch";
import { useAnyDialogOpen } from "@/components/ui/Modal";

const DISMISSED_KEY = "jmi-watch-email-prompt";

/** Fired after the Saturday email is switched on here, so a dashboard open
 *  in the same tab shows its switch on without a reload. */
export const BRIEFING_EMAIL_ENABLED_EVENT = "jmi:briefing-email-enabled";

/**
 * The Saturday-briefing offer, made at the moment a reader first watches a
 * company: the point where the email has something in it. The email stays
 * opt-in (CASL); this only asks at the right time instead of hiding the
 * switch inside the dashboard. Answered once per browser: "Not now" is
 * remembered, and accepting turns it on for the account.
 */
export default function WatchEmailPrompt() {
  const { user, accessToken } = useAuth();
  const [company, setCompany] = useState<WatchAddedDetail | null>(null);
  const [state, setState] = useState<"ask" | "saving" | "done" | "error">(
    "ask",
  );
  const [enabledHere, setEnabledHere] = useState(false);
  /* The evening alerts digest, offered beside the Saturday email since
     2026-12-02 (it sends only on a day something happened). Unticked:
     CASL consent is a box the reader ticks, never one ticked for them. */
  const [alertsToo, setAlertsToo] = useState(false);
  const [alertsAlreadyOn, setAlertsAlreadyOn] = useState(false);
  const dialogOpen = useAnyDialogOpen();

  useEffect(() => {
    const onAdded = (e: Event) => {
      const detail = (e as CustomEvent<WatchAddedDetail>).detail;
      if (!accessToken || user?.email_briefing_enabled || enabledHere) return;
      try {
        if (localStorage.getItem(DISMISSED_KEY)) return;
      } catch {
        /* storage blocked: ask anyway */
      }
      /* The session's flag is a snapshot from sign-in; the dashboard
         switch, Start here or the settings page may have turned the email
         on since. Ask the server before offering it (one request, made
         only when the offer would otherwise show). */
      notificationsAPI
        .get()
        .then((s) => {
          if (s.email_briefing_enabled) {
            setEnabledHere(true);
            return;
          }
          setAlertsAlreadyOn(s.email_alerts_enabled === true);
          setAlertsToo(false);
          setCompany(detail);
          setState("ask");
          trackWatch("email_prompt_shown", { company_id: detail.companyId });
        })
        .catch(() => {
          /* unknown: do not interrupt the reader with a maybe-wrong offer */
        });
    };
    window.addEventListener(WATCH_ADDED_EVENT, onAdded);
    return () => window.removeEventListener(WATCH_ADDED_EVENT, onAdded);
  }, [accessToken, user?.email_briefing_enabled, enabledHere]);

  // Held while a dialog is open (the Socrates pop-up, the watchlist picker):
  // drawn under its overlay it showed blurred and could not be used, so it
  // appears the moment the dialog closes instead (owner, 2026-12-02).
  if (!company || dialogOpen) return null;

  const remember = () => {
    try {
      localStorage.setItem(DISMISSED_KEY, "1");
    } catch {
      /* asked again next time */
    }
  };

  const accept = async () => {
    if (!accessToken) return;
    setState("saving");
    try {
      await dashboardAPI.setBriefingEmail(true, accessToken);
      if (alertsToo && !alertsAlreadyOn) {
        // A failure here leaves the Saturday email on, which was asked
        // for too; the settings page has the digest's own switch.
        await notificationsAPI
          .update({ email_alerts_enabled: true })
          .catch(() => undefined);
      }
      trackWatch("email_prompt_accept", {
        company_id: company.companyId,
        alerts: alertsToo && !alertsAlreadyOn ? 1 : 0,
      });
      remember();
      setEnabledHere(true);
      window.dispatchEvent(new Event(BRIEFING_EMAIL_ENABLED_EVENT));
      setState("done");
      window.setTimeout(() => setCompany(null), 4000);
    } catch {
      setState("error");
    }
  };

  const dismiss = () => {
    trackWatch("email_prompt_dismiss", { company_id: company.companyId });
    remember();
    setCompany(null);
  };

  return (
    <div
      role="dialog"
      aria-live="polite"
      aria-label="Saturday briefing email"
      className="fixed bottom-[calc(1rem+env(safe-area-inset-bottom))] left-4 z-50 w-[min(24rem,calc(100vw-2rem))] rounded-xl border border-gold-500/40 bg-slate-900/95 p-4 shadow-2xl shadow-black/60 backdrop-blur animate-slide-in-up"
    >
      {state === "done" ? (
        <p className="text-sm text-slate-200">
          Done. Your watchlist briefing arrives Saturday mornings
          {alertsToo && !alertsAlreadyOn
            ? ", and an evening email on a day something happens"
            : ""}
          . Change it any time in{" "}
          <Link
            href="/account/notifications"
            className="text-gold-400 hover:text-gold-300"
          >
            notification settings
          </Link>
          .
        </p>
      ) : (
        <>
          <p className="text-sm font-semibold text-white">
            {company.companyName
              ? `${company.companyName} is on your watchlist.`
              : "Added to your watchlist."}
          </p>
          <p className="mt-1 text-sm leading-relaxed text-slate-300">
            Get a briefing on your watched companies every Saturday morning:
            price moves, releases, financings and insider trades.
          </p>
          {!alertsAlreadyOn && (
            <label className="mt-2 flex min-h-11 cursor-pointer items-start gap-2.5 text-sm leading-snug text-slate-300">
              <input
                type="checkbox"
                checked={alertsToo}
                onChange={(e) => setAlertsToo(e.target.checked)}
                className="mt-0.5 h-4 w-4 shrink-0 accent-gold-500"
              />
              <span>
                Also email me the evening something happens at them: a release,
                a financing, a new technical report.
              </span>
            </label>
          )}
          {state === "error" && (
            <p className="mt-2 text-xs text-red-300">
              That did not save. Try again, or use the switch on your dashboard.
            </p>
          )}
          <div className="mt-3 flex flex-wrap gap-2">
            <button
              type="button"
              onClick={accept}
              disabled={state === "saving"}
              className="inline-flex min-h-10 items-center rounded-lg bg-gold-500 px-4 text-sm font-semibold text-slate-950 transition-colors hover:bg-gold-400 disabled:opacity-60"
            >
              {state === "saving" ? "Saving…" : "Email me on Saturdays"}
            </button>
            <button
              type="button"
              onClick={dismiss}
              className="inline-flex min-h-10 items-center rounded-lg px-3 text-sm text-slate-400 transition-colors hover:text-slate-200"
            >
              Not now
            </button>
          </div>
        </>
      )}
    </div>
  );
}
