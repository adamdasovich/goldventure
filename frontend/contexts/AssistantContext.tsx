"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import dynamic from "next/dynamic";
import { usePathname } from "next/navigation";
import { Modal } from "@/components/ui/Modal";
import {
  ASK_SOCRATES_PATH,
  type SocratesPromptScope,
  type SocratesWelcomeOffer,
} from "@/lib/socrates";
import { trackSocrates } from "@/lib/analytics";
import { takePendingAction } from "@/lib/pendingAction";
import { FIRST_OFFER_CLOSED_EVENT } from "@/lib/firstQuestion";
import { loadProofAnswer, loadSignupOffer } from "@/lib/accountCardData";
import { loadQuota } from "@/lib/quota";
import { useAuth } from "./AuthContext";

/* Lazy so Socrates does not sit in the shared bundle on every route.
   It is a large client component and most page loads never open it. */
const loadChatInterface = () => import("@/components/ChatInterface");
const ChatInterface = dynamic(loadChatInterface, {
  ssr: false,
  // The pop-up's code is 13 kB, and on a slow connection it took up to 3.9 s
  // to arrive (measured 2026-11-27) with the screen dimmed and empty. Since
  // 2026-12-06 (the owner) it is fetched when the page is idle, and until it
  // is here the pop-up says so.
  loading: () => (
    <div
      role="status"
      className="flex min-h-[12rem] items-center justify-center p-8 text-sm text-slate-400"
    >
      Opening Socrates&hellip;
    </div>
  ),
});

/** Fetch the pop-up's code ahead of opening it, so a pop-up that opens by
 *  itself (the first-question offer) does not open empty. */
export function preloadAssistant(): Promise<unknown> {
  return loadChatInterface().catch(() => undefined);
}

interface AssistantContextValue {
  /** Open the assistant. Pass a question to send it immediately, `via` to
   *  say which launcher it was (GA4 `socrates_open`), and a company to send
   *  the question under its scope. */
  open: (
    prompt?: string,
    via?: string,
    scope?: SocratesPromptScope | null,
  ) => void;
  /** A visitor is about to use a launcher that asks a question (pointer
   *  over it, a finger on it, focus in it). With no session, what the
   *  account card shows is asked for now, once a page load, so the pop-up
   *  opens at its full height (lib/accountCardData.ts). Sends nothing. */
  warm: () => void;
  /** Open the assistant on what Socrates can do (the header's "See what
   *  Socrates can do", 2026-12-01): his capabilities as his own message,
   *  the example chips and a live box under it. Nothing is sent. A
   *  launcher, so `socrates_open` with its `via`. */
  openCapabilities: (via?: string) => void;
  /** Open the assistant on the first-question offer: nothing is sent until
   *  the new member taps it. Not a launcher, so no `socrates_open`. */
  openWelcome: (offer: SocratesWelcomeOffer) => void;
  close: () => void;
  isOpen: boolean;
}

const AssistantContext = createContext<AssistantContextValue | null>(null);

/**
 * Ask Socrates, anywhere on the site, as a modal.
 *
 * It lived only on the homepage, which is the wrong place for the thing people
 * come here for — a visitor reading a company page had no way to ask about the
 * company they were looking at. The provider sits in ClientLayout so any
 * header, page or component can call `useAssistant().open()`. The full page
 * is /ask-socrates; the modal is the quick version from inner pages, and
 * Cmd/Ctrl+K opens it from anywhere except the page itself.
 */
export function AssistantProvider({ children }: { children: React.ReactNode }) {
  const [isOpen, setIsOpen] = useState(false);
  const [prompt, setPrompt] = useState<string | undefined>();
  const pathname = usePathname();

  /* A replayed question carries the scope it was asked under, and a
     launcher may pass one (Start here's watched company); open() from any
     other launcher is unscoped, as it always was. */
  const [promptScope, setPromptScope] = useState<SocratesPromptScope | null>(
    null,
  );

  /* The first-question offer (openWelcome). The ref is the offer now on
     screen, read by close(); `welcomeAsked` turns true when any question is
     put in that pop-up, so closing it can be told from using it. */
  const [welcome, setWelcome] = useState<SocratesWelcomeOffer | null>(null);
  const welcomeShown = useRef<SocratesWelcomeOffer | null>(null);
  const welcomeAsked = useRef(false);

  /* The capabilities view (openCapabilities); any other opening clears it. */
  const [capabilities, setCapabilities] = useState(false);

  const { accessToken } = useAuth();

  /* Fetch the pop-up's code once the page is idle, so the first open does
     not wait for it. Not on the full page (it does not use the pop-up),
     and not for a reader who asked the browser to save data. */
  useEffect(() => {
    if (pathname === ASK_SOCRATES_PATH) return;
    const connection = (
      navigator as Navigator & { connection?: { saveData?: boolean } }
    ).connection;
    if (connection?.saveData) return;
    const win = window as Window & {
      requestIdleCallback?: (cb: () => void, o?: { timeout: number }) => number;
      cancelIdleCallback?: (id: number) => void;
    };
    if (win.requestIdleCallback) {
      const id = win.requestIdleCallback(() => void preloadAssistant(), {
        timeout: 5000,
      });
      return () => win.cancelIdleCallback?.(id);
    }
    const t = window.setTimeout(() => void preloadAssistant(), 3000);
    return () => window.clearTimeout(t);
  }, [pathname]);

  const warm = useCallback(() => {
    if (accessToken) {
      // A member: today's count, so a question a launcher sends as the
      // pop-up opens is not sent with none left (lib/quota.ts). Once a
      // page load.
      void loadQuota();
      return;
    }
    void loadSignupOffer();
    void loadProofAnswer();
  }, [accessToken]);

  /* `via` names the launcher (header, mobile_header, guide_chip, ...). Until
     2026-11-26 every launcher sent the same bare event, so GA4 could not
     tell the header button from the phone menu. */
  const open = useCallback(
    (next?: string, via?: string, scope?: SocratesPromptScope | null) => {
      if (next && !accessToken) {
        // A question with no session to send it: the account card is what
        // opens. Ask now for what it shows, so it is there when the pop-up
        // first draws (lib/accountCardData.ts).
        void loadSignupOffer();
        void loadProofAnswer(scope?.companyId);
      }
      // The pop-up's code takes 300ms or more to draw; the count is
      // usually in by then.
      if (accessToken) void loadQuota();
      setPrompt(next);
      setPromptScope(scope ?? null);
      welcomeShown.current = null;
      setWelcome(null);
      setCapabilities(false);
      setIsOpen(true);
      trackSocrates(
        "open",
        via ? { surface: "modal", via } : { surface: "modal" },
      );
    },
    [accessToken],
  );

  const openCapabilities = useCallback(
    (via?: string) => {
      // As open() with no question: a member's count, for a question typed
      // under the list.
      if (accessToken) void loadQuota();
      setPrompt(undefined);
      setPromptScope(null);
      welcomeShown.current = null;
      setWelcome(null);
      setCapabilities(true);
      setIsOpen(true);
      trackSocrates(
        "open",
        via ? { surface: "modal", via } : { surface: "modal" },
      );
    },
    [accessToken],
  );

  const openWelcome = useCallback((offer: SocratesWelcomeOffer) => {
    welcomeAsked.current = false;
    welcomeShown.current = offer;
    setPrompt(undefined);
    setPromptScope(null);
    setCapabilities(false);
    setWelcome(offer);
    setIsOpen(true);
    trackSocrates("first_offer_shown", { key: offer.kind });
  }, []);

  const close = useCallback(() => {
    const offer = welcomeShown.current;
    if (offer && !welcomeAsked.current) {
      trackSocrates("first_offer_closed", { key: offer.kind });
    }
    if (offer) {
      // Asked or not, the new member's next step is the watchlist
      // (components/socrates/WatchlistNudge.tsx).
      window.dispatchEvent(new Event(FIRST_OFFER_CLOSED_EVENT));
    }
    welcomeShown.current = null;
    setWelcome(null);
    setCapabilities(false);
    /* The question a launcher opened with is spent once it has been sent.
       Left in place, Cmd/Ctrl+K reopened the pop-up with it and the new
       conversation sent it again: a second of the day's three, for a
       question already answered (found on production, 2026-11-26). */
    setPrompt(undefined);
    setPromptScope(null);
    setIsOpen(false);
  }, []);

  const onAsked = useCallback(() => {
    welcomeAsked.current = true;
  }, []);

  /* A question asked in the modal by a signed-out visitor, kept through the
     sign-up reload (lib/pendingAction.ts): reopen the modal on the same
     page with it, under the company it was scoped to with @, and the
     conversation sends it on mount. */
  const replayed = useRef(false);
  useEffect(() => {
    if (replayed.current || !accessToken) return;
    replayed.current = true;
    const action = takePendingAction(
      (a) =>
        a.kind === "socrates" &&
        a.surface === "modal" &&
        a.path === window.location.pathname,
    );
    if (!action || action.kind !== "socrates") return;
    trackSocrates("pending_sent", { surface: "modal" });
    // eslint-disable-next-line react-hooks/set-state-in-effect -- the session is restored from storage after mount; this runs once when it appears
    setPrompt(action.question);
    setPromptScope(
      action.companyId
        ? {
            companyId: action.companyId,
            companyName: action.companyName || "this company",
          }
        : null,
    );
    setIsOpen(true);
  }, [accessToken]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        if (pathname?.startsWith(ASK_SOCRATES_PATH)) return;
        e.preventDefault();
        // Only the press that opens it is an "open". The shortcut sent no
        // event at all until 2026-11-26.
        if (isOpen) {
          close();
        } else {
          trackSocrates("open", { surface: "modal", via: "shortcut" });
          setIsOpen(true);
        }
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [pathname, isOpen, close]);

  const value = useMemo(
    () => ({ open, warm, openCapabilities, openWelcome, close, isOpen }),
    [open, warm, openCapabilities, openWelcome, close, isOpen],
  );

  return (
    <AssistantContext.Provider value={value}>
      {children}
      {isOpen && (
        <Modal
          onClose={close}
          size="2xl"
          labelledBy="assistant-title"
          /* The panel takes focus when nothing inside it does: the offer,
             which opens by itself, and since 2026-11-26 any pop-up a
             question opened (its box is no longer focused then). After a
             question sent with Enter the browser draws the focus ring
             there, a square gold outline around a rounded card. The panel
             is not a control; the ring stays on everything inside it. */
          className="focus-visible:!outline-none"
        >
          <ChatInterface
            initialPrompt={prompt}
            initialScope={promptScope}
            welcome={welcome}
            capabilities={capabilities}
            onAsked={onAsked}
            onClose={close}
          />
        </Modal>
      )}
    </AssistantContext.Provider>
  );
}

export function useAssistant() {
  const ctx = useContext(AssistantContext);
  if (!ctx) {
    throw new Error("useAssistant must be used inside AssistantProvider");
  }
  return ctx;
}
