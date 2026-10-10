"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Globe, History, MoreHorizontal, X } from "lucide-react";
import SiteHeader from "@/components/SiteHeader";
import { useAuth } from "@/contexts/AuthContext";
import { LoginModal, RegisterModal } from "@/components/auth";
import { useSocrates } from "@/hooks/useSocrates";
import { useGlossaryTerms } from "@/hooks/useGlossaryTerms";
import { companyAPI, socratesAPI } from "@/lib/api";
import { receiptLine, ASK_SOCRATES_PATH } from "@/lib/socrates";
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
 * Query parameters: ?q= sends a question on arrival (the public answer
 * page's "ask your own" and the homepage hero); ?company=<id> scopes the
 * dialogue; ?dialogue=<id> opens a saved one (the modal's "Full page").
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
  const [menuOpen, setMenuOpen] = useState(false);
  const [publishing, setPublishing] = useState(false);
  /* A ?q= question waits until the scope from ?company= has settled. */
  const [pendingQ, setPendingQ] = useState<string | null>(null);
  const [dialogueMeta, setDialogueMeta] = useState<{
    listed_in_agora: boolean;
    is_public: boolean;
    public_slug: string | null;
  } | null>(null);

  const {
    dialogueId,
    dialoguesVersion,
    scope,
    setCompanyScope,
    isSignedIn,
    isStaff,
    isLoading,
    allSources,
    lastAssistant,
    send,
    reset,
    loadDialogue,
    deleteDialogue,
  } = chat;

  useEffect(() => {
    trackSocrates("open", { surface: "page" });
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
    (async () => {
      if (dialogue && isSignedIn) {
        try {
          const d = await loadDialogue(parseInt(dialogue, 10));
          setDialogueMeta({
            listed_in_agora: d.listed_in_agora,
            is_public: d.is_public,
            public_slug: d.public_slug,
          });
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
      if (q) setPendingQ(q);
      if (q || company || dialogue) router.replace(ASK_SOCRATES_PATH);
    })();
    // The ref guards this to one run; params are read, not depended on.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [authLoading]);

  // `send` is rebuilt whenever the scope changes, so by the time this runs
  // for a ?company=&q= arrival the question goes out scoped.
  useEffect(() => {
    if (!pendingQ || isLoading) return;
    const q = pendingQ;
    setPendingQ(null);
    send(q);
  }, [pendingQ, isLoading, send]);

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

  // Keep the dialogue menu's facts in step with the active dialogue.
  useEffect(() => {
    if (!dialogueId) {
      setDialogueMeta(null);
      return;
    }
    let cancelled = false;
    socratesAPI
      .getDialogue(dialogueId)
      .then((d) => {
        if (!cancelled)
          setDialogueMeta({
            listed_in_agora: d.listed_in_agora,
            is_public: d.is_public,
            public_slug: d.public_slug,
          });
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [dialogueId, dialoguesVersion]);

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
      setDialogueMeta({ ...dialogueMeta });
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
        listed_in_agora: d.listed_in_agora,
        is_public: d.is_public,
        public_slug: d.public_slug,
      });
    } catch {
      /* shown as unchanged */
    } finally {
      setPublishing(false);
    }
  };

  const receipt = receiptLine(lastAssistant?.toolsCalled);

  return (
    <div className="flex min-h-screen flex-col">
      <SiteHeader
        active={ASK_SOCRATES_PATH}
        onLoginClick={() => setShowLogin(true)}
        onRegisterClick={() => setShowRegister(true)}
      />

      <div className="mx-auto flex w-full max-w-7xl flex-1 flex-col px-4 pb-4 pt-4 sm:px-6 lg:px-8">
        {/* ── Page header ── */}
        <div className="mb-3 flex items-center gap-3 sm:gap-4">
          <SocratesMascot
            className="w-14 sm:w-16"
            surface="page"
            onAsk={() => composerRef.current?.focus()}
          />
          <div className="min-w-0 flex-1">
            <h1 className="font-display text-xl font-semibold italic tracking-tight text-gold-400 sm:text-2xl">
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
                  onClick={() => setMenuOpen((o) => !o)}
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
        <div className="grid min-h-0 flex-1 gap-5 lg:grid-cols-[230px_minmax(0,1fr)_300px] lg:h-[calc(100dvh-11rem)]">
          <DialoguesRail
            className="hidden lg:flex"
            activeId={dialogueId}
            version={dialoguesVersion}
            signedIn={isSignedIn}
            onOpen={openDialogue}
            onNew={startNew}
            onDelete={deleteDialogue}
          />

          <main className="flex h-[calc(100dvh-13rem)] min-h-[28rem] flex-col rounded-2xl border border-slate-700/60 bg-slate-900/60 lg:h-auto">
            <SocratesConversation
              chat={chat}
              variant="page"
              glossary={glossary}
              inlineSources="mobile"
              composerRef={composerRef}
              onSignIn={() => setShowLogin(true)}
              onRegister={() => setShowRegister(true)}
              className="px-3 sm:px-4"
            />
          </main>

          <EvidencePanel
            className="hidden lg:flex"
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
              activeId={dialogueId}
              version={dialoguesVersion}
              signedIn={isSignedIn}
              onOpen={openDialogue}
              onNew={startNew}
              onDelete={deleteDialogue}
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
