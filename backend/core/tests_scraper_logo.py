"""The onboarding scraper's logo pick (mcp_servers.company_scraper.pick_logo):
a cookie-consent plugin's badge, an ad pixel or an image in a consent banner
is never the company's logo. On 2026-12-01 13 companies had one stored."""

from bs4 import BeautifulSoup
from django.test import SimpleTestCase

from mcp_servers.company_scraper import is_not_a_logo, pick_logo

BASE = "https://example-gold.com/"

GDPR_BADGE = "https://example-gold.com/wp-content/plugins/gdpr-cookie-compliance/dist/images/gdpr-logo.png"


def pick(html):
    return pick_logo(BeautifulSoup(html, "html.parser"), BASE)


class NotALogoTests(SimpleTestCase):
    def test_plugin_badges_and_pixels(self):
        for url in (
            GDPR_BADGE,
            "http://example-gold.com/wp-content/plugins/cookie-law-info/lite/frontend/images/revisit.svg",
            "https://ad.doubleclick.net/ddm/activity/src=1;type=invmedia;gdpr=0",
            "https://www.facebook.com/tr?id=1&ev=PageView",
            "https://cdn.cookielaw.org/logos/static/powered_by_logo.svg",
            "https://consent.cookiebot.com/logo.svg",
            "https://example-gold.com/pixel.gif",
            "https://example-gold.com/track/pixel/1",
            "data:image/gif;base64,R0lGODlhAQABAAAAACw=",
            "",
        ):
            self.assertTrue(is_not_a_logo(url), url)

    def test_real_logos_pass(self):
        for url in (
            "https://example-gold.com/wp-content/uploads/2024/07/example-logo-horizontal.png",
            "https://cdn.prod.website-files.com/6164f/SCGC-logo.svg",
            "https://example-gold.com/img/logo/logo-fury.png",
            "https://example-gold.com/pixelated-ridge-logo.png",
            # The words in a company's own host or folders (code review,
            # 2026-12-01): only a consent plugin's folder counts.
            "https://cookie-creek-gold.com/img/logo.png",
            "https://example-gold.com/consent-gold/logo.png",
            "https://example-gold.com/img/pixel-ridge-logo.png",
            "https://www.facebook.com/images/fb_logo.png",
        ):
            self.assertFalse(is_not_a_logo(url), url)


class PickLogoTests(SimpleTestCase):
    def test_badge_in_a_logo_class_is_skipped_for_the_header_logo(self):
        # The plugin's badge comes first in the document and carries a
        # "logo" class, which '[class*="logo"] img' used to take.
        html = f"""
        <div id="moove_gdpr_cookie_info_bar"><span class="gdpr-logo-wrap"><img src="{GDPR_BADGE}"></span></div>
        <div class="site-logo"><a href="/"><img src="/wp-content/uploads/brand.png"></a></div>
        """
        self.assertEqual(pick(html), "https://example-gold.com/wp-content/uploads/brand.png")

    def test_image_inside_a_consent_banner_is_skipped(self):
        html = """
        <header>
          <div class="cookie-notice"><img src="/img/shield.png"></div>
          <img src="/img/brand-mark.svg">
        </header>
        """
        self.assertEqual(pick(html), "https://example-gold.com/img/brand-mark.svg")

    def test_lazy_loaded_logo_reads_data_src(self):
        html = '<div class="logo"><img src="data:image/gif;base64,R0lGOD" data-src="/img/logo.png"></div>'
        self.assertEqual(pick(html), "https://example-gold.com/img/logo.png")

    def test_a_cookie_class_on_body_rejects_nothing(self):
        html = '<html><body class="cookies-not-set"><header><img src="/img/logo.png"></header></body></html>'
        self.assertEqual(pick(html), "https://example-gold.com/img/logo.png")

    def test_nothing_qualifies(self):
        html = f'<div class="gdpr-logo"><img src="{GDPR_BADGE}"></div>'
        self.assertIsNone(pick(html))

    def test_selector_order_kept(self):
        # A header image with "logo" in its address still wins over a later
        # image in a .logo wrapper, as before.
        html = """
        <div class="logo"><img src="/img/second.png"></div>
        <header><img src="/img/main-logo.png"></header>
        """
        self.assertEqual(pick(html), "https://example-gold.com/img/main-logo.png")
