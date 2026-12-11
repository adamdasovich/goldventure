"use client";

import { useState } from "react";
import { trackIndexes } from "@/lib/analytics";

/**
 * A line to copy, shown whole with a button that copies it (2026-12-11,
 * the Weekly Snapshot's "Use these figures"). The text stays selectable for
 * a browser that refuses the clipboard. GA4: `indexes_embed_copy` with
 * `kind` and `target`, as the embed boxes send.
 */
export default function CopyText({
  text,
  label,
  kind,
  target,
  code = false,
}: {
  text: string;
  label: string;
  kind: string;
  target: string;
  /** HTML to paste: set in a monospace face. */
  code?: boolean;
}) {
  const [copied, setCopied] = useState(false);

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      trackIndexes("embed_copy", { kind, target });
      window.setTimeout(() => setCopied(false), 4000);
    } catch {
      // No clipboard permission: the text is there to copy by hand.
    }
  };

  return (
    <div className="mt-3 rounded border border-slate-200 bg-slate-100 p-3">
      <p
        className={`break-words text-slate-700 ${code ? "font-mono text-xs" : "text-sm"}`}
      >
        {text}
      </p>
      <button
        type="button"
        onClick={copy}
        className="mt-2 inline-flex min-h-11 items-center rounded border border-amber-700/60 px-4 text-sm font-medium text-amber-800 hover:bg-amber-50"
      >
        {label}
      </button>
      <span aria-live="polite" className="ml-3 text-sm text-slate-600">
        {copied ? "Copied" : ""}
      </span>
    </div>
  );
}
