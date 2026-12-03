"""
Wix rich-text rows of a date-only link and the headline linked to the company's own
copy (website_crawler._wix_date_link_rows, WIX-DATELINK). Goldera's /news
(2026-12-02) links each row's date ("26.10.2026") to GlobeNewswire and its headline
to a PDF on its own Wix host; WIX-RICHTEXT wants both on one address, and nothing
was read. No database, no network.
"""

from bs4 import BeautifulSoup
from django.test import SimpleTestCase

from mcp_servers import website_crawler as wc

SITE = 'https://www.golderaexploration.com'


def row(date_text, title, pdf, wire='https://www.globenewswire.com/news-release/2026/10/26/1/0/en/x.html'):
    return (f'<div role="listitem" class="wixui-repeater__item"><div class="wixui-horizontal-line"></div>'
            f'<div class="wixui-rich-text" data-testid="richTextElement">'
            f'<p class="font_4 wixui-rich-text__text"><a href="{wire}" target="_blank" class="wixui-rich-text__text">'
            f'<span><span style="font-weight:700;">{date_text}</span></span></a></p> '
            f'<p class="font_4 wixui-rich-text__text"><a href="{SITE}/_files/ugd/{pdf}.pdf" target="_blank" '
            f'class="wixui-rich-text__text">{title}</a></p></div></div>')


def page(rows):
    return f'<html><body><h2>News Releases</h2><div class="wixui-repeater">{"".join(rows)}</div></body></html>'


GOLDERA = [
    ('26.10.2026', 'Goldera\xa0Identifies\xa0Large\xa0Gold-Tungsten Antimony Anomaly at Riley Brook', '4c0120_ba89'),
    ('05.10.2026', 'Goldera Expands High-Grade E1 Gold Discovery with Two New Parallel Structures', '4c0120_7d21'),
    ('05.08.2026', 'Fancamp and Goldera Complete Spin-Out Transaction and $5.5 Million Financing', '4c0120_11aa'),
]


class WixDateLinkTests(SimpleTestCase):
    def items(self, html):
        return wc._wix_date_link_rows(BeautifulSoup(html, 'html.parser'), SITE)

    def test_goldera_rows_day_first(self):
        items = self.items(page(row(*r) for r in GOLDERA))
        self.assertEqual([i['date'] for i in items], ['2026-10-26', '2026-10-05', '2026-08-05'])
        self.assertEqual(items[0]['url'], f'{SITE}/_files/ugd/4c0120_ba89.pdf')
        self.assertIn('Riley Brook', items[0]['title'])

    def test_month_first_when_a_second_number_is_over_12(self):
        rows = [('10/26/2026', 'Company Identifies Large Gold Anomaly at Riley Brook', 'a'),
                ('10/05/2026', 'Company Expands High-Grade E1 Gold Discovery', 'b'),
                ('08/05/2026', 'Company Completes Spin-Out Transaction and Financing', 'c')]
        items = self.items(page(row(*r) for r in rows))
        self.assertEqual([i['date'] for i in items], ['2026-10-26', '2026-10-05', '2026-08-05'])

    def test_a_headline_on_another_host_is_not_taken(self):
        html = page(row(*r) for r in GOLDERA).replace(f'{SITE}/_files', 'https://example.org/_files')
        self.assertEqual(self.items(html), [])

    def test_fewer_than_three_rows_is_not_a_news_list(self):
        self.assertEqual(self.items(page(row(*r) for r in GOLDERA[:2])), [])
