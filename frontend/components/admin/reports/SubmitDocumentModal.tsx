"use client";

import React, { useId, useState } from "react";
import { Button } from "@/components/ui/Button";
import { Modal } from "@/components/ui/Modal";
import { authorizedFetch } from "@/lib/api";
import {
  REPORT_TYPES,
  flagWho,
  submitNotice,
  type ReportFlag,
} from "@/lib/reportFlags";

// nginx's client_max_body_size on the site is 100M.
const MAX_UPLOAD_MB = 100;

interface SubmitDocumentModalProps {
  flag: ReportFlag;
  onClose: () => void;
  /** The flag closed on a job; `notice` says which. */
  onDone: (notice: string) => void;
}

/**
 * "Submit a URL or PDF": the report is not on the hunt's shortlist, so its
 * address is pasted or the PDF uploaded (a report on SEDAR+ only, or on a
 * site that refuses the server). 39 of the 53 reports submitted by hand in
 * the 90 days to 2026-12-07 came in this way.
 */
export function SubmitDocumentModal({
  flag,
  onClose,
  onDone,
}: SubmitDocumentModalProps) {
  const headingId = useId();
  const [reportUrl, setReportUrl] = useState("");
  const [reportFile, setReportFile] = useState<File | null>(null);
  const [reportType, setReportType] = useState(
    flag.suggested_report_type || "ni43101",
  );
  const [notes, setNotes] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async () => {
    if (!reportFile && !reportUrl.trim()) {
      setError(
        "Paste the report's address or choose a PDF from your computer.",
      );
      return;
    }
    if (reportFile && reportFile.size > MAX_UPLOAD_MB * 1024 * 1024) {
      setError(`That PDF is over the ${MAX_UPLOAD_MB} MB upload limit.`);
      return;
    }
    setSubmitting(true);
    setError(null);
    try {
      const endpoint = `/news-flags-reports/${flag.id}/process-report/`;
      let res: Response;
      if (reportFile) {
        // No Content-Type header: the browser sets the multipart boundary.
        const form = new FormData();
        form.append("report_file", reportFile);
        form.append("report_type", reportType);
        if (notes.trim()) form.append("notes", notes.trim());
        res = await authorizedFetch(endpoint, { method: "POST", body: form });
      } else {
        res = await authorizedFetch(endpoint, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            report_url: reportUrl.trim(),
            report_type: reportType,
            ...(notes.trim() ? { notes: notes.trim() } : {}),
          }),
        });
      }
      // A non-JSON body (a proxy error page, say) would otherwise surface as
      // "Unexpected token <".
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        setError(data.error || `The report was not submitted (${res.status})`);
        return;
      }
      onDone(submitNotice(flagWho(flag), data));
    } catch (e) {
      setError((e instanceof Error && e.message) || "The request failed");
    } finally {
      setSubmitting(false);
    }
  };

  const field =
    "w-full bg-slate-900 border border-slate-700 rounded-lg px-3 py-2 text-base text-slate-100";

  return (
    <Modal
      onClose={onClose}
      labelledBy={headingId}
      size="lg"
      dismissible={!submitting}
    >
      <div className="bg-slate-800 border border-slate-700 rounded-lg p-6">
        <h2 id={headingId} className="text-xl font-bold text-slate-100 mb-2">
          Submit the report
        </h2>
        <div className="mb-4 p-3 bg-slate-900 rounded-lg text-sm text-slate-300">
          <p>
            <span className="text-slate-500">Company:</span> {flag.company_name}
          </p>
          <p className="mt-1 break-words">
            <span className="text-slate-500">Release:</span> {flag.news_title}
          </p>
        </div>

        <label className="block text-sm font-medium text-slate-300 mb-3">
          The report&apos;s address
          <input
            type="url"
            value={reportUrl}
            onChange={(e) => setReportUrl(e.target.value)}
            placeholder="https://example.com/report.pdf"
            disabled={!!reportFile}
            className={`${field} mt-1 disabled:opacity-50`}
          />
        </label>

        <label className="block text-sm font-medium text-slate-300 mb-1">
          Or upload the PDF from your computer
          <input
            type="file"
            accept="application/pdf,.pdf"
            onChange={(e) => setReportFile(e.target.files?.[0] ?? null)}
            className="mt-1 w-full bg-slate-900 border border-slate-700 rounded-lg px-3 py-2 text-slate-300 text-sm file:mr-3 file:rounded file:border-0 file:bg-slate-700 file:px-3 file:py-1 file:text-slate-100"
          />
        </label>
        <p className="text-xs text-slate-500 mb-3">
          Up to {MAX_UPLOAD_MB} MB. A chosen file is used in place of the
          address.
        </p>

        <label className="block text-sm font-medium text-slate-300 mb-3">
          Report type
          <select
            value={reportType}
            onChange={(e) => setReportType(e.target.value)}
            className={`${field} mt-1`}
          >
            {REPORT_TYPES.map((t) => (
              <option key={t.value} value={t.value}>
                {t.label}
              </option>
            ))}
          </select>
        </label>

        <label className="block text-sm font-medium text-slate-300 mb-4">
          Notes (optional)
          <textarea
            value={notes}
            onChange={(e) => setNotes(e.target.value)}
            rows={2}
            className={`${field} mt-1`}
            placeholder="Anything to record about this submission"
          />
        </label>

        {error && (
          <p className="text-sm text-red-400 mb-4 break-words">{error}</p>
        )}

        <div className="flex gap-3 justify-end">
          <Button variant="secondary" onClick={onClose} disabled={submitting}>
            Cancel
          </Button>
          <Button variant="primary" onClick={submit} disabled={submitting}>
            {submitting ? "Submitting..." : "Queue this report"}
          </Button>
        </div>
      </div>
    </Modal>
  );
}
