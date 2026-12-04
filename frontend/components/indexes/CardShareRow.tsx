"use client";

import { useEffect, useState, useSyncExternalStore } from "react";
import { Check, Link2, Share2 } from "lucide-react";
import { trackCardShare } from "@/lib/analytics";

/**
 * The share row of the "What moved the JMI" card (/indexes/<code>/moved,
 * 2026-12-04): copy the link, post it on X, or the phone's own share sheet
 * where there is one. The link is the card's page, whose share picture is
 * the card itself, so the picture travels with a link back. GA4:
 * `jmi_card_share` with `method` and `code` (the personality layer's first
 * measure).
 */

type Method = "copy_link" | "x" | "native";

/* navigator.share does not change during a page load. */
const noSubscribe = () => () => {};

const BUTTON =
  "inline-flex min-h-11 items-center gap-2 rounded-lg border border-slate-700 bg-slate-800/60 px-3.5 text-sm text-slate-200 transition-colors hover:border-gold-500/50 hover:text-gold-300 lg:min-h-9";

export default function CardShareRow({
  code,
  url,
  text,
}: {
  code: string;
  /** The card's page, on the full address. */
  url: string;
  /** The caption: a period and figures, never a reason. */
  text: string;
}) {
  const [copied, setCopied] = useState(false);
  // Known only in the browser (false on the server, so the server's HTML
  // has the other two and the share sheet appears after hydration).
  const canNative = useSyncExternalStore(
    noSubscribe,
    () => "share" in navigator,
    () => false,
  );

  useEffect(() => {
    if (!copied) return;
    const t = setTimeout(() => setCopied(false), 2500);
    return () => clearTimeout(t);
  }, [copied]);

  const note = (method: Method) => trackCardShare(method, code);
  const tagged = (source: string) =>
    `${url}?utm_source=${source}&utm_medium=social&utm_campaign=jmi_card`;
  const xHref = `https://x.com/intent/post?text=${encodeURIComponent(
    text,
  )}&url=${encodeURIComponent(tagged("x"))}`;

  return (
    <div
      className="mt-4 flex flex-wrap items-center gap-2"
      aria-label="Share this card"
      role="group"
    >
      <span className="mr-1 text-xs uppercase tracking-widest text-slate-500">
        Share
      </span>
      <button
        type="button"
        className={BUTTON}
        onClick={async () => {
          try {
            await navigator.clipboard.writeText(url);
            setCopied(true);
            note("copy_link");
          } catch {
            /* no clipboard permission */
          }
        }}
      >
        {copied ? (
          <Check className="h-4 w-4 text-gold-300" aria-hidden="true" />
        ) : (
          <Link2 className="h-4 w-4" aria-hidden="true" />
        )}
        {copied ? "Link copied" : "Copy link"}
      </button>
      <a
        href={xHref}
        target="_blank"
        rel="noopener noreferrer"
        className={BUTTON}
        onClick={() => note("x")}
      >
        <span aria-hidden="true" className="font-semibold">
          𝕏
        </span>
        Post on X
      </a>
      {canNative && (
        <button
          type="button"
          className={BUTTON}
          onClick={async () => {
            try {
              await navigator.share({ title: text, text, url });
              note("native");
            } catch {
              /* closed without sharing */
            }
          }}
        >
          <Share2 className="h-4 w-4" aria-hidden="true" />
          Share…
        </button>
      )}
      <span className="sr-only" aria-live="polite">
        {copied ? "Link copied" : ""}
      </span>
    </div>
  );
}
