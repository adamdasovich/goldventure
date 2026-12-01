import type { Metadata } from "next";
import SiteHeader from "@/components/SiteHeader";
import ForumsClient from "./ForumsClient";

/**
 * The company forums' index (2026-12-01): every company has its own forum,
 * the Community Forum tab on its profile; this page lists the most active
 * ones over a recent window, finds any company's by name or ticker, and lets
 * a member join (follow) one. Rules: backend core/forum_activity.py.
 *
 * Kept out of search while it is this quiet (no message in the 7 days
 * before it was built): noindex here, and no sitemap entry. Index it once
 * the list is a page worth landing on.
 */
export const metadata: Metadata = {
  title: "Community Forums",
  description:
    "The most active company forums on Junior Mining Intelligence, and every junior miner's own forum, found by name or ticker.",
  robots: { index: false, follow: true },
};

export default function ForumsPage() {
  return (
    <div className="min-h-screen">
      <SiteHeader active="/forums" />
      <ForumsClient />
    </div>
  );
}
