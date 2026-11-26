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
import { ASK_SOCRATES_PATH } from "@/lib/socrates";
import { trackSocrates } from "@/lib/analytics";
import { takePendingAction } from "@/lib/pendingAction";
import { useAuth } from "./AuthContext";

/* Lazy so Socrates does not sit in the shared bundle on every route.
   It is a large client component and most page loads never open it. */
const ChatInterface = dynamic(() => import("@/components/ChatInterface"), {
  ssr: false,
});

interface AssistantContextValue {
  /** Open the assistant. Pass a question to send it immediately, and
   *  `via` to say which launcher it was (GA4 `socrates_open`). */
  open: (prompt?: string, via?: string) => void;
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

  /* Only a replayed question carries a scope: open() from a launcher is
     unscoped, as it always was. */
  const [promptScope, setPromptScope] = useState<{
    companyId: number;
    companyName: string;
  } | null>(null);

  /* `via` names the launcher (header, mobile_header, guide_chip, ...). Until
     2026-11-26 every launcher sent the same bare event, so GA4 could not
     tell the header button from the phone menu. */
  const open = useCallback((next?: string, via?: string) => {
    setPrompt(next);
    setPromptScope(null);
    setIsOpen(true);
    trackSocrates(
      "open",
      via ? { surface: "modal", via } : { surface: "modal" },
    );
  }, []);

  const close = useCallback(() => setIsOpen(false), []);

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
        if (!isOpen) {
          trackSocrates("open", { surface: "modal", via: "shortcut" });
        }
        setIsOpen(!isOpen);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [pathname, isOpen]);

  const value = useMemo(() => ({ open, close, isOpen }), [open, close, isOpen]);

  return (
    <AssistantContext.Provider value={value}>
      {children}
      {isOpen && (
        <Modal onClose={close} size="2xl" labelledBy="assistant-title">
          <ChatInterface
            initialPrompt={prompt}
            initialScope={promptScope}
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
