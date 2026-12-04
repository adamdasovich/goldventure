import { ImageResponse } from "next/og";
import {
  clipText,
  hasReceipt,
  receiptHeight,
  receiptPagePath,
  RECEIPT_ROWS as R,
  RECEIPT_W,
  RECEIPT_WIDE_H,
  type Receipt,
  type ReceiptLine,
  type ReceiptTotalsLine,
} from "@/lib/dilutionReceipt";

/**
 * /embed/receipt/<company id>: the Dilution Receipt as a picture
 * (2026-12-04, the Socrates Personality Layer doc, section 4). A company's
 * closed rounds on file as a till receipt, oldest first, each with the
 * securities issued and the price paid in today's shares, the totals under
 * them. Every figure and every word comes from the API
 * (`companies/<id>/dilution-receipt/`, core/dilution_receipt.py): this
 * route only draws them, so the picture and its page cannot disagree.
 *
 * Two shapes. The receipt itself is 1200 px wide and as tall as its lines
 * (lib/dilutionReceipt.ts `receiptHeight`: every row has a fixed height).
 * `?shape=wide` is the 1200 x 630 card a link shows, the header and the
 * totals: a network crops a tall picture to its middle, which on a receipt
 * is neither its name nor its sum.
 *
 * The till look is flex columns on paper, not a monospaced face: the only
 * font file in the build is Geist. Rendered at most once per ten minutes
 * per company, shape and pm2 instance; when the API fails, the last picture
 * is served again. No receipt (no closed round, no share count, or held
 * because something is missing) is a 404.
 */

export const runtime = "nodejs";

const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

const TTL_MS = 600_000;
/** Pictures kept per instance; the oldest goes first. */
const KEEP = 240;
const PAD_X = 56;

const PAPER = "#fbfaf4";
const INK = "#111827";
const SOFT = "#4b5563";
const FAINT = "#9ca3af";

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

function Rule({ height = R.rule }: { height?: number }) {
  return (
    <div style={{ display: "flex", alignItems: "center", height }}>
      <div
        style={{
          display: "flex",
          width: "100%",
          borderTop: `2px dashed ${FAINT}`,
        }}
      />
    </div>
  );
}

function Centred({
  height,
  size,
  color = INK,
  weight = 400,
  spacing = 0,
  children,
}: {
  height: number;
  size: number;
  color?: string;
  weight?: number;
  spacing?: number;
  children: string;
}) {
  return (
    <div
      style={{
        display: "flex",
        justifyContent: "center",
        alignItems: "center",
        height,
        fontSize: size,
        fontWeight: weight,
        letterSpacing: spacing,
        color,
      }}
    >
      {children}
    </div>
  );
}

function LineRow({ line }: { line: ReceiptLine }) {
  const muted = line.kind === "round" && line.counted === false;
  const color = muted ? FAINT : INK;
  const label =
    line.kind === "round" ? (line.label_text ?? line.label) : line.label;
  return (
    <div
      style={{
        display: "flex",
        alignItems: "center",
        height: R.line,
        fontSize: 27,
        color,
      }}
    >
      <span style={{ display: "flex", width: 190 }}>{line.date_text}</span>
      <span
        style={{
          display: "flex",
          flex: 1,
          fontWeight: line.kind === "consolidation" ? 700 : 400,
        }}
      >
        {clipText(label, line.kind === "round" && !muted ? 34 : 30)}
      </span>
      {line.kind === "consolidation" || muted ? (
        <span
          style={{
            display: "flex",
            justifyContent: "flex-end",
            width: 400,
            fontSize: 22,
            color: muted ? FAINT : SOFT,
          }}
        >
          {muted ? (line.excluded_text ?? "") : (line.note ?? "")}
        </span>
      ) : (
        <div style={{ display: "flex" }}>
          <span
            style={{ display: "flex", justifyContent: "flex-end", width: 250 }}
          >
            {line.shares_text ?? ""}
          </span>
          <span
            style={{ display: "flex", justifyContent: "flex-end", width: 150 }}
          >
            {line.price_text ?? ""}
          </span>
        </div>
      )}
    </div>
  );
}

function TotalRow({
  row,
  height,
  size,
}: {
  row: ReceiptTotalsLine;
  height: number;
  size: number;
}) {
  return (
    <div
      style={{
        display: "flex",
        alignItems: "center",
        justifyContent: "space-between",
        height,
      }}
    >
      <div style={{ display: "flex", alignItems: "baseline" }}>
        <span style={{ fontSize: size, letterSpacing: 1 }}>{row.label}</span>
        {row.note ? (
          <span style={{ marginLeft: 16, fontSize: size - 7, color: SOFT }}>
            {row.note}
          </span>
        ) : null}
      </div>
      <span style={{ fontSize: size + 4, fontWeight: 700 }}>{row.value}</span>
    </div>
  );
}

function address(r: Receipt): string {
  return `juniorminingintelligence.com${receiptPagePath(r.company.id)}`;
}

/** The receipt itself: as tall as its lines. */
function tall(r: Receipt) {
  const h = r.header;
  return (
    <div
      style={{
        width: "100%",
        height: "100%",
        display: "flex",
        flexDirection: "column",
        background: PAPER,
        padding: `${R.padTop}px ${PAD_X}px ${R.padBottom}px`,
        fontFamily: "sans-serif",
        color: INK,
      }}
    >
      {/* 40 + 78 + 54 + 40 + 38 = RECEIPT_ROWS.head */}
      <Centred height={40} size={24} spacing={7} color={SOFT}>
        {h.brand}
      </Centred>
      <Centred height={78} size={58} weight={800} spacing={3}>
        {h.title}
      </Centred>
      <Centred height={54} size={34} weight={700}>
        {clipText(h.company.toUpperCase(), 44)}
      </Centred>
      <Centred height={40} size={25} color={SOFT}>
        {h.listing ? `${h.listing}  ·  ${h.window}` : h.window}
      </Centred>
      <Centred height={38} size={22} color={SOFT}>
        {h.printed}
      </Centred>

      <Rule />
      <div
        style={{
          display: "flex",
          alignItems: "center",
          height: R.columns,
          fontSize: 20,
          letterSpacing: 3,
          color: SOFT,
        }}
      >
        <span style={{ display: "flex", width: 190 }}>{h.columns[0]}</span>
        <span style={{ display: "flex", flex: 1 }}>{h.columns[1]}</span>
        <span
          style={{ display: "flex", justifyContent: "flex-end", width: 250 }}
        >
          {h.columns[2]}
        </span>
        <span
          style={{ display: "flex", justifyContent: "flex-end", width: 150 }}
        >
          {h.columns[3]}
        </span>
      </div>
      <Rule />

      <div style={{ display: "flex", flexDirection: "column" }}>
        {r.lines.map((line, i) => (
          <LineRow key={`${line.kind}-${line.date}-${i}`} line={line} />
        ))}
      </div>

      <Rule />
      <div style={{ display: "flex", flexDirection: "column" }}>
        {r.totals_lines.map((row) => (
          <TotalRow key={row.label} row={row} height={R.total} size={26} />
        ))}
      </div>
      <Rule />

      <div style={{ display: "flex", flexDirection: "column" }}>
        {r.notes.map((note) => (
          <div
            key={note}
            style={{
              display: "flex",
              alignItems: "center",
              height: R.note,
              fontSize: 21,
              color: SOFT,
            }}
          >
            {note}
          </div>
        ))}
      </div>

      {/* 20 + 50 + 32 + 34 = RECEIPT_ROWS.foot */}
      <div style={{ display: "flex", height: 20 }} />
      <Centred height={50} size={27} spacing={6} weight={700}>
        {r.footer}
      </Centred>
      <Centred height={32} size={20} color={SOFT}>
        {r.disclaimer}
      </Centred>
      <Centred height={34} size={20} color={SOFT}>
        {address(r)}
      </Centred>
    </div>
  );
}

/** The card a link shows: the header and the totals in a 1200 x 630 frame. */
function wide(r: Receipt) {
  const h = r.header;
  return (
    <div
      style={{
        width: "100%",
        height: "100%",
        display: "flex",
        flexDirection: "column",
        background: PAPER,
        padding: `34px ${PAD_X}px 26px`,
        fontFamily: "sans-serif",
        color: INK,
      }}
    >
      {/* 36 + 68 + 50 + 38 + 22 + 5 x 52 + 22 + 36 + 38 = 570 = 630 - 60 */}
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          height: 36,
          fontSize: 22,
          color: SOFT,
        }}
      >
        <span style={{ letterSpacing: 6 }}>{h.brand}</span>
        <span>{h.printed}</span>
      </div>
      <Centred height={68} size={54} weight={800} spacing={3}>
        {h.title}
      </Centred>
      <Centred height={50} size={34} weight={700}>
        {clipText(h.company.toUpperCase(), 44)}
      </Centred>
      <Centred height={38} size={25} color={SOFT}>
        {h.listing ? `${h.listing}  ·  ${h.window}` : h.window}
      </Centred>
      <Rule height={22} />
      <div style={{ display: "flex", flexDirection: "column" }}>
        {r.totals_lines.map((row) => (
          <TotalRow key={row.label} row={row} height={52} size={28} />
        ))}
      </div>
      <Rule height={22} />
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          height: 36,
          fontSize: 21,
          color: SOFT,
        }}
      >
        <span>{r.card_line}</span>
        <span>{r.disclaimer}</span>
      </div>
      <Centred height={38} size={22} spacing={6} weight={700}>
        {r.footer}
      </Centred>
    </div>
  );
}

export async function GET(
  request: Request,
  context: { params: Promise<{ id: string }> },
) {
  const { id } = await context.params;
  if (!/^[1-9]\d{0,6}$/.test(id)) {
    return new Response("Not found", { status: 404 });
  }
  const isWide = new URL(request.url).searchParams.get("shape") === "wide";
  const key = `${id}:${isWide ? "wide" : "tall"}`;
  const hit = rendered.get(key);
  if (hit && Date.now() - hit.at < TTL_MS) return png(hit.png);

  let data: Receipt;
  try {
    // Never Next's own data cache: a time-based entry is served stale once
    // and refreshed behind it, and the first request for a company's
    // picture is often a preview fetcher's. `rendered` above already limits
    // this to one call per ten minutes, and the API caches for as long.
    const res = await fetch(
      `${API_BASE_URL}/companies/${id}/dilution-receipt/`,
      { cache: "no-store" },
    );
    if (res.status === 404) return new Response("Not found", { status: 404 });
    if (!res.ok) throw new Error("receipt API unavailable");
    data = (await res.json()) as Receipt;
  } catch {
    if (hit) return png(hit.png, 60);
    return new Response("Unavailable", {
      status: 503,
      headers: { "Cache-Control": "no-store" },
    });
  }
  if (!hasReceipt(data)) {
    return new Response("Not found", {
      status: 404,
      headers: { "Cache-Control": "no-store" },
    });
  }

  const image = isWide
    ? new ImageResponse(wide(data), {
        width: RECEIPT_W,
        height: RECEIPT_WIDE_H,
      })
    : new ImageResponse(tall(data), {
        width: RECEIPT_W,
        height: receiptHeight(data),
      });
  const body = await image.arrayBuffer();
  keep(key, body);
  return png(body);
}
