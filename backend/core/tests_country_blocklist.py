"""The nginx country block list builder (backend/deploy/build_country_blocklist.py).

2026-12-11: the crawlers' published ranges are cut out of the block. In the
14 days to that day the block refused 157 ChatGPT-User fetches from
9.129.48.x, a range OpenAI publishes for that fetcher and DB-IP places in
Singapore. The script is stdlib only and runs as root from cron; it is
loaded here by path, and no test touches the network.
"""
import importlib.util
import ipaddress
from pathlib import Path

from django.test import SimpleTestCase

SCRIPT = Path(__file__).resolve().parent.parent / 'deploy' / 'build_country_blocklist.py'


def load():
    spec = importlib.util.spec_from_file_location('build_country_blocklist', SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


blocklist = load()


def rows(*ranges):
    """DB-IP rows: (start, end, country)."""
    return [[start, end, cc] for start, end, cc in ranges]


class CrawlerListTests(SimpleTestCase):
    def fetch_from(self, answers):
        def fetch(url):
            answer = answers[url]
            if isinstance(answer, Exception):
                raise answer
            return answer
        return fetch

    def test_prefixes_of_every_list_are_read(self):
        lists = {'A': 'https://a/a.json', 'B': 'https://b/b.json'}
        fetch = self.fetch_from({
            'https://a/a.json': {'prefixes': [{'ipv4Prefix': '9.129.0.0/16'},
                                              {'ipv6Prefix': '2a00::/32'}]},
            'https://b/b.json': {'prefixes': [{'ipv4Prefix': '66.249.64.0/27'}]},
        })
        networks, counts = blocklist.crawler_networks(lists, fetch)
        self.assertEqual(networks, {'9.129.0.0/16': 'A', '66.249.64.0/27': 'B'})
        self.assertEqual(counts, {'A': 1, 'B': 1})

    def test_a_list_that_does_not_load_refuses_the_build(self):
        lists = {'A': 'https://a/a.json'}
        for answer in (OSError('timed out'), ValueError('not JSON'), {'no': 'prefixes'},
                       {'prefixes': [{'ipv6Prefix': '2a00::/32'}]},
                       {'prefixes': [{'ipv4Prefix': 'not an address'}]}):
            with self.subTest(answer=answer):
                with self.assertRaises(SystemExit):
                    blocklist.crawler_networks(lists, self.fetch_from({'https://a/a.json': answer}))

    def test_a_network_wider_than_the_limit_refuses_the_build(self):
        lists = {'A': 'https://a/a.json'}
        fetch = self.fetch_from({'https://a/a.json': {'prefixes': [{'ipv4Prefix': '8.0.0.0/8'}]}})
        with self.assertRaises(SystemExit) as raised:
            blocklist.crawler_networks(lists, fetch)
        self.assertIn('wider than', str(raised.exception))

    def test_openai_chatgpt_user_is_a_list_and_its_address_must_stay_open(self):
        self.assertIn('https://openai.com/chatgpt-user.json',
                      blocklist.CRAWLER_RANGE_LISTS.values())
        self.assertIn('9.129.48.6', blocklist.NEVER)


class BuildTests(SimpleTestCase):
    def test_crawler_networks_are_cut_out_of_a_blocked_country(self):
        table = rows(('9.128.0.0', '9.131.255.255', 'SG'), ('1.0.1.0', '1.0.3.255', 'CN'))
        merged, per_country = blocklist.build(table, ('CN', 'SG'), {'9.129.0.0/16': 'OpenAI'})
        self.assertFalse(blocklist.covers(merged, '9.129.48.6'))
        self.assertTrue(blocklist.covers(merged, '9.128.0.1'))
        self.assertTrue(blocklist.covers(merged, '9.130.0.1'))
        self.assertTrue(blocklist.covers(merged, '1.0.2.1'))
        # The country's own count is the table's, before anything is cut out.
        self.assertEqual(per_country['SG'][1], 4 * 65536)

    def test_without_the_lists_the_address_is_blocked(self):
        table = rows(('9.128.0.0', '9.131.255.255', 'SG'))
        merged, _ = blocklist.build(table, ('SG',))
        self.assertTrue(blocklist.covers(merged, '9.129.48.6'))

    def test_overlapping_and_nested_networks_are_cut_once(self):
        start = int(ipaddress.IPv4Address('10.0.0.0'))
        merged = [(start, start + 255)]
        out = blocklist.subtract(merged, {'10.0.0.0/26': 'a', '10.0.0.32/27': 'b',
                                          '10.0.0.48/28': 'c', '10.0.0.128/25': 'd'})
        self.assertEqual(out, [(start + 64, start + 127)])

    def test_the_file_names_every_list_kept_open(self):
        table = rows(('9.128.0.0', '9.131.255.255', 'SG'))
        merged, per_country = blocklist.build(table, ('SG',), {'9.129.0.0/16': 'OpenAI ChatGPT-User'})
        text, _ = blocklist.render(merged, per_country, '2026-12',
                                   {'OpenAI ChatGPT-User': 364})
        self.assertIn('# kept open: 364 published prefixes of OpenAI ChatGPT-User', text)
        self.assertIn('    9.128.0.0-9.128.255.255 1;', text)
        self.assertIn('    9.130.0.0-9.131.255.255 1;', text)
        self.assertNotIn('9.129.', text.split('geo $blocked_country')[1])
