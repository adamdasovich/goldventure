"use server";

import { revalidatePath } from "next/cache";

const API_BASE_URL =
  process.env.API_BASE_URL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000/api";

/**
 * After a Core Shack feature is saved, deleted or given a photo, drop the
 * cached renders of the homepage and /core-shack so the admin sees the
 * change at once instead of when the 600 s ISR window rolls.
 *
 * Server actions are callable by anyone, so the caller's token is checked
 * against /auth/me/ and only a superuser gets the purge.
 */
export async function revalidateCoreShack(accessToken: string) {
  if (!accessToken || accessToken.length > 4096) return false;
  try {
    const res = await fetch(`${API_BASE_URL}/auth/me/`, {
      headers: { Authorization: `Bearer ${accessToken}` },
      cache: "no-store",
    });
    if (!res.ok) return false;
    const me = (await res.json()) as {
      is_superuser?: boolean;
      user?: { is_superuser?: boolean };
    };
    if (!(me.is_superuser || me.user?.is_superuser)) return false;
  } catch {
    return false;
  }
  revalidatePath("/");
  revalidatePath("/core-shack");
  return true;
}
