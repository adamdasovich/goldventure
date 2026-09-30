/**
 * Display labels for Project.PROJECT_STAGES keys, shared by the profile's
 * interactive projects table and the server-rendered summary beneath it.
 *
 * "exploration" stays until the 500 legacy rows are normalised
 * (manage.py normalize_project_stages).
 */
export const STAGE_LABELS: Record<string, string> = {
  grassroots: "grassroots exploration",
  early_exploration: "early exploration",
  exploration: "exploration",
  advanced_exploration: "advanced exploration",
  resource: "resource definition",
  pea: "PEA",
  pfs: "pre-feasibility",
  fs: "feasibility",
  permitting: "permitting",
  development: "development",
  production: "production",
  care_maintenance: "care and maintenance",
  closed: "closed",
};

/** "advanced_exploration" → "Advanced exploration"; unknown keys de-snaked. */
export function stageLabel(stage?: string | null): string {
  if (!stage) return "";
  const s = STAGE_LABELS[stage] || stage.replace(/_/g, " ");
  return s.charAt(0).toUpperCase() + s.slice(1);
}
