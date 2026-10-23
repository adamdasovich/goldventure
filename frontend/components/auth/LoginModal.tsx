"use client";

import { useState } from "react";
import { useAuth } from "@/contexts/AuthContext";
import { passwordResetAPI } from "@/lib/api";
import { Card, CardHeader, CardTitle, CardContent } from "@/components/ui/Card";
import { Button } from "@/components/ui/Button";
import { Modal } from "@/components/ui/Modal";

interface LoginModalProps {
  onClose: () => void;
  onSwitchToRegister: () => void;
}

export function LoginModal({ onClose, onSwitchToRegister }: LoginModalProps) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const { login } = useAuth();

  // "Forgot password?" swaps the form in place rather than opening a third
  // modal — the person is already looking at a sign-in box, so keep them there.
  const [mode, setMode] = useState<"login" | "forgot">("login");
  const [resetEmail, setResetEmail] = useState("");
  const [resetSent, setResetSent] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError("");
    setLoading(true);

    try {
      await login(username, password);
      onClose();
    } catch (err) {
      setError(
        err instanceof Error && err.message ? err.message : "Login failed",
      );
    } finally {
      setLoading(false);
    }
  };

  const handleForgotSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError("");
    setLoading(true);
    try {
      await passwordResetAPI.request(resetEmail.trim());
      setResetSent(true);
    } catch (err) {
      setError(
        err instanceof Error && err.message
          ? err.message
          : "Could not send the reset email",
      );
    } finally {
      setLoading(false);
    }
  };

  const closeButton = (
    <button
      onClick={onClose}
      aria-label="Close login"
      className="-mr-2 p-2 text-slate-400 hover:text-white transition-colors"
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
  );

  const inputClass =
    "w-full px-4 py-2 bg-slate-800/50 border border-slate-700 rounded-lg text-white placeholder-slate-400 focus:outline-none focus:ring-2 focus:ring-gold-500";

  if (mode === "forgot") {
    return (
      <Modal onClose={onClose} size="md" labelledBy="login-modal-title">
        <Card variant="glass-card">
          <CardHeader>
            <div className="flex items-center justify-between">
              <CardTitle id="login-modal-title">Reset your password</CardTitle>
              {closeButton}
            </div>
          </CardHeader>
          <CardContent>
            {resetSent ? (
              <div className="space-y-4">
                <div className="bg-emerald-500/10 border border-emerald-500/30 text-emerald-300 px-4 py-3 rounded-lg text-sm">
                  If an account exists for{" "}
                  <span className="font-medium text-white">
                    {resetEmail.trim()}
                  </span>
                  , a reset link is on its way. Check your inbox and spam
                  folder. The link is valid for one hour.
                </div>
                <Button
                  type="button"
                  variant="primary"
                  className="w-full"
                  onClick={() => {
                    setMode("login");
                    setResetSent(false);
                    setError("");
                  }}
                >
                  Back to login
                </Button>
              </div>
            ) : (
              <form onSubmit={handleForgotSubmit} className="space-y-4">
                <p className="text-sm text-slate-400">
                  Enter the email address on your account and we&apos;ll send
                  you a link to choose a new password.
                </p>

                {error && (
                  <div className="bg-red-500/10 border border-red-500/30 text-red-400 px-4 py-3 rounded-lg text-sm">
                    {error}
                  </div>
                )}

                <div>
                  <label
                    htmlFor="reset-email"
                    className="block text-sm font-medium text-slate-300 mb-2"
                  >
                    Email
                  </label>
                  <input
                    type="email"
                    id="reset-email"
                    value={resetEmail}
                    onChange={(e) => setResetEmail(e.target.value)}
                    className={inputClass}
                    placeholder="you@example.com"
                    autoComplete="email"
                    required
                    autoFocus
                  />
                </div>

                <Button
                  type="submit"
                  variant="primary"
                  className="w-full"
                  disabled={loading}
                >
                  {loading ? "Sending..." : "Send reset link"}
                </Button>

                <div className="text-center text-sm text-slate-400">
                  <button
                    type="button"
                    onClick={() => {
                      setMode("login");
                      setError("");
                    }}
                    className="text-gold-400 hover:text-gold-300 transition-colors"
                  >
                    Back to login
                  </button>
                </div>
              </form>
            )}
          </CardContent>
        </Card>
      </Modal>
    );
  }

  return (
    <Modal onClose={onClose} size="md" labelledBy="login-modal-title">
      <Card variant="glass-card">
        <CardHeader>
          <div className="flex items-center justify-between">
            <CardTitle id="login-modal-title">Login</CardTitle>
            {closeButton}
          </div>
        </CardHeader>
        <CardContent>
          <form onSubmit={handleSubmit} className="space-y-4">
            {error && (
              <div className="bg-red-500/10 border border-red-500/30 text-red-400 px-4 py-3 rounded-lg text-sm">
                {error}
              </div>
            )}

            <div>
              <label
                htmlFor="username"
                className="block text-sm font-medium text-slate-300 mb-2"
              >
                Username or email
              </label>
              <input
                type="text"
                id="username"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                className={inputClass}
                placeholder="Enter your username or email"
                autoComplete="username"
                required
              />
            </div>

            <div>
              <div className="flex items-center justify-between mb-2">
                <label
                  htmlFor="password"
                  className="block text-sm font-medium text-slate-300"
                >
                  Password
                </label>
                <button
                  type="button"
                  onClick={() => {
                    setMode("forgot");
                    setError("");
                  }}
                  className="text-xs text-gold-400 hover:text-gold-300 transition-colors"
                >
                  Forgot password?
                </button>
              </div>
              <input
                type="password"
                id="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className={inputClass}
                placeholder="Enter your password"
                required
              />
            </div>

            <Button
              type="submit"
              variant="primary"
              className="w-full"
              disabled={loading}
            >
              {loading ? "Logging in..." : "Login"}
            </Button>

            <div className="text-center text-sm text-slate-400">
              Don&apos;t have an account?{" "}
              <button
                type="button"
                onClick={onSwitchToRegister}
                className="text-gold-400 hover:text-gold-300 transition-colors"
              >
                Register
              </button>
            </div>
          </form>
        </CardContent>
      </Card>
    </Modal>
  );
}
