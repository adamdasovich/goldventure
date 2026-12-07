"use client";

import React, { useId, useState } from "react";
import { Button } from "@/components/ui/Button";
import { Modal } from "@/components/ui/Modal";

interface ReasonDialogProps {
  title: string;
  /** What the action does, in a sentence or two. */
  children?: React.ReactNode;
  placeholder?: string;
  confirmLabel: string;
  busyLabel: string;
  /** true when the action cannot go ahead without words in the box. */
  required?: boolean;
  /** The reason typed; resolves when the request has finished. */
  onConfirm: (reason: string) => Promise<void> | void;
  onClose: () => void;
  /** The endpoint's refusal, shown inside the dialog. */
  error?: string;
}

/**
 * The page's one small dialog: a sentence, an optional reason, two buttons.
 * Rejecting a pick, dismissing a flag for a reason of one's own and
 * cancelling a job all use it.
 */
export function ReasonDialog({
  title,
  children,
  placeholder,
  confirmLabel,
  busyLabel,
  required = false,
  onConfirm,
  onClose,
  error,
}: ReasonDialogProps) {
  const headingId = useId();
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);

  const confirm = async () => {
    setBusy(true);
    try {
      await onConfirm(reason.trim());
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      onClose={onClose}
      labelledBy={headingId}
      size="lg"
      dismissible={!busy}
    >
      <div className="bg-slate-800 border border-slate-700 rounded-lg p-6">
        <h2 id={headingId} className="text-xl font-bold text-slate-100 mb-2">
          {title}
        </h2>
        {children && (
          <div className="text-sm text-slate-400 mb-4 break-words">
            {children}
          </div>
        )}
        <label className="block text-sm text-slate-400 mb-2">
          Reason{required ? "" : " (optional)"}
          <textarea
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            rows={3}
            placeholder={placeholder}
            className="mt-2 w-full bg-slate-900 border border-slate-700 rounded px-3 py-2 text-base text-slate-200"
          />
        </label>
        {error && (
          <p className="text-sm text-red-400 mt-2 break-words">{error}</p>
        )}
        <div className="flex gap-2 justify-end mt-4">
          <Button variant="secondary" onClick={onClose} disabled={busy}>
            Keep it
          </Button>
          <Button
            variant="primary"
            onClick={confirm}
            disabled={busy || (required && !reason.trim())}
          >
            {busy ? busyLabel : confirmLabel}
          </Button>
        </div>
      </div>
    </Modal>
  );
}
