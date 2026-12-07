"""A company logo drawn as an inline <svg> (2026-12-07).

`company_scraper.pick_logo` reads an <img>; a site whose header draws its
logo as an inline svg has no image file to point `Company.logo_url` at, and
nine companies had initials on their profile for that reason until the
backfill of 2026-12-06 (c:/tmp/decisions/backlog_run4_2026_12_06/run7_logos.py).
This is that backfill as an onboarding step: the site is loaded in Chromium,
the first svg in the header that is a logo's size is photographed where it
stands (everything else on the page hidden and every background removed, so
its masks, <use> references and CSS fills still work), a mostly-white logo
is set on slate (every surface draws logos on a white chip), and the PNG is
stored as media/logos/c<id>.png and named in logo_url.
"""
import io
import logging
import os
from typing import Optional, Tuple

logger = logging.getLogger(__name__)

SLATE = (15, 23, 42)
UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) '
      'Chrome/131.0.0.0 Safari/537.36')
SELECTORS = ['header a[href="/"] svg', 'header a[href$="/"] svg', '[class*="logo"] svg', '[id*="logo"] svg',
             '[class*="brand"] svg', 'header svg', 'nav svg']
# A logo's size on a 1440px page: wider than an icon, not a hero drawing.
MIN_W, MAX_W, MIN_H, MAX_H = 50, 700, 18, 260
ALONE_CSS = """
  html, body, body * { background: none !important; background-image: none !important; box-shadow: none !important;
                       border-color: transparent !important; text-shadow: none !important; }
  body * { visibility: hidden !important; }
  [data-logo-target], [data-logo-target] * { visibility: visible !important; }
"""


def logo_sized(box: Optional[dict]) -> bool:
    return bool(box) and MIN_W <= box['width'] <= MAX_W and MIN_H <= box['height'] <= MAX_H


def on_dark_if_white(png: bytes, pad: int = 12) -> bytes:
    """A mostly-white logo (over half its drawn pixels light) on slate; any
    other returned as it is."""
    from PIL import Image
    im = Image.open(io.BytesIO(png)).convert('RGBA')
    solid = [p for p in im.getdata() if p[3] > 40]
    if not solid:
        return png
    white = sum(1 for r, g, b, _a in solid if 0.299 * r + 0.587 * g + 0.114 * b > 215) / len(solid)
    if white <= 0.5:
        return png
    bg = Image.new('RGBA', (im.width + 2 * pad, im.height + 2 * pad), SLATE + (255,))
    bg.alpha_composite(im, (pad, pad))
    buf = io.BytesIO()
    bg.save(buf, 'PNG')
    return buf.getvalue()


async def _render(url: str) -> Tuple[Optional[str], Optional[bytes]]:
    from playwright.async_api import async_playwright
    async with async_playwright() as pw:
        browser = await pw.chromium.launch()
        try:
            ctx = await browser.new_context(viewport={'width': 1440, 'height': 900}, device_scale_factor=2,
                                            user_agent=UA)
            page = await ctx.new_page()
            await page.goto(url, wait_until='load', timeout=45000)
            await page.wait_for_timeout(3500)
            for selector in SELECTORS:
                for el in await page.query_selector_all(selector):
                    if logo_sized(await el.bounding_box()) and await el.is_visible():
                        await el.evaluate("e => e.setAttribute('data-logo-target', '1')")
                        await page.add_style_tag(content=ALONE_CSS)
                        await page.wait_for_timeout(300)
                        return selector, await el.screenshot(omit_background=True, type='png')
            return None, None
        finally:
            await browser.close()


def render_header_svg(url: str) -> Tuple[Optional[str], Optional[bytes]]:
    """(selector, PNG) of the page's inline-svg logo, or (None, None)."""
    import asyncio
    return asyncio.run(_render(url))


def store_logo(company, png: bytes) -> str:
    """Write media/logos/c<id>.png and name it in logo_url. Returns the URL."""
    from django.conf import settings
    from core.models import Company
    folder = os.path.join(settings.MEDIA_ROOT, 'logos')
    os.makedirs(folder, exist_ok=True)
    name = f'c{company.id}.png'
    with open(os.path.join(folder, name), 'wb') as fh:
        fh.write(png)
    url = f"{settings.SITE_URL.rstrip('/')}/media/logos/{name}"
    Company.objects.filter(id=company.id).update(logo_url=url)
    company.logo_url = url
    return url


def fill_missing_logo(company) -> str:
    """The onboarding step's work: nothing when a logo is on file or the
    company has no website; else render, store and say what was done."""
    if company.logo_url:
        return 'skipped: a logo is on file'
    if not company.website:
        return 'skipped: no website'
    selector, png = render_header_svg(company.website)
    if not png:
        return 'skipped: no inline svg logo in the header'
    url = store_logo(company, on_dark_if_white(png))
    logger.info('[LOGO] company %s: rendered from %r, %s', company.id, selector, url)
    return f'rendered from {selector}: {url}'
