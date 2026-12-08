"""Bing Webmaster Tools numbers for this site, read-only (core/bing_webmaster.py).

    python manage.py bing_webmaster                       # every section, 28 days
    python manage.py bing_webmaster --days 90 --top 40
    python manage.py bing_webmaster --section queries,pages
    python manage.py bing_webmaster --json /tmp/bing.json # also write what was read

Sections: traffic (daily clicks and impressions), queries, pages (both
weekly data, summed over the window), crawl (daily crawl counts), issues
(addresses with a crawl issue), links (pages with incoming links), feeds
(the sitemaps Bing holds). Needs BING_WEBMASTER_API_KEY in .env. Nothing is
written to Bing or to the database.
"""
import json

from django.core.management.base import BaseCommand, CommandError

from core import bing_webmaster as bing

SECTIONS = ("traffic", "queries", "pages", "crawl", "issues", "links", "feeds")


class Command(BaseCommand):
    help = "Read this site's Bing Webmaster Tools numbers (read-only)."

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=28)
        parser.add_argument("--top", type=int, default=25)
        parser.add_argument("--section", default=",".join(SECTIONS),
                            help="comma-separated: " + ", ".join(SECTIONS))
        parser.add_argument("--json", dest="json_path", help="write what was read to this file")

    def handle(self, *args, **opts):
        wanted = [s.strip() for s in opts["section"].split(",") if s.strip()]
        unknown = [s for s in wanted if s not in SECTIONS]
        if unknown:
            raise CommandError(f"unknown section(s): {', '.join(unknown)}")
        days, top = opts["days"], opts["top"]
        self.stdout.write(f"Bing Webmaster Tools, {bing.site_url()}, {days} days")
        out, failed = {}, []
        for section in wanted:
            try:
                out[section] = getattr(self, f"_{section}")(days, top)
            except bing.BingApiError as exc:
                failed.append(section)
                self.stdout.write(self.style.ERROR(f"\n[{section}] {exc}"))
        if opts["json_path"]:
            with open(opts["json_path"], "w", encoding="utf-8") as f:
                json.dump(out, f, indent=1, default=str)
            self.stdout.write(f"\nwrote {opts['json_path']}")
        if failed and len(failed) == len(wanted):
            raise CommandError("every section failed")

    def _head(self, title):
        self.stdout.write(f"\n== {title}")

    def _traffic(self, days, top):
        rows = bing.traffic(days)
        clicks = sum(r["clicks"] for r in rows)
        imps = sum(r["impressions"] for r in rows)
        self._head(f"Traffic: {clicks:,} clicks, {imps:,} impressions over {len(rows)} days"
                   + (f", CTR {clicks / imps:.2%}" if imps else ""))
        weeks = {}
        for r in rows:
            wk = r["date"].isocalendar()[:2]
            w = weeks.setdefault(wk, {"from": r["date"], "clicks": 0, "impressions": 0})
            w["clicks"] += r["clicks"]
            w["impressions"] += r["impressions"]
        for w in weeks.values():
            self.stdout.write(f"  week of {w['from']}: {w['clicks']:>5,} clicks  {w['impressions']:>7,} impressions")
        return rows

    def _ranked(self, rows, title, top):
        self._head(f"{title}: {len(rows)} in the window, top {min(top, len(rows))} by clicks")
        for r in rows[:top]:
            pos = f"{r['position']:.1f}" if r["position"] is not None else "-"
            self.stdout.write(f"  {r['clicks']:>4} cl  {r['impressions']:>6} imp  {r['ctr']:6.1%}  pos {pos:>5}  {r['key']}")
        return rows

    def _queries(self, days, top):
        return self._ranked(bing.queries(days), "Queries", top)

    def _pages(self, days, top):
        return self._ranked(bing.pages(days), "Pages", top)

    def _crawl(self, days, top):
        rows = bing.crawl(days)
        self._head(f"Crawl: {len(rows)} days")
        for r in rows[-14:]:
            self.stdout.write(
                f"  {r['date']}: crawled {r['CrawledPages']}, in index {r['InIndex']}, errors {r['CrawlErrors']}, "
                f"4xx {r['Code4xx']}, 5xx {r['Code5xx']}, 301 {r['Code301']}, robots {r['BlockedByRobotsTxt']}")
        return rows

    def _issues(self, days, top):
        rows = bing.crawl_issues()
        self._head(f"Crawl issues: {len(rows)} addresses")
        for r in rows[:top]:
            self.stdout.write(f"  HTTP {r['http_code']}  issues {r['issues']}  in-links {r['in_links']}  {r['url']}")
        return rows

    def _links(self, days, top):
        rows = bing.link_counts()
        self._head(f"Incoming links: {len(rows)} pages, {sum(r['count'] for r in rows):,} links")
        for r in rows[:top]:
            self.stdout.write(f"  {r['count']:>5}  {r['url']}")
        return rows

    def _feeds(self, days, top):
        rows = bing.feeds()
        self._head(f"Sitemaps Bing holds: {len(rows)}")
        for r in rows:
            self.stdout.write(f"  {r['url']}  {r['type']}  {r['status']}  {r['urls']} URLs  "
                              f"submitted {r['submitted']}  last crawled {r['last_crawled']}")
        return rows
