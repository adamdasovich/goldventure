"use client";

/**
 * Admin: The Release and the Record (core/release_record.py). Cards members
 * opened wait here; the editor reads each and publishes it, one at a time
 * (the doc's rule, as with answers). Publish builds the card again: a card
 * that changed is shown and Publish asked again; a quote no longer in the
 * stored text refuses it. A card can also be built for any release by id.
 *
 * Reads /api/admin/release-record/ (core/views/release_record.py).
 */

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useAuth } from "@/contexts/AuthContext";
import { Button } from "@/components/ui/Button";
import ReleaseRecordCard from "@/components/record/ReleaseRecordCard";
import { authorizedFetch } from "@/lib/api";
import type { RecordCard } from "@/lib/releaseRecord";

interface Row {
  release_id: number;
  company: { id: number; name: string };
  title: string;
  date: string;
  status: "private" | "published" | "withdrawn";
  card: RecordCard;
  card_hash: string;
  built_at: string | null;
  requests: number;
  last_requested_at: string | null;
  published_at: string | null;
  corrections: { date: string; text: string }[];
}

export default function ReleaseRecordAdminPage() {
  const { user } = useAuth();
  const [requested, setRequested] = useState<Row[]>([]);
  const [published, setPublished] = useState<Row[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [lookup, setLookup] = useState("");
  const [corr, setCorr] = useState<Record<number, string>>({});

  const load = useCallback(() => {
    authorizedFetch("/admin/release-record/")
      .then(async (res) => {
        const d = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(d.error || `HTTP ${res.status}`);
        setRequested(d.requested);
        setPublished(d.published);
      })
      .catch((e: Error) => setError(e.message));
  }, []);

  useEffect(() => {
    if (user?.is_superuser) load();
  }, [user?.is_superuser, load]);

  const post = async (path: string, body: object = {}) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await authorizedFetch(`/admin/release-record/${path}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const d = await res.json().catch(() => ({}));
      return { ok: res.ok, status: res.status, d };
    } finally {
      setBusy(false);
    }
  };

  const publish = async (r: Row) => {
    const { ok, status, d } = await post(`${r.release_id}/publish/`, {
      seen_hash: r.card_hash,
    });
    if (status === 409) setNotice(String(d.error));
    else if (!ok)
      setError(
        `${d.error || `HTTP ${status}`}${d.quotes ? ` ${(d.quotes as string[]).join(" | ")}` : ""}`,
      );
    else setNotice(`Published: /release-record/${r.release_id}`);
    load();
  };

  const withdraw = async (r: Row) => {
    if (!window.confirm("Take this card down from the site?")) return;
    const { ok, d, status } = await post(`${r.release_id}/withdraw/`);
    if (!ok) setError(d.error || `HTTP ${status}`);
    load();
  };

  const correct = async (r: Row) => {
    const text = (corr[r.release_id] || "").trim();
    if (!text) return;
    const { ok, d, status } = await post(`${r.release_id}/corrections/`, {
      text,
    });
    if (!ok) setError(d.error || `HTTP ${status}`);
    else setCorr((c) => ({ ...c, [r.release_id]: "" }));
    load();
  };

  const build = async () => {
    const id = lookup.trim();
    if (!/^\d+$/.test(id)) return;
    setError(null);
    const res = await authorizedFetch(`/admin/release-record/?release=${id}`);
    const d = await res.json().catch(() => ({}));
    if (!res.ok) setError(d.error || `HTTP ${res.status}`);
    load();
  };

  if (!user?.is_superuser)
    return (
      <p className="p-6 text-sm text-slate-400">Superuser access required.</p>
    );

  const section = (title: string, rows: Row[], empty: string) => (
    <section className="max-w-4xl space-y-4">
      <h2 className="text-lg font-semibold">
        {title} ({rows.length})
      </h2>
      {rows.length === 0 && <p className="text-sm text-slate-400">{empty}</p>}
      {rows.map((r) => (
        <div
          key={r.release_id}
          className="space-y-2 rounded-lg border border-slate-700 p-3"
        >
          <p className="text-xs text-slate-400">
            Release {r.release_id} · {r.status} · opened {r.requests} time
            {r.requests === 1 ? "" : "s"}
            {r.published_at && ` · published ${r.published_at.slice(0, 10)}`}
          </p>
          <ReleaseRecordCard card={r.card} corrections={r.corrections} />
          <div className="flex flex-wrap gap-2">
            {r.status !== "published" ? (
              <Button size="sm" disabled={busy} onClick={() => publish(r)}>
                Publish
              </Button>
            ) : (
              <>
                <Link
                  href={`/release-record/${r.release_id}`}
                  className="inline-flex items-center rounded border border-slate-600 px-3 py-1.5 text-sm text-slate-200"
                >
                  Open the public page
                </Link>
                <Button
                  size="sm"
                  variant="secondary"
                  disabled={busy}
                  onClick={() => withdraw(r)}
                >
                  Withdraw
                </Button>
              </>
            )}
          </div>
          {r.status === "published" && (
            <div className="flex flex-wrap gap-2">
              <input
                value={corr[r.release_id] || ""}
                onChange={(e) =>
                  setCorr((c) => ({ ...c, [r.release_id]: e.target.value }))
                }
                placeholder="A correction, printed under the card with today's date"
                aria-label="A correction"
                className="min-w-0 flex-1 rounded border border-slate-600 bg-slate-900 px-2 py-1.5 text-base text-slate-100"
              />
              <Button
                size="sm"
                variant="secondary"
                disabled={busy}
                onClick={() => correct(r)}
              >
                Print the correction
              </Button>
            </div>
          )}
        </div>
      ))}
    </section>
  );

  return (
    <div className="space-y-6 p-6">
      <div className="max-w-3xl">
        <h1 className="text-2xl font-semibold">The Release and the Record</h1>
        <p className="text-sm text-slate-400">
          Cards members opened wait here. Each quotes a release word for word
          beside the figures on file; nothing is public until you publish it,
          one at a time. Publish builds the card again first.
        </p>
      </div>
      <div className="flex max-w-xl flex-wrap gap-2">
        <input
          value={lookup}
          onChange={(e) => setLookup(e.target.value)}
          placeholder="Build the card for a release id"
          aria-label="Release id"
          inputMode="numeric"
          className="min-w-0 flex-1 rounded border border-slate-600 bg-slate-900 px-2 py-1.5 text-base text-slate-100"
        />
        <Button size="sm" variant="secondary" onClick={build}>
          Build
        </Button>
      </div>
      {error && (
        <p role="alert" className="text-sm text-red-400">
          {error}
        </p>
      )}
      {notice && (
        <p role="status" className="text-sm text-amber-300">
          {notice}
        </p>
      )}
      {section("To read", requested, "No member has opened a card yet.")}
      {section("Published", published, "No card is published.")}
    </div>
  );
}
