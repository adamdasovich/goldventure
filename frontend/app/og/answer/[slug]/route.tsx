import { readFile } from "node:fs/promises";
import path from "node:path";
import { ImageResponse } from "next/og";
import { sourcesSoFar } from "@/lib/socrates";
import { fmtDayToronto } from "@/lib/format";

/**
 * The share card of a published Socrates answer (/ask-socrates/q/<slug>),
 * 2026-12-02. Until then the page set `openGraph` without an image, which
 * drops the root one, and inherited the site's generic `twitter` block: a
 * link posted to X showed the site's title and no picture. The card names
 * the question, the day it was asked and how many sources the answer cites.
 * An answer taken down (404) gets the generic card, never its old question.
 */

export const runtime = "nodejs";
// The page's own window is a minute; a card a few minutes stale is fine.
export const revalidate = 300;

const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

const BG = "linear-gradient(135deg, #0f172a 0%, #1e293b 60%, #312e2b 100%)";
const GOLD = "#D4AF37";

interface PublicAnswer {
  title: string;
  asked_at?: string;
  company: { name: string } | null;
  turns: { role: string; sources?: { kind: string }[]; created_at: string }[];
}

async function mascot(): Promise<string | null> {
  try {
    const buf = await readFile(
      path.join(process.cwd(), "public", "images", "socrates-miner.png"),
    );
    return `data:image/png;base64,${buf.toString("base64")}`;
  } catch {
    return null;
  }
}

function clip(text: string, max: number) {
  const t = text.replace(/\s+/g, " ").trim();
  return t.length > max ? `${t.slice(0, max - 1).trimEnd()}…` : t;
}

export async function GET(
  _request: Request,
  context: { params: Promise<{ slug: string }> },
) {
  const { slug } = await context.params;
  let answer: PublicAnswer | null = null;
  try {
    const res = await fetch(
      `${API_BASE_URL}/socrates/public/${encodeURIComponent(slug)}/`,
      { next: { revalidate } },
    );
    if (res.ok) answer = await res.json();
  } catch {
    // the generic card below
  }

  const first = answer?.turns.find((t) => t.role === "assistant");
  const cited = first?.sources ? sourcesSoFar(first.sources) : 0;
  const asked = answer?.asked_at ?? answer?.turns[0]?.created_at ?? null;
  const question = answer
    ? clip(answer.title, 150)
    : "Ask about any junior miner. He answers from the releases, filings and insider reports.";
  const footer = answer
    ? [
        asked ? `Asked ${fmtDayToronto(asked, "long")}` : null,
        cited > 0 ? `${cited} source${cited === 1 ? "" : "s"} cited` : null,
      ]
        .filter(Boolean)
        .join("  ·  ")
    : "Junior Mining Intelligence";
  const img = await mascot();
  // Long questions get a smaller face so they stay inside the card.
  const size = question.length > 110 ? 50 : question.length > 70 ? 58 : 66;

  return new ImageResponse(
    <div
      style={{
        height: "100%",
        width: "100%",
        display: "flex",
        flexDirection: "column",
        justifyContent: "space-between",
        background: BG,
        padding: "64px 72px",
        fontFamily: "sans-serif",
        color: "white",
      }}
    >
      <div style={{ display: "flex", alignItems: "center", gap: 24 }}>
        {img && (
          // eslint-disable-next-line @next/next/no-img-element
          <img
            src={img}
            width={96}
            height={96}
            alt=""
            style={{ borderRadius: 48, objectFit: "cover" }}
          />
        )}
        <div
          style={{
            display: "flex",
            flexDirection: "column",
            fontSize: 26,
            letterSpacing: 6,
            color: GOLD,
            fontWeight: 600,
          }}
        >
          <span>ASK SOCRATES</span>
          {answer?.company && (
            <span style={{ fontSize: 24, letterSpacing: 2, color: "#cbd5e1" }}>
              {clip(answer.company.name, 48)}
            </span>
          )}
        </div>
      </div>
      <div
        style={{
          fontSize: size,
          fontWeight: 800,
          lineHeight: 1.12,
          maxWidth: "1056px",
        }}
      >
        {question}
      </div>
      <div
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          fontSize: 28,
          color: "#94a3b8",
        }}
      >
        <span>{footer}</span>
        <span style={{ color: GOLD }}>juniorminingintelligence.com</span>
      </div>
    </div>,
    { width: 1200, height: 630 },
  );
}
