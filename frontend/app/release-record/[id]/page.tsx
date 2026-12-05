import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import SiteHeader from "@/components/SiteHeader";
import CardShareRow from "@/components/indexes/CardShareRow";
import ReleaseRecordCard from "@/components/record/ReleaseRecordCard";
import {
  fetchPublishedRecord,
  RECORD_CAPTION,
  RECORD_NAME,
} from "@/lib/releaseRecord";
import MemberRecord from "./MemberRecord";

const BASE = "https://juniorminingintelligence.com";

// 60 s: a card the editor withdraws leaves within a minute of the next visit.
export const revalidate = 60;

export function generateStaticParams() {
  return [];
}

interface PageProps {
  params: Promise<{ id: string }>;
}

const valid = (id: string) => /^[1-9]\d{0,7}$/.test(id);

export async function generateMetadata({
  params,
}: PageProps): Promise<Metadata> {
  const { id } = await params;
  if (!valid(id)) return {};
  const rec = await fetchPublishedRecord(id);
  // Unpublished: a member's private view, kept out of search.
  if (!rec) return { title: RECORD_NAME, robots: { index: false } };
  const title = `${RECORD_NAME}: ${rec.card.company.name}, ${rec.card.release.date}`;
  const description = `${rec.card.company.name}'s release of ${rec.card.release.date}, quoted in full beside the figures on file. ${RECORD_CAPTION}`;
  const url = `${BASE}/release-record/${id}`;
  const image = `${BASE}/embed/release-record/${id}`;
  return {
    title: { absolute: title },
    description,
    alternates: { canonical: url },
    openGraph: {
      title,
      description,
      url,
      type: "article",
      images: [{ url: image, width: 1200, height: 630, alt: title }],
    },
    twitter: {
      card: "summary_large_image",
      title,
      description,
      images: [image],
    },
  };
}

export default async function ReleaseRecordPage({ params }: PageProps) {
  const { id } = await params;
  if (!valid(id)) notFound();
  const rec = await fetchPublishedRecord(id);

  return (
    <div className="min-h-screen">
      <SiteHeader />
      <main className="mx-auto max-w-4xl px-4 py-8 sm:px-6">
        <p className="font-mono text-[11px] uppercase tracking-widest text-gold-500">
          Socrates and the press release
        </p>
        <h1 className="mt-1 font-display text-3xl font-semibold italic tracking-tight text-gold-400">
          {RECORD_NAME}
        </h1>
        <p className="mt-2 max-w-2xl text-sm text-slate-400">
          A release&apos;s claims, quoted word for word from its headline and
          opening paragraphs, beside the figures on file: the release&apos;s
          own, and the platform&apos;s rows, each with its source. No verdict.
        </p>
        <div className="mt-6">
          {rec ? (
            <>
              <ReleaseRecordCard
                card={rec.card}
                corrections={rec.corrections}
              />
              <CardShareRow
                kind="release_record"
                code={id}
                url={`${BASE}/release-record/${id}`}
                text={`${rec.card.company.name}, release of ${rec.card.release.date}. ${RECORD_CAPTION}`}
              />
            </>
          ) : (
            <MemberRecord releaseId={id} />
          )}
        </div>
        <p className="mt-8 text-xs text-slate-500">
          Corrections are printed under the card with the date. To report one,
          write to{" "}
          <a
            href="mailto:info@juniorminingintelligence.com?subject=The%20Release%20and%20the%20Record"
            className="text-gold-300 underline underline-offset-2"
          >
            info@juniorminingintelligence.com
          </a>
          .{" "}
          <Link href="/release-record" className="underline underline-offset-2">
            Every published card
          </Link>
          .
        </p>
      </main>
    </div>
  );
}
