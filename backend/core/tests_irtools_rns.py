"""
irtools' RNS news widget (mcp_servers/irtools_rns.py, website_crawler._irtools_items):
Orosur Mining's "Regulatory News & Alerts" page draws its list from irtools' JSON
after load, and the crawl had stored nothing of Orosur's since 2026-05-13
(2026-12-02). No database, no network.
"""

import asyncio
from unittest import mock

from django.test import SimpleTestCase

from mcp_servers import irtools_rns
from mcp_servers import website_crawler as wc

UUID = 'f638a206-6a9c-45e5-87c0-f3a87bb6c0b6'
PAGE = ('<html><body><iframe src="https://irtools.co.uk/tools/news_alerts/3e6ddf31-fca4-4cd1-b062-fcaaae54edd8'
        '?version=e790c866-a719-4c8e-9283-2b3fd4702b82"></iframe>'
        f'<iframe src="https://irtools.co.uk/tools/news/{UUID}?version=a9914b20-9b0f-44ba-8853-14c65d51549c">'
        '</iframe></body></html>')
PAYLOAD = [
    {'timestamp': '4 Nov 2026', 'time': '07:00', 'headline': 'Anzá Operational Update',
     'story_id': 'a1', 'pdf_url': 'https://cdn.irtools.co.uk/pdf/a1.pdf'},
    {'timestamp': '30 Oct 2026', 'time': '07:00', 'headline': 'Total Voting Rights',
     'story_id': 'a2', 'pdf_url': 'https://cdn.irtools.co.uk/pdf/a2.pdf'},
    {'timestamp': '6 Oct 2026', 'time': '16:36', 'headline': 'Closing of Private Placement for C$16 Million',
     'story_id': 'a3', 'pdf_url': 'https://cdn.irtools.co.uk/pdf/a3.pdf'},
    {'timestamp': '5 Nov 2026', 'time': '07:00', 'headline': 'TR-1: Standard Form for Notification of Major Holdings',
     'story_id': 'a4', 'pdf_url': 'https://cdn.irtools.co.uk/pdf/a4.pdf'},
    {'timestamp': '', 'headline': 'No date', 'pdf_url': 'https://cdn.irtools.co.uk/pdf/a5.pdf'},
    {'timestamp': '1 Oct 2026', 'headline': 'Elsewhere', 'pdf_url': 'https://example.org/a6.pdf'},
]


class IrtoolsModuleTests(SimpleTestCase):
    def test_the_news_tool_is_the_list_not_the_alerts_tool(self):
        self.assertEqual(irtools_rns.list_urls(PAGE), [f'https://irtools.co.uk/tools/rns/{UUID}'])
        self.assertEqual(irtools_rns.list_urls('<html><body>No widget</body></html>'), [])

    def test_items_forms_and_rows_left_out(self):
        rows = irtools_rns.items(PAYLOAD)
        self.assertEqual([(r['date'], r['is_form']) for r in rows],
                         [('2026-11-04', False), ('2026-10-30', True), ('2026-10-06', False), ('2026-11-05', True)])
        self.assertEqual(rows[2]['href'], 'https://cdn.irtools.co.uk/pdf/a3.pdf')

    def test_forms(self):
        for title in ('Holding(s) in Company', 'Director Purchase of shares', 'Director/PDMR Shareholding',
                      'Block listing Six Monthly Return', 'Total Voting Rights'):
            self.assertTrue(irtools_rns.is_form(title), title)
        for title in ('Results for First Quarter Ended August 31, 2026', 'AGM Results & Investor Q&A Session',
                      'Mineralisation Extends at El Cedro', 'Exercise of RSUs'):
            self.assertFalse(irtools_rns.is_form(title), title)


class _Response:
    def __init__(self, payload, status=200):
        self.status, self.payload = status, payload
        self.headers = {'Content-Type': 'application/json'}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _Session:
    def __init__(self, payload):
        self.payload, self.asked = payload, []

    def get(self, url, headers=None):
        self.asked.append(url)
        return _Response(self.payload)


class CrawlerReadTests(SimpleTestCase):
    def test_one_request_forms_named_as_not_releases(self):
        session = _Session(PAYLOAD)
        named = set()
        wc._non_release_urls.set(named)
        wc._irtools_read.set(set())

        async def payload(response):
            return response.payload
        with mock.patch.object(wc, '_read_json_capped', payload), mock.patch.object(wc, 'is_safe_url', lambda u: True):
            items = asyncio.run(wc._irtools_items(session, PAGE, 'https://www.orosur.ca/investors/regulatory-news-alerts/'))
            again = asyncio.run(wc._irtools_items(session, PAGE, 'https://www.orosur.ca/'))
        self.assertEqual([i['url'] for i in items], ['https://cdn.irtools.co.uk/pdf/a1.pdf',
                                                     'https://cdn.irtools.co.uk/pdf/a3.pdf'])
        self.assertEqual(named, {'https://cdn.irtools.co.uk/pdf/a2.pdf', 'https://cdn.irtools.co.uk/pdf/a4.pdf'})
        self.assertEqual(again, [])
        self.assertEqual(session.asked, [f'https://irtools.co.uk/tools/rns/{UUID}'])
        self.assertTrue(wc.is_valid_news_url('https://cdn.irtools.co.uk/pdf/3f7ecb24-bdd3-402c-968c-d4afeaa429e8.pdf'))
