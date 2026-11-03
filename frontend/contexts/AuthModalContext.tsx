"use client";

import {
  createContext,
  useCallback,
  useContext,
  useMemo,
  useState,
} from "react";
import dynamic from "next/dynamic";

/* Lazy, as AssistantContext does with the chat: most page loads never open
   either form, so they stay out of the shared bundle. */
const LoginModal = dynamic(
  () => import("@/components/auth/LoginModal").then((m) => m.LoginModal),
  { ssr: false },
);
const RegisterModal = dynamic(
  () => import("@/components/auth/RegisterModal").then((m) => m.RegisterModal),
  { ssr: false },
);

interface AuthModalContextValue {
  openLogin: () => void;
  openRegister: () => void;
}

const AuthModalContext = createContext<AuthModalContextValue | null>(null);

/**
 * The sign-in and registration forms, openable from anywhere.
 *
 * Pages that own a header keep their own modal state (SiteHeader's
 * onLoginClick); this is for the controls that live deep inside a page and
 * had no way to ask for an account: a Watch star on a list row, a tool's
 * gate banner, the dashboard's first steps. Both forms end in a full page
 * load (AuthContext), so nothing here needs to know when they succeed.
 */
export function AuthModalProvider({ children }: { children: React.ReactNode }) {
  const [which, setWhich] = useState<"login" | "register" | null>(null);

  const openLogin = useCallback(() => setWhich("login"), []);
  const openRegister = useCallback(() => setWhich("register"), []);
  const value = useMemo(
    () => ({ openLogin, openRegister }),
    [openLogin, openRegister],
  );

  return (
    <AuthModalContext.Provider value={value}>
      {children}
      {which === "login" && (
        <LoginModal
          onClose={() => setWhich(null)}
          onSwitchToRegister={() => setWhich("register")}
        />
      )}
      {which === "register" && (
        <RegisterModal
          onClose={() => setWhich(null)}
          onSwitchToLogin={() => setWhich("login")}
        />
      )}
    </AuthModalContext.Provider>
  );
}

export function useAuthModal() {
  const ctx = useContext(AuthModalContext);
  if (!ctx) {
    throw new Error("useAuthModal must be used inside AuthModalProvider");
  }
  return ctx;
}
