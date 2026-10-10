"use client";

import { useEffect, useState } from "react";
import { socratesAPI, type SocratesGlossaryRow } from "@/lib/api";

let cached: SocratesGlossaryRow[] | null = null;
let inflight: Promise<SocratesGlossaryRow[]> | null = null;

/**
 * The glossary term list Socrates' answers are underlined with. Fetched
 * once per page load and shared by every conversation on it; the empty
 * list while loading simply renders no underlines.
 */
export function useGlossaryTerms(enabled = true): SocratesGlossaryRow[] {
  const [rows, setRows] = useState<SocratesGlossaryRow[]>(cached ?? []);

  useEffect(() => {
    if (!enabled || cached) return;
    let cancelled = false;
    if (!inflight) {
      inflight = socratesAPI
        .glossaryTerms()
        .then((r) => {
          cached = r.results ?? [];
          return cached;
        })
        .catch(() => [] as SocratesGlossaryRow[])
        .finally(() => {
          inflight = null;
        });
    }
    inflight.then((r) => {
      if (!cancelled) setRows(r);
    });
    return () => {
      cancelled = true;
    };
  }, [enabled]);

  return rows;
}
