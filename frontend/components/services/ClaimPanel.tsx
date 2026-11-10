"use client";

import { useState } from "react";
import Link from "next/link";
import { useAuth } from "@/contexts/AuthContext";
import { useAuthModal } from "@/contexts/AuthModalContext";
import { ApiError } from "@/lib/api";
import { directoryAPI } from "@/lib/serviceDirectory";

/**
 * "Is this your firm?": claim the profile, correct it, or ask for it to be
 * removed. Signed in only; the work email gets a confirmation link, then
 * an editor reviews (backend core/service_claims.py).
 */
export default function ClaimPanel({
  providerId,
  name,
  domain,
  claimed,
}: {
  providerId: number;
  name: string;
  domain: string | null;
  claimed: boolean;
}) {
  const { user } = useAuth();
  const { openLogin } = useAuthModal();
  const [open, setOpen] = useState(false);
  const [intent, setIntent] = useState<"claim" | "remove">("claim");
  const [email, setEmail] = useState("");
  const [title, setTitle] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [sentTo, setSentTo] = useState<string | null>(null);

  const field =
    "mt-1 w-full rounded-lg border border-slate-600 bg-slate-900 px-3 py-2 text-sm text-slate-100 focus:border-gold-500 focus:outline-none";

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const r = await directoryAPI.claim(providerId, {
        intent,
        work_email: email,
        job_title: title,
        message,
      });
      setSentTo(r.work_email);
    } catch (err) {
      setError(
        err instanceof ApiError || err instanceof Error
          ? err.message
          : "Could not send the request",
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <section
      aria-labelledby="claim-heading"
      className="rounded-xl border border-slate-700/60 bg-slate-900/60 p-4"
    >
      <h2
        id="claim-heading"
        className="font-display text-base font-semibold text-slate-100"
      >
        {claimed ? "Work at this firm?" : "Is this your firm?"}
      </h2>
      <p className="mt-1 text-sm text-slate-400">
        {claimed
          ? `${name}'s profile is managed by the firm. Colleagues can ask to manage it too.`
          : `Claim ${name}'s profile to add your services, offices and contacts, or ask for it to be removed. It is free.`}
      </p>

      {sentTo ? (
        <p className="mt-3 rounded-lg border border-emerald-500/40 bg-emerald-500/10 px-3 py-2 text-sm text-emerald-200">
          Check {sentTo}: the link in that email confirms the address. An editor
          then reviews the request and emails you.
        </p>
      ) : !open ? (
        <button
          type="button"
          onClick={() => (user ? setOpen(true) : openLogin())}
          className="mt-3 min-h-10 rounded-lg border border-gold-500/40 bg-gold-500/10 px-4 text-sm font-semibold text-gold-300 hover:bg-gold-500/20"
        >
          {user ? "Claim or remove this profile" : "Sign in to claim it"}
        </button>
      ) : (
        <form onSubmit={submit} className="mt-3 space-y-3">
          <fieldset className="flex flex-wrap gap-4 text-sm text-slate-300">
            <legend className="sr-only">What you want</legend>
            <label className="flex min-h-10 items-center gap-2">
              <input
                type="radio"
                name="intent"
                checked={intent === "claim"}
                onChange={() => setIntent("claim")}
              />
              Claim and manage it
            </label>
            <label className="flex min-h-10 items-center gap-2">
              <input
                type="radio"
                name="intent"
                checked={intent === "remove"}
                onChange={() => setIntent("remove")}
              />
              Remove it from the directory
            </label>
          </fieldset>
          <label className="block text-xs text-slate-400">
            Your work email
            {domain ? ` (at ${domain})` : ""}
            <input
              type="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              className={field}
              autoComplete="email"
            />
          </label>
          <label className="block text-xs text-slate-400">
            Your job title
            <input
              required
              maxLength={120}
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              className={field}
              autoComplete="organization-title"
            />
          </label>
          <label className="block text-xs text-slate-400">
            Anything we should know (optional)
            <textarea
              rows={2}
              maxLength={1000}
              value={message}
              onChange={(e) => setMessage(e.target.value)}
              className={field}
            />
          </label>
          {error && <p className="text-sm text-red-400">{error}</p>}
          <div className="flex flex-wrap items-center gap-3">
            <button
              type="submit"
              disabled={busy}
              className="min-h-10 rounded-lg border border-gold-500/40 bg-gold-500/10 px-4 text-sm font-semibold text-gold-300 hover:bg-gold-500/20 disabled:opacity-50"
            >
              {busy ? "Sending…" : "Send the confirmation link"}
            </button>
            <button
              type="button"
              onClick={() => setOpen(false)}
              className="min-h-10 px-2 text-sm text-slate-400 hover:text-slate-200"
            >
              Cancel
            </button>
          </div>
          <p className="text-[11px] text-slate-500">
            We use the email and title only to check the request. See the{" "}
            <Link href="/privacy" className="underline">
              privacy policy
            </Link>
            .
          </p>
        </form>
      )}
    </section>
  );
}
