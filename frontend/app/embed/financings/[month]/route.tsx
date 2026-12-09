import { ImageResponse } from "next/og";
import {
  MONTH_RE,
  axisMonth,
  barModel,
  longDay,
  shortCad,
  type MonthReport,
} from "@/lib/financingMonth";

/**
 * /embed/financings/<YYYY-MM>: a month's financing report as a picture
 * (SEO plan, 2026-12-09: "Chart, free to embed with a link"). The month's
 * equity figure, its rounds, and twelve months of equity raised as bars,
 * from the report's frozen snapshot. `latest` in place of the month is the
 * newest report, for a site that wants the picture to update itself.
 *
 * No extension in the address (next.config.ts gives every `*.png` a week of
 * browser cache). Rendered at most once per ten minutes per month and pm2
 * instance; when the API fails, the last picture is served again. Satori
 * wants `display: flex` on any element with two children.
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
const GUTTER = 96;
const CHART_W = W - 2 * PAD - GUTTER;
const CHART_H = 310;

const BG = "linear-gradient(135deg, #0f172a 0%, #1e293b 60%, #312e2b 100%)";
const GOLD = "#D4AF37";
const QUIET = "#94a3b8";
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

async function load(month: string): Promise<MonthReport | null> {
  const res = await fetch(
    `${API_BASE_URL}/reports/financings/monthly/${month}/`,
    { cache: "no-store" },
  );
  if (res.status === 404) return null;
  if (!res.ok) throw new Error("financing report API unavailable");
  return (await res.json()) as MonthReport;
}

function Tile({ label, value }: { label: string; value: string }) {
  return (
    <div style={{ display: "flex", flexDirection: "column", marginLeft: 48 }}>
      <span style={{ fontSize: 19, color: QUIET }}>{label}</span>
      <span style={{ fontSize: 40, fontWeight: 700 }}>{value}</span>
    </div>
  );
}

function card(report: MonthReport) {
  const { bars, ticks } = barModel(report.series, CHART_W, CHART_H);
  const eq = report.equity;
  const other = report.other;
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
            JUNIOR MINING FINANCINGS
          </span>
          <span style={{ fontSize: 20, color: QUIET, marginTop: 4 }}>
            {`${report.label} · equity rounds closed · Canadian dollars`}
          </span>
        </div>
        <span style={{ fontSize: 21, color: GOLD }}>
          juniorminingintelligence.com/reports/financings
        </span>
      </div>

      <div
        style={{
          display: "flex",
          alignItems: "flex-end",
          marginTop: 16,
          marginBottom: 18,
        }}
      >
        <span style={{ fontSize: 88, fontWeight: 800, lineHeight: 1 }}>
          {shortCad(eq.amount)}
        </span>
        <Tile label="Equity rounds" value={String(eq.rounds)} />
        <Tile label="Median round" value={shortCad(eq.median)} />
        <Tile
          label="With a flow-through class"
          value={String(report.flow_through.rounds)}
        />
      </div>

      <div
        style={{
          display: "flex",
          position: "relative",
          width: GUTTER + CHART_W,
          height: CHART_H,
        }}
      >
        <svg
          width={CHART_W}
          height={CHART_H}
          viewBox={`0 0 ${CHART_W} ${CHART_H}`}
          style={{ position: "absolute", left: GUTTER, top: 0 }}
        >
          {ticks.map((t) => (
            <line
              key={t.value}
              x1="0"
              x2={CHART_W}
              y1={Math.max(t.y, 1)}
              y2={Math.max(t.y, 1)}
              stroke={RULE}
              strokeWidth="1.5"
              strokeDasharray="3 6"
            />
          ))}
          <line
            x1="0"
            x2={CHART_W}
            y1={CHART_H - 1}
            y2={CHART_H - 1}
            stroke={QUIET}
            strokeWidth="2"
          />
          {bars.map((b) => (
            <rect
              key={b.month}
              x={b.x}
              y={b.y}
              width={b.width}
              height={Math.max(b.height, b.amount > 0 ? 2 : 0)}
              fill={b.month === report.month ? GOLD : "#64748b"}
            />
          ))}
        </svg>
        {ticks.map((t) => (
          <span
            key={t.value}
            style={{
              position: "absolute",
              left: 0,
              top: Math.max(t.y - 12, 0),
              width: GUTTER - 12,
              display: "flex",
              justifyContent: "flex-end",
              fontSize: 18,
              color: QUIET,
            }}
          >
            {shortCad(t.value)}
          </span>
        ))}
      </div>

      <div
        style={{
          display: "flex",
          position: "relative",
          width: GUTTER + CHART_W,
          height: 28,
        }}
      >
        {bars.map((b) => (
          <span
            key={b.month}
            style={{
              position: "absolute",
              left: GUTTER + b.x,
              top: 4,
              width: b.width,
              display: "flex",
              justifyContent: "center",
              fontSize: 17,
              color: b.month === report.month ? GOLD : QUIET,
            }}
          >
            {axisMonth(b.month)}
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
          {`As recorded on ${longDay(report.as_of)}` +
            (other.rounds
              ? ` · ${other.rounds} loans, royalties and warrant exercises (${shortCad(other.amount)}) counted apart`
              : "")}
        </span>
        <span>Not investment advice</span>
      </div>
    </div>
  );
}

export async function GET(
  _request: Request,
  context: { params: Promise<{ month: string }> },
) {
  const { month } = await context.params;
  if (month !== "latest" && !MONTH_RE.test(month)) {
    return new Response("Not found", { status: 404 });
  }
  const hit = rendered.get(month);
  if (hit && Date.now() - hit.at < TTL_MS) return png(hit.png);

  let report: MonthReport | null;
  try {
    report = await load(month);
  } catch {
    if (hit) return png(hit.png, 60);
    return new Response("Unavailable", {
      status: 503,
      headers: { "Cache-Control": "no-store" },
    });
  }
  if (!report) return new Response("Not found", { status: 404 });

  const image = new ImageResponse(card(report), { width: W, height: H });
  const body = await image.arrayBuffer();
  rendered.set(month, { at: Date.now(), png: body });
  return png(body);
}
