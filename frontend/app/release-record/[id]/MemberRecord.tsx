"use client";

/**
 * A card the editor has not published: a member's private view (the doc:
 * "any member can ask for this as a private answer"). Built by the API when
 * asked; nobody else sees it until the editor publishes it.
 */
import { useEffect, useState } from "react";
import { useAuth } from "@/contexts/AuthContext";
import { useAuthModal } from "@/contexts/AuthModalContext";
import ReleaseRecordCard from "@/components/record/ReleaseRecordCard";
import { apiFetch, ApiError } from "@/lib/api";
import type { RecordCard } from "@/lib/releaseRecord";

type State =
  | { kind: "loading" }
  | { kind: "card"; card: RecordCard; published: boolean }
  | { kind: "nothing"; message: string }
  | { kind: "error" };

export default function MemberRecord({ releaseId }: { releaseId: string }) {
  const { user, isLoading } = useAuth();
  const { openLogin, openRegister } = useAuthModal();
  const [state, setState] = useState<State>({ kind: "loading" });
  const signedIn = !!user;

  useEffect(() => {
    if (!signedIn) return;
    let live = true;
    apiFetch<{ card: RecordCard; status: string }>(
      `/news-releases/${releaseId}/record/`,
    )
      .then(
        (d) =>
          live &&
          setState({
            kind: "card",
            card: d.card,
            published: d.status === "published",
          }),
      )
      .catch((e: unknown) => {
        if (!live) return;
        if (e instanceof ApiError && e.status === 404) {
          setState({
            kind: "nothing",
            message:
              (e.body as { error?: string } | undefined)?.error ||
              "Nothing in this release that the record can be set beside.",
          });
        } else setState({ kind: "error" });
      });
    return () => {
      live = false;
    };
  }, [releaseId, signedIn]);

  if (isLoading) return <p className="text-sm text-slate-400">Loading…</p>;
  if (!signedIn) {
    return (
      <div className="rounded-2xl border border-slate-700/60 bg-slate-900/60 p-5 text-slate-300">
        <p>
          Members see this release set beside the record: its claims quoted in
          full, and the figures on file beside each one, with their sources. It
          is free.
        </p>
        <div className="mt-3 flex flex-wrap gap-2">
          <button
            type="button"
            onClick={openRegister}
            className="min-h-11 rounded-lg bg-gold-500 px-4 text-sm font-semibold text-slate-950 hover:bg-gold-400"
          >
            Create free account
          </button>
          <button
            type="button"
            onClick={openLogin}
            className="min-h-11 rounded-lg border border-slate-600 px-4 text-sm text-slate-200 hover:border-slate-400"
          >
            Sign in
          </button>
        </div>
      </div>
    );
  }
  if (state.kind === "loading")
    return (
      <p className="text-sm text-slate-400">
        Setting the release beside the record…
      </p>
    );
  if (state.kind === "nothing")
    return <p className="text-sm text-slate-300">{state.message}</p>;
  if (state.kind === "error")
    return (
      <p className="text-sm text-amber-300">
        The card could not be built just now. Try again in a moment.
      </p>
    );
  return (
    <>
      {!state.published && (
        <p className="mb-3 text-sm text-slate-400">
          Private: only members see this card. It has a public page and a
          picture only once the editor publishes it.
        </p>
      )}
      <ReleaseRecordCard card={state.card} />
    </>
  );
}
