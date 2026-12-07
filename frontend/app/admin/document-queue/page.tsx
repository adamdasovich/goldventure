import { redirect } from "next/navigation";

/**
 * The document queue is the Queue tab of /admin/news-flags-reports since
 * 2026-12-07: this page and that one listed the same report flags and the
 * same jobs, and a decision on a flag took both. The address stays because
 * the hunt's digest emails, the notes stored on flags and the orchestrator's
 * log name it.
 *
 * The redirect a request gets is the one in next.config.ts (a 307 before
 * anything renders). This file is kept so the route still exists (deleting a
 * route breaks the next build on the server until .next/types is cleared)
 * and as the fallback if that entry is ever removed.
 */
export default function DocumentQueuePage() {
  redirect("/admin/news-flags-reports?tab=queue");
}
