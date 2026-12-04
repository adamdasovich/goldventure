import { ImageResponse } from "next/og";

/**
 * /embed/member/<company id>: the badge a constituent shows on its own site
 * (2026-12-04, growth plan week 2; snippet: `badgeSnippet` in
 * lib/indexEmbed.ts). It names the JMI index the company is in today, read
 * from the company's benchmark (`companies/<id>/benchmark/`: its own
 * sub-index, else the master). Membership is by rule, so the badge says
 * "rules-based" and nothing about merit.
 *
 * A company that is in no index, or has left one, gets a transparent pixel
 * with a 200: the badge on its site goes blank by itself and never claims a
 * membership that has ended. Rendered at most once per ten minutes per
 * company and per pm2 instance; the last picture is served when the API
 * fails.
 */

export const runtime = "nodejs";

const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

const TTL_MS = 600_000;
const MAX_KEPT = 500;
const W = 480;
const H = 160;
const GOLD = "#D4AF37";

// A 1 x 1 transparent PNG.
const BLANK = Uint8Array.from(
  Buffer.from(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==",
    "base64",
  ),
);

interface Benchmark {
  index_code: string;
  index_name: string;
}

// null = not a member when last asked.
const rendered = new Map<string, { at: number; png: ArrayBuffer | null }>();

function png(body: ArrayBuffer | null, maxAge = 600): Response {
  return new Response(body ?? BLANK, {
    headers: {
      "Content-Type": "image/png",
      "Cache-Control": `public, max-age=${maxAge}, stale-while-revalidate=3600`,
    },
  });
}

function badge(indexName: string) {
  const size = indexName.length <= 12 ? 46 : indexName.length <= 18 ? 38 : 30;
  return (
    <div
      style={{
        width: "100%",
        height: "100%",
        display: "flex",
        flexDirection: "column",
        justifyContent: "center",
        background: "#0f172a",
        border: `4px solid ${GOLD}`,
        borderRadius: 22,
        padding: "0 30px",
        fontFamily: "sans-serif",
        color: "white",
      }}
    >
      <span
        style={{ fontSize: 19, letterSpacing: 5, fontWeight: 600, color: GOLD }}
      >
        INDEX MEMBER
      </span>
      <span
        style={{
          fontSize: size,
          fontWeight: 800,
          lineHeight: 1.15,
          marginTop: 2,
        }}
      >
        {indexName}
      </span>
      <span style={{ fontSize: 17, color: "#94a3b8", marginTop: 4 }}>
        Rules-based · juniorminingintelligence.com
      </span>
    </div>
  );
}

export async function GET(
  _request: Request,
  context: { params: Promise<{ id: string }> },
) {
  const { id } = await context.params;
  if (!/^\d{1,9}$/.test(id)) return new Response("Not found", { status: 404 });
  const hit = rendered.get(id);
  if (hit && Date.now() - hit.at < TTL_MS) return png(hit.png);

  let benchmark: Benchmark | null;
  try {
    const res = await fetch(`${API_BASE_URL}/companies/${id}/benchmark/`, {
      next: { revalidate: 600 },
    });
    if (res.status === 404) return new Response("Not found", { status: 404 });
    if (!res.ok) throw new Error("benchmark API unavailable");
    benchmark = ((await res.json()) as { benchmark: Benchmark | null })
      .benchmark;
  } catch {
    if (hit) return png(hit.png, 60);
    return new Response("Unavailable", {
      status: 503,
      headers: { "Cache-Control": "no-store" },
    });
  }

  let body: ArrayBuffer | null = null;
  if (benchmark?.index_name) {
    const image = new ImageResponse(badge(benchmark.index_name), {
      width: W,
      height: H,
    });
    body = await image.arrayBuffer();
  }
  if (rendered.size >= MAX_KEPT) rendered.clear();
  rendered.set(id, { at: Date.now(), png: body });
  return png(body);
}
