import { ImageResponse } from "next/og";
import {
  clipName,
  fmtSigned,
  movedPeriod,
  type MovedCard,
  type MovedRow,
} from "@/lib/indexEmbed";

/**
 * /embed/moved/<code>: "What moved the JMI" as a picture (2026-12-04, the
 * Socrates Personality Layer doc, section 4). The level, its change in
 * points and percent over the seven days to the last published close, the
 * metal beside it, the three members by absolute index points with their
 * own price change, one dry note and the disclaimer. Every figure and the
 * note come from the API (`indexes/<code>/moved/`, core/index_card.py):
 * this route only draws them, so the picture, the page and the Monday post
 * cannot disagree. Figures only: nothing here says why a member moved.
 *
 * The same 1200 x 630 frame as /embed/chart/<code>, rendered at most once
 * per ten minutes per index and per pm2 instance; when the API fails, the
 * last picture is served again. No card (a carried or held week with
 * nothing published before it, an index not calculated) is a 404.
 */

export const runtime = "nodejs";

const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

const TTL_MS = 600_000;
const W = 1200;
const H = 630;
const PAD = 48;

const BG = "linear-gradient(135deg, #0f172a 0%, #1e293b 60%, #312e2b 100%)";
const GOLD = "#D4AF37";
const QUIET = "#94a3b8";
const RULE = "#334155";
const UP = "#4ade80";
const DOWN = "#f87171";
const FLAT = "#cbd5e1";

const rendered = new Map<string, { at: number; png: ArrayBuffer }>();

function png(body: ArrayBuffer, maxAge = 600): Response {
  return new Response(body, {
    headers: {
      "Content-Type": "image/png",
      "Cache-Control": `public, max-age=${maxAge}, stale-while-revalidate=3600`,
    },
  });
}

function tone(v: number | null): string {
  if (v === null || v === 0) return FLAT;
  return v > 0 ? UP : DOWN;
}

function Row({ row }: { row: MovedRow }) {
  return (
    <div
      style={{
        display: "flex",
        alignItems: "center",
        height: 72,
        borderBottom: `1px solid ${RULE}`,
      }}
    >
      <span
        style={{
          width: 210,
          fontSize: 38,
          fontWeight: 700,
          color: tone(row.points),
        }}
      >
        {`${fmtSigned(row.points)} pts`}
      </span>
      {/* Most tickers are two to four letters; a longer one is set smaller
          so it stays in its column ("WWWW.UN" ran into the name at 32px). */}
      <span
        style={{
          width: 150,
          fontSize: row.ticker.length > 5 ? 24 : 32,
          fontWeight: 700,
          color: GOLD,
        }}
      >
        {clipName(row.ticker, 8)}
      </span>
      <span style={{ flex: 1, fontSize: 31, color: "#e2e8f0" }}>
        {clipName(row.name, 34)}
      </span>
      <span
        style={{
          width: 170,
          display: "flex",
          justifyContent: "flex-end",
          fontSize: 34,
          fontWeight: 600,
          color: tone(row.ret_pct),
        }}
      >
        {row.ret_pct === null ? "–" : `${fmtSigned(row.ret_pct)}%`}
      </span>
    </div>
  );
}

function card(c: MovedCard) {
  const metal =
    c.metal && c.metal_change_pct !== null
      ? `${c.metal.toLowerCase()} ${fmtSigned(c.metal_change_pct)}%`
      : "";
  return (
    <div
      style={{
        width: "100%",
        height: "100%",
        display: "flex",
        flexDirection: "column",
        background: BG,
        padding: `34px ${PAD}px 26px`,
        fontFamily: "sans-serif",
        color: "white",
      }}
    >
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "baseline",
        }}
      >
        <span
          style={{
            fontSize: 27,
            letterSpacing: 5,
            fontWeight: 600,
            color: GOLD,
          }}
        >
          {c.title.toUpperCase()}
        </span>
        <span style={{ fontSize: 22, color: QUIET }}>{movedPeriod(c)}</span>
      </div>

      <div
        style={{
          display: "flex",
          alignItems: "flex-end",
          justifyContent: "space-between",
          marginTop: 16,
          paddingBottom: 18,
          borderBottom: `2px solid ${RULE}`,
        }}
      >
        <div style={{ display: "flex", alignItems: "flex-end" }}>
          <span style={{ fontSize: 80, fontWeight: 800, lineHeight: 1 }}>
            {c.level.toLocaleString("en-US", {
              minimumFractionDigits: 2,
              maximumFractionDigits: 2,
            })}
          </span>
          <span
            style={{
              marginLeft: 34,
              fontSize: 40,
              fontWeight: 700,
              color: tone(c.change_points),
            }}
          >
            {`${fmtSigned(c.change_points)} pts`}
          </span>
          <span
            style={{
              marginLeft: 26,
              fontSize: 40,
              fontWeight: 700,
              color: tone(c.change_pct),
            }}
          >
            {`${fmtSigned(c.change_pct)}%`}
          </span>
        </div>
        {metal && (
          <span style={{ fontSize: 30, color: tone(c.metal_change_pct) }}>
            {metal}
          </span>
        )}
      </div>

      <div
        style={{
          display: "flex",
          marginTop: 10,
          fontSize: 17,
          letterSpacing: 2,
          color: QUIET,
        }}
      >
        <span style={{ width: 210 }}>INDEX POINTS</span>
        <span style={{ flex: 1 }}>MEMBER</span>
        <span style={{ display: "flex", justifyContent: "flex-end" }}>
          ITS OWN PRICE
        </span>
      </div>
      <div style={{ display: "flex", flexDirection: "column" }}>
        {c.rows.map((r) => (
          <Row key={r.company_id} row={r} />
        ))}
      </div>

      <div
        style={{
          display: "flex",
          flexDirection: "column",
          flex: 1,
          justifyContent: "center",
        }}
      >
        {c.note && (
          <span style={{ fontSize: 31, color: "#f1f5f9" }}>{c.note.text}</span>
        )}
        {/* A footnote wraps onto a second line where it must; cut, it lost
            its last words. */}
        {c.footnotes.map((f) => (
          <span key={f} style={{ fontSize: 17, color: QUIET, marginTop: 6 }}>
            {f}
          </span>
        ))}
      </div>

      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          fontSize: 20,
          color: QUIET,
        }}
      >
        <span>{c.disclaimer}</span>
        <span style={{ color: GOLD }}>
          {`juniorminingintelligence.com/indexes/${c.code}`}
        </span>
      </div>
    </div>
  );
}

export async function GET(
  _request: Request,
  context: { params: Promise<{ code: string }> },
) {
  const { code } = await context.params;
  if (!/^jmi(-[a-z]{2,12})?$/.test(code)) {
    return new Response("Not found", { status: 404 });
  }
  const hit = rendered.get(code);
  if (hit && Date.now() - hit.at < TTL_MS) return png(hit.png);

  let data: MovedCard;
  try {
    // Never Next's own data cache: a time-based entry is served stale once
    // and refreshed behind it, so the first request after a quiet weekend
    // (X's fetch of the Monday post's picture) would draw the close before.
    // `rendered` above already limits this to one call per ten minutes.
    const res = await fetch(`${API_BASE_URL}/indexes/${code}/moved/`, {
      cache: "no-store",
    });
    if (res.status === 404) return new Response("Not found", { status: 404 });
    if (!res.ok) throw new Error("index API unavailable");
    data = (await res.json()) as MovedCard;
  } catch {
    if (hit) return png(hit.png, 60);
    return new Response("Unavailable", {
      status: 503,
      headers: { "Cache-Control": "no-store" },
    });
  }
  if (data.reason || !data.rows?.length) {
    return new Response("Not found", {
      status: 404,
      headers: { "Cache-Control": "no-store" },
    });
  }

  const image = new ImageResponse(card(data), { width: W, height: H });
  const body = await image.arrayBuffer();
  rendered.set(code, { at: Date.now(), png: body });
  return png(body);
}
