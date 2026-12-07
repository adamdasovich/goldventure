import { redirect } from "next/navigation";

/**
 * The document queue is the Queue tab of /admin/news-flags-reports since
 * 2026-12-07: this page and that one listed the same report flags and the
 * same jobs, and a decision on a flag took both. The address stays because
 * the hunt's digest emails, the notes stored on flags and the orchestrator's
 * log name it.
 */
export default function DocumentQueuePage() {
  redirect("/admin/news-flags-reports?tab=queue");
}
