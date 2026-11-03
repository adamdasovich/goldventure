"use client";

/**
 * The beta-aware upgrade call to action, in one place: where it links, what
 * the button says, and the suffix a heading takes. While BETA_FREE_ACCESS is
 * on everything is free with an account; afterwards it is Prospector. Every
 * banner renders these so the beta can end with one flag flip.
 */

import Link from "next/link";
import { Button, type ButtonProps } from "@/components/ui/Button";
import { useAuth } from "@/contexts/AuthContext";
import { useAuthModal } from "@/contexts/AuthModalContext";
import { BETA_FREE_ACCESS } from "@/lib/beta";

export const upgradeHref = (): string => (BETA_FREE_ACCESS ? "/" : "/pricing");

export const upgradeLabel = (): string =>
  BETA_FREE_ACCESS ? "Create a free account →" : "Upgrade →";

/** "are free with an account during the beta" / "are part of Prospector". */
export const upgradeSuffix = (
  verb: "is" | "are" = "are",
  tierName = "Prospector",
): string =>
  BETA_FREE_ACCESS
    ? `${verb} free with an account during the beta`
    : `${verb} part of ${tierName}`;

export function UpgradeCtaButton({
  size = "lg",
  className = "whitespace-nowrap",
  label,
}: {
  size?: ButtonProps["size"];
  className?: string;
  /** Override the button text ("Unlock" on a locked row). */
  label?: string;
}) {
  const { isAuthenticated } = useAuth();
  const { openRegister } = useAuthModal();

  // During the beta a signed-out visitor gets the registration form in place,
  // as UpgradeModal does. This used to link to "/", which dropped them on the
  // homepage with nothing to sign up with. After the beta it is /pricing.
  if (BETA_FREE_ACCESS && !isAuthenticated) {
    return (
      <Button
        variant="primary"
        size={size}
        className={className}
        onClick={openRegister}
      >
        {label ?? upgradeLabel()}
      </Button>
    );
  }

  return (
    <Link href={upgradeHref()}>
      <Button variant="primary" size={size} className={className}>
        {label ?? upgradeLabel()}
      </Button>
    </Link>
  );
}
