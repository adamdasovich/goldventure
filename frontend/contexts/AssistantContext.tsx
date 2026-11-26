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
import { useAuth } from "./AuthContext";

/* Lazy so Socrates does not sit in the shared bundle on every route.
   It is a large client component and most page loads never open it. */
const loadChatInterface = () => import("@/components/ChatInterface");
const ChatInterface = dynamic(loadChatInterface, {
  ssr: false,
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

  /* `via` names the launcher (header, mobile_header, guide_chip, ...). Until
     2026-11-26 every launcher sent the same bare event, so GA4 could not
     tell the header button from the phone menu. */
  const open = useCallback(
    (next?: string, via?: string, scope?: SocratesPromptScope | null) => {
      setPrompt(next);
      setPromptScope(scope ?? null);
      welcomeShown.current = null;
      setWelcome(null);
      setIsOpen(true);
      trackSocrates(
        "open",
        via ? { surface: "modal", via } : { surface: "modal" },
      );
    },
    [],
  );

  const openWelcome = useCallback((offer: SocratesWelcomeOffer) => {
    welcomeAsked.current = false;
    welcomeShown.current = offer;
    setPrompt(undefined);
    setPromptScope(null);
    setWelcome(offer);
    setIsOpen(true);
    trackSocrates("first_offer_shown", { key: offer.kind });
  }, []);

  const close = useCallback(() => {
    const offer = welcomeShown.current;
    if (offer && !welcomeAsked.current) {
      trackSocrates("first_offer_closed", { key: offer.kind });
    }
    welcomeShown.current = null;
    setWelcome(null);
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
  const { accessToken } = useAuth();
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
    () => ({ open, openWelcome, close, isOpen }),
    [open, openWelcome, close, isOpen],
  );

  return (
    <AssistantContext.Provider value={value}>
      {children}
      {isOpen && (
        <Modal
          onClose={close}
          size="2xl"
          labelledBy="assistant-title"
          /* The offer opens by itself, with no click before it, so the
             browser draws the focus ring on whatever takes focus: the
             panel, a square gold outline around a rounded card. The panel
             is not a control; the ring stays on everything inside it. */
          className={welcome ? "focus-visible:!outline-none" : ""}
        >
          <ChatInterface
            initialPrompt={prompt}
            initialScope={promptScope}
            welcome={welcome}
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
