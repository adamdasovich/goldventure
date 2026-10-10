"use client";

import { useState } from "react";
import AskEditorWidget from "@/components/AskEditorWidget";
import { LoginModal, RegisterModal } from "@/components/auth";

/**
 * The Message the Editor bubble for pages that are server components.
 *
 * The homepage mounts the widget inside HomeClient and hands it that page's
 * login modal. The platform map renders the same "Message the Editor" card, but
 * /platform is a server page with no modal state, so this wrapper owns the
 * sign-in and register modals the widget's "Sign in to ask" button needs.
 */
export default function AskEditorMount() {
  const [showLogin, setShowLogin] = useState(false);
  const [showRegister, setShowRegister] = useState(false);

  return (
    <>
      <AskEditorWidget onSignInClick={() => setShowLogin(true)} />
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
    </>
  );
}
