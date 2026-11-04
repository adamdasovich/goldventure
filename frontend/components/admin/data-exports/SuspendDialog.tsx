"use client";

import { useState } from "react";

import { Button } from "@/components/ui/Button";
import { Modal } from "@/components/ui/Modal";
import { exportsAdminAPI } from "@/lib/dataExportsAdminApi";

/**
 * Stop one user's exports, until a date or until lifted. The server reads
 * a date without an offset as Toronto time (core/views/exports_admin.py).
 * The user sees "Exports are suspended on this account" on the page and in
 * every refused download.
 */
export default function SuspendDialog({
  user,
  onClose,
  onDone,
}: {
  user: { id: number; email: string };
  onClose: () => void;
  onDone: (message: string) => void;
}) {
  const [mode, setMode] = useState<"lifted" | "until">("until");
  const [until, setUntil] = useState(() => {
    const d = new Date(Date.now() + 24 * 3600 * 1000);
    const pad = (n: number) => String(n).padStart(2, "0");
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
  });
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async () => {
    setBusy(true);
    setError(null);
    try {
      await exportsAdminAPI.suspend(
        user.id,
        mode === "until" ? until : null,
        reason,
      );
      onDone(
        mode === "until"
          ? `Exports suspended for ${user.email} until ${until.replace("T", " ")} ET.`
          : `Exports suspended for ${user.email} until lifted.`,
      );
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not suspend.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal onClose={onClose} labelledBy="suspend-title" size="md">
      <div className="p-6">
        <h2 id="suspend-title" className="text-lg font-semibold text-slate-100">
          Suspend exports
        </h2>
        <p className="mt-1 text-sm text-slate-400">{user.email}</p>

        <fieldset className="mt-5 space-y-3">
          <legend className="sr-only">How long</legend>
          <label className="flex items-center gap-3 text-sm text-slate-200">
            <input
              type="radio"
              name="suspend-mode"
              className="h-5 w-5 accent-amber-500"
              checked={mode === "until"}
              onChange={() => setMode("until")}
            />
            Until
            <input
              type="datetime-local"
              value={until}
              disabled={mode !== "until"}
              onChange={(e) => setUntil(e.target.value)}
              className="rounded-md border border-slate-600 bg-slate-800 px-2 py-1 text-base text-slate-100 sm:text-sm"
            />
            <span className="text-xs text-slate-500">ET</span>
          </label>
          <label className="flex items-center gap-3 text-sm text-slate-200">
            <input
              type="radio"
              name="suspend-mode"
              className="h-5 w-5 accent-amber-500"
              checked={mode === "lifted"}
              onChange={() => setMode("lifted")}
            />
            Until I lift it
          </label>
        </fieldset>

        <label
          htmlFor="suspend-reason"
          className="mt-5 block text-sm font-medium text-slate-300"
        >
          Reason (kept with the suspension, not shown to the user)
        </label>
        <textarea
          id="suspend-reason"
          rows={3}
          value={reason}
          onChange={(e) => setReason(e.target.value)}
          className="mt-1 w-full rounded-md border border-slate-600 bg-slate-800 px-3 py-2 text-base text-slate-100 sm:text-sm"
        />

        {error && <p className="mt-3 text-sm text-red-400">{error}</p>}

        <div className="mt-6 flex justify-end gap-3">
          <Button variant="ghost" onClick={onClose} disabled={busy}>
            Cancel
          </Button>
          <Button
            onClick={submit}
            // A cleared date is not "until lifted"; the server refuses it too.
            disabled={busy || (mode === "until" && !until.trim())}
          >
            {busy ? "Suspending…" : "Suspend exports"}
          </Button>
        </div>
      </div>
    </Modal>
  );
}
