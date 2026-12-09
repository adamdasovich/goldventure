"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { SITE_DISCLAIMER, showsDisclaimer } from "@/lib/siteDisclaimer";
import { TERMS_IN_FORCE } from "@/lib/terms";

const LEGAL_LINK =
  "inline-flex min-h-11 items-center px-1 hover:text-gold-400 transition-colors";

/** The line under every page (lib/siteDisclaimer.ts), with the terms and
 *  the privacy policy beside it (2026-12-09, the owner's yes): until then
 *  only the homepage's footer linked either. In the first HTML:
 *  usePathname answers on the server too. */
export default function SiteDisclaimer() {
  const pathname = usePathname();
  if (!showsDisclaimer(pathname)) return null;
  return (
    <div
      data-testid="site-disclaimer"
      data-editor-launcher-avoid
      className="border-t border-slate-800 bg-slate-950 px-4 pt-3 pb-1 text-center text-xs leading-relaxed text-slate-500"
    >
      <p>{SITE_DISCLAIMER}</p>
      <nav aria-label="Legal" className="flex justify-center gap-x-4">
        {TERMS_IN_FORCE && (
          <Link href="/terms" className={LEGAL_LINK}>
            Terms of use
          </Link>
        )}
        <Link href="/privacy" className={LEGAL_LINK}>
          Privacy
        </Link>
        {/* Where "check the source" leads (2026-12-09): one block per
            dataset. */}
        <Link href="/methods" className={LEGAL_LINK}>
          Data sources
        </Link>
      </nav>
    </div>
  );
}
