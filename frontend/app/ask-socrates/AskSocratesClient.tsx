"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Check, Globe, History, MoreHorizontal, X } from "lucide-react";
import SiteHeader from "@/components/SiteHeader";
import { Button } from "@/components/ui/Button";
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
import type { SocratesReceipt } from "@/lib/receipts";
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
  const { isLoading: authLoading, user } = useAuth();
  const isSuperuser = Boolean(user?.is_superuser);
  const chat = useSocrates({ surface: "page" });
  const glossary = useGlossaryTerms();
  const composerRef = useRef<HTMLTextAreaElement | null>(null);

  const [showLogin, setShowLogin] = useState(false);
  // The receipt the reader opened from a marker ("Show me the receipts").
  const [cited, setCited] = useState<SocratesReceipt | null>(null);
  const [showRegister, setShowRegister] = useState(false);
  const [railOpen, setRailOpen] = useState(false);
  /* The dialogue list, fetched once here and handed to both rails (the
     desktop column and the phone drawer), so a phone does not fetch it for
     a rail it never sees. */
  const [rows, setRows] = useState<SocratesDialogueRow[]>([]);
  const [rowsLoaded, setRowsLoaded] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);
  /* The empty box's grey hint when the visitor arrived by the homepage
     mascot (?hint=); null leaves the conversation's default. */
  const [composerHint, setComposerHint] = useState<string | null>(null);
  /* The server's refusal of "Ask this every Saturday" (the three-question
     limit), shown under the item until the menu is next opened. */
  const [recurringError, setRecurringError] = useState<string | null>(null);
  // One of the menu's switches is saving; the others wait for it.
  const [menuBusy, setMenuBusy] = useState(false);
  /* The editor's request to publish the open dialogue (the banner over the
     conversation): its answer is saving; the dialogue a save failed on; and
     the dialogue the reader allowed in this page load, for the thank-you
     line. */
  const [requestBusy, setRequestBusy] = useState(false);
  const [requestFailed, setRequestFailed] = useState<number | null>(null);
  const [requestAllowed, setRequestAllowed] = useState<number | null>(null);

  const {
    setInput,
    dialogueId,
    dialogueMeta,
    setDialogueMeta,
    dialoguesVersion,
    scope,
    setCompanyScope,
    isSignedIn,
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
        // The question a link carried with its dialogue stays with it
        // through sign-in (the cap reminder's "Ask it": a follow-up typed
        // into the conversation it belongs to).
        router.replace(
          keepDialogue
            ? `${ASK_SOCRATES_PATH}?dialogue=${encodeURIComponent(dialogue!)}${
                q ? `&q=${encodeURIComponent(q)}` : ""
              }`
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

  /* The cached render of a page the server has just taken down. Only drops
     it sooner: when the Server Action fails (a page left open across a
     deploy calls an action id the new build does not know), the ISR window
     takes the render down instead, and the change on the server stands. */
  const dropPublicRender = useCallback(async (slug: string | null) => {
    if (!slug) return;
    try {
      await revalidatePublicAnswer(slug);
    } catch {
      /* see above */
    }
  }, []);

  const removeDialogue = useCallback(
    async (id: number) => {
      const row = rows.find((r) => r.id === id);
      await deleteDialogue(id);
      setRows((prev) => prev.filter((r) => r.id !== id));
      // After the delete: until 2026-11-23 this awaited the action bare, so
      // after a deploy it rejected with the row already gone.
      if (row?.is_public) await dropPublicRender(row.public_slug);
    },
    [rows, deleteDialogue, dropPublicRender],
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

  /* A change to the open dialogue's brief, applied only while that dialogue
     is still the one open: a save that answers after the reader opened
     another must not write into it. Until 2026-11-23 the Agora and Saturday
     switches undid a failed save by restoring the whole brief captured at the
     click, which could put the previous dialogue back. */
  const patchMeta = useCallback(
    (
      id: number,
      fields: {
        listed_in_agora?: boolean;
        recurring_weekly?: boolean;
        publish_consent?: boolean;
        publish_requested?: boolean;
        thesis_reasons_public?: boolean;
        is_public?: boolean;
        public_slug?: string | null;
      },
    ) => setDialogueMeta((m) => (m && m.id === id ? { ...m, ...fields } : m)),
    [setDialogueMeta],
  );

  const toggleAgora = async () => {
    if (!dialogueId || !dialogueMeta || menuBusy) return;
    const id = dialogueId;
    const next = !dialogueMeta.listed_in_agora;
    setMenuBusy(true);
    patchMeta(id, { listed_in_agora: next });
    try {
      await socratesAPI.updateDialogue(id, { listed_in_agora: next });
    } catch {
      patchMeta(id, { listed_in_agora: !next });
    } finally {
      setMenuBusy(false);
    }
  };

  /* The answer's dialogue brief carries the flag; a dialogue opened from
     the rail has it on its list row instead. */
  const recurringOn =
    dialogueMeta?.recurring_weekly ??
    rows.find((r) => r.id === dialogueId)?.recurring_weekly ??
    false;

  const toggleRecurring = async () => {
    if (!dialogueId || !dialogueMeta || menuBusy) return;
    const id = dialogueId;
    const next = !recurringOn;
    setRecurringError(null);
    setMenuBusy(true);
    patchMeta(id, { recurring_weekly: next });
    try {
      // Since 2026-12-06 (the owner) the menu does what the button under the
      // answer does: switching it on also switches the Saturday email on,
      // the words under the item being the consent. Off leaves the email.
      await socratesAPI.updateDialogue(
        id,
        next
          ? { recurring_weekly: true, saturday_email: true }
          : { recurring_weekly: false },
      );
      setRows((prev) =>
        prev.map((r) => (r.id === id ? { ...r, recurring_weekly: next } : r)),
      );
    } catch (e) {
      patchMeta(id, { recurring_weekly: !next });
      setRecurringError(
        e instanceof ApiError && e.status === 400
          ? e.message
          : "Could not change it. Try again.",
      );
    } finally {
      setMenuBusy(false);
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

  /* Only a failed save is undone. Until 2026-11-23 the revalidation below
     sat inside the same try, so when it threw (a page left open across a
     deploy calls a Server Action id the new build does not know) the switch
     flipped back to the opposite of what the server had saved, with the
     withdrawn page's link restored. Updates apply to the dialogue still
     open, and a second click waits for the first.
     Since 2026-12-07 it takes the value to save and says whether it was
     saved: the banner's Allow (the editor's request to publish, below)
     switches consent on through it and has to know. The menu's switch is
     the same save with the value flipped. */
  const saveConsent = async (next: boolean): Promise<boolean> => {
    if (!dialogueId || !dialogueMeta || menuBusy) return false;
    const id = dialogueId;
    setMenuBusy(true);
    patchMeta(id, { publish_consent: next });
    let d: Awaited<ReturnType<typeof socratesAPI.updateDialogue>>;
    try {
      d = await socratesAPI.updateDialogue(id, { publish_consent: next });
    } catch {
      patchMeta(id, { publish_consent: !next });
      setMenuBusy(false);
      return false;
    }
    patchMeta(id, {
      publish_consent: d.publish_consent ?? next,
      // The server's word: consent answers the editor's request.
      publish_requested: d.publish_requested ?? false,
      is_public: d.is_public,
      public_slug: d.public_slug,
    });
    setRows((prev) =>
      prev.map((r) =>
        r.id === id
          ? {
              ...r,
              publish_consent: next,
              publish_requested: d.publish_requested ?? false,
              is_public: d.is_public,
            }
          : r,
      ),
    );
    trackSocrates("publish_consent", { on: next ? 1 : 0 });
    setMenuBusy(false);
    if (!next && !d.is_public) await dropPublicRender(d.public_slug);
    return true;
  };
  const toggleConsent = () => saveConsent(!consentOn);

  /* The editor's "Ask to publish" (2026-12-07): he has asked to publish the
     open dialogue as a public answer and its owner has not answered. Carried
     as the consent flag is: on the dialogue's brief, else on its rail row.
     The banner over the conversation answers it. Allow is the consent
     switch above, switched on; "No thanks" declines the request, which the
     server then never shows again, and leaves consent off. */
  const publishRequested =
    dialogueMeta?.publish_requested ??
    rows.find((r) => r.id === dialogueId)?.publish_requested ??
    false;

  const answerPublishRequest = async (allow: boolean) => {
    if (!dialogueId || requestBusy) return;
    const id = dialogueId;
    setRequestBusy(true);
    setRequestFailed(null);
    let saved = false;
    if (allow) {
      saved = await saveConsent(true);
    } else {
      try {
        const d = await socratesAPI.updateDialogue(id, {
          publish_request: "declined",
        });
        const still = d.publish_requested ?? false;
        patchMeta(id, { publish_requested: still });
        setRows((prev) =>
          prev.map((r) =>
            r.id === id ? { ...r, publish_requested: still } : r,
          ),
        );
        saved = true;
      } catch {
        /* not saved: the banner stays, with its line */
      }
    }
    setRequestBusy(false);
    if (!saved) {
      setRequestFailed(id);
      return;
    }
    if (allow) setRequestAllowed(id);
    trackSocrates("publish_request", { answer: allow ? "allow" : "decline" });
  };

  /* Not for the editor's own account, which publishes its dialogues without
     asking (the condition the consent prompt under an answer uses). */
  const showPublishRequest =
    isSignedIn && !isSuperuser && !!dialogueId && publishRequested;
  const showPublishThanks =
    !showPublishRequest &&
    !!dialogueId &&
    requestAllowed === dialogueId &&
    consentOn;

  /* Cross-Examine My Thesis: "Show my reasons if published". Off by
     default; a public page reads it on every request, so a page already up
     shows or hides the reasons as soon as its cached copy is dropped. */
  const isThesis =
    dialogueMeta?.thesis ??
    rows.find((r) => r.id === dialogueId)?.thesis ??
    false;
  const reasonsOn =
    dialogueMeta?.thesis_reasons_public ??
    rows.find((r) => r.id === dialogueId)?.thesis_reasons_public ??
    false;
  const toggleReasons = async () => {
    if (!dialogueId || !dialogueMeta || menuBusy) return;
    const id = dialogueId;
    const next = !reasonsOn;
    setMenuBusy(true);
    patchMeta(id, { thesis_reasons_public: next });
    let d: Awaited<ReturnType<typeof socratesAPI.updateDialogue>>;
    try {
      d = await socratesAPI.updateDialogue(id, { thesis_reasons_public: next });
    } catch {
      patchMeta(id, { thesis_reasons_public: !next });
      setMenuBusy(false);
      return;
    }
    setRows((prev) =>
      prev.map((r) =>
        r.id === id ? { ...r, thesis_reasons_public: next } : r,
      ),
    );
    trackSocrates("thesis_reasons_public", { on: next ? 1 : 0 });
    setMenuBusy(false);
    if (d.is_public) await dropPublicRender(d.public_slug);
  };

  /* "Take down the public page": the owner's, whoever published it. Until
     2026-11-23 a page its owner had published from the old menu item could
     not be taken down by them at all. */
  const takeDownPage = async () => {
    if (!dialogueId || !dialogueMeta?.is_public || menuBusy) return;
    const id = dialogueId;
    setMenuBusy(true);
    let d: Awaited<ReturnType<typeof socratesAPI.updateDialogue>>;
    try {
      d = await socratesAPI.updateDialogue(id, { is_public: false });
    } catch {
      setMenuBusy(false);
      return;
    }
    patchMeta(id, { is_public: d.is_public, public_slug: d.public_slug });
    setRows((prev) =>
      prev.map((r) => (r.id === id ? { ...r, is_public: d.is_public } : r)),
    );
    trackSocrates("public_page_taken_down", {});
    setMenuBusy(false);
    if (!d.is_public) await dropPublicRender(d.public_slug);
  };

  const receipt = receiptLine(lastAssistant?.toolsCalled);
  // Shown only while the answer it belongs to is on screen: another
  // dialogue, or a new one, has other receipts.
  const citedLive =
    cited && chat.messages.some((m) => m.receipts?.includes(cited))
      ? cited
      : null;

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
                      disabled={menuBusy}
                      onClick={toggleAgora}
                      className="block w-full px-4 py-2.5 text-left text-sm text-slate-200 hover:bg-slate-800 disabled:cursor-wait disabled:opacity-60"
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
                      disabled={menuBusy}
                      onClick={toggleRecurring}
                      className="block w-full border-t border-slate-800 px-4 py-2.5 text-left text-sm text-slate-200 hover:bg-slate-800 disabled:cursor-wait disabled:opacity-60"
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
                        here and mailed in your Saturday email: turning this on
                        switches that email on. Counts toward that day&apos;s
                        questions.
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
                    {/* The superuser publishes their own dialogues without
                        it; the switch is for everyone else. */}
                    {!isSuperuser && (
                      <button
                        type="button"
                        role="menuitemcheckbox"
                        aria-checked={consentOn}
                        disabled={menuBusy}
                        onClick={toggleConsent}
                        className="block w-full border-t border-slate-800 px-4 py-2.5 text-left text-sm text-slate-200 hover:bg-slate-800 disabled:cursor-wait disabled:opacity-60"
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
                    {isThesis && (
                      <button
                        type="button"
                        role="menuitemcheckbox"
                        aria-checked={reasonsOn}
                        disabled={menuBusy}
                        onClick={toggleReasons}
                        data-testid="thesis-reasons-switch"
                        className="block w-full border-t border-slate-800 px-4 py-2.5 text-left text-sm text-slate-200 hover:bg-slate-800 disabled:cursor-wait disabled:opacity-60"
                      >
                        <span className="flex items-center justify-between gap-2">
                          Show my reasons if published
                          {reasonsOn && (
                            <Check
                              className="h-4 w-4 shrink-0 text-gold-400"
                              aria-hidden="true"
                            />
                          )}
                        </span>
                        <span className="block text-xs text-slate-500">
                          Off, a published page shows &ldquo;A thesis on the
                          company, cross-examined&rdquo; and Socrates&apos;
                          facts, not your own reasons.
                        </span>
                      </button>
                    )}
                    {/* No Publish item here (it was, for staff, until
                        2026-11-22): which answers are public is chosen on
                        /admin/socrates-answers, by the superuser. */}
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
                    {dialogueMeta?.is_public && (
                      <button
                        type="button"
                        role="menuitem"
                        disabled={menuBusy}
                        onClick={takeDownPage}
                        className="block w-full border-t border-slate-800 px-4 py-2.5 text-left text-sm text-slate-200 hover:bg-slate-800 disabled:cursor-wait disabled:opacity-60"
                      >
                        Take down the public page
                        <span className="block text-xs text-slate-500">
                          The dialogue stays here. Only the editor can put a
                          page back up.
                        </span>
                      </button>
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
            {/* The editor's request to publish the open dialogue
                (2026-12-07): over the conversation and outside its list,
                so from lg it stays put while the answers scroll. Once
                allowed, one line of thanks for the rest of the visit. */}
            {showPublishRequest ? (
              <div
                data-testid="publish-request"
                className="shrink-0 rounded-t-2xl border-b border-gold-500/30 bg-gold-500/5 px-4 py-3 sm:px-5"
              >
                <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:gap-4">
                  <p className="min-w-0 flex-1 text-sm leading-relaxed text-slate-200">
                    The editor would like to publish this dialogue as a public
                    answer. Your name is never shown, only the questions and
                    Socrates&apos;s answers.
                  </p>
                  <div className="flex shrink-0 items-center gap-2">
                    <Button
                      variant="secondary"
                      size="sm"
                      disabled={requestBusy}
                      onClick={() => answerPublishRequest(true)}
                    >
                      Allow
                    </Button>
                    <button
                      type="button"
                      disabled={requestBusy}
                      onClick={() => answerPublishRequest(false)}
                      className="min-h-11 px-2 text-sm text-slate-400 underline-offset-2 transition-colors hover:text-gold-300 hover:underline disabled:opacity-60 lg:min-h-9"
                    >
                      No thanks
                    </button>
                  </div>
                </div>
                {requestFailed === dialogueId && (
                  <p role="alert" className="mt-1 text-xs text-red-300">
                    Could not save that. Try again.
                  </p>
                )}
              </div>
            ) : showPublishThanks ? (
              <p
                data-testid="publish-request-allowed"
                className="flex shrink-0 items-center gap-2 rounded-t-2xl border-b border-slate-700/60 px-4 py-2.5 text-sm text-gold-300 sm:px-5"
              >
                <Check className="h-4 w-4 shrink-0" aria-hidden="true" />
                <span className="min-w-0">
                  Thank you. The editor can publish it now; you can take it back
                  from the dialogue&apos;s menu.
                </span>
              </p>
            ) : null}
            <SocratesConversation
              chat={chat}
              variant="page"
              glossary={glossary}
              inlineSources="mobile"
              composerRef={composerRef}
              hint={composerHint}
              onSignIn={() => setShowLogin(true)}
              onRegister={() => setShowRegister(true)}
              onReceipt={(r) => {
                // The Evidence panel shows from lg; below it the
                // conversation opens the receipt as a sheet.
                if (!window.matchMedia("(min-width: 1024px)").matches)
                  return false;
                setCited(r);
                return true;
              }}
              className="px-3 sm:px-4"
            />
          </main>

          <EvidencePanel
            className="hidden lg:flex lg:min-h-0 lg:overflow-hidden"
            sources={allSources}
            receipt={receipt}
            working={isLoading}
            cited={citedLive}
            onCloseCited={() => setCited(null)}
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
