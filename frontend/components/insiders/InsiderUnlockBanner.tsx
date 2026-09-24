"use client";

/**
 * The one upgrade banner for the insider surfaces (company panel, board).
 * Beta-aware like every other CTA on the site: free with an account while
 * the beta flag is on, Prospector afterwards.
 */

import Link from "next/link";
import { Button } from "@/components/ui/Button";
import { BETA_FREE_ACCESS } from "@/lib/beta";

interface Props {
  /** What is withheld, e.g. "12 more filings, dollar values and the 1-year window". */
  heading: string;
  /** One sentence on what unlocking gives. */
  body: string;
  className?: string;
}

export default function InsiderUnlockBanner({ heading, body, className = "mb-6" }: Props) {
  return (
    <div
      className={`${className} rounded-lg border border-gold-500/40 bg-gradient-to-r from-gold-500/10 via-copper-500/10 to-gold-500/10 p-5 flex flex-col md:flex-row md:items-center md:justify-between gap-4`}
    >
      <div>
        <h3 className="text-lg font-semibold text-white mb-1">
          {heading}{" "}
          <span className="text-gold-400">
            {BETA_FREE_ACCESS ? "free with an account during the beta" : "unlock with Prospector"}
          </span>
        </h3>
        <p className="text-sm text-slate-400">{body}</p>
      </div>
      <Link href={BETA_FREE_ACCESS ? "/" : "/pricing"}>
        <Button variant="primary" size="lg" className="whitespace-nowrap">
          {BETA_FREE_ACCESS ? "Create a free account →" : "Upgrade →"}
        </Button>
      </Link>
    </div>
  );
}
