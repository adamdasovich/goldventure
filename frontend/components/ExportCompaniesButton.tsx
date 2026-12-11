"use client";

import { useState } from "react";
import { useAuth } from "@/contexts/AuthContext";
import { Button } from "@/components/ui/Button";
import UpgradeModal from "@/components/UpgradeModal";
import { downloadExport, ExportRefused } from "@/lib/dataExportsApi";

/**
 * CSV download of the company directory: the "companies" data export
 * (/data-exports has its filters). Prospector and above.
 *
 * The button is shown to everyone rather than hidden from free users: a
 * download they can see and cannot use is a far better upgrade prompt than one
 * they never knew existed, and it matches how ToolsGrid renders locked tools.
 *
 * The server enforces the gate independently (requires_tier on the export),
 * so this check is presentation only — bypassing it client-side gets a 403,
 * not a file. downloadExport refreshes an expired token and shows the
 * server's sentence for a limit or a suspension.
 */

export default function ExportCompaniesButton({
  className = "",
}: {
  className?: string;
}) {
  const { subscription } = useAuth();
  const [showUpgrade, setShowUpgrade] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const tier = subscription?.effective_tier || "explorer";
  const canExport = tier === "prospector" || tier === "miner";

  const download = async () => {
    if (!canExport) {
      setShowUpgrade(true);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await downloadExport("companies", "", () => {});
    } catch (e) {
      if (e instanceof ExportRefused && e.code === "upgrade_required") {
        // Grant lapsed between page load and click.
        setShowUpgrade(true);
      } else {
        setError(e instanceof Error ? e.message : "Export failed");
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <div className={className}>
        <Button
          variant="secondary"
          size="sm"
          onClick={download}
          disabled={busy}
          className="whitespace-nowrap"
          title={
            canExport
              ? "Download the full company database as CSV"
              : "Included with Prospector"
          }
        >
          {!canExport && (
            <svg
              className="w-4 h-4 mr-2 text-gold-400"
              fill="none"
              stroke="currentColor"
              viewBox="0 0 24 24"
              aria-hidden="true"
            >
              <path
                strokeLinecap="round"
                strokeLinejoin="round"
                strokeWidth={2}
                d="M12 15v2m-6 4h12a2 2 0 002-2v-6a2 2 0 00-2-2H6a2 2 0 00-2 2v6a2 2 0 002 2zm10-10V7a4 4 0 00-8 0v4h8z"
              />
            </svg>
          )}
          {busy ? "Preparing…" : "Export CSV"}
        </Button>
        {error && <p className="mt-2 text-sm text-red-400">{error}</p>}
      </div>

      {showUpgrade && (
        <UpgradeModal
          onClose={() => setShowUpgrade(false)}
          feature="CSV export of the full company database"
        />
      )}
    </>
  );
}
