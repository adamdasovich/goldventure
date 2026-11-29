"""
API Utilities Module
Shared utility functions for external API integrations (Stripe, etc.)
"""

import re

import stripe
from django.conf import settings


def get_stripe_api_key():
    """
    Get the Stripe API key and configure the stripe module.

    Returns:
        str or None: The Stripe API key if configured, None otherwise.
    """
    key = getattr(settings, 'STRIPE_SECRET_KEY', None)
    if key:
        stripe.api_key = key
    return key


def is_stripe_configured():
    """
    Check if Stripe is properly configured with a valid API key.

    Returns:
        bool: True if Stripe is configured with a test or live key.
    """
    key = get_stripe_api_key()
    return key and (key.startswith('sk_test_') or key.startswith('sk_live_'))


def stripe_subscription_period(sub):
    """Return (current_period_start, current_period_end) as unix timestamps.

    Stripe's 2025 "Basil"/"dahlia" API moved these fields off the Subscription
    object and onto its subscription item(s). The pinned library version
    (2023-10-16) still returns them at the top level on ``retrieve`` calls, but
    webhook payloads render at the account's API version. Read whichever shape
    is present so handlers work across versions.
    """
    start = sub.get('current_period_start')
    end = sub.get('current_period_end')
    if start is None or end is None:
        items = (sub.get('items') or {}).get('data') or []
        if items:
            start = start if start is not None else items[0].get('current_period_start')
            end = end if end is not None else items[0].get('current_period_end')
    return start, end


def stripe_invoice_subscription_id(inv):
    """Return the subscription id for an invoice across Stripe API versions.

    Older API: ``invoice.subscription``. Basil/dahlia moved it to
    ``invoice.parent.subscription_details.subscription`` (with the line item's
    ``subscription_item_details`` as a further fallback).
    """
    sid = inv.get('subscription')
    if sid:
        return sid
    parent = inv.get('parent') or {}
    sd = parent.get('subscription_details') or {}
    if sd.get('subscription'):
        return sd['subscription']
    lines = (inv.get('lines') or {}).get('data') or []
    if lines:
        lp = lines[0].get('parent') or {}
        sid = (lp.get('subscription_item_details') or {}).get('subscription')
    return sid


# Query-param name tokens that identify article content (PHP sites use
# ?content_id=123, ?id=456, ?news_id=789). Keys are split on non-alphanumerics
# and matched as whole tokens, so tracking params (fbclid, gclid) never match.
# Defined here rather than in website_crawler (which imports this module) so
# the slug and the URL normaliser agree on what an id param is.
ID_PARAM_WORDS = {
    'id', 'article', 'news', 'post', 'content', 'release',
    'articleid', 'newsid', 'postid', 'contentid', 'releaseid',
    # QuoteMedia's story pages: /news-release?qmodStoryID=<newsid> (2026-11-29)
    'qmodstoryid', 'storyid',
}

# A last path segment that is a server script, not an article name:
# article.aspx?id=1 and article.aspx?id=2 are two releases.
_SCRIPT_SUFFIXES = ('.php', '.aspx', '.asp', '.jsp')


def _id_params(url: str) -> list:
    """The id-like query params of `url`, sorted, as 'key=value' strings."""
    if '?' not in url:
        return []
    found = []
    for param in url.split('?', 1)[1].split('&'):
        if '=' not in param:
            continue
        key, value = param.split('=', 1)
        if key.lower().startswith('utm_'):
            continue   # utm_content is a mail campaign's tag, not the release's id
        if any(part in ID_PARAM_WORDS for part in re.split(r'[^a-z0-9]+', key.lower())):
            found.append(f"{key.lower()}={value}")
    return sorted(found)


def is_script_slug(slug: str) -> bool:
    """True when `slug` is a bare script name (article.aspx, index.php) with no
    id param attached: it names the page template, not the release, so slug
    dedup must skip it or a whole site collapses to one row. (2026-10-24)"""
    return bool(slug) and '?' not in slug and slug.lower().endswith(_SCRIPT_SUFFIXES)


def extract_url_slug(url: str) -> str:
    """
    Extract the meaningful slug from a news URL.

    Handles various URL patterns:
      /news/20260112-max-resource-enters... -> 20260112-max-resource-enters...
      /news/2026/20260112-max-resource... -> 20260112-max-resource...
      /press-releases/2026/01/some-news -> some-news
      /news/article.aspx?id=17&utm=x -> article.aspx?id=17

    Query params are dropped, except the id-like ones (ID_PARAM_WORDS): when
    an address carries one, the id IS the slug. On 2026-10-24 the audit
    found script-named pages (article.aspx?id=) collapsing to one release;
    on 2026-11-25 Fireweed's rebuilt site (/news-release?id=122531, 32
    releases under one path) kept only its newest, the rest dropped as
    copies of the slug "news-release", and nothing was stored for ten weeks.

    Args:
        url: The URL to extract slug from

    Returns:
        Lowercase slug string
    """
    clean_url = url.split('?')[0].rstrip('/')
    parts = clean_url.split('/')
    slug = parts[-1] if parts else ''
    # If slug looks like a year (e.g., '2026'), try the second-to-last
    if slug.isdigit() and len(slug) == 4 and len(parts) > 1:
        slug = parts[-2]
    slug = slug.lower()
    ids = _id_params(url)
    if ids:
        slug = f"{slug}?{'&'.join(ids)}"
    return slug
