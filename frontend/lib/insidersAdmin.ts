/**
 * Shared by the admin insider pages (/admin/insiders, /admin/insider-coverage):
 * the coverage status vocabulary and the bearer header for the admin API.
 */

export const STATUS_LABEL: Record<string, string> = {
  covered: "Covered",
  no_data: "No data on TMX",
  no_symbol: "No TMX symbol",
  pending: "Pending",
  error: "Error",
  disabled: "Disabled",
};

export function statusClass(status: string): string {
  switch (status) {
    case "covered":
      return "bg-emerald-500/15 text-emerald-300";
    case "no_data":
      return "bg-amber-500/15 text-amber-300";
    case "no_symbol":
      return "bg-slate-500/20 text-slate-300";
    case "error":
      return "bg-red-500/15 text-red-300";
    case "disabled":
      return "bg-slate-700 text-slate-400";
    default:
      return "bg-blue-500/15 text-blue-300";
  }
}

/** The stored session token as an Authorization header for admin calls;
 *  empty when there is none (never "Bearer null"). */
export function authHeader(): Record<string, string> {
  const token =
    typeof window !== "undefined" ? localStorage.getItem("accessToken") : null;
  return token ? { Authorization: `Bearer ${token}` } : {};
}
