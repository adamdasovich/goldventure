"use client";

import { usePathname } from "next/navigation";
import { SITE_DISCLAIMER, showsDisclaimer } from "@/lib/siteDisclaimer";

/** The line under every page (lib/siteDisclaimer.ts). In the first HTML:
 *  usePathname answers on the server too. */
export default function SiteDisclaimer() {
  const pathname = usePathname();
  if (!showsDisclaimer(pathname)) return null;
  return (
    <p
      data-testid="site-disclaimer"
      data-editor-launcher-avoid
      className="border-t border-slate-800 bg-slate-950 px-4 py-4 text-center text-xs leading-relaxed text-slate-500"
    >
      {SITE_DISCLAIMER}
    </p>
  );
}
