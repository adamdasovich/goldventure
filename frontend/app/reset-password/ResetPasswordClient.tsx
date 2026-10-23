"use client";

import { useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import SiteHeader from "@/components/SiteHeader";
import { LoginModal, RegisterModal } from "@/components/auth";
import { Button } from "@/components/ui/Button";
import { Card, CardHeader, CardTitle, CardContent } from "@/components/ui/Card";
import { passwordResetAPI, ApiError } from "@/lib/api";

// Matches the backend's MinimumLengthValidator (config/settings.py) and the
// register modal. Length only; no composition rules.
const MIN_PASSWORD_LENGTH = 12;

const inputClass =
  "w-full px-4 py-2 bg-slate-800/50 border border-slate-700 rounded-lg text-white placeholder-slate-400 focus:outline-none focus:ring-2 focus:ring-gold-500";

export default function ResetPasswordClient() {
  const params = useSearchParams();
  const uid = params.get("uid") ?? "";
  const token = params.get("token") ?? "";

  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [error, setError] = useState("");
  const [linkDead, setLinkDead] = useState(!uid || !token);
  const [loading, setLoading] = useState(false);
  const [done, setDone] = useState(false);
  const [showLogin, setShowLogin] = useState(false);
  const [showRegister, setShowRegister] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError("");
    if (password.length < MIN_PASSWORD_LENGTH) {
      setError(`Password must be at least ${MIN_PASSWORD_LENGTH} characters.`);
      return;
    }
    if (password !== confirm) {
      setError("The two passwords do not match.");
      return;
    }
    setLoading(true);
    try {
      await passwordResetAPI.confirm(uid, token, password);
      setDone(true);
      setShowLogin(true);
    } catch (err) {
      // The backend tags a bad/expired link so it can be told apart from a
      // weak-password rejection, which is fixable without a new email.
      if (
        err instanceof ApiError &&
        err.status === 400 &&
        err.code === "invalid_token"
      ) {
        setLinkDead(true);
      } else {
        setError(
          (err instanceof Error && err.message) ||
            "Could not change the password",
        );
      }
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="min-h-screen bg-slate-900">
      <SiteHeader />
      <main className="max-w-md mx-auto px-4 sm:px-6 lg:px-8 py-12">
        <nav className="text-sm mb-6">
          <Link href="/" className="text-slate-400 hover:text-gold-400">
            Home
          </Link>
          <span className="text-slate-600 mx-2">/</span>
          <span className="text-slate-300">Reset password</span>
        </nav>

        <Card variant="glass-card">
          <CardHeader>
            <CardTitle>
              {done
                ? "Password changed"
                : linkDead
                  ? "This link has expired"
                  : "Choose a new password"}
            </CardTitle>
          </CardHeader>
          <CardContent>
            {done ? (
              <div className="space-y-4">
                <p className="text-sm text-slate-400">
                  Your password has been changed. Log in with it now.
                </p>
                <Button
                  type="button"
                  variant="primary"
                  className="w-full"
                  onClick={() => setShowLogin(true)}
                >
                  Log in
                </Button>
              </div>
            ) : linkDead ? (
              <div className="space-y-4">
                <p className="text-sm text-slate-400">
                  Reset links are valid for one hour and work once. Open the
                  login box and use &quot;Forgot password?&quot; to request a
                  new one.
                </p>
                <Button
                  type="button"
                  variant="primary"
                  className="w-full"
                  onClick={() => setShowLogin(true)}
                >
                  Open login
                </Button>
              </div>
            ) : (
              <form onSubmit={handleSubmit} className="space-y-4">
                {error && (
                  <div className="bg-red-500/10 border border-red-500/30 text-red-400 px-4 py-3 rounded-lg text-sm">
                    {error}
                  </div>
                )}

                <div>
                  <label
                    htmlFor="new-password"
                    className="block text-sm font-medium text-slate-300 mb-2"
                  >
                    New password
                  </label>
                  <input
                    type="password"
                    id="new-password"
                    value={password}
                    onChange={(e) => setPassword(e.target.value)}
                    className={inputClass}
                    placeholder={`At least ${MIN_PASSWORD_LENGTH} characters`}
                    autoComplete="new-password"
                    minLength={MIN_PASSWORD_LENGTH}
                    required
                    autoFocus
                  />
                </div>

                <div>
                  <label
                    htmlFor="confirm-password"
                    className="block text-sm font-medium text-slate-300 mb-2"
                  >
                    Confirm new password
                  </label>
                  <input
                    type="password"
                    id="confirm-password"
                    value={confirm}
                    onChange={(e) => setConfirm(e.target.value)}
                    className={inputClass}
                    placeholder="Type it again"
                    autoComplete="new-password"
                    minLength={MIN_PASSWORD_LENGTH}
                    required
                  />
                </div>

                <Button
                  type="submit"
                  variant="primary"
                  className="w-full"
                  disabled={loading}
                >
                  {loading ? "Saving..." : "Change password"}
                </Button>
              </form>
            )}
          </CardContent>
        </Card>
      </main>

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
