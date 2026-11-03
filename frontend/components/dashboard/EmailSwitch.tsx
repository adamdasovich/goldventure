"use client";

import type { ReactNode } from "react";

interface EmailSwitchProps {
  label: ReactNode;
  /** One line under the label: when it arrives, what is in it. */
  description?: ReactNode;
  checked: boolean;
  busy?: boolean;
  onChange: (next: boolean) => void;
  /** Spoken name for the switch, e.g. "Saturday watchlist briefing". */
  name: string;
  className?: string;
}

/**
 * One email on/off row, shared by the dashboard and /account/notifications.
 * The visible track is the size it always was; the button around it is
 * 44px tall so it is a full touch target on a phone.
 */
export default function EmailSwitch({
  label,
  description,
  checked,
  busy = false,
  onChange,
  name,
  className = "",
}: EmailSwitchProps) {
  return (
    <div
      className={`flex items-center justify-between gap-3 rounded-lg bg-slate-800/40 border border-slate-700/40 px-4 py-2 ${className}`}
    >
      <div className="min-w-0">
        <p className="text-sm text-slate-300">{label}</p>
        {description && (
          <p className="mt-0.5 text-xs text-slate-500 leading-relaxed">
            {description}
          </p>
        )}
      </div>
      <button
        type="button"
        role="switch"
        aria-checked={checked}
        aria-label={name}
        onClick={() => onChange(!checked)}
        disabled={busy}
        className="relative inline-flex h-11 w-14 shrink-0 items-center justify-center rounded-full disabled:opacity-60 focus:outline-none focus-visible:ring-2 focus-visible:ring-gold-400"
      >
        <span
          className={`relative block w-11 h-6 rounded-full transition-colors ${
            checked ? "bg-gold-500" : "bg-slate-700"
          }`}
        >
          <span
            className={`absolute top-0.5 left-0.5 w-5 h-5 rounded-full bg-white transition-transform ${
              checked ? "translate-x-5" : ""
            }`}
          />
        </span>
      </button>
    </div>
  );
}
