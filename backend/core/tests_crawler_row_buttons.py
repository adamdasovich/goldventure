"""A row's own button is not a second headline (2026-11-25, EraNova). No
database.

EraNova's year page gives each release a date block and a heading link. The
release that has a webcast also carries "Click here to watch webcast
replay" beside its headline; that link made the block two rows' and the
release, the newest on the page, came back with no date and was not stored.
"""

from bs4 import BeautifulSoup
from django.test import SimpleTestCase

import mcp_servers.website_crawler as wc

HEADLINE = 'EraNova Metals Announces Non-Brokered Private Placement with Long Term Strategic Shareholders'
OTHER = 'EraNova Metals Files NI 43-101 Technical Report Supporting Updated Preliminary Economic Assessment'


def item(day, slug, headline, extra=''):
    return (f'<div class="items-row"><div class="col-md-12"><div class="news-created-date"> {day} </div>'
            f'<div class="page-header"><h2><a href="/news/press-releases/2026/{slug}"> {headline} </a></h2>{extra}'
            f'</div></div></div>')


WEBCAST = ('<a class="watch_webcast_reply" href="https://register.gotowebinar.com/register/9119942531358111575" '
           'target="_blank">Click here to watch webcast replay</a>')


def row_date(html, slug):
    soup = BeautifulSoup('<html><body><div class="blog">' + html + '</div></body></html>', 'html.parser')
    link = next(a for a in soup.find_all('a', href=True) if a['href'].endswith(slug))
    return wc._row_date(link, {})


class RowButtonTests(SimpleTestCase):
    def test_a_webcast_button_beside_the_headline_leaves_the_row_its_date(self):
        page = item('30 October 2026', 'placement', HEADLINE, WEBCAST) + item('15 September 2026', 'report', OTHER)
        self.assertEqual(row_date(page, 'placement'), '2026-10-30')
        self.assertEqual(row_date(page, 'report'), '2026-09-15')

    def test_two_headlines_in_one_block_are_still_two_rows(self):
        both = ('<div class="col-md-12"><div class="news-created-date">30 October 2026</div>'
                f'<h2><a href="/news/press-releases/2026/placement">{HEADLINE}</a></h2>'
                f'<h2><a href="/news/press-releases/2026/report">{OTHER}</a></h2></div>')
        self.assertIsNone(row_date(both, 'report'))

    def test_what_reads_as_a_headline(self):
        for words in (HEADLINE, 'Results of the Annual General Meeting', 'AGM Results 2026'):
            self.assertTrue(wc._reads_as_headline(words), words)
        for words in ('Click here to watch webcast replay', 'Read the news release in full', 'Download PDF, 2.1 MB version',
                      'Read More', 'PDF', ''):
            self.assertFalse(wc._reads_as_headline(words), words)
