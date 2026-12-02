"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useAuth } from "@/contexts/AuthContext";
import { SignInRequired } from "@/components/auth";
import { Card } from "@/components/ui/Card";
import EmailSwitch from "@/components/dashboard/EmailSwitch";
import { trackDashboard, trackNotifications } from "@/lib/analytics";
import {
  notificationsAPI,
  type AlertPreferences,
  type NotificationSettings,
  type NotificationSettingsPatch,
} from "@/lib/accountApi";

type EmailField =
  | "email_briefing_enabled"
  | "email_weekly_industry_report_enabled"
  | "email_alerts_enabled";

/* The `email` names dashboard_email_toggle uses on the dashboard too. */
const EMAIL_EVENT_NAME: Record<EmailField, string> = {
  email_briefing_enabled: "briefing",
  email_weekly_industry_report_enabled: "weekly_report",
  email_alerts_enabled: "alerts",
};

const DEFAULT_PRICE_MOVE = 10;

const ALERT_KINDS: {
  key: "news" | "financings" | "insiders" | "documents";
  label: string;
  description: string;
}[] = [
  {
    key: "news",
    label: "News releases",
    description: "Each new release, with its summary where we have one.",
  },
  {
    key: "financings",
    label: "Financings",
    description: "Rounds announced, upsized, tranche-closed or closed.",
  },
  {
    key: "insiders",
    label: "Insider trades",
    description: "Open-market buys and sells of common shares, from SEDI.",
  },
  {
    key: "documents",
    label: "Technical reports and filings",
    description:
      "A new NI 43-101, PEA or technical report, or quarterly or annual financials.",
  },
];

/**
 * Every email the platform sends a reader, in one place: the Saturday
 * watchlist briefing, the Friday Weekly Snapshot and the daily alerts
 * digest, plus what the digest carries. Each control saves as it changes,
 * like the dashboard's switches.
 */
export default function NotificationSettingsPage() {
  const { isAuthenticated, isLoading: authLoading } = useAuth();
  const [settings, setSettings] = useState<NotificationSettings | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [saving, setSaving] = useState<string | null>(null);
  const [status, setStatus] = useState<{
    tone: "ok" | "error";
    text: string;
  } | null>(null);
  const [pctText, setPctText] = useState("");
  const viewed = useRef(false);

  useEffect(() => {
    if (authLoading || !isAuthenticated) return;
    let cancelled = false;
    notificationsAPI
      .get()
      .then((res) => {
        if (cancelled) return;
        setSettings(res);
        setPctText(
          String(res.alert_preferences.price_move_pct ?? DEFAULT_PRICE_MOVE),
        );
        if (!viewed.current) {
          viewed.current = true;
          trackNotifications("view");
        }
      })
      .catch(() => {
        if (!cancelled) setLoadError("Couldn't load your settings.");
      });
    return () => {
      cancelled = true;
    };
  }, [authLoading, isAuthenticated]);

  /** Save one change: shown at once, put back if the server refuses it. */
  const save = async (
    key: string,
    patch: NotificationSettingsPatch,
    optimistic: NotificationSettings,
  ): Promise<boolean> => {
    if (!settings) return false;
    const before = settings;
    setSettings(optimistic);
    setSaving(key);
    setStatus(null);
    try {
      const res = await notificationsAPI.update(patch);
      setSettings(res);
      setStatus({ tone: "ok", text: "Saved." });
      trackNotifications("save", { setting: key });
      return true;
    } catch (e) {
      setSettings(before);
      setStatus({
        tone: "error",
        text:
          e instanceof Error && e.message
            ? `Not saved: ${e.message}`
            : "Not saved. Try again.",
      });
      return false;
    } finally {
      setSaving(null);
    }
  };

  const setEmail = async (field: EmailField, enabled: boolean) => {
    if (!settings) return;
    const ok = await save(
      field,
      { [field]: enabled },
      { ...settings, [field]: enabled },
    );
    if (ok) {
      trackDashboard("email_toggle", {
        email: EMAIL_EVENT_NAME[field],
        enabled,
        surface: "settings",
      });
    }
  };

  const setAlertPref = (patch: Partial<AlertPreferences>) => {
    if (!settings) return;
    void save(
      `alert_preferences.${Object.keys(patch)[0]}`,
      { alert_preferences: patch },
      {
        ...settings,
        alert_preferences: { ...settings.alert_preferences, ...patch },
      },
    );
  };

  /** The threshold is saved when the field is left (or Enter), once valid. */
  const commitPct = () => {
    if (!settings || settings.alert_preferences.price_move_pct === null) return;
    const value = Number(pctText);
    if (!Number.isFinite(value) || value < 1 || value > 100) {
      setStatus({
        tone: "error",
        text: "The price move must be a number from 1 to 100.",
      });
      return;
    }
    const rounded = Math.round(value * 10) / 10;
    setPctText(String(rounded));
    if (rounded !== settings.alert_preferences.price_move_pct) {
      setAlertPref({ price_move_pct: rounded });
    }
  };

  if (authLoading) {
    return (
      <div className="max-w-3xl mx-auto py-16 text-center">
        <div className="animate-spin w-8 h-8 border-2 border-gold-500 border-t-transparent rounded-full mx-auto" />
      </div>
    );
  }

  if (!isAuthenticated) {
    return (
      <SignInRequired
        title="Sign in to manage your emails"
        destination="your notification settings"
      />
    );
  }

  const prefs = settings?.alert_preferences;
  const priceOn = prefs?.price_move_pct !== null && prefs !== undefined;

  return (
    <div className="max-w-3xl mx-auto">
      <div className="mb-6">
        <h1 className="text-3xl font-bold text-white">Notification settings</h1>
        <p className="mt-2 text-slate-400">
          Choose which emails you get. Each change saves as you make it.
        </p>
      </div>

      {loadError ? (
        <Card className="p-6">
          <p className="text-slate-300">{loadError}</p>
        </Card>
      ) : !settings || !prefs ? (
        <div className="space-y-3 animate-pulse">
          {Array.from({ length: 4 }).map((_, i) => (
            <div key={i} className="h-16 rounded-lg bg-slate-800/60" />
          ))}
        </div>
      ) : (
        <div className="space-y-6">
          <Card className="p-5 sm:p-6">
            <h2 className="text-lg font-semibold text-white">Emails</h2>
            <p className="mt-1 text-sm text-slate-400">
              The Saturday briefing and the daily alerts cover the companies on
              your watchlist. Add companies with the Watch star on any company
              page, or from your{" "}
              <Link
                href="/dashboard"
                className="text-gold-400 hover:text-gold-300"
              >
                dashboard
              </Link>
              .
            </p>
            <div className="mt-4 space-y-2">
              <EmailSwitch
                label="Saturday watchlist briefing"
                description="Saturday mornings: price moves, releases, financings and insider trades at the companies you watch."
                checked={settings.email_briefing_enabled}
                busy={saving === "email_briefing_enabled"}
                onChange={(next) => setEmail("email_briefing_enabled", next)}
                name="Saturday watchlist briefing email"
              />
              <EmailSwitch
                label="Weekly Snapshot"
                description="Friday evenings: the week across the junior mining sector."
                checked={settings.email_weekly_industry_report_enabled}
                busy={saving === "email_weekly_industry_report_enabled"}
                onChange={(next) =>
                  setEmail("email_weekly_industry_report_enabled", next)
                }
                name="Friday Weekly Snapshot email"
              />
              <EmailSwitch
                label="Daily watchlist alerts"
                description="One email in the evening, only on days something you chose below happened at a company you watch."
                checked={settings.email_alerts_enabled}
                busy={saving === "email_alerts_enabled"}
                onChange={(next) => setEmail("email_alerts_enabled", next)}
                name="Daily watchlist alerts email"
              />
            </div>
          </Card>

          <Card className="p-5 sm:p-6">
            <h2 className="text-lg font-semibold text-white">
              What the daily alerts include
            </h2>
            <p className="mt-1 text-sm text-slate-400">
              {settings.email_alerts_enabled
                ? "Each evening's email lists these, for the companies you watch."
                : "These apply once daily alerts are switched on above."}
            </p>

            <div className="mt-4 divide-y divide-slate-800">
              {ALERT_KINDS.map((kind) => (
                <label
                  key={kind.key}
                  className="flex min-h-11 cursor-pointer items-start gap-3 py-3"
                >
                  <input
                    type="checkbox"
                    checked={prefs[kind.key] ?? true}
                    disabled={saving !== null}
                    onChange={(e) =>
                      setAlertPref({ [kind.key]: e.target.checked })
                    }
                    className="mt-1 h-5 w-5 shrink-0 accent-gold-500"
                  />
                  <span className="min-w-0">
                    <span className="block text-sm text-slate-200">
                      {kind.label}
                    </span>
                    <span className="block text-xs text-slate-500">
                      {kind.description}
                    </span>
                  </span>
                </label>
              ))}

              <div className="py-3">
                <label className="flex min-h-11 cursor-pointer items-start gap-3">
                  <input
                    type="checkbox"
                    checked={priceOn}
                    disabled={saving !== null}
                    onChange={(e) => {
                      const value = e.target.checked
                        ? Number(pctText) >= 1 && Number(pctText) <= 100
                          ? Math.round(Number(pctText) * 10) / 10
                          : DEFAULT_PRICE_MOVE
                        : null;
                      if (value !== null) setPctText(String(value));
                      setAlertPref({ price_move_pct: value });
                    }}
                    className="mt-1 h-5 w-5 shrink-0 accent-gold-500"
                  />
                  <span className="min-w-0">
                    <span className="block text-sm text-slate-200">
                      Price moves
                    </span>
                    <span className="block text-xs text-slate-500">
                      When a watched company&apos;s close moves at least this
                      much from the previous close.
                    </span>
                  </span>
                </label>
                {priceOn && (
                  <div className="mt-2 flex items-center gap-2 pl-8">
                    <label
                      htmlFor="price-move-pct"
                      className="text-sm text-slate-400"
                    >
                      Move of at least
                    </label>
                    <input
                      id="price-move-pct"
                      type="number"
                      inputMode="decimal"
                      min={1}
                      max={100}
                      step={0.5}
                      value={pctText}
                      onChange={(e) => setPctText(e.target.value)}
                      onBlur={commitPct}
                      onKeyDown={(e) => {
                        if (e.key === "Enter") commitPct();
                      }}
                      className="h-11 w-24 rounded-md border border-slate-700/60 bg-slate-800/60 px-3 text-sm text-slate-200 focus:border-gold-500/50 focus:outline-none"
                    />
                    <span className="text-sm text-slate-400">%</span>
                  </div>
                )}
              </div>
            </div>
            <p className="mt-2 text-xs text-slate-500">
              Prices are daily closes. Insider trades appear once they are filed
              on SEDI and fetched, usually a few days after the trade.
            </p>
          </Card>

          <div aria-live="polite" className="min-h-5 text-sm">
            {status && (
              <span
                className={
                  status.tone === "ok" ? "text-emerald-400" : "text-red-300"
                }
              >
                {status.text}
              </span>
            )}
          </div>

          <p className="text-xs text-slate-500">
            Every email also carries a one-click unsubscribe link.
          </p>
        </div>
      )}
    </div>
  );
}
