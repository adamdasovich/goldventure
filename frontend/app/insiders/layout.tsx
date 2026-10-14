import SiteHeader from "@/components/SiteHeader";

// The board, the people index and every insider page shipped with no site
// navigation at all: a visitor landing from search on one of ~1,250 insider
// pages had only a breadcrumb back to /insiders, and the pages linked
// nowhere else on the site.
export default function InsidersLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <>
      <SiteHeader active="/insiders" />
      {children}
    </>
  );
}
