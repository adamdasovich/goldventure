"use client";

import { useEffect, useMemo, useState } from "react";
import { Card } from "@/components/ui/Card";
import { useDialog } from "@/components/ui/Modal";
import { Button } from "@/components/ui/Button";
import { Badge } from "@/components/ui/Badge";
import { StructureTermsCard, inputCls } from "./StructureTermsCard";
import { ApiError, apiFetch } from "@/lib/api";
import {
  CLOSING_RE,
  EQUITY_TYPES,
  FINANCING_TYPES,
  KIND_INFO,
  STAGE_LABELS,
  STRUCTURE_KINDS,
  UPSIZE_RE,
  apiErrorMessage,
  emptyTerms,
  extractedToTerms,
  formatApiAmount,
  formatCurrency,
  inferFinancingType,
  inferStructureKinds,
  localToday,
  moneyLabel,
  parseAmount,
  recordToTerms,
  sortKinds,
  sumAmounts,
  termsToPayload,
  type ExtractedTerms,
  type FinancingRecord,
  type StructureKind,
  type StructureTerms,
} from "@/lib/financing";

/** A closing is recorded from the release that reports it, so its date is
 *  never after today; the server refuses it too (refuse_future_closing). */
const FUTURE_CLOSING_ERROR =
  "The closing date is after today. A round is recorded as closed from the release that reports the closing; if this release announces the round, record the announcement with this as its expected closing date.";

/** The lifecycle endpoints' response, as far as the wizard reads it. */
type SaveResponse = {
  id?: number;
  closed_in_place?: boolean;
  financing?: { id?: number; amount_closed_to_date?: string | number | null };
  amendment?: { kind_display?: string };
  comparison?: { superseded_ids?: number[] };
};

export interface WizardFlag {
  id: number;
  company_id: number;
  company_name: string;
  news_title: string;
  news_url: string;
  news_date: string;
  detected_keywords: string[];
  jev_financing_type?: string | null;
  jev_stage?: string | null;
}

export interface WizardResult {
  financingId?: number;
  message: string;
}

interface Props {
  /** announce: a first announcement (or an upsize of an open round).
   *  close: a closing release: a tranche of an open round, the final closing
   *  of an open round, or a round that was never tracked while open. */
  mode: "announce" | "close";
  companyId: number;
  companyName: string;
  flag?: WizardFlag | null;
  onClose: () => void;
  onComplete: (result: WizardResult) => void;
}

type ClosingKind = "final" | "tranche";

// Tailwind needs the literal class names, so the two accents are spelled out.
const ACCENT = {
  announce: {
    ring: "focus:ring-gold-500",
    border: "border-gold-500",
    bg: "bg-gold-500/10",
    text: "text-gold-400",
    step: "bg-gold-500",
    button: "",
    panel: "bg-gold-500/10 border-gold-500/30",
  },
  close: {
    ring: "focus:ring-emerald-500",
    border: "border-emerald-500",
    bg: "bg-emerald-500/10",
    text: "text-emerald-400",
    step: "bg-emerald-500",
    button: "bg-emerald-600 hover:bg-emerald-700",
    panel: "bg-emerald-500/10 border-emerald-500/30",
  },
} as const;

const STEP_LABELS = ["Type & Structure", "Offering Details", "Additional Info"];
const TRANCHE_RE = /\btranche\b/i;
// Only a tranche title is tested against this, and there "completes" names
// the act, not the last step: Midland's "Completes a First Tranche" (flag
// 1150) opened pre-set to the final closing when it matched here.
const FINAL_RE = /\bfinal\b/i;
// The notes box opens on this line for a flag. Left as the first line when
// the form closes a round already on file, it becomes CLOSED_NOTE_PREFIX.
const CREATED_NOTE_PREFIX = "Created from news flag: ";
const CLOSED_NOTE_PREFIX = "Closed from news flag: ";

function closingNote(notes: string): string {
  return notes.startsWith(CREATED_NOTE_PREFIX)
    ? CLOSED_NOTE_PREFIX + notes.slice(CREATED_NOTE_PREFIX.length)
    : notes || "";
}

export function FinancingWizard({
  mode,
  companyId,
  companyName,
  flag,
  onClose,
  onComplete,
}: Props) {
  const accent = ACCENT[mode];
  const isClose = mode === "close";
  const flagDate = flag?.news_date ? flag.news_date.split("T")[0] : "";

  const [step, setStep] = useState(1);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const { panelRef, onKeyDown } = useDialog({ onClose });

  // Step 1
  const [financingType, setFinancingType] = useState<string>(() =>
    flag
      ? inferFinancingType(flag.detected_keywords, flag.jev_financing_type)
      : "private_placement",
  );
  const [isLife, setIsLife] = useState<boolean>(
    () => !!flag && /\bLIFE\b/.test(flag.news_title),
  );
  const [selectedKinds, setSelectedKinds] = useState<StructureKind[]>(() =>
    flag
      ? inferStructureKinds(
          flag.detected_keywords,
          flag.news_title,
          flag.jev_financing_type,
        )
      : ["wc_shares"],
  );
  const [terms, setTerms] = useState<Record<string, StructureTerms>>({});

  // Step 2
  const [nonEquityAmount, setNonEquityAmount] = useState("");
  const [nonEquityPrice, setNonEquityPrice] = useState("");
  const [nonEquityCount, setNonEquityCount] = useState("");
  const [announcedDate, setAnnouncedDate] = useState(() =>
    isClose ? flagDate : flagDate || localToday(),
  );
  const [closingDate, setClosingDate] = useState(() =>
    isClose ? flagDate : "",
  );

  // Step 3
  const [useOfProceeds, setUseOfProceeds] = useState("");
  const [leadAgent, setLeadAgent] = useState("");
  const [pressReleaseUrl, setPressReleaseUrl] = useState(
    () => flag?.news_url || "",
  );
  const [notes, setNotes] = useState(() =>
    flag ? `${CREATED_NOTE_PREFIX}"${flag.news_title}"` : "",
  );

  // Related open rounds of this company: the upsize target (announce) or
  // the round being closed (close), and the supersede candidates.
  const [openRounds, setOpenRounds] = useState<FinancingRecord[]>([]);
  const [roundsLoaded, setRoundsLoaded] = useState(false);
  const [targetId, setTargetId] = useState<number | null>(null);
  const [newAmount, setNewAmount] = useState("");
  const [splitAmounts, setSplitAmounts] = useState<Record<string, string>>({});
  const [supersedeIds, setSupersedeIds] = useState<Set<number>>(new Set());
  // Close mode: closed financings already on file near the release date.
  // A closing release for a round recorded months ago must link to that
  // record, not create a second one.
  const [closedNearby, setClosedNearby] = useState<FinancingRecord[]>([]);
  const [linking, setLinking] = useState(false);

  // Close mode: is this release the final closing, or one tranche of it?
  const [closingKind, setClosingKind] = useState<ClosingKind>(() =>
    flag && TRANCHE_RE.test(flag.news_title) && !FINAL_RE.test(flag.news_title)
      ? "tranche"
      : "final",
  );
  const [trancheAmount, setTrancheAmount] = useState("");
  const [trancheNumber, setTrancheNumber] = useState("");

  // Claude's read of the release, when a flag is given.
  const [extraction, setExtraction] = useState<ExtractedTerms | null>(null);
  const [extracting, setExtracting] = useState(false);
  const [extractionError, setExtractionError] = useState<string | null>(null);

  const target = useMemo(
    () => openRounds.find((r) => r.id === targetId) || null,
    [openRounds, targetId],
  );
  const isEquity = EQUITY_TYPES.has(financingType);
  const isUpsize = !isClose && target !== null;
  const isTranche = isClose && target !== null && closingKind === "tranche";

  // A release that reads like a later step of a round announced earlier.
  // In announce mode only upsize wording counts: a closing release opened
  // with "Create Financing" must not pre-select an upsize target.
  const looksLikeUpdate =
    !!flag &&
    (flag.jev_stage === "update" ||
      UPSIZE_RE.test(flag.news_title) ||
      (isClose && CLOSING_RE.test(flag.news_title)));

  // apiFetch sends the stored session's token and refreshes it on a 401
  // (direct fetches here 401'd an hour after sign-in). No token is passed
  // in: a caller's copy goes stale at the hour and cost a 401 every call.

  // Through apiFetch a failed request is an ApiError carrying the parsed
  // body; the lifecycle's {error: 'validation', detail: {field: msg}} is
  // read by apiErrorMessage as before.
  const rethrow = (fallback: string) => (err: unknown) => {
    if (err instanceof ApiError)
      throw new Error(apiErrorMessage(err.body, fallback));
    throw err;
  };

  // Load the company's open rounds and, with a flag, Claude's read of the
  // release; then pre-fill from both. The extraction decides the stage
  // (upsize / tranche / final) when it is confident; the title regexes
  // are the fallback.
  useEffect(() => {
    let cancelled = false;
    (async () => {
      let rows: FinancingRecord[] = [];
      try {
        const data = await apiFetch<
          FinancingRecord[] | { results?: FinancingRecord[] }
        >(`/financings/?company=${companyId}&status=open`);
        rows = Array.isArray(data) ? data : data.results || [];
      } catch (err) {
        console.error("Failed to load open financings:", err);
      }
      if (cancelled) return;
      setOpenRounds(rows);
      setRoundsLoaded(true);

      // Both modes: a closing already on file near this release means the
      // round is recorded. In close mode the closing dates should agree
      // (45 days either way); in announce mode the closing follows the
      // announcement, so look up to 120 days ahead. Rounds created from an
      // old announcement whose closing was on file were the main source of
      // duplicates on /open-financings.
      if (flagDate) {
        try {
          // Follow pagination: a company with more than one page of closed
          // rounds would otherwise hide the very record this guard exists
          // to find. Capped, because the guard is a convenience.
          const closed: FinancingRecord[] = [];
          let more = true;
          for (let page = 1; page <= 5 && more; page += 1) {
            const data = await apiFetch<
              | FinancingRecord[]
              | { results?: FinancingRecord[]; next?: string | null }
            >(
              `/financings/?company=${companyId}&status=closed&page=${page}&page_size=100`,
            );
            closed.push(...(Array.isArray(data) ? data : data.results || []));
            more = Array.isArray(data) ? false : !!data.next;
          }
          const t0 = new Date(`${flagDate}T00:00:00`).getTime();
          const day = 86400000;
          const near = closed.filter((r) => {
            if (!r.closing_date) return false;
            const t = new Date(`${r.closing_date}T00:00:00`).getTime();
            return isClose
              ? Math.abs(t - t0) <= 45 * day
              : t - t0 >= -7 * day && t - t0 <= 120 * day;
          });
          if (!cancelled) setClosedNearby(near);
        } catch (err) {
          console.error("Failed to load closed financings:", err);
        }
      }
      if (cancelled) return;

      let ext: ExtractedTerms | null = null;
      if (flag) {
        setExtracting(true);
        try {
          const data = await apiFetch<{ extraction: ExtractedTerms }>(
            `/news-flags/${flag.id}/extract-financing/`,
            { method: "POST", body: "{}" },
          ).catch(rethrow("Extraction failed"));
          ext = data.extraction;
        } catch (err) {
          console.error("Extraction failed:", err);
          if (!cancelled)
            setExtractionError(
              err instanceof Error ? err.message : "Extraction failed",
            );
        } finally {
          if (!cancelled) setExtracting(false);
        }
      }
      if (cancelled) return;

      // Which open round, if any, does this release continue?
      // Announce mode continues a round only for an upsize; close mode for
      // a tranche or the final closing. A closing release opened with
      // "Create Financing" must not become an upsize.
      const continues =
        rows.length > 0 &&
        (ext
          ? isClose
            ? ext.stage === "tranche_closing" || ext.stage === "final_closing"
            : ext.stage === "upsize"
          : looksLikeUpdate);
      if (continues) applyTarget(rows[0], ext);
      if (ext)
        applyExtraction(ext, rows.length > 0 && continues ? rows[0] : null);
    })();
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [companyId, flag?.id]);

  // Keep a terms entry for every selected kind (and keep entries the user
  // un-ticked, so re-ticking restores what was typed).
  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect -- terms is user-edited state keyed by kind; a newly ticked kind needs its entry seeded, and un-ticked entries must survive, so it cannot be derived
    setTerms((prev) => {
      const next = { ...prev };
      for (const k of selectedKinds) if (!next[k]) next[k] = emptyTerms(k);
      return next;
    });
  }, [selectedKinds]);

  const selectedTerms: StructureTerms[] = useMemo(
    () => sortKinds(selectedKinds).map((k) => terms[k] || emptyTerms(k)),
    [selectedKinds, terms],
  );
  const total = isEquity
    ? sumAmounts(selectedTerms)
    : parseAmount(nonEquityAmount);

  function applyTarget(
    round: FinancingRecord | null,
    ext: ExtractedTerms | null = extraction,
  ) {
    setTargetId(round ? round.id : null);
    setSplitAmounts({});
    if (!round) return;
    setFinancingType(round.financing_type);
    setIsLife(round.is_life);
    if (round.structures.length > 0) {
      setSelectedKinds(sortKinds(round.structures.map((s) => s.kind)));
      setTerms(
        Object.fromEntries(
          round.structures.map((s) => [s.kind, recordToTerms(s)]),
        ),
      );
    } else {
      setSelectedKinds([]);
      setNonEquityAmount(formatApiAmount(round.amount_raised_usd));
      setNonEquityPrice(round.price_per_share || "");
      setNonEquityCount(
        round.shares_issued ? formatApiAmount(round.shares_issued) : "",
      );
    }
    if (isClose) {
      setAnnouncedDate(round.announced_date);
      setUseOfProceeds(round.use_of_proceeds || "");
      setLeadAgent(round.lead_agent || "");
      if (ext?.stage === "tranche_closing") setClosingKind("tranche");
      else if (ext?.stage === "final_closing") setClosingKind("final");
    } else {
      setNewAmount("");
    }
  }

  /** Pre-fill every field Claude read. `round` is the open round this
   *  release continues, if any: for an upsize or a tranche the round's own
   *  terms stay and only the amount fields come from the release. */
  function applyExtraction(ext: ExtractedTerms, round: FinancingRecord | null) {
    setExtraction(ext);
    const stage = ext.stage;

    if (!isClose && round && stage === "upsize") {
      if (ext.total_amount) setNewAmount(formatApiAmount(ext.total_amount));
      if (round.structures.length > 1 && ext.structures.length) {
        setSplitAmounts(
          Object.fromEntries(
            ext.structures
              .filter((s) => s.amount)
              .map((s) => [s.kind, formatApiAmount(s.amount)]),
          ),
        );
      }
      if (ext.announced_date) setAnnouncedDate(ext.announced_date);
      if (ext.notes) setNotes((n) => `${n}\n${ext.notes}`.trim());
      return;
    }

    if (isClose && round && stage === "tranche_closing") {
      setClosingKind("tranche");
      const amt = ext.tranche.amount_this_tranche || ext.total_amount;
      if (amt) setTrancheAmount(formatApiAmount(amt));
      if (ext.tranche.number) setTrancheNumber(String(ext.tranche.number));
      if (ext.closing_date) setClosingDate(ext.closing_date);
      if (ext.notes) setNotes((n) => `${n}\n${ext.notes}`.trim());
      return;
    }

    // Announcement, final closing, or a closing with no tracked round:
    // the release's own terms fill the form.
    setFinancingType(ext.financing_type);
    setIsLife(ext.is_life);
    if (EQUITY_TYPES.has(ext.financing_type) && ext.structures.length > 0) {
      setSelectedKinds(sortKinds(ext.structures.map((s) => s.kind)));
      setTerms(
        Object.fromEntries(
          ext.structures.map((s) => [s.kind, extractedToTerms(s)]),
        ),
      );
    } else if (
      EQUITY_TYPES.has(ext.financing_type) &&
      ext.source === "summary"
    ) {
      // Title-only read: nothing in the headline says shares or units, so a
      // pre-ticked structure is a guess the reviewer would have to notice
      // and undo (Harvest Gold went in as shares; it was units). Leave the
      // choice to them.
      setSelectedKinds([]);
    } else if (!EQUITY_TYPES.has(ext.financing_type)) {
      setSelectedKinds([]);
      if (ext.total_amount)
        setNonEquityAmount(formatApiAmount(ext.total_amount));
    }
    if (ext.announced_date && !(isClose && round))
      setAnnouncedDate(ext.announced_date);
    if (ext.closing_date) setClosingDate(ext.closing_date);
    if (ext.lead_agent) setLeadAgent(ext.lead_agent);
    if (ext.use_of_proceeds) setUseOfProceeds(ext.use_of_proceeds);
    if (ext.notes) setNotes((n) => `${n}\n${ext.notes}`.trim());
    if (isClose && round) setClosingKind("final");
  }

  const reExtract = async () => {
    if (!flag) return;
    setExtracting(true);
    setExtractionError(null);
    try {
      const data = await apiFetch<{ extraction: ExtractedTerms }>(
        `/news-flags/${flag.id}/extract-financing/`,
        {
          method: "POST",
          body: JSON.stringify({ refresh: true }),
        },
      ).catch(rethrow("Extraction failed"));
      applyExtraction(data.extraction, target);
    } catch (err) {
      setExtractionError(
        err instanceof Error ? err.message : "Extraction failed",
      );
    } finally {
      setExtracting(false);
    }
  };

  /** The round is already on file: mark the flag reviewed and point it at
   *  that financing. No new record. */
  const linkToExisting = async (r: FinancingRecord) => {
    if (!flag) return;
    // A record with a materially different amount is usually a DIFFERENT
    // round (Q-Gold's C$1.69M flow-through was linked to a C$11.5M
    // transaction this way). Make the reviewer say so.
    const mine = extraction?.total_amount
      ? parseAmount(extraction.total_amount)
      : 0;
    const theirs = parseAmount(r.amount_raised_usd);
    if (mine && theirs && Math.abs(theirs - mine) > Math.max(1, mine * 0.2)) {
      const ok = confirm(
        `This release reads as ${moneyLabel(mine)} but record #${r.id} is ${moneyLabel(theirs)}${
          r.financing_type_display ? ` (${r.financing_type_display})` : ""
        }. That is usually a different round. Link anyway?`,
      );
      if (!ok) return;
    }
    setLinking(true);
    setError(null);
    try {
      await apiFetch<unknown>(`/news-flags/${flag.id}/mark-reviewed/`, {
        method: "POST",
        body: JSON.stringify({
          financing_id: r.id,
          notes: `Closing release of financing #${r.id}, already recorded (closed ${r.closing_date || "?"}, ${moneyLabel(r.amount_raised_usd)})`,
        }),
      }).catch(rethrow("Failed to link"));
      onComplete({
        financingId: r.id,
        message: `Flag linked to financing #${r.id} for ${companyName}; no new record created.`,
      });
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to link");
    } finally {
      setLinking(false);
    }
  };

  const toggleKind = (kind: StructureKind) =>
    setSelectedKinds((prev) =>
      prev.includes(kind)
        ? prev.filter((k) => k !== kind)
        : sortKinds([...prev, kind]),
    );

  const toggleSupersede = (id: number) =>
    setSupersedeIds((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  // ---- validation per step -------------------------------------------------

  const step1Error = (): string | null => {
    if (isUpsize || isTranche) return null;
    if (isEquity && selectedKinds.length === 0)
      return "Select at least one offering structure.";
    if (isLife && !isEquity) return "LIFE applies to equity offerings only.";
    return null;
  };

  const step2Error = (): string | null => {
    if (isUpsize) {
      const n = parseAmount(newAmount);
      if (!n) return "Enter the new amount.";
      if (target && n === parseAmount(target.amount_raised_usd))
        return "The new amount equals the current amount.";
      if (target && target.structures.length > 1) {
        const split = target.structures.reduce(
          (acc, s) => acc + parseAmount(splitAmounts[s.kind] || ""),
          0,
        );
        if (Math.abs(split - n) > 1)
          return `Structure amounts add to ${moneyLabel(split)}, not ${moneyLabel(n)}.`;
      }
      if (!announcedDate) return "Enter the date of the upsize release.";
      return null;
    }
    if (isTranche) {
      if (!parseAmount(trancheAmount))
        return "Enter the amount of this tranche.";
      if (!closingDate) return "Enter the tranche closing date.";
      if (closingDate > localToday()) return FUTURE_CLOSING_ERROR;
      return null;
    }
    if (isEquity) {
      for (const t of selectedTerms) {
        const info = KIND_INFO[t.kind];
        if (!parseAmount(t.amount)) return `${info.label}: enter the amount.`;
        // Units always carry warrants: the ratio and the exercise price are
        // terms of the security, never defaults.
        if (info.units && !t.warrants_per_unit)
          return `${info.label}: choose the warrants per unit.`;
        if (info.units && !t.warrant_strike_price)
          return `${info.label}: enter the warrant exercise price.`;
      }
    } else if (!parseAmount(nonEquityAmount)) {
      return "Enter the amount.";
    }
    if (!announcedDate) return "Enter the announced date.";
    if (isClose && !closingDate) return "Enter the closing date.";
    if (isClose && closingDate > localToday()) return FUTURE_CLOSING_ERROR;
    if (closingDate && announcedDate && closingDate < announcedDate)
      return "Closing date cannot be before the announced date.";
    return null;
  };

  const next = () => {
    const err = step === 1 ? step1Error() : step === 2 ? step2Error() : null;
    setError(err);
    if (!err) setStep(step + 1);
  };

  // ---- submit ----------------------------------------------------------------

  const submit = async () => {
    const err = step1Error() || step2Error();
    if (err) {
      setError(err);
      return;
    }
    setError(null);
    setSaving(true);
    try {
      let url: string;
      let body: Record<string, unknown>;

      if (isUpsize && target) {
        url = `/financings/${target.id}/upsize/`;
        body = {
          new_amount: parseAmount(newAmount),
          effective_date: announcedDate,
          structure_amounts:
            target.structures.length > 1
              ? Object.fromEntries(
                  target.structures.map((s) => [
                    s.kind,
                    parseAmount(splitAmounts[s.kind] || ""),
                  ]),
                )
              : undefined,
          source_news_flag_id: flag?.id ?? null,
          press_release_url: pressReleaseUrl || "",
          notes: notes || "",
        };
      } else if (isTranche && target) {
        url = `/financings/${target.id}/tranche/`;
        body = {
          amount: parseAmount(trancheAmount),
          effective_date: closingDate,
          tranche_number: trancheNumber ? parseInt(trancheNumber, 10) : null,
          source_news_flag_id: flag?.id ?? null,
          press_release_url: pressReleaseUrl || "",
          notes: notes || "",
        };
      } else {
        const common = {
          financing_type: financingType,
          is_life: isEquity ? isLife : false,
          amount_raised_usd: total,
          structures: isEquity ? termsToPayload(selectedTerms) : [],
          announced_date: announcedDate || null,
          closing_date: closingDate || null,
          use_of_proceeds: useOfProceeds || "",
          lead_agent: leadAgent || "",
          press_release_url: pressReleaseUrl || "",
          notes: notes || "",
          source_news_flag_id: flag?.id ?? null,
          ...(isEquity
            ? {}
            : {
                price_per_share: nonEquityPrice
                  ? parseFloat(nonEquityPrice)
                  : null,
                shares_issued: nonEquityCount
                  ? parseInt(nonEquityCount.replace(/,/g, ""), 10)
                  : null,
              }),
        };
        if (isClose) {
          url = `/closed-financings/create/`;
          body = {
            ...common,
            // Closing a round on file adds this note under the round's own
            // "Created from news flag" line, where a second "Created" reads
            // as a second creation.
            notes: target ? closingNote(notes) : notes || "",
            company_id: companyId,
            closes_financing_id: target?.id ?? null,
            supersede_ids: Array.from(supersedeIds).filter(
              (id) => id !== target?.id,
            ),
          };
        } else {
          url = `/financings/`;
          body = { ...common, company: companyId, status: "announced" };
        }
      }

      const data = await apiFetch<SaveResponse>(url, {
        method: "POST",
        body: JSON.stringify(body),
      }).catch(rethrow("Failed to save financing"));

      const financingId: number | undefined = data?.financing?.id ?? data?.id;
      let message: string;
      if (isUpsize) {
        message = `${data?.amendment?.kind_display || "Upsize"} recorded for ${companyName}: ${moneyLabel(
          target?.amount_raised_usd,
        )} → ${moneyLabel(newAmount)}.`;
      } else if (isTranche) {
        message = `Tranche of ${moneyLabel(trancheAmount)} recorded on financing #${financingId} for ${companyName}; ${moneyLabel(
          data?.financing?.amount_closed_to_date,
        )} closed to date, round still open.`;
      } else if (isClose) {
        const n = (data?.comparison?.superseded_ids || []).length;
        message = data?.closed_in_place
          ? `Financing #${financingId} closed for ${companyName} at ${moneyLabel(total)}.`
          : `Closed financing created for ${companyName}.`;
        if (n)
          message += ` ${n} open round${n === 1 ? "" : "s"} marked superseded.`;
      } else {
        message = `Financing created for ${companyName}.`;
      }
      onComplete({ financingId, message });
      onClose();
    } catch (err) {
      console.error("Failed to save financing:", err);
      setError(err instanceof Error ? err.message : "Failed to save financing");
    } finally {
      setSaving(false);
    }
  };

  // ---- render ----------------------------------------------------------------

  const cls = `${inputCls} ${accent.ring}`;
  const typeLabel = FINANCING_TYPES.find(
    (t) => t.value === financingType,
  )?.label;
  const announcedStructure = (kind: StructureKind) =>
    isClose && target
      ? target.structures.find((s) => s.kind === kind) || null
      : null;

  const roundLabel = (r: FinancingRecord) =>
    `${r.financing_type_display} · ${moneyLabel(r.amount_raised_usd)} · announced ${r.announced_date}` +
    (r.amount_closed_to_date
      ? ` · ${moneyLabel(r.amount_closed_to_date)} closed in tranches`
      : "") +
    (r.structures.length
      ? ` · ${r.structures.map((s) => KIND_INFO[s.kind]?.short || s.kind).join(" + ")}`
      : "");

  const submitLabel = saving
    ? "Saving..."
    : isUpsize
      ? "Record Upsize"
      : isTranche
        ? "Record Tranche (round stays open)"
        : isClose
          ? target
            ? "Close Financing"
            : "Create Closed Financing"
          : "Create Financing";

  const summaryTitle = isUpsize
    ? "Upsize Summary"
    : isTranche
      ? "Tranche Summary"
      : isClose
        ? "Closed Financing Summary"
        : "Financing Summary";

  return (
    <div className="fixed inset-0 z-50 overflow-y-auto" onKeyDown={onKeyDown}>
      <div className="flex min-h-screen items-center justify-center p-4">
        <div className="fixed inset-0 bg-black/70" onClick={onClose} />

        <Card
          ref={panelRef}
          role="dialog"
          aria-modal="true"
          aria-labelledby="financing-wizard-title"
          tabIndex={-1}
          className="relative z-10 w-full max-w-3xl p-6 max-h-[90dvh] overflow-y-auto outline-none"
        >
          <div className="flex items-center justify-between mb-4">
            <div>
              <h2
                id="financing-wizard-title"
                className="text-xl font-semibold text-white"
              >
                {isClose
                  ? "Add Closed Financing from Flag"
                  : "Create New Financing"}
              </h2>
              <p className="text-sm text-slate-400">{companyName}</p>
            </div>
            <button
              onClick={onClose}
              className="text-slate-400 hover:text-white"
              aria-label="Close"
            >
              <svg
                className="w-6 h-6"
                fill="none"
                viewBox="0 0 24 24"
                stroke="currentColor"
              >
                <path
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  strokeWidth={2}
                  d="M6 18L18 6M6 6l12 12"
                />
              </svg>
            </button>
          </div>

          {flag && (
            <div className={`mb-4 p-3 rounded-lg border ${accent.panel}`}>
              <p className={`text-sm font-medium mb-1 ${accent.text}`}>
                Pre-filled from news flag
              </p>
              <p className="text-sm text-slate-300">
                <span className="text-slate-500">News:</span> {flag.news_title}
              </p>
              <p className="text-sm text-slate-300">
                <span className="text-slate-500">Keywords:</span>{" "}
                {flag.detected_keywords.join(", ") || "—"}
                {flag.jev_stage && (
                  <span className="text-slate-500">
                    {" "}
                    · Jev: {flag.jev_financing_type || "?"} / {flag.jev_stage}
                  </span>
                )}
              </p>
            </div>
          )}

          {flag && (extracting || extraction || extractionError) && (
            <div
              className={`mb-4 p-3 rounded-lg border text-sm ${
                extractionError
                  ? "bg-amber-900/20 border-amber-700/50"
                  : "bg-slate-800/60 border-slate-700"
              }`}
            >
              {extracting && (
                <p className="text-slate-300">
                  <span className="inline-block animate-spin w-3 h-3 border-2 border-slate-400 border-t-transparent rounded-full mr-2 align-middle" />
                  Reading the release…
                </p>
              )}
              {!extracting && extractionError && (
                <div className="flex items-start justify-between gap-3">
                  <p className="text-amber-300">
                    Could not auto-fill from the release: {extractionError}.
                    Fill the form by hand.
                  </p>
                  <Button variant="secondary" size="sm" onClick={reExtract}>
                    Retry
                  </Button>
                </div>
              )}
              {!extracting && extraction && !extractionError && (
                <div className="space-y-1">
                  <div className="flex items-start justify-between gap-3 flex-wrap">
                    <p className="text-slate-200">
                      <Badge
                        variant={
                          extraction.stage === "final_closing"
                            ? "success"
                            : extraction.stage === "tranche_closing"
                              ? "warning"
                              : extraction.stage === "upsize"
                                ? "copper"
                                : "info"
                        }
                      >
                        {STAGE_LABELS[extraction.stage]}
                      </Badge>{" "}
                      Auto-filled from the release
                      {extraction.total_amount
                        ? ` · ${moneyLabel(extraction.total_amount)}`
                        : ""}
                      {" · "}
                      confidence {Math.round(extraction.confidence * 100)}%
                      {extraction.source === "fetched"
                        ? " · page fetched"
                        : extraction.source === "summary"
                          ? " · summary only"
                          : ""}
                    </p>
                    <Button
                      variant="secondary"
                      size="sm"
                      onClick={reExtract}
                      disabled={extracting}
                    >
                      Re-read
                    </Button>
                  </div>
                  <p className="text-xs text-slate-400">
                    Review every field; nothing is saved until you submit.
                  </p>
                  {extraction.warnings.length > 0 && (
                    <ul className="text-xs text-amber-300 list-disc pl-5">
                      {extraction.warnings.map((w) => (
                        <li key={w}>{w}</li>
                      ))}
                    </ul>
                  )}
                  {extraction.notes && (
                    <p className="text-xs text-slate-400">{extraction.notes}</p>
                  )}
                  {isClose && extraction.stage === "announcement" && (
                    <p className="text-xs text-amber-300">
                      This release reads as an announcement, not a closing.
                      Saving here records the round as closed. Use &quot;Create
                      Financing&quot; to record the announcement
                      {extraction.closing_date
                        ? `, with ${extraction.closing_date} as its expected closing date`
                        : ""}
                      .
                    </p>
                  )}
                  {extraction.stage === "tranche_closing" &&
                    !target &&
                    roundsLoaded && (
                      <p className="text-xs text-amber-300">
                        This reads like a tranche closing, but {companyName} has
                        no open round tracked. Saving here records a closed
                        round; create the announcement first if the rest of the
                        round is still to close.
                      </p>
                    )}
                </div>
              )}
            </div>
          )}

          <div className="flex items-center justify-center gap-2 mb-4">
            {[1, 2, 3].map((s) => (
              <div key={s} className="flex items-center">
                <div
                  className={`w-8 h-8 rounded-full flex items-center justify-center text-sm font-medium ${
                    step >= s
                      ? `${accent.step} text-white`
                      : "bg-slate-700 text-slate-400"
                  }`}
                >
                  {s}
                </div>
                {s < 3 && (
                  <div
                    className={`w-12 h-1 ${step > s ? accent.step : "bg-slate-700"}`}
                  />
                )}
              </div>
            ))}
          </div>
          <div className="flex justify-between text-xs text-slate-400 mb-6 px-2">
            {STEP_LABELS.map((l) => (
              <span key={l}>{l}</span>
            ))}
          </div>

          {error && (
            <div className="mb-4 p-3 bg-red-900/30 border border-red-700 rounded-lg text-red-400 text-sm">
              {error}
            </div>
          )}

          {/* ---------------- Step 1 ---------------- */}
          {step === 1 && (
            <div className="space-y-6">
              {closedNearby.length > 0 && (
                <div className="p-4 rounded-lg border border-amber-700/50 bg-amber-900/20">
                  <p className="text-sm font-medium text-amber-300 mb-1">
                    Already recorded? {closedNearby.length} closed financing
                    {closedNearby.length === 1 ? "" : "s"} on file{" "}
                    {isClose
                      ? "within 45 days of this release"
                      : "closed within 120 days after this announcement"}
                  </p>
                  <p className="text-xs text-slate-400 mb-3">
                    {isClose
                      ? "If one of these is this round, link the flag to it instead of creating a second record. A different amount may be a tranche or a wrong earlier entry; open the record to check."
                      : "If one of these is this round, it has already closed: link the flag to it. Creating a round here would put a closed financing back on /open-financings."}
                  </p>
                  {closedNearby.map((r) => (
                    <div
                      key={r.id}
                      className="flex items-center justify-between gap-3 py-1.5 text-sm text-slate-300"
                    >
                      <span>
                        #{r.id} · {r.financing_type_display} ·{" "}
                        {moneyLabel(r.amount_raised_usd)} · closed{" "}
                        {r.closing_date || "?"}
                        {extraction?.total_amount &&
                        Math.abs(
                          parseAmount(r.amount_raised_usd) -
                            parseAmount(extraction.total_amount),
                        ) <=
                          Math.max(
                            1,
                            parseAmount(extraction.total_amount) * 0.02,
                          )
                          ? " · same amount as this release"
                          : ""}
                      </span>
                      <Button
                        variant="secondary"
                        size="sm"
                        disabled={linking || saving}
                        onClick={() => linkToExisting(r)}
                      >
                        {linking ? "Linking…" : "Link flag to this record"}
                      </Button>
                    </div>
                  ))}
                </div>
              )}

              {roundsLoaded && openRounds.length > 0 && (
                <div className="p-4 rounded-lg border border-slate-700 bg-slate-800/50">
                  <label className="block text-sm font-medium text-slate-300 mb-1">
                    {isClose
                      ? "Which open round does this release close?"
                      : "Is this release an upsize of an open round?"}
                  </label>
                  <p className="text-xs text-slate-500 mb-3">
                    {target
                      ? "This release reads like a later step of a round announced earlier, so that round is pre-selected."
                      : `${companyName} has ${openRounds.length} open round${openRounds.length === 1 ? "" : "s"}.`}
                  </p>
                  <select
                    value={targetId ?? ""}
                    onChange={(e) =>
                      applyTarget(
                        openRounds.find(
                          (r) => r.id === Number(e.target.value),
                        ) || null,
                      )
                    }
                    className={cls}
                  >
                    <option value="">
                      {isClose
                        ? "No — a round not tracked while open"
                        : "No — a new financing"}
                    </option>
                    {openRounds.map((r) => (
                      <option key={r.id} value={r.id}>
                        #{r.id} · {roundLabel(r)}
                      </option>
                    ))}
                  </select>

                  {target && !isClose && (
                    <p className="text-xs text-slate-400 mt-2">
                      Only the amount will change. Price, warrant terms, dates
                      and agent stay as announced; the change is recorded in the
                      round&apos;s history.
                    </p>
                  )}

                  {target && isClose && (
                    <div className="mt-3 space-y-2">
                      <p className="text-sm font-medium text-slate-300">
                        Is this the final closing?
                      </p>
                      <label className="flex items-start gap-2 text-sm text-slate-300 cursor-pointer">
                        <input
                          type="radio"
                          name="closingKind"
                          checked={closingKind === "final"}
                          onChange={() => setClosingKind("final")}
                          className="mt-1"
                        />
                        <span>
                          <span className="block">
                            Final closing — the round is complete
                          </span>
                          <span className="block text-xs text-slate-500">
                            Closes round #{target.id} in place at the terms
                            entered on the next page. The announced terms are
                            kept in its history.
                          </span>
                        </span>
                      </label>
                      <label className="flex items-start gap-2 text-sm text-slate-300 cursor-pointer">
                        <input
                          type="radio"
                          name="closingKind"
                          checked={closingKind === "tranche"}
                          onChange={() => setClosingKind("tranche")}
                          className="mt-1"
                        />
                        <span>
                          <span className="block">
                            A tranche — more of the round is still to close
                          </span>
                          <span className="block text-xs text-slate-500">
                            Records the amount closed and keeps round #
                            {target.id} open
                            {target.amount_closed_to_date
                              ? ` (${moneyLabel(target.amount_closed_to_date)} closed so far)`
                              : ""}
                            . Close it with the final-tranche release.
                          </span>
                        </span>
                      </label>
                    </div>
                  )}
                </div>
              )}

              <div
                className={
                  isUpsize || isTranche ? "opacity-50 pointer-events-none" : ""
                }
              >
                <label className="block text-sm font-medium text-slate-300 mb-3">
                  Financing Type <span className="text-red-400">*</span>
                </label>
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  {FINANCING_TYPES.map((type) => (
                    <button
                      key={type.value}
                      type="button"
                      onClick={() => setFinancingType(type.value)}
                      className={`p-3 rounded-lg border text-left transition-all ${
                        financingType === type.value
                          ? `${accent.border} ${accent.bg}`
                          : "border-slate-700 hover:border-slate-600"
                      }`}
                    >
                      <p
                        className={`font-medium ${financingType === type.value ? accent.text : "text-white"}`}
                      >
                        {type.label}
                      </p>
                      <p className="text-xs text-slate-400 mt-1">
                        {type.description}
                      </p>
                    </button>
                  ))}
                </div>
              </div>

              {isEquity && (
                <div
                  className={
                    isUpsize || isTranche
                      ? "opacity-50 pointer-events-none"
                      : ""
                  }
                >
                  <label className="block text-sm font-medium text-slate-300 mb-1">
                    Offering Structure <span className="text-red-400">*</span>
                  </label>
                  <p className="text-xs text-slate-500 mb-3">
                    Tick every class of security sold. Each gets its own price
                    and terms on the next page.
                  </p>
                  <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    {STRUCTURE_KINDS.map((kind) => {
                      const on = selectedKinds.includes(kind.value);
                      return (
                        <label
                          key={kind.value}
                          className={`flex items-start gap-3 p-3 rounded-lg border cursor-pointer transition-all ${
                            on
                              ? `${accent.border} ${accent.bg}`
                              : "border-slate-700 hover:border-slate-600"
                          }`}
                        >
                          <input
                            type="checkbox"
                            checked={on}
                            onChange={() => toggleKind(kind.value)}
                            className="mt-1"
                          />
                          <span>
                            <span
                              className={`block font-medium ${on ? accent.text : "text-white"}`}
                            >
                              {kind.label}
                            </span>
                            <span className="block text-xs text-slate-400 mt-0.5">
                              {kind.description}
                            </span>
                          </span>
                        </label>
                      );
                    })}
                  </div>

                  <label className="mt-4 flex items-start gap-3 p-3 rounded-lg border border-slate-700 cursor-pointer">
                    <input
                      type="checkbox"
                      checked={isLife}
                      onChange={(e) => setIsLife(e.target.checked)}
                      className="mt-1"
                    />
                    <span>
                      <span className="block font-medium text-white">
                        Listed Issuer Financing Exemption (LIFE)
                      </span>
                      <span className="block text-xs text-slate-400 mt-0.5">
                        Sold under NI 45-106 s.5A: no hold period, offering
                        document instead of a prospectus.
                      </span>
                    </span>
                  </label>
                </div>
              )}
            </div>
          )}

          {/* ---------------- Step 2: upsize ---------------- */}
          {step === 2 && isUpsize && target && (
            <div className="space-y-4">
              <div className={`p-4 rounded-lg border ${accent.panel}`}>
                <div className="flex items-center gap-2 mb-2">
                  <Badge variant="warning">Upsize</Badge>
                  <span className="text-sm text-slate-300">
                    Financing #{target.id} · {target.financing_type_display}
                    {target.is_life ? " · LIFE" : ""}
                  </span>
                </div>
                <div className="grid grid-cols-2 gap-2 text-sm">
                  <div className="text-slate-400">Originally announced:</div>
                  <div className="text-white">
                    {moneyLabel(
                      target.original_amount || target.amount_raised_usd,
                    )}
                  </div>
                  <div className="text-slate-400">Current amount:</div>
                  <div className="text-white">
                    {moneyLabel(target.amount_raised_usd)}
                  </div>
                  {target.amendments.length > 0 && (
                    <>
                      <div className="text-slate-400">History:</div>
                      <div className="text-white">
                        {target.amendments.map((a) => (
                          <div key={a.id}>
                            {a.kind_display} {a.effective_date}:{" "}
                            {moneyLabel(a.previous_amount)} →{" "}
                            {moneyLabel(a.new_amount)}
                          </div>
                        ))}
                      </div>
                    </>
                  )}
                </div>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                <div>
                  <label className="block text-sm font-medium text-slate-300 mb-2">
                    New total amount (CAD){" "}
                    <span className="text-red-400">*</span>
                  </label>
                  <div className="relative">
                    <span className="absolute left-3 top-2.5 text-slate-400">
                      $
                    </span>
                    <input
                      type="text"
                      inputMode="decimal"
                      value={newAmount}
                      onChange={(e) =>
                        setNewAmount(formatCurrency(e.target.value))
                      }
                      placeholder={formatApiAmount(target.amount_raised_usd)}
                      className={`${cls} pl-7`}
                    />
                  </div>
                </div>
                <div>
                  <label className="block text-sm font-medium text-slate-300 mb-2">
                    Upsize release date <span className="text-red-400">*</span>
                  </label>
                  <input
                    type="date"
                    value={announcedDate}
                    onChange={(e) => setAnnouncedDate(e.target.value)}
                    className={cls}
                  />
                </div>
              </div>

              {target.structures.length > 1 && (
                <div className="p-4 bg-slate-800/50 rounded-lg border border-slate-700 space-y-3">
                  <p className="text-sm text-slate-300">
                    This round sells {target.structures.length} structures.
                    Enter the new amount of each; they must add to the new
                    total.
                  </p>
                  {target.structures.map((s) => (
                    <div
                      key={s.kind}
                      className="grid grid-cols-2 gap-3 items-center"
                    >
                      <div className="text-sm text-slate-300">
                        {s.kind_display}
                        <span className="block text-xs text-slate-500">
                          was {moneyLabel(s.amount)}
                          {s.price ? ` @ $${s.price}` : ""}
                        </span>
                      </div>
                      <div className="relative">
                        <span className="absolute left-3 top-2.5 text-slate-400">
                          $
                        </span>
                        <input
                          type="text"
                          inputMode="decimal"
                          value={splitAmounts[s.kind] || ""}
                          onChange={(e) =>
                            setSplitAmounts({
                              ...splitAmounts,
                              [s.kind]: formatCurrency(e.target.value),
                            })
                          }
                          className={`${cls} pl-7`}
                        />
                      </div>
                    </div>
                  ))}
                </div>
              )}

              {target.structures.length === 1 && (
                <p className="text-xs text-slate-500">
                  {target.structures[0].kind_display} at $
                  {target.structures[0].price || "—"}: the securities count is
                  re-derived from the new amount.
                </p>
              )}
            </div>
          )}

          {/* ---------------- Step 2: tranche ---------------- */}
          {step === 2 && isTranche && target && (
            <div className="space-y-4">
              <div className={`p-4 rounded-lg border ${accent.panel}`}>
                <div className="flex items-center gap-2 mb-2">
                  <Badge variant="warning">Tranche</Badge>
                  <span className="text-sm text-slate-300">
                    Financing #{target.id} · {target.financing_type_display} ·{" "}
                    {moneyLabel(target.amount_raised_usd)} announced
                  </span>
                </div>
                <div className="grid grid-cols-2 gap-2 text-sm">
                  <div className="text-slate-400">Closed so far:</div>
                  <div className="text-white">
                    {target.amount_closed_to_date
                      ? moneyLabel(target.amount_closed_to_date)
                      : "nothing yet"}
                  </div>
                  {target.amendments
                    .filter((a) => a.kind === "tranche")
                    .map((a) => (
                      <div key={a.id} className="contents">
                        <div className="text-slate-400 pl-3">
                          {a.effective_date}:
                        </div>
                        <div className="text-white">{a.notes}</div>
                      </div>
                    ))}
                </div>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
                <div>
                  <label className="block text-sm font-medium text-slate-300 mb-2">
                    Amount closed in this tranche (CAD){" "}
                    <span className="text-red-400">*</span>
                  </label>
                  <div className="relative">
                    <span className="absolute left-3 top-2.5 text-slate-400">
                      $
                    </span>
                    <input
                      type="text"
                      inputMode="decimal"
                      value={trancheAmount}
                      onChange={(e) =>
                        setTrancheAmount(formatCurrency(e.target.value))
                      }
                      placeholder="1,000,000"
                      className={`${cls} pl-7`}
                    />
                  </div>
                </div>
                <div>
                  <label className="block text-sm font-medium text-slate-300 mb-2">
                    Tranche number
                  </label>
                  <input
                    type="text"
                    inputMode="numeric"
                    value={trancheNumber}
                    onChange={(e) =>
                      setTrancheNumber(e.target.value.replace(/[^0-9]/g, ""))
                    }
                    placeholder="1"
                    className={cls}
                  />
                </div>
                <div>
                  <label className="block text-sm font-medium text-slate-300 mb-2">
                    Tranche closing date <span className="text-red-400">*</span>
                  </label>
                  <input
                    type="date"
                    value={closingDate}
                    onChange={(e) => setClosingDate(e.target.value)}
                    className={cls}
                  />
                </div>
              </div>
              <p className="text-xs text-slate-500">
                After this tranche:{" "}
                {moneyLabel(
                  parseAmount(target.amount_closed_to_date || "0") +
                    parseAmount(trancheAmount),
                )}{" "}
                of {moneyLabel(target.amount_raised_usd)} closed. The round
                stays on /open-financings until its final closing.
              </p>
            </div>
          )}

          {/* ---------------- Step 2: terms ---------------- */}
          {step === 2 && !isUpsize && !isTranche && (
            <div className="space-y-4">
              {isEquity ? (
                <>
                  {selectedTerms.map((t) => (
                    <StructureTermsCard
                      key={t.kind}
                      terms={t}
                      ringCls={accent.ring}
                      announced={announcedStructure(t.kind)}
                      onChange={(next) =>
                        setTerms({ ...terms, [t.kind]: next })
                      }
                    />
                  ))}
                  <div
                    className={`p-3 rounded-lg border ${accent.panel} flex items-center justify-between text-sm`}
                  >
                    <span className="text-slate-300">
                      {isClose ? "Total closed" : "Total offering"}
                      {selectedTerms.length > 1
                        ? ` (${selectedTerms.length} structures)`
                        : ""}
                    </span>
                    <span className="text-white font-medium">
                      {moneyLabel(total)}
                      {isClose && target && (
                        <span className="text-slate-400 font-normal ml-2">
                          announced {moneyLabel(target.amount_raised_usd)}
                          {target.amount_closed_to_date
                            ? `, ${moneyLabel(target.amount_closed_to_date)} closed in earlier tranches`
                            : ""}
                        </span>
                      )}
                    </span>
                  </div>
                </>
              ) : (
                <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
                  <div>
                    <label className="block text-sm font-medium text-slate-300 mb-2">
                      {isClose ? "Amount Raised" : "Target Amount"} (CAD){" "}
                      <span className="text-red-400">*</span>
                    </label>
                    <div className="relative">
                      <span className="absolute left-3 top-2.5 text-slate-400">
                        $
                      </span>
                      <input
                        type="text"
                        inputMode="decimal"
                        value={nonEquityAmount}
                        onChange={(e) =>
                          setNonEquityAmount(formatCurrency(e.target.value))
                        }
                        placeholder="1,000,000"
                        className={`${cls} pl-7`}
                      />
                    </div>
                  </div>
                  <div>
                    <label className="block text-sm font-medium text-slate-300 mb-2">
                      Price per share (if any)
                    </label>
                    <div className="relative">
                      <span className="absolute left-3 top-2.5 text-slate-400">
                        $
                      </span>
                      <input
                        type="text"
                        inputMode="decimal"
                        value={nonEquityPrice}
                        onChange={(e) =>
                          setNonEquityPrice(
                            e.target.value.replace(/[^0-9.]/g, ""),
                          )
                        }
                        className={`${cls} pl-7`}
                      />
                    </div>
                  </div>
                  <div>
                    <label className="block text-sm font-medium text-slate-300 mb-2">
                      Shares (if any)
                    </label>
                    <input
                      type="text"
                      inputMode="numeric"
                      value={nonEquityCount}
                      onChange={(e) =>
                        setNonEquityCount(formatCurrency(e.target.value))
                      }
                      className={cls}
                    />
                  </div>
                </div>
              )}

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                <div>
                  <label className="block text-sm font-medium text-slate-300 mb-2">
                    Announced Date <span className="text-red-400">*</span>
                  </label>
                  <input
                    type="date"
                    value={announcedDate}
                    onChange={(e) => setAnnouncedDate(e.target.value)}
                    className={cls}
                  />
                </div>
                <div>
                  <label className="block text-sm font-medium text-slate-300 mb-2">
                    {isClose ? "Closing Date" : "Expected Closing Date"}
                    {isClose && <span className="text-red-400"> *</span>}
                  </label>
                  <input
                    type="date"
                    value={closingDate}
                    onChange={(e) => setClosingDate(e.target.value)}
                    className={cls}
                  />
                </div>
              </div>
            </div>
          )}

          {/* ---------------- Step 3 ---------------- */}
          {step === 3 && (
            <div className="space-y-4">
              {!isUpsize && !isTranche && (
                <>
                  <div>
                    <label className="block text-sm font-medium text-slate-300 mb-2">
                      Use of Proceeds
                    </label>
                    <textarea
                      value={useOfProceeds}
                      onChange={(e) => setUseOfProceeds(e.target.value)}
                      rows={3}
                      placeholder="e.g., Exploration drilling at the Main Zone, general working capital..."
                      className={`${cls} resize-none`}
                    />
                  </div>
                  <div>
                    <label className="block text-sm font-medium text-slate-300 mb-2">
                      Lead Agent / Underwriter
                    </label>
                    <input
                      type="text"
                      value={leadAgent}
                      onChange={(e) => setLeadAgent(e.target.value)}
                      placeholder="e.g., Canaccord Genuity, BMO Capital Markets"
                      className={cls}
                    />
                  </div>
                </>
              )}
              <div>
                <label className="block text-sm font-medium text-slate-300 mb-2">
                  Press Release URL
                </label>
                <input
                  type="url"
                  value={pressReleaseUrl}
                  onChange={(e) => setPressReleaseUrl(e.target.value)}
                  placeholder="https://..."
                  className={cls}
                />
              </div>
              <div>
                <label className="block text-sm font-medium text-slate-300 mb-2">
                  Additional Notes
                </label>
                <textarea
                  value={notes}
                  onChange={(e) => setNotes(e.target.value)}
                  rows={2}
                  placeholder="Any additional information about this financing..."
                  className={`${cls} resize-none`}
                />
              </div>

              {isClose &&
                !isTranche &&
                openRounds.some((r) => r.id !== target?.id) && (
                  <div className="p-4 bg-amber-900/20 border border-amber-700/50 rounded-lg">
                    <p className="text-sm text-amber-300 font-medium mb-2">
                      Other open rounds for {companyName}
                    </p>
                    <p className="text-xs text-slate-400 mb-3">
                      Tick any that this closing makes redundant (a
                      re-announcement of the same round). They are marked
                      superseded and leave /open-financings; nothing is removed
                      unless ticked.
                    </p>
                    {openRounds
                      .filter((r) => r.id !== target?.id)
                      .map((r) => (
                        <label
                          key={r.id}
                          className="flex items-start gap-2 text-sm text-slate-300 py-1 cursor-pointer"
                        >
                          <input
                            type="checkbox"
                            checked={supersedeIds.has(r.id)}
                            onChange={() => toggleSupersede(r.id)}
                            className="mt-1"
                          />
                          <span>
                            #{r.id} · {roundLabel(r)}
                          </span>
                        </label>
                      ))}
                  </div>
                )}

              <div className={`p-4 rounded-lg border ${accent.panel}`}>
                <h4 className={`text-sm font-medium mb-3 ${accent.text}`}>
                  {summaryTitle}
                </h4>
                <div className="grid grid-cols-2 gap-2 text-sm">
                  <div className="text-slate-400">Company:</div>
                  <div className="text-white">{companyName}</div>
                  <div className="text-slate-400">Type:</div>
                  <div className="text-white">
                    {typeLabel}
                    {isEquity && isLife ? " · LIFE" : ""}
                  </div>
                  {isUpsize && target ? (
                    <>
                      <div className="text-slate-400">Amount:</div>
                      <div className="text-white">
                        {moneyLabel(target.amount_raised_usd)} →{" "}
                        {moneyLabel(newAmount)}
                      </div>
                      <div className="text-slate-400">Release date:</div>
                      <div className="text-white">{announcedDate || "---"}</div>
                    </>
                  ) : isTranche && target ? (
                    <>
                      <div className="text-slate-400">This tranche:</div>
                      <div className="text-white">
                        {moneyLabel(trancheAmount)}
                        {trancheNumber ? ` (tranche ${trancheNumber})` : ""}
                      </div>
                      <div className="text-slate-400">Closed after this:</div>
                      <div className="text-white">
                        {moneyLabel(
                          parseAmount(target.amount_closed_to_date || "0") +
                            parseAmount(trancheAmount),
                        )}{" "}
                        of {moneyLabel(target.amount_raised_usd)}
                      </div>
                      <div className="text-slate-400">Tranche date:</div>
                      <div className="text-white">{closingDate || "---"}</div>
                      <div className="text-slate-400">Round status:</div>
                      <div className="text-white">stays open</div>
                    </>
                  ) : (
                    <>
                      <div className="text-slate-400">Amount:</div>
                      <div className="text-white">
                        {moneyLabel(total)}
                        {isClose && target && (
                          <span className="text-slate-400">
                            {" "}
                            (announced {moneyLabel(target.amount_raised_usd)})
                          </span>
                        )}
                      </div>
                      {isEquity &&
                        selectedTerms.map((t) => (
                          <div key={t.kind} className="contents">
                            <div className="text-slate-400 pl-3">
                              {KIND_INFO[t.kind].short}:
                            </div>
                            <div className="text-white">
                              {moneyLabel(t.amount)}
                              {t.price ? ` @ $${t.price}` : ""}
                              {t.securities_count
                                ? ` · ${t.securities_count}`
                                : ""}
                              {KIND_INFO[t.kind].units && t.warrant_strike_price
                                ? ` · ${t.warrants_per_unit} wt @ $${t.warrant_strike_price}${t.warrant_expiry_date ? ` to ${t.warrant_expiry_date}` : ""}`
                                : ""}
                            </div>
                          </div>
                        ))}
                      <div className="text-slate-400">Announced:</div>
                      <div className="text-white">{announcedDate || "---"}</div>
                      <div className="text-slate-400">Closing:</div>
                      <div className="text-white">{closingDate || "---"}</div>
                    </>
                  )}
                </div>
              </div>
            </div>
          )}

          <div className="flex gap-3 mt-6">
            {step > 1 ? (
              <Button
                variant="ghost"
                className="flex-1"
                onClick={() => setStep(step - 1)}
                disabled={saving}
              >
                Back
              </Button>
            ) : (
              <Button
                variant="ghost"
                className="flex-1"
                onClick={onClose}
                disabled={saving}
              >
                Cancel
              </Button>
            )}
            {step < 3 ? (
              <Button
                variant="primary"
                className={`flex-1 ${accent.button}`}
                onClick={next}
                disabled={extracting}
              >
                {extracting ? "Reading the release…" : "Continue"}
              </Button>
            ) : (
              <Button
                variant="primary"
                className={`flex-1 ${accent.button}`}
                onClick={submit}
                disabled={saving || extracting}
              >
                {submitLabel}
              </Button>
            )}
          </div>
        </Card>
      </div>
    </div>
  );
}
