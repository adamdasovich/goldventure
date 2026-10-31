"""
Egress proxy for the few company sites that refuse the droplet's datacenter IP.

SiteGround-hosted sites (Golden Cariboo, Gold X2, Lafleur, Liberty Gold)
answer every request from the server with a 170-byte `sg-captcha: challenge`
202 stub keyed to the IP, and Solitario Resources' host (pair Networks) never
opens TCP 443 to it. No parser can fix an address-level refusal; a
residential / ISP proxy can. The owner approved paying for one on 2026-10-10.

One setting, one switch:

- ``settings.SCRAPER_EGRESS_PROXY_URL``: ``http://user:pass@host:port``;
  empty means none has been bought and nothing is proxied.
- ``Company.use_egress_proxy``: ticked in the Django admin for the sites
  above only.

``proxy_url_for(company)`` is the only decision point: it answers the URL when
both are set and '' otherwise, so the other ~385 companies never see a proxy.
The crawlers take the URL as an argument and get their transport's form of
it here: ``proxies=`` for requests, ``proxy=`` + ``proxy_auth=`` for aiohttp,
a ``ProxyConfig`` for crawl4ai.
"""
import logging
from typing import Optional, Tuple
from urllib.parse import unquote, urlsplit, urlunsplit

logger = logging.getLogger(__name__)


def proxy_url_for(company, what: str = 'fetch') -> str:
    """The egress proxy URL for `company`, or '' for the direct route: the
    URL only when the company's `use_egress_proxy` is ticked AND the setting
    is non-empty. Logs one INFO line per proxied fetch naming the company
    and the proxy host, never the credentials."""
    if company is None or not getattr(company, 'use_egress_proxy', False):
        return ''
    from django.conf import settings
    url = (getattr(settings, 'SCRAPER_EGRESS_PROXY_URL', '') or '').strip()
    if not url:
        return ''
    logger.info(f"[EGRESS] {getattr(company, 'name', company)}: {what} through the egress proxy "
                f"{proxy_host(url)}")
    return url


def proxy_host(url: str) -> str:
    """host:port of a proxy URL for logs; the credentials are dropped."""
    parts = urlsplit(url)
    host = parts.hostname or url.rsplit('@', 1)[-1]
    return f"{host}:{parts.port}" if parts.port else host


def requests_proxies(url: str) -> Optional[dict]:
    """`proxies=` for requests.get, or None for the direct route."""
    return {'http': url, 'https': url} if url else None


def aiohttp_proxy(url: str) -> Tuple[Optional[str], Optional[object]]:
    """(proxy, proxy_auth) for aiohttp.ClientSession: the URL without its
    credentials and a BasicAuth built from them. (None, None) for the direct
    route."""
    if not url:
        return None, None
    import aiohttp
    parts = urlsplit(url)
    auth = None
    if parts.username:
        auth = aiohttp.BasicAuth(unquote(parts.username), unquote(parts.password or ''))
    netloc = parts.hostname or ''
    if parts.port:
        netloc = f"{netloc}:{parts.port}"
    return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment)), auth


def crawl4ai_proxy_config(url: str):
    """A crawl4ai ProxyConfig (server, username, password) for the URL, or
    None. Goes on CrawlerRunConfig(proxy_config=...) when the browser is
    shared across companies (the proxy then lives on the Playwright context
    crawl4ai keys by it, BrowserManager._make_config_signature) and on
    BrowserConfig(proxy_config=...) when the crawl has a browser of its
    own."""
    if not url:
        return None
    from crawl4ai import ProxyConfig
    return ProxyConfig.from_string(url)
