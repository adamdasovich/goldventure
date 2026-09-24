"use client";

import {
  FinancingWizard,
  type WizardFlag,
} from "@/components/financing/FinancingWizard";

interface CreateClosedFinancingModalProps {
  flag: WizardFlag;
  accessToken: string | null;
  onClose: () => void;
  onCreateComplete: (message?: string, financingId?: number) => void;
}

/** "Add Closed Financing from Flag": the shared wizard in close mode. */
export function CreateClosedFinancingModal({
  flag,
  accessToken,
  onClose,
  onCreateComplete,
}: CreateClosedFinancingModalProps) {
  return (
    <FinancingWizard
      mode="close"
      companyId={flag.company_id}
      companyName={flag.company_name}
      flag={flag}
      accessToken={accessToken}
      onClose={onClose}
      onComplete={(r) => onCreateComplete(r.message, r.financingId)}
    />
  );
}
