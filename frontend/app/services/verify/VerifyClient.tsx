"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { ApiError } from "@/lib/api";
import { directoryAPI } from "@/lib/serviceDirectory";

/** Posts the emailed token once and says what happens next. */
export default function VerifyClient({ token }: { token: string }) {
  const [state, setState] = useState<
    | { kind: "working" }
    | { kind: "done"; name: string; path: string; intent: "claim" | "remove" }
    | { kind: "error"; message: string }
  >(
    token
      ? { kind: "working" }
      : { kind: "error", message: "That link has no token in it." },
  );
  const sent = useRef(false);

  useEffect(() => {
    if (!token || sent.current) return;
    sent.current = true;
    directoryAPI
      .verify(token)
      .then((r) =>
        setState({
          kind: "done",
          name: r.provider.name,
          path: r.provider.path,
          intent: r.intent,
        }),
      )
      .catch((e) =>
        setState({
          kind: "error",
          message:
            e instanceof ApiError || e instanceof Error
              ? e.message
              : "That link could not be checked.",
        }),
      );
  }, [token]);

  if (state.kind === "working")
    return <p className="text-slate-300">Checking the link…</p>;
  if (state.kind === "error")
    return (
      <div>
        <p className="text-red-300">{state.message}</p>
        <p className="mt-3 text-sm text-slate-400">
          <Link href="/services" className="text-gold-300 underline">
            Back to the directory
          </Link>
        </p>
      </div>
    );
  return (
    <div>
      <p className="text-emerald-300">Thank you: the address is confirmed.</p>
      <p className="mt-2 text-slate-300">
        An editor now reviews your request to{" "}
        {state.intent === "claim" ? "claim" : "remove"} {state.name}&apos;s
        profile and emails you the outcome, usually within two working days.
      </p>
      <p className="mt-4 text-sm">
        <Link href={state.path} className="text-gold-300 underline">
          Back to {state.name}
        </Link>
      </p>
    </div>
  );
}
