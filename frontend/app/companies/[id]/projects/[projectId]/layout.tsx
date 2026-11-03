import { companyHref, parseCompanyIdParam } from "@/lib/companyUrl";
import { projectHref } from "@/lib/companyExtrasApi";
import { jsonLd } from "@/lib/jsonLd";
import {
  BASE,
  fetchCompany,
  fetchProject,
  parseProjectIdParam,
  projectCompanyId,
} from "./projectData";

/**
 * The project page's BreadcrumbList, emitted from a layout for the reason
 * the profile's (profile)/layout.tsx gives: in Next.js 16 a <script> beside
 * a Client Component in a page's fragment is streamed into the RSC payload
 * instead of the HTML. The parent [id]/layout.tsx already emits the
 * company's Corporation entity, which is true here too.
 */

type Props = {
  params: Promise<{ id: string; projectId: string }>;
  children: React.ReactNode;
};

export default async function ProjectLayout({ children, params }: Props) {
  const { id: rawSegment, projectId: rawProject } = await params;
  const companyId = parseCompanyIdParam(rawSegment);
  const projectId = parseProjectIdParam(rawProject);
  if (companyId === null || projectId === null) return <>{children}</>;

  let company, project;
  try {
    [company, project] = await Promise.all([
      fetchCompany(companyId),
      fetchProject(projectId),
    ]);
  } catch {
    return <>{children}</>;
  }
  if (!company || !project || projectCompanyId(project) !== company.id)
    return <>{children}</>;

  const breadcrumbJsonLd = {
    "@context": "https://schema.org",
    "@type": "BreadcrumbList",
    itemListElement: [
      { "@type": "ListItem", position: 1, name: "Home", item: BASE },
      {
        "@type": "ListItem",
        position: 2,
        name: "Companies",
        item: `${BASE}/companies`,
      },
      {
        "@type": "ListItem",
        position: 3,
        name: company.name,
        item: `${BASE}${companyHref(company)}`,
      },
      {
        "@type": "ListItem",
        position: 4,
        name: project.name,
        item: `${BASE}${projectHref(company, project.id)}`,
      },
    ],
  };

  return (
    <>
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: jsonLd(breadcrumbJsonLd) }}
      />
      {children}
    </>
  );
}
