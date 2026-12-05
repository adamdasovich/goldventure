"use client";

/**
 * Admin: Phrase of the Week (core/phrase_of_the_week.py; the Socrates
 * Personality Layer doc, section 7). The draft is made Fridays at 6 AM
 * (core/tasks_phrase.py) and waits here: the editor reads the figures and
 * their rows, writes or keeps the fictional example, and presses Publish
 * before the Weekly Snapshot goes out at 5:30 PM. Publish runs the saved
 * queries again; a figure that moved is shown and Publish asked again.
 * Nothing here is written by a model.
 *
 * Reads /api/admin/phrase-of-the-week/ (core/views/phrase_week.py).
 */

import React, { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useAuth } from "@/contexts/AuthContext";
import { Button } from "@/components/ui/Button";
import PhraseEntry from "@/components/phrase/PhraseEntry";
import { authorizedFetch } from "@/lib/api";
import {
  fmtWeek,
  verdictLabel,
  type PhraseEntryData,
  type PhraseRow,
} from "@/lib/phraseWeek";

interface Guard {
  code: string;
  ok: boolean;
  blocks: boolean;
  label: string;
}
interface Entry {
  id: number;
  week_ending: string;
  practice: string;
  status: "draft" | "published" | "withdrawn";
  example: string;
  default_example: string;
  rendered: PhraseEntryData;
  figures: Record<
    string,
    { value: number; display: string; set: string; where?: unknown }
  >;
  sets: Record<string, PhraseRow[]>;
  figures_hash: string;
  figures_at: string | null;
  guards: Guard[];
  published_at: string | null;
  x_post_id: string | null;
  x_text: string;
  corrections: { id: number; date: string; text: string }[];
  page_url: string;
}
interface Candidate {
  key: string;
  phrase: string;
  week_rows: number;
  week_companies: number;
  record_rows: number;
  qualifies: boolean;
  last_published: string | null;
}
interface AdminData {
  week: string;
  default_week: string;
  week_start: string;
  entry: Entry | null;
  candidates: Candidate[];
  history: {
    id: number;
    week_ending: string;
    practice: string;
    status: string;
    published_at: string | null;
  }[];
  min_rows: number;
  min_companies: number;
  min_record_rows: number;
}

const shiftWeek = (iso: string, days: number) => {
  const d = new Date(`${iso}T12:00:00Z`);
  d.setUTCDate(d.getUTCDate() + days);
  return d.toISOString().slice(0, 10);
};

const SET_LABEL: Record<string, string> = {
  week: "This week's rows",
  record: "The record's rows",
};

export default function PhraseOfTheWeekAdminPage() {
  const { user } = useAuth();
  const [week, setWeek] = useState<string | null>(null);
  const [data, setData] = useState<AdminData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [problems, setProblems] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [example, setExample] = useState("");
  const [correction, setCorrection] = useState("");

  // Sets state only when the reply lands: the spinner is set by the click
  // that changes the week (goTo), so the effect below only starts a request.
  const load = useCallback((w: string | null) => {
    authorizedFetch(
      `/admin/phrase-of-the-week/${w ? `?week=${encodeURIComponent(w)}` : ""}`,
    )
      .then(async (res) => {
        const d = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(d.error || `HTTP ${res.status}`);
        return d as AdminData;
      })
      .then((d) => {
        setData(d);
        setError(null);
        setExample(d.entry?.example ?? "");
      })
      .catch((e: Error) => setError(e.message))
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => {
    if (user?.is_superuser) load(week);
  }, [user?.is_superuser, week, load]);

  const goTo = (w: string | null) => {
    setLoading(true);
    setError(null);
    setNotice(null);
    setProblems([]);
    setWeek(w);
  };

  const call = async (
    path: string,
    method: "POST" | "PATCH",
    body: object,
  ): Promise<{
    ok: boolean;
    status: number;
    data: Record<string, unknown>;
  }> => {
    setBusy(true);
    setNotice(null);
    setProblems([]);
    try {
      const res = await authorizedFetch(`/admin/phrase-of-the-week/${path}`, {
        method,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const d = await res.json().catch(() => ({}));
      return { ok: res.ok, status: res.status, data: d };
    } finally {
      setBusy(false);
    }
  };

  const takeEntry = (e: unknown) => {
    if (!e || !data) return;
    const entry = e as Entry;
    setData({ ...data, entry });
    setExample(entry.example);
  };

  const makeDraft = async (practice?: string) => {
    if (!data) return;
    const r = await call("draft/", "POST", { week: data.week, practice });
    if (!r.ok) {
      setError(String(r.data.error || `HTTP ${r.status}`));
      return;
    }
    takeEntry(r.data);
    setNotice("The draft's figures were run just now.");
  };

  const saveExample = async () => {
    if (!data?.entry) return;
    const r = await call(`${data.entry.id}/`, "PATCH", { example });
    if (!r.ok) setError(String(r.data.error || `HTTP ${r.status}`));
    else {
      takeEntry(r.data);
      setNotice("Example saved.");
    }
  };

  const publish = async () => {
    if (!data?.entry) return;
    if (example !== data.entry.example) {
      setNotice("Save the example first: Publish uses the saved one.");
      return;
    }
    const r = await call(`${data.entry.id}/publish/`, "POST", {
      seen_hash: data.entry.figures_hash,
    });
    if (r.status === 409) {
      takeEntry(r.data.entry);
      setNotice(String(r.data.error));
      return;
    }
    if (r.status === 400 && Array.isArray(r.data.problems)) {
      takeEntry(r.data.entry);
      setProblems(r.data.problems as string[]);
      return;
    }
    if (!r.ok) {
      setError(String(r.data.error || `HTTP ${r.status}`));
      return;
    }
    takeEntry(r.data);
    setNotice(
      "Published. It goes out with the Snapshot email and under the Friday post on X.",
    );
  };

  const withdraw = async () => {
    if (!data?.entry) return;
    if (!window.confirm("Take this entry down from the site?")) return;
    const r = await call(`${data.entry.id}/withdraw/`, "POST", {});
    if (r.ok) takeEntry(r.data);
    else setError(String(r.data.error || `HTTP ${r.status}`));
  };

  const addCorrection = async () => {
    if (!data?.entry || !correction.trim()) return;
    const r = await call(`${data.entry.id}/corrections/`, "POST", {
      text: correction,
    });
    if (r.ok) {
      takeEntry(r.data);
      setCorrection("");
      setNotice("Correction printed under the entry.");
    } else setError(String(r.data.error || `HTTP ${r.status}`));
  };

  const postX = async () => {
    if (!data?.entry) return;
    if (!window.confirm("Post this entry on X? X bills about US$0.20 a post."))
      return;
    const r = await call(`${data.entry.id}/post-x/`, "POST", {});
    if (!r.ok) {
      setError(String(r.data.error || `HTTP ${r.status}`));
      return;
    }
    setNotice(`Posted on X (${String(r.data.x_post_id)}).`);
    load(data.week);
  };

  if (!user?.is_superuser) {
    return (
      <p className="p-6 text-sm text-slate-400">Superuser access required.</p>
    );
  }

  const entry = data?.entry ?? null;
  const editable = entry?.status === "draft";

  return (
    <div className="space-y-6 p-6">
      <div className="max-w-3xl">
        <h1 className="text-2xl font-semibold">Phrase of the Week</h1>
        <p className="text-sm text-slate-400">
          The draft is made Fridays at 6 AM from the practice due in rotation.
          Read the figures and their rows, keep or rewrite the fictional
          example, and publish before the Weekly Snapshot goes out at 5:30 PM.
          Publish runs every query again. Public page:{" "}
          <Link
            href="/phrase-of-the-week"
            className="text-gold-400 hover:text-gold-300"
          >
            /phrase-of-the-week
          </Link>
          .
        </p>
      </div>

      {data && (
        <div className="flex flex-wrap items-center gap-2">
          <Button
            variant="secondary"
            size="sm"
            onClick={() => goTo(shiftWeek(data.week, -7))}
          >
            &larr; Week before
          </Button>
          <span className="text-sm text-slate-300">
            Week ending <strong>{fmtWeek(data.week)}</strong> ({data.week_start}{" "}
            to {data.week})
          </span>
          <Button
            variant="secondary"
            size="sm"
            onClick={() => goTo(shiftWeek(data.week, 7))}
          >
            Week after &rarr;
          </Button>
          {data.week !== data.default_week && (
            <Button variant="ghost" size="sm" onClick={() => goTo(null)}>
              This week
            </Button>
          )}
        </div>
      )}

      {loading && <p className="text-sm text-slate-400">Loading…</p>}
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
      {problems.length > 0 && (
        <ul role="alert" className="list-disc pl-5 text-sm text-red-400">
          {problems.map((p) => (
            <li key={p}>{p}</li>
          ))}
        </ul>
      )}

      {data && (
        <section className="max-w-4xl">
          <h2 className="mb-2 text-lg font-semibold">Practices this week</h2>
          <p className="mb-2 text-xs text-slate-400">
            A practice qualifies with at least {data.min_rows} rows from{" "}
            {data.min_companies} companies in the past 7 days and{" "}
            {data.min_record_rows} rows behind its record figure.
          </p>
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="text-left text-xs uppercase text-slate-400">
                <tr>
                  <th className="py-1 pr-3">Phrase</th>
                  <th className="py-1 pr-3">This week</th>
                  <th className="py-1 pr-3">Record</th>
                  <th className="py-1 pr-3">Qualifies</th>
                  <th className="py-1 pr-3">Last published</th>
                  <th className="py-1" />
                </tr>
              </thead>
              <tbody>
                {data.candidates.map((c) => (
                  <tr key={c.key} className="border-t border-slate-800">
                    <td className="py-1.5 pr-3">&ldquo;{c.phrase}&rdquo;</td>
                    <td className="py-1.5 pr-3">
                      {c.week_rows} from {c.week_companies}
                    </td>
                    <td className="py-1.5 pr-3">{c.record_rows}</td>
                    <td className="py-1.5 pr-3">
                      {c.qualifies ? "Yes" : "No"}
                    </td>
                    <td className="py-1.5 pr-3">
                      {c.last_published ?? "Never"}
                    </td>
                    <td className="py-1.5 text-right">
                      {entry?.status !== "published" && (
                        <Button
                          size="sm"
                          variant={
                            entry?.practice === c.key ? "primary" : "secondary"
                          }
                          disabled={busy}
                          onClick={() => makeDraft(c.key)}
                        >
                          {entry?.practice === c.key ? "Run again" : "Use this"}
                        </Button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {!entry && (
            <div className="mt-3">
              <Button disabled={busy} onClick={() => makeDraft()}>
                Make the draft (the practice due in rotation)
              </Button>
            </div>
          )}
        </section>
      )}

      {entry && (
        <section className="max-w-4xl space-y-4">
          <h2 className="text-lg font-semibold">
            {entry.status === "published"
              ? "Published"
              : entry.status === "withdrawn"
                ? "Withdrawn"
                : "Draft"}
            {entry.figures_at && (
              <span className="ml-2 text-xs font-normal text-slate-400">
                figures run{" "}
                {new Date(entry.figures_at).toLocaleString("en-US", {
                  timeZone: "America/Toronto",
                })}{" "}
                Toronto
              </span>
            )}
          </h2>

          <PhraseEntry
            entry={{
              ...entry.rendered,
              example: editable ? example : entry.rendered.example,
              corrections: entry.corrections,
            }}
            rowsHref={(k) => `#admin-rows-${entry.figures[k]?.set ?? k}`}
          />

          {editable && (
            <div>
              <label
                htmlFor="phrase-example"
                className="block text-sm font-medium text-slate-200"
              >
                The fictional example (printed after &ldquo;An example,
                fictional:&rdquo;)
              </label>
              <textarea
                id="phrase-example"
                value={example}
                onChange={(e) => setExample(e.target.value)}
                rows={4}
                maxLength={1200}
                className="mt-1 w-full rounded border border-slate-600 bg-slate-900 p-2 text-base text-slate-100"
              />
              <div className="mt-2 flex flex-wrap gap-2">
                <Button
                  size="sm"
                  disabled={busy || example === entry.example}
                  onClick={saveExample}
                >
                  Save the example
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={busy || example === entry.default_example}
                  onClick={() => setExample(entry.default_example)}
                >
                  Back to the default
                </Button>
              </div>
            </div>
          )}

          <div>
            <h3 className="text-sm font-semibold text-slate-200">Checks</h3>
            <ul className="mt-1 space-y-1 text-sm">
              {entry.guards.map((g) => (
                <li
                  key={g.code}
                  className={g.ok ? "text-slate-300" : "text-red-400"}
                >
                  {g.ok ? "✓" : "✗"} {g.label}
                </li>
              ))}
            </ul>
          </div>

          <div className="flex flex-wrap gap-2">
            {editable && (
              <Button disabled={busy} onClick={publish}>
                Publish
              </Button>
            )}
            {entry.status === "published" && (
              <>
                <a
                  href={`/phrase-of-the-week/${entry.week_ending}`}
                  className="inline-flex items-center rounded border border-slate-600 px-3 py-1.5 text-sm text-slate-200 hover:border-slate-400"
                >
                  Open the public page
                </a>
                <Button variant="secondary" disabled={busy} onClick={withdraw}>
                  Withdraw
                </Button>
                {!entry.x_post_id && (
                  <Button variant="secondary" disabled={busy} onClick={postX}>
                    Post on X
                  </Button>
                )}
              </>
            )}
            {entry.status === "withdrawn" && (
              <Button
                variant="secondary"
                disabled={busy}
                onClick={() => makeDraft(entry.practice)}
              >
                Make it a draft again
              </Button>
            )}
          </div>
          {entry.x_text && (
            <p className="break-words text-xs text-slate-400">
              {entry.x_post_id
                ? `Posted on X (${entry.x_post_id}): `
                : "The post on X (under the Friday post when it has gone out): "}
              {entry.x_text}
            </p>
          )}

          {entry.status === "published" && (
            <div>
              <label
                htmlFor="phrase-correction"
                className="block text-sm font-medium text-slate-200"
              >
                A correction (printed under the entry with today&apos;s date)
              </label>
              <textarea
                id="phrase-correction"
                value={correction}
                onChange={(e) => setCorrection(e.target.value)}
                rows={2}
                className="mt-1 w-full rounded border border-slate-600 bg-slate-900 p-2 text-base text-slate-100"
              />
              <Button
                size="sm"
                className="mt-2"
                disabled={busy || !correction.trim()}
                onClick={addCorrection}
              >
                Print the correction
              </Button>
            </div>
          )}

          {Object.entries(entry.sets).map(([name, rows]) => (
            <details
              key={name}
              id={`admin-rows-${name}`}
              className="rounded border border-slate-700"
            >
              <summary className="cursor-pointer px-3 py-2 text-sm text-slate-200">
                {SET_LABEL[name] ?? name} ({rows.length})
              </summary>
              <ul className="max-h-[32rem] divide-y divide-slate-800 overflow-y-auto px-3">
                {rows.map((r) => (
                  <li key={`${r.kind}-${r.id}`} className="py-1.5 text-sm">
                    <span className="font-mono text-xs text-slate-500">
                      {r.date}
                    </span>{" "}
                    <span className="text-slate-200">{r.company}</span>
                    {verdictLabel(r.verdict) && (
                      <span className="ml-2 rounded bg-slate-800 px-1.5 text-[11px] uppercase text-slate-300">
                        {verdictLabel(r.verdict)}
                      </span>
                    )}
                    <div className="text-slate-400">
                      {r.sentence ? `“${r.sentence}”` : r.detail}
                    </div>
                    {r.url && (
                      <a
                        href={r.url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="text-xs text-gold-400 hover:text-gold-300"
                      >
                        {r.title || r.url}
                      </a>
                    )}
                  </li>
                ))}
              </ul>
            </details>
          ))}
        </section>
      )}

      {data && data.history.length > 0 && (
        <section className="max-w-4xl">
          <h2 className="mb-2 text-lg font-semibold">Every week</h2>
          <ul className="text-sm">
            {data.history.map((h) => (
              <li key={h.id}>
                <button
                  type="button"
                  className="text-gold-400 hover:text-gold-300"
                  onClick={() => goTo(h.week_ending)}
                >
                  {fmtWeek(h.week_ending)}
                </button>{" "}
                <span className="text-slate-400">
                  “
                  {data.candidates.find((c) => c.key === h.practice)?.phrase ??
                    h.practice}
                  ” · {h.status}
                </span>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
