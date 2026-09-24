"use client";

import {
  FinancingWizard,
  type WizardFlag,
} from "@/components/financing/FinancingWizard";

interface CreateFinancingModalProps {
  companyId: number;
  companyName: string;
  accessToken: string | null;
  /** The review-queue flag this announcement came from, if any. The wizard
   *  links it to the created round in the same request. */
  flag?: WizardFlag | null;
  onClose: () => void;
  onCreateComplete: (financingId?: number, message?: string) => void;
}

/** "Create New Financing": the shared wizard in announce mode. */
export function CreateFinancingModal({
  companyId,
  companyName,
  accessToken,
  flag,
  onClose,
  onCreateComplete,
}: CreateFinancingModalProps) {
  return (
    <FinancingWizard
      mode="announce"
      companyId={companyId}
      companyName={companyName}
      flag={flag}
      accessToken={accessToken}
      onClose={onClose}
      onComplete={(r) => onCreateComplete(r.financingId, r.message)}
    />
  );
}
