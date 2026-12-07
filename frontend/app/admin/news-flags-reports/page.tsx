import { Suspense } from "react";

import TechnicalReportsClient from "./TechnicalReportsClient";

/**
 * /admin/news-flags-reports: "Technical Reports", the superuser's one page
 * for report flags and the GPU queue (2026-12-07; /admin/document-queue
 * redirects to its Queue tab). The client reads ?tab=, which needs a
 * Suspense boundary for useSearchParams.
 */
export default function TechnicalReportsPage() {
  return (
    <Suspense fallback={<div className="p-6 text-slate-400">Loading…</div>}>
      <TechnicalReportsClient />
    </Suspense>
  );
}
