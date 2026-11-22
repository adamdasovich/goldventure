"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Check, Globe, History, MoreHorizontal, X } from "lucide-react";
import SiteHeader from "@/components/SiteHeader";
import { useAuth } from "@/contexts/AuthContext";
import { LoginModal, RegisterModal } from "@/components/auth";
import { useSocrates } from "@/hooks/useSocrates";
import { useGlossaryTerms } from "@/hooks/useGlossaryTerms";
import {
  ApiError,
  companyAPI,
  socratesAPI,
  type SocratesDialogueRow,
} from "@/lib/api";
import { revalidatePublicAnswer } from "./actions";
import {
  receiptLine,
  ASK_SOCRATES_HINT_PARAM,
  ASK_SOCRATES_PATH,
  CAPABILITIES_HINT,
} from "@/lib/socrates";
import { trackSocrates } from "@/lib/analytics";
import SocratesConversation from "@/components/socrates/SocratesConversation";
import EvidencePanel from "@/components/socrates/EvidencePanel";
import DialoguesRail from "@/components/socrates/DialoguesRail";
import SocratesMascot from "@/components/socrates/SocratesMascot";

/**
 * /ask-socrates — the full page. Three columns from lg: the dialogues rail,
 * the conversation, the Evidence panel. Below lg the rail is a drawer and
 * the sources sit under each answer.
 *
 * Query parameters: ?q= prefills and focuses the composer (the public answer
 * page's "ask your own" and the homepage hero) -- it never sends, so a link
 * from elsewhere cannot spend a visitor's quota or a Claude call on arrival;
 * ?hint=capabilities (the homepage mascot) leaves the box empty and makes
 * its grey hint the capabilities question;
 * ?company=<id> scopes the dialogue; ?dialogue=<id> opens a saved one (the
 * modal's "Full page").
 */
export default function AskSocratesClient() {
  const router = useRouter();
  const params = useSearchParams();
  const { isLoading: authLoading } = useAuth();
  const chat = useSocrates({ surface: "page" });
  const glossary = useGlossaryTerms();
  const composerRef = useRef<HTMLTextAreaElement | null>(null);

  const [showLogin, setShowLogin] = useState(false);
  const [showRegister, setShowRegister] = useState(false);
  const [railOpen, setRailOpen] = useState(false);
  /* The dialogue list, fetched once here and handed to both rails (the
     desktop column and the phone drawer), so a phone does not fetch it for
     a rail it never sees. */
  const [rows, setRows] = useState<SocratesDialogueRow[]>([]);
  const [rowsLoaded, setRowsLoaded] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);
  const [publishing, setPublishing] = useState(false);
  /* The empty box's grey hint when the visitor arrived by the homepage
     mascot (?hint=); null leaves the conversation's default. */
  const [composerHint, setComposerHint] = useState<string | null>(null);
  /* The server's refusal of "Ask this every Saturday" (the three-question
     limit), shown under the item until the menu is next opened. */
  const [recurringError, setRecurringError] = useState<string | null>(null);

  const {
    setInput,
    dialogueId,
    dialogueMeta,
    setDialogueMeta,
    dialoguesVersion,
    bumpDialogues,
    scope,
    setCompanyScope,
    isSignedIn,
    isStaff,
    isLoading,
    allSources,
    lastAssistant,
    reset,
    loadDialogue,
    deleteDialogue,
  } = chat;

  useEffect(() => {
    trackSocrates("page_load", { surface: "page" });
  }, []);

  // Arrival parameters, once, after the auth state has loaded from storage
  // (a ?dialogue= needs the token to fetch it).
  const handledParams = useRef(false);
  useEffect(() => {
    if (handledParams.current || authLoading) return;
    handledParams.current = true;
    const q = params.get("q");
    const company = params.get("company");
    const dialogue = params.get("dialogue");
    const hint = params.get("hint");
    (async () => {
      if (dialogue && isSignedIn) {
        try {
          await loadDialogue(parseInt(dialogue, 10));
        } catch {
          /* a deleted or foreign dialogue: start fresh */
        }
      } else if (company) {
        try {
          const c = await companyAPI.getById(parseInt(company, 10));
          setCompanyScope({ id: c.id, name: c.name, slug: c.slug });
        } catch {
          /* unknown company: unscoped */
        }
      }
      if (q) {
        // Prefill only: the visitor reads the question and presses send.
        setInput(q);
        composerRef.current?.focus();
      } else if (hint === ASK_SOCRATES_HINT_PARAM) {
        // The homepage mascot: the box stays empty and its grey hint
        // suggests the capabilities question. The words are the page's own
        // (CAPABILITIES_HINT), never the URL's.
        setComposerHint(CAPABILITIES_HINT);
        composerRef.current?.focus();
      }
      // A ?dialogue= link (the Saturday email's "Read the full answer") for
      // a visitor who is not signed in: keep it in the address and ask them
      // to sign in. Sign-in reloads this URL, and the dialogue then opens.
      // Stripping it, as for the other parameters, left an empty page.
      const keepDialogue = Boolean(dialogue && !isSignedIn);
      if (keepDialogue) setShowLogin(true);
      if (q || company || hint || (dialogue && !keepDialogue)) {
        router.replace(
          keepDialogue
            ? `${ASK_SOCRATES_PATH}?dialogue=${encodeURIComponent(dialogue!)}`
            : ASK_SOCRATES_PATH,
        );
      }
    })();
    // The ref guards this to one run; params are read, not depended on.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [authLoading]);

  // "/" focuses the composer when nothing else has focus.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "/" || e.metaKey || e.ctrlKey || e.altKey) return;
      const t = e.target as HTMLElement | null;
      const tag = t?.tagName?.toLowerCase();
      if (tag === "input" || tag === "textarea" || t?.isContentEditable) return;
      e.preventDefault();
      composerRef.current?.focus();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  useEffect(() => {
    if (!isSignedIn) {
      // eslint-disable-next-line react-hooks/set-state-in-effect -- signing out empties the rail; the fetch below is what fills it when signed in
      setRows([]);
      setRowsLoaded(true);
      return;
    }
    let cancelled = false;
    socratesAPI
      .listDialogues()
      .then((r) => {
        if (!cancelled) setRows(r.results ?? []);
      })
      .catch(() => {
        if (!cancelled) setRows([]);
      })
      .finally(() => {
        if (!cancelled) setRowsLoaded(true);
      });
    return () => {
      cancelled = true;
    };
  }, [isSignedIn, dialoguesVersion]);

  const removeDialogue = useCallback(
    async (id: number) => {
      const row = rows.find((r) => r.id === id);
      await deleteDialogue(id);
      setRows((prev) => prev.filter((r) => r.id !== id));
      if (row?.is_public) await revalidatePublicAnswer(row.public_slug);
    },
    [rows, deleteDialogue],
  );

  const openDialogue = useCallback(
    async (id: number) => {
      setRailOpen(false);
      try {
        await loadDialogue(id);
      } catch {
        /* gone */
      }
    },
    [loadDialogue],
  );

  const startNew = useCallback(() => {
    reset();
    setRailOpen(false);
    setMenuOpen(false);
    composerRef.current?.focus();
  }, [reset]);

  const toggleAgora = async () => {
    if (!dialogueId || !dialogueMeta) return;
    const next = !dialogueMeta.listed_in_agora;
    setDialogueMeta({ ...dialogueMeta, listed_in_agora: next });
    try {
      await socratesAPI.updateDialogue(dialogueId, { listed_in_agora: next });
    } catch {
      setDialogueMeta({ ...dialogueMeta, listed_in_agora: !next });
    }
  };

  /* The answer's dialogue brief carries the flag; a dialogue opened from
     the rail has it on its list row instead. */
  const recurringOn =
    dialogueMeta?.recurring_weekly ??
    rows.find((r) => r.id === dialogueId)?.recurring_weekly ??
    false;

  const toggleRecurring = async () => {
    if (!dialogueId || !dialogueMeta) return;
    const next = !recurringOn;
    setRecurringError(null);
    setDialogueMeta({ ...dialogueMeta, recurring_weekly: next });
    try {
      await socratesAPI.updateDialogue(dialogueId, { recurring_weekly: next });
      setRows((prev) =>
        prev.map((r) =>
          r.id === dialogueId ? { ...r, recurring_weekly: next } : r,
        ),
      );
    } catch (e) {
      setDialogueMeta({ ...dialogueMeta, recurring_weekly: !next });
      setRecurringError(
        e instanceof ApiError && e.status === 400
          ? e.message
          : "Could not change it. Try again.",
      );
    }
  };

  /* "Allow the editor to publish this dialogue": the reader's say-so, without
     which the editor's queue (/admin/socrates-answers) never sees it. Off by
     default. Switching it off takes down a page the editor published from
     it: the server unpublishes, and the cached page is dropped here. */
  const consentOn =
    dialogueMeta?.publish_consent ??
    rows.find((r) => r.id === dialogueId)?.publish_consent ??
    false;

  const toggleConsent = async () => {
    if (!dialogueId || !dialogueMeta) return;
    const next = !consentOn;
    setDialogueMeta({ ...dialogueMeta, publish_consent: next });
    try {
      const d = await socratesAPI.updateDialogue(dialogueId, {
        publish_consent: next,
      });
      setDialogueMeta({
        ...dialogueMeta,
        publish_consent: d.publish_consent ?? next,
        is_public: d.is_public,
        public_slug: d.public_slug,
      });
      setRows((prev) =>
        prev.map((r) =>
          r.id === dialogueId
            ? { ...r, publish_consent: next, is_public: d.is_public }
            : r,
        ),
      );
      trackSocrates("publish_consent", { on: next ? 1 : 0 });
      if (!next && !d.is_public) await revalidatePublicAnswer(d.public_slug);
    } catch {
      setDialogueMeta({ ...dialogueMeta, publish_consent: !next });
    }
  };

  const togglePublish = async () => {
    if (!dialogueId || !dialogueMeta) return;
    setPublishing(true);
    try {
      const d = await socratesAPI.publishDialogue(
        dialogueId,
        !dialogueMeta.is_public,
      );
      setDialogueMeta({
        id: d.id,
        title: d.title,
        listed_in_agora: d.listed_in_agora,
        publish_consent: d.publish_consent,
        is_public: d.is_public,
        public_slug: d.public_slug,
        recurring_weekly: d.recurring_weekly,
      });
      bumpDialogues();
      if (!d.is_public) await revalidatePublicAnswer(d.public_slug);
    } catch {
      /* shown as unchanged */
    } finally {
      setPublishing(false);
    }
  };

  const receipt = receiptLine(lastAssistant?.toolsCalled);

  return (
    /* From lg the page is exactly the viewport under the beta banner (its
       height is --beta-banner-h, set by BetaBanner while it shows), so the
       conversation column, not the window, scrolls and the composer is
       always in view. A fixed calc() here was 11rem against ~15.5rem of
       chrome, which put the composer under the fold. */
    <div className="flex min-h-screen flex-col lg:h-[calc(100dvh-var(--beta-banner-h,0px))] lg:min-h-0">
      <SiteHeader
        active={ASK_SOCRATES_PATH}
        onLoginClick={() => setShowLogin(true)}
        onRegisterClick={() => setShowRegister(true)}
      />

      <div className="mx-auto flex w-full max-w-7xl flex-1 flex-col px-4 pb-4 pt-4 sm:px-6 lg:min-h-0 lg:px-8 lg:pt-3">
        {/* ── Page header: one line from lg ── */}
        <div className="mb-3 flex items-center gap-3 sm:gap-4 lg:mb-2">
          <SocratesMascot
            className="w-14 sm:w-16 lg:w-11"
            surface="page"
            onAsk={() => composerRef.current?.focus()}
          />
          <div className="min-w-0 flex-1 lg:flex lg:items-baseline lg:gap-3">
            <h1 className="font-display text-xl font-semibold italic tracking-tight text-gold-400 sm:text-2xl lg:shrink-0 lg:text-xl">
              Ask Socrates
            </h1>
            <p className="truncate text-sm text-slate-400">
              He reads the filings. You keep the judgment.
              {scope ? (
                <>
                  {" "}
                  &middot; on{" "}
                  <span className="text-gold-300">{scope.companyName}</span>
                </>
              ) : null}
            </p>
          </div>
          <div className="flex shrink-0 items-center gap-1">
            <button
              type="button"
              onClick={() => setRailOpen(true)}
              className="inline-flex min-h-11 items-center gap-1.5 rounded-lg border border-slate-700 px-3 text-sm text-slate-300 hover:border-gold-500/50 hover:text-gold-300 lg:hidden"
              aria-label="Dialogues"
            >
              <History className="h-4 w-4" />
              <span className="hidden sm:inline">Dialogues</span>
            </button>
            {dialogueId && (
              <div className="relative">
                <button
                  type="button"
                  onClick={() => {
                    setMenuOpen((o) => !o);
                    setRecurringError(null);
                  }}
                  aria-haspopup="menu"
                  aria-expanded={menuOpen}
                  aria-label="Dialogue options"
                  className="inline-flex h-11 w-11 items-center justify-center rounded-lg border border-slate-700 text-slate-300 hover:border-gold-500/50 hover:text-gold-300"
                >
                  <MoreHorizontal className="h-4 w-4" />
                </button>
                {menuOpen && (
                  <div
                    role="menu"
                    className="absolute right-0 top-full z-30 mt-1 w-72 overflow-hidden rounded-xl border border-slate-700 bg-slate-900 shadow-2xl shadow-black/60"
                  >
                    <button
                      type="button"
                      role="menuitem"
                      onClick={startNew}
                      className="block w-full px-4 py-2.5 text-left text-sm text-slate-200 hover:bg-slate-800"
                    >
                      New dialogue
                    </button>
                    <button
                      type="button"
                      role="menuitemcheckbox"
                      aria-checked={dialogueMeta?.listed_in_agora ?? true}
                      onClick={toggleAgora}
                      className="block w-full px-4 py-2.5 text-left text-sm text-slate-200 hover:bg-slate-800"
                    >
                      {dialogueMeta?.listed_in_agora === false
                        ? "Let my questions appear in the Agora"
                        : "Keep this dialogue out of the Agora"}
                      <span className="block text-xs text-slate-500">
                        The Agora shows questions only, never who asked.
                      </span>
                    </button>
                    <button
                      type="button"
                      role="menuitemcheckbox"
                      aria-checked={recurringOn}
                      onClick={toggleRecurring}
                      className="block w-full border-t border-slate-800 px-4 py-2.5 text-left text-sm text-slate-200 hover:bg-slate-800"
                    >
                      <span className="flex items-center justify-between gap-2">
                        Ask this every Saturday
                        {recurringOn && (
                          <Check
                            className="h-4 w-4 shrink-0 text-gold-400"
                            aria-hidden="true"
                          />
                        )}
                      </span>
                      <span className="block text-xs text-slate-500">
                        Asked again early each Saturday. The answer is added
                        here and to your Saturday email if you get it. Counts
                        toward that day&apos;s questions.
                      </span>
                    </button>
                    {recurringError && (
                      <p
                        role="alert"
                        className="px-4 pb-2.5 text-xs text-red-300"
                      >
                        {recurringError}
                      </p>
                    )}
                    {/* Staff publish their own without it; the switch is
                        for everyone else. */}
                    {!isStaff && (
                      <button
                        type="button"
                        role="menuitemcheckbox"
                        aria-checked={consentOn}
                        onClick={toggleConsent}
                        className="block w-full border-t border-slate-800 px-4 py-2.5 text-left text-sm text-slate-200 hover:bg-slate-800"
                      >
                        <span className="flex items-center justify-between gap-2">
                          Allow the editor to publish this dialogue
                          {consentOn && (
                            <Check
                              className="h-4 w-4 shrink-0 text-gold-400"
                              aria-hidden="true"
                            />
                          )}
                        </span>
                        <span className="block text-xs text-slate-500">
                          If the editor picks it, your questions and
                          Socrates&apos; answers go on the Published answers
                          page, never who asked. Switch this off or delete the
                          dialogue to take the page down.
                        </span>
                      </button>
                    )}
                    {isStaff && (
                      <button
                        type="button"
                        role="menuitem"
                        disabled={publishing}
                        onClick={togglePublish}
                        className="block w-full border-t border-slate-800 px-4 py-2.5 text-left text-sm text-gold-300 hover:bg-slate-800 disabled:opacity-50"
                      >
                        {dialogueMeta?.is_public
                          ? "Unpublish"
                          : "Publish as a public answer"}
                        <span className="block text-xs text-slate-500">
                          Staff only. Published at /ask-socrates/q/&lt;slug&gt;.
                        </span>
                      </button>
                    )}
                    {dialogueMeta?.is_public && dialogueMeta.public_slug && (
                      <Link
                        href={`${ASK_SOCRATES_PATH}/q/${dialogueMeta.public_slug}`}
                        role="menuitem"
                        className="flex items-center gap-2 border-t border-slate-800 px-4 py-2.5 text-sm text-slate-200 hover:bg-slate-800"
                      >
                        <Globe className="h-4 w-4 text-gold-400" />
                        View the public page
                      </Link>
                    )}
                  </div>
                )}
              </div>
            )}
          </div>
        </div>

        {/* ── Three columns ── */}
        {/* grid-cols-1 is minmax(0,1fr): an auto track took the column's
            min-content width (720px on a 320px phone) and the page scrolled
            sideways. The lg row is minmax(0,1fr) for the same reason
            vertically: an auto row grows to a long answer and pushed the
            composer under the fold; a 1fr row is exactly the space left, so
            each column clips and scrolls inside itself. */}
        <div className="grid min-h-0 flex-1 grid-cols-1 gap-5 lg:grid-cols-[230px_minmax(0,1fr)_300px] lg:grid-rows-[minmax(0,1fr)]">
          <DialoguesRail
            className="hidden lg:flex lg:min-h-0 lg:overflow-hidden"
            rows={rows}
            loaded={rowsLoaded}
            activeId={dialogueId}
            signedIn={isSignedIn}
            onOpen={openDialogue}
            onNew={startNew}
            onDelete={removeDialogue}
          />

          {/* Below lg the conversation flows with the page and the composer
              sticks to the bottom of the viewport; a fixed height here left
              the lower third of the page cropped on a phone (the header,
              beta banner and page header are taller than it allowed for). */}
          <main className="flex min-h-[60dvh] min-w-0 flex-col rounded-2xl border border-slate-700/60 bg-slate-900/60 lg:min-h-0 lg:h-auto lg:overflow-hidden">
            <SocratesConversation
              chat={chat}
              variant="page"
              glossary={glossary}
              inlineSources="mobile"
              composerRef={composerRef}
              hint={composerHint}
              onSignIn={() => setShowLogin(true)}
              onRegister={() => setShowRegister(true)}
              className="px-3 sm:px-4"
            />
          </main>

          <EvidencePanel
            className="hidden lg:flex lg:min-h-0 lg:overflow-hidden"
            sources={allSources}
            receipt={receipt}
            working={isLoading}
          />
        </div>
      </div>

      {/* ── Mobile dialogues drawer ── */}
      {railOpen && (
        <div className="fixed inset-0 z-50 lg:hidden">
          <button
            type="button"
            aria-label="Close dialogues"
            onClick={() => setRailOpen(false)}
            className="absolute inset-0 bg-black/60"
          />
          <div className="absolute inset-y-0 left-0 flex w-[min(20rem,85vw)] flex-col border-r border-slate-700 bg-slate-900 p-4 shadow-2xl">
            <div className="mb-2 flex items-center justify-end">
              <button
                type="button"
                onClick={() => setRailOpen(false)}
                aria-label="Close"
                className="rounded-lg p-2 text-slate-400 hover:text-white"
              >
                <X className="h-5 w-5" />
              </button>
            </div>
            <DialoguesRail
              className="min-h-0 flex-1"
              rows={rows}
              loaded={rowsLoaded}
              activeId={dialogueId}
              signedIn={isSignedIn}
              onOpen={openDialogue}
              onNew={startNew}
              onDelete={removeDialogue}
            />
          </div>
        </div>
      )}

      {showLogin && (
        <LoginModal
          onClose={() => setShowLogin(false)}
          onSwitchToRegister={() => {
            setShowLogin(false);
            setShowRegister(true);
          }}
        />
      )}
      {showRegister && (
        <RegisterModal
          onClose={() => setShowRegister(false)}
          onSwitchToLogin={() => {
            setShowRegister(false);
            setShowLogin(true);
          }}
        />
      )}
    </div>
  );
}
