"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from "react";
import dynamic from "next/dynamic";
import { usePathname } from "next/navigation";
import { Modal } from "@/components/ui/Modal";
import { ASK_SOCRATES_PATH } from "@/lib/socrates";
import { trackSocrates } from "@/lib/analytics";

/* Lazy so Socrates does not sit in the shared bundle on every route.
   It is a large client component and most page loads never open it. */
const ChatInterface = dynamic(() => import("@/components/ChatInterface"), {
  ssr: false,
});

interface AssistantContextValue {
  /** Open the assistant. Pass a question to send it immediately. */
  open: (prompt?: string) => void;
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

  const open = useCallback((next?: string) => {
    setPrompt(next);
    setIsOpen(true);
    trackSocrates("open", { surface: "modal" });
  }, []);

  const close = useCallback(() => setIsOpen(false), []);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        if (pathname?.startsWith(ASK_SOCRATES_PATH)) return;
        e.preventDefault();
        setIsOpen((o) => !o);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [pathname]);

  const value = useMemo(() => ({ open, close, isOpen }), [open, close, isOpen]);

  return (
    <AssistantContext.Provider value={value}>
      {children}
      {isOpen && (
        <Modal onClose={close} size="2xl" labelledBy="assistant-title">
          <ChatInterface initialPrompt={prompt} onClose={close} />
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
