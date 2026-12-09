"use client";

import { useState } from "react";
import { trackIndexes } from "@/lib/analytics";

/**
 * "Embed this chart" / "Member badge": a closed disclosure holding the
 * picture as it will look and the HTML to paste (lib/indexEmbed.ts builds
 * the snippet; app/embed/* draws the picture). Closed, it costs the page
 * nothing: a lazy image inside a closed <details> is not requested.
 */
const LOOKS = {
  dark: {
    box: "border-slate-700 bg-slate-900/40",
    summary: "text-slate-300 hover:text-gold-400",
    quiet: "text-slate-400",
    frame: "border-slate-700",
    code: "border-slate-700 bg-slate-950 text-slate-300",
    button: "border-gold-500/60 text-gold-400 hover:bg-gold-500/10",
  },
  light: {
    box: "border-slate-200 bg-white",
    summary: "text-slate-700 hover:text-amber-800",
    quiet: "text-slate-600",
    frame: "border-slate-200",
    code: "border-slate-300 bg-slate-50 text-slate-800",
    button: "border-amber-700/60 text-amber-800 hover:bg-amber-50",
  },
} as const;

export default function EmbedSnippet({
  kind,
  target,
  label,
  note,
  image,
  width,
  height,
  snippet,
  tone = "dark",
}: {
  kind: "chart" | "badge" | "moved" | "receipt" | "financings";
  /** The index code, the company id or the month, for the GA4 events. */
  target: string;
  label: string;
  note: string;
  image: string;
  width: number;
  height: number;
  snippet: string;
  /** "light" on the report pages, which are light documents. */
  tone?: "dark" | "light";
}) {
  const look = LOOKS[tone];
  const [copied, setCopied] = useState(false);

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(snippet);
      setCopied(true);
      trackIndexes("embed_copy", { kind, target });
      window.setTimeout(() => setCopied(false), 4000);
    } catch {
      // No clipboard permission: the text box is there to copy by hand.
    }
  };

  return (
    <details
      className={`mt-3 rounded-lg border text-sm ${look.box}`}
      onToggle={(e) => {
        if ((e.target as HTMLDetailsElement).open)
          trackIndexes("embed_open", { kind, target });
      }}
    >
      <summary
        className={`flex min-h-11 cursor-pointer items-center px-4 ${look.summary}`}
      >
        {label}
      </summary>
      <div className="space-y-3 px-4 pb-4">
        <p className={look.quiet}>{note}</p>
        {/* The picture exactly as another site will show it, from the same
            address the snippet names. */}
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img
          src={image}
          alt=""
          width={width}
          height={height}
          loading="lazy"
          className={`h-auto max-w-full rounded border ${look.frame}`}
        />
        <label className="block">
          <span className={`mb-1 block ${look.quiet}`}>HTML to paste</span>
          <textarea
            readOnly
            value={snippet}
            rows={5}
            onFocus={(e) => e.currentTarget.select()}
            className={`w-full rounded border p-3 font-mono text-base sm:text-xs ${look.code}`}
          />
        </label>
        <div className="flex items-center gap-3">
          <button
            type="button"
            onClick={copy}
            className={`min-h-11 rounded-md border px-4 font-medium ${look.button}`}
          >
            Copy the code
          </button>
          <span aria-live="polite" className={look.quiet}>
            {copied ? "Copied." : ""}
          </span>
        </div>
      </div>
    </details>
  );
}
