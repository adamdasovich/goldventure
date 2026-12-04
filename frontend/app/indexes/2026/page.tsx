import type { Metadata } from "next";
import { notFound } from "next/navigation";
import SiteHeader from "@/components/SiteHeader";
import YearReview from "@/components/indexes/YearReview";
import { getYearReview, yearReviewMetadata } from "@/lib/indexYearReview";

// The JMI's 2026 in review. A static segment, so it wins over
// /indexes/[code]; next year's is a copy of this file with its year.
const YEAR = 2026;

// The command that stores or publishes the snapshot drops this page's
// cached copy on both instances (core/frontend_cache.py); five minutes is
// the fallback.
export const revalidate = 300;

export async function generateMetadata(): Promise<Metadata> {
  const data = await getYearReview(YEAR);
  if (!data) return { title: "Not found", robots: { index: false } };
  return yearReviewMetadata(data);
}

export default async function IndexYearReviewPage() {
  const data = await getYearReview(YEAR);
  if (!data) notFound();
  return (
    <div className="min-h-screen">
      <SiteHeader active="/indexes" />
      <main className="mx-auto max-w-6xl px-4 py-8 sm:px-6 lg:px-8">
        <YearReview data={data} />
      </main>
    </div>
  );
}
