"use client";

import { useEffect, useRef, useState } from "react";
import { useAuth } from "@/contexts/AuthContext";
import { trackSignUpForm } from "@/lib/analytics";
import { Card, CardHeader, CardTitle, CardContent } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { Modal } from "@/components/ui/Modal";
import { peekPendingAction, type PendingAction } from "@/lib/pendingAction";
import { fetchSignupOfferClient, type SignupOffer } from "@/lib/signupOffer";
import { questionsADay } from "@/lib/socrates";

interface RegisterModalProps {
  onClose: () => void;
  onSwitchToLogin: () => void;
}

/**
 * Who is signing up — NOT which plan they are on.
 *
 * This writes `user_type`, which shows as a badge in the company forums and is
 * what the Placement Portal filters on. It has nothing to do with billing: every
 * registration gets the same thing regardless of what is picked here, so the
 * options must not read as plan names or someone choosing "Company" will expect
 * editing rights they have not been approved for.
 *
 * Four, matching the audiences the platform serves. "Student" was dropped on
 * 2026-09-01: it drove nothing and was the one option that did not describe a
 * customer. "Broker / Advisor" was added on 2026-11-03; the dashboard orders
 * its panels by this choice (open financings first for a broker). The model
 * keeps its full list — `company` is written by the access request approval,
 * `admin` gates forum moderation, and existing `student` and `analyst` rows
 * still have to render their badge — so this is the offered set, not the
 * allowed set.
 */
const USER_TYPE_OPTIONS = [
  { value: "investor", label: "Investor" },
  { value: "mining_company", label: "Mining Company" },
  { value: "prospector", label: "Prospector" },
  { value: "broker", label: "Broker / Advisor" },
];

// Single password rule, matching the backend's MinimumLengthValidator in
// config/settings.py. No composition rules (uppercase/number/symbol) — length
// is what matters, and stacking extra rules only surprises people mid-signup.
const MIN_PASSWORD_LENGTH = 12;

function PasswordVisibilityToggle({
  visible,
  onToggle,
  label,
}: {
  visible: boolean;
  onToggle: () => void;
  label: string;
}) {
  return (
    <button
      type="button"
      onClick={onToggle}
      aria-label={visible ? `Hide ${label}` : `Show ${label}`}
      aria-pressed={visible}
      className="absolute inset-y-0 right-0 flex items-center px-3 text-slate-400 hover:text-white transition-colors focus:outline-none focus:text-gold-400"
    >
      {visible ? (
        <svg
          className="w-5 h-5"
          fill="none"
          stroke="currentColor"
          viewBox="0 0 24 24"
          aria-hidden="true"
        >
          <path
            strokeLinecap="round"
            strokeLinejoin="round"
            strokeWidth={2}
            d="M13.875 18.825A10.05 10.05 0 0112 19c-4.478 0-8.268-2.943-9.543-7a9.97 9.97 0 011.563-3.029m5.858.908a3 3 0 114.243 4.243M9.878 9.878l4.242 4.242M9.88 9.88l-3.29-3.29m7.532 7.532l3.29 3.29M3 3l3.59 3.59m0 0A9.953 9.953 0 0112 5c4.478 0 8.268 2.943 9.543 7a10.025 10.025 0 01-4.132 5.411m0 0L21 21"
          />
        </svg>
      ) : (
        <svg
          className="w-5 h-5"
          fill="none"
          stroke="currentColor"
          viewBox="0 0 24 24"
          aria-hidden="true"
        >
          <path
            strokeLinecap="round"
            strokeLinejoin="round"
            strokeWidth={2}
            d="M15 12a3 3 0 11-6 0 3 3 0 016 0z"
          />
          <path
            strokeLinecap="round"
            strokeLinejoin="round"
            strokeWidth={2}
            d="M2.458 12C3.732 7.943 7.523 5 12 5c4.478 0 8.268 2.943 9.542 7-1.274 4.057-5.064 7-9.542 7-4.477 0-8.268-2.943-9.542-7z"
          />
        </svg>
      )}
    </button>
  );
}

/** What the account gives, in one line under the heading. Read from the offer
 *  payload, as the Socrates account card does, so the form cannot promise a
 *  trial or a number of questions the server no longer grants. */
function benefitLine(offer: SignupOffer): string {
  if (offer.beta_free_access) {
    return `Free: ${questionsADay(offer.signup_chat_limit).toLowerCase()} for Socrates, every company and every investor tool. No credit card.`;
  }
  if (offer.free_trial_enabled) {
    return `Free for ${offer.free_trial_days} days: ${questionsADay(offer.signup_chat_limit).toLowerCase()} for Socrates, every company and every investor tool. No credit card.`;
  }
  return `Free: ${questionsADay(offer.fallback_chat_limit).toLowerCase()} for Socrates. No credit card.`;
}

export function RegisterModal({
  onClose,
  onSwitchToLogin,
}: RegisterModalProps) {
  const [email, setEmail] = useState("");
  const [fullName, setFullName] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [userType, setUserType] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const { register } = useAuth();

  /* What the visitor was doing when the account wall stopped them: a
     question for Socrates, or a company to watch (lib/pendingAction.ts). The
     form names it. Until 2026-11-26 it was headed "Create Account", asked
     for six things (role, full name, username, email, password, the
     password again) and said nothing of the question; 27 of the 38 visitors
     who reached it with one saved left (GA4, 28 days to 2026-11-25). It now
     asks for a name, an email and a password, and the server builds the
     @handle from the name. Read once: the form only ever renders in the
     browser, after a click. */
  const [pending] = useState<PendingAction | null>(() => peekPendingAction());
  const pendingQuestion =
    pending?.kind === "socrates" ? pending.question : null;
  const pendingWatch =
    pending?.kind === "watch" ? pending.companyName || "this company" : null;
  const heading = pendingQuestion
    ? "Create a free account to get your answer"
    : pendingWatch
      ? `Create a free account to watch ${pendingWatch}`
      : "Create your free account";

  /* The form's own funnel (lib/analytics trackSignUpForm, 2026-12-02):
     shown once per opening, every refusal, and a close with no account. */
  const trigger = pending?.kind ?? "none";
  const shownSent = useRef(false);
  const registered = useRef(false);
  useEffect(() => {
    if (shownSent.current) return;
    shownSent.current = true;
    trackSignUpForm("shown", { trigger });
  }, [trigger]);
  const close = () => {
    if (!registered.current) trackSignUpForm("closed", { trigger });
    onClose();
  };

  // Null until it arrives, so the line is written once and not rewritten.
  const [offer, setOffer] = useState<SignupOffer | null>(null);
  useEffect(() => {
    let cancelled = false;
    fetchSignupOfferClient().then((o) => {
      if (!cancelled) setOffer(o);
    });
    return () => {
      cancelled = true;
    };
  }, []);

  const passwordLongEnough = password.length >= MIN_PASSWORD_LENGTH;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError("");

    // Validation
    if (!userType) {
      setError('Please choose one under "I am a..."');
      trackSignUpForm("error", { trigger, reason: "role" });
      return;
    }

    if (!passwordLongEnough) {
      setError(`Password must be at least ${MIN_PASSWORD_LENGTH} characters`);
      trackSignUpForm("error", { trigger, reason: "password" });
      return;
    }

    setLoading(true);

    try {
      await register(email, password, fullName, userType);
      registered.current = true;
      onClose();
    } catch (err) {
      trackSignUpForm("error", { trigger, reason: "server" });
      setError(
        err instanceof Error && err.message
          ? err.message
          : "Registration failed",
      );
    } finally {
      setLoading(false);
    }
  };

  return (
    <Modal onClose={close} size="md" labelledBy="register-modal-title">
      <Card variant="glass-card">
        <CardHeader>
          <div className="flex items-start justify-between gap-3">
            <CardTitle id="register-modal-title">{heading}</CardTitle>
            <button
              onClick={close}
              aria-label="Close registration"
              className="-mr-2 -mt-1 shrink-0 p-2 text-slate-400 hover:text-white transition-colors"
            >
              <svg
                className="w-6 h-6"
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
          </div>
        </CardHeader>
        <CardContent>
          {pendingQuestion && (
            <blockquote className="mb-3 line-clamp-3 border-l-2 border-gold-500/60 pl-3 text-sm italic leading-relaxed text-slate-300">
              &ldquo;{pendingQuestion}&rdquo;
            </blockquote>
          )}
          <p className="mb-4 min-h-10 text-sm leading-relaxed text-slate-400">
            {offer ? benefitLine(offer) : ""}
          </p>

          <form onSubmit={handleSubmit} className="space-y-4">
            {error && (
              <div className="bg-red-500/10 border border-red-500/30 text-red-400 px-4 py-3 rounded-lg text-sm">
                {error}
              </div>
            )}

            <div>
              <label
                htmlFor="fullName"
                className="block text-sm font-medium text-slate-300 mb-2"
              >
                Full name
              </label>
              <input
                type="text"
                id="fullName"
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                className="w-full px-4 py-2 bg-slate-800/50 border border-slate-700 rounded-lg text-white placeholder-slate-400 focus:outline-none focus:ring-2 focus:ring-gold-500"
                placeholder="Enter your full name"
                autoComplete="name"
                maxLength={100}
                required
              />
            </div>

            <div>
              <label
                htmlFor="email"
                className="block text-sm font-medium text-slate-300 mb-2"
              >
                Email
              </label>
              <input
                type="email"
                id="email"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                className="w-full px-4 py-2 bg-slate-800/50 border border-slate-700 rounded-lg text-white placeholder-slate-400 focus:outline-none focus:ring-2 focus:ring-gold-500"
                placeholder="Enter your email"
                autoComplete="email"
                required
              />
            </div>

            <div>
              <label
                htmlFor="password"
                className="block text-sm font-medium text-slate-300 mb-2"
              >
                Password
              </label>
              <div className="relative">
                <input
                  type={showPassword ? "text" : "password"}
                  id="password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  className="w-full pl-4 pr-11 py-2 bg-slate-800/50 border border-slate-700 rounded-lg text-white placeholder-slate-400 focus:outline-none focus:ring-2 focus:ring-gold-500"
                  placeholder={`At least ${MIN_PASSWORD_LENGTH} characters`}
                  autoComplete="new-password"
                  required
                  minLength={MIN_PASSWORD_LENGTH}
                />
                <PasswordVisibilityToggle
                  visible={showPassword}
                  onToggle={() => setShowPassword((v) => !v)}
                  label="password"
                />
              </div>
              <p
                className={`mt-2 text-xs ${
                  passwordLongEnough ? "text-green-400" : "text-slate-400"
                }`}
              >
                {passwordLongEnough
                  ? "Looks good."
                  : `Use at least ${MIN_PASSWORD_LENGTH} characters. That's the only rule — a short phrase works well.`}
              </p>
            </div>

            {/* Required and never preselected: the choice is the audience
                count by role, and a default would be most people's answer. */}
            <fieldset>
              <legend className="block text-sm font-medium text-slate-300 mb-2">
                I am a... <span className="text-red-400">*</span>
              </legend>
              <div className="grid grid-cols-2 gap-2">
                {USER_TYPE_OPTIONS.map((option) => (
                  <label
                    key={option.value}
                    className={`flex min-h-11 cursor-pointer items-center justify-center rounded-lg border px-3 py-2 text-center text-sm transition-all has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-gold-500 ${
                      userType === option.value
                        ? "bg-gold-500/20 border-gold-500 text-gold-400"
                        : "bg-slate-800/50 border-slate-700 text-white hover:border-slate-600"
                    }`}
                  >
                    <input
                      type="radio"
                      name="userType"
                      value={option.value}
                      checked={userType === option.value}
                      onChange={(e) => setUserType(e.target.value)}
                      className="sr-only"
                    />
                    {option.label}
                  </label>
                ))}
              </div>
            </fieldset>

            <Button
              type="submit"
              variant="primary"
              className="w-full"
              disabled={loading}
            >
              {loading
                ? "Creating account..."
                : pendingQuestion
                  ? "Create account and get my answer"
                  : "Create free account"}
            </Button>
            {/* New accounts start with both watchlist emails on (the owner,
                2026-12-08); said here, before the account exists. */}
            <p
              className="-mt-2 text-center text-xs leading-relaxed text-slate-500"
              data-testid="register-email-note"
            >
              We email you about the companies you watch: Saturdays, and the
              evening something happens. Switch either off in your settings.
            </p>

            <div className="text-center text-sm text-slate-400">
              Already have an account?{" "}
              <button
                type="button"
                onClick={onSwitchToLogin}
                className="text-gold-400 hover:text-gold-300 transition-colors"
              >
                Sign in
              </button>
            </div>
          </form>
        </CardContent>
      </Card>
    </Modal>
  );
}
