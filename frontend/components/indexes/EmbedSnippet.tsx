"use client";

import { useState } from "react";
import { trackIndexes } from "@/lib/analytics";

/**
 * "Embed this chart" / "Member badge": a closed disclosure holding the
 * picture as it will look and the HTML to paste (lib/indexEmbed.ts builds
 * the snippet; app/embed/* draws the picture). Closed, it costs the page
 * nothing: a lazy image inside a closed <details> is not requested.
 */
export default function EmbedSnippet({
  kind,
  target,
  label,
  note,
  image,
  width,
  height,
  snippet,
}: {
  kind: "chart" | "badge" | "moved" | "receipt";
  /** The index code or the company id, for the GA4 events. */
  target: string;
  label: string;
  note: string;
  image: string;
  width: number;
  height: number;
  snippet: string;
}) {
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
      className="mt-3 rounded-lg border border-slate-700 bg-slate-900/40 text-sm"
      onToggle={(e) => {
        if ((e.target as HTMLDetailsElement).open)
          trackIndexes("embed_open", { kind, target });
      }}
    >
      <summary className="flex min-h-11 cursor-pointer items-center px-4 text-slate-300 hover:text-gold-400">
        {label}
      </summary>
      <div className="space-y-3 px-4 pb-4">
        <p className="text-slate-400">{note}</p>
        {/* The picture exactly as another site will show it, from the same
            address the snippet names. */}
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img
          src={image}
          alt=""
          width={width}
          height={height}
          loading="lazy"
          className="h-auto max-w-full rounded border border-slate-700"
        />
        <label className="block">
          <span className="mb-1 block text-slate-400">HTML to paste</span>
          <textarea
            readOnly
            value={snippet}
            rows={5}
            onFocus={(e) => e.currentTarget.select()}
            className="w-full rounded border border-slate-700 bg-slate-950 p-3 font-mono text-base text-slate-300 sm:text-xs"
          />
        </label>
        <div className="flex items-center gap-3">
          <button
            type="button"
            onClick={copy}
            className="min-h-11 rounded-md border border-gold-500/60 px-4 font-medium text-gold-400 hover:bg-gold-500/10"
          >
            Copy the code
          </button>
          <span aria-live="polite" className="text-slate-400">
            {copied ? "Copied." : ""}
          </span>
        </div>
      </div>
    </details>
  );
}
