"use client";

/**
 * Admin: the Ask Socrates publishing queue. An answer reaches
 * /ask-socrates/answers only when the editor publishes its dialogue, and
 * until 2026-11-22 the only place to do that was the "..." menu of the
 * dialogue itself: nothing listed what was waiting, so nothing was ever
 * published (154 dialogues, none public).
 *
 * Three tabs: To review (the editor's own dialogues and the ones readers
 * allowed), Published, Passed. A row opens to its full text. Publish is on
 * the row and again under the text, beside the heading box. Until
 * 2026-11-23 it was under the text only, so that each answer was read first
 * (the first batch was chosen by title and reading it took seven of 45 back
 * out); the owner did not find it there and asked for it on the row. The
 * checks on each row (core/socrates_publishing.py `screen`) point at what
 * to read for.
 *
 * Reads /api/admin/socrates-answers/ (core/views/socrates_answers.py). No
 * Server Action here: nginx closes them on every page not in its map.
 */

import React, { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useAuth } from "@/contexts/AuthContext";
import { Button } from "@/components/ui/Button";
import StatTile from "@/components/ui/StatTile";
import SocratesMarkdown from "@/components/socrates/SocratesMarkdown";
import { authorizedFetch } from "@/lib/api";
import { fmtDayToronto } from "@/lib/format";

type Tab = "review" | "published" | "passed";

interface Flag {
  code: string;
  label: string;
  blocks: boolean;
}
interface Turn {
  id: number;
  role: "user" | "assistant";
  content: string;
  mode: string;
  sources: unknown[];
  // Sources that cite something: not the "checked" trail, tool links or
  // the Watch button.
  cited_sources?: number;
  partial: boolean;
  negative: boolean;
  on_public_page: boolean;
  /** The editor's corrected wording of a question for the public page
   *  ('' = as typed; 2026-12-06). */
  public_question?: string;
  created_at: string;
}
interface Row {
  id: number;
  title: string;
  public_title: string;
  heading: string;
  /** Opens with a thesis (Cross-Examine My Thesis): published as "A thesis
   *  on {company}, cross-examined", the reasons left out unless allowed. */
  thesis?: boolean;
  thesis_reasons_public?: boolean;
  company: { id: number; name: string } | null;
  own: boolean;
  publish_consent: boolean;
  is_public: boolean;
  public_slug: string | null;
  published_at: string | null;
  asked_at: string;
  passed: boolean;
  questions: number;
  answers: number;
  sources: number;
  cross_examined: boolean;
  first_question: string;
  first_answer: string;
  turns_since_published: number;
  // The newest turn this row was built from; Publish sends it back, and the
  // API refuses (409) when the owner has added one since.
  last_turn_id: number | null;
  /** Its post on X, once the editor posted it (2026-12-02). */
  x_post_id?: string | null;
  flags: Flag[];
  blocked: boolean;
  turns?: Turn[];
}
interface Queue {
  tab: Tab;
  counts: {
    review: number;
    published: number;
    passed: number;
    offered_by_readers: number;
    not_offered: number;
  };
  limit: number;
  results: Row[];
}

const TABS: { key: Tab; label: string }[] = [
  { key: "review", label: "To review" },
  { key: "published", label: "Published" },
  { key: "passed", label: "Passed" },
];

const EMPTY: Record<Tab, string> = {
  review:
    "Nothing is waiting. A dialogue appears here when you ask Socrates something yourself, or when a reader allows theirs to be published.",
  published: "No answers are published.",
  passed: "Nothing has been passed on.",
};

// Toronto's day, as the public pages print it.
const day = (iso: string | null) => fmtDayToronto(iso);

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

export default function SocratesAnswersAdminPage() {
  const { user } = useAuth();
  const [tab, setTab] = useState<Tab>("review");
  const [queue, setQueue] = useState<Queue | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [openId, setOpenId] = useState<number | null>(null);
  const [detail, setDetail] = useState<Row | null>(null);
  const [headingDraft, setHeadingDraft] = useState("");
  // The question being reworded for the public page (a turn id and its text).
  const [questionDraft, setQuestionDraft] = useState<{
    id: number;
    text: string;
  } | null>(null);
  const [busy, setBusy] = useState<number | null>(null);
  // The tab and the open row as of the last click, for replies that land
  // later: a reply for another tab or another row, or an older request for
  // this tab, is dropped. Until 2026-11-23 whichever reply came last was
  // shown, so a slow refetch after Publish could list To review's rows under
  // Published, and a slow transcript could replace the one opened after it.
  const tabRef = useRef<Tab>("review");
  const openRef = useRef<number | null>(null);
  const queueSeq = useRef(0);

  // Changing tab shows the spinner and closes the open row in the same
  // render; the effect below only starts the request.
  const [fetchedTab, setFetchedTab] = useState(tab);
  if (fetchedTab !== tab) {
    setFetchedTab(tab);
    setLoading(true);
    setError(null);
    setOpenId(null);
    setDetail(null);
  }

  const selectTab = (next: Tab) => {
    tabRef.current = next;
    openRef.current = null;
    setTab(next);
  };

  // The tab on screen now, unless given: a refetch after a write reads the
  // tab the editor has moved to, not the one current when the write began.
  const fetchQueue = useCallback((forTab: Tab = tabRef.current) => {
    const seq = ++queueSeq.current;
    return authorizedFetch(`/admin/socrates-answers/?tab=${forTab}`)
      .then(async (res) => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data = (await res.json()) as Queue;
        if (seq !== queueSeq.current || data.tab !== tabRef.current) return;
        setQueue(data);
      })
      .catch((err) => {
        if (seq !== queueSeq.current) return;
        setError(err instanceof Error ? err.message : "Failed to load");
      })
      .finally(() => {
        if (seq === queueSeq.current) setLoading(false);
      });
  }, []);

  useEffect(() => {
    fetchQueue(tab);
  }, [tab, fetchQueue]);

  const close = () => {
    openRef.current = null;
    setOpenId(null);
    setDetail(null);
  };

  /* The transcript of `id`, shown only while it is still the open row.
     `keepDraft` leaves the heading box as the editor typed it: a re-read
     after a 409 put the stored heading back, often blank, and the next
     Publish went out under the typed question (review of d8b6447c). */
  const loadDetail = async (id: number, keepDraft = false) => {
    try {
      const res = await authorizedFetch(`/admin/socrates-answers/${id}/`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const row = (await res.json()) as Row;
      if (openRef.current !== id) return;
      setDetail(row);
      if (!keepDraft) setHeadingDraft(row.public_title);
    } catch (err) {
      if (openRef.current !== id) return;
      setError(err instanceof Error ? err.message : "Failed to load");
      close();
    }
  };

  const open = (id: number) => {
    if (openRef.current === id) {
      close();
      return;
    }
    openRef.current = id;
    setOpenId(id);
    setDetail(null);
    setError(null);
    loadDetail(id);
  };

  /* One write, then the tab again: a published row leaves "To review", and
     the counts move with it. `keepOpen` re-reads the open row instead of
     closing it (saving a heading). A 409 is a turn the owner added since the
     row was read: the transcript and the row are read again, and a row that
     was closed is opened, so the new turn is on screen before the next
     Publish. Until the review of d8b6447c a closed row only refreshed its
     turn id, which shows the first exchange only, and a second click
     published the new turn unread. */
  const act = async (
    id: number,
    path: string,
    method: "POST" | "PATCH",
    body: Record<string, unknown>,
    done: string,
    keepOpen = false,
  ) => {
    setBusy(id);
    setNotice(null);
    setError(null);
    try {
      const res = await authorizedFetch(
        `/admin/socrates-answers/${id}/${path}`,
        {
          method,
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        },
      );
      const data = await res.json().catch(() => ({}));
      if (res.status === 409) {
        if (openRef.current === id) loadDetail(id, true);
        else open(id); // clears the error: set it after
        setError(data.error || "The dialogue has changed since you opened it.");
        await fetchQueue();
        return;
      }
      if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
      setNotice(done);
      if (openRef.current === id) {
        if (keepOpen) {
          setDetail(data as Row);
          setHeadingDraft((data as Row).public_title);
        } else {
          close();
        }
      }
      await fetchQueue();
    } catch (err) {
      setError(err instanceof Error ? err.message : "That did not go through");
    } finally {
      setBusy(null);
    }
  };

  /* "Post on X" for a published answer (2026-12-02): the server composes
     the post (heading and address), the editor reads it in the confirm box,
     and one post per answer is all the API allows. X bills a post with a
     link at about US$0.20 (core/social/x_client.py). */
  const postToX = async (id: number) => {
    setBusy(id);
    setNotice(null);
    setError(null);
    try {
      const path = `/admin/socrates-answers/${id}/post-x/`;
      const preview = await authorizedFetch(path);
      const p = await preview.json().catch(() => ({}));
      if (!preview.ok) throw new Error(p.error || `HTTP ${preview.status}`);
      if (p.x_post_id) {
        setNotice("Already on X.");
        await fetchQueue();
        return;
      }
      if (!p.configured)
        throw new Error("The X keys are not set on the server.");
      if (
        !window.confirm(
          `Post this to X as @JuniorMini82636? X bills about US$0.20 for a post with a link.\n\n${p.text}`,
        )
      ) {
        return;
      }
      const res = await authorizedFetch(path, { method: "POST" });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
      setNotice("Posted to X.");
      await fetchQueue();
    } catch (err) {
      setError(err instanceof Error ? err.message : "That did not go through");
    } finally {
      setBusy(null);
    }
  };

  // Which answers are public is the superuser's choice (owner, 2026-11-22);
  // the API answers anyone else 403.
  if (!user?.is_superuser) {
    return (
      <p className="p-6 text-sm text-slate-400">Superuser access required.</p>
    );
  }

  const counts = queue?.counts;
  const rows = queue?.results ?? [];

  return (
    <div className="space-y-6 p-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="max-w-3xl">
          <h1 className="text-2xl font-semibold">Socrates answers</h1>
          <p className="text-sm text-slate-400">
            An answer is on the{" "}
            <Link
              href="/ask-socrates/answers"
              className="text-gold-400 hover:text-gold-300"
            >
              Published answers
            </Link>{" "}
            page only once it is published here. You see your own dialogues and
            the ones a reader has allowed from the dialogue&apos;s menu; a
            reader&apos;s dialogue that was never offered is counted below and
            never shown. Publish is on each row; Read opens the whole dialogue,
            where the page&apos;s heading can be set before it goes out.
          </p>
        </div>
        <Button
          size="sm"
          variant="secondary"
          disabled={loading}
          onClick={() => {
            setLoading(true);
            setError(null);
            fetchQueue();
          }}
        >
          Reload
        </Button>
      </div>

      {counts && (
        <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
          <StatTile variant="compact" label="To review" value={counts.review} />
          <StatTile
            variant="compact"
            label="Published"
            value={counts.published}
          />
          <StatTile variant="compact" label="Passed" value={counts.passed} />
          <StatTile
            variant="compact"
            label="Allowed by readers"
            value={counts.offered_by_readers}
          />
          <StatTile
            variant="compact"
            label="Readers' dialogues not offered"
            value={counts.not_offered}
          />
        </div>
      )}

      <div
        role="tablist"
        aria-label="Queue"
        className="flex flex-wrap gap-2 border-b border-slate-700/60 pb-2"
      >
        {TABS.map((t) => (
          <button
            key={t.key}
            type="button"
            role="tab"
            aria-selected={tab === t.key}
            onClick={() => selectTab(t.key)}
            className={`min-h-9 rounded-lg px-3 py-1.5 text-sm transition-colors ${
              tab === t.key
                ? "bg-gold-500/15 text-gold-200"
                : "text-slate-400 hover:bg-slate-800 hover:text-slate-200"
            }`}
          >
            {t.label}
            {counts ? ` (${counts[t.key]})` : ""}
          </button>
        ))}
      </div>

      {notice && <p className="text-sm text-emerald-400">{notice}</p>}
      {error && (
        <p role="alert" className="text-sm text-red-400">
          {error}
        </p>
      )}
      {loading && !queue && <p className="text-sm text-slate-400">Loading…</p>}

      {queue && rows.length === 0 && !loading && (
        <p className="rounded-lg border border-slate-700/60 bg-slate-800/40 p-5 text-sm text-slate-400">
          {EMPTY[tab]}
        </p>
      )}

      {queue && rows.length >= queue.limit && (
        <p className="text-xs text-slate-500">
          Showing the first {queue.limit}.
        </p>
      )}

      <ul className="space-y-3">
        {rows.map((r) => {
          const isOpen = openId === r.id;
          const working = busy === r.id;
          return (
            <li
              key={r.id}
              className="rounded-lg border border-slate-700/60 bg-slate-800/40"
            >
              <div className="flex flex-wrap items-start justify-between gap-3 p-4">
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span
                      className={`rounded-full border px-2 py-0.5 text-[11px] ${
                        r.own
                          ? "border-slate-600 text-slate-400"
                          : "border-gold-500/50 text-gold-300"
                      }`}
                    >
                      {r.own ? "Yours" : "A reader's, allowed"}
                    </span>
                    <span className="text-xs text-slate-500">
                      Asked {day(r.asked_at)}
                      {r.company ? ` · ${r.company.name}` : ""}
                      {" · "}
                      {plural(r.questions, "question")}
                      {" · "}
                      {plural(r.sources, "source")}
                      {r.cross_examined ? " · cross-examined" : ""}
                      {r.thesis
                        ? r.thesis_reasons_public
                          ? " · thesis, reasons shown"
                          : " · thesis, reasons private"
                        : ""}
                      {r.is_public && r.published_at
                        ? ` · published ${day(r.published_at)}`
                        : ""}
                    </span>
                  </div>
                  <h2 className="mt-1.5 text-[15px] font-medium text-slate-100">
                    {r.heading || "Untitled dialogue"}
                  </h2>
                  {r.public_title && r.public_title !== r.title && (
                    <p className="mt-0.5 text-xs text-slate-500">
                      As typed: {r.title}
                    </p>
                  )}
                  {!isOpen && r.first_answer && (
                    <p className="mt-1 text-sm text-slate-400">
                      {r.first_answer}
                    </p>
                  )}
                  {(r.flags.length > 0 || r.turns_since_published > 0) && (
                    <ul className="mt-2 flex flex-wrap gap-1.5">
                      {r.flags.map((f) => (
                        <li
                          key={f.code}
                          className={`rounded-full border px-2 py-0.5 text-[11px] ${
                            f.blocks
                              ? "border-red-500/50 bg-red-500/10 text-red-300"
                              : "border-amber-500/40 bg-amber-500/10 text-amber-200"
                          }`}
                        >
                          {f.label}
                        </li>
                      ))}
                      {r.turns_since_published > 0 && (
                        <li className="rounded-full border border-sky-500/40 bg-sky-500/10 px-2 py-0.5 text-[11px] text-sky-200">
                          {plural(r.turns_since_published, "turn")} added since,
                          not on the page
                        </li>
                      )}
                    </ul>
                  )}
                </div>
                <div className="flex shrink-0 flex-wrap items-center gap-2">
                  {r.is_public && r.public_slug && (
                    <Link
                      href={`/ask-socrates/q/${r.public_slug}`}
                      target="_blank"
                      className="text-sm text-gold-400 hover:text-gold-300"
                    >
                      View page
                    </Link>
                  )}
                  {r.is_public &&
                    r.public_slug &&
                    (r.x_post_id ? (
                      <a
                        href={`https://x.com/JuniorMini82636/status/${r.x_post_id}`}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="text-sm text-slate-400 hover:text-gold-300"
                      >
                        On X
                      </a>
                    ) : (
                      <Button
                        size="sm"
                        variant="ghost"
                        disabled={working}
                        onClick={() => postToX(r.id)}
                      >
                        Post on X
                      </Button>
                    ))}
                  {tab === "review" && (
                    <Button
                      size="sm"
                      variant="ghost"
                      disabled={working}
                      onClick={() =>
                        act(r.id, "", "PATCH", { passed: true }, "Passed.")
                      }
                    >
                      Pass
                    </Button>
                  )}
                  {tab === "passed" && (
                    <Button
                      size="sm"
                      variant="ghost"
                      disabled={working}
                      onClick={() =>
                        act(
                          r.id,
                          "",
                          "PATCH",
                          { passed: false },
                          "Back in To review.",
                        )
                      }
                    >
                      Put back
                    </Button>
                  )}
                  <Button
                    size="sm"
                    variant="secondary"
                    aria-expanded={isOpen}
                    onClick={() => open(r.id)}
                  >
                    {isOpen ? "Close" : "Read"}
                  </Button>
                  {!r.is_public && (
                    <Button
                      size="sm"
                      disabled={working || r.blocked}
                      title={
                        r.blocked
                          ? "It cannot be published as it stands."
                          : undefined
                      }
                      onClick={() =>
                        act(
                          r.id,
                          "publish/",
                          "POST",
                          // The heading box belongs to the open row: a row
                          // published closed keeps the heading it has. The
                          // newest turn the editor was shown goes with it.
                          isOpen && detail?.id === r.id
                            ? {
                                publish: true,
                                public_title: headingDraft,
                                seen_turn_id: detail.last_turn_id,
                              }
                            : { publish: true, seen_turn_id: r.last_turn_id },
                          "Published. It is on the Published answers page now.",
                        )
                      }
                    >
                      Publish
                    </Button>
                  )}
                </div>
              </div>

              {isOpen && (
                <div className="border-t border-slate-700/60 p-4">
                  {!detail || detail.id !== r.id ? (
                    <p className="text-sm text-slate-400">Loading…</p>
                  ) : (
                    <>
                      <div className="space-y-4">
                        {(detail.turns ?? []).map((t) => (
                          <div
                            key={t.id}
                            className={
                              detail.is_public && !t.on_public_page
                                ? "rounded-lg border border-dashed border-sky-500/40 p-3"
                                : ""
                            }
                          >
                            {detail.is_public && !t.on_public_page && (
                              <p className="mb-1 text-[11px] uppercase tracking-wide text-sky-300">
                                Added after it was published: not on the page
                              </p>
                            )}
                            {t.role === "user" ? (
                              <>
                                <p className="whitespace-pre-wrap rounded-lg bg-gold-500/10 px-3 py-2 text-[15px] text-gold-100">
                                  <span className="mr-2 font-mono text-[10px] uppercase tracking-widest text-gold-500">
                                    {t.mode === "cross_examine"
                                      ? "Cross-examination"
                                      : t.mode === "thesis"
                                        ? detail.thesis_reasons_public
                                          ? "Thesis (shown on the page)"
                                          : "Thesis (not on the page)"
                                        : "Question"}
                                  </span>
                                  {t.content}
                                </p>
                                {t.public_question ? (
                                  <p className="mt-1 text-xs text-sky-300">
                                    Shown on the page as: {t.public_question}
                                  </p>
                                ) : null}
                                {t.mode !== "thesis" &&
                                  (questionDraft?.id === t.id ? (
                                    <div className="mt-2 space-y-2">
                                      <label
                                        htmlFor={`question-${t.id}`}
                                        className="block text-xs text-slate-400"
                                      >
                                        Wording for the public page (the
                                        reader&apos;s own dialogue keeps what
                                        they typed; blank puts it back)
                                      </label>
                                      <textarea
                                        id={`question-${t.id}`}
                                        rows={3}
                                        value={questionDraft.text}
                                        onChange={(e) =>
                                          setQuestionDraft({
                                            id: t.id,
                                            text: e.target.value,
                                          })
                                        }
                                        className="w-full rounded-lg border border-slate-600 bg-slate-900 px-3 py-2 text-base text-slate-100"
                                      />
                                      <div className="flex gap-2">
                                        <Button
                                          size="sm"
                                          variant="secondary"
                                          disabled={working}
                                          onClick={async () => {
                                            await act(
                                              r.id,
                                              "",
                                              "PATCH",
                                              {
                                                public_questions: {
                                                  [String(t.id)]:
                                                    questionDraft.text,
                                                },
                                              },
                                              "Question wording saved.",
                                              true,
                                            );
                                            setQuestionDraft(null);
                                          }}
                                        >
                                          Save wording
                                        </Button>
                                        <Button
                                          size="sm"
                                          variant="ghost"
                                          onClick={() => setQuestionDraft(null)}
                                        >
                                          Cancel
                                        </Button>
                                      </div>
                                    </div>
                                  ) : (
                                    <button
                                      type="button"
                                      className="mt-1 min-h-[44px] text-xs text-slate-400 underline hover:text-gold-400"
                                      onClick={() =>
                                        setQuestionDraft({
                                          id: t.id,
                                          text: t.public_question || t.content,
                                        })
                                      }
                                    >
                                      Correct the wording for the public page
                                    </button>
                                  ))}
                              </>
                            ) : (
                              <div className="rounded-lg border border-slate-700 px-3 py-2">
                                <p className="mb-1 text-[11px] text-slate-500">
                                  Socrates ·{" "}
                                  {plural(
                                    t.cited_sources ?? t.sources.length,
                                    "source",
                                  )}
                                  {t.partial ? " · cut off" : ""}
                                  {t.negative ? " · found nothing" : ""}
                                </p>
                                {t.content.trim() ? (
                                  <SocratesMarkdown
                                    text={t.content}
                                    glossaryLinks={false}
                                  />
                                ) : (
                                  <p className="text-sm text-red-300">
                                    This answer is empty.
                                  </p>
                                )}
                              </div>
                            )}
                          </div>
                        ))}
                      </div>

                      <div className="mt-5 rounded-lg border border-slate-700/60 bg-slate-900/50 p-4">
                        <label
                          htmlFor={`heading-${r.id}`}
                          className="block text-sm font-medium text-slate-200"
                        >
                          Heading on the public page
                        </label>
                        <p className="mt-0.5 text-xs text-slate-500">
                          Blank uses the question as it was typed. The
                          owner&apos;s own list keeps their words either way,
                          and the page&apos;s address is set at the first
                          publish.
                        </p>
                        <input
                          id={`heading-${r.id}`}
                          type="text"
                          maxLength={120}
                          value={headingDraft}
                          placeholder={detail.title}
                          onChange={(e) => setHeadingDraft(e.target.value)}
                          className="mt-2 w-full rounded-lg border border-slate-600 bg-slate-900 px-3 py-2 text-sm text-slate-100 placeholder-slate-600 focus:border-gold-500 focus:outline-none"
                        />
                        <div className="mt-3 flex flex-wrap items-center gap-2">
                          {!detail.is_public && (
                            <Button
                              size="sm"
                              disabled={working || detail.blocked}
                              onClick={() =>
                                act(
                                  r.id,
                                  "publish/",
                                  "POST",
                                  {
                                    publish: true,
                                    public_title: headingDraft,
                                    seen_turn_id: detail.last_turn_id,
                                  },
                                  "Published. It is on the Published answers page now.",
                                )
                              }
                            >
                              Publish
                            </Button>
                          )}
                          {detail.is_public && (
                            <>
                              <Button
                                size="sm"
                                variant="secondary"
                                disabled={
                                  working ||
                                  headingDraft.trim() === detail.public_title
                                }
                                onClick={() =>
                                  act(
                                    r.id,
                                    "",
                                    "PATCH",
                                    { public_title: headingDraft },
                                    "Heading saved.",
                                    true,
                                  )
                                }
                              >
                                Save heading
                              </Button>
                              {detail.turns_since_published > 0 && (
                                <Button
                                  size="sm"
                                  disabled={working || detail.blocked}
                                  onClick={() =>
                                    act(
                                      r.id,
                                      "publish/",
                                      "POST",
                                      {
                                        publish: true,
                                        public_title: headingDraft,
                                        seen_turn_id: detail.last_turn_id,
                                      },
                                      "Published again, with the turns added since.",
                                    )
                                  }
                                >
                                  Publish again with the new turns
                                </Button>
                              )}
                              <Button
                                size="sm"
                                variant="ghost"
                                disabled={working}
                                onClick={() =>
                                  act(
                                    r.id,
                                    "publish/",
                                    "POST",
                                    { publish: false },
                                    "Unpublished. The page can take up to ten minutes to go.",
                                  )
                                }
                              >
                                Unpublish
                              </Button>
                            </>
                          )}
                          {detail.blocked && (
                            <span className="text-xs text-red-300">
                              It cannot be published as it stands.
                            </span>
                          )}
                        </div>
                      </div>
                    </>
                  )}
                </div>
              )}
            </li>
          );
        })}
      </ul>
    </div>
  );
}
