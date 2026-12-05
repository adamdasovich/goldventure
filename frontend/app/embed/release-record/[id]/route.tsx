import { ImageResponse } from "next/og";
import {
  fmtRecordDate,
  RECORD_NAME,
  shownQuote,
  type PublishedRecord,
} from "@/lib/releaseRecord";

/**
 * /embed/release-record/<release id>: a published Release and the Record as
 * a 1200 x 630 picture (the Socrates Personality Layer doc, section 4: the
 * image exists only after the editor publishes the card). Every word is the
 * API's (`release-record/<id>/`, core/release_record.py); this route only
 * draws it. At most two quotes and two figures each fit; the page has the
 * rest. Ten minutes per card and pm2 instance; the last picture is served
 * again when the API fails; an unpublished card is a 404.
 */

export const runtime = "nodejs";

const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

const TTL_MS = 600_000;
const KEEP = 120;
const W = 1200;
const H = 630;
const BG = "#0f172a";
const GOLD = "#d4af37";
const INK = "#f1f5f9";
const SOFT = "#cbd5e1";
const FAINT = "#94a3b8";
const RULE = "#334155";

const rendered = new Map<string, { at: number; png: ArrayBuffer }>();

function png(body: ArrayBuffer, maxAge = 600): Response {
  return new Response(body, {
    headers: {
      "Content-Type": "image/png",
      "Cache-Control": `public, max-age=${maxAge}, stale-while-revalidate=3600`,
    },
  });
}

function keep(key: string, body: ArrayBuffer) {
  rendered.delete(key);
  rendered.set(key, { at: Date.now(), png: body });
  while (rendered.size > KEEP) {
    const oldest = rendered.keys().next().value;
    if (oldest === undefined) break;
    rendered.delete(oldest);
  }
}

const clip = (s: string, n: number) =>
  s.length <= n ? s : `${s.slice(0, n - 1).replace(/\s+\S*$/, "")}…`;

function Card({ rec }: { rec: PublishedRecord }) {
  const card = rec.card;
  const pairs = card.pairs.slice(0, 2);
  const more = card.pairs.length - pairs.length;
  const quoteSize = pairs.length === 1 ? 34 : 26;
  return (
    <div
      style={{
        width: W,
        height: H,
        background: BG,
        display: "flex",
        flexDirection: "column",
        padding: "40px 56px",
        color: INK,
      }}
    >
      <div
        style={{ display: "flex", fontSize: 18, color: GOLD, letterSpacing: 2 }}
      >
        {card.label.toUpperCase()}
      </div>
      <div
        style={{ display: "flex", fontSize: 30, fontWeight: 700, marginTop: 8 }}
      >
        {clip(
          `${card.company.name} · release of ${fmtRecordDate(card.release.date)}`,
          70,
        )}
      </div>
      <div
        style={{
          display: "flex",
          marginTop: 22,
          paddingBottom: 8,
          borderBottom: `2px solid ${RULE}`,
          fontSize: 16,
          color: FAINT,
          letterSpacing: 2,
        }}
      >
        <div style={{ display: "flex", width: 520 }}>THE RELEASE SAYS</div>
        <div style={{ display: "flex", marginLeft: 48 }}>THE RECORD SHOWS</div>
      </div>
      {pairs.map((p, i) => (
        <div
          key={i}
          style={{
            display: "flex",
            paddingTop: 18,
            paddingBottom: 18,
            borderBottom: i < pairs.length - 1 ? `1px solid ${RULE}` : "none",
          }}
        >
          <div
            style={{
              display: "flex",
              width: 520,
              fontSize: quoteSize,
              lineHeight: 1.3,
              color: INK,
            }}
          >
            {`“${clip(shownQuote(p), pairs.length === 1 ? 190 : 120)}”`}
          </div>
          <div
            style={{
              display: "flex",
              flexDirection: "column",
              marginLeft: 48,
              width: 520,
            }}
          >
            {p.facts.slice(0, 2).map((f, j) => (
              <div
                key={j}
                style={{
                  display: "flex",
                  flexDirection: "column",
                  marginBottom: 10,
                }}
              >
                <div
                  style={{
                    display: "flex",
                    fontSize: 21,
                    lineHeight: 1.3,
                    color: SOFT,
                  }}
                >
                  {clip(f.text, 120)}
                </div>
                <div
                  style={{
                    display: "flex",
                    fontSize: 15,
                    color: FAINT,
                    marginTop: 2,
                  }}
                >
                  {`Source: ${f.source}`}
                </div>
              </div>
            ))}
          </div>
        </div>
      ))}
      <div style={{ display: "flex", flexGrow: 1 }} />
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          fontSize: 16,
          color: FAINT,
          borderTop: `1px solid ${RULE}`,
          paddingTop: 12,
        }}
      >
        <div style={{ display: "flex" }}>
          {more > 0
            ? `${card.footer} One more quote on the page.`
            : card.footer}
        </div>
        <div style={{ display: "flex", color: GOLD }}>
          {`${RECORD_NAME} · juniorminingintelligence.com`}
        </div>
      </div>
    </div>
  );
}

export async function GET(
  _request: Request,
  context: { params: Promise<{ id: string }> },
) {
  const { id } = await context.params;
  if (!/^[1-9]\d{0,7}$/.test(id))
    return new Response("Not found", { status: 404 });
  const hit = rendered.get(id);
  if (hit && Date.now() - hit.at < TTL_MS) return png(hit.png);
  let rec: PublishedRecord;
  try {
    const res = await fetch(`${API_BASE_URL}/release-record/${id}/`, {
      cache: "no-store",
    });
    if (res.status === 404)
      return new Response("Not found", {
        status: 404,
        headers: { "Cache-Control": "no-store" },
      });
    if (!res.ok) throw new Error("record API unavailable");
    rec = (await res.json()) as PublishedRecord;
  } catch {
    if (hit) return png(hit.png, 60);
    return new Response("Unavailable", {
      status: 503,
      headers: { "Cache-Control": "no-store" },
    });
  }
  const image = new ImageResponse(<Card rec={rec} />, { width: W, height: H });
  const body = await image.arrayBuffer();
  keep(id, body);
  return png(body);
}
