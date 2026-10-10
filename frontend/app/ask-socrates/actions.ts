"use server";

import { revalidatePath } from "next/cache";

const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

/**
 * Drops the cached render of a published answer page after a dialogue is
 * unpublished or deleted, so the privacy page's promise holds: deleting
 * the dialogue takes the page down now, not when the ISR window rolls.
 *
 * A server action is callable by anyone, so it purges only when the API
 * confirms the slug is no longer public (a 404). Purging a page that no
 * longer exists is harmless; purging a live one on an anonymous caller's
 * say-so would let a script strip the cache at will.
 */
export async function revalidatePublicAnswer(slug: string | null | undefined) {
  if (!slug || !/^[a-z0-9-]{1,140}$/.test(slug)) return;
  try {
    const res = await fetch(
      `${API_BASE_URL}/socrates/public/${encodeURIComponent(slug)}/`,
      { cache: "no-store" },
    );
    if (res.status !== 404) return;
  } catch {
    return;
  }
  revalidatePath(`/ask-socrates/q/${slug}`);
}
