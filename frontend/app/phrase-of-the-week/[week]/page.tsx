import type { Metadata } from "next";
import Link from "next/link";
import { notFound } from "next/navigation";
import SiteHeader from "@/components/SiteHeader";
import PhraseEntry from "@/components/phrase/PhraseEntry";
import PhraseMethod from "@/components/phrase/PhraseMethod";
import PhraseRows from "@/components/phrase/PhraseRows";
import {
  fetchPhraseEntry,
  figureRefs,
  fmtWeek,
  isWeek,
} from "@/lib/phraseWeek";

const BASE = "https://juniorminingintelligence.com";

// 60 s: an entry the editor withdraws leaves within a minute of the next
// visit (revalidatePath reaches one pm2 instance only).
export const revalidate = 60;

export function generateStaticParams() {
  return [];
}

interface PageProps {
  params: Promise<{ week: string }>;
}

export async function generateMetadata({
  params,
}: PageProps): Promise<Metadata> {
  const { week } = await params;
  if (!isWeek(week)) return {};
  const entry = await fetchPhraseEntry(week);
  if (!entry) return { robots: { index: false } };
  const title = `${entry.title}, week ending ${fmtWeek(week)}`;
  const description = entry.paragraphs
    .map((p) => p.map((s) => s.text).join(""))
    .join(" ")
    .slice(0, 300);
  const url = `${BASE}/phrase-of-the-week/${week}`;
  return {
    title: { absolute: title },
    description,
    alternates: { canonical: url },
    openGraph: { title, description, url, type: "article" },
    twitter: { card: "summary", title, description },
  };
}

export default async function PhraseWeekPage({ params }: PageProps) {
  const { week } = await params;
  if (!isWeek(week)) notFound();
  const entry = await fetchPhraseEntry(week);
  if (!entry) notFound();

  return (
    <div className="min-h-screen">
      <SiteHeader />
      <main className="mx-auto max-w-3xl px-4 py-8 sm:px-6">
        <Link
          href="/phrase-of-the-week"
          className="text-sm text-gold-400 hover:text-gold-300 hover:underline"
        >
          &larr; Every week
        </Link>
        <p className="mt-3 font-mono text-[11px] uppercase tracking-widest text-gold-500">
          Phrase of the Week · week ending {fmtWeek(week)}
        </p>
        <div className="mt-2">
          <PhraseEntry
            entry={entry}
            rowsHref={(k) => `#rows-${k}`}
            headingLevel={1}
          />
        </div>
        <PhraseRows week={week} figures={figureRefs(entry)} />
        <PhraseMethod />
      </main>
    </div>
  );
}
