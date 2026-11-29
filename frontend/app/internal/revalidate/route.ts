import { timingSafeEqual } from "node:crypto";
import { revalidatePath } from "next/cache";

/**
 * Drop cached renders after a data fix (2026-11-28). The company profile and
 * its news archive are ISR pages of an hour, the commodity archive of half
 * an hour, and each pm2 instance keeps its own copy: `revalidatePath` reaches
 * only the instance that ran it (Next 16 keeps the invalidation in process
 * memory). On 2026-11-27 twelve deleted posts stayed on three pages for over
 * 40 minutes after the rows were gone.
 *
 * Called by the backend (`core/frontend_cache.py`, `manage.py
 * revalidate_pages`) straight at 127.0.0.1:3000, once per new connection
 * until every instance has answered (the cluster hands connections out in
 * turn). Each call names the instance that served it.
 *
 * Refused unless the request carries REVALIDATE_SECRET and came from the box
 * itself: nginx sets X-Real-IP on everything it passes here
 * (nginx/juniorminingintelligence.conf, `location /`), a loopback call does
 * not. Not X-Forwarded-For: Next's own server adds that to every request it
 * hands a route handler, so the first build refused every call. A refusal is
 * a 404, as for any unknown address.
 */

export const dynamic = "force-dynamic";

const MAX_PATHS = 50;

function notFound() {
  return new Response("Not Found", { status: 404 });
}

function secretMatches(given: string | null): boolean {
  const secret = process.env.REVALIDATE_SECRET || "";
  if (!secret || !given) return false;
  const a = Buffer.from(given);
  const b = Buffer.from(secret);
  return a.length === b.length && timingSafeEqual(a, b);
}

export async function POST(req: Request) {
  if (req.headers.get("x-real-ip")) return notFound();
  if (!secretMatches(req.headers.get("x-revalidate-secret"))) return notFound();
  let body: unknown = null;
  try {
    body = await req.json();
  } catch {
    body = null;
  }
  const raw = (body as { paths?: unknown } | null)?.paths;
  const paths = (Array.isArray(raw) ? raw : [])
    .filter(
      (p): p is string =>
        typeof p === "string" &&
        p.startsWith("/") &&
        !p.startsWith("//") &&
        p.length <= 300,
    )
    .slice(0, MAX_PATHS);
  // A route pattern ("/news/[commodity]") drops every page it renders.
  for (const p of paths) {
    if (p.includes("[")) revalidatePath(p, "page");
    else revalidatePath(p);
  }
  return Response.json({
    instance: process.env.NODE_APP_INSTANCE ?? null,
    pid: process.pid,
    revalidated: paths,
  });
}

export function GET() {
  return notFound();
}
