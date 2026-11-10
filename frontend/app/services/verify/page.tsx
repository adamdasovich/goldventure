import type { Metadata } from "next";
import SiteHeader from "@/components/SiteHeader";
import VerifyClient from "./VerifyClient";

export const metadata: Metadata = {
  title: "Confirm your request | Directory",
  robots: { index: false, follow: false },
};

type SP = Promise<Record<string, string | string[] | undefined>>;

/** The link mailed to a work email when a firm's profile is claimed. */
export default async function VerifyPage({
  searchParams,
}: {
  searchParams: SP;
}) {
  const sp = await searchParams;
  const raw = Array.isArray(sp.token) ? sp.token[0] : sp.token;
  return (
    <div className="min-h-screen">
      <SiteHeader />
      <main className="mx-auto max-w-2xl px-4 py-12 sm:px-6">
        <h1 className="mb-4 font-display text-2xl font-semibold text-gold-400">
          Confirm your request
        </h1>
        <VerifyClient token={(raw || "").slice(0, 200)} />
      </main>
    </div>
  );
}
