"use client";

import { useState } from "react";
import Link from "next/link";
import { Button } from "@/components/ui/Button";
import { useDialog } from "@/components/ui/Modal";
import { LoginModal, RegisterModal } from "@/components/auth";
import { BETA_FREE_ACCESS } from "@/lib/beta";

interface UpgradeModalProps {
  onClose: () => void;
  feature: string;
}

// Prospector is the only paid investor plan since Miner was retired, so there
// is no tier to name — everything gated is gated at the same height.
export default function UpgradeModal({ onClose, feature }: UpgradeModalProps) {
  // The beta CTA opens the register dialog in place; it used to link to "/",
  // which dropped the visitor on the homepage with nothing to sign up with.
  const [auth, setAuth] = useState<"none" | "register" | "login">("none");
  const { panelRef, onKeyDown } = useDialog({
    onClose,
    active: auth === "none",
  });

  if (auth === "register") {
    return (
      <RegisterModal
        onClose={onClose}
        onSwitchToLogin={() => setAuth("login")}
      />
    );
  }
  if (auth === "login") {
    return (
      <LoginModal
        onClose={onClose}
        onSwitchToRegister={() => setAuth("register")}
      />
    );
  }

  return (
    <div
      className="fixed inset-0 z-[60] flex items-center justify-center p-4"
      onClick={onClose}
      onKeyDown={onKeyDown}
    >
      {/* Backdrop */}
      <div className="absolute inset-0 bg-black/60 backdrop-blur-sm" />

      {/* Modal */}
      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="upgrade-modal-title"
        tabIndex={-1}
        className="relative glass-strong rounded-2xl max-w-md w-full p-6 animate-slide-in-up max-h-[calc(100dvh-2rem)] overflow-y-auto overscroll-contain outline-none"
        onClick={(e) => e.stopPropagation()}
      >
        {/* Close button */}
        <button
          onClick={onClose}
          className="absolute top-4 right-4 text-slate-400 hover:text-white transition-colors"
          aria-label="Close"
        >
          <svg
            className="w-5 h-5"
            fill="none"
            stroke="currentColor"
            viewBox="0 0 24 24"
          >
            <path
              strokeLinecap="round"
              strokeLinejoin="round"
              strokeWidth={2}
              d="M6 18L18 6M6 6l12 12"
            />
          </svg>
        </button>

        {/* Icon */}
        <div className="w-14 h-14 rounded-full bg-gold-500/15 border border-gold-500/30 flex items-center justify-center mx-auto mb-4">
          <svg
            className="w-7 h-7 text-gold-400"
            fill="none"
            stroke="currentColor"
            viewBox="0 0 24 24"
          >
            <path
              strokeLinecap="round"
              strokeLinejoin="round"
              strokeWidth={1.5}
              d="M12 15v2m-6 4h12a2 2 0 002-2v-6a2 2 0 00-2-2H6a2 2 0 00-2 2v6a2 2 0 002 2zm10-10V7a4 4 0 00-8 0v4h8z"
            />
          </svg>
        </div>

        {/* During the free beta this modal only ever reaches logged-out
            visitors (every account resolves to Prospector server-side), so it
            sells the free account instead of a plan. See BETA_MODE.md. */}
        <h3
          id="upgrade-modal-title"
          className="text-xl font-bold text-white text-center mb-2"
        >
          {BETA_FREE_ACCESS ? "Free During the Beta" : "Upgrade to Unlock"}
        </h3>
        <p className="text-slate-400 text-center text-sm mb-6">
          {BETA_FREE_ACCESS ? (
            <>
              <strong className="text-gold-400">{feature}</strong> is included
              free during the open beta — all it takes is a free account.
            </>
          ) : (
            <>
              <strong className="text-gold-400">{feature}</strong> is available
              on the Prospector plan. Upgrade to get full access.
            </>
          )}
        </p>

        <div className="space-y-3">
          {BETA_FREE_ACCESS ? (
            <Button
              variant="primary"
              size="lg"
              className="w-full cta-glow"
              onClick={() => setAuth("register")}
            >
              Create a Free Account
            </Button>
          ) : (
            <Link href="/pricing" className="block">
              <Button variant="primary" size="lg" className="w-full cta-glow">
                View Plans &amp; Pricing
              </Button>
            </Link>
          )}
          <button
            onClick={onClose}
            className="w-full text-sm text-slate-400 hover:text-slate-300 transition-colors py-2"
          >
            Maybe later
          </button>
        </div>

        {/* Value props */}
        <div className="mt-6 pt-4 border-t border-slate-700/50">
          <p className="text-xs text-slate-500 text-center mb-3">
            {BETA_FREE_ACCESS
              ? "No card required — everything is free in beta"
              : "Start with a 7-day free trial"}
          </p>
          <div
            className={
              BETA_FREE_ACCESS
                ? "hidden"
                : "flex justify-center gap-4 text-xs text-slate-400"
            }
          >
            <span className="flex items-center gap-1">
              <svg
                className="w-3.5 h-3.5 text-emerald-400"
                fill="currentColor"
                viewBox="0 0 20 20"
              >
                <path
                  fillRule="evenodd"
                  d="M16.707 5.293a1 1 0 010 1.414l-8 8a1 1 0 01-1.414 0l-4-4a1 1 0 011.414-1.414L8 12.586l7.293-7.293a1 1 0 011.414 0z"
                  clipRule="evenodd"
                />
              </svg>
              Cancel anytime
            </span>
            <span className="flex items-center gap-1">
              <svg
                className="w-3.5 h-3.5 text-emerald-400"
                fill="currentColor"
                viewBox="0 0 20 20"
              >
                <path
                  fillRule="evenodd"
                  d="M16.707 5.293a1 1 0 010 1.414l-8 8a1 1 0 01-1.414 0l-4-4a1 1 0 011.414-1.414L8 12.586l7.293-7.293a1 1 0 011.414 0z"
                  clipRule="evenodd"
                />
              </svg>
              Secure payments
            </span>
          </div>
        </div>
      </div>
    </div>
  );
}
