/**
 * Client for the superuser exports dashboard (backend/core/views/exports_admin.py,
 * numbers from core/data_exports/dashboard.py, docs/DATA_EXPORTS.md §4).
 */
import { apiFetch } from "@/lib/api";
import type { ExportStatus } from "@/lib/dataExportsApi";

export interface AdminPerson {
  id: number;
  email: string;
  name: string;
  joined: string;
  is_staff: boolean;
}

export interface WindowTotals {
  served: number;
  refused: number;
  errors: number;
  users: number;
  rows: number;
  bytes: number;
  busy_ms: number;
}

export interface DayPoint {
  date: string;
  served: number;
  refused: number;
  errors: number;
  users: number;
  bytes: number;
}

export interface HourPoint {
  hour: string;
  served: number;
  refused: number;
}

export interface ExportStat {
  export_key: string;
  title: string;
  served: number;
  users: number;
  rows: number;
  bytes: number;
  avg_ms: number | null;
  p95_ms: number | null;
  max_ms: number | null;
  refused: number;
  errors: number;
  share: number;
}

export interface UserStat extends AdminPerson {
  served: number;
  today: number;
  refused: number;
  errors: number;
  rows: number;
  bytes: number;
  last_at: string | null;
  ips: number;
  top_exports: string[];
  suspended: boolean;
  suspended_until: string | null;
  flags: string[];
}

export interface FlagRow {
  rule: string;
  label: string;
  detail: string;
  ip: string | null;
  users: { id: number; email: string }[];
}

export interface Suspension {
  user: AdminPerson;
  until: string | null;
  reason: string;
  created_by: string | null;
  created_at: string;
}

export interface HostSnapshot {
  available: boolean;
  mem_total_mb: number | null;
  mem_available_mb: number | null;
  swap_used_mb: number | null;
  load1: number | null;
  load5: number | null;
  cpu_count: number;
  memory_psi_some_avg60: number | null;
}

export interface ExportsSummary {
  now: string;
  days: number;
  since: string;
  totals: {
    today: WindowTotals;
    last_7_days: WindowTotals;
    window: WindowTotals;
  };
  daily: DayPoint[];
  hourly: HourPoint[];
  live: {
    id: number;
    user: AdminPerson;
    export_key: string;
    title: string;
    started_at: string;
    running_s: number;
  }[];
  last_15_min: number;
  exports: ExportStat[];
  users: UserStat[];
  flags: FlagRow[];
  resources: {
    host: HostSnapshot;
    busy_ms_today: number;
    busy_ms_window: number;
    slowest: {
      id: number;
      export_key: string;
      title: string;
      user: string;
      rows: number;
      bytes: number;
      duration_ms: number;
      started_at: string;
    }[];
    in_flight: number;
  };
  suspensions: Suspension[];
  limits: Record<string, number>;
  catalog: { key: string; title: string }[];
}

export interface LogRow {
  id: number;
  started_at: string;
  finished_at: string | null;
  user: AdminPerson;
  export_key: string;
  title: string;
  filters: Record<string, unknown>;
  filtered: boolean;
  full_text: boolean;
  rows: number;
  bytes: number;
  duration_ms: number;
  status: ExportStatus;
  status_label: string;
  detail: string;
  ip: string | null;
  user_agent: string;
}

export interface LogPage {
  count: number;
  page: number;
  pages: number;
  page_size: number;
  results: LogRow[];
}

export interface LogQuery {
  q?: string;
  user?: string;
  export?: string;
  status?: string;
  ip?: string;
  since?: string;
  until?: string;
  filtered?: string;
  page?: number;
}

function query(params: Record<string, unknown>): string {
  const s = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && String(v) !== "") s.set(k, String(v));
  }
  const text = s.toString();
  return text ? `?${text}` : "";
}

export const exportsAdminAPI = {
  summary: (days: number) =>
    apiFetch<ExportsSummary>(`/admin/exports/summary/${query({ days })}`),
  logs: (q: LogQuery) =>
    apiFetch<LogPage>(`/admin/exports/logs/${query({ ...q })}`),
  suspend: (userId: number, until: string | null, reason: string) =>
    apiFetch<Suspension>("/admin/exports/suspensions/", {
      method: "POST",
      body: JSON.stringify({ user_id: userId, until, reason }),
    }),
  lift: (userId: number) =>
    apiFetch<void>(`/admin/exports/suspensions/${userId}/`, {
      method: "DELETE",
    }),
};
