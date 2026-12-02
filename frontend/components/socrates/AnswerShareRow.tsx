"use client";

import { useEffect, useState, useSyncExternalStore } from "react";
import { Check, Link2, Quote, Share2 } from "lucide-react";
import { trackSocrates } from "@/lib/analytics";

/**
 * The share row of a published answer (/ask-socrates/q/<slug>), 2026-12-02:
 * copy the link, copy the takeaway (the answer's opening, which the API
 * gives as `excerpt`, with the link under it), post it on X, or the phone's
 * own share sheet where there is one. Until then nothing on the page did
 * this, and a link pasted to X carried no card (fixed the same day in the
 * page's metadata). GA4: `socrates_answer_share` with `method` and `slug`.
 */

type Method = "copy_link" | "copy_takeaway" | "x" | "native";

/* navigator.share does not change during a page load. */
const noSubscribe = () => () => {};

interface Props {
  slug: string;
  url: string;
  title: string;
  excerpt?: string | null;
}

const BUTTON =
  "inline-flex min-h-11 items-center gap-2 rounded-lg border border-slate-700 bg-slate-800/60 px-3.5 text-sm text-slate-200 transition-colors hover:border-gold-500/50 hover:text-gold-300 lg:min-h-9";

async function copy(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}

export default function AnswerShareRow({ slug, url, title, excerpt }: Props) {
  const [done, setDone] = useState<Method | null>(null);
  // Known only in the browser (false on the server, so the server's HTML
  // has the other three and the share sheet appears after hydration).
  const canNative = useSyncExternalStore(
    noSubscribe,
    () => "share" in navigator,
    () => false,
  );

  useEffect(() => {
    if (!done) return;
    const t = setTimeout(() => setDone(null), 2500);
    return () => clearTimeout(t);
  }, [done]);

  const note = (method: Method) => {
    trackSocrates("answer_share", { method, slug });
    setDone(method);
  };

  const takeaway = excerpt
    ? `${title}\n\n${excerpt}\n\n${url}`
    : `${title}\n${url}`;
  // X counts a link as 23 characters whatever its length; the question is
  // the post, the card under it shows the rest.
  const xHref = `https://x.com/intent/post?text=${encodeURIComponent(
    title.length > 230 ? `${title.slice(0, 229)}…` : title,
  )}&url=${encodeURIComponent(url)}`;

  return (
    <div
      className="mt-8 flex flex-wrap items-center gap-2"
      aria-label="Share this answer"
      role="group"
    >
      <span className="mr-1 text-xs uppercase tracking-widest text-slate-500">
        Share
      </span>
      <button
        type="button"
        className={BUTTON}
        onClick={async () => {
          if (await copy(url)) note("copy_link");
        }}
      >
        {done === "copy_link" ? (
          <Check className="h-4 w-4 text-gold-300" aria-hidden="true" />
        ) : (
          <Link2 className="h-4 w-4" aria-hidden="true" />
        )}
        {done === "copy_link" ? "Link copied" : "Copy link"}
      </button>
      <button
        type="button"
        className={BUTTON}
        onClick={async () => {
          if (await copy(takeaway)) note("copy_takeaway");
        }}
      >
        {done === "copy_takeaway" ? (
          <Check className="h-4 w-4 text-gold-300" aria-hidden="true" />
        ) : (
          <Quote className="h-4 w-4" aria-hidden="true" />
        )}
        {done === "copy_takeaway" ? "Takeaway copied" : "Copy the takeaway"}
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
              await navigator.share({ title, text: excerpt ?? title, url });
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
        {done === "copy_link"
          ? "Link copied"
          : done === "copy_takeaway"
            ? "Takeaway copied"
            : ""}
      </span>
    </div>
  );
}
