/**
 * Client for the subscriber CSV exports (backend/core/views/exports.py,
 * docs/DATA_EXPORTS.md). The catalog drives the page: each export declares
 * its filters, and the form renders from those declarations, so the page and
 * the parameters the server accepts cannot drift apart.
 */
import { apiFetch, authorizedFetch, hasStoredSession } from "@/lib/api";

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
  /** Header per view ("" when the export has one view). */
  columns: Record<string, string[]>;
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

export interface ExportHistoryRow {
  id: number;
  export_key: string;
  title: string;
  filters: Record<string, unknown>;
  filtered: boolean;
  full_text: boolean;
  rows: number;
  bytes: number;
  status: "ok" | "throttled" | "busy" | "capped" | "blocked" | "error";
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
        const body = await res.json().catch(() => ({}));
        return { allowed: false, message: body.error };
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
    } else if (defaultSet) {
      params.set(f.name, "*");
    }
  }
  return params.toString();
}

/** Form values from a history row's stored filters. A filter missing from
 *  the stored set was cleared (the server stores no empty values). */
export function valuesFromHistory(
  definition: ExportDefinition,
  stored: Record<string, unknown>,
): FilterValues {
  const out = defaultValues(definition);
  for (const f of definition.filters) {
    if (!(f.name in stored)) {
      out[f.name] =
        f.kind === "multi" || f.kind === "companies"
          ? []
          : f.kind === "bool"
            ? false
            : null;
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
    const body = await res.json().catch(() => ({}));
    const retry = Number(res.headers.get("Retry-After"));
    // requires_tier's 403 says {error: "upgrade_required", detail}; the
    // limits say {error: <sentence>, code}.
    const upgrade = body.error === "upgrade_required";
    throw new ExportRefused(
      upgrade
        ? body.detail
        : body.error || body.detail || `Export failed (${res.status})`,
      res.status,
      upgrade ? "upgrade_required" : body.code,
      Number.isFinite(retry) && retry > 0 ? retry : null,
    );
  }
  const filename =
    res.headers.get("Content-Disposition")?.match(/filename="([^"]+)"/)?.[1] ||
    `jmi-${key}-${new Date().toISOString().slice(0, 10)}.csv`;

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

  const url = URL.createObjectURL(
    new Blob(parts, { type: "text/csv;charset=utf-8;" }),
  );
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
  return { filename, bytes };
}

export function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(0)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}
