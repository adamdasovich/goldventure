"use client";

import {
  FinancingWizard,
  type WizardFlag,
} from "@/components/financing/FinancingWizard";

interface CreateClosedFinancingModalProps {
  flag: WizardFlag;
  onClose: () => void;
  onCreateComplete: (message?: string, financingId?: number) => void;
}

/** "Add Closed Financing from Flag": the shared wizard in close mode. */
export function CreateClosedFinancingModal({
  flag,
  onClose,
  onCreateComplete,
}: CreateClosedFinancingModalProps) {
  return (
    <FinancingWizard
      mode="close"
      companyId={flag.company_id}
      companyName={flag.company_name}
      flag={flag}
      onClose={onClose}
      onComplete={(r) => onCreateComplete(r.message, r.financingId)}
    />
  );
}
