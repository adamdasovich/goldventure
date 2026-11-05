/**
 * Client for the subscriber CSV exports (backend/core/views/exports.py,
 * docs/DATA_EXPORTS.md). The catalog drives the page: each export declares
 * its filters, and the form renders from those declarations, so the page and
 * the parameters the server accepts cannot drift apart.
 */
import { apiFetch, authorizedFetch, hasStoredSession } from "@/lib/api";
import { filenameFrom, saveBlob } from "@/lib/download";

export type FilterKind =
  "multi" | "choice" | "bool" | "date" | "number" | "companies" | "text";

export interface ExportFilter {
  name: string;
  label: string;
  kind: FilterKind;
  default: string | number | boolean | string[] | number[] | null;
  help: string;
  options?: { value: string; label: string }[];
}

export interface ExportDefinition {
  key: string;
  title: string;
  summary: string;
  /** What the file holds with every filter at its default. */
  covers: string;
  /** Header per view ("" when the export has one view). */
  columns: Record<string, string[]>;
  /** Notes on the columns whose names do not say what they hold. */
  column_notes: Record<string, string>;
  filters: ExportFilter[];
  /** The bool filter that adds full text and draws on the full-text budget. */
  full_text_filter: string | null;
}

export interface ExportUsage {
  today: number;
  daily_max: number;
  month: number;
  monthly_max: number;
  fulltext_today: number;
  fulltext_daily_max: number;
  burst_per_minute: number;
  exempt: boolean;
  suspended: boolean;
  suspended_until: string | null;
}

export interface ExportCatalog {
  exports: ExportDefinition[];
  access: {
    signed_in: boolean;
    allowed: boolean;
    required_tier: string;
    beta: boolean;
  };
  limits: {
    daily_max: number;
    monthly_max: number;
    fulltext_daily_max: number;
    burst_per_minute: number;
    fulltext_max_rows: number;
  };
  usage: ExportUsage | null;
}

export type ExportStatus =
  "running" | "ok" | "throttled" | "busy" | "capped" | "blocked" | "error";

/** Each ExportLog status's short label (the log search's chips) and text
 *  tone. Rows carry the server's longer `status_label`. */
export const EXPORT_STATUS: Record<
  ExportStatus,
  { label: string; tone: string }
> = {
  running: { label: "Running", tone: "text-sky-400" },
  ok: { label: "Served", tone: "text-emerald-400" },
  throttled: { label: "Too many a minute", tone: "text-amber-400" },
  busy: { label: "Another running", tone: "text-amber-400" },
  capped: { label: "Maximum", tone: "text-amber-400" },
  blocked: { label: "Suspended", tone: "text-red-400" },
  error: { label: "Failed", tone: "text-red-400" },
};

export interface ExportHistoryRow {
  id: number;
  export_key: string;
  title: string;
  filters: Record<string, unknown>;
  filtered: boolean;
  full_text: boolean;
  rows: number;
  bytes: number;
  status: ExportStatus;
  status_label: string;
  detail: string;
  started_at: string;
  duration_ms: number;
}

/** A filter's value as the form holds it. */
export type FilterValue = string | boolean | string[] | number[] | null;
export type FilterValues = Record<string, FilterValue>;

export class ExportRefused extends Error {
  constructor(
    message: string,
    public status: number,
    public code: string | undefined,
    public retryAfter: number | null,
  ) {
    super(message);
  }
}

export interface Refusal {
  message: string;
  code: string | undefined;
  retryAfter: number | null;
}

/**
 * A refused response, read in one place. The export limits answer
 * {error: <sentence>, code} with Retry-After on a 429; requires_tier answers
 * {error: "upgrade_required", code, detail: <sentence>}; DRF's own 401 / 404
 * answer {detail}.
 */
export async function readRefusal(res: Response): Promise<Refusal> {
  const body = await res.json().catch(() => ({}));
  const code: string | undefined = body.code;
  const message =
    (code === "upgrade_required" ? body.detail : body.error || body.detail) ||
    `Export failed (${res.status})`;
  const retry = Number(res.headers.get("Retry-After"));
  return {
    message,
    code,
    retryAfter: Number.isFinite(retry) && retry > 0 ? retry : null,
  };
}

export const dataExportsAPI = {
  catalog: () =>
    apiFetch<ExportCatalog>("/exports/", {
      anonymous: !hasStoredSession(),
    }),
  history: () =>
    apiFetch<{ results: ExportHistoryRow[]; usage: ExportUsage }>(
      "/exports/history/",
    ),
  /** A browser-side tool export reporting itself. Resolves false only when
   *  the server refused it (a limit); signed out or offline counts as allowed,
   *  since the file is built from rows already on screen. */
  ping: async (
    tool: string,
    rows: number,
  ): Promise<{ allowed: boolean; message?: string }> => {
    if (!hasStoredSession()) return { allowed: true };
    try {
      const res = await authorizedFetch("/exports/ping/", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ tool, rows }),
      });
      if (res.status === 429 || res.status === 403) {
        return { allowed: false, message: (await readRefusal(res)).message };
      }
      return { allowed: true };
    } catch {
      return { allowed: true };
    }
  },
};

/** The query string for a set of form values. Values equal to the default
 *  are left out (the server applies it). Lists are comma-joined. A filter
 *  cleared while its default is not empty (insider categories, the
 *  releases' 12-month window) is sent as "*": every value, no limit. */
export function toQuery(
  definition: ExportDefinition,
  values: FilterValues,
): string {
  const params = new URLSearchParams();
  for (const f of definition.filters) {
    const v = values[f.name];
    const defaultSet =
      f.default !== null &&
      f.default !== false &&
      !(Array.isArray(f.default) && f.default.length === 0);
    if (Array.isArray(v)) {
      const joined = v.join(",");
      const fallback = Array.isArray(f.default) ? f.default.join(",") : "";
      if (v.length && joined !== fallback) params.set(f.name, joined);
      else if (!v.length && defaultSet) params.set(f.name, "*");
    } else if (typeof v === "boolean") {
      if (v !== Boolean(f.default)) params.set(f.name, v ? "1" : "0");
    } else if (v !== null && v !== undefined && String(v).trim() !== "") {
      if (String(v).trim() !== String(f.default ?? ""))
        params.set(f.name, String(v).trim());
    } else if (defaultSet && f.kind === "date") {
      // Only a date (and a list, above) reads "*"; a choice answers it
      // with a 400, so an empty one is left to the server's default.
      params.set(f.name, "*");
    }
  }
  return params.toString();
}

/** Form values from a history row's stored filters. The server stores no
 *  empty values, so a missing list or date was cleared. A choice or a
 *  yes/no is always stored: missing, it is newer than the row and takes
 *  its default. */
export function valuesFromHistory(
  definition: ExportDefinition,
  stored: Record<string, unknown>,
): FilterValues {
  const out = defaultValues(definition);
  for (const f of definition.filters) {
    if (!(f.name in stored)) {
      if (f.kind === "multi" || f.kind === "companies") out[f.name] = [];
      else if (f.kind === "date") out[f.name] = null;
      continue;
    }
    const v = stored[f.name];
    if (f.kind === "multi" || f.kind === "companies") {
      out[f.name] = Array.isArray(v) ? (v as string[]) : [];
    } else if (f.kind === "bool") {
      out[f.name] = Boolean(v);
    } else {
      out[f.name] = v === null || v === undefined ? null : String(v);
    }
  }
  return out;
}

export function defaultValues(definition: ExportDefinition): FilterValues {
  const out: FilterValues = {};
  for (const f of definition.filters) {
    if (f.kind === "multi" || f.kind === "companies") {
      out[f.name] = Array.isArray(f.default) ? (f.default as string[]) : [];
    } else if (f.kind === "bool") {
      out[f.name] = Boolean(f.default);
    } else {
      out[f.name] = f.default === null ? null : String(f.default);
    }
  }
  return out;
}

export interface DownloadProgress {
  bytes: number;
  done: boolean;
}

/**
 * Stream one export, reporting bytes as they arrive, then save it. Throws
 * ExportRefused for a limit, a suspension or a bad filter (the server's own
 * message), Error for anything else.
 */
export async function downloadExport(
  key: string,
  query: string,
  onProgress: (p: DownloadProgress) => void,
  signal?: AbortSignal,
): Promise<{ filename: string; bytes: number }> {
  const res = await authorizedFetch(
    `/exports/${key}/csv/${query ? `?${query}` : ""}`,
    { signal },
  );
  if (!res.ok) {
    const r = await readRefusal(res);
    throw new ExportRefused(r.message, res.status, r.code, r.retryAfter);
  }
  const filename = filenameFrom(
    res,
    `jmi-${key}-${new Date().toISOString().slice(0, 10)}.csv`,
  );

  const parts: BlobPart[] = [];
  let bytes = 0;
  const reader = res.body?.getReader();
  if (reader) {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      parts.push(value);
      bytes += value.byteLength;
      onProgress({ bytes, done: false });
    }
  } else {
    const blob = await res.blob();
    parts.push(blob);
    bytes = blob.size;
  }
  onProgress({ bytes, done: true });

  saveBlob(new Blob(parts, { type: "text/csv;charset=utf-8;" }), filename);
  return { filename, bytes };
}
