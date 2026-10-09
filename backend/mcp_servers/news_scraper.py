"""
News Article Scraper for Mining Industry News Sources
Uses Crawl4AI to scrape articles from configured news sources like The Northern Miner, Mining.com, etc.
"""

import asyncio
import logging
import re
import sys
from urllib.parse import urljoin, urlparse
from datetime import datetime, timedelta
from typing import List, Dict, Optional
from crawl4ai import AsyncWebCrawler, BrowserConfig, CrawlerRunConfig
from bs4 import BeautifulSoup

# SECURITY: Import URL validation for SSRF prevention
from core.security_utils import is_safe_url

logger = logging.getLogger(__name__)


_TRAILING_DATE = re.compile(
    r'\s*(?:January|February|March|April|May|June|July|August|September|'
    r'October|November|December)\s+\d{1,2},\s*\d{4}$'
)


def _looks_like_tag_list(text):
    """
    True when a "summary" is actually the article's category list.

    The card scrapers fall back to the first <p> in an article card, and on
    several sources that paragraph is the category links plus the card's
    date, all run together: "Financing,News,PoliticsApril 24, 2026". The
    date's own comma-space is why a naive prose test misses these — so the
    trailing date is stripped first, and having had one is itself strong
    evidence of card furniture (the date belongs in published_at, which is
    stored separately). A real excerpt is prose: spaces after its commas,
    sentence length, no glued date.
    """
    text = (text or '').strip()
    if not text or len(text) > 150:
        return False
    stripped = _TRAILING_DATE.sub('', text).strip().rstrip(',')
    had_date = stripped != text.rstrip(',')
    if not stripped:
        return bool(had_date)
    if ', ' in stripped:
        return False
    parts = [p.strip() for p in stripped.split(',')]
    if len(parts) < (1 if had_date else 2):
        return False
    # Category labels are Title-Cased ("Regulatory Issues", "Editors' Picks");
    # prose that happens to end in a date is not ("The mine closed in").
    def _label(part):
        return (part and len(part) <= 30 and not part.endswith('.')
                and all(w[0].isupper() or not w[0].isalpha()
                        for w in part.split()))
    return all(_label(p) for p in parts)


def _tags_from_list(text):
    """'Latest Videos,News,VideoSeptember 28, 2026' -> ['Latest Videos',
    'News', 'Video']. Splitting before the card's date was stripped stored
    tags like 'VideoSeptember 28', and '2026' on 1,297 rows."""
    stripped = _TRAILING_DATE.sub('', (text or '').strip()).strip().rstrip(',')
    return [t.strip() for t in stripped.split(',') if t.strip()]


# The Northern Miner's paid content and podcasts, as they appear in its feed.
# Of 2,097 stored articles on 2026-09-28 this rule matches 168 (sponsored
# titles, podcasts, and TNM's 'JV' - Joint Venture, its paid-content label -
# items), with no match on a title lacking 'sponsor', 'podcast' or 'JV'. Every
# one showed on the homepage as news because is_visible was never written.
# Editorial videos ('Roundup Video: ...') stay.
_PROMO_TAGS = frozenset({'promoted content', 'joint venture article'})
_JV_HEADS = ('jv', 'jv video', 'jv q&a', 'jv article')


def is_promotional(title, url='', tags=None):
    """True for a sponsored/'JV' item or a podcast episode: stored hidden."""
    title = (title or '').strip()
    low = title.lower()
    if low.startswith('sponsored'):
        return True
    if any((t or '').strip().lower() in _PROMO_TAGS for t in (tags or [])):
        return True
    if '/promoted-content/' in urlparse(url or '').path.lower():
        return True
    if ':' in title[:60]:
        head = ' '.join(low.split(':', 1)[0].split())
        words = set(re.findall(r'[a-z]+', head))
        if 'sponsored' in words or 'podcast' in words:
            return True
        # 'JV:', 'PDAC JV Video:', 'London Symposium JV Video:'. Anchored on
        # the end of the head so a news title such as 'Nevada Gold Mines JV:'
        # is not caught.
        if head in _JV_HEADS or any(head.endswith(' ' + h) for h in _JV_HEADS[1:]):
            return True
    return False


# NewsArticle.url and .image_url are URLFields at Django's default 200
# characters. One longer URL raised DataError inside the save loop, which
# failed the whole job and its three retries: 583 FailedTaskLog rows since
# 2026-02-06, and every article after the bad one in a run was never stored.
URL_MAX_LENGTH = 200


def _fit_url(url):
    """The URL without query/fragment when that is what makes it too long;
    None when it still does not fit."""
    url = (url or '').strip()
    if len(url) <= URL_MAX_LENGTH:
        return url
    parsed = urlparse(url)
    bare = parsed._replace(query='', fragment='').geturl()
    return bare if len(bare) <= URL_MAX_LENGTH else None


# Industry-news sources the scheduled job skips, by hostname (the host or any
# subdomain of it), whatever their NewsSource row says. Mining.com's
# CloudFront answers the production server's IP with HTTP 403 "Request
# blocked" (checked 2026-09-28): its last stored article is from 2026-03-21,
# and every run since spent a browser on five refused pages. Switched off
# rather than proxied (b86). Its NewsSource row stays as it is, so its 483
# stored articles keep their source; delete an entry here to switch it back
# on. Every other source is unaffected.
DISABLED_SOURCE_HOSTS = frozenset({'mining.com'})


def source_switched_off(url):
    """Whether the scheduled job skips this source (DISABLED_SOURCE_HOSTS)."""
    host = (urlparse(url or '').hostname or '').lower()
    return any(host == h or host.endswith('.' + h) for h in DISABLED_SOURCE_HOSTS)


# Fix Windows console encoding for Unicode characters
if sys.platform == 'win32':
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')


class MiningNewsScraper:
    """
    Scraper for mining industry news websites.
    Extracts article titles, URLs, publication dates, and summaries.
    """

    # Site-specific configurations
    SITE_CONFIGS = {
        'northernminer.com': {
            'article_selectors': ['article', '.post', '.news-item', '.article-card'],
            'title_selectors': ['h2 a', 'h3 a', '.entry-title a', '.post-title a'],
            'date_selectors': ['.date', '.post-date', 'time', '.entry-date', '.published', '.byline', '.meta', 'span.date'],
            'summary_selectors': ['.excerpt', '.summary', '.entry-excerpt', 'p'],
            # Selectors to find date on the article detail page
            'detail_date_selectors': ['time', '.date', '.published', '.entry-date', '.post-date', '.byline time', 'meta[property="article:published_time"]', '.article-date', '.post-meta time'],
        },
        'mining.com': {
            'article_selectors': ['article', '.post', '.news-item', '.story'],
            'title_selectors': ['h2 a', 'h3 a', '.entry-title a', '.story-title a'],
            'date_selectors': ['.date', '.post-date', 'time', '.entry-date', '.byline', '.meta'],
            'summary_selectors': ['.excerpt', '.summary', '.teaser', 'p'],
            'detail_date_selectors': ['time', '.date', '.published', 'meta[property="article:published_time"]', '.post-date'],
        },
        'default': {
            'article_selectors': ['article', '.post', '.news-item', '.article', '.story', '.entry'],
            'title_selectors': ['h2 a', 'h3 a', 'h4 a', '.title a', '.entry-title a'],
            'date_selectors': ['.date', 'time', '.published', '.post-date', '.entry-date', '.byline', '.meta'],
            'summary_selectors': ['.excerpt', '.summary', '.description', 'p'],
            'detail_date_selectors': ['time', '.date', '.published', 'meta[property="article:published_time"]', '.entry-date', '.post-date', '.article-date'],
        }
    }

    def __init__(self):
        self.articles = []
        self.crawler = None  # Will be set during scraping

    def _get_site_config(self, url: str) -> Dict:
        """Get site-specific configuration or default"""
        domain = urlparse(url).netloc.lower()
        for key in self.SITE_CONFIGS:
            if key in domain:
                return self.SITE_CONFIGS[key]
        return self.SITE_CONFIGS['default']

    async def scrape_source(
        self,
        source_url: str,
        source_name: str,
        custom_selector: str = None,
        max_articles: int = 50
    ) -> List[Dict]:
        """
        Scrape articles from a single news source.

        Args:
            source_url: Base URL of the news source
            source_name: Display name of the source
            custom_selector: Custom CSS selector for articles (optional)
            max_articles: Maximum number of articles to scrape

        Returns:
            List of article dictionaries
        """
        # SECURITY: Validate source URL to prevent SSRF attacks
        is_safe, reason = is_safe_url(source_url, resolve_dns=True)
        if not is_safe:
            logger.warning(f"[{source_name}] Blocked unsafe URL: {reason}")
            return []

        self.articles = []
        config = self._get_site_config(source_url)

        browser_config = BrowserConfig(
            headless=True,
            verbose=False
        )

        crawler_config = CrawlerRunConfig(
            cache_mode="bypass",
        )

        async with AsyncWebCrawler(config=browser_config) as crawler:
            self.crawler = crawler
            self.crawler_config = crawler_config

            # Try common news listing pages
            pages_to_try = [
                source_url,
                urljoin(source_url, '/news'),
                urljoin(source_url, '/latest'),
                urljoin(source_url, '/articles'),
                urljoin(source_url, '/category/news'),
            ]

            # Mining.com's CloudFront answers this server with HTTP 403
            # ("Request blocked", checked 2026-09-28); its last stored article
            # is from 2026-03-21. The source was still stamped 'success, 0
            # articles' every run, so nothing said the feed had died.
            refused_status = None

            for page_url in pages_to_try:
                try:
                    result = await crawler.arun(url=page_url, config=crawler_config)
                    status_code = getattr(result, 'status_code', None)
                    if status_code in (401, 403, 429):
                        refused_status = status_code
                        continue
                    if not result.success:
                        continue

                    soup = BeautifulSoup(result.html, 'html.parser')

                    # Use custom selector if provided, otherwise try configured selectors
                    if custom_selector:
                        article_containers = soup.select(custom_selector)
                    else:
                        article_containers = []
                        for selector in config['article_selectors']:
                            article_containers.extend(soup.select(selector))

                    logger.info(f"[{source_name}] Found {len(article_containers)} potential articles on {page_url}")

                    for container in article_containers[:max_articles]:
                        article = self._extract_article(container, page_url, source_name, config)
                        if article and article.get('title') and article.get('url'):
                            # Avoid duplicates
                            if not any(a['url'] == article['url'] for a in self.articles):
                                self.articles.append(article)
                                try:
                                    logger.debug(f"  [+] {article['title'][:60]}...")
                                except UnicodeEncodeError:
                                    logger.debug(f"  [+] Found article")

                    # If we found articles, don't try other pages
                    if self.articles:
                        break

                except Exception as e:
                    logger.info(f"[{source_name}] Error scraping {page_url}: {str(e)}")
                    continue

            if not self.articles and refused_status:
                # Raised so scrape_all_sources records the error and the
                # source is stamped 'failed' rather than 'success'.
                raise RuntimeError(
                    f"HTTP {refused_status} from {source_url}: the site is refusing this server"
                )

            # Second pass: fetch dates from article detail pages for articles missing dates
            articles_missing_dates = [a for a in self.articles if not a.get('published_at')]
            if articles_missing_dates:
                logger.info(f"[{source_name}] Fetching dates from {len(articles_missing_dates)} article pages...")
                for article in articles_missing_dates:
                    try:
                        date_str = await self._fetch_article_date(article['url'], config)
                        if date_str:
                            article['published_at'] = date_str
                            logger.info(f"  [DATE] {article['title'][:40]}... -> {date_str}")
                    except Exception as e:
                        logger.warning(f"  [WARN] Could not fetch date for {article['url']}: {str(e)}")

        return self.articles

    async def _fetch_article_date(self, article_url: str, config: Dict) -> Optional[str]:
        """Fetch the publication date from an article's detail page"""
        if not self.crawler:
            return None

        # SECURITY: Validate article URL to prevent SSRF attacks
        is_safe, reason = is_safe_url(article_url, resolve_dns=True)
        if not is_safe:
            logger.warning(f"Blocked unsafe article URL: {reason}")
            return None

        try:
            result = await self.crawler.arun(url=article_url, config=self.crawler_config)
            if not result.success:
                return None

            soup = BeautifulSoup(result.html, 'html.parser')

            # Try detail page date selectors
            detail_selectors = config.get('detail_date_selectors', config['date_selectors'])

            for selector in detail_selectors:
                # Handle meta tag selectors specially
                if selector.startswith('meta['):
                    meta_elem = soup.select_one(selector)
                    if meta_elem and meta_elem.get('content'):
                        date_str = self._parse_date(meta_elem['content'])
                        if date_str:
                            return date_str
                else:
                    date_elem = soup.select_one(selector)
                    if date_elem:
                        # Check for datetime attribute first
                        if date_elem.has_attr('datetime'):
                            date_str = self._parse_date(date_elem['datetime'])
                            if date_str:
                                return date_str
                        # Then check text content
                        text = date_elem.get_text(strip=True)
                        if text:
                            date_str = self._parse_date(text)
                            if date_str:
                                return date_str

            # Try to find any date in the page content as fallback
            # Look for common date patterns in the article body
            article_body = soup.select_one('article') or soup.select_one('.entry-content') or soup.select_one('.post-content') or soup.select_one('main')
            if article_body:
                text = article_body.get_text()
                # Try to find dates like "December 15, 2025" or "Dec 15, 2025"
                date_str = self._parse_date(text[:1000])  # Only check first 1000 chars
                if date_str:
                    return date_str

        except Exception as e:
            logger.debug(f"    [DEBUG] Error fetching article date: {str(e)}")

        return None

    def _extract_article(
        self,
        container,
        base_url: str,
        source_name: str,
        config: Dict
    ) -> Optional[Dict]:
        """Extract article data from a container element"""

        article = {
            'source_name': source_name,
        }

        # Extract title and URL
        title_elem = None
        for selector in config['title_selectors']:
            title_elem = container.select_one(selector)
            if title_elem:
                break

        # If no title found with selectors, try finding any link with substantial text
        if not title_elem:
            links = container.find_all('a', href=True)
            for link in links:
                link_text = link.get_text(strip=True)
                if len(link_text) > 20:
                    title_elem = link
                    break

        if title_elem:
            article['title'] = title_elem.get_text(strip=True)
            href = title_elem.get('href', '')
            if href:
                article['url'] = urljoin(base_url, href)
        else:
            return None

        # Filter out unwanted article types
        title_lower = article['title'].lower()
        unwanted_prefixes = [
            'the northern miner',
            'opinion:',
            'site visit:',
            'watch latest videos on mining.com',
            'jv video:',
            'jv article:',
        ]
        if any(title_lower.startswith(prefix) for prefix in unwanted_prefixes):
            return None

        # Extract publication date
        date_str = None
        for selector in config['date_selectors']:
            date_elem = container.select_one(selector)
            if date_elem:
                # Check for datetime attribute first
                if date_elem.has_attr('datetime'):
                    date_str = date_elem['datetime']
                else:
                    date_str = date_elem.get_text(strip=True)
                break

        if date_str:
            article['published_at'] = self._parse_date(date_str)
        else:
            article['published_at'] = None

        # Extract summary/excerpt
        summary_text = ''
        for selector in config['summary_selectors']:
            summary_elem = container.select_one(selector)
            if summary_elem:
                summary_text = summary_elem.get_text(strip=True)
                # Make sure it's not just the title repeated
                if summary_text and summary_text != article.get('title', ''):
                    article['summary'] = summary_text[:500]  # Limit length
                    break

        if 'summary' not in article:
            article['summary'] = ''

        # If no date found yet, try to extract from summary text or container text
        if not article.get('published_at'):
            # First try the summary text
            if summary_text:
                parsed_date = self._parse_date(summary_text)
                if parsed_date:
                    article['published_at'] = parsed_date
                    # Remove the date from summary if it's at the start
                    article['summary'] = self._clean_date_from_summary(summary_text)

            # If still no date, try the entire container text
            if not article.get('published_at'):
                container_text = container.get_text(strip=True)
                parsed_date = self._parse_date(container_text)
                if parsed_date:
                    article['published_at'] = parsed_date

        # Extract image URL if available
        img_elem = container.find('img')
        if img_elem and img_elem.get('src'):
            article['image_url'] = urljoin(base_url, img_elem['src'])
        else:
            article['image_url'] = ''

        return article

    def _clean_date_from_summary(self, summary: str) -> str:
        """Remove date patterns from the beginning of summary text"""
        if not summary:
            return ''

        # Pattern for "Month Day, Year" at start
        cleaned = re.sub(
            r'^(January|February|March|April|May|June|July|August|September|October|November|December|'
            r'Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[.\s]+\d{1,2}[,\s]+\d{4}\s*',
            '',
            summary,
            flags=re.IGNORECASE
        )

        # Pattern for "Day Month Year" at start
        cleaned = re.sub(
            r'^\d{1,2}[.\s]+(January|February|March|April|May|June|July|August|September|October|November|December|'
            r'Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[.\s]+\d{4}\s*',
            '',
            cleaned,
            flags=re.IGNORECASE
        )

        return cleaned.strip()[:500]

    def _parse_date(self, date_str: str) -> Optional[str]:
        """Parse various date formats and return ISO format"""
        if not date_str:
            return None

        # Try ISO format first
        iso_match = re.search(r'(\d{4})-(\d{2})-(\d{2})', date_str)
        if iso_match:
            return f"{iso_match.group(1)}-{iso_match.group(2)}-{iso_match.group(3)}"

        # Try "Month Day, Year" format
        month_day_year = re.search(
            r'(January|February|March|April|May|June|July|August|September|October|November|December|'
            r'Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[.\s]+(\d{1,2})[,\s]+(\d{4})',
            date_str,
            re.IGNORECASE
        )
        if month_day_year:
            month_name = month_day_year.group(1).lower()[:3]
            day = month_day_year.group(2).zfill(2)
            year = month_day_year.group(3)

            month_map = {
                'jan': '01', 'feb': '02', 'mar': '03', 'apr': '04',
                'may': '05', 'jun': '06', 'jul': '07', 'aug': '08',
                'sep': '09', 'oct': '10', 'nov': '11', 'dec': '12'
            }
            month = month_map.get(month_name, '01')
            return f"{year}-{month}-{day}"

        # Try "Day Month Year" format
        day_month_year = re.search(
            r'(\d{1,2})[.\s]+(January|February|March|April|May|June|July|August|September|October|November|December|'
            r'Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[.\s]+(\d{4})',
            date_str,
            re.IGNORECASE
        )
        if day_month_year:
            day = day_month_year.group(1).zfill(2)
            month_name = day_month_year.group(2).lower()[:3]
            year = day_month_year.group(3)

            month_map = {
                'jan': '01', 'feb': '02', 'mar': '03', 'apr': '04',
                'may': '05', 'jun': '06', 'jul': '07', 'aug': '08',
                'sep': '09', 'oct': '10', 'nov': '11', 'dec': '12'
            }
            month = month_map.get(month_name, '01')
            return f"{year}-{month}-{day}"

        # Try numeric formats MM/DD/YYYY or DD/MM/YYYY
        numeric_match = re.search(r'(\d{1,2})[/-](\d{1,2})[/-](\d{4})', date_str)
        if numeric_match:
            first = int(numeric_match.group(1))
            second = int(numeric_match.group(2))
            year = numeric_match.group(3)
            # Prefer MM/DD for US-based sites, but a first component > 12 can
            # only be DD/MM — the blind MM/DD assumption emitted impossible
            # strings like "2026-25-12" that strptime downstream rejected,
            # leaving those articles dateless
            if first > 12 and second <= 12:
                month, day = second, first
            else:
                month, day = first, second
            if not (1 <= month <= 12 and 1 <= day <= 31):
                return None
            return f"{year}-{month:02d}-{day:02d}"

        return None


async def scrape_all_sources(sources: List[Dict]) -> Dict:
    """
    Scrape all configured news sources.

    Args:
        sources: List of source dictionaries with 'name', 'url', and optional 'selector'

    Returns:
        Dictionary with results including articles and statistics
    """
    scraper = MiningNewsScraper()
    all_articles = []
    errors = []
    sources_processed = 0

    for source in sources:
        if not source.get('is_active', True):
            continue

        try:
            logger.debug(f"\n{'='*60}")
            logger.debug(f"Scraping: {source['name']} ({source['url']})")
            logger.debug(f"{'='*60}")

            articles = await scraper.scrape_source(
                source_url=source['url'],
                source_name=source['name'],
                custom_selector=source.get('scrape_selector', None)
            )

            all_articles.extend(articles)
            sources_processed += 1

            logger.info(f"[{source['name']}] Found {len(articles)} articles")

        except Exception as e:
            error_msg = f"Failed to scrape {source['name']}: {str(e)}"
            logger.error(f"[ERROR] {error_msg}")
            errors.append(error_msg)

    return {
        'articles': all_articles,
        'sources_processed': sources_processed,
        'articles_found': len(all_articles),
        'errors': errors
    }


async def run_scrape_job(job_id: int = None):
    """
    Run a complete scrape job using configured sources from the database.

    Args:
        job_id: Optional job ID to update with progress

    Returns:
        Dictionary with job results
    """
    import os
    import sys
    import django

    # Set up Django when run on its own. Never again inside a Celery child:
    # a second setup() re-runs the logging config, whose new console handler
    # binds to Celery's stderr proxy, and every later line from that child
    # reaches the log file only, not the journal (seen 2026-10-09).
    from django.apps import apps
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
    if not apps.ready:
        django.setup()

    from core.models import NewsSource, NewsArticle, NewsScrapeJob
    from django.utils import timezone
    from asgiref.sync import sync_to_async

    from django.db import close_old_connections

    # Wrap all Django ORM operations with sync_to_async
    #
    # These run on asgiref's long-lived executor thread, whose database
    # connection Celery's per-task cleanup (main thread only) never checks. A
    # connection the server had dropped raised "InterfaceError: connection
    # already closed" at the first query: 126 FailedTaskLog rows, March-July
    # 2026. The job lookup is that first query, so drop dead connections there.
    @sync_to_async
    def get_job(job_id):
        close_old_connections()
        return NewsScrapeJob.objects.get(id=job_id)

    @sync_to_async
    def create_job():
        close_old_connections()
        return NewsScrapeJob.objects.create(status='pending', is_scheduled=True)

    @sync_to_async
    def update_job_running(job):
        job.status = 'running'
        job.started_at = timezone.now()
        job.save()

    @sync_to_async
    def get_active_sources():
        # DISABLED_SOURCE_HOSTS are dropped here, so they are neither crawled
        # nor stamped by update_source_stats below.
        return [s for s in NewsSource.objects.filter(is_active=True)
                .values('id', 'name', 'url', 'scrape_selector', 'is_active')
                if not source_switched_off(s['url'])]

    @sync_to_async
    def update_job_no_sources(job):
        job.status = 'completed'
        job.completed_at = timezone.now()
        job.errors = ['No active news sources configured']
        job.save()

    @sync_to_async
    def get_source_by_name(name):
        return NewsSource.objects.filter(name=name).first()

    @sync_to_async
    def article_exists(url):
        return NewsArticle.objects.filter(url=url).exists()

    @sync_to_async
    def create_article(title, url, source, published_at, summary, image_url):
        # A category list scraped into the summary slot goes to `tags`,
        # where the model has a field for exactly that; summary stays empty
        # rather than holding "Analysis,Financing,News" as if it were prose.
        tags = []
        if summary and _looks_like_tag_list(summary):
            tags = _tags_from_list(summary)
            summary = ''
        # image_url was cut at 500 against a 200-character column. A picture
        # is optional, so one that does not fit is dropped, never truncated.
        image_url = _fit_url(image_url) or ''
        NewsArticle.objects.create(
            title=title[:500],
            url=url,
            source=source,
            published_at=published_at,
            summary=summary[:1000] if summary else '',
            image_url=image_url,
            tags=tags,
            is_visible=not is_promotional(title, url, tags),
        )

    @sync_to_async
    def update_source_stats(source_name, articles_count, status='success'):
        source = NewsSource.objects.filter(name=source_name).first()
        if source:
            source.last_scraped_at = timezone.now()
            source.last_scrape_status = status
            source.articles_found_last_scrape = articles_count
            source.save()

    @sync_to_async
    def get_all_active_source_names():
        return [name for name, url in NewsSource.objects.filter(is_active=True)
                .values_list('name', 'url') if not source_switched_off(url)]

    @sync_to_async
    def update_job_completed(job, sources_processed, articles_found, articles_new, errors):
        job.status = 'completed'
        job.completed_at = timezone.now()
        job.sources_processed = sources_processed
        job.articles_found = articles_found
        job.articles_new = articles_new
        job.errors = errors
        job.save()

    @sync_to_async
    def update_job_failed(job, error_msg):
        job.status = 'failed'
        job.completed_at = timezone.now()
        job.errors = [error_msg]
        job.save()

    # Get or create job
    if job_id:
        job = await get_job(job_id)
    else:
        job = await create_job()

    # Mark job as running
    await update_job_running(job)

    try:
        # Get active sources
        sources = await get_active_sources()

        if not sources:
            await update_job_no_sources(job)
            return {'error': 'No active news sources configured'}

        # Run the scraping
        results = await scrape_all_sources(sources)

        # Save articles to database
        articles_new = 0
        for article_data in results['articles']:
            # Find the source
            source = await get_source_by_name(article_data['source_name'])
            if not source:
                continue

            url = _fit_url(article_data['url'])
            if url is None:
                logger.warning(f"Skipping article with a URL over {URL_MAX_LENGTH} characters: "
                               f"{article_data['url'][:120]}...")
                continue

            # Check if article already exists
            if await article_exists(url):
                continue

            # Parse the published_at date
            published_at = None
            if article_data.get('published_at'):
                try:
                    published_at = datetime.strptime(article_data['published_at'], '%Y-%m-%d')
                    published_at = timezone.make_aware(published_at)
                except (ValueError, TypeError):
                    pass

            # Create the article. One bad row is logged and skipped: raising
            # here failed the job, and the retry scraped every source again
            # only to stop at the same article.
            try:
                await create_article(
                    title=article_data['title'],
                    url=url,
                    source=source,
                    published_at=published_at,
                    summary=article_data.get('summary', ''),
                    image_url=article_data.get('image_url', ''),
                )
            except Exception as e:
                msg = f"Could not store article {url[:120]}: {type(e).__name__}: {str(e)[:200]}"
                logger.warning(msg)
                results['errors'].append(msg)
                continue
            articles_new += 1

        # Update source statistics. Sources whose scrape threw are stamped
        # 'failed' — the unconditional 'success' used to show admins
        # "success, 0 articles" for a broken source.
        failed_sources = {
            err.split('Failed to scrape ', 1)[1].split(':', 1)[0]
            for err in results.get('errors', [])
            if err.startswith('Failed to scrape ')
        }
        source_names = await get_all_active_source_names()
        for source_name in source_names:
            articles_count = len([
                a for a in results['articles']
                if a['source_name'] == source_name
            ])
            status = 'failed' if source_name in failed_sources else 'success'
            await update_source_stats(source_name, articles_count, status)

        # Update job
        await update_job_completed(job, results['sources_processed'], results['articles_found'], articles_new, results['errors'])

        return {
            'job_id': job.id,
            'status': 'completed',
            'sources_processed': results['sources_processed'],
            'articles_found': results['articles_found'],
            'articles_new': articles_new,
            'errors': results['errors']
        }

    except Exception as e:
        await update_job_failed(job, str(e))
        raise


if __name__ == '__main__':
    # Test scraping
    async def test():
        test_sources = [
            {'name': 'Northern Miner', 'url': 'https://www.northernminer.com/', 'is_active': True},
            {'name': 'Mining.com', 'url': 'https://mining.com/', 'is_active': True},
        ]
        results = await scrape_all_sources(test_sources)
        logger.debug(f"\nTotal articles found: {results['articles_found']}")
        for article in results['articles'][:5]:
            logger.debug(f"  - {article['title'][:60]}...")

    asyncio.run(test())
