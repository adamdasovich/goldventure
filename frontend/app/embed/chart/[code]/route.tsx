import { ImageResponse } from "next/og";
import { changeOver, chartModel, fmtDayIso } from "@/lib/indexEmbed";

/**
 * /embed/chart/<code>: a JMI index as a picture that updates itself
 * (2026-12-04, growth plan week 2). A site pastes the snippet from the
 * index's page (`chartSnippet` in lib/indexEmbed.ts) and the image shows the
 * latest level, its change over a day, 7 days and since the base, and the
 * year's chart with the reconstructed stretch shaded as on the page itself.
 * The level only: no member's quote is in it.
 *
 * No extension in the address on purpose: next.config.ts gives every
 * `*.png` a week of browser cache. Rendered at most once per ten minutes
 * per index and per pm2 instance (`rendered`): an embed on a busy page is
 * one request per visitor, and each render is a font layout and a PNG
 * encode. When the API fails, the last picture is served again.
 */

export const runtime = "nodejs";

const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

const TTL_MS = 600_000;
const W = 1200;
const H = 630;
const PAD = 44;
const CHART_W = W - 2 * PAD;
const CHART_H = 290;
// The scale's words sit in a gutter left of the plot, and the plot stops
// short of the right edge so the last point's marker is whole.
const GUTTER = 66;
const EDGE = 14;
const PLOT_W = CHART_W - GUTTER - EDGE;

const BG = "linear-gradient(135deg, #0f172a 0%, #1e293b 60%, #312e2b 100%)";
const GOLD = "#D4AF37";
const QUIET = "#94a3b8";
const RULE = "#334155";

interface Latest {
  date: string;
  level: number;
  day_change: number | null;
  since_base: number | null;
  members: number;
  weighting: "cap" | "equal";
}

interface Summary {
  code: string;
  name: string;
  base_date: string;
  base_value: number;
  live_from: string | null;
  latest: Latest | null;
}

interface History {
  values: { date: string; level: number }[];
}

const rendered = new Map<string, { at: number; png: ArrayBuffer }>();

function png(body: ArrayBuffer, maxAge = 600): Response {
  return new Response(body, {
    headers: {
      "Content-Type": "image/png",
      "Cache-Control": `public, max-age=${maxAge}, stale-while-revalidate=3600`,
    },
  });
}

async function load(
  code: string,
): Promise<{ summary: Summary; history: History } | null> {
  const [listRes, historyRes] = await Promise.all([
    fetch(`${API_BASE_URL}/indexes/`, { next: { revalidate: 600 } }),
    fetch(`${API_BASE_URL}/indexes/${code}/history/?days=365`, {
      next: { revalidate: 600 },
    }),
  ]);
  if (historyRes.status === 404) return null;
  if (!listRes.ok || !historyRes.ok) throw new Error("index API unavailable");
  const list = (await listRes.json()) as { indexes: Summary[] };
  const history = (await historyRes.json()) as History;
  const summary = list.indexes.find((i) => i.code === code);
  if (!summary || !summary.latest) return null;
  return { summary, history };
}

function pct(v: number | null): string {
  if (v === null || Number.isNaN(v)) return "–";
  const p = v * 100;
  return `${p > 0 ? "+" : p < 0 ? "−" : ""}${Math.abs(p).toFixed(1)}%`;
}

function tone(v: number | null): string {
  if (v === null || v === 0) return "#cbd5e1";
  return v > 0 ? "#4ade80" : "#f87171";
}

function Change({ label, value }: { label: string; value: number | null }) {
  return (
    <div style={{ display: "flex", flexDirection: "column", marginLeft: 44 }}>
      <span style={{ fontSize: 19, color: QUIET }}>{label}</span>
      <span style={{ fontSize: 38, fontWeight: 700, color: tone(value) }}>
        {pct(value)}
      </span>
    </div>
  );
}

function card(summary: Summary, history: History) {
  const latest = summary.latest as Latest;
  const model = chartModel(
    history.values,
    summary.live_from,
    summary.base_value,
    PLOT_W,
    CHART_H,
  );
  const weighting =
    latest.weighting === "equal"
      ? "equal-weighted"
      : "capped market-cap weighted";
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
          alignItems: "flex-start",
        }}
      >
        <div style={{ display: "flex", flexDirection: "column" }}>
          <span
            style={{
              fontSize: 25,
              letterSpacing: 5,
              fontWeight: 600,
              color: GOLD,
            }}
          >
            {summary.name.toUpperCase()}
          </span>
          <span style={{ fontSize: 20, color: QUIET, marginTop: 4 }}>
            {`${latest.members} TSX, TSX-V and CSE juniors · ${weighting}`}
          </span>
        </div>
        <span style={{ fontSize: 21, color: GOLD }}>
          juniorminingintelligence.com/indexes
        </span>
      </div>

      <div
        style={{
          display: "flex",
          alignItems: "flex-end",
          marginTop: 14,
          marginBottom: 14,
        }}
      >
        <span style={{ fontSize: 88, fontWeight: 800, lineHeight: 1 }}>
          {latest.level.toLocaleString("en-US", {
            minimumFractionDigits: 2,
            maximumFractionDigits: 2,
          })}
        </span>
        <Change label="Day" value={latest.day_change} />
        <Change label="7 days" value={changeOver(history.values, 7)} />
        <Change
          label={`Since ${fmtDayIso(summary.base_date)} (base ${summary.base_value.toLocaleString("en-US")})`}
          value={latest.since_base}
        />
      </div>

      <div
        style={{
          display: "flex",
          position: "relative",
          width: CHART_W,
          height: CHART_H,
        }}
      >
        {model && (
          <svg
            width={PLOT_W + EDGE}
            height={CHART_H}
            viewBox={`0 0 ${PLOT_W + EDGE} ${CHART_H}`}
            style={{ position: "absolute", left: GUTTER, top: 0 }}
          >
            {model.bandWidth > 0 && (
              <rect
                x="0"
                y="0"
                width={model.bandWidth}
                height={CHART_H}
                fill="#94a3b8"
                fillOpacity="0.09"
              />
            )}
            {model.yTicks.map((t) => (
              <line
                key={t.label}
                x1="0"
                x2={PLOT_W + EDGE}
                y1={t.y}
                y2={t.y}
                stroke={RULE}
                strokeWidth="1.5"
                strokeDasharray="3 6"
              />
            ))}
            {model.baseY !== null && (
              <line
                x1="0"
                x2={PLOT_W + EDGE}
                y1={model.baseY}
                y2={model.baseY}
                stroke={QUIET}
                strokeWidth="1.5"
                strokeDasharray="10 7"
              />
            )}
            <path d={model.area} fill={GOLD} fillOpacity="0.10" />
            <path
              d={model.line}
              fill="none"
              stroke={GOLD}
              strokeWidth="4"
              strokeLinejoin="round"
              strokeLinecap="round"
            />
            <circle
              cx={model.last.x}
              cy={model.last.y}
              r="7"
              fill="#0f172a"
              stroke={GOLD}
              strokeWidth="4"
            />
          </svg>
        )}
        {model?.yTicks.map((t) => (
          <span
            key={t.label}
            style={{
              position: "absolute",
              left: 0,
              top: Math.min(Math.max(t.y - 12, 0), CHART_H - 24),
              width: GUTTER - 12,
              display: "flex",
              justifyContent: "flex-end",
              fontSize: 18,
              color: QUIET,
            }}
          >
            {t.label}
          </span>
        ))}
        {model && model.bandWidth > 190 && (
          <span
            style={{
              position: "absolute",
              left: GUTTER + model.bandWidth - 150,
              top: CHART_H - 28,
              fontSize: 17,
              color: QUIET,
            }}
          >
            reconstructed
          </span>
        )}
      </div>

      <div
        style={{
          display: "flex",
          position: "relative",
          width: CHART_W,
          height: 28,
        }}
      >
        {model?.xTicks.map((t) => (
          <span
            key={`${t.label}-${t.x}`}
            style={{
              position: "absolute",
              left: GUTTER + t.x,
              top: 4,
              fontSize: 18,
              color: QUIET,
            }}
          >
            {t.label}
          </span>
        ))}
      </div>

      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          marginTop: 12,
          fontSize: 19,
          color: QUIET,
        }}
      >
        <span>
          {`Close of ${fmtDayIso(latest.date)}` +
            (summary.live_from
              ? ` · live since ${fmtDayIso(summary.live_from)}, shaded stretch reconstructed`
              : " · reconstructed from stored closes")}
        </span>
        <span>Rules-based index · not investment advice</span>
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

  let data: Awaited<ReturnType<typeof load>>;
  try {
    data = await load(code);
  } catch {
    if (hit) return png(hit.png, 60);
    return new Response("Unavailable", {
      status: 503,
      headers: { "Cache-Control": "no-store" },
    });
  }
  if (!data) return new Response("Not found", { status: 404 });

  const image = new ImageResponse(card(data.summary, data.history), {
    width: W,
    height: H,
  });
  const body = await image.arrayBuffer();
  rendered.set(code, { at: Date.now(), png: body });
  return png(body);
}
