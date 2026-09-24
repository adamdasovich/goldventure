"use client";

/**
 * The one upgrade banner for the insider surfaces (company panel, board).
 * Link, label and suffix come from components/UpgradeCta so the beta can
 * end with one flag flip.
 */

import { UpgradeCtaButton, upgradeSuffix } from "@/components/UpgradeCta";

interface Props {
  /** What is withheld, e.g. "12 more filings, dollar values and the 1-year window". */
  heading: string;
  /** Whether `heading` is plural: "… are free" vs "… is free". */
  plural?: boolean;
  /** One sentence on what unlocking gives. */
  body: string;
  className?: string;
}

export default function InsiderUnlockBanner({ heading, plural = true, body, className = "mb-6" }: Props) {
  return (
    <div
      className={`${className} rounded-lg border border-gold-500/40 bg-gradient-to-r from-gold-500/10 via-copper-500/10 to-gold-500/10 p-5 flex flex-col md:flex-row md:items-center md:justify-between gap-4`}
    >
      <div>
        <h3 className="text-lg font-semibold text-white mb-1">
          {heading} <span className="text-gold-400">{upgradeSuffix(plural ? "are" : "is")}</span>
        </h3>
        <p className="text-sm text-slate-400">{body}</p>
      </div>
      <UpgradeCtaButton />
    </div>
  );
}
