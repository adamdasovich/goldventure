"use server";

import { revalidatePath } from "next/cache";

/**
 * Drops the cached render of a published answer page (and the shack's own
 * index) after a dialogue is unpublished or deleted, so the privacy page's
 * promise holds: deleting the dialogue takes the page down now, not when
 * the ISR window rolls over.
 */
export async function revalidatePublicAnswer(slug: string | null | undefined) {
  if (slug) revalidatePath(`/ask-socrates/q/${slug}`);
  revalidatePath("/ask-socrates");
}
