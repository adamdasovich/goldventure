/**
 * The JMI's year in review (/indexes/<year>, 2026-12-04): the snapshot the
 * backend stores (core/index_year_review.py, GET /api/indexes/year/<year>/)
 * and the page's metadata. The figures are frozen when the command applies
 * them; the page never reads the live tables. Until `is_published` the
 * page is a draft: noindex, out of the sitemap, linked from nowhere.
 */
import type { Metadata } from "next";
import { fetchJsonOr404 } from "@/lib/apiFetch";
import type { IndexHistory, IndexStatus } from "@/lib/indexes";

const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";
const BASE = "https://juniorminingintelligence.com";

export interface YearReviewPoint {
  date: string;
  level: number;
  status: IndexStatus;
}

export interface YearReviewLevel {
  code: string;
  name: string;
  is_master: boolean;
  commodity: string;
  base_date: string;
  base_value: number;
  live_from: string | null;
  base: YearReviewPoint | null;
  live: YearReviewPoint | null;
  end: YearReviewPoint;
  /** Ratios: -0.196 is -19.6%. */
  change_live: number | null;
  change_reconstructed: number | null;
  low: YearReviewPoint | null;
  high: YearReviewPoint | null;
  members: number;
  equal_weighted: boolean;
}

export interface YearReviewMover {
  company_id: number;
  name: string;
  ticker: string;
  path: string;
  points: number;
  price_change: number | null;
}

export interface YearReviewMetalRow {
  metal: string;
  label: string;
  equity_rounds: number;
  equity_amount: number;
  equity_companies: number;
  other_rounds: number;
  other_amount: number;
}

export interface IndexYearReview {
  year: number;
  through: string;
  generated_at: string;
  is_published: boolean;
  published_at: string | null;
  levels: YearReviewLevel[];
  history: IndexHistory | null;
  contributors: {
    from: string;
    to: string;
    level_from: number;
    level_to: number;
    change_points: number;
    explained_points: number;
    up: YearReviewMover[];
    down: YearReviewMover[];
    held_left_out: number;
  } | null;
  financings: {
    from: string;
    to: string;
    equity: { rounds: number; amount: number; companies: number };
    other: { rounds: number; amount: number; companies: number };
    other_types: {
      type: string;
      label: string;
      rounds: number;
      amount: number;
    }[];
    by_metal: YearReviewMetalRow[];
  };
  reports: {
    from: string;
    to: string;
    reports: number;
    companies: number;
    by_type: Record<string, number>;
    undated_on_file: number;
    by_metal: {
      metal: string;
      label: string;
      reports: number;
      companies: number;
    }[];
  };
}

/** The stored review, or null when the year has none (the page 404s). */
export async function getYearReview(
  year: number,
): Promise<IndexYearReview | null> {
  return fetchJsonOr404<IndexYearReview>(
    `${API_BASE_URL}/indexes/year/${year}/`,
    { next: { revalidate: 300 } },
  );
}

export function yearReviewMetadata(data: IndexYearReview): Metadata {
  const title = `The JMI in ${data.year}: the Junior Mining Index's year in review`;
  const description = `The Junior Mining Index and its gold, silver, copper and lithium sub-indexes in ${data.year}: levels, the members that moved the index, financings closed by metal and technical reports dated in the year.`;
  const url = `${BASE}/indexes/${data.year}`;
  // The master's chart as of the review's last close (app/embed/chart; the
  // route ignores ?d=, which keeps one picture per close in a network's cache).
  const card = `/embed/chart/jmi?d=${data.through}`;
  return {
    title: { absolute: title },
    description,
    alternates: { canonical: url },
    // A draft is reachable by its address only: no search engine, no link.
    robots: data.is_published ? undefined : { index: false, follow: false },
    openGraph: {
      title,
      description,
      url,
      type: "article",
      images: [
        {
          url: card,
          width: 1200,
          height: 630,
          alt: "JMI Junior Mining Index: level and one-year chart",
        },
      ],
    },
    twitter: {
      card: "summary_large_image",
      // A page's `twitter` replaces the root's whole, so the handle too.
      site: "@JuniorMini82636",
      title,
      description,
      images: [card],
    },
  };
}
