"""A link inside a syndicated release's own text is not a release
(2026-11-25, Athena Gold). No database.

Athena's year page prints each Newsfile release in full. The sentences in
them link through api.newsfilecorp.com/redirect/<id>: "see Company press
release dated July 2, 2026", "www.kitco.com/charts/silver". The link pass
takes a wire's address for a release and the date in the words for its
date, so eleven such sentences were on file as releases at five companies.
"""

from datetime import datetime

from django.test import SimpleTestCase

import mcp_servers.website_crawler as wc

REDIRECT = 'https://api.newsfilecorp.com/redirect/PqzobubmyO'
RELEASE = 'https://www.newsfilecorp.com/release/271828/Athena-Completes-SkyTEM-Survey-on-Forester-Project'


class WireRedirectTests(SimpleTestCase):
    def setUp(self):
        wc._seen_slugs.set({})
        wc._dated_seen.set([0, 0])
        wc._non_release_urls.set(set())

    def test_a_redirect_is_not_a_release_address_and_a_release_page_is(self):
        self.assertFalse(wc.is_valid_news_url(REDIRECT))
        self.assertFalse(wc.is_valid_news_url('https://api.newsfilecorp.com/redirect/Q2QpAT75nR/'))
        self.assertTrue(wc.is_valid_news_url(RELEASE))
        self.assertTrue(wc.is_valid_news_url('https://api.newsfilecorp.com/release/271828'))

    def test_a_newsfile_company_page_is_not_a_release_address(self):
        # 2026-11-28: Omega Pacific's Aug 5 "Read More" button linked here
        self.assertFalse(wc.is_valid_news_url(
            'https://www.newsfilecorp.com/company/11671/Omega-Pacific-Resources-Inc.'))
        self.assertFalse(wc.is_valid_news_url('https://feeds.newsfilecorp.com/company/7416'))
        self.assertTrue(wc.is_valid_news_url(
            'https://www.newsfilecorp.com/release/308086/Omega-Pacific-Closes-Private-Placement'))

    def test_the_sentence_is_refused_at_the_gate_whatever_reader_found_it(self):
        collected = {}
        sentence = {'title': 'see Company press release dated December 4, 2024', 'url': REDIRECT,
                    'date': '2024-12-04', 'document_type': 'news_release', 'year': '2024'}
        self.assertFalse(wc._add_news_item(collected, sentence, datetime(2022, 1, 1), 'LINK'))
        release = {'title': 'Athena Completes SkyTEM Survey on Forester Project', 'url': RELEASE,
                   'date': '2026-11-24', 'document_type': 'news_release', 'year': '2026'}
        self.assertTrue(wc._add_news_item(collected, release, datetime(2022, 1, 1), 'LINK'))
        self.assertEqual(list(collected), [RELEASE])
