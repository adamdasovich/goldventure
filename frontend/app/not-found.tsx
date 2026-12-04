import Link from "next/link";

export default function NotFound() {
  return (
    <div className="min-h-screen bg-slate-900 flex items-center justify-center">
      <div className="text-center">
        <h1 className="text-6xl font-bold text-gold-400 mb-4">404</h1>
        <h2 className="text-2xl font-semibold text-slate-100 mb-4">
          Page Not Found
        </h2>
        {/* The personality layer's 404 (2026-12-04). The doc's line ends
            "Try the search, or the company list": the site has no search
            page, and the company list is where its search box is, so the
            line names what a reader will find. */}
        <p className="text-slate-400 mb-8 px-4">
          This page has been consolidated out of existence. Try the company
          list, which has a search, or start again from the home page.
        </p>
        <div className="flex flex-wrap items-center justify-center gap-3 px-4">
          <Link
            href="/companies"
            className="inline-flex min-h-11 items-center gap-2 px-6 py-3 bg-gold-600 hover:bg-gold-500 text-white font-medium rounded-lg transition-colors"
          >
            The company list
          </Link>
          <Link
            href="/"
            className="inline-flex min-h-11 items-center gap-2 px-6 py-3 border border-slate-600 hover:border-gold-500/60 text-slate-200 font-medium rounded-lg transition-colors"
          >
            Home
          </Link>
        </div>
      </div>
    </div>
  );
}
