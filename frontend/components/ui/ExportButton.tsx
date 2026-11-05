"use client";

import { useState, useSyncExternalStore } from "react";
import Link from "next/link";

import { Button } from "@/components/ui/Button";
import { dataExportsAPI } from "@/lib/dataExportsApi";
import { exportCsv, type CsvColumn } from "@/lib/exportCsv";
import {
  getTierGateServerSnapshot,
  getTierGateSnapshot,
  subscribeTierGate,
} from "@/lib/tierGate";

interface ExportButtonProps<T> {
  filename: string;
  columns: CsvColumn<T>[];
  rows: T[];
  /** Optional label override; defaults to "Export CSV". */
  label?: string;
  className?: string;
}

/**
 * Download-as-CSV control for a tool's result table.
 *
 * Reads the tier gate so a gated caller is told the file is a preview rather
 * than being handed a truncated table that looks complete. Disabled when there
 * is nothing to export, since a header-only file reads as a broken download.
 */
export default function ExportButton<T>({
  filename,
  columns,
  rows,
  label = "Export CSV",
  className,
}: ExportButtonProps<T>) {
  const gate = useSyncExternalStore(
    subscribeTierGate,
    getTierGateSnapshot,
    getTierGateServerSnapshot,
  );

  const [checking, setChecking] = useState(false);
  const [refusal, setRefusal] = useState<string | null>(null);

  const empty = rows.length === 0;
  const tierName =
    gate.requiredTier.charAt(0).toUpperCase() + gate.requiredTier.slice(1);

  // The file is built here from rows already on screen, so the server only
  // hears about it from this ping (logged, counted against the day's
  // maximum). A refusal holds the file back; a ping that fails does not.
  const run = async () => {
    setRefusal(null);
    setChecking(true);
    const tool = filename
      .toLowerCase()
      .replace(/[^a-z0-9-]+/g, "-")
      .slice(0, 40);
    const res = await dataExportsAPI.ping(tool, rows.length);
    setChecking(false);
    if (!res.allowed) {
      setRefusal(res.message ?? "Export limit reached.");
      return;
    }
    exportCsv({ filename, columns, rows });
  };

  return (
    <>
      <Button
        variant="ghost"
        size="sm"
        className={className}
        disabled={empty || checking}
        onClick={run}
        title={
          empty
            ? "Nothing to export yet"
            : gate.isLocked
              ? `Exports the ${rows.length} rows shown. The rest need ${tierName}. Counts toward your daily file limit.`
              : `Download these ${rows.length} rows as CSV. Counts toward your daily file limit.`
        }
      >
        {gate.isLocked && !empty ? `${label} (preview)` : label}
      </Button>
      {refusal && (
        <span role="alert" className="ml-2 text-xs text-amber-400">
          {refusal}{" "}
          <Link
            href="/data-exports"
            className="inline-flex min-h-11 items-center text-gold-400 underline hover:text-gold-300 md:min-h-0"
          >
            See your limits
          </Link>
        </span>
      )}
    </>
  );
}
