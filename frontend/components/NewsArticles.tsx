"use client";

import { useState, useEffect, useRef } from "react";
import { useHydrated } from "@/hooks/useHydrated";
import {
  ExternalLink,
  Newspaper,
  Calendar,
  ChevronDown,
  RefreshCw,
  Loader2,
} from "lucide-react";

interface NewsArticle {
  id: number;
  title: string;
  url: string;
  source_name: string;
  source_id: number;
  published_at: string | null;
  author: string;
  summary: string;
  image_url: string;
}

interface NewsArticlesProps {
  initialLimit?: number;
  showLoadMore?: boolean;
  initialArticles?: NewsArticle[];
  initialTotal?: number;
}

export default function NewsArticles({
  initialLimit = 10,
  showLoadMore = true,
  initialArticles,
  initialTotal,
}: NewsArticlesProps) {
  const [articles, setArticles] = useState<NewsArticle[]>(
    initialArticles || [],
  );
  const [loading, setLoading] = useState(
    !initialArticles || initialArticles.length === 0,
  );
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [offset, setOffset] = useState(0);
  // Seed total/hasMore from the server-provided count: when initialArticles
  // are supplied the fetch that would set them is skipped, so the header
  // read "0 articles" and Load More never appeared
  const [total, setTotal] = useState(
    initialTotal ?? initialArticles?.length ?? 0,
  );
  const [hasMore, setHasMore] = useState(
    initialTotal !== undefined && (initialArticles?.length ?? 0) < initialTotal,
  );
  const containerRef = useRef<HTMLDivElement>(null);
  // Relative dates ("2h ago") only once hydrated: see formatDate.
  const hydrated = useHydrated();

  const API_URL =
    process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000/api";

  // The request itself: state is set only in its handlers, so the mount
  // effect can start it without a synchronous update (loading already
  // starts true when there are no initial articles). fetchArticles() below
  // adds the spinner for Load More / Refresh.
  const requestArticles = (newOffset: number = 0, append: boolean = false) =>
    fetch(
      `${API_URL}/news/articles/?limit=${initialLimit}&offset=${newOffset}&days=7`,
    )
      .then(async (res) => {
        if (!res.ok) {
          throw new Error("Failed to fetch news articles");
        }

        const data = await res.json();

        if (append) {
          setArticles((prev) => [...prev, ...data.articles]);
        } else {
          setArticles(data.articles);
        }

        setTotal(data.total);
        setOffset(newOffset);
        setHasMore(newOffset + data.articles.length < data.total);
        setError(null);
      })
      .catch((err) => {
        setError(err instanceof Error ? err.message : "Failed to load news");
      })
      .finally(() => {
        setLoading(false);
        setLoadingMore(false);
      });

  const fetchArticles = (newOffset: number = 0, append: boolean = false) => {
    if (append) {
      setLoadingMore(true);
    } else {
      setLoading(true);
    }
    return requestArticles(newOffset, append);
  };

  useEffect(() => {
    if (!initialArticles || initialArticles.length === 0) {
      requestArticles();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- mount-only initial load; requestArticles is recreated every render and the server-provided articles are not refetched
  }, []);

  const handleLoadMore = () => {
    fetchArticles(offset + initialLimit, true);
  };

  const handleRefresh = () => {
    setOffset(0);
    fetchArticles(0);
  };

  const formatDate = (dateString: string | null) => {
    if (!dateString) return "Unknown date";
    const date = new Date(dateString);
    // The server's HTML and the render that hydrates it: Toronto's day in a
    // fixed locale, which reads the same on the UTC server and in every
    // browser. The relative text below depends on the clock and the reader's
    // zone, and the home page's HTML is up to 15 minutes old (ISR): an hour
    // boundary crossed in between failed the hydration (React #418,
    // 2026-12-01). It replaces this once hydrated.
    if (!hydrated) {
      return date.toLocaleDateString("en-US", {
        month: "short",
        day: "numeric",
        timeZone: "America/Toronto",
      });
    }
    const now = new Date();
    const diffMs = now.getTime() - date.getTime();
    const diffHours = Math.floor(diffMs / (1000 * 60 * 60));
    const diffDays = Math.floor(diffHours / 24);

    if (diffHours < 1) {
      return "Just now";
    } else if (diffHours < 24) {
      return `${diffHours}h ago`;
    } else if (diffDays === 1) {
      return "Yesterday";
    } else if (diffDays < 7) {
      return `${diffDays}d ago`;
    } else {
      return date.toLocaleDateString("en-US", {
        month: "short",
        day: "numeric",
      });
    }
  };

  if (loading && articles.length === 0) {
    return (
      <div className="flex items-center justify-center py-12">
        <Loader2 className="w-8 h-8 text-gold-400 animate-spin" />
        <span className="ml-3 text-slate-400">Loading news articles...</span>
      </div>
    );
  }

  if (error && articles.length === 0) {
    return (
      <div className="text-center py-12">
        <Newspaper className="w-12 h-12 text-slate-500 mx-auto mb-4" />
        <p className="text-slate-400 mb-4">{error}</p>
        <button
          onClick={handleRefresh}
          className="inline-flex items-center gap-2 px-4 py-2.5 min-h-11 bg-gold-400/10 text-gold-400 rounded-lg hover:bg-gold-400/20 transition-colors"
        >
          <RefreshCw className="w-4 h-4" />
          Try Again
        </button>
      </div>
    );
  }

  if (articles.length === 0) {
    return (
      <div className="text-center py-12">
        <Newspaper className="w-12 h-12 text-slate-500 mx-auto mb-4" />
        <p className="text-slate-400">
          No news articles available at the moment.
        </p>
        <p className="text-sm text-slate-500 mt-2">
          Check back later for the latest mining industry news.
        </p>
      </div>
    );
  }

  return (
    <div ref={containerRef} className="space-y-4">
      {/* Header with refresh button */}
      <div className="flex items-center justify-between mb-2">
        <div className="flex items-center gap-2">
          <span className="text-sm text-slate-400">
            {total} articles from the last 7 days
          </span>
        </div>
        <button
          onClick={handleRefresh}
          disabled={loading}
          className="inline-flex items-center gap-1 px-3 py-2.5 min-h-11 text-sm text-slate-400 hover:text-gold-400 transition-colors disabled:opacity-50"
        >
          <RefreshCw className={`w-4 h-4 ${loading ? "animate-spin" : ""}`} />
          Refresh
        </button>
      </div>

      {/* Articles list. Each headline used to sit in its own bordered,
          filled panel; five of them ran to 1,055px on a phone. Rows on a
          hairline divider carry the same information in about half of it. */}
      <div>
        {articles.map((article) => (
          <a
            key={article.id}
            href={article.url}
            target="_blank"
            rel="noopener noreferrer"
            className="group block border-b border-slate-800 py-4 last:border-b-0"
          >
            <div className="flex items-start justify-between gap-4">
              <div className="flex-1 min-w-0">
                {/* Title */}
                <h4 className="font-medium text-slate-100 group-hover:text-gold-400 transition-colors line-clamp-2">
                  {article.title}
                </h4>

                {/* Meta info */}
                <div className="flex items-center gap-3 mt-2 text-sm text-slate-400">
                  {article.published_at && (
                    <>
                      <span className="inline-flex items-center gap-1">
                        <Calendar className="w-3.5 h-3.5" />
                        {formatDate(article.published_at)}
                      </span>
                      <span className="text-slate-600">|</span>
                    </>
                  )}
                  <span className="truncate">{article.source_name}</span>
                </div>

                {/* Summary if available */}
                {article.summary && (
                  <p className="mt-1 text-sm text-slate-400 line-clamp-2">
                    {article.summary}
                  </p>
                )}
              </div>

              {/* External link indicator */}
              <ExternalLink className="w-4 h-4 text-slate-500 group-hover:text-gold-400 flex-shrink-0 transition-colors" />
            </div>
          </a>
        ))}

        {/* Load More Button */}
        {showLoadMore && hasMore && (
          <div className="pt-6 text-center">
            <button
              onClick={handleLoadMore}
              disabled={loadingMore}
              className="inline-flex items-center gap-2 px-6 py-3 bg-slate-800 border border-slate-700 rounded-lg text-slate-300 hover:bg-slate-700 hover:border-gold-400/30 transition-all disabled:opacity-50"
            >
              {loadingMore ? (
                <>
                  <Loader2 className="w-4 h-4 animate-spin" />
                  Loading...
                </>
              ) : (
                <>
                  <ChevronDown className="w-4 h-4" />
                  Load More Articles
                </>
              )}
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
