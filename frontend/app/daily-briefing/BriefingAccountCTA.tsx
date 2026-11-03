"use client";

import Link from "next/link";
import { useAuth } from "@/contexts/AuthContext";
import { useAuthModal } from "@/contexts/AuthModalContext";
import { buttonClasses } from "@/components/ui/Button";

/**
 * The page's one action. It described the briefing at length and offered no
 * way to get one: a visitor had to find Register in the header, and a member
 * had to know the briefing lives on /dashboard.
 *
 * Renders an empty box of the button's height until the session is known, so
 * a member does not see the sign-up offer flash and the copy below does not
 * jump when it resolves.
 */
export default function BriefingAccountCTA() {
  const { user, isLoading } = useAuth();
  const { openRegister } = useAuthModal();

  if (isLoading) return <div className="mt-6 min-h-11" aria-hidden="true" />;

  if (user) {
    return (
      <div className="mt-6">
        <Link href="/dashboard" className={buttonClasses("primary", "md")}>
          Open your dashboard &rarr;
        </Link>
      </div>
    );
  }

  return (
    <div className="mt-6 flex flex-col gap-3 sm:flex-row sm:items-center">
      <button
        type="button"
        onClick={openRegister}
        className={buttonClasses(
          "primary",
          "md",
          "shrink-0 self-start sm:self-auto",
        )}
      >
        Create a free account
      </button>
      <p className="text-sm text-slate-400">
        The briefing is free with an account. Add companies to your watchlist
        and it follows them.
      </p>
    </div>
  );
}
