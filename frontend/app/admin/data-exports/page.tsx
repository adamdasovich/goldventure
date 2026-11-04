import { Suspense } from "react";

import DataExportsAdminClient from "./DataExportsAdminClient";

/**
 * /admin/data-exports: the superuser view of the CSV exports. The client
 * reads ?user= (the link in an abuse alert email), which needs a Suspense
 * boundary for useSearchParams.
 */
export default function DataExportsAdminPage() {
  return (
    <Suspense fallback={<div className="p-6 text-slate-400">Loading…</div>}>
      <DataExportsAdminClient />
    </Suspense>
  );
}
