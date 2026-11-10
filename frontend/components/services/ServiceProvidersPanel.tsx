"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useAuth } from "@/contexts/AuthContext";
import {
  DIRECTORY_PUBLIC,
  directoryAPI,
  fmtDay,
  type PanelRow,
} from "@/lib/serviceDirectory";

/**
 * "Who works on this company" (or project): the labs, drillers,
 * consultants and dealers the company's own releases name in a role over
 * the last two years, each linked to its directory profile. Shown only to
 * superusers until the directory is published (DIRECTORY_PUBLIC).
 */
export default function ServiceProvidersPanel({
  companyId,
  projectId,
  name,
}: {
  companyId?: number;
  projectId?: number;
  name: string;
}) {
  const { user } = useAuth();
  const show = DIRECTORY_PUBLIC || !!user?.is_superuser;
  const [rows, setRows] = useState<PanelRow[] | null>(null);

  useEffect(() => {
    if (!show) return;
    let cancelled = false;
    const req = projectId
      ? directoryAPI.projectPanel(projectId)
      : companyId
        ? directoryAPI.companyPanel(companyId)
        : null;
    req
      ?.then((r) => {
        if (!cancelled) setRows(r.results);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [show, companyId, projectId]);

  if (!show || !rows || rows.length === 0) return null;

  return (
    <section id="service-providers" className="mt-8">
      <h2 className="mb-1 text-2xl font-bold text-gold-400">
        Who works on {projectId ? "this project" : "this company"}
      </h2>
      <p className="mb-4 text-sm text-slate-400">
        Firms {name}&apos;s own releases name in a role, last two years.
        {!DIRECTORY_PUBLIC &&
          " (Visible to superusers until the directory is published.)"}
      </p>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[480px] overflow-hidden rounded-lg border border-slate-700 text-sm">
          <thead>
            <tr className="bg-slate-800/60 text-slate-400">
              <th className="px-4 py-2.5 text-left font-medium">Firm</th>
              <th className="px-4 py-2.5 text-left font-medium">Role</th>
              <th className="px-4 py-2.5 text-right font-medium">Releases</th>
              <th className="px-4 py-2.5 text-right font-medium">Latest</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr
                key={`${r.provider.id}-${r.role}`}
                className="border-b border-slate-800 last:border-0"
              >
                <td className="px-4 py-2">
                  <Link
                    href={r.provider.path}
                    className="text-slate-100 hover:text-gold-300"
                  >
                    {r.provider.name}
                  </Link>
                </td>
                <td className="px-4 py-2 text-slate-300">{r.role}</td>
                <td className="px-4 py-2 text-right tabular-nums text-slate-300">
                  {r.times}
                </td>
                <td className="px-4 py-2 text-right tabular-nums text-slate-400">
                  {r.release_url ? (
                    <a
                      href={r.release_url}
                      target="_blank"
                      rel="noopener noreferrer nofollow"
                      className="hover:text-gold-300"
                      title={r.release ?? undefined}
                    >
                      {fmtDay(r.last)}
                    </a>
                  ) : (
                    fmtDay(r.last)
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
